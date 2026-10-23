# Demo runbook: API-driven Proposal → Human Approval → Rollback → Verification

Two paid Cominty runs (`max_steps=8` each). Everything else is local and free.

## Before the demo (not on camera)

1. Fill `COMINTY_API_KEY`, `COMINTY_USER_ID`, `COMINTY_AGENT_ID` in `.env` (docs/COMINTY_SETUP.md step 7), then restart the
   API server: uvicorn reads `--env-file` only at startup.
2. Restart the MCP server if its code changed since it started (briefly drops the public endpoint; the tunnel stays up).
3. Reset the sandbox from the dashboard (admin token). This applies the current seed timeline; audit history is cleared.
4. `backend/.venv/bin/python scripts/preflight.py` must print `Ready`. It makes no Cominty calls.

## On camera (under 3 minutes)

| Time | Action | What the viewer sees (all real data) |
| --- | --- | --- |
| 0:00–0:20 | Intro | "A release broke checkout. CloudPilot recovers it with evidence and a human in the loop." |
| 0:20–0:40 | Dashboard | 38% errors, p95 4.8 s vs 720 ms baseline, v2.4.1 deployed minutes before the first failure. |
| 0:40–1:20 | **Start AI investigation** | Cominty calls `get_incident`, metrics, logs, deployments, then `propose_rollback`. Evidence: 3 attempts × 100 ms timeout + 1.5 s + 3 s backoff = 4.8 s; provider latency unchanged. |
| 1:20–1:40 | Approval queue | Pending proposal `created by mcp-agent`. The agent cannot approve: `decide_proposal` is not an MCP tool. |
| 1:40–2:10 | **Approve**, then **Continue approved agent run** | Same Cominty thread: `get_rollback_proposals` → `execute_approved_rollback` → `verify_service_health`. |
| 2:10–2:40 | Dashboard + Activity tab | v2.4.0, healthy, 0.3% / 720 ms = baseline, incident resolved. Audit: `mcp-agent` proposal, `human-reviewer` approval, `mcp-agent` rollback, each tool call with `client=… session=… rpc=…`. |
| 2:40–2:55 | Close | "Cominty does all reasoning and tool calls. CloudPilot owns the data, the approval gate and the audit trail." |

## Pass criteria (check in the database, not the agent's text)

- Exactly one `proposal_created` (mcp-agent), one `proposal_approved` (human-reviewer), one `rollback_executed` (mcp-agent).
- `service` = v2.4.0 / healthy / 0.3 / 720, incident `resolved`, proposal `executed`, two `agent_runs` rows with `success`.
- Every `tool_call` row names the Cominty OAuth client and a session prefix that appears in the MCP server log at the same UTC time.

If the connector fails, show the error. Never splice in tool events. Rehearse the full flow for free with
`pytest tests/test_agent_runs.py -k workflow`: a scripted test double makes the agent's calls, while the tools, approval gate and audit are the real ones.
