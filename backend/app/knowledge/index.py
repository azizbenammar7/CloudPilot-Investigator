"""In-memory lexical index. Brute force is sufficient for a corpus of this size."""
from __future__ import annotations

import hashlib
import math
from collections import Counter
from typing import Iterable

from .chunking import Chunk
from .text import tokenize


class KnowledgeIndex:
    def __init__(self, chunks: Iterable[Chunk]):
        self.chunks: tuple[Chunk, ...] = tuple(sorted(chunks, key=lambda chunk: chunk.citation))
        self.by_citation = {chunk.citation: chunk for chunk in self.chunks}
        self.versions = {chunk.doc_id: chunk.version for chunk in self.chunks}
        self.term_counts = tuple(Counter(tokenize(chunk.index_text)) for chunk in self.chunks)
        self.lengths = tuple(sum(counts.values()) for counts in self.term_counts)
        self.average_length = sum(self.lengths) / len(self.lengths) if self.lengths else 0.0
        self.document_frequency = Counter(term for counts in self.term_counts for term in counts)
        self.max_idf = self._idf(0)
        self.fingerprint = hashlib.sha256(
            "\n".join(f"{chunk.citation} {chunk.content_sha256}" for chunk in self.chunks).encode()).hexdigest()

    def _idf(self, frequency: int) -> float:
        return math.log(1 + (len(self.chunks) - frequency + 0.5) / (frequency + 0.5))

    def idf(self, term: str) -> float:
        """Unknown terms weigh the most: an off-corpus word is strong evidence of an off-corpus question."""
        frequency = self.document_frequency.get(term, 0)
        return self._idf(frequency) if frequency else self.max_idf
