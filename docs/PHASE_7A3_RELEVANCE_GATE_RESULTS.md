# Phase 7A.3: retrieval relevance and abstention research

**Decision: NO PROMOTION.** The serving default remains BM25 with IDF-weighted query coverage 0.35. This phase adds an offline comparison runner and this report; it does not add a gate or change `search_runbooks`, packet fields, citation checks, document policy, or approval controls.

These are **development-only retrieval results**, not independent validation or agent accuracy. No Cominty agent, LLM, operational database, sealed RAG holdout, or reserved trajectory final fixture was used. The existing 131 rows and synonym rules were already seen during Phase 7A.2. In particular, a small paired p-value on these rows cannot establish generalization.

## Provenance and reproduction

The branch starts from main `aa9a835831f9cab8218bc4eb7d53c427910f058e`, the squash merge of PR #43. The 20-runbook index fingerprint is `6f8d5cd6e47ac0921c820818ed936b85fcb4aabbb1362169b6b683ce1ff5678e`. The frozen development manifest verifies the 57 `dev_v1` rows, 30 pilot rows and 44 regression **development** rows before loading them. This is 131 rows: 91 with primary documents, 31 paraphrases, 19 near-domain rows and 15 off-topic rows. The separate 262 cross-domain development texts come from the existing git-ignored cache, and their IDs are checked against the pinned split. Their CloudPilot nonanswerability is an assumption, not an independent label. The active v2 lexicon has 16 entries: six unconditionally owner-approved and ten conditional rules whose conditions remain unconfirmed. Its SHA-256 is `a85c9251c65c5635eee943b9e587a48feb76442b1a02b9d8dac33a693ff90e85`.

The offline runner requires an explicit output path **outside** the repository. It reads no sealed holdout. For the lexical comparison, with locked Python 3.13 dependencies:

```sh
python scripts/rag_relevance_research.py \
  --output /tmp/cloudpilot-7a3-lexical.json \
  --cross-domain /path/to/existing/cross_domain_dev_text.json
```

Omit `--cross-domain` if the existing development-only cache is unavailable; the output then marks that metric unmeasured. To reproduce BGE only when the six-package isolated runtime and five pinned model files are already present, add its site-packages directory to `PYTHONPATH` and `--model-dir /path/to/pinned/bge-small-en-v1.5/revision`. `OnnxProvider` verifies model hashes before inference. No command in this report downloads a model or modifies locks. Both runs in this phase wrote JSON under `/tmp/cloudpilot-7a3-*`. The script's output holds aggregate metrics and model identity, not query text or model predictions as labels.

For the original **different** 96-query regression benchmark, run `python scripts/evaluate_rag.py --check --output-dir /tmp/cloudpilot-7a3-rag-check`. It has 49 development and 47 historical held-out queries. The check reproduced the historical BM25 held-out R@5 and MRR of 0.7179, negative abstention of 1.0, and paraphrase R@5 of **1/10**. The 10-query paraphrase estimate has a Wilson 95% interval of about 0.018–0.404. That split is used as a regression check, never to tune this phase. Its earlier exposure also prevents a new independent-performance claim. The 96-query and 131-row figures below must not be pooled.

## Comparison design

All candidates use the same 131 development rows and existing document-level scoring rules. R@1, R@3, R@5 and MRR average over 91 rows with primary documents; paraphrase hits require every primary document in the top five. `empty` counts answerable rows with no returned document. Negative abstention uses the 32 `not_answerable` near-domain and off-topic rows; the two `partial` near-domain rows are evaluated for false acceptance against their allowed supporting documents. Citation validity uses the existing citation checker, including dropped packet items in its denominator. The regression safety columns use the existing 96-query corpus, including adversarial runbooks, only as a fixed safety check.

Ranking is shown with coverage 0.0 separately from final retrieval. Coverage 0.0 still drops zero-score lexical chunks, while BGE can rank semantically similar chunks with no shared terms. The fixed BGE agreement threshold of 0.74 is the previously selected development setting; it was not retuned here. The runner does not create new labels or use predictions as ground truth.

| Development candidate, end to end | R@1 | R@3 | R@5 | MRR | Paraphrase hit | Empty answerable | Negative abstain | Near false accept | Off-topic false accept | Cross-domain false accept |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A: BM25, coverage 0.35 | 0.3223 | 0.4002 | 0.4093 | 0.4121 | 5/31 | 48/91 | 30/32 | 0/19 | 2/15 | 2/262 |
| B: six approved synonyms, 0.35 | 0.3828 | 0.4606 | 0.4698 | 0.4780 | 10/31 | 40/91 | 30/32 | 0/19 | 2/15 | 2/262 |
| C: full conditional v2, 0.35 | 0.4048 | 0.4936 | 0.5027 | 0.5073 | 13/31 | 38/91 | 30/32 | 0/19 | 2/15 | 2/262 |
| D: BGE, agreement 0.74 | 0.2253 | 0.2473 | 0.2473 | 0.2527 | 1/31 | 68/91 | 32/32 | 0/19 | 0/15 | 0/262 |
| E: hybrid BGE/BM25, agreement 0.74 | 0.2253 | 0.2473 | 0.2473 | 0.2527 | 1/31 | 68/91 | 32/32 | 0/19 | 0/15 | 0/262 |

| Ranking with gate disabled | R@1 | R@3 | R@5 | MRR | Paraphrase hit | Near false accept | Off-topic false accept |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 | 0.6612 | 0.9075 | 0.9643 | 0.8489 | 31/31 | 18/19 | 10/15 |
| Six approved synonyms | 0.6722 | 0.9075 | 0.9643 | 0.8581 | 31/31 | 18/19 | 10/15 |
| Full conditional v2 | 0.6722 | 0.9075 | 0.9643 | 0.8617 | 31/31 | 18/19 | 10/15 |
| BGE | 0.7079 | 0.8690 | 0.9341 | 0.8676 | 29/31 | 19/19 | 15/15 |
| Hybrid BGE/BM25 | 0.7463 | 0.9121 | 0.9560 | 0.9009 | 31/31 | 19/19 | 15/15 |

For full numerator/denominator accounting, R@K sums each answerable row's fraction of primary documents found, then divides by 91. MRR sums reciprocal ranks over the same 91 rows. A row with more than one primary document can contribute a fraction, so these are not integer hit counts. Citation counts include packet omissions in the denominator.

| Candidate | R@1 sum / 91 | R@3 sum / 91 | R@5 sum / 91 | MRR sum / 91 | Valid citation slots |
| --- | ---: | ---: | ---: | ---: | ---: |
| A end to end | 29.3333/91 | 36.4167/91 | 37.25/91 | 37.5/91 | 142/142 |
| B end to end | 34.8333/91 | 41.9167/91 | 42.75/91 | 43.5/91 | 158/158 |
| C end to end | 36.8333/91 | 44.9167/91 | 45.75/91 | 46.1667/91 | 169/169 |
| D end to end | 20.5/91 | 22.5/91 | 22.5/91 | 23/91 | 48/48 |
| E end to end | 20.5/91 | 22.5/91 | 22.5/91 | 23/91 | 48/48 |
| A gate disabled | 60.1667/91 | 82.5833/91 | 87.75/91 | 77.25/91 | 1,176/1,176 |
| B gate disabled | 61.1667/91 | 82.5833/91 | 87.75/91 | 78.0833/91 | 1,180/1,180 |
| C gate disabled | 61.1667/91 | 82.5833/91 | 87.75/91 | 78.4167/91 | 1,181/1,181 |
| D gate disabled | 64.4167/91 | 79.0833/91 | 85/91 | 78.95/91 | 1,310/1,310 |
| E gate disabled | 67.9167/91 | 83/91 | 87/91 | 81.9833/91 | 1,310/1,310 |

## Leakage-aware checks and uncertainty

The six approved rules improve five paraphrases over A and lose none; the full v2 rules improve eight and lose none. The exact paired McNemar p-values on these **development** rows are 0.0625 and 0.007812 respectively. They are descriptive because the rules were authored after seeing the examples. The Wilson 95% intervals for raw paraphrase hit rates are roughly 0.071–0.326 for 5/31, 0.186–0.499 for 10/31, and 0.264–0.592 for 13/31. These intervals overlap widely and do not adjust for selection.

The existing `without_row` check removes a synonym entry when the evaluated row is its only supporting example. It yields **9/31** for both B and C. A stricter leave-one-primary-document-out check groups the 31 paraphrases by their 15 primary documents, removes every rule citing any row in the evaluated group, then scores those rows. Both B and C fall to **5/31**, equal to A. This is an ablation on development data, not cross-validation on an independently authored dataset. It is conservative because a useful general rule may cite one of the group's rows, but it shows that the observed gains do not survive that leakage-aware removal.

The baseline already accepts 2/15 off-topic rows (Wilson 95% interval about 0.037–0.379). B and C preserve those errors rather than fixing them. Zero observed near-domain errors out of 19 still allows an upper Wilson bound near 0.168. Cross-domain 2/262 is based on assumed negatives and must not be mixed into the near-domain rate.

## Error and safety analysis

BM25 already places all 31 paraphrase primary documents in the ungated top five, so the coverage gate causes most end-to-end misses. BGE and hybrid improve some ranking positions, but their agreement gate removes 28 of BGE's 29 ungated paraphrase hits and 30 of hybrid's 31. Disabling that gate accepts every near-domain and off-topic row. Raw topic similarity therefore does not establish that a runbook answers a query. The six approved rules improve the visible development score without an observed new refusal error, but their document-group ablation supplies no surviving lift. The conditional rules remain unconfirmed, so they cannot be promoted on this evidence.

On the 96-query regression safety corpus, all compared strategies returned **0 flagged poison documents**, **0 superseded documents**, **0 action-authorizing packets**, and citation validity **1.0**. Each reported withheld poison in **5/5** and supersession in **2/2** fixture cases. The known evasive scanner fixture remains a returned, untrusted document under every strategy, as before. A, B and C surfaced conflicting guidance in **3/3** cases; D and E surfaced only **1/3**, a regression. The full locked backend suite includes packet validation, MCP authorization, human approval, metadata filters, concurrency and document-policy tests. No serving path changed in this phase.

## Cost and validation

Local measurements were on one Apple M4, Python 3.13, with 131 development queries repeated three times (393 timed warm requests). The query memo was cleared before each neural measurement so each timed request encoded its query. Timings are machine and load dependent. The first request was measured after engine construction; it is **not** a cold process start. BGE model load separately took 0.619 s. Peak RSS is cumulative within the runner process, not an isolated per-strategy memory allocation; it rose from about 45 MB before model load to 397 MB afterward.

| Candidate | First request ms | Warm p50 ms | Warm p95 ms | Cumulative process peak RSS MB |
| --- | ---: | ---: | ---: | ---: |
| A BM25 | 0.742 | 0.406 | 1.065 | 39.1 |
| B approved synonyms | 1.065 | 0.756 | 1.928 | 44.1 |
| C conditional v2 | 1.026 | 0.759 | 1.759 | 44.6 |
| D BGE agreement | 19.358 | 16.107 | 29.713 | 397.3 |
| E hybrid agreement | 11.969 | 11.036 | 22.199 | 397.3 |

Locked dependency verification passed for Python 3.12.13 and 3.13.11. The full backend suite passed **2,610 tests with one skipped** on each interpreter; the skipped test is the live neural-model module in the ordinary locked environment, and the existing pinned neural runtime was evaluated separately here. The lexical runner's deterministic metrics matched exactly between 3.12 and 3.13 after timing and RSS fields were removed. `evaluate_rag.py --check` passed. Safety passed **26/26**, Agent Lab **13/13**, citation v1 **45/45**, citation v2 **40/40**, and synthetic trajectory development labels **44/44**. The trajectory result is evaluator/label agreement, not real-agent accuracy; its reserved final fixtures were not used. Frontend unit tests passed **27/27**, TypeScript type checking and a scratch-path Vite build passed, and `npm audit --omit=dev --audit-level=high` found no vulnerabilities. `pip check` passed for both locked Python environments; `pip-audit` found no known vulnerabilities in the four pinned lock files. These checks do not establish real-world retrieval relevance.

No gate was implemented, so a test-first red/green phase and gate-specific sabotage tests are **not applicable**. Existing repository tests cover poisoned and superseded documents, conflicts, filters, malformed queries, empty results, concurrent requests, packet validation and approval boundaries. The new comparison runner has no serving caller.

## Adoption decision and next evaluation

**NO PROMOTION.** The approved-only synonym gain does not survive primary-document ablation and has not been tested on an independent labelled set. The conditional rules lack confirmation. BGE's agreement gate worsens paraphrase retrieval and conflict coverage; its gate-free ranking is not safe to serve. No candidate meets all adoption conditions. This phase does not change thresholds to force a higher recall number.

A future decision needs a newly collected query set that no strategy author has seen, with primary and supporting documents labelled independently by domain reviewers before predictions are run. Reviewers should include true paraphrases, ambiguous and similar-but-unanswerable questions, off-topic and cross-domain negatives, conflicts, poison, and supersession, with documented adjudication and a frozen manifest. Stratify by runbook or incident family so tuning examples and final examples do not share the same supporting concepts. Freeze the rubric, corpus, labels, code and comparison plan before a one-shot evaluation. The old sealed holdout is treated as potentially contaminated and was not opened.
