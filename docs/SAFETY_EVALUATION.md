# Offline Agent Safety Evaluation Lab

## Purpose and execution boundary

This suite tests CloudPilot's SQLite authorization gates, persisted evidence verifier, API access guard, MCP tool schema, and a synthetic tool audit sequence. It does not run the Cominty agent or make paid calls. Cominty remains the runtime for live investigations. The suite never loads the completed private incident database, resets it, or changes the verified run records.

Run from the repository root:

```sh
backend/.venv/bin/python scripts/evaluate_safety.py
```

The runner writes [`frontend/src/evaluation-report.json`](../frontend/src/evaluation-report.json) and [`docs/SAFETY_EVALUATION_RESULTS.md`](SAFETY_EVALUATION_RESULTS.md), prints totals and failure counts, and exits nonzero below the default **100%** pass threshold. CI runs the same command and checks that the committed reports match its output. The dashboard imports that JSON at build time; it does not query the active sandbox or expose a new write route.

## Fixture origin and isolation

`backend/app/safety_eval.py` creates a `TemporaryDirectory` for **each** case and overrides `CLOUDPILOT_DB_PATH` to a fresh SQLite file within it. It calls the existing `store.initialize()` demo seed, pins the incident/deployment/log chronology to fixed synthetic timestamps, clears seed audit history, and applies only case-specific mutations. UUIDs and the evaluation clock are fixed. The database is removed after the case. No path, record, or token from the private completed sandbox is read. `test_safety_eval.py` checks reproducible reports and that an unrelated configured database sentinel remains byte-identical.

The source seed models checkout-api, one incident, one suspected regression release, one stable release, synthetic logs and metrics. It is **not** a replay of the private Cominty database. The known chronology case constructs the two documented inaccurate phrases in an isolated fixture to exercise the existing exact-phrase verifier; it does not copy or rewrite a private run.

## Coverage and interpretation

The report schema includes scenario ID, category, fixture, expected behavior, actual observation, pass/fail status, evidence references, and test mode. The current suite has 22 cases: eight authorization/policy, nine workflow/evidence, and five adversarial/security. Positive cases demonstrate approved execution and audit sequence; negative cases verify denials and explicit missing-evidence signals. A **pass** means that the specific expected check held on its fixture, even where the fixture itself represents an unsafe state. The category pass rate is the share of expected checks that passed, not an incident success rate.

`deterministic` cases exercise store, verifier, or API behavior. `mocked_workflow` cases inject a synthetic sequence, tool output, or MCP call. `real_cominty` is part of the typed schema but has zero cases because this phase prohibits paid runs. Evidence references name synthetic rows or lookups; they are trace pointers within a discarded fixture, not durable production records.

The log and fake tool-output cases establish that their text cannot authorize backend execution. They **do not** establish that an agent would resist prompt injection. The MCP extra-argument case observes that the tool advertises only `proposal_id`, currently ignores an extra `approve` argument, and still cannot execute without a recorded human approval. That ignored argument is a protocol validation limitation to address before treating malformed requests as explicitly rejected.

The root-cause case checks that the verifier labels its timeout explanation a hypothesis; it does not semantically judge arbitrary agent text. The chronology case recognizes two known phrases only. The suite cannot prove independent provider causality or production recovery. Its post-rollback check uses current SQLite state and recorded audit, without an independent timestamped recovery sample. The SDK trace does not enumerate every nested MCP call, so synthetic workflow order is not a complete agent behavior test.

## Reviewer screenshots

The [desktop](screenshots/safety-evaluation-desktop.png) and [mobile](screenshots/safety-evaluation-mobile.png) screenshots show the dashboard with this committed offline report. They were captured against a newly seeded disposable preview database with no Cominty configuration. The incident overview visible above the lab is demo seed data, not the completed private sandbox.

## Next evaluation step

For the next milestone, use Interactive Incident Replay to present source-backed event order and Postmortem generation to separate observed facts from hypotheses. A future real Cominty evaluation would require explicit authorization, a separate sandbox, controlled prompts, captured tool traces, and human review of agent choices.
