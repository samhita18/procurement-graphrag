"""Writes eval/sap_questions.json: 26 questions on the generated SAP data. Plain Python works out every right answer.

  facts  10  database questions, most of them across several kinds of record
  text    8  the wording of one contract
  both    8  facts pick the contracts, the wording decides which of them count
Text and both questions are drawn with a fixed seed.
"""
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from procrag.sap_data import CLAUSES, generate  # noqa: E402

T = generate()
V, M, C = ({r[k]: r for r in T[t]} for t, k in (("vendors", "vendor_id"), ("materials", "material_id"), ("contracts", "contract_id")))
TERMS = {t["contract_id"]: t for t in T["terms"]}
SCORE = {s["contract_id"]: s for s in T["scores"]}
KIND = {"vendors": "vendor_id", "materials": "material_id", "contracts": "contract_id"}
ASK = {"late_penalty": "let the buyer deduct money when a delivery is late", "liability_cap": "limit how much a party can be made to pay",
       "insurance": "oblige the supplier to carry liability insurance", "audit": "let the buyer inspect the supplier's sites or records",
       "termination": "let a party end the contract without giving a reason", "exclusivity": "tie the parties to each other as only supplier or buyer",
       "warranty": "give a warranty period on the goods"}
FIGURE = {"late_penalty": "what percentage may the buyer deduct per week when a delivery is late", "insurance": "how many million euros of liability cover must the supplier carry",
          "termination": "how many days' notice are needed to end it without a reason", "warranty": "for how many months does the supplier guarantee the goods"}


def rate(field, value, key):
    seen = defaultdict(list)
    for o in T["purchase_orders"]:
        seen[o[key]].append(o[field] == value)
    return {k: 100 * sum(v) / len(v) for k, v in seen.items()}


def facts():
    on_time, achieved = rate("on_time", "Y", "vendor_id"), rate("on_time", "Y", "contract_id")
    best = sorted(on_time, key=on_time.get, reverse=True)
    assert on_time[best[2]] - on_time[best[3]] > 0.2
    active = [c for c in T["contracts"] if c["status"] == "Active"]
    covered = {c["material_id"] for c in active}
    critical = [o for o in T["purchase_orders"] if M[o["material_id"]]["criticality"] == "Critical"]
    suppliers = defaultdict(set)
    for c in T["contracts"]:
        suppliers[c["material_id"]].add(c["vendor_id"])
    busiest = max(V, key=lambda v: len({x for s in suppliers.values() if v in s for x in s}))
    shared = {x for s in suppliers.values() if busiest in s for x in s} - {busiest}

    def q(text, kind, gold):
        return {"question": text, "answer_type": kind, "gold": gold if kind == "number" else sorted(set(gold))}
    return [
        q("Which three vendors have the best on-time delivery rate?", "vendors", best[:3]),
        q("What is the total value of all purchase orders for Electrical materials, in euros?", "number",
          round(sum(o["total_value_eur"] for o in T["purchase_orders"] if M[o["material_id"]]["category"] == "Electrical"), 2)),
        q("Which active contracts end within the next 90 days?", "contracts", [c["contract_id"] for c in active if "2026-12-01" <= c["end_date"] <= "2027-03-01"]),
        q("Which critical materials used at the Hosur plant have no active contract?", "materials",
          [m["material_id"] for m in T["materials"] if m["criticality"] == "Critical" and m["plant"] == "Hosur" and m["material_id"] not in covered]),
        q("Which vendors have an active contract for a critical material?", "vendors", [c["vendor_id"] for c in active if M[c["material_id"]]["criticality"] == "Critical"]),
        q("Which German vendors have at least one contract scored as not recommended?", "vendors",
          [c["vendor_id"] for c in T["contracts"] if V[c["vendor_id"]]["country"] == "Germany" and SCORE[c["contract_id"]]["label"] == "Not recommended"]),
        q("For which active contracts is the achieved on-time rate more than 20 percentage points below the promised one?", "contracts",
          [c["contract_id"] for c in active if c["contract_id"] in achieved and c["sla_delivery_pct"] - achieved[c["contract_id"]] > 20]),
        q("What percentage of the purchase orders for critical materials had a quality incident?", "number",
          100 * sum(o["quality_incident"] == "Y" for o in critical) / len(critical)),
        q("Which materials have contracts with three or more different vendors?", "materials", [m for m, s in suppliers.items() if len(s) >= 3]),
        q(f"Which other vendors have a contract for a material that {V[busiest]['name']} also has a contract for?", "vendors", shared)]


def text(rng):
    out, used = [], set()
    pairs = [(c, True) for c in FIGURE] + [("audit", True), ("exclusivity", False), ("liability_cap", False), ("late_penalty", False)]
    for i, (clause, has) in enumerate(pairs):
        c = rng.choice([c for c in T["contracts"] if c["contract_id"] not in used and (TERMS[c["contract_id"]][clause] is not None) == has])
        used.add(c["contract_id"])
        name = f"the {V[c['vendor_id']]['name']} contract for {M[c['material_id']]['name']}"
        if i < len(FIGURE):
            q = {"question": f"In {name}, {FIGURE[clause]}?", "answer_type": "number", "gold": TERMS[c["contract_id"]][clause]}
        else:
            q = {"question": f"Does {name} {ASK[clause]}?", "answer_type": "yes_no", "gold": has}
        out.append({**q, "contract_id": c["contract_id"], "clause": clause})
    return out


def both(rng):
    on_time = rate("on_time", "Y", "vendor_id")
    groups = defaultdict(list)
    for c in T["contracts"]:
        v, m, i = V[c["vendor_id"]], M[c["material_id"]], c["contract_id"]
        if c["status"] == "Active":
            groups[f"active contracts for {m['category']} materials"].append(i)
            groups[f"active contracts with vendors in {v['country'].replace('United', 'the United')}"].append(i)
            if on_time.get(c["vendor_id"], 100) < 75:
                groups["active contracts of vendors whose on-time delivery rate is below 75%"].append(i)
        if SCORE[i]["label"] == "Not recommended" and m["criticality"] == "Critical":
            groups["contracts for critical materials scored as not recommended"].append(i)
        if c["end_date"][:4] == "2027":
            groups[f"contracts for {m['criticality'].lower()}-criticality materials that end in 2027"].append(i)
    options = defaultdict(list)
    for name, members in groups.items():
        for clause in CLAUSES:
            hits = [i for i in members if TERMS[i][clause] is not None]
            if 3 <= len(members) <= 8 and 0 < len(hits) < len(members):
                options[name].append((clause, members, hits))
    out, clauses = [], set()
    names = sorted(options)
    rng.shuffle(names)
    names.sort(key=lambda n: "below 75%" not in n and "not recommended" not in n)       # keep the two that need the deepest graph
    for name in names[:8]:
        fresh = [o for o in options[name] if o[0] not in clauses] or options[name]
        clause, members, hits = rng.choice(fresh)
        clauses.add(clause)
        out.append({"question": f"Which {name} {ASK[clause]}?", "answer_type": "contracts", "gold": sorted(hits), "clause": clause, "group": sorted(members)})
    return out


if __name__ == "__main__":
    rng = random.Random(11)
    questions = [{"id": f"{kind}-{i:02d}", "kind": kind, **q} for kind, group in (("facts", facts()), ("text", text(rng)), ("both", both(rng))) for i, q in enumerate(group, 1)]
    (ROOT / "eval/sap_questions.json").write_text(json.dumps(questions, indent=1), encoding="utf-8")
    for q in questions:
        print(q["id"], q["question"], "->", q["gold"], f"of {len(q['group'])}" if "group" in q else "")
