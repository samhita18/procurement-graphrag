"""The two structured stores. Both hold exactly the same register, so SQL and graph are compared on equal terms."""
import os
import sqlite3
from pathlib import Path

from .guards import check_cypher, check_sql

FIELDS = ["contract_id", "title", "type", "kind", "agreement_date", "effective_date", "expiration_date", "perpetual",
          "renewal_term", "notice_days", "governing_law"]

MEANINGS = """Meaning of the fields:
  type is one of Supply, Manufacturing, Distributor, Reseller (kind Goods) or Service, Maintenance, Outsourcing, Transportation, Hosting, Consulting (kind Services).
  Dates are text 'YYYY-MM-DD', or null when unknown. perpetual is 1 when the contract has no end date by design.
  notice_days is the notice needed to stop an automatic renewal. governing_law is a US state or a country, e.g. 'New York', 'Ontario, Canada'.
  A contract can have more than two companies. Company names are stored as written, e.g. 'ScanSource, Inc.': match them with a case-insensitive "contains".
  The wording of the contracts is NOT stored here: nothing about liability caps, insurance, audits, exclusivity or other clauses."""

SQL_SCHEMA = f"""SQLite tables:
  contracts(contract_id, title, type, kind, agreement_date, effective_date, expiration_date, perpetual, renewal_term, notice_days, governing_law)
  companies(company_id, name)
  contract_parties(contract_id, company_id, role)
{MEANINGS}"""

GRAPH_SCHEMA = f"""Neo4j graph:
  (:Company {{name}})-[:PARTY_TO {{role}}]->(:Contract {{contract_id, title, agreement_date, effective_date, expiration_date, perpetual, renewal_term, notice_days}})
  (:Contract)-[:OF_TYPE]->(:ContractType {{name, kind}})
  (:Contract)-[:GOVERNED_BY]->(:Jurisdiction {{name}})
{MEANINGS}
  type and kind are ContractType.name and ContractType.kind; governing_law is Jurisdiction.name."""


class SqlStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self, register: list[dict]) -> None:
        self.path.unlink(missing_ok=True)
        with sqlite3.connect(self.path) as db:
            db.executescript(f"""
                CREATE TABLE contracts({", ".join(f + (" PRIMARY KEY" if f == "contract_id" else "") for f in FIELDS)});
                CREATE TABLE companies(company_id INTEGER PRIMARY KEY, name TEXT UNIQUE);
                CREATE TABLE contract_parties(contract_id REFERENCES contracts, company_id REFERENCES companies, role TEXT);
            """)
            for c in register:
                # an empty value means "unknown", which is NULL, not an empty string
                db.execute(f"INSERT INTO contracts VALUES({','.join('?' * len(FIELDS))})",
                           [c[f] if c[f] != "" else None for f in FIELDS])
                for party in c["parties"]:
                    db.execute("INSERT OR IGNORE INTO companies(name) VALUES(?)", [party["name"]])
                    db.execute("INSERT INTO contract_parties SELECT ?, company_id, ? FROM companies WHERE name = ?",
                               [c["contract_id"], party["role"] or None, party["name"]])
        db.close()

    def query(self, sql: str) -> list[dict]:
        db = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(check_sql(sql))]
        finally:
            db.close()


class GraphStore:
    LABELS = ["Contract", "Company", "ContractType", "Jurisdiction"]

    def __init__(self, uri=None, user=None, password=None):
        from neo4j import GraphDatabase
        self.driver = GraphDatabase.driver(uri or os.environ["NEO4J_URI"],
                                           auth=(user or os.getenv("NEO4J_USERNAME") or os.getenv("NEO4J_USER", "neo4j"), password or os.getenv("NEO4J_PASSWORD", "")),
                                           notifications_min_severity="OFF")     # hints for query authors, not for users

    def close(self):
        self.driver.close()

    def load(self, register: list[dict]) -> None:
        rows = [{k: (v if v != "" else None) for k, v in c.items() if k != "source_file"} for c in register]
        with self.driver.session() as s:
            for label in self.LABELS:   # only this project's labels, so other graphs in the same database are left alone
                s.run(f"MATCH (n:{label}) DETACH DELETE n").consume()
                key = "contract_id" if label == "Contract" else "name"
                s.run(f"CREATE CONSTRAINT {label.lower()}_key IF NOT EXISTS FOR (n:{label}) REQUIRE n.{key} IS UNIQUE").consume()
            s.run("""
                UNWIND $rows AS r
                CREATE (c:Contract {contract_id: r.contract_id, title: r.title, agreement_date: r.agreement_date,
                    effective_date: r.effective_date, expiration_date: r.expiration_date, perpetual: r.perpetual,
                    renewal_term: r.renewal_term, notice_days: r.notice_days})
                MERGE (t:ContractType {name: r.type}) SET t.kind = r.kind
                CREATE (c)-[:OF_TYPE]->(t)
                FOREACH (_ IN CASE WHEN r.governing_law IS NULL THEN [] ELSE [1] END |
                    MERGE (j:Jurisdiction {name: r.governing_law}) CREATE (c)-[:GOVERNED_BY]->(j))
                FOREACH (p IN r.parties |
                    MERGE (co:Company {name: p.name})
                    CREATE (co)-[:PARTY_TO {role: CASE p.role WHEN '' THEN null ELSE p.role END}]->(c))
            """, rows=rows).consume()

    def query(self, cypher: str) -> list[dict]:
        from neo4j import READ_ACCESS
        cypher = check_cypher(cypher)
        with self.driver.session(default_access_mode=READ_ACCESS) as s:
            return s.execute_read(lambda tx: [r.data() for r in tx.run(cypher)])
