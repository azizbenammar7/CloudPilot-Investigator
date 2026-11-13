# Phase 2.1: Offline citation validation

`backend/app/citation_check.py` checks the runbook citations written in a free-text investigation report against the
authoritative runbook index. It is pure and deterministic. It makes no network or LLM call, writes nothing to SQLite,
has no Cominty dependency, emits no logs or telemetry, and leaves the retrieval algorithm and the citation format
unchanged.

## Three separate questions

| Question | Who answers it |
| --- | --- |
| Does the cited identifier name a chunk that exists in the runbook index? | **This checker** |
| Was that chunk relevant to the incident, and retrieved in this session? | Not answered yet. Needs the Phase 2.2 ledger |
| Does the chunk support the sentence that cites it? Is the conclusion correct? | Not answered. Needs human or later semantic evaluation |

A `valid` result means only that the identifier resolves. It does not mean the agent's reasoning or conclusion is
correct, that the passage is relevant, or that it supports the claim.

## What already existed (reused, not duplicated)

- `grounding._CITATION` is the citation grammar: `DOC-ID@MAJOR.MINOR.PATCH#section-slug:NN`, for example
  `RB-DNS-RESOLVE-001@1.5.0#symptoms:01`. `chunking.chunk_runbook` emits it.
- `grounding.resolve_citation(index, citation)` resolves one citation, or raises `CitationError` with the code
  `malformed`, `unknown_document`, `version_mismatch` or `unknown_chunk`.
- `grounding.validate_packet`, `citation_errors` and `accept_grounding_packet` already check **packet items**: field by
  field against the index, including `content_sha256` and the chunk text. Packets keep using those checks.

What was missing: finding citations in report prose and classifying each one. The checker imports the grammar and the
resolver as they are (a test asserts both are the same objects), so the two cannot drift apart.

## Verification contract

`check_report(report, index, *, expected_fingerprint=None) -> CitationReport`

| Status | Reason codes | Meaning |
| --- | --- | --- |
| `valid` | `resolved` | Matches the grammar and resolves **exactly** to a chunk in the index. Notes: `superseded_document`, `quarantined_document` |
| `malformed` | `syntax`, `lookalike_characters` | An attempted citation that breaks the grammar. `lookalike_characters` means it only matches after Unicode folding (zero-width characters, full-width letters, Unicode hyphens) |
| `unknown` | `unknown_document` | Well formed, but the document ID is not in the index |
| `inconsistent` | `version_mismatch`, `unknown_section`, `unknown_ordinal`, `noncanonical_ordinal` | The document is in the index, but the cited version, section or ordinal conflicts with it |
| `unverifiable` | `source_unavailable`, `source_set_mismatch`, `resolution_error` | There is not enough evidence to judge: no index, an index other than the one the report was written against, or a resolver failure |

### Rules

- **Exact matches only.** The checker never normalises a citation toward a match. `symptoms:001` is
  `noncanonical_ordinal` even though `symptoms:01` exists. Unicode folding is used only to *recognise* an attempted
  citation, never to resolve one.
- **Unknown does not mean fabricated.** The index is the complete shipped corpus for one fingerprint, but a citation
  may come from another corpus, such as the adversarial set or an earlier or later revision. So the checker reports
  `unknown`, never "fabricated".
- **A version mismatch is a conflict, not proof of tampering.** The corpus keeps one version per document and no
  history. `RB-DNS-RESOLVE-001@1.4.0` conflicts with the current `1.5.0`, but it may be stale rather than altered.
  If the caller passes `expected_fingerprint` equal to the index fingerprint, staleness against this source set is
  ruled out.
- **Fail closed.** If the index is missing or is not exactly a `KnowledgeIndex`, if the asserted fingerprint differs
  or is invalid, or if the resolver raises or returns a different chunk than the one cited, every well-formed
  citation is `unverifiable`. None is ever `valid`. Syntax is judged in every case.
- **Input errors.** Non-`str` input (including `str` subclasses) gives `report_not_text`. Input over 200,000
  characters gives `report_too_large`. An invalid `expected_fingerprint` gives `fingerprint_invalid`. An internal
  failure gives `checker_failure` with no findings. The function never raises.
- **No leaks.** A finding holds offsets into the caller's own report, a status, a fixed reason code, and only
  identifiers taken from the index: the `citation` when valid, and the `doc_id` when the document is known. Report
  text is never copied into a finding, `summary()` or `to_dict()`.
- **Duplicates.** Every occurrence is a finding. `duplicate_of` points to the first identical token.
  `summary()` reports `citations_examined`, `unique_citations` and `duplicates`.

### Extraction assumptions

A citation is a standalone token. Tokens are split on whitespace, brackets, quotes, `,;|`, and Markdown emphasis
characters. Leading and trailing `.:!?` are trimmed, so `[x](RB-…:01)`, `` `RB-…:01` `` and `RB-…:01.` all work. A
token counts as an attempted citation when it is well formed, or when it has a document-ID-like part (letters,
hyphenated parts and a three-digit suffix) directly before `@` or `#`.

## Offline evaluation

```bash
backend/.venv/bin/python scripts/evaluate_citations.py                      # prints metrics; exit 1 if a fixture fails
backend/.venv/bin/python scripts/evaluate_citations.py --output /tmp/c.json # also writes the JSON report
cd backend && PYTHONPATH=. .venv/bin/pytest -q tests/test_citation_check.py tests/test_citation_eval.py
```

The fixtures are in `backend/evaluation/citation/fixtures_v1.json`: 45 hand-labelled synthetic reports in 10
categories, with 50 labelled citations. The script writes nothing unless `--output` is given. It does not use or touch
the RAG sealed holdout or any checked-in evaluation report. The evaluation reports the number of citations examined,
counts per status, status accuracy and reason accuracy (predictions are aligned by position, and a missing or extra
finding counts as an error), precision and recall per status, and a confusion matrix.

Current result: 45/45 fixtures pass, with status accuracy 1.0 and reason accuracy 1.0 over 50 citations.

These are **citation-reference validation metrics**. They are not agent accuracy, evidence relevance, factual
correctness or a hallucination rate. The same author wrote the fixtures and the checker, so 1.0 shows that the checker
meets its own specification, not that it generalises. Sabotage tests check that the harness notices broken
verification: a resolver that accepts everything, a skipped resolution step, a permissive grammar, disabled lookalike
detection, or a mislabelled fixture each makes fixtures fail.

## Known limitations

- **Only the declared token shape is recognised.**
  - A bare document ID (`RB-DNS-RESOLVE-001`) is not checked.
  - A citation split by spaces (`RB-… @ 1.5.0 # …`) is not detected.
  - Citations glued to other text (`Source:RB-…`, `…:01/RB-…`, inside a URL) are `malformed`.
  - An email address with a three-digit suffix, such as `team-ops-001@example.com`, is a false-positive `malformed`.
- **No content binding.** Report prose that paraphrases or misquotes a passage is not compared with the chunk text.
  Packet items do get a content-hash check, in `validate_packet`.
- **No provenance.** The checker cannot tell whether a cited chunk was retrieved in this run or in this MCP session,
  or whether it was ever shown to the agent. A real identifier copied from elsewhere or from another session counts as
  `valid`. Detecting that needs the Phase 2.2 retrieval ledger.
- **No version history.** For the same reason, `version_mismatch` cannot separate a stale citation from an altered
  one.
- **Integration.** The checker is not wired into the API, the MCP server or the Agent Lab yet. No interface changed.

## Integration with the Phase 2.2 citation ledger

The ledger will record, for each `search_runbooks` call, which citations were returned to which MCP session and run,
together with the index fingerprint. A report check will then compose two steps:

1. `check_report(report, index, expected_fingerprint=<ledger fingerprint>)` decides whether an identifier is a real
   chunk of the source set that run used. This module does that today.
2. A ledger lookup decides whether a `valid` citation was actually retrieved in that run and session: retrieved,
   not retrieved, or retrieved in another session.

The findings' offsets, reason codes and `duplicate_of` links are meant to be the keys for that join. The checker
itself stays stateless.
