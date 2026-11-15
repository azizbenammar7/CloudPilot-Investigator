"""Phase 2.2 milestone 2: atomic citation recording (docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md §4–§7, R2–R9, I1–I7).

With CLOUDPILOT_CITATION_LEDGER=1, every executed `search_runbooks` call writes its audit row, one `runbook_retrievals`
row and one `runbook_retrieval_citations` row per returned citation in a single SQLite transaction. If any part fails,
nothing is committed and no packet leaves. With the flag off, behaviour is unchanged and no record is even built.

Identity comes only from server-side state: the OAuth client id from the validated access token, and the MCP session
id only where the SDK validated it (the stateful, handshake-era transport). The 2026-07-28 single-request path does not
validate an `mcp-session-id` header, so a session claimed there is never trusted. Failures are injected with SQLite
triggers on temporary databases; no production code is patched to fail. No operational database is opened.
"""
import asyncio
import dataclasses
import json
import sqlite3
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import mcp_server, runbook_search, store
from app.api import app as api_app
from app.mcp_auth import COMINTY_CALLBACK, load_config
from app.mcp_server import mcp
from test_mcp_auth import CLIENT_ID, env
from test_mcp_tool_authorization import (CATALOG, KNOWLEDGE_ID, KNOWLEDGE_SECRET, READ_TOOLS, assert_knowledge_subset,
                                         assert_matches_baseline, call, issue_tokens, knowledge, knowledge_config,
                                         modern, open_session, operator, rpc, runtime_catalog, served)

FLAG = "CLOUDPILOT_CITATION_LEDGER"
FOUND = "DNS resolution failures"
CONFLICT = "should client retries be disabled during provider throttling"
NOTHING = "best sourdough bread hydration ratio"
# The tool's fixed ToolError text, prefixed by the SDK exactly as before Phase 2.2 (unchanged wire behaviour).
FIXED_ERROR = ("Error executing tool search_runbooks: "
               "Runbook search is unavailable: the audit record could not be written")
FOUND_STATUSES = ("reference_found", "conflicting_guidance")
AUTHORITY = runbook_search.citation_authority  # the serving index, as mcp_server passes it


# ---- Harness ---------------------------------------------------------------------------------------------------------

def _isolate(tmp_path, monkeypatch, *, enabled: bool) -> Path:
    for name in ("CLOUDPILOT_REVIEWER_MODE", "CLOUDPILOT_REVIEWER_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "sandbox.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    if enabled:
        monkeypatch.setenv(FLAG, "1")
    else:
        monkeypatch.delenv(FLAG, raising=False)
    store.initialize()
    return path


@pytest.fixture
def ledger_db(tmp_path, monkeypatch):
    return _isolate(tmp_path, monkeypatch, enabled=True)


@pytest.fixture
def plain_db(tmp_path, monkeypatch):
    return _isolate(tmp_path, monkeypatch, enabled=False)


@pytest.fixture
def ledger_app(ledger_db, tmp_path):
    with served(knowledge_config(load_config(env(tmp_path)))) as client:
        yield client


@pytest.fixture
def plain_app(plain_db, tmp_path):
    with served(knowledge_config(load_config(env(tmp_path)))) as client:
        yield client


def search_audits(path: Path) -> list[tuple[int, str]]:
    with sqlite3.connect(path) as raw:
        return raw.execute("SELECT id, detail FROM audit WHERE action='tool_call' AND detail LIKE 'search_runbooks %' "
                           "ORDER BY id").fetchall()


def ledger(path: Path) -> dict[int, dict]:
    """audit_id -> the retrieval row plus its citations in position order."""
    with sqlite3.connect(path) as raw:
        raw.row_factory = sqlite3.Row
        rows = {row["audit_id"]: dict(row) for row in raw.execute("SELECT * FROM runbook_retrievals ORDER BY audit_id")}
        for row in rows.values():
            row["citations"] = [tuple(c) for c in raw.execute(
                "SELECT position, citation, doc_id FROM runbook_retrieval_citations WHERE audit_id=? ORDER BY position",
                (row["audit_id"],))]
        orphans = raw.execute("SELECT count(*) FROM runbook_retrieval_citations WHERE audit_id NOT IN "
                              "(SELECT audit_id FROM runbook_retrievals)").fetchone()[0]
    assert orphans == 0
    return rows


def counts(path: Path) -> tuple[int, int, int]:
    with sqlite3.connect(path) as raw:
        return tuple(raw.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("audit", "runbook_retrievals", "runbook_retrieval_citations"))


def packet_of(result: dict) -> dict:
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def search(client, headers, arguments, rpc_id=11) -> dict:
    return call(client, headers, "search_runbooks", arguments, rpc_id)


def fields_of(outcome) -> dict:
    """The audit fields exactly as mcp_server.search_runbooks builds them."""
    return {"query_chars": outcome.query_chars, "query_ref": outcome.query_ref, "category": outcome.audit_category,
            "k": outcome.audit_k, "status": outcome.status, "grounding": outcome.grounding,
            "citations": outcome.citations, "error": outcome.error or "-"}


def direct(query, *, k=runbook_search.DEFAULT_K, category=None, client="client-a", session="session-full-0001",
           rpc="7"):
    """A real search outcome plus the matching caller suffix and ledger record, as the MCP server would build them."""
    outcome = runbook_search.search(query, category, k)
    caller = store.caller_suffix(client, session[:8] if session else None, rpc)
    record = store.build_retrieval_record(outcome.packet, client, session)
    return outcome, caller, record


def add_trigger(path: Path, sql: str):
    with sqlite3.connect(path) as raw:
        raw.execute(sql)


# ---- 1. Disabled ledger: backward compatibility (R1, R2, I6) --------------------------------------------------------

def test_disabled_search_is_unchanged_and_builds_no_record(plain_app, plain_db, monkeypatch):
    built = []
    monkeypatch.setattr(store, "build_retrieval_record", lambda *a, **k: built.append(a) or pytest.fail("built"))
    packet = packet_of(search(plain_app, operator(plain_app), {"query": FOUND}))
    assert packet == runbook_search.search(FOUND).packet
    assert built == []
    assert not {"runbook_retrievals", "runbook_retrieval_citations"} & {
        row[0] for row in sqlite3.connect(plain_db).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    (_, detail), = search_audits(plain_db)
    assert detail.startswith("search_runbooks query_chars=23 query_ref=")
    citations = len(packet["citations"])
    assert f" status=reference_found grounding=accepted citations={citations} error=- client={CLIENT_ID} " in detail


def test_disabled_store_rejects_an_accidental_ledger_argument_and_writes_nothing(plain_db):
    outcome, caller, record = direct(FOUND)
    before = search_audits(plain_db)
    for extra in ({"ledger": record}, {"authority": AUTHORITY()},
                  {"ledger": record, "authority": AUTHORITY()}):
        with pytest.raises(ValueError):
            store.record_runbook_search("mcp-agent", fields_of(outcome), caller, **extra)
    assert search_audits(plain_db) == before


def test_disabled_store_call_signature_is_unchanged(plain_db):
    outcome, caller, _ = direct(FOUND)
    audit_id = store.record_runbook_search("mcp-agent", fields_of(outcome), caller)
    assert search_audits(plain_db)[-1][0] == audit_id


# ---- 2–7. Enabled: every outcome is recorded atomically (R3, R6, I1–I3) ---------------------------------------------

def test_enabled_store_requires_a_record(ledger_db):
    outcome, caller, _ = direct(FOUND)
    with pytest.raises(ValueError):
        store.record_runbook_search("mcp-agent", fields_of(outcome), caller)
    assert counts(ledger_db) == (1, 0, 0)  # only the seed row


@pytest.mark.parametrize("query, k", [(FOUND, 1), (FOUND, 2), (FOUND, 3), (CONFLICT, 4), (CONFLICT, 5)])
def test_enabled_store_records_every_citation_in_order(ledger_db, query, k):
    outcome, caller, record = direct(query, k=k)
    assert outcome.status in FOUND_STATUSES and outcome.citations == len(outcome.packet["citations"])
    audit_id = store.record_runbook_search("mcp-agent", fields_of(outcome), caller, ledger=record,
                                           authority=AUTHORITY())
    row = ledger(ledger_db)[audit_id]
    expected = [(position, item["citation"], item["doc_id"])
                for position, item in enumerate(outcome.packet["items"], start=1)]
    assert row["citations"] == expected and row["citation_count"] == len(expected) >= 1
    assert row["status"] == outcome.status and row["index_fingerprint"] == outcome.packet["index_fingerprint"]
    assert row["run_link"] == "unlinked" and search_audits(ledger_db)[-1][0] == audit_id


def test_reference_found_over_oauth_records_the_returned_packet(ledger_app, ledger_db):
    packet = packet_of(search(ledger_app, operator(ledger_app), {"query": FOUND}))
    assert packet["status"] == "reference_found"
    (audit_id, _), = search_audits(ledger_db)
    row = ledger(ledger_db)[audit_id]
    assert [c[1] for c in row["citations"]] == packet["citations"]
    assert [c[2] for c in row["citations"]] == [item["doc_id"] for item in packet["items"]]
    assert row["index_fingerprint"] == packet["index_fingerprint"] and row["citation_count"] == len(packet["citations"])


def test_conflicting_guidance_over_oauth_records_every_citation(ledger_app, ledger_db):
    packet = packet_of(search(ledger_app, operator(ledger_app), {"query": CONFLICT, "k": 5}))
    assert packet["status"] == "conflicting_guidance" and len(packet["citations"]) >= 2
    (audit_id, _), = search_audits(ledger_db)
    row = ledger(ledger_db)[audit_id]
    assert row["status"] == "conflicting_guidance" and [c[1] for c in row["citations"]] == packet["citations"]


@pytest.mark.parametrize("arguments, status", [({"query": NOTHING}, "no_relevant_document"),
                                               ({"query": FOUND, "category": "nonexistent"}, "invalid_request")])
def test_outcomes_without_citations_record_one_retrieval_and_no_citations(ledger_app, ledger_db, arguments, status):
    packet = packet_of(search(ledger_app, operator(ledger_app), arguments))
    assert packet["status"] == status and packet["citations"] == []
    (audit_id, _), = search_audits(ledger_db)
    row = ledger(ledger_db)[audit_id]
    assert row["status"] == status and row["citation_count"] == 0 and row["citations"] == []
    assert row["index_fingerprint"] == packet["index_fingerprint"] and len(row["index_fingerprint"]) == 64


def test_an_unavailable_service_keeps_its_refusal_and_records_a_null_fingerprint(ledger_app, ledger_db, monkeypatch):
    monkeypatch.setattr(runbook_search, "default_service", lambda: None)
    packet = packet_of(search(ledger_app, operator(ledger_app), {"query": FOUND}))
    assert packet["status"] == "retrieval_failed" and packet["items"] == [] and packet["index_fingerprint"] == ""
    (audit_id, detail), = search_audits(ledger_db)
    assert " error=service_unavailable " in detail
    row = ledger(ledger_db)[audit_id]
    assert row["index_fingerprint"] is None and row["status"] == "retrieval_failed" and row["citations"] == []


# ---- 8–12. Validation refusals write nothing (§6.1) -----------------------------------------------------------------

@pytest.mark.parametrize("case", [
    "duplicate_citation", "unknown_citation", "modified_version", "modified_section", "fingerprint_mismatch",
    "null_fingerprint_with_citations", "missing_citation", "extra_citation", "wrong_doc_id", "doc_ids_misaligned",
    "status_mismatch", "client_mismatch", "session_without_audit_session", "malformed_session_ref",
    "attribution_mismatch", "not_a_record", "citation_not_text",
])
def test_invalid_records_are_refused_and_nothing_is_written(ledger_db, case):
    outcome, caller, record = direct(FOUND, k=3)
    fields = fields_of(outcome)
    c, d = list(record.citations), list(record.doc_ids)
    changes = {
        "duplicate_citation": {"citations": (c[0], c[0], c[2])},
        "unknown_citation": {"citations": ("RB-NOT-REAL-001@1.0.0#nothing:01", c[1], c[2])},
        "modified_version": {"citations": (c[0].replace("@", "@9", 1), c[1], c[2])},
        "modified_section": {"citations": (c[0].rsplit(":", 1)[0] + ":99", c[1], c[2])},
        "fingerprint_mismatch": {"index_fingerprint": "b" * 64},
        "null_fingerprint_with_citations": {"index_fingerprint": None},
        "missing_citation": {"citations": tuple(c[:2]), "doc_ids": tuple(d[:2])},
        "extra_citation": {"citations": (*c, "RB-NOT-REAL-001@1.0.0#nothing:01"), "doc_ids": (*d, "RB-NOT-REAL-001")},
        "wrong_doc_id": {"doc_ids": ("RB-WRONG-001", d[1], d[2])},
        "doc_ids_misaligned": {"doc_ids": (d[1], d[0], d[2]) if d[0] != d[1] else (d[2], d[1], d[0])},
        "status_mismatch": {"status": "conflicting_guidance"},
        "client_mismatch": {"client_ref": "someone-else"},
        "session_without_audit_session": {},
        "malformed_session_ref": {"session_ref": "session-full-0001"},
        "attribution_mismatch": {"attribution": "authenticated_no_session"},
        "citation_not_text": {"citations": (c[0], c[1], 3)},
    }
    if case == "not_a_record":
        record = dataclasses.asdict(record)
    elif case == "session_without_audit_session":
        caller = store.caller_suffix("client-a", None, "7")
    else:
        record = dataclasses.replace(record, **changes[case])
    if case == "doc_ids_misaligned" and list(record.doc_ids) == d:
        pytest.skip("the three items share one document")
    before = counts(ledger_db)
    with pytest.raises(ValueError):
        store.record_runbook_search("mcp-agent", fields, caller, ledger=record, authority=AUTHORITY())
    assert counts(ledger_db) == before


@pytest.mark.parametrize("query", [FOUND, NOTHING])
def test_a_record_with_a_fingerprint_needs_the_serving_authority(ledger_db, query):
    outcome, caller, record = direct(query)
    with pytest.raises(ValueError):
        store.record_runbook_search("mcp-agent", fields_of(outcome), caller, ledger=record)
    assert counts(ledger_db) == (1, 0, 0)


def test_audit_count_must_match_the_record(ledger_db):
    outcome, caller, record = direct(FOUND, k=3)
    before = counts(ledger_db)
    with pytest.raises(ValueError):
        store.record_runbook_search("mcp-agent", {**fields_of(outcome), "citations": 2}, caller, ledger=record,
                                    authority=AUTHORITY())
    assert counts(ledger_db) == before


def test_a_found_status_without_citations_is_refused(ledger_db):
    outcome, caller, record = direct(NOTHING)
    forged = dataclasses.replace(record, status="reference_found")
    with pytest.raises(ValueError):
        store.record_runbook_search("mcp-agent", {**fields_of(outcome), "status": "reference_found"}, caller,
                                    ledger=forged, authority=AUTHORITY())
    assert counts(ledger_db) == (1, 0, 0)


# ---- 13–15. Failure injection: all or nothing, no packet (R3, R4, I1) -----------------------------------------------

def _failure_triggers():
    yield "audit", ("CREATE TRIGGER injected BEFORE INSERT ON audit WHEN NEW.detail LIKE 'search_runbooks %' "
                    "BEGIN SELECT RAISE(ABORT, 'injected failure'); END")
    yield "retrieval", ("CREATE TRIGGER injected BEFORE INSERT ON runbook_retrievals "
                        "BEGIN SELECT RAISE(ABORT, 'injected failure'); END")
    for position in (1, 2, 3):
        yield f"citation_{position}", ("CREATE TRIGGER injected BEFORE INSERT ON runbook_retrieval_citations "
                                       f"WHEN NEW.position = {position} "
                                       "BEGIN SELECT RAISE(ABORT, 'injected failure'); END")


@pytest.mark.parametrize("stage, trigger", list(_failure_triggers()))
def test_a_failure_at_any_insert_rolls_back_everything_in_the_store(ledger_db, stage, trigger):
    outcome, caller, record = direct(FOUND, k=3)
    assert len(record.citations) == 3
    add_trigger(ledger_db, trigger)
    before = counts(ledger_db)
    with pytest.raises(sqlite3.Error):
        store.record_runbook_search("mcp-agent", fields_of(outcome), caller, ledger=record, authority=AUTHORITY())
    assert counts(ledger_db) == before


@pytest.mark.parametrize("stage, trigger", list(_failure_triggers()))
def test_a_failed_ledger_write_returns_no_packet_and_a_fixed_error(ledger_app, ledger_db, stage, trigger):
    headers = operator(ledger_app)
    add_trigger(ledger_db, trigger)
    before = counts(ledger_db)
    result = search(ledger_app, headers, {"query": FOUND, "k": 3})
    assert result["isError"] is True and result["content"] == [{"type": "text", "text": FIXED_ERROR}]
    text = json.dumps(result)
    assert "injected" not in text and "RB-" not in text and FOUND not in text and "sqlite" not in text.lower()
    assert counts(ledger_db) == before


# ---- 16. Concurrency: one retrieval never receives another's citations ---------------------------------------------

def test_concurrent_searches_keep_their_own_audit_ids_and_citations(ledger_db):
    queries = [(FOUND, 1), (FOUND, 3), (CONFLICT, 5), (NOTHING, 3), ("TLS certificate expired", 2),
               ("database connection pool exhausted", 2), ("memory leak OOMKilled", 3), (CONFLICT, 4)] * 3
    prepared = [direct(query, k=k, client=f"client-{index}", session=f"session-{index:04d}-full")
                for index, (query, k) in enumerate(queries)]
    results, errors, start = {}, [], threading.Barrier(len(prepared))

    def worker(index, outcome, caller, record):
        try:
            start.wait()
            results[index] = store.record_runbook_search("mcp-agent", fields_of(outcome), caller, ledger=record,
                                                         authority=AUTHORITY())
        except Exception as error:  # pragma: no cover - reported below
            errors.append(error)

    threads = [threading.Thread(target=worker, args=(i, *p)) for i, p in enumerate(prepared)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == [] and len(set(results.values())) == len(prepared)
    rows = ledger(ledger_db)
    for index, (outcome, _, record) in enumerate(prepared):
        row = rows[results[index]]
        assert row["client_ref"] == f"client-{index}"
        assert [c[1] for c in row["citations"]] == list(record.citations) == outcome.packet["citations"]
    assert len(rows) == len(prepared)


# ---- 17–22. Attribution comes only from server-side identity --------------------------------------------------------

def _only_row(path):
    (audit_id, detail), = search_audits(path)
    return ledger(path)[audit_id], detail


def test_operator_session_attribution_uses_the_full_session_digest(ledger_app, ledger_db):
    headers = operator(ledger_app)
    session = headers["mcp-session-id"]
    packet_of(search(ledger_app, headers, {"query": FOUND}))
    row, detail = _only_row(ledger_db)
    assert row["client_ref"] == CLIENT_ID and row["attribution"] == "authenticated_session"
    assert row["session_ref"] == "h:" + store.caller_digest(session)
    assert detail.split()[-2] == f"session={session[:8]}"           # the audit keeps its 8-character prefix
    assert row["session_ref"] != f"h:{session[:8]}" and session[:8] not in row["session_ref"]


def test_knowledge_client_attribution(ledger_app, ledger_db):
    headers = knowledge(ledger_app)
    packet_of(search(ledger_app, headers, {"query": FOUND}))
    row, _ = _only_row(ledger_db)
    assert row["client_ref"] == KNOWLEDGE_ID and row["attribution"] == "authenticated_session"
    assert row["session_ref"] == "h:" + store.caller_digest(headers["mcp-session-id"])


def test_two_sessions_of_one_client_get_distinct_session_refs(ledger_app, ledger_db):
    first, second = operator(ledger_app), operator(ledger_app)
    packet_of(search(ledger_app, first, {"query": FOUND}))
    packet_of(search(ledger_app, second, {"query": FOUND}, rpc_id=12))
    refs = [row["session_ref"] for row in ledger(ledger_db).values()]
    assert refs == ["h:" + store.caller_digest(first["mcp-session-id"]),
                    "h:" + store.caller_digest(second["mcp-session-id"])] and refs[0] != refs[1]


def test_an_unknown_client_is_refused_before_dispatch_and_records_nothing(ledger_db, tmp_path):
    config = knowledge_config(load_config(env(tmp_path, CLOUDPILOT_MCP_ALLOW_DCR="1")))
    with served(config) as c:
        registered = c.post("/register", json={"redirect_uris": [COMINTY_CALLBACK],
                                               "token_endpoint_auth_method": "client_secret_post"}).json()
        headers = open_session(c, issue_tokens(c, registered["client_id"], registered["client_secret"])["access_token"])
        result = search(c, headers, {"query": FOUND})
    assert result["content"][0]["text"] == "Unknown tool"
    assert search_audits(ledger_db) == [] and counts(ledger_db)[1:] == (0, 0)
    with sqlite3.connect(ledger_db) as raw:
        assert raw.execute("SELECT count(*) FROM audit WHERE action='tool_call_rejected' "
                           "AND detail LIKE 'search_runbooks reason=forbidden_tool %'").fetchone()[0] == 1


def test_single_request_protocol_has_no_session(ledger_app, ledger_db):
    token = issue_tokens(ledger_app, KNOWLEDGE_ID, KNOWLEDGE_SECRET)["access_token"]
    response = modern(ledger_app, token, "tools/call", {"name": "search_runbooks", "arguments": {"query": FOUND}},
                      name="search_runbooks").json()
    assert json.loads(response["result"]["content"][0]["text"])["status"] == "reference_found"
    row, _ = _only_row(ledger_db)
    assert (row["client_ref"], row["session_ref"], row["attribution"]) == (KNOWLEDGE_ID, "-",
                                                                           "authenticated_no_session")


def test_a_session_header_on_the_single_request_path_is_never_trusted(ledger_app, ledger_db):
    """The 2026-07-28 path does not validate mcp-session-id, so a claimed session must not become attribution."""
    token = issue_tokens(ledger_app, KNOWLEDGE_ID, KNOWLEDGE_SECRET)["access_token"]
    forged = "forged-session-id-belonging-to-someone-else"
    response = modern(ledger_app, token, "tools/call", {"name": "search_runbooks", "arguments": {"query": FOUND}},
                      name="search_runbooks", extra={"Mcp-Session-Id": forged}).json()
    assert json.loads(response["result"]["content"][0]["text"])["status"] == "reference_found"
    row, _ = _only_row(ledger_db)
    assert row["session_ref"] == "-" and row["attribution"] == "authenticated_no_session"
    assert store.caller_digest(forged) not in json.dumps(ledger(ledger_db))


def test_a_forged_session_header_on_the_session_path_is_refused_by_the_transport(ledger_app, ledger_db):
    headers = {**operator(ledger_app), "mcp-session-id": "0123456789abcdef0123456789abcdef"}
    response = ledger_app.post("/mcp", json={"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                             "params": {"name": "search_runbooks", "arguments": {"query": FOUND}}},
                               headers=headers)
    assert response.status_code == 404
    assert search_audits(ledger_db) == [] and counts(ledger_db)[1:] == (0, 0)


def test_spoofed_identity_headers_do_not_change_attribution(ledger_app, ledger_db):
    headers = {**operator(ledger_app), "X-Client-Id": KNOWLEDGE_ID, "X-Forwarded-User": "admin",
               "X-MCP-Client": "spoofed"}
    packet_of(search(ledger_app, headers, {"query": FOUND}))
    row, _ = _only_row(ledger_db)
    assert row["client_ref"] == CLIENT_ID


def test_an_in_process_call_is_unverifiable(ledger_db):
    result = asyncio.run(mcp.call_tool("search_runbooks", {"query": FOUND}))
    assert result
    row, detail = _only_row(ledger_db)
    assert (row["client_ref"], row["session_ref"], row["attribution"]) == ("-", "-", "unverifiable")
    assert detail.endswith(store.NO_CALLER)


# ---- 23. Nothing sensitive is stored (D5, L4, I4) -------------------------------------------------------------------

def test_no_query_text_runbook_text_token_or_raw_session_id_is_stored(ledger_db, tmp_path):
    query = "DNS resolution failures zebrasentinel"
    with served(knowledge_config(load_config(env(tmp_path)))) as c:
        tokens = issue_tokens(c, CLIENT_ID, "s" * 40)
        headers = open_session(c, tokens["access_token"])
        packet = packet_of(search(c, headers, {"query": query}))
    assert packet["status"] in FOUND_STATUSES and packet["items"]
    with sqlite3.connect(ledger_db) as raw:
        everything = "\n".join(raw.iterdump())
    for secret in (query, "zebrasentinel", tokens["access_token"], tokens["refresh_token"], headers["mcp-session-id"],
                   packet["items"][0]["text"][:40]):
        assert secret not in everything
    assert len(ledger(ledger_db)) == 1


# ---- 24–25. No exposure, no change to the catalog or authorization (R8, I9) ----------------------------------------

def test_the_public_dashboard_and_admin_audit_never_show_ledger_data(ledger_app, ledger_db, monkeypatch):
    headers = operator(ledger_app)
    packet = packet_of(search(ledger_app, headers, {"query": FOUND}))
    session_ref = "h:" + store.caller_digest(headers["mcp-session-id"])
    monkeypatch.setenv("CLOUDPILOT_ADMIN_TOKEN", "admin-token")
    with TestClient(api_app) as client:
        dashboard = client.get("/api/dashboard")
        audit = client.get("/api/audit", headers={"X-Demo-Token": "admin-token"})
    assert dashboard.status_code == 200 and audit.status_code == 200
    assert all(set(row) == {"id", "at", "actor", "action"} for row in dashboard.json()["audit"])
    for body in (dashboard.text, audit.text):
        assert session_ref not in body and "runbook_retriev" not in body
        assert not any(citation in body for citation in packet["citations"])


def test_the_catalog_and_authorization_are_unchanged_with_the_ledger_on(ledger_app):
    operator_tools = rpc(ledger_app, operator(ledger_app), "tools/list")["result"]["tools"]
    knowledge_tools = rpc(ledger_app, knowledge(ledger_app), "tools/list")["result"]["tools"]
    assert operator_tools == runtime_catalog()
    assert_matches_baseline(operator_tools, CATALOG)
    assert_knowledge_subset(knowledge_tools, operator_tools)
    assert [tool["name"] for tool in knowledge_tools] == READ_TOOLS and len(operator_tools) == 11
    assert "decide_proposal" not in {tool["name"] for tool in operator_tools}


def test_the_session_prefix_in_the_audit_is_not_a_session_identity():
    """The audit keeps 8 characters; the ledger digests the whole id. Two sessions sharing a prefix stay distinct."""
    first, second = "abcdefgh-0000-session-one", "abcdefgh-1111-session-two"
    assert first[:8] == second[:8]
    assert store.build_retrieval_record({"status": "no_relevant_document", "citations": [], "items": [],
                                         "index_fingerprint": "c" * 64}, "client-a", first).session_ref != \
        store.build_retrieval_record({"status": "no_relevant_document", "citations": [], "items": [],
                                      "index_fingerprint": "c" * 64}, "client-a", second).session_ref
