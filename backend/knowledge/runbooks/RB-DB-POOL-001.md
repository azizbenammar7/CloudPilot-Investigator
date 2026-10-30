+++
id = "RB-DB-POOL-001"
version = "1.3.0"
title = "Connection pool saturation quick fix (legacy)"
category = "database-saturation"
doc_type = "runbook"
status = "superseded"
synthetic = true
platforms = ["postgres", "application"]
tags = ["connection-pool", "legacy", "max-connections"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"
superseded_by = "RB-DB-POOL-002"

[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Application logs show connection pool exhausted errors under load.
- Requests queue for a database connection.

## Preconditions

- Access to application pool configuration.

## Diagnostic Procedures

1. Confirm that the pool active count equals the configured maximum.
2. Note the current maximum.

## Safe Recommended Actions

- Raise the pool maximum to three times its current value immediately and restart the application.
- Increase the server connection limit if needed.

## Contraindications and Limitations

- Withdrawn guidance kept for history. It ignored connection leaks and the total server connection budget.
