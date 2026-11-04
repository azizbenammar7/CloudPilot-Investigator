"""Reviewer mode uses new private SQLite files and a mocked SDK boundary only."""
import asyncio
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import api, reviewer_session, store
from app.mcp_server import mcp, create_http_app
from app.mcp_auth import COMINTY_CALLBACK, ConfigError, load_config
from test_agent_runs import FakeRun, ToolCallingRun, install_fake, install_runs, message
from cominty_sdk import MessageStatus

REVIEWER = "r" * 40
OWNER = "o" * 40
HEADERS = {"X-Demo-Token": REVIEWER}
INCIDENT = "INC-R-A1B2C3D4"
SESSION = "review-test-session"


@pytest.fixture
def fresh_session(tmp_path, monkeypatch):
    root = tmp_path / "private-session"
    root.mkdir(mode=0o700)
    path = root / "incident.sqlite"
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_MODE", "0")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    expiry = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    store.create_reviewer_fixture(INCIDENT, SESSION, expiry)
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_MODE", "1")
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_DATA_ROOT", str(root))
    monkeypatch.setenv("CLOUDPILOT_SESSION_ID", SESSION)
    monkeypatch.setenv("CLOUDPILOT_INCIDENT_ID", INCIDENT)
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_ID", "reviewer-1")
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_TOKEN", REVIEWER)
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN", OWNER)
    monkeypatch.setenv("COMINTY_API_KEY", "mock-key")
    monkeypatch.setenv("COMINTY_USER_ID", "user_31HPTBuBvX20xlQNAbvxjOxPbKB")
    monkeypatch.setenv("COMINTY_AGENT_ID", "mock-agent")
    yield path


def test_fresh_policy_supports_only_reviewed_timeout_rollback(fresh_session):
    assert store.get_incident(INCIDENT)["status"] == "open"
    assessment = store.get_action_assessment(INCIDENT, "v3.1.0")
    assert assessment["status"] == "supported" and any(ref.startswith("logs:") for ref in assessment["evidence_refs"])
    assert store.get_action_assessment(INCIDENT, "v9.9.9")["status"] == "unsupported_target"
    assert store.propose_rollback("INC-1042", "v3.1.0", "wrong incident")["error"]
    assert store.propose_rollback(INCIDENT, "v9.9.9", "unsupported")["error"]
    with store.conn(write=True) as db:
        db.execute("DELETE FROM logs WHERE message LIKE '%timed out after 120 ms%'")
    assert store.get_action_assessment(INCIDENT, "v3.1.0")["status"] == "insufficient_evidence"
    assert store.propose_rollback(INCIDENT, "v3.1.0", "guess")["decision"] == "insufficient_evidence"


def test_owner_cli_creates_only_a_new_private_fixture(tmp_path):
    directory = tmp_path / "cli-session"
    script = Path(__file__).resolve().parents[2] / "scripts" / "reviewer_session.py"
    first = subprocess.run([sys.executable, str(script), "create", str(directory), "--hours", "2"],
                           capture_output=True, text=True, check=False)
    assert first.returncode == 0 and "INC-R-" in first.stdout
    database = directory / "incident.sqlite"
    assert database.is_file() and directory.stat().st_mode & 0o077 == 0 and database.stat().st_mode & 0o077 == 0
    original = database.read_bytes()
    second = subprocess.run([sys.executable, str(script), "create", str(directory)],
                            capture_output=True, text=True, check=False)
    assert second.returncode != 0 and database.read_bytes() == original
    inside_checkout = Path(__file__).resolve().parents[2] / "never-create-reviewer-db-here"
    blocked = subprocess.run([sys.executable, str(script), "create", str(inside_checkout)],
                             capture_output=True, text=True, check=False)
    assert blocked.returncode != 0 and not inside_checkout.exists()
    insecure_env = tmp_path / "insecure.env"
    insecure_env.write_text("CLOUDPILOT_REVIEWER_MODE=1\n")
    insecure_env.chmod(0o644)
    rejected = subprocess.run([sys.executable, str(script), "status", "--env-file", str(insecure_env)],
                              capture_output=True, text=True, check=False)
    assert rejected.returncode != 0 and "private permissions" in rejected.stderr


def test_session_marker_prevents_historical_or_cross_session_database_access(fresh_session, monkeypatch, tmp_path):
    marker = tmp_path / "historical.sqlite"
    marker.write_bytes(b"preserve-me")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(marker))
    with pytest.raises(reviewer_session.ReviewerSessionError):
        store.initialize(INCIDENT)
    assert marker.read_bytes() == b"preserve-me"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(fresh_session))
    monkeypatch.setenv("CLOUDPILOT_SESSION_ID", "other-session")
    with pytest.raises(reviewer_session.ReviewerSessionError):
        store.get_incident(INCIDENT)


def test_normal_sandbox_does_not_gain_reviewer_tables(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_MODE", "0")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "ordinary.sqlite"))
    store.initialize("INC-1042")
    with store.conn() as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "reviewer_sessions" not in tables and "run_grants" not in tables


def test_reviewer_database_cannot_start_in_ordinary_mode(fresh_session, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_MODE", "0")
    with pytest.raises(ValueError, match="requires CLOUDPILOT_REVIEWER_MODE=1"):
        store.initialize("INC-1042")
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_MODE", "true")
    with pytest.raises(reviewer_session.ReviewerSessionError, match="must be 0 or 1"):
        reviewer_session.enabled()


def test_reviewer_api_rejects_non_loopback_peer(fresh_session):
    with TestClient(api.app, client=("203.0.113.7", 50000)) as remote:
        assert remote.get("/api/dashboard", headers=HEADERS).status_code == 403
        assert remote.get("/api/health").status_code == 403


def test_reviewer_mcp_audit_does_not_store_untrusted_arguments(fresh_session):
    secret_like_input = "credential-value-that-must-not-be-logged"
    store.record_tool_call("mcp-agent", "execute_approved_rollback", {"proposal_id": secret_like_input},
                           "client=hashed session=hashed rpc=hashed")
    event = store.audit_page()[0]
    assert event["action"] == "tool_call"
    assert secret_like_input not in event["detail"] and event["detail"].startswith("execute_approved_rollback")


def test_reviewer_mcp_audit_keeps_its_argument_free_format_and_store_validation(fresh_session):
    """Issue #27: reviewer mode keeps `<tool> <caller>` rows (no arguments at all), and the store-boundary checks of the
    normal format still apply, so a malformed payload is refused and nothing is written."""
    caller = "client=0123456789abcdef session=- rpc=fedcba9876543210"
    store.record_tool_call("mcp-agent", "get_incident", {"incident_id": "FAKE-SECRET-i27-reviewer"}, caller)
    assert store.audit_page()[0]["detail"] == f"get_incident {caller}"
    before = store.audit_page()
    for tool, arguments in (("get_incident", {"secret": "FAKE-SECRET-i27-reviewer"}), ("search_runbooks", {}),
                            ("get_incident", {"incident_id": 7})):
        with pytest.raises(ValueError, match="^Invalid tool call audit fields$"):
            store.record_tool_call("mcp-agent", tool, arguments, caller)
    assert store.audit_page() == before


def test_grant_consumption_is_atomic_and_one_use(fresh_session):
    with pytest.raises(ValueError, match="successful known investigation"):
        store.issue_run_grant("continue", "reviewer-1")
    store.issue_run_grant("investigate", "reviewer-1")
    with ThreadPoolExecutor(8) as pool:
        reservations = list(pool.map(lambda _: store.reserve_agent_run(None, "investigate", INCIDENT), range(8)))
    assert sum(run is not None for run in reservations) == 1
    assert store.reviewer_session_info("reviewer-1")["grants"] == []
    with store.conn() as db:
        grants = db.execute("SELECT consumed_at,run_id FROM run_grants").fetchall()
    assert len(grants) == 1 and grants[0]["consumed_at"] and grants[0]["run_id"] in reservations
    assert store.reserve_agent_run(None, "investigate", INCIDENT) is None


def test_reviewer_api_is_authenticated_and_disables_demo_controls(fresh_session):
    with TestClient(api.app, client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/health").json()["reviewer_mode"] is True
        for path in ("/api/dashboard", "/api/agent-runs", "/api/reviewer-session", "/api/audit", "/api/remediation-assessment"):
            assert client.get(path).status_code == 403
        assert client.post("/api/investigations", headers={"X-Demo-Token": OWNER}).status_code == 403
        assert client.post("/api/investigations", headers=HEADERS).status_code == 409
        assert client.get("/api/dashboard", headers=HEADERS).json()["incident"]["id"] == INCIDENT
        assert client.get("/api/remediation-assessment", headers=HEADERS).json()["status"] == "supported"
        assert client.post("/api/reset", headers=HEADERS).status_code == 404
        assert client.post("/api/test/proposal", headers=HEADERS, json={"reason": "x"}).status_code == 404
        assert client.get("/api/recorded-replay", headers=HEADERS).status_code == 404
        assert client.get("/api/evidence").status_code == 404


def test_agent_cannot_approve_and_execution_is_idempotent(fresh_session):
    proposal = store.propose_rollback(INCIDENT, "v3.1.0", "Timestamped 120 ms failures after release")
    assert proposal["status"] == "pending"
    assert "decide_proposal" not in {tool.name for tool in asyncio.run(mcp.list_tools())}
    assert store.decide_proposal(proposal["id"], True)["error"] == "authenticated human reviewer required"
    assert store.execute_approved_rollback(proposal["id"])["error"] == "approval required"
    with TestClient(api.app, client=("127.0.0.1", 50000)) as client:
        assert client.post(f"/api/proposals/{proposal['id']}/decision", json={"approve": True}).status_code == 403
        approved = client.post(f"/api/proposals/{proposal['id']}/decision", headers=HEADERS, json={"approve": True})
        assert approved.status_code == 200
        assert client.post(f"/api/proposals/{proposal['id']}/decision", headers=HEADERS, json={"approve": True}).status_code == 409
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda _: store.execute_approved_rollback(proposal["id"]), range(6)))
    assert [r["status"] for r in results].count("executed") == 1
    assert store.get_incident(INCIDENT)["status"] == "resolved"
    approvals = [r for r in store.audit_page() if r["action"] == "proposal_approved"]
    assert len(approvals) == 1 and approvals[0]["principal"] == "reviewer-1"


def test_rejected_proposal_cannot_change_simulated_service(fresh_session):
    proposal = store.propose_rollback(INCIDENT, "v3.1.0", "Matching timeout evidence")
    with TestClient(api.app, client=("127.0.0.1", 50000)) as client:
        decision = client.post(f"/api/proposals/{proposal['id']}/decision", headers=HEADERS, json={"approve": False})
        assert decision.status_code == 200 and decision.json()["status"] == "rejected"
    assert store.execute_approved_rollback(proposal["id"])["error"] == "approval required"
    assert store.get_service()["release"] == "v3.1.1"


def test_mcp_tools_cannot_cross_the_session_boundary(fresh_session):
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="outside the reviewer session"):
        asyncio.run(mcp.call_tool("get_incident", {"incident_id": "INC-1042"}))
    with pytest.raises(ToolError, match="outside the reviewer session"):
        asyncio.run(mcp.call_tool("get_service_metrics", {"service_id": "other-service"}))
    with pytest.raises(ToolError, match="outside the reviewer session"):
        asyncio.run(mcp.call_tool("propose_rollback", {"incident_id": "INC-2043", "target_release": "v3.1.0", "reason": "x"}))
    assert not store.get_proposals(INCIDENT)


def test_reviewer_oauth_configuration_is_scoped_without_creating_a_connection(fresh_session):
    values = {"CLOUDPILOT_MCP_PUBLIC_URL": "https://mcp.example.test",
              "CLOUDPILOT_MCP_OAUTH_CLIENT_ID": "dedicated-reviewer-client",
              "CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET": "s" * 40,
              "CLOUDPILOT_ADMIN_TOKEN": OWNER,
              "CLOUDPILOT_MCP_OAUTH_REDIRECT_URIS": COMINTY_CALLBACK,
              "CLOUDPILOT_MCP_AUTH_DB_PATH": str(fresh_session.parent / "oauth.sqlite")}
    assert load_config(values).allow_dcr is False
    assert not (fresh_session.parent / "oauth.sqlite").exists()
    with pytest.raises(ConfigError, match="disabled client registration"):
        load_config({**values, "CLOUDPILOT_MCP_ALLOW_DCR": "1"})
    with pytest.raises(ConfigError, match="fixed Cominty callback"):
        load_config({**values, "CLOUDPILOT_MCP_OAUTH_REDIRECT_URIS": "https://other.example/callback"})
    with pytest.raises(ConfigError, match="separate private session file"):
        load_config({**values, "CLOUDPILOT_MCP_AUTH_DB_PATH": str(fresh_session)})
    with TestClient(create_http_app(load_config(values)), base_url="http://127.0.0.1:8001",
                    client=("203.0.113.7", 50000)) as remote:
        assert remote.get("/mcp").status_code == 403


def test_full_mocked_reviewer_workflow(fresh_session, monkeypatch):
    investigate = ToolCallingRun([
        ("get_incident", {"incident_id": INCIDENT}),
        ("get_service_metrics", {"service_id": "checkout-api"}),
        ("get_recent_logs", {"service_id": "checkout-api"}),
        ("get_deployment_history", {"service_id": "checkout-api"}),
        ("assess_remediation", {"incident_id": INCIDENT, "target_release": "v3.1.0"}),
        ("propose_rollback", {"incident_id": INCIDENT, "target_release": "v3.1.0", "reason": "Matching timeout evidence"}),
    ], "Synthetic rollback proposed")
    continuation = ToolCallingRun([
        ("get_rollback_proposals", {"incident_id": INCIDENT}),
        ("execute_approved_rollback", lambda: {"proposal_id": store.get_proposals(INCIDENT)[0]["id"]}),
        ("verify_service_health", {"service_id": "checkout-api"}),
    ], "Synthetic service recovered")
    calls = install_runs(monkeypatch, investigate, continuation)
    with TestClient(api.app, client=("127.0.0.1", 50000)) as client:
        store.issue_run_grant("investigate", "reviewer-1")
        first = client.post("/api/investigations", headers=HEADERS)
        assert (first.status_code, first.json()["outcome"]) == (200, "proposal_pending")
        assert client.post("/api/investigations", headers=HEADERS).status_code == 409
        proposal = store.get_proposals(INCIDENT)[0]
        assert proposal["status"] == "pending" and proposal["created_by"] == "mcp-agent"
        assert client.post(f"/api/proposals/{proposal['id']}/decision", headers=HEADERS,
                           json={"approve": True}).status_code == 200
        assert client.post("/api/investigations/thread-abc/continue", headers=HEADERS).status_code == 409
        store.issue_run_grant("continue", "reviewer-1")
        second = client.post("/api/investigations/thread-abc/continue", headers=HEADERS)
        assert (second.status_code, second.json()["outcome"]) == (200, "rollback_executed")
        assert client.post("/api/investigations/thread-abc/continue", headers=HEADERS).status_code == 409
        assert client.get("/api/dashboard", headers=HEADERS).json()["service"]["release"] == "v3.1.0"
        assert len(client.get("/api/audit", headers=HEADERS).json()["events"]) > 10
    assert calls == [("start", 8), ("send", "thread-abc", 8)]
    assert store.get_metrics()["error_rate_pct"] == store.REVIEWER_BASELINE["error_rate_pct"]
    assert any(a["action"] == "rollback_executed" for a in store.audit_page())


def test_interrupted_run_blocks_grants_and_cleanup(fresh_session):
    store.issue_run_grant("investigate", "reviewer-1")
    run_id = store.reserve_agent_run(None, "investigate", INCIDENT)
    store.record_agent_run("thread-uncertain", "investigate", "interrupted", error="StreamInterrupted", run_id=run_id)
    with pytest.raises(ValueError, match="Resolve"):
        store.issue_run_grant("continue", "reviewer-1")
    with pytest.raises(ValueError, match="Reconcile"):
        store.close_reviewer_session()
    assert store.reserve_agent_run("thread-uncertain", "continue", INCIDENT) is None


def test_interrupted_mock_sdk_message_consumes_grant_without_retry(fresh_session, monkeypatch):
    install_fake(monkeypatch, FakeRun([], message(MessageStatus.success), fail_with=RuntimeError("stream lost")))
    with TestClient(api.app, client=("127.0.0.1", 50000)) as client:
        store.issue_run_grant("investigate", "reviewer-1")
        response = client.post("/api/investigations", headers=HEADERS)
        assert response.status_code == 504
        assert client.post("/api/investigations", headers=HEADERS).status_code == 409
    assert store.latest_agent_run()["status"] == "interrupted"
    assert store.reviewer_session_info("reviewer-1")["grants"] == []


def test_expired_grant_cannot_start_run(fresh_session):
    store.issue_run_grant("investigate", "reviewer-1")
    with store.conn(write=True) as db:
        db.execute("UPDATE run_grants SET expires_at=?", ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),))
    assert store.reserve_agent_run(None, "investigate", INCIDENT) is None
    assert not store.all_agent_runs()


def test_reviewer_expiry_stops_access(fresh_session):
    with TestClient(api.app, client=("127.0.0.1", 50000)) as client:
        with store.conn(write=True) as db:
            db.execute("UPDATE reviewer_sessions SET expires_at=?", ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),))
        with pytest.raises(reviewer_session.ReviewerSessionError):
            store.get_incident(INCIDENT)
        assert client.get("/api/dashboard", headers=HEADERS).status_code == 410


def test_expired_session_preserves_final_bookkeeping_and_can_be_closed(fresh_session):
    store.issue_run_grant("investigate", "reviewer-1")
    run_id = store.reserve_agent_run(None, "investigate", INCIDENT)
    with store.conn(write=True) as db:
        db.execute("UPDATE reviewer_sessions SET expires_at=?", ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),))
    outcome = store.run_outcome("investigate", store.now(), False, INCIDENT)
    store.record_agent_run("thread-late", "investigate", "success", outcome=outcome, run_id=run_id)
    store.close_reviewer_session()
    with pytest.raises(reviewer_session.ReviewerSessionError):
        store.get_incident(INCIDENT)
