# Operational gate requests: M1 (ledger activation) and G1-H (security-hardening restart)

> **These are approval request templates. They are not instructions to execute now, and they grant nothing.**
> **M1, G1-H and G1–G5 are not approved.** Do not run any step in "Procedure if approved" until the owner has signed
> the matching approval block.

## How to use these templates

- **Gate policy.** On 2026-11-15 the owner accepted Option B as a design and documentation decision
  (`docs/PHASE_7C_G1H_SECURITY_GATE.md`). The first restart is **G1-H**, a narrowly scoped G1 with its own
  prerequisites P1–P10. Roadmap item 8 is a G3 and G4 prerequisite, not a G1-H one. The decision approves no gate.
- **Separate decisions.** G1-H and M1 are filed and approved separately:
  - **G1-H** restarts the operational API and MCP server on a reviewed, security-hardened commit, **loopback only**,
    with the ledger **off**.
  - **M1** turns the ledger **on** for the operational database.
- **G1-H does not imply M1**, and M1 cannot happen before a stable G1-H on the same commit.
- **Order.** G1-H (ledger off) → observe → M1 (ledger on), which is a second restart on the same commit and is
  approved separately.
- **G1-H.0 first.** The read-only pre-check that produces the evidence for P5, P6, P7 and P9 is an operational
  inspection. It needs its own approval (`docs/PHASE_7C_G1H_SECURITY_GATE.md` §7) before any of this template can be
  filled.
- **Copy, don't edit.** Fill in a copy in the gate PR or issue, not this file. Each `«…»` is a value the requester must
  fill in from an authoritative source. Leave nothing as "assumed". **Unknown is not PASS.**
- **Preflight.** `scripts/preflight_ledger.py` (`docs/PHASE_2_2_LEDGER_PREFLIGHT.md`) is evidence of offline
  readiness only. Its `operational_approval` is always `BLOCKED`, and `activation_authorized` is always `false`.

---

## G1-H: security-hardening restart approval request (ledger disabled, loopback only)

### G1.0 Prerequisites P1–P10

Definitions, evidence requirements and NO-GO rules: `docs/PHASE_7C_G1H_SECURITY_GATE.md` §5–§6.1. Every row must be
**PASS** for the **same** target commit, with an evidence reference, before this request is filed.

| # | Prerequisite | Status (PASS / BLOCKED / UNVERIFIED) | Evidence reference |
| --- | --- | --- | --- |
| P1 | Exact reviewed target commit, with clean offline security checks | `«status»` | `«ref»` |
| P2 | Independent backend, MCP authorization, approval, audit-privacy and regression verification on that commit | `«status»` | `«ref»` |
| P3 | Reproducibly frozen dependencies matching the tested environment | `«status»` | `«ref»` |
| P4 | Side-by-side environment; previous runtime preserved for rollback | `«status»` | `«ref»` |
| P5 | Separately approved (G1-H.0) read-only verification of current versions and configuration | `«status»` | `«ref»` |
| P6 | Cominty uses the configured operator OAuth client (yes/no recorded, never the value) | `«status»` | `«ref»` |
| P7 | Verified backup and restore rehearsal, on copies only | `«status»` | `«ref»` |
| P8 | Ledger flag explicitly disabled; no unintended schema migration | `«status»` | `«ref»` |
| P9 | No in-progress or unresolved agent execution | `«status»` | `«ref»` |
| P10 | Post-restart verification, rollback triggers and this approval record reviewed | `«status»` | `«ref»` |

**NO-GO** if any row is not PASS, or if any rule in `docs/PHASE_7C_G1H_SECURITY_GATE.md` §6.1 applies. Those rules
cover:
- an unknown Cominty client identity;
- a tunnel or public endpoint that is active or in an unknown state;
- the ledger flag being set;
- a schema change;
- a reviewer marker in the database;
- an unresolved agent run;
- an unfrozen environment;
- a missing backup.

### G1.1 Target

| Field | Value |
| --- | --- |
| Target commit | `«40-hex SHA on main»`. P1 and P2 hold for exactly this SHA: independent offline security verification on it, or a documented docs-only difference from a verified SHA. Roadmap item 8 is **not** required here; it is a G3 and G4 prerequisite |
| Currently running commit | `«recorded by G1-H.0: process start time and the checkout's HEAD; believed ≥ ba81a15 (Phase 5A, 2026-10-28), unverified»` |
| Environment | Owner's operational machine: API `uvicorn app.api:app` on `127.0.0.1:8000`, MCP `python -m app.mcp_server` on `127.0.0.1:8001/mcp`, both from `backend/` with `--env-file ../.env`, started from a **new** venv built beside the old one (P4) |
| Tunnel / public endpoint | `«observed state: off / on / unknown»`. **G1-H is loopback-only and authorizes no public exposure (G2).** If a tunnel or other public endpoint is active, or its state is unknown, G1-H is NO-GO until a separate, owner-approved risk assessment. Loopback isolation is not assumed. G1-H never starts, stops or changes a tunnel |
| Ledger flag | **Unset or `0`. Required** (P8). A restart with `CLOUDPILOT_CITATION_LEDGER=1` is out of scope and needs M1 |
| Reviewer mode | `«off»`. Reviewer servers are separate and not covered |

### G1.2 Expected behaviour changes

These are relative to a server started on or after `ba81a15`. They come from first-parent merges `5f15c07..main`.

| Change | PRs | Effect after restart |
| --- | --- | --- |
| `search_runbooks` tool | #21, #30 | The MCP catalog has **11 tools** (was 10). Read-only BM25 search; one audit row per call. |
| Audit hardening | #26, #28, #29 | Caller identifiers are encoded. Rejected calls are audited without echoing arguments. Legacy arguments are encoded forward-only. Existing rows are **not rewritten**. |
| Per-client tool authorization (A1) | #32 | The configured OAuth client (`CLOUDPILOT_MCP_OAUTH_CLIENT_ID`) is the operator and sees all 11 tools. **Any other client, including a dynamically registered one, sees none.** No knowledge client is configured (that is A2/G5). |
| Dashboard audit privacy (Task 1.1) | #32 | `/api/dashboard` without the admin token returns only `{id, at, actor, action}`. Details need the token via `/api/audit`. |
| Telemetry, trace explorer, agent lab, RAG engine, Phase 2.1 checker | #12, #14, #15, #16–#20, #32 | Offline libraries and local tools. In-process telemetry has no network exporter. |
| Citation ledger code (Phase 2.2 milestones 1–5) | #34–#38 | **Inert with the flag off.** No ledger tables are created, no ledger rows are written, and `search_runbooks` builds no ledger record. |

`decide_proposal` remains absent from MCP (`tests/test_mcp.py`). Approval stays in `store.execute_approved_rollback`:
human approval for write-capable MCP actions is unchanged by G1-H.

### G1.3 Compatibility

- **OAuth clients.** OAuth configuration and stored grants are unchanged.
  - Tokens in `mcp_auth.db` are hashes and survive the restart.
  - The Cominty connection must use the configured client id (P6): `«yes/no + evidence»`. A client created by
    dynamic registration would lose every tool under A1. If unknown: **NO-GO**.
  - A Cominty access-token refresh has never been observed. Token refresh remains operationally unverified.
  - In-memory MCP sessions, pending consents and authorization codes are dropped by the restart. Cominty may need to
    re-initialize or reconnect, which has never been observed. Reconnecting is a G3 action, not part of G1-H.
- **Dependencies.**
  - `backend/requirements.txt` changed since `ba81a15`: `mcp==2.3.0` is pinned (was `>=2,<3`), and
    `opentelemetry-sdk>=1.40,<2` was added. The served MCP server refuses to start on any `mcp` version other than the
    reviewed one.
  - Install into a **new** venv from the reviewed frozen dependency set (P3), never in place: the bootstrap lock, then
    `backend/requirements.lock.txt`, both with `--require-hashes --only-binary :all:`. `check-locks`, `installed`,
    `pip check`, `smoke-mcp` and `pip-audit` must pass (`docs/PYTHON_DEPENDENCY_LOCK.md` §4). Keep the old venv, and
    record its `pip freeze --all`, its fingerprint and the manifest diff (P4, `docs/PHASE_7C_G1H_PYTHON_ENVIRONMENT.md`).
- **Configuration.** No new required variable outside reviewer mode. `CLOUDPILOT_CORS_ORIGINS` is optional (default
  localhost:5173). `CLOUDPILOT_DB_PATH` must resolve to the same absolute file for both processes (P5).

### G1.4 Database implications

- **Startup.** `store.initialize()` runs at startup. For a non-reviewer database with the ledger flag off, it adds no
  table or column compared with `ba81a15`:
  - reviewer tables and columns are created only in reviewer mode;
  - ledger tables only with the flag.
  - The requester confirms this with `git diff «running SHA» «target SHA» -- backend/app/store.py`: `«result»`. If the
    running commit is unknown or older than `ba81a15`: **NO-GO** until assessed.
- **Reviewer marker.** Startup refuses a database that has a `reviewer_sessions` table. A backup copy is checked for
  it (P5): `«result»`.
- **No reset.** No reset, migration, redaction or restore of existing data is part of G1-H.
- **Pre-#27 audit rows.** They stay as they are (roadmap item 10, owner decision pending). After G1-H they are no
  longer served without the admin token.

### G1.5 Interruption and rollback

- **Interruption.** API and MCP are unavailable for the restart (seconds). No agent run may be in progress or
  unresolved (P9).
- **Backup.** A verified SQLite `.backup` of `cloudpilot.db` and `mcp_auth.db`, with a restore rehearsed on copies
  (P7), is **required**, not optional.
- **Rollback triggers and procedure:** `docs/PHASE_7C_G1H_SECURITY_GATE.md` §9.
  1. Stop both processes.
  2. Check out the recorded previous commit.
  3. Start from the **preserved previous venv** (P4), not a reinstall of unpinned requirements
     (`docs/PHASE_7C_G1H_PYTHON_ENVIRONMENT.md` §7).
  4. Restart with the same `.env`.
- **Rollback and data.** No schema change is expected from G1-H, so rollback needs no data restore. A restore from
  the backup discards later rows and needs explicit owner confirmation at the time.

### G1.6 Verification (after approval only; loopback only; no Cominty)

The full list and the expected, non-failing outcomes are in `docs/PHASE_7C_G1H_SECURITY_GATE.md` §8.

```bash
backend/.venv/bin/python scripts/preflight_ledger.py --env-file .env --expect-commit «full 40-hex target SHA»
```

- **Expected preflight result:** `git_commit matches_expected`, `ledger_flag disabled`, no `BLOCKED`.
- **HTTP:**
  - unauthenticated `POST /mcp` → 401;
  - `/api/dashboard` without a token → `public_summary`;
  - `/api/audit` without a token → 403.
- **MCP catalog:** an authenticated `tools/list` from the configured operator client returns 11 tools, on loopback
  only, never the public URL. **This creates a new operator OAuth grant in `mcp_auth.db`.** It is performed only if
  the approval below names it. Record whether the grant is revoked afterwards.
- **Database:** a fresh backup copy, inspected with `scripts/preflight_ledger.py --inspect-database «copy»`, shows
  `ledger_tables absent` and the same tables and columns as the pre-restart backup.
- **Legacy preflight** (`scripts/preflight.py`, operational, only if the approval names it): its demo checks (for
  example "Sandbox is open with no proposals") may fail for reasons unrelated to G1-H. Its "current code" check
  compares file times, not commits.

### G1.7 Approval

```text
G1-H approved by: «owner»   date: «YYYY-MM-DD»   target commit: «full 40-hex SHA»
Prerequisites: P1–P10 all PASS for this commit (evidence: «links»). G1-H.0 pre-check approved on «date».
Scope: restart the API and MCP server on loopback, on the target commit, from a new side-by-side venv, with
CLOUDPILOT_CITATION_LEDGER unset/0, and run the G1.6 verification.
OAuth verification grant (G1.6 tools/list): «approved / not approved»; revoke afterwards: «yes / no».
This is G1-H. It does NOT approve or satisfy any prerequisite of M1 (ledger activation), G2 (public exposure),
G3 (Cominty connection), G4 (paid runs), G5 (knowledge client), any later restart, any tunnel or public endpoint,
any Cominty call, or any OAuth client, secret or consent change. Human approval for write-capable MCP actions is
unchanged.
```

---

## M1: citation-ledger activation approval request

### M1.1 Target

| Field | Value |
| --- | --- |
| Precondition | A completed G1-H on the same target commit, observed stable with the ledger off; the session-digest policy (unkeyed / HMAC / drop) decided and recorded, because ledger rows are never rewritten; roadmap item 9 green |
| Target commit | `«SHA»`: the same as G1-H |
| Environment | The operational MCP server only (`127.0.0.1:8001`). The API process shares the database; both run with the same flag value. |
| Approved database location | `«absolute path»`. Must be set explicitly as `CLOUDPILOT_DB_PATH` (the implicit `cloudpilot.db` is refused by `store.ledger_enabled()`). Not a reviewer database. |
| Flag | `CLOUDPILOT_CITATION_LEDGER=1`, set in `.env` for both processes |

### M1.2 Expected schema changes (additive only)

`store.initialize()` with the flag on runs `store._LEDGER_SCHEMA` (contract §5):
- `CREATE TABLE IF NOT EXISTS runbook_retrievals` (foreign key `audit_id → audit(id)`);
- `CREATE TABLE IF NOT EXISTS runbook_retrieval_citations` (foreign key `audit_id → runbook_retrievals(audit_id)`).

It does not alter, drop or backfill anything:
- existing rows are byte-identical (R7, I7);
- there is no index or column change to existing tables.

**From then on:** every executed `search_runbooks` call writes its audit row and ledger rows in one transaction. If the
ledger write fails, no packet is returned (R4).

### M1.3 Backup and restoration plan

1. **Stop.** Stop the MCP server and API (no writes in flight).
2. **Back up.** Copy the database with SQLite's backup API:
   `sqlite3 «db» ".backup «secure path»/cloudpilot-pre-M1-«date».sqlite"`. Also copy `mcp_auth.db`.
   - Record SHA-256 sums of both copies: `«sums»`.
   - Store them with the same access restrictions as the original. They contain the audit trail.
3. **Prove the backup.** Inspect it offline:
   `scripts/preflight_ledger.py --inspect-database «backup copy renamed to a non-operational name»`. Expect integrity
   `ok`, `audit_table present`, `ledger_tables absent`.
4. **Restore.** Stop both processes, replace the database file with the backup, verify its SHA-256, then restart
   with the flag unset.

### M1.4 Compatibility checks before activation

- **Preflight on the target environment's configuration** (`--env-file`, flag set to `1` in a copy of `.env`):
  - expect `database_path explicit_absolute`, `reviewer_mode off`, `store_guard_agreement agrees` with
    `store_verdict=enabled`;
  - no `BLOCKED`.
- **Rehearsal on a copy.** Run `store.initialize()` with the flag against a **copy** of the backup in an isolated
  directory, then inspect the copy:
  - expect `ledger_schema match`, `ledger_foreign_keys match`, `ledger_rows` zero;
  - the pre-existing tables' dump is identical before and after (I7).
- **Reviewer marker.** The database has no `reviewer_sessions` table.

### M1.5 Activation procedure (after approval only)

1. Complete M1.3 and M1.4. Record their outputs in the gate issue.
2. Set `CLOUDPILOT_CITATION_LEDGER=1` and the approved absolute `CLOUDPILOT_DB_PATH` in `.env`.
3. Start the API and the MCP server on the target commit. `initialize()` creates the two tables.
4. Run M1.7.

### M1.6 Rollback

- **Fast rollback (keeps data).** Unset the flag, or set it to `0`, and restart both processes.
  - The ledger tables stay, unused (contract §3).
  - Reset still clears them (R10).
  - No `DROP` is ever issued by the code.
- **Full rollback (data restore).** Use M1.3 step 4. This discards every audit row written after the backup, so it
  needs explicit owner confirmation at the time.

### M1.7 Post-activation verification

1. Take a fresh `.backup` copy, under a non-operational name, then:
   `scripts/preflight_ledger.py --inspect-database «copy»`.
   - Expect `ledger_tables present`, `ledger_schema match`, `ledger_foreign_keys match`, `reviewer_database
     not_reviewer`, `database_unmodified unchanged`.
   - The approval line must still read "Activation authorized: NO": the tool never records approval.
2. **No agent traffic is needed.** A loopback `search_runbooks` call by the operator is a separate step that needs
   its own approval; it is not part of M1.
3. **If such a call is approved:** the copy shows `runbook_retrievals` = 1 and citation rows matching the packet.
   Provenance is checked offline with `citation_provenance.verify_report` on that copy.

### M1.8 Audit and privacy

- **What ledger rows hold:**
  - canonical runbook citation strings and doc ids;
  - the index fingerprint and status;
  - the OAuth `client_ref` (encoded like the audit suffix);
  - a **digest** of the full MCP session id;
  - the attribution label.
- **What they never hold:** query text, runbook text, packets, tokens or raw session ids (D5, L4).
- **Residual risk.** `session_ref` is an unkeyed digest (#27 residual). Anyone holding a raw session id can
  recompute it. The keyed-HMAC decision (roadmap item 10) is still open.
- **Retention.** Same as `audit` (L5). Rows are deleted only by sandbox reset, together with `audit`. No public route
  serves ledger data (R8, I9).
- **A session is not a run.** A session is never treated as a Cominty run (`run_link` is always `unlinked`, R9).

### M1.9 Approval

```text
M1 approved by: «owner»   date: «YYYY-MM-DD»   commit: «SHA»   database: «absolute path»
Preconditions confirmed: G1-H completed and stable on this commit; session-digest policy «decision»; backup «sha256» taken and verified; rehearsal on a copy passed.
Scope: set CLOUDPILOT_CITATION_LEDGER=1 for the operational API and MCP server on this database only.
This approval does NOT approve G2 (public exposure), G3 (connection experiment), G4 (paid runs) or G5.
```

---

## Not covered here

Each gate below needs its own request and approval. Its requirements are in `docs/PHASE_7C_ROADMAP.md` §2 and
`docs/PHASE_7C_G1H_SECURITY_GATE.md` §10. G1-H satisfies none of them.

- **G2**, public exposure. It needs:
  - public-exposure security requirements (roadmap §4);
  - operational audit-data decisions (item 10 and the session-digest policy);
  - admin-token strength verified;
  - roadmap item 9 green.
- **G3**, the Cominty connection experiment. It needs its own approved connection-experiment plan, and roadmap item
  8 green on the served commit.
- **G4**, capped paid runs. It needs:
  - roadmap item 8 green on the served commit (items 1–7 and 9 as they apply);
  - cost limits tested in code (item 7, D3);
  - the prior gate approvals.
  - **No paid run is permitted without an explicit G4 approval.**
- **G5**, configuring a knowledge client (A2). It needs separate knowledge-client authorization and configuration
  review.
- **Any later restart** (for example re-G1 after G5) needs its own approval and the prerequisites relevant to it.

Token refresh by Cominty remains operationally unverified.
