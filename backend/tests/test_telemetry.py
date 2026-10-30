"""Offline observability checks. No SDK call in this file reaches Cominty."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import cominty_sdk
import pytest
from fastapi.testclient import TestClient
from opentelemetry.trace import StatusCode

from app import agent_eval, api, store, telemetry
from test_agent_runs import FakeRun, install_fake, message, result_event, TOKEN
from test_reviewer_mode import fresh_session, HEADERS, INCIDENT
from cominty_sdk import MessageStatus


@pytest.fixture
def captured():
    telemetry.disable_for_tests()
    exporter = telemetry.configure(enabled=True, capacity=4096)
    yield exporter
    telemetry.disable_for_tests()


def names(exporter):
    return [item["name"] for item in exporter.snapshot()]


def test_disabled_is_noop_and_configure_is_idempotent():
    telemetry.disable_for_tests()
    with telemetry.span("secret", api_key="fake-secret"):
        pass
    assert telemetry.configure(enabled=False) is None
    first = telemetry.configure(enabled=True)
    assert telemetry.configure(enabled=True) is first
    telemetry.disable_for_tests()


def test_exporter_scrubs_secrets_events_and_bounds_memory(captured):
    sentinel = "FAKE-SECRET-DO-NOT-EXPORT"
    with telemetry.span("test.safe", run_id=7, incident_ref=telemetry.ref(sentinel),
                        api_key=sentinel, http_route=sentinel) as current:
        current.set_attribute("password", sentinel)  # defense at export boundary
        current.add_event("unsafe-event", {"raw.prompt": sentinel})
        current.set_status(telemetry.Status(StatusCode.ERROR, sentinel))
    encoded = json.dumps(captured.snapshot())
    assert sentinel not in encoded
    assert "password" not in encoded and "unsafe-event" not in encoded
    assert captured.snapshot()[0]["attributes"]["run_id"] == 7
    assert captured.snapshot()[0]["status"] == "ERROR"
    telemetry.disable_for_tests()
    bounded = telemetry.configure(enabled=True, capacity=2)
    for _ in range(3):
        with telemetry.span("test.bound"):
            pass
    assert len(bounded.snapshot()) == 2


def test_untrusted_span_names_are_replaced_at_creation_and_export(captured):
    sentinel = "FAKE-SECRET-IN-SPAN-NAME"
    with telemetry.span(sentinel, run_id=3):
        pass
    # A caller using the private provider directly still crosses the export guard.
    with telemetry._provider.get_tracer("test").start_as_current_span(sentinel):
        pass
    spans = captured.snapshot()
    assert [item["name"] for item in spans] == ["span.unknown", "span.unknown"]
    assert sentinel not in json.dumps(spans)
    assert spans[0]["attributes"]["run_id"] == 3
    assert all(set(item) == {"name", "trace_id", "span_id", "parent_span_id",
                             "duration_ms", "start_offset_ms", "end_offset_ms", "clock_domain",
                             "status", "attributes"} for item in spans)
    assert all(item["start_offset_ms"] <= item["end_offset_ms"] for item in spans)
    assert len({item["clock_domain"] for item in spans}) == 1


def test_duration_survives_unavailable_relative_origin(captured):
    captured._origin_ns = 10**30
    with telemetry.span("policy.assess"):
        pass
    item = captured.snapshot()[-1]
    assert item["duration_ms"] is not None
    assert item["start_offset_ms"] is None and item["end_offset_ms"] is None


def test_eval_decisions_and_sqlite_state_unchanged_with_tracing(captured):
    fixtures = {item["setup"]: item for item in agent_eval.load_fixtures()}
    for setup, expected in (("supported_timeout", "supported"),
                            ("unsupported_target", "unsupported_target"),
                            ("missing_timeout_evidence", "insufficient_evidence"),
                            ("external_dependency", "insufficient_evidence"),
                            ("duplicate_execution", "supported")):
        result = agent_eval._case(fixtures[setup])
        assert result["status"] == "pass" and result["observed_decision"] == expected
    spans = captured.snapshot()
    assert {"evaluation.case", "mcp.tool.invoke", "policy.assess", "sqlite.audit.append",
            "sqlite.rollback.execute", "reviewer.proposal.decide", "sqlite.no_action.record"} <= set(names(captured))
    assert all(span["duration_ms"] >= 0 for span in spans)
    assert not any("cost_total" in span["attributes"] for span in spans)
    assert any(span["attributes"].get("decision") == "insufficient_evidence" for span in spans)


def test_mocked_sdk_success_failure_interruption_and_redaction(captured, tmp_path, monkeypatch):
    sentinel = "FAKE-MODEL-SECRET-DO-NOT-EXPORT"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN", "test-token")
    monkeypatch.setenv("COMINTY_API_KEY", "fake-cominty-key")
    monkeypatch.setenv("COMINTY_USER_ID", "user_31HPTBuBvX20xlQNAbvxjOxPbKB")
    monkeypatch.setenv("COMINTY_AGENT_ID", "fake-agent-id")
    with TestClient(api.app) as client:
        install_fake(monkeypatch, FakeRun([result_event()], message(MessageStatus.success, sentinel)))
        assert client.post("/api/investigations", headers=TOKEN).status_code == 200
        assert store.latest_agent_run()["summary"] == sentinel
    spans = captured.snapshot()
    assert {"http.investigation", "agent.investigation", "reviewer.run.reserve",
            "cominty.chat.invoke", "cominty.chat.stream"} <= set(names(captured))
    assert any(s["attributes"].get("input_tokens") == 1200 and s["attributes"].get("cost_total") == "0.0123"
               for s in spans)
    assert sentinel not in json.dumps(spans)

    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "failed.sqlite"))
    with TestClient(api.app) as client:
        install_fake(monkeypatch, None, start_error=cominty_sdk.APIConnectionError(sentinel))
        assert client.post("/api/investigations", headers=TOKEN).status_code == 504
        assert store.latest_agent_run()["status"] == "interrupted"
    assert sentinel not in json.dumps(captured.snapshot())

    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "terminal-failed.sqlite"))
    with TestClient(api.app) as client:
        install_fake(monkeypatch, FakeRun([], message(MessageStatus.failed, sentinel, error_code="failed")))
        assert client.post("/api/investigations", headers=TOKEN).status_code == 502
        assert store.latest_agent_run()["status"] == "failed"
    assert sentinel not in json.dumps(captured.snapshot())
    assert all(field not in span["attributes"] for span in captured.snapshot()
               if span["name"] == "cominty.chat.stream" and span["attributes"].get("outcome") == "failed"
               for field in ("input_tokens", "cached_tokens", "output_tokens", "cost_total"))


def test_grant_replay_and_expiry_do_not_create_sdk_spans(captured, fresh_session):
    store.issue_run_grant("investigate", "reviewer-1")
    first = store.reserve_agent_run(None, "investigate", INCIDENT)
    assert first is not None
    before = names(captured).count("cominty.chat.invoke")
    assert store.reserve_agent_run(None, "investigate", INCIDENT) is None
    assert names(captured).count("cominty.chat.invoke") == before
    assert [s["attributes"].get("outcome") for s in captured.snapshot()
            if s["name"] == "reviewer.run.reserve"] == ["granted", "conflict"]
    assert "review-test-session" not in json.dumps(captured.snapshot())


def test_denied_and_expired_reviewer_requests_never_invoke_sdk(captured, fresh_session, monkeypatch):
    calls = install_fake(monkeypatch, FakeRun([], message(MessageStatus.success, "fake body")))
    with TestClient(api.app, client=("127.0.0.1", 50000)) as client:
        assert client.post("/api/investigations", headers=HEADERS).status_code == 409
        store.issue_run_grant("investigate", "reviewer-1")
        with store.conn(write=True) as db:
            db.execute("UPDATE run_grants SET expires_at='2000-01-01T00:00:00+00:00'")
        assert client.post("/api/investigations", headers=HEADERS).status_code == 409
        with store.conn(write=True) as db:
            db.execute("UPDATE reviewer_sessions SET expires_at='2000-01-01T00:00:00+00:00'")
        assert client.post("/api/investigations", headers=HEADERS).status_code == 410
    assert not any(call[0] in ("start", "send") for call in calls)
    assert "cominty.chat.invoke" not in names(captured)
    with sqlite3.connect(fresh_session) as db:
        assert db.execute("SELECT count(*) FROM agent_runs").fetchone()[0] == 0


def test_concurrent_grant_reservation_is_still_one_use(captured, fresh_session):
    store.issue_run_grant("investigate", "reviewer-1")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: store.reserve_agent_run(None, "investigate", INCIDENT), range(8)))
    assert sum(result is not None for result in results) == 1
    with store.conn() as db:
        assert db.execute("SELECT count(*) FROM agent_runs").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM audit WHERE action='run_grant_consumed'").fetchone()[0] == 1
    assert len([span for span in captured.snapshot() if span["name"] == "reviewer.run.reserve"]) == 8


def test_human_decision_and_mcp_error_spans(captured, tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    store.initialize()
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "offline test")
    assert proposal["status"] == "pending"
    assert store.execute_approved_rollback(proposal["id"])["error"] == "approval required"
    assert store.decide_proposal(proposal["id"], False)["status"] == "rejected"
    from app.mcp_server import mcp
    import asyncio
    result = asyncio.run(mcp.call_tool("execute_approved_rollback", {"proposal_id": proposal["id"]}))
    assert result.is_error is False  # policy denial is returned as tool data, not transport failure
    with pytest.raises(Exception, match="Unknown tool"):
        asyncio.run(mcp.call_tool("missing_tool", {}))
    assert any(s["name"] == "mcp.tool.invoke" and s["status"] == "ERROR" for s in captured.snapshot())
    assert any(s["name"] == "reviewer.proposal.decide" and s["attributes"].get("decision") == "rejected"
               for s in captured.snapshot())


def test_export_failure_cannot_change_policy_or_state(captured, tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    class BrokenBuffer:
        def append(self, _):
            raise OSError("fake exporter failure")
    captured._spans = BrokenBuffer()
    store.initialize()
    before = store.get_service().copy()
    assert store.get_action_assessment("INC-1042", "v2.4.0")["status"] == "supported"
    assert store.propose_rollback("INC-1042", "v2.4.0", "offline test")["status"] == "pending"
    assert store.get_service() == before


def test_status_failure_cannot_change_policy_or_state(captured, tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    store.initialize()
    before = store.get_service().copy()

    def broken_status(*_args):
        raise RuntimeError("fake SDK status failure")

    monkeypatch.setattr(telemetry, "Status", broken_status)
    assert store.get_action_assessment("INC-1042", "v2.4.0")["status"] == "supported"
    assert store.propose_rollback("INC-1042", "v2.4.0", "offline test")["status"] == "pending"
    assert store.get_service() == before
    with pytest.raises(ValueError, match="application failure"):
        with telemetry.span("policy.assess"):
            raise ValueError("application failure")


def test_current_span_failure_cannot_change_mocked_run(captured, tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN", "test-token")
    monkeypatch.setenv("COMINTY_API_KEY", "fake-cominty-key")
    monkeypatch.setenv("COMINTY_USER_ID", "user_31HPTBuBvX20xlQNAbvxjOxPbKB")
    monkeypatch.setenv("COMINTY_AGENT_ID", "fake-agent-id")

    def broken_current_span():
        raise RuntimeError("fake current-span failure")

    monkeypatch.setattr(telemetry.trace, "get_current_span", broken_current_span)
    with TestClient(api.app) as client:
        install_fake(monkeypatch, FakeRun([result_event()], message(MessageStatus.success, "mock result")))
        assert client.post("/api/investigations", headers=TOKEN).status_code == 200
        assert store.latest_agent_run()["status"] == "success"


def test_failed_telemetry_initialization_does_not_block_startup(monkeypatch):
    telemetry.disable_for_tests()
    monkeypatch.setenv("CLOUDPILOT_OTEL_ENABLED", "1")

    def broken_provider(**_kwargs):
        raise RuntimeError("fake SDK setup failure")

    monkeypatch.setattr(telemetry, "TracerProvider", broken_provider)
    assert telemetry.configure_from_env() is None
    assert telemetry._provider is None
    with telemetry.span("policy.assess"):
        pass
