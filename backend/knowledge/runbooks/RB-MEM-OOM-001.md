+++
id = "RB-MEM-OOM-001"
version = "1.4.0"
title = "Container OOMKilled investigation"
category = "memory-pressure"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["kubernetes", "jvm"]
tags = ["oomkilled", "memory-limit", "heap", "cgroup"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Kubernetes documentation: resource management for pods and containers"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- The container last state shows reason `OOMKilled` with exit code 137.
- Memory usage climbs toward the configured limit before each restart.
- Latency worsens first, often from garbage collection pauses, and then requests fail during restarts.

## Preconditions

- Access to container memory metrics covering at least one full restart cycle.
- The configured memory request, limit and runtime heap settings.
- The deployment timeline, to see whether growth began after a release.

## Diagnostic Procedures

1. Confirm the `OOMKilled` reason in `kubectl describe pod`; do not infer it from the exit code alone.
2. Plot working set memory against the limit and classify growth as a sawtooth, a step or a slow leak.
3. Compare heap maximum plus thread stacks, native buffers and metaspace against the container limit.
4. Check whether request volume or payload size rose at the same time.
5. Capture a heap profile from a healthy replica when policy allows it.

## Safe Recommended Actions

- Record the growth pattern and the limit before proposing a change.
- A step increase after a release supports proposing a rollback through the normal approval path.
- A limit increase is a temporary mitigation that needs owner review and capacity confirmation.

## Contraindications and Limitations

- Do not raise a memory limit repeatedly for a leak; it only delays the next kill.
- Do not remove limits. An unbounded container can push the whole node into memory pressure.
- Heap dumps can contain customer data and must stay inside the approved environment.
