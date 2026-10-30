+++
id = "RB-NET-CONNECT-001"
version = "1.4.0"
title = "Network connectivity failures"
category = "network"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["kubernetes", "network"]
tags = ["connection-refused", "packet-loss", "network-policy", "security-group", "egress", "mtu"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Kubernetes documentation: network policies"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Clients report `connection refused`, `no route to host` or `i/o timeout` when opening a socket.
- Packet loss or retransmissions rise between two zones.
- A service works locally but cannot reach a peer after a network policy or firewall change.

## Preconditions

- A debug container in the source network namespace.
- Knowledge of the destination address, port and protocol.
- Recent changes to network policies, security groups and routes.

## Diagnostic Procedures

1. Separate a refused connection, which means the host answered, from a timeout, which suggests a drop.
2. Run `nc -vz` or `curl -v` from source to destination.
3. Check that the service has ready endpoints behind it.
4. Review network policy and security group changes in the window.
5. Compare results across zones, and test the path MTU if large packets alone fail.

## Safe Recommended Actions

- Restore the changed rule through the normal review path when it is the proven cause.
- Move traffic away from a failing zone only with the platform owner.
- Attach the source, destination and result matrix to the incident.

## Contraindications and Limitations

- Do not open a security group to everyone to test a theory.
- Refused connections often mean the destination has no listener, not a network fault.
- An application rollback rarely fixes a network path failure.
