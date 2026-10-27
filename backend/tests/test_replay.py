"""Recorded-mode checks use a disposable app database and the committed sanitized export."""
from copy import deepcopy
import pytest

from fastapi.testclient import TestClient

from app.api import app
from app import replay


def test_stable_order_and_invalid_timestamps():
    rows = [{"id": "late", "at": "not-a-date"}, {"id": "first", "at": "2026-10-25T10:00:00Z"},
            {"id": "tie", "at": "2026-10-25T12:00:00+02:00"}, {"id": "missing", "at": None}]
    assert [row["id"] for row in replay.order_events(rows)] == ["first", "tie", "late", "missing"]


def test_replay_preserves_sources_and_does_not_invent_nested_trace():
    result = replay.build_replay()
    events = result["events"]
    assert len(events) == 35
    assert [(e["title"], e["at"]) for e in events[3:5]] == [
        ("Incident began", "2026-10-23T17:04:40.880Z"),
        ("Error telemetry", "2026-10-23T17:04:40.880Z"),
    ]
    assert [(e["title"], e["at"]) for e in events[-2:]] == [
        ("Cominty run completed", "2026-10-25T15:57:46.171460+00:00"),
        ("Final recorded resolution state", "2026-10-25T15:57:46.171460+00:00"),
    ]
    assert [e["at"] for e in events if e["title"] == "MCP evidence read: get_incident"] == ["2026-10-25T15:42:47.208071+00:00"]
    assert next(e for e in events if e["title"] == "Human approval recorded")["references"] == ["audit:18"]
    assert next(e for e in events if e["title"] == "Cominty chat.send continuation")["provenance"] == "Documented reconstruction"
    assert all(e["provenance"] in {"SQLite", "MCP audit", "Cominty SDK trace", "Documented reconstruction"} for e in events)
    assert not any(e["provenance"] == "Cominty SDK trace" and "get_" in e["title"] for e in events)
    assert result["comparison"]["before"]["error_rate_pct"] == 38
    assert result["comparison"]["after"]["error_rate_pct"] == 0.3
    assert len([e for e in events if e["title"] == "Rollback executed in sandbox"]) == 1


def test_sanitizes_export_text_and_escapes_html():
    fixture = deepcopy(replay.read_export())
    fixture["verified_sandbox_state"]["logs"][0]["message"] = '<script>bad()</script> bearer abc123 api_key=secret name@example.com'
    event = next(e for e in replay.build_replay(fixture)["events"] if e["references"] == ["logs:1"])
    assert "abc123" not in event["detail"] and "secret" not in event["detail"] and "name@example.com" not in event["detail"]
    html = replay.html_report(fixture)
    assert "<script>" not in html and "<h1>INC-1042" in html
    assert "api_key" not in replay.markdown_report(fixture)


def test_report_citations_accuracy_and_uncertainty():
    report = replay.markdown_report()
    assert "24.8 seconds" in report
    assert "38% checkout errors" in report
    assert "audit:18" in report and "audit:21–23" in report
    assert "same-thread" in report
    assert "does not prove sole causality" in report
    assert "Recommendation:" in report
    assert "No separate final measurement or resolution timestamp" in report
    assert "four seconds" in report and "13 minutes" in report
    assert "26069855-" not in report  # no private thread identifier


def test_report_fails_closed_if_source_no_longer_supports_claims():
    fixture = deepcopy(replay.read_export())
    fixture["verified_sandbox_state"]["agent_runs"][1]["thread_id"] = "different-thread"
    with pytest.raises(ValueError, match="verified completed workflow"):
        replay.markdown_report(fixture)


def test_recorded_routes_require_admin_and_do_not_mutate_or_call_agent(tmp_path, monkeypatch):
    db = tmp_path / "isolated.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(db))
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN", "test-only-token")
    with TestClient(app) as client:
        for path in ("/api/recorded-replay", "/api/recorded-postmortem.md", "/api/recorded-postmortem.html"):
            assert client.get(path).status_code == 403
            assert client.get(path, headers={"X-Demo-Token": "wrong"}).status_code == 403
        before = db.read_bytes()
        headers = {"X-Demo-Token": "test-only-token"}
        assert client.get("/api/recorded-replay", headers=headers).status_code == 200
        md = client.get("/api/recorded-postmortem.md", headers=headers)
        html = client.get("/api/recorded-postmortem.html", headers=headers)
        assert md.status_code == html.status_code == 200
        assert "attachment" in md.headers["content-disposition"]
        assert "default-src 'none'" in html.headers["content-security-policy"]
        assert db.read_bytes() == before
