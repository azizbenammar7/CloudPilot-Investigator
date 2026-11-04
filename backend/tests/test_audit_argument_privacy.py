"""Issue #27: caller-chosen MCP tool arguments must never be stored verbatim in the audit.

Before this fix, `store.record_tool_call` wrote `json.dumps(arguments)[:500]` into `audit.detail` for the 10 legacy MCP
tools, so whatever string a caller put in a type-valid identifier (`incident_id`, `service_id`, `target_release`,
`proposal_id`) was persisted. These tests pin the forward-only format at the store boundary, through every tool
in-process, over the real ASGI/OAuth stack, through the official MCP client over a live socket, under concurrency, when
the audit write fails, and in reviewer mode. All secrets here are synthetic.
"""
import asyncio
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from mcp.server.mcpserver.exceptions import UnexpectedToolError

from app import mcp_server, store, telemetry
from test_e2e_search_runbooks import live_server, mcp_session_calls  # noqa: F401  (live_server is a fixture)
from test_mcp_auth import client, mcp_session, tokens  # noqa: F401  (client is a fixture)

SENTINEL = "FAKE-SECRET-i27-sk_live_0000"
# Every hostile value carries the sentinel, so "the sentinel is absent from every audit column" covers all of them.
HOSTILE = {
    "secret": SENTINEL,
    "newline": f"INC-1042\n{SENTINEL} actor=human-reviewer",
    "carriage_return": f"INC-1042\r{SENTINEL}",
    "line_separator": f"INC-1042 {SENTINEL} ",
    "nel": f"INC-1042\x85{SENTINEL}",
    "lone_surrogate": f"\ud800{SENTINEL}\udfff",
    "key_value": f"INC-1042 status=approved actor=human-reviewer {SENTINEL}=1",
    "forged_suffix": f"{SENTINEL} client=cominty-client session=deadbeef rpc=1",
    "digest_lookalike": f"h:0123456789abcdef.5 {SENTINEL}",
    "json_lookalike": f'{{"incident_id": "INC-1042"}} {SENTINEL}',
    "very_long": SENTINEL + "A" * 10_000,
    "grammar_prefix": f"INC-1042{SENTINEL}",
    "unicode_digits": "INC-١٢" + SENTINEL,
}
# The strict grammars, restated independently of the implementation.
VALID = {
    "incident_id": ["INC-1042", "INC-2043", "INC-1", "INC-12345678", "INC-R-0A1B2C3D"],
    "service_id": ["checkout-api"],
    "target_release": ["v2.4.0", "v3.1.0", "v10.20.300"],
    "proposal_id": ["prop-0123456789", "prop-abcdef0123"],
    "decision": ["needs_more_evidence", "no_action"],
}
NOT_IN_GRAMMAR = {
    "incident_id": ["inc-1042", "INC-", "INC-123456789", "INC-R-0a1b2c3d", "INC-1042 ", " INC-1042", "",
                    "INC-1042\n", "INC-\u0661\u0662", "INC-\uff11"],
    "service_id": ["checkout-api ", "Checkout-API", "payments-api", "checkout", ""],
    "target_release": ["2.4.0", "v2.4", "v2.4.0-rc1", "V2.4.0", "v12345.0.0", ""],
    "proposal_id": ["prop-012345678", "prop-0123456789a", "prop-ABCDEF0123", "PROP-0123456789", ""],
    "decision": ["approve", "No_action", ""],
}
ARGUMENTS = {
    "get_incident": ("incident_id",), "get_service_metrics": ("service_id",), "get_recent_logs": ("service_id",),
    "get_deployment_history": ("service_id",), "propose_rollback": ("incident_id", "target_release"),
    "get_rollback_proposals": ("incident_id",), "execute_approved_rollback": ("proposal_id",),
    "verify_service_health": ("service_id",), "assess_remediation": ("incident_id", "target_release"),
    "record_no_action": ("decision", "incident_id"),
}
LEGACY = list(ARGUMENTS)
FIELD = r"(?:-|h:[0-9a-f]{16}|[A-Za-z0-9._-]{1,64})"
CALLER = rf"client={FIELD} session={FIELD} rpc={FIELD}"
VALUE = r"(?:INC-[0-9]{1,8}|INC-R-[0-9A-F]{8}|checkout-api|v[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}|prop-[0-9a-f]{10}|" \
        r"needs_more_evidence|no_action|h:[0-9a-f]{16}\.[0-9]{1,5})"


def detail_pattern(tool: str) -> re.Pattern:
    return re.compile(re.escape(tool) + "".join(f" {name}=({VALUE})" for name in ARGUMENTS[tool]) + f" ({CALLER})")


def operator_digest(raw: str) -> str:
    """The documented recipe an operator uses to recompute a handle from a value they already hold."""
    data = b"cloudpilot.audit.argument.v1\x00" + raw.encode("utf-8", "surrogatepass")
    return "h:" + hashlib.sha256(data).hexdigest()[:16] + f".{min(len(raw), 99_999)}"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.delenv("CLOUDPILOT_REVIEWER_MODE", raising=False)
    store.initialize()
    yield
    telemetry.disable_for_tests()


def all_audit_rows():
    rows, before = [], None
    while page := store.audit_page(before, 100):
        rows += page
        before = page[-1]["id"]
    return rows


def tool_rows():
    return sorted((row for row in all_audit_rows() if row["action"] == "tool_call"), key=lambda row: row["id"])


def persisted() -> str:
    """Every column of every audit row, as stored."""
    return json.dumps(all_audit_rows(), ensure_ascii=False)


def assert_no_sentinel():
    dump = persisted()
    assert SENTINEL not in dump and "sk_live" not in dump


def context(rpc="7"):
    return SimpleNamespace(headers={}, request_id=rpc)


def invoke(tool: str, values: dict, ctx=None):
    """Call the tool body in-process with the given identifier values (and a fixed free-text reason)."""
    ctx = ctx or context()
    fn = getattr(mcp_server, tool)
    extra = {"reason": "synthetic"} if tool in ("propose_rollback", "record_no_action") else {}
    return fn(ctx, **values, **extra)


def invoke_tolerant(tool: str, values: dict, ctx=None):
    """A hostile identifier can make the tool body fail after the audit row is written (SQLite refuses a lone
    surrogate as a query parameter). The row is what these tests inspect, so a body failure is tolerated here."""
    try:
        return invoke(tool, values, ctx)
    except Exception as error:  # noqa: BLE001
        assert SENTINEL not in str(error)
        return None


def valid_values(tool: str) -> dict:
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "timeout regression", actor="local-test")
    defaults = {"incident_id": "INC-1042", "service_id": "checkout-api", "target_release": "v2.4.0",
                "proposal_id": proposal["id"], "decision": "needs_more_evidence"}
    return {name: defaults[name] for name in ARGUMENTS[tool]}


# ---- store boundary ------------------------------------------------------------------------------------------------

def test_tool_map_covers_every_legacy_tool():
    assert set(ARGUMENTS) | {"search_runbooks"} == {tool.__name__ for tool in mcp_server.TOOLS}
    assert store.TOOL_CALL_ARGUMENTS == ARGUMENTS


@pytest.mark.parametrize("name, value", [(name, value) for name, values in VALID.items() for value in values])
def test_documented_identifiers_stay_readable(name, value):
    tool = next(tool for tool, names in ARGUMENTS.items() if names == (name,) or name in names)
    values = {other: VALID[other][0] for other in ARGUMENTS[tool]} | {name: value}
    store.record_tool_call("mcp-agent", tool, values)
    [row] = tool_rows()
    assert row["detail"] == f"{tool} " + " ".join(f"{n}={values[n]}" for n in ARGUMENTS[tool]) + " client=- session=- rpc=-"


@pytest.mark.parametrize("name, value", [(name, value) for name, values in NOT_IN_GRAMMAR.items() for value in values])
def test_values_outside_the_grammar_become_a_reproducible_handle(name, value):
    tool = next(tool for tool, names in ARGUMENTS.items() if name in names)
    values = {other: VALID[other][0] for other in ARGUMENTS[tool]} | {name: value}
    store.record_tool_call("mcp-agent", tool, values)
    [row] = tool_rows()
    assert f" {name}={operator_digest(value)} " in row["detail"]
    assert detail_pattern(tool).fullmatch(row["detail"]), row["detail"]


@pytest.mark.parametrize("kind", sorted(HOSTILE))
@pytest.mark.parametrize("tool", LEGACY)
def test_hostile_values_never_reach_any_audit_column(tool, kind):
    raw = HOSTILE[kind]
    values = {name: raw for name in ARGUMENTS[tool]}
    store.record_tool_call("mcp-agent", tool, values, "client=c1 session=s1 rpc=9")
    [row] = tool_rows()
    match = detail_pattern(tool).fullmatch(row["detail"])
    assert match, row["detail"]
    assert match.groups()[:-1] == tuple(operator_digest(raw) for _ in ARGUMENTS[tool])
    assert match.group(match.lastindex) == "client=c1 session=s1 rpc=9"
    # The real caller suffix is the only CALLER-shaped text, so a forged one cannot displace it.
    assert re.findall(CALLER, row["detail"]) == ["client=c1 session=s1 rpc=9"]
    assert row["detail"].isascii() and len(row["detail"]) <= 200
    assert_no_sentinel()


def test_digests_are_stable_distinct_and_domain_separated():
    a, b = operator_digest(SENTINEL), operator_digest(SENTINEL + "x")
    assert store.audit_argument("incident_id", SENTINEL) == a != b
    assert a[2:18] != store.caller_digest(SENTINEL)  # a value and a request id never share a handle
    assert store.argument_digest(SENTINEL) == a[2:18]


def test_every_row_is_bounded_even_with_maximal_handles_and_caller():
    """The documented bound (docs/PHASE_7B_RUNBOOK_SEARCH.md section 5): the longest tool name, two maximal handles and
    a maximal caller suffix. Found by independent review: assess_remediation, not propose_rollback, is the longest."""
    caller = " ".join(f"{field}={'x' * 64}" for field in ("client", "session", "rpc"))
    for tool in LEGACY:
        store.record_tool_call("mcp-agent", tool, {name: "y" * 200_000 for name in ARGUMENTS[tool]}, caller)
    lengths = {row["detail"].split(" ", 1)[0]: len(row["detail"]) for row in tool_rows()}
    assert all(row["detail"].isascii() for row in tool_rows())
    assert max(lengths.values()) == lengths["assess_remediation"] == 309


def test_the_documented_example_handle_is_reproducible():
    assert store.audit_argument("target_release", "FAKE-SECRET-example-0000") == "h:c2ba07475d1380ea.24"


def test_long_values_record_a_capped_length():
    assert store.audit_argument("proposal_id", "x" * 250_000).endswith(".99999")
    assert store.audit_argument("proposal_id", "").endswith(".0")


@pytest.mark.parametrize("tool, arguments", [
    ("search_runbooks", {"query": "dns"}),
    ("decide_proposal", {"proposal_id": "prop-0123456789"}),
    (SENTINEL, {"incident_id": "INC-1042"}),
    ("get_incident", {}),
    ("get_incident", {"incident_id": "INC-1042", "secret": SENTINEL}),
    ("get_incident", {SENTINEL: "INC-1042"}),
    ("get_incident", {"service_id": "checkout-api"}),
    ("propose_rollback", {"incident_id": "INC-1042"}),
    ("get_incident", {"incident_id": 1042}),
    ("get_incident", {"incident_id": None}),
    ("get_incident", {"incident_id": [SENTINEL]}),
    ("get_incident", ["incident_id"]),
    ("get_incident", None),
])
def test_store_refuses_malformed_payloads_with_a_fixed_error_and_writes_nothing(tool, arguments):
    before = all_audit_rows()
    with pytest.raises(ValueError) as error:
        store.record_tool_call("mcp-agent", tool, arguments)
    assert str(error.value) == "Invalid tool call audit fields"
    assert SENTINEL not in repr(error.value) and error.value.__cause__ is None
    assert all_audit_rows() == before


def test_store_still_refuses_a_forged_caller_before_anything_is_written():
    with pytest.raises(ValueError, match="^Invalid audit caller$"):
        store.record_tool_call("mcp-agent", "get_incident", {"incident_id": "INC-1042"}, f"client=x {SENTINEL}")
    assert tool_rows() == []


# ---- every tool, in-process ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["secret", "newline", "lone_surrogate", "forged_suffix", "very_long", "key_value"])
@pytest.mark.parametrize("tool", LEGACY)
def test_every_tool_body_stores_only_the_encoded_form(tool, kind):
    raw = HOSTILE[kind]
    # decision is a Literal the SDK validates before the body; in-process it is passed through, so test it too.
    invoke_tolerant(tool, {name: raw for name in ARGUMENTS[tool]})
    [row] = tool_rows()
    assert detail_pattern(tool).fullmatch(row["detail"]), row["detail"]
    assert row["detail"].endswith(" client=- session=- rpc=7")
    assert_no_sentinel()
    # Nothing was approved or executed by a hostile identifier.
    assert store.get_service()["status"] == "degraded"
    assert not any(r["action"] in ("rollback_executed", "proposal_approved") for r in all_audit_rows())


@pytest.mark.parametrize("tool", LEGACY)
def test_every_tool_keeps_valid_identifiers_readable(tool):
    # Result equality with the pre-#27 code is pinned by test_mcp_error_redaction (valid results vs direct calls).
    values = valid_values(tool)
    invoke(tool, values)
    row = tool_rows()[-1]
    assert row["detail"] == f"{tool} " + " ".join(f"{n}={values[n]}" for n in ARGUMENTS[tool]) + " client=- session=- rpc=7"


def test_get_incident_default_is_recorded_as_resolved():
    mcp_server.get_incident(context())
    assert tool_rows()[-1]["detail"] == "get_incident incident_id=INC-1042 client=- session=- rpc=7"


# ---- audit write failure -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("tool", LEGACY)
def test_a_failed_audit_write_stops_the_tool_and_leaks_nothing(tool, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError(f"disk I/O error near {SENTINEL}")

    values = valid_values(tool)
    monkeypatch.setattr(store, "_audit", broken)
    before_service, before_proposals = store.get_service(), store.get_proposals()
    with pytest.raises(RuntimeError):
        invoke(tool, values)
    assert store.get_service() == before_service and store.get_proposals() == before_proposals
    assert_no_sentinel()


def test_a_failed_audit_write_over_mcp_is_a_generic_error(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError(SENTINEL)

    monkeypatch.setattr(store, "_audit", broken)
    with pytest.raises(UnexpectedToolError) as error:
        asyncio.run(mcp_server.mcp.call_tool("get_incident", {"incident_id": SENTINEL}))
    assert str(error.value) == "Error executing tool get_incident"
    assert_no_sentinel()


# ---- concurrency ---------------------------------------------------------------------------------------------------

def test_concurrent_hostile_and_valid_calls_each_leave_one_encoded_row():
    values = [HOSTILE[kind] + f"-{n}" if n % 2 else "INC-1042" for n, kind in enumerate(sorted(HOSTILE) * 5)]

    def call(item):
        n, raw = item
        tool = ("get_incident", "assess_remediation", "record_no_action", "get_rollback_proposals")[n % 4]
        args = {name: (raw if name == "incident_id" else VALID[name][0]) for name in ARGUMENTS[tool]}
        return invoke_tolerant(tool, args, context(str(n)))

    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(call, enumerate(values)))
    rows = tool_rows()
    assert len(rows) == len(values)
    for row in rows:
        tool = row["detail"].split(" ", 1)[0]
        match = detail_pattern(tool).fullmatch(row["detail"])
        assert match, row["detail"]
        n = int(match.group(match.lastindex).rsplit("rpc=", 1)[1])
        incident = match.group(ARGUMENTS[tool].index("incident_id") + 1)
        assert incident == ("INC-1042" if n % 2 == 0 else operator_digest(values[n]))
    assert_no_sentinel()


# ---- through the SDK in-process (validation + dispatch) --------------------------------------------------------------

@pytest.mark.parametrize("tool", LEGACY)
def test_in_process_mcp_calls_store_only_the_encoded_form(tool):
    args = {name: HOSTILE["forged_suffix"] for name in ARGUMENTS[tool] if name != "decision"}
    args |= {"decision": "no_action"} if "decision" in ARGUMENTS[tool] else {}
    args |= {"reason": "synthetic"} if tool in ("propose_rollback", "record_no_action") else {}
    asyncio.run(mcp_server.mcp.call_tool(tool, args))
    [row] = tool_rows()
    assert detail_pattern(tool).fullmatch(row["detail"]), row["detail"]
    assert row["detail"].endswith(" client=- session=- rpc=-")
    assert_no_sentinel()


# ---- over the real ASGI app with OAuth -----------------------------------------------------------------------------

def call_raw(c, headers, request_id, name, arguments):
    body = {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return c.post("/mcp", headers=headers, content=json.dumps(body))


def test_every_legacy_tool_over_http_stores_only_the_encoded_form(client):
    headers = mcp_session(client, tokens(client)["access_token"])
    raw = HOSTILE["newline"]
    for n, tool in enumerate(LEGACY):
        args = {name: raw for name in ARGUMENTS[tool] if name != "decision"}
        args |= {"decision": "no_action"} if "decision" in ARGUMENTS[tool] else {}
        args |= {"reason": "synthetic"} if tool in ("propose_rollback", "record_no_action") else {}
        response = call_raw(client, headers, n + 1, tool, args)
        assert response.status_code == 200, tool
    rows = tool_rows()
    assert [row["detail"].split(" ", 1)[0] for row in rows] == LEGACY
    for n, row in enumerate(rows):
        assert detail_pattern(LEGACY[n]).fullmatch(row["detail"]), row["detail"]
        assert row["detail"].endswith(f" session={headers['mcp-session-id'][:8]} rpc={n + 1}")
        assert row["detail"].startswith(f"{LEGACY[n]} ")
    assert_no_sentinel()
    assert store.get_service()["status"] == "degraded"


def test_official_client_over_a_live_socket_stores_only_the_encoded_form(live_server):
    creds, _, _ = live_server
    calls = [lambda s: s.call_tool("get_incident", {"incident_id": HOSTILE["secret"]}),
             lambda s: s.call_tool("propose_rollback", {"incident_id": "INC-1042", "target_release": HOSTILE["key_value"],
                                                        "reason": "synthetic"}),
             lambda s: s.call_tool("get_incident", {"incident_id": "INC-1042"})]
    results, _, _ = asyncio.run(mcp_session_calls(creds, calls))
    assert len(results) == 3 and not results[2].is_error
    rows = tool_rows()
    assert [row["detail"].split(" ", 1)[0] for row in rows] == ["get_incident", "propose_rollback", "get_incident"]
    assert f"get_incident incident_id={operator_digest(HOSTILE['secret'])} client={creds.client_id} " in rows[0]["detail"]
    assert f" target_release={operator_digest(HOSTILE['key_value'])} client=" in rows[1]["detail"]
    assert rows[2]["detail"].startswith(f"get_incident incident_id=INC-1042 client={creds.client_id} ")
    assert_no_sentinel()
    assert store.get_proposals() == []


# Reviewer mode (argument-free `<tool> <caller>` rows, and the same store-boundary refusal) is tested in
# test_reviewer_mode.py, which owns the reviewer-session fixture.


# ---- compatibility -------------------------------------------------------------------------------------------------

def test_consumers_still_read_the_tool_name_first():
    for tool in LEGACY:
        invoke_tolerant(tool, {name: HOSTILE["forged_suffix"] for name in ARGUMENTS[tool]})
    assert [row["detail"].split(" ", 1)[0] for row in tool_rows()] == LEGACY


def test_historical_rows_stay_readable_and_identifiable():
    legacy = 'get_incident {"incident_id": "INC-1042"} client=- session=- rpc=1'
    with store.conn(write=True) as db:
        db.execute("INSERT INTO audit(at,actor,action,detail) VALUES (?,?,?,?)",
                   ("2026-10-23T16:35:00Z", "mcp-agent", "tool_call", legacy))
    invoke("get_incident", {"incident_id": "INC-1042"})
    old, new = tool_rows()
    assert old["detail"] == legacy  # never rewritten
    assert old["detail"].split(" ", 2)[1].startswith("{") and not new["detail"].split(" ", 2)[1].startswith("{")
    assert old["detail"].split(" ", 1)[0] == new["detail"].split(" ", 1)[0] == "get_incident"
