# Procurement GraphRAG: four ways to answer questions about real supplier contracts

Buyers ask two kinds of questions about contracts. *"Which New York hosting agreements do we have?"* needs facts. *"Do they require insurance?"* needs the wording. This project answers both over **194 real supply and service contracts** (1.47 million words), and measures four approaches on the same questions: **SQL, a knowledge graph, vector search, and a hybrid** of graph and vectors.

**Result: no path is best at everything, and none is reliable alone.** The hybrid answers 17 of 30 questions fully right, SQL, graph and vector search 9 each. It wins because it covers both simple kinds. On questions that truly need facts *and* wording, it gets 2 of 10, no better than plain vector search.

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
- **Checked answers.** A quote is kept only if those words are in the passage it cites; if it was shortened with "...", every piece must be there, in order. A contract ID the model was never shown is dropped. With no evidence, the model is not asked.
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

## Results

Fully right answers, with `gpt-oss-120b` on Groq:

| Path | Facts | Text | Both | All | Wrong | Declined to answer |
|---|---|---|---|---|---|---|
| SQL | **9/10** | 0/10 | 0/10 | 9/30 | 1 | 20 |
| Graph | **9/10** | 0/10 | 0/10 | 9/30 | 3 | 18 |
| Vector | 0/10 | **7/10** | 2/10 | 9/30 | 11 | 10 |
| **Hybrid** | **9/10** | 6/10 | 2/10 | **17/30** | 9 | 4 |

- **Facts: use a database.** SQL and graph tie at 9 of 10. For lookups like these, a graph gives nothing extra over plain tables. Vector search gets none: it sees 8 passages, never the whole register.
- **Text: naming the contract is enough for vector search.** The questions name both companies, so it found the right contract by itself all 10 times. The hybrid has one more step that can fail.
- **Both: the hard case is still open.** See below.
- **The price of answering more:** the hybrid declines least, and 9 of its 26 answers are wrong. SQL is wrong once in 10.

### Why the hybrid fails

| Cause | Questions |
|---|---|
| The query was malformed, so the graph returned nothing and the answer was a confident "no contracts match" | text-07, both-09 |
| The graph picked contracts by date or law, but the model was not told that, so it declined: "the evidence does not indicate which were signed in 1996" | both-07, both-10 |
| Right contracts, but the clause was not found or was misread | text-03, both-02, both-03, both-04, both-06, both-08 |
| Label is debatable, counted as wrong anyway | text-06, text-09 |
| Needs two hops (partners of Cisco, then *their* contracts); every path stopped after one | facts-08 |

The first two are mistakes in my design, and each has a clear fix: treat an empty result as suspicious and check it again, and pass the facts that were matched along with the text. **I have not applied them**, because I found them on these 30 questions and testing on the same ones would prove nothing. They need new questions.

**Quotes.** The model gave 34 quotes and 26 passed the check. The first version accepted only 10: it rejected any quote shortened with "...", even when every word was real. I fixed that after the run and rechecked the saved replies. It changes which quotes are shown, not a single score. Of 17 correct answers about wording, 12 have a confirmed quote; the other 5 had words changed or joined from different places.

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
