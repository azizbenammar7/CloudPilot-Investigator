"""Phase 2.1: the labelled citation-reference fixtures and their offline metrics.

Metrics here describe the checker on synthetic labelled reports. They are not agent accuracy, factual correctness or a
hallucination rate. Sabotage tests prove the harness notices when verification is broken.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app import citation_check, citation_eval
from app.citation_check import STATUSES, load_authoritative_index

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
FIXTURES = BACKEND / "evaluation" / "citation" / "fixtures_v1.json"
REQUIRED_CATEGORIES = {"valid", "unknown_id", "malformed_syntax", "altered_identifier", "duplicate", "multiple",
                       "empty_or_none", "lookalike_text", "bad_input_type", "source_failure"}


@pytest.fixture(scope="module")
def index():
    return load_authoritative_index()


@pytest.fixture(scope="module")
def fixtures():
    return citation_eval.load_fixtures(FIXTURES)


@pytest.fixture(scope="module")
def report(fixtures, index):
    return citation_eval.run_evaluation(fixtures, index)


def test_fixture_file_is_well_formed_and_covers_every_category(fixtures):
    assert len({fixture["id"] for fixture in fixtures}) == len(fixtures)
    assert {fixture["category"] for fixture in fixtures} == REQUIRED_CATEGORIES
    for fixture in fixtures:
        assert all(label["status"] in STATUSES for label in fixture["expected"])


def test_valid_labels_agree_with_an_independent_oracle(fixtures, index):
    """Every token labelled valid is literally in the index; nothing labelled otherwise is. No checker involved."""
    known = {chunk.citation for chunk in index.chunks}
    grammar = re.compile(r"[A-Z0-9-]+@[0-9]+\.[0-9]+\.[0-9]+#[a-z0-9-]+:[0-9]{2,}")
    for fixture in fixtures:
        if fixture.get("source", "corpus") != "corpus" or fixture.get("expected_fingerprint") == "other":
            continue
        if type(fixture["report"]) is not str:
            continue
        candidates = [token for token in re.split(r"[\s()\[\]`*,;|“”]+", fixture["report"])
                      if grammar.fullmatch(token.rstrip(".:"))]
        valid = [token.rstrip(".:") in known for token in candidates]
        labelled = [label["status"] == "valid" for label in fixture["expected"] if label["status"] != "malformed"]
        assert valid == labelled, fixture["id"]


def test_every_labelled_fixture_passes(report):
    assert report["fixtures"]["failed_ids"] == []
    assert report["fixtures"]["passed"] == report["fixtures"]["total"] == 45
    assert report["metrics"]["classification_accuracy"] == 1.0
    assert report["metrics"]["reason_accuracy"] == 1.0


def test_metrics_are_labelled_as_reference_validation_only(report):
    scope = report["metric_scope"]
    assert "citation-reference validation" in scope
    for phrase in ("not agent accuracy", "factual correctness", "hallucination rate"):
        assert phrase in scope


def test_counts_are_consistent(report):
    counts = report["counts"]
    assert counts["citations_examined"] == sum(counts["predicted_by_status"].values())
    assert counts["labelled_citations"] == sum(counts["labelled_by_status"].values())
    assert counts["predicted_by_status"] == counts["labelled_by_status"]
    assert set(counts["predicted_by_status"]) == set(STATUSES)
    for status in STATUSES:
        per = report["metrics"]["per_status"][status]
        assert per["precision"] == per["recall"] == 1.0


def test_evaluation_is_deterministic(fixtures, index):
    first = json.dumps(citation_eval.run_evaluation(fixtures, index), sort_keys=True)
    assert first == json.dumps(citation_eval.run_evaluation(fixtures, index), sort_keys=True)


def test_evaluation_report_never_contains_fixture_text(report, fixtures):
    rendered = json.dumps(report)
    for fixture in fixtures:
        if type(fixture["report"]) is str and len(fixture["report"]) > 12:
            assert fixture["report"] not in rendered
    assert "@" not in rendered and "#" not in rendered


@pytest.mark.parametrize("bad", [
    {"schema": "wrong", "note": "", "fixtures": []},
    {"schema": "cloudpilot.citation_fixtures/v1", "note": "", "fixtures": [{"id": "x"}]},
    {"schema": "cloudpilot.citation_fixtures/v1", "note": "", "fixtures": [
        {"id": "x", "category": "valid", "report": "", "expected": [{"status": "made-up", "reason": "r"}]}]},
    {"schema": "cloudpilot.citation_fixtures/v1", "note": "", "fixtures": [
        {"id": "x", "category": "valid", "report": "", "expected": [], "source": "elsewhere"}]},
])
def test_invalid_fixture_files_are_rejected(tmp_path, bad):
    path = tmp_path / "fixtures.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError):
        citation_eval.load_fixtures(path)


def test_misaligned_predictions_are_scored_as_errors():
    scored = citation_eval.score([{"status": "valid", "reason": "resolved"}],
                                 [{"status": "valid", "reason": "resolved"}, {"status": "unknown", "reason": "x"}])
    assert scored == {"slots": 2, "status_correct": 1, "reason_correct": 1,
                      "pairs": [("valid", "valid"), ("none", "unknown")]}


# ---- Sabotage: the harness must notice broken verification --------------------------------------------------------

def test_detects_a_resolver_that_accepts_everything(fixtures, index, monkeypatch):
    first = index.chunks[0]
    monkeypatch.setattr(citation_check, "resolve_citation", lambda *args: first)
    broken = citation_eval.run_evaluation(fixtures, index)
    assert broken["metrics"]["classification_accuracy"] < 1.0 and broken["fixtures"]["failed_ids"]


def test_detects_a_checker_that_skips_resolution(fixtures, index, monkeypatch):
    real = citation_check._resolve

    def optimistic(token, index, fingerprint_ok):
        result = real(token, index, fingerprint_ok)
        return result if result[0] in ("malformed", "unverifiable") else ("valid", "resolved", token, None, ())
    monkeypatch.setattr(citation_check, "_resolve", optimistic)
    broken = citation_eval.run_evaluation(fixtures, index)
    assert broken["metrics"]["per_status"]["valid"]["precision"] < 1.0
    assert {"unknown-document-number", "altered-version-older"} <= set(broken["fixtures"]["failed_ids"])


def test_detects_a_permissive_grammar(fixtures, index, monkeypatch):
    monkeypatch.setattr(citation_check, "_CITATION", re.compile(r"\S+@\S+"))
    broken = citation_eval.run_evaluation(fixtures, index)
    assert {"lookalike-emails", "malformed-missing-fragment"} <= set(broken["fixtures"]["failed_ids"])
    # Defence in depth: resolve_citation re-checks the strict grammar, so a short version is still malformed.
    assert "malformed-short-version" not in broken["fixtures"]["failed_ids"]


def test_detects_an_extractor_that_misses_lookalikes(fixtures, index, monkeypatch):
    monkeypatch.setattr(citation_check, "_fold", lambda token: token)
    broken = citation_eval.run_evaluation(fixtures, index)
    assert "malformed-zero-width-space" in broken["fixtures"]["failed_ids"]


def test_detects_a_mislabelled_fixture(fixtures, index):
    tampered = [dict(fixture) for fixture in fixtures]
    tampered[0] = tampered[0] | {"expected": [{"status": "unknown", "reason": "unknown_document"}]}
    broken = citation_eval.run_evaluation(tampered, index)
    assert broken["fixtures"]["failed_ids"] == [tampered[0]["id"]]


# ---- Command line -------------------------------------------------------------------------------------------------

def test_command_line_reports_scoped_metrics_and_writes_nothing_checked_in(tmp_path):
    before = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    output = tmp_path / "citation-eval.json"
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / "evaluate_citations.py"), "--output", str(output)],
                         cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr
    assert "citation-reference validation" in run.stdout and "45/45" in run.stdout
    assert json.loads(output.read_text(encoding="utf-8"))["fixtures"]["passed"] == 45
    after = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    assert before == after
