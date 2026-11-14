# Phase 2.2 offline implementation contract: transactional citation ledger

**Status:** proposed. **Not implemented.** This contract turns `docs/PHASE_2_2_CITATION_LEDGER_READINESS.md` into a
build specification. Work starts only after the owner accepts D5 and L1–L9 below.
**Baseline:** `main` at `a945edd`: Phase 7C A1 tool authorization and the Phase 2.1 citation checker are merged.
**Approval boundary:** accepting this contract and merging its code are source-code approvals only. They do **not**
approve:
- an operational schema migration, which is a separate owner approval, **M1** below;
- G1–G5, a server restart, deployment, any OAuth or tunnel change, or a Cominty call.

## 1. Goal and non-goals

**Goal:** for every `search_runbooks` call, record which citations were returned, under which index fingerprint, to
which OAuth client and MCP session. Do it atomically with the existing audit row. Then decide, for each Phase 2.1
`valid` citation in a report, whether it was retrieved in an operator-selected scope.

**Non-goals:**
- semantic support, relevance or entailment;
- run attribution: `run_link` is always `unlinked`;
- any API route, UI or MCP tool for the ledger;
- backfill of old audit rows;
- changing the `search_runbooks` packet, description, input schema or annotations. The MCP catalog tests must stay
  green unchanged;
- returning a retrieval id to the agent;
- any Cominty run.

## 2. Decisions (proposed values; owner acceptance required)

| Id | Decision | Contract value |
| --- | --- | --- |
| D5 | Store citation ids | Yes: canonical index citation strings only. No query text, document text, packets, tokens or raw session ids. |
| L1 | Retrieval key | The `search_runbooks` audit row id (`audit.id`). No new identifier. |
| L2 | Rows per search | One `runbook_retrievals` row per search, refusals included. One `runbook_retrieval_citations` row per returned citation. |
| L3 | Write path | `store.record_runbook_search` gains keyword-only ledger arguments and writes the audit row and ledger rows in its single `conn(write=True)` transaction. |
| L4 | `session_ref` | `h:` plus `store.caller_digest(full mcp-session-id)` (16 hex). `-` when there is no session, e.g. the 2026-07-28 single-request protocol. The audit suffix keeps its 8-character prefix. |
| L5 | Retention | Same lifetime as `audit`. No separate retention, no backfill. |
| L6 | Reset | `reset_sandbox` deletes `runbook_retrieval_citations`, then `runbook_retrievals`, then `audit`. Foreign keys are on (`store.conn`), so the order is required. |
| L7 | Provenance statuses | `retrieved_in_scope`, `retrieved_out_of_scope`, `not_retrieved`, `unverifiable` |
| L8 | Provenance module | `backend/app/citation_provenance.py`. `citation_check.py` is not modified. |
| **L9** | **Activation** | **Opt-in.** The ledger is active only when `CLOUDPILOT_CITATION_LEDGER=1`. Unset, nothing changes, including `initialize()`. Tests and offline evaluation set it explicitly. |

**Why L9:** `store.initialize()` runs on every API and MCP start. Without the flag, the first G1 restart on this code
would silently create tables in the operational database. With it, that requires a deliberate configuration change.

**M1 (operational migration):** setting `CLOUDPILOT_CITATION_LEDGER=1` for the operational API or MCP server is a
separate owner approval, requested together with a G1 restart and reported by preflight. It is **not** approved.

## 3. Schema (created only when L9 is active)

```sql
CREATE TABLE IF NOT EXISTS runbook_retrievals (
  audit_id          INTEGER PRIMARY KEY REFERENCES audit(id),
  index_fingerprint TEXT NOT NULL CHECK (length(index_fingerprint) = 64),
  status            TEXT NOT NULL CHECK (status IN ('reference_found','conflicting_guidance','no_relevant_document',
                                                    'invalid_request','retrieval_failed')),
  citation_count    INTEGER NOT NULL CHECK (citation_count BETWEEN 0 AND 5),
  client_ref        TEXT NOT NULL,
  session_ref       TEXT NOT NULL,
  attribution       TEXT NOT NULL CHECK (attribution IN ('authenticated_session','authenticated_no_session',
                                                         'unverifiable')),
  run_link          TEXT NOT NULL DEFAULT 'unlinked' CHECK (run_link = 'unlinked')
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

- **`client_ref`:** encoded by `store._caller_field`, so it is the same value as the audit suffix's `client=` field,
  and hashed in reviewer mode.
- **`attribution`:**
  - `authenticated_session`: a token and a session;
  - `authenticated_no_session`: a token but no session;
  - `unverifiable`: no token, e.g. in-process calls.
- **Refusals** without a computed fingerprint record the serving index's fingerprint. If none is available, the search
  is already a `retrieval_failed` refusal, and the store write is refused rather than inventing a value.

## 4. Interfaces

### 4.1 Store (the only writer)

```python
def record_runbook_search(actor: str, fields: dict, caller: str = NO_CALLER, *,
                          ledger: RetrievalRecord | None = None) -> int: ...

@dataclass(frozen=True)
class RetrievalRecord:              # built by mcp_server.search_runbooks from the packet, never by the agent
    index_fingerprint: str
    status: str
    citations: tuple[str, ...]      # packet["citations"], in order
    doc_ids: tuple[str, ...]        # the matching items' doc_id
    client_ref: str
    session_ref: str
    attribution: str

def ledger_enabled() -> bool: ...   # CLOUDPILOT_CITATION_LEDGER == "1"
def load_provenance_scope(scope: ProvenanceScope) -> ScopeSnapshot: ...   # read-only; no audit row
```

**When L9 is active**, `ledger` is required. Before any insert the store validates:
- `status == fields["status"]`;
- `len(citations) == fields["citations"] <= 5`, with no duplicates;
- each citation re-resolves exactly with `grounding.resolve_citation` against the serving index, and `doc_ids` match;
- the fingerprint equals the serving index fingerprint;
- `client_ref` and `session_ref` match the `caller` suffix's encoding.

Any failure raises before the transaction commits.

**When L9 is inactive**, a supplied `ledger` is ignored and nothing is written beyond today's audit row.

### 4.2 MCP server

- `search_runbooks` builds a `RetrievalRecord` from the packet and the request context:
  - `client_ref` from the validated token, as in A1;
  - `session_ref` from the full `mcp-session-id` header.
- It passes the record to `record_runbook_search`. On any exception it keeps today's behaviour: a fixed `ToolError`,
  **no packet**.
- The tool's wire contract (packet, description, schema, annotations) is unchanged.

### 4.3 Provenance (pure, offline)

```python
@dataclass(frozen=True)
class ProvenanceScope:
    client_ref: str
    session_ref: str                # never "-": a scope names one session
    min_audit_id: int | None = None
    max_audit_id: int | None = None

@dataclass(frozen=True)
class ScopeSnapshot:
    retrieved: frozenset[tuple[int, str]]   # (audit_id, citation) in scope
    elsewhere: frozenset[str]               # citations returned only outside the scope
    fingerprints: frozenset[str]
    complete: bool                          # ledger active for the whole scope, no unverifiable retrievals in it

def assess(report: citation_check.CitationReport, snapshot: ScopeSnapshot | None) -> ProvenanceReport: ...
```

**Rules, applied in order.** Only findings with Phase 2.1 status `valid` get a provenance status; every other finding
keeps its Phase 2.1 result.
1. The result is `unverifiable` if `snapshot is None`, if `complete` is false, or if `len(fingerprints) != 1`.
2. Otherwise:
   - `retrieved_in_scope` if `finding.citation` is in `retrieved`;
   - `retrieved_out_of_scope` if it is in `elsewhere`;
   - `not_retrieved` if it is in neither.

`check_report` must be called with `expected_fingerprint` equal to the scope's single fingerprint.
`ProvenanceReport.summary()` is counts only. No report text is ever copied.

## 5. Invariants (each needs a test)

1. **I1:** no `search_runbooks` packet leaves without its audit row and, when L9 is active, its complete ledger rows,
   all in one transaction.
2. **I2:** ledger citation rows for an audit id equal `packet["citations"]` exactly, in order.
3. **I3:** a refusal writes one retrieval row with `citation_count = 0` and no citation rows.
4. **I4:** nothing outside the schema columns is stored. A sentinel query and document text never appear in any table.
5. **I5:** `run_link` is always `unlinked`; no time window ever fills it.
6. **I6:** a hidden or forbidden tool call (A1) writes no ledger rows.
7. **I7:** with L9 inactive:
   - `initialize()` creates no ledger tables;
   - `reset_sandbox` works on a database without them;
   - backend behaviour and all existing outputs are unchanged.
8. **I8:** the Phase 2.1 module and its 45/45 fixture results are unchanged.
9. **I9:** `public_audit_summary()` exposes no ledger data, and no route serves the ledger.

## 6. Tests and evaluation

| Area | Tests |
| --- | --- |
| Atomicity | An injected failure on each insert rolls back the audit row and returns no packet. Telemetry records `audit_failed`. |
| Validation | Each of these is refused and nothing is written: non-index citation, wrong fingerprint, count mismatch, duplicate, caller mismatch. |
| Concurrency | N parallel searches give N audit rows, each with exactly its own citation rows. |
| Attribution | Operator and knowledge clients; session and single-request protocols; in-process call → `unverifiable`; reviewer mode → hashed `client_ref`. |
| Opt-in (L9) | Flag unset: no tables, no ledger writes, the full existing suite unchanged. Flag set on an existing database: tables created, old rows untouched. |
| Reset | Children are deleted first. Reviewer databases still refuse reset. |
| Privacy | Sentinel query never stored; dashboard summary unchanged; `/api/audit` unchanged. |
| Provenance | Each status, duplicates, a mixed-fingerprint scope, an incomplete scope, and a report with no `valid` findings. The function never raises. |
| Evaluation | `backend/evaluation/citation/fixtures_v2.json`: synthetic reports plus synthetic ledger snapshots, scored by an extended `evaluate_citations.py`. v1 stays byte-for-byte as is. The metrics describe the scorer on synthetic data, not agent grounding. |

**Acceptance:**
- the full backend suite passes on Python 3.12 (CI) and 3.13;
- Safety 26/26 with byte-identical reports;
- Agent Lab 13/13;
- RAG `--check` green;
- citation v1 45/45 unchanged;
- the MCP catalog and authorization tests pass unchanged;
- a 100 % fixture agreement on v2;
- no operational database is opened.

## 7. Implementation sequence (separate PRs, each offline, CI green before the next)

1. **Store and schema behind L9.** Tables, `RetrievalRecord`, the extended `record_runbook_search`, and the reset order.
   No caller passes a record yet. Tests for I3–I5, I7 and I9.
2. **Atomic recording in `search_runbooks`.** Build and pass the record. Tests for I1, I2, I6, atomicity, concurrency
   and attribution.
3. **Provenance module.** `load_provenance_scope` (read-only) and `assess`, composed with `check_report`. Provenance
   tests.
4. **Offline evaluation v2.** Fixtures, the CLI extension and docs (`docs/PHASE_2_2_CITATION_LEDGER.md`).
5. **Preflight and gate request (no execution).** `scripts/preflight.py` reports the L9 state and whether the ledger
   tables exist. Draft the M1 and G1 request text. Nothing is enabled operationally.

## 8. Remaining risks

- `caller_digest` is unkeyed (#27 residual). Anyone holding a raw session id can recompute `session_ref`. That is
  acceptable for a correlation handle, but the HMAC decision (roadmap item 10) applies here too.
- Session scope relies on one evaluation client and one session per run (evaluation plan §4). It is not run
  attribution.
- Until M1 and G1, no operational retrieval is ever recorded. Provenance for live Cominty runs stays `unverifiable`.
