#!/usr/bin/env python3
"""Run the offline citation evaluations on labelled synthetic fixtures.

--version v1 (the default): Phase 2.1 citation-reference validation, unchanged. Makes no network, LLM, agent or SQLite
call. Its metrics describe citation identifier validation only; they are not agent accuracy, factual correctness or a
hallucination rate.

--version v2: Phase 2.2 citation-provenance evaluation. These metrics evaluate deterministic scoring logic on synthetic
labelled fixtures. They do not measure LLM accuracy, hallucination rate, semantic support or real-agent grounding.
The runner (backend/evaluation/citation_provenance_v2.py) writes each scenario's synthetic ledger to a throwaway
SQLite file in a fresh temporary directory, the production verifier reads it back read-only, and the directory is
deleted; no other database is opened. No network, LLM or agent call.

Nothing is written unless --output is given. Exit status: 0 all fixtures pass, 1 a labelled fixture fails, 2 invalid
arguments or an invalid fixture file.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import citation_eval  # noqa: E402


def _write(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _v2(args) -> int:
    # Imported only for v2, so the default v1 run loads exactly what it always did.
    from app import citation_eval_v2
    from evaluation import citation_provenance_v2
    try:
        fixtures = citation_eval_v2.load_fixtures(args.fixtures or citation_eval_v2.FIXTURES)
        report = citation_provenance_v2.run_evaluation(fixtures)
    except (ValueError, OSError) as error:
        # Loader messages name a position and field only, never fixture text.
        message = str(error) if isinstance(error, ValueError) else "fixture file unreadable"
        print(f"Invalid v2 evaluation input: {message}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(citation_eval_v2.text_report(report))
    if args.output:
        _write(args.output, report)
        print(f"JSON: {args.output}", file=sys.stderr if args.json else sys.stdout)
    return 1 if report["scenarios"]["failed_ids"] else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", choices=("v1", "v2"), default="v1",
                        help="v1: Phase 2.1 identifier validation (default); v2: Phase 2.2 provenance evaluation")
    parser.add_argument("--fixtures", type=Path, help="fixture file (default: the version's checked-in fixtures)")
    parser.add_argument("--output", type=Path, help="also write the JSON report here")
    parser.add_argument("--json", action="store_true", help="print the JSON report instead of text (--version v2)")
    args = parser.parse_args()
    if args.version == "v2":
        return _v2(args)
    if args.json:
        parser.error("--json requires --version v2")
    report = citation_eval.run_evaluation(citation_eval.load_fixtures(args.fixtures or citation_eval.FIXTURES))
    print(citation_eval.text_report(report))
    if args.output:
        _write(args.output, report)
        print(f"JSON: {args.output}")
    return 1 if report["fixtures"]["failed_ids"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
