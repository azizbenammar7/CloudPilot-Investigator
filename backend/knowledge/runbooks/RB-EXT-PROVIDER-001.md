+++
id = "RB-EXT-PROVIDER-001"
version = "2.0.0"
title = "External API and payment provider outage"
category = "external-dependency"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["application", "third-party"]
tags = ["provider", "outage", "http-503", "status-page", "payment", "degradation"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Site reliability engineering literature: managing dependencies"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Calls to a third party return HTTP 503, 502 or connection resets at the same time in several services.
- The local application has no recent change that matches the failure.
- Payment authorization or another provider-backed feature fails while unrelated features remain healthy.

## Preconditions

- Independent provider status information, not only local logs.
- Comparison from a second client, region or synthetic probe.
- A contact path to the provider and the business owner.

## Diagnostic Procedures

1. Split failures by provider endpoint and error class.
2. Compare the start time with the provider status page and an independent probe.
3. Rule out local DNS, TLS, egress and credential problems.
4. Confirm that no application release matches the failure mode.
5. Record that the provider is suspected, not confirmed, until independent evidence exists.

## Safe Recommended Actions

- Keep the current release and record the needs-more-evidence decision.
- Enable an approved graceful degradation mode if the business owner agrees.
- Open a provider support case and attach timestamps and request identifiers.

## Contraindications and Limitations

- Do not roll back the application to answer a provider outage; no release mechanism exists.
- Local HTTP 503 logs alone do not prove the provider is down.
- Failing over to a second provider needs the business owner's decision and a tested path.
