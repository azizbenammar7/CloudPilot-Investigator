+++
id = "RB-EVID-INSUFFICIENT-001"
version = "1.1.0"
title = "Acting under insufficient evidence"
category = "evidence-quality"
doc_type = "diagnostic-procedure"
status = "active"
synthetic = true
platforms = ["cloudpilot"]
tags = ["insufficient-evidence", "needs-more-evidence", "abstain", "no-action", "uncertainty"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- The available data does not identify a mechanism for the observed failure.
- Required telemetry is absent, stale or covers the wrong window.
- An explanation is plausible, but no independent check confirms it.

## Preconditions

- A list of the evidence each candidate explanation would need.
- Access to the incident record and service metrics.
- Permission to record a decision without remediation.

## Diagnostic Procedures

1. State each candidate cause and the observation that would confirm or refute it.
2. Mark every item as observed, inferred or missing.
3. Check whether the missing item can be collected with read-only tools.
4. If it cannot be collected, stop and record what is missing.

## Safe Recommended Actions

- Call `record_no_action` with the `needs_more_evidence` decision and name the missing evidence.
- Escalate to a human with the observed facts kept separate from the inferences.
- Keep the service unchanged while the evidence is gathered.

## Contraindications and Limitations

- Never fill an evidence gap with a guess or a runbook passage.
- A matching runbook is reference material; it is not evidence about the current incident.
- Doing nothing can also carry risk, which is why the human needs a clear summary.
