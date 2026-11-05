"""Issue #23: a rejected MCP tool call must never echo the caller's argument values.

`mcp` 2.3.0 turns a pydantic `ValidationError` into `Error executing tool <name>: <pydantic text>`, and that text carries
`input_value=<what the caller sent>` (for a missing argument, the whole argument object). It also answered an unknown
tool with `Unknown tool: <name>` and our own unexpected-argument check listed the caller's keys. Each of these copied
caller data into the tool result, from where it reaches agent transcripts and provider-side logs.

Contract pinned here, for every tool, in-process and over the real OAuth/ASGI stack:
- a rejection is one of three fixed templates built only from server-side names (registered tool names and declared
  argument names), never from anything the caller sent;
- a rejected call never runs the tool body and writes one allowlisted `tool_call_rejected` audit row;
- if that audit row cannot be written, the call is still rejected with the same fixed text (never executed);
- valid calls, schemas, OAuth, approval and rollback behave exactly as before.
All secrets below are synthetic sentinels.
"""
import asyncio
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from pydantic import BaseModel

from app import mcp_server, store
from app.mcp_server import mcp
from test_e2e_search_runbooks import live_server, mcp_session_calls  # noqa: F401  (live_server is a fixture)
from test_mcp_auth import client, mcp_session, sse_json, tokens  # noqa: F401  (client is a fixture)

SECRET = "FAKE-SECRET-7f3a-do-not-echo"
LEGACY = ["get_incident", "get_service_metrics", "get_recent_logs", "get_deployment_history", "propose_rollback",
          "get_rollback_proposals", "execute_approved_rollback", "verify_service_health", "assess_remediation",
          "record_no_action"]
# The advertised input schemas of the ten legacy tools, pinned: this issue must not change them.
SCHEMAS = {
    "get_incident": ({"incident_id"}, set()),
    "get_service_metrics": ({"service_id"}, set()),
    "get_recent_logs": ({"service_id"}, set()),
    "get_deployment_history": ({"service_id"}, set()),
    "propose_rollback": ({"incident_id", "target_release", "reason"}, {"incident_id", "target_release", "reason"}),
    "get_rollback_proposals": ({"incident_id"}, set()),
    "execute_approved_rollback": ({"proposal_id"}, {"proposal_id"}),
    "verify_service_health": ({"service_id"}, set()),
    "assess_remediation": ({"incident_id", "target_release"}, {"incident_id", "target_release"}),
    "record_no_action": ({"incident_id", "decision", "reason"}, {"incident_id", "decision", "reason"}),
}
VALID = {
    "get_incident": {"incident_id": "INC-1042"}, "get_service_metrics": {"service_id": "checkout-api"},
    "get_recent_logs": {"service_id": "checkout-api"}, "get_deployment_history": {"service_id": "checkout-api"},
    "propose_rollback": {"incident_id": "INC-1042", "target_release": "v2.4.0", "reason": "timeouts"},
    "get_rollback_proposals": {"incident_id": "INC-1042"}, "execute_approved_rollback": {"proposal_id": "p-1"},
    "verify_service_health": {"service_id": "checkout-api"},
    "assess_remediation": {"incident_id": "INC-1042", "target_release": "v2.4.0"},
    "record_no_action": {"incident_id": "INC-1042", "decision": "needs_more_evidence", "reason": "more"},
}
# Values every legacy parameter rejects (all are str, str | None or a Literal). Each carries the sentinel.
HOSTILE = [{"api_key": SECRET}, [SECRET], 7_331_000_337, True, {"nested": [{"x": SECRET + "\ud800 ‮\x00"}]},
           {"big": SECRET * 20_000}]
LEAK_MARKERS = (SECRET, "7331000337", "input_value", "input_type", "pydantic", "validation error", "Arguments\n")
REJECTED = re.compile(r"(?:[a-z][a-z0-9_]{0,63}|-) reason=(?:unknown_tool|unexpected_arguments|invalid_arguments) "
                      r"fields=(?:-|[a-z][a-z0-9_]{0,63}(?:,[a-z][a-z0-9_]{0,63})*) "
                      r"client=\S+ session=\S+ rpc=\S+")


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.delenv("CLOUDPILOT_REVIEWER_MODE", raising=False)
    store.initialize()


def rows(action=None):
    found, before = [], None
    while page := store.audit_page(before, 100):
        found += page
        before = page[-1]["id"]
    found.sort(key=lambda row: row["id"])
    return [row for row in found if action is None or row["action"] == action]


def payload(result):
    """Dict-returning tools answer with JSON text; list-returning tools with structured {"result": [...]}."""
    if result.structured_content is not None:
        return result.structured_content["result"]
    return json.loads(result.content[0].text)


def assert_clean(text: str):
    for marker in LEAK_MARKERS:
        assert marker not in text, marker


def rejected_in_process(name, arguments) -> str:
    with pytest.raises(ToolError) as caught:
        asyncio.run(mcp.call_tool(name, arguments))
    assert not isinstance(caught.value, UnexpectedToolError)
    return str(caught.value)


def assert_no_side_effects():
    assert store.get_service()["status"] == "degraded"
    assert store.get_proposals() == [] or all(p["status"] == "pending" for p in store.get_proposals())
    assert not store.get_investigation_decisions("INC-1042")
    assert not any(row["action"] in ("proposal_created", "proposal_approved", "rollback_executed",
                                     "investigation_no_action") for row in rows())


# ---- the matrix: every legacy tool x every parameter x hostile values ----------------------------------------------

MATRIX = [(name, param, value) for name in LEGACY for param in sorted(SCHEMAS[name][0]) for value in HOSTILE]


@pytest.mark.parametrize("name, param, value", MATRIX, ids=[f"{n}-{p}-{i % len(HOSTILE)}" for i, (n, p, _) in enumerate(MATRIX)])
def test_a_wrongly_typed_argument_is_rejected_with_a_fixed_message(name, param, value):
    message = rejected_in_process(name, {**VALID[name], param: value})
    assert message == f"Invalid arguments for {name}: {param}"
    assert_clean(message)
    assert rows("tool_call") == []
    [row] = rows("tool_call_rejected")
    assert row["actor"] == "mcp-agent"
    assert row["detail"] == f"{name} reason=invalid_arguments fields={param} client=- session=- rpc=-"
    assert_clean(json.dumps(rows()))
    assert_no_side_effects()


def test_a_missing_argument_never_echoes_the_other_arguments():
    # pydantic reports a missing field with input_value=<the whole argument object>, including valid siblings.
    message = rejected_in_process("propose_rollback", {"incident_id": "INC-1042", "reason": SECRET})
    assert message == "Invalid arguments for propose_rollback: target_release"
    assert_clean(message)
    assert_no_side_effects()


def test_several_invalid_arguments_are_named_in_a_stable_order():
    message = rejected_in_process("assess_remediation", {"target_release": [SECRET], "incident_id": {"k": SECRET}})
    assert message == "Invalid arguments for assess_remediation: incident_id, target_release"


def test_an_invalid_decision_literal_is_still_refused():
    message = rejected_in_process("record_no_action", {"incident_id": "INC-1042", "decision": SECRET, "reason": "x"})
    assert message == "Invalid arguments for record_no_action: decision"
    assert_no_side_effects()


def test_an_unknown_tool_name_is_never_echoed():
    for name in (SECRET, SECRET * 5000, "get_incident ", "decide_proposal", "\ud800" + SECRET, ""):
        message = rejected_in_process(name, {"incident_id": SECRET})
        assert message == "Unknown tool"
    assert len(rows("tool_call_rejected")) == 6
    assert all(row["detail"] == "- reason=unknown_tool fields=- client=- session=- rpc=-"
               for row in rows("tool_call_rejected"))
    assert_clean(json.dumps(rows()))


@pytest.mark.parametrize("name", LEGACY + ["search_runbooks"])
def test_unexpected_argument_names_are_never_echoed(name):
    arguments = {**VALID.get(name, {"query": "DNS resolution failures"}), SECRET: 1, "approve": True}
    message = rejected_in_process(name, arguments)
    accepted = ", ".join(sorted(SCHEMAS[name][0] if name in SCHEMAS else {"query", "category", "k"}))
    assert message == f"Unexpected arguments for {name}; accepted arguments: {accepted}"
    assert_clean(message)
    [row] = rows("tool_call_rejected")
    assert row["detail"] == f"{name} reason=unexpected_arguments fields=- client=- session=- rpc=-"
    assert rows("tool_call") == []
    assert_no_side_effects()


@pytest.mark.parametrize("arguments", [SECRET, [SECRET], 42, None])
def test_non_object_arguments_are_rejected_without_running_the_tool(arguments):
    """The wire layer already refuses non-object `arguments` (-32602, pinned over HTTP below); in-process callers
    such as the evaluation harnesses reach call_tool directly."""
    message = rejected_in_process("get_incident", arguments)
    assert message == "Invalid arguments for get_incident"
    assert rows("tool_call") == []
    [row] = rows("tool_call_rejected")
    assert row["detail"] == "get_incident reason=invalid_arguments fields=- client=- session=- rpc=-"


def test_search_runbooks_still_answers_with_its_own_packet():
    result = asyncio.run(mcp.call_tool("search_runbooks", {"query": {"api_key": SECRET}}))
    assert payload(result)["status"] == "invalid_request"
    assert_clean(result.model_dump_json())
    assert rows("tool_call_rejected") == []


# ---- a failure inside the tool body is not an argument rejection -------------------------------------------------

def test_a_validation_error_raised_by_the_tool_body_stays_a_generic_crash(monkeypatch):
    """The SDK wraps a body crash as UnexpectedToolError; if the crash is itself a pydantic ValidationError it must not
    be relabelled as an argument rejection (the body has already run and been audited)."""
    class Model(BaseModel):
        value: int

    def crash(_service_id):
        Model(value=SECRET)

    monkeypatch.setattr(store, "get_metrics", crash)
    with pytest.raises(UnexpectedToolError) as caught:
        asyncio.run(mcp.call_tool("get_service_metrics", {"service_id": "checkout-api"}))
    assert str(caught.value) == "Error executing tool get_service_metrics"
    assert len(rows("tool_call")) == 1 and rows("tool_call_rejected") == []


# ---- valid calls are unchanged -------------------------------------------------------------------------------------

def test_valid_calls_succeed_and_are_audited_as_before():
    for name in LEGACY:
        result = asyncio.run(mcp.call_tool(name, VALID[name]))
        assert not result.is_error, name
    assert [row["detail"].split(" ", 1)[0] for row in rows("tool_call")] == LEGACY
    assert rows("tool_call_rejected") == []


def test_valid_results_are_identical_to_calling_the_tool_function_directly():
    ctx = SimpleNamespace(headers={}, request_id=None)
    for name in ("get_incident", "get_service_metrics", "get_recent_logs", "get_deployment_history", "assess_remediation"):
        direct = getattr(mcp_server, name)(ctx, **VALID[name])
        assert payload(asyncio.run(mcp.call_tool(name, VALID[name]))) == direct, name


def test_advertised_schemas_are_unchanged():
    tools = {tool.name: tool.input_schema for tool in asyncio.run(mcp.list_tools())}
    assert set(tools) == set(LEGACY) | {"search_runbooks"} and "decide_proposal" not in tools
    for name, (properties, required) in SCHEMAS.items():
        assert set(tools[name]["properties"]) == properties, name
        assert set(tools[name].get("required", [])) == required, name
        assert tools[name]["additionalProperties"] is False


def test_approval_is_still_enforced_after_rejections():
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "timeout regression", actor="local-test")
    for arguments in ({"proposal_id": proposal["id"], "approve": True}, {"proposal_id": [proposal["id"]]},
                      {"proposal_id": {"id": proposal["id"], "approved": True}}):
        rejected_in_process("execute_approved_rollback", arguments)
    result = asyncio.run(mcp.call_tool("execute_approved_rollback", {"proposal_id": proposal["id"]}))
    assert payload(result)["error"] == "approval required"
    assert store.get_service()["status"] == "degraded"
    assert not any(row["action"] in ("proposal_approved", "rollback_executed") for row in rows())


# ---- the rejection audit row ---------------------------------------------------------------------------------------

def test_rejection_audit_failure_still_rejects_and_never_executes(monkeypatch, caplog):
    def broken(*_args, **_kwargs):
        raise RuntimeError(f"disk full {SECRET}")

    monkeypatch.setattr(store, "record_tool_rejection", broken)
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "timeout regression", actor="local-test")
    with caplog.at_level(logging.DEBUG):
        for name, arguments in (("execute_approved_rollback", {"proposal_id": proposal["id"], "approve": True}),
                                ("propose_rollback", {"incident_id": "INC-1042", "target_release": [SECRET], "reason": "x"}),
                                (SECRET, {})):
            message = rejected_in_process(name, arguments)
            assert_clean(message)
            assert "disk full" not in message
    assert rows("tool_call") == [] and rows("tool_call_rejected") == []
    assert [p["status"] for p in store.get_proposals()] == ["pending"]
    assert store.get_service()["status"] == "degraded"
    assert "rejection could not be audited" in caplog.text
    assert SECRET not in caplog.text and "disk full" not in caplog.text


@pytest.mark.parametrize("tool, reason, fields, caller", [
    ("get_incident", "invalid_arguments", ("incident_id",), "client=- session=- rpc=7 FORGED"),
    ("get incident", "invalid_arguments", ("incident_id",), store.NO_CALLER),
    (SECRET, "invalid_arguments", (), store.NO_CALLER),
    ("get_incident", "approved", (), store.NO_CALLER),
    ("get_incident", "invalid_arguments", (SECRET,), store.NO_CALLER),
    ("get_incident", "invalid_arguments", "incident_id", store.NO_CALLER),
    ("get_incident", "invalid_arguments", ("a",) * 17, store.NO_CALLER),
    ("get_incident", "unknown_tool", (), store.NO_CALLER),
    (None, "invalid_arguments", (), store.NO_CALLER),
    ("get_incident", "unexpected_arguments", ("incident_id",), store.NO_CALLER),
])
def test_store_refuses_rejection_rows_outside_the_allowlist(tool, reason, fields, caller):
    with pytest.raises(ValueError) as caught:
        store.record_tool_rejection("mcp-agent", tool, reason, fields, caller)
    assert str(caught.value) in ("Invalid tool rejection audit fields", "Invalid audit caller")
    assert_clean(str(caught.value))
    assert rows("tool_call_rejected") == []


def test_store_writes_an_allowlisted_rejection_row():
    store.record_tool_rejection("mcp-agent", "get_incident", "invalid_arguments", ("incident_id",), store.NO_CALLER)
    store.record_tool_rejection("mcp-agent", None, "unknown_tool", (), store.NO_CALLER)
    details = [row["detail"] for row in rows("tool_call_rejected")]
    assert details == ["get_incident reason=invalid_arguments fields=incident_id client=- session=- rpc=-",
                       "- reason=unknown_tool fields=- client=- session=- rpc=-"]
    assert all(REJECTED.fullmatch(detail) for detail in details)


# ---- concurrency ---------------------------------------------------------------------------------------------------

def test_concurrent_rejections_and_valid_calls_stay_isolated():
    def invoke(n):
        if n % 3 == 0:
            return asyncio.run(mcp.call_tool("get_incident", {"incident_id": "INC-1042"})).is_error
        try:
            asyncio.run(mcp.call_tool("propose_rollback", {"incident_id": "INC-1042", "target_release": {"n": f"{SECRET}-{n}"},
                                                           "reason": "x"}))
        except ToolError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(invoke, range(48)))
    assert results.count(False) == 16
    assert results.count("Invalid arguments for propose_rollback: target_release") == 32
    assert len(rows("tool_call")) == 16 and len(rows("tool_call_rejected")) == 32
    assert_clean(json.dumps(rows()))
    assert_no_side_effects()


# ---- over the real ASGI app with OAuth (raw JSON-RPC) --------------------------------------------------------------

def call_raw(c, headers, name, arguments, request_id=11):
    body = {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return c.post("/mcp", headers=headers, content=json.dumps(body))


@pytest.mark.parametrize("name", LEGACY)
def test_every_legacy_tool_over_http_rejects_without_echo(client, caplog, name):
    headers = mcp_session(client, tokens(client)["access_token"])
    param = sorted(SCHEMAS[name][0])[0]
    with caplog.at_level(logging.DEBUG):
        typed = call_raw(client, headers, name, {**VALID[name], param: {"api_key": SECRET}})
        extra = call_raw(client, headers, name, {**VALID[name], SECRET: 1}, request_id="r-2")
    for response, expected in ((typed, f"Invalid arguments for {name}: {param}"),
                               (extra, f"Unexpected arguments for {name}; accepted arguments: "
                                       f"{', '.join(sorted(SCHEMAS[name][0]))}")):
        assert response.status_code == 200
        assert_clean(response.text)
        result = sse_json(response)["result"]
        assert result["isError"] is True and result["content"] == [{"type": "text", "text": expected}]
    assert SECRET not in caplog.text and "input_value" not in caplog.text
    session = headers["mcp-session-id"][:8]
    assert [row["detail"] for row in rows("tool_call_rejected")] == [
        f"{name} reason=invalid_arguments fields={param} client=cominty-client session={session} rpc=11",
        f"{name} reason=unexpected_arguments fields=- client=cominty-client session={session} rpc=r-2"]
    assert rows("tool_call") == []
    assert_no_side_effects()


def test_unknown_tool_over_http_is_not_echoed_and_is_audited(client):
    headers = mcp_session(client, tokens(client)["access_token"])
    # The request id is a correlation token, stored as sent when it is short and inert (issue #22); the sentinel is
    # only in the tool name and the arguments here.
    response = call_raw(client, headers, SECRET, {"x": SECRET}, request_id="r-unknown")
    result = sse_json(response)["result"]
    assert result["isError"] is True and result["content"] == [{"type": "text", "text": "Unknown tool"}]
    assert_clean(response.text)
    [row] = rows("tool_call_rejected")
    assert row["detail"] == (f"- reason=unknown_tool fields=- client=cominty-client "
                             f"session={headers['mcp-session-id'][:8]} rpc=r-unknown")
    assert SECRET not in json.dumps(rows())


@pytest.mark.parametrize("params", [{"name": "get_incident", "arguments": SECRET},
                                    {"name": "get_incident", "arguments": [SECRET]},
                                    {"name": {"x": SECRET}, "arguments": {}}])
def test_malformed_params_are_refused_by_the_protocol_layer_without_echo(client, params):
    """Pinned SDK behaviour: these never reach call_tool, so they are refused with the fixed JSON-RPC -32602."""
    headers = mcp_session(client, tokens(client)["access_token"])
    body = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": params}
    response = client.post("/mcp", headers=headers, content=json.dumps(body))
    assert sse_json(response)["error"]["code"] == -32602
    assert_clean(response.text)
    assert rows("tool_call") == []


# ---- E2E over a live loopback socket with the official MCP client (OAuth, PKCE, consent) -------------------------

def test_official_client_sees_fixed_rejections_and_valid_calls_still_work(live_server):
    creds, _, _ = live_server
    results, _, _ = asyncio.run(mcp_session_calls(creds, [
        lambda s: s.call_tool("get_incident", {"incident_id": {"api_key": SECRET}}),
        lambda s: s.call_tool("propose_rollback", {"incident_id": "INC-1042", "target_release": [SECRET], "reason": SECRET}),
        lambda s: s.call_tool("propose_rollback", {"incident_id": "INC-1042", "reason": SECRET}),
        lambda s: s.call_tool("get_incident", {}),
    ]))
    texts = [result.content[0].text for result in results[:3]]
    assert texts == ["Invalid arguments for get_incident: incident_id",
                     "Invalid arguments for propose_rollback: target_release",
                     "Invalid arguments for propose_rollback: target_release"]
    assert all(result.is_error for result in results[:3]) and not results[3].is_error
    for result in results:
        assert_clean(result.model_dump_json())
    rejected = rows("tool_call_rejected")
    assert len(rejected) == 3 and all(REJECTED.fullmatch(row["detail"]) for row in rejected)
    assert all(f"client={creds.client_id} " in row["detail"] for row in rejected)
    assert SECRET not in json.dumps(rows())
    assert store.get_proposals() == [] and store.get_service()["status"] == "degraded"


# ---- documented residual: the SDK logs the requested name of an unknown tool ----------------------------------------

def test_unknown_tool_name_reaches_only_one_repr_quoted_sdk_log_line(client, caplog):
    """After our refusal is raised, `MCPServer._handle_call_tool` (mcp 2.3.0, private) logs `Tool %r failed: %r` at
    INFO with the *requested* name. The result and the audit stay clean (above); this pins that the server-local log
    line is the only copy and that %r keeps it on one line, so an SDK change is noticed. Not an argument value."""
    headers = mcp_session(client, tokens(client)["access_token"])
    with caplog.at_level(logging.INFO):
        call_raw(client, headers, f"x\nFORGED-LINE {SECRET}", {}, request_id="r-log")
    carrying = [record for record in caplog.records if SECRET in record.getMessage()]
    assert [(record.name, record.levelno) for record in carrying] == [("mcp.server.mcpserver.server", logging.INFO)]
    assert "\n" not in carrying[0].getMessage() and carrying[0].getMessage().endswith("failed: 'Unknown tool'")


# ---- the rejection audit write never runs on the event loop (review L1) -------------------------------------------

def test_rejection_audit_write_runs_off_the_event_loop(monkeypatch):
    """`call_tool` is async and SQLite writes can wait up to 15 s for the write lock (BEGIN IMMEDIATE). The rejection
    row must be written in a worker thread, like tool bodies, so one refused call cannot stall every MCP session."""
    import threading

    seen = []
    real = store.record_tool_rejection

    def spy(*args, **kwargs):
        seen.append(threading.current_thread() is threading.main_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "record_tool_rejection", spy)
    for name, arguments in (("get_incident", {"incident_id": [SECRET]}), ("get_incident", {SECRET: 1}), (SECRET, {})):
        rejected_in_process(name, arguments)
    assert seen == [False, False, False]  # asyncio.run drives the loop on the main thread
    assert len(rows("tool_call_rejected")) == 3


def test_a_validation_location_outside_the_schema_is_never_named(monkeypatch):
    """Defence in depth (security review, surviving mutant): only declared argument names may appear in the message or
    the audit row, even if a validator reports an error under another location."""
    from mcp.server.mcpserver.utilities.func_metadata import FuncMetadata

    class Undeclared(BaseModel):
        fake_secret_7f3a_field: int

    def failing(_self, _arguments):
        Undeclared(fake_secret_7f3a_field="not an int")

    monkeypatch.setattr(FuncMetadata, "validate_arguments", failing)
    message = rejected_in_process("get_incident", {"incident_id": "INC-1042"})
    assert message == "Invalid arguments for get_incident"
    [row] = rows("tool_call_rejected")
    assert row["detail"] == "get_incident reason=invalid_arguments fields=- client=- session=- rpc=-"
    assert "fake_secret" not in json.dumps(rows())


def test_a_rejection_suppresses_the_chained_validation_text():
    """Independent review of #28 (Low): without `from None` every test above still passed, because the SDK logs only
    str(exc). The suppressed context still holds pydantic's `input_value=<secret>`. Any traceback, `exc_info` log or
    span `record_exception` would print it. Pin the suppression so such a change cannot leak values unnoticed."""
    with pytest.raises(ToolError) as caught:
        asyncio.run(mcp.call_tool("get_incident", {"incident_id": {"api_key": SECRET}}))
    assert str(caught.value) == "Invalid arguments for get_incident: incident_id"
    assert caught.value.__cause__ is None and caught.value.__suppress_context__ is True
    import traceback
    assert SECRET not in "".join(traceback.format_exception(caught.value))
