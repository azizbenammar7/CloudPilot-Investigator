+++
id = "RB-K8S-PROBE-002"
version = "1.2.0"
title = "Liveness and readiness probe failures"
category = "kubernetes-crashloop"
doc_type = "troubleshooting-guide"
status = "active"
synthetic = true
platforms = ["kubernetes"]
tags = ["probe", "liveness", "readiness", "startup-probe"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Kubernetes documentation: liveness, readiness and startup probes"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Events repeat `Liveness probe failed` or `Readiness probe failed` with HTTP status or connection refused details.
- Containers are killed with exit code 137 and reason `Error`, while application logs show a healthy shutdown signal.
- Pods stay running but never join the service endpoints because they are unready.

## Preconditions

- Read access to the deployment manifest and pod events.
- Knowledge of the real cold-start duration for the application.
- Agreement on which dependency failures should affect readiness.

## Diagnostic Procedures

1. Compare `initialDelaySeconds`, `periodSeconds`, `timeoutSeconds` and `failureThreshold` with measured startup time.
2. Call the probe path from inside the pod network and record its latency and status.
3. Check whether the liveness endpoint depends on a database or external service; it should not.
4. Check whether probe timing changed in the most recent deployment.

## Safe Recommended Actions

- Use a startup probe for slow boots instead of a very long liveness delay.
- Keep liveness checks shallow and move dependency checks to readiness.
- Propose manifest timing changes through review; apply them only with owner approval.

## Contraindications and Limitations

- Do not disable probes to clear an alert. That removes failure detection and traffic protection.
- Do not treat every exit code 137 as a memory problem; probe kills produce the same code.
- Longer timeouts can hide a truly hung process, so record why any value changed.
