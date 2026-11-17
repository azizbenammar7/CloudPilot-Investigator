"""Leakage-screening decisions versus the final question file. Synthetic rows only.

An `exclude` decision means the question cannot be in the final benchmark, regardless of
how lexically similar it is to a visible development query. Lexical similarity is only a
heuristic that *requires* a decision; it is not what makes an exclusion binding.
"""
import json
import random
import shutil
import subprocess
import sys

import pytest

from app.knowledge.corpus import load_corpus
from evaluation import independent_benchmark as bench

from test_independent_benchmark import data, problems

EXCLUDED = "screening excluded question remains in benchmark"
NEEDS_DECISION = "suspected semantic overlap needs screening decision"
NEAR_DUPLICATE = "exact or near duplicate development query"
INVALID = "invalid screening decision"
PRIVATE_QUERY = "workers stopped after a restart"  # the synthetic q-001 wording from data()

# Development references at measured distances from PRIVATE_QUERY (asserted below).
ZERO = {"source": "visible", "id": "dev-zero", "query": "certificate renewal calendar"}
LOW = {"source": "visible", "id": "dev-low", "query": "workers report certificate expiry warnings during nightly batch"}
SUSPICIOUS = {"source": "visible", "id": "dev-suspicious", "query": "workers halted following a restart"}
HIGH = {"source": "visible", "id": "dev-high", "query": "workers stopped after restart"}


def decision(kind, row_id="q-001", reviewer="SCREENER-SECRET-ID", reason="SECRET SCREENING RATIONALE"):
    return {"id": row_id, "decision": kind, "reviewer": reviewer, "reason": reason}


def test_reference_bands_match_the_validator_thresholds():
    jaccard, chars = bench._similarity(PRIVATE_QUERY, ZERO["query"])
    assert jaccard == 0 and chars < 0.65
    jaccard, chars = bench._similarity(PRIVATE_QUERY, LOW["query"])
    assert 0 < jaccard < 0.25 and chars < 0.65
    jaccard, chars = bench._similarity(PRIVATE_QUERY, SUSPICIOUS["query"])
    assert (jaccard >= 0.25 or chars >= 0.65) and jaccard < 0.8 and chars < 0.9
    assert bench._normal(PRIVATE_QUERY) == bench._normal(HIGH["query"])


@pytest.mark.parametrize("development", [[], [ZERO], [LOW]], ids=["no-references", "zero-overlap", "low-overlap"])
def test_excluded_question_below_lexical_threshold_is_rejected(development):
    errors = problems(development=development, decisions=[decision("exclude")])
    assert EXCLUDED in errors


def test_excluded_question_with_suspicious_overlap_is_rejected():
    assert EXCLUDED in problems(development=[SUSPICIOUS], decisions=[decision("exclude")])


def test_excluded_question_with_high_overlap_is_rejected_on_both_grounds():
    errors = problems(development=[HIGH], decisions=[decision("exclude")])
    assert EXCLUDED in errors and NEAR_DUPLICATE in errors


@pytest.mark.parametrize("development", [[], [ZERO], [LOW], [SUSPICIOUS]])
def test_retain_decision_is_not_rejected_merely_for_existing(development):
    assert problems(development=development, decisions=[decision("retain")]) == []


def test_suspicious_overlap_without_decision_is_still_rejected():
    assert NEEDS_DECISION in problems(development=[SUSPICIOUS])
    assert NEEDS_DECISION in problems(development=[SUSPICIOUS], decisions=[decision("exclude", "q-002")])


def test_retain_never_overrides_exact_or_near_duplicate_rejection():
    assert NEAR_DUPLICATE in problems(development=[HIGH], decisions=[decision("retain")])
    near = {"source": "visible", "id": "dev-near", "query": "the workers stopped after a restart"}
    assert NEAR_DUPLICATE in problems(development=[near], decisions=[decision("retain")])


@pytest.mark.parametrize("kind", ["exclude", "retain"])
def test_screening_record_for_removed_question_stays_in_audit_trail(kind):
    """Policy: a well-formed decision whose ID is not in the final file documents a removed
    question. It is accepted as audit history and never adds a question to the benchmark."""
    assert problems(development=[ZERO], decisions=[decision(kind, "q-099")]) == []
    assert problems(development=[SUSPICIOUS], decisions=[decision("retain"), decision(kind, "q-099")]) == []


def test_duplicate_decisions_fail_and_any_exclusion_still_binds():
    assert "duplicate screening decision" in problems(decisions=[decision("retain"), decision("retain")])
    for pair in ([decision("exclude"), decision("retain")], [decision("retain"), decision("exclude")]):
        errors = problems(development=[SUSPICIOUS], decisions=pair)
        assert "duplicate screening decision" in errors and EXCLUDED in errors


@pytest.mark.parametrize("row", [
    {"id": ["q-001"], "decision": "exclude", "reviewer": "r", "reason": "x"},
    {"id": "q-001", "decision": "Exclude", "reviewer": "r", "reason": "x"},
    {"id": "q-001", "decision": "drop", "reviewer": "r", "reason": "x"},
    {"id": "q-001", "decision": "exclude", "reviewer": "", "reason": "x"},
    {"id": "q-001", "decision": "exclude", "reviewer": "r"},
    {"id": "", "decision": "exclude", "reviewer": "r", "reason": "x"},
    {"id": " q-001", "decision": "exclude", "reviewer": "r", "reason": "x"},
    {"id": "Q-001", "decision": "exclude", "reviewer": "r", "reason": "x"},
    {"id": "q-001\n", "decision": "exclude", "reviewer": "r", "reason": "x"},
    {"id": "dev-zero", "decision": "retain", "reviewer": "r", "reason": "x"},
], ids=["list-id", "case", "unknown-kind", "empty-reviewer", "missing-reason", "empty-id",
        "padded-id", "upper-id", "newline-id", "non-question-id"])
def test_malformed_screening_decision_fails(row):
    """A malformed ID cannot pose as a removed-question record while the question stays."""
    assert INVALID in problems(development=[ZERO], decisions=[row])


def test_screening_errors_do_not_echo_private_wording_or_reviewers():
    rows = [decision("exclude"), decision("exclude"), {"id": " q-001", "decision": "exclude",
                                                      "reviewer": "SCREENER-SECRET-ID", "reason": "SECRET"}]
    text = " ".join(problems(development=[SUSPICIOUS, HIGH], decisions=rows))
    assert EXCLUDED in text
    for secret in ("q-001", PRIVATE_QUERY, "SCREENER-SECRET-ID", "SECRET SCREENING RATIONALE",
                   SUSPICIOUS["query"], "dev-suspicious"):
        assert secret not in text


# ---------------------------------------------------------------------------
# Canonical 120-question synthetic benchmark through the production entry points.
# Every row is synthetic test data; no human label or reviewer is represented.

def _canonical_rows():
    """Satisfy the approved v1 protocol with pseudo-word queries that have no lexical
    overlap with the visible development inventory or with each other."""
    rng = random.Random(7404)
    consonants, vowels = "bdfgklmnprstvz", "aeiou"
    seen = set()

    def word():
        while True:
            value = "".join(rng.choice(consonants) + rng.choice(vowels) for _ in range(3)) + rng.choice(consonants)
            if value not in seen:
                seen.add(value)
                return value

    books = [book for book in load_corpus() if book.status != "superseded"]
    plan = ([("paraphrase", "answerable", 1, "none", ["incident_paraphrase"])] * 24 +
            [("symptom", "answerable", 1, "none", ["technical_symptom"])] * 20 +
            [("near_domain", "not_answerable", 0, "none", ["near_domain"])] * 12 +
            [("near_domain", "partial", 0, "none", ["near_domain", "partial_answerability"])] * 6 +
            [("out_of_domain", "not_answerable", 0, "none", ["off_topic"])] * 12 +
            [("ambiguous", "partial", 0, "none", ["ambiguous", "partial_answerability"])] * 6 +
            [("ambiguous", "answerable", 1, "none", ["ambiguous"])] * 8 +
            [("multi_doc", "answerable", 2, "none", ["multi_document"])] * 16 +
            [("contradictory", "answerable", 1, "conflict", ["conflicting_guidance"])] * 8 +
            [("contradictory", "answerable", 1, "superseded", ["superseded_document"])] * 6 +
            [("contradictory", "answerable", 1, "both", ["conflicting_guidance", "superseded_document"])] * 2)
    assert len(plan) == 120
    questions, first, second = [], [], []
    for index, (kind, answer, primaries, flag, tags) in enumerate(plan):
        row_id = f"q-{index + 1:03d}"
        poisoned = index < 6
        question = {"id": row_id, "query": " ".join(word() for _ in range(5)), "origin": "human_written",
                    "origin_detail": "synthetic test fixture", "author_id": "synthetic-author",
                    "collection_batch": "owner-collection-v1",
                    "scenario_tags": tags + (["poisoned_document"] if poisoned else []),
                    "poison_fixture_ids": [f"ADV-INJECT-00{index % 3 + 1}"] if poisoned else [],
                    "poison_rationale": "synthetic fixture mapping" if poisoned else ""}
        docs = [books[(index + offset) % len(books)] for offset in range(max(primaries, answer == "partial"))]
        primary = docs if primaries else []
        supporting = docs if answer == "partial" else []
        label = {"id": row_id, "query": question["query"], "query_class": kind, "answerability": answer,
                 "primary_docs": ";".join(book.doc_id for book in primary),
                 "supporting_docs": ";".join(book.doc_id for book in supporting),
                 "expected_flag": flag, "confidence": "high", "labeler": "synthetic-reviewer-one",
                 "notes": "synthetic fixture rationale",
                 "evidence_refs": ([f"{book.doc_id}#{book.sections[0].name}" for book in docs]
                                   if docs else ["corpus-scan"]),
                 "disagreement_notes": ""}
        questions.append(question)
        first.append(label)
        second.append(label | {"labeler": "synthetic-reviewer-two"})
    return questions, first, second


@pytest.fixture(scope="module")
def canonical():
    protocol = json.loads((bench.REPO_ROOT / "docs/phase-7a4-benchmark-protocol.json").read_text())
    questions, first, second = _canonical_rows()
    return protocol, questions, first, second, bench.visible_reference_rows(), load_corpus()


def _validate(canonical, decisions):
    protocol, questions, first, second, development, books = canonical
    return bench.validate(protocol, questions, first, second, [], development, decisions, books)


def test_canonical_synthetic_benchmark_passes_production_validation(canonical):
    assert _validate(canonical, []) == []
    assert _validate(canonical, [decision("retain", "q-007")]) == []
    assert _validate(canonical, [decision("exclude", "q-999")]) == []


def test_canonical_excluded_question_fails_production_validation(canonical):
    questions = canonical[1]
    development = canonical[4]
    target = questions[6]
    assert max(max(bench._similarity(target["query"], row["query"])) for row in development) < 0.65
    assert _validate(canonical, [decision("exclude", target["id"])]) == [EXCLUDED]


def _write_private(tmp_path, canonical, decisions):
    protocol, questions, first, second, development, _ = canonical
    files = {}
    for name, rows in (("questions", questions), ("first", first), ("second", second), ("adjudications", []),
                       ("development", development), ("decisions", decisions)):
        files[name] = tmp_path / f"{name}.jsonl"
        files[name].write_text("".join(json.dumps(row) + "\n" for row in rows))
    files["protocol"] = tmp_path / "protocol.json"
    files["protocol"].write_text(json.dumps(protocol))
    return files


def test_loaded_private_files_and_cli_check_reject_excluded_question(tmp_path, canonical):
    (tmp_path / "clean").mkdir()
    clean = _write_private(tmp_path / "clean", canonical, [])
    files = _write_private(tmp_path, canonical, [decision("exclude", "q-007")])
    loaded = bench._load(files)
    assert bench.validate(*loaded, canonical[5]) == [EXCLUDED]
    script = bench.REPO_ROOT / "scripts/prepare_independent_rag_benchmark.py"
    for paths, code, status in ((clean, 0, "validation_passed_not_frozen"), (files, 2, "not_ready")):
        cmd = [sys.executable, str(script), "check", "--manifest", str(tmp_path / "freeze.json")]
        for name, path in paths.items():
            cmd += ["--" + name, str(path)]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert result.returncode == code, result.stderr
        report = json.loads(result.stdout)
        assert report["status"] == status
        assert report["problem_codes"] == ([] if code == 0 else [EXCLUDED])
        output = result.stdout + result.stderr
        assert "SCREENER-SECRET-ID" not in output and "SECRET SCREENING RATIONALE" not in output
        assert canonical[1][6]["query"] not in output and str(tmp_path) not in output
    assert not (tmp_path / "freeze.json").exists()


@pytest.fixture
def source_tree(tmp_path, monkeypatch):
    """Disposable copy of the reviewed inventory plus a synthetic one-shot evaluator, because
    the real evaluator is intentionally absent. Validation itself is not bypassed."""
    original, root = bench.REPO_ROOT, tmp_path / "source"
    for name in (*bench.EVALUATOR_SOURCE_FILES, *bench.EVALUATOR_ASSET_FILES):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name == bench.ONE_SHOT_EVALUATOR:
            target.write_text("# synthetic one-shot evaluator\n")
        else:
            shutil.copyfile(original / name, target)
    shutil.copytree(original / "backend/knowledge/runbooks", root / "backend/knowledge/runbooks")
    (root / "docs").mkdir(exist_ok=True)
    shutil.copyfile(original / "docs/AGENT_INSTRUCTIONS.md", root / "docs/AGENT_INSTRUCTIONS.md")  # runbook links
    monkeypatch.setattr(bench, "REPO_ROOT", root)
    catalogs = {name: tmp_path / f"{name}-catalog.md" for name in ("first", "second")}
    for path in catalogs.values():
        shutil.copyfile(root / bench.REVIEWER_CATALOG, path)
    return bench.required_evaluator_files(), catalogs


def test_freeze_refuses_benchmark_with_excluded_question(tmp_path, canonical, source_tree):
    sources, catalogs = source_tree
    (tmp_path / "private").mkdir()
    files = _write_private(tmp_path / "private", canonical, [decision("exclude", "q-007")])
    manifest = tmp_path / "evidence" / "freeze.json"
    with pytest.raises(ValueError, match=EXCLUDED) as error:
        bench.freeze(manifest, files, canonical[5], sources, frozen_at="2026-11-17T00:00:00Z",
                     reviewer_catalogs=catalogs)
    assert "q-007" not in str(error.value) and "SCREENER-SECRET-ID" not in str(error.value)
    assert not manifest.exists() and not bench._receipt_path(manifest).exists()


def test_verify_and_preflight_reject_exclusion_added_after_freeze(tmp_path, canonical, source_tree):
    sources, catalogs = source_tree
    (tmp_path / "private").mkdir()
    files = _write_private(tmp_path / "private", canonical, [decision("retain", "q-007")])
    manifest = tmp_path / "evidence" / "freeze.json"
    bench.freeze(manifest, files, canonical[5], sources, frozen_at="2026-11-17T00:00:00Z",
                 reviewer_catalogs=catalogs)
    assert bench.verify(manifest, files, canonical[5], sources, reviewer_catalogs=catalogs) == []
    files["decisions"].write_text(json.dumps(decision("exclude", "q-007")) + "\n")
    errors = bench.verify(manifest, files, canonical[5], sources, reviewer_catalogs=catalogs)
    assert EXCLUDED in errors and "frozen decisions changed" in errors
    with pytest.raises(ValueError, match=EXCLUDED):
        bench.assert_evaluation_ready(manifest, files, canonical[5], sources, tmp_path / "attestation.json",
                                      reviewer_catalogs=catalogs)
