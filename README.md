# Procurement GraphRAG: four ways to answer questions about real supplier contracts

Buyers ask two kinds of questions about contracts. *"Which New York hosting agreements do we have?"* needs facts. *"Do they require insurance?"* needs the wording. This project answers both over **194 real supply and service contracts** (1.47 million words), and measures four approaches on the same questions: **SQL, a knowledge graph, vector search, and a hybrid** of graph and vectors.

It rebuilds, on public data and with new code, the kind of system I worked on as an AI intern.

## How it works

```
                        ┌─ SQL      question ─► SQL ────► register tables ──────────────► rows
question ──► LLM ───────┤─ Graph    question ─► Cypher ─► the same facts in Neo4j ─────► rows
                        ├─ Vector   question ─► search all 12,274 passages ─► LLM ──────► answer + quotes
                        └─ Hybrid   question ─► Cypher picks the contracts
                                                └─► search only inside those ─► LLM ───► answer + quotes
```

- **Same facts for SQL and graph.** Parties, dates, type, law and notice period sit in both, so neither has an unfair start. Contract wording is in neither.
- **Checked queries.** Only a single read query runs, on a read-only connection. A failing query goes back to the model with its error, up to 3 attempts.
- **Checked answers.** A quote is kept only if those words are in the passage it cites. A contract ID the model was never shown is dropped. With no evidence, the model is not asked.
- **Search.** MiniLM embeddings in Pinecone, or in a local file without a Pinecone key, then a cross-encoder re-ranks the best 30.

## Does search find the right clause?

300 clauses marked by lawyers, asked for in plain words. A hit means the marked text is in the top results. No LLM is involved.

| Search | Top 1 | Top 3 | Top 5 | Top 8 |
|---|---|---|---|---|
| All contracts | 25.0% | 44.0% | 54.7% | 67.3% |
| All contracts + re-ranking | 29.3% | 51.7% | 66.7% | 74.7% |
| Right contract only | 45.3% | 67.3% | 74.7% | 81.3% |
| **Right contract only + re-ranking** | **52.7%** | **70.7%** | **76.7%** | **84.3%** |

Knowing the contract first helps more than re-ranking. "Right contract only" assumes the graph picked the correct contract.

## How the four paths are scored

30 questions, 10 of each kind: **facts** (the register is enough), **text** (the wording of one contract) and **both** (facts pick the contracts, wording decides). Right answers come from lawyers' labels, and plain code does the scoring, not another LLM. An answer is right only if all of it is right. In "both" questions, listing every contract in the group is always wrong.

SQL and graph cannot answer text questions by design, so an overall total says little. Compare within a kind.

## Run it

Needs Python 3.12, a free [Groq](https://console.groq.com) key and a free [Neo4j Aura](https://neo4j.com/product/auradb/) database.

```bash
pip install -r requirements.txt
cp .env.example .env              # add your keys
python scripts/build_data.py      # downloads the contracts (44 MB) and builds the register
python scripts/load_stores.py     # fills SQLite, Neo4j and the vector index
streamlit run app.py

python eval/retrieval.py          # the table above
python eval/compare.py            # the four paths on 30 questions
```

Tests: `pip install pytest && python -m pytest -q`. They need no keys. CI also starts a real Neo4j and checks that hand-written SQL and Cypher give the same answer as plain Python on all 10 fact questions.

## Limits

- 30 questions show a pattern, not a precise score.
- The facts come from the dataset's labels. A real system would first have to extract them from the contracts.
- The contracts are old public filings from many companies, not one buyer's live contracts, and there are no purchase orders.
- This is a search tool, not legal advice.

## Data

[CUAD v1](https://www.atticusprojectai.org/cuad) by The Atticus Project, licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): 510 public commercial contracts with clauses labelled by lawyers and law students. This repo includes a register and labels derived from the 194 goods and services contracts; the contract texts are downloaded by the script.

## Contact

[LinkedIn](https://linkedin.com/in/harisamhita) · hari.samhita18@gmail.com
