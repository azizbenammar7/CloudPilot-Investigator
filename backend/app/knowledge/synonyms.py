"""Context-aware synonyms for BM25. Nothing here runs unless a caller asks for it by name.

An entry maps a query phrase to corpus words, and only inside the listed runbook categories, so `RAM` can mean memory
in a memory runbook without meaning anything elsewhere. An entry can also require or forbid words in the query itself. Expansion widens ranking. For the gate, a synonym only credits
the original query term it stands for: the denominator stays the original query, so adding expansions cannot raise
coverage above what the words the person typed could earn. The stored list records whether its owner has reviewed it.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

from .index import KnowledgeIndex
from .retrievers import Ranking, _ordered, bm25_term
from .text import normalize, stem, tokenize

_LEXICONS = Path(__file__).resolve().parents[2] / "evaluation" / "rag_v2"
LEXICON_FILE = _LEXICONS / "sre_synonyms_v2.json"
LEXICON_V1_FILE = _LEXICONS / "sre_synonyms_v1.json"
OWNER_APPROVED = "owner_approved"
CONDITIONAL = "conditional_awaiting_owner_confirmation"
_WORD = re.compile(r"[^\W_]+")
SYNONYM_WEIGHT = 0.5


@dataclass(frozen=True)
class Synonym:
    id: str
    terms: tuple[str, ...]
    expansions: tuple[str, ...]
    categories: frozenset[str]
    evidence: tuple[str, ...]
    requires_any: frozenset[str] = frozenset()
    excludes: frozenset[str] = frozenset()
    review: str = ""
    words: tuple[str, ...] = ()


def _stems(text: str) -> tuple[str, ...]:
    """Every word, stopwords included, so a reviewed phrase cannot match with its small words removed."""
    return tuple(stem(word) for word in _WORD.findall(normalize(text)))


def _condition(raw: Mapping, field: str) -> frozenset[str]:
    words = raw.get(field, ())
    terms = {word: tokenize(word) for word in words}
    if not all(terms.values()):
        raise ValueError(f"{raw['id']}: a {field} condition holds no searchable term")
    return frozenset(term for found in terms.values() for term in found)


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
    return Synonym(raw["id"], terms, expansions, frozenset(raw["categories"]), tuple(raw["evidence"]),
                   _condition(raw, "requires_any"), _condition(raw, "excludes"), raw.get("review", ""), _stems(raw["phrase"]))


class Lexicon:
    def __init__(self, entries: Sequence[Synonym], status: str = "unreviewed", version: str = "", sha256: str = ""):
        self.entries, self.status, self.version, self.sha256 = tuple(entries), status, version, sha256
        if len({entry.id for entry in self.entries}) != len(self.entries):
            raise ValueError("duplicate entry id")

    @classmethod
    def from_entries(cls, entries: Iterable[Mapping]) -> "Lexicon":
        return cls([_entry(item) for item in entries])

    @classmethod
    def load(cls, path: Path = LEXICON_FILE) -> "Lexicon":
        content = path.read_bytes()
        document = json.loads(content)
        return cls([_entry(item) for item in document["entries"]], document["status"], document["version"],
                   hashlib.sha256(content).hexdigest())

    def _with(self, entries: Iterable[Synonym]) -> "Lexicon":
        return Lexicon(list(entries), self.status, self.version, self.sha256)

    def matches(self, query: str) -> tuple[Synonym, ...]:
        """Entries whose phrase appears in the query and whose context conditions hold."""
        tokens, words = tokenize(query), _stems(query)
        found = set(tokens)
        def present(entry: Synonym) -> bool:
            if len(entry.words) == 1:
                return entry.terms[0] in found
            size = len(entry.words)
            return any(words[start:start + size] == entry.words for start in range(len(words) - size + 1))
        def in_context(entry: Synonym) -> bool:
            return (not entry.requires_any or bool(found & entry.requires_any)) and not found & entry.excludes
        return tuple(entry for entry in self.entries if present(entry) and in_context(entry))

    def owner_approved(self) -> "Lexicon":
        return self._with(entry for entry in self.entries if entry.review == OWNER_APPROVED)

    def without_row(self, row_id: str) -> "Lexicon":
        """A jackknife: drops entries that only this row supports, so a row cannot be helped by its own memorised words."""
        return self._with(entry for entry in self.entries if set(entry.evidence) != {row_id})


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
        terms, matched, scores = sorted(set(tokens)), self.lexicon.matches(query), {}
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

    def _credit(self, query: str) -> Callable[[int], float]:
        terms, matched = frozenset(tokenize(query)), self.lexicon.matches(query)
        total = sum(self.index.idf(term) for term in sorted(terms))
        def credit(position: int) -> float:
            counts, category = self.index.term_counts[position], self.index.chunks[position].category
            found = {term for term in terms if term in counts}
            for entry in matched:
                if category in entry.categories and any(term in counts for term in entry.expansions):
                    found.update(entry.terms)
            return sum(self.index.idf(term) for term in sorted(found)) / total if total else 0.0
        return credit

    def credited_coverage(self, query: str, position: int) -> float:
        return self._credit(query)(position)

    def for_request(self, query: str, candidates: Sequence[int], eligible: Sequence[int]) -> Callable[[int, float], bool]:
        credit = self._credit(query)
        return lambda position, coverage: credit(position) >= self.min_coverage
