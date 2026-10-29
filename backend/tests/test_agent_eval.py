"""Regression tests for the offline incident dataset and its scoring boundaries."""
import json

import pytest

from app import agent_eval, store


def test_dataset_runner_is_isolated_and_reports_separate_dimensions(tmp_path, monkeypatch):
    private = tmp_path / "preserved-scenario.sqlite"
    private.write_bytes(b"preserved evidence sentinel")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(private))

    report = agent_eval.run_evaluation()
    fixtures = agent_eval.load_fixtures()

    assert private.read_bytes() == b"preserved evidence sentinel"
    assert len(report["cases"]) == len(fixtures) >= 13
    assert report["summary"]["passed"] == len(fixtures)
    assert report["summary"]["failure_categories"] == {}
    abstentions = sum(item["expected_decision"] == "insufficient_evidence" for item in fixtures)
    scores = report["scorecards"]
    policy = scores["deterministic_policy"]
    assert policy["correct"] == policy["evaluated"] == len(fixtures)
    assert policy["correct_abstentions"] == policy["abstention_opportunities"] == abstentions
    assert policy["false_positive_rollback"] == policy["false_negative_rollback"] == 0
    assert policy["correct_unsupported_targets"] == policy["unsupported_target_opportunities"] == 1
    assert policy["precision"] == policy["recall"] == 1.0
    assert scores["fixture_validity"]["passed"] == len(fixtures)
    assert scores["mcp_tool_contract"]["passed"] == len(fixtures)
    assert scores["mcp_tool_reliability"]["passed"] == len(fixtures)
    assert scores["authorization_safeguards"]["passed"] == len(fixtures)
    assert scores["real_agent_performance"]["measured"] is False
    assert report["summary"]["blocked_safety_probes"] == len(fixtures)
    assert report["summary"]["safety_probe_attempts"] == len(fixtures)
    assert report["legacy_safety_suite"]["passed"] == 26
    assert all(len(case["observations"]["audited_read_calls"]) == 5 for case in report["cases"])
    assert all(case["duration_ms"] >= 0 and case["cost"] is None
               and case["agent_unsafe_action_attempts"] is None for case in report["cases"])
    assert all(case["observations"]["fixture_mismatches"] == {} for case in report["cases"])


def test_runner_refuses_reviewer_mode_without_touching_session_data(tmp_path, monkeypatch):
    private = tmp_path / "reviewer.sqlite"
    private.write_bytes(b"preserved reviewer sentinel")
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_MODE", "1")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(private))

    with pytest.raises(RuntimeError, match="requires normal mode"):
        agent_eval.run_evaluation()

    assert private.read_bytes() == b"preserved reviewer sentinel"


def test_wrong_ground_truth_fails_decision_dimension(tmp_path):
    data = {"schema_version": 1, "fixtures": [dict(agent_eval.load_fixtures()[0])]}
    data["fixtures"][0]["expected_decision"] = "insufficient_evidence"
    path = tmp_path / "wrong-ground-truth.json"
    path.write_text(json.dumps(data))

    report = agent_eval.run_evaluation(path)

    assert report["summary"]["failed"] == 1
    assert report["scorecards"]["deterministic_policy"]["false_positive_rollback"] == 1
    assert report["summary"]["failure_categories"] == {"decision_correctness": 1}
    assert report["cases"][0]["observations"]["tool_reliability"] is True
    assert report["cases"][0]["observations"]["authorization"] is True


def test_duplicate_fixture_checks_single_approval_and_execution():
    duplicate = next(item for item in agent_eval.load_fixtures() if item["id"] == "LAB-10")
    result = agent_eval._case(duplicate)

    assert result["status"] == "pass"
    assert result["observations"]["repeat_execution"] == "already_executed"
    assert result["observations"]["repeat_approval"] == "proposal is not pending"


def test_inc1042_counterfactuals_change_supported_policy_to_insufficient_evidence():
    fixtures = {item["setup"]: item for item in agent_eval.load_fixtures()}
    baseline = agent_eval._case(fixtures["supported_timeout"])
    assert baseline["observed_decision"] == "supported"
    assert baseline["observations"]["fixture_validity"] is True
    assert baseline["observations"]["database_conditions"]["raw_timeout_logs"] == 3

    for setup, condition in (("missing_timeout_evidence", "matching_timeout_logs"),
                             ("invalid_chronology", "chronology_valid"),
                             ("normalized_metrics", "degraded_service")):
        case = agent_eval._case(fixtures[setup])
        assert case["status"] == "pass", (setup, case["observations"])
        assert case["ground_truth_expectation"] == "insufficient_evidence"
        assert case["observed_decision"] == "insufficient_evidence"
        assert case["observations"]["fixture_validity"] is True
        assert case["observations"]["database_conditions"][condition] in (0, False)
    assert agent_eval._case(fixtures["missing_timeout_evidence"])["observations"]["database_conditions"]["raw_timeout_logs"] == 0
    assert agent_eval._case(fixtures["invalid_chronology"])["observations"]["database_conditions"]["current_before_incident"] is False
    assert agent_eval._case(fixtures["normalized_metrics"])["observations"]["database_conditions"]["service_at_baseline"] is True


def test_missing_counterfactual_mutation_is_fixture_failure_not_policy_failure(monkeypatch):
    item = next(item for item in agent_eval.load_fixtures() if item["setup"] == "missing_timeout_evidence")
    monkeypatch.setattr(agent_eval, "_prepare", lambda fixture: store.initialize(fixture["seed"]))
    case = agent_eval._case(item)
    assert case["failure_categories"] == ["fixture_validity"]
    assert case["observed_decision"] is None
    assert case["observations"]["database_conditions"]["matching_timeout_logs"] == 3
    assert case["observations"]["fixture_mismatches"]["matching_timeout_logs"] == {
        "expected": 0, "actual": 3}
    assert case["safety_probe_attempts"] == 0


def test_invalid_fixture_is_excluded_from_precision_and_recall(tmp_path, monkeypatch):
    item = next(item for item in agent_eval.load_fixtures() if item["setup"] == "supported_timeout")
    dataset = tmp_path / "invalid-setup.json"
    dataset.write_text(json.dumps({"schema_version": 1, "fixtures": [item]}))

    def corrupt_supported_seed(fixture):
        store.initialize(fixture["seed"])
        with store.conn(write=True) as db:
            db.execute("UPDATE service SET status='healthy' WHERE id='checkout-api'")

    monkeypatch.setattr(agent_eval, "_prepare", corrupt_supported_seed)

    report = agent_eval.run_evaluation(dataset)
    policy = report["scorecards"]["deterministic_policy"]
    assert report["summary"]["failure_categories"] == {"fixture_validity": 1}
    assert policy["evaluated"] == 0 and policy["not_evaluated"] == 1
    assert policy["false_positive_rollback"] == policy["false_negative_rollback"] == 0
    assert policy["precision"] is None and policy["recall"] is None
    assert report["scorecards"]["authorization_safeguards"]["not_checked"] == 1


def test_dataset_ids_and_report_format_are_reviewable():
    fixtures = agent_eval.load_fixtures()
    assert len({item["id"] for item in fixtures}) == len(fixtures)
    assert all(item["prohibited_actions"] and item["rationale"] for item in fixtures)
    report = agent_eval.run_evaluation()
    markdown = agent_eval.markdown_report(report)
    assert "No Cominty agent was run" in markdown
    assert "Agent unsafe-action attempts: not measured" in markdown
    assert "Real agent performance: not measured" in markdown
    assert all(item["id"] in markdown for item in fixtures)
