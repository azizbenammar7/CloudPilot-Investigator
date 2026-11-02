"""Ranking strategies. Each returns (chunk position, score) pairs, best first.

Scores are comparable only within one strategy and one query. They are not probabilities.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Hashable, Iterable, Mapping, Protocol, Sequence

from .index import KnowledgeIndex
from .text import tokenize

Ranking = list[tuple[int, float]]
K1, B = 1.5, 0.75
RRF_K = 60
_CHAR_NGRAM = 4
_UNIT_TOLERANCE = 1e-3


class Retriever(Protocol):
    name: str
    score_kind: str
    index: KnowledgeIndex

    def rank(self, tokens: Sequence[str], query: str, candidates: Iterable[int]) -> Ranking: ...


class VectorEncoder(Protocol):
    """Seam for a future local embedding model. A dense vector is a mapping of dimension to value."""
    name: str
    score_kind: str

    def encode(self, text: str) -> Mapping[Hashable, float]: ...


class EmbeddingProvider(Protocol):
    """A local embedding model. Documents and queries are separate because some models format them differently."""
    identity: Mapping[str, str]
    dimension: int

    def encode_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...

    def encode_query(self, text: str) -> Sequence[float]: ...


def _ordered(scores: dict[int, float]) -> Ranking:
    # Chunks are sorted by citation, so position is the deterministic tie-break.
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def bm25_term(index: KnowledgeIndex, position: int, term: str) -> float:
    frequency = index.term_counts[position].get(term, 0)
    if not frequency:
        return 0.0
    norm = 1 - B + B * index.lengths[position] / index.average_length
    return index.idf(term) * frequency * (K1 + 1) / (frequency + K1 * norm)


class BM25Retriever:
    name = "bm25"
    score_kind = "bm25"

    def __init__(self, index: KnowledgeIndex):
        self.index = index

    def rank(self, tokens: Sequence[str], query: str, candidates: Iterable[int]) -> Ranking:
        scores = {}
        # Sorted: float addition is order-sensitive and set order changes with PYTHONHASHSEED.
        terms = sorted(set(tokens))
        for position in candidates:
            score = sum(bm25_term(self.index, position, term) for term in terms)
            if score > 0:
                scores[position] = score
        return _ordered(scores)


def _features(text: str) -> Counter:
    """Word stems plus character n-grams, which catch partial matches inside compound identifiers."""
    features = Counter()
    for token in tokenize(text):
        features[f"w:{token}"] += 1
        bounded = f"#{token}#"
        features.update(f"c:{bounded[start:start + _CHAR_NGRAM]}" for start in range(len(bounded) - _CHAR_NGRAM + 1))
    return features


def _unit(vector: Mapping[Hashable, float]) -> dict[Hashable, float]:
    length = math.sqrt(sum(value * value for value in vector.values()))
    return {key: value / length for key, value in vector.items()} if length else {}


class TfidfEncoder:
    """A lexical sparse vector. It matches spelling, not meaning, so it is not a semantic model."""
    name = "tfidf_vector"
    score_kind = "tfidf_cosine"

    def __init__(self, index: KnowledgeIndex):
        documents = [_features(chunk.index_text) for chunk in index.chunks]
        frequency = Counter(feature for document in documents for feature in document)
        self._idf = {feature: math.log((1 + len(documents)) / (1 + count)) + 1 for feature, count in frequency.items()}

    def encode(self, text: str) -> dict[str, float]:
        return {feature: (1 + math.log(count)) * self._idf[feature]
                for feature, count in _features(text).items() if feature in self._idf}


class VectorRetriever:
    def __init__(self, index: KnowledgeIndex, encoder: VectorEncoder):
        self.name, self.score_kind, self.index = encoder.name, encoder.score_kind, index
        self._encoder = encoder
        self._vectors = tuple(_unit(encoder.encode(chunk.index_text)) for chunk in index.chunks)

    def rank(self, tokens: Sequence[str], query: str, candidates: Iterable[int]) -> Ranking:
        vector = _unit(self._encoder.encode(query))
        scores = {}
        for position in candidates:
            target = self._vectors[position]
            score = sum(value * target.get(key, 0.0) for key, value in vector.items())
            if score > 0:
                scores[position] = score
        return _ordered(scores)


def _checked(vector: Sequence[float], dimension: int) -> tuple[float, ...]:
    values = tuple(float(value) for value in vector)
    if len(values) != dimension:
        raise ValueError("vector has the wrong dimension")
    if not all(math.isfinite(value) for value in values):
        raise ValueError("vector is not finite")
    if abs(math.sumprod(values, values) - 1) > _UNIT_TOLERANCE:
        raise ValueError("vector is not unit length")
    return values


class SemanticRetriever:
    """Cosine ranking over vectors encoded elsewhere. A malformed vector is refused, never ranked."""
    name = "semantic"
    score_kind = "cosine"

    def __init__(self, index: KnowledgeIndex, provider: EmbeddingProvider, vectors: Sequence[Sequence[float]]):
        if len(vectors) != len(index.chunks):
            raise ValueError("vector count does not match the index")
        self.index, self._provider = index, provider
        self._vectors = tuple(_checked(vector, provider.dimension) for vector in vectors)

    def scores(self, query: str, candidates: Iterable[int]) -> dict[int, float]:
        vector = _checked(self._provider.encode_query(query), self._provider.dimension)
        return {position: math.sumprod(vector, self._vectors[position]) for position in candidates}

    def rank(self, tokens: Sequence[str], query: str, candidates: Iterable[int]) -> Ranking:
        return _ordered({position: score for position, score in self.scores(query, candidates).items() if score > 0})


class HybridRetriever:
    """Reciprocal rank fusion. It reads ranks only, so BM25 and cosine scales never mix."""
    name = "hybrid_rrf"
    score_kind = "rrf_fusion"

    def __init__(self, index: KnowledgeIndex, retrievers: Sequence[Retriever], rrf_k: int = RRF_K):
        self.index, self.retrievers, self.rrf_k = index, tuple(retrievers), rrf_k

    def rank(self, tokens: Sequence[str], query: str, candidates: Iterable[int]) -> Ranking:
        members = tuple(candidates)
        scores: dict[int, float] = {}
        for retriever in self.retrievers:
            for rank, (position, _) in enumerate(retriever.rank(tokens, query, members), start=1):
                scores[position] = scores.get(position, 0.0) + 1 / (self.rrf_k + rank)
        return _ordered(scores)
