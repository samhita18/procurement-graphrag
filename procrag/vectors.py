"""Contract text search: MiniLM embeddings in Pinecone, or in a local file when no Pinecone key is set."""
import json
import os
import re
from pathlib import Path

import numpy as np

EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L6-v2"
WORDS, OVERLAP = 150, 30     # MiniLM reads at most 256 tokens; legal text runs at about 1.4 tokens a word


def chunk(contract_id: str, title: str, text: str) -> list[dict]:
    """Overlapping windows. start/end are positions in the original text, so quotes can be traced back."""
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]
    chunks, first = [], 0
    while first < len(words):
        last = min(first + WORDS, len(words))
        start, end = words[first][0], words[last - 1][1]
        chunks.append({"id": f"{contract_id}-{len(chunks):04d}", "contract_id": contract_id, "title": title,
                       "start": start, "end": end, "text": text[start:end]})
        if last == len(words):
            break
        first = last - OVERLAP
    return chunks


def embed_text(c: dict) -> str:
    """The title goes in front, so a chunk from page 30 still says whose contract it is."""
    return f"{c['title']}\n{c['text']}"


class Embedder:
    def __init__(self):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(EMBED_MODEL, device="cpu")

    def __call__(self, texts: list[str], progress=False) -> np.ndarray:
        return self.model.encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=progress)


class LocalIndex:
    """Exact cosine search over a matrix. At about 12,000 chunks this takes a few milliseconds."""

    def __init__(self, vectors: np.ndarray, chunks: list[dict]):
        self.vectors, self.chunks = vectors, chunks
        self.owner = np.array([c["contract_id"] for c in chunks])

    def search(self, vector: np.ndarray, k: int, contract_ids=None) -> list[dict]:
        rows = np.arange(len(self.chunks)) if contract_ids is None else np.flatnonzero(np.isin(self.owner, list(contract_ids)))
        scores = self.vectors[rows] @ vector
        best = np.argsort(-scores, kind="stable")[:k]
        return [{**self.chunks[rows[i]], "score": float(scores[i])} for i in best]


class PineconeIndex:
    """Same interface on Pinecone. Text stays local; Pinecone holds vectors and the contract_id filter."""

    def __init__(self, chunks: list[dict], name=None, client=None):
        if client is None:
            from pinecone import Pinecone
            client = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
        self.client, self.name = client, name or os.getenv("PINECONE_INDEX", "procurement-contracts")
        self.by_id = {c["id"]: c for c in chunks}
        self.index = client.Index(self.name) if client.has_index(self.name) else None

    def upload(self, vectors: np.ndarray, batch=200) -> None:
        import time

        from pinecone import ServerlessSpec
        if self.index is None:
            self.client.create_index(name=self.name, dimension=vectors.shape[1], metric="cosine",
                                     spec=ServerlessSpec(cloud="aws", region="us-east-1"))
            while not self.client.describe_index(self.name).status.ready:
                time.sleep(1)
            self.index = self.client.Index(self.name)
        items = [{"id": c["id"], "values": v.tolist(), "metadata": {"contract_id": c["contract_id"]}}
                 for c, v in zip(self.by_id.values(), vectors)]
        for i in range(0, len(items), batch):
            self.index.upsert(vectors=items[i:i + batch])

    def search(self, vector: np.ndarray, k: int, contract_ids=None) -> list[dict]:
        where = None if contract_ids is None else {"contract_id": {"$in": sorted(contract_ids)}}
        found = self.index.query(vector=vector.tolist(), top_k=k, filter=where)
        return [{**self.by_id[m.id], "score": float(m.score)} for m in found.matches if m.id in self.by_id]


class Searcher:
    """Embeds the question, searches, and (optionally) lets a cross-encoder put the best matches first."""

    def __init__(self, index, embed, rerank=True, reranker=None, pool=30):
        self.index, self.embed, self.pool = index, embed, pool
        self._reranker, self.rerank = reranker, rerank

    def search(self, question: str, k=8, contract_ids=None) -> list[dict]:
        if contract_ids is not None and not contract_ids:
            return []
        hits = self.index.search(self.embed([question])[0], self.pool if self.rerank else k, contract_ids)
        return self._order(question, hits)[:k] if self.rerank else hits

    def _order(self, question: str, hits: list[dict]) -> list[dict]:
        if not hits:
            return hits
        if self._reranker is None:
            from sentence_transformers import CrossEncoder
            model = CrossEncoder(RERANK_MODEL, device="cpu")
            self._reranker = lambda q, texts: model.predict([(q, t) for t in texts], show_progress_bar=False)
        scores = self._reranker(question, [embed_text(h) for h in hits])   # with the title: it has to see whose contract it is
        return [{**h, "rerank": float(s)} for s, h in sorted(zip(scores, hits), key=lambda x: -x[0])]


def save_index(folder: Path, vectors: np.ndarray, chunks: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    np.save(folder / "vectors.npy", vectors.astype(np.float32))
    (folder / "chunks.json").write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")


def load_local(folder: Path) -> LocalIndex:
    return LocalIndex(np.load(folder / "vectors.npy"), json.loads((folder / "chunks.json").read_text(encoding="utf-8")))


def load_index(folder: Path):
    chunks = json.loads((folder / "chunks.json").read_text(encoding="utf-8"))
    if os.getenv("PINECONE_API_KEY"):
        index = PineconeIndex(chunks)
        if index.index is None:
            raise RuntimeError("PINECONE_API_KEY is set but the index does not exist yet: run scripts/load_stores.py")
        return index
    return LocalIndex(np.load(folder / "vectors.npy"), chunks)
