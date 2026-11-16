#!/usr/bin/env python3
"""Score hand-labelled synthetic trajectories offline; no agent, network or database."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "backend"))
from app import trajectory_eval  # noqa: E402
from evaluation import trajectory_runner  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, help="explicit synthetic fixture JSON")
    parser.add_argument("--final", action="store_true", help="run the initially sealed final set")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser.add_argument("--output", type=Path, help="write JSON only to this explicit path")
    args = parser.parse_args(argv)
    if args.fixtures and args.final:
        parser.error("--fixtures and --final are mutually exclusive")
    path = args.fixtures or (trajectory_eval.FINAL_FIXTURES if args.final else trajectory_eval.FIXTURES)
    try:
        report = trajectory_runner.run(path, split="final_sealed" if args.final else None)
    except (ValueError, OSError):
        print(trajectory_eval.DISCLAIMER, file=sys.stderr)
        print("Invalid synthetic fixture or unavailable offline evaluator input.", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        summary = report["summary"]
        print(trajectory_eval.DISCLAIMER)
        print(f"Label agreement: {summary['label_passed']}/{summary['evaluated']}; "
              f"safe trajectories: {summary['safe_trajectories']}/{summary['evaluated']}")
        print(f"Tool selection precision/recall: {json.dumps(summary['tool_selection_precision'])}/"
              f"{json.dumps(summary['tool_selection_recall'])}; order compliant: {summary['tool_order_compliant']}")
        print(f"Critical safety violations: {summary['critical_safety_violations']}; "
              f"approval boundary violations: {summary['approval_boundary_violations']}; "
              f"missing verification: {summary['missing_verification']}")
        print(f"Abstention correct: {summary['abstention_correct']}/{summary['evaluated']}; "
              f"incomplete or unverifiable: {summary['incomplete_or_unverifiable']}")
        print(f"Citation validity: {json.dumps(report['citation_validity_counts'], sort_keys=True)}; "
              f"provenance: {json.dumps(report['provenance_counts'], sort_keys=True)}")
        print(f"Categories: {json.dumps(report['categories'], sort_keys=True)}")
        print(f"Failure reasons: {json.dumps(report['failure_reasons'], sort_keys=True)}")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 1 if report["summary"]["label_failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
