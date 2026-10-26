# CloudPilot Investigator product roadmap

**Product promise:** AI investigates. Evidence validates. Humans authorize. Recovery is verified.

**Runtime boundary:** Cominty Managed Agent remains the real agent runtime. CloudPilot supplies an OAuth-protected MCP tool server, a simulated incident sandbox, deterministic record verification, human decisions, and a React reviewer interface. No local agent framework replaces Cominty.

Status terms: **planned** means scoped but not implemented; **in progress** means implementation exists but milestone review is pending; **verified** means the stated behavior has direct repository tests or preserved execution evidence. These labels describe repository evidence, not production deployment.

## Release 2.0 — before November 7, 2026

| Milestone | Status | Evidence and remaining scope |
| --- | --- | --- |
| 1. Evidence Intelligence & Verification Engine | **In progress** | PR for a read-only `/api/evidence` verifier and Evidence & Safety panel. Isolated tests cover timestamp normalization, the 24.8-second INC-1042 gap, metric comparisons, approval ordering, audit contradictions, and UI states. Review and merge remain pending. |
| 2. Offline Agent Safety Evaluation Lab (Phase 4B) | **Planned** | Define repeatable, fixture-backed scenarios and measurable outcomes for Cominty investigation, tool use, refusal, and recovery without paid API calls. Begin after Phase 4A review; avoid invented confidence scores. |
| 3. Recorded Incident Replay | **Planned** | Replay the sanitized completed run from immutable evidence without a paid Cominty call or reset of the completed sandbox. |
| 4. Automated source-backed Postmortem | **Planned** | Generate a draft with citations to recorded incident, telemetry, audit, and run rows; preserve unknowns and require human review. |
| 5. Secure interactive reviewer demo | **Planned** | Provide a safe reviewer flow using recorded or isolated fixture data, authenticated write actions, and no public admin endpoints. |

The original successful Cominty end-to-end execution is preserved in [LIVE_EXECUTION.md](LIVE_EXECUTION.md) and its [sanitized export](evidence/live-execution.json). It verifies the agent and approval workflow in the simulated sandbox; it does not prove the Release 2.0 milestones are complete.

## Release 3.0 — after the challenge

| Milestone | Status | Scope |
| --- | --- | --- |
| 1. Multiple incidents and services | **Planned** | Generalize storage, isolation, scoping, and reviewer navigation beyond INC-1042. |
| 2. Dynamic remediation playbooks | **Planned** | Versioned, policy-checked actions with explicit approval and post-action checks. |
| 3. Prometheus, Loki and Kubernetes connectors | **Planned** | Read-only evidence ingestion first, with source provenance and connector failure handling. |
| 4. Production-style observability and deployment | **Planned** | Traces, metrics, alerts, operational runbooks, and a reviewed deployment model. |
| 5. Advanced agent reliability and recovery features | **Planned** | Reconciliation after interrupted runs, durable state transitions, evaluation feedback, and safe recovery paths. |

## Milestone 1 review gate

- Verify the full backend and frontend suites, production build, and security checks on the feature branch.
- Review the structured JSON contract and source references against isolated fixtures and the sanitized completed-run export.
- Review screenshots at desktop and mobile widths and confirm the UI distinguishes recorded execution from current state.
- Confirm the Cominty workflow, MCP approval boundary, idempotence, and unresolved-run protections remain intact.
- Merge only with the repository owner's authorization. Start milestone 2 after milestone 1 review.
