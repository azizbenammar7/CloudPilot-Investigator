#!/usr/bin/env python3
"""Validate, index and search the synthetic runbook corpus. Runs offline, with no SQLite access."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.knowledge.corpus import CATEGORIES, RUNBOOK_DIR, CorpusError, load_corpus  # noqa: E402
from app.knowledge.engine import DEFAULT_STRATEGY, Filters, KnowledgeEngine  # noqa: E402
from app.knowledge.grounding import grounding_packet  # noqa: E402


def validate(args) -> int:
    engine = KnowledgeEngine(load_corpus(args.corpus, repo_root=ROOT))
    print(f"{len(engine.books)} documents, {len(engine.index.chunks)} chunks")
    print(f"Fingerprint: {engine.index.fingerprint}")
    if engine.quarantined:
        print(f"Flagged documents: {', '.join(sorted(engine.quarantined))}")
        return 1
    return 0


def search(args) -> int:
    engine = KnowledgeEngine(load_corpus(args.corpus, repo_root=ROOT))
    filters = Filters(category=args.category, doc_type=args.doc_type, platform=args.platform, section=args.section)
    response = engine.retrieve(args.query, strategy=args.strategy, k=args.k, filters=filters,
                               include_superseded=args.include_superseded)
    print(json.dumps(grounding_packet(response, engine.index), indent=2, sort_keys=True))
    return 1 if response.status in ("invalid_request", "failed") else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("validate", help="validate the corpus and print its index fingerprint")
    check.add_argument("--corpus", type=Path, default=RUNBOOK_DIR)
    check.set_defaults(run=validate)
    find = commands.add_parser("search", help="print the grounding packet for a query")
    find.add_argument("query")
    find.add_argument("--corpus", type=Path, default=RUNBOOK_DIR)
    find.add_argument("--strategy", default=DEFAULT_STRATEGY)
    find.add_argument("--k", type=int, default=5)
    find.add_argument("--category", help=f"one of: {', '.join(sorted(CATEGORIES))}")
    find.add_argument("--doc-type")
    find.add_argument("--platform")
    find.add_argument("--section", help="section slug, such as diagnostic-procedures")
    find.add_argument("--include-superseded", action="store_true")
    find.set_defaults(run=search)
    args = parser.parse_args()
    try:
        return args.run(args)
    except CorpusError as error:
        print(f"Corpus invalid: {error.code}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
