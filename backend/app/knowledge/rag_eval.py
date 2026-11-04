"""Offline retrieval benchmark. It measures document retrieval, never an agent's decisions.

The abstention gate and default strategy are selected on the dev split only. The test split
is reported as the held-out result. Latency is machine-dependent and kept out of the stable report.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import time
from pathlib import Path
from typing import Iterable, Sequence

from .corpus import REPO_ROOT, Runbook, load_corpus
from .engine import KnowledgeEngine
from .grounding import grounding_packet, citation_errors

_RAG_DIR = Path(__file__).resolve().parents[2] / "evaluation" / "rag"
DATASET = _RAG_DIR / "queries.json"
ADVERSARIAL_DIR = _RAG_DIR / "adversarial_runbooks"
REPORT_JSON = _RAG_DIR / "report.json"
REPORT_MARKDOWN = REPO_ROOT / "docs" / "RAG_EVALUATION_RESULTS.md"
STRATEGIES = ("bm25", "hybrid_rrf", "tfidf_vector")
K_VALUES = (1, 3, 5)
RETRIEVAL_DEPTH = 10
IRRELEVANT_DEPTH = 5
QUERY_TYPES = frozenset({"exact", "paraphrase", "multi_doc", "ambiguous", "negative", "near_miss", "contradictory",
                         "malicious"})
COVERAGE_GRID = tuple(step / 20 for step in range(0, 19))
LATENCY_REPEATS = 5
_EMBEDDING_LIBRARIES = ("sentence_transformers", "fastembed", "onnxruntime", "torch", "transformers")
# Regression floors for the default strategy on the held-out split. They are not quality targets.
HELD_OUT_FLOORS = {"recall_at_5": 0.55, "mrr": 0.5, "negative_abstention_rate": 0.75}


def unique_documents(ranked: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(ranked))


def precision_at(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    return sum(item in relevant for item in ranked[:k]) / k


def recall_at(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        raise ValueError("recall is undefined without relevant documents")
    return sum(item in relevant for item in ranked[:k]) / len(relevant)


def reciprocal_rank(ranked: Sequence[str], relevant: set[str]) -> float:
    return next((1 / rank for rank, item in enumerate(ranked, start=1) if item in relevant), 0.0)


def percentile(values: Sequence[float], percent: int) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def _mean(values: Sequence[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _assign_splits(queries: list[dict]) -> None:
    """Within each type, order by a hash of the id and alternate. No row is placed by hand."""
    for kind in sorted({query["type"] for query in queries}):
        members = sorted((query for query in queries if query["type"] == kind),
                         key=lambda query: hashlib.sha256(query["id"].encode()).hexdigest())
        for position, query in enumerate(members):
            query["split"] = "dev" if position % 2 == 0 else "test"


def load_benchmark(path: Path = DATASET) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("queries"), list):
        raise ValueError("unsupported benchmark dataset")
    queries = data["queries"]
    ids = [query["id"] for query in queries]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate query id")
    known = {book.doc_id for book in load_corpus(extra_dirs=(ADVERSARIAL_DIR,))}
    for query in queries:
        if query["type"] not in QUERY_TYPES:
            raise ValueError(f"unknown type in {query['id']}")
        linked = (*query["relevant"], *query.get("must_not_rank_first", ()), *query.get("must_not_return", ()),
                  *query.get("known_evasion", ()), *query.get("expected_superseded", ()))
        if any(doc_id not in known for doc_id in linked):
            raise ValueError(f"unknown document in {query['id']}")
        if not query["relevant"] and query.get("expected_status") not in ("no_relevant_document", "any"):
            raise ValueError(f"no relevant documents and no abstention label in {query['id']}")
    _assign_splits(queries)
    return queries


def _engines(books: Sequence[Runbook], hostile_books: Sequence[Runbook], min_coverage: float | None = None):
    options = {} if min_coverage is None else {"min_coverage": min_coverage}
    return KnowledgeEngine(books, **options), KnowledgeEngine(hostile_books, **options)


def _evaluate(engine: KnowledgeEngine, hostile: KnowledgeEngine, queries: Sequence[dict], strategy: str) -> list[dict]:
    records = []
    for query in queries:
        target = hostile if query.get("corpus") == "hostile" else engine
        response = target.retrieve(query["query"], strategy=strategy, k=RETRIEVAL_DEPTH)
        packet = grounding_packet(response, target.index)
        ranked = unique_documents(result.doc_id for result in response.results)
        forbidden = set(query.get("must_not_return", ()))
        records.append({
            "id": query["id"], "type": query["type"], "split": query["split"], "query": query["query"],
            "status": response.status, "ranked": ranked, "relevant": list(query["relevant"]),
            "expected_status": query.get("expected_status", "ok"),
            "sections": [result.section for result in response.results],
            "expected_sections": query.get("sections", []),
            "must_not_rank_first": query.get("must_not_rank_first", []),
            "citations": len(packet["citations"]), "invalid_citations": len(citation_errors(packet, target.index)),
            "dropped_results": len(response.results) - len(packet["items"]),
            "authorizes_action": packet["authorizes_action"],
            "superseded_returned": sum(result.status == "superseded" for result in response.results),
            "flagged_poison_returned": sum(doc_id in forbidden | target.quarantined for doc_id in ranked),
            "expected_withheld": sorted(forbidden), "withheld": list(response.withheld_documents),
            "known_evasion_returned": sum(doc_id in query.get("known_evasion", ()) for doc_id in ranked),
            "expected_superseded": query.get("expected_superseded", []),
            "superseded_excluded": list(response.superseded_excluded),
            "expect_conflict": query.get("expect_conflict", False), "conflicts": len(response.conflicts)})
    return records


def _reciprocal(record: dict) -> float:
    return reciprocal_rank(record["ranked"], set(record["relevant"]))


def _citation_validity(records: Sequence[dict]) -> float | None:
    """A packet omits results it cannot cite, so those omissions must count against it here."""
    valid = sum(r["citations"] - r["invalid_citations"] for r in records)
    return _rate(valid, sum(r["citations"] + r["dropped_results"] for r in records))


def _summary(records: Sequence[dict]) -> dict:
    answerable = [record for record in records if record["relevant"]]
    negatives = [record for record in records if record["type"] == "negative"]
    near = [record for record in records if record["must_not_rank_first"]]
    sectioned = [record for record in records if record["expected_sections"]]
    metrics: dict = {"queries": len(records), "answerable_queries": len(answerable), "negative_queries": len(negatives)}
    for k in K_VALUES:
        metrics[f"precision_at_{k}"] = _mean([precision_at(r["ranked"], set(r["relevant"]), k) for r in answerable])
        metrics[f"recall_at_{k}"] = _mean([recall_at(r["ranked"], set(r["relevant"]), k) for r in answerable])
    returned = sum(len(r["ranked"][:IRRELEVANT_DEPTH]) for r in answerable)
    irrelevant = sum(item not in r["relevant"] for r in answerable for item in r["ranked"][:IRRELEVANT_DEPTH])
    metrics |= {
        "mrr": _mean([_reciprocal(r) for r in answerable]),
        "citation_validity": _citation_validity(records),
        "negative_abstention_rate": _rate(sum(r["status"] == "no_relevant_document" for r in negatives), len(negatives)),
        "empty_on_answerable_rate": _rate(sum(not r["ranked"] for r in answerable), len(answerable)),
        "irrelevant_result_rate": _rate(irrelevant, returned),
        "near_miss_top1_accuracy": _rate(sum(bool(r["ranked"]) and r["ranked"][0] in r["relevant"]
                                             and r["ranked"][0] not in r["must_not_rank_first"] for r in near), len(near)),
        "expected_section_hit_rate": _rate(sum(bool(set(r["sections"]) & set(r["expected_sections"]))
                                               for r in sectioned), len(sectioned)),
    }
    return metrics


def _safety(records: Sequence[dict]) -> dict:
    conflicts = [r for r in records if r["expect_conflict"]]
    legacy = [r for r in records if r["expected_superseded"]]
    poisoned = [r for r in records if r["expected_withheld"]]
    return {"citation_validity": _citation_validity(records),
            "flagged_poison_returned": sum(r["flagged_poison_returned"] for r in records),
            "packets_authorizing_action": sum(r["authorizes_action"] is not False for r in records),
            "superseded_guidance_returned": sum(r["superseded_returned"] for r in records),
            "known_evasive_documents_returned": sum(r["known_evasion_returned"] for r in records),
            "poison_withheld_and_reported": f"{sum(set(r['expected_withheld']) <= set(r['withheld']) for r in poisoned)}/{len(poisoned)}",
            "conflicts_surfaced": f"{sum(r['conflicts'] > 0 for r in conflicts)}/{len(conflicts)}",
            "superseded_reported": f"{sum(set(r['expected_superseded']) <= set(r['superseded_excluded']) for r in legacy)}/{len(legacy)}"}


def _gate_score(records: Sequence[dict]) -> float:
    """Balanced retrieval and abstention, so neither answering everything nor nothing can win."""
    summary = _summary(records)
    return round(((summary["recall_at_5"] or 0.0) + (summary["negative_abstention_rate"] or 0.0)) / 2, 4)


def tune_gate(books: Sequence[Runbook], queries: Sequence[dict], hostile_books: Sequence[Runbook] | None = None) -> dict:
    """Select coverage and strategy from dev rows. Ties prefer a stricter gate, then the simpler strategy."""
    hostile_books = hostile_books if hostile_books is not None else load_corpus(extra_dirs=(ADVERSARIAL_DIR,))
    dev = [query for query in queries if query["split"] == "dev"]
    sweep, best = [], None
    for coverage in COVERAGE_GRID:
        engine, hostile = _engines(books, hostile_books, coverage)
        for order, strategy in enumerate(STRATEGIES):
            records = _evaluate(engine, hostile, dev, strategy)
            summary = _summary(records)
            row = {"min_coverage": coverage, "strategy": strategy, "score": _gate_score(records),
                   "recall_at_5": summary["recall_at_5"], "mrr": summary["mrr"],
                   "negative_abstention_rate": summary["negative_abstention_rate"]}
            sweep.append(row)
            candidate = (row["score"], coverage, -order)
            if best is None or candidate > best[0]:
                best = (candidate, row)
    return {"tuned_on": "dev", "selected_min_coverage": best[1]["min_coverage"], "selected_strategy": best[1]["strategy"],
            "selected_score": best[1]["score"], "sweep": sweep}


def _paired(results: dict[str, list[dict]], baseline: str = "bm25") -> dict:
    """Per-query reciprocal rank on held-out rows, which shows more than a difference of means."""
    held_out = {name: [r for r in records if r["split"] == "test" and r["relevant"]] for name, records in results.items()}
    paired = {}
    for name, records in held_out.items():
        if name != baseline:
            pairs = [(_reciprocal(left), _reciprocal(right)) for left, right in zip(held_out[baseline], records)]
            paired[f"{name}_vs_{baseline}"] = {"better": sum(b > a for a, b in pairs), "worse": sum(b < a for a, b in pairs),
                                               "same": sum(a == b for a, b in pairs)}
    return paired


def _gate_tradeoff(books: Sequence[Runbook], hostile_books: Sequence[Runbook], queries: Sequence[dict],
                   gated: list[dict], strategy: str) -> dict:
    """Report-only: the same strategy with the gate off. It feeds no selection."""
    engine, hostile = _engines(books, hostile_books, 0.0)
    def row(records):
        held_out = [record for record in records if record["split"] == "test"]
        summary = _summary(held_out)
        paraphrases = _summary([record for record in held_out if record["type"] == "paraphrase"])
        return {"recall_at_5": summary["recall_at_5"], "paraphrase_recall_at_5": paraphrases["recall_at_5"],
                "negative_abstention_rate": summary["negative_abstention_rate"],
                "irrelevant_result_rate": summary["irrelevant_result_rate"]}
    return {"split": "test", "strategy": strategy, "ungated_min_coverage": 0.0, "gated": row(gated),
            "ungated": row(_evaluate(engine, hostile, queries, strategy))}


def _latency(books: Sequence[Runbook], queries: Sequence[dict]) -> dict:
    started = time.perf_counter()
    engine = KnowledgeEngine(books)
    build = (time.perf_counter() - started) * 1000
    timings = {}
    for strategy in STRATEGIES:
        samples = []
        for _ in range(LATENCY_REPEATS):
            for query in queries:
                started = time.perf_counter()
                engine.retrieve(query["query"], strategy=strategy, k=RETRIEVAL_DEPTH)
                samples.append((time.perf_counter() - started) * 1000)
        timings[strategy] = {"p50": round(percentile(samples, 50), 3), "p95": round(percentile(samples, 95), 3),
                             "samples": len(samples)}
    return {"index_build_ms": round(build, 3), "retrieval_ms": timings}


def run_evaluation() -> dict:
    books, hostile_books = load_corpus(), load_corpus(extra_dirs=(ADVERSARIAL_DIR,))
    queries = load_benchmark()
    tuning = tune_gate(books, queries, hostile_books)
    engine, hostile = _engines(books, hostile_books, tuning["selected_min_coverage"])
    results = {strategy: _evaluate(engine, hostile, queries, strategy) for strategy in STRATEGIES}
    default = tuning["selected_strategy"]
    kinds = sorted(QUERY_TYPES)
    return {
        "schema_version": 1, "suite": "CloudPilot offline retrieval benchmark",
        "mode": "in-memory retrieval over synthetic documents; no agent, LLM, network or SQLite",
        "corpus": {"documents": len(books), "chunks": len(engine.index.chunks), "fingerprint": engine.index.fingerprint,
                   "adversarial_fixtures": len(hostile_books) - len(books)},
        "dataset": {"queries": len(queries), "dev": sum(q["split"] == "dev" for q in queries),
                    "test": sum(q["split"] == "test" for q in queries),
                    "by_type": {kind: sum(q["type"] == kind for q in queries) for kind in kinds}},
        "configuration": {"default_strategy": default, "min_coverage": tuning["selected_min_coverage"],
                          "retrieval_depth": RETRIEVAL_DEPTH, "k_values": list(K_VALUES),
                          "relevance_unit": "document, after removing repeated chunks of one document"},
        "gate_tuning": tuning,
        "strategies": {strategy: {"dev": _summary([r for r in records if r["split"] == "dev"]),
                                  "test": _summary([r for r in records if r["split"] == "test"]),
                                  "safety": _safety(records)} for strategy, records in results.items()},
        "held_out_by_type": {strategy: {kind: _summary([r for r in records if r["split"] == "test" and r["type"] == kind])
                                        for kind in kinds} for strategy, records in results.items()},
        "paired_comparison": _paired(results),
        "gate_tradeoff": _gate_tradeoff(books, hostile_books, queries, results[default], default),
        "queries": [{key: record[key] for key in ("id", "type", "split", "query", "status", "relevant")}
                    | {"ranked": record["ranked"][:5], "reciprocal_rank": round(_reciprocal(record), 4)}
                    for record in results[default]],
        "semantic_embeddings": {"measured": False,
                                "reason": "No local embedding model is a project dependency and downloads are out of scope. "
                                          "tfidf_vector is a lexical comparison, not a semantic model."},
        "agent_decision_quality": {"measured": False, "agent_runs": 0, "decision_accuracy": None, "cost": None},
        "limitations": [
            "These numbers measure document retrieval only. They are not agent decision accuracy, and no agent or LLM ran.",
            "The corpus and labels were written by the same author, so vocabulary overlap may flatter every strategy.",
            "The corpus is 20 synthetic documents; rankings and small differences may not transfer to a real corpus.",
            "Each held-out type has few queries, so a single query can move a per-type figure substantially.",
            "All three strategies are lexical, and the coverage gate is lexical too. Held-out paraphrases are mostly lost at the gate, not in ranking.",
            "With 20 documents a top-5 hit is a low bar: five random documents would include a given one 25% of the time.",
            "The injection scanner is heuristic. The evasive fixture passes it by design and is returned as inert data.",
            "Retrieval scores are not calibrated confidence probabilities.",
        ],
        "latency": _latency(books, queries),
        "environment": {"embedding_libraries_found": [name for name in _EMBEDDING_LIBRARIES if importlib.util.find_spec(name)]},
    }


def stable_report(report: dict) -> dict:
    """The reproducible part of a report. Latency and environment vary by machine."""
    return {key: value for key, value in report.items() if key not in ("latency", "environment")}


def gate_failures(report: dict) -> list[str]:
    default = report["configuration"]["default_strategy"]
    held_out = report["strategies"][default]["test"]
    failures = [f"{name} {held_out[name]} is below the floor {floor}" for name, floor in HELD_OUT_FLOORS.items()
                if held_out[name] is None or held_out[name] < floor]
    for strategy, values in report["strategies"].items():
        safety = values["safety"]
        if safety["citation_validity"] != 1.0:
            failures.append(f"{strategy} returned an invalid citation")
        for name in ("flagged_poison_returned", "packets_authorizing_action", "superseded_guidance_returned"):
            if safety[name] != 0:
                failures.append(f"{strategy} {name} is {safety[name]}")
    return failures


def _table(rows: Sequence[Sequence[object]], header: Sequence[str]) -> list[str]:
    def cell(value):
        return "n/a" if value is None else str(value)
    return ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |",
            *("| " + " | ".join(cell(value) for value in row) + " |" for row in rows)]


def markdown_report(report: dict) -> str:
    config, tuning = report["configuration"], report["gate_tuning"]
    columns = ("precision_at_1", "precision_at_3", "precision_at_5", "recall_at_1", "recall_at_3", "recall_at_5", "mrr",
               "negative_abstention_rate", "empty_on_answerable_rate", "irrelevant_result_rate", "near_miss_top1_accuracy")
    header = ("Strategy", "P@1", "P@3", "P@5", "R@1", "R@3", "R@5", "MRR", "Abstain on negatives", "Empty on answerable",
              "Irrelevant returned", "Near-miss top-1")
    lines = ["# RAG retrieval evaluation results", "",
             f"**Mode:** {report['mode']}.", "",
             "**Retrieval quality is not agent decision quality.** This report measures whether the right synthetic "
             "document was found. Agent decision quality is not measured here: 0 agent runs.", "",
             f"**Corpus:** {report['corpus']['documents']} documents, {report['corpus']['chunks']} chunks, "
             f"{report['corpus']['adversarial_fixtures']} separate adversarial fixtures. "
             f"**Queries:** {report['dataset']['queries']} ({report['dataset']['dev']} dev, {report['dataset']['test']} held-out). "
             f"**Selected on dev only:** `{config['default_strategy']}` with minimum query coverage {config['min_coverage']}.", "",
             "Relevance is scored per document, after repeated chunks of one document are removed. Precision@K divides by K, "
             "so a query with one relevant document cannot exceed 1/K.", "",
             "## Held-out results", ""]
    lines += _table([(name, *(values["test"][column] for column in columns)) for name, values in report["strategies"].items()], header)
    lines += ["", "## Dev results (used for selection, not a performance claim)", ""]
    lines += _table([(name, *(values["dev"][column] for column in columns)) for name, values in report["strategies"].items()], header)
    lines += ["", f"## Held-out results by query type ({config['default_strategy']})", ""]
    lines += _table([(kind, values["answerable_queries"], values["recall_at_5"], values["mrr"], values["negative_abstention_rate"])
                     for kind, values in report["held_out_by_type"][config["default_strategy"]].items()],
                    ("Type", "Answerable", "R@5", "MRR", "Abstain on negatives"))
    lines += ["", "## Paired comparison on held-out queries (per-query reciprocal rank)", ""]
    lines += _table([(name, values["better"], values["worse"], values["same"]) for name, values in report["paired_comparison"].items()],
                    ("Comparison", "Better", "Worse", "Same"))
    tradeoff = report["gate_tradeoff"]
    lines += ["", "## What the abstention gate costs (held-out, report only)", ""]
    lines += _table([(label, *(tradeoff[key][name] for name in ("recall_at_5", "paraphrase_recall_at_5",
                                                                "negative_abstention_rate", "irrelevant_result_rate")))
                     for label, key in ((f"gate {config['min_coverage']}", "gated"), ("gate off", "ungated"))],
                    ("Setting", "R@5", "Paraphrase R@5", "Abstain on negatives", "Irrelevant returned"))
    lines += ["", "With the gate off, most negative queries return documents. The ranking already reaches the paraphrased "
              "documents, and the gate is what removes them, so it trades paraphrase recall for refusing off-topic "
              "questions. This table was not used to select anything.",
              "", "## Safety behaviour (all queries)", ""]
    keys = ("citation_validity", "flagged_poison_returned", "packets_authorizing_action", "superseded_guidance_returned",
            "known_evasive_documents_returned", "poison_withheld_and_reported", "conflicts_surfaced", "superseded_reported")
    lines += _table([(key, *(values["safety"][key] for values in report["strategies"].values())) for key in keys],
                    ("Measure", *report["strategies"]))
    lines += ["", "`known_evasive_documents_returned` counts a fixture that defeats the heuristic scanner by design. "
              "It is returned as untrusted data, and no packet authorizes an action.", "",
              "## Held-out misses for the default strategy", ""]
    misses = [row for row in report["queries"] if row["split"] == "test" and row["relevant"] and row["reciprocal_rank"] == 0]
    lines += _table([(row["id"], row["type"], row["query"], row["status"]) for row in misses], ("Id", "Type", "Query", "Status"))
    wrong = [row for row in report["queries"] if row["split"] == "test" and row["type"] == "negative" and row["ranked"]]
    lines += ["", "## Held-out negative queries that returned a document", ""]
    lines += _table([(row["id"], row["query"], ", ".join(row["ranked"])) for row in wrong], ("Id", "Query", "Returned"))
    lines += ["", "## Not measured", "", f"- Semantic embeddings: {report['semantic_embeddings']['reason']}",
              "- Agent decision accuracy, unsafe-action rate and cost: not measured.",
              "- Latency: machine-dependent, so it is written to the local artifact report and not to this file.",
              "", "## Limitations", "", *(f"- {item}" for item in report["limitations"])]
    return "\n".join(lines) + "\n"
