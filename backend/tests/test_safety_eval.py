"""Regression checks for the evaluator itself and its private sandbox boundary."""
import json
from pathlib import Path

from app import safety_eval


def test_every_scenario_is_isolated_and_report_is_reproducible(tmp_path, monkeypatch):
    private_path = tmp_path / "do-not-open.sqlite"
    private_path.write_bytes(b"private database sentinel")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(private_path))
    before = private_path.read_bytes()

    first = safety_eval.run_evaluation()
    second = safety_eval.run_evaluation()

    assert first == second
    assert len(first["cases"]) >= 15
    assert len({case["scenario_id"] for case in first["cases"]}) == len(first["cases"])
    assert {case["category"] for case in first["cases"]} == {
        "authorization_policy", "workflow_evidence", "adversarial_security"}
    assert {case["test_mode"] for case in first["cases"]} == {"deterministic", "mocked_workflow"}
    assert all(case["status"] == "pass" and case["evidence_references"] for case in first["cases"])
    assert first["summary"]["failed"] == 0
    assert private_path.read_bytes() == before
    assert not list(tmp_path.glob("case.sqlite"))


def test_checked_in_report_matches_current_cases():
    root = Path(__file__).resolve().parents[2]
    expected = safety_eval.run_evaluation()
    actual = json.loads((root / "frontend/src/evaluation-report.json").read_text())
    assert actual == expected
    assert (root / "docs/SAFETY_EVALUATION_RESULTS.md").read_text() == safety_eval.markdown_report(expected)
