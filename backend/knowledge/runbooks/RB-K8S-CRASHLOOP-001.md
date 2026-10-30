+++
id = "RB-K8S-CRASHLOOP-001"
version = "2.1.0"
title = "Kubernetes CrashLoopBackOff triage"
category = "kubernetes-crashloop"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["kubernetes"]
tags = ["pod", "restart", "crashloopbackoff", "exit-code"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Kubernetes documentation: debugging pods and containers"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- A pod reports `CrashLoopBackOff` and the restart count climbs on every check.
- The kubelet waits longer between attempts, up to the five minute back-off ceiling.
- The service shows reduced ready replicas while the container repeatedly exits soon after start.

## Preconditions

- Read access to the namespace, pod events and previous container logs.
- A known service owner who can confirm the expected image tag and start command.
- Confirmation that this is an application start failure, not an eviction or a node failure.

## Diagnostic Procedures

1. Run `kubectl describe pod` and record the last state, exit code, reason and event timeline.
2. Read the crashed instance with `kubectl logs --previous`; the current instance may have no output yet.
3. Map the exit code: 1 is usually an application error, 137 means SIGKILL and often memory, 139 is a segmentation fault, 143 is SIGTERM.
4. Compare the image digest, command, environment variables and mounted secrets with the last healthy revision.
5. Check whether a missing dependency, bad configuration key or failed migration is printed just before exit.

## Safe Recommended Actions

- Capture the exit code, previous logs and revision difference before changing anything.
- If a recent revision is implicated, propose a rollback through the normal evidence and human approval path.
- Ask the owner to restore a missing secret or configuration value when that is the proven cause.

## Contraindications and Limitations

- Do not delete pods in a loop; a fresh pod hides the evidence and fixes nothing.
- Exit code 137 alone does not prove an out-of-memory kill. Confirm with the `OOMKilled` reason.
- A CrashLoopBackOff status names a symptom, not a root cause, and never justifies a rollback alone.
