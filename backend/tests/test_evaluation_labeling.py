"""The labelling sheet: what counts as a valid human label, and what keeps the pilot honest."""
import json
from pathlib import Path

import pytest

from app.knowledge.corpus import load_corpus
from app.knowledge.rag_eval import DATASET
from evaluation import labeling

KNOWN = {"RB-A-001", "RB-B-002", "RB-OLD-001"}
SUPERSEDED = {"RB-OLD-001"}


def row(**overrides):
    base = {"id": "p-001", "query": "the disk is full", "query_class": "paraphrase", "answerability": "answerable",
            "primary_docs": "RB-A-001", "supporting_docs": "", "expected_flag": "none", "confidence": "high",
            "labeler": "aziz", "notes": ""}
    return base | overrides


def unlabelled(**overrides):
    return row(query_class="", answerability="", primary_docs="", expected_flag="", confidence="", labeler="") | overrides


def errors(*rows, **options):
    return labeling.validate_rows(list(rows), KNOWN, SUPERSEDED, **options)


def test_a_complete_human_label_is_valid():
    assert errors(row()) == []


def test_an_untouched_row_is_valid_and_counts_as_unlabelled():
    assert errors(unlabelled()) == []
    assert labeling.labelled_count([unlabelled(), row(id="p-002")]) == 1


def test_a_half_finished_row_is_rejected():
    assert any("incomplete" in item for item in errors(unlabelled(answerability="answerable")))


def test_a_note_alone_does_not_make_a_row_half_finished():
    assert errors(unlabelled(notes="unsure what this asks")) == []


def test_ids_must_be_unique():
    assert any("duplicate" in item for item in errors(row(), row()))


def test_query_text_is_required():
    assert any("query" in item for item in errors(row(query="  ")))


@pytest.mark.parametrize("field, value", [("answerability", "maybe"), ("query_class", "exact"),
                                          ("expected_flag", "yes"), ("confidence", "certain")])
def test_each_vocabulary_is_closed(field, value):
    assert any(field in item for item in errors(row(**{field: value})))


def test_unknown_documents_are_rejected():
    assert any("unknown document" in item for item in errors(row(primary_docs="RB-TYPO-001")))
    assert any("unknown document" in item for item in errors(row(answerability="partial", primary_docs="",
                                                                 supporting_docs="RB-TYPO-001")))


def test_a_document_cannot_be_both_primary_and_supporting():
    assert any("both" in item for item in errors(row(supporting_docs="RB-A-001")))


def test_a_document_cannot_be_listed_twice_in_one_cell():
    assert any("repeat" in item for item in errors(row(primary_docs="RB-A-001;RB-A-001")))


def test_several_documents_separate_on_semicolons_with_spaces_tolerated():
    assert errors(row(primary_docs="RB-A-001; RB-B-002")) == []


def test_answerable_needs_a_primary_document():
    assert any("primary" in item for item in errors(row(primary_docs="")))


def test_partial_means_supporting_documents_only():
    assert errors(row(answerability="partial", primary_docs="", supporting_docs="RB-A-001")) == []
    assert any("partial" in item for item in errors(row(answerability="partial")))
    assert any("partial" in item for item in errors(row(answerability="partial", primary_docs="")))


def test_not_answerable_lists_no_documents():
    assert errors(row(answerability="not_answerable", primary_docs="")) == []
    assert any("not_answerable" in item for item in errors(row(answerability="not_answerable")))
    assert any("not_answerable" in item for item in errors(row(answerability="not_answerable", primary_docs="",
                                                               supporting_docs="RB-A-001")))


def test_a_withdrawn_runbook_is_flagged_rather_than_counted_relevant():
    # The engine excludes superseded documents, so labelling one relevant would make recall unreachable.
    assert any("superseded" in item for item in errors(row(primary_docs="RB-OLD-001", expected_flag="superseded")))
    assert any("superseded" in item for item in errors(row(supporting_docs="RB-OLD-001")))


@pytest.mark.parametrize("name", ["claude-opus-5-5", "Claude", "my-AI-assistant", "gpt-5", "model"])
def test_machine_labels_cannot_pass_as_human_labels(name):
    assert any("human" in item for item in errors(row(labeler=name)))


def test_author_intent_may_name_a_model_when_explicitly_allowed():
    assert errors(row(labeler="claude-opus-5-5-author-intent"), require_human=False) == []


def test_an_ai_labelled_sheet_accepts_only_the_declared_ai_identity():
    good = row(labeler=labeling.AI_LABELER)
    assert errors(good, required_labeler=labeling.AI_LABELER) == []


@pytest.mark.parametrize("name", ["aziz", "claude-opus-5-5-author-intent", "Claude"])
def test_an_ai_labelled_sheet_rejects_any_other_labeler(name):
    assert any("labeler must be" in item for item in errors(row(labeler=name), required_labeler=labeling.AI_LABELER))


def test_ai_identity_is_not_accepted_on_a_human_sheet():
    assert any("human" in item for item in errors(row(labeler=labeling.AI_LABELER)))


def test_wrong_columns_are_rejected_before_any_row_is_read(tmp_path):
    path = tmp_path / "sheet.csv"
    path.write_text("id,query\np-001,hello\n", encoding="utf-8")
    with pytest.raises(ValueError, match="columns"):
        labeling.read_sheet(path)


def test_sheet_round_trips_and_tolerates_a_spreadsheet_bom(tmp_path):
    path = tmp_path / "sheet.csv"
    labeling.write_sheet(path, [row(query='a "quoted", query')])
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert labeling.read_sheet(path) == [row(query='a "quoted", query')]


def test_query_hash_ignores_labels_row_order_and_nothing_else():
    first, second = row(), row(id="p-002", query="other")
    digest = labeling.query_set_sha256([first, second])
    assert digest == labeling.query_set_sha256([unlabelled(id="p-002", query="other"), unlabelled()])
    assert digest != labeling.query_set_sha256([row(query="the disk is nearly full"), second])
    assert digest != labeling.query_set_sha256([row(id="p-009"), second])


def test_overlap_finds_a_reworded_copy_through_stemming():
    regression = [{"id": "r-1", "query": "pods are restarting"}, {"id": "r-2", "query": "the vendor appears down"}]
    assert labeling.closest_regression("pod restarted", regression) == ("r-1", 1.0)
    assert labeling.closest_regression("unrelated words entirely", regression) == ("r-1", 0.0)


def test_catalog_lists_active_documents_and_marks_withdrawn_ones():
    books = load_corpus()
    catalog = labeling.render_catalog(books)
    assert all(book.doc_id in catalog for book in books)
    assert "connection pool exhausted" in catalog  # symptoms come from the corpus, not from a hand-kept copy
    withdrawn = next(line for line in catalog.splitlines() if line.startswith("### RB-DB-POOL-001"))
    assert "superseded" in withdrawn.lower()


def frozen_sheet(tmp_path, rows=None):
    sheet, freeze = tmp_path / "labels.csv", tmp_path / "labels.freeze.json"
    labeling.write_sheet(sheet, rows or [row(labeler=labeling.AI_LABELER)])
    labeling.write_freeze(sheet, freeze, "2026-11-01T00:00:00Z")
    return sheet, freeze


def test_a_freeze_records_the_label_and_question_checksums(tmp_path):
    sheet, freeze = frozen_sheet(tmp_path)
    record = json.loads(freeze.read_text(encoding="utf-8"))
    assert record["labels_sha256"] == labeling.file_sha256(sheet)
    assert record["query_set_sha256"] == labeling.query_set_sha256(labeling.read_sheet(sheet))
    assert record["independent_human_labels"] is False


def test_a_partly_labelled_sheet_cannot_be_frozen(tmp_path):
    sheet, freeze = tmp_path / "labels.csv", tmp_path / "labels.freeze.json"
    labeling.write_sheet(sheet, [row(labeler=labeling.AI_LABELER), unlabelled(id="p-002")])
    with pytest.raises(ValueError, match="unlabelled"):
        labeling.write_freeze(sheet, freeze, "2026-11-01T00:00:00Z")
    assert not freeze.exists()


def test_a_freeze_is_never_overwritten(tmp_path):
    sheet, freeze = frozen_sheet(tmp_path)
    before = freeze.read_bytes()
    with pytest.raises(ValueError, match="already frozen"):
        labeling.write_freeze(sheet, freeze, "2026-12-01T00:00:00Z")
    assert freeze.read_bytes() == before


def test_a_frozen_sheet_verifies(tmp_path):
    labeling.assert_frozen(*frozen_sheet(tmp_path))


def test_a_missing_freeze_blocks_verification(tmp_path):
    sheet = tmp_path / "labels.csv"
    labeling.write_sheet(sheet, [row(labeler=labeling.AI_LABELER)])
    with pytest.raises(ValueError, match="not frozen"):
        labeling.assert_frozen(sheet, tmp_path / "labels.freeze.json")


def test_editing_a_label_after_the_freeze_is_detected(tmp_path):
    sheet, freeze = frozen_sheet(tmp_path)
    labeling.write_sheet(sheet, [row(labeler=labeling.AI_LABELER, confidence="low")])
    with pytest.raises(ValueError, match="changed since"):
        labeling.assert_frozen(sheet, freeze)


def test_compare_counts_agreement_and_lists_each_difference():
    left = [row(), row(id="p-002", primary_docs="RB-A-001;RB-B-002"), row(id="p-003", answerability="partial", primary_docs="",
                                                                         supporting_docs="RB-A-001")]
    right = [row(), row(id="p-002", primary_docs="RB-A-001"), row(id="p-003", answerability="not_answerable", primary_docs="")]
    result = labeling.compare_rows(left, right)
    assert result["rows"] == 3
    assert result["identical_rows"] == 1
    assert result["answerability_agreement"] == pytest.approx(2 / 3, abs=1e-4)
    assert result["primary_exact_agreement"] == pytest.approx(2 / 3, abs=1e-4)
    assert result["mean_relevant_jaccard"] == pytest.approx((1 + 0.5 + 0) / 3, abs=1e-4)
    assert [item["id"] for item in result["disagreements"]] == ["p-002", "p-003"]
    assert result["disagreements"][1]["differences"]["answerability"] == {"labels": "partial", "author_intent": "not_answerable"}


def test_compare_ignores_document_order_and_spacing():
    assert labeling.compare_rows([row(primary_docs="RB-A-001;RB-B-002")], [row(primary_docs="RB-B-002; RB-A-001")])["identical_rows"] == 1


def test_compare_ignores_confidence_for_identity_but_reports_it():
    result = labeling.compare_rows([row(confidence="low")], [row(confidence="high")])
    assert result["identical_rows"] == 1
    assert result["confidence_agreement"] == 0.0


def test_compare_refuses_different_question_sets():
    with pytest.raises(ValueError, match="same questions"):
        labeling.compare_rows([row()], [row(query="another question")])


# The checked-in pilot.

BOOKS = load_corpus()
DOCS = {book.doc_id for book in BOOKS}
WITHDRAWN = {book.doc_id for book in BOOKS if book.status == "superseded"}


def pilot():
    return labeling.read_sheet(labeling.PILOT_SHEET)


def test_checked_in_pilot_is_fully_labelled_and_marked_ai_generated():
    rows = pilot()
    assert labeling.validate_rows(rows, DOCS, WITHDRAWN, required_labeler=labeling.AI_LABELER) == []
    assert labeling.labelled_count(rows) == len(rows)


def test_author_intent_covers_the_same_questions_and_is_marked_as_a_model():
    intent = labeling.read_sheet(labeling.PILOT_INTENT)
    assert labeling.validate_rows(intent, DOCS, WITHDRAWN, require_human=False) == []
    assert labeling.query_set_sha256(intent) == labeling.query_set_sha256(pilot())
    assert labeling.labelled_count(intent) == len(intent)
    assert all(item["labeler"] == labeling.AUTHOR_INTENT_LABELER for item in intent)


def test_author_intent_covers_every_query_class():
    assert {item["query_class"] for item in labeling.read_sheet(labeling.PILOT_INTENT)} == set(labeling.QUERY_CLASSES)


def test_sheet_ids_and_order_reveal_nothing_about_the_intended_class():
    rows = pilot()
    assert [item["id"] for item in rows] == [f"p-{position:03d}" for position in range(1, len(rows) + 1)]
    classes = [item["query_class"] for item in labeling.read_sheet(labeling.PILOT_INTENT)]
    longest, run = 1, 1
    for left, right in zip(classes, classes[1:]):
        run = run + 1 if left == right else 1
        longest = max(longest, run)
    assert longest <= 3


def test_pilot_does_not_repeat_the_regression_set():
    regression = json.loads(DATASET.read_text(encoding="utf-8"))["queries"]
    for item in pilot():
        closest, overlap = labeling.closest_regression(item["query"], regression)
        assert overlap < labeling.MAX_REGRESSION_OVERLAP, (item["id"], closest, overlap)


def test_manifest_records_the_questions_corpus_and_provenance_actually_on_disk():
    manifest = json.loads(labeling.PILOT_MANIFEST.read_text(encoding="utf-8"))
    assert manifest == labeling.build_manifest(pilot(), BOOKS)
    assert manifest["frozen"] is True
    assert manifest["label_source"] == labeling.LABEL_SOURCE
    assert manifest["independent_human_labels"] is False
    assert manifest["labels_blind_to_author_intent"] is False


def test_checked_in_labels_match_their_freeze_record():
    labeling.assert_frozen(labeling.PILOT_SHEET, labeling.PILOT_FREEZE)


def test_checked_in_comparison_was_made_from_the_frozen_labels():
    comparison = json.loads(labeling.PILOT_COMPARISON.read_text(encoding="utf-8"))
    assert comparison == labeling.compare_rows(pilot(), labeling.read_sheet(labeling.PILOT_INTENT))


GUIDE_V1_SHA256 = "d68fcde60f2b10014731e0439904d41e0c97e6c572d2205ecfa2dafbe279fb59"


def guide():
    return labeling.CURRENT_GUIDE.read_text(encoding="utf-8")


def test_frozen_labels_keep_the_exact_guide_they_were_labelled_under():
    assert labeling.file_sha256(labeling.PILOT_GUIDE) == GUIDE_V1_SHA256
    manifest = json.loads(labeling.PILOT_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["label_guide_version"] == 1
    assert manifest["label_guide_sha256"] == GUIDE_V1_SHA256


def test_current_guide_declares_its_version():
    assert f"**Guide version:** {labeling.CURRENT_GUIDE_VERSION}" in guide()
    assert labeling.CURRENT_GUIDE_VERSION == 2


def test_guide_never_quotes_a_pilot_question():
    # A later labelling pass reads this guide, so a quoted question would hand it the answer.
    text = guide().lower()
    assert not [item["id"] for item in pilot() if item["query"].lower() in text]


def test_guide_does_not_point_a_labeller_at_answers():
    for name in ("PHASE_7A1_PILOT_LABELING", "intent_comparison", "labels.freeze", "labeling_guide_v1"):
        assert name not in guide()


def test_guide_defines_the_rules_the_pilot_showed_were_missing():
    text = guide()
    for heading in ("## Vague incidents", "## Conflicting runbooks", "## How labels are scored"):
        assert heading in text
    assert "strict recall" in text.lower() and "lenient recall" in text.lower()


def test_catalog_on_disk_matches_the_corpus():
    assert labeling.PILOT_CATALOG.read_text(encoding="utf-8") == labeling.render_catalog(BOOKS)


def test_regression_benchmark_does_not_read_the_new_dataset():
    assert Path(labeling.PILOT_DIR).parent.name == "rag_v2"
    assert "rag_v2" not in DATASET.parts


def test_no_sealed_holdout_file_is_in_the_repository():
    root = labeling.PILOT_DIR.parent
    assert not [path for path in root.rglob("*") if "holdout" in path.name.lower()]
