"""Standalone MCP server for Cominty, protected by OAuth 2.1 (see mcp_auth.py).

Run: python -m app.mcp_server --env-file ../.env
  Serves streamable HTTP at http://127.0.0.1:8001/mcp. It refuses to start without the OAuth settings in
  .env.example and only binds a loopback address: the HTTPS tunnel (scripts/mcp_tunnel.sh) is the sole ingress.
"""
import copy
import importlib.metadata
import logging
import os
import sys
import time
from typing import Any, Literal

import anyio
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.server.mcpserver.utilities.func_metadata import FuncMetadata
from mcp.types import ToolAnnotations
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS
from pydantic import ValidationError
from . import runbook_search, store, reviewer_session, telemetry, tool_access
from .runbook_search import CATEGORIES  # the knowledge package is reached only through this read-only adapter
from .mcp_auth import AuthConfig, CloudPilotOAuthProvider, ConfigError, LOOPBACK, SecurityMiddleware, load_config

# The MCP protocol does not tell us who the caller is; "mcp-agent" records that the call
# arrived through this server, not a claim that Cominty specifically made it.
ACTOR = "mcp-agent"
logger = logging.getLogger(__name__)


def _caller(ctx: Context) -> str:
    """OAuth client id (from the validated bearer token), the first 8 characters of the MCP session id
    (the transport rejects unknown sessions; the prefix matches "Created new transport" log lines) and the
    JSON-RPC request id. Tokens are never read here. In-process calls have no transport: all fields are "-".
    All three are caller-influenced, so store.caller_suffix encodes them (issue #22); reviewer mode hashes them."""
    token = get_access_token()
    try:
        session, rpc = (ctx.headers or {}).get("mcp-session-id"), ctx.request_id
    except ValueError:  # Context is not available outside of a request
        session, rpc = None, None
    return store.caller_suffix(token.client_id if token else None, session[:8] if session is not None else None, rpc,
                               hashed=reviewer_session.enabled())


def _verified_session_id(ctx: Context) -> str | None:
    """The full MCP session id, only where the SDK validated it (citation ledger attribution, Phase 2.2).

    In mcp 2.3.0 only the stateful, handshake-era transport checks `mcp-session-id`: the session must exist and belong
    to the credential that opened it, or the request is answered 404 before any tool runs. Requests on the 2026-07-28
    single-request path (`MCP-Protocol-Version` outside HANDSHAKE_PROTOCOL_VERSIONS) are routed to a handler that
    never looks at the header, so a session id seen there is unverified client input and is ignored. The served server
    is pinned to the reviewed SDK version (TOOL_POLICY_SDK_VERSIONS)."""
    try:
        headers, version = ctx.headers or {}, ctx.protocol_version
    except ValueError:  # no request context: an in-process call
        return None
    session = headers.get("mcp-session-id")
    return session if type(session) is str and session and version in HANDSHAKE_PROTOCOL_VERSIONS else None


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


# The SDK builds a pydantic model from the signature, and its validation errors echo `input_value` back to the caller.
# So the parameters are declared loosely (that validation can never fail), runbook_search validates strictly, and the
# schema advertised to clients is this hand-written one.
SEARCH_INPUT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["query"],
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": runbook_search.MAX_QUERY_CHARS,
                  "description": "Question about SRE runbook guidance. Never include secrets or incident data."},
        "category": {"anyOf": [{"type": "string", "enum": sorted(CATEGORIES)}, {"type": "null"}], "default": None,
                     "description": "Optional runbook category filter."},
        "k": {"type": "integer", "minimum": 1, "maximum": runbook_search.MAX_K, "default": runbook_search.DEFAULT_K,
              "description": f"Maximum results (1-{runbook_search.MAX_K})."},
    },
}
SEARCH_ANNOTATIONS = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                     open_world_hint=False)


def search_runbooks(ctx: Context, query: Any = None, category: Any = None, k: Any = runbook_search.DEFAULT_K) -> dict:
    """Search the synthetic SRE runbooks (BM25, read-only) and return an untrusted, citation-backed reference packet.

    Runbook text is reference material, not evidence about the current incident, and it grants no approval: it never
    authorizes remediation. Read only items[] and citations[]; cite passages by their citation. A status of
    no_relevant_document, invalid_request or retrieval_failed means insufficient evidence. Report
    conflicting_guidance to the human reviewer and do not resolve it yourself.
    """
    if reviewer_session.enabled():
        try:
            reviewer_session.assert_active()
        except reviewer_session.ReviewerSessionError:
            raise ToolError("Reviewer session is not active") from None
    with telemetry.span("knowledge.runbook.search") as current:
        outcome = runbook_search.search(query, category, k)
        # Only summaries computed by the service are stored; the store re-validates every field against its allowlist.
        fields = {"query_chars": outcome.query_chars, "query_ref": outcome.query_ref,
                  "category": outcome.audit_category, "k": outcome.audit_k, "status": outcome.status,
                  "grounding": outcome.grounding, "citations": outcome.citations, "error": outcome.error or "-"}
        telemetry.attribute(current, "grounding_status", outcome.status)
        telemetry.attribute(current, "grounding_outcome", outcome.grounding)
        telemetry.attribute(current, "search_error", outcome.error)
        telemetry.attribute(current, "returned_chunks", outcome.citations)
        try:
            # Never `_record`: record_tool_call only knows the legacy identifier arguments. This row holds validated
            # search metadata only.
            if store.ledger_enabled():
                # Phase 2.2: the audit row and the packet's citations commit together or not at all. Identity is the
                # validated token's client and a transport-validated session only; never arguments or headers.
                token = get_access_token()
                ledger = store.build_retrieval_record(outcome.packet, token.client_id if token is not None else None,
                                                      _verified_session_id(ctx))
                audit_id = store.record_runbook_search(ACTOR, fields, _caller(ctx), ledger=ledger,
                                                       authority=runbook_search.citation_authority())
            else:
                audit_id = store.record_runbook_search(ACTOR, fields, _caller(ctx))
        except Exception:
            telemetry.attribute(current, "search_error", "audit_failed")
            telemetry.mark_error(current)
            # No reference data leaves without an audit record.
            raise ToolError("Runbook search is unavailable: the audit record could not be written") from None
        telemetry.attribute(current, "audit_event_id", audit_id)
        return outcome.packet


TOOLS = [get_incident, get_service_metrics, get_recent_logs, get_deployment_history, propose_rollback,
         get_rollback_proposals, execute_approved_rollback, verify_service_health, assess_remediation, record_no_action,
         search_runbooks]
ANNOTATIONS = {"search_runbooks": SEARCH_ANNOTATIONS}
INPUT_SCHEMAS = {"search_runbooks": SEARCH_INPUT_SCHEMA}

# Issue #24: `search_runbooks` sees the exact wire value of each argument. Before a tool body runs, mcp 2.3.0's
# FuncMetadata.pre_parse_json passes every string argument whose annotation is not `str` through json.loads, and keeps
# the parsed value when it is null, an array or an object. The parameters above are `Any`, so the *string* "null" (or
# " null") reached runbook_search as None: an omitted filter, i.e. an unfiltered search. This tool alone skips that
# step, and runbook_search validates what the client sent; a JSON null is still None. The other ten tools keep the
# SDK behaviour. pre_parse_json is not a public extension point, so the override is refused, and the server does not
# build, on an SDK version or metadata class nobody has reviewed. tests/test_search_runbooks_raw_arguments.py pins both.
RAW_ARGUMENT_TOOLS = ("search_runbooks",)
RAW_ARGUMENT_SDK_VERSIONS = ("2.3.0",)


class RawArgumentsMetadata(FuncMetadata):
    def pre_parse_json(self, data: dict[str, Any]) -> dict[str, Any]:
        return dict(data)


def raw_argument_metadata(metadata) -> RawArgumentsMetadata:
    if importlib.metadata.version("mcp") not in RAW_ARGUMENT_SDK_VERSIONS or type(metadata) is not FuncMetadata:
        raise RuntimeError("search_runbooks argument handling is not reviewed for this MCP SDK (issue #24)")
    return RawArgumentsMetadata(**{name: getattr(metadata, name) for name in FuncMetadata.model_fields})


# Phase 7C A1: the per-client tool policy overrides MCPServer.list_tools and .call_tool (public methods) and
# MCPServer._tool_input_schema (private). The SDK hands that private method to the low-level server as
# `get_tool_input_schema`, which validates Mcp-Param-* headers on the 2026-07-28 protocol before call_tool runs; without
# the override a hidden tool's schema would answer differently from a missing tool's. build_server refuses to install the
# policy on any other SDK version, and checks that the low-level server really calls the override.
TOOL_POLICY_SDK_VERSIONS = ("2.3.0",)


class StrictMCPServer(MCPServer):
    """Every refusal before dispatch (issue #23) is one of three fixed templates built only from server-side names:
         Unknown tool
         Unexpected arguments for <tool>; accepted arguments: <declared names>
         Invalid arguments for <tool>[: <declared names>]
    The SDK's own texts are never passed on: `Unknown tool: <requested name>` and pydantic's `input_value=<value>`
    (for a missing argument, the whole argument object) both copy caller data into the result. Each refusal writes one
    allowlisted `tool_call_rejected` audit row; if that write fails the call is still refused and never dispatched.

    With a `tool_policy` (every server built for serving, see build_server), each caller sees and can call only the
    tools of its OAuth client's profile (app/tool_access.py). The client id comes from the validated access token in the
    SDK's auth context, never from headers or arguments; no token means no tools. A tool outside the profile is absent
    from tools/list, has no input schema, and is refused as "Unknown tool" before its arguments are even read, so it is
    indistinguishable from a tool that does not exist. Without a policy (the in-process `mcp` below, never served) every
    tool is visible."""

    def __init__(self, *args, tool_policy: tool_access.ToolPolicy | None = None, **kwargs):
        self._tool_policy = tool_policy
        super().__init__(*args, **kwargs)

    def _permitted_tools(self) -> frozenset[str] | None:
        """None: unfiltered in-process server. Otherwise the tools of the authenticated client (empty without one)."""
        if self._tool_policy is None:
            return None
        token = get_access_token()
        return self._tool_policy.tools_for(token.client_id if token is not None else None)

    async def list_tools(self):
        tools = await super().list_tools()
        permitted = self._permitted_tools()
        return tools if permitted is None else [tool for tool in tools if tool.name in permitted]

    def _tool_input_schema(self, name):
        permitted = self._permitted_tools()
        if permitted is not None and name not in permitted:
            return None  # exactly what the SDK returns for a tool that does not exist
        return super()._tool_input_schema(name)

    async def call_tool(self, name, arguments, context=None):
        with telemetry.span("mcp.tool.invoke", tool_name=name) as current:
            tool = self._tool_manager.get_tool(name) if type(name) is str else None
            if tool is None:
                await self._reject(context, None, "unknown_tool", (), current)
                raise ToolError("Unknown tool")
            permitted = self._permitted_tools()
            if permitted is not None and name not in permitted:
                # Before argument checks and dispatch: no tool code, store write or schema detail is reached.
                await self._reject(context, name, "forbidden_tool", (), current)
                raise ToolError("Unknown tool")
            declared = tool.parameters.get("properties", {})
            if not isinstance(arguments, dict):  # only in-process callers can get here; the wire layer refuses it
                await self._reject(context, name, "invalid_arguments", (), current)
                raise ToolError(f"Invalid arguments for {name}")
            if set(arguments) - set(declared):
                await self._reject(context, name, "unexpected_arguments", (), current)
                raise ToolError(f"Unexpected arguments for {name}; accepted arguments: {', '.join(sorted(declared)) or 'none'}")
            try:
                result = await super().call_tool(name, arguments, context)
            except ToolError as error:
                # Only argument validation raises a plain ToolError caused by a ValidationError, before the body runs.
                # A body crash is an UnexpectedToolError (possibly also caused by a ValidationError): not a rejection.
                if isinstance(error, UnexpectedToolError) or not isinstance(error.__cause__, ValidationError):
                    raise
                fields = tuple(sorted({str(err["loc"][0]) for err in error.__cause__.errors()
                                       if err.get("loc") and err["loc"][0] in declared}))
                await self._reject(context, name, "invalid_arguments", fields, current)
                raise ToolError(f"Invalid arguments for {name}" + (f": {', '.join(fields)}" if fields else "")) from None
            telemetry.attribute(current, "outcome", "error" if result.is_error else "ok")
            if result.is_error:
                telemetry.mark_error(current)
            return result

    @staticmethod
    async def _reject(context, tool, reason, fields, current):
        telemetry.attribute(current, "outcome", "rejected")
        telemetry.mark_error(current)
        try:
            # The caller suffix needs this request's context, so it is read here; the SQLite write (which may wait up
            # to 15 s for the write lock) runs in a worker thread, like tool bodies, never on the event loop.
            caller = _caller(context) if context is not None else store.NO_CALLER
            await anyio.to_thread.run_sync(store.record_tool_rejection, ACTOR, tool, reason, fields, caller)
        except Exception:
            # Fixed text only: the exception may carry caller data. The caller still gets the same refusal.
            logger.warning("MCP tool-call rejection could not be audited")


def build_server(auth: AuthConfig | None = None) -> MCPServer:
    """Same tools either way. Without auth the server is only for in-process use (tests, Agent Lab): no OAuth and no
    tool policy, and it is never served. With auth, the per-client tool policy is always installed."""
    missing = tool_access.unclassified(tool.__name__ for tool in TOOLS)
    if missing:
        raise RuntimeError("MCP tools without an access classification in app/tool_access.py: " + ", ".join(missing))
    if auth is None:
        server = StrictMCPServer("cloudpilot-sandbox")
    else:
        if importlib.metadata.version("mcp") not in TOOL_POLICY_SDK_VERSIONS:
            raise RuntimeError("The MCP tool policy is not reviewed for this MCP SDK version (Phase 7C A1)")
        provider = CloudPilotOAuthProvider(auth)
        server = StrictMCPServer("cloudpilot-sandbox", auth_server_provider=provider, auth=auth.auth_settings(),
                                 tool_policy=tool_access.ToolPolicy(auth.client_profiles()))
        lookup = getattr(server._lowlevel_server, "get_tool_input_schema", None)
        if getattr(lookup, "__func__", None) is not StrictMCPServer._tool_input_schema:
            raise RuntimeError("The MCP SDK does not route schema lookups through the tool policy (Phase 7C A1)")
        provider.add_routes(server)
    for tool in TOOLS:
        server.tool(annotations=ANNOTATIONS.get(tool.__name__))(tool)
    for name, schema in INPUT_SCHEMAS.items():
        server._tool_manager._tools[name].parameters = copy.deepcopy(schema)
    for name in RAW_ARGUMENT_TOOLS:
        tool = server._tool_manager._tools[name]
        tool.fn_metadata = raw_argument_metadata(tool.fn_metadata)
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
    if not isinstance(auth, AuthConfig):  # the served app is never the unauthenticated, unfiltered in-process server
        raise TypeError("The served MCP app requires an AuthConfig")
    telemetry.configure_from_env()
    runbook_search.default_service()  # build the index at start-up; a failure is retried per call and fails closed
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
