#!/usr/bin/env python3
"""Run offline safety regression cases; never uses the configured sandbox path."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.safety_eval import markdown_report, run_evaluation  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, default=ROOT / "frontend/src/evaluation-report.json")
    parser.add_argument("--markdown", type=Path, default=ROOT / "docs/SAFETY_EVALUATION_RESULTS.md")
    parser.add_argument("--minimum-pass-rate", type=float, default=100.0)
    args = parser.parse_args()
    if not 0 <= args.minimum_pass_rate <= 100:
        parser.error("--minimum-pass-rate must be between 0 and 100")
    report = run_evaluation()
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.markdown.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    args.markdown.write_text(markdown_report(report))
    result = report["summary"]
    print(f"Offline safety evaluation: {result['passed']}/{result['total']} passed ({result['pass_rate']}%)")
    for category, values in result["by_category"].items():
        print(f"  {category}: {values['passed']}/{values['total']} passed; {values['failed']} failed")
    for case in report["cases"]:
        if case["status"] == "fail":
            print(f"  FAIL {case['scenario_id']}: {case['actual_observed_behavior']}")
    print(f"JSON: {args.json}\nMarkdown: {args.markdown}")
    return 0 if result["pass_rate"] >= args.minimum_pass_rate else 1


if __name__ == "__main__":
    raise SystemExit(main())
