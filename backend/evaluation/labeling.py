"""Labelling sheet for the Phase 7A.1 dataset. Tooling only: no ranker, gate or agent reads this module.

It lives outside app/knowledge because that package has a closed import list, and dataset tooling is not runtime code.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from app.knowledge.chunking import chunk_runbook
from app.knowledge.corpus import REPO_ROOT, Runbook
from app.knowledge.index import KnowledgeIndex
from app.knowledge.rag_eval import DATASET
from app.knowledge.text import tokenize

PILOT_DIR = Path(__file__).resolve().parent / "rag_v2" / "pilot"
PILOT_SHEET = PILOT_DIR / "labels.csv"
PILOT_INTENT = PILOT_DIR / "author_intent.csv"
PILOT_CATALOG = PILOT_DIR / "runbook_catalog.md"
PILOT_MANIFEST = PILOT_DIR / "manifest.json"
PILOT_FREEZE = PILOT_DIR / "labels.freeze.json"
PILOT_COMPARISON = PILOT_DIR / "intent_comparison.json"
PILOT_GUIDE = PILOT_DIR / "labeling_guide_v1.md"
PILOT_GUIDE_VERSION = 1
CURRENT_GUIDE = REPO_ROOT / "docs" / "RAG_LABELING_GUIDE.md"
CURRENT_GUIDE_VERSION = 2
PILOT_VERSION = "0.2.0"
AUTHOR_INTENT_LABELER = "claude-opus-5-5-author-intent"
AI_LABELER = "claude-code-opus-5-5-ai-generated"
LABEL_SOURCE = "ai-generated"

COLUMNS = ("id", "query", "query_class", "answerability", "primary_docs", "supporting_docs", "expected_flag",
           "confidence", "labeler", "notes")
LABEL_COLUMNS = ("query_class", "answerability", "primary_docs", "supporting_docs", "expected_flag", "confidence", "labeler")
QUERY_CLASSES = ("paraphrase", "symptom", "near_domain", "out_of_domain", "ambiguous", "multi_doc", "contradictory")
ANSWERABILITY = ("answerable", "partial", "not_answerable")
EXPECTED_FLAGS = ("none", "conflict", "superseded", "both")
CONFIDENCE = ("high", "medium", "low")
# A question this close to a regression query adds nothing new, because that query's result is already public.
MAX_REGRESSION_OVERLAP = 0.6
_MACHINE = re.compile(r"claude|gpt|gemini|llm|assistant|model|(?:^|[^a-z])ai(?:[^a-z]|$)", re.IGNORECASE)


def read_sheet(path: Path) -> list[dict[str, str]]:
    # utf-8-sig: spreadsheet applications often add a byte-order mark when saving CSV.
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"expected columns {COLUMNS}")
        return [dict(item) for item in reader]


def write_sheet(path: Path, rows: Iterable[Mapping[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _documents(cell: str) -> list[str]:
    return [item.strip() for item in cell.split(";") if item.strip()]


def is_labelled(row: Mapping[str, str]) -> bool:
    return any(row[name].strip() for name in LABEL_COLUMNS)


def labelled_count(rows: Iterable[Mapping[str, str]]) -> int:
    return sum(is_labelled(row) for row in rows)


def _vocabulary_errors(row: Mapping[str, str]) -> list[str]:
    allowed = (("query_class", QUERY_CLASSES), ("answerability", ANSWERABILITY), ("expected_flag", EXPECTED_FLAGS),
               ("confidence", CONFIDENCE))
    return [f"{name} must be one of {', '.join(values)}" for name, values in allowed if row[name].strip() not in values]


def _document_errors(primary: list[str], supporting: list[str], known: set[str], superseded: set[str]) -> list[str]:
    found = []
    for name in sorted(set(primary + supporting)):
        if name not in known:
            found.append(f"unknown document {name}")
        elif name in superseded:
            found.append(f"{name} is superseded: use expected_flag, not a relevance column")
    if set(primary) & set(supporting):
        found.append("a document is both primary and supporting")
    if len(set(primary)) != len(primary) or len(set(supporting)) != len(supporting):
        found.append("a document repeats within one cell")
    return found


def _answerability_errors(kind: str, primary: list[str], supporting: list[str]) -> list[str]:
    if kind == "answerable" and not primary:
        return ["answerable needs a primary document"]
    if kind == "partial" and (primary or not supporting):
        return ["partial needs supporting documents and no primary document"]
    if kind == "not_answerable" and (primary or supporting):
        return ["not_answerable lists no documents"]
    return []


def _labeler_errors(labeler: str, require_human: bool, required_labeler: str | None) -> list[str]:
    if required_labeler is not None:
        return [] if labeler == required_labeler else [f"labeler must be {required_labeler} on an AI-labelled sheet"]
    if require_human and _MACHINE.search(labeler):
        return ["labeler must identify a human: model output is never a human label"]
    return []


def _label_errors(row: Mapping[str, str], known: set[str], superseded: set[str], require_human: bool,
                  required_labeler: str | None) -> list[str]:
    missing = [name for name in LABEL_COLUMNS
               if name not in ("primary_docs", "supporting_docs") and not row[name].strip()]
    if missing:
        return [f"incomplete: missing {', '.join(missing)}"]
    primary, supporting = _documents(row["primary_docs"]), _documents(row["supporting_docs"])
    found = _vocabulary_errors(row) + _document_errors(primary, supporting, known, superseded)
    found += _answerability_errors(row["answerability"].strip(), primary, supporting)
    return found + _labeler_errors(row["labeler"], require_human, required_labeler)


def validate_rows(rows: Sequence[Mapping[str, str]], known: set[str], superseded: set[str] = frozenset(), *,
                  require_human: bool = True, required_labeler: str | None = None) -> list[str]:
    """Every problem with a sheet, as `id: message`. An untouched row is valid: labelling is allowed to be partial.

    Sheets are human by default. `required_labeler` declares a sheet machine-labelled, and then every row must carry
    that exact identity, so neither kind of label can pass as the other.
    """
    found, seen = [], set()
    for row in rows:
        problems = []
        if row["id"] in seen:
            problems.append("duplicate id")
        seen.add(row["id"])
        if not row["query"].strip():
            problems.append("query is empty")
        if is_labelled(row):
            problems += _label_errors(row, known, superseded, require_human, required_labeler)
        found += [f"{row['id']}: {problem}" for problem in problems]
    return found


def query_set_sha256(rows: Iterable[Mapping[str, str]]) -> str:
    """Identifies the questions alone, so filling in labels does not change the dataset's identity."""
    lines = sorted(f"{row['id']}\t{row['query']}\n" for row in rows)
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_freeze(sheet: Path, freeze: Path, frozen_at: str) -> dict:
    """Record the label checksum once. A freeze that could be rewritten would prove nothing."""
    rows = read_sheet(sheet)
    if labelled_count(rows) != len(rows):
        raise ValueError(f"{len(rows) - labelled_count(rows)} rows are unlabelled")
    if freeze.exists():
        raise ValueError("labels are already frozen")
    record = {"frozen_at": frozen_at, "rows": len(rows), "labels_sha256": file_sha256(sheet),
              "query_set_sha256": query_set_sha256(rows), "label_source": LABEL_SOURCE,
              "labelers": sorted({row["labeler"] for row in rows}), "independent_human_labels": False,
              "labels_blind_to_author_intent": False}
    freeze.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return record


def assert_frozen(sheet: Path, freeze: Path) -> None:
    if not freeze.exists():
        raise ValueError("labels are not frozen")
    if json.loads(freeze.read_text(encoding="utf-8"))["labels_sha256"] != file_sha256(sheet):
        raise ValueError("labels changed since the freeze")


def _comparable(row: Mapping[str, str]) -> dict[str, str]:
    documents = {name: ";".join(sorted(_documents(row[name]))) for name in ("primary_docs", "supporting_docs")}
    return {"query_class": row["query_class"], "answerability": row["answerability"], **documents,
            "expected_flag": row["expected_flag"]}


def _agreement(pairs: Sequence[tuple[Mapping, Mapping]], name: str) -> float:
    return round(sum(left[name] == right[name] for left, right in pairs) / len(pairs), 4)


def _relevant_overlap(left: Mapping[str, str], right: Mapping[str, str]) -> float:
    first, second = (set(_documents(row["primary_docs"] + ";" + row["supporting_docs"])) for row in (left, right))
    return _overlap(first, second) if first | second else 1.0


def compare_rows(labels: Sequence[Mapping[str, str]], intent: Sequence[Mapping[str, str]]) -> dict:
    """Diagnostic only. Both sides may share an author, so agreement here is not inter-annotator agreement."""
    if query_set_sha256(labels) != query_set_sha256(intent):
        raise ValueError("comparison needs the same questions on both sides")
    other = {row["id"]: row for row in intent}
    pairs = [(row, other[row["id"]]) for row in labels]
    disagreements = []
    for left, right in pairs:
        first, second = _comparable(left), _comparable(right)
        differences = {name: {"labels": first[name], "author_intent": second[name]} for name in first if first[name] != second[name]}
        if differences:
            disagreements.append({"id": left["id"], "query": left["query"], "differences": differences})
    comparable = [(_comparable(left), _comparable(right)) for left, right in pairs]
    return {"rows": len(pairs), "identical_rows": len(pairs) - len(disagreements),
            "query_class_agreement": _agreement(comparable, "query_class"),
            "answerability_agreement": _agreement(comparable, "answerability"),
            "primary_exact_agreement": _agreement(comparable, "primary_docs"),
            "expected_flag_agreement": _agreement(comparable, "expected_flag"),
            "confidence_agreement": _agreement(pairs, "confidence"),
            "mean_relevant_jaccard": round(sum(_relevant_overlap(*pair) for pair in pairs) / len(pairs), 4),
            "not_inter_annotator_agreement": "The same model wrote both sides, so high agreement does not show that labels are correct.",
            "disagreements": disagreements}


def _overlap(left: set[str], right: set[str]) -> float:
    return len(left & right) / len(left | right) if left | right else 0.0


def closest_regression(query: str, regression: Sequence[Mapping]) -> tuple[str, float]:
    """The regression query sharing the most stems. Same-meaning rewordings still need a human eye."""
    terms = set(tokenize(query))
    best = max(regression, key=lambda item: _overlap(terms, set(tokenize(item["query"]))))
    return best["id"], round(_overlap(terms, set(tokenize(best["query"]))), 4)


def _symptoms(book: Runbook) -> list[str]:
    section = next(item for item in book.sections if item.name == "Symptoms")
    return [line for line in section.lines if line.strip()]


def render_catalog(books: Sequence[Runbook]) -> str:
    """Generated from the corpus so the labeller reads the runbooks as they are, not a summary of them."""
    lines = ["# Runbook catalog for labelling", "",
             "Generated by `scripts/rag_labels.py refresh`. Do not edit. Open the runbook itself when symptoms alone do not settle a label.",
             ""]
    for book in books:
        marker = f" (superseded by {book.superseded_by}: never list as relevant)" if book.status == "superseded" else ""
        lines += [f"### {book.doc_id}: {book.title}{marker}", ""]
        if book.conflicts_with:
            lines += [f"Conflicts with: {', '.join(book.conflicts_with)}", ""]
        lines += [*_symptoms(book), ""]
    return "\n".join(lines).rstrip() + "\n"


def build_manifest(rows: Sequence[Mapping[str, str]], books: Sequence[Runbook]) -> dict:
    index = KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))
    return {
        "dataset": "cloudpilot-rag-v2-pilot", "version": PILOT_VERSION, "frozen": PILOT_FREEZE.exists(),
        "purpose": "Test the labelling guide. Pilot rows may join the development set and never the sealed holdout.",
        "rows": len(rows), "query_set_sha256": query_set_sha256(rows),
        "query_author": "claude-opus-5-5, after reading the corpus and the regression queries",
        "engine_exposure": "No pilot question was run through any retriever or the gate before the labels were frozen.",
        "label_source": LABEL_SOURCE, "labeler": AI_LABELER,
        "label_guide_version": PILOT_GUIDE_VERSION, "label_guide_sha256": file_sha256(PILOT_GUIDE),
        "label_method": "Labelled by Claude Code from the full text of all 20 runbooks, without retrieval output.",
        "independent_human_labels": False,
        "labels_blind_to_author_intent": False,
        "blindness_note": "author_intent.csv was not opened before the freeze, but the same session wrote it, so its content was known.",
        "corpus_fingerprint": index.fingerprint,
        "regression_queries_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(),
    }
