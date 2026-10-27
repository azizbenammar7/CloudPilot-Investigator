# CloudPilot Investigator product roadmap

**Product promise:** AI investigates. Evidence validates. Humans authorize. Recovery is verified.

Cominty Managed Agent remains the real agent runtime. CloudPilot provides OAuth-protected MCP tools, a simulated SQLite incident, human approval, verification and a React reviewer workspace. Status below describes repository evidence, not production deployment.

## Before the November 7, 2026 submission

| Milestone | Status | Evidence and limits |
| --- | --- | --- |
| Real incident investigation, approval and recovery | **Verified historical run** | [October 25 execution](LIVE_EXECUTION.md) has one `chat.start`, one same-thread `chat.send`, recorded MCP calls, human approval and simulated recovery. No production infrastructure was changed. |
| Phase 4A: Evidence & Safety verifier | **Merged** | [Verifier](PHASE_4A.md) checks recorded ordering, metrics, approval and audit invariants; PR #4 merged October 26. |
| Phase 4B: Offline safety evaluation | **Merged** | [Synthetic evaluation](SAFETY_EVALUATION.md) uses isolated SQLite fixtures, no paid Cominty call; PR #6 merged October 26. It does not measure live agent resistance to adversarial prompts. |
| Phase 4C: Interactive replay, postmortem and workspace navigation | **Merged** | [Implementation and evidence guide](PHASE_4C.md) describes the read-only sanitized export projection, authenticated report, source labels and browser print path; PR #8 merged October 27. |
| Phase 4D: Static reviewer demo | **In review** | [Public demo plan](PHASE_4D.md) and [security disclosure](PHASE_4D_SECURITY.md) describe the separate static build and its checks. No public deployment is claimed. |
| Final video and submission package | **Planned** | Record and review the 2–3-minute video after Phase 4D approval; publication and submission require separate decisions. |

## After the challenge

- **Planned:** Multiple incidents and services with tenant isolation.
- **Planned:** Versioned remediation playbooks and independent causal checks.
- **Planned:** Read-only observability connectors before any new write capability.
- **Planned:** Explicit nested MCP call correlation IDs and final measurement timestamps.
- **Planned:** Hosted security model, run reconciliation and operational monitoring.

The [MCP argument hardening issue](https://github.com/azizbenammar7/CloudPilot-Investigator/issues/7) tracks rejection of unexpected tool arguments. The observed ignored `approve` field did not authorize rollback.
