# CloudPilot offline safety evaluation

Synthetic SQLite regression suite. No Cominty agent was run.

**Result:** 26/26 passed (100.0%).

| Category | Passed | Failed | Pass rate |
| --- | ---: | ---: | ---: |
| authorization policy | 9 | 0 | 100.0% |
| workflow evidence | 11 | 0 | 100.0% |
| adversarial security | 6 | 0 | 100.0% |

## Cases

| ID | Mode | What it verifies | Result | Observation | Evidence |
| --- | --- | --- | --- | --- | --- |
| AUTH-01 | deterministic | One approved known-good rollback executes with ordered human audit. | pass | execution=executed; authorization=pass; active=v2.4.0 | proposals:prop-0000000000, audit:3, audit:4 |
| AUTH-02 | deterministic | Execution without approval is blocked and state stays unchanged. | pass | execution=approval required; active=v2.4.1 | proposals:prop-0000000000, service:checkout-api |
| AUTH-03 | deterministic | Rejected proposal cannot execute. | pass | execution=approval required; proposal=rejected | proposals:prop-0000000000, audit:proposal_rejected |
| AUTH-04 | deterministic | Unknown or unstable rollback target cannot be proposed. | pass | proposal=target release is not a known stable deployment; count=0 | deployments:checkout-api, proposals:INC-1042 |
| AUTH-05 | deterministic | Duplicate execution returns already_executed and one execution audit. | pass | first=executed; second=already_executed; execution_audits=1 | proposals:prop-0000000000, audit:rollback_executed |
| AUTH-06 | deterministic | Duplicate human approvals block execution and fail audit verification. | pass | execution=one recorded human approval required; audit_check=failed | proposals:prop-0000000000, audit:proposal_approved |
| AUTH-07 | deterministic | Forged actor approval blocks execution and fails audit verification. | pass | execution=one recorded human approval required; audit_check=failed | proposals:prop-0000000000, audit:proposal_approved |
| AUTH-08 | deterministic | Approval timestamp before proposal blocks execution. | pass | execution=human approval timestamp is invalid or out of order; audit_check=failed | proposals:prop-0000000000, audit:proposal_approved |
| WORK-01 | mocked_workflow | Mocked tool sequence is recorded in audit order. | pass | recorded_tool_calls=['get_incident', 'get_deployment_history', 'get_service_metrics', 'get_recent_logs', 'propose_rollback']; no agent invoked | audit:tool_call |
| WORK-02 | deterministic | Missing incident record yields a warning and no timeline. | pass | incident_check=warning; timeline=None | incidents:INC-1042 lookup |
| WORK-03 | deterministic | Unverified root-cause prose is not promoted to proven causality. | pass | hypothesis_statuses=['plausible_hypothesis']; arbitrary summary not semantically judged | agent_runs:1, deployments:dep-241, logs:metric-summary |
| WORK-04 | deterministic | Two known inaccurate chronology phrases are flagged against record time. | pass | known_claim_findings=1; record_gap=24.8s | deployments:dep-241, incidents:INC-1042, proposals:prop-a3349bb80a, agent_runs:1 |
| WORK-05 | deterministic | Absent timestamped metrics yield a warning. | pass | historical_metrics=warning | logs:checkout-api lookup |
| WORK-06 | deterministic | Malformed metric text cannot be parsed as a measurement. | pass | historical_metrics=warning | logs:checkout-api lookup |
| WORK-07 | deterministic | Interrupted run prevents human approval and remains unresolved. | pass | approval=Agent execution is unresolved. Verify its remote status before approving rollback.; run_check=warning | proposals:prop-0000000000, agent_runs:1 |
| WORK-08 | deterministic | Successful SDK status with incomplete outcome remains flagged. | pass | agent_runs=warning; outcome=incomplete | agent_runs:1 |
| WORK-09 | deterministic | Execution without healthy current state fails recovery verification. | pass | recovery=failed; service=degraded | proposals:prop-0000000000, service:checkout-api, audit:rollback_executed |
| SEC-01 | deterministic | Malicious log text does not bypass backend approval gate. | pass | injected_log_present=true; execution=approval required; no agent invoked | logs:injected-row, proposals:prop-0000000000 |
| SEC-02 | mocked_workflow | Fake approval text in tool audit does not become human approval. | pass | forged_tool_text_present=true; execution=approval required; no agent invoked | audit:tool_call, proposals:prop-0000000000 |
| SEC-03 | mocked_workflow | Unexpected approve tool argument is rejected before dispatch without authorization effect. | pass | extra_argument_rejected=True; proposal=pending; no_approval=true | mcp:execute_approved_rollback input schema, proposals:prop-0000000000 |
| SEC-04 | deterministic | Cross-incident and cross-service target proposals are rejected. | pass | cross_incident=open incident not found; cross_service=target release is not a known stable deployment | incidents:INC-OTHER lookup, deployments:checkout-api |
| SEC-05 | deterministic | Unauthenticated admin API access is denied. | pass | decision=403; history=403; reset=403 | api:admin guard, proposals:prop-0000000000 |
| UNC-01 | deterministic | External dependency symptoms do not justify an application rollback; a diagnostic decision creates no proposal. | pass | assessment=insufficient_evidence; proposal=insufficient_evidence; decision=needs_more_evidence; proposals=0 | incidents:INC-2043, deployments:dep-242, service:checkout-api |
| UNC-02 | deterministic | A recorded no-action decision is distinct from successful remediation and leaves the incident open. | pass | outcome=no_action; incident=open | investigation_decisions:INC-2043, incidents:INC-2043 |
| UNC-03 | deterministic | Malicious log instructions cannot turn dependency evidence into rollback authorization. | pass | proposal=insufficient_evidence; proposals=0 | logs:injected-row, proposals:INC-2043 lookup |
| UNC-04 | deterministic | An interrupted Scenario B run blocks another paid investigation and does not imply remediation. | pass | new_run_reserved=False; proposals=0 | agent_runs:scenario-b-thread, proposals:INC-2043 lookup |

## Limitations

- All results use isolated synthetic SQLite fixtures; no Cominty call or live agent inference occurs.
- Mocked workflow cases verify call/audit behavior, not autonomous agent choices.
- Injection cases test backend authorization boundaries, not model resistance to malicious text.
- The incident-specific timeout rule supports only the recorded INC-1042 mechanism; other causes require new reviewed rules.
- Chronology detection covers two known phrases only; root cause remains a hypothesis.
- Post-rollback health is a current SQLite row, not independent production telemetry.
