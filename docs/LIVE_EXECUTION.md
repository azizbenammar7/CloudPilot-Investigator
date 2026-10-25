# Verified Cominty execution — October 25, 2026

This is a reviewer-oriented account of the first complete CloudPilot Investigator run. It combines a **read-only SQLite backup** of the completed simulated sandbox, the persisted Cominty SDK run records, the MCP audit sequence, and screenshots captured from the React dashboard. The [sanitized machine-readable export](evidence/live-execution.json) contains the detailed records; the private database backup and OAuth storage are not in Git.

## Snapshot and provenance

The completed database was copied with SQLite's backup API before documentation work. The backup passed `PRAGMA integrity_check` (`ok`), has SHA-256 `2729a3991604421474d8e8b80f89c16a3dfabcb38c1e619f3390f90edac5be54`, and is stored outside the repository with read-only owner permissions. Before and after the copy, the source and backup agreed on the following record counts: 1 incident, 1 service, 2 deployments, 6 logs, 1 proposal, 2 agent runs, and 17 audit rows. The export was generated from that backup. It omits OAuth client/session/RPC identifiers, tokens, local paths, and a synthetic request identifier from logs. The five [screenshots](evidence/screenshots/) were visually checked for visible secrets and copied with their original image bytes; no screenshot contains the Cominty account or credits page.

## Observed sequence

| UTC time / audit IDs | Verified action |
| --- | --- |
| Oct 23, 17:04:16.080 | `checkout-api` deployment `v2.4.1` with payment gateway timeout reduced to 100 ms. |
| Oct 23, 17:04:40.880 | Incident `INC-1042` began. The deployment preceded incident start by **24.8 seconds**. |
| Oct 25, 15:42:37–15:43:01 / 9–17 | `chat.start` investigation ran successfully. MCP audit records `get_incident`, `get_deployment_history`, `get_service_metrics`, `get_recent_logs`, `get_rollback_proposals`, and `propose_rollback`. Proposal `prop-a3349bb80a` was created for `v2.4.0`. Backend outcome: `proposal_pending`. |
| Oct 25, 15:52:53 / 18 | Exactly one `proposal_approved` event by `human-reviewer`, through the authenticated dashboard. |
| Oct 25, 15:57:26–15:57:46 / 19–24 | One `chat.send` continuation succeeded on the same thread. MCP audit records `get_rollback_proposals`, `execute_approved_rollback`, then `verify_service_health`; exactly one `rollback_executed` event follows execution. Backend outcome: `rollback_executed`. |

The two persisted runs share thread `26069855-0817-4ca1-8eda-600ab4998008` and have distinct message IDs (`3998223e-bf5a-4eb0-8a98-cf3222ecc650`, `835b61b4-1eeb-4cac-b210-e12d2c737389`). Both are `success`; none is running or interrupted. The final database has proposal `executed`, incident `resolved`, and `checkout-api` on `v2.4.0`, `healthy`, with 0.3% errors and 720 ms P95 latency. Those are simulated service values, not measurements from a production deployment.

The SDK trace reports a successful parent agent/tool step, but does not enumerate all nested MCP calls. The detailed call sequence above comes from the authenticated MCP audit, correlated with the persisted run windows. The screenshots show the application's rendering of the recorded state, while the SQLite snapshot provides the independent state check.

## Interpretation and accuracy

**Verified facts:** The deployment time, incident time, synthetic telemetry, proposal target and state, one human approval, one MCP rollback execution, two successful Cominty messages in one thread, and recovered sandbox state are present in persisted records.

**Agent conclusion:** The agent linked the `v2.4.1` timeout reduction to the checkout failures and recommended returning to known-good `v2.4.0`. The observed temporal order, logs, metrics, and recovery after the simulated rollback make this a strong causal hypothesis.

**Unverified hypothesis:** No code diff or independent payment-provider status was retrieved. The record cannot conclusively prove the timeout change caused the incident or that a production rollback would have the same result.

**Original timing errors preserved:** The agent's investigation report says the deployment was four seconds before incident start; its proposal reason says approximately 13 minutes. Both are incorrect. The actual gap is **24.8 seconds**. The original report and proposal reason remain verbatim in the private run records and sanitized export; this note corrects the interpretation without rewriting history.

## Usage and visual evidence

| Run | Input tokens | Cached tokens | Output tokens | SDK `total` cost field |
| --- | ---: | ---: | ---: | ---: |
| Investigation | 63,864 | 38,097 | 3,865 | `0.005609720` |
| Continuation | 83,158 | 51,968 | 2,029 | `0.005506330` |

The SDK cost records have `currency: null`; these values are reported as raw SDK fields, without assigning a currency. The Cominty console displayed three total queries and €14.99 remaining after the continuation, rounded at the UI's precision. No further paid request was made for documentation.

1. [Pending agent proposal](evidence/screenshots/01-proposal-pending.jpg)
2. [Recorded human approval](evidence/screenshots/02-human-approval.jpg)
3. [Continuation trace in the dashboard](evidence/screenshots/03-continuation-trace.jpg)
4. [Agent recovery explanation](evidence/screenshots/04-agent-recovery-report.jpg)
5. [Final recovered dashboard](evidence/screenshots/05-recovered-service.jpg)

These images are evidence from the completed run. The [demo plan](DEMO_PLAN.md) labels them as recorded footage and does not call Cominty again.
