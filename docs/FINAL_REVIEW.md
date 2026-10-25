# Final engineering review — October 25, 2026

## Scope and result

Reviewed the existing FastAPI, React, MCP OAuth, SQLite store, Cominty SDK bridge, tests, CI, Git-tracked files, and the completed live evidence. This delivery changes documentation and adds a sanitized evidence bundle; it does not alter application logic, credentials, the completed database, or infrastructure.

The architecture has a clear enforcement boundary: Cominty supplies agent reasoning and tool selection; MCP authenticates remote tool calls; the store checks proposal state under SQLite write transactions; a separate FastAPI admin route records the human decision. The same database path must be configured in both local services. The [live execution review](LIVE_EXECUTION.md) confirms the intended path happened once in the simulated sandbox.

## Checks performed

| Check | Result |
| --- | --- |
| Backend `cd backend && PYTHONPATH=. .venv/bin/pytest -q` | **84 passed** (2.54 seconds on final rerun) |
| Frontend `cd frontend && npm test` | **8 passed** (one test file) |
| Frontend `cd frontend && npm run build` | **Passed** TypeScript and Vite build |
| GitHub Actions on inspected `main` revision | [Latest inspected run passed](https://github.com/azizbenammar7/CloudPilot-Investigator/actions/runs/40202858389); workflow executes backend pytest and frontend test/build on Python 3.12 / Node 22 |
| Dedicated lint task | None configured in this repository; no lint pass is claimed |
| Completed SQLite snapshot | SQLite backup API copy, SHA-256 and `PRAGMA integrity_check=ok`; source/backup counts and final state matched |

These checks validate deterministic application paths and a real prior agent execution. They do not constitute a production security assessment or prove that an external payment provider would recover identically.

## Security and repository hygiene

- The MCP service binds to loopback; the configured HTTPS tunnel reaches that service only. OAuth protected-resource discovery, authorization code with PKCE S256, consent, registered redirect, scoped bearer tokens, hashed token storage, Host checks, and Origin checks are implemented in `backend/app/mcp_auth.py`.
- The agent tool catalog excludes human approval. The FastAPI approval endpoint requires the separately configured admin token. Proposal execution checks the approved state in the store; the completed audit contains one approval and one execution.
- `.env`, SQLite databases, OAuth storage, and logs are ignored by Git. The submitted evidence export excludes private OAuth client/session/RPC data and local paths. Selected screenshots were visually reviewed; a screenshot of the Cominty credits/account page was deliberately excluded.
- The sanitized bundle still contains opaque run, message, thread, and proposal IDs needed for reproducibility. They are identifiers, not credentials. Reviewers should not interpret the bundle as a shareable production incident export.
- `GET /api/dashboard` and `GET /api/health` are unauthenticated in this local prototype; run history and mutations require the admin token. The API should remain local unless separate access controls are added. The challenge demo is not a multi-tenant hosted service.

## Material limitations and next engineering work

1. **Hosted access:** The local React/FastAPI app is not a reviewer-accessible deployed demo. Provide a safe demo link or clarify with the challenge organizer whether the recorded walkthrough plus repository meets the “working demo/application link” requirement. No production deployment was performed for this delivery.
2. **Sandbox realism:** Telemetry and rollback effects are synthetic. The evidence supports the agent's recommendation in this scenario but does not establish production causality. The original timing errors are documented in [live evidence](LIVE_EXECUTION.md).
3. **Trace granularity:** The Cominty SDK progress trace does not enumerate nested MCP calls. The authenticated MCP audit is the source of the detailed call sequence; the UI should eventually make that distinction clearer.
4. **Deployment hardening:** Before hosting the admin API, add user/session authentication, tenant boundaries, rate limits, and a deployment-specific secret/observability policy. These are future requirements, not changes necessary to demonstrate the completed local workflow.

No high-priority functional defect in the completed sandbox workflow was established by this review. There are no application-code changes in this delivery.
