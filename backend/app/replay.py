"""Read-only projections of the committed, sanitized October 25 evidence export."""
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parents[2] / "docs/evidence/live-execution.json"
_SENSITIVE = re.compile(r"(?i)(bearer\s+\S+|(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)\s*[:=]\s*\S+|[\w.+-]+@[\w.-]+|(?:/[\w.-]+){3,})")


def clean(value: object) -> str:
    """Defence in depth for display text; never emit raw summaries or trace payloads."""
    return _SENSITIVE.sub("[redacted]", str(value))[:600]


def read_export(path: Path = SOURCE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _date(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except ValueError:
        return None


def order_events(events: list[dict]) -> list[dict]:
    """Stable chronological order; invalid and absent timestamps remain last."""
    return sorted(events, key=lambda event: (_date(event.get("at")) is None,
                                             _date(event.get("at")) or datetime.max.replace(tzinfo=timezone.utc)))


def build_replay(export: dict | None = None) -> dict:
    doc = export if export is not None else read_export()
    state = doc["verified_sandbox_state"]
    # This projection describes one completed execution. Refuse an altered export
    # instead of continuing to state one approval, one rollback, or same-thread execution.
    runs = state["agent_runs"]
    audit = state["audit"]
    approved = [r for r in audit if r["action"] == "proposal_approved" and r["actor"] == "human-reviewer"]
    executed = [r for r in audit if r["action"] == "rollback_executed"]
    if (len(runs) != 2 or [r["kind"] for r in runs] != ["investigate", "continue"] or
            any(r["status"] != "success" for r in runs) or
            not runs[0].get("thread_id") or runs[0]["thread_id"] != runs[1].get("thread_id") or
            len(approved) != 1 or len(executed) != 1 or
            state["proposal"]["status"] != "executed" or state["incident"]["status"] != "resolved"):
        raise ValueError("Sanitized execution no longer matches the verified completed workflow")
    events: list[dict] = []

    def add(at: str | None, title: str, detail: str, provenance: str, refs: list[str], kind: str):
        events.append({"id": f"step-{len(events)+1}", "at": at, "title": title,
                       "detail": clean(detail), "provenance": provenance,
                       "references": refs, "kind": kind})

    deployment = next(d for d in state["deployments"] if d["version"] == "v2.4.1")
    add(deployment["deployed_at"], "v2.4.1 deployed", "checkout-api payment gateway timeout changed from 3000 ms to 100 ms.",
        "SQLite", ["deployments:v2.4.1"], "deployment")
    incident = state["incident"]
    gap = (_date(incident["started_at"]) - _date(deployment["deployed_at"])).total_seconds()
    if gap != 24.8:
        raise ValueError("Sanitized deployment-to-incident gap differs from verified evidence")
    add(incident["started_at"], "Incident began", f"INC-1042 began {gap:g} seconds after the v2.4.1 deployment; timing alone does not prove causality.",
        "SQLite", ["incidents:INC-1042", "deployments:v2.4.1"], "incident")
    add(incident["detected_at"], "Incident detected", "Recorded detection time for INC-1042.",
        "SQLite", ["incidents:INC-1042"], "incident")
    for index, log in enumerate(state["logs"], 1):
        add(log.get("at"), f"{log['severity'].title()} telemetry", log["message"], "SQLite",
            [f"logs:{index}"], "telemetry")
    same_thread = True
    for run in runs:
        for trace_index, trace in enumerate(run.get("trace", []), 1):
            label = "SDK parent tool step" if trace["kind"] == "tool" else "SDK parent reasoning step"
            add(trace.get("started_at"), label,
                f"Recorded Cominty SDK {trace['kind']} step ({trace['status']}); finished {trace.get('finished_at') or 'time unrecorded'}. This is a parent step, not an individual nested MCP call.",
                "Cominty SDK trace", [f"agent_runs:{run['id']}:trace:{trace_index}"], "sdk_trace")
        title = "Cominty chat.start investigation" if run["kind"] == "investigate" else "Cominty chat.send continuation"
        detail = ("Persisted successful investigation run; the SDK trace records parent steps, not individual nested MCP calls."
                  if run["kind"] == "investigate" else
                  f"Persisted successful continuation; same thread as investigation: {'verified' if same_thread else 'unverified'}. The SDK trace does not enumerate nested MCP calls.")
        add(run["created_at"], title, detail, "Documented reconstruction",
            [f"agent_runs:{run['id']}", "Cominty SDK trace:parent steps"], "agent")
    proposal = state["proposal"]
    add(proposal["created_at"], "Agent rollback proposal", "Cominty-origin proposal targets v2.4.0; original reason contains an inaccurate ~13 minute gap. Actual deployment-to-incident gap: 24.8 seconds.",
        "SQLite", [f"proposals:{proposal['id']}", "audit:15", "audit:16"], "proposal")
    actions = {
        "tool_call": lambda row: (f"MCP evidence read: {row['tool']}" if row["tool"].startswith("get_") else
                                  "MCP health verification read" if row["tool"] == "verify_service_health" else
                                  f"MCP action call: {row['tool']}"),
        "proposal_approved": lambda row: "Human approval recorded",
        "rollback_executed": lambda row: "Rollback executed in sandbox",
        "agent_run_success": lambda row: "Cominty run completed",
        "agent_run_running": lambda row: "Cominty run recorded as running",
        "proposal_created": lambda row: "Proposal creation audited",
    }
    for row in audit:
        if row["action"] not in actions:
            continue
        action = row["action"]
        if action == "tool_call":
            tool = row["tool"]
            detail = f"Authenticated MCP audit records {tool}. No individual nested SDK trace entry is claimed."
            if tool == "verify_service_health":
                detail += " Final state is verified separately from the SQLite snapshot."
            provenance = "MCP audit"
        elif action == "proposal_approved":
            detail = "Exactly one human-reviewer approval appears in the sanitized audit."
            provenance = "SQLite"
        elif action == "rollback_executed":
            detail = "One rollback_executed audit row follows the approved MCP call; target v2.4.0."
            provenance = "SQLite"
        else:
            detail = f"Persisted backend audit action: {action}."
            provenance = "SQLite"
        add(row["at"], actions[action](row), detail, provenance, [f"audit:{row['id']}"], action)
    last = next(row for row in state["audit"] if row["id"] == 24)
    add(last["at"], "Final recorded resolution state", "The final SQLite snapshot shows incident resolved and checkout-api healthy on v2.4.0. This is anchored to run-success audit time; no separate resolution timestamp was exported.",
        "Documented reconstruction", ["audit:24", "incidents:INC-1042", "service:checkout-api"], "resolution")
    ordered = order_events(events)
    degraded = next((re.search(r"Checkout error rate (\d+(?:\.\d+)?)% and p95 latency (\d+) ms", log["message"])
                     for log in state["logs"] if "Checkout error rate" in log["message"]), None)
    if degraded is None:
        raise ValueError("Degraded telemetry missing from sanitized export")
    return {"scope": "Recorded October 25 Cominty execution against a simulated SQLite service; read-only playback.",
            "snapshot_sha256": doc["source"]["snapshot_sha256"], "events": ordered,
            "comparison": {"before": {"release": deployment["version"], "error_rate_pct": float(degraded.group(1)), "p95_ms": int(degraded.group(2)),
                                      "source": "logs:5; degraded telemetry over the recorded preceding five minutes"},
                           "after": {"release": state["service"]["release"], "error_rate_pct": state["service"]["error_rate"],
                                     "p95_ms": state["service"]["p95_ms"], "source": "final SQLite service snapshot; measurement time not exported"}},
            "limitations": ["SDK parent trace does not enumerate individual nested MCP calls; MCP details come from audit rows.",
                            "SDK parent trace timestamps precede the persisted run timestamps in this export; their clock relationship is unverified.",
                            "Audit rows have no formal run foreign key; relative windows support chronology, not a stronger per-call correlation.",
                            "Final recovery values are simulated sandbox values, not production measurements."]}


def markdown_report(export: dict | None = None) -> str:
    doc = export if export is not None else read_export()
    replay = build_replay(doc)
    state = doc["verified_sandbox_state"]
    chronology = "\n".join(f"| {e['at'] or 'Time unrecorded'} | {e['title']} | {e['provenance']} | {', '.join(e['references'])} |"
                           for e in replay["events"])
    return f"""# INC-1042 — recorded incident postmortem

**Evidence scope:** Sanitized export of the October 25, 2026 completed Cominty workflow in a simulated SQLite sandbox. Snapshot SHA-256: `{replay['snapshot_sha256']}`. This report is generated from committed read-only evidence, not a live run.

## Executive summary

checkout-api became degraded after deployment v2.4.1 reduced the payment gateway timeout to 100 ms. A real Cominty Managed Agent investigated with MCP reads, proposed rollback to v2.4.0, and paused for one recorded human approval. A same-thread Cominty continuation then called the MCP rollback and health-verification tools. The final sandbox snapshot records v2.4.0, healthy service, and resolved incident. [deployments:v2.4.1; audit:10–24; agent_runs:1–2; service:checkout-api]

## Incident impact

Recorded simulated telemetry: 38% checkout errors and 4,800 ms P95 latency over the preceding five minutes, compared with baseline 0.3% and 720 ms. The export does not establish affected customer counts or production impact. [logs:5]

## UTC chronology and provenance

| Exact recorded UTC timestamp | Event | Provenance | Evidence reference |
| --- | --- | --- | --- |
{chronology}

## Evidence and agent recommendation

The deployment occurred 24.8 seconds before incident start. Logs record 100 ms payment timeouts, retries and a checkout 504. The agent proposed the previously stable v2.4.0 release. The original proposal reason is preserved in the evidence export, but its ~13 minute timing statement is inaccurate. [deployments:v2.4.1; incidents:INC-1042; logs:1–6; proposals:{state['proposal']['id']}]

## Human authorization and remediation

Audit 18 records one `proposal_approved` by `human-reviewer`. The continuation shares the investigation thread according to the two persisted run records. Audit 21 records `execute_approved_rollback`; audit 22 records one `rollback_executed`; audit 23 records `verify_service_health`. The SDK trace has parent steps only and does not prove an individual nested MCP trace entry. [audit:18; agent_runs:1–2; audit:21–23]

## Recorded recovery state

The final SQLite snapshot shows proposal executed, incident resolved, checkout-api healthy on v2.4.0, 0.3% error rate and 720 ms P95 latency. No separate final measurement or resolution timestamp was exported. [proposals:{state['proposal']['id']}; incidents:INC-1042; service:checkout-api]

## Root-cause hypothesis and uncertainty

The timeout reduction is a strong hypothesis given temporal order, failure logs and recovery after rollback. No code diff or independent payment-provider status was retrieved, so the record does not prove sole causality or predict production outcomes. [deployments:v2.4.1; logs:1–6; service:checkout-api]

## Agent inaccuracies

The original investigation report said the deployment was four seconds before incident start; the proposal reason said approximately 13 minutes. Both conflict with the recorded 24.8-second gap. Those original agent records have not been rewritten. [agent_runs:1; proposals:{state['proposal']['id']}; deployments:v2.4.1; incidents:INC-1042]

## Follow-up recommendations

- **Recommendation:** Add a timestamp-difference check before agent conclusions are presented as fact.
- **Recommendation:** Add direct configuration diff and independent provider status evidence before confirming a root cause.
- **Recommendation:** Reject unexpected MCP arguments at the protocol boundary; this is hardening, not evidence of unauthorized approval.
- **Recommendation:** Capture explicit source-to-run correlation IDs and a final measurement timestamp in future runs.

## Evidence limitations

""" + "\n".join(f"- {item}" for item in replay["limitations"]) + "\n"


def html_report(export: dict | None = None) -> str:
    markdown = markdown_report(export)
    # Render a deliberately small Markdown subset with escaped source text, suitable for print/PDF.
    lines = []
    in_table = False
    for raw in markdown.splitlines():
        line = escape(raw)
        line = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", line)
        line = re.sub(r"`([^`]+)`", r"<code>\1</code>", line)
        if line.startswith("| "):
            if "---" in line and line.count("|") > 2:
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not in_table:
                lines.append("<table><thead><tr>" + "".join(f"<th scope='col'>{c}</th>" for c in cells) + "</tr></thead><tbody>")
                in_table = True
            else:
                lines.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
            continue
        if in_table:
            lines.append("</tbody></table>")
            in_table = False
        if line.startswith("# "):
            lines.append(f"<h1>{line[2:]}</h1>")
        elif line.startswith("## "):
            lines.append(f"<h2>{line[3:]}</h2>")
        elif line.startswith("- "):
            lines.append(f"<p class='recommendation'>{line[2:]}</p>")
        elif line:
            lines.append(f"<p>{line}</p>")
    if in_table:
        lines.append("</tbody></table>")
    body = "\n".join(lines)
    return f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>INC-1042 Postmortem</title><style>body{{font:15px/1.65 system-ui,sans-serif;color:#1d2a36;max-width:900px;margin:3rem auto;padding:0 1.5rem}}h1{{font-size:2.2rem;border-bottom:5px solid #40b99d;padding-bottom:1rem}}h2{{margin-top:2.2rem;color:#176d61}}p{{margin:.7rem 0}}code{{font-size:.85em;background:#edf4f2;padding:2px 4px;overflow-wrap:anywhere;word-break:break-word}}table{{border-collapse:collapse;table-layout:fixed;width:100%;font-size:10px}}th,td{{padding:7px;border:1px solid #d7e2e7;vertical-align:top;overflow-wrap:anywhere;word-break:break-word}}th{{background:#e7f2ef;text-align:left}}th:first-child{{width:33%}}th:nth-child(2){{width:28%}}th:nth-child(3){{width:16%}}th:nth-child(4){{width:23%}}tr:nth-child(even){{background:#f3f8f7}}.recommendation{{border-left:3px solid #40b99d;padding-left:12px}}@page{{size:A4;margin:17mm}}@media print{{body{{margin:0;max-width:none;padding:0}}h2{{break-after:avoid}}p{{break-inside:avoid}}tr{{break-inside:avoid}}thead{{display:table-header-group}}}}</style></head><body>{body}</body></html>"
