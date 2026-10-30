+++
id = "RB-LAT-P95-001"
version = "1.2.0"
title = "High latency triage"
category = "high-latency"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["application", "observability"]
tags = ["latency", "p95", "p99", "saturation", "tail-latency", "golden-signals"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Site reliability engineering literature: the four golden signals"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- p95 or p99 latency rises above the service objective while the error rate may stay low.
- Users report slowness, and queue depth or thread pool usage grows.
- Only some endpoints, regions or tenants are affected.

## Preconditions

- Latency histograms segmented by route and dependency.
- Traffic, error and saturation signals over the same window.
- Trace samples, where tracing is enabled.

## Diagnostic Procedures

1. Decide whether all percentiles moved or only the tail; a tail-only change suggests contention or retries.
2. Break the time down by dependency using traces.
3. Correlate the start with traffic, deployment, garbage collection and dependency changes.
4. Check CPU throttling, because limits can add latency without high average usage.
5. Compare one healthy replica with one slow replica.

## Safe Recommended Actions

- Narrow the affected route and dependency before proposing any change.
- Add capacity only when saturation is measured and the owner agrees.
- Route the finding to a specific runbook once a mechanism is identified.

## Contraindications and Limitations

- Average latency hides tail problems, so do not use it as recovery proof.
- High latency alone never supports a rollback.
- Sampled traces can miss rare slow requests.
