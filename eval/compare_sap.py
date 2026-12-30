"""The four paths on the generated SAP procurement data, plus the hybrid as it was before its two fixes.

The fixes were found on the real-contract questions, so these 26 new questions are their first fair test.
Replies are cached: if Groq's free daily limit is reached, run the same command again the next day.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "eval")]
from compare import KINDS  # noqa: E402
from procrag.paths import Engine, hybrid  # noqa: E402
from procrag.sap import domain, first_version  # noqa: E402

PATHS = ["sql", "graph", "vector", "hybrid before", "hybrid"]
COLUMN = {"contracts": "contract_id", "vendors": "vendor_id", "materials": "material_id"}


def only_figure(answer: str) -> float | None:
    """The figure in a sentence, if there is exactly one. Digits inside a name (Degreaser C15, MSA109) do not count."""
    found = {float(n.replace(",", "")) for n in re.findall(r"(?<![\w.,-])\d[\d,]*(?:\.\d+)?(?![\d-])", answer)}
    return found.pop() if len(found) == 1 else None


def score(question: dict, result: dict) -> str:
    if result["error"]:
        return "error"
    if result["abstained"]:
        return "abstained"
    gold, kind = question["gold"], question["answer_type"]
    if kind == "number":
        # the prompt asks for the number field only on "how many" questions, so a right sentence can come with an empty field
        said = result["number"] if result["number"] is not None else only_figure(result.get("answer") or "")
        return "correct" if isinstance(said, (int, float)) and abs(said - gold) <= 0.005 * abs(gold) else "wrong"
    if kind == "yes_no":
        return "correct" if result["yes_no"] is gold else "wrong"
    return "correct" if set(result["ids"].get(COLUMN[kind]) or []) == set(gold) else "wrong"


def table(rows: list[dict]) -> str:
    lines = ["| Path | Facts | Text | Both | All | Wrong answers | Abstained |", "|---|---|---|---|---|---|---|"]
    for path in PATHS:
        mine = [r for r in rows if r["path"] == path]
        cells = [f"{sum(r['outcome'] == 'correct' for r in g)}/{len(g)}" for g in ([r for r in mine if r["kind"] == k] for k in KINDS)]
        count = lambda o: sum(r["outcome"] == o for r in mine)  # noqa: E731
        lines.append(f"| {path} | " + " | ".join(cells) + f" | {count('correct')}/{len(mine)} | {count('wrong') + count('error')} | {count('abstained')} |")
    return "\n".join(lines)


def run(engine, questions):
    before, rows = first_version(engine.domain), []
    for q in questions:
        for path in PATHS:
            result = (hybrid(q["question"], engine.llm, engine.graph, engine.searcher, before) if path == "hybrid before"
                      else engine.ask(path, q["question"])).as_dict()
            rows.append({"id": q["id"], "kind": q["kind"], "path": path, "outcome": score(q, result), "gold": q["gold"],
                         **{k: result[k] for k in ("answer", "ids", "number", "yes_no", "query", "quotes", "error")},
                         "chunks": [c["id"] for c in result["chunks"]]})
        print(q["id"], " ".join(f"{r['path'].replace(' ', '_')}={r['outcome']}" for r in rows[-len(PATHS):]), flush=True)
    return rows


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from procrag.llm import DailyLimit, Groq
    from procrag.sap_stores import SapGraphStore, SapSqlStore
    from procrag.vectors import Embedder, Searcher, load_local

    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="only the first N questions of each kind")
    args = parser.parse_args()
    questions = json.loads((ROOT / "eval/sap_questions.json").read_text(encoding="utf-8"))
    if args.limit:
        questions = [q for q in questions if int(q["id"].split("-")[1]) <= args.limit]
    folder = ROOT / "data/sap"
    if not (folder / "index").exists():
        sys.exit("Run scripts/build_sap.py first.")
    llm = Groq(ROOT / "eval/cache")
    engine = Engine(llm, SapSqlStore(folder / "sap.sqlite"), SapGraphStore(), Searcher(load_local(folder / "index"), Embedder()),
                    domain(json.loads((folder / "tables.json").read_text(encoding="utf-8"))))
    try:
        rows = run(engine, questions)
    except DailyLimit:
        print("\nGroq's free daily limit is used up. Nothing is lost: run the same command again tomorrow.")
        raise SystemExit(1)
    name = "sap_comparison" + ("_partial" if args.limit else "")
    (ROOT / f"results/{name}.json").write_text(json.dumps({"model": llm.model, "questions": len(questions), "rows": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
    (ROOT / f"results/{name}.md").write_text(table(rows) + "\n", encoding="utf-8")
    print("\n" + table(rows) + f"\n\nTokens used in this run: {llm.tokens:,}")
