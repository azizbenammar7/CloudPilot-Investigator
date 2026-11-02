"""Build a provisional evaluation set that the tuning session never reads.

Every function that reports returns counts only. No function here ranks text, so no question can be filtered on how a
strategy handles it. The result is AI-generated and AI-labelled, so it can never be described as independent validation.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from app.knowledge.engine import MAX_QUERY_CHARS
from app.knowledge.text import tokenize

from . import labeling

# The holdout favours the two classes that the adoption rules test.
HOLDOUT_QUOTAS = {"paraphrase": 26, "near_domain": 30, "out_of_domain": 12, "symptom": 12, "ambiguous": 8, "multi_doc": 8,
                  "contradictory": 4}
DEV_QUOTAS = {"paraphrase": 14, "near_domain": 10, "out_of_domain": 8, "symptom": 8, "ambiguous": 7, "multi_doc": 7,
              "contradictory": 6}
GENERATOR_REQUESTS = {"paraphrase": 48, "symptom": 24, "multi_doc": 18, "contradictory": 12, "near_domain": 48,
                      "out_of_domain": 24, "ambiguous": 18}
CONTESTED = "contested"
MISMATCH = "target_mismatch"
_UNUSED = (CONTESTED, MISMATCH)
_ALLOWED = {"paraphrase": {"answerable"}, "symptom": {"answerable"}, "multi_doc": {"answerable"},
            "contradictory": {"answerable"}, "ambiguous": {"answerable", "partial"},
            "near_domain": {"partial", "not_answerable"}, "out_of_domain": {"not_answerable"}}
_COPY_WORDS = 5
MANIFEST = Path(__file__).resolve().parent / "sealed" / "provisional_eval_v1.manifest.json"
ADOPTION_RULES = MANIFEST.parent / "adoption_rules_v1.md"
CROSS_DOMAIN_SPLIT = MANIFEST.parent / "cross_domain_split_v1.json"


def _overlap(left: set[str], right: set[str]) -> float:
    return len(left & right) / len(left | right) if left | right else 0.0


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = text.lower().split()
    return {tuple(words[start:start + _COPY_WORDS]) for start in range(len(words) - _COPY_WORDS + 1)}


def screen(candidates: Iterable[Mapping[str, str]], seen: Sequence[Mapping], reference_text: str = "") -> tuple[list[dict], Counter]:
    """Filter on text alone. Rejections are counted by reason, and a retriever plays no part."""
    known = [set(tokenize(item["query"])) for item in seen]
    copied = _shingles(reference_text)
    kept, batch, reasons = [], [], Counter()
    for item in candidates:
        query, terms = item["query"].strip(), set(tokenize(item["query"]))
        if item["target_class"] not in HOLDOUT_QUOTAS:
            reasons["unknown_class"] += 1
        elif not query or not terms:
            reasons["empty"] += 1
        elif len(query) > MAX_QUERY_CHARS:
            reasons["too_long"] += 1
        elif item["target_class"] == "paraphrase" and _shingles(query) & copied:
            reasons["copies_runbook"] += 1
        elif any(_overlap(terms, other) >= labeling.MAX_REGRESSION_OVERLAP for other in known):
            reasons["near_seen_query"] += 1
        elif any(_overlap(terms, other) >= labeling.MAX_REGRESSION_OVERLAP for other in batch):
            reasons["duplicate_in_batch"] += 1
        else:
            batch.append(terms)
            kept.append({"target_class": item["target_class"], "query": query})
    return kept, reasons


def _salted(salt: str, text: str) -> str:
    return hashlib.sha256(f"{salt}:{text}".encode()).hexdigest()


def build_sheet(kept: Sequence[Mapping[str, str]], salt: str) -> tuple[list[dict], dict[str, str]]:
    """An unlabelled sheet in salted order. The target class stays apart so labellers never see it."""
    ordered = sorted(kept, key=lambda item: _salted(salt, item["query"]))
    sheet, targets = [], {}
    for number, item in enumerate(ordered, start=1):
        row_id = f"q-{number:04d}"
        sheet.append({name: "" for name in labeling.COLUMNS} | {"id": row_id, "query": item["query"]})
        targets[row_id] = item["target_class"]
    return sheet, targets


def _documents(cell: str) -> set[str]:
    return {item.strip() for item in cell.split(";") if item.strip()}


def _decide(first: Mapping[str, str], second: Mapping[str, str]) -> tuple[str, set[str], set[str]]:
    """The rule from RAG_DATASET_PROCESS.md. No model decides a contested row."""
    primary_a, primary_b = _documents(first["primary_docs"]), _documents(second["primary_docs"])
    support_a, support_b = _documents(first["supporting_docs"]), _documents(second["supporting_docs"])
    if first["answerability"] != second["answerability"]:
        return CONTESTED, set(), set()
    if primary_a == primary_b:
        shared = support_a & support_b
        if support_a == support_b:
            return "accepted", primary_a, shared
        needs_support = first["answerability"] == "partial" and not shared
        return (CONTESTED, set(), set()) if needs_support else ("supporting_disputed", primary_a, shared)
    if primary_a | support_a == primary_b | support_b and primary_a & primary_b:
        primary = primary_a & primary_b
        return "role_disputed", primary, (primary_a | support_a) - primary
    return CONTESTED, set(), set()


def _misses_target(target: str, answerability: str, primary: set[str]) -> bool:
    return answerability not in _ALLOWED[target] or (target == "multi_doc" and len(primary) < 2)


def resolve(first: Sequence[Mapping[str, str]], second: Sequence[Mapping[str, str]], targets: Mapping[str, str]) -> list[dict]:
    if labeling.query_set_sha256(first) != labeling.query_set_sha256(second):
        raise ValueError("resolution needs the same questions from both passes")
    other = {row["id"]: row for row in second}
    resolved = []
    for row in first:
        match = other[row["id"]]
        status, primary, supporting = _decide(row, match)
        flag = row["expected_flag"] if row["expected_flag"] == match["expected_flag"] else "disputed"
        if status != CONTESTED and _misses_target(targets[row["id"]], row["answerability"], primary):
            status = MISMATCH
        resolved.append({"id": row["id"], "query": row["query"], "query_class": targets[row["id"]],
                         "class_disputed": not row["query_class"] == match["query_class"] == targets[row["id"]],
                         "status": status, "answerability": row["answerability"] if status != CONTESTED else "",
                         "primary_docs": sorted(primary), "supporting_docs": sorted(supporting), "expected_flag": flag})
    return resolved


def split(rows: Sequence[Mapping], holdout_quotas: Mapping[str, int], dev_quotas: Mapping[str, int],
          salt: str) -> tuple[list[Mapping], list[Mapping]]:
    """Salted order within each class. The holdout fills first, and a class short of rows stays short."""
    holdout, dev = [], []
    for name, quota in holdout_quotas.items():
        members = sorted((row for row in rows if row["query_class"] == name and row["status"] not in _UNUSED),
                         key=lambda row: _salted(salt, row["id"]))
        holdout += members[:quota]
        dev += members[quota:quota + dev_quotas.get(name, 0)]
    return holdout, dev


def split_ids(ids: Iterable[str], salt: str) -> dict[str, list[str]]:
    """Half of a pool for tuning and half held out, in salted order. Ids only, so no question text is stored."""
    ordered = sorted(set(ids), key=lambda item: _salted(salt, item))
    middle = len(ordered) // 2
    return {"dev": sorted(ordered[:middle]), "holdout": sorted(ordered[middle:])}


def write_rows(path: Path, rows: Iterable[Mapping]) -> None:
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")


def _kappa(left: Sequence[str], right: Sequence[str]) -> float:
    total = len(left)
    observed = sum(a == b for a, b in zip(left, right)) / total
    first, second = Counter(left), Counter(right)
    expected = sum(first[name] * second[name] for name in first) / (total * total)
    return round((observed - expected) / (1 - expected), 4) if expected != 1 else 1.0


def consistency(first: Sequence[Mapping[str, str]], second: Sequence[Mapping[str, str]]) -> dict:
    other = {row["id"]: row for row in second}
    pairs = [(row, other[row["id"]]) for row in first]
    left, right = [a["answerability"] for a, _ in pairs], [b["answerability"] for _, b in pairs]
    return {"rows": len(pairs),
            "answerability_agreement": round(sum(a == b for a, b in zip(left, right)) / len(pairs), 4),
            "answerability_kappa": _kappa(left, right),
            "primary_exact_agreement": round(sum(_documents(a["primary_docs"]) == _documents(b["primary_docs"])
                                                 for a, b in pairs) / len(pairs), 4),
            "not_inter_annotator_agreement": "Both passes are related models, so this measures consistency, not truth."}


def summary(resolved: Sequence[Mapping], chosen: Sequence[Mapping]) -> dict:
    """Aggregates only. This is the only view of the set that may reach the session doing the tuning."""
    return {"resolved_rows": len(resolved), "chosen_rows": len(chosen),
            "resolved_by_status": dict(Counter(row["status"] for row in resolved)),
            "chosen_by_class": dict(Counter(row["query_class"] for row in chosen)),
            "chosen_by_status": dict(Counter(row["status"] for row in chosen)),
            "chosen_by_answerability": dict(Counter(row.get("answerability", "") for row in chosen)),
            "class_disputed": sum(bool(row.get("class_disputed")) for row in chosen)}


def build_manifest(sealed_file: Path, dev_file: Path, counts: Mapping, pins: Mapping, frozen_at: str) -> dict:
    return {"dataset": "cloudpilot-provisional-eval", "version": "1.0.0", "frozen_at": frozen_at,
            "query_source": "ai-generated", "label_source": "ai-generated", "independent_human_labels": False,
            "evaluation_status": "provisional", "opened": False,
            "isolation": "Convention only. Agents share one filesystem, and related models wrote the questions and labels.",
            "sealed_sha256": labeling.file_sha256(sealed_file), "dev_sha256": labeling.file_sha256(dev_file),
            "counts": dict(counts), "pins": dict(pins)}


def write_manifest(target: Path, manifest: Mapping) -> None:
    """A freeze that could be rewritten would prove nothing."""
    if target.exists():
        raise ValueError("this set is already frozen")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
