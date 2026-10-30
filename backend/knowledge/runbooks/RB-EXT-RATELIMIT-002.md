+++
id = "RB-EXT-RATELIMIT-002"
version = "1.1.0"
title = "Provider rate limiting and throttling"
category = "external-dependency"
doc_type = "troubleshooting-guide"
status = "active"
synthetic = true
platforms = ["application", "third-party"]
tags = ["rate-limit", "http-429", "throttling", "quota", "retry-after"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"
conflicts_with = ["RB-APP-RETRY-002"]

[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "HTTP specification: 429 Too Many Requests and Retry-After"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- A provider returns HTTP 429 with or without a `Retry-After` header.
- Failures rise with traffic and clear when traffic drops.
- Usage dashboards show the account near its quota.

## Preconditions

- The contract quota and its reset window.
- Client metrics separating 429 from 5xx responses.
- The owner who may request a quota change.

## Diagnostic Procedures

1. Plot request rate against the quota and identify the consumer that grew.
2. Check whether the client honours `Retry-After`.
3. Determine whether a batch job or a new feature shares the same key.
4. Confirm that the responses are 429 and not 503, which suggests an outage instead.

## Safe Recommended Actions

- Keep bounded client retries with exponential back-off, honouring `Retry-After`; do not switch retries off.
- Reduce low priority traffic or defer batch work.
- Ask the owner to request more quota from the provider if the growth is legitimate.

## Contraindications and Limitations

- Retrying without a limit extends throttling and risks suspension of the account.
- This guidance differs from RB-APP-RETRY-002, which disables retries during self-inflicted storms.
- Do not rotate or share credentials to escape a quota.
