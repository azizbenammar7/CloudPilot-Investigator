+++
id = "RB-MEM-NODE-002"
version = "1.1.0"
title = "Node memory pressure and pod eviction"
category = "memory-pressure"
doc_type = "troubleshooting-guide"
status = "active"
synthetic = true
platforms = ["kubernetes"]
tags = ["node", "eviction", "memorypressure", "noisy-neighbour"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Kubernetes documentation: node-pressure eviction"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- The node condition `MemoryPressure` turns true and pods show the status `Evicted`.
- Several unrelated services on one node lose replicas at the same time.
- The scheduler reports insufficient memory or new pods stay pending.

## Preconditions

- Read access to node conditions, allocatable capacity and pod placement.
- A list of workload priorities and pod disruption budgets.
- Access to the cluster capacity owner.

## Diagnostic Procedures

1. Run `kubectl describe node` and read conditions, allocatable memory and the recent eviction events.
2. Compare the sum of requests with actual usage to detect overcommitted burstable pods.
3. Identify the largest consumers on the node, including system daemons outside Kubernetes accounting.
4. Determine whether failures cluster on one node pool, which points away from an application release.

## Safe Recommended Actions

- Hand capacity decisions to the cluster owner with the node and workload evidence attached.
- Set requests closer to observed usage for the noisiest workload after review.
- Cordon a failing node only under the approved cluster procedure.

## Contraindications and Limitations

- An evicted pod is different from a container `OOMKilled` by its own cgroup limit; the fixes differ.
- Do not roll back an application because of node-level pressure without a link to that release.
- Draining many nodes at once can make the capacity shortage worse.
