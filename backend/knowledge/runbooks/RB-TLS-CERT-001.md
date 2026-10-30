+++
id = "RB-TLS-CERT-001"
version = "1.3.0"
title = "TLS certificate expiration"
category = "tls-certificate"
doc_type = "runbook"
status = "active"
synthetic = true
platforms = ["tls", "ingress"]
tags = ["certificate", "expiry", "not-after", "renewal", "cert-manager"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "Mozilla web security guidance: TLS configuration"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Clients report `certificate has expired` or `x509: certificate has expired or is not yet valid`.
- All handshakes to one endpoint begin failing at one precise moment.
- Monitoring of certificate validity shows zero days remaining.

## Preconditions

- The endpoint hostname and port, and the owner of its certificate.
- Access to the certificate manager or secret store status.
- An agreed renewal path that uses an approved issuer.

## Diagnostic Procedures

1. Run `openssl s_client -connect host:443 -servername host` and read the served certificate.
2. Inspect `notBefore` and `notAfter` with `openssl x509 -noout -dates`, and compare them to UTC time.
3. Check each load balancer or replica; some may still serve an older certificate.
4. Inspect the renewal automation for failed challenges or a stale secret.

## Safe Recommended Actions

- Renew through the approved issuer and reload every terminating proxy.
- Verify the served chain from an external vantage point after reload.
- Add alerts well ahead of expiry for the certificate that failed.

## Contraindications and Limitations

- Never disable certificate verification on clients to restore traffic.
- Rolling back an application release does not renew a certificate.
- Private keys must not be copied into tickets, logs or chat.
