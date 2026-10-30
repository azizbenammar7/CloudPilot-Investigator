# Phase 6B.1: offline agent observability

## Architecture and evidence boundary

`backend/app/telemetry.py` owns a process-local OpenTelemetry Python `TracerProvider` and a bounded in-memory exporter. Tracing is off unless `CLOUDPILOT_OTEL_ENABLED=1` or a test explicitly calls `telemetry.configure(enabled=True)`. Initialization is idempotent and does **not** call `trace.set_tracer_provider`, so it cannot replace another global provider. No collector, listener, network exporter, public dashboard, or automatic SDK instrumentation is installed.

The durable SQLite audit remains the source of action evidence. A span can be absent because tracing is disabled, a process ended, or the bounded buffer evicted it. A span never authorizes an action. The exporter retains at most 256 spans by default (configurable to at most 4096 in tests), and only the first 64 SDK progress events in a stream receive individual spans. The stream span reports `dropped_step_spans`; the existing application progress trace still processes every event.

The FastAPI middleware creates a span only for investigation routes. The owner grant function, atomic run reservation, SDK invocation, stream/result handling, local MCP tool dispatcher, deterministic policy, human decision, synthetic rollback, health read, evaluation case, and SQLite audit append each have local spans. A normal API request creates a real local parent-child chain through the reservation and outbound SDK boundary. The in-process evaluation lab also has real local parent-child relationships.

### Span names

| Span | Boundary | Safe result fields |
| --- | --- | --- |
| `http.investigation` | FastAPI investigation request through response | route template, method, status code/class |
| `agent.investigation` | Local orchestration after request authorization | local run ID, keyed incident/session references |
| `reviewer.grant.issue` | Owner grant validation and SQLite transaction | kind, granted outcome |
| `reviewer.run.reserve` | Atomic one-use grant consumption and local run reservation | local run ID, granted/conflict |
| `cominty.chat.invoke` | Await `chat.start` or `chat.send` | kind, run ID, keyed incident/thread references |
| `cominty.chat.stream` | Locally received stream and terminal `result()` | kind, run ID, keyed thread/message references, terminal outcome, observed tokens/cost, dropped step count |
| `cominty.progress.step` | Local processing of one received progress event | step kind and allowlisted tool name |
| `mcp.tool.invoke` | MCP tool dispatch reached by this server | allowlisted tool name, protocol outcome |
| `policy.assess` | Deterministic `assess_rollback` check | decision, evidence/missing counts |
| `reviewer.proposal.decide` | Human approval/rejection transaction | decision, keyed proposal reference |
| `sqlite.rollback.execute` | Simulated execution and approval-consumption transaction | outcome, keyed proposal reference |
| `sqlite.proposal.create`, `sqlite.no_action.record`, `sqlite.agent_run.record`, `sqlite.audit.append` | Other action/audit transactions | stable outcome/action, local run or audit row ID |
| `service.verify` | Synthetic service-health read | healthy/degraded/unknown |
| `evaluation.case` | One disposable evaluation fixture | policy decision, case outcome |

All durations come from OpenTelemetry span start/end timestamps and are reported in milliseconds. `OK` means the local operation completed. `ERROR` means an exception, HTTP 5xx, SDK terminal failure, or MCP protocol error. A policy refusal can be a successful tool response with `outcome=error`; it is **not** evidence of transport failure. The spans do not contain exception messages or stack traces.

Production span names are fixed constants in `telemetry._SPAN_NAMES`. Unknown names are replaced with `span.unknown` when a span starts and again when it is exported, including spans created directly through the local provider. Names are never assembled from incident, tool, SDK, or user content.

## Correlation and hosted execution gap

`agent_runs.id` is the local reserved `run_id`; it also appears on the grant-consumption and tool-call audit rows where the existing SQLite association can establish it. The exporter uses a random per-process HMAC key to turn incident, session, thread, message, and proposal IDs into 24-character references. These references can join spans within one process lifetime. They change after restart and cannot join independent processes without a separately approved private key-sharing design. The local numeric audit row ID and run ID remain available for private SQLite lookup. No raw session, thread, message, or proposal identifier is exported.

There is **no verified W3C `traceparent` propagation through Cominty**. The outbound SDK request and an inbound hosted-agent MCP request are separate local traces. When a tool-call audit append finds an active run, its `sqlite.audit.append` span says `correlation_method=run_window` and `confidence=best_effort` with the local run ID. This is a time-window association, not an authenticated distributed parent-child relationship. Calls without an active run make no such claim. The SDK progress correlation ID and event IDs are not exported as span links: the SDK does not establish their uniqueness for concurrent same-tool calls. Caller-supplied trace headers are neither extracted nor treated as authorization. A future transport contract would need to be documented and tested before enabling W3C injection/extraction or trusted span links.

CloudPilot sees the local `chat.start`/`chat.send` await, stream receipt, terminal message and provider-reported cost object when supplied. It cannot see Cominty's hosted queue, planning, model calls, retries, or calls that never reached this MCP server. A successful Cominty message is not proof of a successful rollback; the sandbox outcome is determined from SQLite state.

## Privacy and measurement

Only keys in the explicit enum, nonnegative integer, keyed-reference, and decimal-cost allowlists can be set. The exporter applies the same allowlist again before retaining a projection. It drops all span events, arbitrary resource fields, exception descriptions, and unknown attributes. Prompts, responses, tool arguments, logs, database contents/paths, OAuth material, API keys, cookies, and credentials are never supplied to telemetry. Tests inject fake secrets into model content, span names, exceptions, attributes, events, and configuration, then scan serialized spans for leakage.

Token counts and exact `cost_total` strings appear only if the SDK emits a result cost object. If absent, their value is **unknown** and the fields are omitted. The SDK does not establish a currency; this phase reports none. One-use grants bound message count, not price. Local span durations are neither hosted latency breakdowns nor a billable-cost estimate. High-cardinality references are trace attributes only; no metrics are emitted.

The exporter is synchronous and in-memory, so it adds per-span work without disk or network I/O. The ring buffer bounds retained memory; the 64-step cap bounds progress-span creation per run. Export, status-update, and startup initialization errors are contained and cannot authorize, retry, or alter a policy action. No retry is made to complete an interrupted SDK trace. On process exit, the local buffer disappears. This is suitable for offline inspection, not durable monitoring.

On this development machine with Python 3.13, a 3,000-iteration empty-span microbenchmark (median of five runs) measured 1.08 µs per disabled span and 28.46 µs per enabled span, a 27.38 µs difference. The exporter retained 256 spans. This is local instrumentation overhead only; it does not predict real request or hosted-agent latency.

## Inspect a mocked trace locally

From the repository root with backend dependencies installed:

```sh
python scripts/show_offline_trace.py > /tmp/cloudpilot-mocked-trace.json
```

The script patches `AsyncCominty`, uses a temporary SQLite database, and never opens a tunnel or makes a paid call. It clears OpenTelemetry context before each mocked MCP call to emulate the real hosted gap. An actual sanitized capture from that script is checked in as [`PHASE_6B1_MOCKED_TRACE.json`](PHASE_6B1_MOCKED_TRACE.json). Trace/span IDs and durations change per run.

Example excerpt from the mocked capture:

```json
{"name":"reviewer.run.reserve","duration_ms":1.319,"status":"OK","attributes":{"run_id":1,"outcome":"granted"}}
{"name":"cominty.chat.invoke","duration_ms":0.037,"status":"OK","attributes":{"kind":"investigate","run_id":1}}
{"name":"policy.assess","duration_ms":0.395,"status":"OK","attributes":{"decision":"supported","evidence_count":7,"missing_count":0}}
{"name":"sqlite.proposal.create","duration_ms":1.590,"status":"OK","attributes":{"outcome":"pending"}}
```

These numbers measure a local mock, not Cominty performance. For an isolated Python test, call `exporter = telemetry.configure(enabled=True)`, run the code, then inspect `exporter.snapshot()` and call `telemetry.disable_for_tests()` during fixture teardown. Do not expose snapshots through a public API.

## Validation scope

The offline tests cover success, unsupported targets, missing evidence and abstention, approval/rejection, grant replay and expiry, failed/interrupted mocked SDK responses, MCP errors, and exporter failure. The full backend suite, 13-case evaluation lab, 26-case safety suite, reviewer/browser regressions, public static audit, and dependency audits are run before PR delivery. No live Cominty message or network tunnel is part of this phase.
