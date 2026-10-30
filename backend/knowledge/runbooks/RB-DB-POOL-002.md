+++
id = "RB-DB-POOL-002"
version = "2.0.0"
title = "Database connection pool exhaustion"
category = "database-saturation"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["postgres", "application"]
tags = ["connection-pool", "hikari", "pgbouncer", "max-connections", "leak"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"
supersedes = ["RB-DB-POOL-001"]

[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "PostgreSQL documentation: connection settings"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Application logs show `connection pool exhausted` or acquisition timeouts.
- Threads wait on the pool while database CPU may remain moderate.
- Active connections sit at the configured maximum, and latency grows in steps.

## Preconditions

- Pool metrics for active, idle and pending connections.
- Database session views with query age and state.
- The application release timeline and database maintenance calendar.

## Diagnostic Procedures

1. Compare pool wait time to query duration to separate slow queries from too few connections.
2. Inspect `pg_stat_activity` for long transactions and sessions stuck in `idle in transaction`.
3. Look for a connection leak: active count stays high after traffic falls.
4. Multiply replicas by pool size and compare the total with the server `max_connections`.
5. Check whether a release added work inside a transaction.

## Safe Recommended Actions

- First rule out a leak or long transaction, then route the finding to the owning team.
- Terminate a specific blocking session only with database owner approval.
- Adjust pool size only after the total connection budget is recalculated and reviewed.

## Contraindications and Limitations

- Do not raise the pool size as a first response; extra connections can overload the database further.
- This version replaces RB-DB-POOL-001, whose guidance to raise limits immediately is withdrawn.
- Pool exhaustion alone is not evidence that an application rollback is safe.
