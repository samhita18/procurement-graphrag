"""The four paths on the generated SAP procurement data (vendors, materials, contracts, orders, scores)."""
from dataclasses import replace

from .paths import ANSWER_SYSTEM, Domain
from .sap_stores import GRAPH_EXAMPLES, GRAPH_SCHEMA, SQL_EXAMPLES, SQL_SCHEMA, contracts_of

RULES = """Return only JSON: {"query": "<%(lang)s, or null>", "reason": "<one short sentence>"}
- If the question asks which vendors, materials or contracts, return their id in a column named vendor_id, material_id or contract_id, and a column name or title. Return one row for each and no other id column.
- If it asks for one figure (how many, how much, what rate), return one row with a column named n. Rates are percentages from 0 to 100.
- If the stored fields cannot answer the question, or can only answer part of it, set query to null. Do not guess.
- Read only. One query."""

PLAN = f"""You plan how to answer a question about procurement, using a graph of facts and the contract text.

{GRAPH_SCHEMA}

{GRAPH_EXAMPLES}

Return only JSON: {{"query": "<Cypher or null>", "text_search": "<what to look for in the wording, or null>"}}
- query: finds the things the question is about, by stored facts only. Return their id as vendor_id, material_id or contract_id, and a name or title. When the wording of contracts matters too, always return contract_id, and vendor_id as well if the question asks for vendors. For one figure about stored facts only, return one row with a column n. Null only when no stored fact narrows the question.
- text_search: a short phrase in contract language for the clause to look for, e.g. "limitation of liability, maximum aggregate liability". Null when the stored facts alone answer the question.
- Never put a condition about wording in the Cypher. Read only. One query."""

ANSWER = ANSWER_SYSTEM.replace('"contract_ids": ["C001"]|null,', '"contract_ids": ["MSA001"]|null, "vendor_ids": ["V001"]|null, "material_ids": ["MAT0001"]|null,') \
    .replace('"C001"', '"MSA001"').replace("contract_ids only when asked which contracts,", "contract_ids, vendor_ids or material_ids only when asked which contracts, vendors or materials,")


def domain(tables: dict[str, list[dict]], careful: bool = True) -> Domain:
    return Domain(sql=f"You write SQLite queries for an SAP procurement database.\n\n{SQL_SCHEMA}\n\n{SQL_EXAMPLES}\n\n{RULES % {'lang': 'SQL'}}",
                  graph=f"You write Neo4j 5 Cypher queries for an SAP procurement graph.\n\n{GRAPH_SCHEMA}\n\n{GRAPH_EXAMPLES}\n\n{RULES % {'lang': 'Cypher'}}",
                  plan=PLAN, answer=ANSWER, keys=("contract_id", "vendor_id", "material_id"),
                  contracts_of=lambda rows: contracts_of(tables, rows), careful=careful)


def first_version(d: Domain) -> Domain:
    """The hybrid as it was measured on the real contracts, without the two fixes. Used to test whether the fixes help."""
    return replace(d, careful=False)
