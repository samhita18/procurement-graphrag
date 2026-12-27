"""No downloads, keys or databases needed: a tiny made-up register, a fake model and a fake embedder."""
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "eval")]
from compare import score  # noqa: E402
from procrag import guards  # noqa: E402
from procrag.paths import hybrid, quote_is_real, structured, vector  # noqa: E402
from procrag.register import notice_days, parse_date, parse_parties  # noqa: E402
from procrag.stores import SqlStore  # noqa: E402
from procrag.vectors import LocalIndex, PineconeIndex, Searcher, chunk  # noqa: E402

REGISTER = [
    {"contract_id": f"C00{i}", "title": f"Supply agreement: {a} / Buyer Ltd", "type": "Supply", "kind": "Goods", "agreement_date": "2020-01-01",
     "effective_date": "", "expiration_date": "", "perpetual": 0, "renewal_term": "", "notice_days": None, "governing_law": law,
     "parties": [{"name": a, "role": "Supplier"}, {"name": "Buyer Ltd", "role": ""}]}
    for i, (a, law) in enumerate([("Acme Inc.", "New York"), ("Bolt Corp.", "New York"), ("Cog LLC", "Texas")], 1)]
TEXTS = {"C001": "The supplier shall maintain liability insurance of one million dollars at all times.",
         "C002": "Either party may assign this agreement with written consent of the other party.",
         "C003": "The supplier shall maintain liability insurance of two million dollars at all times."}
VOCAB = ["insurance", "assign", "acme", "bolt", "cog", "supplier"]


def embed(texts):
    m = np.array([[t.lower().count(w) for w in VOCAB] for t in texts], dtype=float) + 1e-6
    return m / np.linalg.norm(m, axis=1, keepdims=True)


@pytest.fixture
def searcher():
    chunks = [c for r in REGISTER for c in chunk(r["contract_id"], r["title"], TEXTS[r["contract_id"]])]
    return Searcher(LocalIndex(embed([c["title"] + c["text"] for c in chunks]), chunks), embed, rerank=False)


@pytest.fixture
def sql(tmp_path):
    store = SqlStore(tmp_path / "register.sqlite")
    store.load(REGISTER)
    return store


class Model:
    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def json(self, system, user):
        self.prompts.append(user)
        return self.replies.pop(0)


class FakeGraph:
    def __init__(self, rows):
        self.rows, self.queries = rows, []

    def query(self, cypher):
        self.queries.append(cypher)
        return self.rows


NY = [{"contract_id": "C001", "title": "a"}, {"contract_id": "C002", "title": "b"}]


# ---------------------------------------------------------------- register

@pytest.mark.parametrize("raw, names", [
    ('Acme, Inc. ("Supplier"); Bolt LLC ("Bolt", "Buyer")', [("Acme, Inc.", "Supplier"), ("Bolt LLC", "Buyer")]),
    ('Acme, Inc. and Bolt, Inc. (collectively "AB"); Cog Ltd ("Cog")', [("Acme, Inc.", ""), ("Bolt, Inc.", ""), ("Cog Ltd", "")]),
    ('Smith and Sons Ltd ("Smith"); individually as "Party" and collectively as the "Parties"', [("Smith and Sons Ltd", "")]),
    ('Acme Inc ("Acme"); ACME, INC. ("Acme")', [("Acme Inc", "")]),
])
def test_parties(raw, names):
    assert parse_parties(raw) == names


def test_dates_and_notice():
    assert [parse_date(d) for d in ("5/8/14", "10/1/99", "2/30/20", "[]/[]/2021", "31/01/2025", "")] == ["2014-05-08", "1999-10-01", "", "", "", ""]
    assert [notice_days(t) for t in ("30 days", "6 months", "Three (3) months", "")] == [30, 180, None, None] or notice_days("three months") == 90


# ---------------------------------------------------------------- guards

@pytest.mark.parametrize("bad", ["DROP TABLE contracts", "SELECT 1; SELECT 2", "WITH x AS (SELECT 1) DELETE FROM contracts", "PRAGMA table_info(contracts)"])
def test_bad_sql_is_refused(bad):
    with pytest.raises(ValueError):
        guards.check_sql(bad)


@pytest.mark.parametrize("bad", ["MATCH (n) DETACH DELETE n", "MATCH (n) SET n.x=1 RETURN n", "CALL db.labels() YIELD label RETURN label", "MATCH (n)"])
def test_bad_cypher_is_refused(bad):
    with pytest.raises(ValueError):
        guards.check_cypher(bad)


@pytest.mark.parametrize("query, capped", [
    ("SELECT title FROM contracts", True), ("SELECT title FROM contracts LIMIT 5", False),
    ("SELECT title FROM contracts WHERE title = 'no limit; drop'", True),
    ("SELECT title FROM (SELECT title FROM contracts LIMIT 5) t WHERE 1", True),
])
def test_sql_limit(sql, query, capped):
    checked = guards.check_sql(query)
    assert checked.endswith("LIMIT 200") is capped
    sqlite3.connect(sql.path).execute(checked)


def test_the_sqlite_file_is_opened_read_only(sql, monkeypatch):
    monkeypatch.setattr("procrag.stores.check_sql", lambda q: q)   # even if the check were bypassed
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        sql.query("DELETE FROM contracts")


# ---------------------------------------------------------------- search

def test_chunks_cover_the_whole_text_and_point_back_to_it():
    text = " ".join(f"w{i}" for i in range(400))
    chunks = chunk("C1", "t", text)
    assert all(text[c["start"]:c["end"]] == c["text"] for c in chunks)
    assert {w for c in chunks for w in c["text"].split()} == set(text.split())


def test_search_can_be_limited_to_contracts(searcher):
    assert {h["contract_id"] for h in searcher.search("insurance", 5, ["C002"])} == {"C002"}
    assert searcher.search("insurance", 5, []) == []


def test_pinecone_gives_the_same_answer_as_the_local_index(searcher):
    local = searcher.index

    class FakeIndex:
        def __init__(self):
            self.items = {}

        def upsert(self, vectors):
            self.items |= {v["id"]: v for v in vectors}

        def query(self, vector, top_k, filter=None):
            keep = [v for v in self.items.values() if not filter or v["metadata"]["contract_id"] in filter["contract_id"]["$in"]]
            best = sorted(keep, key=lambda v: -np.dot(v["values"], vector))[:top_k]
            return SimpleNamespace(matches=[SimpleNamespace(id=v["id"], score=np.dot(v["values"], vector)) for v in best])

    class Client:
        index = FakeIndex()

        def has_index(self, name): return True
        def Index(self, name): return self.index

    pinecone = PineconeIndex(local.chunks, "x", Client())
    pinecone.upload(local.vectors)
    q = embed(["insurance cog"])[0]
    for only in (None, ["C001", "C003"]):
        assert [h["id"] for h in pinecone.search(q, 2, only)] == [h["id"] for h in local.search(q, 2, only)]


# ---------------------------------------------------------------- paths

def test_sql_path_answers_from_rows_without_a_second_model_call(sql):
    model = Model({"query": "SELECT contract_id, title FROM contracts WHERE governing_law = 'New York'"})
    assert structured("sql", "?", model, sql).contract_ids == ["C001", "C002"]


def test_a_broken_query_is_sent_back_with_its_error(sql):
    model = Model({"query": "SELECT nope FROM contracts"}, {"query": "SELECT count(*) AS n FROM contracts"})
    assert structured("sql", "How many?", model, sql).number == 3
    assert "no such column: nope" in model.prompts[1]


def test_the_register_says_when_it_cannot_answer(sql):
    assert structured("sql", "Who must be insured?", Model({"query": None, "reason": "wording"}), sql).abstained


def test_hybrid_reads_only_the_contracts_the_graph_picked(searcher):
    model = Model({"query": "MATCH (c:Contract) RETURN c.contract_id AS contract_id, c.title AS title", "text_search": "insurance"},
                  {"answer": "Acme.", "contract_ids": ["C001", "C003"], "enough_evidence": True,
                   "quotes": [{"contract_id": "C001", "text": "maintain liability insurance"}, {"contract_id": "C001", "text": "made up words here"}]})
    result = hybrid("Which New York agreements require insurance?", model, FakeGraph(NY), searcher)
    assert {c["contract_id"] for c in result.chunks} == {"C001", "C002"}
    assert result.contract_ids == ["C001"], "C003 was never shown to the model, so it is dropped"
    assert [q["text"] for q in result.quotes] == ["maintain liability insurance"], "the invented quote is dropped"


def test_hybrid_keeps_the_database_list_for_pure_facts(searcher):
    model = Model({"query": "MATCH (c:Contract) RETURN c.contract_id AS contract_id", "text_search": None})
    assert hybrid("?", model, FakeGraph(NY), searcher).contract_ids == ["C001", "C002"]


def test_hybrid_with_no_matching_contract_stops_there(searcher):
    model = Model({"query": "MATCH (c:Contract) RETURN c.contract_id AS contract_id", "text_search": "insurance"})
    assert hybrid("?", model, FakeGraph([]), searcher).contract_ids == []


def test_no_evidence_means_no_model_call(searcher):
    searcher.search = lambda *a, **k: []
    assert vector("?", Model(), searcher).abstained


def test_a_shortened_quote_needs_every_piece_in_order():
    chunks = [{"contract_id": "C001", "text": "NETGEAR, at its expense, agrees to maintain insurance coverage. The limit is 180 days."},
              {"contract_id": "C001", "text": "Either party may end this agreement."}]
    real = lambda text: quote_is_real({"contract_id": "C001", "text": text}, chunks)  # noqa: E731
    assert real("NETGEAR ... agrees to maintain insurance coverage")
    assert real("agrees to maintain\u2026 The limit is 180 days")
    assert not real("agrees to maintain ... the limit is 90 days"), "a changed number is not a quote"
    assert not real("the limit is 180 days ... agrees to maintain insurance"), "wrong order"
    assert not real("agrees to maintain insurance ... either party may end"), "pieces from two passages"
    assert not real("...") and not real("at ... its")


def test_quotes_must_come_from_the_right_contract():
    chunks = [{"contract_id": "C001", "text": "Supplier shall  maintain\ninsurance."}]
    assert quote_is_real({"contract_id": "C001", "text": "supplier shall maintain insurance"}, chunks)
    assert not quote_is_real({"contract_id": "C002", "text": "supplier shall maintain insurance"}, chunks)


# ---------------------------------------------------------------- scoring and questions

def result(**kw):
    return {"error": "", "abstained": False, "contract_ids": None, "number": None, "yes_no": None, **kw}


def test_scoring():
    many = {"answer_type": "contracts", "gold": ["C001", "C002"]}
    assert score(many, result(contract_ids=["C002", "C001"]))["correct"]
    assert score(many, result(contract_ids=["C001"])) == {"correct": False, "f1": 0.667, "outcome": "wrong"}
    assert score({"answer_type": "yes_no", "gold": False}, result(yes_no=False))["correct"]
    assert not score({"answer_type": "yes_no", "gold": False}, result())["correct"], "silence is not a no"
    assert score(many, result(abstained=True, contract_ids=["C001", "C002"]))["outcome"] == "abstained"


def test_question_set_is_balanced_and_cannot_be_won_by_guessing():
    questions = json.loads((ROOT / "eval/questions.json").read_text(encoding="utf-8"))
    kinds = {k: [q for q in questions if q["kind"] == k] for k in ("facts", "text", "both")}
    assert {k: len(v) for k, v in kinds.items()} == {"facts": 10, "text": 10, "both": 10}
    assert sum(q["gold"] for q in kinds["text"]) == 5
    assert all(0 < len(q["gold"]) < q["group_size"] for q in kinds["both"])
