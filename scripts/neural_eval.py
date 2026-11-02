#!/usr/bin/env python3
"""Local neural retrieval, development rows only. It needs the separate runtime on the path:

    PYTHONPATH=backend/.venv-embed/lib/python3.13/site-packages backend/.venv/bin/python scripts/neural_eval.py develop

The engine imports OpenTelemetry, which the separate environment does not hold, so the two are combined per process.
Nothing is installed into backend/.venv. Question text from the cross-domain pool is never printed.
"""
import argparse
import json
import resource
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
from app.knowledge import rag_eval  # noqa: E402
from app.knowledge.chunking import chunk_runbook  # noqa: E402
from app.knowledge.corpus import load_corpus  # noqa: E402
from app.knowledge.engine import DEFAULT_MIN_COVERAGE, KnowledgeEngine  # noqa: E402
from app.knowledge.index import KnowledgeIndex  # noqa: E402
from app.knowledge.synonyms import (LEXICON_FILE, LEXICON_V1_FILE, Lexicon, SynonymCoverageGate,  # noqa: E402
                                    SynonymRetriever)
from evaluation import embedding_model, neural_eval as neural, sealed_eval as sealed, vector_cache  # noqa: E402

REPORTS = ROOT / "artifacts" / "rag-eval"
LEXICONS = {"v1": LEXICON_V1_FILE, "v2": LEXICON_FILE}
LATENCY_PASSES = 5
NEURAL_CONFIGS = ("C", "D")


def fetch(_: argparse.Namespace) -> int:
    print(json.dumps(embedding_model.fetch(), indent=2, sort_keys=True))
    return 0


def cross_domain_text(_: argparse.Namespace) -> int:
    """Keeps the development ids only, in the git-ignored cache. The other half is dropped unread."""
    from sealed_eval import _ragbench_questions
    wanted = set(json.loads(sealed.CROSS_DOMAIN_SPLIT.read_text(encoding="utf-8"))["dev"])
    text = {item["id"]: item["query"] for item in _ragbench_questions() if item["id"] in wanted}
    neural.CROSS_DOMAIN_TEXT.parent.mkdir(parents=True, exist_ok=True)
    neural.CROSS_DOMAIN_TEXT.write_text(json.dumps(text, sort_keys=True), encoding="utf-8")
    print(f"Stored {len(text)} development questions")
    return 0


def _built(lexicon: Lexicon) -> tuple:
    from evaluation.onnx_provider import OnnxProvider
    provider = neural.QueryMemo(OnnxProvider())
    built = neural.engines(load_corpus(), provider, vector_cache.CACHE_DIR, load_corpus(extra_dirs=(rag_eval.ADVERSARIAL_DIR,)), lexicon)
    return provider, built


def develop(args: argparse.Namespace) -> int:
    provider, built = _built(Lexicon.load(LEXICONS[args.lexicon]))
    report = neural.develop(built, built._semantic, neural.tuning_rows(), neural.load_cross_domain_rows())
    report["truncated_texts_encoded_this_run"] = provider._provider.truncated
    path = REPORTS / f"neural_dev_report_{args.lexicon}.json"
    REPORTS.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {path.relative_to(ROOT)}")
    return 0


def _lexical(config: str) -> tuple:
    books = load_corpus()
    if config == "B":
        index = KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))
        lexicon = Lexicon.load()
        engine = KnowledgeEngine(books, retrievers=(SynonymRetriever(index, lexicon),),
                                 gate=SynonymCoverageGate(index, lexicon, DEFAULT_MIN_COVERAGE))
        return engine, "bm25_synonyms"
    return KnowledgeEngine(books, min_coverage=0.0 if config == "E" else DEFAULT_MIN_COVERAGE), "bm25"


def resources(args: argparse.Namespace) -> int:
    """One strategy in a fresh process, because native memory is invisible to Python tools."""
    clear, model_load = (lambda: None), None
    started = time.perf_counter()
    if args.config in NEURAL_CONFIGS:
        if args.rule is None or args.threshold is None:
            raise ValueError("this configuration needs --rule and --threshold")
        rule = next(item for item in neural.RULES if item.name == args.rule)
        if rule.name[0] != args.config:
            raise ValueError("the rule does not belong to this configuration")
        from evaluation.onnx_provider import OnnxProvider
        onnx = OnnxProvider()
        model_load = round(time.perf_counter() - started, 3)
        provider = neural.QueryMemo(onnx)
        built = neural.engines(load_corpus(), provider, vector_cache.CACHE_DIR)
        built.use(rule, args.threshold)
        engine, strategy, clear = built.engine, rule.strategy, provider.clear
    else:
        engine, strategy = _lexical(args.config)
    build = time.perf_counter() - started
    queries = [row["query"] for row in neural.tuning_rows()]
    engine.retrieve(queries[0], strategy=strategy, k=rag_eval.RETRIEVAL_DEPTH)
    samples = []
    for _ in range(LATENCY_PASSES):
        for query in queries:
            clear()
            begun = time.perf_counter()
            engine.retrieve(query, strategy=strategy, k=rag_eval.RETRIEVAL_DEPTH)
            samples.append((time.perf_counter() - begun) * 1000)
    print(json.dumps({"config": args.config, "strategy": strategy, "rule": args.rule, "threshold": args.threshold,
                      "startup_seconds": round(build, 3), "model_load_seconds": model_load, "samples": len(samples),
                      "p50_ms": round(rag_eval.percentile(samples, 50), 2), "p95_ms": round(rag_eval.percentile(samples, 95), 2),
                      "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 / 1024, 1)}, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fetch").set_defaults(run=fetch)
    commands.add_parser("cross-domain-text").set_defaults(run=cross_domain_text)
    run = commands.add_parser("develop")
    run.add_argument("--lexicon", choices=sorted(LEXICONS), default="v2")
    run.set_defaults(run=develop)
    measure = commands.add_parser("resources")
    measure.add_argument("--config", required=True, choices=["A", "B", "C", "D", "E"])
    measure.add_argument("--rule", choices=[rule.name for rule in neural.RULES])
    measure.add_argument("--threshold", type=float)
    measure.set_defaults(run=resources)
    args = parser.parse_args()
    try:
        return args.run(args)
    except ValueError as error:
        print(f"FAIL {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
