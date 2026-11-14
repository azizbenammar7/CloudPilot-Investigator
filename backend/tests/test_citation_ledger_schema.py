"""Phase 2.2 milestone 1: citation-ledger feature flag, guarded SQLite schema and reset safety.

Contract: docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md §3 (feature boundary), §4 (R1, R2, R7, R8, R10, R11), §5 (schema)
and §8 (milestone 1). Milestone 1 creates no ledger rows in any application path: every ledger row in this file is a
synthetic row inserted directly, to exercise the schema, reset and exposure rules. Every database is a temporary file;
the operational database is never opened.
"""
import asyncio
import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import store
from app.api import app
from app.mcp_server import mcp

FLAG = "CLOUDPILOT_CITATION_LEDGER"
LEDGER_TABLES = {"runbook_retrievals", "runbook_retrieval_citations"}
# Every table the default (INC-1042) initialization creates before Phase 2.2.
BASE_TABLES = {"service", "incidents", "deployments", "logs", "proposals", "audit", "agent_runs",
               "investigation_decisions", "sqlite_sequence"}
FINGERPRINT = "a" * 64
CITATION = "RB-SYNTH-001@1.0.0#scope:01"
SENTINEL = "LEDGER-SENTINEL-5c1e"
TOKEN = "admin-token-for-ledger-schema-tests"


@pytest.fixture
def db(tmp_path, monkeypatch):
    """An isolated, explicitly configured sandbox database with the ledger flag unset."""
    for name in (FLAG, "CLOUDPILOT_REVIEWER_MODE", "CLOUDPILOT_REVIEWER_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "sandbox.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    return path


def tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as raw:
        return {row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def dump(path: Path, names) -> dict:
    """Every row of the named tables, in rowid order, for byte-for-byte comparison."""
    with sqlite3.connect(path) as raw:
        return {name: raw.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall() for name in sorted(names)}


def enable(monkeypatch):
    monkeypatch.setenv(FLAG, "1")


def add_audit(detail: str = "search_runbooks status=reference_found client=- session=- rpc=-") -> int:
    with store.conn(write=True) as conn:
        return conn.execute("INSERT INTO audit (at, actor, action, detail) VALUES (?,?,?,?)",
                            (store.now(), "mcp-agent", "tool_call", detail)).lastrowid


def add_retrieval(audit_id: int, *, fingerprint=FINGERPRINT, status="reference_found", count=1, client="client-a",
                  session="h:0123456789abcdef", attribution="authenticated_session", run_link=None):
    columns = "audit_id, index_fingerprint, status, citation_count, client_ref, session_ref, attribution"
    values = [audit_id, fingerprint, status, count, client, session, attribution]
    if run_link is not None:
        columns += ", run_link"
        values.append(run_link)
    with store.conn(write=True) as conn:
        conn.execute(f"INSERT INTO runbook_retrievals ({columns}) VALUES ({','.join('?' * len(values))})", values)


def add_citation(audit_id: int, position: int = 1, citation: str = CITATION, doc_id: str = "RB-SYNTH-001"):
    with store.conn(write=True) as conn:
        conn.execute("INSERT INTO runbook_retrieval_citations (audit_id, position, citation, doc_id) VALUES (?,?,?,?)",
                     (audit_id, position, citation, doc_id))


def populated_ledger() -> int:
    """One synthetic retrieval with one citation, referencing a real audit row."""
    audit_id = add_audit()
    add_retrieval(audit_id, client=f"{SENTINEL}-client")
    add_citation(audit_id, citation=f"{CITATION}", doc_id=f"{SENTINEL}-doc")
    return audit_id


# ---- 1. Flag parsing (contract §3) ---------------------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, "", "0"])
def test_unset_empty_and_zero_disable_the_ledger(db, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(FLAG, value)
    assert store.ledger_enabled() is False


def test_exactly_one_enables_the_ledger_with_an_explicit_path(db, monkeypatch):
    enable(monkeypatch)
    assert store.ledger_enabled() is True


@pytest.mark.parametrize("value", ["true", "TRUE", "True", "yes", "on", "enabled", "2", "-1", "01", "1.0", " 1", "1 ",
                                   "\t1", "1\n", "false", "off", "no", "１"])
def test_every_other_value_fails_closed_without_echoing_it(db, monkeypatch, value):
    monkeypatch.setenv(FLAG, value)
    with pytest.raises(store.LedgerConfigError) as raised:
        store.ledger_enabled()
    assert str(raised.value) == f"{FLAG} must be unset, 0 or 1"  # fixed text: the value is never echoed


def test_ledger_config_error_is_a_value_error():
    assert issubclass(store.LedgerConfigError, ValueError)


# ---- 2. Disabled initialization (R1, R2) ---------------------------------------------------------------------------

def test_disabled_initialization_creates_exactly_the_pre_ledger_tables(db):
    store.initialize()
    assert tables(db) == BASE_TABLES


@pytest.mark.parametrize("value", [None, "", "0"])
def test_disabled_store_operations_create_no_ledger_table(db, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(FLAG, value)
    store.get_incident("INC-1042")
    store.audit_log()
    store.public_audit_summary()
    assert store.reset_sandbox() == {"status": "reset"}
    assert not LEDGER_TABLES & tables(db)


# ---- 3. Guards refuse before any database access (§3) --------------------------------------------------------------

def test_enabled_without_an_explicit_database_path_opens_nothing(tmp_path, monkeypatch):
    for name in ("CLOUDPILOT_DB_PATH", "CLOUDPILOT_REVIEWER_MODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # the implicit default would be ./cloudpilot.db here
    enable(monkeypatch)
    for operation in (store.ledger_enabled, store.initialize, store.audit_log, store.reset_sandbox):
        with pytest.raises(store.LedgerConfigError):
            operation()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_database_path_counts_as_not_configured(tmp_path, monkeypatch, blank):
    monkeypatch.delenv("CLOUDPILOT_REVIEWER_MODE", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", blank)
    enable(monkeypatch)
    with pytest.raises(store.LedgerConfigError):
        store.initialize()
    assert list(tmp_path.iterdir()) == []


def test_enabled_in_reviewer_mode_is_refused_before_the_reviewer_database_is_read(tmp_path, monkeypatch):
    root = tmp_path / "reviewer"
    root.mkdir(mode=0o700)
    path = root / "session.sqlite"
    path.write_bytes(b"not a database: must never be opened")
    path.chmod(0o600)
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_MODE", "1")
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_DATA_ROOT", str(root))
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    enable(monkeypatch)
    for operation in (store.ledger_enabled, store.initialize, store.audit_log):
        with pytest.raises(store.LedgerConfigError):
            operation()
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert sorted(p.name for p in root.iterdir()) == ["session.sqlite"]


def test_a_malformed_flag_never_creates_the_configured_database(db, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    for operation in (store.initialize, store.audit_log, store.public_audit_summary, store.reset_sandbox):
        with pytest.raises(store.LedgerConfigError):
            operation()
    assert not db.exists()


def test_a_malformed_flag_never_modifies_an_existing_database(db, monkeypatch):
    store.initialize()
    add_audit()
    before = (db.read_bytes(), db.stat().st_mtime_ns)
    monkeypatch.setenv(FLAG, "yes")
    for operation in (store.initialize, store.audit_log, store.reset_sandbox):
        with pytest.raises(store.LedgerConfigError):
            operation()
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before


# ---- 4. Exact schema (§5) --------------------------------------------------------------------------------------------

def test_enabled_schema_columns_keys_and_foreign_keys(db, monkeypatch):
    enable(monkeypatch)
    store.initialize()
    assert tables(db) == BASE_TABLES | LEDGER_TABLES
    with sqlite3.connect(db) as raw:
        info = lambda table: [tuple(row[1:]) for row in raw.execute(f"PRAGMA table_info({table})")]
        assert info("runbook_retrievals") == [
            ("audit_id", "INTEGER", 0, None, 1),
            ("index_fingerprint", "TEXT", 0, None, 0),
            ("status", "TEXT", 1, None, 0),
            ("citation_count", "INTEGER", 1, None, 0),
            ("client_ref", "TEXT", 1, None, 0),
            ("session_ref", "TEXT", 1, None, 0),
            ("attribution", "TEXT", 1, None, 0),
            ("run_link", "TEXT", 1, "'unlinked'", 0),
        ]
        assert info("runbook_retrieval_citations") == [
            ("audit_id", "INTEGER", 1, None, 1),
            ("position", "INTEGER", 1, None, 2),
            ("citation", "TEXT", 1, None, 0),
            ("doc_id", "TEXT", 1, None, 0),
        ]
        foreign = lambda table: [(row[2], row[3], row[4]) for row in raw.execute(f"PRAGMA foreign_key_list({table})")]
        assert foreign("runbook_retrievals") == [("audit", "audit_id", "id")]
        assert foreign("runbook_retrieval_citations") == [("runbook_retrievals", "audit_id", "audit_id")]
        unique = [[col[2] for col in raw.execute(f"PRAGMA index_info({row[1]})")]
                  for row in raw.execute("PRAGMA index_list(runbook_retrieval_citations)") if row[2]]
        assert sorted(unique) == [["audit_id", "citation"], ["audit_id", "position"]]


def test_the_schema_has_no_triggers_views_or_extra_indexes(db, monkeypatch):
    enable(monkeypatch)
    store.initialize()
    with sqlite3.connect(db) as raw:
        assert raw.execute("SELECT count(*) FROM sqlite_master WHERE type IN ('trigger','view')").fetchone()[0] == 0
        assert raw.execute("SELECT count(*) FROM sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchone()[0] == 0


# ---- 5–8. Constraints: fingerprints, statuses, positions, duplicates, parents ---------------------------------------

@pytest.fixture
def ledger(db, monkeypatch):
    enable(monkeypatch)
    store.initialize()
    return db


@pytest.mark.parametrize("kwargs", [
    {"fingerprint": "a" * 63},
    {"fingerprint": "a" * 65},
    {"fingerprint": ""},
    {"fingerprint": None, "status": "reference_found", "count": 0},
    {"fingerprint": None, "status": "retrieval_failed", "count": 1},
    {"fingerprint": None, "status": "no_relevant_document", "count": 0},
    {"status": "no_relevant_document", "count": 1},
    {"status": "invalid_request", "count": 2},
    {"status": "retrieval_failed", "count": 1},
    {"status": "approved", "count": 0},
    {"status": "REFERENCE_FOUND"},
    {"count": 6},
    {"count": -1},
    {"attribution": "verified_run"},
    {"attribution": ""},
    {"run_link": "run-7"},
    {"run_link": ""},
    {"client": None},
    {"session": None},
])
def test_invalid_retrieval_rows_are_rejected(ledger, kwargs):
    audit_id = add_audit()
    with pytest.raises(sqlite3.IntegrityError):
        add_retrieval(audit_id, **kwargs)


@pytest.mark.parametrize("kwargs", [
    {},
    {"status": "conflicting_guidance", "count": 5},
    {"status": "no_relevant_document", "count": 0},
    {"status": "invalid_request", "count": 0},
    {"status": "retrieval_failed", "count": 0},
    {"fingerprint": None, "status": "retrieval_failed", "count": 0},
    {"client": "-", "session": "-", "attribution": "unverifiable", "count": 0, "status": "no_relevant_document"},
    {"session": "-", "attribution": "authenticated_no_session"},
    {"run_link": "unlinked"},
])
def test_valid_retrieval_rows_are_accepted_and_default_to_unlinked(ledger, kwargs):
    audit_id = add_audit()
    add_retrieval(audit_id, **kwargs)
    with store.conn() as conn:
        assert conn.execute("SELECT run_link FROM runbook_retrievals WHERE audit_id=?", (audit_id,)).fetchone()[0] == \
            "unlinked"


@pytest.mark.parametrize("position", [0, 6, -1])
def test_citation_positions_outside_one_to_five_are_rejected(ledger, position):
    audit_id = add_audit()
    add_retrieval(audit_id)
    with pytest.raises(sqlite3.IntegrityError):
        add_citation(audit_id, position=position)


def test_citation_positions_one_to_five_are_accepted(ledger):
    audit_id = add_audit()
    add_retrieval(audit_id, count=5)
    for position in range(1, 6):
        add_citation(audit_id, position=position, citation=f"{CITATION}-{position}")


def test_duplicate_citations_and_positions_are_rejected(ledger):
    audit_id = add_audit()
    add_retrieval(audit_id, count=2)
    add_citation(audit_id, position=1)
    with pytest.raises(sqlite3.IntegrityError):
        add_citation(audit_id, position=2)                       # same citation, same retrieval
    with pytest.raises(sqlite3.IntegrityError):
        add_citation(audit_id, position=1, citation=f"{CITATION}-b")  # same position
    other = add_audit()
    add_retrieval(other)
    add_citation(other, position=1)                              # the same citation in another retrieval is fine


def test_null_citation_fields_are_rejected(ledger):
    audit_id = add_audit()
    add_retrieval(audit_id)
    with pytest.raises(sqlite3.IntegrityError):
        add_citation(audit_id, citation=None)
    with pytest.raises(sqlite3.IntegrityError):
        add_citation(audit_id, doc_id=None)


def test_missing_parents_are_rejected_and_audit_rows_cannot_be_orphaned(ledger):
    with pytest.raises(sqlite3.IntegrityError):
        add_retrieval(987654)                                    # no such audit row
    audit_id = add_audit()
    with pytest.raises(sqlite3.IntegrityError):
        add_citation(audit_id)                                   # no retrieval row yet
    add_retrieval(audit_id)
    add_citation(audit_id)
    with pytest.raises(sqlite3.IntegrityError), store.conn(write=True) as conn:
        conn.execute("DELETE FROM audit WHERE id=?", (audit_id,))
    with pytest.raises(sqlite3.IntegrityError), store.conn(write=True) as conn:
        conn.execute("DELETE FROM runbook_retrievals WHERE audit_id=?", (audit_id,))


def test_one_retrieval_per_audit_row(ledger):
    audit_id = add_audit()
    add_retrieval(audit_id)
    with pytest.raises(sqlite3.IntegrityError):
        add_retrieval(audit_id)


# ---- 9. Idempotence ------------------------------------------------------------------------------------------------

def test_repeated_enabled_initialization_is_idempotent(ledger):
    audit_id = populated_ledger()
    with sqlite3.connect(ledger) as raw:
        schema = raw.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    before = dump(ledger, tables(ledger) - {"sqlite_sequence"})
    for _ in range(3):
        store.initialize()
    with sqlite3.connect(ledger) as raw:
        assert raw.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall() == schema
    assert dump(ledger, tables(ledger) - {"sqlite_sequence"}) == before
    assert audit_id in {row[0] for row in before["runbook_retrievals"]}


# ---- 10. No backfill (R7) ------------------------------------------------------------------------------------------

def test_enabling_on_an_existing_database_creates_empty_tables_and_leaves_history_unchanged(db, monkeypatch):
    store.initialize()
    add_audit("search_runbooks query_chars=12 status=reference_found citations=2 client=legacy session=abcd1234 rpc=4")
    add_audit('get_incident {"incident_id": "INC-1042"} client=legacy session=abcd1234 rpc=5')
    history = dump(db, BASE_TABLES)
    enable(monkeypatch)
    store.initialize()
    assert dump(db, BASE_TABLES) == history
    assert dump(db, LEDGER_TABLES) == {"runbook_retrieval_citations": [], "runbook_retrievals": []}


# ---- 11. Enable, disable, enable (rollback) -------------------------------------------------------------------------

def test_disabling_after_use_keeps_the_tables_untouched_and_the_store_working(db, monkeypatch):
    enable(monkeypatch)
    store.initialize()
    populated_ledger()
    ledger_rows = dump(db, LEDGER_TABLES)
    monkeypatch.delenv(FLAG)
    store.initialize()
    assert LEDGER_TABLES <= tables(db)                          # never dropped
    assert dump(db, LEDGER_TABLES) == ledger_rows
    assert store.get_incident("INC-1042")["id"] == "INC-1042"
    assert store.audit_log()
    enable(monkeypatch)
    store.initialize()
    assert dump(db, LEDGER_TABLES) == ledger_rows


# ---- 12–15. Reset (R10) --------------------------------------------------------------------------------------------

def _assert_freshly_reset(path: Path):
    assert dump(path, LEDGER_TABLES & tables(path)) == {name: [] for name in LEDGER_TABLES & tables(path)}
    with sqlite3.connect(path) as raw:
        actions = [row[0] for row in raw.execute("SELECT action FROM audit ORDER BY id")]
    assert actions == ["incident_seeded"]


def test_reset_with_ledger_rows_and_the_flag_enabled(ledger):
    populated_ledger()
    assert store.reset_sandbox() == {"status": "reset"}
    _assert_freshly_reset(ledger)


def test_reset_with_ledger_rows_after_the_flag_is_disabled(db, monkeypatch):
    enable(monkeypatch)
    store.initialize()
    populated_ledger()
    monkeypatch.delenv(FLAG)
    assert store.reset_sandbox() == {"status": "reset"}
    assert LEDGER_TABLES <= tables(db)
    _assert_freshly_reset(db)


def test_reset_without_ledger_tables_is_unchanged(db):
    store.initialize()
    add_audit()
    assert store.reset_sandbox() == {"status": "reset"}
    assert tables(db) == BASE_TABLES
    _assert_freshly_reset(db)


def test_reset_still_refuses_an_unresolved_agent_run_and_keeps_the_ledger(ledger):
    populated_ledger()
    with store.conn(write=True) as conn:
        conn.execute("INSERT INTO agent_runs (kind, status, created_at) VALUES ('investigate','running',?)",
                     (store.now(),))
    before = dump(ledger, LEDGER_TABLES)
    assert "error" in store.reset_sandbox()
    assert dump(ledger, LEDGER_TABLES) == before


@pytest.mark.parametrize("flag", [None, "1"])
def test_reviewer_mode_still_refuses_reset(tmp_path, monkeypatch, flag):
    monkeypatch.setenv("CLOUDPILOT_REVIEWER_MODE", "1")
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "reviewer.sqlite"))
    if flag is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag)
    assert store.reset_sandbox() == {"error": "reviewer sessions cannot be reset"}
    assert list(tmp_path.iterdir()) == []


# ---- 16. No exposure (R8) and no new surface ------------------------------------------------------------------------

def test_ledger_rows_never_reach_public_or_admin_audit_responses(ledger, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN", TOKEN)
    with TestClient(app) as client:
        def responses():
            return (store.public_audit_summary(),
                    client.get("/api/dashboard").json()["audit"],
                    client.get("/api/audit", headers={"X-Demo-Token": TOKEN}).json())
        before = responses()
        with store.conn(write=True) as conn:  # ledger rows that reference an existing audit row
            audit_id = conn.execute("SELECT max(id) FROM audit").fetchone()[0]
        add_retrieval(audit_id, client=f"{SENTINEL}-client", session=f"h:{'f' * 16}")
        add_citation(audit_id, citation=f"{CITATION}", doc_id=f"{SENTINEL}-doc")
        after = responses()
        assert after == before
        for body in (client.get("/api/dashboard").text, client.get("/api/audit", headers={"X-Demo-Token": TOKEN}).text):
            assert SENTINEL not in body and FINGERPRINT not in body and "runbook_retriev" not in body


def test_no_route_or_mcp_tool_serves_the_ledger():
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not [path for path in paths if re.search(r"ledger|retriev|provenance|citation", path)]
    names = [tool.name for tool in asyncio.run(mcp.list_tools())]
    assert len(names) == 11 and not [name for name in names if re.search(r"ledger|provenance|citation", name)]


def test_only_the_store_writes_the_ledger_and_never_rewrites_it():
    """Store is the only writer (milestone 2 adds the INSERTs in store.record_runbook_search). Ledger rows are never
    updated or replaced, the tables are never dropped or altered, and no other module names them."""
    app_dir = Path(store.__file__).parent
    for source in app_dir.rglob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert not re.search(r"(UPDATE|REPLACE)\s+(OR\s+\w+\s+)?(INTO\s+)?runbook_retriev", text, re.I), source
        assert not re.search(r"INSERT\s+OR\s+\w+\s+INTO\s+runbook_retriev", text, re.I), source
        assert not re.search(r"(DROP|ALTER)\s+TABLE\s+(IF\s+EXISTS\s+)?runbook_retriev", text, re.I), source
        if source.name != "store.py":
            assert "runbook_retriev" not in text, source
    store_text = (app_dir / "store.py").read_text(encoding="utf-8")
    assert len(re.findall(r"INSERT\s+INTO\s+runbook_retriev", store_text, re.I)) == 2  # retrieval + citation rows
