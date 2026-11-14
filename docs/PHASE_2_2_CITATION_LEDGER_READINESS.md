# Phase 2.2 readiness review: transactional citation ledger

**Status:** planning only. Nothing here is implemented, and this document changes no code, schema, configuration or
evidence. Decisions D5 and L1–L9 were accepted on 2026-11-14 for offline development only; the binding
specification is `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md`. M1 and G1–G5 are unapproved.
**Date:** 2026-11-14.
**Sources:** `main` at `8380eef`, and PR #32 (`integration/agent-security-citation-v1`, head `b1b6c9b`), merged into
`main` as `a945edd` on 2026-11-14. PR #32 holds Phase 7C A1 tool authorization and the Phase 2.1 checker.
**Replaces:** references to `docs/PHASE_7C_CITATION_LEDGER.md` on branch `claude/phase-7c-citation-ledger`. That branch
was not found on `origin` on 2026-11-12 or 2026-11-14, so nothing from it is assumed.

The ledger answers one question that nothing answers today: **was this cited runbook passage actually returned by
`search_runbooks`, to which OAuth client and MCP session, under which index?** It does not judge relevance or semantic
support, and it does not make a Phase 2.1 `valid` result mean "grounded" on its own.

## 1. What exists today (read from source)

| Fact | Where |
| --- | --- |
| `search_runbooks` runs the search first, then writes one audit row through `store.record_runbook_search`. If that write fails, the tool raises a fixed `ToolError` and **no packet is returned** ("No reference data leaves without an audit record"). | `backend/app/mcp_server.py` `search_runbooks` |
| The audit row stores only allowlisted metadata: `query_chars`, `query_ref`, `category`, `k`, `status`, `grounding`, the citation **count** (0–5) and `error`, plus the caller suffix. It stores **no** citation ids, query text or document text. | `store._SEARCH_AUDIT`, `store.record_runbook_search` |
| The write uses `conn(write=True)` (`BEGIN IMMEDIATE`), and the store is the only module that mutates state. Every connection sets `PRAGMA foreign_keys=ON`. | `store.conn`, `CLAUDE.md` |
| Packets with status `reference_found` **and** `conflicting_guidance` both carry `items` and `citations`. Every packet carries `index_fingerprint`. Each item carries `citation`, `doc_id`, `version` and `content_sha256`. `MAX_K` is 5. | `knowledge/grounding.py` (`PACKET_KEYS`, `ITEM_KEYS`, lines 144, 149, 313–314), `runbook_search.MAX_K` |
| The caller suffix is `client=<id> session=<first 8 chars> rpc=<id>`, with each field encoded (#22). In reviewer mode each field is `h:` plus 16 hex characters of an **unkeyed** SHA-256. In-process calls have no transport, so every field is `-` (`NO_CALLER`). | `mcp_server._caller`, `store.caller_suffix`, `store.caller_digest` |
| `client=` is the OAuth client id from the validated access token. With A1 (PR #32) it is also the authorization subject, so it is the strongest identity available. | `mcp_server._caller`; ADR-7C-1 §10 |
| **Base operational schema:** `audit` has only `id, at, actor, action, detail`, so the caller lives only inside `detail`. `principal` and `run_id` columns exist only in the reviewer / `empty` schema, and `_audit` writes them only when `reviewer_sessions` exists. | `store.initialize` (audit table and reviewer migration), `store._audit` |
| `run_id` is a best-effort run window: any `tool_call` written while some `agent_runs` row is `running` gets that id, whichever client made it. Telemetry labels it `correlation_method=run_window`, `confidence=best_effort`. | `store._audit`, `store.record_runbook_search` |
| `reset_sandbox` deletes `agent_runs, investigation_decisions, audit, proposals, logs, deployments, incidents, service` and reseeds. Reviewer sessions cannot be reset. | `store.reset_sandbox` |
| Without a token, `/api/dashboard` serves only `{id, at, actor, action}` of audit rows (Task 1.1, PR #32). Full rows require the admin token on `/api/audit`. | PR #32 `api.py`, `store.public_audit_summary` |
| Phase 2.1 `check_report(report, index, *, expected_fingerprint=None)` is stateless and never raises. It returns findings with `start`, `end`, `status`, `reason`, `citation`, `doc_id`, `notes` and `duplicate_of`. `citation` is set only for `valid` findings and is the index's own canonical string. A wrong `expected_fingerprint` turns well-formed citations into `unverifiable / source_set_mismatch`. | PR #32 `backend/app/citation_check.py`, `docs/PHASE_2_1_CITATION_VALIDATION.md` |

## 2. Documentation assumptions to resolve before implementation

| # | Assumption in the Phase 7C documents | Reality | Resolution |
| --- | --- | --- | --- |
| 1 | A ledger design document and code exist on `claude/phase-7c-citation-ledger` | Not found on `origin` | Design from this review. Do not cite the missing branch. |
| 2 | Retrieval events have an id `rr-…` (evaluation plan §4) | No such id in the code | Use the `search_runbooks` **audit id** as the retrieval key (L1). |
| 3 | A verifier takes `run_id` (`classify_citations(report_text, run_id)`) | The MCP process cannot know the run. `run_id` exists only in the reviewer schema and is a time window. | Scope is a set of retrievals selected by client and session (§3.4). The run link stays `unlinked` unless a verified path appears. |
| 4 | Verifier classes `grounded` / `foreign` / `fabricated` / `edited` | Phase 2.1 implements `valid` / `malformed` / `unknown` / `inconsistent` / `unverifiable` | Keep Phase 2.1 unchanged and add a **separate** provenance layer (§3.7). Never a second `citation_check`. |
| 5 | The ledger can be "keyed by `client=`" | `client=` exists only inside `detail` in the base schema, and is hashed in reviewer mode | Store attribution in ledger columns with the same encoding as the audit suffix (L4). |
| 6 | Only `reference_found` packets carry citations (roadmap item 1 acceptance) | `conflicting_guidance` packets carry them too | Record citations for every packet that has them. |
| 7 | D5: "merge = acceptance" | The feature PR does not exist | Accepted 2026-11-14 with L1–L9 (`docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md`). |
| 8 | A structured report `cloudpilot.citation_report/v1` | Not implemented. Phase 2.1 checks free text. | Not a prerequisite for the ledger. |
| 9 | The ledger is cleared with the sandbox | `reset_sandbox` lists its tables explicitly | Add the ledger tables to the reset (L6). |
| 10 | The packet and the audit are written together | The search runs before the audit write, which stores only a count | Extend the single store write to take the citations (§3.2). |

## 3. Recommendations

### 3.1 Schema (L1, L2)

Two tables in the **base** schema (`CREATE TABLE IF NOT EXISTS` in `store.initialize`), so the ledger works in every
database mode:

```sql
CREATE TABLE IF NOT EXISTS runbook_retrievals (
  audit_id          INTEGER PRIMARY KEY REFERENCES audit(id),
  index_fingerprint TEXT NOT NULL CHECK (length(index_fingerprint) = 64),
  status            TEXT NOT NULL,   -- same allowlist as the audit row
  citation_count    INTEGER NOT NULL CHECK (citation_count BETWEEN 0 AND 5),
  client_ref        TEXT NOT NULL,   -- encoded exactly like the audit suffix field
  session_ref       TEXT NOT NULL,
  attribution       TEXT NOT NULL CHECK (attribution IN ('authenticated', 'unverifiable')),
  run_link          TEXT NOT NULL DEFAULT 'unlinked' CHECK (run_link IN ('unlinked'))
);
CREATE TABLE IF NOT EXISTS runbook_retrieval_citations (
  audit_id  INTEGER NOT NULL REFERENCES runbook_retrievals(audit_id),
  position  INTEGER NOT NULL CHECK (position BETWEEN 1 AND 5),
  citation  TEXT NOT NULL,           -- the index's canonical citation string
  doc_id    TEXT NOT NULL,
  PRIMARY KEY (audit_id, position),
  UNIQUE (audit_id, citation)
);
```

- **Retrieval key:** the audit id. No new identifier is minted.
- **Every search gets a retrieval row**, refusals included (citation count 0). Evidence sufficiency can then be
  computed per retrieval without parsing `detail`. A refusal writes **no** citation rows.
- **What is never stored:** query text, item text, packets, tokens and raw session ids. `content_sha256` is not
  needed: the citation names a version, and the fingerprint names the source set.
- **`run_link`:** fixed at `unlinked` until a verified association exists. A time window must never fill it. Widening
  its `CHECK` later is a reviewed schema change.
- **Foreign keys are enforced:** `store.conn` sets `PRAGMA foreign_keys=ON` on every connection, although no current
  table declares `REFERENCES`. The ledger's foreign keys would therefore be enforced:
  - a ledger row cannot point at a missing audit row;
  - an audit row cannot be deleted while ledger rows reference it, which fixes the reset order (§3.5).

### 3.2 Atomic audit and citation recording (L3)

- Extend `store.record_runbook_search` (or add one store function next to it) so a single `conn(write=True)`
  transaction does all of the following:
  1. validate everything;
  2. insert the audit row;
  3. insert the `runbook_retrievals` row;
  4. insert one `runbook_retrieval_citations` row per packet citation.

  `mcp_server.search_runbooks` passes `packet["citations"]` and `packet["index_fingerprint"]` and returns the packet only
  after that call succeeds.
- **Validate before any insert:**
  - each citation is a `str`;
  - it resolves with `grounding.resolve_citation` against the serving index;
  - it equals that chunk's `citation` exactly;
  - the packet fingerprint equals the serving index fingerprint;
  - there are at most 5 citations, with no duplicates;
  - their number equals the audit field `citations`.

  Any mismatch refuses the whole write.
- **Existing invariant, extended:** no packet leaves without its audit row **and** its ledger rows. A failure raises
  the existing fixed `ToolError`, and nothing is half-written because the transaction rolls back.
- **Tests:**
  - an injected failure on each insert rolls back the audit row and returns no packet;
  - N parallel searches give N audit rows, each with exactly its own citations;
  - a non-index citation is refused;
  - a sentinel query never appears in any table;
  - every Phase 7B allowlist test stays unchanged.

### 3.3 Session and OAuth-client attribution (L4)

- **`client_ref`:** the OAuth client id from the validated token, encoded by `store._caller_field`, the same function
  that builds the audit suffix. Hashed in reviewer mode. Ledger and audit then always agree, and a hidden or forbidden
  tool cannot write here because A1 refuses it before dispatch.
- **`session_ref`:** two choices for the owner.
  - (a) The same 8-character prefix as the audit suffix. It joins directly with audit rows and server logs, but two
    sessions can share a prefix.
  - (b) A 16-hex digest of the **full** session id. Distinct per session; the prefix stays in the audit row for log
    correlation.

  Recommendation: **(b)**. Scopes must not merge two sessions by accident.
- **Run attribution:** none. The MCP and API processes share no request id, and SDK `ToolCall` events are hints.

### 3.4 Unverifiable attribution

- **Unattributable calls:** a call with no token or no session (in-process, or `NO_CALLER`) is recorded with
  `attribution='unverifiable'`. Such retrievals are **never** counted as "retrieved in scope".
- **Scope** is chosen by the operator: one OAuth client plus one session reference, with optional audit-id bounds. It is
  labelled "scoped by MCP session (operator-selected)", never "attributed to run N" (evaluation plan §4).
- **Provenance statuses**, added only on top of Phase 2.1 `valid`:

  | Status | Meaning |
  | --- | --- |
  | `retrieved_in_scope` | Returned by a retrieval in the selected scope |
  | `retrieved_out_of_scope` | Returned only by other clients or sessions |
  | `not_retrieved` | No retrieval recorded it, in a scope whose ledger coverage is complete |
  | `unverifiable` | Any of: the scope includes retrievals made before the ledger existed; the scope spans more than one index fingerprint; the scope is empty; the scope contains an `unverifiable` retrieval |

- **Old audit rows are not backfilled:** they never recorded citations, so absence there proves nothing.

### 3.5 Data retention and reset (L5, L6)

- **Reset:** the ledger lives and dies with the audit. Add both tables to `reset_sandbox`, deleting children first:
  `runbook_retrieval_citations`, then `runbook_retrievals`, then `audit`. Foreign keys are on, so the reverse order
  would make the reset fail. Test it. Reviewer databases cannot be reset, the same as today.
- **Retention:** no separate retention period is proposed. If the owner later trims the audit, ledger rows must go in
  the same transaction.
- **Exposure:**
  - `public_audit_summary` must not join ledger data.
  - A ledger read API, if one is ever needed, is admin-token only, like `/api/audit`.
  - Citation ids are synthetic runbook identifiers, not secrets, but they reveal what an agent looked at.
- **Operational database:** `CREATE TABLE IF NOT EXISTS` runs at start-up, so restarting the API or MCP server on that
  code (G1) creates the tables in the live database. Preflight (roadmap item 9) should report whether they exist, and
  the G1 request should say so.

### 3.6 Safe failure

- **Ledger failure:** if the ledger cannot be written, no packet is returned. The tool answers with the existing fixed
  `ToolError` and records telemetry `search_error=audit_failed`. It never returns a packet with fewer recorded
  citations than it contains.
- **Fingerprint mismatch:** a mismatch between the packet and the serving index is refused, not stored.
- **Refused tools:** `tool_call_rejected` rows (including A1's `forbidden_tool`) write no ledger rows, because no
  search ran.
- **Verification side:** a missing ledger table, an unreadable ledger or an ambiguous scope gives `unverifiable`. It
  never gives `not_retrieved` and never `retrieved_in_scope`.

### 3.7 Integration with the Phase 2.1 checker (L7, L8)

- **Phase 2.1 stays as it is:** `check_report` is not changed, and its statuses and reasons are not renamed.
- **New pure module** (for example `app/citation_provenance.py`; the name is L8) with these inputs and outputs:
  - **Inputs:** a `CitationReport` and a scope snapshot read from the ledger: the set of `(audit_id, citation)` pairs,
    the scope's fingerprints, and coverage flags.
  - **Output:** one provenance status per finding. Only `valid` findings are joined, using `finding.citation`.
    `duplicate_of` keeps duplicates linked.
- **Composition:**
  1. Call `check_report(report, index, expected_fingerprint=<the scope's single fingerprint>)`.
  2. Then call the provenance step.
  3. If the scope spans more than one fingerprint, the result is `unverifiable` before step 1.
- **Evaluation:** a v2 synthetic fixture set adds a ledger snapshot to each report. The results describe the scorer on
  synthetic data only, as in Phase 2.1.

## 4. Decisions needed before implementation

**Accepted 2026-11-14** (offline only) as recorded in `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md` §2, with these refinements: L2 excludes authorization
refusals before search execution; L6 is now "schema only in opted-in, isolated offline environments"; L9 (opt-in flag)
and M1 (operational enablement, not approved) were added. The table below is the original recommendation.

| Id | Decision | Recommendation |
| --- | --- | --- |
| D5 | Store citation ids in a ledger at all | Yes; ids only (§3.1) |
| L1 | Retrieval key | The `search_runbooks` audit id; no new id |
| L2 | One retrieval row per search, refusals included, or citation rows only | One retrieval row per search |
| L3 | Extend `record_runbook_search` or add a sibling store function | One store function and one transaction; either name |
| L4 | `session_ref`: 8-character prefix or digest of the full id | Digest of the full id (§3.3) |
| L5 | Retention beyond `reset_sandbox` | None separate; same lifetime as the audit |
| L6 | Creating the tables in the operational database at the next G1 restart | **Superseded:** not allowed implicitly. `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md` makes the ledger opt-in (L9), and enabling it operationally is a separate approval (M1) |
| L7 | Provenance status names | `retrieved_in_scope`, `retrieved_out_of_scope`, `not_retrieved`, `unverifiable` |
| L8 | Module name for the provenance layer | Anything except `citation_check` |

Prerequisite met: PR #32 (Phase 2.1 and A1) is merged (`a945edd`), so the ledger builds on the merged checker and on
the A1 client identity.

## 5. What Phase 2.2 will still not prove

- **Not relevance or support:** a citation retrieved in scope is not shown to be relevant or to support the sentence
  around it.
- **Not a run:** session scope is not run attribution.
- **Not live behaviour:** nothing here is verified against Cominty. A Cominty agent has never called
  `search_runbooks`, and every live step stays behind G1–G5.
