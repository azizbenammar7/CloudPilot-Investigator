+++
id = "RB-DB-SLOW-003"
version = "1.0.0"
title = "Slow queries and lock contention"
category = "database-saturation"
doc_type = "troubleshooting-guide"
status = "active"
synthetic = true
platforms = ["postgres"]
tags = ["slow-query", "lock", "deadlock", "explain", "index"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "PostgreSQL documentation: using EXPLAIN"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Query duration rises while request volume stays flat.
- Sessions wait on locks, or the database reports deadlocks.
- A single table or statement dominates total execution time.

## Preconditions

- Read access to query statistics and lock views.
- A read replica or an agreed window for plan analysis.
- Knowledge of recent schema migrations.

## Diagnostic Procedures

1. Rank statements by total time in `pg_stat_statements`, not by mean alone.
2. Query `pg_locks` with `pg_stat_activity` to find the blocking session and its age.
3. Run `EXPLAIN` on a sample and compare the plan with the previous known plan.
4. Check whether statistics are stale or a migration dropped an index.

## Safe Recommended Actions

- Share the blocking statement and plan with the database owner.
- Schedule index creation concurrently and outside peak traffic.
- Run `ANALYZE` when stale statistics are proven and the owner agrees.

## Contraindications and Limitations

- `EXPLAIN ANALYZE` executes the statement, so never use it on a write without a safe transaction plan.
- Killing a session rolls back its transaction, and that rollback can take a long time.
- A slow query can be a victim of contention rather than the cause.
