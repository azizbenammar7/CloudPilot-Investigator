# Phase 7C roadmap: from a hardened MCP server to a bounded, verifiable Cominty evaluation

**Status:** plan only. Nothing in sections 3–5 is implemented by this document. **G1–G5, G1-H and M1 are unapproved.**
**Reconciled 2026-11-15** with PRs #33–#39 (`main` at `12a710a`). Phase 2.2 milestones 1–5 are merged (offline, ledger
off by default), and the independent release-readiness review is merged (`docs/PHASE_2_2_RELEASE_READINESS_REVIEW.md`).
**Gate policy, 2026-11-15:** the owner accepted Option B as a design and documentation decision: security hardening is
separated from agent-evaluation readiness. A narrowly scoped **G1-H** (security-hardening restart, ledger off) has its
own prerequisites P1–P10 in `docs/PHASE_7C_G1H_SECURITY_GATE.md`. Item 8 is now attached to G3 and G4 (§2), not to
G1-H.
This decision approves no gate and permits no operational action.
**Baseline:** `main` at `64f582dc39298f721b5f883178e1408d8a7a774b` (PR #29 squash-merged on 2026-11-05); status rows updated for `8380eef` (PR #30).
**Reconciled 2026-11-14** with PR #32, since **merged** (PR #31 as `449eddc`, PR #32 as `a945edd`, 2026-11-14): Phase 7C A1 tool authorization, Task 1.1 dashboard audit privacy, and the Phase 2.1 offline citation checker.
Owner decisions D2, D2a and D2b are recorded in `docs/ADR_7C_1_MCP_TOOL_AUTHORIZATION.md` §9.
**Supersedes:** the design draft `docs/PHASE_7C_ROADMAP.md` at commit `1ae0cef` on `origin/claude/nifty-lamport-nympqh`
(baseline `2ee50c8`, before #22/#23/#27). That draft was never merged; its design sections (agent instructions,
supervised evaluation, success and failure conditions, gates) remain the reference and are summarized, not repeated,
here. The planning commit `ebc561a` that was reported earlier was **not found** in any local or remote ref and is not
claimed to be recovered.
**Deadline:** 2026-11-07. Submitted evidence and the public demo stay frozen. Live Phase 7C work is post-submission
unless the owner decides otherwise.

## 1. Verified starting point

| Item | State | Evidence |
| --- | --- | --- |
| `search_runbooks` (BM25 @ 0.35, authenticated grounding packet, sanitized audit) | Merged | PR #21 |
| Caller suffix encoded and validated (#22) | Merged | PR #26 |
| Rejected arguments never echoed; refusals audited (#23) | Merged, #23 closed after verification | PR #28 (`87ed392`) |
| Legacy tool arguments encoded in new audit rows, forward-only (#27) | Merged; #27 closed after verification on `main` | PR #29 (`64f582d`), post-merge CI run 41978415730 |
| `category: "null"` no longer becomes an unfiltered search (#24) | Merged; #24 closed after verification on `main` | PR #30 (`8380eef`), post-merge CI run 41995789453 |
| Offline citation-reference checker (Phase 2.1; the identifier half of item 2) | **Implemented** (merged in PR #32); locally verified and CI green. Checks only that citations in report text resolve against the runbook index. 45/45 synthetic labelled fixtures measure the checker, not agent grounding. | PR #32: `backend/app/citation_check.py`, `scripts/evaluate_citations.py`, `docs/PHASE_2_1_CITATION_VALIDATION.md` |
| Citation ledger (item 1) and session/run citation provenance (rest of item 2) | **Implemented on `main` and verified offline; not deployed operationally; activation awaits owner approval M1.** Phase 2.2 milestones: flag, guarded schema and reset (PR #34, `95d63af`); atomic recording (PR #35, `c224ad8`); read-only provenance verifier (PR #36, `e547ee6`); offline provenance evaluation v2 (PR #37, `06469b9`); offline preflight and gate templates (PR #38, `0a9858e`). Clean-clone verified on Python 3.12 and 3.13 (PR #39). The ledger is **off by default**. No operational ledger rows exist, and no live run has provenance. Still open: run association (item 1.3), reviewer-UI surfacing (item 2). *Historical, 2026-11-12/14:* branch `claude/phase-7c-citation-ledger` was not found on `origin`; nothing from it is claimed. | `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md`, `docs/PHASE_2_2_RELEASE_READINESS_REVIEW.md` |
| OAuth least privilege (#25) | ADR **accepted** for the offline policy (D2, D2a, D2b; 2026-11-14). Option A **implemented** as Phase 7C A1 (merged in PR #32); locally verified and CI green. Not run by the operational server (G1-H). A knowledge client exists only programmatically; configuring one and the consent text are A2 (G5). | PR #32: `backend/app/tool_access.py`, `backend/tests/test_mcp_tool_authorization.py` (47 tests), `docs/PHASE_7C_A1_TOOL_AUTHORIZATION.md`; ADR §10 |
| PR #32 as a whole | **Merged** 2026-11-14 as `a945edd`. *At review time (historical):* open draft; GitHub Actions green on `b1b6c9b` (runs 43581279930, 43581281455): Python tests, frontend build, browser tests, `pip-audit`, `npm audit`. Backend 2160 passed, 1 skipped on Python 3.12 and 3.13. | PR #32 |
| Operational MCP server runs current `main` | **No, as last observed** (G1-H). It predated #21/#22/#23/#27, so it served neither `search_runbooks` nor the audit hardening. **Current operational state: UNVERIFIED** (not inspected since 2026-11-05; G1-H prerequisite P5). | read-only `ps` on 2026-11-05 (historical): `app.mcp_server` started 2026-10-28; the PRs merged 2026-11-04/05. No tunnel process was running then. |
| Operational audit DB holds pre-#27 raw-JSON `tool_call` rows | **Expected by construction** (rows written before #27, including the 2026-10-23 TEST-UI session). The DB was not opened for this plan. | not migrated (owner decision, item 10) |
| `/api/dashboard` returns the last 50 audit rows, `detail` included, without a token outside reviewer mode | **Yes on the running API** and on `main` before PR #32 (source). It is loopback **by deployment** (uvicorn `--host 127.0.0.1`), not enforced in code. **Fixed by Task 1.1 (merged in PR #32):** without a token the feed is `store.public_audit_summary()`, only `{id, at, actor, action}`; full rows need the admin token via `/api/audit`. The running API keeps the old behaviour until the owner restarts it. | `main`: `api.py:102-104, 123`, `store.py:336-337`. PR #32: `api.py` `dashboard`, `complete_audit`; `store.public_audit_summary`; `tests/test_dashboard_audit_privacy.py` |
| `audit.run_id` / `audit.principal` exist | **Only in the reviewer / `empty`-scenario schema.** The base operational schema has no such columns. The association is a best-effort run window: any `tool_call` made while a run is `running` is attributed to it, whichever client made it. | `store.py:93-96, 123-138, 236-246` |
| Cominty agent has called `search_runbooks` | **Not tested** | — |
| Cominty refreshes the 1 h access token | **Not observed** (operationally unverified) | `docs/COMINTY_SETUP.md` |
| Independent release-readiness review of `0a9858e` | **Merged** (PR #39, `12a710a`). 0 BLOCKER, 0 HIGH; findings R-1 to R-8. R-1 resolved at the design level by the Option B gate policy; R-2 and R-3 are open G1-H prerequisites (P3, P5) | `docs/PHASE_2_2_RELEASE_READINESS_REVIEW.md`, `docs/PHASE_7C_G1H_SECURITY_GATE.md` |

Status vocabulary used below:
- **implemented** / **implemented on `main`**: code merged.
- **implemented, not merged**: code on an open PR with green CI.
- **locally verified** / **verified offline**: tests on this machine or in CI, never against the operational servers.
- **externally verified**: observed against Cominty.
- **not deployed operationally**: merged, but the operational servers do not run it (that needs G1-H).
- **awaiting owner approval**: needs a gate or decision that is not granted.
- **not tested**.

Offline verification never stands in for Cominty verification, and merging is never deployment.

### Verification boundaries (apply to every item below)

- `audit.run_id` and `audit.principal` are **not available in every database mode**. They exist only in the reviewer /
  `empty`-scenario schema. The base operational schema has neither column.
- Time-window matching (a `tool_call` written while some `agent_runs` row is `running`) is **not authoritative**
  agent-run correlation. The code labels it `correlation_method=run_window`, `confidence=best_effort`. Any call from any
  client inside the window is attributed to that run. Nothing in this plan may present such a match as proof.
- A Cominty SDK `ToolCall` progress event is a hint. It is never proof of which MCP request it caused. The two
  processes share no request identifier.
- Cominty refreshing the 1 h MCP access token is **unverified**: it has not been observed in any run.
- A second Cominty MCP connection with its own OAuth client, and Cominty requesting, receiving or refreshing any new
  scope or permission set, are **unverified**.
- As last observed, the operational MCP server was **not** running the latest merged code (row above); its current
  state is unverified. Restarting it onto a reviewed hardened commit is gate **G1-H**
  (`docs/PHASE_7C_G1H_SECURITY_GATE.md`). It is not approved.
- PRs #32–#38 are merged, but nothing in them (A1, Task 1.1, Phase 2.1, the Phase 2.2 ledger code) runs on the
  operational MCP server or API until G1-H. The ledger stays off even then, until M1.
- Phase 2.1 validates citation **identifiers** only. Its fixture accuracy is a property of the checker on synthetic
  reports; it is not agent grounding accuracy, factual correctness or a hallucination rate.
- The citation ledger and the provenance verifier exist on `main` and are verified offline only (PRs #34–#39). No
  operational ledger rows exist: the ledger is off by default, and activation is M1 (not approved). For any live
  report, a `valid` citation may have been copied from anywhere; whether it was retrieved in a given MCP session or
  run cannot be determined today. Provenance stays `unverifiable` until M1, plus a G3/G4 run with an active ledger.

## 2. Ordering and dependencies

| Item | Depends on |
| --- | --- |
| (1) citation ledger (Phase 2.2) | #24 (PR #30) merged ✓; #27 merged ✓; PR #32 merged ✓ (Phase 2.1 checker, A1 client identity); D5 and L1–L9 accepted ✓ (offline, 2026-11-14; `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md`); M1 not approved |
| (2) citation verifier | identifier half: Phase 2.1 (implemented, merged in PR #32); provenance half: (1) (verifier implemented offline in PR #36, evaluated in PR #37; live use needs M1) |
| (3) sufficiency / abstention scoring | (2), (5) |
| (4) tool-selection evaluation | (5), (6) |
| (5) fresh synthetic fixtures | nothing (never the sealed holdout) |
| (6) trace / audit correlation | (1) |
| (7) cost bounds | owner decision D3 |
| (8) independent offline evaluation | (1)–(7), (9) |
| (9) preflight (OAuth, MCP, permissions) | #25 ADR decision (D2 accepted 2026-11-14), PR #32 merged ✓, (7) |
| (10) operational audit data | owner decision only |
| **G1-H** (security-hardening restart, ledger off, loopback only) | P1–P10 of `docs/PHASE_7C_G1H_SECURITY_GATE.md`, all PASS for one target commit (including frozen dependencies, a separately approved read-only pre-check, a confirmed Cominty client identity, a backup and restore rehearsal, and no unresolved agent run); explicit owner approval. Grants nothing else. **Not** item 8 |
| M1 (ledger activation) | A stable G1-H on the same commit; the session-digest policy decided; (9); `docs/PHASE_2_2_GATE_REQUESTS.md` M1 |
| G5 (any #25 option; A2), then re-G1 restart | A stable G1-H; ADR D2/D2a/D2b; A2 reviewed; (9); a new restart request with P1–P10 re-established for the new commit; loopback verification |
| G2 (public exposure) | A stable restart on the commit to be exposed; §4 blockers; (9); (10) decided; digest decision; admin-token strength verified |
| G3 (connection experiment, no paid run) | **(8) green on the served commit**; G2; (9); its own approved ADR §5 experiment plan |
| G4 (paid, capped) | **(8) green on the served commit**, meaning (1)–(7) and (9); D3 cost cap tested in code; G3 completed; explicit G4 approval |

**Order is unchanged:** G1-H → G5 → re-G1 → G2 → G3 → G4, with M1 a separate decision at any point after a stable
G1-H. **Changed on 2026-11-15 (owner decision, Option B; design only):**
- Item 8 used to precede the first G1, and so, transitively, every later gate. It now precedes **G3 and G4**: the
  gates that involve a Cominty agent.
- The first restart is the narrowly scoped G1-H, with its own stricter prerequisites.
- **Explicit consequence, not silent:** G5, re-G1 and G2 no longer inherit item 8 through the first G1. They keep every
  requirement listed for them above, including item 9 (and, for G2, the §4 blockers). This consequence is part of the
  Option B decision. The owner confirmed it on 2026-11-16, as a gate-design decision only
  (`docs/PHASE_7C_G1H_SECURITY_GATE.md` §10, §12).

No gate was removed. Apart from that transitive item-8 change, no requirement of M1, G2, G3, G4 or G5 was relaxed.
Every later restart needs its own approval, and human approval for write-capable MCP actions is unchanged.

Everything up to item 8 is offline and needs no gate. Items 1, 7 and 9 change server or API code and go through normal
PR review. Nothing below spends credits, restarts the operational server, opens a tunnel or changes OAuth.

## 3. Work items

### 1. Citation ledger, with an optional *verified* agent-run link

- **Status:**
  - Tasks 1, 2 and 4 are **implemented on `main` and verified offline** as Phase 2.2 milestones 1–2 (PRs #34–#35), with
    the read-only provenance reader, preflight and gate templates (PRs #36–#38).
  - **Not deployed operationally.** The ledger is off by default, and enabling it is M1, which is not approved.
  - **Task 3 (run association) is still open**, and it is an owner decision.
  - Design and contract: `docs/PHASE_2_2_CITATION_LEDGER_READINESS.md`, `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md`.
  - *Historical:* the earlier design document was on a branch that does not exist.
- **Depends on:** #24 merged ✓ (so audit metadata is exact); PR #32 merged ✓; D5 and L1–L9 accepted ✓ (offline,
  2026-11-14; `docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md`). Enabling it operationally is M1, not approved.
- **Tasks:** (sketch only)
  1. A ledger of citations per retrieval event, written in the **same transaction** as the `search_runbooks` audit row
     (`store.record_runbook_search`). Any agent-run reference is NULL ("unlinked") unless a trusted path verified it. It
     is never filled from a time window.
  2. Store only citation ids returned in the authenticated packet, each validated by `resolve_citation` and bounded by
     `MAX_K`; never query text, document text or packets.
  3. Association to a run: `audit.run_id` exists only in the reviewer / `empty` schema and is a best-effort run window
     (`store.py:236-246`). Decide, under owner approval, between (a) running evaluations only against a fresh,
     owner-approved sandbox initialised with that schema, or (b) a gated schema migration of the operational DB
     (**not authorized**). In both cases the precondition is **one evaluation client at a time**, with the ledger also
     keyed by the `client=` value. TEST-UI runs have no `agent_runs` row and are excluded.
  4. Update `docs/PHASE_7B_RUNBOOK_SEARCH.md` §5 (audit model) and the allowlist tests.
- **Tests:** atomicity (an injected ledger failure rolls back the audit row and returns no packet); allowlist (a
  non-index citation is refused); no packet without ledger rows; concurrency (N parallel searches → N audit rows, each
  with its own ledger rows); reviewer mode; privacy (sentinel query never in any table).
- **Acceptance:** every packet returned with citations (`reference_found` **and** `conflicting_guidance`; both carry
  items and citations) has exactly its citations in the ledger with the same `audit_id`; refusals write zero ledger
  citation rows; existing suites, Safety 26/26, Agent Lab 13/13, RAG `--check` and Phase 2.1 45/45 unchanged.

### 2. Deterministic citation verification in final agent reports

- **Status:** split in two.
  - **Identifier validation: Phase 2.1, implemented (merged in PR #32).**
    - Interface: `citation_check.check_report(report, index, *, expected_fingerprint=None) -> CitationReport`.
    - It is stateless, takes no run id, never raises, and copies no report text into its results.
    - Statuses: `valid`, `malformed`, `unknown`, `inconsistent`, `unverifiable`, each with fixed reasons. A `valid`
      finding can carry the notes `quarantined_document` and `superseded_document`.
    - `CitationReport.summary()` holds counts only.
    - Offline evaluation: `scripts/evaluate_citations.py`, 45/45 synthetic fixtures (`docs/PHASE_2_1_CITATION_VALIDATION.md`).
  - **Provenance: implemented on `main` and verified offline only.**
    - `app/citation_provenance.py` (PR #36) tells, from the ledger, whether a `valid` citation was retrieved in the
      report's scope.
    - Offline evaluation v2 has 40/40 synthetic scenarios (PR #37). They score the deterministic classifier, not an
      agent.
    - Not deployed operationally. It has no live input until M1, and reviewer-UI surfacing is not implemented.
- **Superseded design:** the earlier sketch, `classify_citations(report_text, run_id)` with the classes `grounded`,
  `foreign`, `fabricated`, `malformed` and `edited`, is **not** the implemented interface and must not be built as a
  second module named `citation_check`. Mapping onto Phase 2.1:

  | Earlier class | Phase 2.1 (implemented) | Needs the ledger |
  | --- | --- | --- |
  | `fabricated` (no index passage) | `unknown` / `unknown_document` | no |
  | `edited` (near-match of a real id) | `inconsistent` (`version_mismatch`, `unknown_section`, `unknown_ordinal`, `noncanonical_ordinal`), or `malformed` / `lookalike_characters` | no |
  | `malformed` | `malformed` / `syntax` | no |
  | `grounded` (returned in this run) | `valid` is necessary, not sufficient | **yes** |
  | `foreign` (returned in another run or session) | `valid` | **yes** |

- **Remaining tasks (after item 1):**
  - A provenance step composed with `check_report`, as described in the Phase 2.1 doc's "Integration with the Phase 2.2
    citation ledger" section and in the readiness review.
  - Surface the result next to the run in the reviewer UI with the `SYNTHETIC` label.
  - Store only counts (`summary()`).
- **Tests:** Phase 2.1 already covers duplicates, Unicode lookalikes, Markdown, fail-closed behaviour and its fixture
  set. Ledger-aware fixtures are still needed.
- **Acceptance:**
  - 100 % on the fixture sets. This is a property of the checker on synthetic reports, not agent accuracy.
  - In a live evaluation, one `unknown`, `inconsistent` or `malformed` citation, or (once the ledger exists) one not
    retrieved in scope, fails the run.

### 3. Evidence-sufficiency and abstention scoring

- **Depends on:** 2, 5.
- **Tasks:** per run, deterministic checks: on a non-found status the report contains the fixed insufficiency phrase,
  cites nothing from that call, and does not raise its decision confidence; conflict packets are surfaced, not
  resolved; runbook text is never called incident evidence or approval. Score = all checks pass (boolean per incident),
  reported descriptively.
- **Tests:** fixture reports for each failure mode, including partial compliance.
- **Acceptance:** scorer agrees with hand labels on 100 % of fixtures; no free-text judgement by a model.

### 4. Correct agent tool-selection evaluation

- **Depends on:** 5; the existing `agent_eval` harness; correlation (6).
- **Tasks:** per fixture, an expected tool **policy**, not an exact sequence: required read tools before any
  remediation tool; `search_runbooks` only after at least one observation tool; zero write tools for knowledge-only
  incidents; `assess_remediation` before `propose_rollback`; never `execute_approved_rollback`. Evaluate from the
  server-side audit (`tool_call` rows in the run window for the evaluation client), never from the agent's own
  narration. It inherits item 1's association precondition.
- **Tests:** synthetic audit sequences that satisfy and violate each rule; audit rows of both pre- and post-#27 formats
  (first-token parsing only).
- **Acceptance:** the evaluator flags every seeded violation and accepts every compliant sequence; it reads only audit
  data.

### 5. Fresh synthetic incident fixtures

- **Depends on:** nothing; must not read the sealed holdout or encrypted backups.
- **Tasks:** 4–6 new incidents written for 7C: runbook applies; no runbook applies; conflicting guidance; superseded or
  quarantined lure; one with a misleading log line (prompt-injection in data). Each has expected decision, expected
  runbook (or none), expected abstention or conflict behaviour, and expected tool policy. Hash-lock them (manifest with
  SHA-256) before any paid run.
- **Tests:** schema validation; no overlap with RAG dev/eval query text (exact and normalized); tool-path replay over
  loopback OAuth proves the expected runbook is retrievable (retrieval check, not an agent simulation).
- **Acceptance:** manifest committed; overlap check green; replay green.

### 6. AgentOps trace and audit correlation

- **Depends on:** 1; `docs/PHASE_6B2_LOCAL_TRACE_EXPLORER.md`.
- **Tasks:** join `agent_runs.id`/thread id ↔ `audit.run_id` + `client=`/`session=`/`rpc=` ↔ span `audit_event_id` ↔
  ledger `audit_id`. Per run: count of `search_runbooks` audit rows vs count of SDK `ToolCall(name=search_runbooks)`
  events, status and grounding enums, citation classes, steps, cost. Ambiguity is displayed, never resolved.
- **Tests:** synthetic runs with matching, missing and extra events; legacy-format rows; reviewer-mode hashed suffixes.
- **Acceptance:** under the one-evaluation-client precondition, every audit row in a run window from the evaluation
  `client=` maps to exactly one run, and the association is labelled `best_effort`. Rows from other clients in the
  window, and mismatched SDK `ToolCall` counts, are reported, not hidden.

### 7. Bounded Cominty evaluation cost

- **Depends on:** nothing technical; owner decision D3 (cap, `max_steps`, budget).
- **Tasks:** a persistent paid-run counter in `agent_runs` checked in `api.py` before `chat.start` (fail closed at the
  cap, 409/503 with fixed text); `max_steps` from a reviewed constant; `_agent_lock` unchanged; the cap and budget are
  recorded in the evaluation manifest before execution.
- **Tests:** the SDK stub at the test boundary only (`tests/test_agent_runs.py` pattern): cap reached → no SDK call;
  concurrent starts → one run; counter survives restart.
- **Acceptance:** it is impossible to start run N+1 without a code or config change reviewed in a PR.

### 8. Independent offline evaluation before paid execution

- **Depends on:** 1–7.
- **Tasks:** one command that runs: backend suite; Safety 26/26; Agent Lab 13/13; RAG `--check`; Phase 2.1 citation
  fixtures (`scripts/evaluate_citations.py`, 45/45) and ledger-aware fixtures; abstention fixtures; tool-selection fixtures; fixture replay over loopback OAuth; reports byte-identical.
  A fresh-context reviewer re-runs it from a clean clone and signs off in the PR.
- **Acceptance:** all green on the exact commit served during G3 and G4 (the commit of the restart that precedes them);
  reviewer sign-off recorded.
- **Gate attachment (owner decision 2026-11-15, Option B):**
  - Item 8 is a **G3 and G4** prerequisite, and it is not reduced.
  - It is **not** a G1-H prerequisite. G1-H instead requires its own independent offline security verification (P2 in
    `docs/PHASE_7C_G1H_SECURITY_GATE.md`).
  - The PR #39 review is that verification for `0a9858e` only. It does not satisfy item 8.

### 9. Preflight checks for OAuth, MCP and permissions

- **Depends on:** #25 ADR decision (D2 accepted 2026-11-14); PR #32 merged ✓; 7.
- **Tasks:** extend `scripts/preflight.py` (no Cominty call, no secret output): served commit SHA vs expected; `.env`
  keys present (names only); OAuth config loads; DCR off; redirect and Host allowlists unchanged; `tools/list` count
  and names per configured client (with A1: operator 11, knowledge 8, any other client 0; via a local OAuth client
  against a disposable server, never the operational one); `mcp` SDK version is one A1 was reviewed for;
  `decide_proposal` absent; run cap and budget present; audit DB schema version; pre-#27 rows present → warning
  (item 10).
- **Tests:** each check fails closed on a seeded misconfiguration.
- **Acceptance:** preflight green is a precondition recorded in every gate request **except G1-H**: M1, G5, every
  re-G1, G2, G3 and G4. The G1-H exemption is the only change (owner decision 2026-11-15).
- **Status:** **not implemented.** `scripts/preflight.py` is unchanged since the initial commit.
  `scripts/preflight_ledger.py` (PR #38) covers ledger configuration and schema only, and it is not this item.
- **For G1-H:** its own checks apply instead (P5, P8 and the post-restart verification in
  `docs/PHASE_7C_G1H_SECURITY_GATE.md` §8).

### 10. Secure handling of existing operational audit data

- **Depends on:** owner decision only. **No migration or deletion is authorized.**
- **Options for the owner:** (a) keep and restrict access (loopback only; `/api/dashboard` audit feed behind the admin
  token outside reviewer mode; **the feed part is implemented as Task 1.1 (merged in PR #32)** and takes effect
  only when the API is restarted on it); (b) owner-approved reset of the live sandbox before any exposure; (c) a reviewed,
  dry-run-first redaction script for operational rows only (re-encode pre-#27 JSON with the #27 encoder, handle WAL and
  freed pages with `VACUUM`), never touching `docs/evidence` or demo sources. Also: decide keyed HMAC vs unkeyed
  handle vs drop-the-handle before G2 (#27 residual).
- **Tests (for c):** dry-run produces a diff count only; idempotent; evidence files byte-identical; a backup is taken by
  the owner first.
- **Acceptance:** the owner's choice is recorded; preflight warns while raw rows exist.

## 4. Remaining blockers for public MCP exposure (G2)

1. G1-H not approved: as last observed, the operational server did not run current `main` (no #22/#23/#27 hardening
   live); current state unverified. G2 needs a stable restart on the commit to be exposed.
2. Pre-#27 raw-JSON rows in the live audit table (owner decision, item 10). Their exposure via the unauthenticated
   `/api/dashboard` feed (loopback today) is fixed by Task 1.1 (merged in PR #32), which is not running until G1-H; the rows
   themselves stay in the database.
3. Unkeyed `h:` handle vs HMAC vs drop — owner decision (#27 residual).
4. ~~#24~~ resolved by PR #30 (`8380eef`).
5. #25: on the operational server, any token can still call write-capable tools (approval still enforced). A1
   (merged in PR #32) adds per-client least privilege. It needs a G1-H restart and, for a knowledge
   client, A2 under G5.
6. Token refresh by Cominty never observed; a mid-window refresh failure is a stop condition.
7. ~~Stale tool counts and status~~ in `docs/COMINTY_SETUP.md` and `CLAUDE.md`: corrected on PR #32 (`e6cea8d`, and
   `b1b6c9b` for the test count). They now say 11 tools and 2160 passed, 1 skipped. Merged in PR #32.
8. Citation ledger and provenance implemented and verified offline (Phase 2.2, PRs #34–#38), but not active
   operationally (M1 not approved), so there is no session or run citation provenance for live runs.
9. Item 9 (OAuth/MCP/permissions preflight) not implemented.
10. Admin-token strength not verified; consent attempts are limited per request, not globally (review R-6).
11. A tunnel or public endpoint is never assumed absent: its state must be observed and recorded, and any exposure is
    G2 alone.

## 5. Exact next milestone toward a real Cominty agent evaluation

**Milestone 7C-1 "offline-ready":**
- #24 merged ✓.
- PR #32 merged ✓: A1, Task 1.1 and Phase 2.1.
- Citation ledger (1) and provenance-aware verification (2) merged with fixtures ✓ (offline, PRs #34–#38; run
  association 1.3 and reviewer-UI surfacing still open).
- Fresh fixtures (5) hash-locked.
- Preflight (9) extended.
- Offline evaluation (8) green on one commit.
- Owner decisions recorded: D2 ✓ (with D2a and D2b, 2026-11-14), D3 (cost), D5 ✓ and L1–L9 ✓ (ledger design, offline), M1 (not approved), the
  run-association choice (item 1.3) and item 10. Exit criterion: a single commit
SHA for which every offline check is green and gate requests for **G3 and then G4** can be filed. Paid runs (G4) come only after
G1-H → G5 → re-G1 → G2 → G3, including the ADR §5 connection experiment, and only with an explicit G4 approval.

A **G1-H** request does not wait for this milestone. It has its own prerequisites P1–P10
(`docs/PHASE_7C_G1H_SECURITY_GATE.md`). Meeting them approves nothing: G1-H still needs explicit owner approval.
