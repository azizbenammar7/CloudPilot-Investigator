+++
id = "RB-TLS-TRUST-002"
version = "1.0.0"
title = "TLS handshake and trust chain failures"
category = "tls-certificate"
doc_type = "troubleshooting-guide"
status = "active"
synthetic = true
platforms = ["tls"]
tags = ["handshake", "ca-bundle", "intermediate", "sni", "mtls"]
owner = "synthetic-sre-guild"
last_reviewed = "2026-10-30"


[[source_references]]
kind = "repo-doc"
title = "CloudPilot agent operating instructions"
path = "docs/AGENT_INSTRUCTIONS.md"

[[source_references]]
kind = "public-concept"
title = "OpenSSL documentation: s_client"
+++

> **SYNTHETIC RUNBOOK.** Fictional training content for CloudPilot Investigator. It is not a record of a real incident and is not operational evidence.

## Symptoms

- Clients report `unknown certificate authority` or `unable to verify the first certificate`.
- The certificate is within its validity dates, but some clients fail while browsers succeed.
- A hostname mismatch error appears after a load balancer change.

## Preconditions

- The failing client runtime and its trust store version.
- Access to the served certificate chain.
- The SNI name each client sends.

## Diagnostic Procedures

1. Use `openssl s_client -showcerts` to confirm that the server sends the intermediate certificate.
2. Compare the chain issuer with the client trust bundle.
3. Confirm the requested hostname appears in the subject alternative names.
4. For mutual TLS, check client certificate validity and accepted issuers.

## Safe Recommended Actions

- Serve the full chain from the terminating proxy.
- Update the trust bundle through the approved image or configuration path.
- Correct the hostname or SNI routing through a reviewed change.

## Contraindications and Limitations

- Setting an insecure skip verify flag is never an acceptable fix.
- Expired certificates are handled by RB-TLS-CERT-001, not by this guide.
- Pinning a leaf certificate can cause the next renewal to fail.
