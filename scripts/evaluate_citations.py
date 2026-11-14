#!/usr/bin/env python3
"""Run the offline citation-reference evaluation on labelled synthetic fixtures.

Makes no network, LLM, agent or SQLite call and writes nothing unless --output is given. The metrics describe citation
identifier validation only; they are not agent accuracy, factual correctness or a hallucination rate.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import citation_eval  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=citation_eval.FIXTURES)
    parser.add_argument("--output", type=Path, help="also write the JSON report here")
    args = parser.parse_args()
    report = citation_eval.run_evaluation(citation_eval.load_fixtures(args.fixtures))
    print(citation_eval.text_report(report))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"JSON: {args.output}")
    return 1 if report["fixtures"]["failed_ids"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
