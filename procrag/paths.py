"""Four ways to answer the same question.

  sql     question -> SQL    -> register tables
  graph   question -> Cypher -> register graph (the same facts)
  vector  question -> contract text
  hybrid  question -> Cypher picks the contracts -> text search inside only those contracts -> answer

Every path returns the same shape, so they can be scored with the same code.
"""
import json
import re
from dataclasses import asdict, dataclass, field

from .guards import check_cypher, check_sql
from .stores import GRAPH_SCHEMA, SQL_SCHEMA

ATTEMPTS = 3
PER_CONTRACT = 3      # text chunks per contract when the graph has narrowed the search
MAX_CONTRACTS = 8    # above this, search the whole filtered set instead of each contract
TOP_K = 8


@dataclass
class Result:
    path: str
    answer: str = ""
    contract_ids: list[str] | None = None
    ids: dict[str, list[str]] = field(default_factory=dict)      # every kind of id in the answer, by column name
    number: float | None = None
    yes_no: bool | None = None
    abstained: bool = False
    query: str = ""
    rows: list[dict] = field(default_factory=list)
    chunks: list[dict] = field(default_factory=list)
    quotes: list[dict] = field(default_factory=list)
    error: str = ""

    def as_dict(self):
        return asdict(self)


QUERY_RULES = """Return only JSON: {"query": "<%(lang)s, or null>", "reason": "<one short sentence>"}
- If the question asks which or list contracts, return a column named contract_id and one named title, one row per contract.
- If it asks how many, return one row with a column named n.
- If the stored fields cannot answer the question, or can only answer part of it, set query to null. Do not guess.
- Read only. One query."""

SQL_SYSTEM = f"You write SQLite queries for a contract register.\n\n{SQL_SCHEMA}\n\n{QUERY_RULES % {'lang': 'SQL'}}"
GRAPH_SYSTEM = f"You write Neo4j 5 Cypher queries for a contract register.\n\n{GRAPH_SCHEMA}\n\n{QUERY_RULES % {'lang': 'Cypher'}}"

PLAN_SYSTEM = f"""You plan how to answer a question about contracts, using a graph of facts and the contract text.

{GRAPH_SCHEMA}

Return only JSON: {{"query": "<Cypher or null>", "text_search": "<what to look for in the wording, or null>"}}
- query: finds the contracts the question is about. Return contract_id and title, one row per contract. For "how many" about stored facts only, return one row with a column n. Null only when no stored fact narrows the question.
- text_search: a short phrase in contract language for the clause to look for, e.g. "limitation of liability, maximum aggregate liability". Null when the stored facts alone answer the question.
- Never put a condition about wording in the Cypher. Read only. One query."""

ANSWER_SYSTEM = """You answer a question about contracts from the evidence given. Use nothing else.
Return only JSON:
{"answer": "<1 to 3 sentences>", "yes_no": true|false|null, "contract_ids": ["C001"]|null, "number": 3|null,
 "quotes": [{"contract_id": "C001", "text": "<exact words copied from the evidence, under 40 words>"}], "enough_evidence": true|false}
- yes_no only for a yes/no question, contract_ids only when asked which contracts, number only when asked how many.
- contract_ids: include a contract only if its own text or facts show that it fits every part of the question.
- If the evidence does not settle the question, set enough_evidence to false."""


@dataclass(frozen=True)
class Domain:
    """What changes from one dataset to another: the prompts, and which rows point at which contracts."""
    sql: str
    graph: str
    plan: str
    answer: str
    keys: tuple = ("contract_id",)          # id columns an answer may consist of
    contracts_of: object = None             # rows -> contract ids to search in
    careful: bool = False                   # check an empty result again, and tell the model what the query already settled


CONTRACTS = Domain(SQL_SYSTEM, GRAPH_SYSTEM, PLAN_SYSTEM, ANSWER_SYSTEM)


def structured(path: str, question: str, llm, store, domain: Domain = CONTRACTS) -> Result:
    """sql and graph: the rows are the answer, so no second model call can change them."""
    system, check = (domain.sql, check_sql) if path == "sql" else (domain.graph, check_cypher)
    result = Result(path)
    query, rows, reason, result.error = _run_query(system, question, llm, store, check)
    result.query, result.rows = query or "", rows
    if result.error:
        return result
    if query is None:
        result.abstained, result.answer = True, f"The register cannot answer this. {reason}".strip()
        return result
    if rows and "n" in rows[0] and len(rows) == 1:
        result.number = rows[0]["n"]
        result.answer = str(rows[0]["n"])
    else:
        _take_rows(result, domain)
    return result


def _take_rows(result: Result, domain: Domain) -> None:
    """The database's own rows are the answer."""
    rows = result.rows
    result.contract_ids = _ids(rows)
    for key in domain.keys:                                  # a dataset can also answer with vendors or materials
        if found := sorted({str(r[key]) for r in rows if r.get(key)}):
            result.ids[key] = found
    kinds = {"contract_id": "contracts", "vendor_id": "vendors", "material_id": "materials"}
    main = next((k for k in (rows[0] if rows else []) if k in domain.keys), "contract_id")
    if result.ids.get(main):
        result.answer = f"{len(result.ids[main])} {kinds[main]} found."
    elif rows and domain is not CONTRACTS:
        result.answer = f"{len(rows)} rows found."            # e.g. a total for each category
    else:
        result.answer = "No matching contracts."


def vector(question: str, llm, searcher, domain: Domain = CONTRACTS) -> Result:
    result = Result("vector", chunks=searcher.search(question, TOP_K))
    return _answer(question, result, llm, domain)


def hybrid(question: str, llm, store, searcher, domain: Domain = CONTRACTS) -> Result:
    result = Result("hybrid")
    query, rows, plan, error = _run_query(domain.plan, question, llm, store, check_cypher, whole_reply=True)
    if domain.careful and query and not rows and not error:
        again = f"{question}\n\nThis query ran but returned nothing.\nQuery: {query}\nIf a condition or a path in it is wrong, return a corrected one. If it is right, return it unchanged."
        query, rows, plan, error = _run_query(domain.plan, again, llm, store, check_cypher, whole_reply=True)
    result.query, result.rows = query or "", rows
    looking_for = (plan or {}).get("text_search")
    ids = (domain.contracts_of or _ids)(rows) if query else None
    if error:
        ids, result.rows, looking_for = None, [], looking_for or question   # fall back to plain text search
    if query and not rows and not error:
        result.contract_ids, result.answer = [], "No contracts match those facts."
        return result
    if looking_for or not query:
        text = f"{question} {looking_for or ''}".strip()
        if ids and len(ids) <= MAX_CONTRACTS:
            for contract_id in ids:
                result.chunks += searcher.search(looking_for or question, max(PER_CONTRACT, TOP_K // len(ids)), [contract_id])
        else:
            result.chunks = searcher.search(text, TOP_K, ids or None)
    elif rows and len(rows) == 1 and "n" in rows[0]:
        result.number, result.answer = rows[0]["n"], str(rows[0]["n"])
        return result
    elif ids or any(r.get(k) for r in rows for k in domain.keys):
        # facts alone answer it: keep the database's list, as the graph path does
        _take_rows(result, domain)
        return result
    return _answer(question, result, llm, domain)


def _run_query(system, question, llm, store, check, whole_reply=False):
    """Returns (query, rows, reason or full reply, error). A failing query goes back to the model with its error."""
    prompt, reply, query = question, {}, None
    error = ""
    for _ in range(ATTEMPTS):
        try:
            reply = llm.json(system, prompt)
            query = (reply.get("query") or "").strip() or None
            if query is None:
                return None, [], reply if whole_reply else str(reply.get("reason") or ""), ""
            query = check(query)
            return query, store.query(query), reply if whole_reply else "", ""
        except (RuntimeError, KeyError) as e:
            raise e
        except Exception as e:
            error = str(e)[:400]
            prompt = f"{question}\n\nYour last query failed.\nQuery: {query}\nError: {error}\nReturn a corrected one."
    return query, [], reply if whole_reply else "", f"No working query after {ATTEMPTS} attempts: {error}"


def _answer(question: str, result: Result, llm, domain: Domain = CONTRACTS) -> Result:
    if not result.rows and not result.chunks:
        result.abstained, result.answer = True, "Nothing relevant was found."
        return result
    parts = []
    if result.rows:
        parts.append("Facts from the register:\n" + json.dumps(result.rows[:40], ensure_ascii=False, default=str))
    if domain.careful and result.rows and result.query:
        parts.append("These facts came from the query below, so every condition in it is already met by them. Decide only what is left.\n" + result.query)
    if result.chunks:
        parts.append("Contract text:\n" + "\n\n".join(f"[{c['contract_id']}] {c['title']}\n{c['text']}" for c in result.chunks))
    try:
        reply = llm.json(domain.answer, f"Question: {question}\n\n" + "\n\n".join(parts))
    except ValueError as e:
        result.error = str(e)
        return result
    known = {c["contract_id"] for c in result.chunks} | set(_ids(result.rows))
    result.answer = str(reply.get("answer") or "")
    result.abstained = reply.get("enough_evidence") is False
    if isinstance(reply.get("yes_no"), bool):
        result.yes_no = reply["yes_no"]
    if isinstance(reply.get("number"), (int, float)) and not isinstance(reply.get("number"), bool):
        result.number = reply["number"]
    if isinstance(reply.get("contract_ids"), list):
        result.contract_ids = sorted({str(i) for i in reply["contract_ids"]} & known)   # an ID it was never shown is dropped
        result.ids["contract_id"] = result.contract_ids
    for key in domain.keys[1:]:
        shown = {str(r[key]) for r in result.rows if r.get(key)} | {str(c[key]) for c in result.chunks if c.get(key)}
        if isinstance(reply.get(key + "s"), list):
            result.ids[key] = sorted({str(i) for i in reply[key + "s"]} & shown)
    result.quotes = [q for q in reply.get("quotes") or [] if isinstance(q, dict) and quote_is_real(q, result.chunks)]
    return result


def quote_is_real(quote: dict, chunks: list[dict]) -> bool:
    """The words must stand in one passage of the cited contract. Where the model shortened a quote with "...",
    every piece must be there, in the same order."""
    squash = lambda s: " ".join(str(s).lower().split())  # noqa: E731
    pieces = [p.strip() for p in re.split(r"\.{3,}|\u2026|(?:\. ){2,}\.", squash(quote.get("text") or "")) if p.strip()]
    if not pieces or max(map(len, pieces)) <= 10:
        return False
    for chunk in chunks:
        if chunk["contract_id"] != quote.get("contract_id"):
            continue
        text, at = squash(chunk["text"]), 0
        for piece in pieces:
            at = text.find(piece, at)
            if at < 0:
                break
            at += len(piece)
        else:
            return True
    return False


def _ids(rows: list[dict]) -> list[str]:
    return sorted({str(r["contract_id"]) for r in rows if r.get("contract_id")})


class Engine:
    """All four paths behind one call."""
    PATHS = ["sql", "graph", "vector", "hybrid"]

    def __init__(self, llm, sql, graph, searcher, domain: Domain = CONTRACTS):
        self.llm, self.sql, self.graph, self.searcher, self.domain = llm, sql, graph, searcher, domain

    def ask(self, path: str, question: str) -> Result:
        if path == "sql":
            return structured("sql", question, self.llm, self.sql, self.domain)
        if path == "graph":
            return structured("graph", question, self.llm, self.graph, self.domain)
        if path == "vector":
            return vector(question, self.llm, self.searcher, self.domain)
        return hybrid(question, self.llm, self.graph, self.searcher, self.domain)
