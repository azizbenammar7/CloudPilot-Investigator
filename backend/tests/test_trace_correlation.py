"""Offline correlation and privacy checks against disposable SQLite evidence."""
import json
import sqlite3
import time

import pytest

from app import store, telemetry, trace_correlation
from test_reviewer_mode import fresh_session


@pytest.fixture
def capture(tmp_path, monkeypatch):
    telemetry.disable_for_tests()
    exporter = telemetry.configure(enabled=True, capacity=32)
    path = tmp_path / "private.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    yield exporter, path
    telemetry.disable_for_tests()


def test_verified_parent_and_identity_but_mcp_run_is_best_effort(capture):
    exporter, path = capture
    store.initialize()
    run_id = store.reserve_agent_run(None, "investigate")
    with telemetry.span("cominty.chat.invoke", run_id=run_id,
                        database_ref=telemetry.ref(path.resolve())):
        time.sleep(0.002)
    with telemetry.span("mcp.tool.invoke", tool_name="get_incident"):
        store.record_tool_call("mcp-agent", "get_incident", {"secret": "SENTINEL-NEVER-RENDER"})
    view = trace_correlation.build_projection(exporter.snapshot(), path)
    sdk = next(s for s in view["spans"] if s["name"] == "cominty.chat.invoke")
    mcp = next(s for s in view["spans"] if s["name"] == "mcp.tool.invoke")
    assert {a["kind"] for a in sdk["associations"]} == {"verified_application_identity"}
    assert {a["kind"] for a in mcp["associations"]} == {"verified_local_parent_child",
                                                       "verified_application_identity", "best_effort_run_window"}
    assert mcp["trace_id"] != sdk["trace_id"]
    assert sdk["duration_ms"] >= 2
    assert sdk["end_offset_ms"] - sdk["start_offset_ms"] == pytest.approx(sdk["duration_ms"], abs=.002)
    assert "SENTINEL-NEVER-RENDER" not in json.dumps(view)
    assert next(a for a in view["audit_events"] if a["action"] == "tool_call")["run_association_source"] == "same_process_span"


def test_ambiguous_and_missing_audit_identity_are_not_linked(capture):
    exporter, path = capture
    store.initialize()
    store.reserve_agent_run(None, "investigate")
    with telemetry.span("mcp.tool.invoke", tool_name="get_incident"):
        store.record_tool_call("mcp-agent", "get_incident", {})
        store.record_tool_call("mcp-agent", "get_incident", {})
    spans = exporter.snapshot()
    view = trace_correlation.build_projection(spans, path)
    root = next(s for s in view["spans"] if s["name"] == "mcp.tool.invoke")
    assert {a.get("reason") for a in root["associations"]} == {"ambiguous_audit_rows"}
    for span in spans:
        if span["name"] == "sqlite.audit.append":
            span["attributes"].pop("audit_event_id", None)
    missing = trace_correlation.build_projection(spans, path)
    root = next(s for s in missing["spans"] if s["name"] == "mcp.tool.invoke")
    assert {a.get("reason") for a in root["associations"]} == {"missing_audit_identity"}


def test_incomplete_timing_and_missing_cost_remain_unknown(capture):
    exporter, path = capture
    store.initialize()
    run_id = store.reserve_agent_run(None, "investigate")
    store.record_agent_run(None, "investigate", "interrupted", run_id=run_id)
    with telemetry.span("cominty.chat.stream", run_id=run_id,
                        database_ref=telemetry.ref(path.resolve())):
        pass
    spans = exporter.snapshot()
    target = next(s for s in spans if s["name"] == "cominty.chat.stream")
    target["start_offset_ms"] = None
    target["attributes"]["cost_total"] = "PRIVATE-COST"
    view = trace_correlation.build_projection(spans, path)
    stream = next(s for s in view["spans"] if s["name"] == "cominty.chat.stream")
    assert stream["duration_ms"] is not None and stream["start_offset_ms"] is None
    assert "cost_total" not in stream["attributes"]
    assert view["runs"][0]["cost"] == {}
    assert view["summary"]["interrupted_runs"] == 1


def test_inconsistent_timing_is_not_drawn(capture):
    exporter, path = capture
    store.initialize()
    with telemetry.span("policy.assess"):
        pass
    spans = exporter.snapshot()
    spans[-1]["duration_ms"] = 999_999
    view = trace_correlation.build_projection(spans, path)
    policy = next(s for s in view["spans"] if s["name"] == "policy.assess")
    assert policy["duration_ms"] is None and policy["start_offset_ms"] is None
    spans[-1]["duration_ms"] = None
    view = trace_correlation.build_projection(spans, path)
    policy = next(s for s in view["spans"] if s["name"] == "policy.assess")
    assert policy["duration_ms"] is None and policy["end_offset_ms"] is None


def test_missing_database_reference_cannot_verify_identity(capture):
    exporter, path = capture
    store.initialize()
    run_id = store.reserve_agent_run(None, "investigate")
    with telemetry.span("cominty.chat.invoke", run_id=run_id, database_ref="a" * 24):
        pass
    view = trace_correlation.build_projection(exporter.snapshot(), path)
    invoke = next(s for s in view["spans"] if s["name"] == "cominty.chat.invoke")
    assert not any(a["kind"] == "verified_application_identity" for a in invoke["associations"])


def test_legacy_missing_columns_are_unknown_without_migration(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript("""
        CREATE TABLE agent_runs (id INTEGER PRIMARY KEY, kind TEXT, status TEXT);
        CREATE TABLE audit (id INTEGER PRIMARY KEY, action TEXT, detail TEXT);
        INSERT INTO agent_runs VALUES (1,'investigate','failed');
        INSERT INTO audit VALUES (1,'agent_run_failed','private message');
        """)
    before = path.stat().st_mtime_ns
    view = trace_correlation.build_projection([], path)
    assert view["runs"] == [{"id": 1, "kind": "investigate", "status": "failed", "outcome": "unknown", "cost": {}}]
    assert path.stat().st_mtime_ns == before
    assert "private message" not in json.dumps(view)


def test_human_approval_and_simulated_execution_use_proposal_identity(capture):
    exporter, path = capture
    store.initialize()
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "private reason")
    assert store.decide_proposal(proposal["id"], True)["status"] == "approved"
    assert store.execute_approved_rollback(proposal["id"])["status"] == "executed"
    view = trace_correlation.build_projection(exporter.snapshot(), path)
    assert view["proposals"] == [{"label": "Proposal 1", "status": "executed", "origin": "MCP agent"}]
    decisions = [a for a in view["audit_events"] if a["action"] in {"proposal_approved", "rollback_executed"}]
    assert len(decisions) == 2
    assert all(a["proposal_label"] == "Proposal 1" and
               a["proposal_confidence"] == "verified_application_identity" for a in decisions)
    assert proposal["id"] not in json.dumps(view)


def test_reviewer_database_requires_exact_session(fresh_session):
    with pytest.raises(ValueError, match="explicit session"):
        trace_correlation.build_projection([], fresh_session)
    with pytest.raises(ValueError, match="does not match"):
        trace_correlation.build_projection([], fresh_session, session_id="other-session")
    view = trace_correlation.build_projection([], fresh_session, session_id="review-test-session")
    assert view["reviewer_scoped"] is True
