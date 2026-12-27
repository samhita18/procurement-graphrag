"""Generates the SAP-style data, writes one PDF per contract, and fills SQLite, Neo4j and the vector index."""
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")
from procrag.sap_data import contract_text, generate, read_pdf, write_pdf  # noqa: E402
from procrag.sap_stores import SapGraphStore, SapSqlStore  # noqa: E402
from procrag.vectors import Embedder, chunk, embed_text, save_index  # noqa: E402

if __name__ == "__main__":
    folder = ROOT / "data" / "sap"
    (folder / "contracts").mkdir(parents=True, exist_ok=True)
    tables = generate()
    (folder / "tables.json").write_text(json.dumps(tables), encoding="utf-8")
    print("Generated", ", ".join(f"{len(v):,} {k}" for k, v in tables.items() if k != "terms"))

    vendors = {v["vendor_id"]: v for v in tables["vendors"]}
    materials = {m["material_id"]: m for m in tables["materials"]}
    for contract, terms in zip(tables["contracts"], tables["terms"]):
        write_pdf(folder / "contracts" / f"{contract['contract_id']}.pdf",
                  contract_text(contract, terms, vendors[contract["vendor_id"]], materials[contract["material_id"]]))
    print("PDFs      ", len(tables["contracts"]), "contracts")

    SapSqlStore(folder / "sap.sqlite").load(tables)
    print("SQLite    filled")
    if os.getenv("NEO4J_URI"):
        graph = SapGraphStore()
        graph.load(tables, progress=lambda text: print(f"\rNeo4j     {text}   ", end="", flush=True))
        print("\rNeo4j    ", "{:,} nodes, {:,} relationships          ".format(*graph.counts()))
        graph.close()
    else:
        print("Neo4j     skipped: NEO4J_URI is not set")

    if "--no-vectors" not in sys.argv:
        chunks = []
        for c in tables["contracts"]:                    # read back from the PDF, as a real pipeline would
            for piece in chunk(c["contract_id"], c["title"], read_pdf(folder / "contracts" / f"{c['contract_id']}.pdf")):
                chunks.append({**piece, "vendor_id": c["vendor_id"], "material_id": c["material_id"]})
        save_index(folder / "index", Embedder()([embed_text(c) for c in chunks]), chunks)
        print("Vectors  ", len(chunks), "passages from the PDFs")
