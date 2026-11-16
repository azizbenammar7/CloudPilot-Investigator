# CloudPilot AI — project guide for Claude

Cominty AI Engineer Internship challenge (deadline 2026-11-07; the owner reports submission on 2026-10-28; submitted
evidence and the public demo stay frozen). Agent-native incident recovery:
investigate → diagnose → human approval → remediation → verification, with all agent reasoning done by a
**Cominty Managed Agent** calling our MCP tools against a simulated checkout service.

## Architecture

```text
frontend/ React 19 + Vite + TS (single App.tsx)  ──/api proxy──▶  backend/app/api.py  FastAPI :8000
                                                                    │  ├─ store.py  SQLite sandbox + audit + agent_runs
                                                                    │  └─ cominty-sdk 1.1.0 ──▶ Cominty API (ds.cominty.com)
                                                                    │                              │ agent calls MCP tools
backend/app/mcp_server.py  MCPServer (mcp 2.3) streamable HTTP 127.0.0.1:8001/mcp ◀── HTTPS tunnel ──┘ (live runs 2026-10-23/25/28)
                            ├─ mcp_auth.py  OAuth 2.1 AS+RS (PKCE, admin-token consent, mcp_auth.db)
                            └─ same store.py / same SQLite file
```

- `store.py` is the only place that mutates state. Mutations use `conn(write=True)` (`BEGIN IMMEDIATE`) so
  check-then-update is atomic. Every mutation writes an `audit` row with an honest `actor`.
- Actors: `system`, `mcp-agent` (anything arriving through the MCP server), `human-reviewer` (approval route),
  `local-test` (`/api/test/proposal`), `backend` (agent-run bookkeeping). Never label non-agent writes as agent writes.
- `decide_proposal` (approve/reject) must **never** be exposed as an MCP tool. `tests/test_mcp.py` enforces this.
- Every MCP tool must be classified `read` or `write` in `app/tool_access.py`; `build_server` refuses an unclassified
  tool. The served server filters tools per OAuth client (operator: all; knowledge: read; anyone else: none).
  `docs/PHASE_7C_A1_TOOL_AUTHORIZATION.md`.
- `api.py` persists each Cominty run to `agent_runs` (thread id, trace, status). Continuations are only allowed
  for thread ids in that table. One agent run at a time (`_agent_lock`) to protect credits.

## Commands

```bash
# backend (Python 3.12 or 3.13 venv at backend/.venv). Install only from the hash-pinned locks (docs/PYTHON_DEPENDENCY_LOCK.md)
cd backend
python3.13 -m venv .venv && .venv/bin/python -m pip install --require-hashes --only-binary :all: -r requirements-bootstrap.lock.txt
.venv/bin/python -m pip install --require-hashes --only-binary :all: -r requirements-dev.lock.txt
.venv/bin/python ../scripts/verify_python_env.py check-locks && .venv/bin/python ../scripts/verify_python_env.py installed --lock requirements-dev.lock.txt
CLOUDPILOT_REQUIRE_LOCKED_ENV=1 PYTHONPATH=. .venv/bin/pytest -q   # 2577 passed, 1 skipped (as root: 2576 / 2); without the variable, +1 skip
.venv/bin/uvicorn app.api:app --reload --host 127.0.0.1 --port 8000 --env-file ../.env
.venv/bin/python -m app.mcp_server --env-file ../.env              # MCP on 127.0.0.1:8001/mcp, OAuth required

# frontend
cd frontend
npm install
npx tsc -b            # typecheck
npm run build         # tsc + vite build
npm test              # vitest unit tests
npm run dev           # 127.0.0.1:5173, proxies /api to :8000

# offline evaluations (repo root; no Cominty calls). CI also requires the checked-in reports to stay byte-identical.
backend/.venv/bin/python scripts/evaluate_safety.py --minimum-pass-rate 100   # 26/26
backend/.venv/bin/python scripts/evaluate_agent.py --output-dir <tmp>         # 13/13 deterministic fixtures
backend/.venv/bin/python scripts/evaluate_rag.py --check --output-dir <tmp>   # retrieval benchmark gate
backend/.venv/bin/python scripts/evaluate_citations.py                       # 45/45 citation fixtures; writes only with --output
backend/.venv/bin/python scripts/evaluate_citations.py --version v2          # 40/40 synthetic provenance scenarios (scorer only)
backend/.venv/bin/python scripts/preflight_ledger.py [--json]               # ledger preflight: config only, opens no database
backend/.venv/bin/python scripts/preflight_ledger.py --inspect-database <isolated copy>  # read-only schema check
backend/.venv/bin/python scripts/verify_python_env.py smoke-mcp            # served MCP app on synthetic settings, offline
scripts/lock_python_deps.sh [--check]     # regenerate / re-resolve the locks (uv 0.11.32, index access); never hand-edit *.lock.txt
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

## Current status (2026-11-15, `main` at `12a710a`)

Merged 2026-11-14/15: PRs #34–#38 (Phase 2.2 milestones 1–5, offline; item 9) and PR #39 (independent clean-clone
release-readiness review of `0a9858e`: 0 BLOCKER, 0 HIGH; `docs/PHASE_2_2_RELEASE_READINESS_REVIEW.md`). Earlier records
follow.

**Gate policy (owner decision 2026-11-15, Option B; design and documentation only):**
- Security hardening is separated from agent-evaluation readiness.
- The first restart is **G1-H**: security-hardening restart, loopback only, ledger off. It has prerequisites P1–P10,
  each PASS / BLOCKED / UNVERIFIED with evidence (`docs/PHASE_7C_G1H_SECURITY_GATE.md`).
- At `12a710a`: 0 PASS, 4 BLOCKED, 6 UNVERIFIED, so G1-H cannot be requested yet. The owner confirmed the transitive
  item-8 change on 2026-11-16 (gate design only). PR #40 merged as `831f5f7`.
- R-2 (2026-11-16, draft PR from `feat/g1h-python-dependency-lock`, **not merged**): hash-pinned locks in `backend/`
  (runtime 43 / development 48 packages on Linux/macOS CPython 3.12 and 3.13, equal to the tested set), plus the
  verifier `scripts/verify_python_env.py`, CI installs from the locks, and the G1-H venv procedure
  `docs/PHASE_7C_G1H_PYTHON_ENVIRONMENT.md`. P3 and P4 are now UNVERIFIED (0 PASS, 2 BLOCKED, 8 UNVERIFIED).
  Dependency rules: never `pip install -r requirements*.txt` unconstrained; change an input, run
  `scripts/lock_python_deps.sh`, and review the lock diff. `mcp`/`mcp-types` 2.3.0 and `cominty-sdk` 1.1.0 stay exact.
- Roadmap item 8 is a G3 and G4 prerequisite.
- **No gate is approved** (G1-H, G1–G5, M1). G1-H authorizes no tunnel, ledger, Cominty call, OAuth change or paid
  run, and the requirements of M1 and G2–G5 are unchanged.


Merged 2026-11-14: PR #31 (`449eddc`: ADR-7C-1, Phase 7C roadmap and evaluation plan, Phase 2.2 readiness) and
PR #32 (`a945edd`: Task 1.1, Phase 7C A1, Phase 2.1). Verified on the merged tree: backend 2160 passed / 1 skipped on
Python 3.12 and 3.13; safety 26/26; Agent Lab 13/13; RAG `--check` green; citation 45/45; GitHub Actions green.
Merging is not deployment: none of it runs on the operational servers until G1.

Earlier baseline, verified on 8380eef (2026-11-12): backend 2018 passed / 1 skipped; safety 26/26; Agent Lab 13/13; RAG
`--check` green; checked-in reports unchanged. `mcp_server.TOOLS` registers **11 tools**: the 4 incident readers,
`get_rollback_proposals`, `propose_rollback`, `execute_approved_rollback`, `verify_service_health`,
`assess_remediation`, `record_no_action` (Phase 5A) and `search_runbooks` (Phase 7B, read-only BM25 runbook search).

Externally verified with real Cominty runs (sanitized evidence in `docs/evidence/`, never rewrite it):
- 2026-10-23 TEST UI: OAuth discovery/consent/token and the 4 read tools through the tunnel.
- 2026-10-25 INC-1042: `chat.start` → proposal → one human approval → same-thread `chat.send` → one simulated rollback
  → health check (`docs/LIVE_EXECUTION.md`). The agent's original chronology errors are preserved, not corrected.
- 2026-10-28 INC-2043: `assess_remediation` → `insufficient_evidence`, `record_no_action`; no proposal.

Not verified / blocked on the owner (gates G1–G5 in `docs/PHASE_7C_ROADMAP.md`; none approved. Owner decisions
D2, D2a, D2b in `docs/ADR_7C_1_MCP_TOOL_AUTHORIZATION.md` cover the offline policy only):
1. The operational MCP server was observed (2026-11-05) as started 2026-10-28, predating PRs #21/#26/#28/#29/#30: it
   did not serve `search_runbooks` or the audit hardening. Its current state is unverified. Restarting it is G1-H
   (`docs/PHASE_7C_G1H_SECURITY_GATE.md`), not approved.
2. No Cominty agent has called `search_runbooks`. Any "RAG-powered agent" claim needs G1→G3 and a capped G4 run.
3. Least privilege (#25): ADR option A is implemented as Phase 7C A1 (merged, #32) (`app/tool_access.py`,
   `tests/test_mcp_tool_authorization.py`): per-client tool lists on tools/list, tools/call and schema lookup, default
   deny, revocation by configuration. Offline only: the operational server does not run it (G1), and a knowledge client
   exists only programmatically; configuring one and the consent text are A2 (G5).
4. Task 1.1 (merged in #32, not deployed): `/api/dashboard` without a token returns only `store.public_audit_summary()`
   ({id, at, actor, action}, allowlisted); details need the admin token via `/api/audit`
   (`tests/test_dashboard_audit_privacy.py`). The running API is unchanged until the owner restarts it. The live audit DB
   still holds pre-#27 raw-argument rows; they are no longer served without a token and are not rewritten (roadmap item 10).
5. Cominty refreshing its 1 h MCP access token has never been observed.
6. Agent-run ↔ MCP-call correlation is a best-effort time window; SDK `ToolCall` events are hints, not proof.
7. Branch `claude/phase-7c-citation-ledger`, cited by PR #31 as holding the ledger/checker, does **not** exist on
   `origin` (checked 2026-11-12 and 2026-11-14). Treat that work as unavailable; Phase 2.2 is planned from scratch in
   `docs/PHASE_2_2_CITATION_LEDGER_READINESS.md`.
8. Phase 2.1 (merged in #32): `app/citation_check.py` checks only that runbook citations in report text resolve against the
   index; `scripts/evaluate_citations.py` scores it on synthetic fixtures. Offline library only: not an MCP tool, not an
   API route, no provenance (that is Phase 2.2, item 9). `docs/PHASE_2_1_CITATION_VALIDATION.md`.
9. Phase 2.2 (offline, ledger off by default): D5 and L1–L9 accepted 2026-11-14 for isolated offline development only
   (`docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md`). Milestones 1 (flag, guarded schema, reset; #34) and 2 (atomic
   recording; #35), 3 (read-only provenance, `app/citation_provenance.py`, validated stateful sessions only; #36) and
   4 (offline provenance evaluation v2: `app/citation_eval_v2.py`, runner `evaluation/citation_provenance_v2.py`,
   `docs/PHASE_2_2_PROVENANCE_EVAL_V2.md`; #37) and 5 (offline ledger preflight `scripts/preflight_ledger.py`, M1/G1-H
   request templates `docs/PHASE_2_2_GATE_REQUESTS.md`; #38) are merged. All of it is implemented on `main` and
   verified offline only; none of it is deployed operationally. Milestone 4 metrics score the deterministic classifier
   on synthetic fixtures only, never an agent. The preflight never reports activation as authorized. Enabling
   `CLOUDPILOT_CITATION_LEDGER` on the operational database needs owner approval M1 (not granted; also needs a stable
   G1-H and the session-digest decision); restarting the operational servers is G1-H (not granted), and G1-H does not
   imply M1.

Retrieval limits: BM25 with gate 0.35; held-out paraphrase R@5 is 0.1 (`docs/RAG_EVALUATION_RESULTS.md`). BGE and
synonym results in `docs/PHASE_7A2_DEVELOPMENT_RESULTS.md` are development-only, not a held-out claim.
