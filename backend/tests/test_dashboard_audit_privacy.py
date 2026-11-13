"""Task 1.1: no unauthenticated route returns audit details, and audit details stay behind the admin token.

The seeded rows imitate what an operational database can hold: `tool_call` rows written before issue #27 with raw
argument JSON, a real-looking OAuth client id in the caller suffix, and (defensively) actor and action values that no
current code path writes. None of their content may reach a caller without a valid token.
"""
import json
import sqlite3

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import store
from app.api import app
from test_reviewer_mode import HEADERS as REVIEWER_HEADERS, INCIDENT as REVIEWER_INCIDENT, OWNER, fresh_session  # noqa: F401

TOKEN = "admin-token-for-audit-privacy-tests"
MARKER = "SENTINEL-7f3c2a-PRIVATE"
CLIENT_ID = "cominty-oauth-client-0d1e2f"
LEGACY_DETAIL = ('get_incident {"incident_id": "' + MARKER + '", "note": "raw pre-#27 argument JSON"} '
                 f"client={CLIENT_ID} session=ab12cd34 rpc=7")
PUBLIC_AUDIT_KEYS = {"id", "at", "actor", "action"}
PUBLIC_DASHBOARD_KEYS = {"incident", "service", "metrics", "logs", "deployments", "proposals", "audit", "audit_scope",
                         "latest_run"}
PUBLIC_RUN_KEYS = {"id", "thread_id", "kind", "status", "outcome", "created_at", "summary", "trace", "questions",
                   "error", "message_id"}


def _seed_sensitive_rows():
    """Insert historical-style rows directly, the way an old server version left them. No store helper is used."""
    with store.conn(write=True) as db:
        db.execute("INSERT INTO audit (at, actor, action, detail) VALUES (?,?,?,?)",
                   ("2026-10-23T16:35:00.000000+00:00", "mcp-agent", "tool_call", LEGACY_DETAIL))
        db.execute("INSERT INTO audit (at, actor, action, detail) VALUES (?,?,?,?)",
                   (f"{MARKER}-at", f"{MARKER}-actor", f"{MARKER}-action", f"{MARKER} client={CLIENT_ID}"))
        db.execute("INSERT INTO agent_runs (thread_id, kind, status, summary, trace, error, created_at, message_id, "
                   "outcome, cost, questions) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   ("thread-public-ok", "investigate", "success", f"report {MARKER}",
                    json.dumps([{"kind": "tool", "name": "get_incident", "detail": MARKER}]), f"error {MARKER}",
                    store.now(), f"message-{MARKER}", "incomplete", json.dumps({"total": MARKER}),
                    json.dumps([{"prompt": MARKER}])))


def _snapshot(path):
    with sqlite3.connect(path) as db:
        return (db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall(),
                db.execute("SELECT * FROM audit ORDER BY id").fetchall())


def _public_get_paths():
    return sorted(route.path for route in app.routes
                  if isinstance(route, APIRoute) and "GET" in route.methods and "{" not in route.path)


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    path = tmp_path / "db.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN", TOKEN)
    with TestClient(app) as client:
        _seed_sensitive_rows()
        yield client, path


def test_unauthenticated_dashboard_audit_has_only_allowlisted_fields(seeded):
    client, _ = seeded
    board = client.get("/api/dashboard").json()
    assert board["audit"], "the public summary still lists events"
    assert all(set(row) == PUBLIC_AUDIT_KEYS for row in board["audit"])
    assert board["audit_scope"] == "public_summary"


def test_unknown_actor_action_and_time_values_are_not_echoed(seeded):
    client, _ = seeded
    rows = client.get("/api/dashboard").json()["audit"]
    planted = next(row for row in rows if row["action"] not in ("tool_call", "incident_seeded"))
    assert planted == {"id": planted["id"], "at": None, "actor": "other", "action": "other"}
    legacy = next(row for row in rows if row["action"] == "tool_call")
    assert legacy["actor"] == "mcp-agent" and legacy["at"] == "2026-10-23T16:35:00.000000+00:00"


def test_public_dashboard_schema_is_exact(seeded):
    client, _ = seeded
    board = client.get("/api/dashboard").json()
    assert set(board) == PUBLIC_DASHBOARD_KEYS
    assert set(board["latest_run"]) == PUBLIC_RUN_KEYS
    run = board["latest_run"]
    assert (run["summary"], run["trace"], run["questions"], run["error"], run["message_id"]) == ("", [], [], None, None)


@pytest.mark.parametrize("headers", [{}, {"X-Demo-Token": "wrong"}, {"X-Demo-Token": ""}])
def test_no_unauthenticated_get_route_leaks_seeded_secrets(seeded, headers):
    client, _ = seeded
    paths = _public_get_paths()
    assert {"/api/dashboard", "/api/health", "/api/evidence", "/api/audit", "/api/agent-runs"} <= set(paths)
    for path in paths:
        response = client.get(path, headers=headers)
        assert MARKER not in response.text, path
        assert CLIENT_ID not in response.text, path
        assert "raw pre-#27" not in response.text, path
        if path not in ("/api/dashboard", "/api/health", "/api/evidence"):
            assert response.status_code in (403, 404), path


def test_authenticated_audit_returns_details_in_normal_mode(seeded):
    client, _ = seeded
    response = client.get("/api/audit", headers={"X-Demo-Token": TOKEN})
    assert response.status_code == 200
    details = [event["detail"] for event in response.json()["events"]]
    assert LEGACY_DETAIL in details
    assert client.get("/api/audit?before_id=0", headers={"X-Demo-Token": TOKEN}).status_code == 400


@pytest.mark.parametrize("configured", [None, "", "   ", "\t"])
@pytest.mark.parametrize("path", ["/api/audit", "/api/agent-runs"])
def test_admin_reads_fail_closed_when_token_is_not_configured(tmp_path, monkeypatch, configured, path):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    if configured is None:
        monkeypatch.delenv("CLOUDPILOT_ADMIN_TOKEN", raising=False)
    else:
        monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN", configured)
    with TestClient(app) as client:
        for headers in ({}, {"X-Demo-Token": "anything"}, {"X-Demo-Token": ""}, {"X-Demo-Token": "   "}):
            assert client.get(path, headers=headers).status_code == 503


@pytest.mark.parametrize("headers", [
    {}, {"X-Demo-Token": ""}, {"X-Demo-Token": "wrong"}, {"X-Demo-Token": TOKEN[:-1]}, {"X-Demo-Token": TOKEN + "x"},
    {"X-Demo-Token": TOKEN.upper()}, {"X-Demo-Token": b"\xe9" + TOKEN.encode()}, {"x-demo-token": "wrong"},
])
def test_admin_audit_rejects_missing_or_wrong_tokens(seeded, headers):
    client, _ = seeded
    response = client.get("/api/audit", headers=headers)
    assert response.status_code == 403
    assert MARKER not in response.text


def test_public_reads_do_not_migrate_or_rewrite_history(seeded):
    client, path = seeded
    before = _snapshot(path)
    for path_ in _public_get_paths():
        client.get(path_)
        client.get(path_, headers={"X-Demo-Token": TOKEN})
    assert _snapshot(path) == before


def test_reviewer_mode_dashboard_keeps_full_audit_behind_the_reviewer_token(fresh_session):
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/dashboard").status_code == 403
        assert client.get("/api/dashboard", headers={"X-Demo-Token": OWNER}).status_code == 403
        board = client.get("/api/dashboard", headers=REVIEWER_HEADERS).json()
        assert board["incident"]["id"] == REVIEWER_INCIDENT and board["audit_scope"] == "full"
        assert all("detail" in row for row in board["audit"]) and board["audit"]
        assert client.get("/api/audit").status_code == 403
        assert client.get("/api/audit", headers={"X-Demo-Token": OWNER}).status_code == 403
        assert client.get("/api/audit", headers=REVIEWER_HEADERS).status_code == 200
