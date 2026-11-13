"""Per-client MCP tool authorization (Phase 7C A1, ADR-7C-1 option A).

Every registered MCP tool is classified here by its side effects, read from the implementation:
  READ   the only write is the tool's own audit row (store.record_tool_call / store.record_runbook_search);
  WRITE  the tool changes sandbox state: a proposal, an investigation decision, or the incident and service.
A client gets the tools of exactly one profile, chosen by its OAuth client id from the validated access token:
  OPERATOR   the pre-registered Cominty client: every tool, as before A1. Approval is still enforced in the store.
  KNOWLEDGE  read-only investigation and runbook retrieval: no proposal, no execution, no abstention record.
Any other client id, and a missing identity, gets no tools (default deny).

Adding a tool: add it to TOOL_ACCESS. mcp_server.build_server refuses to build a server with an unclassified tool, and
tests/test_mcp_tool_authorization.py fails, so a new tool is never silently granted to, or hidden from, anyone.
"""
from __future__ import annotations

from collections.abc import Mapping

READ, WRITE = "read", "write"
OPERATOR, KNOWLEDGE = "operator", "knowledge"

TOOL_ACCESS: dict[str, str] = {
    "get_incident": READ,               # store.get_incident
    "get_service_metrics": READ,        # store.get_metrics
    "get_recent_logs": READ,            # store.get_logs
    "get_deployment_history": READ,     # store.get_deployments
    "propose_rollback": WRITE,          # INSERT proposals (pending; cannot execute)
    "get_rollback_proposals": READ,     # store.get_proposals
    "execute_approved_rollback": WRITE,  # UPDATE proposals, incidents, service (only after a human approval)
    "verify_service_health": READ,      # store.get_metrics
    "assess_remediation": READ,         # store.get_action_assessment (deterministic, no writes)
    "record_no_action": WRITE,          # INSERT investigation_decisions
    "search_runbooks": READ,            # runbook_search (no SQLite) + one audit row
}

PROFILES: dict[str, frozenset[str]] = {
    OPERATOR: frozenset(TOOL_ACCESS),
    KNOWLEDGE: frozenset(name for name, access in TOOL_ACCESS.items() if access == READ),
}
NO_TOOLS: frozenset[str] = frozenset()


def unclassified(tool_names) -> list[str]:
    return sorted(set(tool_names) - set(TOOL_ACCESS))


class ToolPolicy:
    """Maps a validated OAuth client id to its permitted tool names. Nothing else is consulted: not headers, not tool
    arguments, not the token's scopes (every token carries the same scope)."""

    def __init__(self, clients: Mapping[str, str]):
        unknown = {profile for profile in clients.values() if profile not in PROFILES}
        if unknown or not all(type(client_id) is str and client_id for client_id in clients):
            raise ValueError("Invalid MCP tool policy configuration")
        self._clients = dict(clients)

    def tools_for(self, client_id: object) -> frozenset[str]:
        if type(client_id) is not str:
            return NO_TOOLS
        profile = self._clients.get(client_id)
        return PROFILES[profile] if profile is not None else NO_TOOLS
