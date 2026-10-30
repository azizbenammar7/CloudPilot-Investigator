+++
id = "RB-APP-TIMEOUT-001"
version = "3.0.0"
title = "Application timeout regression after release"
category = "timeout-regression"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["application"]
tags = ["timeout", "regression", "payment-timeout", "deadline"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Site reliability engineering literature: handling overload and deadlines"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Requests fail with messages such as `timed out after 100 ms` at a value matching a recently changed setting.
- Error rate and p95 latency rise shortly after a deployment.
- The downstream dependency reports normal latency, while the caller gives up too early.

## Preconditions

- An ordered timeline where the suspect release precedes the first timeout errors.
- A known previous stable release with the earlier timeout value.
- Service metrics that remain degraded against the agreed baseline.

## Diagnostic Procedures

1. Read deployment history and extract the old and new timeout values from the change description.
2. Confirm that log messages quote the new timeout value and start after the deployment time.
3. Compare the downstream latency distribution to the new timeout; a p50 above it guarantees failures.
4. Check that retries with back-off explain the elevated p95 if requests eventually succeed.
5. Run `assess_remediation` so the deterministic policy evaluates the evidence.

## Safe Recommended Actions

- When the policy reports supported evidence, propose rollback to the known stable release.
- Wait for human approval before any execution, then verify service health against baseline.
- Prefer rolling back the configuration change over widening timeouts by hand during the incident.

## Contraindications and Limitations

- Timeouts caused by a slow dependency are not a regression; rolling back will not help.
- If logs quote a different timeout value from the release, the mechanism is unconfirmed.
- This document never grants approval. The policy decision and the human reviewer do that.
