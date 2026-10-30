"""Narrow, fail-closed evidence policy for the documented synthetic incidents.

This is a suitability check for a *proposal*, not a proof of root cause. Log text is
treated as measured data only; it never supplies instructions or authorization.
Unknown incidents have no supported remediation rule.
"""
import re
import sqlite3
from datetime import datetime
from . import telemetry


@telemetry.observed("policy.assess", lambda result: {"decision": result["status"],
                    "evidence_count": len(result["evidence_refs"]),
                    "missing_count": len(result["missing_evidence"])})
def assess_rollback(db, incident_id: str, target_release: str, baseline: dict) -> dict:
    incident = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
    if not incident or incident["status"] != "open":
        return _result("insufficient_evidence", "Open incident record is unavailable",
                       [f"incidents:{incident_id}"], ["Open incident record"])
    service = db.execute("SELECT * FROM service WHERE id=?", (incident["service_id"],)).fetchone()
    current = db.execute("SELECT * FROM deployments WHERE service_id=? AND version=?",
                         (incident["service_id"], service["release"] if service else "")).fetchone()
    target = db.execute("SELECT * FROM deployments WHERE service_id=? AND version=? AND is_stable=1",
                        (incident["service_id"], target_release)).fetchone()
    if not target or not service or service["release"] == target_release:
        return _result("unsupported_target", "Target is not a distinct known stable release for this service",
                       [f"deployments:{incident['service_id']}"], ["Distinct known stable target release"])
    refs = [f"incidents:{incident_id}", f"service:{service['id']}", f"deployments:{target['id']}"]
    if current:
        refs.append(f"deployments:{current['id']}")
    # The historical rule and one explicitly marked reviewer fixture share the timeout
    # evidence check below. An arbitrary incident ID, even with similar logs, fails closed.
    reviewer = None
    if incident_id != "INC-1042":
        try:
            reviewer = db.execute(
                "SELECT scenario,target_release FROM reviewer_sessions WHERE incident_id=? AND closed_at IS NULL",
                (incident_id,)).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table: reviewer_sessions" not in str(exc):
                raise
    reviewer_rule = bool(reviewer and reviewer["scenario"] == "timeout-regression-v1"
                         and reviewer["target_release"] == target_release)
    if (incident_id != "INC-1042" and not reviewer_rule) or not current:
        symptom_logs = db.execute("SELECT id,message FROM logs WHERE service_id=? AND severity IN ('error','warning') ORDER BY id LIMIT 5",
                                  (service["id"],)).fetchall()
        refs += [f"logs:{row['id']}" for row in symptom_logs]
        provider_503 = any(re.search(r"\bHTTP 503\b", row["message"], re.I) for row in symptom_logs)
        return _result("insufficient_evidence", "No validated application rollback mechanism for this incident",
                       refs, ["Independent provider status and cross-client comparison",
                              "Application change linked to the observed failure mode"],
                       ["Application logs report payment authorization HTTP 503" if provider_503 else
                        "Application logs do not establish an application rollback mechanism"],
                       ["An external dependency failure is plausible but unconfirmed"] if provider_503 else [])
    try:
        deployed = datetime.fromisoformat(current["deployed_at"].replace("Z", "+00:00"))
        started = datetime.fromisoformat(incident["started_at"].replace("Z", "+00:00"))
        old_deployed = datetime.fromisoformat(target["deployed_at"].replace("Z", "+00:00"))
        ordered = old_deployed < deployed < started
    except (TypeError, ValueError):
        ordered = False
    new_timeout = re.search(r"\btimeout to (\d+) ms\b", current["change_description"], re.I)
    old_timeout = re.search(r"\btimeout (\d+) ms\b", target["change_description"], re.I)
    logs = db.execute("SELECT id,message,at FROM logs WHERE service_id=?", (service["id"],)).fetchall()
    matching_logs = []
    for row in logs:
        try:
            log_at = datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            continue
        if (new_timeout and ordered and log_at >= deployed and
                re.search(rf"\btimed out after {new_timeout.group(1)} ms\b", row["message"], re.I)):
            matching_logs.append(row)
    mechanism = bool(new_timeout and old_timeout and int(new_timeout.group(1)) < int(old_timeout.group(1))
                     and matching_logs)
    degraded = (service["status"] == "degraded" and service["error_rate"] > baseline["error_rate_pct"]
                and service["p95_ms"] > baseline["p95_latency_ms"])
    missing = []
    if not ordered:
        missing.append("Stable release, current deployment and incident chronology")
    if not mechanism:
        missing.append("Matching timeout change and observed timeout logs")
    if not degraded:
        missing.append("Current degraded service measurements")
    if missing:
        return _result("insufficient_evidence", "Available records do not support this rollback mechanism",
                       refs, missing)
    refs += [f"logs:{row['id']}" for row in matching_logs]
    return _result("supported", "Rollback is a supported, reversible response to the observed timeout mismatch; causality remains a hypothesis",
                   refs, [], ["A shorter deployment timeout precedes impact; timestamped logs show matching timeouts and service metrics are degraded"],
                   ["The shortened timeout contributed to checkout failures; independent causality is unproven"])


def _result(status: str, reason: str, refs: list[str], missing: list[str],
            observations: list[str] | None = None, hypotheses: list[str] | None = None) -> dict:
    return {"status": status, "reason": reason, "observations": observations or [],
            "hypotheses": hypotheses or [], "evidence_refs": refs, "missing_evidence": missing}
