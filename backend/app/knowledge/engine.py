"""Query validation, ranking, abstention and document policy for the knowledge engine."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping, Protocol, Sequence

from .. import telemetry
from .chunking import Chunk, chunk_runbook, document_signals
from .corpus import Runbook
from .index import KnowledgeIndex
from .retrievers import BM25Retriever, HybridRetriever, Retriever, TfidfEncoder, VectorRetriever
from .text import tokenize

# Selected on the dev split by rag_eval.tune_gate. A test keeps these in step with that selection.
DEFAULT_STRATEGY = "bm25"
DEFAULT_MIN_COVERAGE = 0.35
MAX_QUERY_CHARS = 1000
MAX_K = 20
MAX_PER_DOCUMENT = 2
FALLBACK_REASONS = frozenset({"runtime_missing", "model_unavailable"})


@dataclass(frozen=True)
class Filters:
    category: str | None = None
    doc_type: str | None = None
    platform: str | None = None
    section: str | None = None


@dataclass(frozen=True)
class RetrievalResult:
    rank: int
    score: float
    score_kind: str
    query_coverage: float
    citation: str
    doc_id: str
    version: str
    title: str
    category: str
    doc_type: str
    status: str
    superseded_by: str
    synthetic: bool
    platforms: tuple[str, ...]
    section: str
    source_name: str
    start_line: int
    end_line: int
    content_sha256: str
    source_references: tuple[dict, ...]
    text: str


@dataclass(frozen=True)
class Conflict:
    doc_id: str
    conflicts_with: str
    counterpart_retrieved: bool


@dataclass(frozen=True)
class RetrievalResponse:
    status: str
    strategy: str
    index_fingerprint: str
    failure_category: str | None = None
    results: tuple[RetrievalResult, ...] = ()
    conflicts: tuple[Conflict, ...] = ()
    withheld_documents: tuple[str, ...] = ()
    superseded_excluded: tuple[str, ...] = ()
    requested_strategy: str | None = None
    fallback_reason: str | None = None


class RelevanceGate(Protocol):
    """Decides whether a ranked chunk is good enough to return. Document policy always runs afterwards.

    One gate serves simultaneous searches, so it holds settings only. Anything a search works out lives in the function
    it returns. `candidates` are the chunks this request's filters admit, and `eligible` are the ones policy can return.
    """

    def for_request(self, query: str, candidates: Sequence[int], eligible: Sequence[int]) -> Callable[[int, float], bool]: ...


@dataclass(frozen=True)
class CoverageGate:
    min_coverage: float

    def for_request(self, query: str, candidates: Sequence[int], eligible: Sequence[int]) -> Callable[[int, float], bool]:
        return lambda position, coverage: coverage >= self.min_coverage


class KnowledgeEngine:
    def __init__(self, books: Sequence[Runbook], *, min_coverage: float = DEFAULT_MIN_COVERAGE,
                 retrievers: Sequence[Retriever] = (), gate: RelevanceGate | None = None,
                 unavailable: Mapping[str, str] | None = None):
        with telemetry.span("knowledge.index.build") as current:
            self.books = {book.doc_id: book for book in books}
            self.index = KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))
            if any(item.index.fingerprint != self.index.fingerprint for item in retrievers):
                raise ValueError("retriever was built on a different index")
            self.min_coverage = min_coverage
            self.gate: RelevanceGate = gate or CoverageGate(min_coverage)
            # One flagged section taints its whole document: neighbours may hold the pretext.
            self.quarantined = frozenset(book.doc_id for book in books if document_signals(book))
            bm25 = BM25Retriever(self.index)
            vector = VectorRetriever(self.index, TfidfEncoder(self.index))
            hybrid = HybridRetriever(self.index, (bm25, vector))
            self.strategies: dict[str, Retriever] = {item.name: item for item in (bm25, vector, hybrid, *retrievers)}
            self.unavailable = dict(unavailable or {})
            if set(self.unavailable.values()) - FALLBACK_REASONS:
                raise ValueError("unknown fallback reason")
            if set(self.unavailable) & set(self.strategies):
                raise ValueError("a registered strategy cannot be unavailable")
            telemetry.attribute(current, "indexed_documents", len(self.books))
            telemetry.attribute(current, "indexed_chunks", len(self.index.chunks))
            telemetry.attribute(current, "outcome", "ok")

    def _reject(self, strategy: object, category: str) -> RetrievalResponse:
        return RetrievalResponse("invalid_request", strategy if isinstance(strategy, str) else "", self.index.fingerprint,
                                 category)

    def _candidates(self, filters: Filters) -> list[int] | None:
        slugs = {chunk.section_slug for chunk in self.index.chunks}
        known = {"category": {chunk.category for chunk in self.index.chunks},
                 "doc_type": {chunk.doc_type for chunk in self.index.chunks},
                 "platform": {name for chunk in self.index.chunks for name in chunk.platforms},
                 "section": slugs}
        if any(getattr(filters, name) is not None and getattr(filters, name) not in values
               for name, values in known.items()):
            return None
        return [position for position, chunk in enumerate(self.index.chunks) if self._admits(chunk, filters)]

    @staticmethod
    def _admits(chunk: Chunk, filters: Filters) -> bool:
        return ((filters.category is None or chunk.category == filters.category)
                and (filters.doc_type is None or chunk.doc_type == filters.doc_type)
                and (filters.platform is None or filters.platform in chunk.platforms)
                and (filters.section is None or chunk.section_slug == filters.section))

    def _eligible(self, candidates: Sequence[int], include_superseded: bool) -> list[int]:
        chunks = self.index.chunks
        return [position for position in candidates if chunks[position].doc_id not in self.quarantined
                and (include_superseded or chunks[position].status != "superseded")]

    def _coverage(self, terms: Sequence[str], position: int) -> float:
        """IDF-weighted share of the query found in a chunk. Used to abstain, not to rank."""
        counts = self.index.term_counts[position]
        total = sum(self.index.idf(term) for term in terms)
        return sum(self.index.idf(term) for term in terms if term in counts) / total if total else 0.0

    def _result(self, rank: int, position: int, score: float, kind: str, coverage: float) -> RetrievalResult:
        chunk = self.index.chunks[position]
        book = self.books[chunk.doc_id]
        return RetrievalResult(
            rank=rank, score=round(score, 6), score_kind=kind, query_coverage=round(coverage, 4), citation=chunk.citation,
            doc_id=chunk.doc_id, version=chunk.version, title=chunk.title, category=chunk.category,
            doc_type=chunk.doc_type, status=chunk.status, superseded_by=book.superseded_by, synthetic=chunk.synthetic,
            platforms=chunk.platforms, section=chunk.section, source_name=chunk.source_name,
            start_line=chunk.start_line, end_line=chunk.end_line, content_sha256=chunk.content_sha256,
            source_references=book.source_references, text=chunk.text)

    def _conflicts(self, results: Sequence[RetrievalResult]) -> tuple[Conflict, ...]:
        retrieved = {result.doc_id for result in results}
        return tuple(Conflict(doc_id, other, other in retrieved) for doc_id in sorted(retrieved)
                     for other in self.books[doc_id].conflicts_with)

    def _search(self, query: object, strategy: str, k: int, filters: Filters, include_superseded: bool) -> RetrievalResponse:
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
            return self._reject(strategy, "invalid_query")
        fallback = self.unavailable.get(strategy) if isinstance(strategy, str) else None
        if strategy not in self.strategies and fallback is None:
            return self._reject(strategy, "invalid_strategy")
        if type(k) is not int or not 1 <= k <= MAX_K:
            return self._reject(strategy, "invalid_k")
        tokens = tokenize(query)
        if not tokens:
            return self._reject(strategy, "invalid_query")
        candidates = self._candidates(filters)
        if candidates is None:
            return self._reject(strategy, "invalid_filter")
        # A strategy that cannot run answers lexically, under the lexical gate, and says so. It never borrows a looser gate.
        executed = DEFAULT_STRATEGY if fallback else strategy
        retriever, gate = self.strategies[executed], CoverageGate(self.min_coverage) if fallback else self.gate
        terms = sorted(set(tokens))
        accepts = gate.for_request(query, candidates, self._eligible(candidates, include_superseded))
        results: list[RetrievalResult] = []
        withheld, superseded, per_document = set(), set(), {}
        for position, score in retriever.rank(tokens, query, candidates):
            coverage = self._coverage(terms, position)
            if not accepts(position, coverage):
                continue
            chunk = self.index.chunks[position]
            if chunk.doc_id in self.quarantined:
                withheld.add(chunk.doc_id)
            elif chunk.status == "superseded" and not include_superseded:
                superseded.add(chunk.doc_id)
            elif len(results) < k and per_document.get(chunk.doc_id, 0) < MAX_PER_DOCUMENT:
                per_document[chunk.doc_id] = per_document.get(chunk.doc_id, 0) + 1
                results.append(self._result(len(results) + 1, position, score, retriever.score_kind, coverage))
        return RetrievalResponse("ok" if results else "no_relevant_document", executed, self.index.fingerprint,
                                 results=tuple(results), conflicts=self._conflicts(results),
                                 withheld_documents=tuple(sorted(withheld)), superseded_excluded=tuple(sorted(superseded)),
                                 requested_strategy=strategy if fallback else None, fallback_reason=fallback)

    def retrieve(self, query: object, *, strategy: str = DEFAULT_STRATEGY, k: int = 5, filters: Filters = Filters(),
                 include_superseded: bool = False) -> RetrievalResponse:
        """Never raises for caller input. A failure returns an empty, categorised response."""
        with telemetry.span("knowledge.retrieve") as current:
            try:
                response = self._search(query, strategy, k, filters, include_superseded)
            except Exception:
                response = RetrievalResponse("failed", strategy if isinstance(strategy, str) else "",
                                             self.index.fingerprint, "internal_error")
                telemetry.mark_error(current)
            telemetry.attribute(current, "retrieval_strategy", response.strategy)
            telemetry.attribute(current, "retrieval_outcome", response.status)
            telemetry.attribute(current, "failure_category", response.failure_category)
            telemetry.attribute(current, "retrieval_fallback", response.fallback_reason)
            telemetry.attribute(current, "returned_chunks", len(response.results))
            telemetry.attribute(current, "withheld_documents", len(response.withheld_documents))
            return response
