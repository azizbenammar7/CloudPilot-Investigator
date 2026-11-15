# Operational gate requests: M1 (ledger activation) and G1 (restart/deployment)

> **These are approval request templates. They are not instructions to execute now, and they grant nothing.**
> As of Phase 2.2 milestone 5, **M1 and G1–G5 are not approved**. Do not run any step in "Procedure if approved"
> until the owner has signed the matching approval block.

## How to use these templates

- **Two separate decisions.** M1 and G1 are filed and approved separately:
  - **G1** restarts the operational API and MCP server on a reviewed commit, with the ledger **off**.
  - **M1** turns the ledger **on** for the operational database.
- **G1 does not imply M1**, and M1 cannot happen before a G1 for the same commit.
- **Order.** G1 (ledger off) → observe → M1 (ledger on), which is a second restart on the same commit.
- **Copy, don't edit.** Fill in a copy in the gate PR or issue, not this file. Each `«…»` is a value the requester must
  fill in from an authoritative source. Leave nothing as "assumed".
- **Preflight.** `scripts/preflight_ledger.py` (`docs/PHASE_2_2_LEDGER_PREFLIGHT.md`) is evidence of offline
  readiness only. Its `operational_approval` is always `BLOCKED`, and `activation_authorized` is always `false`.

---

## G1: application restart / deployment approval request

### G1.1 Target

| Field | Value |
| --- | --- |
| Target commit | `«40-hex SHA on main»`, all offline checks green on exactly this SHA (roadmap item 8) |
| Currently running commit | `«recorded before the restart: process start time and the checkout's HEAD; believed ≥ ba81a15 (Phase 5A, 2026-10-28)»` |
| Environment | Owner's operational machine: API `uvicorn app.api:app` on `127.0.0.1:8000`, MCP `python -m app.mcp_server` on `127.0.0.1:8001/mcp`, both from `backend/` with `--env-file ../.env` |
| Tunnel | `«state now: off/on»`. G1 does not start or change a tunnel; public exposure is G2. If a tunnel is running, the restart drops the public endpoint briefly. |
| Ledger flag | **Unset or `0`. Required.** A restart with `CLOUDPILOT_CITATION_LEDGER=1` is out of scope for G1 and needs M1. |
| Reviewer mode | `«off»`. Reviewer servers are separate and not covered. |

### G1.2 Expected behaviour changes

These are relative to a server started on or after `ba81a15`. They come from first-parent merges `5f15c07..main`.

| Change | PRs | Effect after restart |
| --- | --- | --- |
| `search_runbooks` tool | #21, #30 | The MCP catalog has **11 tools** (was 10). Read-only BM25 search; one audit row per call. |
| Audit hardening | #26, #28, #29 | Caller identifiers are encoded. Rejected calls are audited without echoing arguments. Legacy arguments are encoded forward-only. Existing rows are **not rewritten**. |
| Per-client tool authorization (A1) | #32 | The configured OAuth client (`CLOUDPILOT_MCP_OAUTH_CLIENT_ID`) is the operator and sees all 11 tools. **Any other client, including a dynamically registered one, sees none.** No knowledge client is configured (that is A2/G5). |
| Dashboard audit privacy (Task 1.1) | #32 | `/api/dashboard` without the admin token returns only `{id, at, actor, action}`. Details need the token via `/api/audit`. |
| Telemetry, trace explorer, agent lab, RAG engine, Phase 2.1 checker | #12, #14, #15, #16–#20, #32 | Offline libraries and local tools. In-process telemetry has no network exporter. |
| Citation ledger code (M1–M4) | #34–#37 | **Inert with the flag off.** No ledger tables are created, no ledger rows are written, and `search_runbooks` builds no ledger record. |

`decide_proposal` remains absent from MCP (`tests/test_mcp.py`). Approval stays in `store.execute_approved_rollback`.

### G1.3 Compatibility

- **OAuth clients.** OAuth config and stored grants are unchanged.
  - Tokens in `mcp_auth.db` are hashes and survive the restart.
  - The Cominty connection must use the configured client id. Confirm that it does: `«evidence»`. A client created
    by dynamic registration would lose every tool under A1.
  - A Cominty access-token refresh has never been observed (CLAUDE.md status 5). If tools fail after the restart, the
    remedy is reconnecting in Cominty, which is the owner's action.
- **Dependencies.** `backend/requirements.txt` changed since `ba81a15`: `mcp==2.3.0` is pinned (was `>=2,<3`), and
  `opentelemetry-sdk>=1.40,<2` was added. The venv must be updated (`uv pip install -r requirements.txt`) before the
  restart, and `pip check` must be clean.
- **Configuration.** No new required variable outside reviewer mode. `CLOUDPILOT_CORS_ORIGINS` is optional (default
  localhost:5173).

### G1.4 Database implications

- **Startup.** `store.initialize()` runs at startup. For a non-reviewer database with the ledger flag off, it adds no
  table or column compared with `ba81a15`:
  - reviewer tables and columns are created only in reviewer mode;
  - ledger tables only with the flag.
  - The requester confirms this with `git diff «running SHA» «target SHA» -- backend/app/store.py`: `«result»`.
- **No reset.** No reset or migration of existing data.
- **Pre-#27 audit rows.** They stay as they are (roadmap item 10, owner decision pending). After G1 they are no longer
  served without the admin token.

### G1.5 Interruption and rollback

- **Interruption.** API and MCP are unavailable for the restart (seconds). No agent run may be in progress (`_agent_lock`).
- **Rollback.**
  1. Stop both processes.
  2. Check out the recorded previous commit.
  3. Restore the previous venv, or reinstall its requirements.
  4. Restart with the same `.env`.
- **Rollback and data.** No schema change is expected from G1, so rollback needs no data restore. A backup of
  `cloudpilot.db` and `mcp_auth.db` is still taken first, as a precaution (see M1.3).

### G1.6 Verification (after approval only)

```bash
backend/.venv/bin/python scripts/preflight_ledger.py --env-file .env --expect-commit «target SHA»
```

- **Expected preflight result:** `git_commit matches_expected`, `ledger_flag disabled`, offline readiness `PASS` or `WARN`.
- **Then** (operational, with the owner's approval for this step):

```bash
backend/.venv/bin/python scripts/preflight.py
```

- **MCP catalog:** an authenticated `tools/list` from the configured client returns 11 tools. Run it against
  loopback only, never the public URL.
- **Database:** a fresh backup copy, inspected with `scripts/preflight_ledger.py --inspect-database «copy»`, shows
  `ledger_tables absent`.

### G1.7 Approval

```text
G1 approved by: «owner»   date: «YYYY-MM-DD»   target commit: «SHA»
Scope: restart API and MCP on the target commit with CLOUDPILOT_CITATION_LEDGER unset/0.
This approval does NOT approve M1 (ledger activation), G2 (public exposure), G3, G4 or G5.
```

---

## M1: citation-ledger activation approval request

### M1.1 Target

| Field | Value |
| --- | --- |
| Precondition | A completed G1 on the same target commit, observed stable with the ledger off |
| Target commit | `«SHA»`: the same as G1 |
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
Preconditions confirmed: G1 completed on this commit; backup «sha256» taken and verified; rehearsal on a copy passed.
Scope: set CLOUDPILOT_CITATION_LEDGER=1 for the operational API and MCP server on this database only.
This approval does NOT approve G2 (public exposure), G3 (connection experiment), G4 (paid runs) or G5.
```

---

## Not covered here

- **G2**, public exposure through a tunnel.
- **G3**, the Cominty connection experiment.
- **G4**, capped paid runs.
- **G5**, configuring a knowledge client (A2).

Each needs its own request (`docs/PHASE_7C_ROADMAP.md`).
