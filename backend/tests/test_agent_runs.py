"""Exercises the backend's handling of Cominty runs. The SDK client is replaced by a
test double here ONLY; production code always talks to the real Cominty API."""
import types
import pytest
import cominty_sdk
from cominty_sdk import MessageStatus, events
from fastapi.testclient import TestClient
from app.api import app
from app import store

TOKEN={"X-Demo-Token":"test-token"}


def tool_event(name, status, message=None):
    return events.parse_event({"id":"1-0","correlation_id":1,"at":"2026-10-23T10:00:00Z","status":status,
                               "name":"tool_call","data":{"name":name,"description":f"MCP {name}","message":message}})


class FakeRun:
    def __init__(self, evts, message, thread_id="thread-abc"):
        self._events, self._message = evts, message
        self.thread = types.SimpleNamespace(id=thread_id)

    def __aiter__(self):
        async def gen():
            for e in self._events:
                yield e
        return gen()

    async def result(self):
        return self._message


def install_fake(monkeypatch, run):
    calls=[]

    class FakeClient:
        def __init__(self, **kwargs):
            self.chat=types.SimpleNamespace(start=self.start, send=self.send)
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return None
        async def start(self, **kwargs):
            calls.append(("start",kwargs)); return run
        async def send(self, thread_id, **kwargs):
            calls.append(("send",thread_id)); return run

    monkeypatch.setattr(cominty_sdk,"AsyncCominty",FakeClient)
    return calls


@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN","test-token")
    monkeypatch.setenv("COMINTY_API_KEY","k")
    monkeypatch.setenv("COMINTY_USER_ID","user_31HPTBuBvX20xlQNAbvxjOxPbKB")
    monkeypatch.setenv("COMINTY_AGENT_ID","agent")
    with TestClient(app) as c:
        yield c


def message(status, content="", error_code=None):
    return types.SimpleNamespace(status=status, content=content, error_code=error_code)


def test_successful_run_is_persisted_and_continuable(client,monkeypatch):
    run=FakeRun([tool_event("get_incident","running"),tool_event("get_incident","success","ok")],
                message(MessageStatus.success,"Root cause: timeout"))
    calls=install_fake(monkeypatch,run)
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 200
    assert r.json()["thread_id"] == "thread-abc"
    latest=client.get("/api/dashboard").json()["latest_run"]
    assert latest["status"] == "success" and latest["trace"][1]["detail"] == "ok"
    assert client.post("/api/investigations/thread-abc/continue",headers=TOKEN).status_code == 200
    assert calls[-1] == ("send","thread-abc")


def test_failed_run_status_is_not_reported_as_success(client,monkeypatch):
    install_fake(monkeypatch,FakeRun([],message(MessageStatus.failed,"",error_code="budget_exhausted")))
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 502 and "budget_exhausted" in r.json()["detail"]
    assert store.latest_agent_run()["status"] == "failed"


def test_unknown_thread_cannot_be_continued(client,monkeypatch):
    calls=install_fake(monkeypatch,FakeRun([],message(MessageStatus.success)))
    assert client.post("/api/investigations/someone-elses-thread/continue",headers=TOKEN).status_code == 404
    assert calls == []


def test_malformed_user_id_is_a_config_error(client,monkeypatch):
    monkeypatch.setenv("COMINTY_USER_ID","not-a-user-id")
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 503 and "COMINTY_USER_ID" in r.json()["detail"]


class ToolCallingRun(FakeRun):
    """Stands in for Cominty invoking our MCP tools during a run. The tools, the store and the approval
    gate are the real ones; only the agent's choice of calls is scripted."""
    def __init__(self, tool_calls, content):
        super().__init__([], message(MessageStatus.success, content))
        self._tool_calls = tool_calls

    def __aiter__(self):
        from app.mcp_server import mcp
        async def gen():
            for name, arguments in self._tool_calls:
                result = await mcp.call_tool(name, arguments() if callable(arguments) else arguments)
                yield tool_event(name, "success", str(result)[:200])
        return gen()


def install_runs(monkeypatch, investigate, follow_up):
    calls=[]

    class FakeClient:
        def __init__(self, **kwargs):
            self.chat=types.SimpleNamespace(start=self.start, send=self.send)
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return None
        async def start(self, **kwargs):
            calls.append(("start",kwargs["max_steps"])); return investigate
        async def send(self, thread_id, **kwargs):
            calls.append(("send",thread_id,kwargs["max_steps"])); return follow_up

    monkeypatch.setattr(cominty_sdk,"AsyncCominty",FakeClient)
    return calls


INVESTIGATE=[("get_incident",{}),("get_service_metrics",{}),("get_recent_logs",{}),("get_deployment_history",{}),
             ("propose_rollback",{"incident_id":"INC-1042","target_release":"v2.4.0","reason":"100 ms timeout vs 420-700 ms provider"})]
FOLLOW_UP=[("get_rollback_proposals",{}),
           ("execute_approved_rollback",lambda: {"proposal_id":store.get_proposals()[0]["id"]}),
           ("verify_service_health",{})]


def decisions(dashboard):
    return [(a["actor"],a["action"]) for a in reversed(dashboard["audit"]) if a["action"] != "tool_call"]


def test_api_workflow_proposal_approval_rollback_verification(client,monkeypatch):
    calls=install_runs(monkeypatch,ToolCallingRun(INVESTIGATE,"Proposed rollback"),ToolCallingRun(FOLLOW_UP,"Recovered"))
    assert client.post("/api/investigations",headers=TOKEN).status_code == 200
    board=client.get("/api/dashboard").json()
    (proposal,)=board["proposals"]
    assert (proposal["status"],proposal["created_by"],board["service"]["status"]) == ("pending","mcp-agent","degraded")
    assert client.post(f"/api/proposals/{proposal['id']}/decision",headers=TOKEN,json={"approve":True}).status_code == 200
    r=client.post("/api/investigations/thread-abc/continue",headers=TOKEN)
    assert r.status_code == 200
    board=r.json()["dashboard"]
    assert (board["service"]["release"],board["service"]["status"],board["incident"]["status"]) == ("v2.4.0","healthy","resolved")
    assert board["proposals"][0]["status"] == "executed"
    metrics=board["metrics"]
    assert (metrics["error_rate_pct"],metrics["p95_latency_ms"]) == (metrics["baseline_error_rate_pct"],metrics["baseline_p95_latency_ms"])
    assert decisions(board) == [("system","incident_seeded"),("mcp-agent","proposal_created"),("backend","agent_run_success"),
                                ("human-reviewer","proposal_approved"),("mcp-agent","rollback_executed"),("backend","agent_run_success")]
    assert [t["name"] for t in r.json()["trace"]] == ["get_rollback_proposals","execute_approved_rollback","verify_service_health"]
    assert calls == [("start",8),("send","thread-abc",8)]


def test_api_workflow_rejection_changes_nothing(client,monkeypatch):
    install_runs(monkeypatch,ToolCallingRun(INVESTIGATE,"Proposed rollback"),ToolCallingRun(FOLLOW_UP,"Attempted"))
    client.post("/api/investigations",headers=TOKEN)
    proposal=client.get("/api/dashboard").json()["proposals"][0]
    assert client.post(f"/api/proposals/{proposal['id']}/decision",headers=TOKEN,json={"approve":False}).status_code == 200
    board=client.post("/api/investigations/thread-abc/continue",headers=TOKEN).json()["dashboard"]
    assert (board["service"]["release"],board["service"]["status"],board["incident"]["status"]) == ("v2.4.1","degraded","open")
    assert ("mcp-agent","rollback_executed") not in decisions(board)
