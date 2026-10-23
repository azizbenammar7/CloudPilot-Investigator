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
