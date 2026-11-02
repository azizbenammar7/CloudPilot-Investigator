"""The development harness: statistics, label scoring, threshold choice, and no route to the sealed holdout."""
import json
from pathlib import Path

import pytest

from app.knowledge.corpus import load_corpus
from app.knowledge.engine import DEFAULT_MIN_COVERAGE
from app.knowledge.synonyms import Lexicon
from evaluation import neural_eval as neural

BACKEND = Path(__file__).resolve().parents[1]


def row(**overrides):
    base = {"id": "x", "source": "dev", "type": "paraphrase", "split": "dev", "query": "q", "relevant": ["A"],
            "supporting": [], "answerability": "answerable"}
    return base | overrides


def grid_row(threshold, recall, near=0.0, off=0.0):
    return {"threshold": threshold, "paraphrase_strict_recall": recall, "near_domain_false_acceptance": near,
            "off_topic_false_acceptance": off}


def test_wilson_matches_the_figures_in_the_adoption_rules():
    assert neural.wilson(12, 12)[0] == pytest.approx(0.757, abs=0.001)
    assert neural.wilson(0, 30)[1] == pytest.approx(0.114, abs=0.001)


def test_wilson_with_no_rows_reports_nothing():
    assert neural.wilson(0, 0) == (None, None)


@pytest.mark.parametrize("better, worse, expected", [(7, 0, 0.015625), (6, 0, 0.03125), (0, 7, 0.015625), (0, 0, 1.0), (5, 5, 1.0)])
def test_exact_mcnemar_by_hand(better, worse, expected):
    assert neural.mcnemar_exact(better, worse) == pytest.approx(expected)


def test_holm_needs_seven_clean_wins_across_three_comparisons():
    assert neural.holm({"C": neural.mcnemar_exact(7, 0), "D": 1.0, "B": 1.0})["C"] < 0.05
    assert neural.holm({"C": neural.mcnemar_exact(6, 0), "D": 1.0, "B": 1.0})["C"] > 0.05


def test_holm_is_monotonic_and_capped():
    assert neural.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == pytest.approx({"a": 0.03, "c": 0.06, "b": 0.06})
    assert neural.holm({"a": 0.9, "b": 0.8}) == {"a": 1.0, "b": 1.0}


def test_auc_counts_ties_as_half():
    assert neural.auc([0.9, 0.8], [0.1, 0.2]) == 1.0
    assert neural.auc([0.1], [0.9]) == 0.0
    assert neural.auc([0.5], [0.5]) == 0.5


def test_auc_without_both_groups_reports_nothing():
    assert neural.auc([], [0.5]) is None


def test_strict_hit_needs_every_primary_document_in_the_top_five():
    assert neural.strict_hit(["Z", "A"], ["A"])
    assert not neural.strict_hit(["1", "2", "3", "4", "5", "A"], ["A"])
    assert not neural.strict_hit(["A"], ["A", "B"])
    assert not neural.strict_hit(["A"], [])


def test_strict_recall_counts_only_primary_documents():
    assert neural.strict_recall(["A", "S"], row(relevant=["A", "B"], supporting=["S"])) == 0.5


def test_lenient_recall_shares_primary_and_supporting_documents():
    assert neural.lenient_recall(["A", "S"], row(relevant=["A", "B"], supporting=["S", "T"])) == 0.5


def test_lenient_recall_covers_partial_rows_with_no_primary_document():
    assert neural.lenient_recall(["S"], row(relevant=[], supporting=["S"], answerability="partial")) == 1.0


def test_a_not_answerable_row_is_falsely_accepted_by_any_document():
    negative = row(relevant=[], answerability="not_answerable")
    assert neural.false_acceptance(negative, ["A"]) and not neural.false_acceptance(negative, [])


def test_a_partial_row_is_falsely_accepted_only_outside_its_supporting_list():
    partial = row(relevant=[], supporting=["S"], answerability="partial")
    assert not neural.false_acceptance(partial, ["S"])
    assert neural.false_acceptance(partial, ["S", "Z"])


def test_an_answerable_row_is_never_a_false_acceptance():
    assert not neural.false_acceptance(row(), ["Z"])


def test_the_best_recall_within_both_limits_wins():
    grid = [grid_row(0.5, 0.9, near=0.2), grid_row(0.6, 0.8, near=0.1, off=0.05), grid_row(0.7, 0.5)]
    assert neural.select_threshold(grid)["threshold"] == 0.6


def test_ties_prefer_the_stricter_threshold():
    assert neural.select_threshold([grid_row(0.6, 0.8), grid_row(0.7, 0.8)])["threshold"] == 0.7


@pytest.mark.parametrize("cell", [grid_row(0.5, 0.9, near=0.11), grid_row(0.5, 0.9, off=0.06)], ids=["near", "off"])
def test_no_qualifying_threshold_selects_nothing(cell):
    assert neural.select_threshold([cell]) is None


def test_the_grid_is_the_declared_one():
    assert neural.THRESHOLDS[0] == 0.30 and neural.THRESHOLDS[-1] == 0.90 and len(neural.THRESHOLDS) == 61


class Semantic:
    def __init__(self):
        self.calls = 0

    def scores(self, query, candidates):
        self.calls += 1
        return {position: position / 10 for position in candidates}

    index = type("Index", (), {"chunks": range(10)})


ALL = tuple(range(10))


def test_cosine_gate_accepts_at_the_threshold():
    accepts = neural.CosineGate(Semantic(), 0.5).for_request("q", ALL, ALL)
    assert accepts(5, 0.0) and not accepts(4, 1.0)


def test_cosine_or_coverage_gate_accepts_either_signal():
    accepts = neural.CosineGate(Semantic(), 0.5, coverage=DEFAULT_MIN_COVERAGE).for_request("q", ALL, ALL)
    assert accepts(1, DEFAULT_MIN_COVERAGE) and accepts(6, 0.0) and not accepts(1, 0.1)


def test_cosine_gate_scores_a_query_once():
    semantic = Semantic()
    accepts = neural.CosineGate(semantic, 0.5).for_request("q", ALL, ALL)
    accepts(1, 0.0), accepts(2, 0.0)
    assert semantic.calls == 1


def test_query_memo_encodes_each_text_once_until_cleared():
    class Provider:
        identity, dimension, calls = {}, 1, 0

        def encode_query(self, text):
            Provider.calls += 1
            return [1.0]
    memo = neural.QueryMemo(Provider())
    memo.encode_query("q"), memo.encode_query("q")
    assert Provider.calls == 1
    memo.clear()
    memo.encode_query("q")
    assert Provider.calls == 2


def test_random_baseline_repeats_for_a_seed_and_varies_between_seeds():
    first = neural.RandomRetriever(None, 1).rank((), "q", range(50))
    assert first == neural.RandomRetriever(None, 1).rank((), "q", range(50))
    assert first != neural.RandomRetriever(None, 2).rank((), "q", range(50))
    assert sorted(position for position, _ in first) == list(range(50))


def test_only_the_pinned_development_file_loads(tmp_path):
    copy = tmp_path / "dev.jsonl"
    copy.write_bytes(neural.DEV_FILE.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="pinned"):
        neural.load_dev_rows(copy)


def test_development_rows_take_the_common_shape():
    rows = neural.load_dev_rows()
    assert len(rows) == 57 and {item["source"] for item in rows} == {"dev_v1"}
    assert all(set(item) == set(row()) for item in rows)


def test_pilot_rows_take_the_common_shape_and_keep_their_labels():
    rows = neural.load_pilot_rows()
    assert len(rows) == 30 and all(set(item) == set(row()) for item in rows)
    assert all(item["answerability"] != "answerable" or item["relevant"] for item in rows)


def test_regression_rows_are_the_dev_split_without_the_hostile_corpus():
    rows = neural.load_regression_rows()
    assert len(rows) == 44 and not any(item["type"] == "malicious" for item in rows)
    assert sum(item["type"] == "near_domain" for item in rows) == 4
    assert sum(item["type"] == "out_of_domain" for item in rows) == 4
    assert all(item["answerability"] == "not_answerable" for item in rows if item["type"] in ("near_domain", "out_of_domain"))


def test_the_tuning_pool_has_the_declared_class_sizes():
    rows = neural.tuning_rows()
    counts = {name: sum(item["type"] == name for item in rows) for name in ("paraphrase", "near_domain", "out_of_domain")}
    assert counts == {"paraphrase": 31, "near_domain": 19, "out_of_domain": 15}
    assert len({item["id"] for item in rows}) == len(rows)


def test_cross_domain_text_must_be_exactly_the_development_ids(tmp_path):
    ids = json.loads(neural.sealed.CROSS_DOMAIN_SPLIT.read_text(encoding="utf-8"))["dev"]
    path = tmp_path / "text.json"
    path.write_text(json.dumps({name: "question" for name in ids}), encoding="utf-8")
    assert len(neural.load_cross_domain_rows(path)) == 262
    path.write_text(json.dumps({name: "question" for name in ids[:-1]}), encoding="utf-8")
    with pytest.raises(ValueError, match="development ids"):
        neural.load_cross_domain_rows(path)


def test_nothing_in_the_harness_can_reach_the_sealed_holdout():
    for path in (BACKEND / "evaluation" / "neural_eval.py", BACKEND.parent / "scripts" / "neural_eval.py"):
        source = path.read_text(encoding="utf-8")
        assert "holdout.jsonl" not in source and "CloudPilot-sealed" not in source and '["holdout"]' not in source


class Stub:
    """Each chunk has its own axis, and queries miss them all unless a test says otherwise."""
    identity = {"model": "stub"}

    def __init__(self, count):
        self.dimension = count

    def _axis(self, position):
        return tuple(1.0 if item == position else 0.0 for item in range(self.dimension))

    def encode_documents(self, texts):
        return [self._axis(position) for position in range(len(texts))]

    def encode_query(self, text):
        return self._axis(0)


def test_every_strategy_runs_on_a_real_engine_with_the_gate_off(tmp_path):
    books = load_corpus()
    count = neural.chunk_count(books)
    engines = neural.engines(books, Stub(count), tmp_path)
    assert set(engines.engine.strategies) >= {"bm25", "semantic", "hybrid_semantic"}
    assert engines.engine.retrieve("dns failure", strategy="semantic").status == "ok"


def test_setting_a_threshold_changes_what_a_strategy_returns(tmp_path):
    books = load_corpus()
    engines = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path)
    engines.use(neural.Rule("C", "semantic", None), 1.0)
    assert engines.engine.retrieve("dns failure", strategy="semantic").status == "ok"
    engines.use(neural.Rule("C", "semantic", None), 1.5)
    assert engines.engine.retrieve("dns failure", strategy="semantic").status == "no_relevant_document"


def record(ranked, status="ok"):
    return {"ranked": ranked, "status": status, "citations": len(ranked), "invalid_citations": 0, "dropped_results": 0}


def test_scoring_reports_precision_at_every_depth():
    scored = neural.score([row(relevant=["A"])], [record(["Z", "A"])])[0]
    assert scored["precision"] == pytest.approx({1: 0.0, 3: 1 / 3, 5: 0.2})


def test_scoring_has_no_precision_for_a_row_with_no_primary_document():
    assert neural.score([row(relevant=[], answerability="not_answerable")], [record([])])[0]["precision"] is None


def test_returned_precision_counts_supporting_documents_and_ignores_empty_answers():
    assert neural.returned_precision(["A", "S", "Z", "Y"], row(relevant=["A"], supporting=["S"])) == 0.5
    assert neural.returned_precision([], row()) is None


def test_class_summary_includes_precision():
    summary = neural.class_summary(neural.score([row(relevant=["A"])], [record(["A"])]))
    assert summary["paraphrase"]["precision_at_1"] == 1.0 and summary["paraphrase"]["precision_at_5"] == 0.2


def rows_and_records():
    rows = [row(id="p1"), row(id="p2"), row(id="n1", type="near_domain", relevant=[], answerability="not_answerable"),
            row(id="n2", type="near_domain", relevant=[], answerability="not_answerable"),
            row(id="o1", type="out_of_domain", relevant=[], answerability="not_answerable")]
    return rows, [record(["A"]), record([], "no_relevant_document"), record(["A"]), record([], "no_relevant_document"),
                  record([], "no_relevant_document")]


def test_pooled_summary_separates_ranking_from_refusal():
    rows, records = rows_and_records()
    summary = neural.pooled(neural.score(rows, records))
    assert summary["answerable_rows"] == 2 and summary["recall_at_1"] == 0.5 and summary["mrr"] == 0.5
    assert summary["paraphrase_hits_at_5"] == 1 and summary["paraphrase_rows"] == 2
    assert summary["near_domain_false_acceptances"] == 1 and summary["near_domain_rows"] == 2
    assert summary["off_topic_false_acceptances"] == 0 and summary["off_topic_rows"] == 1
    assert summary["negative_abstention_rate"] == pytest.approx(2 / 3, abs=1e-3)
    assert summary["empty_on_answerable"] == 1


class Agreement:
    """Two chunks of doc A rank first for BGE. BM25 picks whichever document a test names."""
    index = type("Index", (), {"chunks": [type("Chunk", (), {"doc_id": doc}) for doc in ("A", "A", "B")]})

    def __init__(self, lexical_first):
        self.lexical_first, self.calls = lexical_first, 0

    def scores(self, query, candidates):
        self.calls += 1
        return {position: (0.8, 0.5, 0.6)[position] for position in candidates}

    def rank(self, tokens, query, candidates):
        return [(self.lexical_first, 1.0)] if self.lexical_first is not None else []


THREE = (0, 1, 2)


def agreement(both, threshold, eligible=THREE):
    return neural.AgreementGate(both, both, threshold).for_request("q", THREE, eligible)


def test_agreement_gate_passes_when_both_retrievers_pick_the_same_document():
    accepts = agreement(Agreement(1), 0.55)
    assert accepts(0, 0.0) and accepts(2, 0.0)


def test_agreement_gate_still_applies_cosine_to_each_chunk():
    assert not agreement(Agreement(0), 0.55)(1, 0.0)


def test_agreement_gate_refuses_when_the_documents_differ():
    assert not agreement(Agreement(2), 0.1)(0, 1.0)


def test_agreement_gate_refuses_when_bm25_finds_nothing():
    assert not agreement(Agreement(None), 0.1)(0, 1.0)


def test_an_ineligible_chunk_gets_no_vote_on_the_best_document():
    """Chunk 0 scores highest, but policy cannot return it, so chunk 2 is BGE's real best and BM25 must match that."""
    assert not agreement(Agreement(1), 0.1, eligible=(1, 2))(1, 0.0)
    assert agreement(Agreement(2), 0.1, eligible=(1, 2))(2, 0.0)


def test_agreement_gate_refuses_when_policy_leaves_no_chunk():
    assert not agreement(Agreement(1), 0.1, eligible=())(0, 1.0)


def test_agreement_gate_decides_once_per_question():
    both = Agreement(0)
    accepts = agreement(both, 0.1)
    accepts(0, 0.0), accepts(1, 0.0)
    assert both.calls == 1


def cv_rows(hits):
    """Ten paraphrases and ten of each refusal class. `hits` rows hit, and every refusal row is refused."""
    rows = [{"id": f"p{i}", "type": "paraphrase", "hit": i < hits, "answerability": "answerable", "false_acceptance": False}
            for i in range(10)]
    for name in ("near_domain", "out_of_domain"):
        rows += [{"id": f"{name}{i}", "type": name, "hit": False, "answerability": "not_answerable", "false_acceptance": False}
                 for i in range(10)]
    return rows


def test_cross_validation_scores_each_row_once_with_a_threshold_from_the_other_folds():
    result = neural.cross_validate({0.5: cv_rows(4), 0.6: cv_rows(2)}, folds=5)
    assert result["paraphrase_hits"] == 4 and result["paraphrase_rows"] == 10
    assert result["near_domain_false_acceptances"] == 0 and result["folds"] == 5


def test_cross_validation_refuses_everything_in_a_fold_with_no_qualifying_threshold():
    rows = cv_rows(5)
    for item in rows:
        item["false_acceptance"] = item["type"] == "near_domain"
    assert neural.cross_validate({0.5: rows}, folds=5)["paraphrase_hits"] == 0


LEXICON = Lexicon.from_entries([
    {"id": "S1", "phrase": "RAM", "expansions": ["memory"], "categories": ["memory-pressure"], "evidence": ["only"]}])


def test_engines_offer_the_synonym_strategy(tmp_path):
    books = load_corpus()
    built = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path, lexicon=LEXICON)
    built.use_synonyms(0.0)
    assert built.engine.retrieve("ram", strategy="bm25_synonyms").status == "ok"


def test_the_coverage_gate_refuses_what_the_synonym_gate_accepts(tmp_path):
    books = load_corpus()
    built = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path, lexicon=LEXICON)
    built.use_synonyms(0.35)
    assert built.engine.retrieve("ram", strategy="bm25_synonyms").status == "ok"
    built.use_coverage(0.35)
    assert built.engine.retrieve("ram", strategy="bm25_synonyms").status == "no_relevant_document"


def test_the_jackknife_removes_a_rows_own_entry(tmp_path):
    books = load_corpus()
    built = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path, lexicon=LEXICON)
    rows = [row(id="only", query="ram", relevant=["RB-MEM-OOM-001"]), row(id="other", query="ram", relevant=["RB-MEM-OOM-001"])]
    assert neural.jackknife_hits(built, rows, 0.35) == {"rows": 2, "hits": 1}
    assert built.engine.strategies["bm25_synonyms"].lexicon is LEXICON
    assert built.engine.gate.lexicon is LEXICON and built.hostile.gate.lexicon is LEXICON


def test_switching_lexicon_reaches_both_corpora_and_the_gate(tmp_path):
    books = load_corpus()
    built = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path, lexicon=LEXICON)
    other = Lexicon([])
    built.use_lexicon(other)
    built.use_synonyms(0.35)
    assert built.lexicon is other and built.engine.strategies["bm25_synonyms"].lexicon is other
    assert built.hostile.strategies["bm25_synonyms"].lexicon is other and built.engine.gate.lexicon is other
    assert built.engine.retrieve("ram", strategy="bm25_synonyms").status == "no_relevant_document"


def test_the_threshold_comparison_measures_every_threshold_on_the_same_rows(tmp_path):
    books = load_corpus()
    built = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path, lexicon=LEXICON)
    rows = [row(id="only", query="ram", relevant=["RB-MEM-OOM-001"]),
            row(id="n", type="near_domain", query="sourdough", relevant=[], answerability="not_answerable")]
    built.use_coverage(DEFAULT_MIN_COVERAGE)
    baseline = neural._run(built, rows, "bm25")
    report = neural.threshold_comparison(built, rows, [], baseline, (0.35, 0.49))
    assert set(report) == {"0.35", "0.49"}
    entry = report["0.35"]
    assert entry["end_to_end"]["paraphrase_hits_at_5"] == 1 and entry["jackknife"] == {"rows": 1, "hits": 0}
    assert entry["paired_with_A"]["paraphrase"]["better"] == 1 and "conflicts_surfaced" in entry["safety"]


def test_the_benchmark_reports_all_six_strategies_on_the_same_rows(tmp_path):
    books = load_corpus()
    built = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path, lexicon=LEXICON)
    rows = [row(query="dns resolution failures", relevant=["RB-DNS-RESOLVE-001"]),
            row(id="n", type="near_domain", query="sourdough", relevant=[], answerability="not_answerable")]
    table = neural.benchmark(built, rows, [], {"C": (neural.RULES[0], 0.5), "D": (neural.RULES[1], 0.5)}, seeds=2)
    assert set(table["ranking_gate_off"]) == {"A_E_bm25", "B_synonyms", "C_semantic", "D_hybrid", "F_random"}
    assert set(table["end_to_end"]) == {"A_bm25_coverage", "B_synonyms", "C_semantic", "D_hybrid", "E_gate_off"}
    assert all(item["rows"] == 2 for item in table["end_to_end"].values())
    assert table["ranking_gate_off"]["F_random"]["answerable_rows"] == 1


def selected_rule(recall, near=0.0, off=0.0):
    return {"selected": grid_row(0.7, recall, near, off)}


def test_the_best_rule_prefers_recall_then_fewer_false_acceptances():
    rules = {rule.name: selected_rule(0.1, near=0.05) for rule in neural.RULES}
    rules["C_agreement"] = selected_rule(0.1)
    assert neural._best(rules, "semantic")[0].name == "C_agreement"
    rules["C_cosine"] = selected_rule(0.2, near=0.05)
    assert neural._best(rules, "semantic")[0].name == "C_cosine"


def test_a_changed_cross_domain_split_is_refused(tmp_path, monkeypatch):
    document = json.loads(neural.sealed.CROSS_DOMAIN_SPLIT.read_text(encoding="utf-8"))
    swapped = tmp_path / "split.json"
    swapped.write_text(json.dumps(document | {"dev": document["holdout"], "holdout": document["dev"]}), encoding="utf-8")
    monkeypatch.setattr(neural.sealed, "CROSS_DOMAIN_SPLIT", swapped)
    with pytest.raises(ValueError, match="pinned"):
        neural.load_cross_domain_rows(tmp_path / "unused.json")


def test_the_report_cannot_be_mistaken_for_a_performance_claim(tmp_path):
    books = load_corpus()
    built = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path)
    label = neural.provenance(built)
    assert label["evaluation_status"] == "development_only" and label["performance_claim"] is False
    assert label["holdout_used"] is False and label["holdout_status"] == "potentially_contaminated"
    assert label["independent_human_labels"] is False and label["label_source"] == "ai-generated"
    assert label["model"] == {"model": "stub"} and label["lexicon"]["version"] == "sre-synonyms-v2"
    assert label["lexicon"]["owner_approved"] == 6 and label["lexicon"]["conditional_unconfirmed"] == 10
    assert label["dev_sha256"] and label["lexicon"]["sha256"]


def test_a_report_refuses_a_corpus_other_than_the_frozen_one(tmp_path, monkeypatch):
    books = load_corpus()
    built = neural.engines(books, Stub(neural.chunk_count(books)), tmp_path)
    monkeypatch.setattr(neural, "corpus_fingerprint", lambda _: "changed")
    with pytest.raises(ValueError, match="corpus"):
        neural.provenance(built)


def test_abstention_counts_only_rows_that_should_be_refused():
    partial = row(id="q", type="near_domain", relevant=[], supporting=["S"], answerability="partial")
    negative = row(id="r", type="near_domain", relevant=[], answerability="not_answerable")
    summary = neural.pooled(neural.score([partial, negative], [record(["S"]), record([], "no_relevant_document")]))
    assert summary["negative_abstention_rate"] == 1.0 and summary["abstention_rows"] == 1


def test_the_best_rule_survives_when_no_rule_qualifies():
    rules = {rule.name: {"selected": None} for rule in neural.RULES}
    rule, threshold = neural._best(rules, "semantic")
    assert rule.strategy == "semantic" and threshold == neural.THRESHOLDS[-1]


def test_every_neural_rule_names_a_neural_strategy():
    assert {rule.strategy for rule in neural.RULES} == {"semantic", "hybrid_semantic"}
    assert sum(rule.agreement for rule in neural.RULES) == 2
