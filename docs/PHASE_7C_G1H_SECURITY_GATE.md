# G1-H: security-hardening restart gate (decision record and prerequisites)

> **This document authorizes nothing.** It records a gate-design decision. **G1-H, G1–G5 and M1 remain not
> approved.** It permits no restart, no operational inspection, no database read or write, no OAuth or token change,
> no tunnel change, no Cominty call and no deployment.

## 1. Decision record

| Field | Value |
| --- | --- |
| Decision | **Option B accepted:** security hardening is separated from full agent-evaluation readiness |
| Decided by | Repository owner |
| Date | 2026-11-15 |
| Nature | **Design and documentation decision only.** It changes which prerequisites a future G1 request must meet. It does not approve G1-H, any G1–G5 gate or M1, and it grants no operational permission |
| Resolves | Finding R-1 of `docs/PHASE_2_2_RELEASE_READINESS_REVIEW.md`, at the design level |
| Baseline | `main` at `12a710aa3ec89e9c8c43d418919da2e15e1715d4` (PR #39); last code-verified commit `0a9858e3600129c72fa3b19670b999060609ecc5` (the review) |
| Source | The R-1 decision memo prepared after the review (2026-11-15). Its substance is preserved here, with the corrections listed in §11 |
| Documents changed with this decision | `docs/PHASE_7C_ROADMAP.md` (§2 gate dependencies, item 8 acceptance, §4, §5, status rows), `docs/PHASE_2_2_GATE_REQUESTS.md` (G1 template becomes G1-H), `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md` (status line), `CLAUDE.md` (status) |

## 2. Problem (R-1)

- Before this decision, `docs/PHASE_7C_ROADMAP.md` §2 ordered live work as "(8) green, then G1 → G5 → re-G1 → G2 → G3
  → G4".
- `docs/PHASE_2_2_GATE_REQUESTS.md` G1.1 required "all offline checks green … (roadmap item 8)".
- Item 8 depends on items 1–7 and 9. Items 3 (abstention scoring), 4 (tool-selection evaluation), 5 (fresh fixtures),
  6 (trace/audit correlation), 7 (persistent paid-run cap) and 9 (OAuth/MCP preflight) have no implementation (review
  R-1, code search at `0a9858e`).
- So G1 could not be requested. Yet G1 is the gate that puts the merged, independently verified security hardening into
  service:
  - audit encoding: #22 (PR #26), #23 (PR #28), #27 (PR #29);
  - per-client least privilege: A1 (PR #32);
  - dashboard audit privacy: Task 1.1 (PR #32).

The coupling joined two different questions:
- **Security readiness:** is it safe to run this code on the operator's loopback servers?
- **Evaluation readiness:** can a Cominty agent be measured credibly, for money?

Items 3–7 answer only the second. None of them changes what the restarted servers do.

## 3. Options considered

### Option A: keep the full gate (rejected)

| | |
| --- | --- |
| What it meant | Implement items 3, 4, 5, 6, 7 and 9, run item 8, then request G1 |
| For | No governance change; one ordering for every gate; the first restart happens with every evaluator in place |
| Against | The operational server keeps a pre-hardening build (historically observed as started 2026-10-28; current state unverified) for as long as items 3–7 and 9 take: any OAuth token can call write-capable tools (human approval is still enforced), the token-less dashboard serves pre-#27 raw arguments (loopback by deployment), and caller identifiers are not encoded. Security fixes wait on features that do not affect them, and the eventual G1 change grows larger and harder to roll back |

### Option B: separate security hardening from agent evaluation (accepted)

| | |
| --- | --- |
| What it means | A narrowly scoped **G1-H** may be requested once its own prerequisites P1–P10 (§6) are **all PASS**. Item 8, and every unfinished evaluation item, stays **mandatory**, moved to the gates that involve a Cominty agent: G3 and G4 (§10) |
| For | A small, reversible change puts verified security fixes into service sooner. The full evaluation bar remains for every gate that involves Cominty, exposure or money. Consistent with the ADR gate order (`docs/ADR_7C_1_MCP_TOOL_AUTHORIZATION.md`: G1 → G5 → (re-)G1 → G2 → G3 → G4) |
| Trade-off, stated openly | **It relaxes G1's precondition.** That is a deliberate, recorded owner decision, not a silent downgrade. In exchange, G1-H gains prerequisites the old G1 did not name (P3–P7, P9) |
| Containment | G1-H authorizes nothing beyond a loopback restart. It does not satisfy, shorten or pre-approve any part of M1, G2, G3, G4 or G5. Every later restart needs its own request |

## 4. G1-H definition

**G1-H: security-hardening restart with the citation ledger disabled.** It brings the operational API
(`127.0.0.1:8000`) and MCP server (`127.0.0.1:8001/mcp`) onto one reviewed, security-hardened commit.

**In scope, once approved:**
- Stop both processes and start them on the target commit, from a new side-by-side environment (P4), with the existing
  `.env` and `CLOUDPILOT_CITATION_LEDGER` unset or `0`.
- The post-restart verification in §8, on loopback only, including the OAuth action it names.
- A rollback under §9.

**Out of scope, each needing its own approval:**
- Any public exposure. **G1-H is loopback-only and does not authorize a tunnel or any public endpoint (G2).**
- Starting, stopping or changing a tunnel (G2).
- Enabling the citation ledger (**M1**).
- Configuring a knowledge client or changing consent text (**G5**).
- Any Cominty call, agent or connection change, including reconnecting Cominty (**G3**).
- Any paid run (**G4**).
- Any OAuth client, secret or redirect change.
- Any database migration, reset, redaction or restore beyond §9.
- Any later restart, including the re-G1 after G5.

**Unchanged by G1-H:** human approval for write-capable MCP actions. `decide_proposal` stays off MCP, and
`store.execute_approved_rollback` still requires exactly one recorded human approval.

## 5. Status vocabulary

| Status | Meaning |
| --- | --- |
| **PASS** | Required evidence exists, is recorded, and is referenced |
| **BLOCKED** | A required artifact or action is known to be missing or failing |
| **UNVERIFIED** | No evidence either way, usually because it needs an operational observation that is not approved yet |

**Unknown is not PASS.** A prerequisite with no evidence reference is UNVERIFIED. A G1-H approval request may be
filed only when **every** prerequisite is PASS for the **same** target commit.

## 6. Prerequisites P1–P10

Status is for the eventual G1-H target commit, as of `main` `12a710a` (2026-11-15). Evidence for an earlier candidate
is cited where it exists.

| # | Prerequisite | Evidence required for PASS | Status | Evidence reference |
| --- | --- | --- | --- | --- |
| P1 | Exact reviewed target commit, with clean offline security checks | Full 40-hex SHA on `main`. Either P2 ran on exactly that SHA, or `git diff --stat <P2-verified SHA> <target>` shows documentation-only changes (`*.md` and `docs/` only). After the restart, `scripts/preflight_ledger.py --expect-commit <full SHA>` reports `matches_expected` | **UNVERIFIED** | Candidate `0a9858e` verified (review §1, §4). The final target is not fixed: P3 will add dependency metadata, a non-documentation change, so the target will move |
| P2 | Independent backend, MCP authorization, approval, audit-privacy and regression verification | A clean-clone run on the target by someone other than the change author: full backend suite on Python 3.12 and 3.13; the OAuth/authorization, approval/rollback, audit-privacy, ledger and reviewer-mode groups; Safety 26/26; Agent Lab 13/13; RAG `--check`; citation v1 and v2; frontend tests and builds; `pip-audit` and `npm audit`; GitHub Actions green | **UNVERIFIED** | PASS precedent at `0a9858e`: review §4–§5, PR #39 CI 6/6. It must be re-run on the final target (see P1) |
| P3 | Reproducibly frozen dependencies matching the tested environment | A reviewed constraints or lock file with exact versions (hashes preferred), generated from the verified environment; CI installs with it; a clean install from it reproduces P2 | **UNVERIFIED** | *2026-11-16:* hash-pinned runtime, development, audit-tool and bootstrap locks, offline verifier and CI install steps proposed on branch `feat/g1h-python-dependency-lock` (draft PR, not merged). The tested 48-package set is reproduced exactly, and a clean install on Python 3.12 and 3.13 re-ran the P2 suites (`docs/PYTHON_DEPENDENCY_LOCK.md` §2, §5). PASS needs owner review, merge and green CI on `main`. The lock is not yet known to fit the operational platform (§3 of that document; P5). *Earlier, at `12a710a`:* BLOCKED, review R-2: only `cominty-sdk` and `mcp` were exact |
| P4 | Side-by-side environment; previous runtime preserved for rollback | A documented procedure: build the new venv beside the running one, never in place; record the running commit and the old venv's `pip freeze`; keep the old venv intact; rehearse the rollback steps (§9) | **UNVERIFIED** | *2026-11-16:* the procedure is written in `docs/PHASE_7C_G1H_PYTHON_ENVIRONMENT.md` (same draft PR, pending review) and rehearsed offline on disposable venvs only (§9 of that document). Still missing: the G1-H.0 record of the running commit, the old venv's manifest and fingerprint, and the operational platform. *Earlier, at `12a710a`:* BLOCKED, no procedure recorded (review R-2, R-8) |
| P5 | Separately approved read-only verification of current operational versions and configuration | A G1-H.0 pre-check (§7), approved on its own, recording: process start times and checkout HEAD; the old venv's `mcp` and key package versions; `.env` key **names** only; `CLOUDPILOT_DB_PATH` absolute and identical for both processes; DCR off; reviewer mode off; tunnel and public-endpoint state; no `reviewer_sessions` table in a backup copy | **UNVERIFIED** | Review R-3. Last observation 2026-11-05 (historical, `docs/PHASE_7C_ROADMAP.md` §1). G1-H.0 not approved |
| P6 | Cominty uses the configured operator OAuth client | The owner confirms in Cominty's connection settings that the client id equals `CLOUDPILOT_MCP_OAUTH_CLIENT_ID`, and records **yes or no**, never the value. Optional corroboration from a backup copy of `mcp_auth.db` (§7): grants exist for that client and no dynamically registered clients exist | **UNVERIFIED** | Review §9 and §6.3 item 15. **NO-GO while unknown** (§6.1) |
| P7 | Verified backup and restoration rehearsal, using copies only | SQLite `.backup` copies of `cloudpilot.db` and `mcp_auth.db` with SHA-256 sums, stored with the originals' access restrictions. Restore rehearsed into an isolated directory, never over the operational files. The renamed copy inspected with `scripts/preflight_ledger.py --inspect-database`: integrity `ok`, `audit_table present`, `ledger_tables absent` | **BLOCKED** | Procedure in `docs/PHASE_2_2_GATE_REQUESTS.md` M1.3. Not performed; needs G1-H.0 |
| P8 | Citation ledger explicitly disabled; no unintended schema migration | `scripts/preflight_ledger.py --env-file <a copy of .env>`: `ledger_flag disabled`, `store_verdict=disabled`. The running commit is recorded and is ≥ `ba81a15`, and `git diff <running> <target> -- backend/app/store.py backend/app/mcp_auth.py` shows no `initialize()` table or column change for a non-reviewer database with the flag off | **UNVERIFIED** | Code behaviour PASS offline (review §6.3 items 4–5, §8). The operational flag value and running commit are unknown (P5) |
| P9 | No in-progress or unresolved agent execution | The latest `agent_runs` row in a backup copy (§7) is not `running` or `interrupted`. The owner confirms no Cominty thread is active and none will be started during the window | **UNVERIFIED** | Review §9. A `running` or `interrupted` run blocks approvals and resets after a restart |
| P10 | Reviewed post-restart verification, rollback triggers and approval record | §8 and §9 reviewed and accepted by the owner. The G1-H approval block (`docs/PHASE_2_2_GATE_REQUESTS.md` G1.7) completed and signed, including the OAuth verification action in §8 | **BLOCKED** | Procedures are proposed in this document and are pending owner review. No approval record exists |

**Summary at `12a710a`:** 0 PASS, 4 BLOCKED (P3, P4, P7, P10), 6 UNVERIFIED (P1, P2, P5, P6, P8, P9). **G1-H cannot be
requested yet.**

**Update 2026-11-16 (branch `feat/g1h-python-dependency-lock`, draft PR, not merged):** 0 PASS, 2 BLOCKED (P7, P10),
8 UNVERIFIED (P1–P6, P8, P9). P3 and P4 move from BLOCKED to UNVERIFIED: their artifacts exist, but they wait on
review, merge and the G1-H.0 record. **G1-H still cannot be requested.**

### 6.1 NO-GO rules

A G1-H request is **NO-GO** while any of these holds:

1. **Any prerequisite is not PASS**, or P1–P10 refer to different target commits.
2. **Unknown client identity (P6):** whether Cominty uses the configured operator client is unknown. If it is known to
   use another client (for example a dynamically registered one), A1 gives that connection **no tools** after the
   restart. G1-H then stays NO-GO unless the owner records, in the request, acceptance that this connection loses all
   tools and that any reconnection is a G3 action.
3. **Tunnel or public endpoint:** a tunnel or other public endpoint is active, or its state is unknown. Loopback
   isolation is **not** assumed. A separate, owner-approved risk assessment is required before G1-H can proceed, and
   stopping or changing a tunnel is itself outside G1-H.
4. **Ledger flag:** `CLOUDPILOT_CITATION_LEDGER` is set to `1` or to an invalid value for either process.
5. **Schema migration:** the running commit is unknown or older than `ba81a15`, or the store diff shows a schema change
   for the operational database. Assess it first.
6. **Reviewer marker:** the operational database has a `reviewer_sessions` table. Startup refuses it.
7. **Agent execution:** an agent run is `running` or `interrupted` (P9).
8. **Dependencies:** the target environment cannot be installed from the frozen set (P3), or its `mcp` is not exactly
   the reviewed version. The served server refuses to start on any other `mcp` version.
9. **Backup:** there is no verified backup and restore rehearsal (P7).

## 7. G1-H.0: read-only pre-check (separate approval, not granted)

P5, P6 (optional corroboration), P7 and P9 need an operational observation. That observation is an operational
inspection, so it needs its **own** owner approval before it happens. It is not part of G1-H and is not granted.

**If approved, it may:**
- read process start times and command names (no environment dump);
- read the checkout's HEAD and the venv's package list;
- list `.env` key **names**;
- create SQLite `.backup` copies under non-operational names, and inspect only those copies with
  `scripts/preflight_ledger.py --inspect-database` and read-only queries for the P6, P8 and P9 facts.

**It must never:**
- print secrets, token values, client ids or session ids;
- write to, migrate or restore the operational databases;
- restart anything;
- contact Cominty;
- start, stop or change a tunnel.

## 8. Post-restart verification (part of P10; loopback only; no Cominty)

1. `scripts/preflight_ledger.py --env-file <.env> --expect-commit <full SHA>`: `matches_expected`, `ledger_flag
   disabled`, no `BLOCKED`.
2. Unauthenticated `POST http://127.0.0.1:8001/mcp`: `401`.
3. Authenticated `tools/list` by the operator client on loopback: **11 tools**, `decide_proposal` absent.
   - **OAuth action:** getting this token runs the consent flow with the admin token and **creates a new operator grant
     in `mcp_auth.db`**. That is a token action. The G1-H approval must name it explicitly, and state whether the grant
     is revoked afterwards.
   - If the owner does not approve it, this check is skipped, recorded as not performed, and P10 is not PASS for this
     step.
4. `GET /api/dashboard` without a token: `audit_scope: public_summary`; audit rows hold `{id, at, actor, action}` only.
5. `GET /api/audit` without a token: `403`.
6. A fresh `.backup` copy: `ledger_tables absent`, and the table and column list identical to the pre-restart backup.
7. No audit row from an unexpected actor during the observation window.

**Expected, not failures:**
- In-memory MCP sessions, pending consents and authorization codes are dropped. Cominty may need to re-initialize or
  reconnect, which has never been observed. Reconnecting is a G3 action.
- The legacy `scripts/preflight.py` demo checks (for example "Sandbox is open with no proposals") may fail for reasons
  unrelated to G1-H. Its "current code" check compares file times, not commits.

## 9. Rollback

**Triggers:**
- startup failure;
- any `5xx` in §8;
- a tool count other than 11;
- any schema difference, or any ledger table present;
- an audit row from an unexpected actor;
- any sign of public reachability.

**Procedure:**
1. Stop both processes.
2. Check out the recorded previous commit.
3. Start it from the **preserved previous venv** (P4), with the same `.env`.
4. Re-run §8 checks 2, 4 and 6 against the old behaviour.

**Data:** no restore is expected, because no schema change is expected. A restore from P7 discards every row written
after the backup, so it needs explicit owner confirmation at the time.

## 10. Later gates: unchanged requirements, now attached where they apply

Nothing below is weakened or removed. Each gate still needs its own request and approval.

| Gate | Must hold before it can be requested (in addition to its existing conditions) |
| --- | --- |
| **M1** (ledger activation) | A **stable** G1-H on the same commit; the session-digest policy decided (unkeyed / HMAC / drop; review R-5), because ledger rows are never rewritten; an absolute, shared `CLOUDPILOT_DB_PATH` (R-7); M1.3–M1.4 of `docs/PHASE_2_2_GATE_REQUESTS.md` (backup, rehearsal on a copy, preflight with the flag); roadmap item 9 green. **G1-H never enables the ledger** |
| **G5** (knowledge client, A2), then **re-G1** | ADR D2/D2a/D2b; A2 implemented and reviewed (client configuration and consent text); separate knowledge-client authorization; roadmap item 9 green; then a new restart request with P1–P10 re-established for the new commit |
| **G2** (public exposure) | A stable G1 on the commit to be exposed. Roadmap §4 blockers resolved, including: the item 10 decision on pre-#27 audit rows; the unkeyed-handle/HMAC/drop decision; the token-refresh stop condition; **item 9** (OAuth/MCP/permissions preflight) implemented and green; **admin-token strength verified** and consent-attempt limits assessed (R-6); a bounded window; the edge-allowlist decision |
| **G3** (Cominty connection experiment, no paid run) | **Roadmap item 8 green on the served commit**; its own approved connection-experiment plan (ADR §5); a G2 window; item 9 green; one evaluation client at a time (item 1.3); M1 active if any citation provenance is to be claimed |
| **G4** (paid, capped runs) | **Roadmap item 8 green on the exact served commit**, which requires items 1–7 and 9 as they apply: item 3 abstention scoring, item 4 tool-selection evaluation, item 5 hash-locked fresh fixtures, item 6 correlation, item 7 a persistent run cap tested in code, plus owner decision D3, and item 9 preflight. G3 completed. M1 active if ledger provenance is reported. Prior gate approvals recorded. **No paid run is permitted without an explicit G4 approval** |

**Transitive change, stated explicitly:**
- Before this decision, item 8 preceded the first G1, and so every later gate. It now precedes G3 and G4 only.
- G5, re-G1 and G2 therefore no longer inherit item 8. They keep every requirement in the table above, including item
  9 and, for G2, the roadmap §4 blockers.
- This is the only relaxation besides G1-H itself. The owner **confirmed** it on 2026-11-16 as a gate-design decision
  (§12 item 6). The confirmation approves no gate and no operational action.

**Standing facts:**
- **Token refresh by Cominty remains operationally unverified.** It has never been observed. A refresh failure during
  any live window is a stop condition.
- **Any later restart, including re-G1, requires its own approval** and the prerequisites relevant to it.
- Human approval for write-capable MCP actions is unchanged by every gate.

## 11. Corrections to the original memo

The memo was verified against the roadmap and the review before it was preserved here:

1. **P6:** an unknown client identity is now an explicit **NO-GO** (§6.1). The memo let the owner accept the risk
   without first establishing the identity.
2. **Tunnel:** the memo assumed the tunnel would be off. An active or unknown tunnel or public endpoint now needs a
   separate risk assessment, and loopback isolation is not assumed (§6.1 rule 3).
3. **Status vocabulary:** PASS / BLOCKED / UNVERIFIED with evidence references (§5–§6) replace the memo's informal
   markers.
4. **OAuth action:** the authenticated `tools/list` check creates an operator grant. It is now named as a token action
   that the G1-H approval must cover (§8).
5. **Items 1–2:** "offline parts merged" is right, but item 1.3 (run association) and item 2's reviewer-UI surfacing
   remain open (roadmap §3).
6. **P1/P2:** the memo marked them verified for `0a9858e`. Because P3 will change non-documentation files, the final
   target will differ, so both are UNVERIFIED for that target until re-run.

## 12. Open owner decisions

1. *(Done 2026-11-16: the owner approved preparing it as a draft PR; merging it is a separate decision.)* Approve, or
   not, a dependency-freezing PR for P3. It changes dependency metadata and CI install steps, not
   application code.
2. Approve, or not, the G1-H.0 read-only pre-check (§7), and say who performs it.
3. Confirm the Cominty client identity (P6).
4. Confirm the tunnel and public-endpoint state, or commission the risk assessment (§6.1 rule 3).
5. Approve the §8 OAuth verification action, and decide whether its grant is revoked afterwards.
6. *(Confirmed by the owner 2026-11-16, gate design only; no operational approval.)* Confirm the transitive change in
   §10: item 8 now precedes G3 and G4, not G5, re-G1 or G2. G1-H requires P1–P10 instead. G5, re-G1 and G2 keep
   their own requirements, including item 9. Nothing is removed from the G3/G4 evaluation requirements.
7. Unchanged from earlier: the session-digest policy (before M1 and G2), item 10 pre-#27 rows (before G2), D3 cost cap
   (before G4), and admin-token strength (before G2).
