# CloudPilot AI — project guide for Claude

Cominty AI Engineer Internship challenge. **Deadline: 2026-11-07.** Agent-native incident recovery:
investigate → diagnose → human approval → remediation → verification, with all agent reasoning done by a
**Cominty Managed Agent** calling our MCP tools against a simulated checkout service.

## Architecture

```text
frontend/ React 19 + Vite + TS (single App.tsx)  ──/api proxy──▶  backend/app/api.py  FastAPI :8000
                                                                    │  ├─ store.py  SQLite sandbox + audit + agent_runs
                                                                    │  └─ cominty-sdk 1.1.0 ──▶ Cominty API (ds.cominty.com)
                                                                    │                              │ agent calls MCP tools
backend/app/mcp_server.py  MCPServer (mcp 2.3) streamable HTTP 127.0.0.1:8001/mcp ◀── HTTPS tunnel ──┘ (Cominty side NOT yet verified)
                            ├─ mcp_auth.py  OAuth 2.1 AS+RS (PKCE, admin-token consent, mcp_auth.db)
                            └─ same store.py / same SQLite file
```

- `store.py` is the only place that mutates state. Mutations use `conn(write=True)` (`BEGIN IMMEDIATE`) so
  check-then-update is atomic. Every mutation writes an `audit` row with an honest `actor`.
- Actors: `system`, `mcp-agent` (anything arriving through the MCP server), `human-reviewer` (approval route),
  `local-test` (`/api/test/proposal`), `backend` (agent-run bookkeeping). Never label non-agent writes as agent writes.
- `decide_proposal` (approve/reject) must **never** be exposed as an MCP tool. `tests/test_mcp.py` enforces this.
- `api.py` persists each Cominty run to `agent_runs` (thread id, trace, status). Continuations are only allowed
  for thread ids in that table. One agent run at a time (`_agent_lock`) to protect credits.

## Commands

```bash
# backend (Python 3.13 venv at backend/.venv, created with uv)
cd backend
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt
PYTHONPATH=. .venv/bin/pytest -q                                   # 42 tests
.venv/bin/uvicorn app.api:app --reload --port 8000 --env-file ../.env
.venv/bin/python -m app.mcp_server --env-file ../.env              # MCP on 127.0.0.1:8001/mcp, OAuth required

# frontend
cd frontend
npm install
npx tsc -b            # typecheck
npm run build         # tsc + vite build
npm run dev           # :5173, proxies /api to :8000
```

## Rules

- **Cominty only.** No other LLM/agent framework, no locally generated "agent reasoning", no fabricated tool
  traces or Cominty responses. If Cominty is not configured, endpoints return 503; they never fall back.
- Tests may stub the SDK client at the test boundary (`tests/test_agent_runs.py`) to test *our* handling.
  That stub must never be reachable from production code.
- Do not spend Cominty credits, push to GitHub, deploy, or create external resources without explicit approval.
- Approval is enforced in `store.execute_approved_rollback`, not by trusting the agent's text.
- Use only SDK APIs verified in the installed `cominty-sdk` source (see `docs/COMINTY_SETUP.md` → Vendor facts).

## Security constraints

- Secrets live only in the git-ignored root `.env` (`COMINTY_API_KEY`, `COMINTY_USER_ID`, `COMINTY_AGENT_ID`,
  `CLOUDPILOT_ADMIN_TOKEN`). Never print, log, commit, or put them in frontend code/`VITE_*` vars.
- Admin token (`X-Demo-Token` header) gates investigations, approvals, resets, and the test endpoint.
- MCP server requires OAuth (`mcp_auth.py`) and fails closed without its settings. It binds loopback only; public access is
  only via `scripts/mcp_tunnel.sh`, and only with the owner's approval. Keep the Host allowlist, redirect-URI allowlist
  and admin-token consent. Optional edge IP allowlist: `52.212.77.212`, `35.181.33.151`, `15.236.199.198`.
- `CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET` and `mcp_auth.db` are secrets too. Only token hashes are stored; never log tokens.
- Cominty errors are surfaced as exception class names only; never echo provider bodies.

## Current status (2026-10-23)

Verified locally: backend 42/42 tests; frontend typecheck + production build; dev-only test control absent from
the prod bundle; MCP server over streamable HTTP lists 8 tools and audits each call; concurrent rollback executes
exactly once (race reproduced without the lock, fixed with it). MCP OAuth: a live uvicorn server was driven by the
official MCP Python OAuth client (401 discovery → PRM → AS metadata → PKCE → consent → token → tools), using both
client-auth methods; a wrong admin token was refused.

Account owner confirmed: the "CloudPilot Investigator" agent exists, and Cominty accepts a custom remote MCP URL with
automatic auth detection plus optional OAuth client credentials.

First live Cominty test (TEST UI, 2026-10-23 16:35 UTC): the agent called the 4 read tools through the tunnel with the
Cominty OAuth client (edge IP 15.236.199.198); its report matched the tool output; no remediation. Seed data now uses one
timeline anchored to seed time (logs.at, incidents.detected_at; older rows keep NULL) with retry/backoff evidence for the
4800 ms p95, and rollback restores `store.BASELINE`. `tool_call` audit rows end with `client= session= rpc=`. Pre-demo
check: `backend/.venv/bin/python scripts/preflight.py` (no Cominty calls). Runbook: docs/DEMO_PLAN.md.

Not verified / blocked on the account owner:
1. `COMINTY_API_KEY`, `COMINTY_USER_ID`, `COMINTY_AGENT_ID` are empty in `.env`; API server must restart after they are set.
2. Live sandbox still holds the pre-fix seed (reset needs owner approval); the running MCP server predates the audit and
   seed changes (restart needs owner approval: it briefly drops the public endpoint).
3. Cominty refreshing its MCP access token (1 h TTL) has not been observed yet.
4. First API-driven live run (2 paid runs, `max_steps=8`; needs explicit approval).
