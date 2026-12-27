"""Streamlit app: ask one path, or run the same question through all four."""
import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
from procrag import graph_view  # noqa: E402
from procrag.llm import DailyLimit, Groq  # noqa: E402
from procrag.paths import Engine  # noqa: E402
from procrag.sap import domain  # noqa: E402
from procrag.sap_stores import SapGraphStore, SapSqlStore  # noqa: E402
from procrag.stores import GraphStore, SqlStore  # noqa: E402
from procrag.vectors import Embedder, Searcher, load_index, load_local  # noqa: E402

LABELS = {"sql": "SQL", "graph": "Graph", "vector": "Vector", "hybrid": "Hybrid"}
EXAMPLES = ["Which contracts is International Business Machines Corporation a party to?",
            "Which hosting agreements governed by New York law require a party to carry insurance?",
            "Which contracts with NETGEAR, Inc. require a party to carry insurance?"]
SAP = ROOT / "data/sap"
SAP_EXAMPLES = ["Which vendors have the lowest on-time delivery rate? Give the worst 5.",
                "What do we spend on each material category?",
                "Which active contracts for Chemicals materials oblige the supplier to carry liability insurance?",
                "Which vendors with a contract for a critical material let us inspect their sites?"]

st.set_page_config(page_title="Contract questions", layout="wide")


@st.cache_resource
def embedder():
    return Embedder()


@st.cache_resource(show_spinner="Loading the contracts and models")
def engine():
    return Engine(Groq(), SqlStore(ROOT / "data/register.sqlite"), GraphStore(), Searcher(load_index(ROOT / "data/index"), embedder()))


@st.cache_resource(show_spinner="Loading the SAP data and models")
def sap_engine():
    return Engine(Groq(), SapSqlStore(SAP / "sap.sqlite"), SapGraphStore(), Searcher(load_local(SAP / "index"), embedder()), domain(sap_tables()))


@st.cache_data
def sap_tables():
    return json.loads((SAP / "tables.json").read_text(encoding="utf-8"))


@st.cache_data
def titles(sap):
    if sap:
        t = sap_tables()
        return {r[k]: r[n] for name, k, n in (("contracts", "contract_id", "title"), ("vendors", "vendor_id", "name"), ("materials", "material_id", "name")) for r in t[name]}
    return {c["contract_id"]: c["title"] for c in json.loads((ROOT / "data/register.json").read_text(encoding="utf-8"))}


def show(result, sap):
    if result.error:
        st.error(result.error)
        return
    if result.abstained:
        st.warning(result.answer or "No answer.")
    else:
        st.write(result.answer or "No answer.")
    if sap and result.rows and result.path in ("sql", "graph"):      # the figures matter here, not only the ids
        st.dataframe(pd.DataFrame(result.rows), hide_index=True)
    else:
        for i in (next(iter(ids for ids in result.ids.values() if ids), []) if sap else result.contract_ids or []):
            st.markdown(f"- **{i}** {titles(sap).get(i, '')}")
    for q in result.quotes:
        st.markdown(f"> {q['text']}\n>\n> {q['contract_id']}")
    if result.query:
        with st.expander("Query"):
            st.code(result.query, language="sql" if result.path == "sql" else "cypher")
            if result.rows:
                st.dataframe(pd.DataFrame(result.rows), hide_index=True)
    if result.chunks:
        with st.expander(f"Contract text read ({len(result.chunks)} passages)"):
            for c in result.chunks:
                st.caption(f"{c['contract_id']} {c['title']}")
                st.text(c["text"])


def ask_tab(get_engine, examples, sap):
    example = st.selectbox("Try an example", examples, index=None, placeholder="Pick an example, or type below")
    question = st.text_input("Question", value=example or "")
    paths = st.multiselect("Answer with", Engine.PATHS, default=["hybrid"], format_func=LABELS.get)
    if st.button("Ask", type="primary", disabled=not question or not paths):
        try:
            answers = [get_engine().ask(p, question) for p in paths]
        except DailyLimit:
            st.error("Groq's free daily limit is used up. Try again tomorrow.")
        else:
            for column, answer in zip(st.columns(len(answers)), answers):
                with column:
                    st.subheader(LABELS[answer.path])
                    show(answer, sap)


def results_tab(name, command, questions):
    file = ROOT / "results" / name
    st.subheader(f"Right answers by path, {questions} questions")
    st.markdown(file.read_text(encoding="utf-8") if file.exists() else f"Not run yet: `{command}`")


def vendor_tab():
    vendors = {v["vendor_id"]: v["name"] for v in sap_tables()["vendors"]}
    vendor = st.selectbox("Vendor", vendors, format_func=lambda v: f"{vendors[v]} ({v})")
    store = sap_engine().graph
    p = graph_view.fetch(store, graph_view.PROFILE, id=vendor)[0]
    st.caption(f"{p['city']}, {p['country']} · {p['status']} · {'preferred' if p['preferred'] == 'Y' else 'not preferred'} · worked out live from {p['orders']:,} purchase orders")
    for column, (label, value) in zip(st.columns(3), [("Delivered on time", "no orders" if p["on_time"] is None else f"{p['on_time']:.1f}%"),
                                                      ("Quality incidents", "no orders" if p["incidents"] is None else f"{p['incidents']:.1f}%"), ("Total spend", f"€{p['spend'] / 1e6:,.1f}M")]):
        column.metric(label, value)
    nodes, edges = graph_view.picture(store, vendor)
    page = graph_view.html(nodes, edges, vendor)
    if hasattr(st, "iframe"):
        st.iframe(page, height=610)
    else:                                       # older Streamlit
        st.components.v1.html(page, height=610)
    contracts = graph_view.fetch(store, graph_view.CONTRACTS, id=vendor)
    if contracts:
        st.dataframe(pd.DataFrame(contracts).rename(columns={"promised": "promised on time %", "achieved": "achieved on time %"}), hide_index=True)
    else:
        st.write("This vendor has no contract.")


missing = [k for k in ("GROQ_API_KEY", "NEO4J_URI") if not os.getenv(k)]
if missing:
    st.error(f"Missing in .env: {', '.join(missing)}")
    st.stop()

data = st.sidebar.radio("Data", ["SAP procurement (generated)", "Real supplier contracts"])
if data.startswith("SAP"):
    st.title("Ask your procurement data")
    st.caption("50 vendors, 200 materials, 150 contracts as PDFs and 25,000 purchase orders. All of it is generated, no real company is behind it.")
    if not (SAP / "index").exists():
        st.error("Run `python scripts/build_sap.py` first.")
        st.stop()
    ask, vendor, results = st.tabs(["Ask", "Vendors and graph", "Measured results"])
    with ask:
        ask_tab(sap_engine, SAP_EXAMPLES, True)
    with vendor:
        vendor_tab()
    with results:
        results_tab("sap_comparison.md", "python eval/compare_sap.py", 26)
else:
    st.title("Ask 194 real supplier contracts")
    ask, results = st.tabs(["Ask", "Measured results"])
    with ask:
        ask_tab(engine, EXAMPLES, False)
    with results:
        results_tab("comparison.md", "python eval/compare.py", 30)
        file = ROOT / "results/retrieval.json"
        if file.exists():
            st.subheader("Is the right clause in the top results?")
            st.dataframe(pd.DataFrame(json.loads(file.read_text(encoding="utf-8"))["setups"]).T)
