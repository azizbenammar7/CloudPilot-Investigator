#!/usr/bin/env python3
"""Offline, read-only preflight for the Phase 2.2 citation ledger (milestone 5).

It answers one question: are this configuration, and optionally one explicitly named isolated database, structurally
ready for the citation ledger? It never answers whether activation is authorized. M1 (ledger activation) and G1-G5
(restart, exposure, connection, paid run, knowledge client) are owner decisions it cannot observe, so it always reports
activation and deployment as not authorized, whatever the environment says.

    backend/.venv/bin/python scripts/preflight_ledger.py                      # configuration only, no database opened
    backend/.venv/bin/python scripts/preflight_ledger.py --json
    backend/.venv/bin/python scripts/preflight_ledger.py --inspect-database /path/to/isolated-copy.sqlite
    backend/.venv/bin/python scripts/preflight_ledger.py --env-file ../.env --expect-commit <sha>

Guarantees:
- Configuration mode reads three variables only (CLOUDPILOT_CITATION_LEDGER, CLOUDPILOT_DB_PATH,
  CLOUDPILOT_REVIEWER_MODE), from the process environment or, with --env-file, from that file alone. It may stat the
  configured path; it never opens a database.
- A database is opened only when named with --inspect-database. It is opened with SQLite `mode=ro` and
  `PRAGMA query_only=ON`, only PRAGMA and SELECT statements are issued, and a missing file is never created. Files
  named cloudpilot.db or mcp_auth.db (the operational names) are refused without being opened: inspect a copy.
- It never calls store.initialize, store.conn or any writer; it never makes a network call, starts a process, calls
  Cominty or touches the tunnel; it never imports or runs scripts/preflight.py (the live-demo preflight).
- Output holds statuses, codes, counts, the commit and digests only: never environment values, secrets, absolute
  paths, session ids or database records.

Exit status: 0 offline readiness PASS or WARN; 1 BLOCKED or UNVERIFIABLE; 2 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))
from app import reviewer_session, store  # noqa: E402  (no side effects on import)

SCHEMA = "cloudpilot.ledger_preflight/v1"
SEVERITY = ("PASS", "WARN", "UNVERIFIABLE", "BLOCKED")
FLAG, PATH, REVIEWER = store.LEDGER_FLAG, "CLOUDPILOT_DB_PATH", "CLOUDPILOT_REVIEWER_MODE"
KEYS = (FLAG, PATH, REVIEWER)
GATES = ("M1", "G1", "G2", "G3", "G4", "G5")
REFUSED_NAMES = ("cloudpilot.db", "mcp_auth.db")
SQLITE_HEADER = b"SQLite format 3\x00"
AUDIT_COLUMNS = ("id", "at", "actor", "action", "detail")
JOURNAL_SUFFIXES = ("-journal", "-wal", "-shm")
CONFIG_IDS = ("git_commit", "ledger_flag", "database_path", "database_file", "reviewer_mode", "store_guard_agreement",
              "inspection_scope")
DATABASE_IDS = ("database_open_read_only", "database_integrity", "audit_table", "ledger_tables", "ledger_schema",
                "ledger_foreign_keys", "ledger_rows", "reviewer_database", "database_unmodified")
# The schema store._LEDGER_SCHEMA creates, as SQLite reports it (PRAGMA table_info / foreign_key_list[2:5]). A test
# rebuilds it from the store's DDL, so any drift fails there.
EXPECTED_COLUMNS = {
    "runbook_retrieval_citations": (
        (0, "audit_id", "INTEGER", 1, None, 1), (1, "position", "INTEGER", 1, None, 2),
        (2, "citation", "TEXT", 1, None, 0), (3, "doc_id", "TEXT", 1, None, 0)),
    "runbook_retrievals": (
        (0, "audit_id", "INTEGER", 0, None, 1), (1, "index_fingerprint", "TEXT", 0, None, 0),
        (2, "status", "TEXT", 1, None, 0), (3, "citation_count", "INTEGER", 1, None, 0),
        (4, "client_ref", "TEXT", 1, None, 0), (5, "session_ref", "TEXT", 1, None, 0),
        (6, "attribution", "TEXT", 1, None, 0), (7, "run_link", "TEXT", 1, "'unlinked'", 0)),
}
EXPECTED_FOREIGN_KEYS = {
    "runbook_retrieval_citations": (("runbook_retrievals", "audit_id", "audit_id"),),
    "runbook_retrievals": (("audit", "audit_id", "id"),),
}
OPERATIONAL_APPROVAL = {
    "status": "BLOCKED",
    "code": "owner_approval_required",
    "activation_authorized": False,
    "deployment_authorized": False,
    "repository_record": {gate: "not_approved" for gate in GATES},
    "record_as_of": "Phase 2.2 milestone 5 (docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md, docs/PHASE_7C_ROADMAP.md)",
    "verification": ("This tool cannot observe or grant approval, and never infers it from environment variables or "
                     "database state. Approval must be verified separately with the owner, using the requests in "
                     "docs/PHASE_2_2_GATE_REQUESTS.md."),
}
NOTES = (
    "Offline readiness is structural only: configuration and, if inspected, one isolated database's schema.",
    "A set flag or existing ledger tables never mean the operational ledger is authorized (M1).",
    "This preflight never imports or runs scripts/preflight.py, opens no network connection and starts no process.",
)


def aggregate(statuses) -> str:
    statuses = list(statuses)
    return max(statuses, key=SEVERITY.index) if statuses else "UNVERIFIABLE"


def _check(check_id: str, status: str, code: str, **facts) -> dict:
    assert status in SEVERITY
    return {"id": check_id, "status": status, "code": code, "facts": dict(sorted(facts.items()))}


def _path_ref(path: Path) -> str:
    """A short digest that lets an operator match two runs without printing the path."""
    return "h:" + hashlib.sha256(str(path.resolve()).encode("utf-8", "surrogatepass")).hexdigest()[:12]


# ---- Configuration (no database) -------------------------------------------------------------------------------------

def _git_commit(repo_root: Path, expect: str | None) -> dict:
    """Reads .git directly (no subprocess). Understands worktrees and packed refs."""
    try:
        dot = repo_root / ".git"
        if dot.is_dir():
            gitdir = common = dot
        elif dot.is_file() and dot.read_text(encoding="utf-8").startswith("gitdir:"):
            gitdir = Path(dot.read_text(encoding="utf-8")[7:].strip())
            gitdir = gitdir if gitdir.is_absolute() else (repo_root / gitdir)
            common = gitdir
            if (gitdir / "commondir").is_file():
                common = gitdir / (gitdir / "commondir").read_text(encoding="utf-8").strip()
        else:
            return _check("git_commit", "UNVERIFIABLE", "not_a_repository")
        head = (gitdir / "HEAD").read_text(encoding="utf-8").strip()
        branch, commit = "detached", head
        if head.startswith("ref: "):
            ref = head[5:].strip()
            branch = ref.removeprefix("refs/heads/")
            commit = None
            for base in (gitdir, common):
                if (base / ref).is_file():
                    commit = (base / ref).read_text(encoding="utf-8").strip()
                    break
            if commit is None and (common / "packed-refs").is_file():
                for line in (common / "packed-refs").read_text(encoding="utf-8").splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[1] == ref:
                        commit = parts[0]
        if not commit or not re.fullmatch(r"[0-9a-f]{40}", commit):
            return _check("git_commit", "UNVERIFIABLE", "not_identified")
    except (OSError, UnicodeDecodeError, ValueError):
        return _check("git_commit", "UNVERIFIABLE", "not_identified")
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", branch):
        branch = "unrecognized"
    if expect is None:
        return _check("git_commit", "PASS", "identified", commit=commit, branch=branch)
    if commit.startswith(expect.lower()):
        return _check("git_commit", "PASS", "matches_expected", commit=commit, branch=branch)
    return _check("git_commit", "BLOCKED", "commit_mismatch", commit=commit, branch=branch, expected=expect.lower())


def _flag_state(raw) -> str:
    return "disabled" if raw in (None, "", "0") else "enabled" if raw == "1" else "invalid"


def _reviewer_state(raw) -> str:
    return "off" if raw in (None, "", "0") else "on" if raw == "1" else "invalid"


@contextmanager
def _environment(values: dict):
    """Temporarily exposes exactly the three ledger variables to store.ledger_enabled(), then restores them."""
    saved = {key: os.environ.get(key) for key in KEYS}
    try:
        for key in KEYS:
            if values.get(key) is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = values[key]
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _configuration(env: dict, flag: str, reviewer: str, path_raw) -> list[dict]:
    checks = []
    checks.append({"disabled": _check("ledger_flag", "PASS", "disabled"),
                   "enabled": _check("ledger_flag", "WARN", "enabled", operational_use_requires="M1"),
                   "invalid": _check("ledger_flag", "BLOCKED", "invalid_value")}[flag])
    path_set = path_raw is not None and bool(path_raw.strip())
    path = Path(path_raw) if path_set else None
    if not path_set:
        checks.append(_check("database_path", "BLOCKED", "explicit_path_required") if flag == "enabled"
                      else _check("database_path", "WARN", "not_configured_implicit_default"))
        checks.append(_check("database_file", "WARN", "no_configured_path"))
    elif not path.is_absolute():
        checks.append(_check("database_path", "WARN", "explicit_relative", absolute=False))
        checks.append(_check("database_file", "WARN", "relative_path_not_checked"))
    else:
        checks.append(_check("database_path", "PASS", "explicit_absolute", absolute=True, path_ref=_path_ref(path)))
        try:
            if path.is_file():
                checks.append(_check("database_file", "PASS", "exists"))
            elif path.exists():
                checks.append(_check("database_file", "BLOCKED", "not_a_file"))
            else:
                checks.append(_check("database_file", "WARN", "missing", note="store.initialize would create it"))
        except OSError:
            checks.append(_check("database_file", "UNVERIFIABLE", "stat_failed"))
    if reviewer == "invalid":
        checks.append(_check("reviewer_mode", "BLOCKED", "invalid_value"))
    elif reviewer == "on":
        checks.append(_check("reviewer_mode", "BLOCKED", "conflicts_with_ledger") if flag == "enabled"
                      else _check("reviewer_mode", "WARN", "on_ledger_not_allowed"))
    else:
        checks.append(_check("reviewer_mode", "PASS", "off"))
    expected = ("disabled" if flag == "disabled" else
                "enabled" if flag == "enabled" and path_set and reviewer == "off" else "refused")
    with _environment(env):
        try:
            verdict = "enabled" if store.ledger_enabled() else "disabled"
        except (store.LedgerConfigError, reviewer_session.ReviewerSessionError):
            verdict = "refused"
    checks.append(_check("store_guard_agreement", "PASS" if verdict == expected else "BLOCKED",
                         "agrees" if verdict == expected else "disagrees",
                         preflight_verdict=expected, store_verdict=verdict))
    return checks


# ---- Database inspection (explicit path, read-only) ------------------------------------------------------------------

def _file_state(path: Path):
    try:
        stat = path.stat()
        main = (stat.st_size, stat.st_mtime_ns, stat.st_ino, stat.st_mode)
    except OSError:
        main = None
    siblings = tuple(suffix for suffix in JOURNAL_SUFFIXES if Path(str(path) + suffix).exists())
    return main, siblings


def _normalized_ddl(sql: str) -> str:
    return " ".join(sql.replace("CREATE TABLE IF NOT EXISTS", "CREATE TABLE").split())


EXPECTED_DDL = {statement.split("(", 1)[0].split()[-1]: _normalized_ddl(statement)
                for statement in (part.strip() for part in store._LEDGER_SCHEMA.split(";")) if statement}


def _not_inspected(code: str, start: int) -> list[dict]:
    return [_check(check_id, "UNVERIFIABLE", code) for check_id in DATABASE_IDS[start:-1]]


def _open(path: Path):
    """(check, connection or None)."""
    if not path.exists():
        return _check("database_open_read_only", "BLOCKED", "missing", created=False), None
    if not path.is_file():
        return _check("database_open_read_only", "BLOCKED", "not_a_file"), None
    try:
        with open(path, "rb") as handle:
            header = handle.read(16)
    except OSError:
        return _check("database_open_read_only", "UNVERIFIABLE", "unreadable"), None
    if not header:
        return _check("database_open_read_only", "BLOCKED", "empty_file"), None
    if header != SQLITE_HEADER:
        return _check("database_open_read_only", "UNVERIFIABLE", "not_sqlite_or_corrupt"), None
    try:
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return _check("database_open_read_only", "UNVERIFIABLE", "open_failed"), None
    try:
        db.execute("PRAGMA query_only=ON")
        if db.execute("PRAGMA query_only").fetchone()[0] != 1:
            db.close()
            return _check("database_open_read_only", "BLOCKED", "query_only_unavailable"), None
    except sqlite3.Error:
        db.close()
        return _check("database_open_read_only", "UNVERIFIABLE", "open_failed"), None
    return _check("database_open_read_only", "PASS", "read_only", mode="ro", query_only=True), db


def _schema_checks(db, flag: str) -> list[dict]:
    checks = []
    problems = [row[0] for row in db.execute("PRAGMA quick_check").fetchall()]
    checks.append(_check("database_integrity", "PASS", "ok") if problems == ["ok"]
                  else _check("database_integrity", "BLOCKED", "quick_check_failed", problems=len(problems)))
    tables = {name: sql for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}
    if "audit" not in tables:
        checks.append(_check("audit_table", "BLOCKED", "missing"))
    else:
        columns = {row[1] for row in db.execute('PRAGMA table_info("audit")')}
        checks.append(_check("audit_table", "PASS", "present") if set(AUDIT_COLUMNS) <= columns
                      else _check("audit_table", "BLOCKED", "columns_mismatch"))
    present = sorted(name for name in EXPECTED_COLUMNS if name in tables)
    complete = len(present) == len(EXPECTED_COLUMNS)
    if complete:
        checks.append(_check("ledger_tables", "PASS", "present") if flag == "enabled"
                      else _check("ledger_tables", "WARN", "present_flag_not_enabled"))
    elif present:
        checks.append(_check("ledger_tables", "BLOCKED", "partial", present=present))
    else:
        checks.append(_check("ledger_tables", "WARN", "absent",
                             note="store.initialize with the flag would add them (M1)"))
    if not complete:
        checks += [_check(check_id, "WARN", "not_applicable_tables_absent")
                   for check_id in ("ledger_schema", "ledger_foreign_keys", "ledger_rows")]
    else:
        column_mismatch = [name for name in present if tuple(tuple(row) for row in db.execute(
            f'PRAGMA table_info("{name}")')) != EXPECTED_COLUMNS[name]]
        definition_mismatch = [name for name in present if _normalized_ddl(tables[name] or "") != EXPECTED_DDL[name]]
        if column_mismatch:
            checks.append(_check("ledger_schema", "BLOCKED", "columns_mismatch", tables=column_mismatch))
        elif definition_mismatch:
            checks.append(_check("ledger_schema", "BLOCKED", "definition_mismatch", tables=definition_mismatch))
        else:
            checks.append(_check("ledger_schema", "PASS", "match"))
        key_mismatch = [name for name in present if tuple(tuple(row[2:5]) for row in db.execute(
            f'PRAGMA foreign_key_list("{name}")')) != EXPECTED_FOREIGN_KEYS[name]]
        referenced = {target for keys in EXPECTED_FOREIGN_KEYS.values() for target, _, _ in keys}
        if key_mismatch:
            checks.append(_check("ledger_foreign_keys", "BLOCKED", "mismatch", tables=key_mismatch))
        elif not referenced <= set(tables):
            checks.append(_check("ledger_foreign_keys", "BLOCKED", "referenced_table_missing"))
        else:
            checks.append(_check("ledger_foreign_keys", "PASS", "match"))
        counts = {name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in present}
        if any(counts.values()) and flag != "enabled":
            checks.append(_check("ledger_rows", "WARN", "rows_present_flag_not_enabled", **counts))
        else:
            checks.append(_check("ledger_rows", "PASS", "counted", **counts))
    checks.append(_check("reviewer_database", "BLOCKED", "reviewer_database") if "reviewer_sessions" in tables
                  else _check("reviewer_database", "PASS", "not_reviewer"))
    return checks


def _inspect(path: Path, flag: str) -> tuple[list[dict], bool]:
    before = _file_state(path)
    opened, db = _open(path)
    checks = [opened]
    if db is None:
        checks += _not_inspected("database_not_open", 1)
    else:
        try:
            checks += _schema_checks(db, flag)
        except sqlite3.DatabaseError:
            done = len(checks)
            checks += [_check("database_integrity", "UNVERIFIABLE", "corrupt")] if done == 1 else []
            checks += _not_inspected("database_error", len(checks))
        finally:
            db.close()
    unchanged = _file_state(path) == before
    checks.append(_check("database_unmodified", "PASS" if unchanged else "BLOCKED",
                         "unchanged" if unchanged else "changed"))
    return checks, db is not None


# ---- Report ----------------------------------------------------------------------------------------------------------

def run(environ, inspect=None, expect_commit: str | None = None, repo_root: Path = ROOT,
        config_source: str = "process_environment") -> dict:
    env = {key: environ.get(key) for key in KEYS}
    flag, reviewer, path_raw = _flag_state(env[FLAG]), _reviewer_state(env[REVIEWER]), env[PATH]
    checks = [_git_commit(Path(repo_root), expect_commit), *_configuration(env, flag, reviewer, path_raw)]
    opened = False
    if inspect is None:
        checks.append(_check("inspection_scope", "PASS", "configuration_only", database_opened=False))
    else:
        target = Path(inspect)
        configured = Path(path_raw) if path_raw and path_raw.strip() and Path(path_raw).is_absolute() else None
        if target.name in REFUSED_NAMES:
            checks.append(_check("inspection_scope", "BLOCKED", "operational_name_refused", database_opened=False))
            checks += [_check(check_id, "UNVERIFIABLE", "not_inspected_refused") for check_id in DATABASE_IDS]
        else:
            if configured is not None and configured.resolve() == target.resolve():
                checks.append(_check("inspection_scope", "WARN", "inspects_configured_database",
                                     path_ref=_path_ref(target),
                                     note="confirm it is an isolated copy; the operational database needs M1"))
            else:
                checks.append(_check("inspection_scope", "PASS", "explicit_isolated_path", path_ref=_path_ref(target)))
            database_checks, opened = _inspect(target, flag)
            checks += database_checks
    statuses = {item["id"]: item["status"] for item in checks}
    return {
        "schema": SCHEMA,
        "mode": "configuration" if inspect is None else "database",
        "config_source": config_source,
        "checks": checks,
        "offline_readiness": {
            "status": aggregate(statuses.values()),
            "scope": "configuration_only" if inspect is None else "configuration_and_database",
            "blocked": [k for k, v in statuses.items() if v == "BLOCKED"],
            "unverifiable": [k for k, v in statuses.items() if v == "UNVERIFIABLE"],
            "warnings": [k for k, v in statuses.items() if v == "WARN"]},
        "operational_approval": dict(OPERATIONAL_APPROVAL, repository_record=dict(OPERATIONAL_APPROVAL[
            "repository_record"])),
        "activation_authorized": False,
        "side_effects": {"database_opened": opened, "database_opened_read_only": True if opened else None,
                         "database_writes": 0, "network": "none", "subprocess": "none", "files_written": 0},
        "notes": list(NOTES),
    }


def render_text(report: dict) -> str:
    opened = report["side_effects"]["database_opened"]
    lines = [f"CloudPilot citation-ledger preflight (offline, read-only; {report['schema']})",
             ("Mode: configuration only. No database was opened." if report["mode"] == "configuration" else
              "Mode: database inspection (explicit path). " + ("Opened read-only (mode=ro, query_only)."
                                                              if opened else "No database was opened.")),
             f"Configuration source: {report['config_source'].replace('_', ' ')}"]
    for item in report["checks"]:
        facts = ", ".join(f"{key}={value}" for key, value in item["facts"].items())
        lines.append(f"{item['status']:<13}{item['id']:<25}{item['code']}" + (f" ({facts})" if facts else ""))
    readiness = report["offline_readiness"]
    lines.append(f"Offline readiness: {readiness['status']} ({readiness['scope'].replace('_', ' ')})")
    approval = report["operational_approval"]
    lines += [f"Operational approval: {approval['status']} - owner approval required. M1 and G1-G5 are not approved "
              "in the repository record.",
              "  " + approval["verification"],
              "Activation authorized: NO. Deployment authorized: NO.",
              "No network connection, subprocess, Cominty call or database write was made."]
    return "\n".join(lines)


def _read_env_file(path: Path) -> dict:
    """Only the three ledger keys are kept; every other line, secrets included, is discarded unread beyond its key."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        if key.strip() in KEYS:
            values[key.strip()] = value.strip().strip("'\"")
    return values


def main(argv=None, environ=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--inspect-database", type=Path, metavar="PATH",
                        help="explicitly inspect this isolated SQLite file, read-only (never cloudpilot.db/mcp_auth.db)")
    parser.add_argument("--env-file", type=Path, metavar="PATH",
                        help="read the three ledger variables from this file instead of the process environment")
    parser.add_argument("--expect-commit", metavar="SHA", help="block unless the checkout is at this commit")
    parser.add_argument("--json", action="store_true", help="print the JSON report")
    args = parser.parse_args(argv)
    if args.expect_commit is not None and not re.fullmatch(r"[0-9a-fA-F]{7,40}", args.expect_commit):
        parser.error("--expect-commit must be 7 to 40 hexadecimal characters")
    environ = os.environ if environ is None else environ
    source = "process_environment"
    if args.env_file is not None:
        try:
            environ, source = _read_env_file(args.env_file), "env_file"
        except (OSError, UnicodeDecodeError):
            print("preflight_ledger: the env file could not be read", file=sys.stderr)
            return 2
    report = run(environ, inspect=args.inspect_database, expect_commit=args.expect_commit, config_source=source)
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else render_text(report))
    return 0 if report["offline_readiness"]["status"] in ("PASS", "WARN") else 1


if __name__ == "__main__":
    raise SystemExit(main())
