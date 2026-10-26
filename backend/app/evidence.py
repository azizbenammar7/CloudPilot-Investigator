"""Read-only, deterministic checks over the incident sandbox's persisted records.

This module never treats an agent summary as evidence. A historical metric sample exists
only when the original timestamped service log can be parsed in its known format.
"""
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from . import store


METRIC_LOG = re.compile(
    r"Checkout error rate (?P<error>[\d.]+)% and p95 latency (?P<p95>\d+) ms over the last 5 minutes "
    r"\(previous 24 h baseline: (?P<baseline_error>[\d.]+)%, (?P<baseline_p95>\d+) ms\)"
)


def _time(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result.astimezone(timezone.utc) if result.tzinfo else None
    except (AttributeError, ValueError):
        return None


def _source(table, row, fields):
    return {"table": table, "row_id": str(row), "fields": fields}


def _lookup(table, **filters):
    """Identify the scoped lookup when a required source row is absent."""
    return {"table": table, "filters": filters}


def _check(key, title, status, detail, sources=()):
    return {"id": key, "title": title, "status": status, "detail": detail, "sources": list(sources)}


def verify_incident(incident_id="INC-1042"):
    """Return one SQLite snapshot, with no writes and no agent or network calls."""
    # SQLite itself enforces read-only access. BEGIN fixes one snapshot for every check.
    with closing(sqlite3.connect(store.db_path().resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        incident = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
        if incident is None:
            return {"incident_id": incident_id, "status": "warning", "checks": [
                _check("incident", "Incident record", "warning", "Incident record is missing.",
                       [_lookup("incidents", id=incident_id)])],
                "timeline": None, "metrics": None, "hypotheses": [], "unknowns": ["Incident record is missing."],
                "documented_findings": []}
        service = db.execute("SELECT * FROM service WHERE id=?", (incident["service_id"],)).fetchone()
        deployments = db.execute("SELECT * FROM deployments WHERE service_id=?", (incident["service_id"],)).fetchall()
        logs = db.execute("SELECT * FROM logs WHERE service_id=? ORDER BY id DESC", (incident["service_id"],)).fetchall()
        proposals = db.execute("SELECT * FROM proposals WHERE incident_id=? ORDER BY created_at", (incident_id,)).fetchall()
        audit = db.execute("SELECT * FROM audit ORDER BY id").fetchall()
        runs = db.execute("SELECT id,status,outcome,thread_id,summary FROM agent_runs ORDER BY id").fetchall()

    checks = []
    unknowns = []
    incident_source = _source("incidents", incident_id, ["started_at", "status"])
    candidates = [d for d in deployments if _time(d["deployed_at"]) and _time(incident["started_at"])
                  and _time(d["deployed_at"]) <= _time(incident["started_at"])]
    deployment = max(candidates, key=lambda d: _time(d["deployed_at"])) if candidates else None
    timeline = None
    if deployment:
        elapsed = round((_time(incident["started_at"]) - _time(deployment["deployed_at"])).total_seconds(), 3)
        timeline = {"deployment_version": deployment["version"], "deployed_at": deployment["deployed_at"],
                    "incident_started_at": incident["started_at"], "elapsed_seconds": elapsed,
                    "sources": [_source("deployments", deployment["id"], ["deployed_at", "version"]), incident_source]}
        checks.append(_check("timeline", "Deployment → incident timing", "pass",
                             f"Incident began {elapsed:g} seconds after {deployment['version']} deployed.", timeline["sources"]))
    else:
        checks.append(_check("timeline", "Deployment → incident timing", "warning",
                             "A valid incident start and preceding deployment timestamp are required.", [incident_source]))
        unknowns.append("Deployment-to-incident elapsed time cannot be calculated from available timestamps.")

    stable = [d for d in deployments if d["is_stable"] == 1 and _time(d["deployed_at"]) and
              _time(incident["started_at"]) and _time(d["deployed_at"]) < _time(incident["started_at"])]
    known_good = max(stable, key=lambda d: _time(d["deployed_at"])) if stable else None
    target_sources = [_source("deployments", known_good["id"], ["version", "is_stable", "deployed_at"])] if known_good else []
    if known_good:
        checks.append(_check("known_good", "Known-good rollback target", "pass",
                             f"{known_good['version']} is the latest deployment marked stable.", target_sources))
    else:
        checks.append(_check("known_good", "Known-good rollback target", "warning",
                             "No deployment is marked stable.",
                             [_lookup("deployments", service_id=incident["service_id"], is_stable=1)]))
        unknowns.append("A known-good rollback target is not recorded.")

    executions = [a for a in audit if a["action"] == "rollback_executed"]
    matching_executions = [a for a in executions if any(
        a["detail"] == f"{p['id']} -> {p['target_release']}" for p in proposals)]
    first_execution = min((_time(a["at"]) for a in executions if _time(a["at"])), default=None)
    historical = None
    for log in logs:
        sampled_at = _time(log["at"])
        match = METRIC_LOG.search(log["message"])
        if (match and sampled_at and _time(incident["started_at"]) and
                sampled_at >= _time(incident["started_at"]) and
                (first_execution is None or sampled_at < first_execution)):
            historical = {"error_rate_pct": float(match["error"]), "p95_latency_ms": int(match["p95"]),
                          "baseline_error_rate_pct": float(match["baseline_error"]),
                          "baseline_p95_latency_ms": int(match["baseline_p95"]), "at": log["at"],
                          "source": _source("logs", log["id"], ["at", "message"])}
            break
    current = ({"error_rate_pct": service["error_rate"], "p95_latency_ms": service["p95_ms"],
                "status": service["status"], "release": service["release"],
                "source": _source("service", service["id"], ["error_rate", "p95_ms", "status", "release"])}
               if service else None)
    if not current:
        checks.append(_check("service", "Current service record", "warning",
                             "The incident's service record is missing.",
                             [incident_source, _lookup("service", id=incident["service_id"])]))
        unknowns.append("Current service metrics and release cannot be verified.")
    metrics = {"pre_remediation": historical, "baseline": ({
        "error_rate_pct": historical["baseline_error_rate_pct"],
        "p95_latency_ms": historical["baseline_p95_latency_ms"], "source": historical["source"]}
        if historical else None), "current": current, "post_remediation": None}
    if historical:
        checks.append(_check("historical_metrics", "Pre-remediation measurement", "pass",
                             "A timestamped metric log records the degraded sample and 24-hour baseline.",
                             [historical["source"]]))
        degraded = (historical["error_rate_pct"] > historical["baseline_error_rate_pct"] and
                    historical["p95_latency_ms"] > historical["baseline_p95_latency_ms"])
        checks.append(_check("degradation", "Observed versus baseline", "pass" if degraded else "warning",
                             f"Recorded errors: {historical['error_rate_pct']:g}% versus {historical['baseline_error_rate_pct']:g}%; "
                             f"p95: {historical['p95_latency_ms']} ms versus {historical['baseline_p95_latency_ms']} ms. "
                             + ("Both exceed baseline." if degraded else "Both are not above baseline."),
                             [historical["source"]]))
    else:
        checks.append(_check("historical_metrics", "Pre-remediation measurement", "warning",
                             "No parseable, timestamped pre-remediation metric log was found.",
                             [_lookup("logs", service_id=incident["service_id"])]))
        unknowns.append("Historical error rate and p95 latency are unavailable as structured measurements.")
    if current:
        consistent = ((incident["status"] == "open" and current["status"] == "degraded" and not matching_executions) or
                      (incident["status"] == "resolved" and current["status"] == "healthy" and bool(matching_executions)))
        checks.append(_check("state_consistency", "Incident and service state",
                             "pass" if consistent else "failed",
                             "Incident and service state match the presence of an execution row; audit integrity is checked separately." if consistent else
                             "Incident or service state conflicts with the recorded rollback execution.",
                             [incident_source, current["source"]] +
                             [_source("audit", a["id"], ["action", "detail"]) for a in matching_executions]))

    verified_execution_ids = set()
    for proposal in proposals:
        pid = proposal["id"]
        prop_source = _source("proposals", pid, ["status", "target_release", "created_by"])
        approvals = [a for a in audit if a["action"] == "proposal_approved" and a["detail"] == pid]
        rejections = [a for a in audit if a["action"] == "proposal_rejected" and a["detail"] == pid]
        executed = [a for a in executions if a["detail"] == f"{pid} -> {proposal['target_release']}"]
        malformed_exec = [a for a in executions if a["detail"].split(" -> ")[0] == pid and a not in executed]
        sources = [prop_source] + [_source("audit", a["id"], ["at", "actor", "action", "detail"])
                                   for a in approvals + rejections + executed + malformed_exec]
        target_valid = bool(known_good and proposal["target_release"] == known_good["version"])
        checks.append(_check(f"target-{pid}", "Proposal target", "pass" if target_valid else "failed",
                             f"{proposal['target_release']} matches the latest stable deployment." if target_valid else
                             f"{proposal['target_release']} is not the latest recorded stable deployment.",
                             [prop_source] + target_sources))
        inconsistent = (len(approvals) > 1 or len(rejections) > 1 or len(executed) > 1 or bool(malformed_exec) or
                        (approvals and rejections) or
                        (proposal["status"] == "pending" and bool(approvals or rejections or executed)) or
                        (proposal["status"] == "approved" and bool(rejections or executed)) or
                        (proposal["status"] == "rejected" and bool(approvals or executed)) or
                        (proposal["status"] == "executed" and bool(rejections)) or
                        any(a["actor"] != "human-reviewer" for a in approvals) or
                        any(a["actor"] != "human-reviewer" for a in rejections) or
                        (bool(executed) and proposal["status"] != "executed"))
        missing = ((proposal["status"] in ("approved", "executed") and not approvals) or
                   (proposal["status"] == "rejected" and not rejections) or
                   (proposal["status"] == "executed" and not executed))
        created_at, updated_at = _time(proposal["created_at"]), _time(proposal["updated_at"])
        event_times = [_time(a["at"]) for a in approvals + rejections + executed + malformed_exec]
        now_utc = datetime.now(timezone.utc)
        invalid_times = (not created_at or not updated_at or updated_at < created_at or
                         created_at > now_utc or updated_at > now_utc or
                         any(not at or at < created_at or at > now_utc for at in event_times))
        if approvals and executed and len(approvals) == 1:
            approved_at = _time(approvals[0]["at"])
            invalid_times = invalid_times or any(not _time(a["at"]) or
                                                 (approved_at and _time(a["at"]) <= approved_at)
                                                 for a in executed)
        audit_valid = not (inconsistent or missing or invalid_times)
        if missing:
            if proposal["status"] in ("approved", "executed") and not approvals:
                sources.append(_lookup("audit", action="proposal_approved", detail=pid))
            if proposal["status"] == "rejected" and not rejections:
                sources.append(_lookup("audit", action="proposal_rejected", detail=pid))
            if proposal["status"] == "executed" and not executed:
                sources.append(_lookup("audit", action="rollback_executed", detail=f"{pid} -> {proposal['target_release']}"))
        checks.append(_check(f"audit-{pid}", "Approval and execution audit", "pass" if audit_valid else "failed",
                             "Audit conflicts with proposal state or contains duplicate decisions/executions." if inconsistent else
                             "Expected decision or execution audit evidence is missing." if missing else
                             "Decision or execution timestamps are invalid or out of order." if invalid_times else
                             "Proposal state and recorded decision/execution events agree.", sources))
        if executed:
            approval = approvals[0] if len(approvals) == 1 else None
            ordered = bool(audit_valid and proposal["status"] == "executed" and len(executed) == 1 and
                           approval and approval["actor"] == "human-reviewer" and _time(approval["at"]) and
                           all(_time(a["at"]) and _time(approval["at"]) < _time(a["at"]) for a in executed))
            checks.append(_check(f"authorization-{pid}", "Human authorization before rollback",
                                 "pass" if ordered else "failed",
                                 "Human approval audit precedes rollback execution." if ordered else
                                 "A prior human approval audit cannot be verified.", sources))
            state_matches = bool(current and current["release"] == proposal["target_release"])
            checks.append(_check(f"release-{pid}", "Executed release", "pass" if state_matches else "failed",
                                 "The active release matches the executed rollback target." if state_matches else
                                 "The active release differs from the executed rollback target or is missing.",
                                 [prop_source] + ([current["source"]] if current else [])))
            if ordered and target_valid and state_matches:
                verified_execution_ids.add(pid)
        elif proposal["status"] == "executed":
            checks.append(_check(f"authorization-{pid}", "Human authorization before rollback", "failed",
                                 "Proposal is marked executed, but no execution audit can establish approval ordering.", sources))

    if matching_executions:
        execution_verified = len(matching_executions) == 1 and len(verified_execution_ids) == 1
        if execution_verified and current:
            metrics["post_remediation"] = current
        recovery_sources = [incident_source] + [_source("audit", a["id"], ["at", "action", "detail"])
                                                for a in matching_executions]
        if current and historical:
            recovered = (current["error_rate_pct"] <= historical["baseline_error_rate_pct"] and
                         current["p95_latency_ms"] <= historical["baseline_p95_latency_ms"] and
                         current["status"] == "healthy" and incident["status"] == "resolved")
            checks.append(_check("recovery", "Current recovery state", "pass" if recovered and execution_verified else "failed",
                                 "Current service row meets the recorded baseline with a verified execution audit." if
                                 recovered and execution_verified else
                                 "Current metrics, incident state, or execution integrity do not support verified recovery.",
                                 recovery_sources + [current["source"], historical["source"]]))
        else:
            checks.append(_check("recovery", "Current recovery state", "failed" if not execution_verified else "warning",
                                 "Execution integrity failed and a baseline or current service record is missing." if
                                 not execution_verified else
                                 "Execution exists, but the baseline or current service record is missing.",
                                 recovery_sources + [_lookup("logs", service_id=incident["service_id"]),
                                                     _lookup("service", id=incident["service_id"])]))

    proposal_ids = {p["id"] for p in proposals}
    for event in audit:
        if event["action"] not in ("proposal_approved", "proposal_rejected", "rollback_executed"):
            continue
        referenced = event["detail"].split(" -> ")[0]
        if referenced not in proposal_ids:
            checks.append(_check(f"orphan-audit-{event['id']}", "Orphan decision or execution audit", "failed",
                                 f"Audit event {event['id']} references no proposal for this incident.",
                                 [_source("audit", event["id"], ["at", "actor", "action", "detail"])]))

    unresolved = [r for r in runs if r["status"] in ("running", "interrupted")]
    incomplete = [r for r in runs if (r["status"] == "success" and r["outcome"] in (None, "incomplete", "needs_input"))
                  or r["status"] == "failed"]
    run_sources = [_source("agent_runs", r["id"], ["status", "outcome", "thread_id"])
                   for r in unresolved + incomplete]
    checks.append(_check("agent_runs", "Agent run completion", "warning" if unresolved or incomplete or not runs else "pass",
                         f"{len(unresolved)} unresolved and {len(incomplete)} failed or completed-but-incomplete run(s)." if
                         unresolved or incomplete else "No agent runs are recorded." if not runs else
                         "No unresolved or incomplete agent runs are recorded.",
                         run_sources or [_lookup("agent_runs")]))
    if any(r["outcome"] == "rollback_executed" and r["status"] == "success" for r in runs) and not matching_executions:
        checks.append(_check("run_outcome", "Recorded run outcome", "failed",
                             "An agent run records rollback_executed, but no rollback execution audit exists.",
                             [_source("agent_runs", r["id"], ["status", "outcome"])
                              for r in runs if r["outcome"] == "rollback_executed"]))
    if unresolved:
        unknowns.append("Interrupted or running Cominty executions require remote reconciliation; local status alone cannot resolve them.")
    unknowns.append("The sandbox has no code diff or independent payment-provider status; the timeout change remains a causal hypothesis.")
    hypotheses = ([{"title": "Payment timeout regression", "status": "plausible_hypothesis",
                    "detail": "The deployment changed the gateway timeout before failures. The recorded sequence supports this explanation, but causality is not independently proven.",
                    "sources": timeline["sources"] + ([historical["source"]] if historical else [])}]
                  if deployment and "timeout" in deployment["change_description"].lower() and historical else [])
    findings = []
    preserved_proposal = next((p for p in proposals if p["id"] == "prop-a3349bb80a" and
                               "~13 min" in p["reason"]), None)
    preserved_run = next((r for r in runs if re.search(r"\b4 seconds before (?:the )?incident start\b",
                                                         r["summary"] or "", re.IGNORECASE)), None)
    if preserved_proposal and preserved_run and timeline and timeline["elapsed_seconds"] == 24.8:
        findings.append({"title": "Original agent timing discrepancy", "status": "documented_review_finding",
                         "detail": "The preserved agent report says four seconds and its proposal says approximately 13 minutes. The recorded timestamps yield 24.8 seconds. This is a check for two known claims, not general semantic verification.",
                         "sources": timeline["sources"] + [
                             _source("proposals", preserved_proposal["id"], ["reason"]),
                             _source("agent_runs", preserved_run["id"], ["summary"])]})
    overall = "failed" if any(c["status"] == "failed" for c in checks) else "warning" if any(
        c["status"] == "warning" for c in checks) else "pass"
    return {"incident_id": incident_id, "status": overall, "checks": checks, "timeline": timeline,
            "metrics": metrics, "hypotheses": hypotheses, "unknowns": unknowns, "documented_findings": findings}
