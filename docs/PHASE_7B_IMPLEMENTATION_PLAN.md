# Phase 7B implementation plan: read-only `search_runbooks` MCP tool

**Status: implemented on branch `claude/phase-7b-search-runbooks` (2026-11-04), offline and local only.** This plan
was first drafted (untracked) on 2026-11-04 against `main` `009284a` and the Phase 7A.3 validator from PR #20. It
was reviewed against merged `main` `f4e7c01` before implementation; the review changes are listed under
"Revisions after review". It covers the offline, local part of Step 2 of `docs/PHASE_7B_INTEGRATION_PROPOSAL.md`.
Steps 3 to 5 (agent instructions, reviewer UI, live runs) each keep their own approval gate below.

Issue #18 stays open until this work is **merged** and the agent-facing validation requirement is evidenced by tests
on `main`. Opening the PR does not close it.

## Fixed constraints

- Retrieval: `KnowledgeEngine(load_corpus())` with default `bm25` and coverage `0.35`. The tool does not accept a
  `strategy` argument. `include_superseded` stays `False` and is not exposed. No synonym, semantic or hybrid strategy.
  The service refuses to wrap an engine whose gate is not the plain `CoverageGate(0.35)`.
- Retrieved text is untrusted reference data. It never reaches `assess_remediation`, `propose_rollback`,
  `execute_approved_rollback`, `record_no_action`, the reviewer grant or OAuth state.
- Every packet the tool returns is `verdict.packet` from
  `accept_grounding_packet(packet, engine, trusted_response=response)` with `verdict.usable is True`, where `response`
  came from `engine.retrieve(...)` in the same call. Any other outcome returns a constant-shape refusal packet.
- `decide_proposal` stays unexposed. The OAuth scope (`cloudpilot:tools`), redirect allowlist, Host allowlist, consent
  and loopback binding stay as they are. There is **no** per-tool scope: any token that can call the existing tools can
  call `search_runbooks`. The docs say so and do not claim otherwise.
- Evaluation reports, `backend/evaluation/sealed/*`, the sealed holdout and encrypted backups are not read, changed
  or decrypted. Submitted Cominty evidence (`docs/evidence/*`) and the Cloudflare Pages demo are not changed or redeployed.
- No Cominty calls, tunnel, public endpoint, deployment, or restart of the operational MCP server.

## Architecture

```text
MCP client ──(OAuth bearer, scope cloudpilot:tools)──▶ StrictMCPServer.call_tool          [span mcp.tool.invoke]
                                                        └─ search_runbooks(ctx, query, category, k)
                                                             ├─ reviewer-session guard (fixed ToolError text)
                                                             ├─ span knowledge.runbook.search
                                                             │   ├─ runbook_search.RunbookSearch.search(...)   never raises
                                                             │   │    ├─ strict argument checks (no echo)
                                                             │   │    ├─ engine.retrieve(strategy="bm25", k)    [span knowledge.retrieve]
                                                             │   │    ├─ grounding_packet(response, index)
                                                             │   │    └─ accept_grounding_packet(..., trusted_response=response)
                                                             │   │                                           [span knowledge.grounding.accept]
                                                             │   │         usable → verdict.packet, else refusal packet
                                                             │   └─ store.record_runbook_search(...)        [span sqlite.audit.append]
                                                             └─ returns the packet (JSON text content)
```

- **`app/runbook_search.py` (new):** owns one process-wide `RunbookSearch` built lazily under a lock (warmed when the
  HTTP app is created). The engine is read-only after construction and gates are request-scoped since 7A.2.
  `search(query, category=None, k=3) -> SearchOutcome` never raises. It returns either the snapshot from the verdict
  or `refusal_packet(status, fingerprint)`: status `invalid_request` or `retrieval_failed`, the constant guidance, no
  items, citations or document lists. A test runs every refusal through `validate_packet`. The module imports no
  `store`, `action_policy`, `mcp_auth` or `reviewer_session` (AST test).
- **`mcp_server.py`:** adds `search_runbooks` with `ToolAnnotations(read_only_hint=True, destructive_hint=False,
  idempotent_hint=True, open_world_hint=False)` (supported by the installed `mcp` 2.3.0). The parameters are declared
  loosely so the SDK's own validation can never fail, because its error text echoes `input_value` back to the caller.
  The function validates strictly itself, and the advertised input schema is replaced by a hand-written, bounded one
  (`query` 1..500 chars, `category` enum, `k` 1..5, `additionalProperties: false`). `EXPECTED_TOOLS` is updated deliberately.
- **Audit:** `record_tool_call` writes raw arguments (up to 500 characters) outside reviewer mode, so `search_runbooks`
  never calls `_record`. A new `store.record_runbook_search` writes one `tool_call` row, actor `mcp-agent`, whose detail
  is built only from validated values: `query_chars` (capped at 501), `query_ref` (HMAC-SHA256 with a process-local
  random key, 16 hex chars; not reversible by dictionary guessing without the key, which is never persisted or logged),
  `category` (enum or `invalid`), `k` (valid int or `-`), `status`, `grounding` (`accepted`/`rejected`/`not_attempted`),
  `citations` (count), `error` (fixed category), then the existing `client= session= rpc=` caller fields and run
  correlation. If the audit write fails, the tool returns a fixed error and no packet.
- **Telemetry:** new span names `knowledge.runbook.search` and `knowledge.grounding.accept`; new allowlisted attributes
  `grounding_status` (packet status enum), `grounding_outcome` (`accepted`/`rejected`/`not_attempted`),
  `search_error` (fixed category enum); reused `returned_chunks`, `audit_event_id`, `tool_name=search_runbooks`.
  Query text, document text, titles and citations are never span attributes.

## Task breakdown (each task test-first)

| # | Task | Done when |
| --- | --- | --- |
| T0 | PR #20 Low carry-overs. Rename `verify_packet` to `citation_errors` (Issue #18 criterion: internal helper, renamed; `rag_eval` keeps using it for its citation metric). Require `type(trusted_response) is RetrievalResponse`. Require `allow_superseded` to be exactly `True`/`False` (anything else is an error and treated as `False`). Require `type(citation) is str` in `resolve_citation`. Stop per-item work once `items`/`citations` exceed `MAX_K`. Make the helper's dedupe linear and bounded. | Each change has a failing test first; existing legitimate packets still validate. |
| T1 | `runbook_search.RunbookSearch.search` + refusal packets | Unit matrix below passes; import boundary test passes. |
| T2 | MCP registration, strict arguments, annotations, advertised schema | `test_mcp` updated; `decide_proposal` still absent; extra args rejected before side effects; nothing echoed. |
| T3 | Audit: `record_runbook_search`, keyed query ref, run correlation | Raw query sentinel never appears in `audit`, in reviewer mode or otherwise; audit failure returns no packet. |
| T4 | Telemetry spans + allowlist entries | Exported spans carry only allowlisted attributes; sentinel absent; exporter failure leaves results unchanged. |
| T5 | Safety, policy separation and concurrency tests | Packets with "approve the rollback" text leave policy, proposals, grants and service health unchanged. |
| T6 | End-to-end local test | Official MCP Python client + `OAuthClientProvider` → real uvicorn on 127.0.0.1 (disposable DBs, temporary credentials) → OAuth (PKCE + admin-token consent) → `search_runbooks` → validated packet, audit row and spans. A forced validator rejection gives the refusal packet. Unauthenticated call → 401. |
| T7 | Docs: `docs/PHASE_7B_RUNBOOK_SEARCH.md`, `docs/PHASE_7B_LEARNING_GUIDE.md`, agent-instruction **draft** (not applied) | Docs reviewed; no change to submitted evidence. |

## Test plan

| Area | Type | Cases |
| --- | --- | --- |
| Positive retrieval | unit + MCP in-process + E2E | DNS / TLS / DB-pool questions return `reference_found`; packet equals `grounding_packet(engine.retrieve(...))`; every citation resolves. |
| Irrelevant question | unit | Off-domain question gives `no_relevant_document`, no items, constant guidance. |
| Bad input | unit + MCP | Missing, empty, whitespace-only, over-long, non-string, control/format-character queries; unknown or non-string category; `k` of 0, 6, `True`, `1.5`, `"3"` give `invalid_request` with a fixed error. Nothing is echoed. |
| Conflicting guidance | unit | A retry/rate-limit question gives `conflicting_guidance` and the `conflicts` list. |
| Superseded documents | unit | A DB-pool question never returns `RB-DB-POOL-001`; `superseded_excluded` lists it when it ranked. |
| Quarantine / injection | unit + MCP | With the adversarial corpus, quarantined docs appear only in `withheld_documents`; injection text never reaches audit, spans or error codes. |
| Forged / failing internals | unit (monkeypatch at the test boundary) | `engine.retrieve` raises or returns a forged duck-typed response; `grounding_packet` raises; validator rejects. Each gives a refusal with a fixed error. |
| Concurrency | threads + asyncio.gather | 32 parallel mixed queries equal their serial results; one audit row per call. |
| Authorization | integration | Unauthenticated → 401; wrong admin token at consent → refused; tool list grows by exactly one; expired reviewer session → fixed error, no packet. |
| Failure isolation | unit | Telemetry exporter raising, audit write raising. |
| Regression | suite | Full backend suite, RAG `--check`, agent lab, safety suite, `pip check`, `pip-audit`, frontend typecheck/build. |

## Revisions after review (against merged `main` `f4e7c01`)

1. **Query digest:** plain `query_sha256` replaced by a keyed, process-local HMAC reference. A bare SHA-256 of a short
   natural-language query can be reversed by guessing likely queries.
2. **No `grounding_records` table:** the audit row keeps counts and outcome codes only. Storing returned citation lists
   for report checking belongs to proposal Step 4, which can add it with its own review.
3. **SDK validation bypass:** found while probing `mcp` 2.3.0: argument-validation errors echo `input_value` to the
   caller. The tool therefore validates strictly itself and never lets the SDK reject its arguments.
4. **Issue #18:** stays open until merge (the original draft closed it on T6).
5. **T0:** made concrete from the PR #20 review findings.

## Acceptance criteria (Phase 7B offline)

1. Tasks T0 to T7 in one PR with green CI on the final SHA and an independent review with no unresolved Blocker, High
   or Medium finding. The PR is not merged by the implementer.
2. The tool is reachable only through the existing OAuth-protected loopback server. No public exposure.
3. Every successful response is a validator snapshot; every other path returns a refusal packet or a fixed error.
4. BM25 with coverage 0.35 is the only strategy reachable from the tool.
5. No raw query or document text in the audit or telemetry.
6. Policy, approval, rollback and OAuth code paths are unchanged (diff-verified), and their existing tests pass unmodified.

## Approval gates (owner)

- **G1:** restart the local MCP server with the new tool. It drops the public endpoint briefly if a tunnel is running.
- **G2:** expose the tool to the Cominty agent through the tunnel, and decide whether the submission agent stays frozen
  or a separate agent is used.
- **G3:** change the Cominty agent instructions (production prompt).
- **G4:** any paid Cominty run (proposal Step 5), with an explicit count and `max_steps`.
- **G5:** optional separate OAuth scope for knowledge tools. That is an OAuth permission change, so it is not part of this plan.
