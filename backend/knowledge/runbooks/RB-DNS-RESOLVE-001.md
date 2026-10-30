+++
id = "RB-DNS-RESOLVE-001"
version = "1.5.0"
title = "DNS resolution failures"
category = "dns"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["kubernetes", "network"]
tags = ["dns", "coredns", "nxdomain", "servfail", "ndots"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Kubernetes documentation: debugging DNS resolution"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Clients report `NXDOMAIN`, `SERVFAIL`, or `no such host`.
- Failures are intermittent and affect names rather than IP addresses.
- Connection setup is slow although established connections stay healthy.

## Preconditions

- Shell or debug container access in the affected network namespace.
- CoreDNS metrics and logs, or the equivalent resolver telemetry.
- Recent changes to zones, records and network policies.

## Diagnostic Procedures

1. Run `dig` against the configured resolver, then against an authoritative server, and compare answers.
2. Test a cluster-internal name and an external name to split the fault domain.
3. Read `/etc/resolv.conf` for the search list and `ndots`, which can multiply lookups.
4. Check CoreDNS pod health, error rate, and cache hit ratio.
5. Confirm the record was not removed or its TTL shortened by a recent change.

## Safe Recommended Actions

- Restore a deleted record through the normal change process.
- Scale the resolver only after capacity is shown to be the limit, with the platform owner.
- Reduce lookups with a fully qualified name in client configuration after review.

## Contraindications and Limitations

- Do not hard-code IP addresses in production to bypass DNS.
- Caches hide recovery and failure for up to the TTL, so verify from more than one client.
- A DNS fault can look like a provider outage; test name resolution separately first.
