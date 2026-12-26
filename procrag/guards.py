"""Checks a generated query before it touches a database. Both databases are also opened read-only."""
import json
import re

MAX_ROWS = 200
QUOTED = re.compile(r"'(?:\\.|''|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`[^`]*`")
CYPHER_WRITES = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|FOREACH|LOAD\s+CSV|CALL)\b", re.I)
SQL_WRITES = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE\s+INTO|ATTACH|DETACH|PRAGMA|VACUUM)\b", re.I)


def _single_statement(query: str) -> str:
    query = query.strip().rstrip(";").strip()
    if ";" in QUOTED.sub("''", query):
        raise ValueError("Only one query at a time is allowed")
    return query


def _mask(query: str) -> str:
    """Blanks out quoted text but keeps every position the same."""
    return QUOTED.sub(lambda m: "'" + "x" * (len(m.group()) - 2) + "'", query)


def _capped(query: str, final_part: str) -> str:
    return query if re.search(r"\bLIMIT\b", final_part, re.I) else f"{query} LIMIT {MAX_ROWS}"


def check_cypher(query: str) -> str:
    query = _single_statement(query)
    code = QUOTED.sub("''", query)
    if found := CYPHER_WRITES.search(code):
        raise ValueError(f"Only read queries are allowed, but this one uses {found.group().upper()}")
    if not re.search(r"\bRETURN\b", code, re.I):
        raise ValueError("The query has no RETURN")
    # only a LIMIT after the last RETURN caps the result; one inside an earlier WITH does not
    masked = _mask(query)
    return _capped(query, masked[masked.upper().rfind("RETURN"):])


def check_sql(query: str) -> str:
    query = _single_statement(query)
    code = QUOTED.sub("''", query)
    if not re.match(r"\s*(SELECT|WITH)\b", code, re.I):
        raise ValueError("Only SELECT queries are allowed")
    if found := SQL_WRITES.search(code):
        raise ValueError(f"Only read queries are allowed, but this one uses {found.group().upper()}")
    outer = code
    while (inner := re.sub(r"\([^()]*\)", " ", outer)) != outer:   # a LIMIT inside a subquery does not count
        outer = inner
    return _capped(query, outer)


def parse_json(raw: str) -> dict:
    """Reads the JSON object in a model's reply, even with text around it or a stray backslash inside."""
    match = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not match:
        raise ValueError("The model did not return JSON")
    try:
        parsed = json.loads(match.group(), strict=False)
    except json.JSONDecodeError:
        fixed = re.sub(r'\\(["\\/bfnrtu]?)', lambda m: m.group() if m.group(1) else "\\\\", match.group())
        try:
            parsed = json.loads(fixed, strict=False)
        except json.JSONDecodeError as e:
            raise ValueError(f"The model returned broken JSON: {e}") from e
    return parsed
