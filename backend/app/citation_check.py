"""Offline citation-reference checks for free-text investigation reports (Phase 2.1).

Question answered: does each runbook citation written in a report resolve against the authoritative runbook index?
A `valid` result means only that the identifier names a chunk that exists. It says nothing about whether that chunk is
relevant to the incident, supports the sentence around it, or was retrieved in the same session (the Phase 2.2 ledger).

Grammar and resolution are the existing ones (`grounding._CITATION`, `grounding.resolve_citation`); packet items keep
their own, stricter check in `grounding.validate_packet`. Pure and deterministic: no network, no database, no LLM, no
logging, no telemetry. Results never contain report text: unresolved tokens are reported by offset only, and only
identifiers taken from the index are ever named.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass

from .knowledge.chunking import Chunk, chunk_runbook
from .knowledge.corpus import load_corpus
from .knowledge.grounding import _CITATION, CitationError, resolve_citation
from .knowledge.index import KnowledgeIndex

STATUSES = ("valid", "malformed", "unknown", "inconsistent", "unverifiable")
REASONS = {
    "valid": ("resolved",),
    "malformed": ("syntax", "lookalike_characters"),
    "unknown": ("unknown_document",),
    "inconsistent": ("version_mismatch", "unknown_section", "unknown_ordinal", "noncanonical_ordinal"),
    "unverifiable": ("source_unavailable", "source_set_mismatch", "resolution_error"),
}
MAX_REPORT_CHARS = 200_000

# A token is a maximal run between whitespace, brackets, quotes, list separators and Markdown emphasis. None of these
# characters can occur in a citation, so splitting on them never cuts one.
_TOKEN = re.compile(r"[^\s()\[\]{}<>\"'`,;|*_~‘’“”«»]+")
_EDGE = ".:!?"
# Something that looks like a document ID (letters, hyphenated parts, a three-digit suffix) directly before '@' or '#'.
# Searched only in a short window before each mark, so the cost per mark is bounded whatever the token length.
_DOC_TAIL = re.compile(r"[A-Za-z]{2,4}(?:-[A-Za-z0-9]+)*-[0-9]{3}\Z")
_MARK = re.compile(r"[@#]")
_WINDOW = 64


@dataclass(frozen=True)
class CitationFinding:
    """One citation-like token. `start`/`end` index the caller's own report; no report text is copied here."""
    start: int
    end: int
    status: str
    reason: str
    citation: str | None = None      # the index's own citation string; set only when status is "valid"
    doc_id: str | None = None        # set only when the document is in the authoritative index
    notes: tuple[str, ...] = ()      # "superseded_document", "quarantined_document" (valid citations only)
    duplicate_of: int | None = None  # index of the earlier finding with the identical token


@dataclass(frozen=True)
class CitationReport:
    findings: tuple[CitationFinding, ...]
    input_errors: tuple[str, ...]
    source_fingerprint: str | None   # fingerprint of the index the citations were resolved against
    source_set_asserted: bool        # the caller stated which source set the report was written against

    def summary(self) -> dict:
        """Content-free counts, safe to log or store."""
        by_status = {status: 0 for status in STATUSES}
        by_reason: dict[str, int] = {}
        for finding in self.findings:
            by_status[finding.status] += 1
            by_reason[finding.reason] = by_reason.get(finding.reason, 0) + 1
        duplicates = sum(finding.duplicate_of is not None for finding in self.findings)
        return {"citations_examined": len(self.findings), "unique_citations": len(self.findings) - duplicates,
                "duplicates": duplicates, "by_status": by_status, "by_reason": dict(sorted(by_reason.items())),
                "input_errors": list(self.input_errors), "source_fingerprint": self.source_fingerprint,
                "source_set_asserted": self.source_set_asserted}

    def to_dict(self) -> dict:
        return {"findings": [asdict(finding) for finding in self.findings], **self.summary()}


def load_authoritative_index() -> KnowledgeIndex | None:
    """The index retrieval serves (same chunks, same fingerprint), built from the shipped corpus. None if it cannot load."""
    try:
        return KnowledgeIndex(chunk for book in load_corpus() for chunk in chunk_runbook(book))
    except Exception:
        return None


def _fold(token: str) -> str:
    """Lookalike-insensitive form used only to recognise attempted citations, never to resolve them."""
    folded = unicodedata.normalize("NFKC", token)
    return "".join("-" if unicodedata.category(char) == "Pd" else char for char in folded
                   if unicodedata.category(char) != "Cf")


def _citation_shaped(text: str) -> bool:
    return any(_DOC_TAIL.search(text, max(0, mark.start() - _WINDOW), mark.start()) for mark in _MARK.finditer(text))


def _tokens(report: str):
    """Yields (start, end, kind) for each well-formed citation ("citation") or attempted citation ("syntax",
    "lookalike_characters"). Anything else is ordinary text and is not a citation."""
    for match in _TOKEN.finditer(report):
        start, end = match.span()
        while start < end and report[start] in _EDGE:
            start += 1
        while end > start and report[end - 1] in _EDGE:
            end -= 1
        token = report[start:end]
        if not token:
            continue
        if _CITATION.fullmatch(token):
            yield start, end, "citation"
            continue
        folded = token if token.isascii() else _fold(token)
        if "@" not in folded and "#" not in folded:
            continue
        if _CITATION.fullmatch(folded):
            yield start, end, "lookalike_characters"
        elif _citation_shaped(folded):
            yield start, end, "syntax"


def _chunk_reason(index: KnowledgeIndex, doc_id: str, fragment: str) -> str:
    """Why a citation to a known document and version names no chunk. Never matches approximately."""
    slug, ordinal = fragment.rsplit(":", 1)
    ordinals = {chunk.ordinal for chunk in index.chunks if chunk.doc_id == doc_id and chunk.section_slug == slug}
    if not ordinals:
        return "unknown_section"
    # String comparison: an ordinal can be thousands of digits long, beyond int() conversion limits.
    return "noncanonical_ordinal" if (ordinal.lstrip("0") or "0") in {str(value) for value in ordinals} else "unknown_ordinal"


def _resolve(token: str, index: KnowledgeIndex | None, fingerprint_ok: bool) -> tuple:
    """(status, reason, citation, doc_id, notes) for a token that already matches the citation grammar."""
    if index is None:
        return "unverifiable", "source_unavailable", None, None, ()
    if not fingerprint_ok:
        return "unverifiable", "source_set_mismatch", None, None, ()
    try:
        chunk = resolve_citation(index, token)
    except CitationError as error:
        doc_id, fragment = token.split("@", 1)[0], token.split("#", 1)[1]
        if error.code == "unknown_document":
            return "unknown", "unknown_document", None, None, ()
        if error.code == "version_mismatch":  # doc_id is confirmed present in the index by now
            return "inconsistent", "version_mismatch", None, doc_id, ()
        if error.code == "unknown_chunk":
            return "inconsistent", _chunk_reason(index, doc_id, fragment), None, doc_id, ()
        return "malformed", "syntax", None, None, ()
    except Exception:
        return "unverifiable", "resolution_error", None, None, ()
    if type(chunk) is not Chunk or chunk.citation != token:
        # The resolver answered with a different chunk than was cited: never pass that off as a match.
        return "unverifiable", "resolution_error", None, None, ()
    notes = tuple(note for note, applies in (("quarantined_document", bool(chunk.injection_signals)),
                                             ("superseded_document", chunk.status == "superseded")) if applies)
    return "valid", "resolved", chunk.citation, chunk.doc_id, notes


def _source(index: object, expected_fingerprint: object) -> tuple[KnowledgeIndex | None, str | None, bool, tuple]:
    # Exactly KnowledgeIndex: a subclass could override lookups and must not count as the authority.
    if type(index) is not KnowledgeIndex:
        return None, None, True, ()
    fingerprint = index.fingerprint
    if expected_fingerprint is None:
        return index, fingerprint, True, ()
    if type(expected_fingerprint) is not str or not expected_fingerprint:
        return index, fingerprint, False, ("fingerprint_invalid",)
    return index, fingerprint, expected_fingerprint == fingerprint, ()


def check_report(report: object, index: object, *, expected_fingerprint: object = None) -> CitationReport:
    """Classify every citation in `report` against `index`. Never raises; fails closed.

    `index` is the authoritative KnowledgeIndex (see `load_authoritative_index`); anything else makes every well-formed
    citation `unverifiable`. `expected_fingerprint`, when given, is the index fingerprint the report was written
    against: if it differs from `index.fingerprint`, resolution against this index would not be authoritative, so
    well-formed citations are `unverifiable`. Syntax is judged regardless of the source.
    """
    asserted = expected_fingerprint is not None
    if type(report) is not str:
        return CitationReport((), ("report_not_text",), None, asserted)
    if len(report) > MAX_REPORT_CHARS:
        return CitationReport((), ("report_too_large",), None, asserted)
    try:
        source, fingerprint, fingerprint_ok, errors = _source(index, expected_fingerprint)
        findings: list[CitationFinding] = []
        first: dict[str, int] = {}
        resolved: dict[str, tuple] = {}
        for start, end, kind in _tokens(report):
            token = report[start:end]
            if kind == "citation":
                if token not in resolved:
                    resolved[token] = _resolve(token, source, fingerprint_ok)
                status, reason, citation, doc_id, notes = resolved[token]
            else:
                status, reason, citation, doc_id, notes = "malformed", kind, None, None, ()
            findings.append(CitationFinding(start, end, status, reason, citation, doc_id, notes, first.get(token)))
            first.setdefault(token, len(findings) - 1)
        return CitationReport(tuple(findings), errors, fingerprint, asserted)
    except Exception:
        return CitationReport((), ("checker_failure",), None, asserted)
