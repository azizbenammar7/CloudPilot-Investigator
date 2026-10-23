# CloudPilot AI — Agent-Native Incident Recovery

> **Status: Development starter (Oct 23, 2026).** The deterministic incident sandbox and backend approval boundary have been tested locally. The Cominty Managed Agent connection, MCP registration, React build, and public deployment **have not** been end-to-end validated. Do **not** describe this repository as a completed Cominty challenge submission yet.

CloudPilot AI is an agent-native operations proof of concept. When an e-commerce checkout service degrades after a bad deployment, a **Cominty Managed Agent** investigates the incident using real tool calls to a simulated environment, proposes a specific remediation, waits for a human decision, performs the approved action, and verifies service recovery.

The checkout service is intentionally **simulated**. The investigation, approval records, audit trail and rollback are designed to be real state transitions in a SQLite database. All LLM and agent orchestration is delegated to **Cominty**, not reproduced locally.

## Demo use case

1. `checkout-api` runs release `v2.4.1`, whose gateway timeout is set too low (100 ms).
2. Metrics show 38% errors and a 4,800 ms P95 latency. Logs contain payment provider timeout errors.
3. A Cominty Managed Agent reads the incident, logs, metrics and deployment history via an MCP connection.
4. The agent creates a **pending** rollback proposal, based on observed evidence.
5. A human reviewer approves or rejects the proposal via the React dashboard. Approval alone changes **nothing** about the service.
6. On an approved continuation, Cominty invokes the remediation tool; the tool enforces approval and makes a real DB state transition. The agent reads fresh health metrics to verify recovery.

## Architecture

```text
React 19 / Vite
  └── FastAPI (read APIs, Cominty SDK 1.1.0, approval gateway)
        ├── SQLite incident sandbox + audit log
        └── Cominty Managed Agent API
              └── Cominty MCP connection (requires setup in platform)
                    └── Python MCP server (read tools + gated rollback)
                          └── Same isolated SQLite sandbox
```

**Important:** The MCP server requires OAuth 2.1 (authorization code + PKCE, owner consent gated by the admin token), binds loopback only, and is meant to be reached through an HTTPS tunnel (`scripts/mcp_tunnel.sh`). The connection from Cominty's own client has not been tested yet. See [docs/COMINTY_SETUP.md](docs/COMINTY_SETUP.md#connecting-the-mcp-server).

## Local setup

### Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
export CLOUDPILOT_ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export CLOUDPILOT_DB_PATH="$PWD/cloudpilot.db"
uvicorn app.api:app --reload --port 8000
```

The public/read-only sandbox can then be viewed at `http://localhost:8000/api/dashboard` and API docs at `http://localhost:8000/docs`. The admin token protects agent invocations, approvals, test setup and resets; it must be entered into the UI and **not** committed or embedded in frontend JavaScript.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Vite proxies `/api` to `http://localhost:8000` during local development. `VITE_API_URL` can be configured as the backend public URL for deployment (it contains **no** secret). Frontend dependencies are not included in the zip and must be installed on your machine.

### Local deterministic tests

```bash
cd backend
PYTHONPATH=. pytest -q
```

These tests cover a degraded incident, bad rollback targets, rejected proposals, approval enforcement, idempotence, concurrent execution (exactly-once), proposal provenance, MCP tool registration and audit, agent-run persistence and failure handling (with the SDK client stubbed at the test boundary), thread-ownership checks, reset and REST access control. They **do not** prove any Cominty API call worked.

### Connect Cominty — required before final demo

Follow [docs/COMINTY_SETUP.md](docs/COMINTY_SETUP.md). You must create a Managed Agent, register the custom MCP integration, safely expose/authenticate MCP if remote, configure SDK credentials and run a live investigation.

```bash
export COMINTY_API_KEY="<your secret>"
export COMINTY_USER_ID="user_..."
export COMINTY_AGENT_ID="<the agent id shown in Cominty>"
# In a SEPARATE terminal on your local machine, inspect MCP tools first
# (serves http://127.0.0.1:8001/mcp; override with CLOUDPILOT_MCP_HOST / CLOUDPILOT_MCP_PORT):
cd backend
python -m app.mcp_server --env-file ../.env   # needs the MCP OAuth settings from .env.example
```

Never assume the Cominty connection works simply because the dashboard says SDK credentials are configured. The backend only reports that the necessary environment variables are present.

## API surface

| Route | Purpose | Authorization |
|---|---|---|
| `GET /api/health` | Service status and Cominty credential presence | public |
| `GET /api/dashboard` | Sandbox service/incident/proposals/audit | public |
| `POST /api/investigations` | Trigger the Cominty agent | admin token |
| `POST /api/investigations/{thread_id}/continue` | Continue after approval | admin token |
| `POST /api/proposals/{id}/decision` | Approve / reject | admin token |
| `POST /api/reset` | Restore the deterministic incident | admin token |
| `POST /api/test/proposal` | Local testing only; **does not use Cominty** | admin token |

The local development UI includes a visibly marked **LOCAL UI TEST ONLY** control. That control is removed from the production frontend build. It must not be used to claim a Cominty tool action took place.

## Safety and limitations

- Scope: a **single**, synthetic checkout incident, with one known-good rollback target.
- Never grant Cominty or the MCP server access to actual AWS credentials or production Kubernetes.
- Browser never receives the Cominty API key.
- Server-side approval is checked in the tool execution path, not by trusting the LLM's text.
- Approved rollback is idempotent; repeated calls report `already_executed`.
- A thread continuation must be tied to user/session ownership before production multi-user use.
- MCP OAuth is verified locally only, not yet from Cominty. No live SSE event delivery, CI/CD runtime deployment or vendor token usage metrics have been verified yet.
- At present the app responds after the Cominty execution completes. Live streaming UI is optional improvement after successful first integration.

## Tech stack

Python · FastAPI · `cominty-sdk==1.1.0` · MCP Python SDK v2 · SQLite · React/TypeScript · Vite

## Submission checklist

- [ ] MCP server registered with Cominty, and live tools successfully invoked.
- [ ] Agent-generated proposal persisted in SQLite (no manual seeding).
- [ ] Unapproved rollback is refused; approved rollback succeeds.
- [ ] Agent verifies the service health using a fresh tool call.
- [ ] Deployed frontend/backend and protected MCP accessible to reviewers.
- [ ] All secrets removed from repository and logs.
- [ ] 2–3-minute screen recording with real agent events.
- [ ] Honest README and architecture diagram updated to reflect tested behavior.

## References

- [Official Cominty SDK v1.1.0](https://pypi.org/project/cominty-sdk/1.1.0/)
- [Cominty Managed Agents](https://www.cominty.ai/managed-agents)
- [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)

Built for the Cominty AI Engineer Internship challenge, November 2026.
