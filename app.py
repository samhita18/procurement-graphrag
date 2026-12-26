"""Streamlit app: ask one path, or run the same question through all four."""
import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
from procrag.llm import DailyLimit, Groq  # noqa: E402
from procrag.paths import Engine  # noqa: E402
from procrag.stores import GraphStore, SqlStore  # noqa: E402
from procrag.vectors import Embedder, Searcher, load_index  # noqa: E402

LABELS = {"sql": "SQL", "graph": "Graph", "vector": "Vector", "hybrid": "Hybrid"}
EXAMPLES = ["Which contracts is International Business Machines Corporation a party to?",
            "Which hosting agreements governed by New York law require a party to carry insurance?",
            "Which contracts with NETGEAR, Inc. require a party to carry insurance?"]

st.set_page_config(page_title="Contract questions", layout="wide")


@st.cache_resource(show_spinner="Loading the contracts and models")
def engine():
    return Engine(Groq(), SqlStore(ROOT / "data/register.sqlite"), GraphStore(), Searcher(load_index(ROOT / "data/index"), Embedder()))


@st.cache_data
def titles():
    return {c["contract_id"]: c["title"] for c in json.loads((ROOT / "data/register.json").read_text(encoding="utf-8"))}


def show(result):
    if result.error:
        st.error(result.error)
        return
    (st.warning if result.abstained else st.write)(result.answer or "No answer.")
    for contract_id in result.contract_ids or []:
        st.markdown(f"- **{contract_id}** {titles().get(contract_id, '')}")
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


st.title("Ask 194 real supplier contracts")
missing = [k for k in ("GROQ_API_KEY", "NEO4J_URI") if not os.getenv(k)]
if missing:
    st.error(f"Missing in .env: {', '.join(missing)}")
    st.stop()

ask, results = st.tabs(["Ask", "Measured results"])
with ask:
    example = st.selectbox("Try an example", EXAMPLES, index=None, placeholder="Pick an example, or type below")
    question = st.text_input("Question", value=example or "")
    paths = st.multiselect("Answer with", Engine.PATHS, default=["hybrid"], format_func=LABELS.get)
    if st.button("Ask", type="primary", disabled=not question or not paths):
        try:
            answers = [engine().ask(p, question) for p in paths]
        except DailyLimit:
            st.error("Groq's free daily limit is used up. Try again tomorrow.")
        else:
            for column, answer in zip(st.columns(len(answers)), answers):
                with column:
                    st.subheader(LABELS[answer.path])
                    show(answer)
with results:
    for name, heading in (("comparison.md", "Right answers by path, 30 questions"),):
        file = ROOT / "results" / name
        st.subheader(heading)
        st.markdown(file.read_text(encoding="utf-8") if file.exists() else "Not run yet: `python eval/compare.py`")
    file = ROOT / "results/retrieval.json"
    if file.exists():
        st.subheader("Is the right clause in the top results?")
        st.dataframe(pd.DataFrame(json.loads(file.read_text(encoding="utf-8"))["setups"]).T)
