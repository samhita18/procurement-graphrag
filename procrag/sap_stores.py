"""The generated SAP procurement data in SQLite and Neo4j: the same facts in both, contract wording in neither."""
import sqlite3
import time
from pathlib import Path

from .stores import GraphStore, SqlStore

TABLES = {
    "vendors": "vendor_id", "sap_vendors": "lifnr", "materials": "material_id", "contracts": "contract_id",
    "purchase_orders": "po_id", "scores": "score_id"}

MEANINGS = """Meaning of the fields:
  Ids look like V001, MAT0001, MSA001, PO000001. Dates are text 'YYYY-MM-DD'. Today is 2026-12-01. All money is in euros.
  country is e.g. 'Germany', 'India', 'Italy', 'Japan', 'United States', 'United Kingdom'. preferred is 'Y' or 'N'.
  category is one of Fasteners, Electrical, Metals, Chemicals, Safety, Electronics, Mechanical, Packaging.
  criticality is Critical, High, Medium or Low. plant is Chennai, Pune or Hosur.
  contract status is Active, Expired or Terminated. A contract covers one material.
  sla_delivery_pct is the on-time rate the contract PROMISES. The rate achieved is not stored: compute it from the purchase orders.
  on_time is 'Y' or 'N'. quality_incident is 'Y' when something was wrong with the goods, else 'N'.
  score is 0 to 100, one per contract. label is Preferred, Acceptable or Not recommended.
  The wording of the contracts is NOT stored here: nothing about late-delivery penalties, liability limits, insurance, audits, warranties, exclusivity or ending a contract early."""

SQL_SCHEMA = f"""SQLite tables:
  vendors(vendor_id, name, country, city, preferred, status, payment_terms_days, currency)
  sap_vendors(lifnr, vendor_id, ktokk, bukrs, zterm, inco1)
  materials(material_id, name, category, criticality, plant, lead_time_days)
  contracts(contract_id, vendor_id, material_id, title, status, start_date, end_date, unit_price_eur, min_order_qty, sla_delivery_pct, renewal_notice_days)
  purchase_orders(po_id, contract_id, vendor_id, material_id, po_date, quantity, total_value_eur, lead_days, on_time, quality_incident)
  scores(score_id, contract_id, vendor_id, material_id, score, delivery_score, quality_score, label)
{MEANINGS}"""

GRAPH_SCHEMA = f"""Neo4j graph:
  (:Vendor {{vendor_id, name, country, city, preferred, status, payment_terms_days, currency}})
  (:SAPVendor {{lifnr, ktokk, bukrs, zterm, inco1}})
  (:Material {{material_id, name, category, criticality, plant, lead_time_days}})
  (:SupplyContract {{contract_id, title, status, start_date, end_date, unit_price_eur, min_order_qty, sla_delivery_pct, renewal_notice_days}})
  (:PurchaseOrder {{po_id, po_date, quantity, total_value_eur, lead_days, on_time, quality_incident}})
  (:RecommendationScore {{score_id, score, delivery_score, quality_score, label}})
  (:Vendor)-[:HAS_SAP_RECORD]->(:SAPVendor)
  (:Vendor)-[:HAS_CONTRACT]->(:SupplyContract)-[:COVERS]->(:Material)
  (:Vendor)-[:FULFILLED]->(:PurchaseOrder)-[:FOR_MATERIAL]->(:Material)
  (:PurchaseOrder)-[:UNDER_CONTRACT]->(:SupplyContract)
  (:RecommendationScore)-[:SCORED_FOR]->(:SupplyContract), (:RecommendationScore)-[:SCORED_VENDOR]->(:Vendor), (:RecommendationScore)-[:SCORED_MATERIAL]->(:Material)
{MEANINGS}"""

# worked examples of the patterns models most often get wrong; none of them is an evaluation question
SQL_EXAMPLES = """Examples:
Q: Which vendors have the lowest quality incident rate? Give the best 5.
SELECT v.vendor_id, v.name, 100.0 * SUM(p.quality_incident = 'Y') / COUNT(*) AS rate FROM vendors v JOIN purchase_orders p USING (vendor_id) GROUP BY v.vendor_id ORDER BY rate LIMIT 5
Q: Which materials have never been ordered?
SELECT m.material_id, m.name FROM materials m LEFT JOIN purchase_orders p USING (material_id) WHERE p.po_id IS NULL"""
GRAPH_EXAMPLES = """Examples:
Q: Which vendors have the lowest quality incident rate? Give the best 5.
MATCH (v:Vendor)-[:FULFILLED]->(p:PurchaseOrder) WITH v, count(p) AS total, sum(CASE WHEN p.quality_incident = 'Y' THEN 1 ELSE 0 END) AS bad RETURN v.vendor_id AS vendor_id, v.name AS name, 100.0 * bad / total AS rate ORDER BY rate LIMIT 5
Q: Which materials have never been ordered?
MATCH (m:Material) WHERE NOT EXISTS { (:PurchaseOrder)-[:FOR_MATERIAL]->(m) } RETURN m.material_id AS material_id, m.name AS name"""


class SapSqlStore(SqlStore):
    def load(self, tables: dict[str, list[dict]]) -> None:
        self.path.unlink(missing_ok=True)
        db = sqlite3.connect(self.path)
        with db:
            for table, key in TABLES.items():
                columns = list(tables[table][0])
                db.execute(f"CREATE TABLE {table}({', '.join(c + (' PRIMARY KEY' if c == key else '') for c in columns)})")
                db.executemany(f"INSERT INTO {table} VALUES({', '.join('?' * len(columns))})", [list(r.values()) for r in tables[table]])
            db.execute("CREATE INDEX po_vendor ON purchase_orders(vendor_id)")
            db.execute("CREATE INDEX po_material ON purchase_orders(material_id)")
        db.close()


class SapGraphStore(GraphStore):
    LABELS = {"Vendor": "vendor_id", "SAPVendor": "lifnr", "Material": "material_id", "SupplyContract": "contract_id",
              "PurchaseOrder": "po_id", "RecommendationScore": "score_id"}
    NODES = {"Vendor": "vendors", "SAPVendor": "sap_vendors", "Material": "materials", "SupplyContract": "contracts",
             "PurchaseOrder": "purchase_orders", "RecommendationScore": "scores"}
    LINKS = [("Vendor", "HAS_SAP_RECORD", "SAPVendor", "sap_vendors"), ("Vendor", "HAS_CONTRACT", "SupplyContract", "contracts"),
             ("SupplyContract", "COVERS", "Material", "contracts"), ("Vendor", "FULFILLED", "PurchaseOrder", "purchase_orders"),
             ("PurchaseOrder", "FOR_MATERIAL", "Material", "purchase_orders"), ("PurchaseOrder", "UNDER_CONTRACT", "SupplyContract", "purchase_orders"),
             ("RecommendationScore", "SCORED_FOR", "SupplyContract", "scores"), ("RecommendationScore", "SCORED_VENDOR", "Vendor", "scores"),
             ("RecommendationScore", "SCORED_MATERIAL", "Material", "scores")]
    BATCH = 500                     # about 40 KB a request, so that a slow connection does not time out

    def load(self, tables: dict[str, list[dict]], progress=lambda text: None) -> None:
        """Every step can be repeated without creating anything twice, so a lost connection only costs a retry."""
        for label, key in self.LABELS.items():
            self._write(f"CREATE CONSTRAINT {label.lower()}_key IF NOT EXISTS FOR (n:{label}) REQUIRE n.{key} IS UNIQUE")
            while self._write(f"MATCH (n:{label}) WITH n LIMIT 2000 DETACH DELETE n RETURN count(*) AS n"):
                pass
        for label, table in self.NODES.items():
            key, columns = self.LABELS[label], list(tables[table][0])
            # the ids of other things become relationships, not properties
            foreign = {k for k in self.LABELS.values() if k != key}
            own = [c for c in columns if c not in foreign]
            links = []
            for a, link, b, source in self.LINKS:
                if source == table:
                    ends = ["(n)" if x == label else f"({y}:{x} {{{self.LABELS[x]}: r[{columns.index(self.LABELS[x])}]}})" for x, y in ((a, "a"), (b, "b"))]
                    found = [e for e in ends if e != "(n)"]
                    links.append(f"MATCH {', '.join(found)} MERGE {'(n)' if a == label else '(a)'}-[:{link}]->{'(n)' if b == label else '(b)'} WITH n, r")
            query = (f"UNWIND $rows AS r MERGE (n:{label} {{{key}: r[{columns.index(key)}]}}) SET "
                     + ", ".join(f"n.{c} = r[{columns.index(c)}]" for c in own) + " WITH n, r " + " ".join(links) + " RETURN count(n) AS n")
            rows = [list(r.values()) for r in tables[table]]          # values only: field names would triple the size
            for i in range(0, len(rows), self.BATCH):
                self._write(query, rows=rows[i:i + self.BATCH])
                if len(rows) > self.BATCH:
                    progress(f"{table} {min(i + self.BATCH, len(rows)):,} of {len(rows):,}")

    def _write(self, query: str, **params):
        from neo4j.exceptions import ServiceUnavailable, SessionExpired, TransientError
        for attempt in range(6):
            try:
                with self.driver.session() as s:
                    record = s.run(query, **params).single()
                    return record["n"] if record else 0
            except (ServiceUnavailable, SessionExpired, TransientError):
                if attempt == 5:
                    raise
                time.sleep(2 ** attempt)

    def counts(self) -> tuple[int, int]:
        labels = "|".join(self.LABELS)
        return (self.query(f"MATCH (n:{labels}) RETURN count(n) AS n")[0]["n"],
                self.query(f"MATCH (:{labels})-[r]->() RETURN count(r) AS n")[0]["n"])


def contracts_of(tables: dict[str, list[dict]], rows: list[dict]) -> list[str] | None:
    """The contracts a query result points at: its own contract ids, or all contracts of its vendors or materials."""
    for key in ("contract_id", "vendor_id", "material_id"):
        wanted = {r[key] for r in rows if r.get(key)}
        if wanted:
            return sorted(c["contract_id"] for c in tables["contracts"] if c[key] in wanted)
    return None
