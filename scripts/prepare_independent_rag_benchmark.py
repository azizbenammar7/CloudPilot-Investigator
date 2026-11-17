#!/usr/bin/env python3
"""Validate or freeze a private human-labelled RAG set; never run retrieval."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.knowledge.corpus import load_corpus  # noqa: E402
from evaluation import independent_benchmark as benchmark  # noqa: E402

EVALUATOR_FILES = tuple(ROOT / name for name in (
    "backend/evaluation/independent_benchmark.py",
    "backend/evaluation/labeling.py",
    "backend/app/knowledge/rag_eval.py",
    "backend/app/knowledge/engine.py",
    "backend/app/knowledge/corpus.py",
    "backend/app/knowledge/chunking.py",
    "backend/app/knowledge/index.py",
    "backend/app/knowledge/retrievers.py",
    "backend/app/knowledge/synonyms.py",
    "backend/evaluation/neural_eval.py",
    "backend/evaluation/onnx_provider.py",
    "backend/evaluation/embedding_model.py",
    "backend/evaluation/rag_v2/sre_synonyms_v2.json",
    "scripts/rag_relevance_research.py",
    "scripts/prepare_independent_rag_benchmark.py",
    "backend/requirements.lock.txt",
    "backend/requirements-dev.lock.txt",
))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("export-visible", "check", "freeze", "verify", "preflight"))
    parser.add_argument("--protocol", type=Path)
    parser.add_argument("--questions", type=Path)
    parser.add_argument("--first", type=Path)
    parser.add_argument("--second", type=Path)
    parser.add_argument("--adjudications", type=Path)
    parser.add_argument("--development", type=Path)
    parser.add_argument("--decisions", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--one-shot-evaluator", type=Path,
                        help="reviewed future evaluator source; required before freeze/verify/preflight")
    parser.add_argument("--attestation", type=Path, help="owner attestation, required for preflight only")
    args = parser.parse_args()
    if args.command == "export-visible":
        if args.development is None:
            parser.error("export-visible requires --development")
        try:
            print(json.dumps(benchmark.export_visible_references(args.development), sort_keys=True))
            return 0
        except (OSError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            print(json.dumps({"status": "error", "reason": reason}), file=sys.stderr)
            return 2
    names = ("protocol", "questions", "first", "second", "adjudications", "development", "decisions", "manifest")
    missing = [name for name in names if getattr(args, name) is None]
    if missing:
        parser.error("missing required paths: " + ", ".join(missing))
    files = {name: getattr(args, name) for name in names if name != "manifest"}
    try:
        for name, path in files.items():
            if name != "protocol":
                benchmark.require_private_path(path)
        benchmark.require_private_path(args.manifest)
        books = load_corpus()
        evaluator_files = EVALUATOR_FILES
        if args.command in ("freeze", "verify", "preflight"):
            protocol = json.loads(files["protocol"].read_text(encoding="utf-8"))
            expected = ROOT / protocol.get("one_shot_evaluator_path", "")
            if (args.one_shot_evaluator is None or not expected.is_file() or
                    args.one_shot_evaluator.resolve() != expected.resolve() or not expected.resolve().is_relative_to(ROOT)):
                raise ValueError("reviewed one-shot evaluator source is required before freeze or verification")
            evaluator_files += (expected,)
        if args.command == "check":
            protocol, questions, first, second, adjudications, development, decisions = benchmark._load(files)
            problems = benchmark.validate(protocol, questions, first, second, adjudications, development, decisions, books)
            print(json.dumps({"status": "validation_passed_not_frozen" if not problems else "not_ready", "question_count": len(questions),
                              "first_pass_count": len(first), "second_pass_count": len(second),
                              "adjudicated_count": len(adjudications), "problem_codes": problems}, sort_keys=True))
            return 0 if not problems else 2
        if args.command == "freeze":
            record = benchmark.freeze(args.manifest, files, books, evaluator_files,
                                      frozen_at=datetime.now(timezone.utc).isoformat())
            print(json.dumps({"status": record["status"], "question_count": record["labeler_count_summary"]["two_pass_rows"],
                              "manifest_sha256": benchmark.labeling.file_sha256(args.manifest)}, sort_keys=True))
            return 0
        if args.command == "verify":
            problems = benchmark.verify(args.manifest, files, books, evaluator_files)
            print(json.dumps({"status": "frozen_valid" if not problems else "invalid", "problem_codes": problems}, sort_keys=True))
            return 0 if not problems else 2
        if args.attestation is None:
            parser.error("preflight requires --attestation")
        benchmark.assert_evaluation_ready(args.manifest, files, books, evaluator_files, args.attestation)
        print(json.dumps({"status": "procedural_preflight_passed", "evaluation_executed": False}, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        # Do not echo file contents, identifiers, queries or human notes on failures.
        message = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else type(exc).__name__
        print(json.dumps({"status": "error", "reason": message}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
