+++
id = "RB-EVID-CONFLICT-001"
version = "1.0.0"
title = "Resolving conflicting diagnostic signals"
category = "evidence-quality"
doc_type = "diagnostic-procedure"
status = "active"
synthetic = true
platforms = ["cloudpilot"]
tags = ["conflicting-signals", "contradiction", "evidence-weighting", "ambiguity"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Logs blame the database, while metrics show the database as healthy.
- Two dashboards disagree on the error rate or the incident start time.
- A provider reports green status while clients keep failing.

## Preconditions

- The source, time window and aggregation behind each signal.
- A shared clock reference for comparing timelines.
- An owner for each conflicting data source.

## Diagnostic Procedures

1. Normalise windows, time zones and aggregation before comparing signals.
2. Rank sources by directness: a measured request outcome outweighs a summary label.
3. Find a third independent signal that can break the tie.
4. List what each hypothesis predicts and test the prediction that differs.
5. Keep both hypotheses open until one prediction fails.

## Safe Recommended Actions

- Record the conflict explicitly in the incident notes.
- Treat the case as insufficient evidence when no independent signal breaks the tie.
- Escalate to a human reviewer with both readings side by side.

## Contraindications and Limitations

- Do not pick the signal that supports the preferred story.
- Do not average contradictory measurements into one number.
- Conflicting runbooks are reported to the reviewer and are never resolved automatically.
