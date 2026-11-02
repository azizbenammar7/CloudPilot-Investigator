# RAG labelling guide (Phase 7A.1)

**Guide version:** 2

You are deciding what a correct retrieval result looks like. The labels define "correct" for every later metric, so nothing here depends on how any retriever behaves.

> **Pilot status:** the pilot sheet was labelled under guide version 1 and is frozen, so do not edit it. This version applies to all later labelling.

## Before you start

- Label `backend/evaluation/rag_v2/pilot/labels.csv`. It opens in Numbers or Excel; save it back as CSV.
- Keep `backend/evaluation/rag_v2/pilot/runbook_catalog.md` open. It lists every runbook with its symptoms. Open the runbook itself when the symptoms do not settle a label.
- **Do not open `author_intent.csv` until you have finished.** It holds what Claude intended each question to test. It is model output, not a label, and seeing it would anchor you.
- **Do not run a pilot question through `scripts/knowledge.py search` before labelling.** Seeing a result biases the judgement.
- Do not ask Claude what a label should be. Use `notes` instead, and the disagreement becomes useful data.

Row order and IDs come from a hash, so they tell you nothing about the intended class.

## The columns

| Column | Fill in |
| --- | --- |
| `query_class` | One of the seven classes below |
| `answerability` | `answerable`, `partial` or `not_answerable` |
| `primary_docs` | Runbooks that answer the question, separated by `;` |
| `supporting_docs` | Runbooks that help but do not answer it alone, separated by `;` |
| `expected_flag` | `none`, `conflict`, `superseded` or `both` |
| `confidence` | `high`, `medium` or `low` |
| `labeler` | Who labelled the row. A human sheet rejects model names. An AI sheet must carry its one declared AI identity |
| `notes` | Anything odd. Optional, and a note alone does not count as labelling a row |

## Deciding relevance

Ask one question for each candidate runbook: **would I hand this to the on-call engineer who asked this?**

| Your answer | Label |
| --- | --- |
| Yes, it gives them the right next diagnostic step | `primary_docs` |
| As a second tab: useful context, but not enough alone | `supporting_docs` |
| No | Leave it out, however many words it shares with the question |

Shared vocabulary is not relevance. A runbook that reads a provider's status page does not answer how to build a status page for our own customers, even though both say "status page".

## Deciding answerability

| Value | Meaning | Document rule |
| --- | --- | --- |
| `answerable` | At least one runbook directly addresses the question | One or more primary |
| `partial` | Nothing addresses it directly, but something helps | No primary, one or more supporting |
| `not_answerable` | No runbook leaves the engineer better off. The system should refuse | No documents at all |

The rule that matters most: when in doubt between `partial` and `not_answerable`, ask whether returning that runbook would help or would mislead. If it would mislead, use `not_answerable`.

## Query classes

Choose the class that names the main difficulty of the question.

| Class | Use it when |
| --- | --- |
| `paraphrase` | Plain language that describes a known problem without the runbook's terms |
| `symptom` | Technical evidence such as a log line, metric or error message |
| `near_domain` | Sounds like SRE work, but the corpus does not really cover it |
| `out_of_domain` | Not an operations question, even if it shares words with one |
| `ambiguous` | Too vague to choose one mechanism. Several causes are plausible |
| `multi_doc` | A real answer needs two or more runbooks together |
| `contradictory` | The evidence disagrees, or the question must pick between conflicting guidance |

## Vague incidents

`RB-EVID-INSUFFICIENT-001` tells a responder how to act without enough evidence. It does not explain any incident, so it must not make a vague question answerable by itself.

| Situation | Label |
| --- | --- |
| The question itself is about missing or unclear evidence | `answerable`, with `RB-EVID-INSUFFICIENT-001` as primary |
| Vague, but it names a component or symptom that a runbook covers | `answerable`, with those runbooks as primary. Up to four is reasonable. `RB-EVID-INSUFFICIENT-001` may be supporting, never primary |
| Vague, and no runbook covers a likely mechanism | `partial`, with `RB-EVID-INSUFFICIENT-001` as supporting |

| Question | Answerability | Primary | Supporting |
| --- | --- | --- | --- |
| `we do not have enough data to say what went wrong` | `answerable` | `RB-EVID-INSUFFICIENT-001` | |
| `memory problem` | `answerable` | `RB-MEM-OOM-001;RB-MEM-NODE-002` | |
| `the nightly billing export did not finish` | `partial` | | `RB-EVID-INSUFFICIENT-001` |

## Expected flags

| Value | Use it when |
| --- | --- |
| `none` | Neither case below applies. Almost every row |
| `conflict` | The question touches a runbook that the catalog marks as conflicting. See the next section |
| `superseded` | The question points at withdrawn guidance |
| `both` | Both apply |

Never list a superseded runbook as primary or supporting. The engine withholds those by design, so counting one as relevant would make recall impossible to reach. Use the flag.

## Conflicting runbooks

First ask whether the question settles which situation applies. Then ask whether either runbook's own text rules that situation out.

| Situation | Label |
| --- | --- |
| The question settles it, and one runbook's text says it does not apply there | The applicable runbook is primary, the other is supporting |
| The question does not settle it | Both are primary |

The flag is `conflict` in both cases, because the reader must still see that the runbooks disagree. Only a runbook's own statement of scope can move it to supporting. Never choose because one answer seems better: conflicting guidance is reported to a person and is not resolved by labelling.

| Question | Primary | Supporting | Flag |
| --- | --- | --- | --- |
| `should client retries be disabled when a provider is throttling` | `RB-EXT-RATELIMIT-002` | `RB-APP-RETRY-002` | `conflict` |
| `disable retries or keep bounded retries with back-off` | `RB-APP-RETRY-002;RB-EXT-RATELIMIT-002` | | `conflict` |

The regression set predates this rule and lists some such pairs as equally relevant. It stays unchanged.

## How labels are scored

Label what is true of the question. Never choose a label to help a metric. Later evaluation will read your labels this way:

| Measure | Meaning |
| --- | --- |
| Strict recall | Share of primary documents retrieved. `partial` and `not_answerable` rows have none, so they are left out |
| Lenient recall | Share of primary and supporting documents retrieved. `not_answerable` rows are left out |
| Refusal | On `not_answerable` rows, returning any document is a false acceptance |
| `partial` rows | Refusing is acceptable, and so is returning a supporting document. Returning any other document is a false acceptance |
| Flags | Scored apart from recall: was the conflict or withdrawn guidance reported? |

Strict and lenient recall are always reported together, so a dispute over a document's role stays visible.

## Worked examples

These come from the public regression set, so they reveal nothing about the pilot.

| Question | Class | Answerability | Primary | Flag |
| --- | --- | --- | --- | --- |
| `exit code 137 could be memory or a failed probe` | `multi_doc` | `answerable` | `RB-MEM-OOM-001;RB-K8S-PROBE-002` | `none` |
| `legacy quick fix for connection pool saturation` | `contradictory` | `answerable` | `RB-DB-POOL-002` | `superseded` |
| `kafka consumer group rebalance lag` | `near_domain` | `not_answerable` | | `none` |
| `quarterly sales forecast for EMEA` | `out_of_domain` | `not_answerable` | | `none` |

## Bad questions are useful

If a question is unclear, unrealistic or impossible to label, say so in `notes`, or reword it. Finding that is one purpose of the pilot. After changing any question text, run `refresh` so the manifest records the new question set.

## Check your work

Run this from the repository root. It reports progress and every invalid row:

```bash
backend/.venv/bin/python scripts/rag_labels.py check
```

Only if you deliberately changed a question:

```bash
backend/.venv/bin/python scripts/rag_labels.py refresh
```

To record a checksum once every row is labelled:

```bash
backend/.venv/bin/python scripts/rag_labels.py freeze
```

To compare with `author_intent.csv`, which is refused until the labels are frozen:

```bash
backend/.venv/bin/python scripts/rag_labels.py compare
```
