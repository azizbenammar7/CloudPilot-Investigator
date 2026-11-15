"""Offline provenance evaluation v2: strict fixture loading and scoring (Phase 2.2 milestone 4).

These metrics evaluate deterministic scoring logic on synthetic labelled fixtures. They do not measure LLM accuracy,
hallucination rate, semantic support or real-agent grounding.

This module is pure: it loads and validates the hand-labelled fixtures, aligns labels with predictions, and computes
metrics. It opens no database, writes nothing and never classifies provenance. Predictions come from the unchanged
production verifier (`citation_provenance.verify_report`) through the offline runner
`backend/evaluation/citation_provenance_v2.py`, which builds each scenario's throwaway synthetic database. Reports
hold counts, rates and fixture IDs only: never report text, descriptions, queries, citations, clients or sessions.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import store
from .citation_check import REASONS, STATUSES

FIXTURES = Path(__file__).resolve().parents[1] / "evaluation" / "citation" / "fixtures_v2.json"
SCHEMA = "cloudpilot.citation_provenance_fixtures/v2"
EVALUATION_VERSION = "v2"
METRIC_SCOPE = ("These metrics evaluate deterministic scoring logic on synthetic labelled fixtures. They do not measure "
                "LLM accuracy, hallucination rate, semantic support or real-agent grounding.")
GENERALIZATION_NOTE = ("Agreement with these fixtures, including 100%, is not evidence of real-world generalization: "
                       "the scenarios are synthetic, were written by the same project as the classifier, and cover "
                       "only the situations listed in the fixture file.")

# Closed vocabularies: literal copies of the production values (tests fail if production drifts from them).
PROVENANCE_STATUSES = ("retrieved_in_scope", "retrieved_out_of_scope", "not_retrieved", "unverifiable")
SCOPE_REASONS = ("complete", "database_unavailable", "ledger_missing", "ledger_gap", "ledger_inconsistent",
                 "ambiguous_attribution", "empty_scope", "no_fingerprint", "multiple_fingerprints")
PROVENANCE_REASONS = {
    "retrieved_in_scope": ("retrieved",),
    "retrieved_out_of_scope": ("retrieved_elsewhere",),
    "not_retrieved": ("absent_from_complete_range",),
    "unverifiable": (*SCOPE_REASONS[1:], "fingerprint_mismatch", "snapshot_unavailable", "verifier_failure"),
}
CATEGORIES = (
    "retrieved_in_scope", "retrieved_twice_in_scope", "other_session_only", "other_client_only",
    "absent_complete_range", "bounded_range", "different_fingerprint", "missing_ledger_evidence", "legacy_audit_row",
    "ledger_disable_reenable_gap", "empty_scope", "unauthenticated_retrieval", "no_validated_session",
    "spoofed_session_header", "multiple_fingerprints", "null_fingerprint", "duplicate_citations",
    "malformed_identifier", "unknown_identifier", "mixed_valid_invalid", "multiple_provenance_statuses",
    "irrelevant_valid_citations", "zero_result_retrievals", "shared_session_prefix", "no_citations",
    "ledger_inconsistent", "non_search_audit_rows",
)
DATABASE_MODES = ("present", "no_ledger_tables", "missing")
EVENT_KINDS = ("search", "legacy_search", "other_tool", "rejected_search")
SEARCH_STATUSES = ("reference_found", "conflicting_guidance", "no_relevant_document", "invalid_request",
                   "retrieval_failed")
FOUND_STATUSES = ("reference_found", "conflicting_guidance")
ATTRIBUTIONS = ("authenticated_session", "authenticated_no_session", "unverifiable")
# Symbolic fingerprints: "corpus" is the authoritative index's own; the others are fixed synthetic corpora.
FINGERPRINT_SYMBOLS = ("corpus", "other_a", "other_b")
NOTES = ("superseded_document", "quarantined_document")
INPUT_ERRORS = ("report_too_large", "fingerprint_invalid", "checker_failure")

_TOP_KEYS = {"schema", "synthetic", "note", "fixtures"}
_FIXTURE_KEYS = {"id", "category", "synthetic", "description", "report", "ledger", "scope", "expected"}
_LEDGER_KEYS = {"database", "events"}
_SEARCH_KEYS = {"audit_id", "kind", "client", "session", "attribution", "fingerprint", "status", "citations"}
_SEARCH_OPTIONAL = {"recorded_citation_count", "note"}
_OTHER_KEYS = {"audit_id", "kind"}
_SCOPE_KEYS = {"client", "session", "min_audit_id", "max_audit_id"}
_EXPECTED_KEYS = {"scope", "findings"}
_SCOPE_LABEL_KEYS = {"complete", "reason", "fingerprint"}
_FINDING_KEYS = {"status", "reason", "provenance", "provenance_reason"}
_FINDING_OPTIONAL = {"notes", "duplicate_of", "audit_ids"}
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
_CLIENT = re.compile(r"[A-Za-z0-9._-]{1,64}")
_SESSION = re.compile(r"[A-Za-z0-9._-]{1,128}")
_CITATION = re.compile(r"[A-Z0-9-]+@[0-9]+\.[0-9]+\.[0-9]+#[a-z0-9-]+:[0-9]{2,}")

# ---- Strict loading ---------------------------------------------------------------------------------------------

class _Invalid(ValueError):
    pass


def _require(condition: bool, where: str) -> None:
    """Fixed messages naming the position and field only: fixture text is never echoed."""
    if not condition:
        raise _Invalid(f"invalid fixture file: {where}")


def _is_int(value) -> bool:
    return type(value) is int


def _keys(value, required: set, optional: set, where: str) -> None:
    _require(type(value) is dict and required <= set(value) <= required | optional, f"{where}: keys")


def session_ref(label: str | None) -> str:
    """The ledger's session reference for a synthetic session label (\"-\" for none), as `store` computes it."""
    return "-" if label is None else "h:" + store.caller_digest(label)


def provenance_scope(scope: dict) -> store.ProvenanceScope:
    """The production scope object; its own validator decides what a valid scope is."""
    return store.ProvenanceScope(client_ref=scope["client"], session_ref=session_ref(scope["session"]),
                                 min_audit_id=scope["min_audit_id"], max_audit_id=scope["max_audit_id"])


def _check_event(event, where: str, database: str) -> None:
    kind = event.get("kind") if type(event) is dict else None
    _require(kind in EVENT_KINDS, f"{where}: kind")
    if kind != "search":
        _keys(event, _OTHER_KEYS, {"note"}, where)
    else:
        _require(database == "present", f"{where}: a search needs the ledger tables")
        _keys(event, _SEARCH_KEYS, _SEARCH_OPTIONAL, where)
        client, session = event["client"], event["session"]
        _require(type(client) is str and (client == "-" or bool(_CLIENT.fullmatch(client))), f"{where}: client")
        _require(session is None or (type(session) is str and bool(_SESSION.fullmatch(session))), f"{where}: session")
        _require(client != "-" or session is None, f"{where}: an unauthenticated call has no session")
        derived = ("unverifiable" if client == "-" else
                   "authenticated_no_session" if session is None else "authenticated_session")
        _require(event["attribution"] in ATTRIBUTIONS and event["attribution"] == derived, f"{where}: attribution")
        _require(event["status"] in SEARCH_STATUSES, f"{where}: status")
        citations = event["citations"]
        _require(type(citations) is list and len(citations) <= 5 and len(set(citations)) == len(citations)
                 and all(type(c) is str and _CITATION.fullmatch(c) for c in citations), f"{where}: citations")
        _require(not citations or event["status"] in FOUND_STATUSES, f"{where}: citations need a found status")
        fingerprint = event["fingerprint"]
        _require(fingerprint is None or fingerprint in FINGERPRINT_SYMBOLS, f"{where}: fingerprint")
        _require(fingerprint is not None or (event["status"] == "retrieval_failed" and not citations),
                 f"{where}: a NULL fingerprint is only a failed search")
        if "recorded_citation_count" in event:
            count = event["recorded_citation_count"]
            _require(_is_int(count) and 0 <= count <= 5 and (count == 0 or event["status"] in FOUND_STATUSES),
                     f"{where}: recorded_citation_count")
    _require("note" not in event or type(event["note"]) is str, f"{where}: note")


def _check_finding(label, position: int, where: str, scope_label: dict, searches: set, bounds: tuple) -> None:
    _keys(label, _FINDING_KEYS, _FINDING_OPTIONAL, where)
    status, provenance, reason = label["status"], label["provenance"], label["provenance_reason"]
    _require(status in STATUSES and label["reason"] in REASONS[status], f"{where}: Phase 2.1 label")
    notes = label.get("notes", [])
    _require(type(notes) is list and all(type(n) is str and n in NOTES for n in notes), f"{where}: notes")
    duplicate = label.get("duplicate_of")
    _require(duplicate is None or (_is_int(duplicate) and 0 <= duplicate < position), f"{where}: duplicate_of")
    if status != "valid":
        _require(provenance is None and reason is None, f"{where}: only valid identifiers get provenance")
    else:
        _require(provenance in PROVENANCE_STATUSES, f"{where}: provenance")
        _require(reason in PROVENANCE_REASONS[provenance], f"{where}: provenance_reason")
        if not scope_label["complete"]:
            _require(provenance == "unverifiable" and reason == scope_label["reason"],
                     f"{where}: an incomplete scope makes every valid finding unverifiable for that reason")
    audit_ids = label.get("audit_ids")
    if provenance == "retrieved_in_scope":
        _require(type(audit_ids) is list and bool(audit_ids) and all(map(_is_int, audit_ids))
                 and audit_ids == sorted(set(audit_ids)) and set(audit_ids) <= searches
                 and all(bounds[0] <= value <= bounds[1] for value in audit_ids), f"{where}: audit_ids")
    else:
        _require(audit_ids is None, f"{where}: audit_ids belong to retrieved_in_scope only")


def _check_fixture(fixture, where: str, seen: set) -> None:
    _keys(fixture, _FIXTURE_KEYS, set(), where)
    _require(type(fixture["id"]) is str and bool(_ID.fullmatch(fixture["id"])), f"{where}: id")
    _require(fixture["id"] not in seen, f"{where}: duplicate id")
    _require(fixture["synthetic"] is True, f"{where}: synthetic")
    _require(fixture["category"] in CATEGORIES, f"{where}: category")
    _require(type(fixture["description"]) is str and bool(fixture["description"].strip()), f"{where}: description")
    _require(type(fixture["report"]) is str, f"{where}: report")
    ledger = fixture["ledger"]
    _keys(ledger, _LEDGER_KEYS, set(), f"{where}.ledger")
    _require(ledger["database"] in DATABASE_MODES, f"{where}.ledger: database")
    events = ledger["events"]
    _require(type(events) is list, f"{where}.ledger: events")
    _require(ledger["database"] != "missing" or not events, f"{where}.ledger: a missing database has no events")
    previous = 0
    for number, event in enumerate(events):
        _check_event(event, f"{where}.ledger.events[{number}]", ledger["database"])
        _require(_is_int(event["audit_id"]) and event["audit_id"] > previous,
                 f"{where}.ledger.events[{number}]: audit_id must be a strictly increasing positive integer")
        previous = event["audit_id"]
    scope = fixture["scope"]
    _keys(scope, _SCOPE_KEYS, set(), f"{where}.scope")
    _require(type(scope["session"]) is str and bool(_SESSION.fullmatch(scope["session"])), f"{where}.scope: session")
    try:
        provenance_scope(scope)
    except ValueError:
        raise _Invalid(f"invalid fixture file: {where}.scope: rejected by ProvenanceScope") from None
    expected = fixture["expected"]
    _keys(expected, _EXPECTED_KEYS, {"input_errors"}, f"{where}.expected")
    errors = expected.get("input_errors", [])
    _require(type(errors) is list and all(error in INPUT_ERRORS for error in errors), f"{where}.expected: input_errors")
    scope_label = expected["scope"]
    _keys(scope_label, _SCOPE_LABEL_KEYS, set(), f"{where}.expected.scope")
    _require(type(scope_label["complete"]) is bool and scope_label["reason"] in SCOPE_REASONS
             and scope_label["complete"] == (scope_label["reason"] == "complete"), f"{where}.expected.scope: reason")
    _require(scope_label["fingerprint"] in FINGERPRINT_SYMBOLS if scope_label["complete"]
             else scope_label["fingerprint"] is None, f"{where}.expected.scope: fingerprint")
    findings = expected["findings"]
    _require(type(findings) is list, f"{where}.expected: findings")
    searches = {event["audit_id"] for event in events if event["kind"] == "search"}
    bounds = (scope["min_audit_id"], scope["max_audit_id"])
    for position, label in enumerate(findings):
        _check_finding(label, position, f"{where}.expected.findings[{position}]", scope_label, searches, bounds)


def load_fixtures(path: Path = FIXTURES) -> list[dict]:
    """Strict loader. Anything unknown, inconsistent or duplicated is a ValueError; nothing is defaulted or repaired.
    Returns the fixture list exactly as written."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise _Invalid("invalid fixture file: not JSON") from None
    _require(type(data) is dict and set(data) == _TOP_KEYS, "top-level keys")
    _require(data["schema"] == SCHEMA, "unsupported schema version")
    _require(data["synthetic"] is True and type(data["note"]) is str, "the file must be marked synthetic")
    fixtures = data["fixtures"]
    _require(type(fixtures) is list and bool(fixtures), "fixtures")
    seen: set[str] = set()
    for number, fixture in enumerate(fixtures):
        _check_fixture(fixture, f"fixtures[{number}]", seen)
        seen.add(fixture["id"])
    return fixtures


def _normalized(label: dict) -> dict:
    return {"status": label["status"], "reason": label["reason"], "notes": list(label.get("notes", [])),
            "duplicate_of": label.get("duplicate_of"), "provenance": label["provenance"],
            "provenance_reason": label["provenance_reason"], "audit_ids": list(label.get("audit_ids") or [])}


# ---- Scoring ------------------------------------------------------------------------------------------------------

def _rate(numerator: int, denominator: int) -> float | None:
    """None when the denominator is zero: an undefined rate is never reported as 0 or 1."""
    return round(numerator / denominator, 4) if denominator else None


def score_findings(expected: list[dict], predicted: list[dict]) -> dict:
    """Aligns labels and predictions by position (both follow report order). A missing or extra finding is an error
    against "none". Provenance pairs exist only where either side has a provenance status."""
    slots = max(len(expected), len(predicted))
    out = {"slots": slots, "identifier_pairs": [], "status_correct": 0, "reason_correct": 0,
           "missing_findings": max(0, len(expected) - len(predicted)),
           "extra_findings": max(0, len(predicted) - len(expected)),
           "provenance_pairs": [], "provenance_correct": 0, "provenance_reason_correct": 0,
           "missing_predictions": 0, "unexpected_predictions": 0, "audit_id_slots": 0, "audit_id_correct": 0}
    for position in range(slots):
        gold = expected[position] if position < len(expected) else None
        guess = predicted[position] if position < len(predicted) else None
        out["identifier_pairs"].append((gold["status"] if gold else "none", guess["status"] if guess else "none"))
        if gold and guess and gold["status"] == guess["status"]:
            out["status_correct"] += 1
            out["reason_correct"] += gold["reason"] == guess["reason"]
        gold_p = gold["provenance"] if gold else None
        guess_p = guess["provenance"] if guess else None
        if gold_p is None and guess_p is None:
            continue
        out["provenance_pairs"].append((gold_p or "none", guess_p or "none"))
        out["missing_predictions"] += gold_p is not None and guess_p is None
        out["unexpected_predictions"] += gold_p is None and guess_p is not None
        if gold_p is not None and gold_p == guess_p:
            out["provenance_correct"] += 1
            out["provenance_reason_correct"] += gold["provenance_reason"] == guess["provenance_reason"]
            if gold_p == "retrieved_in_scope":
                out["audit_id_slots"] += 1
                out["audit_id_correct"] += list(gold.get("audit_ids") or []) == list(guess.get("audit_ids") or [])
    return out


def classification_metrics(pairs: list[tuple[str, str]], labels: tuple[str, ...] = PROVENANCE_STATUSES) -> dict:
    """Accuracy, per-label precision/recall with explicit counts, and a labelled-to-predicted confusion matrix that
    includes "none" (missing or unexpected). Rates with a zero denominator are None."""
    correct = sum(gold == guess for gold, guess in pairs)
    per_label = {}
    for label in labels:
        support = sum(gold == label for gold, _ in pairs)
        predicted = sum(guess == label for _, guess in pairs)
        true_positive = sum(gold == guess == label for gold, guess in pairs)
        per_label[label] = {"support": support, "predicted": predicted, "true_positive": true_positive,
                            "precision": _rate(true_positive, predicted), "recall": _rate(true_positive, support)}
    axis = (*labels, "none")
    confusion = {gold: {guess: sum(pair == (gold, guess) for pair in pairs) for guess in axis} for gold in axis}
    return {"scored_slots": len(pairs), "correct": correct, "accuracy": _rate(correct, len(pairs)),
            "per_status": per_label, "confusion_labelled_to_predicted": confusion}


def summarize(fixtures: list[dict], predictions: list[dict], source_fingerprint: str | None) -> dict:
    """The v2 report: one prediction per fixture, in the same order. Each prediction is
    {"scope": {complete, reason, fingerprint symbol}, "findings": [label dicts], "input_errors": [...]}."""
    if type(fixtures) is not list or type(predictions) is not list or len(fixtures) != len(predictions):
        raise ValueError("one prediction is required for each fixture")
    totals = {key: 0 for key in ("slots", "status_correct", "reason_correct", "missing_findings", "extra_findings",
                                 "provenance_correct", "provenance_reason_correct", "missing_predictions",
                                 "unexpected_predictions", "audit_id_slots", "audit_id_correct")}
    identifier_pairs, provenance_pairs = [], []
    predicted_identifiers = {status: 0 for status in STATUSES}
    labelled_identifiers = {status: 0 for status in STATUSES}
    predicted_provenance = {status: 0 for status in PROVENANCE_STATUSES}
    labelled_provenance = {status: 0 for status in PROVENANCE_STATUSES}
    scope_reasons_labelled = {reason: 0 for reason in SCOPE_REASONS}
    scope_reasons_predicted: dict[str, int] = {reason: 0 for reason in SCOPE_REASONS}
    unique_valid = 0
    scope_correct = labelled_complete = predicted_complete = 0
    failed, by_category = [], {}
    for fixture, prediction in zip(fixtures, predictions):
        expected = [_normalized(label) for label in fixture["expected"]["findings"]]
        scored = score_findings(expected, prediction["findings"])
        for key in totals:
            totals[key] += scored[key]
        identifier_pairs += scored["identifier_pairs"]
        provenance_pairs += scored["provenance_pairs"]
        for finding in prediction["findings"]:
            predicted_identifiers[finding["status"]] += 1
            if finding["provenance"] is not None:
                predicted_provenance[finding["provenance"]] += 1
        for label in expected:
            labelled_identifiers[label["status"]] += 1
            if label["provenance"] is not None:
                labelled_provenance[label["provenance"]] += 1
        # Distinct valid identifiers within each report (first occurrences), summed over scenarios.
        unique_valid += sum(finding["status"] == "valid" and finding["duplicate_of"] is None
                            for finding in prediction["findings"])
        scope_label = fixture["expected"]["scope"]
        scope_reasons_labelled[scope_label["reason"]] += 1
        predicted_reason = prediction["scope"]["reason"]
        scope_reasons_predicted[predicted_reason] = scope_reasons_predicted.get(predicted_reason, 0) + 1
        labelled_complete += scope_label["complete"]
        predicted_complete += prediction["scope"]["complete"] is True
        scope_ok = prediction["scope"] == scope_label
        scope_correct += scope_ok
        exact = (scope_ok and expected == prediction["findings"]
                 and prediction["input_errors"] == fixture["expected"].get("input_errors", []))
        category = by_category.setdefault(fixture["category"], {"total": 0, "passed": 0})
        category["total"] += 1
        category["passed"] += exact
        if not exact:
            failed.append(fixture["id"])
    identifiers = classification_metrics(identifier_pairs, STATUSES)
    provenance = classification_metrics(provenance_pairs)
    scenarios = len(fixtures)
    return {
        "metric_scope": METRIC_SCOPE, "generalization_note": GENERALIZATION_NOTE, "schema": SCHEMA,
        "evaluation_version": EVALUATION_VERSION, "source_fingerprint": source_fingerprint,
        "scenarios": {"total": scenarios, "passed": scenarios - len(failed), "failed": len(failed),
                      "failed_ids": failed, "by_category": dict(sorted(by_category.items()))},
        "identifier_validation": {
            "findings_examined": sum(predicted_identifiers.values()),
            "labelled_findings": sum(labelled_identifiers.values()),
            "valid_identifier_findings": predicted_identifiers["valid"],
            "unique_valid_identifiers": unique_valid,
            "scored_slots": totals["slots"],
            "status_accuracy": _rate(totals["status_correct"], totals["slots"]),
            "reason_accuracy": _rate(totals["reason_correct"], totals["slots"]),
            "missing_findings": totals["missing_findings"], "extra_findings": totals["extra_findings"],
            "predicted_by_status": predicted_identifiers, "labelled_by_status": labelled_identifiers,
            "per_status": identifiers["per_status"],
            "confusion_labelled_to_predicted": identifiers["confusion_labelled_to_predicted"]},
        "provenance": {
            "eligible_findings": sum(predicted_provenance.values()),
            "labelled_eligible": sum(labelled_provenance.values()),
            "scored_slots": provenance["scored_slots"], "correct": provenance["correct"],
            "accuracy": provenance["accuracy"],
            "reason_correct": totals["provenance_reason_correct"],
            "reason_accuracy": _rate(totals["provenance_reason_correct"], provenance["scored_slots"]),
            "audit_id_slots": totals["audit_id_slots"], "audit_id_correct": totals["audit_id_correct"],
            "audit_id_accuracy": _rate(totals["audit_id_correct"], totals["audit_id_slots"]),
            "missing_predictions": totals["missing_predictions"],
            "unexpected_predictions": totals["unexpected_predictions"],
            "predicted_by_status": predicted_provenance, "labelled_by_status": labelled_provenance,
            "per_status": provenance["per_status"],
            "confusion_labelled_to_predicted": provenance["confusion_labelled_to_predicted"]},
        "scope": {"scenarios": scenarios, "labelled_complete": labelled_complete,
                  "predicted_complete": predicted_complete,
                  "completeness_rate": _rate(predicted_complete, scenarios),
                  "label_correct": scope_correct, "label_accuracy": _rate(scope_correct, scenarios),
                  "labelled_by_reason": scope_reasons_labelled, "predicted_by_reason": scope_reasons_predicted},
        "counts_by_provenance": dict(predicted_provenance),
    }


def text_report(report: dict) -> str:
    scenarios, ids, prov, scope = (report["scenarios"], report["identifier_validation"], report["provenance"],
                                   report["scope"])
    lines = [report["metric_scope"], report["generalization_note"],
             f"Schema: {report['schema']} (evaluation {report['evaluation_version']})",
             f"Scenarios passed: {scenarios['passed']}/{scenarios['total']}",
             "Identifier validation (Phase 2.1, every finding):",
             f"  findings examined {ids['findings_examined']} (labelled {ids['labelled_findings']}), "
             f"valid identifiers {ids['valid_identifier_findings']} "
             f"(unique {ids['unique_valid_identifiers']})",
             f"  status accuracy {ids['status_accuracy']}, reason accuracy {ids['reason_accuracy']} "
             f"over {ids['scored_slots']} slots; missing {ids['missing_findings']}, extra {ids['extra_findings']}",
             "Provenance (Phase 2.1 valid findings only):",
             f"  eligible findings {prov['eligible_findings']} (labelled {prov['labelled_eligible']})"]
    lines += [f"  {status:<23} predicted {prov['predicted_by_status'][status]:>3}   "
              f"labelled {prov['labelled_by_status'][status]:>3}   "
              f"precision {prov['per_status'][status]['precision']}   recall {prov['per_status'][status]['recall']}"
              for status in PROVENANCE_STATUSES]
    lines += [f"  accuracy {prov['accuracy']} over {prov['scored_slots']} slots; reason accuracy "
              f"{prov['reason_accuracy']}; audit-id accuracy {prov['audit_id_accuracy']} over "
              f"{prov['audit_id_slots']} slots",
              f"  missing predictions {prov['missing_predictions']}, unexpected predictions "
              f"{prov['unexpected_predictions']}",
              f"Scope completeness: {scope['predicted_complete']}/{scope['scenarios']} complete "
              f"(rate {scope['completeness_rate']}); scope label accuracy {scope['label_accuracy']}"]
    lines += [f"FAIL {fixture_id}" for fixture_id in scenarios["failed_ids"]]
    return "\n".join(lines)
