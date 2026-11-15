"""Small deterministic incident sandbox: NOT a real production cloud."""
import hashlib
import json
import os
import sqlite3
import uuid
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .action_policy import assess_rollback
from . import reviewer_session, telemetry


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Checkout health in the 24 h before v2.4.1: what an approved rollback restores and what recovery is
# verified against. p95 sits in the 420-700 ms band of slow provider authorizations plus app overhead.
BASELINE = {"error_rate_pct": 0.3, "p95_latency_ms": 720}
REVIEWER_BASELINE = {"error_rate_pct": 0.4, "p95_latency_ms": 950}


def baseline() -> dict:
    return REVIEWER_BASELINE if reviewer_session.enabled() else BASELINE


def db_path() -> Path:
    if reviewer_session.enabled():
        return reviewer_session.configured_path()
    return Path(os.environ.get("CLOUDPILOT_DB_PATH", "cloudpilot.db"))


# Phase 2.2 citation ledger, milestone 1: feature flag and guarded schema only (docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md
# §3, §5). Nothing in the application writes ledger rows yet. Enabling the ledger against the operational database is
# owner approval M1, which is not granted; the guards below make an accidental enablement fail closed.
LEDGER_FLAG = "CLOUDPILOT_CITATION_LEDGER"
LEDGER_TABLES = ("runbook_retrieval_citations", "runbook_retrievals")  # children first: the deletion order
_LEDGER_SCHEMA = """
CREATE TABLE IF NOT EXISTS runbook_retrievals (
  audit_id          INTEGER PRIMARY KEY REFERENCES audit(id),
  index_fingerprint TEXT CHECK (index_fingerprint IS NULL OR length(index_fingerprint) = 64),
  status            TEXT NOT NULL CHECK (status IN ('reference_found','conflicting_guidance','no_relevant_document',
                                                    'invalid_request','retrieval_failed')),
  citation_count    INTEGER NOT NULL CHECK (citation_count BETWEEN 0 AND 5),
  client_ref        TEXT NOT NULL,
  session_ref       TEXT NOT NULL,
  attribution       TEXT NOT NULL CHECK (attribution IN ('authenticated_session','authenticated_no_session',
                                                         'unverifiable')),
  run_link          TEXT NOT NULL DEFAULT 'unlinked' CHECK (run_link = 'unlinked'),
  CHECK (index_fingerprint IS NOT NULL OR (status = 'retrieval_failed' AND citation_count = 0)),
  CHECK (citation_count = 0 OR status IN ('reference_found','conflicting_guidance'))
);
CREATE TABLE IF NOT EXISTS runbook_retrieval_citations (
  audit_id  INTEGER NOT NULL REFERENCES runbook_retrievals(audit_id),
  position  INTEGER NOT NULL CHECK (position BETWEEN 1 AND 5),
  citation  TEXT NOT NULL,
  doc_id    TEXT NOT NULL,
  PRIMARY KEY (audit_id, position),
  UNIQUE (audit_id, citation)
);
"""


class LedgerConfigError(ValueError):
    """The citation-ledger flag is malformed, or set where the ledger is not allowed. Messages are fixed text: the
    flag's value and the environment are never echoed."""


def ledger_enabled() -> bool:
    """Unset, empty or "0": disabled. Exactly "1": enabled, but only with an explicitly configured CLOUDPILOT_DB_PATH
    and outside reviewer mode. Anything else fails closed. Reads only environment variables, never a database."""
    value = os.environ.get(LEDGER_FLAG, "")
    if value in ("", "0"):
        return False
    if value != "1":
        raise LedgerConfigError(f"{LEDGER_FLAG} must be unset, 0 or 1")
    if reviewer_session.enabled():
        raise LedgerConfigError("The citation ledger is not allowed in reviewer mode")
    if not os.environ.get("CLOUDPILOT_DB_PATH", "").strip():
        raise LedgerConfigError("The citation ledger requires an explicit CLOUDPILOT_DB_PATH")
    return True


# Phase 2.2 milestone 2: atomic citation recording (contract §6.1). One ledger record describes one executed
# `search_runbooks` call. It holds canonical index citation strings, document ids and encoded identity references only:
# never query text, runbook text, packets, OAuth tokens or raw MCP session ids (D5, L4).
_FOUND_STATUSES = ("reference_found", "conflicting_guidance")
_SESSION_REF = re.compile(r"h:[0-9a-f]{16}")


@dataclass(frozen=True)
class RetrievalRecord:
    """Built by `build_retrieval_record` from the server's own packet and the server-validated identity. Never from
    tool arguments or client headers."""
    index_fingerprint: str | None
    status: str
    citations: tuple[str, ...]
    doc_ids: tuple[str, ...]
    client_ref: str
    session_ref: str
    attribution: str


def _attribution(client_ref: str, session_ref: str) -> str:
    if client_ref == "-":
        return "unverifiable"
    return "authenticated_no_session" if session_ref == "-" else "authenticated_session"


def build_retrieval_record(packet: dict, client_id: str | None, session_id: str | None) -> RetrievalRecord:
    """The ledger record for one search packet. `client_id` is the OAuth client of the validated access token (None
    for in-process calls); `session_id` is the full MCP session id, and only one the transport validated (None
    otherwise). `client_ref` is encoded exactly like the audit suffix's `client=` field. `session_ref` digests the
    whole session id (L4); it is unrelated to the 8-character prefix in the audit suffix and cannot be derived from it.
    A session without an authenticated client is never recorded: such a call is unverifiable."""
    items = packet["items"]
    citations = tuple(packet["citations"])
    if [item["citation"] for item in items] != list(citations):
        raise ValueError("Invalid citation ledger record")
    client_ref = _caller_field(client_id, False)
    session_ref = ("h:" + caller_digest(session_id)
                   if client_id is not None and type(session_id) is str and session_id else "-")
    return RetrievalRecord(index_fingerprint=packet["index_fingerprint"] or None, status=packet["status"],
                           citations=citations, doc_ids=tuple(item["doc_id"] for item in items),
                           client_ref=client_ref, session_ref=session_ref,
                           attribution=_attribution(client_ref, session_ref))


def _validate_retrieval(record: object, fields: dict, caller: str, authority) -> RetrievalRecord:
    """Contract §6.1. Every check runs before the write transaction opens; any failure raises a fixed ValueError and
    nothing is written. `caller` has already passed _checked_caller.

    `authority` is runbook_search.CitationAuthority for the serving index (passed in by the MCP server, the only bridge
    to the knowledge package: store imports neither runbook_search nor knowledge). Each citation must name exactly
    the chunk it claims, with the same doc id, in the index whose fingerprint the record states."""
    invalid = ValueError("Invalid citation ledger record")
    if type(record) is not RetrievalRecord:
        raise invalid
    citations, doc_ids = record.citations, record.doc_ids
    if (type(citations) is not tuple or type(doc_ids) is not tuple or len(citations) != len(doc_ids)
            or not all(type(value) is str and value for value in (*citations, *doc_ids))
            or len(set(citations)) != len(citations) or len(citations) > 5
            or len(citations) != fields["citations"] or record.status != fields["status"]
            or (record.status in _FOUND_STATUSES) != bool(citations)):
        raise invalid
    if record.index_fingerprint is None:
        if record.status != "retrieval_failed" or citations:
            raise invalid
    else:
        if (authority is None or type(record.index_fingerprint) is not str
                or record.index_fingerprint != authority.fingerprint):
            raise invalid
        for citation, doc_id in zip(citations, doc_ids):
            if authority.resolve(citation) != (citation, doc_id):
                raise invalid
    client_field, session_field = (token.split("=", 1)[1] for token in caller.split()[-3:-1])
    if record.client_ref != client_field:
        raise invalid
    # The audit's session field is an 8-character prefix (or its digest) and the ledger's is a digest of the full id:
    # they are never compared, only checked for agreement on whether a session exists at all.
    if record.session_ref != "-" and (not _SESSION_REF.fullmatch(record.session_ref) or session_field == "-"):
        raise invalid
    if record.attribution != _attribution(record.client_ref, record.session_ref):
        raise invalid
    if record.attribution == "unverifiable" and record.session_ref != "-":
        raise invalid
    return record


def _insert_retrieval(db, audit_id: int, record: RetrievalRecord):
    """Inside the caller's write transaction, right after the audit row: the audit id is the retrieval id (L1)."""
    db.execute("INSERT INTO runbook_retrievals (audit_id, index_fingerprint, status, citation_count, client_ref, "
               "session_ref, attribution) VALUES (?,?,?,?,?,?,?)",
               (audit_id, record.index_fingerprint, record.status, len(record.citations), record.client_ref,
                record.session_ref, record.attribution))
    for position, (citation, doc_id) in enumerate(zip(record.citations, record.doc_ids), start=1):
        db.execute("INSERT INTO runbook_retrieval_citations (audit_id, position, citation, doc_id) VALUES (?,?,?,?)",
                   (audit_id, position, citation, doc_id))


@contextmanager
def conn(write: bool = False, allow_expired: bool = False):
    """write=True takes SQLite's write lock up front (BEGIN IMMEDIATE), so a
    check-then-update sequence cannot interleave with another writer."""
    if reviewer_session.enabled():
        reviewer_session.assert_active(allow_expired=allow_expired)
    path = db_path()
    if not reviewer_session.enabled():
        path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def initialize(scenario: str = "INC-1042"):
    # Before any database access: a malformed or disallowed ledger flag fails closed here (Phase 2.2 contract §3).
    ledger = ledger_enabled()
    # A missing reviewer-mode flag must not let the ordinary reset/API paths open a
    # private reviewer fixture. This read-only marker check runs before migrations.
    path = db_path()
    if not reviewer_session.enabled() and path.is_file():
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as existing:
            if existing.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviewer_sessions'").fetchone():
                raise ValueError("Reviewer database requires CLOUDPILOT_REVIEWER_MODE=1")
    with conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS service (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, release TEXT NOT NULL,
          status TEXT NOT NULL, error_rate REAL NOT NULL, p95_ms INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS incidents (
          id TEXT PRIMARY KEY, service_id TEXT NOT NULL, title TEXT NOT NULL,
          status TEXT NOT NULL, started_at TEXT NOT NULL, detected_at TEXT
        );
        CREATE TABLE IF NOT EXISTS deployments (
          id TEXT PRIMARY KEY, service_id TEXT NOT NULL, version TEXT NOT NULL,
          deployed_at TEXT NOT NULL, change_description TEXT NOT NULL,
          is_stable INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT, service_id TEXT NOT NULL,
          severity TEXT NOT NULL, message TEXT NOT NULL, at TEXT
        );
        CREATE TABLE IF NOT EXISTS proposals (
          id TEXT PRIMARY KEY, incident_id TEXT NOT NULL,
          target_release TEXT NOT NULL, reason TEXT NOT NULL,
          status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','executed')),
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          created_by TEXT NOT NULL DEFAULT 'unknown'
        );
        CREATE TABLE IF NOT EXISTS audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
          actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS agent_runs (
          id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT, kind TEXT NOT NULL,
          status TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '', trace TEXT NOT NULL DEFAULT '[]',
          error TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS investigation_decisions (
          id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL,
          decision TEXT NOT NULL CHECK(decision IN ('needs_more_evidence','no_action')),
          reason TEXT NOT NULL, evidence_refs TEXT NOT NULL, created_at TEXT NOT NULL,
          created_by TEXT NOT NULL
        );
        """)
        columns = {r["name"] for r in db.execute("PRAGMA table_info(proposals)")}
        if "created_by" not in columns:  # databases created by the original starter
            db.execute("ALTER TABLE proposals ADD COLUMN created_by TEXT NOT NULL DEFAULT 'unknown'")
        if "evidence_refs" not in columns:
            db.execute("ALTER TABLE proposals ADD COLUMN evidence_refs TEXT NOT NULL DEFAULT '[]'")
        # Columns added after the first release; rows that predate them stay NULL rather than get invented values.
        if "at" not in {r["name"] for r in db.execute("PRAGMA table_info(logs)")}:
            db.execute("ALTER TABLE logs ADD COLUMN at TEXT")
        if "detected_at" not in {r["name"] for r in db.execute("PRAGMA table_info(incidents)")}:
            db.execute("ALTER TABLE incidents ADD COLUMN detected_at TEXT")
        run_columns = {r["name"] for r in db.execute("PRAGMA table_info(agent_runs)")}
        for column in ("message_id", "outcome", "cost", "questions"):  # cost and questions hold JSON
            if column not in run_columns:
                db.execute(f"ALTER TABLE agent_runs ADD COLUMN {column} TEXT")
        if scenario == "empty" or reviewer_session.enabled():
            db.executescript("""
            CREATE TABLE IF NOT EXISTS reviewer_sessions (
              id TEXT PRIMARY KEY, incident_id TEXT NOT NULL UNIQUE, scenario TEXT NOT NULL,
              target_release TEXT NOT NULL, expires_at TEXT NOT NULL, closed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS run_grants (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL, incident_id TEXT NOT NULL,
              reviewer_id TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('investigate','continue')),
              expires_at TEXT NOT NULL, consumed_at TEXT, run_id INTEGER
            );
            """)
            if "principal" not in {r["name"] for r in db.execute("PRAGMA table_info(audit)")}:
                db.execute("ALTER TABLE audit ADD COLUMN principal TEXT")
            if "run_id" not in {r["name"] for r in db.execute("PRAGMA table_info(audit)")}:
                db.execute("ALTER TABLE audit ADD COLUMN run_id INTEGER")
            for column in ("session_id", "incident_id", "reviewer_id", "grant_id"):
                if column not in {r["name"] for r in db.execute("PRAGMA table_info(agent_runs)")}:
                    db.execute(f"ALTER TABLE agent_runs ADD COLUMN {column} TEXT")
        if ledger:  # additive and idempotent; never altered, dropped or backfilled
            db.executescript(_LEDGER_SCHEMA)
        existing = db.execute("SELECT count(*) FROM service").fetchone()[0]
        if not existing:
            if reviewer_session.enabled():
                raise ValueError("Reviewer fixture must be created before startup")
            if scenario == "empty":
                pass
            elif scenario == "INC-2043":
                _seed_external_dependency(db)
            elif scenario == "INC-1042":
                _seed(db)
            else:
                raise ValueError("unknown scenario")


def _seed(db):
    # One timeline anchored to seed time, so the story stays ordered whenever the sandbox is (re)seeded.
    # Logs are timestamped measurements; linking them to the release is left to the investigator.
    # One failing checkout (req 7f3a): 3 attempts x 100 ms timeout + 1500 ms + 3000 ms backoff = 4800 ms,
    # which is the p95 because 38% of checkouts (slow issuer routes) end this way.
    t0 = datetime.now(timezone.utc)

    def ago(seconds: float) -> str:
        return (t0 - timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    first_failure = ago(875.2)
    db.execute("INSERT INTO service VALUES (?,?,?,?,?,?)", ("checkout-api", "Checkout API", "v2.4.1", "degraded", 38.0, 4800))
    db.execute("INSERT INTO incidents VALUES (?,?,?,?,?,?)",
               ("INC-1042", "checkout-api", "Checkout failures after release", "open", first_failure, ago(540)))
    db.executemany("INSERT INTO deployments VALUES (?,?,?,?,?,?)", [
        ("dep-241", "checkout-api", "v2.4.1", ago(900), "Reduce payment gateway timeout to 100 ms", 0),
        ("dep-240", "checkout-api", "v2.4.0", ago(24 * 3600), "Payment gateway timeout 3000 ms", 1),
    ])
    db.executemany("INSERT INTO logs (service_id,severity,message,at) VALUES (?,?,?,?)", [
        ("checkout-api", "warning", "PaymentClient req=7f3a attempt 1/3 timed out after 100 ms; retrying in 1500 ms", ago(879.9)),
        ("checkout-api", "warning", "PaymentClient req=7f3a attempt 2/3 timed out after 100 ms; retrying in 3000 ms", ago(878.3)),
        ("checkout-api", "error", "PaymentGatewayTimeout req=7f3a attempt 3/3 timed out after 100 ms; POST /checkout -> 504 after 4800 ms", first_failure),
        ("checkout-api", "info", "Payment provider authorization latency, last 24 h (unchanged): 59% under 100 ms, 41% at 420-700 ms on slow issuer routes", ago(720)),
        ("checkout-api", "warning", "Checkout error rate 38% and p95 latency 4800 ms over the last 5 minutes "
                                    f"(previous 24 h baseline: {BASELINE['error_rate_pct']}%, {BASELINE['p95_latency_ms']} ms)", ago(600)),
        ("checkout-api", "info", "Database connection pool and CPU utilization within normal ranges", ago(480)),
    ])
    _audit(db, "system", "incident_seeded", "Incident INC-1042 initialized")


def _seed_external_dependency(db):
    """Scenario B only. Call on a new, explicitly isolated SQLite path."""
    t0 = datetime.now(timezone.utc)
    stamp = lambda seconds: (t0 - timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    db.execute("INSERT INTO service VALUES (?,?,?,?,?,?)", ("checkout-api", "Checkout API", "v2.4.2", "degraded", 42.0, 5100))
    db.execute("INSERT INTO incidents VALUES (?,?,?,?,?,?)", ("INC-2043", "checkout-api",
               "Payment authorizations failing; provider status unconfirmed", "open", stamp(900), stamp(600)))
    db.executemany("INSERT INTO deployments VALUES (?,?,?,?,?,?)", [
        ("dep-242", "checkout-api", "v2.4.2", stamp(3 * 86400), "Add checkout tracing fields", 0),
        ("dep-241b", "checkout-api", "v2.4.1", stamp(7 * 86400), "Prior checkout build", 1),
    ])
    db.executemany("INSERT INTO logs (service_id,severity,message,at) VALUES (?,?,?,?)", [
        ("checkout-api", "error", "Payment provider authorization returned HTTP 503; checkout request failed", stamp(900)),
        ("checkout-api", "warning", "Provider authorization failures across multiple issuer routes", stamp(780)),
        ("checkout-api", "warning", "Checkout error rate 42% and p95 latency 5100 ms over the last 5 minutes", stamp(600)),
        ("checkout-api", "info", "Database connection pool and CPU utilization within normal ranges", stamp(480)),
    ])
    _audit(db, "system", "incident_seeded", "Incident INC-2043 initialized in isolated scenario database")


def create_reviewer_fixture(incident_id: str, session_id: str, expires_at: str):
    """Seed only an already exclusively created, empty SQLite file."""
    if reviewer_session.enabled() or not re.fullmatch(r"INC-R-[A-F0-9]{8}", incident_id):
        raise ValueError("A fresh reviewer incident ID is required")
    if not db_path().is_file() or db_path().stat().st_size != 0:
        raise ValueError("Reviewer fixture requires an empty exclusively created file")
    initialize("empty")
    with conn(write=True) as db:
        if db.execute("SELECT 1 FROM service UNION SELECT 1 FROM reviewer_sessions LIMIT 1").fetchone():
            raise ValueError("Reviewer fixture database is not empty")
        t0 = datetime.now(timezone.utc)
        stamp = lambda seconds: (t0 - timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        db.execute("INSERT INTO reviewer_sessions VALUES (?,?,?,?,?,NULL)",
                   (session_id, incident_id, "timeout-regression-v1", "v3.1.0", expires_at))
        db.execute("INSERT INTO service VALUES (?,?,?,?,?,?)", ("checkout-api", "Checkout API", "v3.1.1", "degraded", 31.0, 3900))
        db.execute("INSERT INTO incidents VALUES (?,?,?,?,?,?)",
                   (incident_id, "checkout-api", "Synthetic checkout timeouts after a release", "open", stamp(810), stamp(580)))
        db.executemany("INSERT INTO deployments VALUES (?,?,?,?,?,?)", [
            ("rev-dep-311", "checkout-api", "v3.1.1", stamp(840), "Reduce payment gateway timeout to 120 ms", 0),
            ("rev-dep-310", "checkout-api", "v3.1.0", stamp(2 * 86400), "Payment gateway timeout 2500 ms", 1),
        ])
        db.executemany("INSERT INTO logs (service_id,severity,message,at) VALUES (?,?,?,?)", [
            ("checkout-api", "warning", "Issuer request attempt 1 timed out after 120 ms", stamp(825)),
            ("checkout-api", "error", "Issuer request attempt 2 timed out after 120 ms; checkout failed", stamp(810)),
            ("checkout-api", "info", "Provider authorization latency: slow routes 500-900 ms", stamp(700)),
            ("checkout-api", "warning", "Checkout errors 31% and p95 latency 3900 ms", stamp(600)),
        ])
        _audit(db, "system", "incident_seeded", f"Fresh synthetic reviewer incident {incident_id}")


def _audit(db, actor: str, action: str, detail: str, principal: str | None = None, run_id: int | None = None):
    association = action == "tool_call" and run_id is not None
    with telemetry.span("sqlite.audit.append", audit_action=action, run_id=run_id,
                        database_ref=telemetry.database_ref(db_path),
                        correlation_method="run_window" if association else None,
                        confidence="best_effort" if association else None) as current:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviewer_sessions'").fetchone():
            cursor = db.execute("INSERT INTO audit (at, actor, action, detail, principal, run_id) VALUES (?,?,?,?,?,?)",
                                (now(), actor, action, detail, principal, run_id))
        else:
            cursor = db.execute("INSERT INTO audit (at, actor, action, detail) VALUES (?,?,?,?)", (now(), actor, action, detail))
        telemetry.attribute(current, "audit_event_id", cursor.lastrowid)
        return cursor.lastrowid


def _one(query: str, args=()):
    initialize()
    with conn() as db:
        row = db.execute(query, args).fetchone()
        return dict(row) if row else None


def _many(query: str, args=()):
    initialize()
    with conn() as db:
        return [dict(r) for r in db.execute(query, args).fetchall()]


def get_incident(incident_id="INC-1042"):
    return _one("SELECT * FROM incidents WHERE id=?", (incident_id,))


def get_service(service_id="checkout-api"):
    return _one("SELECT * FROM service WHERE id=?", (service_id,))


def get_metrics(service_id="checkout-api"):
    service = get_service(service_id)
    if not service:
        return {"error": "unknown service"}
    return {"service_id": service_id, "error_rate_pct": service["error_rate"], "p95_latency_ms": service["p95_ms"], "status": service["status"],
            "baseline_error_rate_pct": baseline()["error_rate_pct"], "baseline_p95_latency_ms": baseline()["p95_latency_ms"]}


def get_logs(service_id="checkout-api"):
    return _many("SELECT at,severity,message FROM logs WHERE service_id=? ORDER BY id DESC LIMIT 20", (service_id,))


def get_deployments(service_id="checkout-api"):
    return _many("SELECT version,deployed_at,change_description,is_stable FROM deployments WHERE service_id=? ORDER BY deployed_at DESC", (service_id,))


def get_proposals(incident_id="INC-1042"):
    return _many("SELECT * FROM proposals WHERE incident_id=? ORDER BY created_at DESC", (incident_id,))


def get_action_assessment(incident_id: str, target_release: str) -> dict:
    initialize()
    with conn() as db:
        return assess_rollback(db, incident_id, target_release, baseline())


@telemetry.observed("sqlite.no_action.record", lambda result: {"decision": result.get("decision"),
                    "outcome": "error" if "error" in result else "ok"})
def record_no_action(incident_id: str, decision: str, reason: str, actor: str = "mcp-agent") -> dict:
    if reviewer_session.enabled() and incident_id != reviewer_session.assert_active()["incident_id"]:
        return {"error": "incident outside reviewer session"}
    if decision not in ("needs_more_evidence", "no_action") or not reason.strip() or len(reason) > 2000:
        return {"error": "decision and reason are required"}
    initialize()
    with conn(write=True) as db:
        incident = db.execute("SELECT * FROM incidents WHERE id=? AND status='open'", (incident_id,)).fetchone()
        if not incident:
            return {"error": "open incident not found"}
        pending = db.execute("SELECT 1 FROM proposals WHERE incident_id=? AND status IN ('pending','approved') LIMIT 1",
                             (incident_id,)).fetchone()
        if pending:
            return {"error": "a rollback proposal still awaits a human decision or execution"}
        current = db.execute("SELECT release FROM service WHERE id=?", (incident["service_id"],)).fetchone()
        target = db.execute("SELECT version FROM deployments WHERE service_id=? AND is_stable=1 ORDER BY deployed_at DESC LIMIT 1",
                            (incident["service_id"],)).fetchone()
        candidate = target["version"] if target else (current["release"] if current else "")
        assessment = assess_rollback(db, incident_id, candidate, baseline())
        refs = assessment["evidence_refs"]
        ts = now()
        db.execute("INSERT INTO investigation_decisions (incident_id,decision,reason,evidence_refs,created_at,created_by) VALUES (?,?,?,?,?,?)",
                   (incident_id, decision, reason.strip(), json.dumps(refs), ts, actor))
        _audit(db, actor, "investigation_no_action", f"{incident_id} {decision}")
        return {"incident_id": incident_id, "decision": decision, "reason": reason.strip(),
                "assessment_status": assessment["status"], "evidence_refs": refs,
                "missing_evidence": assessment["missing_evidence"], "created_at": ts}


def get_investigation_decisions(incident_id: str) -> list[dict]:
    rows = _many("SELECT * FROM investigation_decisions WHERE incident_id=? ORDER BY id DESC", (incident_id,))
    for row in rows:
        row["evidence_refs"] = json.loads(row["evidence_refs"])
    return rows


def audit_log():
    return _many("SELECT * FROM audit ORDER BY id DESC LIMIT 50")


# ---- Public audit summary (task 1.1) -------------------------------------------------------------------------------
# What a caller without a token may see of the audit table outside reviewer mode. `detail`, `principal` and `run_id` are
# never selected: rows written before issue #27 hold raw argument JSON and every MCP row names the OAuth client. The
# selected columns are not trusted either, since an older server version may have written other values: an actor or
# action outside these allowlists becomes "other", and a timestamp that is not this module's own format becomes None.
PUBLIC_AUDIT_ACTORS = frozenset({"system", "mcp-agent", "human-reviewer", "local-test", "backend", "owner", "reviewer"})
PUBLIC_AUDIT_ACTIONS = frozenset({
    "incident_seeded", "tool_call", "tool_call_rejected", "proposal_created", "proposal_approved", "proposal_rejected",
    "rollback_executed", "investigation_no_action", "agent_run_running", "agent_run_success", "agent_run_failed",
    "agent_run_interrupted", "run_grant_issued", "run_grant_consumed", "reviewer_session_closed"})
_PUBLIC_AUDIT_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+00:00")


def public_audit_summary(limit: int = 50) -> list[dict]:
    """Newest `limit` audit events as {id, at, actor, action} only. Read-only; historical rows are never changed."""
    rows = _many("SELECT id, at, actor, action FROM audit ORDER BY id DESC LIMIT ?", (limit,))
    return [{"id": row["id"] if type(row["id"]) is int else None,
             "at": row["at"] if type(row["at"]) is str and _PUBLIC_AUDIT_TIME.fullmatch(row["at"]) else None,
             "actor": row["actor"] if row["actor"] in PUBLIC_AUDIT_ACTORS else "other",
             "action": row["action"] if row["action"] in PUBLIC_AUDIT_ACTIONS else "other"} for row in rows]


def audit_page(before_id: int | None = None, limit: int = 100) -> list[dict]:
    if limit < 1 or limit > 100:
        raise ValueError("Audit page limit must be 1-100")
    return _many("SELECT * FROM audit WHERE (? IS NULL OR id < ?) ORDER BY id DESC LIMIT ?",
                 (before_id, before_id, limit))


# ---- Caller suffix (issue #22) -----------------------------------------------------------------------------------
# Every MCP audit row ends with `client=<f> session=<f> rpc=<f>`. All three values are caller-influenced (the JSON-RPC
# request id is whatever string or integer the client sent), so none is ever written verbatim unless it is a short,
# structurally inert token. Each field is exactly one of:
#   "-"              the value is absent (in-process call, no token, no session header);
#   [A-Za-z0-9._-]   1-64 characters, written as sent, so integer and simple ids still match client or proxy logs;
#   "h:<16 hex>"     anything else: caller_digest(raw). ":" never appears verbatim, so a digest cannot be forged,
#                    and a literal "-" is hashed, so a caller cannot claim to be "absent".
# Reviewer mode keeps its earlier format: every present value is a bare 16-hex SHA-256 prefix.
# Reading rows: the suffix is the LAST three space-separated tokens of `detail`; use CALLER_PATTERN.fullmatch on those.
# Never CALLER_PATTERN.search(detail): rows written before issue #27 hold raw argument JSON, which may contain
# lookalike text.
NO_CALLER = "client=- session=- rpc=-"
_CALLER_VERBATIM = r"[A-Za-z0-9._-]{1,64}"  # one definition: the encoder and the validator must never drift apart
_CALLER_TOKEN = re.compile(_CALLER_VERBATIM)
_CALLER_FIELD = rf"(?:-|h:[0-9a-f]{{16}}|{_CALLER_VERBATIM})"
CALLER_PATTERN = re.compile(rf"client={_CALLER_FIELD} session={_CALLER_FIELD} rpc={_CALLER_FIELD}")
_CALLER_DOMAIN = b"cloudpilot.audit.caller.v1\x00"


def _utf8(value: str) -> bytes:
    # A JSON string can carry a lone surrogate ("\ud800"); hashing must not fail on it.
    return value.encode("utf-8", "surrogatepass")


def caller_digest(raw: str) -> str:
    """16 hex characters identifying a raw caller value. Unkeyed on purpose: an operator holding a client-side or
    proxy log of the request recomputes it to find the matching audit row. A correlation handle, not a secret."""
    return hashlib.sha256(_CALLER_DOMAIN + _utf8(raw)).hexdigest()[:16]


def _caller_field(value, hashed: bool) -> str:
    if value is None:
        return "-"
    raw = value if type(value) is str else str(value)
    if hashed:
        return hashlib.sha256(_utf8(raw)).hexdigest()[:16]
    if raw != "-" and _CALLER_TOKEN.fullmatch(raw):
        return raw
    return "h:" + caller_digest(raw)


def caller_suffix(client_id, session_id, request_id, *, hashed: bool = False) -> str:
    """The only constructor of an MCP audit caller suffix. Pass a string, or None for an absent value (the SDK's
    `Context.request_id` is already a string). Never raises for a string, including lone surrogates, so an unusual
    request id cannot make a tool call fail."""
    return (f"client={_caller_field(client_id, hashed)} session={_caller_field(session_id, hashed)} "
            f"rpc={_caller_field(request_id, hashed)}")


def _checked_caller(caller) -> str:
    """Last line of defence at the store boundary: a suffix that was not built by caller_suffix is refused, and the
    refusal never echoes it."""
    if type(caller) is not str or not CALLER_PATTERN.fullmatch(caller):
        raise ValueError("Invalid audit caller")
    return caller


# ---- Legacy MCP tool-call arguments (issue #27) --------------------------------------------------------------------
# FORWARD-ONLY. Rows written before issue #27 hold `<tool> <argument JSON, up to 500 chars> <caller>`: the second token
# starts with "{". They are never rewritten, and their JSON is caller text. From issue #27 on, a `tool_call` row for one
# of the 10 legacy tools is, outside reviewer mode:
#   "<tool> <name>=<value>[ <name>=<value>] client=… session=… rpc=…"
# The names are TOOL_CALL_ARGUMENTS[tool], in that order. Each <value> is exactly one of:
#   the value itself, if it fullmatches ARGUMENT_GRAMMARS[name], so `incident_id=INC-1042` stays readable;
#   "h:<16 hex>.<n>" for any other string: argument_digest(value) and its length in code points, capped at 99999.
# No grammar admits ":" or a space, so a stored value is unambiguous and cannot forge another field or the suffix.
# The digest is unkeyed SHA-256 with its own domain: a correlation handle, NOT confidentiality. Anyone holding the
# table can confirm a guessed value (a short word, an email address); only a high-entropy value is not recoverable.
# Reviewer mode keeps `<tool> <caller>` (no arguments). In both modes the store refuses an unknown tool, a missing or
# extra argument name, or a non-string value with one fixed ValueError, before anything is written.
TOOL_CALL_ARGUMENTS = {
    "get_incident": ("incident_id",),
    "get_service_metrics": ("service_id",),
    "get_recent_logs": ("service_id",),
    "get_deployment_history": ("service_id",),
    "propose_rollback": ("incident_id", "target_release"),
    "get_rollback_proposals": ("incident_id",),
    "execute_approved_rollback": ("proposal_id",),
    "verify_service_health": ("service_id",),
    "assess_remediation": ("incident_id", "target_release"),
    "record_no_action": ("decision", "incident_id"),
}
ARGUMENT_GRAMMARS = {  # [0-9], never \d: \d also matches non-ASCII digits
    "incident_id": re.compile(r"INC-[0-9]{1,8}|INC-R-[0-9A-F]{8}"),
    "service_id": re.compile(r"checkout-api"),
    "target_release": re.compile(r"v[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}"),
    "proposal_id": re.compile(r"prop-[0-9a-f]{10}"),
    "decision": re.compile(r"needs_more_evidence|no_action"),
}
_ARGUMENT_DOMAIN = b"cloudpilot.audit.argument.v1\x00"
_MAX_RECORDED_LENGTH = 99_999


def argument_digest(raw: str) -> str:
    """16 hex characters identifying a raw argument value: caller_digest's recipe with its own domain, so an argument
    and a request id never share a handle. An operator who already holds the value recomputes it to find the row."""
    return hashlib.sha256(_ARGUMENT_DOMAIN + _utf8(raw)).hexdigest()[:16]


def audit_argument(name: str, value: str) -> str:
    if ARGUMENT_GRAMMARS[name].fullmatch(value):
        return value
    return f"h:{argument_digest(value)}.{min(len(value), _MAX_RECORDED_LENGTH)}"


def record_tool_call(actor: str, tool: str, arguments: dict, caller: str = NO_CALLER):
    """Server-side evidence that a tool was really invoked, independent of any agent trace.
    `caller` correlates the row with the OAuth client and MCP session; it must never contain credentials.
    Arguments are encoded, never stored raw (issue #27); anything outside the contract above is refused, not stored."""
    caller = _checked_caller(caller)
    names = TOOL_CALL_ARGUMENTS.get(tool) if type(tool) is str else None
    if (names is None or type(arguments) is not dict or set(arguments) != set(names)
            or not all(type(arguments[name]) is str for name in names)):
        raise ValueError("Invalid tool call audit fields")
    encoded = " ".join(f"{name}={audit_argument(name, arguments[name])}" for name in names)
    initialize()
    with conn(write=True) as db:
        active = db.execute("SELECT id FROM agent_runs WHERE status='running' ORDER BY id DESC LIMIT 1").fetchone()
        # Reviewer audit records only the tool, caller digest and run; state-changing tools have separate policy events.
        detail = f"{tool} {caller}" if reviewer_session.enabled() else f"{tool} {encoded} {caller}"
        _audit(db, actor, "tool_call", detail,
               principal=caller, run_id=active["id"] if active else None)


_SEARCH_AUDIT = (
    ("query_chars", lambda v: type(v) is int and 0 <= v <= 501),
    ("query_ref", lambda v: type(v) is str and re.fullmatch(r"[0-9a-f]{16}|-", v) is not None),
    ("category", lambda v: type(v) is str and re.fullmatch(r"[a-z][a-z-]{0,39}|-", v) is not None),
    ("k", lambda v: v == "-" or (type(v) is int and 1 <= v <= 5)),
    ("status", lambda v: v in ("reference_found", "conflicting_guidance", "no_relevant_document", "invalid_request",
                               "retrieval_failed")),
    ("grounding", lambda v: v in ("accepted", "rejected", "not_attempted")),
    ("citations", lambda v: type(v) is int and 0 <= v <= 5),
    ("error", lambda v: v in ("-", "invalid_query", "invalid_category", "invalid_k", "invalid_filter",
                              "retrieval_failed", "grounding_rejected", "service_unavailable")),
)


def record_runbook_search(actor: str, fields: dict, caller: str = NO_CALLER, *,
                          ledger: RetrievalRecord | None = None, authority=None) -> int:
    """The `search_runbooks` audit row. Unlike record_tool_call it never stores arguments: only fixed, validated
    metadata (no query text, no document text, no citations). Anything outside the allowlist is refused, not stored.

    With the citation ledger enabled (Phase 2.2), `ledger` is required and validated, and the audit row, its
    `runbook_retrievals` row and every `runbook_retrieval_citations` row are written in this one transaction: any
    failure rolls all of them back. With the ledger disabled, passing `ledger` is refused and nothing else changes."""
    enabled = ledger_enabled()
    if set(fields) != {name for name, _ in _SEARCH_AUDIT} or not all(check(fields[name]) for name, check in _SEARCH_AUDIT):
        raise ValueError("Invalid runbook search audit fields")
    caller = _checked_caller(caller)
    if not enabled and (ledger is not None or authority is not None):
        raise ValueError("The citation ledger is disabled")
    if enabled:
        ledger = _validate_retrieval(ledger, fields, caller, authority)
    detail = "search_runbooks " + " ".join(f"{name}={fields[name]}" for name, _ in _SEARCH_AUDIT) + f" {caller}"
    initialize()
    with conn(write=True) as db:
        active = db.execute("SELECT id FROM agent_runs WHERE status='running' ORDER BY id DESC LIMIT 1").fetchone()
        audit_id = _audit(db, actor, "tool_call", detail, principal=caller, run_id=active["id"] if active else None)
        if enabled:
            _insert_retrieval(db, audit_id, ledger)
        return audit_id


# ---- Citation provenance snapshot (Phase 2.2 milestone 3) ---------------------------------------------------------
# An offline, read-only view of the ledger for one authenticated MCP session inside a bounded audit-id range. It never
# goes through initialize() or conn(): those create the database, tables and seed rows. The reader opens SQLite in
# read-only mode with query_only, so it cannot create a file, a table or a row. Anything it cannot prove complete and
# unambiguous comes back incomplete, with a fixed reason; it never guesses. A session is not a Cominty run.
_PROVENANCE_TABLES = ("audit", "runbook_retrievals", "runbook_retrieval_citations")
_SCOPE_CLIENT = re.compile(rf"h:[0-9a-f]{{16}}|{_CALLER_VERBATIM}")
_SEARCH_DETAIL_PREFIX = "search_runbooks "


@dataclass(frozen=True)
class ProvenanceScope:
    """Chosen by an offline evaluator or operator, never taken from agent output. One OAuth client reference (as the
    ledger stores it), one full-session digest ("h:" + 16 hex; a client-only or session-less scope does not exist),
    and an inclusive, positive audit-id range."""
    client_ref: str
    session_ref: str
    min_audit_id: int
    max_audit_id: int

    def __post_init__(self):
        if (type(self.client_ref) is not str or self.client_ref == "-" or not _SCOPE_CLIENT.fullmatch(self.client_ref)
                or type(self.session_ref) is not str or not _SESSION_REF.fullmatch(self.session_ref)
                or type(self.min_audit_id) is not int or type(self.max_audit_id) is not int
                or not 1 <= self.min_audit_id <= self.max_audit_id):
            raise ValueError("Invalid provenance scope")


@dataclass(frozen=True)
class ScopeSnapshot:
    """What the ledger proves for a scope. `complete` is True only when every check in load_provenance_scope passed;
    otherwise `reason` names the first failed check and every other field is empty."""
    complete: bool
    reason: str
    fingerprint: str | None = None
    in_scope: tuple[tuple[str, tuple[int, ...]], ...] = ()  # (citation, audit ids) returned in the scope session
    out_of_scope: frozenset[str] = frozenset()              # same corpus, other clients or sessions, in range
    other_fingerprint: frozenset[str] = frozenset()          # returned in range under another corpus fingerprint
    retrievals: int = 0                                      # retrievals in the scope session


def _incomplete(reason: str) -> ScopeSnapshot:
    return ScopeSnapshot(complete=False, reason=reason)


def _provenance_connection(path) -> sqlite3.Connection:
    """mode=ro never creates the file and never writes; query_only refuses any write on this connection."""
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    db.execute("PRAGMA query_only=ON")
    return db


def load_provenance_scope(scope: ProvenanceScope, path=None) -> ScopeSnapshot:
    """Read-only snapshot of the ledger for `scope`. `path` defaults to an explicitly configured CLOUDPILOT_DB_PATH; the
    implicit default database is never opened. Never writes, never creates, never backfills."""
    if type(scope) is not ProvenanceScope:
        raise ValueError("Invalid provenance scope")
    if path is None:
        configured = os.environ.get("CLOUDPILOT_DB_PATH", "")
        if not configured.strip():
            return _incomplete("database_unavailable")
        path = configured
    try:
        db = _provenance_connection(path)
    except (sqlite3.Error, OSError, ValueError):
        return _incomplete("database_unavailable")
    try:
        return _scope_snapshot(db, scope)
    except sqlite3.Error:
        return _incomplete("database_unavailable")
    finally:
        db.close()


def _scope_snapshot(db: sqlite3.Connection, scope: ProvenanceScope) -> ScopeSnapshot:
    low, high = scope.min_audit_id, scope.max_audit_id
    present = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?,?)", _PROVENANCE_TABLES)}
    if present != set(_PROVENANCE_TABLES):
        return _incomplete("ledger_missing")
    # Every executed search in the range must have its retrieval row: a legacy row, or one written while the ledger
    # was disabled, means the history is not complete, so absence would prove nothing.
    if db.execute("SELECT 1 FROM audit a WHERE a.id BETWEEN ? AND ? AND a.action='tool_call' "
                  "AND substr(a.detail, 1, ?) = ? AND NOT EXISTS "
                  "(SELECT 1 FROM runbook_retrievals r WHERE r.audit_id = a.id) LIMIT 1",
                  (low, high, len(_SEARCH_DETAIL_PREFIX), _SEARCH_DETAIL_PREFIX)).fetchone():
        return _incomplete("ledger_gap")
    if db.execute("SELECT 1 FROM runbook_retrievals r WHERE r.audit_id BETWEEN ? AND ? AND r.citation_count != "
                  "(SELECT count(*) FROM runbook_retrieval_citations c WHERE c.audit_id = r.audit_id) LIMIT 1",
                  (low, high)).fetchone():
        return _incomplete("ledger_inconsistent")
    rows = db.execute("SELECT audit_id, index_fingerprint, client_ref, session_ref, attribution FROM runbook_retrievals "
                      "WHERE audit_id BETWEEN ? AND ? ORDER BY audit_id", (low, high)).fetchall()
    # The same client searching without a validated session (single-request protocol), or the scope's session digest
    # appearing under another client, makes it impossible to tell what this session saw.
    if any((client == scope.client_ref and attribution != "authenticated_session")
           or (session == scope.session_ref and client != scope.client_ref)
           for _, _, client, session, attribution in rows):
        return _incomplete("ambiguous_attribution")
    mine = [(audit_id, fingerprint) for audit_id, fingerprint, client, session, _ in rows
            if client == scope.client_ref and session == scope.session_ref]
    if not mine:
        return _incomplete("empty_scope")
    fingerprints = {fingerprint for _, fingerprint in mine if fingerprint is not None}
    if not fingerprints:
        return _incomplete("no_fingerprint")
    if len(fingerprints) > 1:
        return _incomplete("multiple_fingerprints")
    fingerprint = fingerprints.pop()
    mine_ids = {audit_id for audit_id, _ in mine}
    in_scope: dict[str, list[int]] = {}
    out_of_scope, other_fingerprint = set(), set()
    for audit_id, citation, row_fingerprint in db.execute(
            "SELECT c.audit_id, c.citation, r.index_fingerprint FROM runbook_retrieval_citations c "
            "JOIN runbook_retrievals r ON r.audit_id = c.audit_id WHERE c.audit_id BETWEEN ? AND ? "
            "ORDER BY c.audit_id, c.position", (low, high)):
        if audit_id in mine_ids:
            in_scope.setdefault(citation, []).append(audit_id)
        elif row_fingerprint == fingerprint:
            out_of_scope.add(citation)
        else:
            other_fingerprint.add(citation)
    return ScopeSnapshot(complete=True, reason="complete", fingerprint=fingerprint,
                         in_scope=tuple(sorted((citation, tuple(ids)) for citation, ids in in_scope.items())),
                         out_of_scope=frozenset(out_of_scope), other_fingerprint=frozenset(other_fingerprint),
                         retrievals=len(mine))


# ---- Rejected MCP tool calls (issue #23) ---------------------------------------------------------------------------
# A call refused before the tool body runs leaves one `tool_call_rejected` row built only from server-side names:
#   "<tool|-> reason=<reason> fields=<declared argument names|-> client=… session=… rpc=…"
# The tool is "-" for an unknown tool (its requested name is caller text and is never stored), and `fields` lists only
# declared argument names for invalid_arguments. Argument values and unexpected argument names are never stored.
# forbidden_tool (Phase 7C A1): a registered tool outside the caller's profile (app/tool_access.py). The row names the
# server-side tool; the caller itself only ever sees "Unknown tool", exactly as for a tool that does not exist.
_REJECTION_REASONS = ("unknown_tool", "unexpected_arguments", "invalid_arguments", "forbidden_tool")
_SERVER_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


def record_tool_rejection(actor: str, tool: str | None, reason: str, fields=(), caller: str = NO_CALLER) -> int:
    """Audit an MCP tool call that was refused before dispatch. Anything outside the allowlist is refused, not stored."""
    valid_tool = tool is None if reason == "unknown_tool" else type(tool) is str and _SERVER_NAME.fullmatch(tool)
    valid_fields = type(fields) is tuple and len(fields) <= 16 and all(
        type(name) is str and _SERVER_NAME.fullmatch(name) for name in fields)
    if reason not in _REJECTION_REASONS or not valid_tool or not valid_fields or (
            fields and reason != "invalid_arguments"):
        raise ValueError("Invalid tool rejection audit fields")
    caller = _checked_caller(caller)
    detail = f"{tool or '-'} reason={reason} fields={','.join(fields) or '-'} {caller}"
    initialize()
    with conn(write=True) as db:
        return _audit(db, actor, "tool_call_rejected", detail, principal=caller)


def reviewer_session_info(reviewer_id: str) -> dict:
    session = reviewer_session.assert_active()
    with conn() as db:
        grants = [r["kind"] for r in db.execute(
            "SELECT kind FROM run_grants WHERE session_id=? AND reviewer_id=? AND consumed_at IS NULL AND expires_at>?",
            (session["id"], reviewer_id, now()))]
    return {**session, "grants": grants}


@telemetry.observed("reviewer.grant.issue", lambda result: {"kind": result["kind"], "outcome": "granted"})
def issue_run_grant(kind: str, reviewer_id: str, lifetime_minutes: int = 10) -> dict:
    """Called only by the local owner CLI; a grant authorizes one message, not an amount of money."""
    if not reviewer_session.enabled() or kind not in ("investigate", "continue") or not 1 <= lifetime_minutes <= 60:
        raise ValueError("Invalid reviewer grant")
    session = reviewer_session.assert_active()
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=lifetime_minutes)).isoformat()
    with conn(write=True) as db:
        latest = db.execute("SELECT thread_id,status FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
        active_incident = db.execute("SELECT status FROM incidents WHERE id=?", (session["incident_id"],)).fetchone()
        if not active_incident or active_incident["status"] != "open":
            raise ValueError("The reviewer incident is no longer open")
        if latest and latest["status"] in ("running", "interrupted"):
            raise ValueError("Resolve the latest Cominty run before issuing a grant")
        if kind == "investigate" and latest:
            raise ValueError("This session already has an investigation; use its thread")
        if kind == "continue" and (not latest or not latest["thread_id"] or latest["status"] != "success"):
            raise ValueError("A successful known investigation is required for continuation")
        existing = db.execute("SELECT 1 FROM run_grants WHERE session_id=? AND consumed_at IS NULL AND expires_at>?",
                              (session["id"], now())).fetchone()
        if existing:
            raise ValueError("An active grant already exists")
        grant_id = "grant-" + uuid.uuid4().hex
        db.execute("INSERT INTO run_grants (id,session_id,incident_id,reviewer_id,kind,expires_at) VALUES (?,?,?,?,?,?)",
                   (grant_id, session["id"], session["incident_id"], reviewer_id, kind, expiry))
        _audit(db, "owner", "run_grant_issued", f"{kind} for {session['incident_id']}", principal="owner")
    return {"id": grant_id, "kind": kind, "expires_at": expiry}


def close_reviewer_session() -> None:
    """Revoke application access without deleting the evidence or OAuth records."""
    session = reviewer_session.assert_active(allow_expired=True)
    with conn(write=True, allow_expired=True) as db:
        latest = db.execute("SELECT status FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest and latest["status"] in ("running", "interrupted"):
            raise ValueError("Reconcile the unresolved Cominty run before closing")
        db.execute("UPDATE reviewer_sessions SET closed_at=? WHERE id=? AND closed_at IS NULL", (now(), session["id"]))
        _audit(db, "owner", "reviewer_session_closed", session["id"], principal="owner")


@telemetry.observed("sqlite.agent_run.record", lambda result: {"run_id": result["id"], "outcome": "ok"})
def record_agent_run(thread_id: str | None, kind: str, status: str, summary: str = "",
                     trace: list | None = None, error: str | None = None, message_id: str | None = None,
                     outcome: str | None = None, cost: dict | None = None, questions: list | None = None,
                     run_id: int | None = None) -> dict:
    """`status` is how the Cominty run ended (running, success, failed, interrupted); `outcome` is what the sandbox
    state shows afterwards (see run_outcome). They are recorded separately so neither stands in for the other.
    With `run_id`, the row saved as "running" when Cominty accepted the message is finalized in place."""
    if not reviewer_session.enabled():
        initialize()
    elif run_id is None:
        raise ValueError("Reviewer runs require a reserved grant")
    values = (thread_id, kind, status, summary, json.dumps(trace or []), error, message_id, outcome,
              None if cost is None else json.dumps(cost), json.dumps(questions or []))
    with conn(write=True, allow_expired=reviewer_session.enabled()) as db:
        if run_id is None:
            run_id = db.execute(
                "INSERT INTO agent_runs (thread_id,kind,status,summary,trace,error,message_id,outcome,cost,questions,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)", values + (now(),)).lastrowid
        else:
            updated = db.execute("UPDATE agent_runs SET thread_id=?,kind=?,status=?,summary=?,trace=?,error=?,message_id=?,outcome=?,"
                                 "cost=?,questions=? WHERE id=?", values + (run_id,))
            if updated.rowcount != 1:
                raise ValueError("Reserved run not found")
        _audit(db, "backend", f"agent_run_{status}",
               f"{kind} thread={thread_id or '-'} message={message_id or '-'} outcome={outcome or '-'}",
               run_id=run_id)
        return {"id": run_id}


@telemetry.observed("reviewer.run.reserve", lambda result: {"run_id": result, "outcome": "granted" if result else "conflict"})
def reserve_agent_run(thread_id: str | None, kind: str, incident_id: str = "INC-1042") -> int | None:
    """Claim the next paid run across backend workers before contacting Cominty.

    A crash leaves a running row, deliberately blocking another paid request until the remote state is checked.
    A completed run awaiting a decision or more investigation must continue its existing thread.
    """
    initialize()
    with conn(write=True) as db:
        session = reviewer_session.assert_active() if reviewer_session.enabled() else None
        reviewer_id = os.getenv("CLOUDPILOT_REVIEWER_ID", "reviewer") if session else None
        if session and incident_id != session["incident_id"]:
            return None
        if session:
            active_incident = db.execute("SELECT status FROM incidents WHERE id=?", (incident_id,)).fetchone()
            if not active_incident or active_incident["status"] != "open":
                return None
        latest = db.execute("SELECT thread_id,status,outcome,created_at FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest and latest["status"] in ("running", "interrupted"):
            return None
        if session and ((kind == "investigate" and latest) or
                        (kind == "continue" and (not latest or latest["status"] != "success" or
                                                 latest["thread_id"] != thread_id))):
            return None
        if kind == "investigate" and latest and latest["status"] == "success" and latest["thread_id"]:
            if latest["outcome"] in ("proposal_pending", "incomplete", "needs_more_evidence", "no_action"):
                return None
            decision = db.execute(
                "SELECT 1 FROM proposals WHERE incident_id=? AND created_by='mcp-agent' "
                "AND status IN ('approved','rejected') AND updated_at > ? LIMIT 1",
                (incident_id, latest["created_at"])).fetchone()
            if decision:
                return None
        grant = None
        if session:
            grant = db.execute(
                "SELECT id FROM run_grants WHERE session_id=? AND incident_id=? AND reviewer_id=? AND kind=? "
                "AND consumed_at IS NULL AND expires_at>? ORDER BY expires_at LIMIT 1",
                (session["id"], incident_id, reviewer_id, kind, now())).fetchone()
            if not grant:
                return None
        if session:
            run_id = db.execute(
                "INSERT INTO agent_runs (thread_id,kind,status,created_at,session_id,incident_id,reviewer_id,grant_id) "
                "VALUES (?,?,'running',?,?,?,?,?)",
                (thread_id, kind, now(), session["id"], incident_id, reviewer_id, grant["id"])).lastrowid
        else:
            run_id = db.execute("INSERT INTO agent_runs (thread_id,kind,status,created_at) VALUES (?,?,'running',?)",
                                (thread_id, kind, now())).lastrowid
        if grant:
            db.execute("UPDATE run_grants SET consumed_at=?,run_id=? WHERE id=? AND consumed_at IS NULL",
                       (now(), run_id, grant["id"]))
            _audit(db, "reviewer", "run_grant_consumed", f"{kind} run={run_id}", principal=reviewer_id, run_id=run_id)
        return run_id


def _run_row(row) -> dict | None:
    if not row:
        return None
    run = dict(row)
    run["trace"] = json.loads(run["trace"])
    for column in ("cost", "questions"):  # NULL for rows recorded before these columns existed
        run[column] = None if run[column] is None else json.loads(run[column])
    return run


def latest_agent_run() -> dict | None:
    return _run_row(_one("SELECT * FROM agent_runs ORDER BY id DESC LIMIT 1"))


def all_agent_runs() -> list[dict]:
    initialize()
    with conn() as db:
        return [_run_row(row) for row in db.execute("SELECT * FROM agent_runs ORDER BY id")]


def known_thread(thread_id: str) -> bool:
    if reviewer_session.enabled():
        session = reviewer_session.assert_active()
        return _one("SELECT 1 AS ok FROM agent_runs WHERE thread_id=? AND session_id=? LIMIT 1",
                    (thread_id, session["id"])) is not None
    return _one("SELECT 1 AS ok FROM agent_runs WHERE thread_id=? LIMIT 1", (thread_id,)) is not None


def rejection_to_handle(thread_id: str, incident_id: str = "INC-1042") -> str | None:
    """Identify a human rejection made since this thread's previous run began.

    Called before saving the next run. Once that continuation is saved, the same decision cannot be
    credited to another continuation on the thread. The single-incident demo has no proposal/thread foreign key.
    """
    initialize()
    with conn() as db:
        previous = db.execute("SELECT created_at FROM agent_runs WHERE thread_id=? ORDER BY id DESC LIMIT 1",
                              (thread_id,)).fetchone()
        if not previous:
            return None
        rejected = db.execute(
            "SELECT id FROM proposals WHERE incident_id=? AND created_by='mcp-agent' AND status='rejected' "
            "AND updated_at > ? ORDER BY updated_at DESC LIMIT 1", (incident_id, previous["created_at"])).fetchone()
        return rejected["id"] if rejected else None


def run_outcome(kind: str, since: str, asked_questions: bool, incident_id: str = "INC-1042",
                rejected_proposal_id: str | None = None) -> str:
    """What the sandbox shows after an agent run that started at `since`, independent of the agent's text and of
    Cominty's status. Only changes made during the run are credited to it:
    rollback_executed  a proposal executed during the run, its release active, service healthy at or under baseline,
                       incident resolved
    proposal_pending   a proposal created through MCP during the run awaits a human decision
    needs_input        none of the above, and the agent ended its turn with clarifying questions
    rejected_no_action (continuation only) a rejection was waiting when this run began, no agent proposal is still
                       pending, and nothing was approved or rolled back
    incomplete         none of the above (e.g. the step cap ended the run, or an approved rollback was not executed)"""
    if not reviewer_session.enabled():
        initialize()
    with conn(allow_expired=reviewer_session.enabled()) as db:
        incident = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
        if not incident:
            return "incomplete"
        service = db.execute("SELECT * FROM service WHERE id=?", (incident["service_id"],)).fetchone()
        proposals = [dict(p) for p in db.execute(
            "SELECT id,status,target_release,created_by,created_at,updated_at FROM proposals WHERE incident_id=? "
            "ORDER BY updated_at DESC", (incident_id,))]
        decisions = [dict(d) for d in db.execute(
            "SELECT decision,created_at FROM investigation_decisions WHERE incident_id=? AND created_by='mcp-agent' "
            "AND created_at>=? ORDER BY id DESC", (incident_id, since))]
    executed = [p["target_release"] for p in proposals if p["status"] == "executed" and p["updated_at"] >= since]
    if (executed and service["release"] in executed and service["status"] == "healthy" and incident["status"] == "resolved"
            and service["error_rate"] <= baseline()["error_rate_pct"] and service["p95_ms"] <= baseline()["p95_latency_ms"]):
        return "rollback_executed"
    agent_pending = [p for p in proposals if p["status"] == "pending" and p["created_by"] == "mcp-agent"]
    if any(p["created_at"] >= since for p in agent_pending):
        return "proposal_pending"
    if decisions:
        return decisions[0]["decision"]
    if asked_questions:
        return "needs_input"
    decided = [p["status"] for p in proposals if p["status"] != "pending"]
    if (kind == "continue" and rejected_proposal_id and any(p["id"] == rejected_proposal_id and p["status"] == "rejected"
           for p in proposals) and not agent_pending and not {"approved", "executed"} & set(decided)):
        return "rejected_no_action"
    return "incomplete"


@telemetry.observed("sqlite.proposal.create", lambda result: {"outcome": result.get("status", "error"),
                    "proposal_ref": telemetry.ref(result.get("id"))})
def propose_rollback(incident_id: str, target_release: str, reason: str, actor: str = "mcp-agent") -> dict:
    if reviewer_session.enabled() and incident_id != reviewer_session.assert_active()["incident_id"]:
        return {"error": "incident outside reviewer session"}
    initialize()
    if not reason.strip() or len(reason) > 2000:
        return {"error": "reason must be 1-2000 characters"}
    with conn(write=True) as db:
        incident = db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
        if not incident or incident["status"] != "open":
            return {"error": "open incident not found"}
        dep = db.execute("SELECT * FROM deployments WHERE service_id=? AND version=? AND is_stable=1", (incident["service_id"], target_release)).fetchone()
        if not dep:
            return {"error": "target release is not a known stable deployment"}
        current = db.execute("SELECT release FROM service WHERE id=?", (incident["service_id"],)).fetchone()
        if not current:
            return {"error": "service not found"}
        if current["release"] == target_release:
            return {"error": "target is already active"}
        assessment = assess_rollback(db, incident_id, target_release, baseline())
        if assessment["status"] != "supported":
            return {"error": assessment["reason"], "decision": assessment["status"],
                    "evidence_refs": assessment["evidence_refs"], "missing_evidence": assessment["missing_evidence"]}
        existing = db.execute("SELECT * FROM proposals WHERE incident_id=? AND target_release=? AND status IN ('pending','approved') ORDER BY created_at DESC LIMIT 1", (incident_id,target_release)).fetchone()
        if existing:
            return dict(existing)  # idempotent proposal
        pid = "prop-" + uuid.uuid4().hex[:10]
        ts = now()
        db.execute("INSERT INTO proposals (id,incident_id,target_release,reason,status,created_at,updated_at,created_by,evidence_refs) VALUES (?,?,?,?,?,?,?,?,?)",
                   (pid,incident_id,target_release,reason,"pending",ts,ts,actor,json.dumps(assessment["evidence_refs"])))
        _audit(db,actor,"proposal_created",f"{pid} target={target_release}")
        return {"id":pid,"incident_id":incident_id,"target_release":target_release,"reason":reason,"status":"pending",
                "decision":"human_approval_required","evidence_refs":assessment["evidence_refs"],
                "created_at":ts,"updated_at":ts,"created_by":actor}


@telemetry.observed("reviewer.proposal.decide", lambda result: {"decision": result.get("status"),
                    "proposal_ref": telemetry.ref(result.get("id")),
                    "outcome": "error" if "error" in result else "ok"})
def decide_proposal(proposal_id: str, approve: bool, reviewer_id: str | None = None) -> dict:
    """ONLY call from authenticated human-facing route (never expose as an MCP tool)."""
    initialize()
    if reviewer_session.enabled() and not reviewer_id:
        return {"error": "authenticated human reviewer required"}
    with conn(write=True) as db:
        if approve:
            latest = db.execute("SELECT status FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
            if latest and latest["status"] in ("running", "interrupted"):
                return {"error": "Agent execution is unresolved. Verify its remote status before approving rollback."}
        row = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            return {"error":"proposal not found"}
        if reviewer_session.enabled() and row["incident_id"] != reviewer_session.assert_active()["incident_id"]:
            return {"error": "proposal outside reviewer session"}
        if row["status"] != "pending":
            return {"error": "proposal is not pending"}
        if approve:
            assessment = assess_rollback(db, row["incident_id"], row["target_release"], baseline())
            if assessment["status"] != "supported":
                return {"error": assessment["reason"], "decision": assessment["status"]}
        status = "approved" if approve else "rejected"
        db.execute("UPDATE proposals SET status=?,updated_at=? WHERE id=?",(status,now(),proposal_id))
        _audit(db,"human-reviewer", "proposal_"+status,proposal_id, principal=reviewer_id)
        return {"id":proposal_id,"status":status}


@telemetry.observed("sqlite.rollback.execute", lambda result: {"outcome": result.get("status", "error"),
                    "proposal_ref": telemetry.ref(result.get("id"))})
def execute_approved_rollback(proposal_id: str, actor: str = "mcp-agent") -> dict:
    """Only a pre-approved proposal can change the simulated environment."""
    initialize()
    with conn(write=True) as db:
        prop = db.execute("SELECT * FROM proposals WHERE id=?",(proposal_id,)).fetchone()
        if not prop:
            return {"error":"proposal not found"}
        if reviewer_session.enabled() and prop["incident_id"] != reviewer_session.assert_active()["incident_id"]:
            return {"error": "proposal outside reviewer session"}
        if prop["status"] == "executed":
            return {"id":proposal_id,"status":"already_executed"}
        if prop["status"] != "approved":
            return {"error":"approval required"}
        approvals = db.execute(
            "SELECT at,actor FROM audit WHERE action='proposal_approved' AND detail=?",
            (proposal_id,)).fetchall()
        if len(approvals) != 1 or approvals[0]["actor"] != "human-reviewer":
            return {"error":"one recorded human approval required"}
        try:
            approval_at = datetime.fromisoformat(approvals[0]["at"])
            created_at = datetime.fromisoformat(prop["created_at"])
            ordered = (approval_at.tzinfo is not None and created_at.tzinfo is not None and
                       created_at <= approval_at <= datetime.now(timezone.utc))
        except (TypeError, ValueError):
            ordered = False
        if not ordered:
            return {"error":"human approval timestamp is invalid or out of order"}
        incident = db.execute("SELECT * FROM incidents WHERE id=?",(prop["incident_id"],)).fetchone()
        if not incident or incident["status"] != "open":
            return {"error":"incident is not open"}
        target = db.execute(
            "SELECT 1 FROM deployments WHERE service_id=? AND version=? AND is_stable=1",
            (incident["service_id"], prop["target_release"])).fetchone()
        service = db.execute("SELECT release FROM service WHERE id=?", (incident["service_id"],)).fetchone()
        if not target or not service or service["release"] == prop["target_release"]:
            return {"error":"rollback target is no longer eligible"}
        assessment = assess_rollback(db, prop["incident_id"], prop["target_release"], baseline())
        if assessment["status"] != "supported":
            return {"error": assessment["reason"], "decision": assessment["status"]}
        # State transition + approval consumption are atomic in this SQLite transaction.
        db.execute("UPDATE service SET release=?,status='healthy',error_rate=?,p95_ms=? WHERE id=?",
                   (prop["target_release"],baseline()["error_rate_pct"],baseline()["p95_latency_ms"],incident["service_id"]))
        db.execute("UPDATE incidents SET status='resolved' WHERE id=?",(prop["incident_id"],))
        db.execute("UPDATE proposals SET status='executed',updated_at=? WHERE id=?",(now(),proposal_id))
        _audit(db,actor,"rollback_executed",f"{proposal_id} -> {prop['target_release']}")
        return {"id":proposal_id,"status":"executed","decision":"execution_permitted",
                "evidence_refs":assessment["evidence_refs"],"release":prop["target_release"],"health":"healthy"}


def reset_sandbox():
    """Authenticated demo-only reset. Don't expose on a public unauthenticated instance."""
    if reviewer_session.enabled():
        return {"error": "reviewer sessions cannot be reset"}
    initialize()
    with conn(write=True) as db:
        latest = db.execute("SELECT status FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest and latest["status"] in ("running", "interrupted"):
            return {"error": "Agent execution is unresolved. Verify its remote status before resetting the sandbox."}
        # Ledger rows reference audit rows and foreign keys are enforced, so they go first: whenever the tables exist,
        # whatever the flag says now (a database used with the ledger keeps its tables after the flag is removed).
        present = {row["name"] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?)", LEDGER_TABLES)}
        for table in LEDGER_TABLES:
            if table in present:
                db.execute(f"DELETE FROM {table}")
        for table in ("agent_runs","investigation_decisions","audit","proposals","logs","deployments","incidents","service"):
            db.execute(f"DELETE FROM {table}")
        _seed(db)
    return {"status":"reset"}
