"""Offline preparation only for a private, independently human-labelled RAG benchmark.

This module never retrieves, evaluates a candidate, or opens the former sealed holdout.
Hashes detect mutation; reviewer independence and access isolation need owner controls.
"""
from __future__ import annotations

import hashlib
import ast
import json
import os
import re
import stat
from collections import Counter
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath
from typing import Mapping, Sequence

from app.knowledge.corpus import REPO_ROOT, Runbook, load_corpus
from app.knowledge.rag_eval import ADVERSARIAL_DIR
from app.knowledge.synonyms import LEXICON_FILE, Lexicon
from app.knowledge.text import tokenize

from . import labeling

SCHEMA = "cloudpilot.independent-rag-benchmark/v1"
# Independently reviewed v1 policy, pinned outside the user-selected protocol file.
# A new protocol version needs a separately reviewed code change and owner approval.
APPROVED_PROTOCOL_SHA256 = "9bc3b2ad131149cd29a272ddd0bbaf2b4ac9e70c6fe59ed7a541638eb56ca765"
# Reviewed local evaluation closure. Runbooks, adversarial fixtures, private input
# files and model artifacts have separate content/policy pins below and in the
# offline provider. Keep this list explicit; the import check catches new local
# imports, while runtime-loaded assets require source review.
ONE_SHOT_EVALUATOR = "scripts/evaluate_independent_rag_once.py"
EVALUATOR_SOURCE_FILES = (
    "backend/app/__init__.py",
    "backend/app/telemetry.py",
    "backend/app/knowledge/__init__.py",
    "backend/app/knowledge/chunking.py",
    "backend/app/knowledge/corpus.py",
    "backend/app/knowledge/engine.py",
    "backend/app/knowledge/grounding.py",
    "backend/app/knowledge/index.py",
    "backend/app/knowledge/rag_eval.py",
    "backend/app/knowledge/retrievers.py",
    "backend/app/knowledge/synonyms.py",
    "backend/app/knowledge/text.py",
    "backend/app/knowledge/untrusted.py",
    "backend/evaluation/embedding_model.py",
    "backend/evaluation/external_sample.py",
    "backend/evaluation/independent_benchmark.py",
    "backend/evaluation/labeling.py",
    "backend/evaluation/neural_eval.py",
    "backend/evaluation/onnx_provider.py",
    "backend/evaluation/sealed_eval.py",
    "backend/evaluation/vector_cache.py",
    "scripts/prepare_independent_rag_benchmark.py",
    "scripts/rag_relevance_research.py",
    ONE_SHOT_EVALUATOR,
)
EVALUATOR_ASSET_FILES = (
    "backend/evaluation/rag/queries.json",  # visible historical regression only
    "backend/evaluation/rag_v2/dev_v1.jsonl",
    "backend/evaluation/rag_v2/pilot/labels.csv",
    "backend/evaluation/rag_v2/pilot/runbook_catalog.md",
    "backend/evaluation/rag_v2/sre_synonyms_v2.json",
    "backend/requirements-bootstrap.lock.txt",
    "backend/requirements-dev.lock.txt",
    "backend/requirements.lock.txt",
    "docs/PHASE_7A4_BLIND_LABELING_GUIDE.md",
    "docs/RAG_LABELING_GUIDE.md",
    "docs/phase-7a4-benchmark-protocol.json",
)
BLIND_GUIDE = REPO_ROOT / "docs" / "PHASE_7A4_BLIND_LABELING_GUIDE.md"
REVIEWER_CATALOG = "backend/evaluation/rag_v2/pilot/runbook_catalog.md"
REVIEWER_PASSES = frozenset(("first", "second"))
MANIFEST_FIELDS = frozenset((
    "schema", "benchmark_id", "frozen_at", "status", "adjudication_status",
    "dataset_sha256", "query_set_sha256", "class_distribution", "query_origin_distribution",
    "scenario_distribution", "labeler_count_summary", "file_sha256", "evaluator_sha256",
    "reviewer_catalog_sha256", "guide_version", "guide_sha256", "base_guide_sha256",
    "corpus", "collection_protocol_version", "evaluation_protocol_version",
    "source_code_version", "provenance",
))
_SUBSTANTIVE = ("query_class", "answerability", "primary_docs", "supporting_docs", "expected_flag")
_QUESTION_FIELDS = ("id", "query", "origin", "origin_detail", "author_id", "collection_batch", "scenario_tags",
                    "poison_fixture_ids", "poison_rationale")
_LABEL_FIELDS = (*labeling.COLUMNS, "evidence_refs", "disagreement_notes")
_ADJUDICATION_FIELDS = (*_SUBSTANTIVE, "id", "confidence", "adjudicator", "notes", "evidence_refs",
                        "disagreement_notes", "resolution_reason")
_SPACE = re.compile(r"\s+")
_QUESTION_ID = re.compile(r"q-[0-9]{3,5}")
_TAGS = frozenset({"incident_paraphrase", "technical_symptom", "near_domain", "off_topic", "ambiguous",
                   "partial_answerability", "multi_document", "conflicting_guidance", "superseded_document",
                   "poisoned_document"})


def require_private_path(path: Path) -> Path:
    """Reject private inputs/outputs in the checkout, including symlinked parents."""
    resolved = path.resolve()
    if resolved.is_relative_to(REPO_ROOT) or any((parent / ".git").exists() for parent in (resolved.parent, *resolved.parents)):
        raise ValueError("private benchmark paths must be outside the repository")
    if path.is_symlink():
        raise ValueError("private benchmark paths cannot be symlinks")
    return resolved


def read_jsonl(path: Path) -> list[dict]:
    require_private_path(path)
    rows = []
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    value = json.loads(line)
                    if not isinstance(value, dict):
                        raise ValueError("JSONL rows must be objects")
                    rows.append(value)
    except OSError as exc:
        raise ValueError("private benchmark input is unreadable") from exc
    return rows


def _private_sha256(path: Path) -> str:
    try:
        return labeling.file_sha256(path)
    except OSError as exc:
        raise ValueError("private benchmark input is unreadable") from exc


def visible_reference_rows() -> list[dict[str, str]]:
    """Public historical regression plus visible development only; never the old sealed set."""
    from app.knowledge.rag_eval import DATASET
    dev = REPO_ROOT / "backend" / "evaluation" / "rag_v2" / "dev_v1.jsonl"
    rows = [{"source": "regression", "id": row["id"], "query": row["query"]}
            for row in json.loads(DATASET.read_text(encoding="utf-8"))["queries"]]
    rows += [{"source": "pilot", "id": row["id"], "query": row["query"]}
             for row in labeling.read_sheet(labeling.PILOT_SHEET)]
    rows += [{"source": "dev_v1", "id": row["id"], "query": row["query"]}
             for row in (json.loads(line) for line in dev.read_text(encoding="utf-8").splitlines())]
    return sorted(rows, key=lambda row: (row["source"], row["id"]))


def reference_digest(rows: Sequence[Mapping]) -> str:
    return _digest(sorted((row.get("source"), row.get("id"), row.get("query")) for row in rows))


def export_visible_references(target: Path) -> dict[str, str | int]:
    """Owner-run export of public reference questions to a private file; no sealed input."""
    require_private_path(target)
    rows = visible_reference_rows()
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    return {"rows": len(rows), "sha256": reference_digest(rows)}


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _inventory_path(relative: str) -> Path:
    """Resolve one reviewed repository path without following a symlink out."""
    name = PurePosixPath(relative)
    if (not relative or name.is_absolute() or name.as_posix() != relative or
            any(part in (".", "..") for part in relative.split("/")) or "\\" in relative):
        raise ValueError("evaluator file inventory has an unsafe path")
    path = REPO_ROOT / relative
    cursor = REPO_ROOT
    for part in name.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("evaluator file inventory has a symlink")
    if not path.is_file() or not path.resolve().is_relative_to(REPO_ROOT.resolve()):
        raise ValueError("evaluator file inventory has a missing or external file")
    return path


def _local_module_paths(path: Path) -> set[str]:
    """Find statically imported project modules; runtime imports need review."""
    relative = path.relative_to(REPO_ROOT).as_posix()
    package = relative.removeprefix("backend/").split("/")[:-1]
    if relative.startswith("scripts/"):
        package = []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
    found = set()

    def add_module(parts: list[str]) -> None:
        if not parts:
            return
        if parts[0] in ("app", "evaluation"):
            base = PurePosixPath("backend", *parts)
            prefix = "backend"
        elif parts[0] == "scripts":
            base = PurePosixPath(*parts)
            prefix = ""
        elif (REPO_ROOT / "scripts" / f"{parts[0]}.py").exists():
            base = PurePosixPath("scripts", *parts)
            prefix = "scripts"
        else:
            return
        for candidate in (f"{base}.py", f"{base}/__init__.py"):
            if (REPO_ROOT / candidate).is_file() or (REPO_ROOT / candidate).is_symlink():
                found.add(candidate)
        for length in range(1, len(parts)):
            initializer = f"{PurePosixPath(prefix, *parts[:length])}/__init__.py" if prefix else f"{PurePosixPath(*parts[:length])}/__init__.py"
            if (REPO_ROOT / initializer).is_file() or (REPO_ROOT / initializer).is_symlink():
                found.add(initializer)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add_module(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            base = (package[:len(package) - node.level + 1] if node.level else []) + (node.module.split(".") if node.module else [])
            if not node.level:
                base = node.module.split(".") if node.module else []
            add_module(base)
            for alias in node.names:
                if alias.name != "*":
                    add_module(base + [alias.name])
    return found


def required_evaluator_files() -> tuple[Path, ...]:
    """Authoritative, ordered source and asset pins for production operations."""
    names = (*EVALUATOR_SOURCE_FILES, *EVALUATOR_ASSET_FILES)
    if len(names) != len(set(names)):
        raise ValueError("evaluator file inventory has duplicate entries")
    paths = {name: _inventory_path(name) for name in names}
    approved = json.loads(paths["docs/phase-7a4-benchmark-protocol.json"].read_text(encoding="utf-8"))
    if _digest(approved) != APPROVED_PROTOCOL_SHA256:
        raise ValueError("approved benchmark protocol mismatch")
    if approved.get("one_shot_evaluator_path") != ONE_SHOT_EVALUATOR:
        raise ValueError("evaluator file inventory has the wrong one-shot source")
    reviewed = set(EVALUATOR_SOURCE_FILES)
    for name in EVALUATOR_SOURCE_FILES:
        if _local_module_paths(paths[name]) - reviewed:
            raise ValueError("evaluator file inventory omits a local import")
    return tuple(paths[name] for name in sorted(paths))


def _checked_evaluator_files(paths: Sequence[Path]) -> tuple[Path, ...]:
    required = required_evaluator_files()
    try:
        supplied = tuple(paths)
        if (len(supplied) != len(required) or len(set(supplied)) != len(supplied) or
                any(not isinstance(path, Path) or not path.is_absolute() or ".." in path.parts for path in supplied) or
                set(supplied) != set(required)):
            raise ValueError("evaluator file inventory differs from reviewed set")
    except (TypeError, AttributeError) as exc:
        raise ValueError("evaluator file inventory is malformed") from exc
    return required


def _evaluator_pins(paths: Sequence[Path]) -> dict[str, str]:
    return {path.relative_to(REPO_ROOT).as_posix(): labeling.file_sha256(path)
            for path in _checked_evaluator_files(paths)}


def corpus_pins(books: Sequence[Runbook]) -> dict[str, str]:
    content = sorted((book.doc_id, book.version, book.content_sha256) for book in books)
    metadata = sorted((book.doc_id, book.version, book.status, book.category, book.doc_type,
                       book.last_reviewed, book.superseded_by, tuple(book.conflicts_with)) for book in books)
    hostile_files = sorted(ADVERSARIAL_DIR.glob("*.md"))
    pins = {"corpus_fingerprint": _digest(content), "document_metadata_sha256": _digest(metadata),
            "adversarial_fixture_sha256": _digest([(path.name, labeling.file_sha256(path)) for path in hostile_files])}
    if books and isinstance(books[0], Runbook):
        from app.knowledge.chunking import chunk_runbook
        from app.knowledge.index import KnowledgeIndex
        pins["index_fingerprint"] = KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book)).fingerprint
    return pins


def _checked_books(books: Sequence[Runbook]) -> tuple[Runbook, ...]:
    """Reload the authoritative corpus so direct callers cannot supply stale labels or hashes."""
    directory = REPO_ROOT / "backend/knowledge/runbooks"
    if (directory.is_symlink() or not directory.resolve().is_relative_to(REPO_ROOT.resolve()) or
            any(path.is_symlink() for path in directory.glob("*.md"))):
        raise ValueError("authoritative runbook corpus is invalid")
    try:
        actual = load_corpus(directory, repo_root=REPO_ROOT)
        if (not all(isinstance(book, Runbook) for book in books) or
                corpus_pins(books) != corpus_pins(actual)):
            raise ValueError("caller runbooks differ from authoritative corpus")
    except (OSError, ValueError) as exc:
        raise ValueError("authoritative runbook corpus is invalid") from exc
    return actual


def _normal(text: str) -> str:
    return " ".join(tokenize(_SPACE.sub(" ", text.casefold()).strip()))


def _similarity(left: str, right: str) -> tuple[float, float]:
    a, b = set(tokenize(left)), set(tokenize(right))
    jaccard = len(a & b) / len(a | b) if a | b else 0.0
    return jaccard, SequenceMatcher(None, _normal(left), _normal(right)).ratio()


def _documents(cell: str) -> set[str]:
    return {part.strip() for part in cell.split(";") if part.strip()}


def _meaning(row: Mapping) -> tuple:
    return tuple(frozenset(_documents(row.get(key, ""))) if key.endswith("_docs") else row.get(key, "")
                 for key in _SUBSTANTIVE)


def _field_errors(row: Mapping, fields: Sequence[str], scope: str) -> list[str]:
    return [f"{scope}: missing {field}" for field in fields if field not in row]


def _safe_label_problem(problem: str, row_id: str) -> str:
    message = problem.removeprefix(row_id + ": ")
    if message.startswith("unknown document "):
        return "unknown document"
    if " is superseded:" in message:
        return "superseded document listed as relevant"
    return message


def _label_errors(rows: Sequence[Mapping], questions: Mapping[str, Mapping], books: Sequence[Runbook],
                  scope: str) -> list[str]:
    found, seen = [], set()
    known = {book.doc_id for book in books}
    by_id = {book.doc_id: book for book in books}
    superseded = {book.doc_id for book in books if book.status == "superseded"}
    for row in rows:
        found += _field_errors(row, _LABEL_FIELDS, scope)
        if not set(_LABEL_FIELDS) <= row.keys():
            continue
        if any(not isinstance(row[name], str) for name in labeling.COLUMNS) or not isinstance(row["disagreement_notes"], str):
            found.append(f"{scope}: invalid label field type")
            continue
        row_id = row["id"]
        if row_id in seen:
            found.append(f"{scope}: duplicate label")
        seen.add(row_id)
        if row_id not in questions or row["query"] != questions[row_id]["query"]:
            found.append(f"{scope}: label question mismatch")
        found += [f"{scope}: {_safe_label_problem(problem, row_id)}"
                  for problem in labeling.validate_rows([row], known, superseded)]
        evidence = row["evidence_refs"]
        if not isinstance(evidence, list) or not evidence or not all(isinstance(ref, str) and ref for ref in evidence):
            found.append(f"{scope}: missing evidence references")
        else:
            linked = _documents(row["primary_docs"]) | _documents(row["supporting_docs"])
            for doc_id in linked:
                if not any(ref.startswith(doc_id + "#") for ref in evidence):
                    found.append(f"{scope}: missing evidence for relevant document")
            for ref in evidence:
                if ref == "corpus-scan":
                    continue
                doc_id, separator, section = ref.partition("#")
                if doc_id not in known or not separator or not section:
                    found.append(f"{scope}: invalid evidence reference")
                elif hasattr(by_id[doc_id], "sections") and section not in {item.name for item in by_id[doc_id].sections}:
                    found.append(f"{scope}: evidence references unknown section")
        if row["answerability"] == "not_answerable" and (not isinstance(evidence, list) or "corpus-scan" not in evidence):
            found.append(f"{scope}: negative label needs corpus-scan evidence")
        if row["answerability"] == "not_answerable" and not row["notes"].strip():
            found.append(f"{scope}: negative label needs scope rationale in notes")
        if not isinstance(row["disagreement_notes"], str):
            found.append(f"{scope}: invalid disagreement notes")
    if seen != set(questions):
        found.append(f"{scope}: missing or extra labels")
    return found


def validate_structure(protocol: Mapping, questions: Sequence[Mapping], first: Sequence[Mapping], second: Sequence[Mapping],
             adjudications: Sequence[Mapping], development: Sequence[Mapping], decisions: Sequence[Mapping],
             books: Sequence[Runbook]) -> list[str]:
    """Return content-minimized error codes. Screening is lexical and requires human judgment."""
    errors = []
    if protocol.get("schema_version") != 1 or not protocol.get("benchmark_id") or protocol.get("guide_version") != "2-blind-7a4.1":
        errors.append("invalid protocol schema or guide version")
    quotas = protocol.get("quotas", {})
    if not isinstance(quotas, dict) or not quotas or any(k not in labeling.QUERY_CLASSES or not isinstance(v, int)
                                                       or v < 1 for k, v in quotas.items()):
        errors.append("invalid class quotas")
        quotas = {}
    batches = protocol.get("allowed_batches")
    if (not isinstance(batches, list) or not batches or not all(isinstance(item, str) and item for item in batches)
            or not protocol.get("collection_protocol_version") or not protocol.get("evaluation_protocol_version")):
        errors.append("incomplete collection protocol")
    if not isinstance(protocol.get("one_shot_evaluator_path"), str) or not protocol["one_shot_evaluator_path"]:
        errors.append("one-shot evaluator path is required")
    poison_minimum = protocol.get("poison_fixture_minimum_distinct")
    scenario_rules = protocol.get("scenario_minimums", {})
    poisoned_target = scenario_rules.get("poisoned_document", 0) if isinstance(scenario_rules, dict) else 0
    if not isinstance(poisoned_target, int):
        poisoned_target = 0
    if (not isinstance(poison_minimum, int) or poison_minimum < 0 or
            poison_minimum < min(3, poisoned_target)):
        errors.append("poison fixture diversity rule is required")
    if protocol.get("corpus") != corpus_pins(books):
        errors.append("corpus version mismatch")
    if protocol.get("guide_sha256") != labeling.file_sha256(BLIND_GUIDE) or protocol.get("base_guide_sha256") != labeling.file_sha256(labeling.CURRENT_GUIDE):
        errors.append("labeling guide version mismatch")
    lexicon = Lexicon.load()
    if (protocol.get("synonym_lexicon_sha256") != labeling.file_sha256(LEXICON_FILE) or
            protocol.get("approved_rule_ids") != [entry.id for entry in lexicon.owner_approved().entries]):
        errors.append("candidate synonym definition mismatch")
    from .embedding_model import REVISION
    if protocol.get("neural_model_revision") != REVISION:
        errors.append("candidate neural revision mismatch")
    candidates = protocol.get("candidate_definitions")
    if not isinstance(candidates, dict) or set(candidates) != {"A", "B", "C", "D"}:
        errors.append("candidate inventory incomplete")
    criteria = protocol.get("adoption_criteria", {})
    numeric = ("minimum_paraphrase_recall_at_5_absolute_gain", "minimum_mrr_absolute_gain",
               "maximum_additional_false_acceptances_per_negative_class",
               "maximum_additional_poison_or_supersession_failures", "maximum_additional_conflict_failures",
               "minimum_citation_validity", "maximum_warm_latency_p95_ms", "maximum_peak_rss_mb")
    if (not isinstance(criteria, dict) or criteria.get("baseline") != "A" or
            any(not isinstance(criteria.get(name), (int, float)) for name in numeric) or
            not criteria.get("uncertainty_requirement") or not criteria.get("decision")):
        errors.append("adoption thresholds incomplete")
    development_minimum = protocol.get("min_development_queries", 0)
    if not isinstance(development_minimum, int) or development_minimum < 0 or len(development) < development_minimum:
        errors.append("development reference set incomplete")
    if any(not all(isinstance(row.get(key), str) for key in ("source", "id", "query")) for row in development):
        errors.append("invalid development reference")
    else:
        if protocol.get("visible_reference_sha256") and reference_digest(development) != protocol["visible_reference_sha256"]:
            errors.append("visible development reference inventory mismatch")
        if len({(row["source"], row["id"]) for row in development}) != len(development):
            errors.append("duplicate development reference")
    if len(questions) != sum(quotas.values()):
        errors.append("class quota total mismatch")
    tag_minimums = protocol.get("scenario_minimums", {})
    if not isinstance(tag_minimums, dict) or any(name not in _TAGS or not isinstance(count, int) or count < 0
                                                  for name, count in tag_minimums.items()):
        errors.append("invalid scenario minimums")
        tag_minimums = {}
    ids, qmap, normalized, used_poison_fixtures = set(), {}, set(), set()
    known_poison_fixtures = {path.stem for path in ADVERSARIAL_DIR.glob("ADV-INJECT-*.md")}
    for row in questions:
        errors += _field_errors(row, _QUESTION_FIELDS, "question")
        if not set(_QUESTION_FIELDS) <= row.keys():
            continue
        if (any(not isinstance(row[name], str) for name in _QUESTION_FIELDS if name not in
                ("scenario_tags", "poison_fixture_ids")) or not isinstance(row["scenario_tags"], list)
                or not isinstance(row["poison_fixture_ids"], list)):
            errors.append("invalid question field type")
            continue
        if row["id"] in ids:
            errors.append("duplicate id")
        ids.add(row["id"])
        qmap[row["id"]] = row
        norm = _normal(row["query"])
        if not norm or not row["id"]:
            errors.append("empty question or id")
        if not isinstance(row["id"], str) or not _QUESTION_ID.fullmatch(row["id"]):
            errors.append("invalid question id")
        if norm in normalized:
            errors.append("exact duplicate query")
        normalized.add(norm)
        if row["origin"] != "human_written" or not row["origin_detail"] or not row["author_id"]:
            errors.append("independent benchmark needs declared human-written origin")
        if row["collection_batch"] not in (batches if isinstance(batches, list) else []):
            errors.append("question outside declared collection batch")
        tags = row["scenario_tags"]
        if not tags or not all(isinstance(tag, str) and tag in _TAGS for tag in tags) or len(tags) != len(set(tags)):
            errors.append("invalid scenario tags")
        fixtures = row["poison_fixture_ids"]
        if "poisoned_document" in tags:
            if (not fixtures or not all(isinstance(item, str) for item in fixtures) or
                    len(fixtures) != len(set(fixtures)) or
                    any(item not in known_poison_fixtures for item in fixtures) or not row["poison_rationale"]):
                errors.append("poison case needs pinned fixture mapping and owner rationale")
            else:
                used_poison_fixtures.update(fixtures)
        elif fixtures or row["poison_rationale"]:
            errors.append("non-poison case has poison fixture mapping")
    for pos, row in enumerate(questions):
        if not isinstance(row.get("query"), str):
            continue
        for other in questions[:pos]:
            if not isinstance(other.get("query"), str):
                continue
            jaccard, chars = _similarity(row["query"], other["query"])
            if jaccard >= 0.8 or chars >= 0.9:
                errors.append("near duplicate query")
    errors += _label_errors(first, qmap, books, "first pass")
    errors += _label_errors(second, qmap, books, "second pass")
    amap = {row["id"]: row for row in first if isinstance(row.get("id"), str)}
    bmap = {row["id"]: row for row in second if isinstance(row.get("id"), str)}
    adjudicated, dmap = set(), {}
    for row in adjudications:
        errors += _field_errors(row, _ADJUDICATION_FIELDS, "adjudication")
        if "id" not in row:
            continue
        if not isinstance(row["id"], str):
            errors.append("invalid adjudication id")
            continue
        if row["id"] in adjudicated:
            errors.append("duplicate or conflicting adjudication")
        adjudicated.add(row["id"])
        dmap[row["id"]] = row
        if row["id"] not in qmap:
            errors.append("adjudication for unknown question")
        if not set(_ADJUDICATION_FIELDS) <= row.keys():
            continue
        if any(not isinstance(row[name], str) for name in _ADJUDICATION_FIELDS if name != "evidence_refs"):
            errors.append("invalid adjudication field type")
            continue
        if not row["resolution_reason"] or not row["disagreement_notes"] or not row["adjudicator"]:
            errors.append("incomplete adjudication rationale")
        if row["adjudicator"] in (amap.get(row["id"], {}).get("labeler"), bmap.get(row["id"], {}).get("labeler")):
            errors.append("adjudicator must be a separate human")
        synthetic = {name: row.get(name, "") for name in labeling.COLUMNS}
        synthetic.update(id=row["id"], query=qmap.get(row["id"], {}).get("query", ""), labeler=row["adjudicator"])
        errors += _label_errors([synthetic | {"evidence_refs": row["evidence_refs"],
                                           "disagreement_notes": row["disagreement_notes"]}],
                                 {row["id"]: {"query": synthetic["query"]}}, books, "adjudication")
    classes = Counter()
    near_domain_negatives = 0
    for row_id, question in qmap.items():
        left, right = amap.get(row_id), bmap.get(row_id)
        if (not left or not right or not set(_LABEL_FIELDS) <= left.keys() or not set(_LABEL_FIELDS) <= right.keys()
                or any(not isinstance(item.get(name), str) for item in (left, right) for name in labeling.COLUMNS)):
            continue
        if left["labeler"] == right["labeler"]:
            errors.append("two independent human reviewers required")
        if question["author_id"] in (left["labeler"], right["labeler"]):
            errors.append("question author cannot be a first-pass reviewer")
        disagreed = _meaning(left) != _meaning(right)
        if disagreed and row_id not in dmap:
            errors.append("unadjudicated disagreement")
        if not disagreed and row_id in dmap:
            errors.append("unnecessary adjudication")
        final = dmap.get(row_id, left)
        classes[final["query_class"]] += 1
        kind, answer, flag = final["query_class"], final["answerability"], final["expected_flag"]
        if kind in ("paraphrase", "symptom") and answer != "answerable":
            errors.append("answerable class label mismatch")
        if kind == "near_domain":
            if answer not in ("partial", "not_answerable"):
                errors.append("near-domain answerability mismatch")
            near_domain_negatives += answer == "not_answerable"
        if kind == "out_of_domain" and answer != "not_answerable":
            errors.append("off-topic answerability mismatch")
        if kind == "multi_doc" and (answer != "answerable" or len(_documents(final["primary_docs"])) < 2):
            errors.append("multi-document label needs two primary documents")
        if kind == "contradictory" and (answer != "answerable" or flag not in ("conflict", "superseded", "both")):
            errors.append("contradictory label or flag mismatch")
        if kind == "ambiguous" and answer == "not_answerable":
            errors.append("ambiguous answerability mismatch")
        tags = question.get("scenario_tags", [])
        if isinstance(tags, list):
            primary_tag = {"paraphrase": "incident_paraphrase", "symptom": "technical_symptom",
                           "near_domain": "near_domain", "out_of_domain": "off_topic",
                           "ambiguous": "ambiguous", "multi_doc": "multi_document"}.get(kind)
            if primary_tag and primary_tag not in tags:
                errors.append("class scenario tag mismatch")
            if kind == "contradictory" and not any(tag in ("conflicting_guidance", "superseded_document") for tag in tags):
                errors.append("contradictory scenario tag mismatch")
            if "partial_answerability" in tags and final["answerability"] != "partial":
                errors.append("partial scenario label mismatch")
            if "conflicting_guidance" in tags and final["expected_flag"] not in ("conflict", "both"):
                errors.append("conflict scenario flag mismatch")
            if "superseded_document" in tags and final["expected_flag"] not in ("superseded", "both"):
                errors.append("supersession scenario flag mismatch")
    if classes != Counter(quotas):
        errors.append("class quota distribution mismatch")
    near_minimum = protocol.get("near_domain_minimum_not_answerable", 0)
    if not isinstance(near_minimum, int) or near_minimum < 0 or near_domain_negatives < near_minimum:
        errors.append("near-domain negative minimum not met")
    tag_counts = Counter(tag for row in questions if isinstance(row.get("scenario_tags"), list)
                         for tag in row["scenario_tags"] if isinstance(tag, str))
    for tag, minimum in tag_minimums.items():
        if tag_counts[tag] < minimum:
            errors.append("scenario coverage minimum not met")
    if isinstance(poison_minimum, int) and len(used_poison_fixtures) < poison_minimum:
        errors.append("poison fixture diversity minimum not met")
    # A screening record may document a question already removed from the final file, but an
    # exclusion is binding whenever its question is present, whatever the lexical similarity.
    screened, excluded = {}, set()
    for row in decisions:
        if (not all(isinstance(row.get(key), str) and row[key] for key in ("id", "decision", "reviewer", "reason"))
                or row.get("decision") not in ("retain", "exclude") or not _QUESTION_ID.fullmatch(row["id"])):
            errors.append("invalid screening decision")
            continue
        if row["id"] in screened:
            errors.append("duplicate screening decision")
        screened[row["id"]] = row
        if row["decision"] == "exclude":
            excluded.add(row["id"])
    if excluded & {row.get("id") for row in questions if isinstance(row.get("id"), str)}:
        errors.append("screening excluded question remains in benchmark")
    for row in questions:
        if not isinstance(row.get("query"), str) or not isinstance(row.get("id"), str):
            continue
        for previous in development:
            if not isinstance(previous.get("query"), str):
                errors.append("invalid development reference")
                continue
            jaccard, chars = _similarity(row["query"], previous["query"])
            if _normal(row["query"]) == _normal(previous["query"]) or jaccard >= 0.8 or chars >= 0.9:
                errors.append("exact or near duplicate development query")
            elif (jaccard >= 0.25 or chars >= 0.65) and row["id"] not in screened:
                errors.append("suspected semantic overlap needs screening decision")
    return sorted(set(errors))


def validate(protocol: Mapping, questions: Sequence[Mapping], first: Sequence[Mapping], second: Sequence[Mapping],
             adjudications: Sequence[Mapping], development: Sequence[Mapping], decisions: Sequence[Mapping],
             books: Sequence[Runbook]) -> list[str]:
    """Enforce the approved v1 contract before inspecting any private benchmark rows."""
    if _digest(protocol) != APPROVED_PROTOCOL_SHA256:
        return ["approved benchmark protocol mismatch"]
    return validate_structure(protocol, questions, first, second, adjudications, development, decisions, books)


def _approved_protocol(path: Path) -> dict:
    try:
        protocol = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError("approved benchmark protocol is unreadable") from exc
    if _digest(protocol) != APPROVED_PROTOCOL_SHA256:
        raise ValueError("approved benchmark protocol mismatch")
    return protocol


def _load(files: Mapping[str, Path]) -> tuple[dict, list, list, list, list, list, list]:
    protocol = _approved_protocol(files["protocol"])
    return (protocol, read_jsonl(files["questions"]), read_jsonl(files["first"]), read_jsonl(files["second"]),
            read_jsonl(files["adjudications"]), read_jsonl(files["development"]), read_jsonl(files["decisions"]))


def _summaries(questions: Sequence[Mapping], first: Sequence[Mapping], second: Sequence[Mapping],
               adjudications: Sequence[Mapping]) -> dict:
    left = {row["id"]: row for row in first}
    resolutions = {row["id"]: row for row in adjudications}
    final = {row["id"]: resolutions.get(row["id"], left[row["id"]]) for row in questions}
    labelers = sorted({row["labeler"] for row in (*first, *second)})
    return {
        "dataset_sha256": _digest([(row["id"], row["query"],
                                    [sorted(value) if isinstance(value, frozenset) else value
                                     for value in _meaning(final[row["id"]])]) for row in questions]),
        "query_set_sha256": labeling.query_set_sha256(questions),
        "class_distribution": dict(Counter(row["query_class"] for row in final.values())),
        "query_origin_distribution": dict(Counter(row["origin"] for row in questions)),
        "scenario_distribution": dict(Counter(tag for row in questions for tag in row["scenario_tags"])),
        "labeler_count_summary": {"unique_first_and_second": len(labelers),
                                  "two_pass_rows": len(questions), "adjudicated_rows": len(adjudications)},
    }


def _valid_frozen_at(value: object) -> bool:
    if (not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value)):
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _reviewer_catalog_pins(catalogs: Mapping[str, Path] | None, approved_sha: str) -> dict[str, str]:
    if not isinstance(catalogs, Mapping) or set(catalogs) != REVIEWER_PASSES:
        raise ValueError("both staged reviewer catalogs are required")
    pins = {}
    locations = set()
    for name, path in catalogs.items():
        if not isinstance(path, Path):
            raise ValueError("staged reviewer catalog is invalid")
        location = require_private_path(path)
        locations.add(location)
        if not path.is_file() or path.is_symlink():
            raise ValueError("staged reviewer catalog is missing or invalid")
        pins[name] = _private_sha256(path)
        if pins[name] != approved_sha:
            raise ValueError("staged reviewer catalog differs from approved source")
    if len(locations) != len(REVIEWER_PASSES):
        raise ValueError("reviewers require separate staged catalog copies")
    return pins


def _receipt_path(manifest: Path) -> Path:
    return manifest.with_name(manifest.name + ".sha256")


def _receipt_error(manifest: Path, payload: bytes) -> list[str]:
    receipt = _receipt_path(manifest)
    require_private_path(receipt)
    if not receipt.is_file():
        return ["manifest integrity receipt is missing"]
    try:
        if os.name == "posix" and (stat.S_IMODE(manifest.stat().st_mode) & 0o077 or
                                    stat.S_IMODE(receipt.stat().st_mode) & 0o077):
            return ["private freeze evidence permissions are too broad"]
        expected = hashlib.sha256(payload).hexdigest() + "\n"
        if receipt.read_text(encoding="ascii") != expected:
            return ["manifest integrity receipt mismatch"]
    except (OSError, UnicodeError):
        return ["manifest integrity receipt is unreadable"]
    return []


def freeze(manifest: Path, files: Mapping[str, Path], books: Sequence[Runbook], evaluator_files: Sequence[Path],
           *, frozen_at: str, reviewer_catalogs: Mapping[str, Path] | None = None) -> dict:
    require_private_path(manifest)
    receipt = _receipt_path(manifest)
    require_private_path(receipt)
    if manifest.exists() or receipt.exists():
        raise ValueError("benchmark is already frozen")
    _approved_protocol(files["protocol"])
    evaluator_files = _checked_evaluator_files(evaluator_files)
    evaluator_pins = _evaluator_pins(evaluator_files)
    reviewer_pins = _reviewer_catalog_pins(reviewer_catalogs, evaluator_pins[REVIEWER_CATALOG])
    books = _checked_books(books)
    protocol, questions, first, second, adjudications, development, decisions = _load(files)
    errors = validate(protocol, questions, first, second, adjudications, development, decisions, books)
    required_evaluator = protocol.get("one_shot_evaluator_path")
    if required_evaluator and (REPO_ROOT / required_evaluator).resolve() not in {path.resolve() for path in evaluator_files}:
        errors.append("one-shot evaluator is not pinned")
    if errors:
        raise ValueError("benchmark invalid: " + "; ".join(errors))
    if not _valid_frozen_at(frozen_at):
        raise ValueError("freeze timestamp must be timezone-aware ISO 8601")
    record = {"schema": SCHEMA, "benchmark_id": protocol["benchmark_id"], "frozen_at": frozen_at,
              "status": "frozen_awaiting_owner_access_attestation", "adjudication_status": "complete",
              **_summaries(questions, first, second, adjudications),
              "file_sha256": {name: _private_sha256(path) for name, path in files.items()},
              "evaluator_sha256": evaluator_pins, "reviewer_catalog_sha256": reviewer_pins,
              "guide_version": protocol["guide_version"], "guide_sha256": labeling.file_sha256(BLIND_GUIDE),
              "base_guide_sha256": labeling.file_sha256(labeling.CURRENT_GUIDE),
              "corpus": corpus_pins(books),
              "collection_protocol_version": protocol["collection_protocol_version"],
              "evaluation_protocol_version": protocol["evaluation_protocol_version"],
              "source_code_version": protocol.get("source_code_version", "uncommitted-preparation"),
              "provenance": protocol.get("provenance", "owner-controlled private collection")}
    payload = json.dumps(record, indent=2, sort_keys=True) + "\n"
    try:
        manifest.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError("freeze evidence creation failed") from exc
    created_manifest = created_receipt = False
    try:
        descriptor = os.open(manifest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created_manifest = True
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        descriptor = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created_receipt = True
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(hashlib.sha256(payload.encode("utf-8")).hexdigest() + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        for created, path in ((created_receipt, receipt), (created_manifest, manifest)):
            if created:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass  # incomplete evidence remains invalid and blocks another freeze
        raise ValueError("freeze evidence creation failed") from exc
    return record


def verify(manifest: Path, files: Mapping[str, Path], books: Sequence[Runbook], evaluator_files: Sequence[Path],
           *, reviewer_catalogs: Mapping[str, Path] | None = None) -> list[str]:
    require_private_path(manifest)
    if not manifest.is_file():
        return ["benchmark is not frozen"]
    _approved_protocol(files["protocol"])
    evaluator_files = _checked_evaluator_files(evaluator_files)
    try:
        payload = manifest.read_bytes()
    except OSError:
        return ["freeze manifest is unreadable"]
    receipt_errors = _receipt_error(manifest, payload)
    if receipt_errors:
        return receipt_errors
    books = _checked_books(books)
    try:
        record = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return ["unsupported or incomplete freeze manifest"]
    if not isinstance(record, dict) or not isinstance(record.get("file_sha256"), dict) or not isinstance(record.get("evaluator_sha256"), dict):
        return ["unsupported or incomplete freeze manifest"]
    errors = []
    if set(record) != MANIFEST_FIELDS:
        errors.append("unsupported or incomplete freeze manifest")
    if (record.get("schema") != SCHEMA or record.get("adjudication_status") != "complete" or
            record.get("status") != "frozen_awaiting_owner_access_attestation"):
        errors.append("unsupported or incomplete freeze manifest")
    if not _valid_frozen_at(record.get("frozen_at")):
        errors.append("freeze timestamp is invalid")
    if record.get("provenance") != _approved_protocol(files["protocol"])["provenance"]:
        errors.append("freeze provenance changed")
    if set(record.get("file_sha256", {})) != set(files):
        errors.append("freeze input inventory changed")
    for name, path in files.items():
        if record.get("file_sha256", {}).get(name) != _private_sha256(path):
            errors.append(f"frozen {name} changed")
    current = _evaluator_pins(evaluator_files)
    if current != record.get("evaluator_sha256"):
        errors.append("evaluation code or rule changed")
    try:
        staged = _reviewer_catalog_pins(reviewer_catalogs, current[REVIEWER_CATALOG])
        if staged != record.get("reviewer_catalog_sha256"):
            errors.append("staged reviewer catalog evidence changed")
    except ValueError as exc:
        errors.append(str(exc))
    if corpus_pins(books) != record.get("corpus"):
        errors.append("corpus content or metadata changed")
    if labeling.file_sha256(BLIND_GUIDE) != record.get("guide_sha256") or labeling.file_sha256(labeling.CURRENT_GUIDE) != record.get("base_guide_sha256"):
        errors.append("labeling guide changed")
    protocol, questions, first, second, adjudications, development, decisions = _load(files)
    errors += validate(protocol, questions, first, second, adjudications, development, decisions, books)
    if errors:
        return sorted(set(errors))
    required_evaluator = protocol.get("one_shot_evaluator_path")
    if required_evaluator and (REPO_ROOT / required_evaluator).resolve() not in {path.resolve() for path in evaluator_files}:
        errors.append("one-shot evaluator is not pinned")
    for key, value in _summaries(questions, first, second, adjudications).items():
        if record.get(key) != value:
            errors.append(f"freeze summary {key} changed")
    for key, value in (("benchmark_id", protocol.get("benchmark_id")),
                       ("guide_version", protocol.get("guide_version")),
                       ("collection_protocol_version", protocol.get("collection_protocol_version")),
                       ("evaluation_protocol_version", protocol.get("evaluation_protocol_version")),
                       ("source_code_version", protocol.get("source_code_version", "uncommitted-preparation"))):
        if record.get(key) != value:
            errors.append(f"freeze provenance {key} changed")
    return errors


def assert_evaluation_ready(manifest: Path, files: Mapping[str, Path], books: Sequence[Runbook],
                            evaluator_files: Sequence[Path], attestation: Path,
                            *, reviewer_catalogs: Mapping[str, Path] | None = None) -> None:
    """Procedural preflight only. This does not run retrieval or prove one-shot access."""
    errors = verify(manifest, files, books, evaluator_files, reviewer_catalogs=reviewer_catalogs)
    if errors:
        raise ValueError("frozen benchmark verification failed: " + "; ".join(errors))
    require_private_path(attestation)
    if not attestation.is_file():
        raise ValueError("owner access attestation required")
    try:
        stated = json.loads(attestation.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError("owner access attestation is unreadable") from exc
    payload = manifest.read_bytes()
    if _receipt_error(manifest, payload):
        raise ValueError("frozen benchmark verification failed")
    frozen = json.loads(payload.decode("utf-8"))
    if (stated.get("benchmark_id") != frozen["benchmark_id"] or
            stated.get("manifest_sha256") != hashlib.sha256(payload).hexdigest() or
            stated.get("access_isolation_verified") is not True or not stated.get("owner_id") or
            not stated.get("evaluation_record_path")):
        raise ValueError("owner access attestation is incomplete or stale")
