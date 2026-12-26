"""Hand-written queries on the real register. SQL, Neo4j and plain Python must all give the same answers.

Needs scripts/build_data.py first. The Neo4j half runs when NEO4J_TEST_URI is set.
"""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from procrag.stores import GraphStore, SqlStore  # noqa: E402

QUESTIONS = {q["id"]: q for q in json.loads((ROOT / "eval/questions.json").read_text(encoding="utf-8"))}

SQL = {
    "facts-01": "SELECT count(*) AS n FROM contracts WHERE type = 'Distributor' AND governing_law = 'New York'",
    "facts-02": """SELECT DISTINCT contract_id FROM contract_parties JOIN companies USING (company_id)
                   WHERE name = 'International Business Machines Corporation'""",
    "facts-03": "SELECT contract_id FROM contracts WHERE kind = 'Services' AND expiration_date LIKE '2005%'",
    "facts-04": "SELECT count(*) AS n FROM contracts WHERE notice_days > 60",
    "facts-05": "SELECT count(*) AS n FROM contracts WHERE type IN ('Supply', 'Manufacturing') AND agreement_date >= '2015'",
    "facts-06": "SELECT contract_id FROM contracts WHERE type = 'Hosting' AND perpetual = 1",
    "facts-07": """SELECT p.contract_id FROM contract_parties p JOIN companies c USING (company_id) WHERE c.name LIKE '%ScanSource%'
                   INTERSECT SELECT p.contract_id FROM contract_parties p JOIN companies c USING (company_id) WHERE c.name LIKE '%Cisco%'""",
    "facts-08": """WITH own AS (SELECT contract_id FROM contract_parties JOIN companies USING (company_id) WHERE name = 'Cisco Systems, Inc.')
                   SELECT DISTINCT p.contract_id FROM contract_parties p WHERE p.company_id IN (
                       SELECT company_id FROM contract_parties JOIN companies USING (company_id)
                       WHERE contract_id IN (SELECT contract_id FROM own) AND name <> 'Cisco Systems, Inc.')""",
    "facts-09": "SELECT count(*) AS n FROM (SELECT company_id FROM contract_parties GROUP BY company_id HAVING count(DISTINCT contract_id) > 1)",
    "facts-10": "SELECT contract_id FROM contracts WHERE governing_law = 'California' AND expiration_date > '2010-01-01'",
}
CYPHER = {
    "facts-01": "MATCH (:ContractType {name: 'Distributor'})<-[:OF_TYPE]-(c:Contract)-[:GOVERNED_BY]->(:Jurisdiction {name: 'New York'}) RETURN count(c) AS n",
    "facts-02": "MATCH (:Company {name: 'International Business Machines Corporation'})-[:PARTY_TO]->(c:Contract) RETURN DISTINCT c.contract_id AS contract_id",
    "facts-03": "MATCH (c:Contract)-[:OF_TYPE]->(:ContractType {kind: 'Services'}) WHERE c.expiration_date STARTS WITH '2005' RETURN c.contract_id AS contract_id",
    "facts-04": "MATCH (c:Contract) WHERE c.notice_days > 60 RETURN count(c) AS n",
    "facts-05": "MATCH (c:Contract)-[:OF_TYPE]->(t:ContractType) WHERE t.name IN ['Supply', 'Manufacturing'] AND c.agreement_date >= '2015' RETURN count(c) AS n",
    "facts-06": "MATCH (c:Contract {perpetual: 1})-[:OF_TYPE]->(:ContractType {name: 'Hosting'}) RETURN c.contract_id AS contract_id",
    "facts-07": """MATCH (a:Company)-[:PARTY_TO]->(c:Contract)<-[:PARTY_TO]-(b:Company)
                   WHERE a.name CONTAINS 'ScanSource' AND b.name CONTAINS 'Cisco' RETURN DISTINCT c.contract_id AS contract_id""",
    "facts-08": """MATCH (:Company {name: 'Cisco Systems, Inc.'})-[:PARTY_TO]->(:Contract)<-[:PARTY_TO]-(partner:Company)
                   MATCH (partner)-[:PARTY_TO]->(c:Contract) RETURN DISTINCT c.contract_id AS contract_id""",
    "facts-09": "MATCH (co:Company)-[:PARTY_TO]->(c:Contract) WITH co, count(DISTINCT c) AS k WHERE k > 1 RETURN count(co) AS n",
    "facts-10": "MATCH (c:Contract)-[:GOVERNED_BY]->(:Jurisdiction {name: 'California'}) WHERE c.expiration_date > '2010-01-01' RETURN c.contract_id AS contract_id",
}


def value(rows):
    return rows[0]["n"] if rows and "n" in rows[0] else sorted(r["contract_id"] for r in rows)


@pytest.fixture(scope="module")
def register():
    return json.loads((ROOT / "data/register.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def sql(tmp_path_factory, register):
    store = SqlStore(tmp_path_factory.mktemp("db") / "r.sqlite")
    store.load(register)
    return store


@pytest.fixture(scope="module")
def graph(register):
    if not os.getenv("NEO4J_TEST_URI"):
        pytest.skip("set NEO4J_TEST_URI to run on a real Neo4j")
    store = GraphStore(os.environ["NEO4J_TEST_URI"])
    store.load(register)
    yield store
    store.close()


@pytest.mark.parametrize("qid", SQL)
def test_sql(sql, qid):
    assert value(sql.query(SQL[qid])) == QUESTIONS[qid]["gold"]


@pytest.mark.parametrize("qid", CYPHER)
def test_graph(graph, qid):
    assert value(graph.query(CYPHER[qid])) == QUESTIONS[qid]["gold"]


def test_graph_refuses_writes(graph, monkeypatch):
    from neo4j.exceptions import Neo4jError
    monkeypatch.setattr("procrag.stores.check_cypher", lambda q: q)   # even if the check were bypassed
    with pytest.raises(Neo4jError):
        graph.query("CREATE (n:Nope) RETURN n")


def test_loading_leaves_other_graphs_alone(graph, register):
    with graph.driver.session() as s:
        s.run("CREATE (:SomebodyElse {x: 1})").consume()
        graph.load(register)
        assert s.run("MATCH (n:SomebodyElse) RETURN count(n) AS n").single()["n"] == 1
        s.run("MATCH (n:SomebodyElse) DELETE n").consume()
