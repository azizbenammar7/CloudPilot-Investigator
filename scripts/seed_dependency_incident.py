#!/usr/bin/env python3
"""Create Scenario B in a new explicit SQLite file; never touch an existing sandbox."""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import store  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path, help="new isolated SQLite file")
    args = parser.parse_args()
    path = args.db.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        parser.error(f"refusing existing database: {path}")
    os.close(descriptor)
    os.environ["CLOUDPILOT_DB_PATH"] = str(path)
    store.initialize("INC-2043")
    print(f"Seeded INC-2043 at {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
