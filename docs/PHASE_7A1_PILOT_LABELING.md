# Phase 7A.1 pilot labelling results

**The 30-question pilot is labelled, validated and frozen. These are AI-generated labels, not independent human labels.** Use them as a provisional development dataset. They cannot support a claim of independent validation.

The most important limit is that the labels are not blind. The session that assigned them also wrote the questions and `author_intent.csv`. That file was not opened before the freeze, but its content was already in the session's context, so waiting to open it could not make the labels independent. The 27 of 30 agreement below is therefore expected and is not evidence that the labels are correct.

## Provenance

| Field | Value |
| --- | --- |
| Decision | Repository owner, 2026-11-01. Replaces the human labelling proposed in [Milestone 1](PHASE_7A1_MILESTONE_1.md) |
| Question author | Claude, after reading the corpus and regression queries |
| Labeller | `claude-code-opus-5-5-ai-generated`, on every row |
| Evidence used | Full text of all 20 runbooks and the [labelling guide](RAG_LABELING_GUIDE.md) |
| Not used | Retrieval output, scores or any tuning history. No pilot question has been run through a retriever or the gate |
| Labelling guide | Version 1, kept as `labeling_guide_v1.md`, SHA-256 `d68fcde60f2b10014731e0439904d41e0c97e6c572d2205ecfa2dafbe279fb59` |
| Dataset version | `0.2.0` |
| Question set SHA-256 | `27279db53f2bd4e624d41ca7cf6b97daa2d491cb2c265f0ff22d284ce5821bb5`, unchanged since Milestone 1 |
| Labels SHA-256 | `a577803c4864cc90e070471e201e21bba3937d9af59daa441058d3fe0488fd70` |
| Frozen at | 2026-11-01T16:08:13Z |
| `independent_human_labels` | `false` |
| `labels_blind_to_author_intent` | `false` |

That guide snapshot was taken after the freeze. Its rules match what the labels used. A status note, the `labeler` row and the freeze and compare commands were added after the freeze.

The record is in `backend/evaluation/rag_v2/pilot/labels.freeze.json`. It is an uncommitted local file, so it detects accidental change, not deliberate tampering. A signed or pushed commit would make it stronger.

## Validation results

| Check | Result |
| --- | --- |
| Labelled rows | 30 of 30 |
| Schema violations | 0 |
| Document IDs | All exist. No superseded document is listed as relevant |
| CSV shape | 30 rows, each with 10 fields |
| Question hash | Unchanged |
| Labeller identity | One exact AI identity on all 30 rows |
| Compare before freeze | Refused: `labels are not frozen` |
| Second freeze | Refused: `labels are already frozen` |

The validator proves that labels are well formed. It cannot prove that they are right.

| Measure | Distribution |
| --- | --- |
| Class | paraphrase 7, symptom 5, near_domain 5, ambiguous 4, out_of_domain 3, multi_doc 3, contradictory 3 |
| Answerability | answerable 22, not_answerable 6, partial 2 |
| Flag | none 28, conflict 1, superseded 1 |
| Confidence | high 20, medium 8, low 2 |

## Comparison with author intent

This is a diagnostic, not inter-annotator agreement: one model wrote both sides.

| Measure | Result |
| --- | --- |
| Rows identical on every label field | 27 of 30 |
| Query class | 29 of 30 |
| Answerability | 29 of 30 |
| Exact primary set | 27 of 30 |
| Expected flag | 30 of 30 |
| Confidence | 25 of 30 |
| Same documents named, primary or supporting | 30 of 30 |

Both files name the same documents on every row. All three disagreements concern what role a document plays. No label was changed after the comparison.

### p-001: `traffic dropped suddenly this morning`

| | Answerability | Primary | Supporting |
| --- | --- | --- | --- |
| Frozen label | `answerable` | RB-EVID-INSUFFICIENT-001 | |
| Author intent | `partial` | | RB-EVID-INSUFFICIENT-001 |

**The frozen label fits the guide better, and the evidence is weak either way.** The guide sends vague incidents to this runbook, and its first symptom is that the data "does not identify a mechanism". However, no runbook covers a traffic drop. The real finding is a flaw in the guide: this rule can make almost any vague incident `answerable`. p-028 has the same problem.

### p-004: `a secret was rotated last night and now the vendor API rejects all our calls`

| | Class | Primary | Supporting |
| --- | --- | --- | --- |
| Frozen label | `paraphrase` | RB-DEPLOY-CONFIG-002 | RB-EXT-PROVIDER-001 |
| Author intent | `multi_doc` | RB-DEPLOY-CONFIG-002, RB-EXT-PROVIDER-001 | |

**The runbooks support the frozen documents.** RB-DEPLOY-CONFIG-002 says to check "whether a rotated secret reached every consumer". RB-EXT-PROVIDER-001 covers an outage, mentions credentials only as something to rule out, and advises opening a provider support case, which would be the wrong first move here. The class is less clear: the question uses the runbook's own term, so `paraphrase` is imperfect too. As a test of multi-document retrieval, this question does not work and should be rewritten.

### p-018: `the vendor is throttling us, do we switch client retries off or only slow them down`

| | Primary | Supporting | Flag |
| --- | --- | --- | --- |
| Frozen label | RB-EXT-RATELIMIT-002 | RB-APP-RETRY-002 | `conflict` |
| Author intent | RB-APP-RETRY-002, RB-EXT-RATELIMIT-002 | | `conflict` |

**The runbook text supports the frozen label, but this is a policy question.** RB-EXT-RATELIMIT-002 answers it directly: "do not switch retries off". RB-APP-RETRY-002 limits itself to "self-inflicted overload" and points to the other runbook for provider throttling. The conflict still reaches a reader, because the engine reports `conflicts_with` even when the counterpart was not retrieved (`engine.py`, `_conflicts`).

The regression set treats this pair as both relevant, so the two datasets now differ. If retrieved conflicting runbooks should always appear together, the author's reading is better. This needs one written rule before the larger dataset is labelled.

## Uncertain cases

| Row | Confidence | Why |
| --- | --- | --- |
| p-001 | Low | No runbook for a traffic drop. See above |
| p-028 | Low | No authentication runbook. Treated like p-001, but could be `near_domain` and `partial` |
| p-002 | Medium | Disk pressure is not covered. Only the node and eviction steps carry over |
| p-004 | Medium | See above |
| p-015 | Medium | Vague. Pool and lock problems are the plausible first looks |
| p-016 | Medium | One RB-LAT-P95-001 step mentions CPU throttling. The `cgroup` tag on RB-MEM-OOM-001 is a false lead |
| p-018 | Medium | See above |
| p-021 | Medium | Memory and latency runbooks are first looks. Restart runbooks support them |
| p-023 | Medium | The certificate is the likely cause. The probe runbook explains how it reaches readiness |
| p-030 | Medium | Only generic steps could apply, and none reaches a 404 cause |

## Known bias and limitations

| Limitation | Effect |
| --- | --- |
| One model wrote the corpus-derived questions, the labels and the intent | Shared errors stay invisible, so agreement cannot detect them |
| Labels were not blind to intent | Agreement is inflated by an unknown amount |
| Questions were written after reading the corpus | Wording may be shaped by it. It may also avoid runbook terms too deliberately |
| Same corpus author as the regression set | The earlier single-author risk remains |
| 30 rows, with 3 to 7 per class | Too few for any statistical claim. One row moves a class by 14 to 33 points |
| Class counts were chosen, not observed | Overall figures would not reflect a real incident mix |
| 20 synthetic documents | Findings may not transfer to a real corpus |
| The guide's vague-incident rule is too broad | `answerable` may be overstated on ambiguous rows |
| Regression and pilot treat conflict pairs differently | The same behaviour could score differently between them |
| The freeze is an uncommitted local file | It detects accidents, not deliberate edits |
| Guide version 1 contained an example close to p-024's answer | That row's label is weaker evidence. Fixed in version 2 |

## Guide version 2

The [guide](RAG_LABELING_GUIDE.md) now carries these rules. The frozen pilot was not relabelled.

| Change | Rule |
| --- | --- |
| Vague incidents | `RB-EVID-INSUFFICIENT-001` is primary only when the question is itself about missing evidence |
| Conflicting runbooks | A runbook moves to supporting only if its own text rules out a situation the question settles. Otherwise both are primary. The `conflict` flag stays either way |
| Scoring | Strict and lenient recall are always reported together. `partial` rows have their own false-acceptance rule |
| Leak removed | The status-page example replaces one that resembled p-024, and the link to these results is gone |

Under version 2, p-001 and p-028 would most likely become `partial`, which matches the author intent on p-001. p-004 and p-018 would stay as frozen. **These are predictions, and the frozen labels are unchanged.**

Version 2 was written after seeing the disagreements, so it is fitted to them. The pilot cannot validate it, and agreement on these rows in a later relabel is weak evidence. p-018 is weakest, because the corpus has only one conflicting pair, so the guide's example is that same pair. The test of version 2 is whether it gives consistent labels on new questions.

## Exact next steps for paraphrase retrieval

The evidence so far is that paraphrases are lost at the gate, not in ranking. None of the steps below has started.

1. **Fix the labelling rules.** Done in guide version 2.
2. **Run a fresh-context relabel of the pilot.** This tests the [dataset process](RAG_DATASET_PROCESS.md). Disagreements on rows other than p-001, p-004, p-018 and p-028 are the most informative.
3. **Generate and freeze the larger dataset.** Keep development and provisional holdout rows apart. The pilot joins development only.
4. **Extend the evaluation harness before any tuning.** Add a true gate-off mode, a random baseline, false acceptance on negatives, Wilson intervals, per-class results, and strict and lenient recall.
5. **Separate the gate decision from ranking in the harness.** Without this, Phase 2 cannot test them separately.
6. **Measure the baseline on development rows.** This will give the first separate figure for near-domain refusals.
7. **Run the synonym experiment on development rows.** Compare no expansion, ranking only, gate only and both, using context-scoped entries. Keep expansion terms out of the gate's denominator unless that is the variable being tested.
8. **Return for your embedding decision.** Bring the Phase 3 proposal with evidence from step 7. No model is downloaded without your approval.
9. **Evaluate once on the provisional holdout.** Name at most three candidates first. Report results as provisional and AI-labelled.

Issue #18 still blocks Phase 7B and is unaffected by this work.
