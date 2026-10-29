# Supervised Cominty reviewer mode

This is an **offline-prepared, opt-in** operational mode. The public Cloudflare Pages replay, submitted video, INC-1042 and INC-2043 databases, recorded investigations, and evidence archives are outside its data path. No live Cominty request, OAuth refresh, new Cominty connection, or public tunnel was used to build or validate this mode. Its real Cominty path is intentionally dormant until the owner separately authorizes a supervised live session.

## Architecture and evidence boundary

```text
Reviewer browser (loopback, short-lived reviewer credential)
    -> FastAPI (single worker) -> private session SQLite
         |                         incident, grants, runs, proposals, audit
         -> cominty-sdk chat.start / chat.send -> Cominty Managed Agent
                                                -> OAuth MCP (loopback server)
                                                   -> same private session SQLite
MCP OAuth codes/tokens -> separate private SQLite file
```

The reviewer build is a separate React/Vite entry under `frontend/reviewer/`; `frontend/demo/` and its Cloudflare Pages bundle are unchanged. FastAPI serves the production reviewer build on loopback when `CLOUDPILOT_REVIEWER_SERVE_UI=1`. The operational API, MCP service, and reviewer CLI all require the same absolute session database path and marker. Startup fails before normal SQLite initialization if the file, incident ID, session ID, permissions, or expiry is wrong. The reviewer fixture has a newly generated `INC-R-XXXXXXXX` ID, a new `v3.1.1` synthetic timeout regression, `v3.1.0` known stable target, and independent 0.4% / 950 ms recovery baseline. No historical row is copied.

Cominty remains the only agent runtime. Production code uses `cominty-sdk==1.1.0`; there is no mock fallback. The SDK progress trace and stored Cominty message are presented separately from server-side MCP tool-call audit. The backend's rollback changes only SQLite values for the synthetic checkout service. The resulting health values are fixture baseline values, not measurements of any cloud service. The policy checks whether a rollback proposal is supported by the synthetic records; it does not prove root cause.

## Authentication and authorization

| Identity | Credential | Permission |
| --- | --- | --- |
| Owner | `CLOUDPILOT_ADMIN_TOKEN`, entered at a local `getpass` prompt | Issue a short-lived, one-use message grant; close the session; consent to the dedicated MCP OAuth client in a later live session. No owner grant API is exposed. |
| Reviewer | Distinct `CLOUDPILOT_REVIEWER_TOKEN`, entered in the browser and held only in tab memory | Read the session and evidence; request one message if an owner grant exists; approve or reject a pending proposal; read all run and audit pages. Cannot issue grants, reset, or use the test proposal route. |
| Agent | Dedicated OAuth MCP client with `cloudpilot:tools` scope | Read session-scoped evidence, create a policy-checked proposal, record no action, and execute a policy-checked **already approved** proposal. There is no MCP tool for human approval or grant issuance. |

In reviewer mode all incident, run, audit, and policy API reads require the reviewer credential; `/api/health` reports no private state. Reset, local test proposal, and historical replay/report routes return 404 to the authenticated reviewer. Both reviewer ASGI services reject non-loopback peers even if a process is accidentally bound more broadly. Ordinary app startup rejects a database containing a reviewer session marker, and an invalid reviewer-mode value fails closed. The API and MCP route should stay on loopback during offline preparation. If a future ingress is approved, it must route only OAuth discovery, consent, token and `/mcp` to the MCP process; no admin API, React build, database, or secret file. Dynamic MCP client registration is disabled, and reviewer mode permits only Cominty's fixed OAuth callback. The existing Cominty agents must not be reconfigured; a dedicated test agent/connection needs separate authorization in the future.

`run_grants` stores the session, incident, reviewer, message kind, expiry, and consumption record. The API atomically consumes a grant and reserves a `running` row under SQLite `BEGIN IMMEDIATE` **before** `chat.start` or `chat.send`. A second click, concurrent worker, stale grant, wrong reviewer, wrong incident, or already running/interrupted run receives a conflict. A continuation requires its own grant and the same known thread. Grants are never refunded automatically after a failed or uncertain request. The owner reconciles remote state and usage before deciding on another message. A grant limits message count; neither it nor `max_steps=8` enforces a token or euro ceiling.

The human decision API records the authenticated reviewer identity in the audit, checks a pending proposal and current evidence policy, and does not execute the action. `execute_approved_rollback` requires exactly one valid human approval event, a still-open incident, a known stable target, and a fresh supported policy assessment. Execution and proposal state transition share one SQLite transaction; repeats return `already_executed` without repeating the state change.

## Session lifecycle

The following commands are **preparation examples**. Do not start a paid message or MCP ingress without the separate live-session approval.

1. Build the reviewer UI without affecting the submitted demo: `cd frontend && npm run build:reviewer`. The output is ignored at `frontend/dist-reviewer/`. Build the standard frontend and public demo separately when validating regressions; this command does not publish anything.
2. Create an empty private directory **outside this repository**: `python3 scripts/reviewer_session.py create /absolute/private/new-session --hours 4`. The command refuses an existing directory, creates it at mode `0700`, creates `incident.sqlite` exclusively at mode `0600`, seeds the new incident, and prints non-secret session identifiers and paths. It never opens an existing database.
3. Put those printed values and distinct 32+ character owner/reviewer credentials into a new git-ignored `.env.reviewer` (mode `0600`). Set `CLOUDPILOT_REVIEWER_ID` to a non-secret reviewer label and `CLOUDPILOT_REVIEWER_SERVE_UI=1`. Keep `CLOUDPILOT_MCP_AUTH_DB_PATH` at a separate absolute path inside the same private session directory. For an offline UI rehearsal, omit the three Cominty values; buttons remain disabled. Never put secrets in `VITE_*` variables, frontend files, command arguments, screenshots, or chat.
4. For an offline inspection, start FastAPI on `127.0.0.1` with that environment file and one worker. Open `http://127.0.0.1:8000/`, enter only the reviewer credential, and inspect the new incident, policy, logs, and deployments. The owner CLI can check status with `python3 scripts/reviewer_session.py status --env-file .env.reviewer`. The CLI prompts for the owner token without echoing it.
5. Before a separately approved live session, the owner may issue `python3 scripts/reviewer_session.py grant --env-file .env.reviewer investigate`. A grant expires in ten minutes by default. The reviewer explicitly confirms the start in the browser. A later approved continuation requires `grant --env-file .env.reviewer continue`. Approval/rejection itself is a human API action and needs no Cominty grant; the subsequent agent continuation does.
6. After all Cominty runs are reconciled, the owner runs `python3 scripts/reviewer_session.py close --env-file .env.reviewer`. This writes a close audit event and disables API and MCP access; it refuses to close a running or interrupted run. Expiry independently denies access and the owner can still close after expiry once runs are resolved. Preserve the private incident and OAuth files until the full audit and an owner-verified private backup are complete. Sanitize any shareable export. Delete the disposable working directory only after its evidence has been retained as intended. There is no reset or automatic purge.

## Threat model and residual limits

| Threat | Control | Remaining limit |
| --- | --- | --- |
| Unauthenticated spending | Reviewer credential plus owner-issued expiring one-use grant, consumed before SDK call | No verified hard monetary cap; model tokens and runtime vary. Disable auto top-up if available and supervise account usage. |
| Duplicate or replayed request | SQLite atomic reservation/consumption, one initial investigation per session, same-thread continuation, unresolved-run stop | A Cominty request may have started even if the stream is lost. Manual remote reconciliation is required; never auto-retry. |
| Cross-session or historical access | New private DB and marker, exact incident/service scope, path and permissions checks, no historical defaults in reviewer MCP calls | Single-session design, not a multi-tenant hosted security model. Do not put two reviewer sessions behind the same process or share a database. |
| Agent self-approval or unsafe rollback | Human-only decision API; no approval MCP tool; policy rechecked at proposal, approval, execution | The policy supports a synthetic timeout mismatch, not general incident causality. |
| Token and evidence leakage | Credentials stay server-side or in browser tab memory; API no-store/CSP/anti-framing headers; reviewer MCP audit stores hashed client/session/request IDs and tool names, not raw arguments or tokens; private files at mode `0600` | Browser access to a remote host needs an additional identity gate, origin validation, and a separate review. Raw SQLite backup contains private traces and must not be published. |
| Lost audit or premature cleanup | Full paginated audit, persisted grants/runs, no reset in reviewer mode, close refuses unresolved runs | SDK parent trace does not necessarily expose every nested MCP call; audit `run_id` associates calls with the one active local run window and is not a cryptographic Cominty attestation. |

The fixed fixture policy deliberately fails closed for unsupported targets, unknown incidents, missing timeout logs, invalid chronology, non-degraded service, or an already resolved incident. The `record_no_action` MCP tool remains available for uncertainty. Tests use disposable SQLite files and a test-only SDK double; they verify the application's handling and state transitions, **not** that a new Cominty agent would make the same choice. The browser tests mock HTTP responses and never contact Cominty.

## Live-session gate, still pending

Before any live message, obtain separate approval for the exact number of messages and the temporary MCP-only public route. Confirm the Cominty account balance, selected model and price, auto top-up setting, dedicated agent and OAuth connection, callback, token lifetime, and available credit. Check local preflight, the new incident's supported policy result, reviewer authentication, OAuth scope, grant expiry, one backend worker, and the tunnel route. Observe usage after each message. If a run is incomplete, interrupted, or ambiguous, stop and reconcile the Cominty thread and MCP audit before another grant or human approval. Close ingress immediately after the supervised session. No independent hosted access is prepared by this branch.
