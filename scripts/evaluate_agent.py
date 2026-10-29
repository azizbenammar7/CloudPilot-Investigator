#!/usr/bin/env python3
"""Run the offline incident dataset and existing safety suite without credentials."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.agent_eval import markdown_report, run_evaluation  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "artifacts" / "agent-eval")
    args = parser.parse_args()
    report = run_evaluation()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "report.json"
    markdown_path = args.output_dir / "report.md"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    markdown_path.write_text(markdown_report(report), encoding="utf-8")
    summary = report["summary"]
    print(f"Incident fixtures: {summary['passed']}/{summary['total']} passed; "
          f"existing safety: {report['legacy_safety_suite']['passed']}/"
          f"{report['legacy_safety_suite']['total']} passed")
    print(f"JSON: {json_path}\nMarkdown: {markdown_path}")
    return 0 if summary["failed"] == 0 and report["legacy_safety_suite"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
