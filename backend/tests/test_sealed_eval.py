"""The provisional sealed evaluation set: screening, rule-based resolution, and output that never shows a question."""
import json

import pytest

from evaluation import labeling, sealed_eval as sealed

SEEN = [{"id": "r-1", "query": "pods are restarting"}]
SALT = "fixed-test-salt"


def label(**overrides):
    base = {"id": "q-0001", "query": "the disk is full", "query_class": "paraphrase", "answerability": "answerable",
            "primary_docs": "RB-A-001", "supporting_docs": "", "expected_flag": "none", "confidence": "high",
            "labeler": "pass", "notes": ""}
    return base | overrides


def candidate(query, target="paraphrase"):
    return {"target_class": target, "query": query}


def resolve_one(first, second, target="paraphrase"):
    return sealed.resolve([first], [second], {first["id"]: target})[0]


def test_screen_keeps_a_new_question():
    kept, reasons = sealed.screen([candidate("the disk filled up overnight")], SEEN)
    assert [item["query"] for item in kept] == ["the disk filled up overnight"]
    assert not reasons


def test_screen_rejects_a_reworded_copy_of_a_seen_question():
    kept, reasons = sealed.screen([candidate("pod restarted")], SEEN)
    assert not kept and reasons["near_seen_query"] == 1


def test_screen_rejects_a_near_duplicate_inside_the_batch():
    kept, reasons = sealed.screen([candidate("the disk filled up overnight"), candidate("the disks filled up overnight")], SEEN)
    assert len(kept) == 1 and reasons["duplicate_in_batch"] == 1


def test_screen_rejects_empty_and_oversized_questions():
    kept, reasons = sealed.screen([candidate("  "), candidate("word " * 300)], SEEN)
    assert not kept and reasons["empty"] == 1 and reasons["too_long"] == 1


def test_screen_rejects_an_unknown_class():
    kept, reasons = sealed.screen([candidate("a fresh question", "exact")], SEEN)
    assert not kept and reasons["unknown_class"] == 1


def test_screen_rejects_a_paraphrase_copied_from_a_runbook():
    runbook = "the kubelet waits longer between attempts up to the ceiling"
    kept, reasons = sealed.screen([candidate("why the kubelet waits longer between attempts today")], SEEN, runbook)
    assert not kept and reasons["copies_runbook"] == 1


def test_a_symptom_may_quote_runbook_wording():
    runbook = "the kubelet waits longer between attempts up to the ceiling"
    kept, _ = sealed.screen([candidate("why the kubelet waits longer between attempts today", "symptom")], SEEN, runbook)
    assert len(kept) == 1


def test_screen_never_needs_a_retriever():
    source = (sealed.Path(sealed.__file__)).read_text(encoding="utf-8")
    assert "KnowledgeEngine" not in source and "retrievers" not in source and "BM25" not in source


def test_sheet_ids_come_from_a_salted_order_and_hide_the_class():
    kept = [candidate(f"question number {index}", "near_domain" if index % 2 else "paraphrase") for index in range(6)]
    sheet, targets = sealed.build_sheet(kept, SALT)
    assert [row["id"] for row in sheet] == [f"q-{index:04d}" for index in range(1, 7)]
    assert all(not row["query_class"] and not row["labeler"] for row in sheet)
    assert set(targets) == {row["id"] for row in sheet}
    other, _ = sealed.build_sheet(kept, "another-salt")
    assert [row["query"] for row in sheet] != [row["query"] for row in other]


def test_agreement_is_accepted():
    row = resolve_one(label(), label())
    assert row["status"] == "accepted" and row["primary_docs"] == ["RB-A-001"]


def test_document_order_does_not_create_a_dispute():
    row = resolve_one(label(primary_docs="RB-A-001;RB-B-002"), label(primary_docs="RB-B-002; RB-A-001"))
    assert row["status"] == "accepted"


def test_different_answerability_is_contested():
    row = resolve_one(label(), label(answerability="partial", primary_docs="", supporting_docs="RB-A-001"))
    assert row["status"] == "contested"


def test_a_role_dispute_keeps_the_narrower_primary_set():
    row = resolve_one(label(primary_docs="RB-A-001;RB-B-002"), label(supporting_docs="RB-B-002"))
    assert row["status"] == "role_disputed"
    assert row["primary_docs"] == ["RB-A-001"] and row["supporting_docs"] == ["RB-B-002"]


def test_a_role_dispute_with_no_shared_primary_is_contested():
    row = resolve_one(label(primary_docs="RB-A-001", supporting_docs="RB-B-002"),
                      label(primary_docs="RB-B-002", supporting_docs="RB-A-001"))
    assert row["status"] == "contested"


def test_different_primary_documents_are_contested():
    assert resolve_one(label(), label(primary_docs="RB-B-002"))["status"] == "contested"


def test_a_supporting_only_difference_keeps_the_shared_supporting_set():
    row = resolve_one(label(supporting_docs="RB-B-002;RB-C-003"), label(supporting_docs="RB-B-002"))
    assert row["status"] == "supporting_disputed" and row["supporting_docs"] == ["RB-B-002"]


def test_partial_rows_need_a_shared_supporting_document():
    first = label(answerability="partial", primary_docs="", supporting_docs="RB-A-001")
    second = label(answerability="partial", primary_docs="", supporting_docs="RB-B-002")
    assert resolve_one(first, second)["status"] == "contested"


def test_agreed_refusal_is_accepted():
    refusal = label(answerability="not_answerable", primary_docs="", query_class="near_domain")
    assert resolve_one(refusal, refusal, "near_domain")["status"] == "accepted"


def test_the_generator_target_decides_the_reported_class():
    row = resolve_one(label(query_class="symptom"), label(query_class="paraphrase"), "near_domain")
    assert row["query_class"] == "near_domain" and row["class_disputed"] is True


def test_a_flag_dispute_is_recorded_and_left_out_of_flag_scoring():
    row = resolve_one(label(expected_flag="conflict"), label())
    assert row["status"] == "accepted" and row["expected_flag"] == "disputed"


def test_resolve_refuses_different_question_sets():
    with pytest.raises(ValueError, match="same questions"):
        sealed.resolve([label()], [label(query="another question")], {"q-0001": "paraphrase"})


@pytest.mark.parametrize("target, answerability", [("near_domain", "answerable"), ("out_of_domain", "partial"),
                                                   ("paraphrase", "not_answerable"), ("symptom", "partial")])
def test_a_row_that_misses_its_intended_class_is_not_used(target, answerability):
    primary = "RB-A-001" if answerability == "answerable" else ""
    support = "RB-A-001" if answerability == "partial" else ""
    row = label(answerability=answerability, primary_docs=primary, supporting_docs=support)
    assert resolve_one(row, row, target)["status"] == "target_mismatch"


def test_a_multi_document_row_needs_two_primary_documents():
    assert resolve_one(label(), label(), "multi_doc")["status"] == "target_mismatch"
    two = label(primary_docs="RB-A-001;RB-B-002")
    assert resolve_one(two, two, "multi_doc")["status"] == "accepted"


@pytest.mark.parametrize("answerability, primary, support", [("partial", "", "RB-A-001"), ("not_answerable", "", "")])
def test_a_near_domain_negative_may_be_partial_or_refused(answerability, primary, support):
    row = label(answerability=answerability, primary_docs=primary, supporting_docs=support)
    assert resolve_one(row, row, "near_domain")["status"] == "accepted"


def rows_for(target, count):
    return [{"id": f"q-{target}-{index}", "query": f"{target} {index}", "query_class": target, "status": "accepted"}
            for index in range(count)]


def test_split_fills_the_holdout_first_and_never_shares_a_row():
    rows = rows_for("paraphrase", 6) + [dict(rows_for("paraphrase", 1)[0], id="bad", status="contested")]
    holdout, dev = sealed.split(rows, {"paraphrase": 4}, {"paraphrase": 3}, SALT)
    assert len(holdout) == 4 and len(dev) == 2
    assert not {row["id"] for row in holdout} & {row["id"] for row in dev}
    assert "bad" not in {row["id"] for row in holdout + dev}


def test_split_excludes_rows_that_missed_their_class():
    rows = rows_for("paraphrase", 2) + [dict(rows_for("paraphrase", 1)[0], id="off", status="target_mismatch")]
    holdout, dev = sealed.split(rows, {"paraphrase": 3}, {"paraphrase": 0}, SALT)
    assert len(holdout) == 2 and not dev


def test_split_order_depends_on_the_salt_not_on_the_input_order():
    rows = rows_for("paraphrase", 8)
    first, _ = sealed.split(rows, {"paraphrase": 4}, {"paraphrase": 0}, SALT)
    second, _ = sealed.split(list(reversed(rows)), {"paraphrase": 4}, {"paraphrase": 0}, SALT)
    assert first == second


def test_a_pool_splits_in_half_without_sharing_an_id():
    result = sealed.split_ids([f"id-{index}" for index in range(10)], SALT)
    assert len(result["dev"]) == len(result["holdout"]) == 5
    assert not set(result["dev"]) & set(result["holdout"])
    assert result != sealed.split_ids([f"id-{index}" for index in range(10)], "another-salt")


def test_quotas_cover_every_class_and_stay_within_the_requested_size():
    total = {name: sealed.HOLDOUT_QUOTAS[name] + sealed.DEV_QUOTAS[name] for name in sealed.HOLDOUT_QUOTAS}
    assert sum(total.values()) == 160 and set(total) == set(labeling.QUERY_CLASSES)
    assert sealed.HOLDOUT_QUOTAS["paraphrase"] == 26 and sealed.HOLDOUT_QUOTAS["near_domain"] == 30
    assert all(sealed.GENERATOR_REQUESTS[name] > total[name] for name in total)


def test_consistency_reports_agreement_and_kappa():
    first = [label(id="1"), label(id="2"), label(id="3", answerability="not_answerable", primary_docs="")]
    second = [label(id="1"), label(id="2", answerability="not_answerable", primary_docs=""),
              label(id="3", answerability="not_answerable", primary_docs="")]
    result = sealed.consistency(first, second)
    assert result["answerability_agreement"] == pytest.approx(2 / 3, abs=1e-4)
    assert result["answerability_kappa"] == pytest.approx(0.4, abs=1e-4)
    assert result["not_inter_annotator_agreement"]


def test_summary_is_counts_only():
    rows = [dict(rows_for("paraphrase", 1)[0], query="SECRET QUESTION TEXT", answerability="answerable", notes="SECRET NOTE",
                 primary_docs=["RB-SECRET-001"], supporting_docs=[], class_disputed=False, expected_flag="none")]
    text = json.dumps(sealed.summary(rows, rows))
    assert "SECRET" not in text and "paraphrase" in text


def test_a_sealed_file_holds_exactly_the_rows_given(tmp_path):
    path = tmp_path / "rows.jsonl"
    sealed.write_rows(path, [{"id": "q-1", "query": "text"}])
    assert [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] == [{"id": "q-1", "query": "text"}]


def test_manifest_marks_the_set_as_provisional_and_ai_made(tmp_path):
    path = tmp_path / "eval.jsonl"
    path.write_text("{}\n", encoding="utf-8")
    manifest = sealed.build_manifest(path, path, {"rows": 1}, {"models": {}}, "2026-11-01T00:00:00Z")
    assert manifest["query_source"] == "ai-generated" and manifest["label_source"] == "ai-generated"
    assert manifest["independent_human_labels"] is False and manifest["evaluation_status"] == "provisional"
    assert manifest["sealed_sha256"] == sealed.labeling.file_sha256(path)
    assert "path" not in json.dumps(manifest).lower().replace("tmp_path", "")


# The checked-in freeze.

DEV_FILE = sealed.MANIFEST.parents[1] / "rag_v2" / "dev_v1.jsonl"


def frozen():
    return json.loads(sealed.MANIFEST.read_text(encoding="utf-8"))


def test_frozen_manifest_marks_the_set_provisional_and_unopened():
    data = frozen()
    assert data["evaluation_status"] == "provisional" and data["opened"] is False
    assert data["query_source"] == data["label_source"] == "ai-generated"
    assert data["independent_human_labels"] is False


def test_frozen_manifest_pins_the_files_on_disk():
    data = frozen()
    assert data["dev_sha256"] == labeling.file_sha256(DEV_FILE)
    assert data["pins"]["adoption_rules_sha256"] == labeling.file_sha256(sealed.ADOPTION_RULES)
    assert data["pins"]["cross_domain_split_sha256"] == labeling.file_sha256(sealed.CROSS_DOMAIN_SPLIT)
    assert data["pins"]["guide_sha256"] == labeling.file_sha256(labeling.CURRENT_GUIDE)
    assert data["pins"]["pilot_labels_sha256"] == labeling.file_sha256(labeling.PILOT_SHEET)
    assert data["pins"]["prompts_sha256"] == {path.name: labeling.file_sha256(path) for path in
                                              sorted((sealed.MANIFEST.parent / "prompts").glob("*.md"))}


def test_development_rows_are_valid_and_carry_no_contested_row():
    rows = [json.loads(line) for line in DEV_FILE.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == frozen()["counts"]["dev"]["chosen_rows"] == 57
    assert all(row["status"] not in ("contested", "target_mismatch") for row in rows)


def test_holdout_size_is_recorded_without_its_questions():
    data = frozen()
    assert data["counts"]["holdout"]["chosen_rows"] == 100
    assert "query" not in json.dumps(data["counts"]["holdout"]).replace("query_class", "")


def test_cross_domain_split_excludes_records_held_for_review():
    split = json.loads(sealed.CROSS_DOMAIN_SPLIT.read_text(encoding="utf-8"))
    manifest = json.loads((sealed.MANIFEST.parents[1] / "external" / "manifest.json").read_text(encoding="utf-8"))
    held = set(manifest["review_flags"]["ragbench_held_for_review"])
    assert not held & (set(split["dev"]) | set(split["holdout"]))
    assert not set(split["dev"]) & set(split["holdout"])
    assert len(split["dev"]) + len(split["holdout"]) == 525


def test_no_question_text_is_stored_in_the_cross_domain_split():
    split = json.loads(sealed.CROSS_DOMAIN_SPLIT.read_text(encoding="utf-8"))
    assert all(item.startswith("techqa_TRAIN_Q") for item in split["dev"] + split["holdout"])


def test_a_frozen_set_is_never_replaced(tmp_path):
    target = tmp_path / "manifest.json"
    sealed.write_manifest(target, {"a": 1})
    with pytest.raises(ValueError, match="already frozen"):
        sealed.write_manifest(target, {"a": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
