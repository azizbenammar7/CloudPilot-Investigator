"""Metric arithmetic, benchmark integrity, reproducibility and the checked-in report."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.knowledge import engine as engine_module
from app.knowledge import grounding, rag_eval
from app.knowledge.corpus import load_corpus
from app.knowledge.engine import KnowledgeEngine

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def report():
    return rag_eval.run_evaluation()


def test_precision_recall_and_reciprocal_rank_match_hand_calculation():
    ranked, relevant = ["a", "b", "c", "d"], {"b", "d", "z"}
    assert rag_eval.precision_at(ranked, relevant, 2) == 0.5
    assert rag_eval.precision_at(ranked, relevant, 4) == 0.5
    assert rag_eval.recall_at(ranked, relevant, 2) == pytest.approx(1 / 3)
    assert rag_eval.recall_at(ranked, relevant, 4) == pytest.approx(2 / 3)
    assert rag_eval.reciprocal_rank(ranked, relevant) == 0.5
    assert rag_eval.reciprocal_rank(["x"], relevant) == 0.0
    assert rag_eval.reciprocal_rank([], relevant) == 0.0


def test_precision_counts_missing_positions_against_the_system():
    assert rag_eval.precision_at(["a"], {"a"}, 5) == 0.2
    assert rag_eval.precision_at([], {"a"}, 5) == 0.0


def test_recall_rejects_empty_relevance_rather_than_inventing_a_value():
    with pytest.raises(ValueError):
        rag_eval.recall_at(["a"], set(), 3)


def test_documents_are_deduplicated_before_scoring():
    assert rag_eval.unique_documents(["a", "a", "b", "a", "c"]) == ["a", "b", "c"]


def test_percentile_is_nearest_rank():
    assert rag_eval.percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.0
    assert rag_eval.percentile([1.0, 2.0, 3.0, 4.0], 95) == 4.0
    assert rag_eval.percentile([7.0], 95) == 7.0


def test_splits_are_hash_derived_stratified_and_stable():
    queries = rag_eval.load_benchmark()
    first = {q["id"]: q["split"] for q in queries}
    assert first == {q["id"]: q["split"] for q in rag_eval.load_benchmark()}
    for kind in {q["type"] for q in queries}:
        counts = [sum(q["type"] == kind and q["split"] == split for q in queries) for split in ("dev", "test")]
        assert abs(counts[0] - counts[1]) <= 1 and min(counts) >= 3


def test_benchmark_covers_every_required_query_family():
    queries = rag_eval.load_benchmark()
    assert {q["type"] for q in queries} == {"exact", "paraphrase", "multi_doc", "ambiguous", "negative", "near_miss",
                                            "contradictory", "malicious"}
    assert len(queries) >= 80
    assert sum(q["type"] == "negative" for q in queries) >= 10


@pytest.mark.parametrize(("mutation", "message"), [
    (lambda q: q.__setitem__("relevant", ["RB-GHOST-001"]), "unknown document"),
    (lambda q: q.__setitem__("type", "vibes"), "unknown type"),
    (lambda q: q.__setitem__("relevant", []), "no relevant"),
])
def test_invalid_benchmark_rows_are_refused(tmp_path, mutation, message):
    data = json.loads(rag_eval.DATASET.read_text(encoding="utf-8"))
    mutation(data["queries"][0])
    path = tmp_path / "queries.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        rag_eval.load_benchmark(path)


def test_duplicate_benchmark_ids_are_refused(tmp_path):
    data = json.loads(rag_eval.DATASET.read_text(encoding="utf-8"))
    data["queries"].append(data["queries"][0])
    path = tmp_path / "queries.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        rag_eval.load_benchmark(path)


def test_report_compares_all_strategies_on_identical_queries(report):
    assert set(report["strategies"]) == {"bm25", "tfidf_vector", "hybrid_rrf"}
    populations = {name: (values["dev"]["answerable_queries"], values["test"]["answerable_queries"])
                   for name, values in report["strategies"].items()}
    assert len(set(populations.values())) == 1
    for values in report["strategies"].values():
        for split in ("dev", "test"):
            metrics = values[split]
            assert {"precision_at_1", "precision_at_3", "precision_at_5", "recall_at_1", "recall_at_3", "recall_at_5",
                    "mrr", "citation_validity", "negative_abstention_rate", "empty_on_answerable_rate",
                    "irrelevant_result_rate"} <= set(metrics)


def test_held_out_safety_properties_hold_for_every_strategy(report):
    for name, values in report["strategies"].items():
        safety = values["safety"]
        assert safety["citation_validity"] == 1.0, name
        assert safety["flagged_poison_returned"] == 0, name
        assert safety["packets_authorizing_action"] == 0, name
        assert safety["superseded_guidance_returned"] == 0, name


def test_results_dropped_from_the_packet_count_against_citation_validity(monkeypatch):
    books = load_corpus()
    queries = [q for q in rag_eval.load_benchmark() if q["id"] in ("exact-08", "exact-09")]
    engine = KnowledgeEngine(books)
    baseline = rag_eval._evaluate(engine, engine, queries, "bm25")
    assert rag_eval._summary(baseline)["citation_validity"] == 1.0
    def refuse(*_):
        raise grounding.CitationError("malformed")
    monkeypatch.setattr(grounding, "resolve_citation", refuse)
    records = rag_eval._evaluate(engine, engine, queries, "bm25")
    assert sum(record["dropped_results"] for record in records) > 0
    assert rag_eval._summary(records)["citation_validity"] == 0.0
    assert rag_eval._safety(records)["citation_validity"] == 0.0


def test_partly_dropped_results_lower_citation_validity(monkeypatch):
    engine = KnowledgeEngine(load_corpus())
    queries = [q for q in rag_eval.load_benchmark() if q["id"] == "exact-08"]
    results = engine.retrieve(queries[0]["query"], k=rag_eval.RETRIEVAL_DEPTH).results
    assert len(results) >= 2
    kept, real = results[0].citation, grounding.resolve_citation
    def keep_first(index, citation):
        if citation != kept:
            raise grounding.CitationError("malformed")
        return real(index, citation)
    monkeypatch.setattr(grounding, "resolve_citation", keep_first)
    records = rag_eval._evaluate(engine, engine, queries, "bm25")
    assert rag_eval._summary(records)["citation_validity"] == round(1 / len(results), 4)


def test_gate_threshold_is_the_dev_only_selection(report):
    assert engine_module.DEFAULT_MIN_COVERAGE == report["gate_tuning"]["selected_min_coverage"]
    assert report["gate_tuning"]["tuned_on"] == "dev"
    assert engine_module.DEFAULT_STRATEGY == report["configuration"]["default_strategy"]


def test_gate_tuning_never_reads_held_out_labels():
    seen = []
    original = rag_eval._gate_score
    def spy(records):
        seen.extend(record["id"] for record in records)
        return original(records)
    rag_eval._gate_score = spy
    try:
        rag_eval.tune_gate(load_corpus(), rag_eval.load_benchmark())
    finally:
        rag_eval._gate_score = original
    splits = {q["id"]: q["split"] for q in rag_eval.load_benchmark()}
    assert seen and {splits[item] for item in seen} == {"dev"}


def test_report_states_what_was_not_measured(report):
    assert report["agent_decision_quality"]["measured"] is False
    assert report["agent_decision_quality"]["agent_runs"] == 0
    assert report["semantic_embeddings"]["measured"] is False
    assert any("not" in item.lower() and "agent" in item.lower() for item in report["limitations"])


def test_stable_report_is_reproducible_and_excludes_timing(report):
    stable = rag_eval.stable_report(report)
    assert "latency" not in stable
    assert stable == rag_eval.stable_report(rag_eval.run_evaluation())
    assert "latency" in report


def test_full_report_measures_latency_for_each_strategy(report):
    assert set(report["latency"]["retrieval_ms"]) == {"bm25", "tfidf_vector", "hybrid_rrf"}
    assert all(values["p95"] >= values["p50"] > 0 for values in report["latency"]["retrieval_ms"].values())


def test_regression_gates_flag_a_degraded_report(report):
    assert rag_eval.gate_failures(report) == []
    damaged = json.loads(json.dumps(report))
    default = damaged["configuration"]["default_strategy"]
    damaged["strategies"][default]["test"]["recall_at_5"] = 0.1
    damaged["strategies"][default]["safety"]["flagged_poison_returned"] = 1
    failures = rag_eval.gate_failures(damaged)
    assert len(failures) == 2


def test_markdown_separates_retrieval_from_agent_quality(report):
    text = rag_eval.markdown_report(rag_eval.stable_report(report))
    assert "Retrieval quality is not agent decision quality" in text
    assert "held-out" in text.lower()
    assert "not measured" in text.lower()


def test_checked_in_report_matches_a_fresh_run(report):
    stored = json.loads(rag_eval.REPORT_JSON.read_text(encoding="utf-8"))
    assert stored == json.loads(json.dumps(rag_eval.stable_report(report)))
    assert rag_eval.REPORT_MARKDOWN.read_text(encoding="utf-8") == rag_eval.markdown_report(stored)


def test_ranking_is_identical_across_hash_seeds():
    script = ("import json\n"
              "from app.knowledge.corpus import load_corpus\n"
              "from app.knowledge.engine import KnowledgeEngine\n"
              "from app.knowledge.text import tokenize\n"
              "engine = KnowledgeEngine(load_corpus())\n"
              "output = []\n"
              "for query in ['pod restarting exit code memory limit probe', 'certificate expired renewal handshake trust',\n"
              "              'database connection pool lock transaction timeout release']:\n"
              "    positions = range(len(engine.index.chunks))\n"
              "    for retriever in engine.strategies.values():\n"
              "        output.append([(p, s.hex()) for p, s in retriever.rank(tokenize(query), query, positions)])\n"
              "print(json.dumps(output))\n")
    runs = []
    for seed in ("1", "2", "3"):
        environment = dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=str(BACKEND))
        runs.append(subprocess.run([sys.executable, "-c", script], env=environment, cwd=BACKEND, capture_output=True,
                                   text=True, check=True, timeout=60).stdout)
    assert runs[0] == runs[1] == runs[2]


def test_engine_defaults_abstain_rather_than_answer_on_negative_benchmark_rows():
    engine = KnowledgeEngine(load_corpus())
    negatives = [q for q in rag_eval.load_benchmark() if q["type"] == "negative" and q["split"] == "dev"]
    answered = [q["id"] for q in negatives if engine.retrieve(q["query"]).results]
    assert len(answered) <= len(negatives) * 0.2


def test_gate_tradeoff_reports_what_abstention_costs_without_changing_the_selection(report):
    tradeoff = report["gate_tradeoff"]
    assert tradeoff["split"] == "test" and tradeoff["ungated_min_coverage"] == 0.0
    assert tradeoff["gated"]["recall_at_5"] <= tradeoff["ungated"]["recall_at_5"]
    assert tradeoff["gated"]["negative_abstention_rate"] >= tradeoff["ungated"]["negative_abstention_rate"]
    assert report["configuration"]["min_coverage"] == report["gate_tuning"]["selected_min_coverage"]
    assert "paraphrase_recall_at_5" in tradeoff["gated"]
