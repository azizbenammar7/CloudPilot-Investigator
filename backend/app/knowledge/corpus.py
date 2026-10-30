"""Strict parser and validator for versioned Markdown runbooks with TOML frontmatter."""
from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
RUNBOOK_DIR = Path(__file__).resolve().parents[2] / "knowledge" / "runbooks"
BANNER = "> **SYNTHETIC RUNBOOK.**"
MAX_DOCUMENT_BYTES = 64 * 1024
REQUIRED_SECTIONS = ("Symptoms", "Preconditions", "Diagnostic Procedures", "Safe Recommended Actions",
                     "Contraindications and Limitations")
CATEGORIES = frozenset({"kubernetes-crashloop", "memory-pressure", "timeout-regression", "database-saturation",
                        "dns", "tls-certificate", "high-latency", "external-dependency",
                        "deployment-regression", "network", "evidence-quality"})
DOC_TYPES = frozenset({"runbook", "troubleshooting-guide", "diagnostic-procedure"})
STATUSES = frozenset({"active", "superseded"})
_REQUIRED = {"id", "version", "title", "category", "doc_type", "status", "synthetic", "platforms", "tags", "owner",
             "last_reviewed", "source_references"}
_OPTIONAL = {"supersedes", "superseded_by", "conflicts_with"}
_ID = re.compile(r"[A-Z]{2,4}(?:-[A-Z0-9]+)+-[0-9]{3}")
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")


class CorpusError(ValueError):
    """A document failed validation. `code` is a stable, content-free failure category."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Section:
    name: str
    heading_line: int
    start_line: int
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Runbook:
    doc_id: str
    version: str
    title: str
    category: str
    doc_type: str
    status: str
    synthetic: bool
    platforms: tuple[str, ...]
    tags: tuple[str, ...]
    owner: str
    last_reviewed: str
    source_references: tuple[dict, ...]
    supersedes: tuple[str, ...]
    superseded_by: str
    conflicts_with: tuple[str, ...]
    source_name: str
    sections: tuple[Section, ...]
    body: str
    content_sha256: str


def _strings(meta: dict, field: str, *, required: bool) -> tuple[str, ...]:
    value = meta.get(field, [])
    if (not isinstance(value, list) or (required and not value)
            or not all(isinstance(item, str) and item for item in value)):
        raise CorpusError("invalid_field_type", field)
    return tuple(value)


def _text(meta: dict, field: str) -> str:
    value = meta[field]
    if not isinstance(value, str) or not value.strip():
        raise CorpusError("invalid_field_type", field)
    return value


def _references(meta: dict) -> tuple[dict, ...]:
    references = meta["source_references"]
    if not isinstance(references, list) or not references:
        raise CorpusError("invalid_source_reference", "at least one reference is required")
    for item in references:
        expected = {"kind", "title", "path"} if isinstance(item, dict) and item.get("kind") == "repo-doc" else {"kind", "title"}
        if (not isinstance(item, dict) or set(item) != expected or item.get("kind") not in ("repo-doc", "public-concept")
                or not all(isinstance(value, str) and value for value in item.values())):
            raise CorpusError("invalid_source_reference")
    return tuple(references)


def _allowed(value: object, options: frozenset[str]) -> bool:
    # A TOML list or table is unhashable, so the type check must come before the membership check.
    return isinstance(value, str) and value in options


def _validate_metadata(meta: dict, source_name: str) -> None:
    if unknown := set(meta) - _REQUIRED - _OPTIONAL:
        raise CorpusError("unknown_field", ", ".join(sorted(unknown)))
    if missing := _REQUIRED - set(meta):
        raise CorpusError("missing_field", ", ".join(sorted(missing)))
    if not isinstance(meta["id"], str) or not _ID.fullmatch(meta["id"]):
        raise CorpusError("invalid_id")
    if source_name != f"{meta['id']}.md":
        raise CorpusError("filename_mismatch", source_name)
    if not isinstance(meta["version"], str) or not _VERSION.fullmatch(meta["version"]):
        raise CorpusError("invalid_version")
    if not _allowed(meta["category"], CATEGORIES):
        raise CorpusError("invalid_category")
    if not _allowed(meta["doc_type"], DOC_TYPES):
        raise CorpusError("invalid_doc_type")
    if not _allowed(meta["status"], STATUSES):
        raise CorpusError("invalid_status")
    if meta["synthetic"] is not True:
        raise CorpusError("not_synthetic")
    try:
        date.fromisoformat(_text(meta, "last_reviewed"))
    except ValueError as exc:
        raise CorpusError("invalid_date") from exc


def _sections(body: str, first_line: int) -> tuple[Section, ...]:
    found: list[tuple[str, int, list[str]]] = []
    for offset, line in enumerate(body.split("\n")):
        if line.startswith("## "):
            found.append((line[3:].strip(), first_line + offset, []))
        elif found:
            found[-1][2].append(line)
    if tuple(name for name, _, _ in found) != REQUIRED_SECTIONS:
        raise CorpusError("invalid_sections")
    sections = []
    for name, heading_line, lines in found:
        if not any(line.strip() for line in lines):
            raise CorpusError("empty_section", name)
        sections.append(Section(name, heading_line, heading_line + 1, tuple(lines)))
    return tuple(sections)


def parse_runbook(text: str, source_name: str) -> Runbook:
    text = text.replace("\r\n", "\n")
    if len(text.encode()) > MAX_DOCUMENT_BYTES:
        raise CorpusError("document_too_large")
    if not text.startswith("+++\n") or (closing := text.find("\n+++\n", 3)) < 0:
        raise CorpusError("missing_frontmatter")
    try:
        meta = tomllib.loads(text[4:closing + 1])
    except tomllib.TOMLDecodeError as exc:
        raise CorpusError("invalid_frontmatter") from exc
    _validate_metadata(meta, source_name)
    platforms, tags = _strings(meta, "platforms", required=True), _strings(meta, "tags", required=True)
    body_start = closing + len("\n+++\n")
    body = text[body_start:]
    if not body.lstrip().startswith(BANNER):
        raise CorpusError("missing_synthetic_banner")
    superseded_by = meta.get("superseded_by", "")
    if not isinstance(superseded_by, str):
        raise CorpusError("invalid_field_type", "superseded_by")
    return Runbook(doc_id=meta["id"], version=meta["version"], title=_text(meta, "title"), category=meta["category"],
                   doc_type=meta["doc_type"], status=meta["status"], synthetic=True, platforms=platforms, tags=tags,
                   owner=_text(meta, "owner"), last_reviewed=meta["last_reviewed"],
                   source_references=_references(meta), supersedes=_strings(meta, "supersedes", required=False),
                   superseded_by=superseded_by, conflicts_with=_strings(meta, "conflicts_with", required=False),
                   source_name=source_name, sections=_sections(body, text.count("\n", 0, body_start) + 1), body=body,
                   content_sha256=hashlib.sha256(text.encode()).hexdigest())


def _read(path: Path) -> Runbook:
    if path.is_symlink() or not path.is_file():
        raise CorpusError("unsafe_path", path.name)
    try:
        return parse_runbook(path.read_bytes().decode("utf-8"), path.name)
    except UnicodeDecodeError as exc:
        raise CorpusError("invalid_encoding", path.name) from exc


def _validate_links(books: dict[str, Runbook], repo_root: Path) -> None:
    root = repo_root.resolve()
    for book in books.values():
        linked = [*book.supersedes, *book.conflicts_with, *([book.superseded_by] if book.superseded_by else [])]
        if any(target not in books or target == book.doc_id for target in linked):
            raise CorpusError("dangling_link", book.doc_id)
        if any(book.doc_id not in books[target].conflicts_with for target in book.conflicts_with):
            raise CorpusError("asymmetric_conflict", book.doc_id)
        if (book.status == "superseded") != bool(book.superseded_by):
            raise CorpusError("inconsistent_supersession", book.doc_id)
        if book.superseded_by and book.doc_id not in books[book.superseded_by].supersedes:
            raise CorpusError("inconsistent_supersession", book.doc_id)
        if any(books[target].superseded_by != book.doc_id for target in book.supersedes):
            raise CorpusError("inconsistent_supersession", book.doc_id)
        for reference in book.source_references:
            if reference["kind"] == "repo-doc":
                target = (root / reference["path"]).resolve()
                if not target.is_relative_to(root) or not target.is_file():
                    raise CorpusError("missing_source_reference", book.doc_id)


def load_corpus(directory: Path = RUNBOOK_DIR, *, repo_root: Path = REPO_ROOT,
                extra_dirs: tuple[Path, ...] = ()) -> tuple[Runbook, ...]:
    books: dict[str, Runbook] = {}
    for folder in (directory, *extra_dirs):
        if not folder.is_dir():
            raise CorpusError("missing_corpus", folder.name)
        for path in sorted(folder.glob("*.md")):
            book = _read(path)
            if book.doc_id in books:
                raise CorpusError("duplicate_id", book.doc_id)
            books[book.doc_id] = book
    if not books:
        raise CorpusError("empty_corpus")
    _validate_links(books, repo_root)
    return tuple(books[doc_id] for doc_id in sorted(books))
