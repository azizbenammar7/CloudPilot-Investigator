from fastapi.testclient import TestClient
from app.api import app
from app import store


def test_api_requires_admin_token(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN","test-token")
    with TestClient(app) as client:
        assert client.get("/api/dashboard").status_code == 200
        assert client.post("/api/investigations").status_code == 403
        assert client.post("/api/reset",headers={"X-Demo-Token":"incorrect"}).status_code == 403
        assert client.post("/api/reset",headers={"X-Demo-Token":"test-token"}).status_code == 200
        p=client.post("/api/test/proposal",json={"reason":"deployment regression"},headers={"X-Demo-Token":"test-token"})
        assert p.status_code == 200
        pid=p.json()["id"]
        approved=client.post(f"/api/proposals/{pid}/decision",json={"approve":True},headers={"X-Demo-Token":"test-token"})
        assert approved.status_code == 200
        assert store.get_service()["status"] == "degraded"  # approval alone never executes


def test_local_test_proposal_is_not_attributed_to_the_agent(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN","test-token")
    with TestClient(app) as client:
        client.post("/api/test/proposal",json={"reason":"ui check"},headers={"X-Demo-Token":"test-token"})
        dash=client.get("/api/dashboard").json()
        assert dash["proposals"][0]["created_by"] == "local-test"
        assert all(a["actor"] != "mcp-agent" for a in dash["audit"])


def test_agent_routes_refuse_without_cominty_config(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN","test-token")
    for var in ("COMINTY_API_KEY","COMINTY_USER_ID","COMINTY_AGENT_ID"):
        monkeypatch.delenv(var,raising=False)
    with TestClient(app) as client:
        assert client.post("/api/investigations",headers={"X-Demo-Token":"test-token"}).status_code == 503


def test_run_history_requires_admin_and_preserves_cost(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN","test-token")
    store.record_agent_run("thread-1","investigate","success",outcome="incomplete",cost={"total":"0.0123"},
                           summary="private agent report", trace=[{"kind":"tool","detail":"private tool output"}])
    store.record_agent_run("thread-1","continue","interrupted",outcome="needs_input",
                           summary="private latest report", error="private provider error",
                           trace=[{"detail":"private latest tool output"}], questions=[{"prompt":"private question"}])
    with TestClient(app) as client:
        assert client.get("/api/agent-runs").status_code == 403
        assert client.get("/api/agent-runs",headers={"X-Demo-Token":"wrong"}).status_code == 403
        runs=client.get("/api/agent-runs",headers={"X-Demo-Token":"test-token"}).json()["runs"]
        assert [(run["status"],run["outcome"]) for run in runs] == [("success","incomplete"),("interrupted","needs_input")]
        assert runs[0]["cost"] == {"total":"0.0123"}
        assert runs[1]["questions"] == [{"prompt":"private question"}]
        public_run = client.get("/api/dashboard").json()["latest_run"]
        assert "cost" not in public_run
        assert public_run["summary"] == ""
        assert public_run["trace"] == []
        assert public_run["questions"] == []
        assert public_run["error"] is None
        assert "private agent report" not in str(public_run)
        assert "private latest" not in str(public_run)
        assert "private provider error" not in str(public_run)
        assert "private question" not in str(public_run)
        assert runs[0]["summary"] == "private agent report"
        assert runs[0]["trace"][0]["detail"] == "private tool output"


def test_approval_waits_for_unresolved_agent_run_but_rejection_is_allowed(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN","test-token")
    proposal=store.propose_rollback("INC-1042","v2.4.0","agent evidence")
    store.record_agent_run("thread-1","investigate","interrupted",outcome="proposal_pending")
    with TestClient(app) as client:
        path=f"/api/proposals/{proposal['id']}/decision"
        blocked=client.post(path,json={"approve":True},headers={"X-Demo-Token":"test-token"})
        assert blocked.status_code == 409
        assert store.get_proposals()[0]["status"] == "pending"
        rejected=client.post(path,json={"approve":False},headers={"X-Demo-Token":"test-token"})
        assert (rejected.status_code,rejected.json()["status"]) == (200,"rejected")


def test_reset_cannot_erase_unresolved_run(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN","test-token")
    store.record_agent_run("thread-1","investigate","interrupted",outcome="incomplete")
    with TestClient(app) as client:
        response=client.post("/api/reset",headers={"X-Demo-Token":"test-token"})
        assert response.status_code == 409
        assert store.latest_agent_run()["status"] == "interrupted"
        assert client.get("/api/dashboard").json()["incident"]["id"] == "INC-1042"
