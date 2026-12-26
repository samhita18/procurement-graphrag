"""Writes eval/questions.json: 30 questions whose right answers come from CUAD's labels, not from any model.

  facts    answered by the register alone
  text     answered by the wording of one contract
  both     the register picks the contracts, the wording decides which of them count
Text and both questions are drawn with a fixed seed, with an equal number of yes and no answers for text.
"""
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from procrag.register import CLAUSES  # noqa: E402

register = json.loads((ROOT / "data/register.json").read_text(encoding="utf-8"))
labels = json.loads((ROOT / "data/labels.json").read_text(encoding="utf-8"))
names = {c["contract_id"]: [p["name"] for p in c["parties"]] for c in register}


def ids(keep):
    return [c["contract_id"] for c in register if keep(c)]


def with_company(name):
    return set(ids(lambda c: name in names[c["contract_id"]]))


def facts():
    def listing(text, keep):
        return {"question": text, "answer_type": "contracts", "gold": ids(keep)}

    def count(text, keep):
        return {"question": text, "answer_type": "number", "gold": len(ids(keep))}

    partners = {n for i in with_company("Cisco Systems, Inc.") for n in names[i]} - {"Cisco Systems, Inc."}
    per_company = Counter(n for v in names.values() for n in set(v))
    return [
        count("How many distributor agreements are governed by New York law?", lambda c: c["type"] == "Distributor" and c["governing_law"] == "New York"),
        listing("Which contracts is International Business Machines Corporation a party to?", lambda c: "International Business Machines Corporation" in names[c["contract_id"]]),
        listing("List the contracts for services that expired in 2005.", lambda c: c["kind"] == "Services" and c["expiration_date"].startswith("2005")),
        count("How many contracts need more than 60 days' notice to stop them renewing?", lambda c: (c["notice_days"] or 0) > 60),
        count("How many supply or manufacturing agreements were signed in 2015 or later?", lambda c: c["type"] in ("Supply", "Manufacturing") and c["agreement_date"] >= "2015"),
        listing("Which hosting agreements have no end date by design?", lambda c: c["type"] == "Hosting" and c["perpetual"]),
        listing("Which contracts involve both ScanSource and Cisco?", lambda c: any("ScanSource" in n for n in names[c["contract_id"]]) and any("Cisco" in n for n in names[c["contract_id"]])),
        listing("Which contracts is a business partner of Cisco Systems, Inc. a party to? Include the contracts with Cisco itself.",
                lambda c: bool(partners & set(names[c["contract_id"]]))),
        count("How many companies are a party to more than one contract?", lambda c: False) | {"gold": sum(v > 1 for v in per_company.values())},
        listing("Which contracts governed by California law expire later than 2010-01-01?", lambda c: c["governing_law"] == "California" and c["expiration_date"] > "2010-01-01"),
    ]


def text(rng):
    pairs = Counter((c["type"], *sorted(names[c["contract_id"]][:2])) for c in register)
    clear = [c for c in register if len(names[c["contract_id"]]) == 2 and pairs[(c["type"], *sorted(names[c["contract_id"]]))] == 1]
    questions, used = [], set()
    clauses = list(CLAUSES)
    rng.shuffle(clauses)
    for n, clause in enumerate(clauses):
        wanted = n % 2 == 0
        options = [c for c in clear if c["contract_id"] not in used and clause in labels[c["contract_id"]]
                   and bool(labels[c["contract_id"]][clause]) == wanted]
        c = rng.choice(options)
        used.add(c["contract_id"])
        a, b = names[c["contract_id"]]
        questions.append({"question": f"Does the {c['type'].lower()} agreement between {a} and {b} {CLAUSES[clause]}?",
                          "answer_type": "yes_no", "gold": wanted, "contract_id": c["contract_id"], "clause": clause})
    return questions


def both(rng):
    groups = defaultdict(list)
    for c in register:
        law, kind, i = c["governing_law"], c["type"].lower(), c["contract_id"]
        if law:
            groups[f"Which {kind} agreements governed by {law} law"].append(i)
        if c["agreement_date"]:
            groups[f"Which {kind} agreements signed in {c['agreement_date'][:4]}"].append(i)
        if c["expiration_date"]:
            groups[f"Which {kind} agreements that expire in {c['expiration_date'][:4]}"].append(i)
        for name in names[i]:
            groups[f"Which contracts with {name}"].append(i)
    options = []
    for start, members in sorted(groups.items()):
        for clause in CLAUSES:
            if not 3 <= len(members) <= 8 or any(clause not in labels[i] for i in members):
                continue
            gold = [i for i in members if labels[i][clause]]
            if 0 < len(gold) < len(members):   # so listing the whole group is never right
                options.append((start, clause, gold, len(members)))
    rng.shuffle(options)
    questions, starts, clauses = [], set(), Counter()
    for start, clause, gold, size in options:
        if start in starts or clauses[clause] == 2:
            continue
        starts.add(start)
        clauses[clause] += 1
        verb = CLAUSES[clause]
        questions.append({"question": f"{start} {verb}?", "answer_type": "contracts", "gold": gold, "clause": clause, "group_size": size})
        if len(questions) == 10:
            return questions
    raise SystemExit("not enough groups")


if __name__ == "__main__":
    rng = random.Random(2027)
    questions = [{"id": f"{kind}-{n:02d}", "kind": kind, **q}
                 for kind, group in (("facts", facts()), ("text", text(rng)), ("both", both(rng))) for n, q in enumerate(group, 1)]
    (ROOT / "eval/questions.json").write_text(json.dumps(questions, indent=1, ensure_ascii=False), encoding="utf-8")
    for q in questions:
        print(q["id"], q["question"], "->", q["gold"], q.get("group_size", ""))
