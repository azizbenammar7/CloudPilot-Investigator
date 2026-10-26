# Phase 4C — recorded replay and source-backed postmortem

This branch implements a reviewer workspace over the committed [sanitized October 25 export](evidence/live-execution.json). It is a **historical real Cominty execution against simulated SQLite service state**. The replay and report are read-only projections; they do not use the private completed database, invoke Cominty, reset the sandbox or replay actions against MCP.

## Source contract

`backend/app/replay.py` reads the committed JSON file. Its `snapshot_sha256` identifies the verified private backup from which the sanitized export was made; the private backup is outside Git. Event timestamps are emitted as recorded strings. UTC sorting normalizes offsets, preserves source order for identical times and places absent or malformed timestamps last. The source label and evidence pointer appear for each step.

| Display class | Provenance | Example reference |
| --- | --- | --- |
| Deployment, incident, telemetry, proposal and backend state | SQLite snapshot | `deployments:v2.4.1`, `incidents:INC-1042`, `logs:5`, `proposals:prop-a3349bb80a` |
| Individual authenticated tool reads/calls | MCP audit | `audit:10` through `audit:23` |
| Parent reasoning and subagent steps | Cominty SDK trace saved in SQLite | `agent_runs:1:trace:2` |
| `chat.start`, `chat.send` and final-state milestones | Documented reconstruction anchored to persisted run or audit time | `agent_runs:1`, `agent_runs:2`, `audit:24` |

Log pointers use the one-based order of the sanitized `logs` array because the export has no log row IDs. The SDK parent trace does **not** enumerate nested MCP calls. Its parent-step timestamps precede persisted run timestamps in the export; the clock relationship is not verified. Audit rows have no formal run foreign key, so temporal placement must not be inflated into a verified per-call SDK correlation. The final healthy state has no separate measurement or resolution timestamp; the replay's last event is a reconstruction anchored to audit 24.

The before card uses recorded degraded telemetry (38% errors, 4,800 ms P95, log 5). The after card uses the final snapshot (0.3%, 720 ms, v2.4.0). These are simulated service values. Neither card represents a live production measurement at playback time.

Visual review from a disposable preview database with no Cominty configuration: [desktop replay](screenshots/phase4c-replay-desktop.jpg), [mobile replay](screenshots/phase4c-replay-mobile.jpg), [desktop postmortem](screenshots/phase4c-postmortem-desktop.jpg), [mobile postmortem](screenshots/phase4c-postmortem-mobile.jpg). The preview's Incident Command seed is synthetic and is not the historical source used by these two views.

## Report and access

`GET /api/recorded-replay`, `/api/recorded-postmortem.md` and `/api/recorded-postmortem.html` require the existing `X-Demo-Token` admin guard. They read the committed sanitized file and never query the active SQLite database. The Markdown download contains the UTC chronology, row references, impact, recommendation, human authorization, execution, recovery, uncertainties, original agent inaccuracies and explicitly labeled follow-up recommendations. Printable HTML escapes report text, sends a restrictive content security policy, and supports browser print-to-PDF from the Postmortem view. No server-side PDF renderer is added.

The replay sends only one authenticated GET on entry; step controls do not make network calls. Source details are allowlisted; raw agent summaries, thread/message identifiers, provider payloads and private OAuth records are never returned by these endpoints. A defence-in-depth redactor removes recognizable credentials, emails and absolute paths from event detail text. The committed source itself was already sanitized and separately reviewed for the October 25 evidence package.

## Review and remaining limits

The Incident Command view still owns the live run, decision, reset and local test controls. Safety & Evaluations holds the existing verifier and synthetic evaluation lab. Workspace selection is local React state; entering Replay or Postmortem never starts or continues a paid run. The approval queue and backend authorization checks remain in Incident Command.

This is a single-incident, local reviewer prototype. It does not prove the timeout change was the sole cause, expose a hosted reviewer demo, provide a server-rendered PDF, or establish production impact. Human review of the report is recommended before external publication.

## Security and accuracy review

- The new routes use the existing admin-token dependency. Unauthorized and wrong-token GET requests returned 403 in isolated `TestClient` tests. Read requests left the disposable SQLite file byte-identical. The replay frontend test observed one GET on entry and no requests from step controls.
- The projection emits allowlisted event detail, source labels and references. It omits agent prose, trace payloads, thread/message identifiers and OAuth/session records. HTML escapes content before applying limited formatting. The committed Phase 4C diff leaves `docs/evidence/live-execution.json`, `docs/LIVE_EXECUTION.md` and the completed private database unchanged.
- The projection now refuses a source that loses the verified same-thread, one-approval, one-execution or final-state invariants, rather than generating a confident report from contradictory input. It computes degraded comparison figures from the recorded telemetry row. The 24.8-second gap is checked against the two exact timestamps.
- The inherited approval route, Cominty runtime and MCP write boundary were not changed. [Issue #7](https://github.com/azizbenammar7/CloudPilot-Investigator/issues/7) tracks ignored extra MCP arguments; the observed behavior did not permit unauthorized approval.

Local validation on October 26: **110 backend tests passed**, **17 frontend tests passed**, the frontend production build passed, and the offline safety evaluation passed **22/22** isolated cases. Desktop and mobile views were visually checked in a disposable preview with no Cominty configuration. The printable report was rendered in the browser. A Markdown download response was tested at the API level; a browser download completion and a saved PDF were not independently verified.
