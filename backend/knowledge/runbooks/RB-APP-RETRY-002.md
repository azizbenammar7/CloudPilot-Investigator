+++
id = "RB-APP-RETRY-002"
version = "1.3.0"
title = "Retry storms and load amplification"
category = "timeout-regression"
doc_type = "troubleshooting-guide"
status = "active"
synthetic = true
platforms = ["application"]
tags = ["retry-storm", "backoff", "jitter", "amplification", "circuit-breaker"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"
conflicts_with = ["RB-EXT-RATELIMIT-002"]

[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Site reliability engineering literature: addressing cascading failures"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Outbound request rate rises well above inbound traffic while success rate falls.
- A small downstream slowdown becomes a sustained overload that continues after the original trigger ends.
- Several client layers retry the same operation, multiplying attempts.

## Preconditions

- Metrics that separate first attempts from retried attempts.
- A map of which layers retry and with which limits.
- A way to change retry configuration without a full release.

## Diagnostic Procedures

1. Compute the amplification factor as attempts divided by logical requests.
2. Look for synchronised spikes, which show that jitter is missing.
3. Check whether a retry budget or circuit breaker is present and whether it ever opened.
4. Determine whether the dependency recovers when attempts drop.

## Safe Recommended Actions

- During a confirmed retry storm, disable client retries at the outermost layer until the dependency recovers.
- Restore retries afterwards with exponential back-off, full jitter and a budget.
- Keep one retrying layer only, and record the change for review.

## Contraindications and Limitations

- Disabling retries turns transient failures into visible errors, so tell the service owner first.
- This guidance targets self-inflicted overload. RB-EXT-RATELIMIT-002 gives different advice for provider throttling.
- Do not apply it to non-idempotent operations without checking duplicate safety.
