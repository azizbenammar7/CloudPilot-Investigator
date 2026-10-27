# Final demo video — recorded execution storyboard

Phase 4C adds an implemented **Incident Replay** view and **Postmortem** view on the feature branch. In the local reviewer app, enter the admin token in Incident Command, open Replay, and select the audit-backed steps below. Show the provenance badge and source pointers; the SDK parent trace does not enumerate nested MCP calls. Use the before/after card as a comparison of recorded simulated telemetry and final snapshot, not a live measurement. Open Postmortem to show the source-backed report and Markdown/HTML downloads. Browser print can save PDF. These views read the committed sanitized export and do not trigger a paid run. Desktop/mobile captures for this branch are in `docs/screenshots/` once reviewed.

Target a **2–3-minute video** for the Cominty AI Engineer Internship Agent-Native Product Challenge. This is a narrated replay of the **completed October 25, 2026 execution**. Put a small, persistent caption on screen: **“Recorded real Cominty execution; simulated SQLite infrastructure.”** Do not reset the completed sandbox, make another paid request, or imply that the agent is running at playback time.

## Storyboard (2:40 target)

| Time | Picture / exact evidence | Story point |
| --- | --- | --- |
| 0:00–0:16 | Title card: CloudPilot Investigator, `INC-1042`; simple before/after card sourced from the [sanitized record](evidence/live-execution.json). | A degraded checkout service needs an evidence-based response. Label the “before” card as a reconstruction from preserved records, not current dashboard state. |
| 0:16–0:34 | Zoom into recorded incident/deployment/metrics/log rows from the evidence JSON, with `v2.4.1`, 38% errors and 4,800 ms P95 if visible in the source. | The service was degraded after the timeout-reducing release. The deployment was 24.8 seconds before incident start. |
| 0:34–0:57 | Screenshot [01 pending proposal](evidence/screenshots/01-proposal-pending.jpg), plus audit IDs 10–16 displayed from the sanitized export. | A real `chat.start` investigation used MCP tools and proposed `v2.4.0`; Cominty chose the action, but could not approve itself. |
| 0:57–1:15 | Show proposal target/reason, then [02 approval](evidence/screenshots/02-human-approval.jpg) and audit ID 18. | The human reviewed the evidence and approved this exact proposal once in the authenticated React UI. |
| 1:15–1:37 | [03 continuation trace](evidence/screenshots/03-continuation-trace.jpg); overlay the shared thread ID shortened on screen and both distinct message IDs in a side panel. | One real `chat.send` continued the original thread. Label this as recorded evidence, not a button click happening now. |
| 1:37–2:00 | Audit IDs 20–23: `get_rollback_proposals` → `execute_approved_rollback` → `rollback_executed` → `verify_service_health`; [04 agent report](evidence/screenshots/04-agent-recovery-report.jpg). | The approved rollback executed once in the **simulated sandbox**; the agent checked health and described the tool results. |
| 2:00–2:23 | [05 recovered dashboard](evidence/screenshots/05-recovered-service.jpg), with final database values: `v2.4.0`, healthy, 0.3%, 720 ms, incident resolved. | Backend, SQLite and React agree on recovery; no cloud deployment occurred. |
| 2:23–2:40 | Architecture diagram from [README](../README.md), then a compact three-actor audit strip: `mcp-agent` proposal → `human-reviewer` approval → `mcp-agent` execution. | OAuth protects the MCP endpoint, the human controls approval, and the audit makes each action inspectable. |

If a screenshot does not visibly show a number, use a clearly marked data overlay copied from the sanitized export. Do not re-create an event in the dashboard and label it as historical footage. The older `docs/screenshots/phase2-dashboard.jpg` predates this run and should not appear as its original incident screen.

## Natural English narration script

“CloudPilot Investigator is an agent-native incident response prototype. Here, checkout-api was degraded during incident INC-1042. This is a replay of our completed real Cominty run, operating on simulated service data.

The new v2.4.1 deployment reduced a payment timeout. It happened 24.8 seconds before the incident began. Metrics and logs showed a sharp rise in checkout errors and latency. That timing and telemetry made the release a strong suspect, although they do not prove the timeout change was the sole cause.

We started one investigation through the React application. A Cominty Managed Agent read the incident, deployment history, metrics, and logs through our OAuth-protected MCP server. Its calls are recorded in the audit trail. It proposed rolling back to known-good v2.4.0, and then stopped. The agent has no approval tool.

A human reviewer examined the proposal and approved it once in the authenticated dashboard. We then continued the **same Cominty thread** with one chat.send request. The agent read the approval state, called execute_approved_rollback, and used verify_service_health to check the result.

The SQLite sandbox now shows one executed proposal, checkout-api healthy on v2.4.0, 0.3 percent errors, 720 millisecond P95 latency, and the incident resolved. FastAPI reported rollback_executed only after the recorded state change. This is a real Cominty and MCP orchestration workflow with human control and an auditable outcome. The rollback itself changed a simulated sandbox, not production cloud infrastructure.”

At a normal speaking rate this script is about two minutes; allow pauses for the evidence close-ups and title/closing cards.

## Exact recording checklist

1. Confirm the completed database backup remains untouched; use the [sanitized export](evidence/live-execution.json) and five approved screenshots as the video source.
2. Set the recording canvas to 16:9, at least 1080p. Add the “Recorded real Cominty execution; simulated SQLite infrastructure” caption throughout.
3. Create a 0:00 before-state card from the preserved incident, deployment, metric and log values. Mark it “reconstructed from the October 25 evidence snapshot.”
4. Put the original `v2.4.1` deployment and incident start timestamps side by side; show **24.8 seconds**, never the agent's incorrect four seconds or 13 minutes as an accepted fact.
5. Use screenshot 01 with audit IDs 10–16 and proposal `prop-a3349bb80a`; show target `v2.4.0` and “pending.”
6. Use screenshot 02 and audit ID 18; show exactly one `proposal_approved` by `human-reviewer`.
7. Use screenshot 03; show the two message IDs and one shared thread. Show audit IDs 20–23 in sequence.
8. Use screenshot 04 only as the **agent's explanation**; validate the result with audit and SQLite overlays.
9. Use screenshot 05; show final `executed`, `v2.4.0`, `healthy`, `resolved`, 0.3%, 720 ms, and no active runs.
10. Add the README architecture diagram and show the boundary between Cominty reasoning, MCP authorization, human approval, and the simulated store.
11. Review every frame and subtitle for tokens, OAuth client IDs, personal account details, local paths, private hostnames, request/session identifiers and stale UI data. The credits-account screenshot is excluded.
12. Export and watch the full video once for timing, readable text, audio, honest recorded-footage labels, and accurate sandbox wording. Publish only the reviewed video URL in the submission.
