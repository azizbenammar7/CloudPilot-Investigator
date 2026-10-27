# INC-1042 — recorded incident postmortem

**Evidence scope:** Sanitized export of the October 25, 2026 completed Cominty workflow in a simulated SQLite sandbox. Private snapshot fingerprint omitted from this public copy. This report is generated from committed read-only evidence, not a live run.

## Executive summary

checkout-api became degraded after deployment v2.4.1 reduced the payment gateway timeout to 100 ms. A real Cominty Managed Agent investigated with MCP reads, proposed rollback to v2.4.0, and paused for one recorded human approval. A same-thread Cominty continuation then called the MCP rollback and health-verification tools. The final sandbox snapshot records v2.4.0, healthy service, and resolved incident. [deployments:v2.4.1; audit:10–24; agent_runs:1–2; service:checkout-api]

## Incident impact

Recorded simulated telemetry: 38% checkout errors and 4,800 ms P95 latency over the preceding five minutes, compared with baseline 0.3% and 720 ms. The export does not establish affected customer counts or production impact. [logs:5]

## UTC chronology and provenance

| Exact recorded UTC timestamp | Event | Provenance | Evidence reference |
| --- | --- | --- | --- |
| 2026-10-23T17:04:16.080Z | v2.4.1 deployed | SQLite | deployments:v2.4.1 |
| 2026-10-23T17:04:36.180Z | Warning telemetry | SQLite | logs:1 |
| 2026-10-23T17:04:37.780Z | Warning telemetry | SQLite | logs:2 |
| 2026-10-23T17:04:40.880Z | Incident began | SQLite | incidents:INC-1042, deployments:v2.4.1 |
| 2026-10-23T17:04:40.880Z | Error telemetry | SQLite | logs:3 |
| 2026-10-23T17:07:16.080Z | Info telemetry | SQLite | logs:4 |
| 2026-10-23T17:09:16.080Z | Warning telemetry | SQLite | logs:5 |
| 2026-10-23T17:10:16.080Z | Incident detected | SQLite | incidents:INC-1042 |
| 2026-10-23T17:11:16.080Z | Info telemetry | SQLite | logs:6 |
| 2026-10-25T15:41:47.475438+00:00 | SDK parent reasoning step | Cominty SDK trace | agent_runs:1:trace:1 |
| 2026-10-25T15:41:53.662057+00:00 | SDK parent tool step | Cominty SDK trace | agent_runs:1:trace:2 |
| 2026-10-25T15:42:04.989594+00:00 | SDK parent reasoning step | Cominty SDK trace | agent_runs:1:trace:3 |
| 2026-10-25T15:42:37.150114+00:00 | Cominty chat.start investigation | Documented reconstruction | agent_runs:1, Cominty SDK trace:parent steps |
| 2026-10-25T15:42:37.502143+00:00 | Cominty run recorded as running | SQLite | audit:9 |
| 2026-10-25T15:42:47.208071+00:00 | MCP evidence read: get_incident | MCP audit | audit:10 |
| 2026-10-25T15:42:47.234404+00:00 | MCP evidence read: get_deployment_history | MCP audit | audit:11 |
| 2026-10-25T15:42:47.238301+00:00 | MCP evidence read: get_service_metrics | MCP audit | audit:12 |
| 2026-10-25T15:42:47.245042+00:00 | MCP evidence read: get_recent_logs | MCP audit | audit:13 |
| 2026-10-25T15:42:48.199628+00:00 | MCP evidence read: get_rollback_proposals | MCP audit | audit:14 |
| 2026-10-25T15:42:50.841979+00:00 | MCP action call: propose_rollback | MCP audit | audit:15 |
| 2026-10-25T15:42:50.844405+00:00 | Agent rollback proposal | SQLite | proposals:recorded-proposal, audit:15, audit:16 |
| 2026-10-25T15:42:50.844715+00:00 | Proposal creation audited | SQLite | audit:16 |
| 2026-10-25T15:43:01.949807+00:00 | Cominty run completed | SQLite | audit:17 |
| 2026-10-25T15:52:53.018669+00:00 | Human approval recorded | SQLite | audit:18 |
| 2026-10-25T15:56:39.627016+00:00 | SDK parent reasoning step | Cominty SDK trace | agent_runs:2:trace:1 |
| 2026-10-25T15:56:43.966005+00:00 | SDK parent tool step | Cominty SDK trace | agent_runs:2:trace:2 |
| 2026-10-25T15:56:51.259795+00:00 | SDK parent reasoning step | Cominty SDK trace | agent_runs:2:trace:3 |
| 2026-10-25T15:57:25.588958+00:00 | Cominty chat.send continuation | Documented reconstruction | agent_runs:2, Cominty SDK trace:parent steps |
| 2026-10-25T15:57:26.110719+00:00 | Cominty run recorded as running | SQLite | audit:19 |
| 2026-10-25T15:57:37.548439+00:00 | MCP evidence read: get_rollback_proposals | MCP audit | audit:20 |
| 2026-10-25T15:57:38.787640+00:00 | MCP action call: execute_approved_rollback | MCP audit | audit:21 |
| 2026-10-25T15:57:38.790192+00:00 | Rollback executed in sandbox | SQLite | audit:22 |
| 2026-10-25T15:57:40.091212+00:00 | MCP health verification read | MCP audit | audit:23 |
| 2026-10-25T15:57:46.171460+00:00 | Cominty run completed | SQLite | audit:24 |
| 2026-10-25T15:57:46.171460+00:00 | Final recorded resolution state | Documented reconstruction | audit:24, incidents:INC-1042, service:checkout-api |

## Evidence and agent recommendation

The deployment occurred 24.8 seconds before incident start. Logs record 100 ms payment timeouts, retries and a checkout 504. The agent proposed the previously stable v2.4.0 release. The original proposal reason is preserved in the evidence export, but its ~13 minute timing statement is inaccurate. [deployments:v2.4.1; incidents:INC-1042; logs:1–6; proposals:recorded-proposal]

## Human authorization and remediation

Audit 18 records one `proposal_approved` by `human-reviewer`. The continuation shares the investigation thread according to the two persisted run records. Audit 21 records `execute_approved_rollback`; audit 22 records one `rollback_executed`; audit 23 records `verify_service_health`. The SDK trace has parent steps only and does not prove an individual nested MCP trace entry. [audit:18; agent_runs:1–2; audit:21–23]

## Recorded recovery state

The final SQLite snapshot shows proposal executed, incident resolved, checkout-api healthy on v2.4.0, 0.3% error rate and 720 ms P95 latency. No separate final measurement or resolution timestamp was exported. [proposals:recorded-proposal; incidents:INC-1042; service:checkout-api]

## Root-cause hypothesis and uncertainty

The timeout reduction is a strong hypothesis given temporal order, failure logs and recovery after rollback. No code diff or independent payment-provider status was retrieved, so the record does not prove sole causality or predict production outcomes. [deployments:v2.4.1; logs:1–6; service:checkout-api]

## Agent inaccuracies

The original investigation report said the deployment was four seconds before incident start; the proposal reason said approximately 13 minutes. Both conflict with the recorded 24.8-second gap. Those original agent records have not been rewritten. [agent_runs:1; proposals:recorded-proposal; deployments:v2.4.1; incidents:INC-1042]

## Follow-up recommendations

- **Recommendation:** Add a timestamp-difference check before agent conclusions are presented as fact.
- **Recommendation:** Add direct configuration diff and independent provider status evidence before confirming a root cause.
- **Recommendation:** Reject unexpected MCP arguments at the protocol boundary; this is hardening, not evidence of unauthorized approval.
- **Recommendation:** Capture explicit source-to-run correlation IDs and a final measurement timestamp in future runs.

## Evidence limitations

- SDK parent trace does not enumerate individual nested MCP calls; MCP details come from audit rows.
- SDK parent trace timestamps precede the persisted run timestamps in this export; their clock relationship is unverified.
- Audit rows have no formal run foreign key; relative windows support chronology, not a stronger per-call correlation.
- Final recovery values are simulated sandbox values, not production measurements.
