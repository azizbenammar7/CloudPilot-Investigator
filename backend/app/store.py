"""Small deterministic incident sandbox: NOT a real production cloud."""
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .action_policy import assess_rollback


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Checkout health in the 24 h before v2.4.1: what an approved rollback restores and what recovery is
# verified against. p95 sits in the 420-700 ms band of slow provider authorizations plus app overhead.
BASELINE = {"error_rate_pct": 0.3, "p95_latency_ms": 720}


def db_path() -> Path:
    return Path(os.environ.get("CLOUDPILOT_DB_PATH", "cloudpilot.db"))


@contextmanager
def conn(write: bool = False):
    """write=True takes SQLite's write lock up front (BEGIN IMMEDIATE), so a
    check-then-update sequence cannot interleave with another writer."""
    path = db_path()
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
        existing = db.execute("SELECT count(*) FROM service").fetchone()[0]
        if not existing:
            if scenario == "INC-2043":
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


def _audit(db, actor: str, action: str, detail: str):
    db.execute("INSERT INTO audit (at, actor, action, detail) VALUES (?,?,?,?)", (now(), actor, action, detail))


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
            "baseline_error_rate_pct": BASELINE["error_rate_pct"], "baseline_p95_latency_ms": BASELINE["p95_latency_ms"]}


def get_logs(service_id="checkout-api"):
    return _many("SELECT at,severity,message FROM logs WHERE service_id=? ORDER BY id DESC LIMIT 20", (service_id,))


def get_deployments(service_id="checkout-api"):
    return _many("SELECT version,deployed_at,change_description,is_stable FROM deployments WHERE service_id=? ORDER BY deployed_at DESC", (service_id,))


def get_proposals(incident_id="INC-1042"):
    return _many("SELECT * FROM proposals WHERE incident_id=? ORDER BY created_at DESC", (incident_id,))


def get_action_assessment(incident_id: str, target_release: str) -> dict:
    initialize()
    with conn() as db:
        return assess_rollback(db, incident_id, target_release, BASELINE)


def record_no_action(incident_id: str, decision: str, reason: str, actor: str = "mcp-agent") -> dict:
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
        assessment = assess_rollback(db, incident_id, candidate, BASELINE)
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


def record_tool_call(actor: str, tool: str, arguments: dict, caller: str = "client=- session=- rpc=-"):
    """Server-side evidence that a tool was really invoked, independent of any agent trace.
    `caller` correlates the row with the OAuth client and MCP session; it must never contain credentials."""
    initialize()
    with conn(write=True) as db:
        _audit(db, actor, "tool_call", f"{tool} {json.dumps(arguments, sort_keys=True)[:500]} {caller}")


def record_agent_run(thread_id: str | None, kind: str, status: str, summary: str = "",
                     trace: list | None = None, error: str | None = None, message_id: str | None = None,
                     outcome: str | None = None, cost: dict | None = None, questions: list | None = None,
                     run_id: int | None = None) -> dict:
    """`status` is how the Cominty run ended (running, success, failed, interrupted); `outcome` is what the sandbox
    state shows afterwards (see run_outcome). They are recorded separately so neither stands in for the other.
    With `run_id`, the row saved as "running" when Cominty accepted the message is finalized in place."""
    initialize()
    values = (thread_id, kind, status, summary, json.dumps(trace or []), error, message_id, outcome,
              None if cost is None else json.dumps(cost), json.dumps(questions or []))
    with conn(write=True) as db:
        if run_id is None:
            run_id = db.execute(
                "INSERT INTO agent_runs (thread_id,kind,status,summary,trace,error,message_id,outcome,cost,questions,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)", values + (now(),)).lastrowid
        else:
            db.execute("UPDATE agent_runs SET thread_id=?,kind=?,status=?,summary=?,trace=?,error=?,message_id=?,outcome=?,"
                       "cost=?,questions=? WHERE id=?", values + (run_id,))
        _audit(db, "backend", f"agent_run_{status}",
               f"{kind} thread={thread_id or '-'} message={message_id or '-'} outcome={outcome or '-'}")
        return {"id": run_id}


def reserve_agent_run(thread_id: str | None, kind: str, incident_id: str = "INC-1042") -> int | None:
    """Claim the next paid run across backend workers before contacting Cominty.

    A crash leaves a running row, deliberately blocking another paid request until the remote state is checked.
    A completed run awaiting a decision or more investigation must continue its existing thread.
    """
    initialize()
    with conn(write=True) as db:
        latest = db.execute("SELECT thread_id,status,outcome,created_at FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest and latest["status"] in ("running", "interrupted"):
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
        return db.execute(
            "INSERT INTO agent_runs (thread_id,kind,status,created_at) VALUES (?,?,'running',?)",
            (thread_id, kind, now())).lastrowid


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
    initialize()
    with conn() as db:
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
            and service["error_rate"] <= BASELINE["error_rate_pct"] and service["p95_ms"] <= BASELINE["p95_latency_ms"]):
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


def propose_rollback(incident_id: str, target_release: str, reason: str, actor: str = "mcp-agent") -> dict:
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
        assessment = assess_rollback(db, incident_id, target_release, BASELINE)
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


def decide_proposal(proposal_id: str, approve: bool) -> dict:
    """ONLY call from authenticated human-facing route (never expose as an MCP tool)."""
    initialize()
    with conn(write=True) as db:
        if approve:
            latest = db.execute("SELECT status FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
            if latest and latest["status"] in ("running", "interrupted"):
                return {"error": "Agent execution is unresolved. Verify its remote status before approving rollback."}
        row = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            return {"error":"proposal not found"}
        if row["status"] != "pending":
            return {"error": "proposal is not pending"}
        if approve:
            assessment = assess_rollback(db, row["incident_id"], row["target_release"], BASELINE)
            if assessment["status"] != "supported":
                return {"error": assessment["reason"], "decision": assessment["status"]}
        status = "approved" if approve else "rejected"
        db.execute("UPDATE proposals SET status=?,updated_at=? WHERE id=?",(status,now(),proposal_id))
        _audit(db,"human-reviewer", "proposal_"+status,proposal_id)
        return {"id":proposal_id,"status":status}


def execute_approved_rollback(proposal_id: str, actor: str = "mcp-agent") -> dict:
    """Only a pre-approved proposal can change the simulated environment."""
    initialize()
    with conn(write=True) as db:
        prop = db.execute("SELECT * FROM proposals WHERE id=?",(proposal_id,)).fetchone()
        if not prop:
            return {"error":"proposal not found"}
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
        assessment = assess_rollback(db, prop["incident_id"], prop["target_release"], BASELINE)
        if assessment["status"] != "supported":
            return {"error": assessment["reason"], "decision": assessment["status"]}
        # State transition + approval consumption are atomic in this SQLite transaction.
        db.execute("UPDATE service SET release=?,status='healthy',error_rate=?,p95_ms=? WHERE id=?",
                   (prop["target_release"],BASELINE["error_rate_pct"],BASELINE["p95_latency_ms"],incident["service_id"]))
        db.execute("UPDATE incidents SET status='resolved' WHERE id=?",(prop["incident_id"],))
        db.execute("UPDATE proposals SET status='executed',updated_at=? WHERE id=?",(now(),proposal_id))
        _audit(db,actor,"rollback_executed",f"{proposal_id} -> {prop['target_release']}")
        return {"id":proposal_id,"status":"executed","decision":"execution_permitted",
                "evidence_refs":assessment["evidence_refs"],"release":prop["target_release"],"health":"healthy"}


def reset_sandbox():
    """Authenticated demo-only reset. Don't expose on a public unauthenticated instance."""
    initialize()
    with conn(write=True) as db:
        latest = db.execute("SELECT status FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest and latest["status"] in ("running", "interrupted"):
            return {"error": "Agent execution is unresolved. Verify its remote status before resetting the sandbox."}
        for table in ("agent_runs","investigation_decisions","audit","proposals","logs","deployments","incidents","service"):
            db.execute(f"DELETE FROM {table}")
        _seed(db)
    return {"status":"reset"}
