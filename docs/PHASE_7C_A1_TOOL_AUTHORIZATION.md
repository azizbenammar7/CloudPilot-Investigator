# Phase 7C A1: per-client MCP tool authorization

**Status: implemented and tested offline, on loopback only.** This implements option A of ADR-7C-1
(`docs/ADR_7C_1_MCP_TOOL_AUTHORIZATION.md`, merged in PR #31; owner decisions D2, D2a, D2b; issue #25) and is merged
into `main` in PR #32 (`a945edd`). Merging is not deployment. Nothing here changes the operational MCP server, its `.env`, OAuth
registrations, the consent page or the tunnel. The operational server does not run this code until an owner-approved
restart (gate G1). No Cominty call was made.

## Policy

Each tool is classified in `backend/app/tool_access.py` by what its implementation writes (checked in `store.py`, not
taken from older documents):

| Tool | Class | What it changes besides its audit row |
| --- | --- | --- |
| `get_incident`, `get_service_metrics`, `get_recent_logs`, `get_deployment_history` | read | nothing |
| `get_rollback_proposals`, `verify_service_health`, `assess_remediation` | read | nothing |
| `search_runbooks` | read | nothing (no SQLite access in `runbook_search`) |
| `propose_rollback` | write | inserts a pending proposal |
| `execute_approved_rollback` | write | updates proposal, incident and service, only after a human approval |
| `record_no_action` | write | inserts an investigation decision |

| Caller (by OAuth client id in the validated access token) | Tools |
| --- | --- |
| Operator: the pre-registered client (`CLOUDPILOT_MCP_OAUTH_CLIENT_ID`, today's Cominty connection) | all 11, unchanged |
| Knowledge: a `KnowledgeClient` in `AuthConfig.knowledge_clients` | the 8 read tools |
| Any other client, including every dynamically registered (DCR) client | none |
| No authenticated identity on a served server | none |

The operator keeps the same catalog: its OAuth `tools/list` is byte for byte the unfiltered server's catalog on the same
interpreter, and names, order, descriptions, input schemas and annotations are pinned against
`backend/tests/fixtures/mcp_tool_catalog.json`, captured from the code before A1 on Python 3.13. That comparison is byte
for byte on 3.13; on 3.12 only a multi-line description's docstring indentation (which 3.13 strips at compile time) is
normalized, and every other field is still compared exactly. Approval is still
enforced only in `store.execute_approved_rollback`; the policy adds a restriction and never grants anything.

In A1 a knowledge client can only be configured programmatically (the tests do this with synthetic credentials).
`load_config` reads none from the environment, so the operational server has no knowledge client. Adding one is A2:
configuration, consent text that names the client's tool set, and gate G5.

## Where it is enforced

All in `StrictMCPServer` (`backend/app/mcp_server.py`), using the client id from the SDK auth context
(`get_access_token()`), which the SDK fills from our hashed token row after validating the bearer token on every HTTP
request. Headers, tool arguments and token scopes are never consulted.

1. `tools/list`: `list_tools()` drops tools outside the caller's profile, keeping order.
2. `tools/call`: `call_tool()` refuses a tool outside the profile before argument validation, dispatch or any store
   write, with the same `Unknown tool` text as a tool that does not exist. It writes one allowlisted audit row,
   `<tool> reason=forbidden_tool fields=- client=… session=… rpc=…`. Without a token the public dashboard summary shows
   it only as `tool_call_rejected` by `mcp-agent`.
3. Schema lookup: `_tool_input_schema()` returns no schema for a hidden tool. The SDK uses it to validate
   `Mcp-Param-*` headers on the 2026-07-28 protocol before `call_tool` runs; without the override, a tool whose schema
   declares `x-mcp-header` answered a mismatched header with HTTP 400 naming the argument, while a missing tool
   answered `Unknown tool`. None of the 11 schemas declares `x-mcp-header` today, so this closes a latent channel.

Identity and lifetime (`backend/app/mcp_auth.py`):
- `load_access_token` and `load_refresh_token` honour a token only while its client is still configured (or, with DCR
  enabled, still registered). Removing a client revokes its access at once instead of after the 1 h token lifetime.
- Refresh cannot cross clients (the SDK and `load_refresh_token` both check the client id) and keeps the profile.
- The SDK binds each MCP session to the client that opened it; another client's request on that session is a 404.
- DCR stays off unless `CLOUDPILOT_MCP_ALLOW_DCR=1`, and a DCR client gets no tools even then.

The module-level in-process server `mcp_server.mcp` (tests, Agent Lab) has no OAuth and no policy on purpose. It is
never served: `create_http_app` accepts only an `AuthConfig` and always installs the policy.

## SDK dependency

`list_tools` and `call_tool` are public `MCPServer` methods. `_tool_input_schema` is private in `mcp` 2.3.0. The
SDK's provisional message middleware cannot replace it, because the schema lookup runs before middleware.
`build_server` refuses to install the policy on any `mcp` version other than 2.3.0, and refuses to build if the
low-level server's `get_tool_input_schema` is not the override. Tests pin both.

## Adding a tool

Add it to `TOOL_ACCESS` as `read` (the only write is its audit row) or `write` (anything else). `build_server` raises
at import time for an unclassified tool, and `test_every_registered_tool_has_an_explicit_classification` fails, so a
new tool is never silently granted or hidden. A new `read` tool becomes visible to knowledge clients; a new `write`
tool only to the operator. Update the catalog snapshot deliberately in the same change.

## Tests

`backend/tests/test_mcp_tool_authorization.py` (47 tests, 20 of them mutation and control checks of the catalog assertions) drives the served ASGI app through OAuth (authorization code,
PKCE, admin-token consent, token exchange) and MCP over HTTP (2025-06-18 sessions and 2026-07-28 single requests). One
test uses the official MCP Python client over a real loopback socket. Covered: operator catalog snapshot and approval
gate; knowledge list and read calls; every write tool refused with no state change; hidden and missing tools
indistinguishable; prompt injection through runbook queries, tool arguments and spoofed headers against an already
approved proposal; header spoofing; cross-client sessions; refresh; DCR default deny; revocation by configuration;
missing identity; `Mcp-Param-*` probing; refusal audit format. Removing any single enforcement point makes at least one
of these tests fail; this was checked by mutating each in turn.

## Remaining risks and limits

- **Offline only.** The operational MCP server (started 2026-10-28) runs none of this, nor Phase 7B. Restart is G1.
- **Not verified with Cominty**: whether Cominty can hold a second connection with its own client credentials (needed
  for a Cominty knowledge agent), how it reacts to a shorter tool list, and token refresh.
- Granularity is per client, not per token or per run.
- A knowledge client can still read every incident, proposal and runbook through the read tools, and every call (read
  or refused) writes an audit row; there is no rate limit.
- The consent page does not yet name the client's tool set (A2, G5).
- The policy depends on a private SDK method; an SDK upgrade must be reviewed before the version pin is changed.
