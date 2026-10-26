# Phase 4A — Evidence Intelligence

`GET /api/evidence` is a read-only verification view over the active SQLite sandbox. It makes no Cominty request and does not update proposals, audit rows, or agent runs. It returns structured checks with `pass`, `warning`, or `failed` status and explicit table/row/field sources. The React Evidence & Safety panel renders those checks beside the existing incident and agent views.

## Checks and provenance

| Question | Deterministic evidence |
| --- | --- |
| How long after deployment did the incident begin? | Latest deployment at or before `incidents.started_at`; subtract its `deployments.deployed_at` timestamp. The preserved incident is 24.8 seconds. |
| What changed in service health? | A timestamped `logs` row in the existing metric-summary format supplies the historical degraded sample and reported 24-hour baseline; the verifier compares both values. The current `service` row supplies a current snapshot. The UI says explicitly when execution is recorded but no immediate post-execution sample exists. |
| Is the target known good? | The latest pre-incident `deployments` row marked `is_stable=1` is compared with each proposal target. The marker is recorded sandbox metadata, not proof from a production release system. |
| Was remediation authorized? | A `human-reviewer` `proposal_approved` audit row for the proposal must precede every matching `rollback_executed` audit row. Proposal state, duplicate/conflicting decisions, unmatched audit rows, executed target, and current release are cross-checked. |
| Did the agent finish? | All `agent_runs` status/outcome pairs are inspected. `running` and `interrupted` remain unresolved; successful runs with `incomplete`, `needs_input`, or no outcome are flagged. A rollback outcome without execution audit fails. |
| Do incident and service state agree? | A resolved incident and healthy service require a matching rollback execution audit; an open degraded incident cannot claim one. Contradictions fail. |

The API never trusts `agent_runs.summary` or `proposals.reason` for verified operational facts or permissions. It checks only the two known chronology phrases in the preserved run and proposal, and emits a **documented review finding** when both phrases and the 24.8-second record calculation are present. Its sources point to those rows. This is not general natural-language contradiction detection.

The backend write path still requires the authenticated human decision route. Before execution it also rechecks that exactly one human approval audit exists, its timestamp is ordered, and the target deployment is still marked stable for the incident service. The proposal transition and service update remain atomic; a duplicate execution returns `already_executed`.

If timestamps, stable deployment metadata, or the historical metric log are absent, the result reports missing evidence. The historical metric parser deliberately recognizes only the sandbox’s recorded summary format; it does not infer values from arbitrary prose. The root-cause claim remains a plausible hypothesis because the sandbox has no code diff or independent provider status. All values describe a simulated SQLite service, not a production cloud.

## Validation and reviewer images

- Backend: `PYTHONPATH=. .venv/bin/pytest -q` — 96 passed on the feature branch.
- Frontend: `npm test` — 12 passed; `npm run build` — passed.
- Dependency check: `npm audit --omit=dev --audit-level=high` — zero reported vulnerabilities. No Python vulnerability scanner is installed in this workspace.
- Python environment check: `uv pip check --python .venv/bin/python` — 46 installed packages compatible. This is a dependency consistency check, not a vulnerability scan.
- A disposable SQLite reconstruction from the committed sanitized export returned 24.8 seconds, one documented timing finding, and no failed checks. Its generated deployment and log row IDs are reconstruction IDs, not original database IDs. The private completed database was not opened or modified.
- Visual review: [verification overview](screenshots/evidence-safety-overview.png), [metrics and checks](screenshots/evidence-safety-metrics.png), and [discrepancy and uncertainty](screenshots/evidence-safety-discrepancy.png). These screenshots show the disposable reconstruction at a narrow browser width.
