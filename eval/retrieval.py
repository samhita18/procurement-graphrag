"""Does search find the right words? No LLM is involved.

For every clause CUAD's lawyers marked in our contracts, ask for it in plain words and check whether the marked text is
in the top results. Four set-ups: search everything or only the right contract, with and without re-ranking.
"Only the right contract" is what the hybrid path can do once the graph has named the contract.
"""
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from procrag.register import CLAUSES  # noqa: E402
from procrag.vectors import Embedder, LocalIndex, Searcher  # noqa: E402

KS = (1, 3, 5, 8)


def found_at(hits, spans):
    """Rank of the first chunk holding at least half of a marked passage."""
    for rank, h in enumerate(hits, 1):
        for start, end in spans:
            overlap = min(end, h["end"]) - max(start, h["start"])
            if overlap >= 0.5 * min(end - start, h["end"] - h["start"]):
                return rank
    return None


if __name__ == "__main__":
    register = json.loads((ROOT / "data/register.json").read_text(encoding="utf-8"))
    labels = json.loads((ROOT / "data/labels.json").read_text(encoding="utf-8"))
    chunks = json.loads((ROOT / "data/index/chunks.json").read_text(encoding="utf-8"))
    index, embed = LocalIndex(np.load(ROOT / "data/index/vectors.npy"), chunks), Embedder()

    cases = [(c, clause, labels[c["contract_id"]][clause]) for c in register for clause in CLAUSES if labels[c["contract_id"]].get(clause)]
    random.Random(7).shuffle(cases)
    cases = cases[:300]
    setups = {"all contracts": (False, False), "all contracts + re-ranking": (False, True),
              "right contract only": (True, False), "right contract only + re-ranking": (True, True)}
    out = {"cases": len(cases), "chunks": len(chunks), "setups": {}}
    for name, (narrow, rerank) in setups.items():
        searcher = Searcher(index, embed, rerank=rerank)
        ranks = []
        for c, clause, spans in cases:
            a, b = (p["name"] for p in c["parties"][:2])
            question = f"Does the {c['type'].lower()} agreement between {a} and {b} {CLAUSES[clause]}?"
            if narrow:   # the names have done their job, so search for the clause alone
                question = f"{clause}: {CLAUSES[clause]}"
            ranks.append(found_at(searcher.search(question, max(KS), [c["contract_id"]] if narrow else None), spans))
        out["setups"][name] = {f"hit@{k}": round(float(np.mean([r is not None and r <= k for r in ranks])), 3) for k in KS}
        print(name, out["setups"][name], flush=True)
    (ROOT / "results/retrieval.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
