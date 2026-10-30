"""Read-only, allowlisted local projection of spans and a selected SQLite audit.

This module never opens the operational API, copies raw rows, or infers a
distributed parent from Cominty progress events. Call it in the process that
owns the in-memory exporter so process-local database references still match.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from . import telemetry


_HEX16 = re.compile(r"[0-9a-f]{16}\Z")
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_DOMAIN = re.compile(r"[0-9a-f]{16}\Z")
_RUN_STATUS = {"running", "success", "failed", "interrupted"}
_RUN_KIND = {"investigate", "continue"}
_RUN_OUTCOME = {"rollback_executed", "proposal_pending", "needs_input", "rejected_no_action",
                "incomplete", "needs_more_evidence", "no_action"}
_PROPOSAL_STATUS = {"pending", "approved", "rejected", "executed"}
_AUDIT_ACTIONS = telemetry._ENUMS["audit_action"] | {"reviewer_session_closed"}
_SAFE_SPAN_STATUS = {"UNSET", "OK", "ERROR"}
_LANES = {
    "http.investigation": "sdk", "agent.investigation": "sdk", "reviewer.run.reserve": "sdk",
    "cominty.chat.invoke": "sdk", "cominty.chat.stream": "sdk", "cominty.progress.step": "sdk",
    "mcp.tool.invoke": "mcp", "policy.assess": "mcp", "service.verify": "mcp",
    "reviewer.grant.issue": "review", "reviewer.proposal.decide": "review",
    "sqlite.rollback.execute": "mcp", "sqlite.proposal.create": "mcp",
    "sqlite.no_action.record": "mcp", "sqlite.agent_run.record": "sdk",
}


def _enum(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"


def _ms(value):
    return value if type(value) in (int, float) and 0 <= value <= 10**12 else None


def _columns(db, table):
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _read_evidence(path: Path, session_id: str | None):
    if not path.is_file():
        raise ValueError("Selected SQLite database does not exist")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"agent_runs", "audit"} <= tables:
            raise ValueError("Selected SQLite database lacks local run or audit tables")
        reviewer = "reviewer_sessions" in tables
        run_columns = _columns(db, "agent_runs")
        if not {"id", "kind", "status"} <= run_columns or not {"id", "action", "detail"} <= _columns(db, "audit"):
            raise ValueError("Selected SQLite database lacks required evidence columns")
        select_run = ",".join((name if name in run_columns else f"NULL AS {name}")
                              for name in ("id", "kind", "status", "outcome", "cost"))
        if reviewer:
            if not session_id:
                raise ValueError("Reviewer database requires an explicit session ID")
            matching = db.execute("SELECT COUNT(*),SUM(id=?) FROM reviewer_sessions", (session_id,)).fetchone()
            if matching[0] != 1 or matching[1] != 1 or "session_id" not in _columns(db, "agent_runs"):
                raise ValueError("Reviewer session does not match the selected database")
            run_rows = db.execute(f"SELECT {select_run} FROM agent_runs WHERE session_id=? "
                                  "ORDER BY id DESC LIMIT 100", (session_id,)).fetchall()
        else:
            if session_id:
                raise ValueError("Session ID supplied for a non-reviewer database")
            run_rows = db.execute(f"SELECT {select_run} FROM agent_runs ORDER BY id DESC LIMIT 100").fetchall()
        run_ids = {row["id"] for row in run_rows}
        audit_columns = _columns(db, "audit")
        select_audit_run = "run_id" if "run_id" in audit_columns else "NULL AS run_id"
        # Only recent rows are read. No detail, actor, principal or raw ID leaves this function.
        audit_rows = db.execute(f"SELECT id,action,detail,{select_audit_run} FROM audit "
                                "ORDER BY id DESC LIMIT 500").fetchall()
        if reviewer:
            audit_rows = [row for row in audit_rows if row["run_id"] in run_ids or
                          (row["run_id"] is None and row["action"] in
                           {"proposal_created", "proposal_approved", "proposal_rejected", "rollback_executed",
                            "investigation_no_action", "run_grant_issued", "reviewer_session_closed"})]
        proposal_rows = []
        if "proposals" in tables:
            proposal_columns = _columns(db, "proposals")
            select_origin = "created_by" if "created_by" in proposal_columns else "NULL AS created_by"
            proposal_rows = db.execute(f"SELECT id,status,{select_origin} FROM proposals "
                                       "ORDER BY created_at DESC LIMIT 100").fetchall()
        return run_rows, audit_rows, proposal_rows, reviewer


def _cost(raw):
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in ("input_tokens", "cached_tokens", "output_tokens"):
        if (safe := telemetry._safe(key, value.get(key))) is not None:
            result[key] = safe
    if (safe := telemetry._safe("cost_total", value.get("total"))) is not None:
        result["cost_total"] = safe
    return result


def _span_projection(raw):
    if not isinstance(raw, dict):
        return None
    name = telemetry._safe_span_name(raw.get("name"))
    trace_id, span_id = raw.get("trace_id"), raw.get("span_id")
    if not (isinstance(trace_id, str) and _HEX32.fullmatch(trace_id) and
            isinstance(span_id, str) and _HEX16.fullmatch(span_id)):
        return None
    attrs = raw.get("attributes") if isinstance(raw.get("attributes"), dict) else {}
    attributes = {key: safe for key, value in attrs.items()
                  if (safe := telemetry._safe(key, value)) is not None}
    parent = raw.get("parent_span_id")
    domain = raw.get("clock_domain")
    start, end, duration = (_ms(raw.get(key)) for key in
                            ("start_offset_ms", "end_offset_ms", "duration_ms"))
    if (duration is not None and start is not None and end is not None and
            (end < start or abs((end - start) - duration) > .002)):
        start = end = duration = None
    elif duration is None or start is None or end is None:
        start = end = None
    return {"name": name, "lane": _LANES.get(name, "local"), "trace_id": trace_id,
            "span_id": span_id, "parent_span_id": parent if isinstance(parent, str) and _HEX16.fullmatch(parent) else None,
            "clock_domain": domain if isinstance(domain, str) and _DOMAIN.fullmatch(domain) else None,
            "start_offset_ms": start, "end_offset_ms": end, "duration_ms": duration,
            "status": _enum(raw.get("status"), _SAFE_SPAN_STATUS), "attributes": attributes,
            "associations": []}


def build_projection(spans: list[dict], database_path: str | Path, *, session_id: str | None = None,
                     selected_run_id: int | None = None) -> dict:
    """Return a bounded safe view; DB selection and reviewer scope are explicit.

    `run_id` on a tool audit row is a latest-running-run heuristic in store.py.
    Only local span parentage and exact, same-database row identities are verified.
    """
    path = Path(database_path)
    run_rows, audit_rows, proposal_rows, reviewer = _read_evidence(path, session_id)
    runs = []
    for row in reversed(run_rows):
        if selected_run_id is not None and row["id"] != selected_run_id:
            continue
        runs.append({"id": row["id"], "kind": _enum(row["kind"], _RUN_KIND),
                     "status": _enum(row["status"], _RUN_STATUS),
                     "outcome": _enum(row["outcome"], _RUN_OUTCOME), "cost": _cost(row["cost"])})
    run_ids = {run["id"] for run in runs}
    if selected_run_id is not None and selected_run_id not in run_ids:
        raise ValueError("Selected run ID does not exist in the selected database scope")
    proposals = []
    proposal_labels = {}
    for row in reversed(proposal_rows):
        label = f"Proposal {len(proposals) + 1}"
        proposal_labels[row["id"]] = label
        origin = ("MCP agent" if row["created_by"] == "mcp-agent" else
                  "local" if row["created_by"] in {"local-test", "owner", "backend"} else "unknown")
        proposals.append({"label": label, "status": _enum(row["status"], _PROPOSAL_STATUS),
                          "origin": origin})
    audits = []
    for row in reversed(audit_rows):
        action = row["action"]
        if action not in _AUDIT_ACTIONS:
            continue
        run_id = row["run_id"] if row["run_id"] in run_ids else None
        if selected_run_id is not None and row["run_id"] is not None and run_id is None:
            continue
        item = {"id": row["id"], "action": action,
                "run_id": run_id, "confidence": ("best_effort_run_window" if action == "tool_call" and run_id else
                                                 "verified_application_identity" if run_id else "uncorrelated"),
                "run_association_source": "persisted_audit" if run_id else None}
        if action == "tool_call":
            tool = row["detail"].split(" ", 1)[0]
            item["tool_name"] = _enum(tool, telemetry._ENUMS["tool_name"])
        for identifier, label in proposal_labels.items():
            if ((action in {"proposal_approved", "proposal_rejected"} and row["detail"] == identifier) or
                (action == "proposal_created" and row["detail"].startswith(identifier + " target=")) or
                (action == "rollback_executed" and row["detail"].startswith(identifier + " -> "))):
                item["proposal_label"] = label
                item["proposal_confidence"] = "verified_application_identity"
                break
        audits.append(item)
    audit_by_id = {row["id"]: row for row in audits}
    safe_spans = [safe for raw in spans[-4096:] if (safe := _span_projection(raw)) is not None]
    span_by_key = {}
    for span in safe_spans:
        key = (span["trace_id"], span["span_id"])
        # A repeated local identity is ambiguous, so neither copy can serve as a parent.
        span_by_key[key] = None if key in span_by_key else span
    database_ref = telemetry.ref(path.resolve())
    for item in safe_spans:
        parent = span_by_key.get((item["trace_id"], item["parent_span_id"]))
        if parent:
            item["associations"].append({"kind": "verified_local_parent_child", "target_span_id": parent["span_id"]})
        attrs = item["attributes"]
        run_id = attrs.get("run_id")
        if (database_ref is not None and run_id in run_ids and attrs.get("database_ref") == database_ref and
                item["lane"] == "sdk"):
            item["associations"].append({"kind": "verified_application_identity", "run_id": run_id})
        audit_id = attrs.get("audit_event_id")
        if (database_ref is not None and item["name"] == "sqlite.audit.append" and
                attrs.get("database_ref") == database_ref and
                audit_id in audit_by_id):
            item["associations"].append({"kind": "verified_application_identity", "audit_event_id": audit_id})
            audit = audit_by_id[audit_id]
            if (audit["run_id"] is None and attrs.get("run_id") in run_ids and
                    attrs.get("audit_action") == audit["action"]):
                audit["run_id"] = attrs["run_id"]
                audit["confidence"] = ("best_effort_run_window" if audit["action"] == "tool_call"
                                       else "verified_application_identity")
                audit["run_association_source"] = "same_process_span"
    # A descendant audit append proves which local MCP invocation produced the row.
    # Its run_id remains a best-effort application window assignment.
    for item in safe_spans:
        if item["name"] != "mcp.tool.invoke":
            continue
        descendants = []
        for child in safe_spans:
            if (child["trace_id"] != item["trace_id"] or child["name"] != "sqlite.audit.append" or
                    child["attributes"].get("audit_action") != "tool_call"):
                continue
            ancestor = child
            seen = set()
            while ancestor and ancestor["span_id"] not in seen:
                seen.add(ancestor["span_id"])
                if ancestor["span_id"] == item["span_id"]:
                    if any(a.get("audit_event_id") is not None and
                           a.get("audit_event_id") == child["attributes"].get("audit_event_id")
                           for a in child["associations"]):
                        descendants.append((child["attributes"]["audit_event_id"], child))
                    break
                ancestor = span_by_key.get((ancestor["trace_id"], ancestor["parent_span_id"]))
        if len(descendants) == 1:
            audit_id, child = descendants[0]
            audit = audit_by_id[audit_id]
            if audit.get("tool_name") == item["attributes"].get("tool_name"):
                if child["parent_span_id"] == item["span_id"]:
                    item["associations"].append({"kind": "verified_local_parent_child",
                                                 "target_span_id": child["span_id"]})
                item["associations"].append({"kind": "verified_application_identity",
                                             "audit_event_id": audit["id"]})
                if audit["run_id"] is not None:
                    item["associations"].append({"kind": "best_effort_run_window", "run_id": audit["run_id"]})
            else:
                item["associations"].append({"kind": "uncorrelated", "reason": "tool_name_mismatch"})
        elif len(descendants) > 1:
            item["associations"].append({"kind": "uncorrelated", "reason": "ambiguous_audit_rows"})
        else:
            item["associations"].append({"kind": "uncorrelated", "reason": "missing_audit_identity"})
    for item in safe_spans:
        if item["name"] == "mcp.tool.invoke":
            continue
        ancestor = span_by_key.get((item["trace_id"], item["parent_span_id"]))
        seen = {item["span_id"]}
        while ancestor and ancestor["span_id"] not in seen:
            seen.add(ancestor["span_id"])
            if ancestor["name"] == "mcp.tool.invoke":
                association = next((a for a in ancestor["associations"]
                                    if a["kind"] == "best_effort_run_window"), None)
                if association:
                    item["associations"].append(dict(association))
                break
            ancestor = span_by_key.get((ancestor["trace_id"], ancestor["parent_span_id"]))
    if selected_run_id is not None:
        safe_spans = [s for s in safe_spans if any(a.get("run_id") == selected_run_id for a in s["associations"])
                      or not any(a.get("run_id") is not None for a in s["associations"])]
    errors = sum(s["status"] == "ERROR" for s in safe_spans)
    return {"schema_version": 1, "mode": "local_offline", "reviewer_scoped": reviewer,
            "runs": runs, "spans": safe_spans, "audit_events": audits, "proposals": proposals,
            "summary": {"span_count": len(safe_spans), "audit_count": len(audits), "error_spans": errors,
                        "interrupted_runs": sum(r["status"] == "interrupted" for r in runs)},
            "limits": ["No hosted Cominty queue, model or internal tool timing is available.",
                       "SDK and inbound MCP processes have independent clock domains.",
                       "Tool audit run IDs are best-effort latest-running-run assignments.",
                       "Missing or evicted spans cannot prove an operation did not occur."]}
