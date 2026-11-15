# Phase 2.2 offline implementation contract: transactional citation ledger

**Status:** the offline design is **accepted** (owner decisions D5 and L1–L9, 2026-11-14) for planning and isolated
offline development only. Milestones 1–5 are implemented and merged (PRs #34–#38, 2026-11-14/15) and verified offline
(PR #39). Nothing is enabled or deployed operationally. Gate policy since 2026-11-15: `docs/PHASE_7C_G1H_SECURITY_GATE.md`.
**Baseline when this contract was written:** `main` at `a945edd`: Phase 7C A1 tool authorization and the Phase 2.1
citation checker were merged.
**Not approved:**
- **M1:** enabling the ledger against the operational database;
- G1–G5, any server restart, deployment, OAuth or tunnel change, or Cominty call.

Accepting this design and merging its code are source-code approvals only.
**Source:** `docs/PHASE_2_2_CITATION_LEDGER_READINESS.md`. Where the two differ, this contract wins.

## 1. Goal and non-goals

**Goal:**
1. For every executed `search_runbooks` call, record which citations were returned, under which index fingerprint, to
   which OAuth client and MCP session, in the same transaction as the existing audit row.
2. Then decide, for each Phase 2.1 `valid` citation in a report, whether it was retrieved in an operator-selected scope.

**Non-goals:**
- semantic support, relevance or entailment;
- run attribution. An MCP session is **never** treated as a verified Cominty run, and `run_link` is always `unlinked`;
- any API route, UI or MCP tool for the ledger;
- backfill of old audit rows;
- changing the `search_runbooks` packet, description, input schema or annotations;
- returning a retrieval id to the agent;
- any Cominty run.

## 2. Accepted decisions (owner, 2026-11-14)

| Id | Decision | Contract consequence |
| --- | --- | --- |
| D5 | Introduce a transactional citation ledger. | Stores canonical index citation strings only. No query text, document text, packets, OAuth tokens or raw session ids. |
| L1 | The retrieval identifier is the existing `search_runbooks` audit id. | `runbook_retrievals.audit_id` is a primary key that references `audit(id)`. No new identifier. |
| L2 | One retrieval row for each executed search, including empty-result and search-error outcomes where an audit is recorded. Authorization refusals before search execution create none. | A retrieval row exists **if and only if** the tool body wrote a `search_runbooks` `tool_call` audit row (statuses `reference_found`, `conflicting_guidance`, `no_relevant_document`, `invalid_request`, `retrieval_failed`). **Never** for `tool_call_rejected` (A1 `forbidden_tool`, unknown tool, wire-argument rejection) or for the inactive-reviewer-session refusal, which writes no audit row. |
| L3 | The audit event and citations are recorded atomically in one SQLite transaction. | One `conn(write=True)` (`BEGIN IMMEDIATE`) in `store.record_runbook_search`. |
| L4 | Use a digest of the complete MCP session id, never the short prefix. Never persist raw OAuth access tokens or raw session ids. | `session_ref` is `h:` plus `store.caller_digest(full mcp-session-id)`, or `-` without a session. The audit suffix keeps its own 8-character encoding. |
| L5 | Ledger rows have the same retention lifetime as their audit rows. | Deleted only together with `audit` (sandbox reset). No separate retention, no backfill. |
| L6 | Ledger schema creation is permitted only in explicitly opted-in, isolated offline environments. Operational schema migration is not approved. | Tables are created only when L9 is enabled **and** the §3 guards pass. |
| L7 | Provenance statuses are `retrieved_in_scope`, `retrieved_out_of_scope`, `not_retrieved` and `unverifiable`. | §6. |
| L8 | A separate `citation_provenance.py` module; the Phase 2.1 checker is preserved. | `backend/app/citation_provenance.py`. `citation_check.py` and its 45/45 fixtures are unchanged. |
| L9 | The ledger is disabled by default and enabled only through an explicit feature flag. | `CLOUDPILOT_CITATION_LEDGER=1` (§3). |
| M1 | Enabling the ledger against the operational database. | **Separate, mandatory owner approval. Not granted.** |

## 3. Feature boundary (L6, L9, M1)

`store.ledger_enabled()` reads `CLOUDPILOT_CITATION_LEDGER` on every call. It follows the existing
`CLOUDPILOT_REVIEWER_MODE` parsing pattern.

| Value | Result |
| --- | --- |
| unset, empty or `0` | Disabled. |
| `1` | Enabled, subject to the guards below. |
| anything else | `LedgerConfigError`. Fails closed and touches no database. |

**Guards when the value is `1`:** either of the following raises `LedgerConfigError` before any database is opened.
- **Reviewer mode is on** (`CLOUDPILOT_REVIEWER_MODE=1`). Reviewer databases back live supervised sessions.
- **`CLOUDPILOT_DB_PATH` is not set explicitly.** The implicit default `cloudpilot.db` is the operational layout.

**Limit of these guards:** they make an accidental operational enablement unlikely; they do not prove isolation. If an
operational deployment sets `CLOUDPILOT_DB_PATH` explicitly, only M1 and preflight protect it.

**Disabled (the default) is byte-for-byte today's behaviour:**
- `initialize()` creates no ledger tables;
- `search_runbooks` builds no ledger record;
- the audit row, packet, errors and telemetry are unchanged;
- every existing test and checked-in report is unchanged.

**Rollback:** remove the flag. The code never drops or alters ledger tables. A database that already has them keeps
them unused, and reset still clears them (R10). Offline databases are disposable.

## 4. Required behaviour

| Id | Requirement |
| --- | --- |
| R1 | Disabled: database initialization creates no ledger tables. |
| R2 | Disabled: MCP search and audit behaviour is backward-compatible (§3). |
| R3 | Enabled: a returned packet's audit row and its retrieval and citation rows are committed in one transaction. |
| R4 | Enabled: if the ledger write fails for any reason, no packet is returned. The tool raises today's fixed `ToolError` ("the audit record could not be written"), and nothing is committed. |
| R5 | Missing, legacy, incomplete or ambiguously attributed evidence is `unverifiable`, never automatically `not_retrieved` (§6). |
| R6 | `reference_found` and `conflicting_guidance` packets both record every citation. Refusal outcomes record a retrieval row with zero citations. |
| R7 | Old audit rows are never backfilled. Enabling the flag on an existing database creates empty tables and leaves every existing row unchanged. |
| R8 | Public endpoints expose no ledger data. `/api/dashboard` (public summary and reviewer view) and `/api/audit` are unchanged and never join ledger tables. No route serves the ledger. |
| R9 | An MCP session is never treated as a verified Cominty run. `run_link` is fixed to `unlinked`, and no time window fills it. |
| R10 | Reset: `reset_sandbox` deletes `runbook_retrieval_citations`, then `runbook_retrievals`, then `audit`, whenever those tables **exist**, whatever the flag says. Foreign keys are enforced (`store.conn`), so the order is required. Reviewer databases still refuse reset. |
| R11 | Schema, migration, retention and reset regression tests are written and pass **before** any code writes to the ledger (milestone 1, §8). |

## 5. Schema (created only under §3)

```sql
CREATE TABLE IF NOT EXISTS runbook_retrievals (
  audit_id          INTEGER PRIMARY KEY REFERENCES audit(id),
  index_fingerprint TEXT CHECK (index_fingerprint IS NULL OR length(index_fingerprint) = 64),
  status            TEXT NOT NULL CHECK (status IN ('reference_found','conflicting_guidance','no_relevant_document',
                                                    'invalid_request','retrieval_failed')),
  citation_count    INTEGER NOT NULL CHECK (citation_count BETWEEN 0 AND 5),
  client_ref        TEXT NOT NULL,
  session_ref       TEXT NOT NULL,
  attribution       TEXT NOT NULL CHECK (attribution IN ('authenticated_session','authenticated_no_session',
                                                         'unverifiable')),
  run_link          TEXT NOT NULL DEFAULT 'unlinked' CHECK (run_link = 'unlinked'),
  CHECK (index_fingerprint IS NOT NULL OR (status = 'retrieval_failed' AND citation_count = 0)),
  CHECK (citation_count = 0 OR status IN ('reference_found','conflicting_guidance'))
);
CREATE TABLE IF NOT EXISTS runbook_retrieval_citations (
  audit_id  INTEGER NOT NULL REFERENCES runbook_retrievals(audit_id),
  position  INTEGER NOT NULL CHECK (position BETWEEN 1 AND 5),
  citation  TEXT NOT NULL,
  doc_id    TEXT NOT NULL,
  PRIMARY KEY (audit_id, position),
  UNIQUE (audit_id, citation)
);
```

- **`index_fingerprint` is NULL only** when the runbook service could not load. In that case `search_runbooks`
  already returns a `retrieval_failed` refusal with an empty fingerprint and writes an audit row (`service_unavailable`),
  so NULL records that honestly instead of inventing a value or turning the refusal into an error.
- **`client_ref`** is the A1-validated OAuth client id, encoded exactly like the audit suffix's `client=` field (hashed
  in reviewer mode).
- **`attribution`:**
  - `authenticated_session`: a validated token and a session;
  - `authenticated_no_session`: a validated token without a session (the 2026-07-28 single-request protocol);
  - `unverifiable`: no token, e.g. in-process calls.

## 6. Interfaces

### 6.1 Store, the only writer

```python
class LedgerConfigError(ValueError): ...
def ledger_enabled() -> bool: ...          # §3; raises LedgerConfigError

@dataclass(frozen=True)
class RetrievalRecord:                     # built by mcp_server from the packet, never from agent input
    index_fingerprint: str | None
    status: str
    citations: tuple[str, ...]             # packet["citations"], in order
    doc_ids: tuple[str, ...]               # the matching items' doc_id
    client_ref: str
    session_ref: str
    attribution: str

def record_runbook_search(actor, fields, caller=NO_CALLER, *, ledger: RetrievalRecord | None = None) -> int: ...
def load_provenance_scope(scope: ProvenanceScope) -> ScopeSnapshot: ...   # read-only, no audit row
```

**When enabled**, `ledger` is required, and all of the following are checked before the transaction commits. Any
failure raises and nothing is written:
- `status == fields["status"]`;
- `len(citations) == len(doc_ids) == fields["citations"] <= 5`, with no duplicate citations;
- each citation re-resolves exactly with `grounding.resolve_citation` against the serving index, to the given
  `doc_id`;
- `index_fingerprint` equals the serving index fingerprint, or is `None` with `status == "retrieval_failed"` and no
  citations;
- `client_ref` equals the `client=` field of `caller`;
- `session_ref` is `-` exactly when the caller's `session=` field is `-`, and is otherwise `h:` plus 16 hex
  characters;
- `attribution` is consistent with both.

**When disabled**, passing `ledger` is a programming error: it raises `ValueError` and nothing is written.

### 6.2 MCP server

- `search_runbooks` builds a `RetrievalRecord` **only when `store.ledger_enabled()` is true**:
  - `client_ref` from the A1-validated token;
  - `session_ref` from the full `mcp-session-id` header;
  - everything else from the packet.
- Any exception keeps today's path: a fixed `ToolError`, no packet.
- The wire contract (packet, description, schema, annotations) and the MCP catalog tests are unchanged.

### 6.2a Milestone 2 implementation notes (two real incompatibilities, resolved without changing any decision)

1. **Index validation goes through the adapter.**
   - **Conflict:** `tests/test_runbook_search.py::test_only_the_mcp_server_uses_the_adapter` enforces an existing
     architecture rule: `store` imports neither `runbook_search` nor the `knowledge` package, and `mcp_server` is the
     only bridge between them. So the store cannot call `grounding.resolve_citation` itself.
   - **Resolution:** `runbook_search.citation_authority()` returns a read-only view of the serving index: its
     `fingerprint` and an exact `resolve(citation) -> (citation, doc_id)`. `mcp_server` passes it as
     `record_runbook_search(..., ledger=..., authority=...)`.
   - **Result:** the store performs every §6.1 check against it, and refuses a fingerprinted record without one.
2. **The session comes only from a transport-validated session.**
   - **Conflict:** in `mcp` 2.3.0 only the stateful, handshake-era transport validates `mcp-session-id`: the session
     must exist and belong to the same credential, or the request gets a 404 before any tool runs. Requests on the
     2026-07-28 single-request path are routed to a handler that never reads the header, so taking `session_ref` from
     "the full `mcp-session-id` header" (§6.2) would let a client claim any session there.
   - **Resolution:** `mcp_server._verified_session_id` uses the header only when the negotiated
     `ctx.protocol_version` is in the SDK's `HANDSHAKE_PROTOCOL_VERSIONS`. Otherwise the session is absent, and
     attribution is `authenticated_no_session`.
   - **Consistency check:** the store checks only that the ledger's `session_ref` and the audit suffix's `session=`
     agree on whether a session exists. The audit keeps its unvalidated 8-character prefix, which is existing
     behaviour, and the two are never compared as identities.

### 6.3 Provenance (pure, offline): `citation_provenance.py`

```python
@dataclass(frozen=True)
class ProvenanceScope:
    client_ref: str
    session_ref: str          # must be h:<16 hex>; "-" is rejected
    min_audit_id: int         # bounds are required
    max_audit_id: int

def assess(report: citation_check.CitationReport, snapshot: ScopeSnapshot | None) -> ProvenanceReport: ...
```

**A scope is complete only if all of the following hold.** Otherwise every `valid` finding is `unverifiable` (R5):
- the ledger tables exist;
- every `search_runbooks` `tool_call` audit row with an id in `[min_audit_id, max_audit_id]` has a retrieval row. Any
  row from before the ledger was enabled, or from a disabled period, therefore makes the scope incomplete;
- no retrieval in that range for the same `client_ref` has an attribution other than `authenticated_session`;
- the scope's retrievals carry exactly one non-NULL fingerprint;
- the scope contains at least one retrieval.

**When complete**, only Phase 2.1 `valid` findings get a provenance status:
- `retrieved_in_scope`: returned in the scope;
- `retrieved_out_of_scope`: returned only to other clients or sessions within the range;
- `not_retrieved`: neither.

Other findings keep their Phase 2.1 result. `check_report` is called with `expected_fingerprint` equal to the scope's
fingerprint. `assess` never raises. Its `summary()` holds counts only, and no report text is copied.

### 6.3a Milestone 3 implementation notes

**Owner decision (2026-11-15):**
- Provenance scopes are authenticated, server-validated stateful MCP sessions only.
- There is no client-scoped mode.
- A call without a validated session (single-request protocol, in-process) can never be a scope.
- A session is not a Cominty run, and no live evaluation is authorized.

**Where the code lives:**
- `ProvenanceScope`, `ScopeSnapshot` and `load_provenance_scope` are in `store`. The store may not import the
  knowledge stack, which `citation_provenance` needs through `citation_check`.
- `citation_provenance` re-exports them and adds `assess` and `verify_report`.
- `citation_check` is unchanged.

**Read-only reader:**
- It never calls `initialize()` or `conn()`, because those create the database, tables and seed rows.
- It opens SQLite with `mode=ro` and `PRAGMA query_only`, so it cannot create a file, a table or a row.
- Without an explicit path it uses `CLOUDPILOT_DB_PATH` only when that is set; it never opens the implicit
  `cloudpilot.db`.

**Scope validation:**
- `client_ref` is an encoded client reference and never `-`.
- `session_ref` is `h:` plus 16 hex digits.
- The bounds are integers with `1 <= min <= max`.
- Anything else raises `ValueError`.

**Completeness (checked in this order).** The first failure is the snapshot's `reason`, and every `valid` finding is
then `unverifiable`:

| Reason | Meaning |
| --- | --- |
| `database_unavailable` | Missing, unreadable or unconfigured database |
| `ledger_missing` | Any of the three tables is absent |
| `ledger_gap` | A `search_runbooks` `tool_call` audit row in range has no retrieval row (legacy, or written while disabled) |
| `ledger_inconsistent` | A retrieval's `citation_count` differs from its citation rows |
| `ambiguous_attribution` | The scope's client searched without a validated session in range, or the scope's session digest appears under another client |
| `empty_scope` | The scope session made no retrieval in range |
| `no_fingerprint` | Only NULL-fingerprint (failed) retrievals |
| `multiple_fingerprints` | More than one non-NULL fingerprint in the scope session |

**Classification:**
- `retrieved_out_of_scope` uses only retrievals under the scope's own fingerprint.
- A citation seen in range only under another fingerprint is `unverifiable` (`fingerprint_mismatch`), never
  out-of-scope and never `not_retrieved`.
- If the Phase 2.1 report's source fingerprint differs from the snapshot's, every `valid` finding is `unverifiable`.
- `verify_report` passes the snapshot's fingerprint, never one from the report, as `expected_fingerprint`.

### 6.4 Milestone 4 implementation notes (offline provenance evaluation v2)

**What it measures:** the deterministic provenance pipeline (`citation_provenance.verify_report`, the store's
read-only snapshot, the unchanged Phase 2.1 checker) against 40 hand-labelled synthetic scenarios. These metrics
evaluate deterministic scoring logic on synthetic labelled fixtures. They do not measure LLM accuracy, hallucination
rate, semantic support or real-agent grounding.

**Where the code lives (and why):**
- `backend/app/citation_eval_v2.py` is pure: closed vocabularies, a strict loader, scoring, metrics and text output.
  It opens no database and never classifies provenance.
- `backend/evaluation/citation_provenance_v2.py` is the runner. For each scenario it writes the fixture's synthetic
  audit and ledger rows to a new SQLite file in a fresh temporary directory, calls `verify_report` on it, and deletes
  the directory. It is outside `app/` because the milestone 1 invariant
  (`test_only_the_store_writes_the_ledger_and_never_rewrites_it`) allows only `store` to name the ledger tables inside
  the application package. That invariant is unchanged, no `app` module imports the runner, and a test proves the
  runner is the only other module that names the tables.
- `scripts/evaluate_citations.py --version v2`; with no `--version` the Phase 2.1 run is byte-identical.

**Fixture contract (`backend/evaluation/citation/fixtures_v2.json`, schema `cloudpilot.citation_provenance_fixtures/v2`):**
- Every scenario is marked `synthetic: true` and lists its ledger events with explicit audit ids, its scope, and
  hand-written labels: the scope (complete, reason, fingerprint symbol) and each finding (Phase 2.1 status and
  reason, provenance and provenance reason, `audit_ids` for `retrieved_in_scope`).
- The loader rejects unknown schema versions, keys, categories, statuses and reason codes, duplicate ids, invalid
  scopes (decided by `store.ProvenanceScope` itself), inconsistent ledger events, and any label that marks a valid
  finding under an incomplete scope as anything other than `unverifiable` for that scope's reason. It repairs nothing.

**No defect found in milestone 3:** every hand-written label agreed with the production verifier.

### 6.5 Milestone 5 implementation notes (offline preflight and gate-request templates)

**Why a separate script.** `scripts/preflight.py` runs at import time:
- it reads `.env`;
- it calls the local API and MCP server over HTTP;
- it can probe the public tunnel;
- it runs `pgrep` and `ps`;
- it reads `mcp_auth.db`.

None of that can be made offline without changing its behaviour. So it is left byte-identical (a test pins its hash),
and `scripts/preflight_ledger.py` never imports or runs it.

**What `scripts/preflight_ledger.py` checks:**
- **Configuration only (the default):**
  - the commit, read from `.git` without a subprocess;
  - the flag: disabled, enabled or invalid;
  - whether an explicit `CLOUDPILOT_DB_PATH` is set, and whether that file exists (a `stat` only);
  - reviewer-mode conflicts;
  - agreement with `store.ledger_enabled()` itself.
- **Database inspection (`--inspect-database PATH`):**
  - opens SQLite with `mode=ro` and `PRAGMA query_only=ON` (only `PRAGMA` and `SELECT`);
  - refuses files named `cloudpilot.db` or `mcp_auth.db` without opening them;
  - runs `quick_check`;
  - checks the audit table, both ledger tables, columns and full definitions against `store._LEDGER_SCHEMA`, foreign
    keys, row counts and the reviewer marker;
  - proves the file and its journal siblings are unchanged afterwards.
- **Output:** `PASS`, `WARN`, `BLOCKED` or `UNVERIFIABLE` per check, plus an offline-readiness aggregate.
  `operational_approval` is always `BLOCKED` / `owner_approval_required`, with `activation_authorized: false`. The tool
  never infers approval from the environment or the database.
- **Docs:** `docs/PHASE_2_2_LEDGER_PREFLIGHT.md`. The M1 and G1 request templates are in
  `docs/PHASE_2_2_GATE_REQUESTS.md`. They are templates, and neither is approved.

## 7. Invariants (each has a test)

1. **I1:** with the ledger enabled, no packet leaves without its audit row and complete ledger rows, all in one
   transaction (R3, R4).
2. **I2:** citation rows for an audit id equal `packet["citations"]` in order, for `reference_found` and
   `conflicting_guidance` (R6).
3. **I3:** a refusal outcome with an audit row has one retrieval row with zero citations. An authorization refusal has
   none (L2).
4. **I4:** nothing outside the schema columns is stored. A sentinel query and document text appear in no table.
5. **I5:** `run_link` is always `unlinked` (R9).
6. **I6:** with the ledger disabled, behaviour and outputs are unchanged and no ledger table exists (R1, R2).
7. **I7:** no backfill. Enabling on an existing database leaves existing rows byte-identical (R7).
8. **I8:** the Phase 2.1 module and its 45/45 results are unchanged (L8).
9. **I9:** no route or public summary exposes ledger data (R8).
10. **I10:** reset clears the ledger tables before `audit` whenever they exist (R10).

## 8. Implementation sequence (separate PRs, offline, CI green before the next)

1. **Milestone 1: flag, guarded schema, reset and regression tests (R1, R7, R10, R11).** No ledger writes and no MCP
   change. The detailed scope is below.
2. **Atomic recording:** `RetrievalRecord`, `record_runbook_search(ledger=…)` and `search_runbooks`. Tests for I1–I5:
   atomicity (injected failure on each insert), validation refusals, concurrency, attribution (operator and knowledge,
   session and single-request, in-process, reviewer hashing), `service_unavailable` with a NULL fingerprint.
3. **Provenance:** `load_provenance_scope` and `assess`. Tests for every status, a bounded or incomplete scope, a
   legacy range, a mixed or NULL fingerprint, `authenticated_no_session` ambiguity, an empty scope, duplicates, and
   never raising.
4. **Offline evaluation v2:** `backend/evaluation/citation/fixtures_v2.json` (synthetic reports plus synthetic ledger
   snapshots) and an extended `scripts/evaluate_citations.py`. v1 stays byte-identical. The metrics describe the
   scorer, not agent grounding.
5. **Preflight and gate text:** a preflight reports the flag state and whether ledger tables exist. Draft the M1 and
   G1 request text. Nothing is enabled operationally. Implemented as the separate `scripts/preflight_ledger.py`, not
   in `scripts/preflight.py` (§6.5).

### Milestone 1 in detail

**Files:**
- `backend/app/store.py`:
  - `LedgerConfigError` and `ledger_enabled()`, with the §3 guards;
  - `_LEDGER_SCHEMA` (the §5 DDL);
  - a call in `initialize()` that runs only when enabled;
  - `reset_sandbox` deleting `runbook_retrieval_citations`, then `runbook_retrievals`, before `audit` when those
    tables exist (checked in `sqlite_master`).
- `backend/tests/test_citation_ledger_schema.py` (new).
- No change to `mcp_server.py`, `api.py`, `citation_check.py`, CI, dependencies or checked-in reports.

**Tests:**

| Test | Asserts |
| --- | --- |
| flag parsing | unset, `""` and `0` mean disabled; `1` means enabled; `true`, `yes`, ` 1` and `2` raise `LedgerConfigError` and touch no file |
| disabled initialize | fresh temporary database: no `runbook_retrieval%` table; the table set equals the pre-ledger set |
| guard: implicit path | flag `1` without `CLOUDPILOT_DB_PATH` raises before any database is created or opened (temporary working directory stays empty) |
| guard: reviewer mode | flag `1` with `CLOUDPILOT_REVIEWER_MODE=1` raises before the reviewer database is opened |
| enabled schema | columns, primary keys, foreign keys (`PRAGMA foreign_key_list`) and CHECKs exist; `initialize()` twice is idempotent |
| CHECK and FK rejection | each of these raises `IntegrityError`: fingerprint of the wrong length; NULL fingerprint with `reference_found`; citations on `no_relevant_document`; `run_link` other than `unlinked`; bad attribution; position 6; duplicate citation; a citation row without a retrieval row; a retrieval row without an audit row; deleting an audit row that has a retrieval |
| no backfill (R7) | a database built with the flag off and populated with audit rows (including `search_runbooks`): enabling creates empty tables, and a dump of every existing table is byte-identical |
| rollback | enable, insert synthetic rows, disable: `initialize()` succeeds, does not drop, and normal operations work; re-enabling is idempotent |
| reset (R10) | enabled with ledger rows: reset succeeds, ledger tables are empty and `audit` is reseeded. Flag removed but tables present: reset still succeeds and clears them. Tables absent: reset behaves as today. Reviewer databases still refuse reset |
| retention (L5) | no code path other than reset deletes from the ledger tables (source scan), and reset removes them together with `audit` |
| exposure (R8) | with the ledger enabled and populated: `public_audit_summary()`, `/api/dashboard` and `/api/audit` responses are identical to a disabled run on the same seed |

**The milestone fails if:**
- any ledger table appears while the flag is off;
- any existing test, MCP catalog or authorization test, or checked-in report changes;
- any `DROP` or `ALTER` of an existing table is added;
- a guard can be bypassed;
- reset fails in any flag or table state;
- the tests open a non-temporary database.

**Acceptance:**
- the new tests pass on Python 3.12 (CI) and 3.13;
- the full suite shows 2160 plus the new tests passed, 1 skipped;
- Safety 26/26 with byte-identical reports, Agent Lab 13/13, RAG `--check` and citation 45/45 are unchanged;
- GitHub Actions is green;
- the diff touches only `store.py` and the new test file.

## 9. Remaining risks

- `caller_digest` is unkeyed (#27 residual). A holder of a raw session id can recompute `session_ref`. Session ids are
  high-entropy, so the digest discloses nothing by itself, but the HMAC decision (roadmap item 10) applies here too.
- The §3 guards reduce, but cannot eliminate, the chance of enabling the ledger on an operational database. M1 and
  preflight remain the controls.
- Session scope assumes one evaluation client and one session per run (evaluation plan §4). It is not run attribution.
- Until M1 and G1, no operational retrieval is recorded. Provenance for live Cominty runs stays `unverifiable`.
