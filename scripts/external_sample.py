#!/usr/bin/env python3
"""Fetch or verify the pinned Stage 1 external sample. Fetch uses the network; verify runs offline."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from evaluation import external_sample as sample  # noqa: E402


def fetch() -> int:
    plan = sample.build_plan()
    print(f"Plan matches approval: {len(plan)} files, {sum(item['size'] for item in plan)} bytes")
    files = sample.fetch(plan)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sample.MANIFEST.write_text(json.dumps(sample.build_manifest(files, stamp), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Stored {len(files)} files and wrote {sample.MANIFEST.name}")
    return verify()


def verify() -> int:
    data = json.loads(sample.MANIFEST.read_text(encoding="utf-8"))
    problems = sample.verify_files(data["files"], sample.EXTERNAL_DIR)
    print(f"Verified {data['file_count']} files, {data['total_bytes']} bytes, {len(problems)} problems")
    for problem in problems:
        print(f"FAIL {problem}")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("fetch", "verify"))
    try:
        return fetch() if parser.parse_args().command == "fetch" else verify()
    except ValueError as error:
        print(f"FAIL {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
