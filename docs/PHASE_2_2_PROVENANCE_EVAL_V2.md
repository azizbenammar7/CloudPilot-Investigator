# Phase 2.2 milestone 4: offline provenance evaluation v2

> These metrics evaluate deterministic scoring logic on synthetic labelled fixtures. They do not measure LLM accuracy,
> hallucination rate, semantic support or real-agent grounding.

**Status:** offline only. The citation ledger stays off by default; owner approval M1 and gates G1–G5 are not granted.
No Cominty call, operational database, server restart or feature flag was used. This document covers milestone 4
only; the preflight is milestone 5 (`docs/PHASE_2_2_LEDGER_PREFLIGHT.md`).

## Question answered

Given a synthetic report, a synthetic ledger history and a provenance scope, does the production pipeline give the
hand-labelled answer? The pipeline is `citation_provenance.verify_report`, which runs the store's read-only snapshot,
the unchanged Phase 2.1 checker and `assess`.

## Architecture

```text
fixtures_v2.json ──strict loader (app/citation_eval_v2.load_fixtures)──▶ fixtures
   │
   └─ per scenario (evaluation/citation_provenance_v2.py):
        fresh TemporaryDirectory ─▶ new SQLite file with only the fixture's synthetic audit + ledger rows
        citation_provenance.verify_report(report, ProvenanceScope, path=<that file>, index=<authoritative index>)
        directory deleted
   │
   └─ app/citation_eval_v2.summarize(fixtures, predictions) ─▶ JSON report / text_report
```

- **No parallel classifier.** Scope completeness, attribution and classification all come from production code. The
  evaluator only compares labels.
- **No other database.** The scenario path is always explicit, so `CLOUDPILOT_DB_PATH` and the flag are never read.
  A test sets both to a sentinel "operational" file and proves it is never opened or changed.
- **No network, LLM or agent.** A test blocks sockets and the run still passes.
- **Output is content-free.** It holds counts, rates and fixture IDs only. Report text, descriptions, citations,
  clients, session labels and their digests never appear, and planted sentinel secrets are tested for.

## Reproduce

```bash
backend/.venv/bin/python scripts/evaluate_citations.py --version v2
```

```bash
backend/.venv/bin/python scripts/evaluate_citations.py --version v2 --json --output /tmp/citation-v2.json
```

Exit status: 0 all scenarios pass, 1 a labelled scenario fails, 2 invalid arguments or an invalid fixture file.
`python scripts/evaluate_citations.py` with no `--version` is the unchanged Phase 2.1 evaluation (45/45), and its
output is byte-identical to `main`.

## Fixtures (40 scenarios, 27 categories, 56 labelled findings)

All are synthetic and hand-labelled. None comes from a Cominty run or the operational database, and none was tuned on
the RAG sealed holdout.

| Situation | Scenario ids |
| --- | --- |
| Retrieved in the selected session | `in-scope-single`, `in-scope-conflicting-guidance`, `in-scope-and-elsewhere`, `superseded-document-in-scope` |
| Retrieved twice in the session | `in-scope-retrieved-twice` (both audit ids) |
| Only in another session / another client | `other-session-only`, `other-client-only` |
| Absent from a complete bounded range | `absent-complete-range`, `absent-retrieved-before-lower-bound`, `absent-retrieved-after-upper-bound` |
| Different corpus fingerprint | `other-fingerprint-elsewhere`, `scope-under-other-fingerprint` |
| Missing ledger evidence | `missing-database`, `missing-ledger-tables` |
| Legacy search audit row | `legacy-search-row-in-range`, `legacy-search-row-outside-range` |
| Ledger disabled then re-enabled | `ledger-disabled-then-reenabled`, `ledger-reenabled-range-after-gap` |
| Empty scope | `empty-scope` |
| Unauthenticated retrieval | `unauthenticated-retrieval-outside` |
| Authenticated without a validated session | `authenticated-no-session-same-client`, `authenticated-no-session-other-client` |
| Spoofed session header | `spoofed-session-header-single-request`, `spoofed-session-digest-other-client` |
| Multiple fingerprints | `multiple-fingerprints` |
| NULL fingerprint from a failed search | `null-fingerprint-only`, `null-fingerprint-with-success` |
| Duplicate citations | `duplicate-citations` |
| Malformed / unknown identifier | `malformed-identifier`, `unknown-identifier` |
| Mixed valid and invalid | `mixed-valid-invalid`, `mixed-valid-invalid-incomplete` |
| All four statuses in one report | `four-provenance-statuses` |
| Irrelevant valid citations in range | `irrelevant-valid-citations-in-range` |
| Zero-result retrievals | `zero-result-retrievals` |
| Shared 8-character session prefix | `shared-session-prefix` |
| No citations | `no-citations`, `no-citations-incomplete-scope` |
| Count disagreement; non-search audit rows | `ledger-count-disagrees`, `non-search-audit-rows-are-not-gaps` |

## Results on the checked-in fixtures

| Metric | Value | Denominator |
| --- | --- | --- |
| Scenarios passed | 40/40 | scenarios |
| Findings examined (Phase 2.1) | 56 (labelled 56; missing 0, extra 0) | findings |
| Identifier status / reason accuracy | 1.0 / 1.0 | 56 identifier slots |
| Valid identifiers (eligible for provenance) | 49 (47 first occurrences) | findings |
| `retrieved_in_scope` / `retrieved_out_of_scope` / `not_retrieved` / `unverifiable` | 16 / 6 / 10 / 17 | eligible findings |
| Provenance accuracy / reason accuracy | 1.0 / 1.0 | 49 provenance slots |
| Audit-id accuracy | 1.0 | 16 in-scope slots |
| Per-status precision and recall | 1.0 for each status | per-status predicted / support |
| Missing / unexpected provenance predictions | 0 / 0 | |
| Scope completeness rate | 0.675 (27/40 complete) | scenarios |
| Scope label accuracy | 1.0 | 40 scenarios |

Undefined rates are `null`, never 0 or 1. For example, provenance accuracy is `null` for a set with only invalid
identifiers. The confusion matrix includes `none` for missing or unexpected predictions.

## What these numbers mean, and what they do not

- **Agreement, not generalization.** 100% agreement says that the classifier and the labels, both written in this
  project from the same contract, agree on these 40 cases. It is not evidence that the classifier generalizes, and it
  says nothing about any real report or agent.
- **Retrieval, not support.** `retrieved_in_scope` means a chunk was returned in the selected session. It does not
  mean that the chunk is relevant, that it supports the sentence, or that the report is true.
- **Not verified on live data.** No operational retrieval has been recorded (M1, G1 not granted). Provenance for live
  Cominty runs therefore stays `unverifiable`.
- **A session is not a run.** A scope is a validated MCP session, never a Cominty run.
- **What would make it fail:** the tests sabotage the production classifier and the scorer, loader and runner in
  temporary copies: gap, ambiguity, empty-scope and multiple-fingerprint checks removed; other sessions trusted;
  incomplete evidence made `not_retrieved`; other fingerprints treated as out-of-scope; null rates turned into 0;
  scope ignored when a scenario is judged; audit ids not compared; leaks. Every sabotage is caught.
