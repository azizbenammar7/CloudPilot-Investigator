# Cominty challenge submission checklist

Source: the original Cominty Recruitment invitation received October 23, 2026 for the **Agent-Native Product Challenge**. The invitation asks for a functional proof of concept, a 2–3-minute demo video showing the app in action, a link to a working demo/application (deployed if possible), and a brief explanation of the use case, integration, and agent capabilities. AI agent functionality must be powered by Cominty. Submission is by reply to the original email with links and a short description by **November 7, 2026**. The assessment criteria mention product understanding, meaningful agent actions, creativity/value, technical integration, and clarity to a nontechnical audience. The invitation does not require production readiness.

| Requirement | Status | Evidence / next action |
| --- | --- | --- |
| Cominty-powered agent functionality | **Complete** | Two persisted real SDK messages in one thread; MCP calls and outcomes in [live evidence](LIVE_EXECUTION.md). |
| Functional application proof of concept | **Complete locally** | React, FastAPI, authenticated MCP, human approval, simulated rollback and recovery; [README](../README.md). |
| 2–3-minute video showing the app in action | **To record** | Use the exact [storyboard, script and checklist](DEMO_PLAN.md) with the captured evidence. Label the footage as a replay; do not spend credits again. |
| Working demo/application link | **Static demo prepared; publication pending** | [Phase 4D](PHASE_4D.md) builds a safe interactive recorded replay for static hosting. It is not a live agent application; a public URL requires separate approval and deployment. The original invitation does not explicitly require hosting the operational backend. |
| Brief use-case, integration and capabilities explanation | **Drafted** | Use the short description below and link [README](../README.md). |
| Submission by November 7, 2026 | **Pending** | Reply to the original invitation email with the reviewed video URL, application/demo URL, repository PR or final `main` URL after approval, and short description. |

Suggested short description for the submission email:

> CloudPilot Investigator is a Cominty-powered incident response prototype. A Managed Agent investigates a degraded checkout service through an OAuth-protected MCP server, proposes an evidence-based rollback, pauses for human approval in a React dashboard, then continues the same thread to execute and verify the approved action. The completed real Cominty workflow changed only a simulated SQLite sandbox; the repository includes a sanitized audit and execution record.

Before sending, verify the video is publicly viewable as intended, all links work without exposing credentials, screenshots show the recorded run accurately, and the repository's documentation PR has been reviewed and merged with separate approval. Do not describe the simulated rollback as a production cloud deployment.
