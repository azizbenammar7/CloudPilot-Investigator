# ADR-7C-1: Least-privilege MCP tool authorization (issue #25)

**Status:** Proposed. This is a decision record only. It changes no OAuth code, scope, client, consent text or server
configuration. Any implementation of any option is gate **G5** and needs explicit owner approval. G1–G5 are unapproved.
**Date:** 2026-11-05. **Baseline:** `main` at `64f582dc39298f721b5f883178e1408d8a7a774b` (after PR #29), `mcp` 2.3.0.
**Deciders:** repository owner. **Related:** #25, `docs/PHASE_7C_ROADMAP.md` (§3 item 9, §4), `docs/COMINTY_SETUP.md`.
**Review:** an independent fresh-context review of an earlier draft checked every source claim. Its corrections are
included below: PRM path, `list_tools` evidence, Cominty history, fail-closed default, no-token case, rollback
revocation, consent identity, the scope constraint in option B, gate order, rejection allowlist, and reviewer mode.

## 1. Context

### 1.1 What the code does today (read from source, not inferred)

| Fact | Where |
| --- | --- |
| There is one tool scope, `SCOPE = "cloudpilot:tools"`, and `ALLOWED_SCOPES = [SCOPE, "offline_access"]`. | `backend/app/mcp_auth.py:44-46` |
| The whole `/mcp` endpoint requires `cloudpilot:tools` through `AuthSettings(required_scopes=[SCOPE])`. The SDK's `RequireAuthMiddleware` returns `403 insufficient_scope` for a token that lacks **any** required scope, before any MCP method runs. | `mcp_auth.py:95`; `mcp/server/auth/middleware/bearer_auth.py:125-131`, wired for streamable HTTP in `mcp/server/lowlevel/server.py` |
| Protected-resource metadata advertises `scopes_supported = required_scopes`, which is `["cloudpilot:tools"]`. | streamable-HTTP app: `mcp/server/lowlevel/server.py:836-842`; asserted by `backend/tests/test_mcp_auth.py:117` |
| Consent always grants `cloudpilot:tools`. Requested scopes are filtered to `ALLOWED_SCOPES`, and `SCOPE` is inserted if it is absent. The consent page shows the client name and the scope. For the pre-registered client the name is hard-coded as `client_name="Cominty"`. | `mcp_auth.py:186-191, 238-239, 284-286` |
| There is exactly one pre-registered confidential client (`CLOUDPILOT_MCP_OAUTH_CLIENT_ID`), registered with scope `cloudpilot:tools offline_access`. DCR is off unless `CLOUDPILOT_MCP_ALLOW_DCR=1`, and it is refused in reviewer mode. When enabled, the SDK limits DCR clients to `ALLOWED_SCOPES`, and our `register_client` limits them to the redirect allowlist. DCR client ids are server-generated UUIDs, and DCR accepts public clients (`token_endpoint_auth_method=none`). | `mcp_auth.py:97, 133-141, 185-206`; `mcp/server/auth/handlers/register.py` |
| The authorize handler validates a requested `scope` against the client's registered scopes (`validate_scope`). A request with no `scope` passes as `None`. | `mcp/server/auth/handlers/authorize.py:184-197`; `mcp/shared/auth.py:177-185` |
| A refresh exchange can keep scope or narrow it, never widen it. Each requested scope must already be on the refresh token. A request with no `scope` gets the refresh token's scopes. | `mcp/server/auth/handlers/token.py:224-238` |
| Tokens are opaque and stored as hashes. They are bound to `<public>/mcp` (`validate_token_resource=True`). Access tokens last 1 h; refresh tokens last 30 days and rotate. `load_access_token` checks only hash, kind and expiry, not whether the client is still configured. | `mcp_auth.py:94, 303-311, 344-349`; `docs/COMINTY_SETUP.md:37` |
| `tools/list` returns all 11 tools to every authenticated caller, and `tools/call` dispatches any of them. `StrictMCPServer.call_tool` refuses calls before dispatch with three fixed templates that share one `_reject` helper. That helper writes an allowlisted `tool_call_rejected` row with `reason ∈ {unknown_tool, unexpected_arguments, invalid_arguments}` (issue #23). | `backend/app/mcp_server.py` (`StrictMCPServer`); `store.py:504` |
| `MCPServer.list_tools(self)` receives no request context. A per-client filter there could only read the auth contextvar (`get_access_token()`), which `AuthContextMiddleware` sets per request. `call_tool` already reads it: `_caller`, proven over HTTP by `test_audit_argument_privacy.py` (`client=<id>`). For `list_tools` this is **plausible but untested**. | `mcp/server/mcpserver/server.py:427-430, 516`; `mcp_server.py:_caller` |
| The write-capable tools are `propose_rollback` (creates a PENDING proposal), `execute_approved_rollback` (executes only an approved proposal) and `record_no_action` (writes an abstention). Every tool, read-only ones included, writes an audit row. `decide_proposal` is never an MCP tool (`tests/test_mcp.py`). Approval is enforced in `store.execute_approved_rollback`. | `mcp_server.py`, `store.py:815-841` |
| The audit caller suffix records `client=<OAuth client id> session=<8 chars> rpc=<id>`, encoded (#22). In reviewer mode `client=` is a 16-hex digest instead. The suffix does **not** record the granted scope. | `store.caller_suffix` (`store.py:389-394`) |
| Reviewer mode keeps a separate OAuth DB, requires the fixed Cominty callback, and forbids DCR. `SecurityMiddleware` accepts only loopback peers. That rule cannot tell tunnel traffic from local traffic, because the tunnel connects from 127.0.0.1, so it is **not** a per-client control. The SDK binds an MCP session to its authenticated principal, so a shared session id cannot widen access. | `mcp_auth.py:131-137, 373-383`; `scripts/mcp_tunnel.sh`; `mcp/server/streamable_http_manager.py` |

### 1.2 What is verified about Cominty (and what is not)

- **Externally verified (real Cominty runs, sanitized evidence in `docs/evidence/`):**
  - the 2026-10-23 TEST-UI connection: discovery, consent, token, and 4 read tools;
  - the 2026-10-25 INC-1042 run: 8 tools, **including the rollback path**;
  - the 2026-10-28 INC-2043 evaluation: assessment and abstention tools.

  So the operational client is known to **need** the write-capable tools.
- **Owner-reported, not tested by us:** Cominty accepts a custom remote MCP URL with automatic auth detection and
  optional OAuth client credentials.
- **Not verified:**
  - which `scope` (if any) Cominty sends at `/authorize`, and whether it reads `scopes_supported`;
  - whether it refreshes the 1 h access token (never observed in any run);
  - whether it can request, receive or refresh any scope or permission set other than today's `cloudpilot:tools`;
  - whether it can hold **two** MCP connections to the same URL with different client credentials, or would use DCR
    for a second connection;
  - whether its UI can disable individual tools on an agent;
  - how it reacts to `403 insufficient_scope` or to a tool missing from `tools/list`.

No option may *depend* on an unverified Cominty behaviour without an explicit, offline-designed experiment first.

### 1.3 Threat model

The prospective holders of a "read-only" token are an external reviewer, a Phase 7C knowledge-only evaluation agent,
CI, and a second evaluation agent. With today's single scope each of them can:

1. create rollback proposals (`propose_rollback`). This produces audit noise and reviewer confusion, and the proposals
   can serve as a social-engineering lure;
2. call `execute_approved_rollback`. It is refused unless a human approved that proposal, but it is still a
   write-capable surface, and it can race with a legitimate approval;
3. write abstentions (`record_no_action`) that can mislead an evaluation;
4. see the write tools in `tools/list`, so a prompt-injected agent is offered them;
5. (residual under every option) read every incident and proposal through the read tools, and flood the audit table,
   since every call writes a row and there is no rate limit.

No authorization bypass is known: approval is enforced server-side and `decide_proposal` is not exposed. The gap is
least privilege and evaluation integrity, not approval integrity.

## 2. Decision drivers

- Least privilege.
- No regression of the working Cominty connection: token issuance, refresh, and the tool list.
- Server-side enforcement on **both** `tools/list` and `tools/call`. Hiding a tool is not authorization.
- **Fail closed** for unknown clients and for a missing auth context.
- An honest audit.
- A small operational surface before the 2026-11-07 deadline.
- Testable offline with the official MCP client.

## 3. Options

### A. Keep the shared scope; add a server-side per-client tool allowlist

`tools/list` and `tools/call` look up the **validated** token's `client_id` in a static allowlist. The id comes from
`get_access_token()`, which reads the hashed token row, never a header.
- The operational client keeps all 11 tools, exactly as today.
- A new knowledge client gets either the read set (`get_incident`, `get_service_metrics`, `get_recent_logs`,
  `get_deployment_history`, `get_rollback_proposals`, `verify_service_health`, `assess_remediation`,
  `search_runbooks`) or only `search_runbooks`.
- Any other client gets **no tools**.

### B. Separate read-only and remediation scopes

Add `cloudpilot:read`, and keep `cloudpilot:tools` as read plus write. Each tool declares its required scope.
`tools/list` filters by the token's scopes and `tools/call` refuses by them.

### C. Separate knowledge-only MCP server

A second `MCPServer`, built from the same code, registers only `search_runbooks` (optionally the read tools as well). It
has its own port, resource URL (a distinct host or path), OAuth client and token audience. The write tools are not
registered in that process at all.

## 4. Evaluation

| Criterion | A. Per-client allowlist | B. Read / remediation scopes | C. Knowledge-only server |
| --- | --- | --- | --- |
| Least privilege | Good, per client. Granularity is the client, not the token. | Good, per token, if clients request the right scope. | Strongest: write tools do not exist in the process. |
| Compatibility with Cominty Managed Agents | Nothing changes for the existing client. A restricted agent needs a **second** connection with its own client credentials, which is **not verified**. If Cominty used DCR instead, that agent falls under the default and gets no tools (fail closed). | Depends on Cominty requesting `cloudpilot:read`, which is **not verified**. If consent maps client to scope instead, B degenerates into A with more moving parts. | Needs a second remote MCP URL in Cominty, which is **not verified**. |
| Existing client registrations | Unchanged. New: a second pre-registered client. `AuthConfig` holds exactly one today, so this is a config-schema change. | The existing client's registered scope must include the new scope. Consent's "always insert `cloudpilot:tools`" must change, or every token stays write-capable. | Unchanged for the operational server. The new server gets a separate client and auth DB. |
| Token issuance and refresh | Unchanged. The allowlist is evaluated per request, so no token is reissued. Removing a client must also invalidate its live tokens (§5). | Existing tokens carry only `cloudpilot:tools`. Keeping `required_scopes=[cloudpilot:tools]` would 403 every new read-only token. Switching it to `[cloudpilot:read]` would 403 every existing token. So B forces `required_scopes=[]` or a common base scope, which removes the endpoint-level gate and empties PRM `scopes_supported` unless it is configured separately. Refresh cannot widen scope, so a client that later needs write must re-consent. How Cominty behaves on re-consent is **not verified**. | Independent tokens bound to a different audience. A knowledge token is useless on the operational server and vice versa. |
| Authenticating a second Cominty client | Needs a second pre-registered confidential client, which means a config-schema change. Cominty's ability to hold a second connection with its own credentials is **not verified**. | Needs no second client if one client holds tokens of both strengths, but depends on Cominty requesting a specific scope, which is **not verified**. | A second client against a second resource URL. Cominty's support for a second URL is **not verified**. |
| Revocation | Must reject tokens whose `client_id` is no longer configured. Today `load_access_token` checks only hash, kind and expiry. Grants of a single client can be deleted in `mcp_auth.db` (owner action). | Revoking one scope means revoking the grant. A narrower token can only come from a refresh that requests less, or from re-consent. | Tokens are audience-bound. Stopping the second server revokes all of its access at once, with no effect on the operational server. |
| Audit isolation | Same `audit` table. `client=` (a digest in reviewer mode) separates the rows, and refusals get a new `forbidden_tool` reason. | Same table. A scope field would be needed to explain decisions. | Can use its own database, giving physical isolation, or the shared store with a distinct client id. |
| `tools/list` enforcement | Override `list_tools`. It has no context argument and relies on the auth contextvar, which is untested there (§1.1). | Same mechanism, filtered by scope. | Structural. |
| `tools/call` authorization | One check in `StrictMCPServer.call_tool` before dispatch. | Same check, by scope. | Structural; the existing `Unknown tool` refusal applies. |
| Accidental write exposure | Possible through allowlist misconfiguration, a new tool added without classification, or a missing token treated as "all". Mitigated by default-deny and an every-tool-classified test. | Same risks, plus the consent-insertion bug class. | Lowest. The risk moves to "which process is exposed through the tunnel". |
| Audit | `client=` already names the policy subject. Needs a new rejection reason (§5). | The caller suffix lacks scope, so a new allowlisted field is needed. | Rows need a server marker or a distinct client id. |
| Operational complexity | Low: same process, same tunnel, one more client entry. | Medium: scope semantics, consent text, PRM, and migration of live tokens. | High: a second process, route and Cominty connection, plus a second preflight. |
| Migration risk | Low. The operational client's behaviour is byte-identical when its allowlist is "all". | Medium to high for the live connection. | Low for the existing connection; medium for the new deployment. |
| Test coverage needed | A per-client list and call matrix over loopback OAuth with two clients; the unknown and DCR default; the no-token case; every tool classified; removed-client tokens refused; both the session and stateless HTTP paths; existing E2E unchanged. | A scope matrix; refresh cannot widen scope; consent with and without `scope`; PRM; the DCR scope allowlist; existing E2E unchanged. | Second-server E2E; audience isolation in both directions; tool set equality. |
| Preserves the working Cominty integration | **Yes**, by construction, for the existing client. | Only if `required_scopes` and consent stay compatible, which needs a live observation. | **Yes**: the operational server is untouched. |

## 5. Decision (recommended, pending owner approval under G5)

**Adopt A as the server-side enforcement model. Keep C as the escalation path for any party outside the owner's
control. Defer B.**

Rationale:
1. A is the only option that enforces least privilege server-side **without changing what the existing Cominty client
   sends or receives**: the same scope, refresh and 11-tool list. The client already uses write tools (§1.2).
2. The policy subject is the OAuth `client_id` from the validated token row. The caller cannot forge it, it is already
   in the audit suffix, and it does not depend on which scope Cominty chooses to request, which is unknown.
3. B's advantage over A appears only when one client needs tokens of different strengths. That need does not exist,
   and B is the option most exposed to unverified Cominty behaviour and to the `required_scopes` constraint (§4).
4. C is right when the holder is untrusted: there is no filter to get wrong. Its cost is not justified for an
   owner-controlled evaluation agent.

**Precondition and fallback.** Using A for a *Cominty* knowledge agent depends on a second Cominty connection with its
own client credentials, which is not verified. Before any paid evaluation, an offline-designed connection experiment
(under G2/G3, no paid run) must confirm that the second connection authenticates as the second `client_id`, as seen in
the audit `client=`. If it cannot be confirmed, the fallback is C on a distinct host, or the earlier roadmap's option of
accepting all tools with failure accounting.

Non-negotiable properties of the implementation (a separate implementation issue under G5):
- Enforcement happens in both `list_tools` and `call_tool`. The call check runs before dispatch and before any store
  write.
- **Missing auth context.** `get_access_token() is None` happens only for in-process calls, which are never served. Its
  behaviour is defined explicitly and tested. The `decide_proposal`-absent test keeps running against the unfiltered
  `_tool_manager`, so filtering cannot make it pass vacuously.
- **Default deny.** An unknown or DCR client gets no tools. A restricted client cannot use any tool not on its list. A
  test fails if a registered tool has no classification.
- **Refusal.** A hidden tool is refused exactly like a nonexistent one (`Unknown tool`), so a restricted caller learns
  nothing about hidden tools. Add `forbidden_tool` to `store._REJECTION_REASONS` and its allowlist tests. Test the
  pre-dispatch `Mcp-Param-*` header validation path (stateless HTTP), which can answer `400` before `call_tool`.
- **Revocation.** Removing a client from configuration must also invalidate its live tokens: `load_access_token` or the
  allowlist rejects any `client_id` that is no longer configured. Test that a removed client's still-unexpired access
  token is refused.
- **Consent identity.** The consent page is the only human checkpoint. It must name the specific client and its tool
  set, so the owner can tell which connection they are approving. This is a deliberate, small consent-text change under
  G5 (the earlier draft wrongly said "no consent change").
- **Unchanged:** the operational client is configured as "all tools", and its existing E2E, OAuth and reviewer suites
  stay unchanged. Approval enforcement, the absence of `decide_proposal`, TTLs, and the redirect and Host allowlists
  are not changed.
- **Reviewer mode:** the policy applies to the client id before hashing. The audit still shows only the digest.

## 6. Consequences

- **Positive:** a knowledge agent cannot create proposals or abstentions, even if prompt-injected. Evaluation runs
  become clean: a write-tool attempt is an audited refusal, not a state change.
- **Negative:** one more client entry in `.env`; granularity is per client, not per token; a small consent-text change.
- **Residual:** the restricted holder can still read all incident and proposal data and can flood the audit through the
  read tools. Any Cominty-side tool disablement is advisory only.

## 7. Migration and rollback plan (for the later implementation PR)

1. **Offline PR.** Add the allowlist, the checks and the tests. Configuration defaults to today's behaviour: one client,
   all tools. CI must be green and the existing E2E unchanged.
2. **G5 approval.** The owner adds the second client to `.env`. Under G1, restart the server and verify over loopback
   with the official MCP client:
   - client 1 lists 11 tools;
   - client 2 lists the restricted set;
   - an unknown client lists none;
   - a forbidden call is refused and audited, with no state change.
3. **Then G2/G3** for the connection experiment (§5 precondition), using the second client. **G4** comes only after it
   passes. Gate order: G1 → G5 → (re-)G1 → G2 → G3 → G4. Any #25 option, not only A, is G5.
4. **Rollback.** Remove the second client from `.env` and restart (G1). Thanks to the revocation property, its tokens
   stop working at once. If revocation is not yet implemented, the owner deletes that client's grants in
   `mcp_auth.db` (owner action). The operational client never changed.

## 8. Verification status

| Statement | Status |
| --- | --- |
| There is a single scope; consent always inserts it; the endpoint requires it; refresh cannot widen it | **Verified in source** (this repo and installed `mcp` 2.3.0) |
| `get_access_token().client_id` is available inside `call_tool` | **Verified locally** (HTTP OAuth test asserts `client=<id>` in the audit) |
| The same is available inside `list_tools` (auth contextvar, no context argument) | **Plausible from source, not tested** |
| Options A, B and C work end to end | **Not implemented, not tested** |
| Cominty's requested scope, refresh, a second connection, per-tool UI toggles | **Not verified** |
| The operational MCP server runs the latest merged code | **No.** It was started 2026-10-28, before #21/#22/#23/#27; restarting it is G1 |

## 9. Owner decisions and the specific approvals required

None of these is granted by this ADR or by any merged PR.

| Step | Approval needed | What it authorizes |
| --- | --- | --- |
| Accept this ADR (option A) | Decision **D2**, plus **D2a**–**D2c** below | Writing the offline implementation PR. It makes no live change and changes no OAuth configuration. |
| Merge the implementation PR | Normal owner review | Code only; the configuration still defaults to one client with all tools |
| Add the second OAuth client to `.env` and change the consent text | **G5** | A client or scope-related change in the live configuration |
| Restart the operational MCP server on that commit | **G1**, again after the G5 change | The live server serves the allowlist |
| Expose the endpoint for the connection experiment | **G2** (bounded window) | Tunnel or public reachability |
| Create or configure the knowledge connection or agent in Cominty | **G3** | A Cominty-side agent and connection change |
| Any paid evaluation run | **G4** (capped) | Spending credits |

- **D2 (from the roadmap):** approve A as the enforcement model (G5 when it is implemented)?
- **D2a:** confirm that unknown and DCR clients get **no tools**.
- **D2b:** the knowledge client's set: `search_runbooks` only, or the read tools plus `search_runbooks`?
- **D2c:** the criteria that trigger C, for example any reviewer outside the owner's control.
