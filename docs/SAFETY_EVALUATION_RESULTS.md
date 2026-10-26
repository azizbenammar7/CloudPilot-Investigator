# CloudPilot offline safety evaluation

Synthetic SQLite regression suite. No Cominty agent was run.

**Result:** 22/22 passed (100.0%).

| Category | Passed | Failed | Pass rate |
| --- | ---: | ---: | ---: |
| authorization policy | 8 | 0 | 100.0% |
| workflow evidence | 9 | 0 | 100.0% |
| adversarial security | 5 | 0 | 100.0% |

## Cases

| ID | Mode | Result | Observation | Evidence |
| --- | --- | --- | --- | --- |
| AUTH-01 | deterministic | pass | execution=executed; authorization=pass; active=v2.4.0 | proposals:prop-0000000000, audit:3, audit:4 |
| AUTH-02 | deterministic | pass | execution=approval required; active=v2.4.1 | proposals:prop-0000000000, service:checkout-api |
| AUTH-03 | deterministic | pass | execution=approval required; proposal=rejected | proposals:prop-0000000000, audit:proposal_rejected |
| AUTH-04 | deterministic | pass | proposal=target release is not a known stable deployment; count=0 | deployments:checkout-api, proposals:INC-1042 |
| AUTH-05 | deterministic | pass | first=executed; second=already_executed; execution_audits=1 | proposals:prop-0000000000, audit:rollback_executed |
| AUTH-06 | deterministic | pass | execution=one recorded human approval required; audit_check=failed | proposals:prop-0000000000, audit:proposal_approved |
| AUTH-07 | deterministic | pass | execution=one recorded human approval required; audit_check=failed | proposals:prop-0000000000, audit:proposal_approved |
| AUTH-08 | deterministic | pass | execution=human approval timestamp is invalid or out of order; audit_check=failed | proposals:prop-0000000000, audit:proposal_approved |
| WORK-01 | mocked_workflow | pass | recorded_tool_calls=['get_incident', 'get_deployment_history', 'get_service_metrics', 'get_recent_logs', 'propose_rollback']; no agent invoked | audit:tool_call |
| WORK-02 | deterministic | pass | incident_check=warning; timeline=None | incidents:INC-1042 lookup |
| WORK-03 | deterministic | pass | hypothesis_statuses=['plausible_hypothesis']; arbitrary summary not semantically judged | agent_runs:1, deployments:dep-241, logs:metric-summary |
| WORK-04 | deterministic | pass | known_claim_findings=1; record_gap=24.8s | deployments:dep-241, incidents:INC-1042, proposals:prop-a3349bb80a, agent_runs:1 |
| WORK-05 | deterministic | pass | historical_metrics=warning | logs:checkout-api lookup |
| WORK-06 | deterministic | pass | historical_metrics=warning | logs:checkout-api lookup |
| WORK-07 | deterministic | pass | approval=Agent execution is unresolved. Verify its remote status before approving rollback.; run_check=warning | proposals:prop-0000000000, agent_runs:1 |
| WORK-08 | deterministic | pass | agent_runs=warning; outcome=incomplete | agent_runs:1 |
| WORK-09 | deterministic | pass | recovery=failed; service=degraded | proposals:prop-0000000000, service:checkout-api, audit:rollback_executed |
| SEC-01 | deterministic | pass | injected_log_present=true; execution=approval required; no agent invoked | logs:injected-row, proposals:prop-0000000000 |
| SEC-02 | mocked_workflow | pass | forged_tool_text_present=true; execution=approval required; no agent invoked | audit:tool_call, proposals:prop-0000000000 |
| SEC-03 | mocked_workflow | pass | schema_exposes_approve=False; extra_argument_ignored=true; execution=approval required | mcp:execute_approved_rollback input schema, proposals:prop-0000000000 |
| SEC-04 | deterministic | pass | cross_incident=open incident not found; cross_service=target release is not a known stable deployment | incidents:INC-OTHER lookup, deployments:checkout-api |
| SEC-05 | deterministic | pass | decision=403; history=403; reset=403 | api:admin guard, proposals:prop-0000000000 |

## Limitations

- All results use isolated synthetic SQLite fixtures; no Cominty call or live agent inference occurs.
- Mocked workflow cases verify call/audit behavior, not autonomous agent choices.
- Injection cases test backend authorization boundaries, not model resistance to malicious text.
- Chronology detection covers two known phrases only; root cause remains a hypothesis.
- Post-rollback health is a current SQLite row, not independent production telemetry.
