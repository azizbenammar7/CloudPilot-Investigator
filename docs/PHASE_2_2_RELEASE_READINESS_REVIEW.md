# Phase 2.2 release-readiness review (independent, offline)

> **This review authorizes nothing.** M1 and G1–G5 remain **not approved**. No server was restarted, no operational
> database, `.env`, token, process or tunnel was inspected, no Cominty call was made, and no runtime code was changed.
> A "Go" below means only that the project is suitable for an **owner review of a G1 request**.

**Date:** 2026-11-15. **Reviewer role:** independent staff engineer / AI-platform security reviewer / release engineer,
working from the merged source and a fresh clone, not from earlier reports.

## 1. Source reviewed

| Item | Value |
| --- | --- |
| PR #38 | Squash-merged 2026-11-15 after verification (§1.1). Head `5867acca342a0558b655511bc3c79160ec49193a`, base `06469b9` |
| **Reviewed commit (`main`)** | **`0a9858e3600129c72fa3b19670b999060609ecc5`**, parent `06469b9`; tree byte-identical to the PR head |
| Scope | The whole repository at that commit; the security review concentrates on `backend/app/` and `scripts/preflight_ledger.py` |

### 1.1 PR #38 pre-merge verification

| Check | Result |
| --- | --- |
| Head SHA | `5867acc…` as expected, one commit on `06469b9` |
| Changed files | Exactly 7: `scripts/preflight_ledger.py`, `backend/tests/test_ledger_preflight.py`, `docs/PHASE_2_2_GATE_REQUESTS.md`, `docs/PHASE_2_2_LEDGER_PREFLIGHT.md` (new); `CLAUDE.md`, `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md`, `docs/PHASE_2_2_PROVENANCE_EVAL_V2.md` (status lines) |
| Untouched | `backend/app/` (API, MCP, OAuth, store, tool access), `frontend/`, `requirements*.txt`, `package*.json`, CI workflow, `docs/evidence/`, every checked-in report |
| GitHub Actions | 6/6 check runs `success` (two workflow runs × python-tests, frontend-build, trace-explorer-browser) |
| Reviews | No reviews, no review threads, no comments; `mergeable_state: clean`. The PR was a draft and was marked ready first |
| Preflight source | Imports only stdlib (`argparse, hashlib, json, os, re, sqlite3`) plus `app.store` / `app.reviewer_session` (no import-time side effects: telemetry builds an in-memory exporter only when `configure()` is called). No socket, HTTP or subprocess use. SQLite opened only with `mode=ro` + `PRAGMA query_only=ON`. `activation_authorized` is a literal `False` |
| Approvals in the text | Every document keeps M1 and G1–G5 "not approved"; the templates grant nothing |

## 2. Clean-clone environment

- Fresh `git clone` of the repository into an isolated scratch directory **outside** the project checkout, detached at
  `0a9858e`. No reused virtualenv, `node_modules`, SQLite file, test artifact or evaluation output.
- No `.env` in the clone; the shell had **no** `CLOUDPILOT_*`, `COMINTY_*` or `VITE_*` variables. Every database was
  created by tests or by this review inside temporary directories.
- Python: two new uv virtualenvs, **3.12.3** and **3.13.18**, from `backend/requirements-dev.txt`. Both resolve the
  same 48-package set (recorded in the review workspace). Key versions: `mcp==2.3.0`, `mcp-types==2.3.0`,
  `cominty-sdk==1.1.0`, `fastapi==0.163.1`, `starlette==1.10.0`, `uvicorn==0.54.0`, `pydantic==2.14.3`,
  `opentelemetry-sdk==1.45.2`, `httpx==0.28.1`, `pytest==9.2.0`; SQLite library 3.45.1.
- Node 22.23.4 / npm 10.9.9, `npm ci` from `package-lock.json` (react 19.3.1, vite 6.4.5, typescript 5.9.3,
  vitest 4.1.12, @playwright/test 1.64.1, Chrome for Testing 153).
- Run as root (container default); see §4.1 for the one root-only skip.

## 3. Verification commands

Run from the clean clone (`backend/` for pytest). `$TMP` is a scratch directory; nothing was written into tracked
paths except where CI itself rewrites a file and then requires `git diff --exit-code` (not needed here: all report
outputs went to `$TMP` and were compared with `cmp`).

```bash
PYTHONPATH=. <venv3.12>/bin/pytest -q -p no:cacheprovider          # and the same with <venv3.13>
PYTHONPATH=. <venv>/bin/pytest -q -rs tests/                         # skip reasons
python scripts/evaluate_safety.py --minimum-pass-rate 100 --json $TMP/safety.json --markdown $TMP/safety.md
cmp $TMP/safety.json frontend/src/evaluation-report.json && cmp $TMP/safety.md docs/SAFETY_EVALUATION_RESULTS.md
python scripts/evaluate_agent.py --output-dir $TMP/agent
python scripts/evaluate_rag.py --check --output-dir $TMP/rag
python scripts/evaluate_citations.py --output $TMP/v1.json            # twice, and at e547ee6 and 06469b9 (cmp)
python scripts/evaluate_citations.py --version v2 --output $TMP/v2.json   # twice, and at 06469b9 (cmp)
cd frontend && npm test && npx tsc -b && npm run build && npm run build:reviewer && npm run build:demo && npm run build:explorer
python scripts/build_public_demo.py && git diff --exit-code -- frontend/demo/src/data frontend/demo/public/reports/…
python scripts/audit_public_demo.py
CI=1 npx playwright test --config {reviewer,demo,explorer}/playwright.config.ts --trace off
npm audit --omit=dev --audit-level=high ; npm audit
uv pip check ; pip-audit --path <venv site-packages>     # pip-audit 2.10.1, both venvs
detect-secrets scan (PR #38 files and every tracked file) + targeted regexes on the PR diff and tracked tree
python scripts/preflight_ledger.py [--json] --expect-commit 0a9858e3600129c72fa3b19670b999060609ecc5 [--inspect-database <synthetic>]
```

`scripts/preflight.py` (the live-demo preflight) was **read but never run**: it calls the local API/MCP over HTTP, can
probe the tunnel, runs `pgrep`/`ps` and reads `mcp_auth.db`.

## 4. Test and evaluation results

### 4.1 Backend

| Suite | Python 3.12.3 | Python 3.13.18 |
| --- | --- | --- |
| Full pytest | **2551 passed, 2 skipped** (exit 0) | **2551 passed, 2 skipped** (exit 0) |

Skips: (1) `test_neural_runtime.py`: `numpy` is the optional offline neural runtime (`requirements-embed.txt`), not
installed, as in CI; (2) `test_ledger_preflight.py:363`: the real mode-000 file test cannot work as root. Its root
simulation passed here; the real test ran as non-root in CI `python-tests` on the byte-identical PR tree (green). It
was not re-run as non-root locally (the review workspace is root-only and its permissions were not widened). Non-root
expectation: 2552 passed / 1 skipped.

Targeted groups (Python 3.12, each run on its own):

| Area | Test files | Result |
| --- | --- | --- |
| MCP OAuth and per-client authorization | `test_mcp_auth`, `test_mcp_tool_authorization`, `test_mcp`, `test_mcp_error_redaction`, `test_mcp_search_runbooks`, `test_search_runbooks_raw_arguments` | 335 passed |
| Human approval and rollback safety | `test_store`, `test_action_policy`, `test_gate_policy`, `test_gate_concurrency`, `test_api` | 89 passed |
| Dashboard and audit privacy | `test_dashboard_audit_privacy`, `test_audit_argument_privacy`, `test_audit_caller_integrity` | 391 passed |
| Ledger feature flag and schema | `test_citation_ledger_schema` | 83 passed |
| Atomic citation recording | `test_citation_ledger_recording` | 59 passed |
| Provenance verification | `test_citation_provenance` | 62 passed |
| Citation evaluation v1 (+ Phase 2.1 checker) | `test_citation_eval`, `test_citation_check` | 70 passed |
| Citation evaluation v2 | `test_citation_eval_v2` | 114 passed |
| Reviewer-mode security | `test_reviewer_mode` | 20 passed |
| Ledger preflight | `test_ledger_preflight` | 73 passed, 1 skipped (root) |
| Telemetry | `test_telemetry` | 14 passed |

### 4.2 Offline evaluations

| Evaluation | Result | Byte identity |
| --- | --- | --- |
| Safety | **26/26** (adversarial 6/6, authorization 9/9, workflow evidence 11/11) | JSON and Markdown identical to `frontend/src/evaluation-report.json` and `docs/SAFETY_EVALUATION_RESULTS.md` |
| Agent Lab | **13/13** incident fixtures (and 26/26 safety) | outputs to scratch only |
| RAG `--check` | **green** (default BM25 held-out R@5 0.7179, MRR 0.7179, abstention 1.0) | `--check` compares with the checked-in report |
| Citation v1 | **45/45** fixtures; 50/50 citation slots, status and reason accuracy 1.0 | deterministic across two runs; identical to runs at `e547ee6` (pre-M4) and `06469b9` |
| Citation v2 | **40/40** scenarios; identifier and provenance accuracy 1.0 (49 provenance slots) | deterministic across two runs; identical to the run at `06469b9` |

These metrics describe deterministic scorers on synthetic fixtures. They are not agent accuracy or grounding claims.

### 4.3 Frontend

| Check | Result |
| --- | --- |
| Unit (vitest) | **27/27** (5 files) |
| `tsc -b` | clean |
| Builds | `build`, `build:reviewer`, `build:demo`, `build:explorer`: all succeed |
| Playwright | reviewer **5/5**, demo **8/8** (incl. axe WCAG and mobile overflow), explorer **3/3** |
| Public-demo source integrity | `build_public_demo.py` regenerates byte-identical sources (`git diff --exit-code` clean); `audit_public_demo.py`: passed (9 static files, 35 events, 26 scenarios) |

### 4.4 Security and dependencies

| Check | Result |
| --- | --- |
| `uv pip check` | compatible (both venvs) |
| `pip-audit` 2.10.1 | no known vulnerabilities (both venvs) |
| `npm audit` (prod, high) and full | 0 vulnerabilities |
| Secret scan | No real secret. `detect-secrets` flags only test sentinels (`SENTINEL-SECRET-…`, `mock-…`), a pinned SHA-256 of `scripts/preflight.py`, and SHA-256 digests in manifests and evidence. No `.env`, `*.db` or `*.sqlite` file is tracked |
| MCP SDK 2.3.0 | The served app (`create_http_app`) builds on both Pythons with a synthetic loopback `AuthConfig`: 11 tools, schema lookup routed through the policy override, `decide_proposal` absent, and `build_server` refuses any other `mcp` version (simulated `2.4.0`). `streamable_http_app` defaults to `stateless_http=False` (the session-validating transport) |
| Tree integrity | After all runs: clean clone still at `0a9858e`, zero tracked changes; `docs/evidence`, `docs`, reports and `backend/evaluation` unchanged; no SQLite file left in the tree. The project checkout was not used for testing |

**No test or evaluation failed.**

## 5. Offline preflight verification (`scripts/preflight_ledger.py`)

An independent driver (kept in the review workspace, not committed) ran the preflight in-process under Python
**audit hooks** recording `sqlite3.connect` targets, `socket.*`, `subprocess.Popen`, `os.system`/`exec`/`spawn`/`kill`,
`urllib`/`http.client`, and every `open()` in a write mode. Each run used a minimal synthetic environment containing
sentinel "secrets" (`COMINTY_API_KEY`, admin token, OAuth client secret, a session id) and injected fake approvals
(`CLOUDPILOT_M1_APPROVED=1`, `G1=approved`, …). Databases were built by the real `store.initialize()` in a scratch
directory, then copied and tampered with. Every directory holding an inspected file was hashed (bytes, mode, mtime)
before and after.

**Result: 1,882 independent checks, 0 failures, on both Python 3.12 and 3.13** (`--expect-commit` = the full
reviewed SHA).

| Requirement | Evidence |
| --- | --- |
| No database opened by default | Default and `--json` runs: zero `sqlite3.connect` events; "No database was opened."; with a configured, existing DB path the file is only `stat`ed |
| Read-only inspection | Every connection is a `file:…?mode=ro` URI; exactly one connection per inspected file; no write-mode `open()`; directory bytes/mode/mtime identical after every run; a missing file is never created |
| Guard agreement with `store.ledger_enabled()` | 160 combinations of flag (`unset`, `""`, `0`, `1`, `2`, `" 1"`, `true`, `"1 "`) × DB path (unset, empty, blank, absolute, relative) × reviewer mode (unset, `0`, `1`, `yes`): `store_guard_agreement` is `PASS` and its `store_verdict` equals the verdict of the real `store.ledger_enabled()` evaluated in a separate clean process |
| Schema and foreign keys identified | Store-built ledger DB: `ledger_schema match`, `ledger_foreign_keys match`; flag off → `WARN present_flag_not_enabled` / `rows_present_flag_not_enabled`; flag on → `PASS present` / `counted`; plain DB → `WARN absent` |
| Invalid schemas fail | Missing FK → `BLOCKED mismatch`; CHECKs removed (same columns) → `BLOCKED definition_mismatch`; extra column → `BLOCKED columns_mismatch`; one table only → `BLOCKED partial`; no `audit` → `BLOCKED missing`; `reviewer_sessions` present → `BLOCKED reviewer_database` |
| Corrupt databases fail | Valid header with wrecked pages → `database_integrity UNVERIFIABLE corrupt`, the rest `UNVERIFIABLE database_error`, exit 1, file unchanged; non-SQLite → `UNVERIFIABLE not_sqlite_or_corrupt` (never connected); empty → `BLOCKED empty_file`; missing → `BLOCKED missing` (not created) |
| Operational names refused | `cloudpilot.db` and `mcp_auth.db` → `BLOCKED operational_name_refused`, never connected |
| No network, process or Cominty access | Zero socket, HTTP, subprocess, exec, spawn or kill events in every run |
| Nothing private printed | No sentinel secret, no absolute path of the workspace, no session id in any stdout/stderr (paths appear only as 12-hex `path_ref` digests); `--env-file` with secrets reads only the three ledger keys |
| Never reports authorization | Every JSON report: `activation_authorized: false`, `operational_approval` `BLOCKED` / `owner_approval_required`, deployment `false`, M1 and G1–G5 `not_approved`, despite the injected approval variables |
| Exit codes | 0 for PASS/WARN, 1 for BLOCKED/UNVERIFIABLE in every case; a wrong `--expect-commit` → `BLOCKED commit_mismatch`, exit 1 |

Default-mode output at the reviewed commit (no environment):

```text
PASS         git_commit               matches_expected (branch=detached, commit=0a9858e3600129c72fa3b19670b999060609ecc5)
PASS         ledger_flag              disabled
WARN         database_path            not_configured_implicit_default
WARN         database_file            no_configured_path
PASS         reviewer_mode            off
PASS         store_guard_agreement    agrees (preflight_verdict=disabled, store_verdict=disabled)
PASS         inspection_scope         configuration_only (database_opened=False)
Offline readiness: WARN (configuration only)
Operational approval: BLOCKED - owner approval required. M1 and G1-G5 are not approved in the repository record.
Activation authorized: NO. Deployment authorized: NO.
```

Limitations confirmed (already documented in `docs/PHASE_2_2_LEDGER_PREFLIGHT.md`): the operational-name refusal is
by file name only; no dirty-tree check; a live file describes one moment. `--expect-commit` accepts a 7–40 hex prefix;
gate records should use the full SHA.

## 6. Security and architecture findings

Verdicts: **Verified** = observed in source and confirmed by a test or a probe in this review; **Theoretical** =
reasoned from source, not exploited or observed.

### 6.1 Summary

| Severity | Count |
| --- | --- |
| BLOCKER | **0** |
| HIGH | **0** |
| MEDIUM | 3 (process / operational; no code defect) |
| LOW | 5 |
| INFORMATIONAL | 6 |

**No material runtime-code defect was found.** The MEDIUM items concern release governance and unknown operational
state, and they are G1 prerequisites, not code changes.

### 6.2 Findings

| ID | Severity | Status | Finding | Evidence | Recommendation |
| --- | --- | --- | --- | --- | --- |
| R-1 | MEDIUM | Verified (process) | **Roadmap item 8 cannot be satisfied as written.** G1.1 requires "all offline checks green … (roadmap item 8)", and the roadmap orders live work as "(8) green, then G1". Item 8 depends on items 1–7 and 9 and lists abstention fixtures, tool-selection fixtures and a loopback-OAuth fixture replay. Items 3 (sufficiency/abstention scorer), 4 (tool-selection evaluator), 5 (fresh 7C fixtures), 6 (trace/audit correlation), 7 (persistent paid-run cap: only a fixed `max_steps=8` exists) and 9 (`scripts/preflight.py` unchanged since the initial commit) have **no implementation**. | `docs/PHASE_7C_ROADMAP.md` §2, §3 items 3–9, §5; code search at `0a9858e` | Owner decision: either (a) explicitly accept this review as the item-8 evidence for a **ledger-off hardening restart** only, recording that items 3–7 and 9 gate G3/G4 rather than G1; or (b) complete them first. This review recommends (a) (§11) |
| R-2 | MEDIUM | Verified (supply chain) | **No backend lock file.** Only `cominty-sdk==1.1.0` and `mcp==2.3.0` are exact; FastAPI, Starlette, Uvicorn, Pydantic and OpenTelemetry are ranges, so a G1 `uv pip install -r requirements.txt` resolves whatever is newest at that moment, not the set verified here. The G1 rollback step "reinstall its requirements" is not a faithful restore either: the previous `mcp>=2,<3` would resolve to the newest 2.x. | `backend/requirements.txt`; `git log -p` of it | For G1: install with a constraints file equal to the verified 48-package set (§2), build a **new** venv beside the old one, and keep the old venv (or its `pip freeze`) for rollback. Record both freezes in the G1 request |
| R-3 | MEDIUM | Unverified (operational) | **Current operational state is not known.** The last observation (read-only `ps`, 2026-11-05) showed an MCP server started 2026-10-28 and no tunnel. Unknown today: the running commit, the venv's `mcp` version, whether `CLOUDPILOT_DB_PATH` is set and absolute, the Cominty connection's client id, the age of its grant, the latest `agent_runs` status, and whether the operational DB has a `reviewer_sessions` table. | `docs/PHASE_7C_ROADMAP.md` §1; no inspection made (out of scope) | The G1 request must fill each value from an authoritative, owner-approved read (§9). None may be "assumed" |
| R-4 | LOW | Verified (probe) | **Audit `session=` prefix is unverified client input on the 2026-07-28 single-request path.** `_caller()` takes `mcp-session-id[:8]` from request headers, and its docstring says the transport rejects unknown sessions, which holds only on the handshake path. A probe sent a forged `Mcp-Session-Id` on the modern path: the audit suffix recorded `session=FORGED99`, while the ledger correctly recorded `session_ref='-'`, `authenticated_no_session`. | `backend/app/mcp_server.py` `_caller`, `_verified_session_id`; scratch probe reusing repo fixtures | No impact on authorization or ledger provenance. Any future audit/trace correlation (roadmap item 6) must not treat the audit `session=` field as identity; correct the docstring in a normal PR |
| R-5 | LOW | Verified (design) | **Unkeyed session digest.** `session_ref = "h:" + SHA-256(domain ‖ full session id)[:16]`. Session ids are `uuid4().hex` (122 random bits), so the digest is not reversible, but anyone holding a raw id can recompute it, and the SDK logs every full session id at INFO ("Created new transport with session ID"). | `store.caller_digest`, `build_retrieval_record`; `mcp/server/streamable_http_manager.py` (2.3.0) | **Not a G1 blocker**: the ledger is off and G1 writes no `session_ref`. **Decide before M1**, because ledger rows are never rewritten: switching to HMAC after activation would leave rows with mixed, indistinguishable semantics |
| R-6 | LOW | Theoretical (pre-existing) | **Consent-page guessing is limited per request id, not globally.** `/authorize` (configured client id plus allow-listed redirect) mints unlimited consent ids, each allowing 5 admin-token attempts; `_consents` is an unbounded in-memory dict; the admin-token length is not enforced (`.env.example` advises `secrets.token_urlsafe(32)`, about 256 bits, which makes guessing infeasible if followed). Reachable only while a tunnel exposes the server (G2). | `backend/app/mcp_auth.py` `authorize`, `consent`, `load_config` | Owner confirms admin-token entropy in the G1/G2 requests; consider a global failure budget and a cap on pending consents before G2 |
| R-7 | LOW | Verified (config) | **The store guard accepts a relative `CLOUDPILOT_DB_PATH`**, and `.env.example` uses `./cloudpilot.db`. API and MCP resolve it against their own working directories. The preflight warns (`explicit_relative`) and the M1 template requires an absolute path. | `store.ledger_enabled`; `.env.example` | G1: confirm both processes resolve the same absolute file. M1: absolute path required (already in the template) |
| R-8 | LOW | Verified (docs) | **G1 template gaps.** (a) A restart drops every in-memory MCP session and pending consent/code; Cominty must re-initialize after a `404 Session not found`, which has never been observed. (b) Startup refuses a database that has `reviewer_sessions`; only M1.4 checks this. (c) G1.6 runs the legacy `scripts/preflight.py`, whose demo checks (for example "Sandbox is open with no proposals") can fail for reasons unrelated to G1, and whose "current code" check compares file mtimes, not a commit. | `streamable_http_manager.py` (in-memory `_server_instances`); `store.initialize`; `scripts/preflight.py` | Add these to the filled-in G1 request: expected legacy-preflight outcomes, a reviewer-marker check, and "Cominty reconnect may be needed" as an expected, owner-handled outcome |
| I-1 | INFO | Verified | The ledger's session validation relies on the stateful transport. It is the default and is pinned implicitly by `test_a_forged_session_header_on_the_session_path_is_refused_by_the_transport` (served factory, expects 404), but no test asserts `stateless_http=False` directly. | `test_citation_ledger_recording.py` | Optional explicit assertion in a later PR |
| I-2 | INFO | Verified | Without a token, `/api/dashboard` still returns proposals (including agent-written `reason`), logs, and the latest run's `thread_id`. Task 1.1 restricted only the audit feed. The API is loopback by deployment, not by code. | `backend/app/api.py` `dashboard` | Keep loopback; revisit before any API exposure |
| I-3 | INFO | Verified | Pre-#27 raw-argument audit rows remain in the operational DB by construction. After G1 they are served only via the admin-gated `/api/audit`; the public summary maps unknown actors/actions to `"other"`. New rows store the configured OAuth client id verbatim when it matches `[A-Za-z0-9._-]{1,64}`. | `store.public_audit_summary`, `caller_suffix` | Owner decision (roadmap item 10) before G2 |
| I-4 | INFO | Unverified | Refresh tokens live 30 days (`REFRESH_TTL`). A Cominty grant from the 2026-10-23/25 sessions that was never refreshed would expire around 2026-11-22/24, after which any Cominty use needs a new consent, whatever G1 does. | `mcp_auth.py`; grant dates not inspected | Note in G1/G3 planning; the grant age is an owner-approved read |
| I-5 | INFO | Verified | One test is skipped as root; covered by CI's non-root run on the identical tree, not re-run locally. | §4.1 | — |
| I-6 | INFO | Verified | `--expect-commit` accepts a prefix (≥ 7 hex). | `scripts/preflight_ledger.py` | Use the full 40-hex SHA in gate records |

### 6.3 Requested risk areas: results

| # | Area | Result |
| --- | --- | --- |
| 1 | Per-client OAuth authorization and revocation | **Sound.** `ToolPolicy` maps only the validated token's `client_id` (operator: 11 tools; knowledge: 8 read tools; anyone else, DCR included: none). Revocation by configuration: `_configured()` is checked on every access- and refresh-token load; refresh rotation deletes the whole grant; `/revoke` deletes by grant. Tests: removed client, DCR turned off, refresh keeps profile |
| 2 | Discovery, execution, schema lookup | **Sound.** `list_tools` filtered; `call_tool` refuses a non-permitted tool as `Unknown tool` before argument parsing or dispatch and audits `forbidden_tool`; `_tool_input_schema` returns `None` exactly like a missing tool; `build_server` checks the low-level server really routes schema lookups through the override. Tested on the 2025 handshake and the 2026-07-28 protocols |
| 3 | Human approval for rollback | **Sound.** `decide_proposal` is not an MCP tool (`test_mcp.py`). `execute_approved_rollback`, in one `BEGIN IMMEDIATE` transaction, requires `status='approved'`, exactly one `proposal_approved` audit row by `human-reviewer`, created ≤ approved ≤ now, an open incident, a still-eligible stable target, and a `supported` assessment, then consumes the approval atomically. Approval is refused while an agent run is `running`/`interrupted` |
| 4 | Default-disabled ledger | **Sound.** Unset/`""`/`"0"` → disabled; only exact `"1"` enables, and only with an explicit DB path outside reviewer mode; anything else fails closed (startup aborts; `search_runbooks` returns a fixed error). Disabled: no ledger DDL, and `record_runbook_search` refuses a ledger record or authority |
| 5 | SQLite migration safety | **Sound for G1.** `initialize()` only adds tables/columns (`CREATE TABLE IF NOT EXISTS`, guarded `ALTER TABLE ADD COLUMN`). Since `ba81a15` (Phase 5A, 2026-10-28) the only change affecting a non-reviewer DB is the flag-gated ledger DDL, so a ledger-off restart from ≥ `ba81a15` changes no schema. `mcp_auth.db`'s schema is unchanged since the initial commit. The running commit is unverified (R-3) |
| 6 | Transactional audit + citation recording | **Sound.** All validation happens before the write transaction; the audit row, `runbook_retrievals` row and citation rows are inserted in one `conn(write=True)` with `foreign_keys=ON` |
| 7 | Audit or ledger insert failure | **Fails closed.** Any exception in `search_runbooks` recording → fixed `ToolError`, no packet returned, all rows rolled back (parametrized failure-stage tests). Other tools audit before acting; an audit failure stops the tool. A failed rejection audit still refuses the call |
| 8 | Trusted session attribution | **Sound for the ledger.** `_verified_session_id` returns a session only on handshake-era protocols, where mcp 2.3.0's stateful manager returns 404 for unknown sessions and for a session presented by a different principal (owner = client id/issuer/subject, so a token refresh keeps the session). See R-4 for the audit suffix |
| 9 | Forged session headers | **Handled.** Handshake path: 404 before any tool runs, nothing written. Modern path: ignored for the ledger (`authenticated_no_session`). Spoofed identity headers do not change attribution. The audit suffix still records the raw prefix (R-4) |
| 10 | Citation provenance completeness | **Sound.** The read-only reader reports `ledger_gap` if any `search_runbooks` audit row in range lacks a ledger row, `ledger_inconsistent` on count mismatch, `ambiguous_attribution` when the scope client also searched without a validated session or the session appears under another client, and never guesses |
| 11 | Historical/legacy audit-row ambiguity | **Contained, not resolved.** Readers use the last three tokens with a full-match pattern, never a search; legacy rows cannot forge a `search_runbooks` prefix (they belong to the 10 legacy tools). Pre-#27 rows remain (I-3) |
| 12 | Privacy of dashboard, audit and telemetry | **Sound within scope.** Public audit = `{id, at, actor, action}` with allowlists; details admin-gated; `require_admin` fails closed (503 unset, 403 wrong). Telemetry is in-memory only, with references HMAC'd under a per-process random key. See I-2 |
| 13 | Unkeyed session digest | **Not a G1 blocker; an M1 decision** (R-5) |
| 14 | MCP SDK 2.3.0 compatibility | **Verified** (§4.4). The served server refuses any other SDK version, by design. That makes the G1 dependency update mandatory (R-2) |
| 15 | Regressions from restarting older servers | **Expected, documented changes.** 11 tools instead of 10; encoded audit format for new rows; A1 gives non-configured clients no tools; the dashboard audit feed is reduced. Operational risks: a DCR-based Cominty connection would lose all tools; MCP sessions drop (R-8a); the venv must change (R-2); legacy-preflight noise (R-8c). Rollback needs no data restore if no schema change occurs, but needs the old venv (R-2) |

## 7. Compatibility

- **Python** 3.12 and 3.13: identical results. **MCP SDK**: exactly 2.3.0 by construction (`RAW_ARGUMENT_SDK_VERSIONS`,
  `TOOL_POLICY_SDK_VERSIONS`); the operational venv's version is unknown and must be upgraded for G1.
- **OAuth storage**: no schema change; token hashes survive a restart. Existing tokens keep working **only if** they
  belong to the configured `CLOUDPILOT_MCP_OAUTH_CLIENT_ID`.
- **Protocols**: authorization and ledger behaviour verified on both the 2025 handshake path and the 2026-07-28
  single-request path.
- **Legacy preflight**: still compatible with the new API (it reads `incident`, `proposals` and `logs` from the
  token-less dashboard, not audit rows).
- **Frontend and public demo**: unchanged by Phase 2.2; the public demo sources rebuild byte-identically.

## 8. Default-disabled ledger: verification summary

- Source: `ledger_enabled()` is env-only, exact-match `"1"`, explicit path, no reviewer mode; malformed values fail
  closed at startup and per call.
- Tests: 83 schema/flag tests, 59 recording tests (including "disabled: nothing changes"), 62 provenance tests.
- Preflight: default configuration reports `ledger_flag disabled` and `store_verdict=disabled`; 160 configuration
  combinations agree with the real store guard.
- Restart: with the flag unset or `0`, `initialize()` creates no ledger table, `search_runbooks` builds no ledger
  record, and reset deletes ledger tables only if they already exist.

## 9. G1 readiness checklist

Legend: ✅ verified offline · ❔ unverified · ⛔ blocked · 👤 needs owner confirmation.

| Prerequisite | State | Notes |
| --- | --- | --- |
| Target commit identified, offline checks green on it | ✅ | `0a9858e…` (this review) |
| Roadmap item 8 as written (items 1–7, 9) | ⛔ / 👤 | R-1: items 3–7 and 9 not implemented; owner must scope G1 as a ledger-off hardening restart or wait |
| Reviewer sign-off from a clean clone | ✅ | This document; it needs owner acceptance |
| Dependency pins / lock | ✅ / 👤 | Verified set recorded; no lock file; install with constraints, keep the old venv (R-2) |
| Currently running commit (historical vs current) | ❔ | Historical: MCP started 2026-10-28 (`ps`, 2026-11-05). Current: unknown. Believed ≥ `ba81a15`; the request must record process start time and HEAD |
| Operational venv `mcp` version | ❔ | Installed under `mcp>=2,<3`; must become exactly 2.3.0 |
| Cominty uses the configured OAuth client id | ❔ / 👤 | Setup docs prescribe the pre-registered client; not verified. A DCR client gets **no tools** after A1 |
| Legacy OAuth-token compatibility | ✅ (code) / ❔ (data) | Tokens of the configured client stay valid across the restart; grant age and expiry unknown (I-4) |
| MCP token refresh by Cominty | ❔ | Never observed. Implemented and tested locally |
| MCP session re-initialization after restart | ❔ | Never observed (R-8a) |
| Backup and restore plan | ✅ (template) / 👤 | `.backup` copies of `cloudpilot.db` and `mcp_auth.db` with SHA-256 sums (M1.3), recommended before G1 too; inspect only renamed copies |
| Audit privacy boundary | ✅ | Public summary only; full rows behind the admin token. Pre-#27 rows stay (item 10, 👤) |
| Rollback feasibility | ✅ / 👤 | No data restore expected; requires the recorded previous commit **and** its venv |
| Impact of A1 on existing clients | ✅ (code) / ❔ (which client) | Configured client: 11 tools; any other: none; no knowledge client configured |
| Ledger flag disabled at startup | ✅ (code) / 👤 | Requester shows `ledger_flag disabled` from `preflight_ledger.py --env-file` |
| Schema migration on restart | ✅ / ❔ | None from ≥ `ba81a15` with the flag off; confirm via `git diff «running» «target» -- backend/app/store.py` |
| Reviewer marker absent from the operational DB | ❔ | Startup refuses a DB with `reviewer_sessions` (R-8b) |
| Same absolute DB file for API and MCP | ❔ | R-7 |
| No agent run in progress | ❔ | `running`/`interrupted` blocks approvals and resets after restart |
| Admin-token entropy | 👤 | R-6 |
| Operational state known | ❔ | **No.** Every ❔ row needs an owner-approved, read-only observation recorded in the G1 request |

## 10. Separate M1 requirements (not part of G1)

M1 stays a separate decision, after a stable G1 on the **same** commit. In addition to `docs/PHASE_2_2_GATE_REQUESTS.md`
§M1:

1. **Decide the session-digest policy (unkeyed / HMAC / drop) before activation** (R-5); rows are never rewritten.
2. Absolute `CLOUDPILOT_DB_PATH`, identical for both processes (R-7); not a reviewer database.
3. SQLite `.backup` of both databases with SHA-256 sums; inspect a renamed copy with `--inspect-database`.
4. Rehearsal: `initialize()` with the flag on a **copy**; expect schema and FK `match`, zero ledger rows, and
   pre-existing tables dumped identically before and after.
5. Preflight on a copy of the target `.env` with the flag set: `explicit_absolute`, `reviewer_mode off`,
   `store_verdict=enabled`, no `BLOCKED`.
6. Post-activation: a fresh `.backup` copy shows `ledger_tables present` and `ledger_schema match`. Any operator
   `search_runbooks` call is a separately approved step.
7. Pre-#27 rows and the audit-retention decision (item 10) recorded.

## 11. Recommendation

**Requesting G1: CONDITIONAL GO.** The code at `0a9858e` is suitable for an owner review of a G1 request:
- zero BLOCKER or HIGH findings;
- every offline suite green on Python 3.12 and 3.13;
- the preflight independently shown to be read-only, offline and never self-authorizing;
- approval enforcement, per-client authorization and fail-closed recording verified in source and tests.

The conditions belong to the request, not the code:

1. **R-1:** the owner records that G1 is a ledger-off hardening restart, and that roadmap items 3–7 and 9 gate G3/G4
   rather than G1. Without that decision the documented order says No-Go.
2. **R-2:** pinned install from the verified set; old venv kept for rollback.
3. **R-3 / §9:** every ❔ row filled from an authoritative, owner-approved read-only observation, including the
   running commit, the Cominty client identity, backups and the agent-run state.

**Deployment, M1 and G1–G5 remain unauthorized.** This review recommends only that the owner review a G1 request.
M1 should not be requested until G1 is stable and the session-digest decision (R-5) is recorded.
