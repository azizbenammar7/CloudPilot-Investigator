"""Exercises the backend's handling of Cominty runs. The SDK client is replaced by a
test double here ONLY; production code always talks to the real Cominty API."""
import itertools
import types
import uuid
import pytest
import cominty_sdk
from cominty_sdk import Message, MessageStatus, events
from fastapi.testclient import TestClient
from app import api
from app.api import app
from app import store

TOKEN={"X-Demo-Token":"test-token"}
MESSAGE_ID="6f1c2d3e-0000-4000-8000-000000000001"
_event_ids=itertools.count(1)


def sdk_event(name, status, data, correlation_id=1):
    return events.parse_event({"id":f"{next(_event_ids)}-0","correlation_id":correlation_id,"at":"2026-10-23T10:00:00Z",
                               "status":status,"name":name,"data":data})


def tool_event(name, status, message=None, correlation_id=1, error=None):
    return sdk_event("tool_call",status,{"name":name,"description":f"MCP {name}","message":message,"error":error},correlation_id)


def result_event(failed=False):
    # Amounts arrive as Decimal-serialized strings, as on the wire.
    return sdk_event("result","success",{"reply":"done","cost":{"failed":failed,"input_tokens":1200,"cached_tokens":0,
                     "output_tokens":300,"input_cost":"0.0090","output_cost":"0.0033","total":"0.0123"}})


class FakeRun:
    def __init__(self, evts, message, thread_id="thread-abc", fail_with=None):
        self._events, self._message, self._fail_with = evts, message, fail_with
        self.thread = types.SimpleNamespace(id=thread_id)
        self.message_id = uuid.UUID(MESSAGE_ID)

    def __aiter__(self):
        async def gen():
            for e in self._events:
                yield e
            if self._fail_with:
                raise self._fail_with
        return gen()

    async def result(self):
        return self._message


def install_fake(monkeypatch, run, start_error=None):
    calls=[]

    class FakeClient:
        def __init__(self, **kwargs):
            calls.append(("client",kwargs))
            self.chat=types.SimpleNamespace(start=self.start, send=self.send)
        async def __aenter__(self): return self
        async def __aexit__(self, *exc): return None
        async def start(self, **kwargs):
            calls.append(("start",kwargs))
            if start_error:
                raise start_error
            return run
        async def send(self, thread_id, **kwargs):
            calls.append(("send",thread_id,kwargs)); return run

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


def message(status, content="", error_code=None, questions=None):
    """A real SDK Message, so the backend is tested against the fields the SDK actually exposes."""
    return Message.model_validate({"id":MESSAGE_ID,"thread_id":str(uuid.uuid4()),"role":"assistant","content":content,
                                   "error_code":error_code,"questions":questions,"live":False,"status":status,
                                   "events":None,"structured_output":None,"files":[],"agent":None})


def test_successful_run_is_persisted_and_continuable(client,monkeypatch):
    run=FakeRun([tool_event("get_incident","running"),tool_event("get_incident","success","ok")],
                message(MessageStatus.success,"Root cause: timeout"))
    calls=install_fake(monkeypatch,run)
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 200
    assert r.json()["thread_id"] == "thread-abc"
    latest=client.get("/api/agent-runs",headers=TOKEN).json()["runs"][-1]
    # The running and success phases of one call are a single trace entry.
    assert latest["status"] == "success" and [t["detail"] for t in latest["trace"]] == ["ok"]
    assert client.post("/api/investigations/thread-abc/continue",headers=TOKEN).status_code == 200
    assert calls[-1][:2] == ("send","thread-abc")


def test_failed_run_status_is_not_reported_as_success(client,monkeypatch):
    install_fake(monkeypatch,FakeRun([result_event(failed=True)],message(MessageStatus.failed,"",error_code="budget_exhausted")))
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 502 and "budget_exhausted" in r.json()["detail"]
    latest=store.latest_agent_run()
    assert (latest["status"],latest["outcome"],latest["message_id"]) == ("failed","incomplete",MESSAGE_ID)
    assert latest["cost"]["failed"] is True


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
            for correlation_id, (name, arguments) in enumerate(self._tool_calls, start=1):
                yield tool_event(name, "running", correlation_id=correlation_id)
                result = await mcp.call_tool(name, arguments() if callable(arguments) else arguments)
                yield tool_event(name, "success", str(result)[:200], correlation_id=correlation_id)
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
    r=client.post("/api/investigations",headers=TOKEN)
    assert (r.status_code,r.json()["status"],r.json()["outcome"]) == (200,"success","proposal_pending")
    board=client.get("/api/dashboard").json()
    (proposal,)=board["proposals"]
    assert (proposal["status"],proposal["created_by"],board["service"]["status"]) == ("pending","mcp-agent","degraded")
    assert client.post("/api/investigations",headers=TOKEN).status_code == 409
    assert client.post(f"/api/proposals/{proposal['id']}/decision",headers=TOKEN,json={"approve":True}).status_code == 200
    assert client.post("/api/investigations",headers=TOKEN).status_code == 409
    r=client.post("/api/investigations/thread-abc/continue",headers=TOKEN)
    assert (r.status_code,r.json()["outcome"]) == (200,"rollback_executed")
    board=r.json()["dashboard"]
    assert (board["service"]["release"],board["service"]["status"],board["incident"]["status"]) == ("v2.4.0","healthy","resolved")
    assert board["proposals"][0]["status"] == "executed"
    metrics=board["metrics"]
    assert (metrics["error_rate_pct"],metrics["p95_latency_ms"]) == (metrics["baseline_error_rate_pct"],metrics["baseline_p95_latency_ms"])
    # Each run is saved as "running" as soon as Cominty accepts it, then finalized.
    assert decisions(board) == [("system","incident_seeded"),("backend","agent_run_running"),("mcp-agent","proposal_created"),
                                ("backend","agent_run_success"),("human-reviewer","proposal_approved"),("backend","agent_run_running"),
                                ("mcp-agent","rollback_executed"),("backend","agent_run_success")]
    assert [t["name"] for t in r.json()["trace"]] == ["get_rollback_proposals","execute_approved_rollback","verify_service_health"]
    assert calls == [("start",8),("send","thread-abc",8)]


def test_scenario_b_mocked_tool_path_records_abstention_without_remediation(client, monkeypatch, tmp_path):
    # The tool sequence is scripted here; this checks API bookkeeping, not agent judgment.
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "scenario-b.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_INCIDENT_ID", "INC-2043")
    store.initialize("INC-2043")
    run = ToolCallingRun([
        ("get_incident", {"incident_id": "INC-2043"}),
        ("get_service_metrics", {"service_id": "checkout-api"}),
        ("get_recent_logs", {"service_id": "checkout-api"}),
        ("get_deployment_history", {"service_id": "checkout-api"}),
        ("assess_remediation", {"incident_id": "INC-2043", "target_release": "v2.4.1"}),
        ("record_no_action", {"incident_id": "INC-2043", "decision": "needs_more_evidence",
                              "reason": "Request provider status and independent traces"}),
    ], "Provider failure is plausible; application cause is unverified.")
    calls = install_fake(monkeypatch, run)
    response = client.post("/api/investigations", headers=TOKEN)
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_more_evidence"
    prompt = next(kwargs["message"] for name, kwargs in calls if name == "start")
    assert "INC-2043" in prompt and "record_no_action" in prompt
    assert store.get_incident("INC-2043")["status"] == "open"
    assert store.get_service()["release"] == "v2.4.2"
    assert not store.get_proposals("INC-2043")
    assert client.get("/api/evidence").status_code == 409
    assert client.post("/api/reset", headers=TOKEN).status_code == 409
    assert client.get("/api/investigation-decisions", headers=TOKEN).json()["decisions"][0]["decision"] == "needs_more_evidence"
    assert client.post("/api/investigations", headers=TOKEN).status_code == 409


def test_api_workflow_rejection_changes_nothing(client,monkeypatch):
    install_runs(monkeypatch,ToolCallingRun(INVESTIGATE,"Proposed rollback"),ToolCallingRun(FOLLOW_UP,"Attempted"))
    client.post("/api/investigations",headers=TOKEN)
    proposal=client.get("/api/dashboard").json()["proposals"][0]
    assert client.post(f"/api/proposals/{proposal['id']}/decision",headers=TOKEN,json={"approve":False}).status_code == 200
    r=client.post("/api/investigations/thread-abc/continue",headers=TOKEN)
    assert r.json()["outcome"] == "rejected_no_action"
    board=r.json()["dashboard"]
    assert (board["service"]["release"],board["service"]["status"],board["incident"]["status"]) == ("v2.4.1","degraded","open")
    assert ("mcp-agent","rollback_executed") not in decisions(board)
    # The agent did try; the server-side gate refused it and the trace keeps the tool's own answer.
    attempt=next(t for t in r.json()["trace"] if t["name"] == "execute_approved_rollback")
    assert "approval required" in attempt["detail"]


def test_later_continuation_after_rejection_with_questions_needs_input(client,monkeypatch):
    install_runs(monkeypatch,ToolCallingRun(INVESTIGATE,"Proposed rollback"),ToolCallingRun(FOLLOW_UP[:1],"Rejected"))
    client.post("/api/investigations",headers=TOKEN)
    proposal=store.get_proposals()[0]
    client.post(f"/api/proposals/{proposal['id']}/decision",headers=TOKEN,json={"approve":False})
    assert client.post("/api/investigations/thread-abc/continue",headers=TOKEN).json()["outcome"] == "rejected_no_action"

    questions=[{"prompt":"What should I investigate next?","options":[]}]
    install_fake(monkeypatch,FakeRun([],message(MessageStatus.success,"Need direction",questions=questions)))
    later=client.post("/api/investigations/thread-abc/continue",headers=TOKEN)
    assert (later.status_code,later.json()["outcome"],later.json()["questions"]) == (200,"needs_input",questions)


def test_later_continuation_after_rejection_without_new_decision_is_incomplete(client,monkeypatch):
    install_runs(monkeypatch,ToolCallingRun(INVESTIGATE,"Proposed rollback"),ToolCallingRun(FOLLOW_UP[:1],"Rejected"))
    client.post("/api/investigations",headers=TOKEN)
    proposal=store.get_proposals()[0]
    client.post(f"/api/proposals/{proposal['id']}/decision",headers=TOKEN,json={"approve":False})
    assert client.post("/api/investigations/thread-abc/continue",headers=TOKEN).json()["outcome"] == "rejected_no_action"

    install_fake(monkeypatch,FakeRun([],message(MessageStatus.success,"No new decision")))
    later=client.post("/api/investigations/thread-abc/continue",headers=TOKEN)
    assert (later.status_code,later.json()["outcome"]) == (200,"incomplete")


def test_recovery_is_not_claimed_without_an_executed_rollback(client,monkeypatch):
    # The agent stops after reading proposals (step cap) but its text claims recovery.
    install_runs(monkeypatch,ToolCallingRun(INVESTIGATE,"Proposed"),ToolCallingRun(FOLLOW_UP[:1],"Rolled back, service recovered"))
    client.post("/api/investigations",headers=TOKEN)
    proposal=client.get("/api/dashboard").json()["proposals"][0]
    client.post(f"/api/proposals/{proposal['id']}/decision",headers=TOKEN,json={"approve":True})
    r=client.post("/api/investigations/thread-abc/continue",headers=TOKEN)
    assert (r.status_code,r.json()["status"],r.json()["outcome"]) == (200,"success","incomplete")
    assert r.json()["dashboard"]["service"]["status"] == "degraded"


def test_investigation_that_stops_before_proposing_is_incomplete(client,monkeypatch):
    # Reaching max_steps still ends with status success, and no SDK field says the cap was hit.
    install_runs(monkeypatch,ToolCallingRun(INVESTIGATE[:2],"I used my tool budget. Continue?"),None)
    r=client.post("/api/investigations",headers=TOKEN)
    assert (r.status_code,r.json()["status"],r.json()["outcome"]) == (200,"success","incomplete")
    assert store.latest_agent_run()["outcome"] == "incomplete"


def test_clarifying_questions_mean_the_run_needs_input(client,monkeypatch):
    questions=[{"prompt":"Which incident should I investigate?","options":["INC-1042"]}]
    install_fake(monkeypatch,FakeRun([],message(MessageStatus.success,"Which incident?",questions=questions)))
    r=client.post("/api/investigations",headers=TOKEN)
    assert (r.status_code,r.json()["outcome"],r.json()["questions"]) == (200,"needs_input",questions)
    assert store.latest_agent_run()["questions"] == questions


def test_tool_call_phases_are_correlated_into_one_entry(client,monkeypatch):
    install_fake(monkeypatch,FakeRun([tool_event("get_incident","running",correlation_id=7),
                                      tool_event("get_incident","success",'{"id": "INC-1042"}',correlation_id=7)],
                                     message(MessageStatus.success,"done")))
    (entry,)=client.post("/api/investigations",headers=TOKEN).json()["trace"]
    assert (entry["name"],entry["status"],entry["detail"],entry["correlation_id"]) == ("get_incident","success",'{"id": "INC-1042"}',7)
    assert len(entry["event_ids"]) == 2


def test_repeated_and_parallel_calls_of_one_tool_stay_separate(client,monkeypatch):
    install_fake(monkeypatch,FakeRun([
        tool_event("get_recent_logs","running",correlation_id=1),tool_event("get_recent_logs","success","first",correlation_id=1),
        tool_event("get_recent_logs","running",correlation_id=1),tool_event("get_recent_logs","success","second",correlation_id=1),
        tool_event("get_service_metrics","running",correlation_id=2),tool_event("get_service_metrics","running",correlation_id=3),
        tool_event("get_service_metrics","success","third",correlation_id=3),tool_event("get_service_metrics","success","fourth",correlation_id=2),
    ],message(MessageStatus.success,"done")))
    trace=client.post("/api/investigations",headers=TOKEN).json()["trace"]
    assert [(t["name"],t["correlation_id"],t["detail"]) for t in trace] == [
        ("get_recent_logs",1,"first"),("get_recent_logs",1,"second"),("get_service_metrics",2,"fourth"),("get_service_metrics",3,"third")]


def test_overlapping_calls_sharing_a_correlation_id_are_paired_first_in_first_out(client,monkeypatch):
    # If correlation_id turns out to be per message, two open calls of one tool are indistinguishable;
    # completions are paired with the oldest open call, and neither call is merged away.
    install_fake(monkeypatch,FakeRun([
        tool_event("get_recent_logs","running",correlation_id=9),tool_event("get_recent_logs","running",correlation_id=9),
        tool_event("get_recent_logs","success","a",correlation_id=9),tool_event("get_recent_logs","success","b",correlation_id=9),
    ],message(MessageStatus.success,"done")))
    trace=client.post("/api/investigations",headers=TOKEN).json()["trace"]
    assert [(t["status"],t["detail"]) for t in trace] == [("success","a"),("success","b")]


def test_tool_errors_and_unfinished_calls_keep_their_status(client,monkeypatch):
    install_fake(monkeypatch,FakeRun([
        tool_event("execute_approved_rollback","running",correlation_id=4),
        tool_event("execute_approved_rollback","error",error="approval required",correlation_id=4),
        tool_event("verify_service_health","running",correlation_id=5),
        tool_event("get_incident","success","resumed",correlation_id=6),  # its running phase was never seen
    ],message(MessageStatus.success,"done")))
    trace=client.post("/api/investigations",headers=TOKEN).json()["trace"]
    assert [(t["name"],t["status"],t["detail"]) for t in trace] == [
        ("execute_approved_rollback","error","approval required"),("verify_service_health","incomplete",""),
        ("get_incident","success","resumed")]
    assert trace[2]["started_at"] is None and trace[2]["finished_at"]


def test_run_records_message_id_and_reported_cost(client,monkeypatch):
    install_fake(monkeypatch,FakeRun([tool_event("get_incident","running"),tool_event("get_incident","success","ok"),result_event()],
                                     message(MessageStatus.success,"done")))
    body=client.post("/api/investigations",headers=TOKEN).json()
    latest=store.latest_agent_run()
    # Amounts stay exact decimal strings; the SDK does not say which currency they are in.
    cost={"total":"0.0123","input_cost":"0.0090","output_cost":"0.0033","currency":None,
          "input_tokens":1200,"cached_tokens":0,"output_tokens":300,"failed":False}
    assert (body["message_id"],body["cost"]) == (MESSAGE_ID,cost)
    assert (latest["message_id"],latest["cost"]) == (MESSAGE_ID,cost)
    assert [t["kind"] for t in latest["trace"]] == ["tool"]
    # The unauthenticated dashboard carries status only; the admin-gated run response carries details.
    public=client.get("/api/dashboard").json()["latest_run"]
    assert public["message_id"] is None and "cost" not in public
    assert public["trace"] == [] and public["summary"] == ""


def test_client_has_an_explicit_timeout(client,monkeypatch):
    calls=install_fake(monkeypatch,FakeRun([],message(MessageStatus.success,"done")))
    client.post("/api/investigations",headers=TOKEN)
    (kwargs,)=[c[1] for c in calls if c[0] == "client"]
    assert kwargs["timeout"] == api.COMINTY_TIMEOUT_S and 60 < api.COMINTY_TIMEOUT_S <= 300


def test_lost_stream_is_recorded_as_interrupted_and_never_retried(client,monkeypatch):
    run=FakeRun([tool_event("get_incident","running",correlation_id=1),tool_event("get_incident","success","ok",correlation_id=1),
                 tool_event("get_service_metrics","running",correlation_id=2)],
                message(MessageStatus.success),fail_with=cominty_sdk.APIConnectionError("Stream to /chat/messages/x/stream timed out"))
    calls=install_fake(monkeypatch,run)
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 504 and "may still be running" in r.json()["detail"]
    latest=store.latest_agent_run()
    assert (latest["status"],latest["thread_id"],latest["message_id"],latest["error"]) == ("interrupted","thread-abc",MESSAGE_ID,"APIConnectionError")
    assert [(t["name"],t["status"]) for t in latest["trace"]] == [("get_incident","success"),("get_service_metrics","incomplete")]
    assert [c[0] for c in calls].count("start") == 1
    assert store.known_thread("thread-abc")  # the same thread can be inspected or continued later


def test_connection_lost_before_cominty_answers_is_interrupted(client,monkeypatch):
    calls=install_fake(monkeypatch,None,start_error=cominty_sdk.APIConnectionError("POST /chat timed out"))
    r=client.post("/api/investigations",headers=TOKEN)
    # No answer: Cominty may or may not have started the run, and there is no thread id to point at.
    assert r.status_code == 504 and "may have started" in r.json()["detail"]
    latest=store.latest_agent_run()
    assert (latest["status"],latest["thread_id"],latest["message_id"]) == ("interrupted",None,None)
    assert [c[0] for c in calls].count("start") == 1


def test_api_error_before_the_run_starts_is_a_confirmed_failure(client,monkeypatch):
    error=cominty_sdk.AuthError("HTTP 401",status_code=401,detail="provider body",body={"detail":"provider body"})
    install_fake(monkeypatch,None,start_error=error)
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 502 and "AuthError" in r.json()["detail"] and "provider body" not in r.json()["detail"]
    assert (store.latest_agent_run()["status"],store.latest_agent_run()["error"]) == ("failed","AuthError")
    calls=install_fake(monkeypatch,FakeRun([],message(MessageStatus.success,"done")))
    assert client.post("/api/investigations",headers=TOKEN).status_code == 200
    assert [call[0] for call in calls].count("start") == 1


def test_server_shutdown_mid_stream_keeps_the_partial_reply(client,monkeypatch):
    partial=message(MessageStatus.running,"Partial findings: timeout reduced to 100 ms")
    install_fake(monkeypatch,FakeRun([],message(MessageStatus.success),
                                     fail_with=cominty_sdk.StreamInterrupted("server shut down",partial=partial)))
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 504
    latest=store.latest_agent_run()
    assert (latest["status"],latest["summary"],latest["message_id"]) == ("interrupted","Partial findings: timeout reduced to 100 ms",MESSAGE_ID)


def test_new_investigation_after_a_rejection_that_stops_early_is_incomplete(client,monkeypatch):
    install_runs(monkeypatch,ToolCallingRun(INVESTIGATE,"Proposed"),ToolCallingRun(FOLLOW_UP[:1],"Rejected, nothing done"))
    client.post("/api/investigations",headers=TOKEN)
    proposal=client.get("/api/dashboard").json()["proposals"][0]
    client.post(f"/api/proposals/{proposal['id']}/decision",headers=TOKEN,json={"approve":False})
    assert client.post("/api/investigations",headers=TOKEN).status_code == 409
    assert client.post("/api/investigations/thread-abc/continue",headers=TOKEN).json()["outcome"] == "rejected_no_action"
    install_runs(monkeypatch,ToolCallingRun(INVESTIGATE[:2],"Continue?"),None)
    assert client.post("/api/investigations",headers=TOKEN).json()["outcome"] == "incomplete"


def test_successful_but_incomplete_run_requires_continuation(client,monkeypatch):
    calls=install_fake(monkeypatch,FakeRun([],message(MessageStatus.success,"More evidence needed")))
    first=client.post("/api/investigations",headers=TOKEN)
    assert (first.status_code,first.json()["outcome"]) == (200,"incomplete")
    blocked=client.post("/api/investigations",headers=TOKEN)
    assert blocked.status_code == 409
    assert [call[0] for call in calls].count("start") == 1
    continued=client.post("/api/investigations/thread-abc/continue",headers=TOKEN)
    assert continued.status_code == 200
    assert calls[-1][:2] == ("send","thread-abc")
    assert "Continue the incident investigation" in calls[-1][2]["message"]


class ObservingRun(FakeRun):
    """Records what the backend has persisted while the stream is still open."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen=None

    def __aiter__(self):
        inner=super().__aiter__()
        async def gen():
            async for event in inner:
                self.seen=self.seen or store.latest_agent_run()
                yield event
        return gen()


def test_run_is_saved_as_running_while_the_stream_is_open(client,monkeypatch):
    run=ObservingRun([tool_event("get_incident","running")],message(MessageStatus.success,"done"))
    install_fake(monkeypatch,run)
    client.post("/api/investigations",headers=TOKEN)
    assert (run.seen["status"],run.seen["thread_id"],run.seen["message_id"]) == ("running","thread-abc",MESSAGE_ID)
    assert len([a for a in store.audit_log() if a["action"].startswith("agent_run_")]) == 2
    assert store.latest_agent_run()["status"] == "success"  # the same row was finalized


def test_cancelled_request_keeps_the_run_ids(client,monkeypatch):
    import asyncio
    install_fake(monkeypatch,FakeRun([tool_event("get_incident","running")],message(MessageStatus.success),
                                     fail_with=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(api._run_agent(None))
    latest=store.latest_agent_run()
    assert (latest["status"],latest["thread_id"],latest["message_id"],latest["error"]) == ("interrupted","thread-abc",MESSAGE_ID,"CancelledError")
    assert store.known_thread("thread-abc")


def test_bookkeeping_failure_does_not_mask_the_cominty_error(client,monkeypatch):
    import sqlite3
    install_fake(monkeypatch,FakeRun([],message(MessageStatus.success),fail_with=cominty_sdk.APIConnectionError("lost")))
    def locked(*args,**kwargs):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(store,"run_outcome",locked)
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 504 and "APIConnectionError" in r.json()["detail"]


@pytest.mark.parametrize("unfinished",[MessageStatus.running,MessageStatus.pending])
def test_unfinished_final_message_is_interrupted_not_failed(client,monkeypatch,unfinished):
    install_fake(monkeypatch,FakeRun([],message(unfinished,"half way")))
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 504
    assert (store.latest_agent_run()["status"],store.latest_agent_run()["summary"]) == ("interrupted","half way")


def test_unexpected_error_inside_start_is_interrupted_not_a_confirmed_failure(client,monkeypatch):
    # e.g. the POST succeeded but the SDK could not parse the reply: Cominty may have started the run.
    install_fake(monkeypatch,None,start_error=cominty_sdk.SDKError("no live assistant message"))
    r=client.post("/api/investigations",headers=TOKEN)
    assert r.status_code == 504
    assert (store.latest_agent_run()["status"],store.latest_agent_run()["error"]) == ("interrupted","SDKError")


def test_tool_event_the_sdk_cannot_validate_is_kept(client,monkeypatch):
    unvalidated=sdk_event("tool_call","success",{"name":"get_incident","message":"ok"})  # no description
    assert isinstance(unvalidated,events.UnknownEvent)
    install_fake(monkeypatch,FakeRun([tool_event("get_incident","running"),unvalidated],message(MessageStatus.success,"done")))
    trace=client.post("/api/investigations",headers=TOKEN).json()["trace"]
    assert [(t["name"],t["status"],t["detail"]) for t in trace] == [("get_incident","success","ok")]


def test_calls_of_different_tools_sharing_a_correlation_id_are_not_crossed(client,monkeypatch):
    install_fake(monkeypatch,FakeRun([
        tool_event("get_incident","running",correlation_id=1),tool_event("get_recent_logs","running",correlation_id=1),
        tool_event("get_recent_logs","success","L",correlation_id=1),tool_event("get_incident","success","I",correlation_id=1),
    ],message(MessageStatus.success,"done")))
    trace=client.post("/api/investigations",headers=TOKEN).json()["trace"]
    assert [(t["name"],t["detail"]) for t in trace] == [("get_incident","I"),("get_recent_logs","L")]


def test_questions_in_a_partial_reply_mean_the_run_needs_input(client,monkeypatch):
    partial=message(MessageStatus.running,"Which incident?",questions=[{"prompt":"Which incident?","options":["INC-1042"]}])
    install_fake(monkeypatch,FakeRun([],message(MessageStatus.success),
                                     fail_with=cominty_sdk.StreamInterrupted("server shut down",partial=partial)))
    client.post("/api/investigations",headers=TOKEN)
    latest=store.latest_agent_run()
    assert (latest["status"],latest["outcome"],latest["questions"]) == ("interrupted","needs_input",partial.model_dump(mode="json")["questions"])


@pytest.mark.parametrize("status",["running","interrupted"])
def test_unresolved_run_blocks_new_paid_execution(client,monkeypatch,status):
    store.record_agent_run("thread-abc","investigate",status,outcome="incomplete")
    calls=install_fake(monkeypatch,FakeRun([],message(MessageStatus.success,"done")))
    for path in ("/api/investigations","/api/investigations/thread-abc/continue"):
        response=client.post(path,headers=TOKEN)
        assert response.status_code == 409
        assert "unresolved" in response.json()["detail"]
    assert calls == []


def test_stream_interruption_blocks_a_second_paid_run(client,monkeypatch):
    calls=install_fake(monkeypatch,FakeRun([],message(MessageStatus.success),
        fail_with=cominty_sdk.APIConnectionError("stream lost")))
    assert client.post("/api/investigations",headers=TOKEN).status_code == 504
    assert client.post("/api/investigations",headers=TOKEN).status_code == 409
    assert [call[0] for call in calls].count("start") == 1
