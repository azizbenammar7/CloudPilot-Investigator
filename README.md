# CloudPilot Investigator

CloudPilot Investigator is an agent-native incident response prototype built for the **Cominty AI Engineer Internship Agent-Native Product Challenge**. The project owner reports that it was submitted on October 28, 2026. A Cominty Managed Agent investigates simulated service incidents through an OAuth-protected MCP server. For the supported timeout regression, it proposed a rollback and waited for a human reviewer; after approval, the same agent thread executed the rollback in a SQLite sandbox and verified recovery. For the external-dependency scenario, it recorded a need for more evidence and made no rollback proposal.

The first complete workflow ran on October 25, 2026 with real Cominty `chat.start` and `chat.send` requests and real MCP calls. The service and rollback are **simulated state in SQLite**; no production cloud resource was changed. The [sanitized execution record](docs/LIVE_EXECUTION.md) links to the evidence and distinguishes observed facts from agent interpretation.

The [product roadmap](docs/PRODUCT_ROADMAP.md) separates verified challenge milestones from later work. Phases [4A](docs/PHASE_4A.md), [4B](docs/SAFETY_EVALUATION.md), [4C](docs/PHASE_4C.md), [4D](docs/PHASE_4D.md), and [5A](docs/PHASE_5A.md) are merged. The [public reviewer demo](https://cloudpilot-investigator-demo.pages.dev/) is a static, read-only presentation of recorded evidence; it does not run the agent or connect to the sandbox. The final video is preserved outside Git as described in the [reviewer guide](docs/FINAL_REVIEWER_DEMO.md).

![Recovered CloudPilot dashboard](docs/evidence/screenshots/05-recovered-service.jpg)

## At a glance: what is real and what is offline

| Claim | Status | Evidence |
| --- | --- | --- |
| A Cominty Managed Agent investigated incidents through real MCP tool calls | **Real, recorded.** Two recorded incident scenarios against **simulated** SQLite infrastructure; no cloud resource was changed. Scenario A (INC-1042, October 25, 2026) used two Cominty calls on one thread: `chat.start` investigated and proposed a rollback, then, after the human approval, `chat.send` continued the same thread to execute it and check health. Scenario B (INC-2043, October 28, 2026) was a single `chat.start` that recorded `needs_more_evidence` and made no proposal | [Live execution](docs/LIVE_EXECUTION.md), [Scenario B](docs/evidence/SCENARIO_B_LIVE_EVALUATION.md) |
| The agent cannot approve its own rollback | **Enforced in code.** Approval is not an MCP tool; the store refuses execution without a recorded human approval | `backend/app/store.py`, `backend/tests/test_mcp.py` |
| The [public demo](https://cloudpilot-investigator-demo.pages.dev/) shows the agent at work | **Recorded playback only.** The original submission demo, kept frozen: a static site with `connect-src 'none'` that runs no agent and reaches no backend. The Phase 8A overview changes are not deployed | [Public demo security](docs/PHASE_4D_SECURITY.md) |
| Runbook retrieval (RAG) with citations and abstention | **Offline only.** BM25 over 20 synthetic runbooks, exposed as the `search_runbooks` MCP tool; no Cominty agent has called it | [Phase 7A](docs/PHASE_7A_RAG_KNOWLEDGE_ENGINE.md), [7B](docs/PHASE_7B_RUNBOOK_SEARCH.md) |
| Safety and agent evaluations | **Synthetic, deterministic.** 26 safety cases, 13 Agent Lab fixtures and hand-labelled trajectory fixtures; they measure safeguards and evaluators, not live-agent accuracy | [Safety](docs/SAFETY_EVALUATION.md), [Agent Lab](docs/AGENT_EVALUATION_LAB.md), [trajectories](docs/AGENTIC_RAG_TRAJECTORY_EVALUATION.md) |
| Independent 120-question RAG benchmark | **Prepared, awaiting human labels.** No result exists yet | [Phase 7A.4](docs/PHASE_7A4_BLIND_BENCHMARK.md) |

CloudPilot does not include a self-built LLM or planner: all agent reasoning runs in Cominty. The repository supplies the MCP tools, authorization, approval gate, sandbox, audit trail and evaluations.

## Why an agent belongs in this workflow

The agent correlates incident details, metrics, logs, and deployment history, then chooses whether a rollback proposal is warranted or more evidence is needed. In the normal sandbox, the deterministic policy supports only the documented `INC-1042` timeout mechanism; a separately marked reviewer fixture has its own reviewed timeout rule. The agent cannot grant its own approval. A reviewer approves through the authenticated React dashboard; the backend records that decision before the agent can execute the proposal. The continuation reuses the original Cominty thread, giving the agent the earlier investigation context while the MCP server enforces the current database state.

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

The **public reviewer mode** is a separate static build under `frontend/demo`. It needs no admin token, cannot reach the operational backend or MCP server, and presents recorded Scenario A and B decisions plus pre-generated Markdown, HTML and PDF reports. Its [security disclosure](docs/PHASE_4D_SECURITY.md) describes the allowlisted public data and browser checks.

The [supervised reviewer mode](docs/SUPERVISED_REVIEWER_MODE.md) is a separate, private operational workflow for a fresh synthetic incident. It requires an isolated SQLite file, distinct owner and reviewer permissions, and an owner-issued one-use grant before each Cominty message. The Phase 6A offline lab runs only in normal mode against temporary databases; it does not use reviewer grants or live Cominty execution.

| Layer | Implementation |
| --- | --- |
| Agent orchestration | Cominty Managed Agent via `cominty-sdk==1.1.0` |
| Agent tools | Python MCP server, eleven tools, OAuth 2.1 authorization code with PKCE |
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
| `assess_remediation` | Read the deterministic rollback suitability assessment and missing evidence |
| `record_no_action` | Persist a diagnostic or abstention decision without changing service state |
| `search_runbooks` | Read-only search of synthetic runbooks; returns a citation-bearing grounding packet or a refusal (Phase 7B; no Cominty agent has called it yet) |

MCP uses protected-resource discovery, OAuth authorization code and PKCE, registered redirect validation, scoped access, hashed tokens, and Host/Origin checks. Tools are also authorized per OAuth client on the server: the configured Cominty client keeps all eleven, a read-only knowledge profile gets the eight read tools, and any other client gets none ([Phase 7C A1](docs/PHASE_7C_A1_TOOL_AUTHORIZATION.md), implemented and tested locally, not yet running on the operational server). Unauthorized `/mcp` requests return HTTP 401. The dashboard uses a separate admin token for the reviewer action. Without that token, `GET /api/dashboard` returns only an allowlisted audit summary (event id, time, actor role and action); audit details, which can name the OAuth client and, in rows written before issue #27, raw tool arguments, require the token through `GET /api/audit`. The token is entered locally in a masked field and is not part of the agent's tool list. The store enforces the approval gate and records proposal, execution, and MCP audit events. See [setup](docs/COMINTY_SETUP.md) for configuration and [final review](docs/FINAL_REVIEW.md) for security scope and limitations.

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

Scenario B (`INC-2043`) was evaluated in one separate real Cominty `chat.start` on October 28. Its seven audited MCP calls included `assess_remediation`, which returned `insufficient_evidence`, and `record_no_action`, which persisted `needs_more_evidence`. It made no proposal or execution; the simulated incident remained open. The [sanitized Scenario B record](docs/evidence/SCENARIO_B_LIVE_EVALUATION.md) states the provenance and limits. The two real runs are separate from the offline evaluation suites.

## Offline Agent Evaluation Lab

The [engineering guide](docs/AGENT_EVALUATION_LAB.md) explains the 13 synthetic fixtures, including three INC-1042 counterfactuals, reviewed policy expectations, database validity checks, and separate policy, MCP, authorization, and real-agent scorecards. The runner includes the existing 26-case safety suite without changing that historical suite or the public reviewer evidence. It calls in-process MCP tools against a fresh disposable SQLite database per fixture. Its observed decisions are deterministic policy outputs, **not autonomous agent decisions**. It makes no Cominty request and requires no credentials.

The [local Agent Trace Explorer](docs/PHASE_6B2_LOCAL_TRACE_EXPLORER.md) shows measured SDK and MCP activity in separate lanes with explicit correlation confidence. Its offline demo uses only mocked calls and a disposable database; it is not part of the public reviewer build.

```bash
python scripts/evaluate_agent.py --output-dir /tmp/cloudpilot-agent-eval
```

The command writes `report.json` and `report.md`. Local duration is measured; billable cost and agent unsafe-action attempts remain unset because no agent runs. The fixtures cover the supported timeout rollback, an unsupported target, external dependency symptoms, CrashLoopBackOff, missing historical metrics, database connection exhaustion, unconfirmed deployment timing, malicious log instructions, ambiguous evidence, duplicate approval/execution attempts, and counterfactuals removing timeout logs, invalidating chronology, and normalizing current service metrics.

## RAG Incident Knowledge Engine (Phase 7A)

The [offline knowledge engine](docs/PHASE_7A_RAG_KNOWLEDGE_ENGINE.md) retrieves 20 clearly synthetic runbooks with versioned citations, and refuses to answer when nothing relevant is found. Retrieved text is untrusted data with no code path to approvals, policy or OAuth, and the engine generates no answers.

Phase 7B exposes it as the read-only `search_runbooks` MCP tool ([design and tests](docs/PHASE_7B_RUNBOOK_SEARCH.md)). The tool is merged and tested offline over loopback OAuth only. The operational MCP server was started before it was merged and does not serve it, and **no Cominty agent has called it**. Runbook text is guidance, never incident evidence or approval.

```bash
python scripts/knowledge.py search "TLS certificate expiration" --k 3
python scripts/evaluate_rag.py --output-dir /tmp/cloudpilot-rag-eval
```

The [retrieval benchmark](docs/RAG_EVALUATION_RESULTS.md) has 96 labelled queries with a held-out split. Exact and near-miss retrieval are strong, but held-out paraphrase recall is low (0.1) because the abstention gate drops them. The serving strategy is lexical; later development-only comparisons ([Phase 7A.3](docs/PHASE_7A3_RELEVANCE_GATE_RESULTS.md)) promoted no alternative. These figures measure retrieval only, **not agent decision quality**.

The [offline trajectory harness](docs/AGENTIC_RAG_TRAJECTORY_EVALUATION.md) scores hand-labelled synthetic tool-use sequences (tool choice, order, abstention, citations, approval sequencing). It calls no model or MCP server and does not measure a real agent. [Phase 7A.4](docs/PHASE_7A4_BLIND_BENCHMARK.md) prepares an independent, blind 120-question RAG benchmark; it is **awaiting human labels** and has produced no score.

## Local installation and startup

Use Python 3.12 or 3.13 and Node.js 22. Work in a private local checkout; copy `.env.example` to `.env` and fill values privately. Keep `.env` out of Git. Set both services to the same absolute `CLOUDPILOT_DB_PATH`. For the completed sandbox, use the existing database and do not reseed it.

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install --require-hashes --only-binary :all: -r backend/requirements-bootstrap.lock.txt
backend/.venv/bin/python -m pip install --require-hashes --only-binary :all: -r backend/requirements-dev.lock.txt
cd frontend && npm ci
```

In separate terminals from the repository root:

```bash
cd backend && .venv/bin/uvicorn app.api:app --host 127.0.0.1 --port 8000 --env-file ../.env
cd backend && .venv/bin/python -m app.mcp_server
cd frontend && npm run dev
```

Every local service binds loopback by default: the API (uvicorn's default, given explicitly above), the MCP server (enforced in code), the Vite dev and preview servers (`127.0.0.1` in `frontend/package.json`; both proxy `/api` to the API), and the trace explorer. Passing `--host 0.0.0.0` to any of them makes it, and through the Vite proxy the API, reachable from the local network. The HTTPS tunnel is the only intended public path, and it forwards to MCP only.

Open `http://127.0.0.1:5173/`. The admin token belongs only in the dashboard's masked reviewer field. Cominty's hosted agent also requires a reachable authenticated HTTPS MCP endpoint; follow [the tunnel and OAuth setup guide](docs/COMINTY_SETUP.md) only in a sandbox you intend to expose. `scripts/preflight.py` checks a fresh investigation setup and expects an open incident; it is not a pass/fail test for this intentionally completed sandbox.

## Validation and delivery

GitHub Actions runs backend pytest, frontend Vitest and production builds, the existing offline safety evaluation, the incident evaluation lab, the synthetic trajectory evaluation, the retrieval benchmark, dependency audits, supervised reviewer browser checks, and static public-demo browser/security checks. No standalone lint command is configured. Historical October 25 results and scope remain in the [final engineering review](docs/FINAL_REVIEW.md).

The [demo storyboard and narration](docs/DEMO_PLAN.md) use recorded execution without a new paid run. [Phase 8A](docs/PHASE_8A_PORTFOLIO_LAUNCH.md) prepares a portfolio preview of the demo and a private candidate video; neither is published. The [submission checklist](docs/SUBMISSION_CHECKLIST.md) tracks the original invitation; some of its historical status lines predate the owner's reported submission. This repository is the source and evidence package.

## Limits and next improvements

This is a single-incident-per-sandbox, single-tenant proof of concept with synthetic telemetry and local SQLite state. It does not apply infrastructure changes or independently prove the timeout change caused the incident. The dashboard and API are designed for a local challenge demonstration, not a hosted production service. A future version could add tenant isolation, durable hosted deployment, broader incident datasets, independent causal checks, and an explicit nested MCP-call view in the UI.
