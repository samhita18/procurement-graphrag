"""The generated SAP data: SQL, Neo4j and plain Python must agree, and the contract wording must match its terms.

The Neo4j half runs when NEO4J_TEST_URI is set. No model or key is needed.
"""
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "eval")]
import compare_sap  # noqa: E402
from procrag.paths import hybrid, structured  # noqa: E402
from procrag.sap import domain, first_version  # noqa: E402
from procrag.sap_data import CLAUSES, contract_text, generate, read_pdf, write_pdf  # noqa: E402
from procrag.sap_stores import SapGraphStore, SapSqlStore, contracts_of  # noqa: E402

QUESTIONS = {q["id"]: q for q in json.loads((ROOT / "eval/sap_questions.json").read_text(encoding="utf-8"))}
RATE = "100.0 * SUM({} = '{}') / COUNT(*)"
SQL = {
    "facts-01": f"SELECT v.vendor_id, v.name FROM vendors v JOIN purchase_orders p USING (vendor_id) GROUP BY v.vendor_id ORDER BY {RATE.format('p.on_time', 'Y')} DESC LIMIT 3",
    "facts-02": "SELECT SUM(total_value_eur) AS n FROM purchase_orders JOIN materials USING (material_id) WHERE category = 'Electrical'",
    "facts-03": "SELECT contract_id FROM contracts WHERE status = 'Active' AND end_date BETWEEN '2026-12-01' AND date('2026-12-01', '+90 days')",
    "facts-04": """SELECT material_id FROM materials WHERE criticality = 'Critical' AND plant = 'Hosur'
                   AND material_id NOT IN (SELECT material_id FROM contracts WHERE status = 'Active')""",
    "facts-05": "SELECT DISTINCT vendor_id FROM contracts c JOIN materials m USING (material_id) WHERE c.status = 'Active' AND m.criticality = 'Critical'",
    "facts-06": "SELECT DISTINCT v.vendor_id FROM vendors v JOIN scores s USING (vendor_id) WHERE v.country = 'Germany' AND s.label = 'Not recommended'",
    "facts-07": f"""SELECT c.contract_id FROM contracts c JOIN purchase_orders p USING (contract_id) WHERE c.status = 'Active'
                    GROUP BY c.contract_id HAVING c.sla_delivery_pct - {RATE.format('p.on_time', 'Y')} > 20""",
    "facts-08": f"SELECT {RATE.format('p.quality_incident', 'Y')} AS n FROM purchase_orders p JOIN materials m USING (material_id) WHERE m.criticality = 'Critical'",
    "facts-09": "SELECT material_id FROM contracts GROUP BY material_id HAVING COUNT(DISTINCT vendor_id) >= 3",
    "facts-10": """SELECT DISTINCT o.vendor_id FROM contracts mine JOIN vendors v ON v.vendor_id = mine.vendor_id JOIN contracts o ON o.material_id = mine.material_id
                   WHERE v.name = 'Mossgarde S.r.l.' AND o.vendor_id <> mine.vendor_id"""}
CYPHER = {
    "facts-01": """MATCH (v:Vendor)-[:FULFILLED]->(p:PurchaseOrder) WITH v, 100.0 * sum(CASE WHEN p.on_time = 'Y' THEN 1 ELSE 0 END) / count(p) AS rate
                   RETURN v.vendor_id AS vendor_id ORDER BY rate DESC LIMIT 3""",
    "facts-02": "MATCH (p:PurchaseOrder)-[:FOR_MATERIAL]->(:Material {category: 'Electrical'}) RETURN sum(p.total_value_eur) AS n",
    "facts-03": """MATCH (c:SupplyContract {status: 'Active'}) WHERE date(c.end_date) >= date('2026-12-01') AND date(c.end_date) <= date('2026-12-01') + duration('P90D')
                   RETURN c.contract_id AS contract_id""",
    "facts-04": """MATCH (m:Material {criticality: 'Critical', plant: 'Hosur'}) WHERE NOT EXISTS { (:SupplyContract {status: 'Active'})-[:COVERS]->(m) }
                   RETURN m.material_id AS material_id""",
    "facts-05": "MATCH (v:Vendor)-[:HAS_CONTRACT]->(:SupplyContract {status: 'Active'})-[:COVERS]->(:Material {criticality: 'Critical'}) RETURN DISTINCT v.vendor_id AS vendor_id",
    "facts-06": "MATCH (v:Vendor {country: 'Germany'})<-[:SCORED_VENDOR]-(:RecommendationScore {label: 'Not recommended'}) RETURN DISTINCT v.vendor_id AS vendor_id",
    "facts-07": """MATCH (c:SupplyContract {status: 'Active'})<-[:UNDER_CONTRACT]-(p:PurchaseOrder)
                   WITH c, 100.0 * sum(CASE WHEN p.on_time = 'Y' THEN 1 ELSE 0 END) / count(p) AS rate WHERE c.sla_delivery_pct - rate > 20 RETURN c.contract_id AS contract_id""",
    "facts-08": """MATCH (p:PurchaseOrder)-[:FOR_MATERIAL]->(:Material {criticality: 'Critical'})
                   RETURN 100.0 * sum(CASE WHEN p.quality_incident = 'Y' THEN 1 ELSE 0 END) / count(p) AS n""",
    "facts-09": "MATCH (v:Vendor)-[:HAS_CONTRACT]->(:SupplyContract)-[:COVERS]->(m:Material) WITH m, count(DISTINCT v) AS k WHERE k >= 3 RETURN m.material_id AS material_id",
    "facts-10": """MATCH (:Vendor {name: 'Mossgarde S.r.l.'})-[:HAS_CONTRACT]->(:SupplyContract)-[:COVERS]->(m:Material)<-[:COVERS]-(:SupplyContract)<-[:HAS_CONTRACT]-(v:Vendor)
                   WHERE v.name <> 'Mossgarde S.r.l.' RETURN DISTINCT v.vendor_id AS vendor_id"""}


@pytest.fixture(scope="module")
def tables():
    return generate()


@pytest.fixture(scope="module")
def sql(tmp_path_factory, tables):
    store = SapSqlStore(tmp_path_factory.mktemp("sap") / "sap.sqlite")
    store.load(tables)
    return store


@pytest.fixture(scope="module")
def graph(tables):
    if not os.getenv("NEO4J_TEST_URI"):
        pytest.skip("set NEO4J_TEST_URI to run on a real Neo4j")
    store = SapGraphStore(os.environ["NEO4J_TEST_URI"])
    store.load(tables)
    yield store
    store.close()


class Scripted:
    """A stand-in model that returns prepared replies and remembers what it was asked."""
    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def json(self, system, user):
        self.prompts.append(user)
        return self.replies.pop(0)


class Rows:
    def __init__(self, *results):
        self.results = list(results)

    def query(self, _):
        return self.results.pop(0)


class Passages:
    def __init__(self):
        self.asked = []

    def search(self, question, k=8, contract_ids=None):
        self.asked.append(contract_ids)
        return [{"id": f"{i}-0", "contract_id": i, "vendor_id": "V001", "title": "t", "text": "The Supplier shall maintain insurance cover."} for i in contract_ids or ["MSA001"]]


@pytest.mark.parametrize("qid", SQL)
def test_sql_agrees_with_python(sql, tables, qid):
    result = structured("sql", "?", Scripted({"query": SQL[qid]}), sql, domain(tables)).as_dict()
    assert compare_sap.score(QUESTIONS[qid], result) == "correct"


@pytest.mark.parametrize("qid", CYPHER)
def test_graph_agrees_with_python(graph, tables, qid):
    result = structured("graph", "?", Scripted({"query": CYPHER[qid]}), graph, domain(tables)).as_dict()
    assert compare_sap.score(QUESTIONS[qid], result) == "correct"


def test_graph_has_everything_and_can_be_loaded_twice(graph, tables):
    assert graph.counts() == (25_600, 75_800)
    graph.load(tables)
    assert graph.counts() == (25_600, 75_800)


def test_a_lost_connection_is_retried_without_doubling_anything(graph, monkeypatch):
    from neo4j.exceptions import SessionExpired
    real, calls = graph.driver.session, []

    class Drops:                                        # the write reaches the database, the reply is lost
        def __enter__(self):
            self.s = real().__enter__()
            return self

        def __exit__(self, *a):
            self.s.close()

        def run(self, query, **params):
            calls.append(query)
            self.s.run(query, **params).consume()
            raise SessionExpired("lost")

    monkeypatch.setattr("procrag.sap_stores.time.sleep", lambda s: None)
    monkeypatch.setattr(graph.driver, "session", lambda **k: Drops() if len(calls) < 2 else real(**k))
    query = "UNWIND $rows AS r MERGE (n:Material {material_id: r[0]}) RETURN count(n) AS n"
    assert graph._write(query, rows=[["MAT0001"]]) == 1 and len(calls) == 2
    monkeypatch.undo()
    assert graph.counts() == (25_600, 75_800)


def test_the_data_is_the_same_every_time_and_consistent(tables):
    assert generate() == tables
    contracts = {c["contract_id"]: c for c in tables["contracts"]}
    for o in tables["purchase_orders"]:
        c = contracts[o["contract_id"]]
        assert (o["vendor_id"], o["material_id"]) == (c["vendor_id"], c["material_id"]) and c["start_date"] <= o["po_date"] <= c["end_date"]


def test_contract_wording_says_exactly_what_the_terms_say(tables, tmp_path):
    vendors, materials = ({r[k]: r for r in tables[t]} for t, k in (("vendors", "vendor_id"), ("materials", "material_id")))
    marks = {"late_penalty": r"([\d.]+)% of the (?:value of the delayed|price of the goods|order price)", "liability_cap": r"([\d]+)% of (?:the fees|the annual|the amounts)",
             "insurance": r"EUR (\d+) million", "termination": r"(?:by|with|of) (\d+) days", "warranty": r"(?:for|within|of) (\d+) months"}
    for c, t in zip(tables["contracts"], tables["terms"]):
        text = contract_text(c, t, vendors[c["vendor_id"]], materials[c["material_id"]])
        for clause, pattern in marks.items():
            assert [float(x) for x in re.findall(pattern, text)] == ([t[clause]] if t[clause] is not None else []), (c["contract_id"], clause)
    write_pdf(tmp_path / "c.pdf", text)
    assert read_pdf(tmp_path / "c.pdf") == " ".join(text.split())


def test_every_question_names_one_contract_and_every_group_has_both_answers(tables):
    names = Counter(c["title"] for c in tables["contracts"])
    title = {c["contract_id"]: c["title"] for c in tables["contracts"]}
    for q in QUESTIONS.values():
        if q["kind"] == "text":
            assert names[title[q["contract_id"]]] == 1
        if q["kind"] == "both":
            assert 0 < len(q["gold"]) < len(q["group"]) <= 8 and q["clause"] in CLAUSES


def test_vendors_lead_to_all_their_contracts(tables):
    mine = [c["contract_id"] for c in tables["contracts"] if c["vendor_id"] == "V001"]
    assert contracts_of(tables, [{"vendor_id": "V001"}]) == mine
    assert contracts_of(tables, [{"vendor_id": "V001", "contract_id": mine[0]}]) == mine[:1]
    assert contracts_of(tables, [{"n": 3}]) is None


def test_an_empty_result_is_checked_once_more(tables):
    plan = {"query": "MATCH (c:SupplyContract) RETURN c.contract_id AS contract_id", "text_search": "insurance"}
    answer = {"answer": "MSA002", "contract_ids": ["MSA002"], "quotes": [], "enough_evidence": True}
    model, d = Scripted(plan, plan, answer), domain(tables)
    result = hybrid("Which?", model, Rows([], [{"contract_id": "MSA002"}]), Passages(), d)
    assert result.ids["contract_id"] == ["MSA002"] and "returned nothing" in model.prompts[1]
    result = hybrid("Which?", Scripted(plan), Rows([]), Passages(), first_version(d))
    assert result.contract_ids == [], "the first version took the empty result at face value"


def test_the_model_is_told_what_the_query_already_settled(tables):
    plan = {"query": "MATCH (c:SupplyContract {status: 'Active'}) RETURN c.contract_id AS contract_id", "text_search": "insurance"}
    answer = {"answer": "x", "vendor_ids": ["V001", "V999"], "enough_evidence": True}
    rows = [{"contract_id": "MSA001", "vendor_id": "V001"}]
    new, old, d = Scripted(plan, answer), Scripted(plan, answer), domain(tables)
    result = hybrid("Which vendors?", new, Rows(rows), Passages(), d)
    hybrid("Which vendors?", old, Rows(rows), Passages(), first_version(d))
    assert "already met" in new.prompts[1] and "status: 'Active'" in new.prompts[1] and "already met" not in old.prompts[1]
    assert result.ids["vendor_id"] == ["V001"], "a vendor it was never shown is dropped"


def test_a_table_of_figures_is_an_answer_too(sql, tables):
    query = "SELECT m.category, SUM(p.total_value_eur) AS spend FROM purchase_orders p JOIN materials m USING (material_id) GROUP BY m.category"
    result = structured("sql", "?", Scripted({"query": query}), sql, domain(tables))
    assert result.answer == "8 rows found." and len(result.rows) == 8


def test_scoring():
    number, vendors = {"gold": 200.0, "answer_type": "number"}, {"gold": ["V001"], "answer_type": "vendors"}
    base = {"error": "", "abstained": False, "number": None, "yes_no": None, "ids": {}}
    assert compare_sap.score(number, {**base, "number": 200.9}) == "correct" and compare_sap.score(number, {**base, "number": 202}) == "wrong"
    assert compare_sap.score(vendors, {**base, "ids": {"vendor_id": ["V001"]}}) == "correct"
    assert compare_sap.score(vendors, {**base, "ids": {"vendor_id": ["V001", "V002"]}}) == "wrong"


@pytest.mark.parametrize("answer, figure", [
    ("The buyer may deduct 0.5% of the order price per week for a late delivery.", 0.5),
    ("The supplier must carry a liability cover of EUR 5 million.", 5),
    ("The total value of all purchase orders for Electrical materials is \u20ac188,596,625.95.", 188596625.95),
    ("For Degreaser C15 (MSA109) the notice is 90 days.", 90),
    ("The notice is 30 days, or 90 days after the first year.", None),
    ("The contract does not say.", None),
])
def test_a_figure_is_read_from_the_sentence_only_when_there_is_one(answer, figure):
    assert compare_sap.only_figure(answer) == figure


def test_an_empty_number_field_does_not_hide_a_right_or_wrong_answer():
    question = {"answer_type": "number", "gold": 90}
    reply = {"error": "", "abstained": False, "number": None, "answer": "A written notice of 90 days is needed."}
    assert compare_sap.score(question, reply) == "correct"
    assert compare_sap.score(question, {**reply, "answer": "A written notice of 60 days is needed."}) == "wrong"
    assert compare_sap.score(question, {**reply, "number": 60}) == "wrong", "the field wins when it is filled"
    assert compare_sap.score(question, {**reply, "abstained": True}) == "abstained"
