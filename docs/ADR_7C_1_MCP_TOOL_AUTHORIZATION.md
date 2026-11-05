# ADR-7C-1: Least-privilege MCP tool authorization (issue #25)

**Status:** Proposed. Decision record only: no OAuth code, scope, client, consent text or server configuration is
changed by this document. Any implementation is gate **G5** and needs explicit owner approval. G1–G5 are unapproved.
**Date:** 2026-11-05. **Baseline:** `main` at `64f582dc39298f721b5f883178e1408d8a7a774b` (after PR #29), `mcp` 2.3.0.
**Deciders:** repository owner. **Related:** #25, `docs/PHASE_7C_ROADMAP.md` (§3 item 9, §4), `docs/COMINTY_SETUP.md`.

## 1. Context

### 1.1 What the code does today (read from source, not inferred)

| Fact | Where |
| --- | --- |
| One tool scope, `SCOPE = "cloudpilot:tools"`; `ALLOWED_SCOPES = [SCOPE, "offline_access"]` | `backend/app/mcp_auth.py:44-46` |
| The whole `/mcp` endpoint requires `cloudpilot:tools`: `AuthSettings(required_scopes=[SCOPE])`. The SDK's `RequireAuthMiddleware` returns `403 insufficient_scope` for a token without **every** required scope, before any MCP method runs. | `mcp_auth.py:95`; `mcp/server/auth/middleware/bearer_auth.py:125-131` |
| The protected-resource metadata advertises `scopes_supported = required_scopes` = `["cloudpilot:tools"]` | `mcp/server/mcpserver/server.py:1278`; `tests/test_mcp_auth.py:117` |
| Consent always grants `cloudpilot:tools`: requested scopes are filtered to `ALLOWED_SCOPES` and `SCOPE` is inserted if absent | `mcp_auth.py:284-286` |
| Exactly one pre-registered confidential client (`CLOUDPILOT_MCP_OAUTH_CLIENT_ID`), registered with scope `cloudpilot:tools offline_access`. DCR is off unless `CLOUDPILOT_MCP_ALLOW_DCR=1` (and is refused in reviewer mode); DCR clients are limited to `ALLOWED_SCOPES` and the redirect allowlist. | `mcp_auth.py:133-141, 185-206, 97` |
| The authorize handler validates a requested `scope` against the client's registered scopes (`validate_scope`); an absent `scope` passes as `None` | `mcp/server/auth/handlers/authorize.py:184-197`; `mcp/shared/auth.py:177-185` |
| A refresh exchange can only keep or narrow scope: each requested scope must already be on the refresh token; no `scope` means the refresh token's scopes | `mcp/server/auth/handlers/token.py:224-238` |
| Tokens are opaque, hashed at rest, bound to `<public>/mcp` (`validate_token_resource=True`), 1 h access / 30 d rotating refresh | `mcp_auth.py:303-311`; `docs/COMINTY_SETUP.md:37` |
| `tools/list` returns all 11 tools to every authenticated caller; `tools/call` dispatches any of them. `StrictMCPServer.call_tool` already has one pre-dispatch refusal point with a fixed message and an allowlisted `tool_call_rejected` audit row (issue #23). | `backend/app/mcp_server.py` (`StrictMCPServer`) |
| Write-capable tools: `propose_rollback` (creates a PENDING proposal), `execute_approved_rollback` (executes only an approved proposal), `record_no_action` (writes an abstention). `decide_proposal` is never an MCP tool (`tests/test_mcp.py`). Approval is enforced in `store.execute_approved_rollback`. | `mcp_server.py`, `store.py` |
| The audit caller suffix records `client=<OAuth client id> session=<8 chars> rpc=<id>`, encoded (#22). It does **not** record the granted scope. | `store.caller_suffix` |

### 1.2 What is verified about Cominty (and what is not)

- **Externally verified (2026-10-23, TEST UI):** the existing Cominty connection completed discovery, consent and token
  exchange with the pre-registered client, and called the 4 read tools (`CLAUDE.md`, `docs/COMINTY_SETUP.md`).
- **Owner-reported, not tested by us:** Cominty accepts a custom remote MCP URL with automatic auth detection and
  optional OAuth client credentials.
- **Not verified:** which `scope` (if any) Cominty sends at `/authorize`; whether it reads `scopes_supported`; whether it
  refreshes the 1 h access token (never observed); whether it can hold two MCP connections to the same URL with
  different client credentials; whether its UI can disable individual tools on an agent; how it reacts to `403
  insufficient_scope` or to a tool disappearing from `tools/list`.

No option below may *depend* on an unverified Cominty behaviour without an explicit, offline-designed experiment first.

### 1.3 Threat model

Prospective holders of a "read-only" token: an external reviewer, a Phase 7C knowledge-only evaluation agent, CI or a
second evaluation agent. With today's single scope each of them can:
1. create rollback proposals (`propose_rollback`) — audit noise and reviewer confusion, a social-engineering lure;
2. call `execute_approved_rollback` — refused unless a human approved that proposal, but it is a write-capable surface
   and races with a legitimate approval;
3. write abstentions (`record_no_action`) that can mislead an evaluation;
4. see the write tools in `tools/list`, so a prompt-injected agent is offered them.
No authorization bypass is known: approval is server-enforced and `decide_proposal` is not exposed. The gap is least
privilege and evaluation integrity, not approval integrity.

## 2. Decision drivers

Least privilege; no regression of the working Cominty connection (token issuance, refresh, tool list); server-side
enforcement on **both** `tools/list` and `tools/call` (hiding is not authorization); fail closed for unknown clients;
honest audit; small operational surface before the 2026-11-07 deadline; testable offline with the official MCP client.

## 3. Options

### A. Keep the shared scope; add a server-side per-client tool allowlist

`tools/list` and `tools/call` look up the **validated** token's `client_id` (from `get_access_token()`, which comes from
the hashed token row, never from a header) in a static allowlist: the operational client keeps all 11 tools exactly
as today; a new knowledge client gets `{get_incident, get_service_metrics, get_recent_logs, get_deployment_history,
get_rollback_proposals, verify_service_health, assess_remediation, search_runbooks}` or only `{search_runbooks}`;
an unknown client (for example a DCR client) gets an explicit default (recommended: read-only set, or none).

### B. Separate read-only and remediation scopes

Add `cloudpilot:read`; `cloudpilot:tools` keeps read + write. Each tool declares its required scope; `tools/list` filters
and `tools/call` refuses by the token's scopes.

### C. Separate knowledge-only MCP server

A second `MCPServer` built from the same code with only `search_runbooks` (optionally the read tools), its own port,
resource URL (`/mcp-knowledge` or another host), OAuth client and token audience. Write tools are not registered in
that process at all.

## 4. Evaluation

| Criterion | A. Per-client allowlist | B. Read / remediation scopes | C. Knowledge-only server |
| --- | --- | --- | --- |
| Least privilege | Good, per client. Granularity is the client, not the token: one client cannot hold a narrower token for one session. | Good, per token, if clients request the right scope. | Strongest: write tools do not exist in the process; a bug in filtering cannot expose them. |
| Compatibility with Cominty Managed Agents | Nothing changes in what Cominty sends or receives for the existing client. A *second* connection with its own client credentials is needed for a restricted agent: **not verified**. | Depends on Cominty requesting `cloudpilot:read` or our consent mapping client → scope. Which scope Cominty requests is **not verified**; if consent maps by client, B degenerates into A with more moving parts. | A second remote MCP URL in Cominty. Owner-reported as supported for one URL; a second one is **not verified**. |
| Existing client registrations | Unchanged. New: a second pre-registered client (today `AuthConfig` holds exactly one), i.e. a config-schema change. | The existing client's registered scope must include the new scope; consent's "always insert `cloudpilot:tools`" must change, otherwise every token stays write-capable. | Unchanged for the operational server; a separate client and auth DB for the new one. |
| Token issuance and refresh | Unchanged. Refresh keeps scopes (SDK enforces subset); allowlist is evaluated per request, so no token reissue is needed. | Existing tokens carry only `cloudpilot:tools`. `required_scopes` must not become `[cloudpilot:read]`, or every existing token gets `403` until re-consent. Refresh cannot widen, so a client that later needs write must re-consent. Behaviour of Cominty on re-consent: **not verified**. | Independent tokens bound to a different resource (audience), so a knowledge token is useless on the operational server and vice versa (`validate_token_resource=True`). |
| `tools/list` enforcement | Override `list_tools` in `StrictMCPServer`, filter by client. | Same, filter by scope. | Structural: only registered tools are listed. |
| `tools/call` authorization | One check in `StrictMCPServer.call_tool` before dispatch, reusing the #23 fixed-refusal path (`tool_call_rejected reason=forbidden_tool`). | Same check, by scope. | Structural; `Unknown tool` refusal already exists. |
| Accidental write exposure | Risk = allowlist misconfiguration or a new tool added without an allowlist entry. Mitigate: default-deny for unlisted tools on restricted clients, and a test that every registered tool is classified. | Same, plus the consent-insertion bug class (a restricted client silently getting `cloudpilot:tools`). | Lowest; risk moves to "which build/process is exposed through the tunnel". |
| Audit | `client=` already identifies the policy subject; add the refusal row. No new field needed. | The caller suffix lacks scope; a new allowlisted field (or a policy-name token) is needed to explain decisions. | Separate server can share the store; rows need a server marker or the client id to distinguish them. |
| Operational complexity | Low: same process, same tunnel, one more client entry. | Medium: scope semantics, consent text, PRM `scopes_supported`, migration of live tokens. | High: second process, second tunnel or route, second Cominty connection, second preflight. |
| Migration risk | Low. Operational client's behaviour is byte-identical when its allowlist is "all". Rollback = revert. | Medium–high for the live connection (403 or silent write scope, refresh semantics). | Low for the existing connection (untouched); medium for the new deployment. |
| Test coverage needed | Per-client list/call matrix over loopback OAuth with two clients; DCR default; every-tool-classified guard; unchanged existing E2E. | Scope matrix; refresh cannot widen; consent with/without `scope`; PRM; DCR scope allowlist; existing E2E unchanged. | Second server E2E; audience isolation both ways; tool set equality; no write tool registered. |
| Preserves the working Cominty integration | **Yes**, by construction for the existing client. | Only if `required_scopes` and consent stay compatible with existing tokens; needs a live observation to be sure. | **Yes**, operational server untouched. |

## 5. Decision (recommended, pending owner approval under G5)

**Adopt A for the Phase 7C knowledge agent; keep C as the escalation path for any untrusted external party; defer B.**

Rationale:
1. A is the only option that enforces least privilege server-side **without changing anything the existing Cominty
   client sends or receives**: same scope, same consent, same refresh, same 11-tool list.
2. The policy subject is the OAuth `client_id` from the validated token row: unforgeable by the caller, already in the
   audit suffix, and independent of what scope Cominty chooses to request (unknown).
3. B's benefit over A appears only when one client needs tokens of different strengths. That need does not exist yet,
   and B is the option most exposed to unverified Cominty behaviour (requested scope, re-consent, refresh).
4. C is the right answer when the holder is untrusted (an external reviewer with their own agent): no filter to get
   wrong. Its cost (second process, route and connection) is not justified for an owner-controlled evaluation agent.

Non-negotiable properties of the implementation (separate implementation issue, G5):
- enforcement in both `list_tools` and `call_tool`; the call check happens before dispatch and before any store write;
- fixed refusal text (`Tool not available for this client`) and one allowlisted `tool_call_rejected` row with
  `reason=forbidden_tool`; no echo of the tool name if it is not a registered tool (existing `Unknown tool` path);
- the allowlist is code, reviewed in a PR, keyed by configured client ids; restricted clients are default-deny for
  any tool not listed; a test fails if a registered tool is missing from the classification;
- the operational client is configured as "all tools"; its existing E2E, OAuth and reviewer suites stay unchanged;
- unknown or DCR clients: default to the read-only set (or nothing) — owner decision D2a;
- no change to approval enforcement, `decide_proposal` absence, consent, TTLs, redirect allowlist or Host allowlist.

## 6. Consequences

- **Positive:** a knowledge agent cannot create proposals or abstentions even if prompt-injected; evaluation runs become
  clean (any write-tool attempt is an audited refusal, not a state change).
- **Negative:** one more config entry (a second client id/secret in `.env`); per-client, not per-token, granularity.
- **Residual:** a restricted Cominty agent still needs its own Cominty-side connection; Cominty-side tool disablement
  (if it exists) is advisory only.

## 7. Migration and rollback plan (for the later implementation PR)

1. Offline PR: allowlist + checks + tests, behind configuration that defaults to today's behaviour (one client, all
   tools). CI green; existing E2E unchanged.
2. G5 approval: add the second client to `.env` (owner), restart under G1, verify with the official MCP client over
   loopback that client 1 lists 11 tools and client 2 lists the restricted set, and that a forbidden call is refused
   and audited with no state change.
3. Only then G2/G3 for a dedicated Cominty connection using the second client.
4. Rollback: remove the second client from `.env` and restart (G1); the operational client never changed.

## 8. Verification status

| Statement | Status |
| --- | --- |
| Single scope, consent always inserts it, endpoint requires it, refresh cannot widen | **Verified in source** (this repo and installed `mcp` 2.3.0) |
| A per-request check on `get_access_token().client_id` is available inside `call_tool` / `list_tools` | **Verified in source** (`_caller` already reads it) |
| Options A/B/C work end to end | **Not implemented, not tested** |
| Cominty's requested scope, refresh, second connection, per-tool UI toggles | **Not verified** |

## 9. Owner decisions

- **D2 (from the roadmap):** approve A as the enforcement model (G5 when implemented)?
- **D2a:** default for unknown/DCR clients: read-only set or no tools?
- **D2b:** knowledge client set: `search_runbooks` only, or read tools + `search_runbooks`?
- **D2c:** criteria that would trigger C (for example any reviewer outside the owner's control).
