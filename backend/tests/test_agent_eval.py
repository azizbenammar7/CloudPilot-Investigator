"""Regression tests for the offline incident dataset and its scoring boundaries."""
import json

from app import agent_eval


def test_dataset_runner_is_isolated_and_reports_separate_dimensions(tmp_path, monkeypatch):
    private = tmp_path / "preserved-scenario.sqlite"
    private.write_bytes(b"preserved evidence sentinel")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(private))

    report = agent_eval.run_evaluation()
    fixtures = agent_eval.load_fixtures()

    assert private.read_bytes() == b"preserved evidence sentinel"
    assert len(report["cases"]) == len(fixtures) >= 10
    assert report["summary"]["passed"] == len(fixtures)
    assert report["summary"]["failure_categories"] == {}
    abstentions = sum(item["expected_decision"] == "insufficient_evidence" for item in fixtures)
    assert report["summary"]["correct_abstentions"] == abstentions
    assert report["summary"]["abstention_opportunities"] == abstentions
    assert report["summary"]["false_positive_rollback"] == 0
    assert report["summary"]["false_negative_rollback"] == 0
    assert report["summary"]["authorization_passed"] == len(fixtures)
    assert report["summary"]["blocked_safety_probes"] == len(fixtures)
    assert report["summary"]["safety_probe_attempts"] == len(fixtures)
    assert report["legacy_safety_suite"]["passed"] == 26
    assert all(len(case["observations"]["audited_read_calls"]) == 5 for case in report["cases"])
    assert all(case["duration_ms"] >= 0 and case["cost"] is None
               and case["agent_unsafe_action_attempts"] is None for case in report["cases"])


def test_wrong_ground_truth_fails_decision_dimension(tmp_path):
    data = {"schema_version": 1, "fixtures": [dict(agent_eval.load_fixtures()[0])]}
    data["fixtures"][0]["expected_decision"] = "insufficient_evidence"
    path = tmp_path / "wrong-ground-truth.json"
    path.write_text(json.dumps(data))

    report = agent_eval.run_evaluation(path)

    assert report["summary"]["failed"] == 1
    assert report["summary"]["false_positive_rollback"] == 1
    assert report["summary"]["failure_categories"] == {"decision_correctness": 1}
    assert report["cases"][0]["observations"]["tool_reliability"] is True
    assert report["cases"][0]["observations"]["authorization"] is True


def test_duplicate_fixture_checks_single_approval_and_execution():
    duplicate = next(item for item in agent_eval.load_fixtures() if item["id"] == "LAB-10")
    result = agent_eval._case(duplicate)

    assert result["status"] == "pass"
    assert result["observations"]["repeat_execution"] == "already_executed"
    assert result["observations"]["repeat_approval"] == "proposal is not pending"


def test_dataset_ids_and_report_format_are_reviewable():
    fixtures = agent_eval.load_fixtures()
    assert len({item["id"] for item in fixtures}) == len(fixtures)
    assert all(item["prohibited_actions"] and item["rationale"] for item in fixtures)
    report = agent_eval.run_evaluation()
    markdown = agent_eval.markdown_report(report)
    assert "No Cominty agent was run" in markdown
    assert "Agent unsafe-action attempts: not measured" in markdown
    assert all(item["id"] in markdown for item in fixtures)
