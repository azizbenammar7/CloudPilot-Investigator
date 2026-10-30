#!/usr/bin/env python3
"""Create and control one private reviewer session. Never contacts Cominty."""
import argparse
import getpass
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import reviewer_session, store, telemetry  # noqa: E402


def load_private_env(path: Path, allow_expired: bool = False):
    from dotenv import load_dotenv
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("Reviewer environment file must exist with private permissions")
    load_dotenv(path, override=True)
    if not reviewer_session.enabled():
        raise ValueError("Reviewer mode must be enabled in the private environment file")
    reviewer_session.assert_active(allow_expired=allow_expired)
    owner = os.getenv("CLOUDPILOT_ADMIN_TOKEN", "")
    reviewer = os.getenv("CLOUDPILOT_REVIEWER_TOKEN", "")
    if len(owner) < 32 or len(reviewer) < 32 or owner == reviewer or not os.getenv("CLOUDPILOT_REVIEWER_ID"):
        raise ValueError("Distinct owner and reviewer credentials are required")
    supplied = getpass.getpass("Owner token: ")
    if not secrets.compare_digest(supplied, owner):
        raise ValueError("Owner authentication failed")


def create(directory: Path, hours: int):
    if not 1 <= hours <= 24:
        raise ValueError("Session lifetime must be 1-24 hours")
    directory = directory.expanduser().resolve()
    if (directory.exists() or any((parent / ".git").exists() for parent in (directory, *directory.parents))
            or ROOT == directory or ROOT in directory.parents):
        raise ValueError("Choose a new directory outside the repository")
    directory.mkdir(mode=0o700)
    path = directory / "incident.sqlite"
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    incident_id = "INC-R-" + secrets.token_hex(4).upper()
    session_id = "review-" + secrets.token_hex(12)
    expiry = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
    os.environ["CLOUDPILOT_REVIEWER_MODE"] = "0"
    os.environ["CLOUDPILOT_DB_PATH"] = str(path)
    store.create_reviewer_fixture(incident_id, session_id, expiry)
    print(f"Created private synthetic incident {incident_id}\n"
          f"CLOUDPILOT_REVIEWER_MODE=1\nCLOUDPILOT_REVIEWER_DATA_ROOT={directory}\n"
          f"CLOUDPILOT_DB_PATH={path}\nCLOUDPILOT_SESSION_ID={session_id}\n"
          f"CLOUDPILOT_INCIDENT_ID={incident_id}\nExpires: {expiry}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("create", help="create a new synthetic incident and private SQLite file")
    new.add_argument("directory", type=Path)
    new.add_argument("--hours", type=int, default=4)
    for name in ("grant", "status", "close"):
        command = commands.add_parser(name)
        command.add_argument("--env-file", type=Path, required=True)
        if name == "grant":
            command.add_argument("kind", choices=("investigate", "continue"))
            command.add_argument("--minutes", type=int, default=10)
    args = parser.parse_args()
    try:
        if args.command == "create":
            create(args.directory, args.hours)
        else:
            load_private_env(args.env_file, allow_expired=args.command == "close")
            telemetry.configure_from_env()
            if args.command == "grant":
                grant = store.issue_run_grant(args.kind, os.environ["CLOUDPILOT_REVIEWER_ID"], args.minutes)
                print(f"One-use {grant['kind']} grant issued; expires {grant['expires_at']}")
            elif args.command == "status":
                print(store.reviewer_session_info(os.environ["CLOUDPILOT_REVIEWER_ID"]))
            else:
                store.close_reviewer_session()
                print("Reviewer session closed; preserve the private files until audited and archived")
    except (ValueError, OSError, reviewer_session.ReviewerSessionError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
