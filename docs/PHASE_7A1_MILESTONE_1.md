# Phase 7A.1 Milestone 1: audit, skills inventory and labelling pilot

> **Update, 2026-11-01:** the owner chose AI labelling. See the [pilot results](PHASE_7A1_PILOT_LABELING.md) and the [dataset process](RAG_DATASET_PROCESS.md). Sections 4 and 5 below are kept as the original proposal.

**Status when written: awaiting labels and decisions.** No retrieval behaviour changed. No synonym, threshold, model or dependency work has started. The sealed holdout does not exist yet.

The main finding is that a better gate threshold alone cannot fix paraphrase recall. On dev rows, paraphrases and negatives overlap on the gate's own signal, and the current 0.35 clears the highest dev negative by 0.01.

## 1. Repository truth

Evidence collected 2026-10-31.

| Item | Verified state | Evidence |
| --- | --- | --- |
| Remote | `azizbenammar7/CloudPilot-Investigator` | `git remote -v` |
| Base | `origin/main` = `d89bad7`, as you expected | `git rev-parse origin/main` after fetch |
| Work branch | `claude/phase-7a1-semantic-retrieval`, created from `d89bad7` | `git switch -c` output |
| Previous branch | `claude/phase-7a-hardening` differs in history only: its tree equals `origin/main` | Empty `git diff HEAD origin/main` |
| Worktree | Linked worktree, clean before work began. No other checkout was touched | `git status`, repo-facts helper |
| PRs #16 and #17 | Merged 2026-10-30 and 2026-10-31 | `gh pr list` |
| Issue #18 | Open, untouched, still blocks Phase 7B | `gh issue view 18` |
| Tests | 407 passed before this work (Python 3.13) | `pytest -q` |
| Benchmark baseline | Reproduced: held-out R@5 0.7179, MRR 0.7179, abstention 1.0, with no `FAIL` lines from `--check` | `scripts/evaluate_rag.py --check` |
| Embedding libraries | None installed | `report.environment` |

`git fetch` ran once, before the audit skill's no-fetch rule had loaded. It updated remote-tracking refs only, and creating the branch from the latest main needed it anyway.

| Stale claim | Reality |
| --- | --- |
| `CLAUDE.md`: "42 tests" | 407 tests |
| `CLAUDE.md`: 8 MCP tools | Phase 7A docs refer to a 10-tool contract. Not reconciled here, because MCP is out of scope |
| `CLAUDE.md` status dated 2026-10-23 | Predates at least Phases 6A to 7A, which merged from 2026-10-29 |

`CLAUDE.md` was left unchanged because it is outside this phase.

## 2. Skills inventory

| Need | Skill | Status |
| --- | --- | --- |
| Repository analysis | `repository-audit` | Read and used, including its helper and report template |
| Test-driven development | `superpowers-test-driven-development` | Read and used. Red confirmed before implementation |
| Verification | `superpowers-verification-before-completion` | Read and used |
| GitHub PR workflow | `superpowers-finishing-a-development-branch` | Opening section read. Applies at Phase 6 |
| Code review | `superpowers-requesting-code-review` | Opening section read. Applies at Phase 6 |
| Security review | `security-review` | Built-in. **Not read**: invoking it runs a review, and there is no security-relevant change yet |
| Retrieval evaluation and AI engineering | None installed | A search of installed skills and plugins found nothing specific. This work follows the repository's own method |
| Python development | None applicable | `fastapi-scaffolder` targets a different codebase, so it was not used |

## 3. Benchmark and gate audit

### Where recall is lost

The published numbers are correct, and the gate is the bottleneck. These dev-row figures use the best chunk's coverage per query:

| Class (dev) | n | Min | Median | Max | Below 0.35 |
| --- | --- | --- | --- | --- | --- |
| exact | 8 | 1.000 | 1.000 | 1.000 | 0 |
| near_miss | 5 | 0.611 | 0.718 | 1.000 | 0 |
| multi_doc | 5 | 0.416 | 0.431 | 0.812 | 0 |
| **paraphrase** | 10 | 0.177 | 0.273 | 0.527 | **6** |
| **negative** | 8 | 0.000 | 0.093 | 0.340 | **8** |

| Threshold | Paraphrases kept | Negatives refused |
| --- | --- | --- |
| 0.15 | 10 of 10 | 4 of 8 |
| 0.25 | 7 of 10 | 7 of 8 |
| 0.35 (current) | 4 of 10 | 8 of 8 |

Separability is an AUC of 0.81 on 18 rows, which is descriptive only. The value 0.35 sits just above one dev negative at 0.34, so it is fitted closely to very few rows.

### Weaknesses in the current benchmark

| Finding | Consequence | Response |
| --- | --- | --- |
| Held-out misses are printed verbatim in `RAG_EVALUATION_RESULTS.md` | The 71.8% and 10% figures are no longer unbiased | Keep as a regression set, as you decided |
| Abstention 8 of 8 has a 95% Wilson interval of 0.68 to 1.00 | "100% abstention" claims far more than the data shows | Report intervals |
| Paraphrase 1 of 10 has an interval of 0.02 to 0.40 | The true rate is poorly known | Larger classes |
| `negative` mixes off-topic and near-domain rows | Easy refusals can hide hard ones | Separate classes |
| Relevance is binary | No distinction between "answers it" and "helps" | Primary and supporting labels |
| `irrelevant_result_rate` counts answerable queries only | Documents returned on negatives are not measured as false acceptance | Add the metric in Phase 4 |
| No random baseline or peak memory figure | Requested comparisons are missing | Add in Phase 4 |
| `min_coverage=0.0` is not truly gate-off | Chunks with a zero score still drop out | Separate the gate from ranking in Phase 2 |
| Same author wrote corpus, queries and labels | Vocabulary overlap may flatter results | Your labels, and your holdout questions |

### Traps for Phase 2

- **Synonym expansion can distort the gate.** The gate divides by the query's IDF weight, and unknown terms weigh the most. Adding expansion terms to the query changes that denominator, so ranking expansion and gate expansion need separate experiments.
- **An embedding ranker alone will not help.** With the lexical gate in place, most paraphrases would still be dropped before ranking matters. A semantic candidate needs its own relevance signal.

## 4. Dataset design

| Set | Purpose | Author | Who may see it |
| --- | --- | --- | --- |
| Regression (`rag/queries.json`) | Catch regressions. Unchanged | Existing | Everyone |
| Pilot (`rag_v2/pilot/`) | Test the labelling guide | Claude questions, your labels | Everyone. May join dev, never the holdout |
| Development (proposed) | Tune synonyms and thresholds | Claude and you, your labels | Everyone |
| Sealed holdout (proposed) | One final comparison | **You, without Claude** | You only, until opened |

### Pilot

There are 30 questions across the seven requested classes, with all label columns empty. They were written after reading the corpus, so their wording may be shaped by it, and they are not independent of the system's author. No question was run through any retriever, so none was chosen for how the engine handles it. Stem overlap with the regression set peaks at 0.36 against a limit of 0.6. That check cannot catch a same-meaning rewording, so please flag any you notice.

`author_intent.csv` holds Claude's intended answers. It exists to find unclear guidance after you finish. Agreement with it is **not** inter-annotator agreement, which would need a second human.

| Field | Value |
| --- | --- |
| Version | `0.1.0`, not frozen |
| Question set SHA-256 | `27279db53f2bd4e624d41ca7cf6b97daa2d491cb2c265f0ff22d284ce5821bb5` |
| Provenance | `backend/evaluation/rag_v2/pilot/manifest.json` |

### Proposed sealed holdout

**Who writes it.** I recommend you write these questions, without Claude. Any question I write is known to the session doing the tuning, which breaks the seal whatever the file permissions say. A separate Claude session would be weaker, because it shares the same vocabulary habits.

**Size.** The figures below are 95% Wilson intervals.

| Claim you want to make | Rows needed | Interval |
| --- | --- | --- |
| Refusals are at least about 90% | 35 negatives, all refused | 0.90 to 1.00 |
| Recall near 70%, within about ±9 points | 90 answerable | 0.60 to 0.79 |
| Per-class recall, within about ±16 points | 30 in the class | 0.52 to 0.83 |

| Class | Proposed rows |
| --- | --- |
| Paraphrase | 30 |
| Symptom | 20 |
| Near-domain | 25 |
| Out-of-domain | 15 |
| Ambiguous | 15 |
| Multi-document | 15 |
| Contradictory | 10 |
| **Total** | **130** |

Some near-domain rows will be labelled `partial`, so the negative count may fall below 40 and should stay at 35 or more. These are minimums for the claims above, and they remain small for per-class comparisons between strategies.

**Protocol.**

1. Finish the guide using the pilot.
2. Write and label the holdout outside this repository, at a path you never give Claude.
3. Commit only a manifest: version, provenance, row counts and SHA-256.
4. Name the candidates in advance, at most three, before opening it.
5. You run a one-shot evaluator that prints aggregate metrics only, never question text.
6. Record each opening. After one, the holdout cannot inform further tuning, and new tuning needs a new holdout.

The path staying private is a rule, not a technical barrier: a local agent with file access could read it. An encrypted file with a passphrase only you hold closes that gap.

## 5. Decisions needed from you

1. **Pilot labels.** Label `labels.csv` using the [labelling guide](RAG_LABELING_GUIDE.md). I expect this to take 30 to 45 minutes.
2. **Holdout author.** Confirm that you will write it. I recommend this.
3. **Holdout size.** Accept 130 rows or set another number. I expect about two to three hours of labelling.

## 6. Unchanged in this milestone

No change was made to retrieval code, the corpus, `queries.json`, MCP tools, authorization, `docs/evidence/` or dependencies. There were no Cominty calls, no agent runs and no downloads. Issue #18 remains open. Nothing is committed or pushed.

Validation after this work: 445 backend tests pass (407 existing plus 38 new), and the retrieval, safety and agent evaluation scripts all exit 0. Copying `author_intent.csv` over the sheet is rejected on all 30 rows, and editing a question is caught by the manifest hash. Frontend tests and `pip-audit` were not run, because no frontend file or dependency changed. CI uses Python 3.12, and this work ran only on 3.13.

The new labelling code is at `backend/evaluation/labeling.py`, deliberately outside `app/knowledge/`. The closed import list there does not include `csv`, and a safety test should not be widened for dataset tooling.
