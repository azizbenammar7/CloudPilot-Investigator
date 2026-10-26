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


def test_missing_or_late_human_approval_fails_authorization():
    pid = completed_rollback()
    with store.conn(write=True) as db:
        db.execute("DELETE FROM audit WHERE action='proposal_approved' AND detail=?", (pid,))
    result = evidence.verify_incident()
    assert check(result, f"authorization-{pid}")["status"] == "failed"
    assert check(result, f"audit-{pid}")["status"] == "warning"

    with store.conn(write=True) as db:
        execution = db.execute("SELECT at FROM audit WHERE action='rollback_executed'").fetchone()[0]
        late = (datetime.fromisoformat(execution) + timedelta(seconds=1)).isoformat()
        db.execute("INSERT INTO audit (at,actor,action,detail) VALUES (?,?,?,?)",
                   (late, "human-reviewer", "proposal_approved", pid))
    assert check(evidence.verify_incident(), f"authorization-{pid}")["status"] == "failed"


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
