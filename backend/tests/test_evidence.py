"""Verification checks use persisted sandbox rows, never agent prose."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import evidence, store
from app.api import app


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "evidence.sqlite"))
    store.initialize()


def check(result, key):
    return next(item for item in result["checks"] if item["id"] == key)


def completed_rollback():
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "timeout regression")
    store.decide_proposal(proposal["id"], True)
    store.execute_approved_rollback(proposal["id"])
    return proposal["id"]


def test_timeline_calculates_24_point_8_seconds_from_stored_timestamps():
    result = evidence.verify_incident()
    assert result["timeline"]["elapsed_seconds"] == 24.8
    assert check(result, "timeline")["status"] == "pass"
    assert {source["table"] for source in result["timeline"]["sources"]} == {"deployments", "incidents"}
    assert result["documented_findings"] == []  # Never attribute the historic agent error to a new seed.


def test_timeline_normalizes_timezones_and_does_not_infer_missing_history():
    with store.conn(write=True) as db:
        db.execute("UPDATE deployments SET deployed_at='2026-10-23T19:04:16.080+02:00' WHERE version='v2.4.1'")
        db.execute("UPDATE incidents SET started_at='2026-10-23T17:04:40.880Z' WHERE id='INC-1042'")
    assert evidence.verify_incident()["timeline"]["elapsed_seconds"] == 24.8
    with store.conn(write=True) as db:
        db.execute("UPDATE deployments SET deployed_at='bad timestamp' WHERE version='v2.4.1'")
        db.execute("UPDATE deployments SET deployed_at='bad timestamp' WHERE version='v2.4.0'")
    result = evidence.verify_incident()
    assert result["timeline"] is None
    assert check(result, "timeline")["status"] == "warning"


def test_documented_timing_discrepancy_requires_preserved_claims():
    with store.conn(write=True) as db:
        db.execute("INSERT INTO proposals (id,incident_id,target_release,reason,status,created_at,updated_at,created_by) "
                   "VALUES (?,?,?,?,?,?,?,?)", ("prop-a3349bb80a", "INC-1042", "v2.4.0",
                   "Failures began ~13 min after deployment", "pending", store.now(), store.now(), "mcp-agent"))
        db.execute("INSERT INTO agent_runs (thread_id,kind,status,summary,created_at) VALUES (?,?,?,?,?)",
                   ("historic-thread", "investigate", "success", "Deployment was 4 seconds before incident start", store.now()))
    result = evidence.verify_incident()
    assert len(result["documented_findings"]) == 1
    sources = result["documented_findings"][0]["sources"]
    assert {s.get("table") for s in sources} >= {"proposals", "agent_runs"}
    with store.conn(write=True) as db:
        db.execute("UPDATE proposals SET reason='No chronology claim' WHERE id='prop-a3349bb80a'")
    assert evidence.verify_incident()["documented_findings"] == []


def test_completed_rollback_checks_order_target_and_real_metrics():
    pid = completed_rollback()
    result = evidence.verify_incident()
    assert check(result, f"target-{pid}")["status"] == "pass"
    assert check(result, f"authorization-{pid}")["status"] == "pass"
    assert check(result, f"audit-{pid}")["status"] == "pass"
    assert check(result, "recovery")["status"] == "pass"
    assert result["metrics"]["pre_remediation"]["error_rate_pct"] == 38
    assert result["metrics"]["pre_remediation"]["p95_latency_ms"] == 4800
    assert result["metrics"]["post_remediation"]["error_rate_pct"] == 0.3
    assert result["metrics"]["post_remediation"]["p95_latency_ms"] == 720
    assert result["metrics"]["baseline"]["source"]["table"] == "logs"
    assert check(result, "degradation")["status"] == "pass"
    assert "38" in check(result, "degradation")["detail"]


def test_resolved_incident_without_execution_is_state_contradiction():
    with store.conn(write=True) as db:
        db.execute("UPDATE incidents SET status='resolved' WHERE id='INC-1042'")
        db.execute("UPDATE service SET status='healthy' WHERE id='checkout-api'")
    result = evidence.verify_incident()
    assert check(result, "state_consistency")["status"] == "failed"
    assert {source["table"] for source in check(result, "state_consistency")["sources"]} == {"incidents", "service"}


def test_missing_or_late_human_approval_fails_authorization():
    pid = completed_rollback()
    with store.conn(write=True) as db:
        db.execute("DELETE FROM audit WHERE action='proposal_approved' AND detail=?", (pid,))
    result = evidence.verify_incident()
    assert check(result, f"authorization-{pid}")["status"] == "failed"
    assert check(result, f"audit-{pid}")["status"] == "failed"
    assert check(result, "recovery")["status"] == "failed"

    with store.conn(write=True) as db:
        execution = db.execute("SELECT at FROM audit WHERE action='rollback_executed'").fetchone()[0]
        late = (datetime.fromisoformat(execution) + timedelta(seconds=1)).isoformat()
        db.execute("INSERT INTO audit (at,actor,action,detail) VALUES (?,?,?,?)",
                   (late, "human-reviewer", "proposal_approved", pid))
    assert check(evidence.verify_incident(), f"authorization-{pid}")["status"] == "failed"


def test_approved_proposal_without_human_audit_is_integrity_failure():
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "reviewed evidence")
    store.decide_proposal(proposal["id"], True)
    with store.conn(write=True) as db:
        db.execute("DELETE FROM audit WHERE action='proposal_approved' AND detail=?", (proposal["id"],))
    result = evidence.verify_incident()
    assert check(result, f"audit-{proposal['id']}")["status"] == "failed"
    assert result["status"] == "failed"


@pytest.mark.parametrize("state", ["pending", "rejected", "executed"])
def test_normal_proposal_states_keep_consistent_audit(state):
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "reviewed evidence")
    if state != "pending":
        store.decide_proposal(proposal["id"], state == "executed")
    if state == "executed":
        store.execute_approved_rollback(proposal["id"])
    assert check(evidence.verify_incident(), f"audit-{proposal['id']}")["status"] == "pass"


def test_malformed_approval_timestamp_and_rejection_actor_fail_audit():
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "reviewed evidence")
    store.decide_proposal(proposal["id"], True)
    with store.conn(write=True) as db:
        db.execute("UPDATE audit SET at='invalid' WHERE action='proposal_approved' AND detail=?", (proposal["id"],))
    assert check(evidence.verify_incident(), f"audit-{proposal['id']}")["status"] == "failed"
    with store.conn(write=True) as db:
        db.execute("UPDATE proposals SET status='rejected' WHERE id=?", (proposal["id"],))
        db.execute("UPDATE audit SET action='proposal_rejected',actor='mcp-agent',at=? "
                   "WHERE detail=? AND action='proposal_approved'", (store.now(), proposal["id"]))
    assert check(evidence.verify_incident(), f"audit-{proposal['id']}")["status"] == "failed"


def test_duplicate_and_malformed_execution_events_cannot_pass_recovery():
    pid = completed_rollback()
    with store.conn(write=True) as db:
        db.execute("INSERT INTO audit (at,actor,action,detail) VALUES (?,?,?,?)",
                   (store.now(), "mcp-agent", "rollback_executed", f"{pid} -> v2.4.0"))
    result = evidence.verify_incident()
    assert check(result, f"audit-{pid}")["status"] == "failed"
    assert check(result, f"authorization-{pid}")["status"] == "failed"
    assert check(result, "recovery")["status"] == "failed"
    with store.conn(write=True) as db:
        db.execute("DELETE FROM audit WHERE action='rollback_executed' AND id=(SELECT max(id) FROM audit)")
        db.execute("UPDATE audit SET at='invalid' WHERE action='rollback_executed' AND detail=?", (f"{pid} -> v2.4.0",))
    result = evidence.verify_incident()
    assert check(result, f"audit-{pid}")["status"] == "failed"
    assert check(result, "recovery")["status"] == "failed"
    assert result["metrics"]["post_remediation"] is None


def test_inconsistent_audit_states_and_orphan_execution_are_failed():
    pid = completed_rollback()
    with store.conn(write=True) as db:
        db.execute("UPDATE proposals SET status='rejected' WHERE id=?", (pid,))
        db.execute("INSERT INTO audit (at,actor,action,detail) VALUES (?,?,?,?)",
                   (datetime.now(timezone.utc).isoformat(), "mcp-agent", "rollback_executed", "unknown -> v2.4.0"))
    result = evidence.verify_incident()
    assert check(result, f"audit-{pid}")["status"] == "failed"
    assert any(c["id"].startswith("orphan-audit-") and c["status"] == "failed" for c in result["checks"])
    assert result["status"] == "failed"


def test_executed_state_without_execution_audit_and_nonhuman_approval_fail():
    pid = completed_rollback()
    with store.conn(write=True) as db:
        db.execute("DELETE FROM audit WHERE action='rollback_executed'")
        db.execute("UPDATE audit SET actor='mcp-agent' WHERE action='proposal_approved' AND detail=?", (pid,))
    result = evidence.verify_incident()
    assert check(result, f"audit-{pid}")["status"] == "failed"
    assert check(result, f"authorization-{pid}")["status"] == "failed"
    assert result["metrics"]["post_remediation"] is None


def test_missing_records_and_unresolved_runs_are_explicit():
    with store.conn(write=True) as db:
        db.execute("UPDATE incidents SET started_at='invalid' WHERE id='INC-1042'")
        db.execute("DELETE FROM logs")
        db.execute("UPDATE deployments SET is_stable=0")
    store.record_agent_run("thread-1", "investigate", "interrupted", outcome="incomplete")
    result = evidence.verify_incident()
    assert result["timeline"] is None
    assert result["metrics"]["pre_remediation"] is None
    assert result["metrics"]["baseline"] is None
    assert check(result, "timeline")["status"] == "warning"
    assert check(result, "known_good")["status"] == "warning"
    assert check(result, "historical_metrics")["status"] == "warning"
    assert check(result, "agent_runs")["status"] == "warning"
    assert any("remote reconciliation" in item for item in result["unknowns"])
    assert all(item["sources"] for item in result["checks"])


def test_absent_incident_has_scoped_source_lookup():
    result = evidence.verify_incident("INC-UNKNOWN")
    assert result["status"] == "warning"
    assert result["checks"][0]["sources"] == [{"table": "incidents", "filters": {"id": "INC-UNKNOWN"}}]


def test_public_api_is_read_only_and_excludes_agent_prose_and_cost():
    store.record_agent_run("thread-1", "investigate", "success", summary="unverified agent prose",
                           outcome="incomplete", cost={"total": "0.01"})
    with store.conn() as db:
        before = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                  for table in ("audit", "agent_runs", "proposals", "service")}
    with TestClient(app) as client:
        response = client.get("/api/evidence")
    assert response.status_code == 200
    body = response.json()
    assert "unverified agent prose" not in str(body)
    assert "0.01" not in str(body)
    with store.conn() as db:
        after = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                 for table in before}
    assert before == after
