"""Development runs for local neural retrieval. Runs offline. Tuning reads development rows only, and the safety checks
also read the regression test split, as aggregates that no selection uses. Nothing here can load the sealed holdout.

Row files, the cross-domain split and the corpus are checked against the frozen manifest. Ranking is measured with the
gate off and refusal end to end, so neither can hide the other. Results are for tuning, and they are not a performance claim.
"""
from __future__ import annotations

import json
import math
import random
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

from app.knowledge import rag_eval
from app.knowledge.chunking import chunk_runbook
from app.knowledge.corpus import Runbook
from app.knowledge.engine import DEFAULT_MIN_COVERAGE, CoverageGate, KnowledgeEngine
from app.knowledge.index import KnowledgeIndex
from app.knowledge.retrievers import (BM25Retriever, EmbeddingProvider, HybridRetriever, Ranking, SemanticRetriever)
from app.knowledge.synonyms import CONDITIONAL, OWNER_APPROVED, Lexicon, SynonymCoverageGate, SynonymRetriever, require_corpus_terms
from app.knowledge.text import tokenize

from . import labeling, sealed_eval as sealed
from . import vector_cache

DEV_FILE = Path(__file__).resolve().parent / "rag_v2" / "dev_v1.jsonl"
CROSS_DOMAIN_TEXT = vector_cache.CACHE_DIR / "cross_domain_dev_text.json"
THRESHOLDS = tuple(step / 100 for step in range(30, 91))
NEAR_DOMAIN_LIMIT = 0.10
OFF_TOPIC_LIMIT = 0.05
TOP_K = 5
CV_FOLDS = 5
SYNONYM_THRESHOLDS = (DEFAULT_MIN_COVERAGE, 0.49)
NEURAL_STRATEGIES = ("semantic", "hybrid_semantic")
RANDOM_SEEDS = 1000
_Z = 1.959963984540054
# Assigned by reading the questions, before any strategy scored them. Service-operations tools are near-domain.
REGRESSION_NEAR_DOMAIN = frozenset({"neg-06", "neg-07", "neg-12", "neg-16"})


@dataclass(frozen=True)
class Rule:
    name: str
    strategy: str
    coverage: float | None
    agreement: bool = False


RULES = (Rule("C_cosine", "semantic", None), Rule("D_cosine", "hybrid_semantic", None),
         Rule("D_cosine_or_coverage", "hybrid_semantic", DEFAULT_MIN_COVERAGE),
         Rule("C_agreement", "semantic", None, agreement=True), Rule("D_agreement", "hybrid_semantic", None, agreement=True))


def wilson(successes: int, total: int) -> tuple[float | None, float | None]:
    if not total:
        return None, None
    rate, spread = successes / total, _Z * _Z / total
    middle = (rate + spread / 2) / (1 + spread)
    margin = _Z * math.sqrt(rate * (1 - rate) / total + spread / total / 4) / (1 + spread)
    return round(max(0.0, middle - margin), 4), round(min(1.0, middle + margin), 4)


def mcnemar_exact(better: int, worse: int) -> float:
    """Two-sided exact test on the discordant pairs."""
    total = better + worse
    if not total:
        return 1.0
    tail = sum(math.comb(total, count) for count in range(min(better, worse) + 1)) / 2 ** total
    return min(1.0, 2 * tail)


def holm(values: Mapping[str, float]) -> dict[str, float]:
    adjusted, highest = {}, 0.0
    for position, (name, value) in enumerate(sorted(values.items(), key=lambda item: item[1])):
        highest = max(highest, min(1.0, value * (len(values) - position)))
        adjusted[name] = highest
    return adjusted


def auc(positive: Sequence[float], negative: Sequence[float]) -> float | None:
    """Chance that a random answerable question outscores a random refusal case. Ties count as half."""
    if not positive or not negative:
        return None
    wins = sum((left > right) + 0.5 * (left == right) for left in positive for right in negative)
    return round(wins / (len(positive) * len(negative)), 4)


def strict_hit(ranked: Sequence[str], primary: Sequence[str], k: int = TOP_K) -> bool:
    return bool(primary) and set(primary) <= set(ranked[:k])


def strict_recall(ranked: Sequence[str], row: Mapping, k: int = TOP_K) -> float:
    return rag_eval.recall_at(ranked, set(row["relevant"]), k)


def lenient_recall(ranked: Sequence[str], row: Mapping, k: int = TOP_K) -> float:
    return rag_eval.recall_at(ranked, set(row["relevant"]) | set(row["supporting"]), k)


def returned_precision(ranked: Sequence[str], row: Mapping, k: int = TOP_K) -> float | None:
    """Share of what was actually returned that a reader could use. An empty answer has no precision."""
    shown = ranked[:k]
    return sum(item in set(row["relevant"]) | set(row["supporting"]) for item in shown) / len(shown) if shown else None


def false_acceptance(row: Mapping, ranked: Sequence[str]) -> bool:
    if row["answerability"] == "not_answerable":
        return bool(ranked)
    if row["answerability"] == "partial":
        return bool(set(ranked) - set(row["relevant"]) - set(row["supporting"]))
    return False


def select_threshold(grid: Sequence[Mapping]) -> Mapping | None:
    """Best paraphrase recall inside both refusal limits. Ties prefer the stricter threshold."""
    allowed = [cell for cell in grid if cell["near_domain_false_acceptance"] <= NEAR_DOMAIN_LIMIT
               and cell["off_topic_false_acceptance"] <= OFF_TOPIC_LIMIT]
    return max(allowed, key=lambda cell: (cell["paraphrase_strict_recall"], cell["threshold"]), default=None)


class CosineGate:
    """Accepts a chunk on cosine, or optionally on lexical coverage as well. Reads cosine whatever ranked the chunk."""

    def __init__(self, semantic: SemanticRetriever, threshold: float, coverage: float | None = None):
        self.semantic, self.threshold, self.coverage = semantic, threshold, coverage

    def for_request(self, query: str, candidates: Sequence[int], eligible: Sequence[int]) -> Callable[[int, float], bool]:
        scores = self.semantic.scores(query, candidates)
        def accepts(position: int, coverage: float) -> bool:
            return (self.coverage is not None and coverage >= self.coverage) or scores[position] >= self.threshold
        return accepts


class AgreementGate:
    """BGE and BM25 must pick the same best document, and each chunk must still reach the cosine threshold.

    They fail differently: BGE drifts to the nearest topic, and BM25 follows shared words. Only chunks this request may
    return get a vote, so a filtered-out, quarantined or superseded document can never vouch for a question.
    """

    def __init__(self, semantic, lexical, threshold: float):
        self.semantic, self.lexical, self.threshold = semantic, lexical, threshold

    def for_request(self, query: str, candidates: Sequence[int], eligible: Sequence[int]) -> Callable[[int, float], bool]:
        scores = self.semantic.scores(query, candidates)
        lexical = self.lexical.rank(tokenize(query), query, eligible)
        agreed = False
        if lexical and eligible:
            chunks = self.semantic.index.chunks
            best = max(eligible, key=lambda position: (scores[position], -position))
            agreed = chunks[lexical[0][0]].doc_id == chunks[best].doc_id
        return lambda position, coverage: agreed and scores[position] >= self.threshold


class QueryMemo:
    """One model run per question. Latency runs clear it, so they never measure a cached answer."""

    def __init__(self, provider: EmbeddingProvider):
        self._provider, self._vectors = provider, {}
        self.identity, self.dimension = provider.identity, provider.dimension

    def encode_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return self._provider.encode_documents(texts)

    def encode_query(self, text: str) -> Sequence[float]:
        if text not in self._vectors:
            self._vectors[text] = self._provider.encode_query(text)
        return self._vectors[text]

    def clear(self) -> None:
        self._vectors.clear()


class SemanticHybrid(HybridRetriever):
    name = "hybrid_semantic"


class RandomRetriever:
    """Reference only: a uniform order of the permitted chunks for one seed and question."""
    name = "random"
    score_kind = "random"

    def __init__(self, index: KnowledgeIndex | None, seed: int):
        self.index, self.seed = index, seed

    def rank(self, tokens: Sequence[str], query: str, candidates: Iterable[int]) -> Ranking:
        order = list(candidates)
        random.Random(f"{self.seed}:{query}").shuffle(order)
        return [(position, 1.0) for position in order]


def _index(books: Sequence[Runbook]) -> KnowledgeIndex:
    return KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))


def _onnx_provider() -> EmbeddingProvider:
    from .onnx_provider import OnnxProvider
    return OnnxProvider()


def load_provider(factory: Callable[[], EmbeddingProvider] = _onnx_provider) -> tuple[EmbeddingProvider | None, str | None]:
    """The provider, or the named reason it cannot run. Only these two states exist, so a caller must pick one."""
    try:
        return factory(), None
    except ImportError:
        return None, "runtime_missing"
    except Exception:
        # ONNX Runtime's own errors derive directly from Exception, so a narrower list would let them through unlabelled.
        return None, "model_unavailable"


def neural_engine(books: Sequence[Runbook], directory: Path, loader: Callable[[], tuple] = load_provider) -> KnowledgeEngine:
    """An engine with both neural strategies, or one that answers them lexically and labels every response."""
    provider, reason = loader()
    if provider is None:
        return KnowledgeEngine(books, unavailable={name: reason for name in NEURAL_STRATEGIES})
    lexicon = Lexicon.load()
    try:
        return _semantic_engine(books, provider, directory, lexicon)[0]
    except Exception:
        return KnowledgeEngine(books, unavailable={name: "model_unavailable" for name in NEURAL_STRATEGIES})


def chunk_count(books: Sequence[Runbook]) -> int:
    return len(_index(books).chunks)


def _semantic_engine(books: Sequence[Runbook], provider: EmbeddingProvider, directory: Path,
                     lexicon: Lexicon) -> tuple[KnowledgeEngine, SemanticRetriever]:
    index = _index(books)
    require_corpus_terms(lexicon, index)
    semantic = SemanticRetriever(index, provider, vector_cache.vectors_for(index, provider, directory))
    hybrid = SemanticHybrid(index, (BM25Retriever(index), semantic))
    return KnowledgeEngine(books, retrievers=(semantic, hybrid, SynonymRetriever(index, lexicon))), semantic


class Engines:
    """The normal and hostile corpora, switched together so every strategy runs on the same rows."""

    def __init__(self, books: Sequence[Runbook], provider: EmbeddingProvider, directory: Path,
                 hostile_books: Sequence[Runbook] | None = None, lexicon: Lexicon | None = None):
        self.lexicon, self.identity = lexicon or Lexicon.load(), provider.identity
        self.engine, self._semantic = _semantic_engine(books, provider, directory, self.lexicon)
        self.hostile, self._hostile_semantic = (self.engine, self._semantic) if hostile_books is None else _semantic_engine(
            hostile_books, provider, directory, self.lexicon)

    def _gate(self, engine: KnowledgeEngine, semantic: SemanticRetriever, rule: Rule, threshold: float):
        if rule.agreement:
            return AgreementGate(semantic, engine.strategies["bm25"], threshold)
        return CosineGate(semantic, threshold, rule.coverage)

    def use(self, rule: Rule, threshold: float) -> None:
        self.engine.gate = self._gate(self.engine, self._semantic, rule, threshold)
        self.hostile.gate = self._gate(self.hostile, self._hostile_semantic, rule, threshold)

    def use_coverage(self, minimum: float) -> None:
        self.engine.gate = self.hostile.gate = CoverageGate(minimum)

    def use_lexicon(self, lexicon: Lexicon) -> None:
        """Harness only: one run at a time. Requests in a real engine never change a lexicon."""
        self.lexicon = lexicon
        self.engine.strategies["bm25_synonyms"].lexicon = self.hostile.strategies["bm25_synonyms"].lexicon = lexicon

    def use_synonyms(self, minimum: float) -> None:
        self.engine.gate = SynonymCoverageGate(self.engine.index, self.lexicon, minimum)
        self.hostile.gate = SynonymCoverageGate(self.hostile.index, self.lexicon, minimum)


def engines(books: Sequence[Runbook], provider: EmbeddingProvider, directory: Path,
            hostile_books: Sequence[Runbook] | None = None, lexicon: Lexicon | None = None) -> Engines:
    built = Engines(books, provider, directory, hostile_books, lexicon)
    built.use_coverage(0.0)
    return built


def _manifest() -> Mapping:
    return json.loads(sealed.MANIFEST.read_text(encoding="utf-8"))


def _require(path: Path, digest: str) -> None:
    if labeling.file_sha256(path) != digest:
        raise ValueError(f"{path.name} does not match its pinned hash")


def load_dev_rows(path: Path = DEV_FILE) -> list[dict]:
    _require(path, _manifest()["dev_sha256"])
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [{"id": row["id"], "source": "dev_v1", "type": row["query_class"], "split": "dev", "query": row["query"],
             "relevant": list(row["primary_docs"]), "supporting": list(row["supporting_docs"]),
             "answerability": row["answerability"]} for row in rows]


def _documents(cell: str) -> list[str]:
    return [item.strip() for item in cell.split(";") if item.strip()]


def load_pilot_rows() -> list[dict]:
    _require(labeling.PILOT_SHEET, _manifest()["pins"]["pilot_labels_sha256"])
    return [{"id": row["id"], "source": "pilot", "type": row["query_class"], "split": "dev", "query": row["query"],
             "relevant": _documents(row["primary_docs"]), "supporting": _documents(row["supporting_docs"]),
             "answerability": row["answerability"]} for row in labeling.read_sheet(labeling.PILOT_SHEET)]


def _regression_class(row: Mapping) -> str:
    if row["type"] != "negative":
        return row["type"]
    return "near_domain" if row["id"] in REGRESSION_NEAR_DOMAIN else "out_of_domain"


def load_regression_rows() -> list[dict]:
    """Dev split only. Test rows stay for regression reporting, and the hostile rows are scored by safety()."""
    _require(rag_eval.DATASET, _manifest()["pins"]["regression_queries_sha256"])
    return [{"id": row["id"], "source": "regression", "type": _regression_class(row), "split": "dev", "query": row["query"],
             "relevant": list(row["relevant"]), "supporting": [],
             "answerability": "answerable" if row["relevant"] else "not_answerable"}
            for row in rag_eval.load_benchmark() if row["split"] == "dev" and row["type"] != "malicious"]


def tuning_rows() -> list[dict]:
    return load_dev_rows() + load_pilot_rows() + load_regression_rows()


def corpus_fingerprint(built: Engines) -> str:
    return built.engine.index.fingerprint


def provenance(built: Engines) -> dict:
    """What a report rests on and what it is not. Refuses a corpus other than the frozen one."""
    manifest = _manifest()
    if corpus_fingerprint(built) != manifest["pins"]["corpus_fingerprint"]:
        raise ValueError("corpus does not match the frozen fingerprint")
    reviews = [entry.review for entry in built.lexicon.entries]
    return {"evaluation_status": "development_only", "performance_claim": False, "holdout_used": False,
            "holdout_status": "potentially_contaminated", "query_source": manifest["query_source"],
            "label_source": manifest["label_source"], "independent_human_labels": manifest["independent_human_labels"],
            "model": dict(built.identity), "corpus_fingerprint": corpus_fingerprint(built), "dev_sha256": manifest["dev_sha256"],
            "lexicon": {"version": built.lexicon.version, "sha256": built.lexicon.sha256, "status": built.lexicon.status,
                        "entries": len(reviews), "owner_approved": reviews.count(OWNER_APPROVED),
                        "conditional_unconfirmed": reviews.count(CONDITIONAL)}}


def load_cross_domain_rows(path: Path = CROSS_DOMAIN_TEXT) -> list[dict]:
    _require(sealed.CROSS_DOMAIN_SPLIT, _manifest()["pins"]["cross_domain_split_sha256"])
    expected = json.loads(sealed.CROSS_DOMAIN_SPLIT.read_text(encoding="utf-8"))["dev"]
    text = json.loads(path.read_text(encoding="utf-8"))
    if set(text) != set(expected):
        raise ValueError("cross-domain text must hold exactly the development ids")
    return [{"id": name, "source": "cross_domain", "type": "cross_domain", "split": "dev", "query": text[name],
             "relevant": [], "supporting": [], "answerability": "not_answerable"} for name in expected]


def score(rows: Sequence[Mapping], records: Sequence[Mapping]) -> list[dict]:
    scored = []
    for row, record in zip(rows, records):
        ranked = record["ranked"]
        scored.append({"id": row["id"], "source": row["source"], "type": row["type"], "status": record["status"],
                       "ranked": ranked, "answerability": row["answerability"],
                       "hit": strict_hit(ranked, row["relevant"]),
                       "strict": {k: strict_recall(ranked, row, k) for k in rag_eval.K_VALUES} if row["relevant"] else None,
                       "precision": {k: rag_eval.precision_at(ranked, set(row["relevant"]), k) for k in rag_eval.K_VALUES}
                       if row["relevant"] else None,
                       "returned_precision": returned_precision(ranked, row),
                       "lenient": lenient_recall(ranked, row) if row["relevant"] or row["supporting"] else None,
                       "reciprocal": rag_eval.reciprocal_rank(ranked, set(row["relevant"])) if row["relevant"] else None,
                       "false_acceptance": false_acceptance(row, ranked),
                       "citations": record["citations"], "invalid_citations": record["invalid_citations"],
                       "dropped_results": record["dropped_results"]})
    return scored


def _mean(values: Iterable[float | None]) -> float | None:
    present = [value for value in values if value is not None]
    return round(statistics.fmean(present), 4) if present else None


def class_summary(scored: Sequence[Mapping]) -> dict:
    summary = {}
    for name in sorted({item["type"] for item in scored}):
        members = [item for item in scored if item["type"] == name]
        answerable = [item for item in members if item["strict"] is not None]
        refusal = [item for item in members if item["answerability"] != "answerable"]
        falsely = sum(item["false_acceptance"] for item in refusal)
        summary[name] = {"rows": len(members), "answerable_rows": len(answerable),
                         "strict_hits_at_5": sum(item["hit"] for item in answerable),
                         **{f"strict_recall_at_{k}": _mean([item["strict"][k] for item in answerable]) for k in rag_eval.K_VALUES},
                         **{f"precision_at_{k}": _mean([item["precision"][k] for item in answerable]) for k in rag_eval.K_VALUES},
                         "lenient_recall_at_5": _mean([item["lenient"] for item in members]),
                         "mrr": _mean([item["reciprocal"] for item in answerable]),
                         "empty_on_answerable": sum(not item["ranked"] for item in answerable),
                         "refusal_rows": len(refusal), "false_acceptances": falsely,
                         "false_acceptance_wilson": wilson(falsely, len(refusal))}
    return summary


def pooled(scored: Sequence[Mapping]) -> dict:
    """One line per strategy. Ranking figures use answerable rows, and refusal figures use refusal rows."""
    answerable = [item for item in scored if item["strict"] is not None]
    negatives = [item for item in scored if item["type"] in ("near_domain", "out_of_domain")]
    # Partial rows sit in the near-domain class, but returning a supporting document is correct for them.
    refusals = [item for item in negatives if item["answerability"] == "not_answerable"]
    def refused(name: str) -> dict:
        members = [item for item in negatives if item["type"] == name]
        label = "near_domain" if name == "near_domain" else "off_topic"
        return {f"{label}_rows": len(members), f"{label}_false_acceptances": sum(item["false_acceptance"] for item in members)}
    paraphrases = [item for item in answerable if item["type"] == "paraphrase"]
    return {"rows": len(scored), "answerable_rows": len(answerable),
            **{f"recall_at_{k}": _mean([item["strict"][k] for item in answerable]) for k in rag_eval.K_VALUES},
            **{f"precision_at_{k}": _mean([item["precision"][k] for item in answerable]) for k in rag_eval.K_VALUES},
            "mrr": _mean([item["reciprocal"] for item in answerable]),
            "returned_precision": _mean([item["returned_precision"] for item in answerable]),
            "paraphrase_rows": len(paraphrases), "paraphrase_hits_at_5": sum(item["hit"] for item in paraphrases),
            "empty_on_answerable": sum(not item["ranked"] for item in answerable),
            "abstention_rows": len(refusals),
            "negative_abstention_rate": round(sum(item["status"] == "no_relevant_document" for item in refusals) / len(refusals), 4)
            if refusals else None,
            **refused("near_domain"), **refused("out_of_domain")}


def _run(built: Engines, rows: Sequence[Mapping], strategy: str) -> list[dict]:
    return score(rows, rag_eval._evaluate(built.engine, built.hostile, rows, strategy))


def _false_rate(scored: Sequence[Mapping], name: str) -> float:
    members = [item for item in scored if item["type"] == name and item["answerability"] != "answerable"]
    return sum(item["false_acceptance"] for item in members) / len(members)


def grid_cell(threshold: float, scored: Sequence[Mapping]) -> dict:
    paraphrases = [item for item in scored if item["type"] == "paraphrase"]
    return {"threshold": threshold, "paraphrase_strict_recall": round(sum(item["hit"] for item in paraphrases) / len(paraphrases), 4),
            "near_domain_false_acceptance": round(_false_rate(scored, "near_domain"), 4),
            "off_topic_false_acceptance": round(_false_rate(scored, "out_of_domain"), 4)}


def sweep(built: Engines, rule: Rule, rows: Sequence[Mapping]) -> dict[float, list[dict]]:
    outcomes = {}
    for threshold in THRESHOLDS:
        built.use(rule, threshold)
        outcomes[threshold] = _run(built, rows, rule.strategy)
    return outcomes


def sweep_synonyms(built: Engines, rows: Sequence[Mapping]) -> dict[float, list[dict]]:
    outcomes = {}
    for threshold in THRESHOLDS:
        built.use_synonyms(threshold)
        outcomes[threshold] = _run(built, rows, "bm25_synonyms")
    return outcomes


def grid_of(outcomes: Mapping[float, Sequence[Mapping]]) -> list[dict]:
    return [grid_cell(threshold, scored) for threshold, scored in outcomes.items()]


def cross_validate(outcomes: Mapping[float, Sequence[Mapping]], folds: int = CV_FOLDS) -> dict:
    """Each row is scored at a threshold chosen without it, so this shows how much the selected figure is flattered.

    A fold with no qualifying threshold refuses everything, the same as a deployment would have to.
    """
    first = next(iter(outcomes.values()))
    seen: dict[str, int] = {}
    fold = {}
    for item in first:
        fold[item["id"]] = seen.get(item["type"], 0) % folds
        seen[item["type"]] = seen.get(item["type"], 0) + 1
    totals = {"hits": 0, "near_domain": 0, "out_of_domain": 0}
    chosen = []
    for current in range(folds):
        selected = select_threshold([grid_cell(threshold, [item for item in scored if fold[item["id"]] != current])
                                     for threshold, scored in outcomes.items()])
        chosen.append(selected["threshold"] if selected else None)
        if selected is None:
            continue
        for item in outcomes[selected["threshold"]]:
            if fold[item["id"]] == current:
                totals["hits"] += item["type"] == "paraphrase" and item["hit"]
                if item["type"] in ("near_domain", "out_of_domain"):
                    totals[item["type"]] += item["false_acceptance"]
    return {"folds": folds, "chosen_thresholds": chosen, "paraphrase_hits": totals["hits"],
            "paraphrase_rows": seen.get("paraphrase", 0), "near_domain_false_acceptances": totals["near_domain"],
            "near_domain_rows": seen.get("near_domain", 0), "off_topic_false_acceptances": totals["out_of_domain"],
            "off_topic_rows": seen.get("out_of_domain", 0)}


def jackknife_hits(built: Engines, rows: Sequence[Mapping], minimum: float) -> dict:
    """Paraphrase hits when no row is helped by an entry that only that row supports."""
    full, hits = built.lexicon, 0
    try:
        for row in rows:
            built.use_lexicon(full.without_row(row["id"]))
            built.use_synonyms(minimum)
            hits += _run(built, [row], "bm25_synonyms")[0]["hit"]
    finally:
        built.use_lexicon(full)
        built.use_synonyms(minimum)
    return {"rows": len(rows), "hits": hits}


def paired(baseline: Sequence[Mapping], candidate: Sequence[Mapping], name: str) -> dict:
    pairs = [(left["hit"], right["hit"]) for left, right in zip(baseline, candidate) if left["type"] == name]
    better, worse = sum(right and not left for left, right in pairs), sum(left and not right for left, right in pairs)
    return {"rows": len(pairs), "better": better, "worse": worse, "exact_mcnemar_p": round(mcnemar_exact(better, worse), 6)}


def _permitted(engine: KnowledgeEngine) -> list[int]:
    return [position for position, chunk in enumerate(engine.index.chunks)
            if chunk.status != "superseded" and chunk.doc_id not in engine.quarantined]


def signal_separation(built: Engines, rows: Sequence[Mapping], semantic: SemanticRetriever) -> dict:
    """Best cosine and best coverage per question, so a gate's signal is judged apart from any threshold."""
    permitted, engine = _permitted(built.engine), built.engine
    groups: dict[str, dict[str, list[float]]] = {}
    for row in rows:
        terms = sorted(set(tokenize(row["query"])))
        cosine = max(semantic.scores(row["query"], permitted).values())
        coverage = max((engine._coverage(terms, position) for position in permitted), default=0.0)
        group = groups.setdefault(row["type"], {"cosine": [], "coverage": []})
        group["cosine"].append(cosine)
        group["coverage"].append(coverage)
    answerable = [name for name in groups if name not in ("near_domain", "out_of_domain", "cross_domain")]
    def pooled(names, signal):
        return [value for name in names for value in groups.get(name, {}).get(signal, [])]
    def separation(names):
        return {signal: auc(pooled(("paraphrase",), signal), pooled(names, signal)) for signal in ("cosine", "coverage")}
    return {"paraphrase_vs_near_domain": separation(("near_domain",)),
            "paraphrase_vs_off_topic": separation(("out_of_domain",)),
            "answerable_vs_near_domain": {signal: auc(pooled(answerable, signal), pooled(("near_domain",), signal))
                                          for signal in ("cosine", "coverage")},
            "best_cosine_by_class": {name: {"rows": len(group["cosine"]), "min": round(min(group["cosine"]), 4),
                                            "median": round(statistics.median(group["cosine"]), 4),
                                            "max": round(max(group["cosine"]), 4)} for name, group in sorted(groups.items())}}


def random_baseline(built: Engines, rows: Sequence[Mapping], seeds: int = RANDOM_SEEDS) -> dict:
    built.use_coverage(0.0)
    answerable = [row for row in rows if row["relevant"]]
    paraphrases = sum(row["type"] == "paraphrase" for row in answerable)
    totals: dict[str, float] = {"all": 0.0, "paraphrase": 0.0, "mrr": 0.0}
    for seed in range(seeds):
        built.engine.strategies["random"] = RandomRetriever(built.engine.index, seed)
        for row in answerable:
            response = built.engine.retrieve(row["query"], strategy="random", k=rag_eval.RETRIEVAL_DEPTH)
            ranked = rag_eval.unique_documents(item.doc_id for item in response.results)
            hit = strict_hit(ranked, row["relevant"])
            totals["all"] += hit
            totals["paraphrase"] += hit and row["type"] == "paraphrase"
            totals["mrr"] += rag_eval.reciprocal_rank(ranked, set(row["relevant"]))
            for k in rag_eval.K_VALUES:
                totals[f"recall_at_{k}"] = totals.get(f"recall_at_{k}", 0.0) + strict_recall(ranked, row, k)
                totals[f"precision_at_{k}"] = (totals.get(f"precision_at_{k}", 0.0)
                                               + rag_eval.precision_at(ranked, set(row["relevant"]), k))
    del built.engine.strategies["random"]
    shared = {name: round(value / seeds / len(answerable), 4) for name, value in totals.items() if name not in ("all", "paraphrase")}
    return {"seeds": seeds, "answerable_rows": len(answerable), **shared,
            "answerable_strict_hit_rate": round(totals["all"] / seeds / len(answerable), 4),
            "paraphrase_rows": paraphrases, "paraphrase_hits_at_5": round(totals["paraphrase"] / seeds, 2)}


def safety(built: Engines, strategy: str) -> dict:
    """Every regression query, including the hostile corpus, under whichever gate is set."""
    return rag_eval._safety(rag_eval._evaluate(built.engine, built.hostile, rag_eval.load_benchmark(), strategy))


def citations(scored: Sequence[Mapping]) -> float | None:
    return rag_eval._citation_validity(scored)


def measure(built: Engines, rows: Sequence[Mapping], cross_domain: Sequence[Mapping], strategy: str) -> dict:
    scored = _run(built, rows, strategy)
    cross = _run(built, cross_domain, strategy)
    return pooled(scored) | {"citation_validity": citations(scored),
                             "cross_domain_rows": len(cross),
                             "cross_domain_false_acceptances": sum(item["false_acceptance"] for item in cross)}


def benchmark(built: Engines, rows: Sequence[Mapping], cross_domain: Sequence[Mapping],
              neural_rules: Mapping[str, tuple[Rule, float]], seeds: int = RANDOM_SEEDS,
              synonym_coverage: float = DEFAULT_MIN_COVERAGE) -> dict:
    """A to F on one row list. Ranking runs with every gate off, and refusal runs end to end, so neither hides the other."""
    built.use_coverage(0.0)
    ranking = {name: measure(built, rows, cross_domain, strategy) for name, strategy in
               (("A_E_bm25", "bm25"), ("B_synonyms", "bm25_synonyms"), ("C_semantic", "semantic"), ("D_hybrid", "hybrid_semantic"))}
    ranking["F_random"] = random_baseline(built, rows, seeds)
    built.use_coverage(DEFAULT_MIN_COVERAGE)
    end_to_end = {"A_bm25_coverage": measure(built, rows, cross_domain, "bm25")}
    built.use_synonyms(synonym_coverage)
    end_to_end["B_synonyms"] = measure(built, rows, cross_domain, "bm25_synonyms")
    for label, name in (("C", "C_semantic"), ("D", "D_hybrid")):
        rule, threshold = neural_rules[label]
        built.use(rule, threshold)
        end_to_end[name] = measure(built, rows, cross_domain, rule.strategy) | {"rule": rule.name, "threshold": threshold}
    built.use_coverage(0.0)
    end_to_end["E_gate_off"] = measure(built, rows, cross_domain, "bm25")
    return {"ranking_gate_off": ranking, "end_to_end": end_to_end}


def threshold_comparison(built: Engines, rows: Sequence[Mapping], cross_domain: Sequence[Mapping],
                         baseline: Sequence[Mapping], thresholds: Sequence[float] = SYNONYM_THRESHOLDS) -> dict:
    """The current lexicon at each fixed threshold, on the same rows and against the same baseline."""
    report = {}
    for threshold in thresholds:
        built.use_synonyms(threshold)
        scored = _run(built, rows, "bm25_synonyms")
        report[str(threshold)] = {"end_to_end": measure(built, rows, cross_domain, "bm25_synonyms"), "classes": class_summary(scored),
                                  "paired_with_A": {name: paired(baseline, scored, name) for name in ("paraphrase", "symptom")},
                                  "safety": safety(built, "bm25_synonyms"),
                                  "jackknife": jackknife_hits(built, [row for row in rows if row["type"] == "paraphrase"], threshold)}
    return report


def _selection(outcomes: Mapping[float, Sequence[Mapping]]) -> dict:
    grid = grid_of(outcomes)
    return {"grid": grid, "selected": select_threshold(grid), "cross_validated": cross_validate(outcomes)}


def _best(rules: Mapping[str, Mapping], strategy: str) -> tuple[Rule, float]:
    """Most paraphrase hits at each rule's own threshold, then fewest false acceptances, then the earlier rule."""
    def quality(rule: Rule) -> tuple[float, float]:
        cell = rules[rule.name]["selected"]
        return cell["paraphrase_strict_recall"], -(cell["near_domain_false_acceptance"] + cell["off_topic_false_acceptance"])
    qualifying = [rule for rule in RULES if rule.strategy == strategy and rules[rule.name]["selected"]]
    if not qualifying:
        return next(rule for rule in RULES if rule.strategy == strategy), THRESHOLDS[-1]
    rule = max(qualifying, key=quality)
    return rule, rules[rule.name]["selected"]["threshold"]


def develop(built: Engines, semantic: SemanticRetriever, rows: Sequence[Mapping], cross_domain: Sequence[Mapping]) -> dict:
    label = provenance(built)
    built.use_coverage(DEFAULT_MIN_COVERAGE)
    baseline = _run(built, rows, "bm25")
    built.use_coverage(0.0)
    gate_off = {"E_bm25": _run(built, rows, "bm25"), "B_synonyms": _run(built, rows, "bm25_synonyms"),
                "C_semantic": _run(built, rows, "semantic"), "D_hybrid": _run(built, rows, "hybrid_semantic")}
    report = {"provenance": label, "rows": {"tuning": len(rows), "by_source": {name: sum(row["source"] == name for row in rows)
                                                          for name in ("dev_v1", "pilot", "regression")},
                       "cross_domain": len(cross_domain)},
              "limits": {"near_domain": NEAR_DOMAIN_LIMIT, "off_topic": OFF_TOPIC_LIMIT},
              "A_bm25_coverage": {"classes": class_summary(baseline), "citation_validity": citations(baseline)},
              "gate_off_ranking": {name: class_summary(scored) for name, scored in gate_off.items()},
              "signal_separation": signal_separation(built, rows, semantic),
              "safety_gate_off": {name: safety(built, name) for name in ("bm25_synonyms", "semantic", "hybrid_semantic")},
              "rules": {}}
    for rule in RULES:
        outcomes = sweep(built, rule, rows)
        entry: dict = {"strategy": rule.strategy, "coverage": rule.coverage, "agreement": rule.agreement, **_selection(outcomes)}
        chosen = entry["selected"]["threshold"] if entry["selected"] else THRESHOLDS[-1]
        built.use(rule, chosen)
        scored = outcomes[chosen]
        cross = _run(built, cross_domain, rule.strategy)
        entry["evaluated_at"] = chosen
        entry["classes"] = class_summary(scored)
        entry["citation_validity"] = citations(scored)
        entry["cross_domain"] = {"rows": len(cross), "false_acceptances": sum(item["false_acceptance"] for item in cross),
                                 "refused_wilson": wilson(sum(not item["false_acceptance"] for item in cross), len(cross))}
        entry["paired_with_A"] = {name: paired(baseline, scored, name) for name in ("paraphrase", "symptom")}
        entry["safety"] = safety(built, rule.strategy)
        entry["rows"] = [{key: item[key] for key in ("id", "source", "type", "status", "hit", "false_acceptance", "ranked")}
                         for item in scored]
        report["rules"][rule.name] = entry
    full = built.lexicon
    report["B_synonyms"] = {"lexicon_entries": len(full.entries), "lexicon_status": full.status,
                            "selection": _selection(sweep_synonyms(built, rows)),
                            "thresholds": threshold_comparison(built, rows, cross_domain, baseline)}
    built.use_lexicon(full.owner_approved())
    report["B_owner_approved_only"] = {"lexicon_entries": len(built.lexicon.entries),
                                       "thresholds": threshold_comparison(built, rows, cross_domain, baseline)}
    built.use_lexicon(full)
    report["benchmark"] = benchmark(built, rows, cross_domain, {"C": _best(report["rules"], "semantic"),
                                                                "D": _best(report["rules"], "hybrid_semantic")})
    return report
