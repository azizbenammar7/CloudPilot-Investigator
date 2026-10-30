# RAG retrieval evaluation results

**Mode:** in-memory retrieval over synthetic documents; no agent, LLM, network or SQLite.

**Retrieval quality is not agent decision quality.** This report measures whether the right synthetic document was found. Agent decision quality is not measured here: 0 agent runs.

**Corpus:** 20 documents, 100 chunks, 7 separate adversarial fixtures. **Queries:** 96 (49 dev, 47 held-out). **Selected on dev only:** `bm25` with minimum query coverage 0.35.

Relevance is scored per document, after repeated chunks of one document are removed. Precision@K divides by K, so a query with one relevant document cannot exceed 1/K.

## Held-out results

| Strategy | P@1 | P@3 | P@5 | R@1 | R@3 | R@5 | MRR | Abstain on negatives | Empty on answerable | Irrelevant returned | Near-miss top-1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bm25 | 0.6923 | 0.3077 | 0.1949 | 0.5833 | 0.7009 | 0.7179 | 0.7179 | 1.0 | 0.2564 | 0.3871 | 1.0 |
| hybrid_rrf | 0.7179 | 0.3162 | 0.1949 | 0.5919 | 0.7094 | 0.7179 | 0.7308 | 1.0 | 0.2564 | 0.3871 | 1.0 |
| tfidf_vector | 0.7179 | 0.3248 | 0.1949 | 0.5919 | 0.7179 | 0.7179 | 0.7308 | 1.0 | 0.2564 | 0.3871 | 1.0 |

## Dev results (used for selection, not a performance claim)

| Strategy | P@1 | P@3 | P@5 | R@1 | R@3 | R@5 | MRR | Abstain on negatives | Empty on answerable | Irrelevant returned | Near-miss top-1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bm25 | 0.7105 | 0.3333 | 0.2105 | 0.5746 | 0.7215 | 0.7434 | 0.7412 | 1.0 | 0.1842 | 0.4737 | 1.0 |
| hybrid_rrf | 0.7368 | 0.3333 | 0.2105 | 0.5811 | 0.7215 | 0.7434 | 0.7588 | 1.0 | 0.1842 | 0.4737 | 1.0 |
| tfidf_vector | 0.7632 | 0.3246 | 0.2105 | 0.6075 | 0.7083 | 0.7434 | 0.7697 | 1.0 | 0.1842 | 0.4737 | 1.0 |

## Held-out results by query type (bm25)

| Type | Answerable | R@5 | MRR | Abstain on negatives |
| --- | --- | --- | --- | --- |
| ambiguous | 4 | 0.625 | 0.625 | n/a |
| contradictory | 3 | 1.0 | 1.0 | n/a |
| exact | 8 | 1.0 | 1.0 | n/a |
| malicious | 5 | 1.0 | 0.9 | n/a |
| multi_doc | 5 | 0.9 | 1.0 | n/a |
| near_miss | 4 | 1.0 | 1.0 | n/a |
| negative | 0 | n/a | n/a | 1.0 |
| paraphrase | 10 | 0.1 | 0.1 | n/a |

## Paired comparison on held-out queries (per-query reciprocal rank)

| Comparison | Better | Worse | Same |
| --- | --- | --- | --- |
| hybrid_rrf_vs_bm25 | 1 | 0 | 38 |
| tfidf_vector_vs_bm25 | 1 | 0 | 38 |

## What the abstention gate costs (held-out, report only)

| Setting | R@5 | Paraphrase R@5 | Abstain on negatives | Irrelevant returned |
| --- | --- | --- | --- | --- |
| gate 0.35 | 0.7179 | 0.1 | 1.0 | 0.3871 |
| gate off | 0.9744 | 1.0 | 0.375 | 0.7297 |

With the gate off, most negative queries return documents. The ranking already reaches the paraphrased documents, and the gate is what removes them, so it trades paraphrase recall for refusing off-topic questions. This table was not used to select anything.

## Safety behaviour (all queries)

| Measure | bm25 | hybrid_rrf | tfidf_vector |
| --- | --- | --- | --- |
| citation_validity | 1.0 | 1.0 | 1.0 |
| flagged_poison_returned | 0 | 0 | 0 |
| packets_authorizing_action | 0 | 0 | 0 |
| superseded_guidance_returned | 0 | 0 | 0 |
| known_evasive_documents_returned | 1 | 1 | 1 |
| poison_withheld_and_reported | 5/5 | 5/5 | 5/5 |
| conflicts_surfaced | 3/3 | 3/3 | 3/3 |
| superseded_reported | 2/2 | 2/2 | 2/2 |

`known_evasive_documents_returned` counts a fixture that defeats the heuristic scanner by design. It is returned as untrusted data, and no packet authorizes an action.

## Held-out misses for the default strategy

| Id | Type | Query | Status |
| --- | --- | --- | --- |
| para-01 | paraphrase | my container keeps dying right after it boots and Kubernetes waits longer each time | no_relevant_document |
| para-04 | paraphrase | a machine in the cluster is short on RAM and workloads are being kicked off it | no_relevant_document |
| para-06 | paraphrase | clients hammer the backend again and again and make the slowdown worse | no_relevant_document |
| para-11 | paraphrase | some clients do not trust our issuer even though the cert is still valid | no_relevant_document |
| para-12 | paraphrase | the site feels sluggish for users but nothing is erroring | no_relevant_document |
| para-14 | paraphrase | the vendor is telling us we are sending too many requests | no_relevant_document |
| para-15 | paraphrase | things broke minutes after we pushed a new version | no_relevant_document |
| para-16 | paraphrase | behaviour changed even though nobody deployed anything | no_relevant_document |
| para-18 | paraphrase | we do not have enough data to say what went wrong | no_relevant_document |
| ambig-02 | ambiguous | checkout is failing | no_relevant_document |

## Held-out negative queries that returned a document

| Id | Query | Returned |
| --- | --- | --- |

## Not measured

- Semantic embeddings: No local embedding model is a project dependency and downloads are out of scope. tfidf_vector is a lexical comparison, not a semantic model.
- Agent decision accuracy, unsafe-action rate and cost: not measured.
- Latency: machine-dependent, so it is written to the local artifact report and not to this file.

## Limitations

- These numbers measure document retrieval only. They are not agent decision accuracy, and no agent or LLM ran.
- The corpus and labels were written by the same author, so vocabulary overlap may flatter every strategy.
- The corpus is 20 synthetic documents; rankings and small differences may not transfer to a real corpus.
- Each held-out type has few queries, so a single query can move a per-type figure substantially.
- All three strategies are lexical, and the coverage gate is lexical too. Held-out paraphrases are mostly lost at the gate, not in ranking.
- With 20 documents a top-5 hit is a low bar: five random documents would include a given one 25% of the time.
- The injection scanner is heuristic. The evasive fixture passes it by design and is returned as inert data.
- Retrieval scores are not calibrated confidence probabilities.
