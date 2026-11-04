import asyncio
import pytest
from app import store
from app.mcp_server import mcp

EXPECTED_TOOLS = {"get_incident","get_service_metrics","get_recent_logs","get_deployment_history",
                  "propose_rollback","get_rollback_proposals","execute_approved_rollback","verify_service_health",
                  "assess_remediation","record_no_action","search_runbooks"}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path,monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH",str(tmp_path/"db.sqlite"))
    store.initialize()


def call(name, **arguments):
    return asyncio.run(mcp.call_tool(name, arguments))


def test_registers_exactly_the_sandbox_tools():
    assert {t.name for t in asyncio.run(mcp.list_tools())} == EXPECTED_TOOLS


def test_decide_proposal_is_never_an_mcp_tool():
    assert "decide_proposal" not in {t.name for t in asyncio.run(mcp.list_tools())}


def test_tool_calls_are_audited_and_gate_holds():
    proposed = call("propose_rollback",incident_id="INC-1042",target_release="v2.4.0",reason="timeout regression")
    assert not proposed.is_error
    pid = store.get_proposals()[0]["id"]
    assert store.get_proposals()[0]["created_by"] == "mcp-agent"
    call("execute_approved_rollback",proposal_id=pid)
    assert store.get_service()["status"] == "degraded"
    tool_calls = [a["detail"] for a in store.audit_log() if a["action"] == "tool_call"]
    assert any(d.startswith("execute_approved_rollback") for d in tool_calls)
    assert any(d.startswith("propose_rollback") for d in tool_calls)


def test_recent_logs_tool_returns_timestamps():
    result = call("get_recent_logs",service_id="checkout-api")
    assert not result.is_error
    logs = result.structured_content["result"]
    assert logs and all(log["at"] for log in logs)


def test_in_process_tool_calls_are_audited_without_transport_identity():
    call("get_incident",incident_id="INC-1042")
    detail = next(a["detail"] for a in store.audit_log() if a["action"] == "tool_call")
    assert detail.endswith("client=- session=- rpc=-")


def test_extra_arguments_are_rejected_before_any_tool_side_effect():
    from mcp.server.mcpserver.exceptions import ToolError
    proposal = store.propose_rollback("INC-1042", "v2.4.0", "timeout mismatch")
    for name, arguments in (
        ("execute_approved_rollback", {"proposal_id": proposal["id"], "approve": True}),
        ("propose_rollback", {"incident_id": "INC-1042", "target_release": "v2.4.0", "reason": "x", "unknown": 1}),
        ("record_no_action", {"incident_id": "INC-1042", "decision": "no_action", "reason": "x", "approve": True}),
    ):
        with pytest.raises(ToolError, match="Unexpected arguments"):
            call(name, **arguments)
    assert store.get_proposals()[0]["status"] == "pending"
    assert not store.get_investigation_decisions("INC-1042")
    assert not any(a["action"] == "proposal_approved" for a in store.audit_log())
    assert all(t.input_schema["additionalProperties"] is False for t in asyncio.run(mcp.list_tools()))


def test_server_logs_carry_utc_timestamps():
    from app.mcp_server import log_config
    import logging, logging.config
    config = log_config()
    formats = [f["fmt"] for f in config["formatters"].values()]
    assert formats and all(f.startswith("%(asctime)s") for f in formats)
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    try:
        logging.config.dictConfig(config)  # library loggers (session ids) propagate to root
        assert all(h.formatter._fmt.startswith("%(asctime)s") for h in root.handlers)
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
