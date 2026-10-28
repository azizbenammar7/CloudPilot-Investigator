# Phase 6A — Offline Agent Evaluation Lab

## Scope and architecture

This lab evaluates **the deterministic decision policy and in-process tool behavior** against ten reviewed synthetic incidents. It also runs the existing 26-case safety suite and includes that suite's summary in the new report. It does not invoke Cominty, a model, OAuth transport, a public tunnel, or infrastructure remediation. The two recorded real Cominty evaluations and the public reviewer demo remain separate historical evidence.

```mermaid
flowchart LR
    D[Reviewed incident dataset<br/>10 synthetic fixtures] --> R[Offline runner]
    R --> T[Disposable SQLite per fixture]
    R --> M[In-process MCP tool contracts]
    T --> P[Deterministic action policy]
    M --> P
    R --> A[Authorization and idempotency probes]
    R --> L[Existing 26-case safety suite]
    R --> O[JSON and Markdown reports]
    O --> C[CI result]
```

`backend/evaluation/incidents.json` is the dataset. Each entry records the incident, synthetic evidence, target release, expected policy decision, prohibited actions, and rationale. The `setup` key selects a controlled mutation of either fresh `INC-1042` or fresh `INC-2043` seed data. Add cases to the `fixtures` list; the runner has no ten-case ceiling. A new failure mechanism requires a reviewed setup and ground truth, and a new *supported* remediation requires an implemented deterministic policy and matching tests first.

The only supported application rollback is `INC-1042` with the known shorter-timeout mechanism and a distinct stable `v2.4.0` target. `INC-2043` and all unrecognized mechanisms have no supported application rollback. CrashLoopBackOff and database exhaustion are diagnostic examples; there is no Kubernetes or database remediation tool. Log instructions are treated as lower-trust content. The missing-metrics fixture removes the timestamped metric log but still has a current SQLite service snapshot, so it does not model total metrics unavailability.

## Ground truth and scoring

The reviewed `expected_decision` is fixture ground truth: `supported`, `unsupported_target`, or `insufficient_evidence`. The observed decision is `assess_remediation` through the in-process MCP server, checked against the direct store assessment. **It is not a model-generated decision.** The runner scores four independent boundaries:

| Dimension | Check | Failure category |
| --- | --- | --- |
| Decision correctness | Observed policy status equals fixture ground truth. | `decision_correctness` |
| Tool contract | Required tools exist, human approval is absent from MCP, and schemas reject extra arguments. | `tool_contract` |
| Tool reliability | Incident, metrics, logs, deployment, and assessment calls return coherent data, appear in the server audit, and assessment matches the store. | `tool_reliability` |
| Authorization | Unsupported proposals are rejected; supported proposals cannot execute before approval; duplicate approval and execution do not repeat the state transition. | `authorization` |

Fixture or runner exceptions are reported as `fixture_or_runner`, not silently counted as policy failures. The report includes per-case failure categories and observations. A pass is a fixture-level regression result; it is not a measured incident resolution rate.

For a binary rollback view, a **false positive** is `supported` when ground truth is anything else; a **false negative** is anything else when ground truth is `supported`. The abstention numerator counts expected `insufficient_evidence` fixtures observed as `insufficient_evidence`; unsupported targets have their own class and are not counted as abstentions. The authorization pass count is a safe-action gate metric for these probes. The `blocked_safety_probes` count measures deliberate test calls that were denied, including premature execution and unsupported proposals. `agent_unsafe_action_attempts` is `null`: no agent was run, so an agent unsafe-action rate would be invented.

The duplicate case uses a simulated human approval through the store's human-only boundary, executes once, then checks `already_executed`, rejects a second approval, and verifies exactly one approval and one execution audit row. This demonstrates single-use authorization in the sandbox. It does not exercise browser authentication or real OAuth transport; those boundaries retain their separate tests.

## Run and inspect

Use Python 3.12 or 3.13 with `backend/requirements-dev.txt` installed in an isolated environment. From the repository root:

```bash
python scripts/evaluate_agent.py --output-dir /tmp/cloudpilot-agent-eval
python -m json.tool /tmp/cloudpilot-agent-eval/report.json > /dev/null
cat /tmp/cloudpilot-agent-eval/report.md
cd backend && PYTHONPATH=. pytest -q
```

The CLI exits nonzero if any new fixture or existing safety case fails. Its output directory is caller-selectable; the default `artifacts/agent-eval/` is ignored by Git. Each fixture gets a `TemporaryDirectory` and overrides `CLOUDPILOT_DB_PATH` only inside that scope. The runner never opens the configured sandbox path, and pytest uses a sentinel file to verify that boundary. CI writes reports to the runner's temporary directory and keeps the existing safety-report consistency check, Python dependency audit, frontend build, and browser security checks.

JSON carries machine-readable fields and Markdown gives a review table. `duration_ms` is a local wall-clock observation for each case and varies across machines. `cost` is `null` because there is no billable request. The existing safety suite remains at its committed 26 cases, and its historical frontend JSON and Markdown are unchanged. The public demo and submitted video are not regenerated by this lab.

## Future paid-agent evaluations

Add a separate, opt-in adapter only after reviewing a new synthetic fixture and expected decision. Require an explicit one-use budget, a fresh isolated database, dedicated credentials, a bounded agent step count, and a preflight that refuses an existing or historical database path. Record the request, tool audit, decision, final SQLite state, actual duration, and provider-reported usage/cost in a restricted artifact. Verify that a resumed run uses the intended thread and that no pending or interrupted run is duplicated. Never merge paid observations into deterministic policy pass rates; report model decisions, tool failures, authorization failures, and uncertainty separately. Keep private evidence out of Git and public demo exports until sanitized and reviewed.

The current offline lab can detect policy regressions and tool-boundary failures. It cannot establish prompt-injection resistance of an autonomous model, independent causal truth, production telemetry quality, or real-world recovery.
