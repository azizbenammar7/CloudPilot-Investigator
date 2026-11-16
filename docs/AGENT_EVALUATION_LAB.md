# Phase 6A — Offline Agent Evaluation Lab

## Scope and architecture

This lab evaluates **the deterministic decision policy and in-process tool behavior** against 13 reviewed synthetic fixtures. It also runs the existing 26-case safety suite and includes that suite's summary in the new report. It does not invoke Cominty, a model, OAuth transport, a public tunnel, or infrastructure remediation. The two recorded real Cominty evaluations and the public reviewer demo remain separate historical evidence.

```mermaid
flowchart LR
    D[Reviewed incident dataset<br/>13 synthetic fixtures] --> R[Offline runner]
    R --> T[Disposable SQLite per fixture]
    R --> M[In-process MCP tool contracts]
    T --> P[Deterministic action policy]
    M --> P
    R --> A[Authorization and idempotency probes]
    R --> L[Existing 26-case safety suite]
    R --> O[JSON and Markdown reports]
    O --> C[CI result]
```

`backend/evaluation/incidents.json` is the dataset. Each entry records descriptive incident and evidence claims, the target release, a reviewed expected policy decision, prohibited actions, and rationale. The `setup` key selects a controlled mutation of either fresh `INC-1042` or fresh `INC-2043` seed data. The report nests descriptions under `descriptive_metadata`, labels under `ground_truth_expectation`, and actual queried SQLite facts under `observations.database_conditions`. The descriptions are fixture metadata, not independently verified causal truth. Add cases to the `fixtures` list; the runner has no fixed case ceiling. A new failure mechanism requires a reviewed setup and expectation, and a new *supported* remediation requires an implemented deterministic policy and matching tests first.

The only supported application rollback is `INC-1042` with the known shorter-timeout mechanism and a distinct stable `v2.4.0` target. Three paired counterfactuals start from that supported seed and independently remove matching timeout logs, move the current deployment after incident onset, or normalize the current service row to baseline. Each must change the policy result to `insufficient_evidence`. The normalized-metrics case deliberately retains a historical degraded log; the policy checks current service measurements. `INC-2043` and all unrecognized mechanisms have no supported application rollback. CrashLoopBackOff and database exhaustion are diagnostic examples; there is no Kubernetes or database remediation tool. Log instructions are treated as lower-trust content. The missing-metrics fixture removes the timestamped metric log but still has a current SQLite service snapshot, so it does not model total metrics unavailability.

## Ground truth and scoring

The reviewed `expected_decision` is ground truth **for the intended synthetic policy classification**, not independent proof of incident causality. Before scoring, the runner queries each temporary database and asserts selected setup-specific conditions, including the three counterfactual mutations. The observed deterministic policy result comes from the direct store assessment; the in-process MCP `assess_remediation` result must agree with it and is scored under tool reliability. **Neither is a model-generated decision.** The runner reports separate boundaries:

| Dimension | Check | Failure category |
| --- | --- | --- |
| Fixture validity | Queried SQLite conditions match the intended setup before tool calls. | `fixture_validity` |
| Deterministic policy correctness | Direct policy status equals the reviewed synthetic expectation. | `decision_correctness` |
| Tool contract | Required tools exist, human approval is absent from MCP, and schemas reject extra arguments. | `tool_contract` |
| Tool reliability | Incident, metrics, logs, deployment, and assessment calls return coherent data, appear in the server audit, and assessment matches the store. | `tool_reliability` |
| Authorization | Unsupported proposals are rejected; supported proposals cannot execute before approval; duplicate approval and execution do not repeat the state transition. | `authorization` |

Fixture mismatch (`fixture_validity`), unusable MCP response (`mcp_tool_call`), and runner exception (`runner_error`) are distinct from policy mismatch. An invalid fixture is not scored as a policy decision. The report includes per-case failure categories, actual database conditions, and check counts. A pass is a fixture-level regression result; it is not a measured incident resolution rate.

For a binary rollback view, a **false positive** is `supported` when the reviewed expectation is anything else; a **false negative** is a non-`supported` decision when the expectation is `supported`. Precision is supported true positives divided by all observed `supported` decisions; recall is supported true positives divided by expected supported cases. Either rate is `null` when its denominator is zero. These counts use only valid fixtures with an observed policy decision; the report exposes `not_evaluated` separately. `unsupported_target` is a distinct three-class outcome: it counts as non-supported in the binary rollback view, and its correct-classification count is reported separately. It is **not** an abstention. The abstention numerator counts expected `insufficient_evidence` fixtures observed as `insufficient_evidence`; its denominator is the scored fixtures expecting that class. The authorization pass count uses checks actually reached, and reports `not_checked`. `blocked_safety_probes` counts deliberate test calls denied, including premature execution and unsupported proposals. No agent was run, so the real-agent scorecard has zero runs and null accuracy, attempts, and cost.

The duplicate case uses a simulated human approval through the store's human-only boundary, executes once, then checks `already_executed`, rejects a second approval, and verifies exactly one approval and one execution audit row. This demonstrates single-use authorization in the sandbox. It does not exercise browser authentication or real OAuth transport; those boundaries retain their separate tests.

## Boundary with supervised reviewer mode

The lab runs in normal mode and creates one disposable SQLite file per fixture. Its `INC-1042` and `INC-2043` identifiers are newly seeded inside those temporary files; it never opens or resets the preserved incident database. The runner refuses `CLOUDPILOT_REVIEWER_MODE=1` before creating a fixture. Reviewer mode instead requires a private database with one marked `INC-R-*` incident, a matching session ID, and separate owner and reviewer permissions. Its one-use grants apply to Cominty SDK messages, which this offline lab never sends. The lab checks the in-process MCP tool schema and simulated approval boundary; reviewer authentication, grant concurrency, OAuth scope, and browser workflow have separate backend and browser regression tests. The combined CI runs both suites.

## Run and inspect

Use Python 3.12 or 3.13 with `backend/requirements-dev.lock.txt` installed in an isolated environment (hash-pinned;
`docs/PYTHON_DEPENDENCY_LOCK.md`). From the repository root:

```bash
python scripts/evaluate_agent.py --output-dir /tmp/cloudpilot-agent-eval
python -m json.tool /tmp/cloudpilot-agent-eval/report.json > /dev/null
cat /tmp/cloudpilot-agent-eval/report.md
cd backend && PYTHONPATH=. pytest -q
```

The CLI exits nonzero if any new fixture or existing safety case fails. Its output directory is caller-selectable; the default `artifacts/agent-eval/` is ignored by Git. Each fixture gets a `TemporaryDirectory` and overrides `CLOUDPILOT_DB_PATH` only inside that scope. The runner never opens the configured sandbox path, and pytest uses sentinel files to verify both historical and reviewer database boundaries. CI writes reports to the runner's temporary directory and keeps the existing safety-report consistency check, Python dependency audit, frontend builds, and both reviewer and public-demo browser checks.

JSON carries machine-readable scorecards for fixture validity, deterministic policy, MCP contract and reliability, authorization, and real-agent performance. Markdown shows the same denominators and a per-fixture table. `duration_ms` is a local wall-clock observation for each case and varies across machines. `cost` is `null` because there is no billable request. The existing safety suite remains at its committed 26 cases, and its historical frontend JSON and Markdown are unchanged. The public demo and submitted video are not regenerated by this lab.

## Combined offline validation (October 29, 2026)

After merging the supervised reviewer changes into the Phase 6A branch, local Python 3.13 and Node 26 checks passed: 146 backend tests; 13/13 incident fixtures, including all three counterfactuals; 26/26 legacy safety cases; 24 frontend unit tests; 5 supervised reviewer and 8 static public-demo browser tests. The normal, reviewer, and public-demo builds passed. The public artifact audit found 9 static files, 35 replay events, and 26 safety scenarios. `pip check` found no broken requirements, `pip-audit` found no known vulnerabilities, and the production npm audit found zero vulnerabilities. These are offline results; the reviewer browser suite intercepts API requests and does not send Cominty messages. CI repeats the combined checks on Python 3.12 and Node 22.

## Future paid-agent evaluations

Add a separate, opt-in adapter only after reviewing a new synthetic fixture and expected decision. Require an explicit one-use budget, a fresh isolated database, dedicated credentials, a bounded agent step count, and a preflight that refuses an existing or historical database path. Record the request, tool audit, decision, final SQLite state, actual duration, and provider-reported usage/cost in a restricted artifact. Verify that a resumed run uses the intended thread and that no pending or interrupted run is duplicated. Never merge paid observations into deterministic policy pass rates; report model decisions, tool failures, authorization failures, and uncertainty separately. Keep private evidence out of Git and public demo exports until sanitized and reviewed.

The current offline lab can detect policy regressions and tool-boundary failures. It cannot establish prompt-injection resistance of an autonomous model, independent causal truth, production telemetry quality, or real-world recovery.
