# CloudPilot Investigator

CloudPilot Investigator is an agent-native incident response prototype built for the **Cominty AI Engineer Internship Agent-Native Product Challenge** (submission due November 7, 2026). A Cominty Managed Agent investigates a simulated service incident through an OAuth-protected MCP server, proposes a rollback, and waits for a human reviewer. After approval, the same agent thread executes the rollback in a SQLite sandbox and verifies recovery.

The first complete workflow ran on October 25, 2026 with real Cominty `chat.start` and `chat.send` requests and real MCP calls. The service and rollback are **simulated state in SQLite**; no production cloud resource was changed. The [sanitized execution record](docs/LIVE_EXECUTION.md) links to the evidence and distinguishes observed facts from agent interpretation.

The [product roadmap](docs/PRODUCT_ROADMAP.md) separates verified challenge milestones from later work. Phases [4A](docs/PHASE_4A.md), [4B](docs/SAFETY_EVALUATION.md) and [4C](docs/PHASE_4C.md) are merged. Phase 4D adds a separate [static reviewer demo](docs/PHASE_4D.md), prepared for review and publication approval.

![Recovered CloudPilot dashboard](docs/evidence/screenshots/05-recovered-service.jpg)

## Why an agent belongs in this workflow

The agent correlates incident details, metrics, logs, and deployment history, then chooses whether a rollback proposal is warranted. It cannot grant its own approval. A reviewer approves through the authenticated React dashboard; the backend records that decision before the agent can execute the proposal. The continuation reuses the original Cominty thread, giving the agent the earlier investigation context while the MCP server enforces the current database state.

## Architecture

```mermaid
flowchart LR
    Human[Human reviewer] --> UI[React and Vite dashboard]
    UI --> API[FastAPI backend]
    API -->|Cominty SDK chat.start / chat.send| Agent[Cominty Managed Agent]
    Agent -->|HTTPS, OAuth 2.1| Tunnel[Authenticated MCP tunnel]
    Tunnel --> MCP[Loopback MCP server]
    MCP --> DB[(SQLite sandbox)]
    API --> DB
    Human -->|Admin token, approval only| UI
```

The FastAPI backend and MCP server share one absolute `CLOUDPILOT_DB_PATH`. The public tunnel forwards to the loopback MCP service, not the admin API. The browser sends human approval to FastAPI; approval is not an MCP tool.

The **Incident Replay** and **Postmortem** views use only the committed [sanitized export](docs/evidence/live-execution.json). Their authenticated GET endpoints do not read the current sandbox or call Cominty. Open **Incident Command**, enter a reviewer token, then select either view. Replay offers step selection, previous/next navigation, source pointers and a recorded before/after comparison. The postmortem provides Markdown and printable HTML downloads; the browser's print dialog can save the HTML as PDF. See the [Phase 4C evidence guide](docs/PHASE_4C.md) for provenance and limits.

The **Phase 4D public reviewer mode** is a separate static build under `frontend/demo`. It needs no admin token, cannot reach the operational backend or MCP server, and offers four recorded views plus pre-generated Markdown, HTML and PDF reports. Its [security disclosure](docs/PHASE_4D_SECURITY.md) describes the allowlisted public data and browser checks. It has not been deployed.

| Layer | Implementation |
| --- | --- |
| Agent orchestration | Cominty Managed Agent via `cominty-sdk==1.1.0` |
| Agent tools | Python MCP server, eight tools, OAuth 2.1 authorization code with PKCE |
| Application API | FastAPI, agent run persistence, approval endpoint |
| Reviewer UI | React, TypeScript, Vite |
| Sandbox | SQLite incident, service, deployment, proposal, run, and audit records |
| Exposure | HTTPS tunnel to MCP only; MCP binds to loopback |

## Tool and approval boundaries

| MCP tools | Purpose |
| --- | --- |
| `get_incident`, `get_service_metrics`, `get_recent_logs`, `get_deployment_history` | Read incident evidence |
| `get_rollback_proposals` | Read proposal and approval state |
| `propose_rollback` | Create a pending proposal; cannot execute it |
| `execute_approved_rollback` | Execute only a proposal already approved by a human |
| `verify_service_health` | Read the post-action service state |

MCP uses protected-resource discovery, OAuth authorization code and PKCE, registered redirect validation, scoped access, hashed tokens, and Host/Origin checks. Unauthorized `/mcp` requests return HTTP 401. The dashboard uses a separate admin token for the reviewer action. The token is entered locally in a masked field and is not part of the agent's tool list. The store enforces the approval gate and records proposal, execution, and MCP audit events. See [setup](docs/COMINTY_SETUP.md) for configuration and [final review](docs/FINAL_REVIEW.md) for security scope and limitations.

## Verified live execution

| Step | Observed result |
| --- | --- |
| Investigation | A real `chat.start` call investigated `INC-1042`; MCP audit records the four incident-reading tools, `get_rollback_proposals`, and `propose_rollback`. |
| Human decision | The reviewer approved `prop-a3349bb80a` once through the authenticated dashboard, targeting `v2.4.0`. |
| Continuation | One real `chat.send` reused thread `26069855-0817-4ca1-8eda-600ab4998008`; MCP audit records `get_rollback_proposals`, `execute_approved_rollback`, and `verify_service_health`. |
| Recovery | Proposal `executed`; `checkout-api` healthy on `v2.4.0`; incident resolved; error rate **0.3%** and P95 latency **720 ms**; backend outcome `rollback_executed`. |
| Safety | Exactly one human approval and one rollback execution; no running or interrupted agent runs in the completed snapshot. |

The deployment of `v2.4.1` occurred **24.8 seconds before** the incident start. The original agent report inaccurately described this gap as four seconds, and its proposal described it as about 13 minutes. Both original statements remain in the preserved run record. The timeout change is a strong causal hypothesis supported by temporal proximity and simulated telemetry; the available evidence does not conclusively prove causation. The SDK progress trace records a successful parent tool step but does not expose every nested MCP call. The MCP audit and SQLite state provide the detailed action evidence.

The [evidence record](docs/LIVE_EXECUTION.md), [sanitized JSON export](docs/evidence/live-execution.json), and screenshots below support these claims:

| Screenshot | What it shows |
| --- | --- |
| [Pending proposal](docs/evidence/screenshots/01-proposal-pending.jpg) | Agent-created proposal before human approval |
| [Human approval](docs/evidence/screenshots/02-human-approval.jpg) | Approved proposal and reviewer action |
| [Continuation trace](docs/evidence/screenshots/03-continuation-trace.jpg) | Cominty continuation as displayed in the dashboard |
| [Agent recovery report](docs/evidence/screenshots/04-agent-recovery-report.jpg) | Agent's explanation following tool results |
| [Recovered service](docs/evidence/screenshots/05-recovered-service.jpg) | Final incident and service state |

These are recordings of the completed October 25 run, not a live run performed while viewing this README.

## Local installation and startup

Use Python 3.12 or 3.13 and Node.js 22. Work in a private local checkout; copy `.env.example` to `.env` and fill values privately. Keep `.env` out of Git. Set both services to the same absolute `CLOUDPILOT_DB_PATH`. For the completed sandbox, use the existing database and do not reseed it.

```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt -r backend/requirements-dev.txt
cd frontend && npm ci
```

In separate terminals from the repository root:

```bash
cd backend && .venv/bin/uvicorn app.api:app --host 127.0.0.1 --port 8000 --env-file ../.env
cd backend && .venv/bin/python -m app.mcp_server
cd frontend && npm run dev -- --host 127.0.0.1
```

Open `http://127.0.0.1:5173/`. The admin token belongs only in the dashboard's masked reviewer field. Cominty's hosted agent also requires a reachable authenticated HTTPS MCP endpoint; follow [the tunnel and OAuth setup guide](docs/COMINTY_SETUP.md) only in a sandbox you intend to expose. `scripts/preflight.py` checks a fresh investigation setup and expects an open incident; it is not a pass/fail test for this intentionally completed sandbox.

## Validation and delivery

GitHub Actions runs backend pytest, frontend Vitest and production builds, the offline safety evaluation, dependency audits, and Phase 4D static browser/security checks. No standalone lint command is configured. Historical October 25 results and scope remain in the [final engineering review](docs/FINAL_REVIEW.md).

The [demo storyboard and narration](docs/DEMO_PLAN.md) use the recorded execution without a new paid run. The [submission checklist](docs/SUBMISSION_CHECKLIST.md) tracks the requirements in the original Cominty recruitment invitation. The static reviewer link and updated video await separate publication work; this repository is the source and evidence package.

## Limits and next improvements

This is a single-incident, single-tenant proof of concept with synthetic telemetry and a local SQLite sandbox. It does not apply infrastructure changes or independently prove the timeout change caused the incident. The dashboard and API are designed for a local challenge demonstration, not a hosted production service. A future version could add tenant isolation, durable hosted deployment, broader incident datasets, independent causal checks, and an explicit nested MCP-call view in the UI.
