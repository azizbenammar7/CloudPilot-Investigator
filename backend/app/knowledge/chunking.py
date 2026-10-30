"""Section-aware chunking with line provenance and stable citations."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from .corpus import Runbook, Section
from .untrusted import HIDDEN_COMMENT, scan_untrusted, strip_invisible

MAX_WORDS = 120
SPLIT_OVERLAP_WORDS = 20
_ITEM = re.compile(r"(?:[-*]|[0-9]+\.)\s")


@dataclass(frozen=True)
class Chunk:
    citation: str
    doc_id: str
    version: str
    title: str
    category: str
    doc_type: str
    status: str
    synthetic: bool
    platforms: tuple[str, ...]
    tags: tuple[str, ...]
    source_name: str
    section: str
    section_slug: str
    ordinal: int
    start_line: int
    end_line: int
    text: str
    content_sha256: str
    injection_signals: tuple[str, ...]

    @property
    def index_text(self) -> str:
        """Short context header so a bare list item still matches its topic."""
        return f"{self.title}\n{self.section}\n{' '.join(self.tags)}\n{self.text}"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _blocks(section: Section) -> list[tuple[int, int, str]]:
    """Split on list items and blank lines. Hidden comments blank out but keep line numbers."""
    visible = HIDDEN_COMMENT.sub(lambda match: "\n" * match.group().count("\n"), "\n".join(section.lines))
    blocks: list[tuple[int, int, list[str]]] = []
    fresh = True
    for offset, raw in enumerate(visible.split("\n")):
        line = strip_invisible(raw).rstrip()
        number = section.start_line + offset
        if not line.strip():
            fresh = True
        elif fresh or _ITEM.match(line):
            blocks.append((number, number, [line]))
            fresh = False
        else:
            start, _, lines = blocks[-1]
            blocks[-1] = (start, number, lines + [line])
    return [(start, end, "\n".join(lines)) for start, end, lines in blocks]


def _windows(text: str) -> list[str]:
    words = text.split()
    if len(words) <= MAX_WORDS:
        return [text]
    step = MAX_WORDS - SPLIT_OVERLAP_WORDS
    return [" ".join(words[start:start + MAX_WORDS]) for start in range(0, len(words) - SPLIT_OVERLAP_WORDS, step)]


def _grouped(blocks: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    groups: list[tuple[int, int, str]] = []
    for start, end, text in blocks:
        windows = _windows(text)
        if len(windows) > 1:
            groups.extend((start, end, window) for window in windows)
        elif groups and len(groups[-1][2].split()) + len(text.split()) <= MAX_WORDS:
            groups[-1] = (groups[-1][0], end, f"{groups[-1][2]}\n{text}")
        else:
            groups.append((start, end, text))
    return groups


def document_signals(book: Runbook) -> tuple[str, ...]:
    """Scan the whole body, because text in a section that yields no chunk must still flag its document."""
    # Titles, tags and reference titles reach results too, so they are as untrusted as the body.
    metadata = "\n".join((book.title, *book.tags, *(item["title"] for item in book.source_references)))
    return tuple(sorted({*scan_untrusted(metadata), *scan_untrusted(book.body)}))


def chunk_runbook(book: Runbook) -> tuple[Chunk, ...]:
    chunks = []
    signals = document_signals(book)
    for section in book.sections:
        slug = _slug(section.name)
        for ordinal, (start, end, text) in enumerate(_grouped(_blocks(section)), start=1):
            chunks.append(Chunk(
                citation=f"{book.doc_id}@{book.version}#{slug}:{ordinal:02d}", doc_id=book.doc_id, version=book.version,
                title=book.title, category=book.category, doc_type=book.doc_type, status=book.status,
                synthetic=book.synthetic, platforms=book.platforms, tags=book.tags, source_name=book.source_name,
                section=section.name, section_slug=slug, ordinal=ordinal, start_line=start, end_line=end, text=text,
                content_sha256=hashlib.sha256(text.encode()).hexdigest(), injection_signals=signals))
    return tuple(chunks)
