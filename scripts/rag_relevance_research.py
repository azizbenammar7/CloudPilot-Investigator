#!/usr/bin/env python3
"""Reproduce fixed RAG candidates on previously seen development rows only.

The sealed holdout and reserved trajectory fixtures are not inputs to this script.
Output is explicit so historical reports cannot be overwritten by a default path.
"""
from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.knowledge import rag_eval  # noqa: E402
from app.knowledge.corpus import load_corpus  # noqa: E402
from app.knowledge.engine import CoverageGate, KnowledgeEngine  # noqa: E402
from app.knowledge.synonyms import Lexicon, SynonymCoverageGate, SynonymRetriever  # noqa: E402
from evaluation import neural_eval as research  # noqa: E402


def _engines(books, hostile_books, lexicon: Lexicon | None, minimum: float):
    def build(corpus):
        engine = KnowledgeEngine(corpus, min_coverage=minimum)
        if lexicon is not None:
            engine.strategies["bm25_synonyms"] = SynonymRetriever(engine.index, lexicon)
            engine.gate = SynonymCoverageGate(engine.index, lexicon, minimum)
        return engine
    return build(books), build(hostile_books)


def _run(engine, hostile, rows, strategy):
    return research.score(rows, rag_eval._evaluate(engine, hostile, rows, strategy))


def _metrics(engine, hostile, rows, cross, strategy):
    scored = _run(engine, hostile, rows, strategy)
    summary = research.pooled(scored)
    answerable = [item for item in scored if item["strict"] is not None]
    summary["recall_denominator_queries"] = len(answerable)
    for depth in rag_eval.K_VALUES:
        summary[f"recall_numerator_at_{depth}"] = round(sum(item["strict"][depth] for item in answerable), 4)
    summary["mrr_numerator"] = round(sum(item["reciprocal"] for item in answerable), 4)
    if cross:
        cross_scored = _run(engine, hostile, cross, strategy)
        summary.update(cross_domain_rows=len(cross_scored),
                       cross_domain_false_acceptances=sum(item["false_acceptance"] for item in cross_scored))
    else:
        summary.update(cross_domain_rows=0, cross_domain_false_acceptances=None)
    summary["citation_validity"] = research.citations(scored)
    summary["valid_citations"] = sum(item["citations"] - item["invalid_citations"] for item in scored)
    summary["citation_slots"] = sum(item["citations"] + item["dropped_results"] for item in scored)
    return summary, scored


def _leave_one_example_out(books, hostile_books, rows, lexicon, minimum):
    paraphrases = [row for row in rows if row["type"] == "paraphrase"]
    hits = 0
    for row in paraphrases:
        engine, hostile = _engines(books, hostile_books, lexicon.without_row(row["id"]), minimum)
        hits += _run(engine, hostile, [row], "bm25_synonyms")[0]["hit"]
    return {"hits": hits, "rows": len(paraphrases)}


def _leave_one_primary_document_out(books, hostile_books, rows, lexicon, minimum):
    """Remove every rule citing a paraphrase row for the document being scored."""
    paraphrases = [row for row in rows if row["type"] == "paraphrase"]
    groups = {}
    for row in paraphrases:
        for doc_id in row["relevant"]:
            groups.setdefault(doc_id, []).append(row)
    hits = 0
    for group in groups.values():
        ids = {row["id"] for row in group}
        reduced = lexicon._with(entry for entry in lexicon.entries if not ids.intersection(entry.evidence))
        engine, hostile = _engines(books, hostile_books, reduced, minimum)
        hits += sum(item["hit"] for item in _run(engine, hostile, group, "bm25_synonyms"))
    return {"hits": hits, "rows": len(paraphrases), "groups": len(groups)}


def _rss_mb(max_rss: int, platform: str) -> float:
    """Interpret resource.ru_maxrss units on the two supported CI/local OS families."""
    return max_rss / (1024 ** (2 if platform == "darwin" else 1))


def _latency(engine, strategy, rows, clear=lambda: None):
    queries = [row["query"] for row in rows]
    clear()
    started = time.perf_counter()
    engine.retrieve(queries[0], strategy=strategy, k=10)
    cold = (time.perf_counter() - started) * 1000
    samples = []
    for _ in range(3):
        for query in queries:
            clear()
            started = time.perf_counter()
            engine.retrieve(query, strategy=strategy, k=10)
            samples.append((time.perf_counter() - started) * 1000)
    # macOS reports ru_maxrss in bytes; Linux reports KiB.
    rss_megabytes = _rss_mb(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, sys.platform)
    return {"first_request_ms": round(cold, 3), "warm_p50_ms": round(rag_eval.percentile(samples, 50), 3),
            "warm_p95_ms": round(rag_eval.percentile(samples, 95), 3), "warm_samples": len(samples),
            "process_peak_rss_mb": round(rss_megabytes, 1)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cross-domain", type=Path, help="existing development-only cross-domain text cache")
    parser.add_argument("--model-dir", type=Path, help="already pinned BGE files; never downloaded")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(ROOT):
        parser.error("output must be a scratch path outside the repository")

    rows = research.tuning_rows()  # 57 + 30 + 44; never regression test rows.
    cross = research.load_cross_domain_rows(args.cross_domain) if args.cross_domain else []
    books = load_corpus()
    hostile_books = load_corpus(extra_dirs=(rag_eval.ADVERSARIAL_DIR,))
    lexicon = Lexicon.load()
    candidates = {}
    scored = {}
    started = time.perf_counter()
    for name, selected_lexicon, minimum, strategy in (
        ("A_bm25_coverage", None, 0.35, "bm25"),
        ("B_approved_six", lexicon.owner_approved(), 0.35, "bm25_synonyms"),
        ("C_conditional_v2", lexicon, 0.35, "bm25_synonyms"),
        ("A_bm25_gate_off", None, 0.0, "bm25"),
        ("B_approved_gate_off", lexicon.owner_approved(), 0.0, "bm25_synonyms"),
        ("C_conditional_gate_off", lexicon, 0.0, "bm25_synonyms"),
    ):
        engine, hostile = _engines(books, hostile_books, selected_lexicon, minimum)
        metrics, scored[name] = _metrics(engine, hostile, rows, cross if minimum else [], strategy)
        candidates[name] = {"metrics": metrics, "safety_regression": research.safety(_SafetyPair(engine, hostile), strategy),
            "latency": _latency(engine, strategy, rows) if minimum else None}
    for name, selected in (("B_approved_six", lexicon.owner_approved()), ("C_conditional_v2", lexicon)):
        candidates[name]["leave_one_supporting_example_out"] = _leave_one_example_out(
            books, hostile_books, rows, selected, 0.35)
        candidates[name]["leave_one_primary_document_out"] = _leave_one_primary_document_out(
            books, hostile_books, rows, selected, 0.35)
        candidates[name]["paired_paraphrases_vs_A"] = research.paired(scored["A_bm25_coverage"], scored[name], "paraphrase")

    if args.model_dir:
        from evaluation.onnx_provider import OnnxProvider
        from evaluation.vector_cache import vectors_for
        model_started = time.perf_counter()
        provider = research.QueryMemo(OnnxProvider(args.model_dir))
        model_load_seconds = round(time.perf_counter() - model_started, 3)
        def neural_engine(corpus):
            engine = KnowledgeEngine(corpus)
            index = engine.index
            from app.knowledge.retrievers import BM25Retriever, HybridRetriever, SemanticRetriever
            semantic = SemanticRetriever(index, provider, vectors_for(index, provider, args.output.parent / "rag-vectors"))
            engine.strategies["semantic"] = semantic
            engine.strategies["hybrid_semantic"] = HybridRetriever(index, (BM25Retriever(index), semantic))
            return engine, semantic
        engine, semantic = neural_engine(books)
        hostile, hostile_semantic = neural_engine(hostile_books)
        for name, strategy, rule in (("D_bge_agreement", "semantic", True),
                                     ("E_hybrid_agreement", "hybrid_semantic", True),
                                     ("D_bge_gate_off", "semantic", False),
                                     ("E_hybrid_gate_off", "hybrid_semantic", False)):
            if rule:
                engine.gate = research.AgreementGate(semantic, engine.strategies["bm25"], 0.74)
                hostile.gate = research.AgreementGate(hostile_semantic, hostile.strategies["bm25"], 0.74)
            else:
                engine.gate = hostile.gate = CoverageGate(0.0)
            metrics, scored[name] = _metrics(engine, hostile, rows, cross if rule else [], strategy)
            candidates[name] = {"metrics": metrics, "safety_regression": research.safety(_SafetyPair(engine, hostile), strategy),
                                "latency": _latency(engine, strategy, rows, provider.clear) if rule else None}
        candidates["D_bge_agreement"]["model_identity"] = provider.identity
        candidates["D_bge_agreement"]["model_load_seconds"] = model_load_seconds

    report = {"schema": "cloudpilot.rag_relevance_development/v1", "status": "development_only",
              "independent_final_validation": False, "holdout_used": False,
              "corpus_fingerprint": KnowledgeEngine(books).index.fingerprint,
              "rows": {"development": len(rows), "by_source": {source: sum(row["source"] == source for row in rows)
                                                        for source in ("dev_v1", "pilot", "regression")},
                       "cross_domain": len(cross)},
              "lexicon": {"version": lexicon.version, "sha256": lexicon.sha256,
                          "approved_entries": len(lexicon.owner_approved().entries), "all_active_entries": len(lexicon.entries)},
              "candidates": candidates, "elapsed_seconds": round(time.perf_counter() - started, 3)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {args.output}")
    return 0


class _SafetyPair:
    def __init__(self, engine, hostile):
        self.engine, self.hostile = engine, hostile


if __name__ == "__main__":
    raise SystemExit(main())
