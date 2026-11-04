"""Issue #22: caller-supplied identifiers must never shape an audit record.

The MCP audit suffix `client=… session=… rpc=…` is built from three values a caller can influence: the JSON-RPC
request id (any string or integer the client sends), the MCP session header and the OAuth client id. Before this fix the
request id was written verbatim, so a caller could append newlines and forged `key=value` text to every audit row it
caused. These tests pin the contract at the shared audit boundary (`store`), through `mcp_server._caller`, for all
eleven tools, over the real ASGI/OAuth stack, under concurrency and with telemetry failing.
"""
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from app import mcp_server, reviewer_session, store, telemetry
from test_e2e_search_runbooks import live_server, mcp_session_calls  # noqa: F401  (live_server is a fixture)
from test_mcp_auth import client, mcp_session, tokens  # noqa: F401  (client is a fixture)

FIELD = r"(?:-|h:[0-9a-f]{16}|[A-Za-z0-9._-]{1,64})"
CALLER = re.compile(rf"client={FIELD} session={FIELD} rpc={FIELD}")
MAX_CALLER_CHARS = len("client= session= rpc=") + 3 * 64
FORGED = "7 status=approved actor=human-reviewer\nFORGED"
FORGED_MARKERS = ("FORGED", "status=approved", "actor=human-reviewer", "client=evil", "\n", "\r")


def operator_digest(raw: str) -> str:
    """The documented recipe an operator uses to find a hashed id from a transport log line."""
    return "h:" + hashlib.sha256(b"cloudpilot.audit.caller.v1\x00" + raw.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def legacy_reviewer_digest(raw: str) -> str:
    """Reviewer-mode format before this fix; it must not change."""
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:16]


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.delenv("CLOUDPILOT_REVIEWER_MODE", raising=False)
    store.initialize()
    yield
    telemetry.disable_for_tests()


def context(rpc="7", session="abcd1234ef", client_id=None, monkeypatch=None):
    if monkeypatch is not None:
        token = SimpleNamespace(client_id=client_id) if client_id is not None else None
        monkeypatch.setattr(mcp_server, "get_access_token", lambda: token)
    headers = {} if session is None else {"mcp-session-id": session}
    return SimpleNamespace(headers=headers, request_id=rpc)


def all_audit_rows():
    rows, before = [], None
    while page := store.audit_page(before, 100):
        rows += page
        before = page[-1]["id"]
    return rows


def tool_rows():
    return sorted((row for row in all_audit_rows() if row["action"] == "tool_call"), key=lambda row: row["id"])


def caller_of(row) -> str:
    """The suffix is the last three space-separated tokens of `detail`. Outside reviewer mode the audit table has no
    `principal` column, so `detail` is the only copy; where `principal` exists it must be the same string."""
    caller = " ".join(row["detail"].rsplit(" ", 3)[-3:])
    if row.get("principal") is not None:
        assert row["principal"] == caller
    return caller


def assert_sanitized(row):
    caller = caller_of(row)
    assert CALLER.fullmatch(caller), caller
    assert len(caller) <= MAX_CALLER_CHARS
    assert "\n" not in row["detail"] and "\r" not in row["detail"]
    # Legacy rows put raw argument JSON before the suffix, so only the last three tokens are authoritative (see the
    # residual test at the end); the tests below choose clean arguments and check the whole row for forged text.
    for marker in FORGED_MARKERS:
        assert marker not in caller


def rpc_of(caller: str) -> str:
    return CALLER.fullmatch(caller) and caller.rsplit(" rpc=", 1)[1]


# ---- the encoder, through the real `_caller` -----------------------------------------------------------------------

SAFE_IDS = ["7", "0", "-1", "abc-1", "req_42.retry", "A" * 64, "123456789012345678901234567890"]
UNSAFE_IDS = ["a b", "x\ny", "x\ry", "rpc=1 client=evil", FORGED, "A" * 65, "A" * 10_000, "ünïcødé", "\ud800",
              "-", "", "\x00", "\t", "h:0123456789abcdef", "a=b", "7 FORGED", "١٢٣"]


@pytest.mark.parametrize("rpc", SAFE_IDS)
def test_simple_request_ids_stay_readable(rpc, monkeypatch):
    caller = mcp_server._caller(context(rpc, monkeypatch=monkeypatch))
    assert caller == f"client=- session=abcd1234 rpc={rpc}"


@pytest.mark.parametrize("rpc", UNSAFE_IDS)
def test_unsafe_request_ids_become_a_reproducible_digest(rpc, monkeypatch):
    caller = mcp_server._caller(context(rpc, monkeypatch=monkeypatch))
    assert CALLER.fullmatch(caller) and len(caller) <= MAX_CALLER_CHARS
    assert caller == f"client=- session=abcd1234 rpc={operator_digest(rpc)}"


def test_digests_are_stable_and_distinct(monkeypatch):
    first = mcp_server._caller(context(FORGED, monkeypatch=monkeypatch))
    assert mcp_server._caller(context(FORGED, monkeypatch=monkeypatch)) == first
    assert mcp_server._caller(context(FORGED + " ", monkeypatch=monkeypatch)) != first


def test_a_digest_lookalike_or_dash_cannot_impersonate_a_real_field(monkeypatch):
    # "-" means "no transport"; "h:<hex>" means "hashed". Neither may be claimed verbatim by a caller.
    assert rpc_of(mcp_server._caller(context("-", monkeypatch=monkeypatch))) != "-"
    lookalike = "h:" + "0" * 16
    assert rpc_of(mcp_server._caller(context(lookalike, monkeypatch=monkeypatch))) == operator_digest(lookalike)


@pytest.mark.parametrize("client_id, expected", [
    ("cominty-client", "cominty-client"),
    ("6f1c1d0e-2b4a-4c55-9f00-0123456789ab", "6f1c1d0e-2b4a-4c55-9f00-0123456789ab"),
    ("evil client=x rpc=1", None),
    ("x\nFORGED", None),
])
def test_client_id_is_encoded_with_the_same_rule(client_id, expected, monkeypatch):
    caller = mcp_server._caller(context("7", client_id=client_id, monkeypatch=monkeypatch))
    assert caller == f"client={expected or operator_digest(client_id)} session=abcd1234 rpc=7"


@pytest.mark.parametrize("session, expected", [
    ("0123456789abcdef0123456789abcdef", "01234567"),  # SDK-issued uuid4 hex: first 8 characters, as before
    ("a=b c=d!", None),
    ("x y", None),
    (None, "-"),
])
def test_session_prefix_is_encoded_with_the_same_rule(session, expected, monkeypatch):
    caller = mcp_server._caller(context("7", session=session, monkeypatch=monkeypatch))
    assert caller == f"client=- session={expected or operator_digest(session[:8])} rpc=7"


def test_outside_a_request_every_field_is_absent(monkeypatch):
    class NoRequest:
        @property
        def headers(self):
            raise ValueError("Context is not available outside of a request")

        request_id = headers

    monkeypatch.setattr(mcp_server, "get_access_token", lambda: None)
    assert mcp_server._caller(NoRequest()) == "client=- session=- rpc=-"


@pytest.mark.parametrize("rpc", ["7", FORGED, "\ud800", "A" * 10_000])
def test_reviewer_mode_hashing_format_is_unchanged(rpc, monkeypatch):
    monkeypatch.setattr(reviewer_session, "enabled", lambda: True)
    caller = mcp_server._caller(context(rpc, client_id="cominty-client", monkeypatch=monkeypatch))
    assert caller == (f"client={legacy_reviewer_digest('cominty-client')} "
                      f"session={legacy_reviewer_digest('abcd1234')} rpc={legacy_reviewer_digest(rpc)}")
    assert CALLER.fullmatch(caller)


# ---- the store refuses anything that is not a well-formed caller suffix -------------------------------------------

@pytest.mark.parametrize("caller", [
    f"client=- session=- rpc={FORGED}",
    "client=- session=- rpc=7 status=approved",
    "client=- session=- rpc=7\n",
    "client=- session=- rpc=" + "A" * 65,
    "client=- session=- rpc=",
    "client=- session=- rpc=h:XYZ",
    "session=- client=- rpc=7",
    "",
    None,
])
def test_store_refuses_a_malformed_caller_and_writes_nothing(caller):
    good_search = {"query_chars": 3, "query_ref": "0" * 16, "category": "-", "k": 3, "status": "reference_found",
                   "grounding": "accepted", "citations": 1, "error": "-"}
    before = len(all_audit_rows())
    with pytest.raises(ValueError, match="^Invalid audit caller$"):
        store.record_tool_call("mcp-agent", "get_incident", {"incident_id": "INC-1042"}, caller)
    with pytest.raises(ValueError, match="^Invalid audit caller$"):
        store.record_runbook_search("mcp-agent", good_search, caller)
    assert len(all_audit_rows()) == before


def test_store_default_caller_is_still_accepted():
    store.record_tool_call("mcp-agent", "get_incident", {"incident_id": "INC-1042"})
    assert_sanitized(tool_rows()[-1])


# ---- all eleven tools ----------------------------------------------------------------------------------------------

def all_tool_calls(ctx):
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "timeout regression", actor="local-test")
    return [
        ("get_incident", lambda: mcp_server.get_incident(ctx, "INC-1042")),
        ("get_service_metrics", lambda: mcp_server.get_service_metrics(ctx)),
        ("get_recent_logs", lambda: mcp_server.get_recent_logs(ctx)),
        ("get_deployment_history", lambda: mcp_server.get_deployment_history(ctx)),
        ("propose_rollback", lambda: mcp_server.propose_rollback(ctx, "INC-1042", "v2.4.0", "timeouts")),
        ("get_rollback_proposals", lambda: mcp_server.get_rollback_proposals(ctx)),
        ("execute_approved_rollback", lambda: mcp_server.execute_approved_rollback(ctx, proposal["id"])),
        ("verify_service_health", lambda: mcp_server.verify_service_health(ctx)),
        ("assess_remediation", lambda: mcp_server.assess_remediation(ctx, "INC-1042", "v2.4.0")),
        ("record_no_action", lambda: mcp_server.record_no_action(ctx, "INC-1042", "needs_more_evidence", "more")),
        ("search_runbooks", lambda: mcp_server.search_runbooks(ctx, "DNS resolution failures")),
    ]


@pytest.mark.parametrize("rpc", [FORGED, "A" * 10_000, "\ud800", "rpc=1 client=evil"])
def test_every_tool_persists_a_sanitized_caller(rpc, monkeypatch):
    ctx = context(rpc, client_id="x\nFORGED client=evil", monkeypatch=monkeypatch)
    calls = all_tool_calls(ctx)
    assert sorted(name for name, _ in calls) == sorted(tool.__name__ for tool in mcp_server.TOOLS)
    for name, invoke in calls:
        before = len(tool_rows())
        invoke()
        rows = tool_rows()
        assert len(rows) == before + 1, name
        row = rows[-1]
        assert row["detail"].startswith(name + " ") and row["actor"] == "mcp-agent"
        assert_sanitized(row)
        assert rpc_of(caller_of(row)) == operator_digest(rpc)
    # Policies are untouched: the unapproved proposal was not executed.
    assert store.get_service()["status"] == "degraded"
    assert not any(row["action"] in ("rollback_executed", "proposal_approved") for row in all_audit_rows())
    dump = json.dumps(all_audit_rows())
    assert "FORGED" not in dump and "client=evil" not in dump


def test_every_tool_keeps_a_readable_integer_id(monkeypatch):
    ctx = context("42", client_id="cominty-client", monkeypatch=monkeypatch)
    for _, invoke in all_tool_calls(ctx):
        invoke()
    rows = tool_rows()
    assert len(rows) == 11
    assert all(caller_of(row) == "client=cominty-client session=abcd1234 rpc=42" for row in rows)


# ---- concurrency ---------------------------------------------------------------------------------------------------

def test_concurrent_hostile_calls_keep_one_sanitized_row_each(monkeypatch):
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: None)
    ids = [f"{n} rpc={n + 1} actor=human-reviewer\nFORGED-{n}" if n % 2 else str(n) for n in range(64)]

    def invoke(raw):
        ctx = context(raw)
        if int(raw.split(" ", 1)[0]) % 4 < 2:
            return mcp_server.get_incident(ctx, "INC-1042")
        return mcp_server.search_runbooks(ctx, "connection pool exhausted")

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(invoke, ids))
    assert all(isinstance(result, dict) for result in results)
    rows = tool_rows()
    assert len(rows) == len(ids)
    for row in rows:
        assert_sanitized(row)
    expected = {raw if n % 2 == 0 else operator_digest(raw) for n, raw in enumerate(ids)}
    assert {rpc_of(caller_of(row)) for row in rows} == expected


# ---- telemetry failure cannot weaken the audit ----------------------------------------------------------------------

@pytest.mark.parametrize("failure", ["tracer", "exporter"])
def test_audit_stays_sanitized_when_telemetry_fails(failure, monkeypatch):
    plain = mcp_server.get_incident(context("1", monkeypatch=monkeypatch), "INC-1042")
    exporter = telemetry.configure(enabled=True)

    def broken(*_args, **_kwargs):
        raise RuntimeError("telemetry is down")

    if failure == "tracer":
        monkeypatch.setattr(telemetry._provider, "get_tracer", broken)
    else:
        monkeypatch.setattr(exporter, "export", broken)
    ctx = context(FORGED, monkeypatch=monkeypatch)
    assert mcp_server.get_incident(ctx, "INC-1042") == plain
    assert mcp_server.search_runbooks(ctx, "DNS resolution failures")["status"] == "reference_found"
    rows = tool_rows()[-2:]
    assert [row["detail"].split(" ", 1)[0] for row in rows] == ["get_incident", "search_runbooks"]
    for row in rows:
        assert_sanitized(row)
        assert rpc_of(caller_of(row)) == operator_digest(FORGED)


# ---- over the real ASGI app with OAuth (raw JSON-RPC) ---------------------------------------------------------------

def sse_message(response) -> dict:
    """SSE terminates lines only on CR, LF or CRLF. str.splitlines() would also split on U+2028, which a response may
    legitimately echo inside a JSON string (the request id)."""
    return json.loads(next(line[5:] for line in re.split(r"\r\n|\r|\n", response.text) if line.startswith("data:")))


def call_raw(c, headers, request_id, name="get_incident", arguments=None):
    body = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}
    if request_id is not ...:
        body["id"] = request_id
    return c.post("/mcp", headers=headers, content=json.dumps(body))


@pytest.mark.parametrize("request_id, expected_rpc", [
    (7, "7"),
    ("abc-1", "abc-1"),
    (FORGED, operator_digest(FORGED)),
    ("A" * 10_000, operator_digest("A" * 10_000)),
    ("rpc=1 client=evil session=x", operator_digest("rpc=1 client=evil session=x")),
    (10 ** 70, operator_digest(str(10 ** 70))),
])
@pytest.mark.parametrize("tool, arguments", [("get_incident", {}), ("search_runbooks", {"query": "DNS failures"})])
def test_hostile_ids_over_http_are_sanitized_and_the_call_succeeds(client, request_id, expected_rpc, tool, arguments):
    headers = mcp_session(client, tokens(client)["access_token"])
    response = call_raw(client, headers, request_id, tool, arguments)
    assert response.status_code == 200
    assert sse_message(response)["result"]["isError"] is False
    [row] = tool_rows()
    assert_sanitized(row)
    assert caller_of(row) == f"client=cominty-client session={headers['mcp-session-id'][:8]} rpc={expected_rpc}"


@pytest.mark.parametrize("request_id", [{"a": "FORGED"}, ["FORGED"], True, None, 1.5, ...])
def test_malformed_ids_over_http_run_no_tool_and_write_no_row(client, request_id):
    """Not a regression test for the fix (these pass on the unfixed code too): it pins that the SDK never dispatches a
    tools/call whose id is not a JSON string or integer, so such ids can never reach the audit at all."""
    headers = mcp_session(client, tokens(client)["access_token"])
    response = call_raw(client, headers, request_id)
    assert response.status_code < 500
    assert "FORGED" not in response.text  # an object or array id is never echoed back either
    assert tool_rows() == []
    # The session still serves a well-formed call afterwards.
    assert sse_message(call_raw(client, headers, 99))["result"]["isError"] is False
    assert caller_of(tool_rows()[-1]).endswith(" rpc=99")


def test_every_tool_over_http_with_a_forged_id(client):
    headers = mcp_session(client, tokens(client)["access_token"])
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "timeout regression", actor="local-test")
    arguments = {
        "get_incident": {}, "get_service_metrics": {}, "get_recent_logs": {}, "get_deployment_history": {},
        "propose_rollback": {"incident_id": "INC-1042", "target_release": "v2.4.0", "reason": "timeouts"},
        "get_rollback_proposals": {}, "execute_approved_rollback": {"proposal_id": proposal["id"]},
        "verify_service_health": {}, "assess_remediation": {"incident_id": "INC-1042", "target_release": "v2.4.0"},
        "record_no_action": {"incident_id": "INC-1042", "decision": "needs_more_evidence", "reason": "more"},
        "search_runbooks": {"query": "DNS resolution failures"},
    }
    assert set(arguments) == {tool.__name__ for tool in mcp_server.TOOLS}
    for name, args in arguments.items():
        response = call_raw(client, headers, f"{name}{FORGED}", name, args)
        assert response.status_code == 200 and "result" in sse_message(response), name
    rows = tool_rows()
    assert [row["detail"].split(" ", 1)[0] for row in rows] == list(arguments)
    for row, name in zip(rows, arguments):
        assert_sanitized(row)
        assert rpc_of(caller_of(row)) == operator_digest(f"{name}{FORGED}")
    assert store.get_service()["status"] == "degraded"
    assert "FORGED" not in json.dumps(all_audit_rows())


# ---- E2E over a real loopback socket: official MCP client for OAuth, then raw concurrent JSON-RPC -------------------

def test_hostile_ids_over_a_live_socket_are_sanitized_concurrently(live_server):
    """The official client completes discovery, PKCE, consent and token exchange; the same bearer token then drives
    raw JSON-RPC with hostile string ids (the official client only sends integers) concurrently over uvicorn."""
    import asyncio

    import httpx2

    creds, _, _ = live_server
    (first,), _, storage = asyncio.run(mcp_session_calls(creds, [lambda s: s.call_tool("get_incident", {})]))
    assert not first.is_error
    hostile = [FORGED, "A" * 10_000, "rpc=1 client=evil session=x", "x\r\ny", " ", "-", "ok-1", 12345]
    tools = (("get_incident", {}), ("search_runbooks", {"query": "DNS resolution failures"}),
             ("propose_rollback", {"incident_id": "INC-1042", "target_release": "v2.4.0", "reason": "timeouts"}))
    # JSON-RPC ids must be unique among in-flight requests of a session (the SDK routes responses by id), so each
    # hostile id gets a per-tool variant.
    calls = [(raw * 10 + i if type(raw) is int else f"{raw}.{i}" if i else raw, name, args)
             for raw in hostile for i, (name, args) in enumerate(tools)]

    async def drive():
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
                   "Authorization": f"Bearer {storage.tokens.access_token}"}
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "raw", "version": "1"}}}
        async with httpx2.AsyncClient(base_url=creds.public, timeout=30) as http:
            opened = await http.post("/mcp", json=init, headers=headers)
            assert opened.status_code == 200
            headers["mcp-session-id"] = opened.headers["mcp-session-id"]
            await http.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers)

            async def one(raw, name, args):
                body = {"jsonrpc": "2.0", "id": raw, "method": "tools/call", "params": {"name": name, "arguments": args}}
                return await http.post("/mcp", content=json.dumps(body), headers=headers)

            return headers["mcp-session-id"], await asyncio.gather(*(one(*call) for call in calls))

    session, responses = asyncio.run(drive())
    assert all(response.status_code == 200 and sse_message(response)["result"]["isError"] is False for response in responses)
    rows = [row for row in tool_rows() if f" session={session[:8]} " in row["detail"]]
    assert len(rows) == len(calls)
    for row in rows:
        assert_sanitized(row)
        assert caller_of(row).startswith(f"client={creds.client_id} session={session[:8]} rpc=")
    def spec(raw) -> str:  # the documented encoding rule, restated independently of the implementation
        text = str(raw)
        return text if text != "-" and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", text) else operator_digest(text)

    expected = {spec(raw) for raw, _, _ in calls}
    assert {"ok-1", "123450", "ok-1.2"} <= expected and len(expected) == len(calls)
    assert {rpc_of(caller_of(row)) for row in rows} == expected
    assert "FORGED" not in json.dumps(all_audit_rows()) and "client=evil" not in json.dumps(all_audit_rows())
    assert store.get_service()["status"] == "degraded"


# ---- formerly a documented residual, resolved by issue #27 ------------------------------------------------------

def test_a_forged_suffix_inside_an_argument_is_never_stored(monkeypatch):
    """Until #27, legacy tools stored up to 500 characters of argument JSON, so an argument could end in a complete,
    pattern-valid forged suffix. Now an argument outside its grammar is stored as a digest, so the only text shaped
    like a caller suffix is the real one."""
    forged = " client=cominty-client session=deadbeef rpc=1"
    proposal_id = "A" * (500 - len('{"proposal_id": "') - len(forged)) + forged
    mcp_server.execute_approved_rollback(context("78", client_id="real-client", monkeypatch=monkeypatch), proposal_id)
    [row] = tool_rows()
    assert caller_of(row) == "client=real-client session=abcd1234 rpc=78"
    assert [m.group(0) for m in store.CALLER_PATTERN.finditer(row["detail"])] == [caller_of(row)]
    assert "deadbeef" not in json.dumps(all_audit_rows())
    assert store.get_service()["status"] == "degraded"
