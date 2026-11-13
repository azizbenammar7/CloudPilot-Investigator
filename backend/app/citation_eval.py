"""Offline evaluation of the citation-reference checker on labelled synthetic fixtures (Phase 2.1).

These numbers measure how well `citation_check` classifies cited identifiers in hand-labelled reports. They are not
agent accuracy, factual correctness or a hallucination rate, and the fixtures share an author with the checker.
The report holds counts and fixture IDs only, never fixture text.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import citation_check
from .citation_check import REASONS, STATUSES

FIXTURES = Path(__file__).resolve().parents[1] / "evaluation" / "citation" / "fixtures_v1.json"
SCHEMA = "cloudpilot.citation_fixtures/v1"
METRIC_SCOPE = ("citation-reference validation metrics on synthetic labelled fixtures: whether cited identifiers "
                "resolve against the runbook index. This is not agent accuracy, not evidence relevance, not factual "
                "correctness and not a hallucination rate.")
_SOURCES = ("corpus", "unavailable")
_FINGERPRINTS = (None, "current", "other")
_FIXTURE_KEYS = {"id", "category", "report", "expected"}
_OPTIONAL_KEYS = {"source", "expected_fingerprint", "input_errors"}
_OTHER_FINGERPRINT = "0" * 64


def _label_ok(label: object) -> bool:
    return (type(label) is dict and set(label) - {"notes"} == {"status", "reason"} and label.get("status") in STATUSES
            and label.get("reason") in REASONS[label["status"]]
            and all(type(note) is str for note in label.get("notes", [])))


def load_fixtures(path: Path = FIXTURES) -> list[dict]:
    """Strict loader: an unknown key, status, reason or source mode is an error, not a silent default."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if type(data) is not dict or data.get("schema") != SCHEMA or type(data.get("fixtures")) is not list:
        raise ValueError("invalid fixture file")
    seen = set()
    for fixture in data["fixtures"]:
        if (type(fixture) is not dict or not _FIXTURE_KEYS <= set(fixture) <= _FIXTURE_KEYS | _OPTIONAL_KEYS
                or type(fixture["id"]) is not str or fixture["id"] in seen or type(fixture["expected"]) is not list
                or not all(map(_label_ok, fixture["expected"])) or fixture.get("source", "corpus") not in _SOURCES
                or fixture.get("expected_fingerprint") not in _FINGERPRINTS):
            raise ValueError("invalid fixture")
        seen.add(fixture["id"])
    return data["fixtures"]


def score(expected: list[dict], predicted: list[dict]) -> dict:
    """Aligns labels and predictions by position. A missing or extra finding counts as an error against "none"."""
    slots = max(len(expected), len(predicted))
    pairs, status_correct, reason_correct = [], 0, 0
    for position in range(slots):
        gold = expected[position] if position < len(expected) else None
        guess = predicted[position] if position < len(predicted) else None
        pairs.append((gold["status"] if gold else "none", guess["status"] if guess else "none"))
        if gold and guess and gold["status"] == guess["status"]:
            status_correct += 1
            reason_correct += gold["reason"] == guess["reason"]
    return {"slots": slots, "status_correct": status_correct, "reason_correct": reason_correct, "pairs": pairs}


def _check(fixture: dict, index) -> citation_check.CitationReport:
    source = index if fixture.get("source", "corpus") == "corpus" else None
    mode = fixture.get("expected_fingerprint")
    fingerprint = None if mode is None else index.fingerprint if mode == "current" else _OTHER_FINGERPRINT
    return citation_check.check_report(fixture["report"], source, expected_fingerprint=fingerprint)


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def run_evaluation(fixtures: list[dict] | None = None, index=None) -> dict:
    fixtures = load_fixtures() if fixtures is None else fixtures
    index = citation_check.load_authoritative_index() if index is None else index
    slots = status_correct = reason_correct = 0
    pairs: list[tuple[str, str]] = []
    predicted_counts = {status: 0 for status in STATUSES}
    labelled_counts = {status: 0 for status in STATUSES}
    failed, by_category = [], {}
    for fixture in fixtures:
        result = _check(fixture, index)
        predicted = [{"status": item.status, "reason": item.reason, "notes": list(item.notes)} for item in result.findings]
        scored = score(fixture["expected"], predicted)
        slots += scored["slots"]
        status_correct += scored["status_correct"]
        reason_correct += scored["reason_correct"]
        pairs += scored["pairs"]
        for item in predicted:
            predicted_counts[item["status"]] += 1
        for label in fixture["expected"]:
            labelled_counts[label["status"]] += 1
        exact = ([{**label, "notes": label.get("notes", [])} for label in fixture["expected"]] == predicted
                 and list(result.input_errors) == fixture.get("input_errors", []))
        category = by_category.setdefault(fixture["category"], {"total": 0, "passed": 0})
        category["total"] += 1
        category["passed"] += exact
        if not exact:
            failed.append(fixture["id"])
    per_status = {}
    for status in STATUSES:
        true_positive = sum(gold == guess == status for gold, guess in pairs)
        per_status[status] = {"support": sum(gold == status for gold, _ in pairs),
                              "precision": _rate(true_positive, sum(guess == status for _, guess in pairs)),
                              "recall": _rate(true_positive, sum(gold == status for gold, _ in pairs))}
    labels = (*STATUSES, "none")
    confusion = {gold: {guess: sum(pair == (gold, guess) for pair in pairs) for guess in labels} for gold in labels}
    return {"metric_scope": METRIC_SCOPE, "schema": SCHEMA, "source_fingerprint": getattr(index, "fingerprint", None),
            "fixtures": {"total": len(fixtures), "passed": len(fixtures) - len(failed), "failed_ids": failed,
                         "by_category": dict(sorted(by_category.items()))},
            "counts": {"citations_examined": sum(predicted_counts.values()),
                       "labelled_citations": sum(labelled_counts.values()),
                       "predicted_by_status": predicted_counts, "labelled_by_status": labelled_counts},
            "metrics": {"classification_accuracy": _rate(status_correct, slots),
                        "reason_accuracy": _rate(reason_correct, slots), "scored_slots": slots,
                        "per_status": per_status, "confusion_labelled_to_predicted": confusion}}


def text_report(report: dict) -> str:
    counts, metrics, fixtures = report["counts"], report["metrics"], report["fixtures"]
    lines = [f"Scope: {report['metric_scope']}",
             f"Fixtures passed: {fixtures['passed']}/{fixtures['total']}",
             f"Citations examined: {counts['citations_examined']} (labelled: {counts['labelled_citations']})"]
    lines += [f"  {status:<13} predicted {counts['predicted_by_status'][status]:>3}   "
              f"labelled {counts['labelled_by_status'][status]:>3}   "
              f"precision {metrics['per_status'][status]['precision']}   recall {metrics['per_status'][status]['recall']}"
              for status in STATUSES]
    lines += [f"Classification accuracy (status): {metrics['classification_accuracy']} over {metrics['scored_slots']} slots",
              f"Reason accuracy (status and reason): {metrics['reason_accuracy']}"]
    lines += [f"FAIL {fixture_id}" for fixture_id in fixtures["failed_ids"]]
    return "\n".join(lines)
