"""Phase 2.2 milestone 3: offline citation provenance (docs/PHASE_2_2_IMPLEMENTATION_CONTRACT.md §6.3, R5, R9).

Question answered: was a citation that a report presents as `valid` (Phase 2.1) actually returned by `search_runbooks`
inside one authenticated, transport-validated MCP session and a bounded audit-id range? Four answers:
retrieved_in_scope, retrieved_out_of_scope, not_retrieved, unverifiable. Anything short of a provably complete,
unambiguous ledger history is unverifiable, never not_retrieved. A session is not a Cominty run, and retrieval is
neither relevance nor support.

Every database here is a synthetic temporary file. Retrievals are recorded through the milestone 2 store path
(store.record_runbook_search with a real search outcome and record), or through the full OAuth MCP path; a few
deliberately impossible histories (another corpus fingerprint, legacy rows) are inserted with raw SQL. The provenance
reader is read-only: it never creates a file, a table or a row.
"""
import asyncio
import dataclasses
import hashlib
import json
import re
import sqlite3
from pathlib import Path

import pytest

from app import citation_check, citation_provenance, runbook_search, store
from app.api import app as api_app
from app.mcp_auth import load_config
from app.mcp_server import mcp
from test_mcp_auth import CLIENT_ID, env
from test_mcp_tool_authorization import (KNOWLEDGE_ID, KNOWLEDGE_SECRET, call, issue_tokens, knowledge_config, modern,
                                         operator, served)

FLAG = "CLOUDPILOT_CITATION_LEDGER"
DNS = "DNS resolution failures"
TLS = "TLS certificate expired"
POOL = "database connection pool exhausted"
NOTHING = "best sourdough bread hydration ratio"
STATUSES = ("retrieved_in_scope", "retrieved_out_of_scope", "not_retrieved", "unverifiable")
AUTHORITY = runbook_search.citation_authority


# ---- Harness ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def ledger_db(tmp_path, monkeypatch):
    for name in ("CLOUDPILOT_REVIEWER_MODE", "CLOUDPILOT_REVIEWER_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "sandbox.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    monkeypatch.setenv(FLAG, "1")
    store.initialize()
    return path


def citations_of(query, k=3):
    return runbook_search.search(query, None, k).packet["citations"]


def retrieve(query, *, client="client-a", session="session-a-full-id-0001", k=3) -> int:
    """One executed search recorded atomically by the milestone 2 path. Returns the audit id."""
    outcome = runbook_search.search(query, None, k)
    fields = {"query_chars": outcome.query_chars, "query_ref": outcome.query_ref, "category": outcome.audit_category,
              "k": outcome.audit_k, "status": outcome.status, "grounding": outcome.grounding,
              "citations": outcome.citations, "error": outcome.error or "-"}
    caller = store.caller_suffix(client, session[:8] if session else None, "1")
    record = store.build_retrieval_record(outcome.packet, client, session)
    return store.record_runbook_search("mcp-agent", fields, caller, ledger=record, authority=AUTHORITY())


def session_ref(raw: str) -> str:
    return "h:" + store.caller_digest(raw)


def scope(client="client-a", session="session-a-full-id-0001", low=1, high=10_000):
    return store.ProvenanceScope(client_ref=client, session_ref=session_ref(session), min_audit_id=low,
                                 max_audit_id=high)


def verify(report, the_scope, path=None):
    return citation_provenance.verify_report(report, the_scope, path=path)


def statuses(result):
    return [finding.provenance for finding in result.findings]


def fingerprint() -> str:
    return AUTHORITY().fingerprint


def raw_search_audit(path: Path, detail="search_runbooks query_chars=3 status=reference_found citations=1 "
                                        "client=client-a session=session- rpc=1") -> int:
    with sqlite3.connect(path) as raw:
        return raw.execute("INSERT INTO audit (at, actor, action, detail) VALUES (?,?,?,?)",
                           (store.now(), "mcp-agent", "tool_call", detail)).lastrowid


def raw_retrieval(path: Path, audit_id: int, citations=(), *, fp=None, client="client-a",
                  session="session-a-full-id-0001", attribution="authenticated_session", status="reference_found"):
    with sqlite3.connect(path) as raw:
        raw.execute("PRAGMA foreign_keys=ON")
        raw.execute("INSERT INTO runbook_retrievals (audit_id, index_fingerprint, status, citation_count, client_ref, "
                    "session_ref, attribution) VALUES (?,?,?,?,?,?,?)",
                    (audit_id, fp, status, len(citations), client,
                     session_ref(session) if session != "-" else "-", attribution))
        for position, citation in enumerate(citations, start=1):
            raw.execute("INSERT INTO runbook_retrieval_citations VALUES (?,?,?,?)",
                        (audit_id, position, citation, citation.split("@")[0]))


def file_state(path: Path):
    return (path.read_bytes(), path.stat().st_mtime_ns, sorted(p.name for p in path.parent.iterdir()))


# ---- Scope validation (part D.1) ------------------------------------------------------------------------------------

@pytest.mark.parametrize("kwargs", [
    {"min_audit_id": 0}, {"min_audit_id": -1}, {"min_audit_id": 5, "max_audit_id": 4},
    {"min_audit_id": True}, {"max_audit_id": 2.0}, {"min_audit_id": "1"}, {"max_audit_id": None},
    {"session_ref": "-"}, {"session_ref": ""}, {"session_ref": "session-a"}, {"session_ref": "h:ABCDEF0123456789"},
    {"session_ref": "h:0123456789abcde"}, {"session_ref": "0123456789abcdef"}, {"session_ref": None},
    {"client_ref": "-"}, {"client_ref": ""}, {"client_ref": None}, {"client_ref": "client a"},
    {"client_ref": "x" * 65},
])
def test_invalid_scopes_are_refused(kwargs):
    good = dict(client_ref="client-a", session_ref=session_ref("s"), min_audit_id=1, max_audit_id=9)
    with pytest.raises(ValueError):
        store.ProvenanceScope(**{**good, **kwargs})


def test_a_client_only_scope_does_not_exist():
    fields = {field.name for field in dataclasses.fields(store.ProvenanceScope)}
    assert fields == {"client_ref", "session_ref", "min_audit_id", "max_audit_id"}
    with pytest.raises(TypeError):
        store.ProvenanceScope(client_ref="client-a", min_audit_id=1, max_audit_id=2)  # session is required


def test_load_requires_a_scope_object(ledger_db):
    with pytest.raises(ValueError):
        store.load_provenance_scope({"client_ref": "client-a"}, path=ledger_db)


# ---- 1–4. The four classifications on a complete history -----------------------------------------------------------

def test_the_four_classifications(ledger_db):
    first = retrieve(DNS)                                                    # the scope session
    retrieve(TLS, session="session-b-full-id-0002")                          # same client, another session
    retrieve(POOL, client="client-b", session="session-c-full-id-0003")      # another client
    last = retrieve(NOTHING)                                                 # in scope, no citations
    dns, tls, pool = citations_of(DNS)[0], citations_of(TLS)[0], citations_of(POOL)[0]
    never = next(chunk.citation for chunk in citation_check.load_authoritative_index().chunks
                 if chunk.citation not in {*citations_of(DNS), *citations_of(TLS), *citations_of(POOL)}
                 and chunk.status != "superseded" and not chunk.injection_signals)
    report = f"Evidence: {dns}; also {tls}, {pool} and {never}."
    result = verify(report, scope(low=first, high=last), path=ledger_db)
    assert result.scope_complete and result.scope_reason == "complete" and result.fingerprint == fingerprint()
    assert statuses(result) == ["retrieved_in_scope", "retrieved_out_of_scope", "retrieved_out_of_scope",
                                "not_retrieved"]
    assert result.findings[0].audit_ids == (first,)
    assert all(finding.audit_ids == () for finding in result.findings[1:])
    assert result.summary()["by_provenance"] == {"retrieved_in_scope": 1, "retrieved_out_of_scope": 2,
                                                 "not_retrieved": 1, "unverifiable": 0}


def test_a_citation_retrieved_in_scope_and_elsewhere_is_in_scope(ledger_db):
    other = retrieve(DNS, client="client-b", session="session-c-full-id-0003")
    mine = retrieve(DNS)
    result = verify(citations_of(DNS)[0], scope(low=other, high=mine), path=ledger_db)
    assert statuses(result) == ["retrieved_in_scope"] and result.findings[0].audit_ids == (mine,)


def test_repeated_retrievals_list_every_audit_id(ledger_db):
    ids = [retrieve(DNS), retrieve(DNS), retrieve(DNS)]
    result = verify(citations_of(DNS)[1], scope(low=ids[0], high=ids[-1]), path=ledger_db)
    assert result.findings[0].audit_ids == tuple(ids)


def test_bounds_are_honoured(ledger_db):
    early = retrieve(DNS)
    late = retrieve(NOTHING)
    result = verify(citations_of(DNS)[0], scope(low=late, high=late), path=ledger_db)
    assert statuses(result) == ["not_retrieved"]                             # the DNS search is before the range
    assert verify(citations_of(DNS)[0], scope(low=early, high=late), path=ledger_db).findings[0].provenance == \
        "retrieved_in_scope"


# ---- 5, 11, 12, 25. Fingerprints and exact matching ----------------------------------------------------------------

def test_a_citation_seen_only_under_another_fingerprint_is_unverifiable_not_out_of_scope(ledger_db):
    mine = retrieve(DNS)
    tls = citations_of(TLS)[0]
    foreign = raw_search_audit(ledger_db)
    raw_retrieval(ledger_db, foreign, (tls,), fp="f" * 64, client="client-b", session="session-c-full-id-0003")
    result = verify(f"{citations_of(DNS)[0]} {tls}", scope(low=mine, high=foreign), path=ledger_db)
    assert result.scope_complete
    assert statuses(result) == ["retrieved_in_scope", "unverifiable"]
    assert result.findings[1].provenance_reason == "fingerprint_mismatch"


def test_multiple_fingerprints_inside_the_scope_make_it_unverifiable(ledger_db):
    mine = retrieve(DNS)
    other = raw_search_audit(ledger_db)
    raw_retrieval(ledger_db, other, (citations_of(TLS)[0],), fp="f" * 64)
    result = verify(citations_of(DNS)[0], scope(low=mine, high=other), path=ledger_db)
    assert not result.scope_complete and result.scope_reason == "multiple_fingerprints"
    assert statuses(result) == ["unverifiable"]


def test_failed_searches_with_null_fingerprints_do_not_count_as_a_corpus(ledger_db, monkeypatch):
    real = runbook_search.default_service
    monkeypatch.setattr(runbook_search, "default_service", lambda: None)
    failed = retrieve(DNS)
    monkeypatch.setattr(runbook_search, "default_service", real)
    with sqlite3.connect(ledger_db) as raw:
        assert raw.execute("SELECT index_fingerprint FROM runbook_retrievals WHERE audit_id=?",
                           (failed,)).fetchone() == (None,)
    only_failed = verify(citations_of(DNS)[0], scope(low=failed, high=failed), path=ledger_db)
    assert only_failed.scope_reason == "no_fingerprint" and statuses(only_failed) == ["unverifiable"]
    ok = retrieve(DNS)
    mixed = verify(citations_of(DNS)[0], scope(low=failed, high=ok), path=ledger_db)
    assert mixed.scope_complete and statuses(mixed) == ["retrieved_in_scope"]


def test_matching_is_exact_on_the_canonical_citation(ledger_db):
    mine = retrieve(DNS)
    retrieved = citations_of(DNS)[0]
    doc, rest = retrieved.split("@", 1)
    version, fragment = rest.split("#", 1)
    sibling = next(chunk.citation for chunk in citation_check.load_authoritative_index().chunks
                   if chunk.doc_id == doc and chunk.citation != retrieved and chunk.citation not in citations_of(DNS))
    result = verify(f"{retrieved} {sibling}", scope(low=mine, high=mine), path=ledger_db)
    assert statuses(result) == ["retrieved_in_scope", "not_retrieved"]       # same document, another section


def test_the_expected_fingerprint_comes_from_the_snapshot_not_the_report(ledger_db, monkeypatch):
    mine = retrieve(DNS)
    seen = []
    real = citation_check.check_report

    def spy(report, index, *, expected_fingerprint=None):
        seen.append(expected_fingerprint)
        return real(report, index, expected_fingerprint=expected_fingerprint)

    monkeypatch.setattr(citation_check, "check_report", spy)
    verify(f"fingerprint {'e' * 64} {citations_of(DNS)[0]}", scope(low=mine, high=mine), path=ledger_db)
    assert seen == [fingerprint()]


def test_an_index_from_another_corpus_makes_valid_citations_unverifiable_in_phase_2_1(ledger_db, monkeypatch):
    mine = retrieve(DNS)
    with sqlite3.connect(ledger_db) as raw:  # pretend this history was recorded under another corpus
        raw.execute("UPDATE runbook_retrievals SET index_fingerprint=?", ("d" * 64,))
    result = verify(citations_of(DNS)[0], scope(low=mine, high=mine), path=ledger_db)
    assert result.citation_report.findings[0].status == "unverifiable"
    assert result.citation_report.findings[0].reason == "source_set_mismatch"
    assert statuses(result) == [None]                                        # keeps its Phase 2.1 result


# ---- 6–10, 19, 20. Incomplete or unreadable histories are unverifiable ---------------------------------------------

def test_missing_ledger_tables_are_unverifiable_and_nothing_is_created(tmp_path, monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    path = tmp_path / "plain.sqlite"
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(path))
    store.initialize()
    before = file_state(path)
    result = verify(citations_of(DNS)[0], scope(), path=path)
    assert result.scope_reason == "ledger_missing" and statuses(result) == ["unverifiable"]
    assert file_state(path) == before


def test_an_empty_scope_is_unverifiable(ledger_db):
    retrieve(DNS, session="session-b-full-id-0002")
    result = verify(citations_of(DNS)[0], scope(low=1, high=10_000), path=ledger_db)
    assert result.scope_reason == "empty_scope" and statuses(result) == ["unverifiable"]


def test_a_legacy_search_row_without_a_retrieval_is_a_gap(ledger_db):
    legacy = raw_search_audit(ledger_db)                                     # as written before the ledger existed
    mine = retrieve(DNS)
    gap = verify(citations_of(TLS)[0], scope(low=legacy, high=mine), path=ledger_db)
    assert gap.scope_reason == "ledger_gap" and statuses(gap) == ["unverifiable"]
    after = verify(citations_of(TLS)[0], scope(low=mine, high=mine), path=ledger_db)
    assert after.scope_complete and statuses(after) == ["not_retrieved"]


def test_disabling_and_re_enabling_the_flag_leaves_a_gap(ledger_db, monkeypatch):
    before = retrieve(DNS)
    monkeypatch.delenv(FLAG)
    outcome = runbook_search.search(TLS)
    disabled = store.record_runbook_search("mcp-agent", {
        "query_chars": outcome.query_chars, "query_ref": outcome.query_ref, "category": outcome.audit_category,
        "k": outcome.audit_k, "status": outcome.status, "grounding": outcome.grounding,
        "citations": outcome.citations, "error": outcome.error or "-"},
        store.caller_suffix("client-a", "session-", "2"))
    monkeypatch.setenv(FLAG, "1")
    after = retrieve(POOL)
    across = verify(citations_of(TLS)[0], scope(low=before, high=after), path=ledger_db)
    assert disabled not in {before, after} and across.scope_reason == "ledger_gap"
    assert statuses(across) == ["unverifiable"]                              # never not_retrieved across a gap


def test_rejected_calls_and_other_tools_are_not_gaps(ledger_db):
    first = retrieve(DNS)
    store.record_tool_rejection("mcp-agent", "search_runbooks", "forbidden_tool", (),
                                store.caller_suffix("client-z", "zzzzzzzz", "3"))
    store.record_tool_call("mcp-agent", "get_incident", {"incident_id": "INC-1042"},
                           store.caller_suffix("client-a", "session-", "4"))
    last = retrieve(NOTHING)
    assert verify(citations_of(DNS)[0], scope(low=first, high=last), path=ledger_db).scope_complete


def test_a_retrieval_whose_citation_rows_disagree_with_its_count_is_unverifiable(ledger_db):
    mine = retrieve(DNS)
    with sqlite3.connect(ledger_db) as raw:  # an impossible history: a citation row lost after the fact
        raw.execute("DELETE FROM runbook_retrieval_citations WHERE audit_id=? AND position=1", (mine,))
    result = verify(citations_of(DNS)[1], scope(low=mine, high=mine), path=ledger_db)
    assert result.scope_reason == "ledger_inconsistent" and statuses(result) == ["unverifiable"]


def test_the_scope_session_digest_under_another_client_is_ambiguous(ledger_db):
    mine = retrieve(DNS)
    other = retrieve(TLS, client="client-b")                                 # same session digest, another client
    result = verify(citations_of(DNS)[0], scope(low=mine, high=other), path=ledger_db)
    assert result.scope_reason == "ambiguous_attribution" and statuses(result) == ["unverifiable"]


@pytest.mark.parametrize("bounds", [(5, 4), (0, 3), (-2, 3)])
def test_invalid_bounds_never_reach_the_database(ledger_db, bounds):
    with pytest.raises(ValueError):
        scope(low=bounds[0], high=bounds[1])


def test_an_unreadable_database_is_unverifiable(tmp_path):
    path = tmp_path / "garbage.sqlite"
    path.write_bytes(b"this is not an SQLite database" * 40)
    before = file_state(path)
    result = verify(citations_of(DNS)[0], scope(), path=path)
    assert result.scope_reason == "database_unavailable" and statuses(result) == ["unverifiable"]
    assert file_state(path) == before


def test_a_missing_database_is_unverifiable_and_not_created(tmp_path):
    path = tmp_path / "absent.sqlite"
    result = verify(citations_of(DNS)[0], scope(), path=path)
    assert result.scope_reason == "database_unavailable" and not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_without_an_explicit_path_the_default_database_is_never_opened(tmp_path, monkeypatch):
    monkeypatch.delenv("CLOUDPILOT_DB_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "cloudpilot.db").write_bytes(b"")                            # the implicit operational default
    result = verify(citations_of(DNS)[0], scope())
    assert result.scope_reason == "database_unavailable" and statuses(result) == ["unverifiable"]
    assert (tmp_path / "cloudpilot.db").read_bytes() == b""


def test_the_configured_path_is_used_when_no_path_is_given(ledger_db):
    mine = retrieve(DNS)
    assert verify(citations_of(DNS)[0], scope(low=mine, high=mine)).findings[0].provenance == "retrieved_in_scope"


# ---- 13–16. Attribution over the real OAuth MCP paths --------------------------------------------------------------

@pytest.fixture
def ledger_app(ledger_db, tmp_path):
    with served(knowledge_config(load_config(env(tmp_path)))) as client:
        yield client


def _search(client, headers, query, rpc_id=21):
    result = call(client, headers, "search_runbooks", {"query": query}, rpc_id)
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def _last_audit_id(path):
    with sqlite3.connect(path) as raw:
        return raw.execute("SELECT max(id) FROM audit").fetchone()[0]


def test_a_validated_session_over_oauth_is_in_scope(ledger_app, ledger_db):
    headers = operator(ledger_app)
    packet = _search(ledger_app, headers, DNS)
    high = _last_audit_id(ledger_db)
    result = verify(packet["citations"][0], store.ProvenanceScope(CLIENT_ID, session_ref(headers["mcp-session-id"]),
                                                                  1, high), path=ledger_db)
    assert statuses(result) == ["retrieved_in_scope"]


def test_two_sessions_sharing_an_eight_character_prefix_stay_distinct(ledger_db):
    first, second = "abcdefgh-0001-first-session", "abcdefgh-0002-second-session"
    assert first[:8] == second[:8]
    low = retrieve(DNS, session=first)
    high = retrieve(TLS, session=second)
    assert statuses(verify(citations_of(TLS)[0], scope(session=first, low=low, high=high), path=ledger_db)) == \
        ["retrieved_out_of_scope"]
    assert statuses(verify(citations_of(DNS)[0], scope(session=second, low=low, high=high), path=ledger_db)) == \
        ["retrieved_out_of_scope"]


def test_a_single_request_call_by_the_same_client_makes_the_scope_ambiguous(ledger_app, ledger_db):
    headers = operator(ledger_app)
    _search(ledger_app, headers, DNS)
    token = issue_tokens(ledger_app, CLIENT_ID, "s" * 40)["access_token"]
    modern(ledger_app, token, "tools/call", {"name": "search_runbooks", "arguments": {"query": TLS}},
           name="search_runbooks")
    high = _last_audit_id(ledger_db)
    result = verify(citations_of(TLS)[0], store.ProvenanceScope(CLIENT_ID, session_ref(headers["mcp-session-id"]),
                                                                1, high), path=ledger_db)
    assert result.scope_reason == "ambiguous_attribution" and statuses(result) == ["unverifiable"]


def test_a_single_request_call_alone_never_yields_session_provenance(ledger_app, ledger_db):
    token = issue_tokens(ledger_app, KNOWLEDGE_ID, KNOWLEDGE_SECRET)["access_token"]
    forged = "forged-session-id-0000000000000"
    modern(ledger_app, token, "tools/call", {"name": "search_runbooks", "arguments": {"query": DNS}},
           name="search_runbooks", extra={"Mcp-Session-Id": forged})
    high = _last_audit_id(ledger_db)
    result = verify(citations_of(DNS)[0], store.ProvenanceScope(KNOWLEDGE_ID, session_ref(forged), 1, high),
                    path=ledger_db)
    assert result.scope_reason in ("ambiguous_attribution", "empty_scope") and statuses(result) == ["unverifiable"]


def test_a_forged_session_reference_finds_nothing(ledger_db):
    mine = retrieve(DNS)
    result = verify(citations_of(DNS)[0], scope(session="forged-session-not-used", low=mine, high=mine),
                    path=ledger_db)
    assert result.scope_reason == "empty_scope" and statuses(result) == ["unverifiable"]


def test_in_process_retrievals_cannot_be_a_scope_and_count_only_as_outside(ledger_db):
    mine = retrieve(DNS)
    asyncio.run(mcp.call_tool("search_runbooks", {"query": TLS}))           # client "-", unverifiable attribution
    high = _last_audit_id(ledger_db)
    with pytest.raises(ValueError):
        store.ProvenanceScope("-", session_ref("x"), 1, high)
    result = verify(citations_of(TLS)[0], scope(low=mine, high=high), path=ledger_db)
    assert result.scope_complete and statuses(result) == ["retrieved_out_of_scope"]


# ---- 17, 18. Phase 2.1 results and duplicates are preserved -------------------------------------------------------

def test_duplicates_keep_their_link_and_share_the_provenance(ledger_db):
    mine = retrieve(DNS)
    dns = citations_of(DNS)[0]
    result = verify(f"{dns} then again {dns}", scope(low=mine, high=mine), path=ledger_db)
    assert statuses(result) == ["retrieved_in_scope", "retrieved_in_scope"]
    assert [finding.duplicate_of for finding in result.findings] == [None, 0]


def test_invalid_phase_2_1_findings_keep_their_result_and_get_no_provenance(ledger_db):
    mine = retrieve(DNS)
    dns = citations_of(DNS)[0]
    doc = dns.split("@")[0]
    report = (f"{dns} RB-NOT-REAL-404@1.0.0#nothing:01 {doc}@9.9.9#x:01 RB-BROKEN@@1.0#a ＲＢ-DNS-RESOLVE-001@1.0.0#a:01")
    result = verify(report, scope(low=mine, high=mine), path=ledger_db)
    phase = [(finding.status, finding.reason) for finding in result.findings]
    assert phase[0] == ("valid", "resolved") and all(status != "valid" for status, _ in phase[1:])
    assert statuses(result) == ["retrieved_in_scope"] + [None] * (len(phase) - 1)
    assert phase == [(f.status, f.reason) for f in result.citation_report.findings]


def test_not_retrieved_is_not_called_fabricated():
    assert "fabricated" not in STATUSES and citation_provenance.PROVENANCE_STATUSES == STATUSES


# ---- 21–24. Privacy, exposure, determinism and read-only behaviour --------------------------------------------------

def test_results_contain_no_report_text_query_token_or_raw_session(ledger_app, ledger_db):
    headers = operator(ledger_app)
    raw_session = headers["mcp-session-id"]
    packet = _search(ledger_app, headers, DNS)
    high = _last_audit_id(ledger_db)
    secret_prose = "the-root-cause-is-SENTINEL-71c3"
    report = f"{secret_prose} {packet['citations'][0]}"
    result = verify(report, store.ProvenanceScope(CLIENT_ID, session_ref(raw_session), 1, high), path=ledger_db)
    rendered = json.dumps(result.to_dict(), default=str) + repr(result)
    for leaked in (secret_prose, DNS, raw_session, headers["Authorization"].split()[-1]):
        assert leaked not in rendered
    summary = json.dumps(result.summary())
    assert packet["citations"][0] not in summary and secret_prose not in summary


def test_no_api_route_or_mcp_tool_exposes_provenance():
    paths = {getattr(route, "path", "") for route in api_app.routes}
    assert not [p for p in paths if re.search(r"provenance|ledger|retriev", p)]
    names = [tool.name for tool in asyncio.run(mcp.list_tools())]
    assert len(names) == 11 and not [n for n in names if re.search(r"provenance|ledger", n)]
    app_dir = Path(store.__file__).parent
    for module in ("api.py", "mcp_server.py", "tool_access.py", "mcp_auth.py"):
        assert "citation_provenance" not in (app_dir / module).read_text() and \
            "load_provenance_scope" not in (app_dir / module).read_text()


def test_repeated_evaluation_is_deterministic(ledger_db):
    first = retrieve(DNS)
    retrieve(TLS, client="client-b", session="session-c-full-id-0003")
    last = retrieve(DNS)
    report = f"{citations_of(DNS)[0]} {citations_of(TLS)[0]} {citations_of(POOL)[0]}"
    runs = [verify(report, scope(low=first, high=last), path=ledger_db) for _ in range(3)]
    assert runs[0] == runs[1] == runs[2] and runs[0].to_dict() == runs[2].to_dict()


def test_verification_never_mutates_the_database(ledger_db):
    first = retrieve(DNS)
    last = retrieve(TLS, client="client-b", session="session-c-full-id-0003")
    digest = hashlib.sha256(ledger_db.read_bytes()).hexdigest()
    before = file_state(ledger_db)
    for the_scope in (scope(low=first, high=last), scope(session="nobody-at-all", low=first, high=last)):
        verify(f"{citations_of(DNS)[0]} {citations_of(TLS)[0]}", the_scope, path=ledger_db)
    assert file_state(ledger_db) == before and hashlib.sha256(ledger_db.read_bytes()).hexdigest() == digest


def test_the_reader_is_read_only_even_if_asked_to_write(ledger_db, monkeypatch):
    """The reader opens SQLite in read-only mode with query_only; a write through its connection must fail."""
    connection = store._provenance_connection(ledger_db)
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("INSERT INTO audit (at, actor, action, detail) VALUES ('x','x','x','x')")
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("CREATE TABLE runbook_retrievals_shadow (x)")
    finally:
        connection.close()


# ---- Robustness ----------------------------------------------------------------------------------------------------

def test_assess_never_raises_and_fails_closed_on_a_broken_snapshot(ledger_db):
    report = citation_check.check_report(citations_of(DNS)[0], citation_check.load_authoritative_index())
    result = citation_provenance.assess(report, object())
    assert statuses(result) == ["unverifiable"] and not result.scope_complete


def test_assess_without_a_snapshot_is_unverifiable():
    report = citation_check.check_report(citations_of(DNS)[0], citation_check.load_authoritative_index())
    assert statuses(citation_provenance.assess(report, None)) == ["unverifiable"]


def test_a_report_checked_against_another_fingerprint_is_not_trusted(ledger_db):
    mine = retrieve(DNS)
    snapshot = store.load_provenance_scope(scope(low=mine, high=mine), path=ledger_db)
    report = citation_check.check_report(citations_of(DNS)[0], citation_check.load_authoritative_index())
    tampered = dataclasses.replace(snapshot, fingerprint="a" * 64)
    result = citation_provenance.assess(report, tampered)
    assert statuses(result) == ["unverifiable"] and result.findings[0].provenance_reason == "fingerprint_mismatch"
