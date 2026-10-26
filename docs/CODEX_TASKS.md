# Historical Codex prompts

These prompts document the original implementation plan and are **not** the current project status. The real Cominty investigation and same-thread rollback continuation completed on October 25, 2026; see [live execution](LIVE_EXECUTION.md) and the [final engineering review](FINAL_REVIEW.md). Do not rerun the completed sandbox to follow these prompts.

## Task 1 — Review and run the repository

> You are a senior Python and TypeScript engineer. Review this CloudPilot AI repo without changing business semantics. Install dependencies. Run `PYTHONPATH=. pytest -q` from backend and `npm run build` from frontend. Fix actual failures only, and list test commands and results with evidence. Do not claim Cominty connectivity was verified unless a real authenticated request succeeded. Never read, print or commit secrets.

## Task 2 — Harden agent/MCP integration

> Using authoritative Cominty SDK 1.1.0 and MCP Python SDK v2 documentation, verify the real API signatures implemented by `backend/app/api.py` and `backend/app/mcp_server.py`. Add an integration test gated by explicit opt-in env `CLOUDPILOT_LIVE_TEST=1`, using real Cominty credentials only when provided locally. Confirm the custom MCP remote registration and auth workflow in the account before deployment. Record all assumptions in `docs/COMINTY_SETUP.md`. Make no fake agent fallback.

## Task 3 — Improve frontend once E2E works

> Improve UX while preserving the actual agent workflow: loading states, clear live-run indicator, tool-call provenance, visible approval queue, error recovery. Do not fabricate tool events or use another AI provider. Keep Cominty key server-side. Test React production build, cross-origin deployment, keyboard accessibility and mobile layout.

## Task 4 — Security and regression pass

> Threat-model approval bypass, forged proposals, reused proposal IDs, agent prompt injection from logs, cross-tenant thread IDs, unauthenticated MCP endpoints, public access to token-spending API, SQLite concurrent writes, secrets in URLs/logs. Fix critical vulnerabilities, add negative and regression tests, and report remaining risks honestly.
