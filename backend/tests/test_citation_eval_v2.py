"""Phase 2.2 milestone 4: offline provenance evaluation v2 on independently labelled synthetic fixtures.

These metrics evaluate deterministic scoring logic on synthetic labelled fixtures. They do not measure LLM accuracy,
hallucination rate, semantic support or real-agent grounding. 100% agreement with fixtures written by the same project
as the classifier is not evidence of real-world generalization.

Layout: app/citation_eval_v2.py is pure (strict loader, scoring, metrics, text). The offline runner
evaluation/citation_provenance_v2.py writes each scenario's synthetic ledger to a throwaway SQLite file inside a fresh
temporary directory, runs the unchanged production verifier (citation_provenance.verify_report -> the store's
read-only snapshot, citation_check.check_report, citation_provenance.assess) and deletes the directory. No other
database is opened. Inside app/, only store names the ledger tables (milestone 1 invariant, unchanged).
"""
import copy
import hashlib
import json
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from app import citation_check, citation_eval, citation_eval_v2, citation_provenance, store
from app.citation_check import load_authoritative_index
from evaluation import citation_provenance_v2 as runner

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
FIXTURES_V2 = BACKEND / "evaluation" / "citation" / "fixtures_v2.json"
FIXTURES_V1 = BACKEND / "evaluation" / "citation" / "fixtures_v1.json"
SCRIPT = ROOT / "scripts" / "evaluate_citations.py"
DISCLAIMER = ("These metrics evaluate deterministic scoring logic on synthetic labelled fixtures. They do not measure "
              "LLM accuracy, hallucination rate, semantic support or real-agent grounding.")
# Pinned before milestone 4: the v1 fixture file must stay byte-identical (contract I8, L8).
V1_SHA256 = "3d855a05be01dd4f96c21c8995a36e09ee072c6f8f30ad9c58e4868338b27144"
PROVENANCE = ("retrieved_in_scope", "retrieved_out_of_scope", "not_retrieved", "unverifiable")
SCOPE_INCOMPLETE = ("database_unavailable", "ledger_missing", "ledger_gap", "ledger_inconsistent",
                    "ambiguous_attribution", "empty_scope", "no_fingerprint", "multiple_fingerprints")
# The 24 situations the milestone must cover, by fixture category.
REQUIRED_CATEGORIES = {
    "retrieved_in_scope", "retrieved_twice_in_scope", "other_session_only", "other_client_only",
    "absent_complete_range", "different_fingerprint", "missing_ledger_evidence", "legacy_audit_row",
    "ledger_disable_reenable_gap", "empty_scope", "unauthenticated_retrieval", "no_validated_session",
    "spoofed_session_header", "multiple_fingerprints", "null_fingerprint", "duplicate_citations",
    "malformed_identifier", "unknown_identifier", "mixed_valid_invalid", "multiple_provenance_statuses",
    "irrelevant_valid_citations", "zero_result_retrievals", "shared_session_prefix", "no_citations",
}
GRAMMAR = re.compile(r"[A-Z0-9-]+@[0-9]+\.[0-9]+\.[0-9]+#[a-z0-9-]+:[0-9]{2,}")


@pytest.fixture(scope="module")
def index():
    return load_authoritative_index()


@pytest.fixture(scope="module")
def raw():
    return json.loads(FIXTURES_V2.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fixtures():
    return citation_eval_v2.load_fixtures(FIXTURES_V2)


@pytest.fixture(scope="module")
def report(fixtures, index):
    return runner.run_evaluation(fixtures, index)


def write(tmp_path, data) -> Path:
    path = tmp_path / "fixtures.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def by_id(fixtures, fixture_id):
    return next(fixture for fixture in fixtures if fixture["id"] == fixture_id)


# ---- 1. The fixture file ------------------------------------------------------------------------------------------

def test_the_file_is_versioned_synthetic_and_covers_every_required_situation(raw, fixtures):
    assert raw["schema"] == citation_eval_v2.SCHEMA == "cloudpilot.citation_provenance_fixtures/v2"
    assert raw["synthetic"] is True and "Synthetic" in raw["note"] and "Cominty" in raw["note"]
    assert all(fixture["synthetic"] is True for fixture in fixtures)
    assert len({fixture["id"] for fixture in fixtures}) == len(fixtures) >= 24
    assert REQUIRED_CATEGORIES <= {fixture["category"] for fixture in fixtures}


def test_the_loader_returns_the_file_unrepaired(raw, fixtures):
    assert fixtures == raw["fixtures"]


def test_every_status_and_completeness_reason_is_labelled(fixtures):
    labelled = {label["provenance"] for fixture in fixtures for label in fixture["expected"]["findings"]}
    assert set(PROVENANCE) <= labelled
    reasons = {fixture["expected"]["scope"]["reason"] for fixture in fixtures}
    assert reasons == {"complete", *SCOPE_INCOMPLETE}
    provenance_reasons = {label["provenance_reason"] for fixture in fixtures
                          for label in fixture["expected"]["findings"]}
    assert {"retrieved", "retrieved_elsewhere", "absent_from_complete_range", "fingerprint_mismatch",
            *SCOPE_INCOMPLETE} <= provenance_reasons
    phase_2_1 = {label["status"] for fixture in fixtures for label in fixture["expected"]["findings"]}
    assert {"valid", "malformed", "unknown", "inconsistent", "unverifiable"} <= phase_2_1


def test_the_vocabulary_matches_the_production_code():
    """The evaluator's closed vocabularies are literal copies; any drift from production must fail here."""
    store_source = (BACKEND / "app" / "store.py").read_text(encoding="utf-8")
    provenance_source = (BACKEND / "app" / "citation_provenance.py").read_text(encoding="utf-8")
    assert set(re.findall(r'_incomplete\("([a-z_]+)"\)', store_source)) == set(SCOPE_INCOMPLETE)
    assert citation_eval_v2.SCOPE_REASONS == ("complete", *SCOPE_INCOMPLETE)
    assert citation_eval_v2.PROVENANCE_STATUSES == citation_provenance.PROVENANCE_STATUSES == PROVENANCE
    produced = set(re.findall(r'return "([a-z_]+)", "([a-z_]+)"', provenance_source))
    produced |= {("unverifiable", reason) for reason in re.findall(r'reason="([a-z_]+)"', provenance_source)}
    allowed = {(status, reason) for status, reasons in citation_eval_v2.PROVENANCE_REASONS.items()
               for reason in reasons}
    assert produced <= allowed
    assert allowed == produced | {("unverifiable", reason) for reason in SCOPE_INCOMPLETE}


def test_labels_agree_with_the_raw_fixture_data(fixtures, index):
    """Label sanity, written without the evaluator: every claim a label makes is checked against the fixture's own
    synthetic ledger events. This is a data lookup, not a classifier: it never decides completeness."""
    known = {chunk.citation for chunk in index.chunks}
    for fixture in fixtures:
        scope = fixture["scope"]
        expected = fixture["expected"]
        tokens = [token.rstrip(".:") for token in re.split(r"[\s()\[\]`*,;|“”]+", fixture["report"])]
        cited = [token for token in tokens if GRAMMAR.fullmatch(token)]
        in_range = [event for event in fixture["ledger"]["events"] if event["kind"] == "search"
                    and scope["min_audit_id"] <= event["audit_id"] <= scope["max_audit_id"]]
        valid_labels = [label for label in expected["findings"] if label["status"] == "valid"]
        for label in expected["findings"]:
            assert (label["provenance"] is None) == (label["status"] != "valid"), fixture["id"]
        if not expected["scope"]["complete"]:
            # Missing or incomplete evidence must never be labelled not_retrieved (R5).
            assert all(label["provenance"] == "unverifiable"
                       and label["provenance_reason"] == expected["scope"]["reason"] for label in valid_labels)
            continue
        valid_tokens = [token for token in cited if token in known]
        if expected["scope"]["fingerprint"] == "corpus":
            assert len(valid_tokens) == len(valid_labels), fixture["id"]
        for token, label in zip(valid_tokens, valid_labels):
            mine = [event["audit_id"] for event in in_range if event["client"] == scope["client"]
                    and event["session"] == scope["session"] and token in event["citations"]]
            elsewhere_same = [event for event in in_range if event["audit_id"] not in mine
                              and event["fingerprint"] == "corpus" and token in event["citations"]]
            elsewhere_other = [event for event in in_range if event["fingerprint"] not in ("corpus", None)
                               and token in event["citations"]]
            if label["provenance"] == "retrieved_in_scope":
                assert label["audit_ids"] == mine, fixture["id"]
            elif label["provenance"] == "retrieved_out_of_scope":
                assert not mine and elsewhere_same, fixture["id"]
            elif label["provenance"] == "not_retrieved":
                assert not mine and not elsewhere_same and not elsewhere_other, fixture["id"]
            else:
                assert label["provenance_reason"] == "fingerprint_mismatch" and elsewhere_other, fixture["id"]


def test_v1_fixtures_and_interface_are_unchanged():
    assert hashlib.sha256(FIXTURES_V1.read_bytes()).hexdigest() == V1_SHA256
    assert citation_eval.SCHEMA == "cloudpilot.citation_fixtures/v1"
    assert citation_eval.FIXTURES == FIXTURES_V1
    assert len(citation_eval.load_fixtures()) == 45


# ---- 2. Every labelled fixture passes, with honest scoping --------------------------------------------------------

def test_every_labelled_scenario_passes(report, fixtures):
    assert report["scenarios"]["failed_ids"] == []
    assert report["scenarios"]["passed"] == report["scenarios"]["total"] == len(fixtures)
    provenance = report["provenance"]
    assert provenance["accuracy"] == provenance["reason_accuracy"] == provenance["audit_id_accuracy"] == 1.0
    assert provenance["missing_predictions"] == provenance["unexpected_predictions"] == 0
    identifiers = report["identifier_validation"]
    assert identifiers["status_accuracy"] == identifiers["reason_accuracy"] == 1.0
    assert identifiers["missing_findings"] == identifiers["extra_findings"] == 0
    assert report["scope"]["label_accuracy"] == 1.0


def test_the_disclaimer_is_in_every_output(report):
    assert report["metric_scope"] == DISCLAIMER
    assert "not evidence of real-world generalization" in report["generalization_note"]
    text = citation_eval_v2.text_report(report)
    assert text.startswith(DISCLAIMER) and "real-world generalization" in text


def test_counts_are_consistent_and_have_explicit_denominators(report, fixtures):
    identifiers, provenance, scope = report["identifier_validation"], report["provenance"], report["scope"]
    labelled = [label for fixture in fixtures for label in fixture["expected"]["findings"]]
    assert identifiers["findings_examined"] == identifiers["labelled_findings"] == len(labelled)
    assert identifiers["valid_identifier_findings"] == sum(label["status"] == "valid" for label in labelled)
    assert provenance["eligible_findings"] == identifiers["valid_identifier_findings"]
    assert provenance["scored_slots"] == provenance["eligible_findings"]
    assert sum(provenance["predicted_by_status"].values()) == provenance["eligible_findings"]
    for status in PROVENANCE:
        assert provenance["predicted_by_status"][status] == provenance["labelled_by_status"][status] > 0
        assert provenance["per_status"][status]["precision"] == provenance["per_status"][status]["recall"] == 1.0
    assert scope["scenarios"] == len(fixtures)
    assert scope["completeness_rate"] == round(scope["predicted_complete"] / len(fixtures), 4)
    assert 0 < scope["predicted_complete"] < len(fixtures)
    assert set(report["counts_by_provenance"]) == set(PROVENANCE)


def test_the_confusion_matrix_is_diagonal_on_the_labelled_set(report):
    matrix = report["provenance"]["confusion_labelled_to_predicted"]
    labels = (*PROVENANCE, "none")
    assert set(matrix) == set(labels) and all(set(row) == set(labels) for row in matrix.values())
    for gold in labels:
        for guess in labels:
            if gold != guess:
                assert matrix[gold][guess] == 0
    assert sum(matrix[status][status] for status in PROVENANCE) == report["provenance"]["eligible_findings"]


def test_missing_evidence_never_becomes_not_retrieved(fixtures, index):
    for fixture_id in ("missing-database", "missing-ledger-tables", "legacy-search-row-in-range",
                       "ledger-disabled-then-reenabled", "empty-scope", "null-fingerprint-only"):
        result = runner.run_evaluation([by_id(fixtures, fixture_id)], index)
        assert result["provenance"]["predicted_by_status"]["not_retrieved"] == 0, fixture_id
        assert result["scenarios"]["failed_ids"] == [], fixture_id


# ---- 3. Scoring arithmetic on hand-made examples ------------------------------------------------------------------

def label(status, provenance=None, reason=None, **extra):
    base = {"status": status, "reason": "resolved" if status == "valid" else "syntax", "notes": [],
            "duplicate_of": None, "provenance": provenance, "provenance_reason": reason, "audit_ids": []}
    return base | extra


def test_scoring_aligns_by_position_and_counts_missing_and_extra():
    gold = [label("valid", "retrieved_in_scope", "retrieved", audit_ids=[1]),
            label("valid", "not_retrieved", "absent_from_complete_range")]
    guess = [label("valid", "retrieved_in_scope", "retrieved", audit_ids=[1]),
             label("valid", "not_retrieved", "absent_from_complete_range"),
             label("valid", "unverifiable", "ledger_gap")]
    scored = citation_eval_v2.score_findings(gold, guess)
    assert scored["identifier_pairs"] == [("valid", "valid"), ("valid", "valid"), ("none", "valid")]
    assert scored["provenance_pairs"] == [("retrieved_in_scope", "retrieved_in_scope"),
                                          ("not_retrieved", "not_retrieved"), ("none", "unverifiable")]
    assert scored["extra_findings"] == 1 and scored["missing_findings"] == 0
    assert scored["unexpected_predictions"] == 1 and scored["missing_predictions"] == 0
    shorter = citation_eval_v2.score_findings(guess, gold)
    assert shorter["missing_findings"] == 1 and shorter["missing_predictions"] == 1
    assert shorter["provenance_pairs"][-1] == ("unverifiable", "none")


def test_reason_and_audit_ids_are_scored_only_when_the_status_matches():
    gold = [label("valid", "unverifiable", "ledger_gap"), label("valid", "retrieved_in_scope", "retrieved",
                                                                audit_ids=[1, 2])]
    guess = [label("valid", "unverifiable", "empty_scope"), label("valid", "retrieved_in_scope", "retrieved",
                                                                  audit_ids=[2])]
    scored = citation_eval_v2.score_findings(gold, guess)
    assert scored["provenance_correct"] == 2 and scored["provenance_reason_correct"] == 1
    assert scored["audit_id_slots"] == 1 and scored["audit_id_correct"] == 0


def test_precision_recall_and_confusion_are_computed_exactly():
    pairs = [("retrieved_in_scope", "retrieved_in_scope"), ("retrieved_in_scope", "not_retrieved"),
             ("unverifiable", "not_retrieved"), ("not_retrieved", "not_retrieved"), ("none", "unverifiable")]
    metrics = citation_eval_v2.classification_metrics(pairs)
    in_scope, absent, unknown = (metrics["per_status"][status]
                                 for status in ("retrieved_in_scope", "not_retrieved", "unverifiable"))
    assert in_scope == {"support": 2, "predicted": 1, "true_positive": 1, "precision": 1.0, "recall": 0.5}
    assert absent == {"support": 1, "predicted": 3, "true_positive": 1, "precision": 0.3333, "recall": 1.0}
    assert unknown == {"support": 1, "predicted": 1, "true_positive": 0, "precision": 0.0, "recall": 0.0}
    assert metrics["confusion_labelled_to_predicted"]["unverifiable"]["not_retrieved"] == 1
    assert metrics["confusion_labelled_to_predicted"]["none"]["unverifiable"] == 1
    assert metrics["accuracy"] == 0.4 and metrics["scored_slots"] == 5


def test_undefined_rates_are_null_never_zero_or_perfect():
    metrics = citation_eval_v2.classification_metrics([("not_retrieved", "not_retrieved")])
    out_of_scope = metrics["per_status"]["retrieved_out_of_scope"]
    assert out_of_scope == {"support": 0, "predicted": 0, "true_positive": 0, "precision": None, "recall": None}
    empty = runner.run_evaluation([], load_authoritative_index())
    assert empty["scenarios"]["total"] == 0
    assert empty["provenance"]["accuracy"] is None and empty["provenance"]["reason_accuracy"] is None
    assert empty["provenance"]["audit_id_accuracy"] is None
    assert empty["identifier_validation"]["status_accuracy"] is None
    assert empty["scope"]["completeness_rate"] is None and empty["scope"]["label_accuracy"] is None
    assert all(value["precision"] is None and value["recall"] is None
               for value in empty["provenance"]["per_status"].values())


def test_summarize_requires_one_prediction_per_fixture(fixtures):
    with pytest.raises(ValueError):
        citation_eval_v2.summarize(fixtures[:2], [], "f" * 64)


def test_identifier_and_provenance_metrics_are_kept_apart(fixtures, index):
    only_invalid = [by_id(fixtures, "malformed-identifier"), by_id(fixtures, "unknown-identifier")]
    result = runner.run_evaluation(only_invalid, index)
    assert result["identifier_validation"]["status_accuracy"] == 1.0
    assert result["provenance"]["eligible_findings"] == 0
    assert result["provenance"]["accuracy"] is None  # no provenance slot: undefined, not perfect


# ---- 4. The harness notices wrong labels and missing or unexpected predictions ------------------------------------

def test_a_mislabelled_provenance_fails_only_that_scenario(fixtures, index):
    tampered = copy.deepcopy(fixtures)
    target = by_id(tampered, "other-session-only")
    target["expected"]["findings"][0] |= {"provenance": "retrieved_in_scope", "provenance_reason": "retrieved",
                                          "audit_ids": [2]}
    result = runner.run_evaluation(tampered, index)
    assert result["scenarios"]["failed_ids"] == ["other-session-only"]
    assert result["provenance"]["accuracy"] < 1.0
    assert result["provenance"]["confusion_labelled_to_predicted"]["retrieved_in_scope"]["retrieved_out_of_scope"] == 1


def test_a_mislabelled_scope_reason_fails(fixtures, index):
    tampered = copy.deepcopy(fixtures)
    target = by_id(tampered, "legacy-search-row-in-range")
    target["expected"]["scope"]["reason"] = "empty_scope"
    for finding in target["expected"]["findings"]:
        finding["provenance_reason"] = "empty_scope"
    result = runner.run_evaluation(tampered, index)
    assert result["scenarios"]["failed_ids"] == ["legacy-search-row-in-range"]
    assert result["scope"]["label_accuracy"] < 1.0 and result["provenance"]["reason_accuracy"] < 1.0
    assert result["provenance"]["accuracy"] == 1.0  # status still right; only the reason is wrong


@pytest.mark.parametrize("fixture_id, scope_label", [
    ("no-citations", {"complete": False, "reason": "database_unavailable", "fingerprint": None}),
    ("no-citations-incomplete-scope", {"complete": True, "reason": "complete", "fingerprint": "corpus"}),
    ("scope-under-other-fingerprint", {"complete": True, "reason": "complete", "fingerprint": "corpus"}),
    ("malformed-identifier", {"complete": False, "reason": "empty_scope", "fingerprint": None}),
])
def test_a_wrong_scope_label_alone_fails_even_when_every_finding_matches(fixtures, index, fixture_id, scope_label):
    tampered = copy.deepcopy(fixtures)
    by_id(tampered, fixture_id)["expected"]["scope"] = scope_label
    result = runner.run_evaluation(tampered, index)
    assert result["scenarios"]["failed_ids"] == [fixture_id]
    assert result["scope"]["label_accuracy"] < 1.0
    assert result["provenance"]["accuracy"] in (1.0, None) and result["identifier_validation"]["status_accuracy"] == 1.0


def test_wrong_audit_ids_fail(fixtures, index):
    tampered = copy.deepcopy(fixtures)
    by_id(tampered, "in-scope-retrieved-twice")["expected"]["findings"][0]["audit_ids"] = [1]
    result = runner.run_evaluation(tampered, index)
    assert result["scenarios"]["failed_ids"] == ["in-scope-retrieved-twice"]
    assert result["provenance"]["audit_id_accuracy"] < 1.0


def test_a_missing_label_counts_an_extra_prediction(fixtures, index):
    tampered = copy.deepcopy(fixtures)
    by_id(tampered, "four-provenance-statuses")["expected"]["findings"].pop()
    result = runner.run_evaluation(tampered, index)
    assert result["scenarios"]["failed_ids"] == ["four-provenance-statuses"]
    assert result["identifier_validation"]["extra_findings"] == 1
    assert result["provenance"]["unexpected_predictions"] == 1


def test_an_extra_label_counts_a_missing_prediction(fixtures, index):
    tampered = copy.deepcopy(fixtures)
    by_id(tampered, "no-citations")["expected"]["findings"].append(
        {"status": "valid", "reason": "resolved", "provenance": "not_retrieved",
         "provenance_reason": "absent_from_complete_range"})
    result = runner.run_evaluation(tampered, index)
    assert result["scenarios"]["failed_ids"] == ["no-citations"]
    assert result["identifier_validation"]["missing_findings"] == 1
    assert result["provenance"]["missing_predictions"] == 1
    assert result["provenance"]["confusion_labelled_to_predicted"]["not_retrieved"]["none"] == 1


# ---- 5. Sabotaged production logic is caught -------------------------------------------------------------------

def test_detects_a_classifier_that_swaps_statuses(fixtures, index, monkeypatch):
    real = citation_provenance._classify

    def swapped(*args):
        provenance, reason, ids = real(*args)
        if provenance == "retrieved_out_of_scope":
            return "not_retrieved", "absent_from_complete_range", ids
        return provenance, reason, ids
    monkeypatch.setattr(citation_provenance, "_classify", swapped)
    broken = runner.run_evaluation(fixtures, index)
    assert {"other-session-only", "other-client-only", "shared-session-prefix"} <= set(
        broken["scenarios"]["failed_ids"])
    assert broken["provenance"]["per_status"]["retrieved_out_of_scope"]["recall"] == 0.0
    assert broken["provenance"]["per_status"]["not_retrieved"]["precision"] < 1.0


def test_detects_a_reader_that_ignores_ledger_gaps(fixtures, index, monkeypatch):
    monkeypatch.setattr(store, "_SEARCH_DETAIL_PREFIX", "no-such-tool ")
    broken = runner.run_evaluation(fixtures, index)
    assert {"legacy-search-row-in-range", "ledger-disabled-then-reenabled"} <= set(broken["scenarios"]["failed_ids"])
    assert broken["scope"]["label_accuracy"] < 1.0


def test_detects_a_classifier_that_ignores_scope_completeness(fixtures, index, monkeypatch):
    real = citation_provenance._classify

    def careless(finding, report, snapshot, in_scope):
        if finding.status == "valid" and not snapshot.complete:
            return "not_retrieved", "absent_from_complete_range", ()
        return real(finding, report, snapshot, in_scope)
    monkeypatch.setattr(citation_provenance, "_classify", careless)
    broken = runner.run_evaluation(fixtures, index)
    assert {"missing-database", "missing-ledger-tables", "empty-scope", "null-fingerprint-only",
            "multiple-fingerprints", "ledger-count-disagrees"} <= set(broken["scenarios"]["failed_ids"])
    matrix = broken["provenance"]["confusion_labelled_to_predicted"]
    assert matrix["unverifiable"]["not_retrieved"] > 0


def test_detects_a_reader_that_trusts_other_sessions(fixtures, index, monkeypatch):
    real = store._scope_snapshot

    def trusting(db, scope):
        snapshot = real(db, scope)
        if not snapshot.complete:
            return snapshot
        merged = dict(snapshot.in_scope)
        for citation in snapshot.out_of_scope:
            merged.setdefault(citation, (scope.max_audit_id,))
        return store.ScopeSnapshot(True, "complete", snapshot.fingerprint, tuple(sorted(merged.items())),
                                   frozenset(), snapshot.other_fingerprint, snapshot.retrievals)
    monkeypatch.setattr(store, "_scope_snapshot", trusting)
    broken = runner.run_evaluation(fixtures, index)
    assert {"other-session-only", "other-client-only", "unauthenticated-retrieval-outside",
            "shared-session-prefix"} <= set(broken["scenarios"]["failed_ids"])
    assert broken["provenance"]["per_status"]["retrieved_in_scope"]["precision"] < 1.0


def test_detects_a_reader_that_ignores_ambiguous_attribution(fixtures, index, monkeypatch):
    real = store._scope_snapshot

    def lenient(db, scope):
        snapshot = real(db, scope)
        return real(_WithoutSessionless(db), scope) if snapshot.reason == "ambiguous_attribution" else snapshot
    monkeypatch.setattr(store, "_scope_snapshot", lenient)
    broken = runner.run_evaluation(fixtures, index)
    assert "authenticated-no-session-same-client" in broken["scenarios"]["failed_ids"]


class _WithoutSessionless:
    """A database proxy that hides session-less retrieval rows, as a broken reader would."""

    def __init__(self, db):
        self.db = db

    def execute(self, sql, params=()):
        if sql.startswith("SELECT audit_id, index_fingerprint, client_ref"):
            sql = sql.replace("ORDER BY", "AND attribution = 'authenticated_session' ORDER BY")
        return self.db.execute(sql, params)


def test_detects_a_classifier_that_treats_other_fingerprints_as_out_of_scope(fixtures, index, monkeypatch):
    real = store._scope_snapshot

    def blended(db, scope):
        snapshot = real(db, scope)
        if not snapshot.complete:
            return snapshot
        return store.ScopeSnapshot(True, "complete", snapshot.fingerprint, snapshot.in_scope,
                                   snapshot.out_of_scope | snapshot.other_fingerprint, frozenset(),
                                   snapshot.retrievals)
    monkeypatch.setattr(store, "_scope_snapshot", blended)
    broken = runner.run_evaluation(fixtures, index)
    assert {"other-fingerprint-elsewhere", "four-provenance-statuses"} <= set(broken["scenarios"]["failed_ids"])


def test_detects_a_verifier_that_drops_the_expected_fingerprint(fixtures, index, monkeypatch):
    real = citation_check.check_report
    monkeypatch.setattr(citation_check, "check_report",
                        lambda report, index, expected_fingerprint=None: real(report, index))
    broken = runner.run_evaluation(fixtures, index)
    assert "scope-under-other-fingerprint" in broken["scenarios"]["failed_ids"]


def test_detects_a_reader_that_allows_multiple_fingerprints(fixtures, index, monkeypatch):
    real = store._scope_snapshot

    def single(db, scope):
        snapshot = real(db, scope)
        if snapshot.reason != "multiple_fingerprints":
            return snapshot
        return store.ScopeSnapshot(True, "complete", "0" * 64, (), frozenset(), frozenset(), 1)
    monkeypatch.setattr(store, "_scope_snapshot", single)
    broken = runner.run_evaluation(fixtures, index)
    assert "multiple-fingerprints" in broken["scenarios"]["failed_ids"]


# ---- 6. Strict loading ----------------------------------------------------------------------------------------------

def mutate(raw, change):
    data = copy.deepcopy(raw)
    change(data)
    return data


def first_search(fixture):
    return next(event for event in fixture["ledger"]["events"] if event["kind"] == "search")


INVALID = {
    "unknown schema": lambda d: d.update(schema="cloudpilot.citation_provenance_fixtures/v3"),
    "v1 schema": lambda d: d.update(schema="cloudpilot.citation_fixtures/v1"),
    "file not synthetic": lambda d: d.update(synthetic=False),
    "file synthetic missing": lambda d: d.pop("synthetic"),
    "unknown top-level key": lambda d: d.update(extra=1),
    "no fixtures": lambda d: d.update(fixtures=[]),
    "fixtures not a list": lambda d: d.update(fixtures={}),
    "duplicate id": lambda d: d["fixtures"].append(copy.deepcopy(d["fixtures"][0])),
    "fixture not synthetic": lambda d: d["fixtures"][0].update(synthetic="yes"),
    "unknown fixture key": lambda d: d["fixtures"][0].update(agent="cominty"),
    "missing fixture key": lambda d: d["fixtures"][0].pop("description"),
    "unknown category": lambda d: d["fixtures"][0].update(category="made_up"),
    "report not text": lambda d: d["fixtures"][0].update(report=None),
    "id with spaces": lambda d: d["fixtures"][0].update(id="has spaces"),
    "unknown database mode": lambda d: d["fixtures"][0]["ledger"].update(database="production"),
    "unknown ledger key": lambda d: d["fixtures"][0]["ledger"].update(path="/srv/cloudpilot.db"),
    "unknown event kind": lambda d: d["fixtures"][0]["ledger"]["events"][0].update(kind="backfill"),
    "unknown event key": lambda d: first_search(d["fixtures"][0]).update(query="dns"),
    "audit id zero": lambda d: d["fixtures"][0]["ledger"]["events"][0].update(audit_id=0),
    "audit id bool": lambda d: d["fixtures"][0]["ledger"]["events"][0].update(audit_id=True),
    "audit ids not increasing": lambda d: d["fixtures"][3]["ledger"]["events"][1].update(audit_id=1),
    "unknown attribution": lambda d: first_search(d["fixtures"][0]).update(attribution="trusted"),
    "attribution inconsistent": lambda d: first_search(d["fixtures"][0]).update(attribution="authenticated_no_session"),
    "unauthenticated with session": lambda d: first_search(d["fixtures"][0]).update(
        client="-", attribution="unverifiable"),
    "unknown fingerprint symbol": lambda d: first_search(d["fixtures"][0]).update(fingerprint="0" * 64),
    "unknown search status": lambda d: first_search(d["fixtures"][0]).update(status="found"),
    "citations on a zero-result status": lambda d: first_search(d["fixtures"][0]).update(status="no_relevant_document"),
    "null fingerprint on success": lambda d: first_search(d["fixtures"][0]).update(fingerprint=None),
    "malformed ledger citation": lambda d: first_search(d["fixtures"][0]).update(citations=["RB-X@1#a"]),
    "duplicate ledger citation": lambda d: first_search(d["fixtures"][0]).update(
        citations=["RB-DNS-RESOLVE-001@1.5.0#symptoms:01"] * 2),
    "six ledger citations": lambda d: first_search(d["fixtures"][0]).update(
        citations=[f"RB-DNS-RESOLVE-001@1.5.0#symptoms:{n:02d}" for n in range(1, 7)]),
    "recorded count out of range": lambda d: first_search(d["fixtures"][0]).update(recorded_citation_count=6),
    "events with a missing database": lambda d: d["fixtures"][0]["ledger"].update(database="missing"),
    "search without ledger tables": lambda d: d["fixtures"][0]["ledger"].update(database="no_ledger_tables"),
    "scope client dash": lambda d: d["fixtures"][0]["scope"].update(client="-"),
    "scope session missing": lambda d: d["fixtures"][0]["scope"].update(session=None),
    "scope bounds reversed": lambda d: d["fixtures"][0]["scope"].update(min_audit_id=5, max_audit_id=4),
    "scope bound zero": lambda d: d["fixtures"][0]["scope"].update(min_audit_id=0),
    "scope bound float": lambda d: d["fixtures"][0]["scope"].update(max_audit_id=1.0),
    "unknown scope key": lambda d: d["fixtures"][0]["scope"].update(run_id="r1"),
    "unknown provenance status": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(provenance="fabricated"),
    "unknown provenance reason": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(
        provenance_reason="looks_right"),
    "reason of another status": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(
        provenance_reason="absent_from_complete_range"),
    "provenance on an invalid identifier": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(
        status="unknown", reason="unknown_document"),
    "valid identifier without provenance": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(
        provenance=None, provenance_reason=None),
    "unknown phase 2.1 reason": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(reason="ok"),
    "in scope without audit ids": lambda d: d["fixtures"][0]["expected"]["findings"][0].pop("audit_ids"),
    "audit ids on another status": lambda d: d["fixtures"][4]["expected"]["findings"][0].update(audit_ids=[1]),
    "audit id not a search event": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(audit_ids=[9]),
    "audit ids not sorted": lambda d: d["fixtures"][3]["expected"]["findings"][0].update(audit_ids=[2, 1]),
    "unknown finding key": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(text="leak"),
    "unknown expected key": lambda d: d["fixtures"][0]["expected"].update(accuracy=1.0),
    "complete with incomplete reason": lambda d: d["fixtures"][0]["expected"]["scope"].update(reason="ledger_gap"),
    "unknown scope reason": lambda d: d["fixtures"][0]["expected"]["scope"].update(complete=False, reason="partial",
                                                                                  fingerprint=None),
    "incomplete with a fingerprint": lambda d: d["fixtures"][11]["expected"]["scope"].update(fingerprint="corpus"),
    "incomplete scope but not_retrieved": lambda d: d["fixtures"][11]["expected"]["findings"][0].update(
        provenance="not_retrieved", provenance_reason="absent_from_complete_range"),
    "incomplete scope, other reason": lambda d: d["fixtures"][11]["expected"]["findings"][0].update(
        provenance_reason="ledger_gap"),
    "duplicate_of not earlier": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(duplicate_of=0),
    "notes not strings": lambda d: d["fixtures"][0]["expected"]["findings"][0].update(notes=[1]),
}


def test_the_indexes_used_by_the_invalid_cases_point_where_expected(raw):
    fixtures = raw["fixtures"]
    assert fixtures[0]["id"] == "in-scope-single"
    assert fixtures[3]["id"] == "in-scope-retrieved-twice"
    assert fixtures[4]["id"] == "other-session-only"
    assert fixtures[11]["id"] == "missing-database"


@pytest.mark.parametrize("case", sorted(INVALID))
def test_invalid_fixture_files_are_rejected_not_repaired(tmp_path, raw, case):
    path = write(tmp_path, mutate(raw, INVALID[case]))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        citation_eval_v2.load_fixtures(path)
    assert path.read_bytes() == before


def test_loader_errors_never_echo_fixture_text(tmp_path, raw):
    secret = "sk-live-SENTINEL-0000"
    path = write(tmp_path, mutate(raw, lambda d: d["fixtures"][0].update(category=secret)))
    with pytest.raises(ValueError) as error:
        citation_eval_v2.load_fixtures(path)
    assert secret not in str(error.value)


def test_non_json_and_non_object_files_are_rejected(tmp_path):
    for content in ("not json", "[]", "null"):
        path = tmp_path / "bad.json"
        path.write_text(content, encoding="utf-8")
        with pytest.raises(ValueError):
            citation_eval_v2.load_fixtures(path)


# ---- 7. Determinism, isolation and no leakage ---------------------------------------------------------------------

def test_repeated_runs_are_identical(fixtures, index):
    first = json.dumps(runner.run_evaluation(fixtures, index), sort_keys=True)
    assert first == json.dumps(runner.run_evaluation(fixtures, index), sort_keys=True)


def test_inputs_are_not_mutated(fixtures, index):
    snapshot = copy.deepcopy(fixtures)
    runner.run_evaluation(fixtures, index)
    assert fixtures == snapshot


def test_only_throwaway_databases_are_opened_and_all_are_removed(fixtures, index, tmp_path, monkeypatch):
    operational = tmp_path / "operational" / "cloudpilot.db"
    operational.parent.mkdir()
    operational.write_bytes(b"sentinel")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(operational))
    monkeypatch.setenv("CLOUDPILOT_CITATION_LEDGER", "1")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    opened = []
    real_connect = sqlite3.connect

    def spy(target, *args, **kwargs):
        opened.append(str(target))
        return real_connect(target, *args, **kwargs)
    monkeypatch.setattr(sqlite3, "connect", spy)
    result = runner.run_evaluation(fixtures, index)
    assert result["scenarios"]["failed_ids"] == []
    assert operational.read_bytes() == b"sentinel"
    assert sorted(p.name for p in operational.parent.iterdir()) == ["cloudpilot.db"]
    assert opened and all(str(scratch.resolve()) in target or str(scratch) in target for target in opened)
    assert list(scratch.iterdir()) == []                     # every per-scenario directory was deleted
    assert not (ROOT / "cloudpilot.db").exists() or "cloudpilot.db" not in " ".join(opened)


def _columns(path: Path) -> dict:
    with sqlite3.connect(path) as db:
        return {table: db.execute(f"PRAGMA table_info({table})").fetchall()
                + db.execute(f"PRAGMA foreign_key_list({table})").fetchall()
                for table in ("audit", *store.LEDGER_TABLES)}


def test_synthetic_databases_have_the_production_schema(fixtures, index, tmp_path, monkeypatch):
    for name in ("CLOUDPILOT_REVIEWER_MODE", "CLOUDPILOT_REVIEWER_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    real = tmp_path / "initialized.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(real))
    monkeypatch.setenv("CLOUDPILOT_CITATION_LEDGER", "1")
    store.initialize()
    synthetic = tmp_path / "synthetic.sqlite"
    runner.materialize(by_id(fixtures, "in-scope-single")["ledger"], synthetic,
                                  runner.fingerprints(index))
    assert _columns(synthetic) == _columns(real)


def test_materialization_refuses_an_existing_file(fixtures, index, tmp_path):
    existing = tmp_path / "existing.sqlite"
    existing.write_bytes(b"keep")
    with pytest.raises(ValueError):
        runner.materialize(by_id(fixtures, "in-scope-single")["ledger"], existing,
                                      runner.fingerprints(index))
    assert existing.read_bytes() == b"keep"


def test_the_evaluation_makes_no_network_call(fixtures, index, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert runner.run_evaluation(fixtures, index)["scenarios"]["failed_ids"] == []


def test_outputs_contain_no_report_text_sessions_clients_or_citations(report, fixtures):
    rendered = json.dumps(report) + citation_eval_v2.text_report(report)
    assert "@" not in rendered and "#" not in rendered
    for fixture in fixtures:
        assert fixture["report"] not in rendered or len(fixture["report"]) < 12
        assert fixture["description"] not in rendered
        sessions = {fixture["scope"]["session"]} | {event.get("session") for event in fixture["ledger"]["events"]}
        for session in filter(None, sessions):
            assert session not in rendered
            assert store.caller_digest(session) not in rendered
        for event in fixture["ledger"]["events"]:
            assert event.get("note", "\x00") not in rendered
    assert "client-a" not in rendered and "client-b" not in rendered


def test_sentinel_secrets_in_a_fixture_never_reach_the_output(tmp_path, raw, index):
    secret = "Bearer-SENTINEL-TOKEN-1234567890"

    def plant(data):
        data["fixtures"][0]["report"] += f" token {secret}"
        data["fixtures"][0]["description"] += secret
        data["fixtures"][0]["scope"]["session"] = secret
        first_search(data["fixtures"][0])["session"] = secret
    fixtures = citation_eval_v2.load_fixtures(write(tmp_path, mutate(raw, plant)))
    result = runner.run_evaluation(fixtures, index)
    assert result["scenarios"]["failed_ids"] == []
    rendered = json.dumps(result) + citation_eval_v2.text_report(result)
    assert secret not in rendered and store.caller_digest(secret) not in rendered


def test_the_evaluator_is_not_reachable_from_the_api_or_mcp_server():
    for module in ("api.py", "mcp_server.py", "tool_access.py", "mcp_auth.py", "store.py",
                   "citation_provenance.py", "citation_check.py", "citation_eval.py"):
        text = (BACKEND / "app" / module).read_text(encoding="utf-8")
        assert "citation_eval_v2" not in text and "citation_provenance_v2" not in text, module


def test_the_evaluator_does_not_reimplement_the_classifier():
    scorer = (BACKEND / "app" / "citation_eval_v2.py").read_text(encoding="utf-8")
    harness = (BACKEND / "evaluation" / "citation_provenance_v2.py").read_text(encoding="utf-8")
    assert "citation_provenance.verify_report(" in harness
    for source in (scorer, harness):
        for forbidden in ("SELECT ", "_classify", "_scope_snapshot", "load_provenance_scope", "resolve_citation",
                          "import requests", "import httpx", "urllib", "socket", "cominty", "anthropic", "openai"):
            assert forbidden not in source, forbidden
    for forbidden in ("sqlite3", "tempfile", "runbook_retriev", "open(", "write_text", "verify_report("):
        assert forbidden not in scorer, forbidden


def test_the_application_never_imports_the_synthetic_ledger_writer():
    """Inside app/ only store names the ledger tables (milestone 1). The synthetic writer is evaluation-only."""
    for source in (BACKEND / "app").rglob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(from\s+evaluation\b|import\s+evaluation\b)", text, re.M), source
        assert not re.search(r"^\s*(from|import)\s.*citation_provenance_v2", text, re.M), source
    writers = sorted(str(path.relative_to(BACKEND)) for path in (BACKEND / "evaluation").rglob("*.py")
                     if "runbook_retriev" in path.read_text(encoding="utf-8"))
    assert writers == ["evaluation/citation_provenance_v2.py"]


# ---- 8. Command line ----------------------------------------------------------------------------------------------

def run_cli(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, timeout=180)


def git_status():
    return subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout


def test_cli_without_a_version_is_the_unchanged_phase_2_1_evaluation():
    default, explicit = run_cli(), run_cli("--version", "v1")
    assert default.returncode == explicit.returncode == 0, default.stderr
    assert default.stdout == explicit.stdout
    assert "citation-reference validation" in default.stdout and "45/45" in default.stdout
    report = citation_eval.run_evaluation()
    assert default.stdout.rstrip("\n") == citation_eval.text_report(report)


def test_cli_v2_prints_scoped_human_readable_results_and_writes_nothing():
    before = git_status()
    run = run_cli("--version", "v2")
    assert run.returncode == 0, run.stderr
    assert run.stdout.startswith(DISCLAIMER)
    assert "Scenarios passed: " in run.stdout and "FAIL" not in run.stdout
    assert "@" not in run.stdout and "#" not in run.stdout
    assert git_status() == before


def test_cli_v2_json_output(tmp_path):
    before = git_status()
    output = tmp_path / "nested" / "citation-v2.json"
    run = run_cli("--version", "v2", "--json", "--output", str(output))
    assert run.returncode == 0, run.stderr
    printed = json.loads(run.stdout)
    assert printed == json.loads(output.read_text(encoding="utf-8"))
    assert printed["schema"] == citation_eval_v2.SCHEMA and printed["evaluation_version"] == "v2"
    assert printed["metric_scope"] == DISCLAIMER
    assert printed["scenarios"]["failed_ids"] == [] and printed["scenarios"]["total"] >= 24
    for key in ("identifier_validation", "provenance", "scope", "counts_by_provenance"):
        assert key in printed
    assert git_status() == before


def test_cli_v2_fails_with_status_1_on_a_failing_fixture(tmp_path, raw):
    def wrong(data):
        data["fixtures"][0]["expected"]["findings"][0] |= {"provenance": "not_retrieved",
                                                           "provenance_reason": "absent_from_complete_range"}
        data["fixtures"][0]["expected"]["findings"][0].pop("audit_ids")
    path = write(tmp_path, mutate(raw, wrong))
    run = run_cli("--version", "v2", "--fixtures", str(path), "--json")
    assert run.returncode == 1
    assert json.loads(run.stdout)["scenarios"]["failed_ids"] == ["in-scope-single"]
    text = run_cli("--version", "v2", "--fixtures", str(path))
    assert text.returncode == 1 and "FAIL in-scope-single" in text.stdout


def test_cli_v2_refuses_an_invalid_fixture_file_with_status_2(tmp_path, raw):
    path = write(tmp_path, mutate(raw, lambda d: d.update(schema="cloudpilot.citation_provenance_fixtures/v9")))
    run = run_cli("--version", "v2", "--fixtures", str(path))
    assert run.returncode == 2 and "invalid" in run.stderr.lower()
    assert "Traceback" not in run.stderr


def test_cli_v1_rejects_v2_only_options():
    run = run_cli("--json")
    assert run.returncode == 2 and "--version v2" in run.stderr


def test_cli_rejects_an_unknown_version():
    assert run_cli("--version", "v3").returncode == 2
