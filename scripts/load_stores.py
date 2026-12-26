"""Fills SQLite, Neo4j (when NEO4J_URI is set) and the vector index (Pinecone when PINECONE_API_KEY is set)."""
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")
from procrag.stores import GraphStore, SqlStore  # noqa: E402
from procrag.vectors import Embedder, PineconeIndex, chunk, embed_text, save_index  # noqa: E402

if __name__ == "__main__":
    data = ROOT / "data"
    register = json.loads((data / "register.json").read_text(encoding="utf-8"))
    SqlStore(data / "register.sqlite").load(register)
    print("SQLite   ", len(register), "contracts")

    if os.getenv("NEO4J_URI"):
        graph = GraphStore()
        graph.load(register)
        print("Neo4j    ", graph.query("MATCH (n) WHERE n:Contract OR n:Company OR n:ContractType OR n:Jurisdiction RETURN count(n) AS n")[0]["n"], "nodes")
        graph.close()
    else:
        print("Neo4j     skipped: NEO4J_URI is not set")

    if "--no-vectors" not in sys.argv:
        chunks = [c for r in register for c in chunk(r["contract_id"], r["title"],
                  (data / "contracts" / f"{r['contract_id']}.txt").read_bytes().decode("utf-8"))]
        print("Embedding", len(chunks), "chunks with MiniLM (a few minutes on a CPU)")
        vectors = Embedder()([embed_text(c) for c in chunks], progress=True)
        save_index(data / "index", vectors, chunks)
        if os.getenv("PINECONE_API_KEY"):
            PineconeIndex(chunks).upload(vectors)
            print("Pinecone  uploaded")
