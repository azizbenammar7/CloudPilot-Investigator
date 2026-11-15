"""Phase 2.2 milestone 5: offline, read-only citation-ledger preflight (scripts/preflight_ledger.py).

The preflight answers one question: is this configuration, and optionally one explicitly named isolated database,
structurally ready for the citation ledger? It never answers whether activation is authorized: M1 and G1-G5 are owner
decisions it cannot observe, so it always reports activation as not authorized.

Every database here is a temporary synthetic file. Each test that inspects one compares the directory's bytes before
and after. The existing operational scripts/preflight.py is never imported or executed here.
"""
import builtins
import hashlib
import importlib.util
import json
import os
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from app import reviewer_session, store

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
SCRIPT = ROOT / "scripts" / "preflight_ledger.py"
OPERATIONAL_PREFLIGHT = ROOT / "scripts" / "preflight.py"
OPERATIONAL_PREFLIGHT_SHA256 = "6a59dfe72610b8550c48b1fceb8bcb96ba16d21e007dcd4888423ca3f559588b"
STATUSES = ("PASS", "WARN", "BLOCKED", "UNVERIFIABLE")
GATES = ("M1", "G1", "G2", "G3", "G4", "G5")
FLAG, PATH, REVIEWER = "CLOUDPILOT_CITATION_LEDGER", "CLOUDPILOT_DB_PATH", "CLOUDPILOT_REVIEWER_MODE"
SECRET = "SENTINEL-SECRET-7f3a9c"
CONFIG_IDS = ["git_commit", "ledger_flag", "database_path", "database_file", "reviewer_mode", "store_guard_agreement",
              "inspection_scope"]
DATABASE_IDS = ["database_open_read_only", "database_integrity", "audit_table", "ledger_tables", "ledger_schema",
                "ledger_foreign_keys", "ledger_rows", "reviewer_database", "database_unmodified"]


@pytest.fixture(scope="module")
def pf():
    spec = importlib.util.spec_from_file_location("preflight_ledger_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in (FLAG, PATH, REVIEWER, "CLOUDPILOT_REVIEWER_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)


# ---- Synthetic databases ---------------------------------------------------------------------------------------------

def initialized(tmp_path, monkeypatch, *, ledger: bool, name="isolated.sqlite") -> Path:
    """A database built by the real store.initialize() in a temporary directory, then the environment is cleared."""
    path = tmp_path / "db" / name
    path.parent.mkdir(exist_ok=True)
    monkeypatch.setenv(PATH, str(path))
    if ledger:
        monkeypatch.setenv(FLAG, "1")
    store.initialize()
    monkeypatch.delenv(PATH)
    monkeypatch.delenv(FLAG, raising=False)
    return path


def raw_db(tmp_path, statements, name="raw.sqlite") -> Path:
    path = tmp_path / "db" / name
    path.parent.mkdir(exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, "
                   "action TEXT NOT NULL, detail TEXT NOT NULL)")
        for statement in statements:
            db.execute(statement)
    return path


def ledger_ddl() -> list[str]:
    return [part.strip() for part in store._LEDGER_SCHEMA.split(";") if part.strip()]


def snapshot(directory: Path) -> dict:
    return {path.name: (path.read_bytes(), path.stat().st_mode, path.stat().st_mtime_ns)
            for path in sorted(directory.iterdir()) if path.is_file()}


def run(pf, environ=None, inspect=None, **kwargs) -> dict:
    return pf.run(dict(environ or {}), inspect=inspect, **kwargs)


def check(report, check_id) -> dict:
    return next(item for item in report["checks"] if item["id"] == check_id)


def inspected(pf, path, environ=None, **kwargs) -> dict:
    """Runs a database inspection and proves the directory is byte-identical afterwards."""
    before = snapshot(path.parent)
    report = run(pf, environ, inspect=path, **kwargs)
    assert snapshot(path.parent) == before
    return report


# ---- 1. Default command: configuration only, no database opened -----------------------------------------------

def test_default_mode_never_opens_a_database(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    opened = []
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: opened.append(a) or pytest.fail("database opened"))
    report = run(pf, {FLAG: "1", PATH: str(path)})
    assert opened == [] and report["mode"] == "configuration"
    assert [item["id"] for item in report["checks"]] == CONFIG_IDS
    assert check(report, "inspection_scope")["code"] == "configuration_only"
    assert report["side_effects"]["database_opened"] is False
    assert report["offline_readiness"]["scope"] == "configuration_only"


def test_no_database_path_configured(pf):
    report = run(pf, {})
    assert check(report, "ledger_flag")["status"] == "PASS" and check(report, "ledger_flag")["code"] == "disabled"
    assert check(report, "database_path")["status"] == "WARN"
    assert check(report, "database_path")["code"] == "not_configured_implicit_default"
    assert check(report, "database_file")["code"] == "no_configured_path"
    assert report["offline_readiness"]["status"] == "WARN"


def test_ledger_enabled_without_an_explicit_path_is_blocked(pf):
    report = run(pf, {FLAG: "1", PATH: "   "})
    assert check(report, "database_path")["status"] == "BLOCKED"
    assert check(report, "database_path")["code"] == "explicit_path_required"
    assert check(report, "store_guard_agreement")["status"] == "PASS"   # store refuses too
    assert report["offline_readiness"]["status"] == "BLOCKED"


def test_missing_configured_database_is_reported_not_created(pf, tmp_path):
    path = tmp_path / "absent.sqlite"
    report = run(pf, {PATH: str(path)})
    assert check(report, "database_file")["code"] == "missing" and check(report, "database_file")["status"] == "WARN"
    assert not path.exists() and list(tmp_path.iterdir()) == []


def test_relative_paths_are_not_resolved_or_checked(pf):
    report = run(pf, {PATH: "cloudpilot.db"})
    assert check(report, "database_path")["code"] == "explicit_relative"
    assert check(report, "database_file")["code"] == "relative_path_not_checked"


@pytest.mark.parametrize("value", ["true", "yes", " 1", "1 ", "2", "on", "enabled", SECRET])
def test_invalid_flag_values_are_blocked_and_never_echoed(pf, value):
    report = run(pf, {FLAG: value})
    item = check(report, "ledger_flag")
    assert item["status"] == "BLOCKED" and item["code"] == "invalid_value"
    assert check(report, "store_guard_agreement")["status"] == "PASS"
    rendered = json.dumps(report) + pf.render_text(report)
    assert SECRET not in rendered  # the raw value is never echoed (short values like "on" occur in ordinary words)


@pytest.mark.parametrize("value, code, status", [("", "disabled", "PASS"), ("0", "disabled", "PASS"),
                                                 ("1", "enabled", "WARN")])
def test_flag_states(pf, tmp_path, value, code, status):
    report = run(pf, {FLAG: value, PATH: str(tmp_path / "x.sqlite")})
    assert (check(report, "ledger_flag")["status"], check(report, "ledger_flag")["code"]) == (status, code)


def test_reviewer_mode_conflicts_with_ledger_activation(pf, tmp_path):
    report = run(pf, {FLAG: "1", PATH: str(tmp_path / "x.sqlite"), REVIEWER: "1"})
    assert check(report, "reviewer_mode")["status"] == "BLOCKED"
    assert check(report, "reviewer_mode")["code"] == "conflicts_with_ledger"
    assert check(report, "store_guard_agreement")["status"] == "PASS"
    off = run(pf, {REVIEWER: "1"})
    assert check(off, "reviewer_mode")["status"] == "WARN"
    invalid = run(pf, {REVIEWER: "yes"})
    assert check(invalid, "reviewer_mode")["code"] == "invalid_value"


@pytest.mark.parametrize("environ", [
    {}, {FLAG: "0"}, {FLAG: "1"}, {FLAG: "1", PATH: "/tmp/x.sqlite"}, {FLAG: "1", PATH: "/tmp/x.sqlite", REVIEWER: "1"},
    {FLAG: "true", PATH: "/tmp/x.sqlite"}, {FLAG: "1", PATH: " "}, {REVIEWER: "1"}, {FLAG: "0", REVIEWER: "1"},
])
def test_the_preflight_agrees_with_the_store_guard(pf, environ, monkeypatch):
    report = run(pf, environ)
    assert check(report, "store_guard_agreement")["status"] == "PASS", environ
    for name in (FLAG, PATH, REVIEWER):
        monkeypatch.delenv(name, raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    try:
        verdict = "enabled" if store.ledger_enabled() else "disabled"
    except (store.LedgerConfigError, reviewer_session.ReviewerSessionError):
        verdict = "refused"
    assert check(report, "store_guard_agreement")["facts"]["store_verdict"] == verdict


def test_the_process_environment_is_restored_after_the_store_comparison(pf, monkeypatch):
    monkeypatch.setenv(FLAG, "0")
    before = dict(os.environ)
    run(pf, {FLAG: "1", PATH: "/tmp/x.sqlite", REVIEWER: "1"})
    assert dict(os.environ) == before


def test_git_commit_is_identified_without_a_subprocess(pf, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("subprocess used"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("subprocess used"))
    report = run(pf, {})
    item = check(report, "git_commit")
    assert item["status"] == "PASS" and len(item["facts"]["commit"]) == 40
    expected = check(report, "git_commit")["facts"]["commit"]
    assert check(run(pf, {}, expect_commit=expected), "git_commit")["code"] == "matches_expected"
    mismatch = run(pf, {}, expect_commit="0" * 40)
    assert check(mismatch, "git_commit")["status"] == "BLOCKED"
    assert check(mismatch, "git_commit")["code"] == "commit_mismatch"


def test_git_commit_is_unverifiable_outside_a_repository(pf, tmp_path):
    report = run(pf, {}, repo_root=tmp_path)
    assert check(report, "git_commit")["status"] == "UNVERIFIABLE"


# ---- 2. Database inspection: explicit, read-only, never modifying ------------------------------------------------

def test_a_correct_ledger_database_passes_and_is_untouched(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    report = inspected(pf, path, {FLAG: "1", PATH: str(tmp_path / "other.sqlite")})
    assert report["mode"] == "database"
    assert [item["id"] for item in report["checks"]] == CONFIG_IDS + DATABASE_IDS
    for check_id in DATABASE_IDS:
        assert check(report, check_id)["status"] == "PASS", check_id
    assert check(report, "ledger_rows")["facts"] == {"runbook_retrieval_citations": 0, "runbook_retrievals": 0}
    assert report["offline_readiness"]["status"] == "WARN"  # only the enabled flag warns
    assert report["side_effects"] == {"database_opened": True, "database_opened_read_only": True,
                                      "database_writes": 0, "network": "none", "subprocess": "none",
                                      "files_written": 0}


def test_an_existing_database_with_the_ledger_disabled_has_no_tables(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=False)
    report = inspected(pf, path, {})
    assert check(report, "ledger_tables")["status"] == "WARN"
    assert check(report, "ledger_tables")["code"] == "absent"
    for check_id in ("ledger_schema", "ledger_foreign_keys", "ledger_rows"):
        assert check(report, check_id)["code"] == "not_applicable_tables_absent"
    assert check(report, "audit_table")["status"] == "PASS"
    assert report["offline_readiness"]["status"] == "WARN"


def test_a_database_without_ledger_tables_but_with_the_flag_on_warns(pf, tmp_path, monkeypatch):
    path = raw_db(tmp_path, [])
    report = inspected(pf, path, {FLAG: "1", PATH: str(tmp_path / "elsewhere.sqlite")})
    assert check(report, "ledger_tables")["code"] == "absent"


def test_one_missing_table_is_blocked(pf, tmp_path):
    path = raw_db(tmp_path, ledger_ddl()[:1])
    report = inspected(pf, path)
    assert check(report, "ledger_tables")["status"] == "BLOCKED"
    assert check(report, "ledger_tables")["code"] == "partial"
    assert report["offline_readiness"]["status"] == "BLOCKED"


@pytest.mark.parametrize("old, new, code", [
    ("citation_count    INTEGER NOT NULL CHECK (citation_count BETWEEN 0 AND 5)",
     "citation_count    INTEGER NOT NULL CHECK (citation_count BETWEEN 0 AND 50)", "definition_mismatch"),
    ("run_link          TEXT NOT NULL DEFAULT 'unlinked' CHECK (run_link = 'unlinked'),", "", "columns_mismatch"),
    ("client_ref        TEXT NOT NULL,", "client_ref        TEXT,", "columns_mismatch"),
    ("UNIQUE (audit_id, citation)", "CHECK (1)", "definition_mismatch"),
])
def test_an_incorrect_schema_is_blocked(pf, tmp_path, old, new, code):
    ddl = store._LEDGER_SCHEMA
    assert ddl.count(old) == 1
    path = raw_db(tmp_path, [part.strip() for part in ddl.replace(old, new).split(";") if part.strip()])
    report = inspected(pf, path)
    item = check(report, "ledger_schema")
    assert item["status"] == "BLOCKED" and item["code"] == code
    assert report["offline_readiness"]["status"] == "BLOCKED"


def test_incorrect_foreign_keys_are_blocked(pf, tmp_path):
    ddl = store._LEDGER_SCHEMA.replace("audit_id          INTEGER PRIMARY KEY REFERENCES audit(id),",
                                       "audit_id          INTEGER PRIMARY KEY,")
    path = raw_db(tmp_path, [part.strip() for part in ddl.split(";") if part.strip()])
    report = inspected(pf, path)
    assert check(report, "ledger_foreign_keys")["status"] == "BLOCKED"
    assert check(report, "ledger_foreign_keys")["code"] == "mismatch"
    assert check(report, "ledger_foreign_keys")["facts"]["tables"] == ["runbook_retrievals"]


def test_a_missing_referenced_audit_table_is_blocked(pf, tmp_path):
    path = tmp_path / "db" / "noaudit.sqlite"
    path.parent.mkdir()
    with sqlite3.connect(path) as db:
        for statement in ledger_ddl():
            db.execute(statement)
    report = inspected(pf, path)
    assert check(report, "audit_table")["code"] == "missing"
    assert check(report, "ledger_foreign_keys")["code"] == "referenced_table_missing"


def test_rows_are_counted_never_shown(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    with sqlite3.connect(path) as db:
        audit = db.execute("INSERT INTO audit (at, actor, action, detail) VALUES ('t','mcp-agent','tool_call',?)",
                           (f"search_runbooks {SECRET}",)).lastrowid
        db.execute("INSERT INTO runbook_retrievals (audit_id, index_fingerprint, status, citation_count, client_ref, "
                   "session_ref, attribution) VALUES (?,?,?,?,?,?,?)",
                   (audit, "a" * 64, "reference_found", 1, SECRET, "h:0123456789abcdef", "authenticated_session"))
        db.execute("INSERT INTO runbook_retrieval_citations VALUES (?,?,?,?)", (audit, 1, f"RB-{SECRET}@1.0.0#a:01", "RB"))
    report = inspected(pf, path, {})
    assert check(report, "ledger_rows")["facts"] == {"runbook_retrieval_citations": 1, "runbook_retrievals": 1}
    assert check(report, "ledger_rows")["code"] == "rows_present_flag_not_enabled"
    rendered = json.dumps(report) + pf.render_text(report)
    assert SECRET not in rendered and "0123456789abcdef" not in rendered and "mcp-agent" not in rendered


def test_a_reviewer_database_is_blocked(pf, tmp_path, monkeypatch):
    path = raw_db(tmp_path, ["CREATE TABLE reviewer_sessions (id TEXT PRIMARY KEY)", *ledger_ddl()])
    report = inspected(pf, path)
    assert check(report, "reviewer_database")["status"] == "BLOCKED"


def test_read_only_file_permissions_are_enough(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    path.chmod(0o444)
    path.parent.chmod(0o555)
    try:
        report = inspected(pf, path)
        assert check(report, "database_open_read_only")["status"] == "PASS"
        assert check(report, "ledger_schema")["status"] == "PASS"
    finally:
        path.parent.chmod(0o755)
        path.chmod(0o644)


def test_a_corrupt_database_is_unverifiable(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    data = bytearray(path.read_bytes())
    data[100:4096] = b"\xff" * (4096 - 100)      # keep the header, destroy the first page's b-tree
    path.write_bytes(bytes(data))
    report = inspected(pf, path)
    assert report["offline_readiness"]["status"] in ("UNVERIFIABLE", "BLOCKED")
    assert check(report, "database_integrity")["status"] in ("UNVERIFIABLE", "BLOCKED")


def test_a_file_that_is_not_sqlite_is_unverifiable(pf, tmp_path):
    path = tmp_path / "db" / "garbage.sqlite"
    path.parent.mkdir()
    path.write_bytes(b"this is not a database at all, " * 40)
    report = inspected(pf, path)
    assert check(report, "database_open_read_only")["status"] == "UNVERIFIABLE"
    assert check(report, "database_open_read_only")["code"] == "not_sqlite_or_corrupt"
    assert all(check(report, i)["status"] == "UNVERIFIABLE" for i in DATABASE_IDS[1:-1])
    assert report["offline_readiness"]["status"] == "UNVERIFIABLE"


def test_an_empty_file_is_blocked(pf, tmp_path):
    path = tmp_path / "db" / "empty.sqlite"
    path.parent.mkdir()
    path.write_bytes(b"")
    report = inspected(pf, path)
    assert check(report, "database_open_read_only")["code"] == "empty_file"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read a mode-000 file; simulated in the next test")
def test_an_unreadable_database_is_unverifiable(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    path.chmod(0o000)
    try:
        report = run(pf, inspect=path)
        assert check(report, "database_open_read_only")["code"] == "unreadable"
        assert check(report, "database_open_read_only")["status"] == "UNVERIFIABLE"
    finally:
        path.chmod(0o644)


def test_an_unreadable_database_is_unverifiable_simulated(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    real_open = builtins.open

    def denied(file, *args, **kwargs):
        if Path(str(file)) == path:
            raise PermissionError(13, "Permission denied")
        return real_open(file, *args, **kwargs)
    monkeypatch.setattr(builtins, "open", denied)
    before = snapshot(path.parent)
    report = run(pf, inspect=path)
    monkeypatch.setattr(builtins, "open", real_open)
    assert snapshot(path.parent) == before
    assert check(report, "database_open_read_only")["code"] == "unreadable"
    assert report["offline_readiness"]["status"] == "UNVERIFIABLE"


def test_a_missing_database_is_never_created(pf, tmp_path):
    path = tmp_path / "db" / "absent.sqlite"
    path.parent.mkdir()
    report = run(pf, inspect=path)
    assert check(report, "database_open_read_only")["code"] == "missing"
    assert check(report, "database_open_read_only")["status"] == "BLOCKED"
    assert list(path.parent.iterdir()) == []


def test_a_directory_is_not_a_database(pf, tmp_path):
    report = run(pf, inspect=tmp_path)
    assert check(report, "database_open_read_only")["code"] == "not_a_file"


@pytest.mark.parametrize("name", ["cloudpilot.db", "mcp_auth.db"])
def test_operational_database_names_are_refused_without_opening(pf, tmp_path, monkeypatch, name):
    path = initialized(tmp_path, monkeypatch, ledger=True, name=name)
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: pytest.fail("database opened"))
    monkeypatch.setattr(builtins, "open", lambda *a, **k: pytest.fail("file opened"))
    report = run(pf, inspect=path)
    monkeypatch.undo()
    assert check(report, "inspection_scope")["status"] == "BLOCKED"
    assert check(report, "inspection_scope")["code"] == "operational_name_refused"
    assert report["side_effects"]["database_opened"] is False
    assert report["offline_readiness"]["status"] == "BLOCKED"


def test_inspecting_the_configured_database_warns(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    report = inspected(pf, path, {FLAG: "1", PATH: str(path)})
    assert check(report, "inspection_scope")["code"] == "inspects_configured_database"
    assert check(report, "inspection_scope")["status"] == "WARN"


# ---- 3. Regression guards: read-only connections, no initialize, no network, no subprocess ----------------------

class Recorder:
    """A connection proxy that records every statement."""

    def __init__(self, db, log):
        self._db, self._log = db, log

    def execute(self, sql, *args):
        self._log.append(sql)
        return self._db.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._db, name)


def test_every_connection_is_read_only_and_query_only_first(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    calls, statements = [], []
    real = sqlite3.connect

    def spy(target, *args, **kwargs):
        calls.append((str(target), kwargs))
        return Recorder(real(target, *args, **kwargs), statements)
    monkeypatch.setattr(sqlite3, "connect", spy)
    run(pf, {FLAG: "1"}, inspect=path)
    assert len(calls) == 1
    target, kwargs = calls[0]
    assert target.startswith("file:") and target.endswith("?mode=ro") and kwargs.get("uri") is True
    assert statements[0] == "PRAGMA query_only=ON"
    for sql in statements:
        assert sql.split()[0].upper() in ("PRAGMA", "SELECT"), sql
        assert not any(word in sql.upper() for word in ("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER",
                                                        "VACUUM", "ATTACH", "REINDEX", "WRITABLE_SCHEMA"))


def test_initialize_and_store_writers_are_never_called(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    for name in ("initialize", "conn", "reset_sandbox", "record_runbook_search", "load_provenance_scope"):
        if hasattr(store, name):
            monkeypatch.setattr(store, name, lambda *a, _name=name, **k: pytest.fail(f"store.{_name} called"))
    run(pf, {FLAG: "1", PATH: str(path)}, inspect=path)


def test_no_network_and_no_subprocess(pf, tmp_path, monkeypatch, capsys):
    path = initialized(tmp_path, monkeypatch, ledger=True)

    def refuse(*args, **kwargs):
        raise AssertionError("forbidden side effect")
    for target, name in ((socket.socket, "connect"), (socket, "create_connection"), (subprocess, "run"),
                         (subprocess, "Popen"), (subprocess, "call"), (os, "system"), (os, "execv"), (os, "kill")):
        monkeypatch.setattr(target, name, refuse)
    assert pf.main(["--inspect-database", str(path), "--json"], environ={FLAG: "1"}) in (0, 1)
    assert json.loads(capsys.readouterr().out)["side_effects"]["network"] == "none"


def test_the_script_source_has_no_operational_side_effects():
    source = SCRIPT.read_text(encoding="utf-8")
    for forbidden in ("import subprocess", "import urllib", "import socket", "import requests", "import httpx",
                      "os.system", "initialize(", "store.conn(", "reset_sandbox", "executescript", "mode=rw",
                      "mode=rwc", ".write_text(", ".write_bytes(", "cominty", "mcp_tunnel", "import preflight",
                      "load_dotenv", "pgrep"):
        assert forbidden not in source, forbidden


def test_the_existing_operational_preflight_is_unchanged_and_never_used():
    assert hashlib.sha256(OPERATIONAL_PREFLIGHT.read_bytes()).hexdigest() == OPERATIONAL_PREFLIGHT_SHA256
    source = SCRIPT.read_text(encoding="utf-8")
    assert "scripts/preflight.py" not in source.replace("never imports or runs scripts/preflight.py", "")
    assert "runpy" not in source and "spec_from_file_location" not in source


# ---- 4. No secret leakage, deterministic output, honest approval -------------------------------------------------

def test_no_secret_path_or_environment_value_is_printed(pf, tmp_path, monkeypatch, capsys):
    directory = tmp_path / f"private-{SECRET}"
    directory.mkdir()
    path = initialized(directory, monkeypatch, ledger=True)
    environ = {FLAG: "1", PATH: str(path), "COMINTY_API_KEY": SECRET, "CLOUDPILOT_ADMIN_TOKEN": SECRET,
               "CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET": SECRET}
    for argv in (["--json"], [], ["--inspect-database", str(path)], ["--inspect-database", str(path), "--json"]):
        pf.main(argv, environ=environ)
        out = capsys.readouterr()
        rendered = out.out + out.err
        assert SECRET not in rendered and str(tmp_path) not in rendered and str(path) not in rendered


def test_an_isolated_inspected_path_is_never_printed(pf, tmp_path, monkeypatch, capsys):
    directory = tmp_path / f"isolated-{SECRET}"
    directory.mkdir()
    path = initialized(directory, monkeypatch, ledger=True, name=f"copy-{SECRET}.sqlite")
    for argv in (["--inspect-database", str(path)], ["--inspect-database", str(path), "--json"]):
        pf.main(argv, environ={FLAG: "1", PATH: str(tmp_path / "configured.sqlite")})
        out = capsys.readouterr()
        assert SECRET not in out.out + out.err and str(tmp_path) not in out.out + out.err


def test_the_env_file_parser_discards_every_other_key(pf, tmp_path):
    env_file = tmp_path / "synthetic.env"
    env_file.write_text(f"COMINTY_API_KEY={SECRET}\nexport CLOUDPILOT_REVIEWER_MODE=0\nOTHER={SECRET}\n"
                        f"CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET={SECRET}\nCLOUDPILOT_CITATION_LEDGER=\"0\"\n",
                        encoding="utf-8")
    assert pf._read_env_file(env_file) == {REVIEWER: "0", FLAG: "0"}


@pytest.mark.parametrize("behaviour", ["enabled", "disabled", "refused"])
def test_the_store_guard_is_really_consulted(pf, monkeypatch, behaviour):
    """If the store's guard ever drifts from the documented rules, the preflight must say so, not echo itself."""
    def fake():
        if behaviour == "refused":
            raise store.LedgerConfigError("x")
        return behaviour == "enabled"
    monkeypatch.setattr(store, "ledger_enabled", fake)
    environ = {"enabled": {}, "disabled": {FLAG: "1", PATH: "/tmp/x.sqlite"}, "refused": {}}[behaviour]
    item = check(run(pf, environ), "store_guard_agreement")
    assert item["status"] == "BLOCKED" and item["code"] == "disagrees"
    assert item["facts"]["store_verdict"] == behaviour


def test_an_env_file_contributes_only_the_three_ledger_keys(pf, tmp_path, capsys):
    env_file = tmp_path / "synthetic.env"
    env_file.write_text(f"COMINTY_API_KEY={SECRET}\n# comment\nCLOUDPILOT_CITATION_LEDGER='1'\n"
                        f"CLOUDPILOT_DB_PATH=/srv/{SECRET}/db.sqlite\nCLOUDPILOT_ADMIN_TOKEN={SECRET}\n",
                        encoding="utf-8")
    code = pf.main(["--env-file", str(env_file), "--json"], environ={FLAG: "0"})
    out = capsys.readouterr().out
    report = json.loads(out)
    assert code == 0 and report["config_source"] == "env_file"
    assert check(report, "ledger_flag")["code"] == "enabled"
    assert check(report, "database_path")["code"] == "explicit_absolute"
    assert SECRET not in out


def test_an_unreadable_env_file_is_a_usage_error(pf, tmp_path, capsys):
    assert pf.main(["--env-file", str(tmp_path / "missing.env")], environ={}) == 2
    assert str(tmp_path) not in capsys.readouterr().err


def test_output_is_deterministic(pf, tmp_path, monkeypatch, capsys):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    outputs = []
    for _ in range(2):
        for argv in (["--json"], [], ["--inspect-database", str(path), "--json"], ["--inspect-database", str(path)]):
            pf.main(argv, environ={FLAG: "1", PATH: str(path)})
            outputs.append(capsys.readouterr().out)
    assert outputs[:4] == outputs[4:]


@pytest.mark.parametrize("environ", [
    {FLAG: "1", PATH: "/tmp/x.sqlite"},
    {FLAG: "1", PATH: "/tmp/x.sqlite", "CLOUDPILOT_M1_APPROVED": "1", "CLOUDPILOT_G1_APPROVED": "yes",
     "CLOUDPILOT_LEDGER_APPROVED": "true", "CLOUDPILOT_OPERATIONAL_APPROVAL": "granted"},
])
def test_operational_approval_is_never_concluded(pf, tmp_path, monkeypatch, environ):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    for report in (run(pf, environ), inspected(pf, path, environ)):
        approval = report["operational_approval"]
        assert report["activation_authorized"] is False
        assert approval["activation_authorized"] is False and approval["deployment_authorized"] is False
        assert approval["status"] == "BLOCKED" and approval["code"] == "owner_approval_required"
        assert approval["repository_record"] == {gate: "not_approved" for gate in GATES}
        assert "verified separately" in approval["verification"]
        text = pf.render_text(report)
        assert "Activation authorized: NO" in text and "M1" in text and "G1-G5" in text
        assert "authorized: yes" not in text.lower()


# ---- 5. Reporting contract: statuses, schema, exit codes ---------------------------------------------------------

def test_the_json_schema(pf, tmp_path, monkeypatch, capsys):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    pf.main(["--inspect-database", str(path), "--json"], environ={FLAG: "1"})
    report = json.loads(capsys.readouterr().out)
    assert set(report) == {"schema", "mode", "config_source", "checks", "offline_readiness", "operational_approval",
                           "activation_authorized", "side_effects", "notes"}
    assert report["schema"] == pf.SCHEMA == "cloudpilot.ledger_preflight/v1"
    for item in report["checks"]:
        assert set(item) == {"id", "status", "code", "facts"} and item["status"] in STATUSES
        assert type(item["code"]) is str and type(item["facts"]) is dict
    assert set(report["offline_readiness"]) == {"status", "scope", "blocked", "unverifiable", "warnings"}
    assert report["offline_readiness"]["status"] in STATUSES


def test_the_text_report_lists_every_check_with_a_status(pf, tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    report = run(pf, {FLAG: "1"}, inspect=path)
    text = pf.render_text(report)
    for item in report["checks"]:
        assert any(line.startswith(item["status"]) and item["id"] in line for line in text.splitlines())
    assert "Offline readiness:" in text and "Operational approval:" in text


def test_readiness_takes_the_worst_status(pf):
    assert pf.aggregate(["PASS", "WARN"]) == "WARN"
    assert pf.aggregate(["PASS", "UNVERIFIABLE", "WARN"]) == "UNVERIFIABLE"
    assert pf.aggregate(["UNVERIFIABLE", "BLOCKED"]) == "BLOCKED"
    assert pf.aggregate(["PASS"]) == "PASS"


def test_the_expected_schema_matches_the_store(pf):
    db = sqlite3.connect(":memory:")
    db.executescript(store._LEDGER_SCHEMA)
    for table in store.LEDGER_TABLES:
        assert [tuple(row) for row in db.execute(f"PRAGMA table_info({table})")] == \
            [tuple(row) for row in pf.EXPECTED_COLUMNS[table]]
        assert [tuple(row[2:5]) for row in db.execute(f"PRAGMA foreign_key_list({table})")] == \
            [tuple(row) for row in pf.EXPECTED_FOREIGN_KEYS[table]]
    assert set(pf.EXPECTED_COLUMNS) == set(store.LEDGER_TABLES)


def run_cli(*args, env=None):
    base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp")}
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True,
                          env={**base, **(env or {})}, timeout=60)


def test_cli_exit_codes(tmp_path, monkeypatch):
    path = initialized(tmp_path, monkeypatch, ledger=True)
    assert run_cli().returncode == 0                                        # safe default: WARN only
    assert run_cli("--json", env={FLAG: "1"}).returncode == 1               # enabled without a path: BLOCKED
    before = snapshot(path.parent)
    ok = run_cli("--inspect-database", str(path), "--json", env={FLAG: "1", PATH: str(tmp_path / "o.sqlite")})
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["offline_readiness"]["status"] == "WARN"
    assert snapshot(path.parent) == before
    assert run_cli("--inspect-database", str(tmp_path / "missing.sqlite")).returncode == 1
    assert run_cli("--inspect-database").returncode == 2                    # an explicit path is required
    assert run_cli("--expect-commit", "not-a-sha").returncode == 2
    assert run_cli("--bogus").returncode == 2


def test_cli_default_text_output(tmp_path):
    run = run_cli(env={FLAG: "0"})
    assert run.returncode == 0
    assert run.stdout.splitlines()[0].startswith("CloudPilot citation-ledger preflight")
    assert "configuration only" in run.stdout and "No database was opened" in run.stdout
    assert "Activation authorized: NO" in run.stdout
    assert "Traceback" not in run.stderr
