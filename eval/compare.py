"""Asks all four paths the same 30 questions and scores the answers against CUAD's labels.

Scoring is plain code, not an LLM's opinion. A question is right only when the whole answer is right.
Replies are cached, so if Groq's free daily limit is reached, run the same command again the next day.
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from procrag.paths import Engine  # noqa: E402

KINDS = ["facts", "text", "both"]


def score(question: dict, result: dict) -> dict:
    gold = question["gold"]
    if result["error"] or result["abstained"]:
        return {"correct": False, "f1": 0.0, "outcome": "error" if result["error"] else "abstained"}
    if question["answer_type"] == "contracts":
        said, right = set(result["contract_ids"] or []), set(gold)
        hits = len(said & right)
        f1 = 1.0 if said == right else 2 * hits / (len(said) + len(right)) if hits else 0.0
        correct = result["contract_ids"] is not None and said == right
    else:
        said = result["number"] if question["answer_type"] == "number" else result["yes_no"]
        correct = said is not None and said == gold
        f1 = float(correct)
    return {"correct": correct, "f1": round(f1, 3), "outcome": "correct" if correct else "wrong"}


def summarise(rows: list[dict]) -> dict:
    out = {}
    for path in Engine.PATHS:
        out[path] = {}
        for kind in [*KINDS, "all"]:
            group = [r for r in rows if r["path"] == path and kind in (r["kind"], "all")]
            out[path][kind] = {"n": len(group), "correct": sum(r["correct"] for r in group),
                               "wrong": sum(r["outcome"] == "wrong" for r in group),
                               "abstained": sum(r["outcome"] == "abstained" for r in group),
                               "errors": sum(r["outcome"] == "error" for r in group),
                               "mean_f1": round(sum(r["f1"] for r in group) / len(group), 3) if group else None}
    return out


def table(summary: dict) -> str:
    lines = ["| Path | Facts | Text | Both | All | Wrong answers | Abstained |", "|---|---|---|---|---|---|---|"]
    for path, s in summary.items():
        cells = [f"{s[k]['correct']}/{s[k]['n']}" for k in [*KINDS, "all"]]
        lines.append(f"| {path} | " + " | ".join(cells) + f" | {s['all']['wrong']} | {s['all']['abstained']} |")
    return "\n".join(lines)


def run(engine, questions, save=None):
    rows = []
    for q in questions:
        for path in Engine.PATHS:
            result = engine.ask(path, q["question"]).as_dict()
            rows.append({"id": q["id"], "kind": q["kind"], "path": path, **score(q, result), "gold": q["gold"],
                         **{k: result[k] for k in ("answer", "contract_ids", "number", "yes_no", "query", "quotes", "error")},
                         "chunks": [c["id"] for c in result["chunks"]]})
        print(q["id"], " ".join(f"{r['path']}={r['outcome']}" for r in rows[-4:]), flush=True)
        if save:
            save(rows)
    return rows


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from procrag.llm import DailyLimit, Groq
    from procrag.stores import GraphStore, SqlStore
    from procrag.vectors import Embedder, Searcher, load_index

    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="only the first N questions of each kind")
    parser.add_argument("--no-rerank", action="store_true")
    args = parser.parse_args()
    questions = json.loads((ROOT / "eval/questions.json").read_text(encoding="utf-8"))
    if args.limit:
        questions = [q for q in questions if int(q["id"].split("-")[1]) <= args.limit]
    llm = Groq(ROOT / "eval/cache")
    engine = Engine(llm, SqlStore(ROOT / "data/register.sqlite"), GraphStore(),
                    Searcher(load_index(ROOT / "data/index"), Embedder(), rerank=not args.no_rerank))
    name = "comparison" + ("_partial" if args.limit else "")
    try:
        rows = run(engine, questions)
    except DailyLimit:
        print("\nGroq's free daily limit is used up. Nothing is lost: run the same command again tomorrow.")
        raise SystemExit(1)
    summary = summarise(rows)
    out = {"model": llm.model, "vector_index": "pinecone" if os.getenv("PINECONE_API_KEY") else "local",
           "questions": len(questions), "summary": summary, "rows": rows}
    (ROOT / f"results/{name}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    (ROOT / f"results/{name}.md").write_text(table(summary) + "\n", encoding="utf-8")
    print("\n" + table(summary) + f"\n\nTokens used in this run: {llm.tokens:,}")
