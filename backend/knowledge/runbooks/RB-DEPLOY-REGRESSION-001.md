+++
id = "RB-DEPLOY-REGRESSION-001"
version = "2.2.0"
title = "Deployment regression assessment"
category = "deployment-regression"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["application", "ci-cd"]
tags = ["deployment", "release", "rollback", "canary", "regression"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Site reliability engineering literature: canarying releases"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Error rate or latency changes within minutes of a release.
- Only replicas running the new revision degrade during a progressive rollout.
- A new error signature appears that was absent before the release.

## Preconditions

- Deployment history with exact times and a known stable target.
- Metrics that can be split by revision.
- Evidence that the release came before the incident start.

## Diagnostic Procedures

1. Confirm chronology: stable release, then suspect release, then incident start.
2. Compare the new and old revision on the same metric and window.
3. Read the change description and identify a mechanism that explains the logs.
4. Rule out shared causes such as a dependency or traffic spike.
5. Run `assess_remediation` before proposing any rollback.

## Safe Recommended Actions

- Pause further rollout while the assessment runs.
- If the policy reports supported evidence, call `propose_rollback` and wait for the human reviewer.
- After an approved rollback, run `verify_service_health` against baseline.

## Contraindications and Limitations

- Timing correlation alone is not causation; a release can coincide with an outage.
- Do not roll back across a database migration that is not backward compatible.
- A proposal is not an execution, and no document can stand in for human approval.
