"""Context-aware synonyms for BM25. Nothing here runs unless a caller asks for it by name.

An entry maps a query phrase to corpus words, and only inside the listed runbook categories, so `RAM` can mean memory
in a memory runbook without meaning anything elsewhere. Expansion widens ranking. For the gate, a synonym only credits
the original query term it stands for: the denominator stays the original query, so adding expansions cannot raise
coverage above what the words the person typed could earn. The stored list records whether its owner has reviewed it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .index import KnowledgeIndex
from .retrievers import Ranking, _ordered, bm25_term
from .text import tokenize

LEXICON_FILE = Path(__file__).resolve().parents[2] / "evaluation" / "rag_v2" / "sre_synonyms_v1.json"
SYNONYM_WEIGHT = 0.5


@dataclass(frozen=True)
class Synonym:
    id: str
    terms: tuple[str, ...]
    expansions: tuple[str, ...]
    categories: frozenset[str]
    evidence: tuple[str, ...]


def _entry(raw: Mapping) -> Synonym:
    if not raw.get("id"):
        raise ValueError("entry has no id")
    terms = tuple(tokenize(raw["phrase"]))
    if not terms:
        raise ValueError(f"{raw['id']}: phrase holds no searchable term")
    expansions = tuple(dict.fromkeys(term for word in raw["expansions"] for term in tokenize(word)))
    if not expansions:
        raise ValueError(f"{raw['id']}: no expansion")
    if set(expansions) & set(terms):
        raise ValueError(f"{raw['id']}: an expansion repeats the phrase itself")
    if not raw["categories"]:
        raise ValueError(f"{raw['id']}: no categories, so no context")
    if not raw["evidence"]:
        raise ValueError(f"{raw['id']}: no evidence rows")
    return Synonym(raw["id"], terms, expansions, frozenset(raw["categories"]), tuple(raw["evidence"]))


class Lexicon:
    def __init__(self, entries: Sequence[Synonym], status: str = "unreviewed"):
        self.entries, self.status = tuple(entries), status
        if len({entry.id for entry in self.entries}) != len(self.entries):
            raise ValueError("duplicate entry id")

    @classmethod
    def from_entries(cls, entries: Iterable[Mapping]) -> "Lexicon":
        return cls([_entry(item) for item in entries])

    @classmethod
    def load(cls, path: Path = LEXICON_FILE) -> "Lexicon":
        document = json.loads(path.read_text(encoding="utf-8"))
        return cls([_entry(item) for item in document["entries"]], document["status"])

    def matches(self, tokens: Sequence[str]) -> tuple[Synonym, ...]:
        """Entries whose terms appear next to each other in the query."""
        def present(terms: tuple[str, ...]) -> bool:
            return any(tuple(tokens[start:start + len(terms)]) == terms for start in range(len(tokens) - len(terms) + 1))
        return tuple(entry for entry in self.entries if present(entry.terms))

    def without_row(self, row_id: str) -> "Lexicon":
        """A jackknife: drops entries that only this row supports, so a row cannot be helped by its own memorised words."""
        return Lexicon([entry for entry in self.entries if set(entry.evidence) != {row_id}], self.status)


def require_corpus_terms(lexicon: Lexicon, index: KnowledgeIndex) -> None:
    categories = {chunk.category for chunk in index.chunks}
    for entry in lexicon.entries:
        if entry.categories - categories:
            raise ValueError(f"{entry.id}: unknown categories")
        if not all(term in index.document_frequency for term in entry.expansions):
            raise ValueError(f"{entry.id}: an expansion is not in the corpus")


class SynonymRetriever:
    """BM25 on the query, plus a discounted score for expansions in the chunks where the entry applies."""
    name = "bm25_synonyms"
    score_kind = "bm25_synonyms"

    def __init__(self, index: KnowledgeIndex, lexicon: Lexicon):
        self.index, self.lexicon = index, lexicon

    def rank(self, tokens: Sequence[str], query: str, candidates: Iterable[int]) -> Ranking:
        terms, matched, scores = sorted(set(tokens)), self.lexicon.matches(tokens), {}
        for position in candidates:
            category = self.index.chunks[position].category
            extra = sorted({term for entry in matched if category in entry.categories for term in entry.expansions} - set(terms))
            score = sum(bm25_term(self.index, position, term) for term in terms)
            score += SYNONYM_WEIGHT * sum(bm25_term(self.index, position, term) for term in extra)
            if score > 0:
                scores[position] = score
        return _ordered(scores)


class SynonymCoverageGate:
    """Coverage of the original query, where an applicable synonym in the chunk counts as finding the word it replaces."""

    def __init__(self, index: KnowledgeIndex, lexicon: Lexicon, min_coverage: float):
        self.index, self.lexicon, self.min_coverage = index, lexicon, min_coverage
        self._query: str | None = None
        self._terms: tuple[str, ...] = ()
        self._matched: tuple[Synonym, ...] = ()

    def credited_coverage(self, query: str, position: int) -> float:
        if query != self._query:
            tokens = tokenize(query)
            self._query, self._terms, self._matched = query, tuple(sorted(set(tokens))), self.lexicon.matches(tokens)
        counts, category = self.index.term_counts[position], self.index.chunks[position].category
        found = {term for term in self._terms if term in counts}
        for entry in self._matched:
            if category in entry.categories and any(term in counts for term in entry.expansions):
                found.update(entry.terms)
        total = sum(self.index.idf(term) for term in self._terms)
        return sum(self.index.idf(term) for term in found) / total if total else 0.0

    def accepts(self, query: str, position: int, coverage: float) -> bool:
        return self.credited_coverage(query, position) >= self.min_coverage
