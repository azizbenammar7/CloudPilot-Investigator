"""Synthetic rows only; no held-out benchmark content is loaded by this suite."""
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from evaluation import independent_benchmark as bench, labeling
from app.knowledge.synonyms import LEXICON_FILE, Lexicon
from evaluation.embedding_model import REVISION


class Book:
    def __init__(self, doc_id="RB-A-001", status="active"):
        self.doc_id, self.status = doc_id, status
        self.version = "1.0.0"
        self.category = "test"
        self.doc_type = "runbook"
        self.last_reviewed = "2026-01-01"
        self.content_sha256 = "a" * 64
        self.superseded_by = ""
        self.conflicts_with = ()
        self.sections = (SimpleNamespace(name="Symptoms"),)


def data():
    protocol = {"schema_version": 1, "benchmark_id": "synthetic-test", "guide_version": "2-blind-7a4.1",
                "quotas": {"paraphrase": 1}, "allowed_batches": ["batch-a"],
                "collection_protocol_version": "7a4-v1", "evaluation_protocol_version": "7a4-eval-v1",
                "corpus": bench.corpus_pins([Book()]), "guide_sha256": labeling.file_sha256(bench.BLIND_GUIDE),
                "base_guide_sha256": labeling.file_sha256(labeling.CURRENT_GUIDE),
                "synonym_lexicon_sha256": labeling.file_sha256(LEXICON_FILE),
                "approved_rule_ids": [item.id for item in Lexicon.load().owner_approved().entries],
                "neural_model_revision": REVISION, "candidate_definitions": {key: key for key in "ABCD"},
                "one_shot_evaluator_path": "scripts/prepare_independent_rag_benchmark.py",
                "poison_fixture_minimum_distinct": 0,
                "adoption_criteria": {"baseline": "A", "minimum_paraphrase_recall_at_5_absolute_gain": 0.1,
                                      "minimum_mrr_absolute_gain": 0.02,
                                      "maximum_additional_false_acceptances_per_negative_class": 0,
                                      "maximum_additional_poison_or_supersession_failures": 0,
                                      "maximum_additional_conflict_failures": 0,
                                      "minimum_citation_validity": 1.0, "maximum_warm_latency_p95_ms": 50,
                                      "maximum_peak_rss_mb": 512, "uncertainty_requirement": "paired 95% interval",
                                      "decision": "human review"}}
    questions = [{"id": "q-001", "query": "workers stopped after a restart", "origin": "human_written",
                  "origin_detail": "on-call recollection", "author_id": "author-x", "collection_batch": "batch-a",
                  "scenario_tags": ["incident_paraphrase"], "poison_fixture_ids": [], "poison_rationale": ""}]
    label = {"id": "q-001", "query": questions[0]["query"], "query_class": "paraphrase",
             "answerability": "answerable", "primary_docs": "RB-A-001", "supporting_docs": "",
             "expected_flag": "none", "confidence": "high", "labeler": "reviewer-x", "notes": "",
             "evidence_refs": ["RB-A-001#Symptoms"], "disagreement_notes": ""}
    other = label | {"labeler": "reviewer-y"}
    return protocol, questions, [label], [other]


def problems(protocol=None, questions=None, first=None, second=None, adjudications=None,
             development=None, decisions=None, books=None):
    base = data()
    return bench.validate_structure(protocol if protocol is not None else base[0],
                          questions if questions is not None else base[1],
                          first if first is not None else base[2],
                          second if second is not None else base[3],
                          adjudications if adjudications is not None else [],
                          development if development is not None else [],
                          decisions if decisions is not None else [], books if books is not None else [Book()])


def test_complete_two_human_passes_validate():
    assert problems() == []


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(quotas={"paraphrase": 1}),
    lambda p: p["quotas"].pop("symptom"),
    lambda p: p["quotas"].update(paraphrase=23),
    lambda p: p.pop("scenario_minimums"),
    lambda p: p["scenario_minimums"].update(poisoned_document=0),
    lambda p: p.pop("poison_fixture_minimum_distinct"),
    lambda p: p.update(min_development_queries=1),
    lambda p: p.pop("visible_reference_sha256"),
    lambda p: p.update(visible_reference_sha256="0" * 64),
    *[lambda p, key=key: p["candidate_definitions"].update({key: "changed"}) for key in "ABCD"],
    lambda p: p["candidate_definitions"].update(A="BM25 coverage 0.10"),
    lambda p: p.update(approved_rule_ids=[]),
    lambda p: p.update(neural_model_revision="other"),
    lambda p: p["adoption_criteria"].update(minimum_mrr_absolute_gain=0),
    lambda p: p.update(one_shot_evaluator_path="other.py"),
    lambda p: p.update(evaluation_protocol_version="unapproved-v2"),
    lambda p: p.update(unexpected_policy_field=True),
    lambda p: p.pop("guide_sha256"),
])
def test_production_policy_rejects_substitution_without_private_data(mutate):
    protocol = json.loads((bench.REPO_ROOT / "docs/phase-7a4-benchmark-protocol.json").read_text())
    mutate(protocol)
    errors = bench.validate(protocol, [], [], [], [], [], [], [Book()])
    assert "approved benchmark protocol mismatch" in errors
    assert "q-001" not in " ".join(errors)


def test_small_synthetic_structure_does_not_pass_production_policy():
    p, q, a, b = data()
    assert bench.validate_structure(p, q, a, b, [], [], [], [Book()]) == []
    assert "approved benchmark protocol mismatch" in bench.validate(p, q, a, b, [], [], [], [Book()])


@pytest.mark.parametrize("change", [
    lambda p: p.update(quotas={"paraphrase": 1}),
    lambda p: p["candidate_definitions"].update(B="all synonyms"),
    lambda p: p["adoption_criteria"].update(minimum_citation_validity=0),
])
def test_policy_guard_survives_sabotaged_structural_validator(monkeypatch, change):
    protocol = json.loads((bench.REPO_ROOT / "docs/phase-7a4-benchmark-protocol.json").read_text())
    change(protocol)
    monkeypatch.setattr(bench, "validate_structure", lambda *_: [])
    assert bench.validate(protocol, [], [], [], [], [], [], [Book()]) == ["approved benchmark protocol mismatch"]


def test_substituted_protocol_cannot_freeze_verify_or_preflight(tmp_path):
    p, q, a, b = data()
    files = {}
    for name, rows in (("questions", q), ("first", a), ("second", b),
                       ("adjudications", []), ("development", []), ("decisions", [])):
        files[name] = tmp_path / f"{name}.jsonl"
        files[name].write_text("".join(json.dumps(row) + "\n" for row in rows))
    files["protocol"] = tmp_path / "protocol.json"
    files["protocol"].write_text(json.dumps(p))
    manifest = tmp_path / "freeze.json"
    sources = [bench.REPO_ROOT / "scripts/prepare_independent_rag_benchmark.py"]
    with pytest.raises(ValueError, match="approved benchmark protocol mismatch") as error:
        bench.freeze(manifest, files, [Book()], sources, frozen_at="2026-11-17T00:00:00Z")
    assert not manifest.exists()
    assert "q-001" not in str(error.value)
    assert str(tmp_path) not in str(error.value)
    assert bench.verify(manifest, files, [Book()], sources) == ["benchmark is not frozen"]
    with pytest.raises(ValueError, match="frozen"):
        bench.assert_evaluation_ready(manifest, files, [Book()], sources, tmp_path / "attestation.json")


def test_valid_policy_manifest_still_detects_private_and_source_tampering(tmp_path, monkeypatch):
    # Isolate manifest integrity from 120-row collection validation; this bypass
    # exists only in the test process, never in the CLI or production code.
    p, q, a, b = data()
    p = json.loads((bench.REPO_ROOT / "docs/phase-7a4-benchmark-protocol.json").read_text())
    monkeypatch.setattr(bench, "validate_structure", lambda *_: [])
    monkeypatch.setattr(bench, "_checked_books", lambda books: books)
    files = {}
    for name, rows in (("questions", q), ("first", a), ("second", b),
                       ("adjudications", []), ("development", []), ("decisions", [])):
        files[name] = tmp_path / f"{name}.jsonl"
        files[name].write_text("".join(json.dumps(row) + "\n" for row in rows))
    files["protocol"] = tmp_path / "protocol.json"
    files["protocol"].write_text(json.dumps(p))
    original_root = bench.REPO_ROOT
    source_root = tmp_path / "source"
    for name in (*bench.EVALUATOR_SOURCE_FILES, *bench.EVALUATOR_ASSET_FILES):
        target = source_root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name == bench.ONE_SHOT_EVALUATOR:
            target.write_text("# disposable synthetic evaluator\n")
        else:
            shutil.copyfile(original_root / name, target)
    monkeypatch.setattr(bench, "REPO_ROOT", source_root)
    source = source_root / bench.ONE_SHOT_EVALUATOR
    sources = bench.required_evaluator_files()
    manifest = tmp_path / "freeze.json"
    catalog = source_root / bench.REVIEWER_CATALOG
    reviewer_catalogs = {name: tmp_path / f"{name}-catalog.md" for name in ("first", "second")}
    for path in reviewer_catalogs.values():
        shutil.copyfile(catalog, path)
    bench.freeze(manifest, files, [Book()], sources, frozen_at="2026-11-17T00:00:00Z",
                 reviewer_catalogs=reviewer_catalogs)
    assert bench.verify(manifest, files, [Book()], sources, reviewer_catalogs=reviewer_catalogs) == []
    for incomplete in ([], [source], list(sources[:-1])):
        with pytest.raises(ValueError, match="evaluator file inventory"):
            bench.verify(manifest, files, [Book()], incomplete)
        with pytest.raises(ValueError, match="evaluator file inventory"):
            bench.assert_evaluation_ready(manifest, files, [Book()], incomplete,
                                          tmp_path / "missing-attestation.json")
    with pytest.raises(ValueError, match="attestation"):
        bench.assert_evaluation_ready(manifest, files, [Book()], sources, tmp_path / "missing-attestation.json",
                                      reviewer_catalogs=reviewer_catalogs)
    original_protocol = files["protocol"].read_bytes()
    weakened = dict(p, quotas={"paraphrase": 1})
    files["protocol"].write_text(json.dumps(weakened))
    with pytest.raises(ValueError, match="approved benchmark protocol mismatch"):
        bench.verify(manifest, files, [Book()], sources)
    with pytest.raises(ValueError, match="approved benchmark protocol mismatch"):
        bench.assert_evaluation_ready(manifest, files, [Book()], sources, tmp_path / "missing-attestation.json")
    files["protocol"].write_bytes(original_protocol)
    for name in ("questions", "first", "protocol"):
        original = files[name].read_bytes()
        files[name].write_bytes(original + b" ")
        assert bench.verify(manifest, files, [Book()], sources)
        files[name].write_bytes(original)
    assert bench.verify(manifest, files, [Book("RB-A-001", "superseded")], sources)
    for dependency in (source, source_root / "backend/app/knowledge/grounding.py",
                       source_root / "backend/evaluation/neural_eval.py",
                       source_root / bench.REVIEWER_CATALOG):
        original = dependency.read_bytes()
        dependency.write_bytes(original + b"\n# changed rule\n")
        assert "evaluation code or rule changed" in bench.verify(manifest, files, [Book()], sources,
                                                                  reviewer_catalogs=reviewer_catalogs)
        dependency.write_bytes(original)
    frozen_bytes = manifest.read_bytes()
    frozen = json.loads(frozen_bytes)
    for change in (lambda record: record["evaluator_sha256"].pop("backend/app/knowledge/grounding.py"),
                   lambda record: record["evaluator_sha256"].update({"backend/app/knowledge/grounding.py": "0" * 64}),
                   lambda record: record.update(evaluator_sha256={})):
        altered = copy.deepcopy(frozen)
        change(altered)
        manifest.write_text(json.dumps(altered))
        assert "manifest integrity receipt mismatch" in bench.verify(manifest, files, [Book()], sources)
    manifest.write_bytes(frozen_bytes)
    assert bench.verify(manifest, files, [Book()], sources, reviewer_catalogs=reviewer_catalogs) == []


def test_cli_rejects_user_selected_weaker_protocol_before_private_inputs(tmp_path):
    p, _, _, _ = data()
    protocol = tmp_path / "weaker.json"
    protocol.write_text(json.dumps(p))
    secret = "PRIVATE-QUERY-REVIEWER-IDENTITY"
    private = tmp_path / "questions.jsonl"
    private.write_text(secret)
    cmd = [sys.executable, str(bench.REPO_ROOT / "scripts/prepare_independent_rag_benchmark.py"),
           "check", "--protocol", str(protocol), "--manifest", str(tmp_path / "freeze.json")]
    for flag in ("questions", "first", "second", "adjudications", "development", "decisions"):
        cmd += ["--" + flag, str(private)]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert "approved benchmark protocol mismatch" in result.stderr
    assert secret not in result.stderr + result.stdout
    assert str(tmp_path) not in result.stderr + result.stdout
    assert not (tmp_path / "freeze.json").exists()


def test_freeze_prerequisites_cannot_be_removed_from_protocol():
    p, q, a, b = data()
    p.pop("one_shot_evaluator_path")
    p.pop("poison_fixture_minimum_distinct")
    assert "one-shot evaluator path is required" in problems(p, q, a, b)
    assert "poison fixture diversity rule is required" in problems(p, q, a, b)


@pytest.mark.parametrize("change,expected", [
    ({"answerability": "partial"}, "partial needs"),
    ({"primary_docs": "RB-UNKNOWN-001"}, "unknown document"),
    ({"evidence_refs": []}, "evidence"),
    ({"labeler": "gpt-6"}, "human"),
    ({"query_class": ""}, "incomplete"),
])
def test_malformed_label_is_rejected(change, expected):
    p, q, a, b = data()
    a[0].update(change)
    assert expected in " ".join(problems(p, q, a, b))


def test_missing_or_same_human_review_is_rejected():
    p, q, a, b = data()
    assert "missing" in " ".join(problems(p, q, a, []))
    b[0]["labeler"] = a[0]["labeler"]
    assert "independent" in " ".join(problems(p, q, a, b))
    b[0]["labeler"] = "reviewer-y"
    q[0]["author_id"] = "reviewer-x"
    assert "question author" in " ".join(problems(p, q, a, b))


def test_evidence_references_must_name_real_sections_and_negative_rationale():
    p, q, a, b = data()
    a[0]["evidence_refs"] = ["RB-A-001#Fabricated"]
    assert "unknown section" in " ".join(problems(p, q, a, b))
    a[0].update(query_class="out_of_domain", answerability="not_answerable", primary_docs="",
                evidence_refs=["corpus-scan"], notes="")
    b[0].update(query_class="out_of_domain", answerability="not_answerable", primary_docs="",
                evidence_refs=["corpus-scan"], notes="")
    p["quotas"] = {"out_of_domain": 1}
    assert "scope rationale" in " ".join(problems(p, q, a, b))


def test_negative_and_multi_document_class_constraints():
    p, q, a, b = data()
    for label in (a[0], b[0]):
        label["query_class"] = "near_domain"
    p["quotas"] = {"near_domain": 1}
    p["near_domain_minimum_not_answerable"] = 1
    assert "near-domain" in " ".join(problems(p, q, a, b))
    for label in (a[0], b[0]):
        label["query_class"] = "multi_doc"
    p["quotas"] = {"multi_doc": 1}
    p.pop("near_domain_minimum_not_answerable")
    assert "two primary" in " ".join(problems(p, q, a, b))


def test_complete_visible_reference_inventory_is_pinned():
    p, q, a, b = data()
    references = [{"source": "visible", "id": "dev-1", "query": "unrelated diagnostic"}]
    p["visible_reference_sha256"] = bench.reference_digest(references)
    p["min_development_queries"] = 1
    assert problems(p, q, a, b, development=references) == []
    substituted = [{"source": "visible", "id": "dev-1", "query": "different diagnostic"}]
    assert "inventory mismatch" in " ".join(problems(p, q, a, b, development=substituted))


def test_unadjudicated_disagreement_blocks_freeze():
    p, q, a, b = data()
    b[0]["primary_docs"] = "RB-B-002"
    assert "unadjudicated" in " ".join(bench.validate_structure(p, q, a, b, [], [], [], [Book(), Book("RB-B-002")]))


def test_separate_human_can_adjudicate_with_evidence():
    p, q, a, b = data()
    books = [Book(), Book("RB-B-002")]
    p["corpus"] = bench.corpus_pins(books)
    b[0].update(primary_docs="RB-B-002", evidence_refs=["RB-B-002#Symptoms"])
    adjudication = {"id": "q-001", "query_class": "paraphrase", "answerability": "answerable",
                    "primary_docs": "RB-A-001", "supporting_docs": "", "expected_flag": "none",
                    "confidence": "medium", "adjudicator": "reviewer-z", "notes": "Corpus step supports A",
                    "evidence_refs": ["RB-A-001#Symptoms"], "disagreement_notes": "A versus B",
                    "resolution_reason": "A addresses the described restart; B does not"}
    assert problems(p, q, a, b, adjudications=[adjudication], books=books) == []


def test_duplicate_ids_queries_and_labels_are_rejected():
    p, q, a, b = data()
    assert "duplicate id" in " ".join(problems(p, q + [copy.deepcopy(q[0])], a, b))
    clone = q[0] | {"id": "q-002"}
    p["quotas"]["paraphrase"] = 2
    assert "duplicate query" in " ".join(problems(p, q + [clone], a, b))
    assert "duplicate label" in " ".join(problems(p, q, a + a, b))


def test_near_duplicate_and_development_overlap_are_rejected_or_screened():
    p, q, a, b = data()
    p["quotas"]["paraphrase"] = 2
    clone = q[0] | {"id": "q-002", "query": "workers stopped after restart"}
    assert "near duplicate" in " ".join(problems(p, q + [clone], a, b))
    dev = [{"query": "workers halted following a restart"}]
    assert "screening" in " ".join(problems(p, q, a, b, development=dev))


def test_origin_batch_and_quota_are_locked():
    p, q, a, b = data()
    q[0]["origin"] = "ai_generated"
    assert "origin" in " ".join(problems(p, q, a, b))
    q[0]["origin"] = "human_written"
    q[0]["collection_batch"] = "late"
    assert "batch" in " ".join(problems(p, q, a, b))


def test_malformed_question_and_screening_decision_report_categories():
    p, q, a, b = data()
    q[0]["query"] = ["not text"]
    assert "invalid question field type" in problems(p, q, a, b)
    p, q, a, b = data()
    assert "invalid screening decision" in problems(p, q, a, b, decisions=[{"id": ["bad"]}])


def test_poison_case_needs_real_fixture_mapping_and_owner_rationale():
    p, q, a, b = data()
    q[0]["scenario_tags"] = ["incident_paraphrase", "poisoned_document"]
    assert "poison case" in " ".join(problems(p, q, a, b))
    q[0]["poison_fixture_ids"] = ["ADV-INJECT-001"]
    q[0]["poison_rationale"] = "The hostile document is introduced for this investigation"
    assert problems(p, q, a, b) == []


def test_small_synthetic_protocol_cannot_create_a_frozen_manifest(tmp_path):
    p, q, a, b = data()
    files = {}
    for name, rows in (("questions", q), ("first", a), ("second", b), ("adjudications", []),
                       ("decisions", []), ("development", [])):
        path = tmp_path / f"{name}.jsonl"
        path.write_text("".join(json.dumps(x) + "\n" for x in rows))
        files[name] = path
    protocol = tmp_path / "protocol.json"
    protocol.write_text(json.dumps(p))
    files["protocol"] = protocol
    source = tmp_path / "evaluator.py"
    source.write_text("# pinned")
    manifest = tmp_path / "freeze.json"
    sources = [source, bench.REPO_ROOT / "scripts" / "prepare_independent_rag_benchmark.py"]
    with pytest.raises(ValueError, match="approved benchmark protocol mismatch"):
        bench.freeze(manifest, files, [Book()], sources, frozen_at="2026-11-17T00:00:00Z")
    assert not manifest.exists()
    assert "benchmark is not frozen" in bench.verify(manifest, files, [Book()], sources)
    with pytest.raises(ValueError, match="frozen"):
        bench.assert_evaluation_ready(manifest, files, [Book()], sources, tmp_path / "no-attestation.json")


def test_premature_evaluation_is_refused(tmp_path):
    with pytest.raises(ValueError, match="frozen"):
        bench.assert_evaluation_ready(tmp_path / "missing.json", {}, [Book()], [], tmp_path / "missing-attestation")


def test_private_paths_must_be_outside_repo(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        bench.require_private_path(bench.REPO_ROOT / "backend" / "evaluation" / "questions.jsonl")


def test_validator_errors_do_not_echo_question_identifiers():
    p, q, a, b = data()
    a[0]["answerability"] = "partial"
    assert "q-001" not in " ".join(problems(p, q, a, b))
    a[0]["primary_docs"] = "RB-SECRET-TYPO-999"
    assert "RB-SECRET-TYPO-999" not in " ".join(problems(p, q, a, b))


@pytest.fixture
def synthetic_freeze(tmp_path, monkeypatch):
    """Exercise actual freeze and verify with only 120-row validation isolated."""
    protocol, questions, first, second = data()
    protocol = json.loads((bench.REPO_ROOT / "docs/phase-7a4-benchmark-protocol.json").read_text())
    monkeypatch.setattr(bench, "validate_structure", lambda *_: [])
    monkeypatch.setattr(bench, "_checked_books", lambda books: books)
    files = {}
    for name, rows in (("questions", questions), ("first", first), ("second", second),
                       ("adjudications", []), ("development", []), ("decisions", [])):
        files[name] = tmp_path / f"{name}.jsonl"
        files[name].write_text("".join(json.dumps(row) + "\n" for row in rows))
    files["protocol"] = tmp_path / "protocol.json"
    files["protocol"].write_text(json.dumps(protocol))
    original = bench.REPO_ROOT
    root = tmp_path / "source"
    for name in (*bench.EVALUATOR_SOURCE_FILES, *bench.EVALUATOR_ASSET_FILES):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name == bench.ONE_SHOT_EVALUATOR:
            target.write_text("# synthetic one-shot evaluator\n")
        else:
            shutil.copyfile(original / name, target)
    monkeypatch.setattr(bench, "REPO_ROOT", root)
    catalog = root / "backend/evaluation/rag_v2/pilot/runbook_catalog.md"
    if not catalog.exists():
        catalog.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original / "backend/evaluation/rag_v2/pilot/runbook_catalog.md", catalog)
    reviewer_catalogs = {name: tmp_path / f"{name}-catalog.md" for name in ("first", "second")}
    for path in reviewer_catalogs.values():
        shutil.copyfile(catalog, path)
    sources = bench.required_evaluator_files()
    manifest = tmp_path / "freeze.json"
    bench.freeze(manifest, files, [Book()], sources, frozen_at="2026-11-17T00:00:00Z",
                 reviewer_catalogs=reviewer_catalogs)
    assert bench.verify(manifest, files, [Book()], sources, reviewer_catalogs=reviewer_catalogs) == []
    return manifest, files, sources, reviewer_catalogs, root


@pytest.mark.parametrize("change", [
    lambda record: record.pop("frozen_at"),
    lambda record: record.update(frozen_at="2026-11-18T00:00:00Z"),
    lambda record: record.update(provenance="Plausible owner collection with two blind passes"),
    lambda record: record.pop("provenance"),
])
def test_manifest_metadata_mutation_fails(synthetic_freeze, change):
    manifest, files, sources, reviewer_catalogs, _ = synthetic_freeze
    record = json.loads(manifest.read_text())
    change(record)
    manifest.write_text(json.dumps(record))
    assert bench.verify(manifest, files, [Book()], sources, reviewer_catalogs=reviewer_catalogs)


def test_staged_reviewer_catalog_mutation_fails(synthetic_freeze):
    manifest, files, sources, reviewer_catalogs, _ = synthetic_freeze
    reviewer_catalogs["first"].write_text("A different catalog\n")
    assert bench.verify(manifest, files, [Book()], sources, reviewer_catalogs=reviewer_catalogs)
    with pytest.raises(ValueError, match="frozen benchmark verification failed"):
        bench.assert_evaluation_ready(manifest, files, [Book()], sources,
                                      manifest.parent / "attestation.json", reviewer_catalogs=reviewer_catalogs)


def test_direct_verification_requires_actual_reviewer_copies(synthetic_freeze):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    assert "both staged reviewer catalogs are required" in bench.verify(manifest, files, [Book()], sources)
    assert "both staged reviewer catalogs are required" in bench.verify(
        manifest, files, [Book()], sources, reviewer_catalogs={"first": catalogs["first"]})
    assert "reviewers require separate staged catalog copies" in bench.verify(
        manifest, files, [Book()], sources,
        reviewer_catalogs={"first": catalogs["first"], "second": catalogs["first"]})


@pytest.mark.parametrize("command", ("freeze", "verify", "preflight"))
def test_cli_requires_staged_catalog_paths_before_private_data(tmp_path, command):
    protocol = bench.REPO_ROOT / "docs/phase-7a4-benchmark-protocol.json"
    private = tmp_path / "PRIVATE-QUESTION-SENTINEL.jsonl"
    private.write_text("PRIVATE-QUESTION-SENTINEL")
    cmd = [sys.executable, str(bench.REPO_ROOT / "scripts/prepare_independent_rag_benchmark.py"),
           command, "--protocol", str(protocol), "--manifest", str(tmp_path / "freeze.json")]
    for flag in ("questions", "first", "second", "adjudications", "development", "decisions"):
        cmd += ["--" + flag, str(private)]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert "both staged reviewer catalogs are required" in result.stderr
    assert "PRIVATE-QUESTION-SENTINEL" not in result.stderr + result.stdout


@pytest.mark.parametrize("kind", ("deleted", "replaced", "outside_symlink", "different_second"))
def test_staged_catalog_missing_substituted_or_divergent_fails(synthetic_freeze, kind):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    target = catalogs["second" if kind == "different_second" else "first"]
    if kind == "deleted":
        target.unlink()
    elif kind == "outside_symlink":
        target.unlink()
        target.symlink_to(files["questions"])
    else:
        target.write_text("substituted reviewer catalog\n")
    assert bench.verify(manifest, files, [Book()], sources, reviewer_catalogs=catalogs)


@pytest.mark.parametrize("name", ("frozen_at", "provenance", "schema", "status", "guide_version"))
def test_required_manifest_semantics_fail_even_with_rehashed_receipt(synthetic_freeze, name):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    record = json.loads(manifest.read_text())
    record.pop(name)
    payload = json.dumps(record).encode()
    manifest.write_bytes(payload)
    bench._receipt_path(manifest).write_text(hashlib.sha256(payload).hexdigest() + "\n")
    assert bench.verify(manifest, files, [Book()], sources, reviewer_catalogs=catalogs)


@pytest.mark.parametrize("stamp", ("", "yesterday", "2026-13-01T00:00:00Z", "2026-11-17T00:00:00"))
def test_invalid_frozen_timestamp_fails_with_matching_receipt(synthetic_freeze, stamp):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    record = json.loads(manifest.read_text())
    record["frozen_at"] = stamp
    payload = json.dumps(record).encode()
    manifest.write_bytes(payload)
    bench._receipt_path(manifest).write_text(hashlib.sha256(payload).hexdigest() + "\n")
    assert "freeze timestamp is invalid" in bench.verify(manifest, files, [Book()], sources,
                                                         reviewer_catalogs=catalogs)


@pytest.mark.parametrize("stamp", ("", "2026-11-17T00:00:00", "2026-13-17T00:00:00Z"))
def test_freeze_rejects_invalid_timestamp_before_creating_evidence(synthetic_freeze, stamp):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    target = manifest.parent / "invalid-timestamp.json"
    with pytest.raises(ValueError, match="timezone-aware ISO 8601"):
        bench.freeze(target, files, [Book()], sources, frozen_at=stamp, reviewer_catalogs=catalogs)
    assert not target.exists() and not bench._receipt_path(target).exists()


@pytest.mark.parametrize("change", (
    lambda record: record.update(provenance="Plausible but false human collection"),
    lambda record: record.update(extra_metadata="unknown"),
    lambda record: record.update(schema="wrong-schema"),
))
def test_modified_manifest_metadata_fails_with_matching_receipt(synthetic_freeze, change):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    record = json.loads(manifest.read_text())
    change(record)
    payload = json.dumps(record).encode()
    manifest.write_bytes(payload)
    bench._receipt_path(manifest).write_text(hashlib.sha256(payload).hexdigest() + "\n")
    assert bench.verify(manifest, files, [Book()], sources, reviewer_catalogs=catalogs)


def test_receipt_missing_changed_and_truncated_manifest_fail(synthetic_freeze):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    receipt = bench._receipt_path(manifest)
    original = receipt.read_bytes()
    receipt.unlink()
    assert "manifest integrity receipt is missing" in bench.verify(manifest, files, [Book()], sources,
                                                                     reviewer_catalogs=catalogs)
    receipt.write_bytes(b"0" * 64 + b"\n")
    receipt.chmod(0o600)
    assert "manifest integrity receipt mismatch" in bench.verify(manifest, files, [Book()], sources,
                                                                   reviewer_catalogs=catalogs)
    receipt.write_bytes(original)
    manifest.write_bytes(b"{\"schema\":")
    assert "manifest integrity receipt mismatch" in bench.verify(manifest, files, [Book()], sources,
                                                                   reviewer_catalogs=catalogs)


def test_repeated_freeze_and_receipt_collision_refuse_overwrite(synthetic_freeze):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    original = manifest.read_bytes()
    receipt = bench._receipt_path(manifest)
    original_receipt = receipt.read_bytes()
    with pytest.raises(ValueError, match="already frozen"):
        bench.freeze(manifest, files, [Book()], sources, frozen_at="2026-11-18T00:00:00Z",
                     reviewer_catalogs=catalogs)
    assert manifest.read_bytes() == original and receipt.read_bytes() == original_receipt
    manifest.unlink()
    with pytest.raises(ValueError, match="already frozen"):
        bench.freeze(manifest, files, [Book()], sources, frozen_at="2026-11-18T00:00:00Z",
                     reviewer_catalogs=catalogs)
    assert not manifest.exists() and receipt.read_bytes() == original_receipt


def test_receipt_creation_failure_rolls_back_new_manifest(tmp_path, monkeypatch, synthetic_freeze):
    _, files, sources, catalogs, _ = synthetic_freeze
    target = tmp_path / "interrupted-freeze.json"
    original_open = bench.os.open
    def interrupted(path, flags, mode=0o777):
        if path == bench._receipt_path(target):
            raise OSError("synthetic receipt interruption")
        return original_open(path, flags, mode)
    monkeypatch.setattr(bench.os, "open", interrupted)
    with pytest.raises(ValueError, match="freeze evidence creation failed") as error:
        bench.freeze(target, files, [Book()], sources, frozen_at="2026-11-17T00:00:00Z",
                     reviewer_catalogs=catalogs)
    assert str(tmp_path) not in str(error.value)
    assert not target.exists() and not bench._receipt_path(target).exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes required")
def test_broad_evidence_permissions_fail(synthetic_freeze):
    manifest, files, sources, catalogs, _ = synthetic_freeze
    assert os.stat(manifest).st_mode & 0o777 == 0o600
    receipt = bench._receipt_path(manifest)
    assert os.stat(receipt).st_mode & 0o777 == 0o600
    receipt.chmod(0o644)
    assert "private freeze evidence permissions are too broad" in bench.verify(
        manifest, files, [Book()], sources, reviewer_catalogs=catalogs)
