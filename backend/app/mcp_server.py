"""Standalone MCP server for Cominty, protected by OAuth 2.1 (see mcp_auth.py).

Run: python -m app.mcp_server --env-file ../.env
  Serves streamable HTTP at http://127.0.0.1:8001/mcp. It refuses to start without the OAuth settings in
  .env.example and only binds a loopback address: the HTTPS tunnel (scripts/mcp_tunnel.sh) is the sole ingress.
"""
import copy
import hashlib
import logging
import os
import sys
import time
from typing import Literal

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from . import store, reviewer_session, telemetry
from .mcp_auth import AuthConfig, CloudPilotOAuthProvider, ConfigError, LOOPBACK, SecurityMiddleware, load_config

# The MCP protocol does not tell us who the caller is; "mcp-agent" records that the call
# arrived through this server, not a claim that Cominty specifically made it.
ACTOR = "mcp-agent"


def _caller(ctx: Context) -> str:
    """OAuth client id (from the validated bearer token), the first 8 characters of the MCP session id
    (the transport rejects unknown sessions; the prefix matches "Created new transport" log lines) and the
    JSON-RPC request id. Tokens are never read here. In-process calls have no transport: all fields are "-"."""
    token = get_access_token()
    try:
        session, rpc = (ctx.headers or {}).get("mcp-session-id", "-")[:8], ctx.request_id
    except ValueError:  # Context is not available outside of a request
        session, rpc = "-", "-"
    if reviewer_session.enabled():
        # Request IDs and client IDs are untrusted input. Hash before persisting them in the audit.
        digest = lambda value: hashlib.sha256(str(value).encode()).hexdigest()[:16] if value != "-" else "-"
        return f"client={digest(token.client_id if token else '-')} session={digest(session)} rpc={digest(rpc)}"
    return f"client={token.client_id if token else '-'} session={session} rpc={rpc}"


def _record(ctx: Context, tool: str, **arguments):
    store.record_tool_call(ACTOR, tool, arguments, _caller(ctx))


def _incident(incident_id: str | None) -> str:
    if reviewer_session.enabled():
        expected = reviewer_session.assert_active()["incident_id"]
        if incident_id is not None and incident_id != expected:
            raise ToolError("Incident is outside the reviewer session")
        return expected
    return incident_id or "INC-1042"


def _service(service_id: str) -> str:
    if reviewer_session.enabled() and service_id != "checkout-api":
        raise ToolError("Service is outside the reviewer session")
    return service_id


def get_incident(ctx: Context, incident_id: str | None = None) -> dict:
    """Read the status and context of an incident. Read-only."""
    incident_id = _incident(incident_id)
    _record(ctx, "get_incident", incident_id=incident_id)
    return store.get_incident(incident_id) or {"error":"incident not found"}


def get_service_metrics(ctx: Context, service_id: str = "checkout-api") -> dict:
    """Read current checkout health metrics and the 24 h pre-incident baseline; read-only."""
    _service(service_id)
    _record(ctx, "get_service_metrics", service_id=service_id)
    return store.get_metrics(service_id)


def get_recent_logs(ctx: Context, service_id: str = "checkout-api") -> list[dict]:
    """Read up to 20 recent application logs (newest first, UTC timestamps); read-only."""
    _service(service_id)
    _record(ctx, "get_recent_logs", service_id=service_id)
    return store.get_logs(service_id)


def get_deployment_history(ctx: Context, service_id: str = "checkout-api") -> list[dict]:
    """Show recent releases and previously verified stable versions; read-only."""
    _service(service_id)
    _record(ctx, "get_deployment_history", service_id=service_id)
    return store.get_deployments(service_id)


def propose_rollback(ctx: Context, incident_id: str, target_release: str, reason: str) -> dict:
    """Create a rollback proposal in PENDING state; does NOT modify the service."""
    _incident(incident_id)
    _record(ctx, "propose_rollback", incident_id=incident_id, target_release=target_release)
    return store.propose_rollback(incident_id, target_release, reason, actor=ACTOR)


def get_rollback_proposals(ctx: Context, incident_id: str | None = None) -> list[dict]:
    """Check proposal approval state; read-only."""
    incident_id = _incident(incident_id)
    _record(ctx, "get_rollback_proposals", incident_id=incident_id)
    return store.get_proposals(incident_id)


def execute_approved_rollback(ctx: Context, proposal_id: str) -> dict:
    """Execute a rollback ONLY when approved by a human. Unapproved proposals are rejected server-side."""
    _record(ctx, "execute_approved_rollback", proposal_id=proposal_id)
    return store.execute_approved_rollback(proposal_id, actor=ACTOR)


def verify_service_health(ctx: Context, service_id: str = "checkout-api") -> dict:
    """Inspect service health AFTER an action, against the pre-incident baseline; never fabricate verification."""
    _service(service_id)
    _record(ctx, "verify_service_health", service_id=service_id)
    with telemetry.span("service.verify") as current:
        result = store.get_metrics(service_id)
        telemetry.attribute(current, "outcome", result.get("status", "unknown"))
        return result


def assess_remediation(ctx: Context, incident_id: str, target_release: str) -> dict:
    """Read the deterministic rollback suitability check and its evidence references."""
    _incident(incident_id)
    _record(ctx, "assess_remediation", incident_id=incident_id, target_release=target_release)
    return store.get_action_assessment(incident_id, target_release)


def record_no_action(ctx: Context, incident_id: str, decision: Literal["needs_more_evidence", "no_action"], reason: str) -> dict:
    """Record an abstention or diagnostic request; this never changes service health."""
    _incident(incident_id)
    _record(ctx, "record_no_action", incident_id=incident_id, decision=decision)
    return store.record_no_action(incident_id, decision, reason, actor=ACTOR)


TOOLS = [get_incident, get_service_metrics, get_recent_logs, get_deployment_history, propose_rollback,
         get_rollback_proposals, execute_approved_rollback, verify_service_health, assess_remediation, record_no_action]


class StrictMCPServer(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        with telemetry.span("mcp.tool.invoke", tool_name=name) as current:
            tool = self._tool_manager.get_tool(name)
            if tool and isinstance(arguments, dict):
                unexpected = set(arguments) - set(tool.parameters.get("properties", {}))
                if unexpected:
                    raise ToolError(f"Unexpected arguments for {name}: {', '.join(sorted(unexpected))}")
            result = await super().call_tool(name, arguments, context)
            telemetry.attribute(current, "outcome", "error" if result.is_error else "ok")
            if result.is_error:
                current.set_status(telemetry.Status(telemetry.StatusCode.ERROR))
            return result


def build_server(auth: AuthConfig | None = None) -> MCPServer:
    """Same tools either way. Without auth the server is only for in-process use (tests); it is never served."""
    if auth is None:
        server = StrictMCPServer("cloudpilot-sandbox")
    else:
        provider = CloudPilotOAuthProvider(auth)
        server = StrictMCPServer("cloudpilot-sandbox", auth_server_provider=provider, auth=auth.auth_settings())
        provider.add_routes(server)
    for tool in TOOLS:
        server.tool()(tool)
    for tool in server._tool_manager._tools.values():
        tool.parameters["additionalProperties"] = False
    return server


mcp = build_server()


def log_config() -> dict:
    """uvicorn's logging config with a UTC timestamp on every line, so log lines correlate with audit rows."""
    from uvicorn.config import LOGGING_CONFIG
    config = copy.deepcopy(LOGGING_CONFIG)
    for formatter in config["formatters"].values():
        formatter["fmt"] = "%(asctime)s " + formatter["fmt"]
        formatter["datefmt"] = "%Y-%m-%dT%H:%M:%SZ"
    # MCPServer() already ran logging.basicConfig(format="%(message)s") at import, so library lines such as
    # "Created new transport with session ID" would stay untimestamped; this replaces that root handler.
    config["root"] = {"handlers": ["default"], "level": "INFO"}
    return config


def create_http_app(auth: AuthConfig):
    telemetry.configure_from_env()
    app = build_server(auth).streamable_http_app(transport_security=auth.transport_security())
    return SecurityMiddleware(app, auth)


if __name__ == "__main__":
    import uvicorn

    logging.Formatter.converter = time.gmtime
    if len(sys.argv) == 3 and sys.argv[1] == "--env-file":
        from dotenv import load_dotenv  # ships with uvicorn[standard], same loader as uvicorn --env-file
        load_dotenv(sys.argv[2], override=False)
    host = os.getenv("CLOUDPILOT_MCP_HOST", "127.0.0.1")
    try:
        if host not in LOOPBACK:
            raise ConfigError("CLOUDPILOT_MCP_HOST must be a loopback address; expose the server via the HTTPS tunnel")
        config = load_config()
    except ConfigError as error:
        sys.exit(f"MCP server not started: {error}")
    if reviewer_session.enabled():
        reviewer_session.assert_active()
    store.initialize(os.getenv("CLOUDPILOT_INCIDENT_ID", "INC-1042"))
    print(f"CloudPilot MCP: listening on http://{host}:{config.port}/mcp, public resource {config.resource_url}")
    # OAuth redirects can carry authorization codes in the URL. Keep them out of local access logs.
    uvicorn.run(create_http_app(config), host=host, port=config.port, server_header=False,
                access_log=False, log_config=log_config())
