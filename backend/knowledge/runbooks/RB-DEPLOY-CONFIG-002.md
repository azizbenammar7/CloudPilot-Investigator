+++
id = "RB-DEPLOY-CONFIG-002"
version = "1.0.0"
title = "Configuration drift and feature flag regressions"
category = "deployment-regression"
doc_type = "troubleshooting-guide"
status = "active"
synthetic = true
platforms = ["application"]
tags = ["feature-flag", "configuration", "drift", "secret-rotation"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Configuration management practice notes"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Behaviour changes although no new image was deployed.
- One environment or replica set behaves differently from another with the same revision.
- Failures begin when a feature flag percentage changes or a secret is rotated.

## Preconditions

- An audit trail for feature flags and runtime configuration.
- Access to compare rendered configuration between replicas.
- The owner of the flag or configuration key.

## Diagnostic Procedures

1. List flag and configuration changes in the hour before the incident.
2. Diff rendered configuration between a healthy and an unhealthy replica.
3. Check whether a rotated secret reached every consumer.
4. Confirm that the running image digest matches the expected release.

## Safe Recommended Actions

- Ask the flag owner to revert the single implicated flag.
- Reconcile the drifted configuration through the managed pipeline.
- Record the change in the incident timeline.

## Contraindications and Limitations

- A release rollback will not reverse a runtime flag or a rotated secret.
- Do not edit a live pod by hand; the change disappears on restart and hides drift.
- Flag changes affect users at once, so do not treat them as risk free.
