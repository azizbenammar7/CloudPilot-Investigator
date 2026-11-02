# Phase 7A.2 development results

**BGE is not broken, and it is not the fix on its own.** Its ranking is strong, but no neural gate we tested can tell an answerable paraphrase from a nearby topic. The owner-reviewed synonyms lift end-to-end paraphrase hits from 5 to 13 of 31 at coverage 0.35, with no new refusal errors. About 9 hold once each row loses the entries it alone motivated, so 9 is the fairer estimate. BM25 with coverage 0.35 stays the default, and the synonym strategy is not promoted.

These are development figures on 131 rows, used for tuning. They are not a performance claim. The sealed holdout was not read, decrypted or run. Historical transcripts may hold evaluation material, so **the holdout is treated as potentially contaminated and cannot give independent validation**.

## Owner-reviewed synonyms (lexicon v2)

`evaluation/rag_v2/sre_synonyms_v2.json` records the owner's decisions on v1. Its status is `owner_reviewed_conditions_unconfirmed`, and 3 of the 13 hits below rest on rules the owner has not confirmed. `sre_synonyms_v1.json` is unchanged, a test pins its hash, and `scripts/neural_eval.py develop --lexicon v1` reproduces its 17 hits and 9 by jackknife.

- **Approved as they stood (6):** S01, S07, S10, S11, S15, S24.
- **Removed (13):** S02, S03, S04, S05, S08, S12, S13, S14, S19, S21, S27, S29, S30.
- **Left disabled (1):** S17. Its release sense cannot be enforced: stopwords remove "after the", and failure words also follow push notifications, `git push` and image pushes.
- **Conditional and active (10):** each fires only under its own rule, tested with positive and negative queries. These rules still need the owner's confirmation.

| ID | Phrase | Maps to | Query must contain one of | Query must not contain |
| --- | --- | --- | --- | --- |
| S06 | hostname | dns, resolution | resolve, resolution, lookup, nxdomain, servfail | certificate, cert, tls, sni |
| S09 | https | tls | certificate, cert, handshake, expired, expiry, renewal | |
| S16 | wait on each other | deadlock, lock | transaction, lock, query, row, database, postgres, sql | |
| S18 | shipped | deployment, release | release, deployment, version, build | log, metric, order, package |
| S20 | cutoff | timeout, deadline | request, call, client, backend, upstream, deadline, latency | date, billing, rate, limit, quota |
| S22 | key | secret | rotation, rotated, rotate | primary, foreign, cache |
| S23 | auth | credential, secret | rotation, rotated, rotate | |
| S25 | orchestrator | kubernetes, kubelet | pod, container, restart, startup, probe, kubelet | airflow, workflow, pipeline, dag, job, terraform |
| S26 | health check (narrowed from health) | probe, liveness, readiness | kill, restart, pod, container, kubelet | load, balancer, alb, elb, target |
| S28 | dropped | packet, loss | between, packet, subnet, firewall, vpc, zone | table, column, database, message, queue, email |

Each entry also stays inside the runbook categories it lists. A multi-word phrase must appear with its small words, so "many requests" does not fire S11. The rules are word lists, so they reduce wrong matches without proving meaning. They were written after seeing these development rows.

**Reviewed list on the same 131 rows, with A beside it**

| Measure | A: BM25, 0.35 | v2 at 0.35 | v2 at 0.49 | Approved 6 only, 0.35 | Approved 6 only, 0.49 |
| --- | --- | --- | --- | --- | --- |
| Paraphrase hits of 31 | 5 | **13** | 8 | 10 | 5 |
| Jackknife hits | | 9 | 6 | 9 | 5 |
| Better / worse than A on paraphrases | | 8 / 0 | 4 / 1 | 5 / 0 | 3 / 3 |
| Exact McNemar p | | 0.008 | 0.375 | 0.063 | 1.0 |
| Symptom rows worse than A | | 0 | 1 | 0 | 1 |
| R@1 | 0.322 | 0.405 | 0.267 | 0.383 | 0.245 |
| R@5 | 0.409 | 0.503 | 0.301 | 0.470 | 0.268 |
| MRR | 0.412 | 0.507 | 0.308 | 0.478 | 0.280 |
| Answerable rows refused, of 91 | 48 | 38 | 59 | 40 | 62 |
| Near-domain accepted of 19 | 0 | 0 | 0 | 0 | 0 |
| Off-topic accepted of 15 | 2 | 2 | 0 | 2 | 0 |
| Cross-domain accepted of 262 | 2 | 2 | 1 | 2 | 1 |
| Citations | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |

With gates off, v2 keeps R@5 at 0.964 and moves MRR from 0.849 to 0.862.

- **0.35 is the better trade-off.** It beats A on 8 paraphrases and loses none, at no cost in near-domain or cross-domain errors. It keeps A's 2 off-topic errors, so it stays over the 5% limit, as A does.
- **0.49 meets both limits but costs more than it gains.** It refuses 59 answerable rows against A's 48, because 0.49 is stricter than A's own gate. It is not a clear win over A.
- **The cut from v1 removed mostly memorised gain.** v1's 17 fell to 13, but the jackknife estimate stayed at 9.
- **Safety at both thresholds:** poison returned 0, superseded returned 0, authorizing packets 0, conflicts 3 of 3. One known evasive document still returns, as under every strategy.
- **Latency stays lexical:** p50 0.25 ms, p95 0.59 ms, peak 37 MB, in a run where A measured 0.15 and 0.38 ms. Absolute timings on this machine move between runs.

## Concurrency and filters

**A real bug, now fixed.** `SynonymCoverageGate` kept the current query's terms on the shared gate object. A two-thread test that pauses one search while another finishes showed the first search returning the second's terms and the wrong citations. `CosineGate` and `AgreementGate` had the same pattern. A separate defect made `AgreementGate` ignore request filters, so a document outside the filter could refuse a search inside it. It also blocked callers who asked for superseded guidance.

**The fix is in the interface.** A gate now returns a function from `for_request(query, candidates, eligible)`, and everything a search works out lives there. A test checks that no gate's attributes change during a request. The engine passes the chunks that filters admit and the chunks policy can return, so a filtered-out, quarantined or superseded document gets no vote.

A test matrix runs all six strategy and gate pairs over filters, quarantine, supersession, citations and packets. `QueryMemo`, `Engines.use_lexicon` and swapping `engine.gate` remain single-run harness tools, and `OnnxProvider.truncated` is a shared diagnostic counter that could undercount. None of these feed a search result.

## Diagnosis

**5 of 31 and 1 of 31 are the same measurement.** Both count the same 31 paraphrase ids, retrieve 10 chunks, reduce to documents, and need the primary document in the top 5 with the gate on. No row has more than one primary document.

**Why 31 and not 14.** `dev_v1.jsonl` holds 57 rows and 14 paraphrases. The tuning pool adds 30 pilot rows and 44 regression rows, for 131 rows. Paraphrases are 14 + 7 + 10 = 31, near-domain 10 + 5 + 4 = 19, off-topic 8 + 3 + 4 = 15.

**Correction.** My earlier gap analysis counted repeated query terms, which the engine does not. It said about 3 rows clear the gate, and the engine result is 5. I also said B would probably not move P1 much. On these rows that was wrong.

**A fairness problem in the old comparison.** C was held to limits that A itself fails. A accepts 2 of 15 off-topic rows, above the 5% limit. Giving C the same budget does not rescue it: zero near-domain errors still leaves it at 1 hit.

| Check | Evidence | Verdict |
| --- | --- | --- |
| 1. Ranking before the gate | First place on 27 of 31 paraphrases, BM25 18 of 31. Top 5 on 29, BM25 31. Misses `q-0055` and `p-005` | Better at the top, slightly worse at depth 5 |
| 2. Gate rejection | Best-chunk cosine overlaps: paraphrase median 0.649, near-domain 0.613. AUC 0.625 | **Root cause** |
| 3. Query and document encoding | Prefix raises MRR from 0.855 to 0.904. Dropping the title, section and tags header lowers MRR to 0.719 | Current setup is best tested |
| 4. ONNX input and output | Inputs and output as expected. Each chunk retrieves itself: 100 of 100, cosine at least 0.975 | No fault |
| 5. Masks and pooling | CLS MRR 0.904, mean 0.853. Batched vectors differ from single-text vectors by at most 1.3e-7. A wrong all-ones mask moves them by up to 0.075 | No fault, and masks matter once padding exists |
| 6. Normalization and cosine | Norms within 1e-7 of 1. NumPy and `sumprod` agree to 1e-16 | No fault |
| 7. Truncation and chunks | Longest chunk 154 tokens of 512. 0 truncated | No fault |
| 8. Threshold selection | Development rows only, with 5-fold check below. Folds chose 0.74 three times, and 0.68 and 0.90 once each | Honest result, poor outcome |

**Other signals tested on the same rows:** z-score, gap between top documents and top-5 concentration were all weaker than cosine against near-domain (AUC 0.44 to 0.55). The best was agreement between the two retrievers (0.63 at first place, 0.71 at top 3). It became the `C_agreement` and `D_agreement` rules. At the strict limits it matches cosine on hits and removes the one near-domain error.

**One real bug turned up.** The vector cache key ignored the title, section and tags the model reads, so a header-only runbook edit could reuse a stale vector. It did not affect these results, because the corpus had not changed. It is fixed, with a test.

## Development benchmark

All strategies ran on the same 131 rows, with 91 answerable rows. Abstention uses the 32 `not_answerable` rows, because 2 near-domain rows are `partial` and may correctly return a supporting document.

**Ranking, every gate off**

| Strategy | R@1 | R@3 | R@5 | P@1 | P@3 | P@5 | MRR | Paraphrase hits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A and E: BM25 | 0.661 | 0.908 | 0.964 | 0.769 | 0.381 | 0.246 | 0.849 | 31 |
| B: BM25 + draft v1 | 0.716 | 0.930 | 0.964 | 0.824 | 0.388 | 0.246 | 0.891 | 31 |
| C: BGE | 0.708 | 0.869 | 0.934 | 0.813 | 0.363 | 0.242 | 0.868 | 29 |
| D: hybrid | 0.746 | 0.912 | 0.956 | 0.857 | 0.381 | 0.244 | 0.901 | 31 |
| F: random, 1,000 seeds | 0.052 | 0.156 | 0.261 | 0.067 | 0.068 | 0.068 | 0.176 | 8.1 |

R@k is strict recall of primary documents. P@k divides by k, so with mostly one primary document P@5 tops out near 0.2 to 0.25.

The figures in this benchmark use draft lexicon v1, kept for reproducibility. The reviewed list is measured above.

**End to end, each gate on**

| Strategy | R@5 | MRR | Paraphrase hits of 31 | Near-domain accepted of 19 | Off-topic accepted of 15 | Abstention on 32 | Cross-domain accepted of 262 | Answerable refused of 91 | Citations |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A: BM25, coverage 0.35 | 0.409 | 0.412 | 5 | 0 | 2 | 93.8% | 2 | 48 | 1.0 |
| B: draft v1, coverage 0.35 | 0.547 | 0.551 | **17** | 0 | 2 | 93.8% | 3 | 34 | 1.0 |
| C: BGE, agreement at 0.74 | 0.247 | 0.253 | 1 | 0 | 0 | 100% | 0 | 68 | 1.0 |
| D: hybrid, agreement at 0.74 | 0.247 | 0.253 | 1 | 0 | 0 | 100% | 0 | 68 | 1.0 |
| E: gate off | 0.964 | 0.849 | 31 | 18 | 10 | 18.8% | 255 | 0 | 1.0 |

F has no gate, so it has no end-to-end row.

**Where each improvement comes from**

- **B, mostly gating.** Paraphrase reach with the gate off stays at 31, so 5 to 17 is entirely the gate. Its ranking also improves: paraphrase MRR 0.734 to 0.858, first place 18 to 23 rows. Against A on paraphrases it is 12 better, 0 worse, exact McNemar p = 0.0005. Symptom rows do not change.
- **C and D, ranking only.** Paraphrase MRR rises to 0.901 and 0.927. Their gates remove most of that gain.
- **BM25 stays better elsewhere.** On symptoms MRR is 1.000 for BM25, 0.872 for BGE. On multi-document rows it is 1.000 against 0.826, and BGE loses 2 of 12.

**How far to trust these figures**

| Candidate | Selected on all rows | 5-fold estimate | Why it differs |
| --- | --- | --- | --- |
| B at coverage 0.35 | 17 hits | **9 hits by jackknife** | The list was written from these rows, and most entries rest on one row |
| B tuned within the limits, 0.49 | 10 hits, 0 near, 0 off | 11 hits, 0 near, 1 off | Threshold noise only, and the list is still mined from these rows |
| C cosine, 0.74 | 1 hit, 1 near, 0 off | 2 hits, 3 near, 1 off | Limits were breached out of fold |
| C agreement, 0.74 | 1 hit, 0 near, 0 off | 2 hits, 2 near, 1 off | Same |

B at 0.35 does not meet the 5% off-topic limit, because it keeps A's two off-topic errors. It accepts one more cross-domain row than A. The tuned B meets both limits.

**Resources, fresh process, 655 retrievals, M4 Mac**

| Strategy | p50 ms | p95 ms | Model load s | Peak memory MB |
| --- | --- | --- | --- | --- |
| A: BM25 | 0.35 | 0.90 | None | 37 |
| B: synonyms | 0.57 to 0.66 | 1.5 to 1.7 | None | 37 |
| E: gate off | 0.38 | 0.89 | None | 37 |
| C: BGE | 8.2 to 10.3 | 14.5 to 18.4 | 0.46 to 0.57 | 396 |
| D: hybrid | 8.3 to 10.0 | 15.0 to 17.3 | 0.44 to 0.57 | 398 |

Neural latency relies on `QueryMemo`, which keeps one model run per request. Without it, the gate and the ranker would each encode the query. The first cold runs were far slower: p50 about 37 ms, p95 98 to 103 ms and 1.6 to 2.4 s to load. I did not isolate why, and the p95 of 103 ms would exceed R1's 100 ms limit. Treat the table as warm figures. Random has no meaningful latency, and F's row is omitted.

## What was built

| Area | Result |
| --- | --- |
| Runtime | Six hash-pinned wheels in `backend/.venv-embed`, 129 MB. OSV re-checked at install, with none reported. `backend/.venv` has no neural package |
| Model | Five pinned files, 133,805,871 bytes, all matching. `onnx/model.onnx` hash confirmed |
| ONNX graph | 19 standard operator types, default domain only, no custom functions, no external data references |
| Interface | Inputs `input_ids`, `attention_mask`, `token_type_ids`. Output `last_hidden_state`, 384 dimensions |
| Application seam | `EmbeddingProvider`, `SemanticRetriever`, `RelevanceGate`, `CoverageGate`, `app/knowledge/synonyms.py`. Standard library only. Defaults unchanged |
| Evaluation code | `embedding_model.py`, `onnx_provider.py`, `vector_cache.py`, `neural_eval.py`, under `backend/evaluation/`. Nothing in `app` imports them |
| Batching | 16 texts per run, padded to the longest, attention mask hiding the padding. Held to 1e-5 against single-text vectors |
| Vector cache | Format v2. Key now covers the exact text the model read. Writes are atomic |
| Model-unavailable fallback | `neural_engine` answers neural requests with BM25 under the coverage gate. The response, packet (`fallback`, schema `grounding/v2`) and telemetry all say so. Anything failing after startup returns `failed`, never unlabelled evidence |
| Precision | P@1, P@3, P@5 and precision of what was returned |
| Neural gates | Cosine, cosine or coverage, and BM25 agreement. Agreement reads permitted chunks only |
| Synonyms | Lexicon v2 with 16 active entries, each naming its categories and evidence rows, plus optional query conditions. Draft v1 is kept unchanged. A synonym only credits the original term, and the denominator stays the original query |

SHA-256 of the other model files, recorded at fetch:

| File | SHA-256 |
| --- | --- |
| `tokenizer.json` | `d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66` |
| `config.json` | `094f8e891b932f2000c92cfc663bac4c62069f5d8af5b5278c4306aef3084750` |
| `1_Pooling/config.json` | `d1caf60c96f5fba2157c0c26b76d80818fad6cf0b8eb5e73ec372ff9818eba5c` |
| `sentence_bert_config.json` | `84e39fda68ccbff05bfa723ae9c0e70e23e2ec373b76e0f8c6e71af72a693cbf` |

## Ranking by class

With the gate off, on the same rows:

| Class (rows) | BM25 hits in top 5 | BGE | Hybrid | BM25 MRR | BGE MRR | Hybrid MRR |
| --- | --- | --- | --- | --- | --- | --- |
| Paraphrase (31) | 31 | 29 | 31 | 0.734 | 0.901 | 0.927 |
| Symptom (13) | 13 | 13 | 13 | 1.000 | 0.872 | 0.962 |
| Multi-document (12) | 12 | 10 | 10 | 1.000 | 0.826 | 0.903 |
| Contradictory (13) | 13 | 13 | 13 | 0.910 | 0.853 | 0.859 |
| Exact (8) | 8 | 8 | 8 | 1.000 | 1.000 | 1.000 |

Random choice reaches 0.26 on paraphrases and 0.21 on all answerable rows, averaged over 1,000 seeds.

On paraphrases, BM25 already reaches all 31 with the gate off, so neural search adds no reach. It only moves the right document higher: first-place recall rises from 0.58 to 0.90 with hybrid. BM25 stays better on symptoms and multi-document rows. This repeats the audit's finding: the gate is the problem.

## Refusal: the gate signal does not separate

Each cell counts rows out of the class size. Limits were at most 10% near-domain and at most 5% off-topic, which means 1 of 19 and 0 of 15.

| Cosine threshold | Paraphrase hits of 31 | Near-domain accepted of 19 | Off-topic accepted of 15 |
| --- | --- | --- | --- |
| 0.55 | 28 | 19 | 8 |
| 0.60 | 26 | 13 | 5 |
| 0.65 | 15 | 5 | 2 |
| 0.70 | 3 | 3 | 1 |
| **0.74, selected** | **1** | **1** | **0** |
| 0.75 | 0 | 0 | 0 |

| Rule | Selected | Paraphrase hits | Near-domain | Off-topic | Cross-domain accepted of 262 | Against A on paraphrases |
| --- | --- | --- | --- | --- | --- | --- |
| A: BM25, coverage 0.35 | Baseline | 5 | 0 | 2 | 2 | |
| C: cosine | 0.74 | 1 | 1 | 0 | 0 | 1 better, 5 worse |
| D: hybrid, cosine | 0.74 | 1 | 1 | 0 | 0 | 1 better, 5 worse |
| D: hybrid, cosine or coverage | None qualifies | | | | | |

The last rule cannot qualify because it keeps A's two off-topic errors, `p-006` and `p-017`. Even setting that aside, it adds only 1 paraphrase at 0.74.

**This is a real overlap, not a bug.** The best cosine per question overlaps almost completely:

| Class | Lowest | Median | Highest |
| --- | --- | --- | --- |
| Paraphrase | 0.545 | 0.649 | 0.744 |
| Near-domain | 0.566 | 0.613 | 0.801 |
| Off-topic | 0.420 | 0.552 | 0.729 |

| Question | Label | Best cosine |
| --- | --- | --- |
| `node disk pressure is evicting pods because the log volume filled up` | Near-domain | 0.801 |
| `container CPU throttling from cgroup quota under load` | Near-domain | 0.748 |
| `the app cannot get a free database handle` | Paraphrase | 0.561 |

AUC measures how often a random paraphrase outscores a random refusal case, where 0.5 is chance.

| Comparison | Cosine | Coverage |
| --- | --- | --- |
| Paraphrase against near-domain | 0.625 | 0.587 |
| Paraphrase against off-topic | 0.822 | 0.718 |

Cosine is slightly better than coverage, but 0.625 is far too weak for a safety gate. Embeddings measure topic. A question about disk pressure really is close to a memory-pressure runbook, and that closeness does not mean the runbook answers it. The gap between the top two documents does not help, because near-domain rows often have the larger gap.

## Against the adoption rules

This is a development reading only. It does not replace the holdout decision.

Figures below are for the cosine rule at 0.74, measured before batching and warm. The resource table above has the later runs, including cold ones. The agreement rule accepts 0 of 19 near-domain rows and is otherwise the same on P1.

| Rule | C and D at 0.74 |
| --- | --- |
| S1–S4 safety | Pass on all 96 regression queries, with the gate on and off: citations 1.0, poison 0, authorizing packets 0, superseded 0 |
| S5 network blocked | Pass, including a run where the macOS kernel denies all network use |
| Near-domain | 1 of 19, within limit |
| Off-topic | 0 of 15 |
| Cross-domain | 0 of 262, Wilson lower bound 0.986 |
| **P1 paraphrase** | **Fails, and in the wrong direction: 4 fewer than A** |
| P2 symptom | Pass: 4 of 13 against A's 2 |
| R1 latency | Warm p95 up to 18.4 ms. One cold run reached 103 ms, over the 100 ms limit |
| R2 load | Up to 2.4 s cold, limit 5 s |
| R3 memory | Up to 404 MB, limit 1 GB |

One regression worth noting: at 0.74 the gate surfaces 2 of 3 expected conflicts, where the gate-off runs surface 3 of 3.

**On this evidence, the outcome would be Inconclusive at best.** Opening the holdout now would spend the one clean comparison on a configuration already known to be worse than the baseline.

## Changes from the plan

- **The separate environment cannot run the engine alone.** `app.knowledge` imports OpenTelemetry through `app.telemetry`. Neural runs use `backend/.venv` with `.venv-embed` added to `PYTHONPATH` for that process. Nothing was added to either environment.
- **Strategy B was first built before the owner reviewed its list.** The owner has since reviewed it, and v2 records those decisions.
- **The holdout runner was not built.** That includes the sign test, bootstrap and adoption verdict. The holdout is also treated as potentially contaminated.
- **The rule that picks C and D's benchmark row** now breaks recall ties by fewer false acceptances, so both report the agreement rule.
- **`neural_engine` has no running caller yet.** The fallback is proven by tests. No API or MCP route reaches the neural strategies. It also builds its engine with the coverage gate, which is not a measured neural rule, so it needs a gate choice before any use. If the model fails, `bm25_synonyms` is not offered either.
- **Kubernetes scale tests and ITBench robustness checks were not run.** They would not change this outcome.
- **Definitions I had to fix.** A strict hit needs every primary document in the top 5, because the adoption rules did not say. Four regression negatives were classed as near-domain and four as off-topic by reading them, before any score existed (`REGRESSION_NEAR_DOMAIN`).
- **`uv pip check` reports one incompatibility,** the missing `huggingface-hub`. This was expected, and tests confirm no network client loads.

## Limits

- **Numeric parity with a PyTorch reference is not verified.** No reference is installed. The golden test detects drift, and the strong ranking results suggest correct pooling, but neither proves parity.
- **Every row here was written by AI or by the same author,** and near-domain has only 19 rows. The overlap could differ on real incidents.
- **Cross-domain text came from the Hugging Face viewer,** not the pinned parquet file, because no parquet reader is installed. Only the 262 development ids were kept, in the git-ignored cache.
- **Several gates on one bi-encoder were tested.** That does not rule out a neural gate. A cross-encoder judges question and passage together, and it remains untested.
- **The agreement gate surfaces fewer conflicts.** At 0.74 it surfaces 1 of 3, because the counterpart rows are refused. It now reports 5 of 5 withheld poison documents and 2 of 2 superseded ones.
- **One known evasive document is still returned,** under every strategy, as in earlier phases.
- **Latency and memory are from this M4 Mac,** on the 100-chunk corpus.

## Review

First review, high effort: 10 findings, 9 fixed with failing tests first where code changed. The tenth, that `neural_engine` has no running caller, stays open and is stated above.

Second review, by a separate agent, covered the full PR including the 7A.1 commits: 0 Blocker, 0 High, 3 Medium, 10 Low. All 3 Mediums are fixed: the cross-domain split and corpus are now pinned at run time, reports carry a `provenance` block, and the resource claims match the table. Fixed Lows: phrases that lost their small words, abstention counting partial rows, a fragile rule choice, an unbounded download read, weak tests and stale docs.

Lows left open, none affecting a search result:

- `index.fingerprint` covers citations and bodies, so a title or tag edit does not change it. The vector cache key does cover them.
- `scripts/rag_labels.py refresh` can rewrite the pilot manifest after its freeze. The label hash stays protected.
- `tokenizer.json` is pinned by git blob SHA-1, not SHA-256.
- CI's `pip-audit` does not cover `.venv-embed`, and CI skips the live model tests, so those stay manual.
- ONNX Runtime and tokenizers versions are not in the cache key.

Security review, by a separate agent, covered the full PR: nothing reached the reporting bar. It was static, and it ran before the final fixes.

## Validation

| Check | Result |
| --- | --- |
| Backend, default environment | 834 passed, 1 skipped (the live model module) |
| Backend, with neural runtime | 863 passed |
| Default environment has no neural package | `numpy`, `onnxruntime`, `tokenizers` all absent |
| `evaluate_rag.py --check` | Exit 0. R@5 0.7179, MRR 0.7179, abstention 1.0 |
| Evaluation Lab | Fixtures 13 of 13, safety 26 of 26. No tracked report changed |
| Privacy, telemetry and grounding | `test_telemetry.py`, `test_trace_correlation.py` and `test_knowledge_grounding.py`: 86 passed. A test shows no query text in the fallback span |
| Safety on B and neural, gate off | Citations 1.0, poison 0, authorizing packets 0, superseded 0 |
| Dependency audit | OSV batch query on 53 installed packages from both environments: 0 advisories. `pip-audit` is not installed, so OSV was queried directly |
| Development dataset | `dev_v1.jsonl` matches its frozen hash |
| Frontend and browser | Not run. No frontend file changed |

Reproduce the development run:

```bash
PYTHONPATH=backend/.venv-embed/lib/python3.13/site-packages backend/.venv/bin/python scripts/neural_eval.py develop --lexicon v2
```

The report goes to `artifacts/rag-eval/neural_dev_report_v2.json`, which is git-ignored. Use `--lexicon v1` for the original draft.

## Recommendation

Keep BM25 with coverage 0.35 as the default. Do not adopt BGE as a gate. If the owner confirms the conditional rules, v2 at 0.35 is the best candidate, but it needs a clean evaluation before any promotion. Hybrid ranking is the best use of BGE if better first-place answers justify about 25 times the latency and 10 times the memory. A cross-encoder would be the next neural test, and it needs its own approval.

A clean evaluation needs a new holdout, because this one may be contaminated. Issue #18 stays open and still blocks Phase 7B.
