# Phase 6B.2 — Local Agent Trace Explorer

## Design review against merged Phase 6B.1

The uncommitted `docs/PHASE_6B2_LOCAL_CORRELATION_PROPOSAL.md` in the original checkout was reviewed against commit `bb329d3` (merged PR #14). It remains untouched in that checkout. The proposal correctly separates the outbound SDK and inbound MCP traces, treats the MCP `run_id` as a run-window hint, and rejects undocumented SDK progress IDs as join keys. The implementation adds a stricter selected-database check before accepting numeric audit IDs. The proposed relative waterfall required new timing fields; Phase 6B.1 exported duration only.

| Evidence | Directly observed | Limit |
| --- | --- | --- |
| OpenTelemetry span | Safe name, local trace/span/parent IDs, status, measured duration and local relative offsets | The bounded buffer can evict spans; a missing span proves nothing. |
| Local SDK boundary | Run ID, invoke/stream span, locally received progress, terminal status, optional provider tokens/cost | Hosted queue, model, retry and internal tool timing are unavailable. |
| Inbound MCP boundary | Tool dispatcher span and allowlisted tool name; child audit append when captured | No verified W3C context crosses Cominty. The SDK progress event ID is not a tool-call key. |
| SQLite | Reserved run row, audit row ID/action, proposal status, approval/execution action | Ordinary historical audit tables do not persist `run_id`; reviewer tables may. Raw detail, principal, text and paths stay private. |
| Deterministic policy | Decision and evidence/missing counts on `policy.assess` | Counts do not replace the underlying evidence review. |

The proposal's optional JSON export is implemented only as a checked-in **sanitized sample** and as explicit in-memory projection. The explorer never downloads a database or serves raw spans. No production or historical database migration was added.

## Architecture and correlation rules

```mermaid
flowchart LR
  API[Local FastAPI request] --> SDK[SDK invoke and stream]
  SDK -. hosted visibility gap .-> MCP[Inbound MCP tool call]
  MCP --> AUDIT[SQLite audit append]
  MCP --> POLICY[Deterministic policy]
  REVIEW[Human decision] --> AUDIT
  AUDIT --> PROJECTION[Allowlisted projection]
  SDK --> PROJECTION
  PROJECTION --> UI[Loopback explorer]
```

`backend/app/telemetry.py` records `start_offset_ms`, `end_offset_ms` and `duration_ms` from actual OpenTelemetry span timestamps. Offsets are relative to a per-exporter origin, and `clock_domain` is a random per-exporter marker. No wall-clock timestamp is exported. Invalid or missing timestamps become `null`. The viewer draws a bar only when every span in that lane has valid offsets in one clock domain; otherwise it displays durations without temporal positions. SDK and MCP lanes never share a waterfall, even in the single-process mock.

`backend/app/trace_correlation.py` reads an explicitly selected SQLite database with `mode=ro` and `query_only=ON`, then emits only allowlisted fields. Reviewer databases require an exact single-session marker and filter run rows by that session. The module never invokes `store.initialize()` or reads arbitrary records into the output.

### Sanitized schema

The exporter snapshot has fixed span keys: `name`, `trace_id`, `span_id`, `parent_span_id`, `duration_ms`, `start_offset_ms`, `end_offset_ms`, `clock_domain`, `status` and `attributes`. The three timing values are milliseconds or `null`; `clock_domain` is an ephemeral random marker. Absolute span timestamps, span events, resource attributes and exception descriptions are absent. The final `schema_version: 1` projection has `runs`, `spans`, `audit_events`, `proposals`, `summary` and `limits`; each span adds an allowlisted lane and typed association records. An absent value stays absent or `null`, never zero by default. The [sample JSON](PHASE_6B2_SANITIZED_TRACE.json) is an inspectable example of this contract.

Association labels mean:

1. **Verified local parent-child:** both spans are present with the same trace ID and an exact parent span ID. An MCP tool span can also identify its descendant `sqlite.audit.append` span and exact audit row ID, after checking the selected database reference and safe tool name.
2. **Verified application-level identity:** an SDK span's local run ID and process-keyed database reference match the selected run row, or an audit append span's row ID and database reference match the selected audit row. Proposal decision/execution audit details are matched internally to a proposal row, but the proposal ID is replaced by a local label.
3. **Best-effort run-window association:** the MCP audit code chooses the newest `running` run when a call arrives. That assignment can be carried by a persisted reviewer `run_id` or a same-process audit span. It does not prove which hosted SDK progress event caused the call.
4. **Uncorrelated:** evidence is missing, the tool name differs, or multiple audit appends are candidate descendants. The viewer preserves ambiguity and does not draw an SDK-to-MCP edge.

Matching a tool name, time, or undocumented SDK event ID never upgrades confidence. A saved span snapshot opened in a new process loses the process-local HMAC database reference, so exact SQLite identity joins may be unavailable. An unlinked span remains visible.

Selecting a run retains evidence with a verified or best-effort link to that run and shows evidence without a run link as **uncorrelated to selected run**. Evidence linked to another run is hidden, and an unknown run ID is rejected. A local parent edge alone does not establish which investigation owns a span.

## Local launch

Install the existing backend and frontend dependencies. The demo command makes a disposable SQLite database, mocks the SDK and MCP calls, captures spans in that same process, and never contacts Cominty:

```sh
cd frontend && npm ci && npm run build:explorer
cd ..
python scripts/launch_trace_explorer.py --demo
```

Open the private `http://127.0.0.1:4186/view/...` URL printed by the script. The server binds only `127.0.0.1`, requires that unguessable path, checks the Host header, disables caching and framing, and serves no JSON or database endpoint. Stop it with Ctrl-C. The build is separate from `frontend/demo` and has no deploy step.

For a real local instrumented process, call `build_projection(exporter.snapshot(), private_db_path, session_id=...)` while that exporter and its process-local key still exist, then call `serve(projection)` from `scripts/launch_trace_explorer.py` in the same process. `CLOUDPILOT_OTEL_ENABLED=1` must have been set before the run. Trace capture stays off by default. If an explicitly saved sanitized span JSON is opened later with `--spans-json ... --db ...`, timing still works but same-process identity links can be absent; the viewer must not upgrade them. Never point the CLI at a public database or a historical evidence file just to produce a screenshot.

The sample [sanitized trace](PHASE_6B2_SANITIZED_TRACE.json) contains only the projection. Screenshots use the disposable mock: [desktop](screenshots/phase6b2-explorer-desktop.png) and [mobile](screenshots/phase6b2-explorer-mobile.png).

## Examples and debugging

- A local `cominty.chat.stream` span with run ID 1 and a matching database reference is a verified run-row association. Its duration measures local streaming and result handling, not pure model latency.
- A `mcp.tool.invoke` span for `assess_remediation` with a descendant audit append for audit row 4 has verified **local** call-to-audit identity. Audit row 4's run ID is only a best-effort run-window association. Its child `policy.assess` span reports the deterministic decision and missing-evidence count.
- Two `tool_call` audit appends under one MCP root are ambiguous; the engine reports `ambiguous_audit_rows`. If timing or the audit row ID is absent, the UI uses duration-only or uncorrelated presentation.

To debug a slow investigation, select its run, inspect the request and SDK invoke/stream durations, then inspect MCP tool durations in their own lane. A long SDK invoke indicates time spent waiting at the outbound boundary. A long local MCP tool span points to tool dispatch or local policy/SQLite work. A long stream with short local tool spans leaves hosted model, queue, network and streamed waiting time unresolved. Do not subtract MCP durations from SDK duration across processes: their clocks and causality are not verified.

For a failing tool, find an `ERROR` MCP span or a safe `outcome=error`, inspect its safe tool name, then use its exact child audit row ID in the private SQLite audit to investigate further with authorized tooling. A policy denial may be an `OK` transport span with `outcome=error`; distinguish that from a protocol exception. Never display arbitrary audit detail or exception text in this explorer.

## Security and limits

The viewer is static React text rendering with no `dangerouslySetInnerHTML`. Its snapshot is base64-encoded in the local page; no arbitrary tool payload, model content, raw logs, credentials, session identifiers, private paths or raw database rows are included. The standalone server has no operational API route, external collector, public tunnel, database download or deployment configuration. Exporter failures remain contained by the existing tracing wrapper. The sample is synthetic and makes no claim about live Cominty behavior.

The exporter retains at most 256 spans by default (4096 maximum), and progress spans remain capped at 64 per stream. Process restarts erase in-memory spans and change keyed references. Missing token and cost fields mean **unknown**; the SDK does not specify a currency for its cost total. Reviewer-mode access remains governed by its existing session and grant checks; the explorer's read-only projection cannot authorize a run or remediation.

## Offline validation (30 October 2026)

| Check | Actual result |
| --- | --- |
| Backend pytest | 168 passed |
| Frontend Vitest | 24 passed across 5 files |
| Explorer browser and accessibility | 2 passed; no axe violations |
| Supervised reviewer browser | 5 passed |
| Public demo browser/security | 8 passed |
| Evaluation Lab | 13/13; bundled safety 26/26 |
| Safety Suite | 26/26 (100%) |
| Python dependency check and audit | No broken requirements; no known vulnerabilities |
| Production npm audit | 0 vulnerabilities |
| Public artifact audit | 9 static files, 35 events, 26 scenarios |
| Isolated public builder | 5/5 generated files byte-identical to submitted sources; workspace demo untouched |

The existing frontend, reviewer, demo and explorer builds passed. There is no standalone lint command in this repository. All captures and browser traffic used local mocked data; no paid Cominty execution, public tunnel or deployment was performed.

## Practice

**Exercise 1 — correlation classifier.** Write a Python function that accepts sanitized spans with `trace_id`, `span_id` and `parent_span_id`. Return verified parent edges only when both spans exist in the same trace. Add tests for a missing parent, duplicate span IDs in different traces, and an attempted cross-trace edge.

**Exercise 2 — measured waterfall.** Given spans with `clock_domain`, `start_offset_ms` and `end_offset_ms`, compute per-lane bar positions. Return duration-only rows when any timestamp is missing or domains differ. Test a zero-duration span and two independent domains. Explain why a model latency estimate cannot be obtained by subtracting an MCP span from an SDK stream span.

**Interview questions:**

1. Which records would let you call an SDK-to-MCP link verified rather than inferred, and how would you test propagation through a hosted runtime?
2. A tool audit row has `run_id=7`, but two repeated same-name progress events exist. What confidence label applies, and what must the UI avoid claiming?
3. An agent run's stream span is 12 seconds, while the longest local MCP tool span is 80 ms. What can you measure, what remains unknown, and what would you inspect next?
