import pytest
from app import store

@pytest.fixture(autouse=True)
def fresh_db(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    store.initialize()


def test_incident_initially_degraded():
    assert store.get_incident()["status"] == "open"
    assert store.get_metrics()["error_rate_pct"] == 38.0


def test_refuse_unapproved_or_invalid_target():
    assert "error" in store.propose_rollback("INC-1042","v9.9.9","bad")
    proposal = store.propose_rollback("INC-1042","v2.4.0","Release introduced timeout regression")
    assert proposal["status"] == "pending"
    assert store.propose_rollback("INC-1042","v2.4.0","same")["id"] == proposal["id"]
    assert store.execute_approved_rollback(proposal["id"])["error"] == "approval required"
    assert store.get_service()["status"] == "degraded"


def test_human_approval_enables_once():
    p=store.propose_rollback("INC-1042","v2.4.0","Comparison of deployment and upstream errors")
    assert store.decide_proposal(p["id"],True)["status"] == "approved"
    assert store.execute_approved_rollback(p["id"])["status"] == "executed"
    assert store.execute_approved_rollback(p["id"])["status"] == "already_executed"
    assert store.get_metrics()["error_rate_pct"] == 0.3
    assert store.get_incident()["status"] == "resolved"
    assert store.get_service()["release"] == "v2.4.0"


def test_execution_requires_persisted_human_approval_and_still_eligible_target():
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "reviewed evidence")
    store.decide_proposal(proposal["id"], True)
    with store.conn(write=True) as db:
        db.execute("DELETE FROM audit WHERE action='proposal_approved' AND detail=?", (proposal["id"],))
    assert "error" in store.execute_approved_rollback(proposal["id"])
    assert store.get_service()["release"] == "v2.4.1"

    with store.conn(write=True) as db:
        db.execute("INSERT INTO audit (at,actor,action,detail) VALUES (?,?,?,?)",
                   ("2099-01-01T00:00:00Z", "human-reviewer", "proposal_approved", proposal["id"]))
    assert "error" in store.execute_approved_rollback(proposal["id"])
    with store.conn(write=True) as db:
        db.execute("UPDATE audit SET at=? WHERE action='proposal_approved' AND detail=?",
                   (store.now(), proposal["id"]))
        db.execute("INSERT INTO audit (at,actor,action,detail) VALUES (?,?,?,?)",
                   (store.now(), "mcp-agent", "proposal_approved", proposal["id"]))
    assert "error" in store.execute_approved_rollback(proposal["id"])
    with store.conn(write=True) as db:
        db.execute("DELETE FROM audit WHERE action='proposal_approved' AND actor='mcp-agent' AND detail=?",
                   (proposal["id"],))
        db.execute("UPDATE deployments SET is_stable=0 WHERE version='v2.4.0'")
    assert "error" in store.execute_approved_rollback(proposal["id"])
    assert store.get_service()["release"] == "v2.4.1"


def test_rejected_proposal_never_executes():
    p=store.propose_rollback("INC-1042","v2.4.0","diagnostic")
    assert store.decide_proposal(p["id"],False)["status"] == "rejected"
    assert store.execute_approved_rollback(p["id"])["error"] == "approval required"
    assert store.get_service()["status"] == "degraded"


def test_reset_restores_incident():
    store.reset_sandbox()
    assert store.get_incident()["status"] == "open"


def test_concurrent_execution_happens_exactly_once():
    from concurrent.futures import ThreadPoolExecutor
    p=store.propose_rollback("INC-1042","v2.4.0","race check")
    store.decide_proposal(p["id"],True)
    with ThreadPoolExecutor(8) as pool:
        results=list(pool.map(lambda _: store.execute_approved_rollback(p["id"]), range(8)))
    assert [r["status"] for r in results].count("executed") == 1
    assert sum(1 for a in store.audit_log() if a["action"] == "rollback_executed") == 1


def test_proposal_records_who_created_it():
    p=store.propose_rollback("INC-1042","v2.4.0","manual check",actor="local-test")
    assert store.get_proposals()[0]["created_by"] == "local-test"
    assert any(a["actor"] == "local-test" and a["action"] == "proposal_created" for a in store.audit_log())
    assert p["created_by"] == "local-test"


def test_reset_clears_agent_runs():
    store.record_agent_run("thread-1","investigate","success",summary="done")
    assert store.known_thread("thread-1")
    store.reset_sandbox()
    assert not store.known_thread("thread-1")
    assert store.latest_agent_run() is None


def test_paid_run_reservation_is_atomic_across_workers():
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        reservations=list(pool.map(lambda _: store.reserve_agent_run(None,"investigate"), range(8)))
    assert sum(reservation is not None for reservation in reservations) == 1
    assert store.latest_agent_run()["status"] == "running"
    assert len(store.all_agent_runs()) == 1


def _t(stamp):
    from datetime import datetime
    return datetime.fromisoformat(stamp)


def test_seed_timeline_is_chronological_and_anchored_to_seed_time():
    from datetime import timedelta
    deployed = {d["version"]: _t(d["deployed_at"]) for d in store.get_deployments()}
    logs = store.get_logs()
    incident = store.get_incident()
    started, detected = _t(incident["started_at"]), _t(incident["detected_at"])
    seeded = _t(store.now())
    assert deployed["v2.4.0"] < deployed["v2.4.1"] < started < detected <= seeded
    assert seeded - deployed["v2.4.1"] < timedelta(hours=1)
    stamps = [_t(l["at"]) for l in logs]
    assert stamps == sorted(stamps, reverse=True)  # newest first
    assert all(deployed["v2.4.1"] < s <= seeded for s in stamps)
    first_error = min(_t(l["at"]) for l in logs if l["severity"] == "error")
    assert started == first_error  # impact starts at the first failed checkout, not at seed time


def test_seeded_logs_report_measurements_not_conclusions():
    assert not any("deployment" in l["message"].lower() for l in store.get_logs())


def test_p95_latency_is_explained_by_observed_retry_evidence():
    import re
    text = " ".join(l["message"] for l in store.get_logs())
    timeouts = [int(ms) for ms in re.findall(r"timed out after (\d+) ms", text)]
    backoffs = [int(ms) for ms in re.findall(r"retrying in (\d+) ms", text)]
    total = int(re.search(r"504 after (\d+) ms", text).group(1))
    assert len(timeouts) == len(backoffs) + 1 == 3
    assert sum(timeouts) + sum(backoffs) == total == store.get_metrics()["p95_latency_ms"]
    assert set(timeouts) == {100}  # the timeout the v2.4.1 deployment introduced
    assert "100 ms" in store.get_deployments()[0]["change_description"]


def test_metrics_report_baseline_and_rollback_restores_it():
    metrics = store.get_metrics()
    assert (metrics["baseline_error_rate_pct"], metrics["baseline_p95_latency_ms"]) == (0.3, 720)
    assert f"{metrics['error_rate_pct']:g}%" in " ".join(l["message"] for l in store.get_logs())
    p = store.propose_rollback("INC-1042","v2.4.0","restore baseline")
    store.decide_proposal(p["id"],True)
    store.execute_approved_rollback(p["id"])
    after = store.get_metrics()
    assert (after["error_rate_pct"], after["p95_latency_ms"]) == (0.3, 720)


def test_initialize_migrates_existing_database_without_rewriting_rows(tmp_path,monkeypatch):
    import sqlite3
    legacy = tmp_path/"legacy.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(legacy))
    db = sqlite3.connect(legacy)
    db.executescript("""
    CREATE TABLE service (id TEXT PRIMARY KEY, name TEXT NOT NULL, release TEXT NOT NULL,
      status TEXT NOT NULL, error_rate REAL NOT NULL, p95_ms INTEGER NOT NULL);
    INSERT INTO service VALUES ('checkout-api','Checkout API','v2.4.1','degraded',38.0,4800);
    CREATE TABLE logs (id INTEGER PRIMARY KEY AUTOINCREMENT, service_id TEXT NOT NULL,
      severity TEXT NOT NULL, message TEXT NOT NULL);
    INSERT INTO logs (service_id,severity,message) VALUES ('checkout-api','error','legacy row');
    CREATE TABLE incidents (id TEXT PRIMARY KEY, service_id TEXT NOT NULL, title TEXT NOT NULL,
      status TEXT NOT NULL, started_at TEXT NOT NULL);
    INSERT INTO incidents VALUES ('INC-1042','checkout-api','legacy','open','2026-10-23T13:36:45+00:00');
    CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
      actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL);
    INSERT INTO audit (at,actor,action,detail) VALUES ('2026-10-23T13:36:45+00:00','system','incident_seeded','legacy');
    """)
    db.commit()
    db.close()
    store.initialize()
    assert {"at": None, "severity": "error", "message": "legacy row"} in store.get_logs()
    assert store.get_incident()["started_at"] == "2026-10-23T13:36:45+00:00"
    assert store.get_incident()["detected_at"] is None
    assert store.audit_log()[-1]["detail"] == "legacy"


def test_initialize_adds_agent_run_columns_without_rewriting_rows(tmp_path,monkeypatch):
    import sqlite3
    legacy = tmp_path/"legacy_runs.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(legacy))
    db = sqlite3.connect(legacy)
    db.executescript("""
    CREATE TABLE agent_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT, kind TEXT NOT NULL,
      status TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '', trace TEXT NOT NULL DEFAULT '[]',
      error TEXT, created_at TEXT NOT NULL);
    INSERT INTO agent_runs (thread_id,kind,status,summary,trace,created_at)
      VALUES ('thread-old','investigate','success','legacy run','[{"kind":"tool","name":"get_incident"}]','2026-10-23T16:35:00+00:00');
    """)
    db.commit()
    db.close()
    store.initialize()
    run = store.latest_agent_run()
    assert (run["thread_id"], run["summary"], run["trace"]) == ("thread-old", "legacy run", [{"kind":"tool","name":"get_incident"}])
    # Rows that predate the columns keep NULL rather than invented values.
    assert (run["message_id"], run["outcome"], run["cost"], run["questions"]) == (None, None, None, None)
    store.record_agent_run("thread-new","investigate","success",message_id="m-1",outcome="incomplete",
                           cost={"total":"0.01"},questions=[{"prompt":"?","options":[]}])
    run = store.latest_agent_run()
    assert (run["message_id"], run["outcome"], run["cost"], run["questions"]) == ("m-1","incomplete",{"total":"0.01"},[{"prompt":"?","options":[]}])


def test_run_outcome_comes_from_sandbox_state_not_agent_text():
    since = store.now()
    assert store.run_outcome("investigate", since, asked_questions=False) == "incomplete"
    assert store.run_outcome("investigate", since, asked_questions=True) == "needs_input"
    p = store.propose_rollback("INC-1042","v2.4.0","agent evidence")
    assert store.run_outcome("investigate", since, asked_questions=False) == "proposal_pending"
    assert store.run_outcome("investigate", since, asked_questions=True) == "proposal_pending"
    store.decide_proposal(p["id"],True)
    since = store.now()
    assert store.run_outcome("continue", since, asked_questions=False) == "incomplete"  # approved, not executed yet
    store.execute_approved_rollback(p["id"])
    assert store.run_outcome("continue", since, asked_questions=False) == "rollback_executed"
    assert store.run_outcome("continue", since, asked_questions=True) == "rollback_executed"


def _executed_rollback() -> str:
    p = store.propose_rollback("INC-1042","v2.4.0","agent evidence")
    store.decide_proposal(p["id"],True)
    since = store.now()
    store.execute_approved_rollback(p["id"])
    return since


@pytest.mark.parametrize("tampered", ["status='degraded'", "error_rate=12.0", "p95_ms=4800", "release='v2.4.1'"])
def test_executed_rollback_without_recovered_service_is_not_recovery(tampered):
    since = _executed_rollback()
    with store.conn(write=True) as db:
        db.execute(f"UPDATE service SET {tampered}")
    assert store.run_outcome("continue", since, asked_questions=False) == "incomplete"


def test_executed_rollback_with_open_incident_is_not_recovery():
    since = _executed_rollback()
    with store.conn(write=True) as db:
        db.execute("UPDATE incidents SET status='open'")
    assert store.run_outcome("continue", since, asked_questions=False) == "incomplete"


def test_state_from_before_the_run_is_not_credited_to_it():
    p = store.propose_rollback("INC-1042","v2.4.0","earlier run")
    later = store.now()
    assert store.run_outcome("investigate", later, asked_questions=False) == "incomplete"
    store.decide_proposal(p["id"],True)
    store.execute_approved_rollback(p["id"])
    later = store.now()
    assert store.run_outcome("continue", later, asked_questions=False) == "incomplete"


def test_rejection_is_no_action_only_for_the_continuation_that_follows_it():
    p = store.propose_rollback("INC-1042","v2.4.0","agent evidence")
    store.record_agent_run("thread-1","investigate","success",outcome="proposal_pending")
    store.decide_proposal(p["id"],False)
    rejection = store.rejection_to_handle("thread-1")
    assert rejection == p["id"]
    since = store.now()
    assert store.run_outcome("continue", since, asked_questions=False,
                             rejected_proposal_id=rejection) == "rejected_no_action"
    assert store.run_outcome("continue", since, asked_questions=True,
                             rejected_proposal_id=rejection) == "needs_input"
    # A later investigation that stops early is not "no action needed".
    assert store.run_outcome("investigate", since, asked_questions=False) == "incomplete"
    assert store.run_outcome("investigate", since, asked_questions=True) == "needs_input"
    # Proposals made outside MCP never count as the agent's.
    store.propose_rollback("INC-1042","v2.4.0","ui check",actor="local-test")
    assert store.run_outcome("continue", since, asked_questions=False,
                             rejected_proposal_id=rejection) == "rejected_no_action"
    store.record_agent_run("thread-1","continue","success",outcome="rejected_no_action")
    assert store.rejection_to_handle("thread-1") is None
