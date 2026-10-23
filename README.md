# CloudPilot Investigator

Agent-native cloud incident investigation and recovery, powered by **Cominty Managed Agents**, **MCP**, **FastAPI** and
**React**.

> **Status (2026-10-23): work in progress.** The sandbox, approval gate, MCP server and OAuth have been tested locally,
> and a Cominty agent has called CloudPilot's read-only MCP tools live. The **full live remediation workflow**
> (agent proposal → human approval → agent-executed rollback → agent verification) **has not been run against Cominty
> yet**. See [Verification status](#verification-status) for exactly what has and has not been proven.

## What it does

A checkout service degrades after a bad release. A Cominty Managed Agent:

1. **Investigates** by calling MCP tools: incident, metrics, logs and deployment history.
2. **Diagnoses** the cause from that evidence. Release `v2.4.1` lowered the payment gateway timeout to 100 ms; three
   attempts plus 1.5 s and 3 s backoff explain the 4,800 ms p95 and 38% error rate.
3. **Proposes** a rollback to `v2.4.0`. The proposal is stored as `pending` and changes nothing.
4. **Waits for a human.** A reviewer approves or rejects it in the dashboard. The agent has no tool that can approve.
5. **Remediates** in the same Cominty thread. The rollback tool refuses anything that is not approved.
6. **Verifies** recovery with a fresh health read.

The checkout service is **simulated**, but every proposal, approval, rollback and tool call is a real state change in
SQLite, with an audit row naming who did it. All reasoning and tool selection happen in Cominty. CloudPilot never runs
its own LLM loop and never fabricates agent output.

## Architecture

```text
frontend/  React 19 + Vite + TypeScript ──/api──▶ backend/app/api.py   FastAPI :8000
                                                   │  ├─ store.py      SQLite sandbox, audit log, agent_runs
                                                   │  └─ cominty-sdk 1.1.0 ──▶ Cominty Managed Agent API
                                                   │                                │ agent calls MCP tools
backend/app/mcp_server.py  MCP (streamable HTTP) 127.0.0.1:8001/mcp ◀── HTTPS tunnel ┘
                            ├─ mcp_auth.py     OAuth 2.1 authorization + resource server
                            └─ store.py        same SQLite database
```

| Component | Role |
| --- | --- |
| `backend/app/store.py` | The only code that mutates state. Writes use `BEGIN IMMEDIATE`, so check-then-update is atomic. Every mutation writes an audit row with its real actor (`system`, `mcp-agent`, `human-reviewer`, `local-test`, `backend`). |
| `backend/app/api.py` | REST API for the dashboard. Starts and continues Cominty runs with the SDK, persists each run (thread id, tool trace, status) and allows continuations only for threads it started. Runs one agent call at a time. |
| `backend/app/mcp_server.py` | MCP server exposing the 8 sandbox tools to the Cominty agent. Each tool call is audited with the OAuth client, MCP session and request id. |
| `backend/app/mcp_auth.py` | OAuth 2.1 for the MCP server: discovery metadata, authorization code + PKCE (S256), owner consent gated by the admin token, rotating refresh tokens, token hashes only. |
| `frontend/src/App.tsx` | Dashboard: incident, metrics, approval queue, agent trace and audit log. |

### Cominty integration

- **SDK** (`cominty-sdk==1.1.0`): `api.py` uses `AsyncCominty`, `chat.start`, `chat.send` (continuation on the same
  thread), `run.result()` and the `ToolCall` / `LlmStep` progress events. Only APIs confirmed in the installed SDK source
  are used (see [docs/COMINTY_SETUP.md](docs/COMINTY_SETUP.md#vendor-facts-versus-assumptions-re-checked-2026-10-23)).
- **Agent**: the "CloudPilot Investigator" Managed Agent is created in the Cominty platform. Its instructions are in
  [docs/AGENT_INSTRUCTIONS.md](docs/AGENT_INSTRUCTIONS.md).
- **MCP**: CloudPilot is registered in Cominty as a custom remote MCP server, with OAuth discovery and a pre-registered
  client.
- **No fallback**: if Cominty is not configured, the agent endpoints return `503`. They never simulate a result.

### MCP tools

| Tool | Effect |
| --- | --- |
| `get_incident`, `get_service_metrics`, `get_recent_logs`, `get_deployment_history` | Read-only evidence |
| `propose_rollback` | Creates a **pending** proposal; changes nothing else |
| `get_rollback_proposals` | Reads proposal status, including the human decision |
| `execute_approved_rollback` | Rolls back **only** if a human approved the proposal; executes exactly once |
| `verify_service_health` | Fresh health read after remediation |

Approving or rejecting is deliberately **not** an MCP tool. A test (`tests/test_mcp.py`) enforces this.

## Security model

- **Human approval is enforced in code** (`store.execute_approved_rollback`), not by trusting the agent's text. Repeated
  or concurrent execution runs once; later calls return `already_executed`.
- **Secrets stay in a git-ignored root `.env`**: Cominty API key, user and agent ids, admin token, and the MCP OAuth
  client secret. They are never sent to the browser or put in `VITE_*` variables. `.env.example` lists the names with
  empty values.
- **Admin token** (`X-Demo-Token` header) protects investigations, approvals, resets and the local test endpoint. Read
  endpoints are public.
- **MCP server fails closed**: it will not start without its OAuth settings, binds loopback only, rejects unknown `Host`
  headers and browser origins, allows only Cominty's registered redirect URI, and needs the owner to type the admin
  token on a consent page before issuing a code. Access tokens last 1 hour and refresh tokens rotate. Only SHA-256
  hashes of tokens are stored.
- **Public exposure** happens only through `scripts/mcp_tunnel.sh`, which asks for confirmation, keeps ngrok's local
  inspector off, and first checks that `/mcp` answers `401`. An IP allowlist for Cominty's published addresses can be
  added at the tunnel edge; it is not enforced in the app.
- **Provider errors** are reported as exception class names only. Response bodies are never echoed back.

## Verification status

**Verified locally**

- 42 backend tests pass: approval enforcement, bad targets, rejection, idempotence, concurrent execution (exactly once,
  race reproduced without the lock), audit attribution, MCP tool registration and audit, OAuth flows, and agent-run
  persistence and failure handling. The Cominty client is stubbed at the test boundary.
- Frontend typecheck and production build pass. The development-only test control is absent from the production
  bundle.
- MCP server over streamable HTTP lists 8 tools and audits each call.
- MCP OAuth end to end with the official MCP Python OAuth client: 401 discovery, metadata, PKCE, consent, token, tools.
  Both client-auth methods work, and a wrong admin token is refused.

**Verified live with Cominty (2026-10-23)**

- From the Cominty platform's test UI, the CloudPilot Investigator agent completed OAuth consent and called the four
  read-only tools through the HTTPS tunnel. Its report matched the tool output. No remediation tool was called.

**Not yet verified**

- An API-driven run started from the CloudPilot backend with the Cominty SDK.
- The agent creating a real proposal, human approval, the agent executing the rollback, and the agent verifying
  recovery, all live.
- Cominty refreshing its MCP access token after the 1-hour expiry.
- Any hosted deployment of the frontend or backend.

## Local setup

Requirements: Python 3.13 (with [uv](https://docs.astral.sh/uv/)), Node.js 22.

```bash
cp .env.example .env   # fill in values, then: chmod 600 .env
```

Generate local secrets with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Cominty values come from
the Cominty platform (see [docs/COMINTY_SETUP.md](docs/COMINTY_SETUP.md)). Never commit `.env`.

### Backend

```bash
cd backend
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt
PYTHONPATH=. .venv/bin/pytest -q
.venv/bin/uvicorn app.api:app --reload --port 8000 --env-file ../.env
```

API docs: `http://localhost:8000/docs`.

### MCP server

```bash
cd backend
.venv/bin/python -m app.mcp_server --env-file ../.env    # http://127.0.0.1:8001/mcp, OAuth required
```

To let Cominty reach it, follow [docs/COMINTY_SETUP.md](docs/COMINTY_SETUP.md#connecting-the-mcp-server) and run
`scripts/mcp_tunnel.sh` only when you intend to expose it.

### Frontend

```bash
cd frontend
npm install
npm run dev     # http://localhost:5173, proxies /api to :8000
npm run build   # typecheck + production build
```

### Pre-demo check

```bash
backend/.venv/bin/python scripts/preflight.py
```

It reports whether each setting is present (never its value) and checks local state. It makes no Cominty calls. The
demo runbook is in [docs/DEMO_PLAN.md](docs/DEMO_PLAN.md).

## API

| Route | Purpose | Auth |
| --- | --- | --- |
| `GET /api/health` | Service status and whether Cominty settings are present | public |
| `GET /api/dashboard` | Service, incident, metrics, logs, deployments, proposals, audit log, latest agent run | public |
| `POST /api/investigations` | Start a Cominty agent investigation | admin token |
| `POST /api/investigations/{thread_id}/continue` | Continue a CloudPilot-started thread after a decision | admin token |
| `POST /api/proposals/{id}/decision` | Approve or reject a proposal | admin token |
| `POST /api/reset` | Restore the seeded incident | admin token |
| `POST /api/test/proposal` | Local UI testing only, audited as `local-test`; does **not** use Cominty | admin token |

## Repository layout

```text
backend/app/        FastAPI app, MCP server, OAuth, SQLite store
backend/tests/      pytest suite (42 tests)
frontend/src/       React dashboard
scripts/            mcp_tunnel.sh (guarded public exposure), preflight.py (local readiness check)
docs/               Cominty setup, agent instructions, demo runbook
```

## Limitations

- One synthetic incident with one known-good rollback target. Do not connect real cloud credentials or production
  infrastructure.
- Thread continuations are limited to threads this backend started. Per-user ownership is still needed for multi-user
  use.
- The API answers after the Cominty run finishes. There is no live event streaming to the UI yet.

## Tech stack

Python 3.13 · FastAPI · `cominty-sdk` 1.1.0 · MCP Python SDK 2.x · SQLite · React 19 · TypeScript · Vite

Built for the Cominty AI Engineer Internship challenge.
