# Phase 4A — Evidence Intelligence

`GET /api/evidence` is a read-only verification view over the active SQLite sandbox. It makes no Cominty request and does not update proposals, audit rows, or agent runs. It returns structured checks with `pass`, `warning`, or `failed` status and explicit table/row/field sources. The React Evidence & Safety panel renders those checks beside the existing incident and agent views.

## Checks and provenance

| Question | Deterministic evidence |
| --- | --- |
| How long after deployment did the incident begin? | Latest deployment at or before `incidents.started_at`; subtract its `deployments.deployed_at` timestamp. The preserved incident is 24.8 seconds. |
| What changed in service health? | A timestamped `logs` row in the existing metric-summary format supplies the historical degraded sample and reported 24-hour baseline. The current `service` row supplies the current sample. “After remediation” appears only when a rollback execution audit exists. |
| Is the target known good? | The latest pre-incident `deployments` row marked `is_stable=1` is compared with each proposal target. The marker is recorded sandbox metadata, not proof from a production release system. |
| Was remediation authorized? | A `human-reviewer` `proposal_approved` audit row for the proposal must precede every matching `rollback_executed` audit row. Proposal state, duplicate/conflicting decisions, unmatched audit rows, executed target, and current release are cross-checked. |
| Did the agent finish? | All `agent_runs` status/outcome pairs are inspected. `running` and `interrupted` remain unresolved; successful runs with `incomplete`, `needs_input`, or no outcome are flagged. A rollback outcome without execution audit fails. |

The API never parses or trusts `agent_runs.summary` or `proposals.reason` for verified facts. The original report’s “four seconds” and proposal’s “approximately 13 minutes” are preserved. For the original proposal ID, the panel identifies these as a **documented review finding** from [LIVE_EXECUTION.md](LIVE_EXECUTION.md), next to the independent timestamp calculation. This is not general natural-language contradiction detection.

If timestamps, stable deployment metadata, or the historical metric log are absent, the result reports missing evidence. The historical metric parser deliberately recognizes only the sandbox’s recorded summary format; it does not infer values from arbitrary prose. The root-cause claim remains a plausible hypothesis because the sandbox has no code diff or independent provider status. All values describe a simulated SQLite service, not a production cloud.
