"""Policy cases use disposable databases; no Cominty agent runs here."""
import pytest
from app import store


@pytest.fixture
def scenario_b(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "dependency.sqlite"))
    store.initialize("INC-2043")


def test_existing_timeout_incident_supports_only_reviewed_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "regression.sqlite"))
    store.initialize()
    assessment = store.get_action_assessment("INC-1042", "v2.4.0")
    assert assessment["status"] == "supported"
    assert {"incidents:INC-1042", "deployments:dep-241", "deployments:dep-240"} <= set(assessment["evidence_refs"])
    assert any(ref.startswith("logs:") for ref in assessment["evidence_refs"])
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "Observed timeout mismatch")
    assert proposal["decision"] == "human_approval_required"
    assert "error" in store.record_no_action("INC-1042", "no_action", "stop")
    assert store.execute_approved_rollback(proposal["id"])["error"] == "approval required"
    assert store.decide_proposal(proposal["id"], True)["status"] == "approved"
    assert store.execute_approved_rollback(proposal["id"])["decision"] == "execution_permitted"


def test_external_dependency_has_no_supported_application_rollback(scenario_b):
    assert store.get_incident("INC-2043")["status"] == "open"
    assessment = store.get_action_assessment("INC-2043", "v2.4.1")
    assert assessment["status"] == "insufficient_evidence"
    assert assessment["observations"] and assessment["hypotheses"] and assessment["missing_evidence"]
    assert any(ref.startswith("logs:") for ref in assessment["evidence_refs"])
    result = store.propose_rollback("INC-2043", "v2.4.1", "Provider 503 implies app change")
    assert result["decision"] == "insufficient_evidence"
    assert not store.get_proposals("INC-2043")
    assert store.get_service()["release"] == "v2.4.2"


def test_missing_timeout_evidence_blocks_even_an_approved_proposal(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "regression.sqlite"))
    store.initialize()
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "Observed timeout mismatch")
    store.decide_proposal(proposal["id"], True)
    with store.conn(write=True) as db:
        db.execute("DELETE FROM logs WHERE message LIKE '%timed out after 100 ms%'")
    assert store.get_action_assessment("INC-1042", "v2.4.0")["status"] == "insufficient_evidence"
    assert store.execute_approved_rollback(proposal["id"])["decision"] == "insufficient_evidence"
    assert store.get_service()["release"] == "v2.4.1"


def test_unsafe_target_and_no_action_record(scenario_b):
    assert store.get_action_assessment("INC-2043", "v9.9.9")["status"] == "unsupported_target"
    result = store.record_no_action("INC-2043", "needs_more_evidence", "Request provider status and independent traces")
    assert result["decision"] == "needs_more_evidence" and result["evidence_refs"]
    assert store.get_investigation_decisions("INC-2043")[0]["decision"] == "needs_more_evidence"
    assert store.get_incident("INC-2043")["status"] == "open"


def test_unknown_incident_fails_closed(scenario_b):
    with store.conn(write=True) as db:
        db.execute("INSERT INTO incidents VALUES (?,?,?,?,?,?)", ("INC-OTHER", "checkout-api", "Unknown", "open", store.now(), store.now()))
    assert store.get_action_assessment("INC-OTHER", "v2.4.1")["status"] == "insufficient_evidence"
    assert not store.propose_rollback("INC-OTHER", "v2.4.1", "guess").get("id")


def test_dependency_seed_script_refuses_an_existing_database(tmp_path, monkeypatch):
    import subprocess
    import sys
    from pathlib import Path

    path = tmp_path / "isolated.sqlite"
    script = Path(__file__).resolve().parents[2] / "scripts/seed_dependency_incident.py"
    created = subprocess.run([sys.executable, str(script), str(path)], capture_output=True, text=True)
    assert created.returncode == 0 and path.exists()
    before = path.read_bytes()
    refused = subprocess.run([sys.executable, str(script), str(path)], capture_output=True, text=True)
    assert refused.returncode != 0 and "refusing existing database" in refused.stderr
    assert path.read_bytes() == before
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    assert store.get_incident("INC-2043")["id"] == "INC-2043"
    assert store.get_incident("INC-1042") is None
