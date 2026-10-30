#!/usr/bin/env python3
"""Run the offline retrieval benchmark. Makes no network, LLM, agent or SQLite call."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.knowledge import rag_eval  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "artifacts" / "rag-eval")
    parser.add_argument("--update-baseline", action="store_true", help="rewrite the checked-in report and results")
    parser.add_argument("--check", action="store_true", help="fail if the checked-in report differs from this run")
    args = parser.parse_args()
    report = rag_eval.run_evaluation()
    stable = json.loads(json.dumps(rag_eval.stable_report(report)))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.output_dir / "report.md").write_text(rag_eval.markdown_report(report), encoding="utf-8")
    if args.update_baseline:
        rag_eval.REPORT_JSON.write_text(json.dumps(stable, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        rag_eval.REPORT_MARKDOWN.write_text(rag_eval.markdown_report(stable), encoding="utf-8")
    default = report["configuration"]["default_strategy"]
    held_out = report["strategies"][default]["test"]
    print(f"Default {default}: held-out R@5 {held_out['recall_at_5']}, MRR {held_out['mrr']}, "
          f"abstention {held_out['negative_abstention_rate']}")
    failures = rag_eval.gate_failures(report)
    if args.check and stable != json.loads(rag_eval.REPORT_JSON.read_text(encoding="utf-8")):
        failures.append("checked-in report differs from this run")
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"JSON: {args.output_dir / 'report.json'}\nMarkdown: {args.output_dir / 'report.md'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
