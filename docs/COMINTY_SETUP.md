# Cominty integration gate — exact verification sequence

**DO NOT EXPOSE SECRETS IN SCREENSHOTS OR CHAT.** This is an untested integration checklist, not evidence of a live Cominty call.

1. Sign up at https://platform.cominty.ai/sign-up. Inspect usage/remaining promotional credit.
2. Create a Managed Agent named `CloudPilot Investigator` in the dashboard. Copy its exact ID (the platform's id may use a different namespace than examples).
3. Set the system instructions in `AGENT_INSTRUCTIONS.md`. Select a cost-effective model available in your account; don't assume model names or prices.
4. Configure the MCP OAuth settings in `.env` (see `.env.example` and "Connecting the MCP server" below), then run `cd backend && .venv/bin/python -m app.mcp_server --env-file ../.env`. It refuses to start without them and only binds loopback.
5. Cominty's agent builder accepts a custom remote MCP URL with automatic authentication detection and optional OAuth client credentials (confirmed by the account owner on 2026-10-23). Our server implements exactly the standard flow that detection relies on.
6. Open the HTTPS tunnel with `scripts/mcp_tunnel.sh` **only after the account owner approves public exposure**, then add the server in Cominty using the values below.
7. With agent tools configured, put the three Cominty values in the git-ignored root `.env` (never commit, never in
   `frontend/` or a `VITE_*` variable). Sources, per the `cominty-sdk` 1.1.0 README:
   - `COMINTY_API_KEY`: platform.cominty.ai/api-keys. Create a dedicated key for CloudPilot; it is shown once.
   - `COMINTY_USER_ID`: avatar (top right) → Profile, of the form `user_...`.
   - `COMINTY_AGENT_ID`: the CloudPilot Investigator agent's id in the dashboard.

   Paste them with an editor (not `echo`/`export`, which land in shell history), keep `.env` private with
   `chmod 600 .env`, then restart the API server: `uvicorn --env-file` reads the file only at startup. The SDK itself
   does not load `.env`; `api.py` passes the values explicitly. Check with `backend/.venv/bin/python scripts/preflight.py`,
   which reports only whether each value is set and makes no Cominty call.

8. In the UI, enter the separate `CLOUDPILOT_ADMIN_TOKEN`. Start an investigation.
9. Verify the response includes `source: cominty-managed-agent`, a **real** MCP `propose_rollback` trace entry and a `pending` proposal in `GET /api/dashboard`. A text claim alone is insufficient.
10. Approve it, then continue using the *same* Cominty thread. Verify an `execute_approved_rollback` tool call and state changes in SQLite: `v2.4.1 → v2.4.0`, `degraded → healthy`, `open → resolved`.
11. Reset and test rejection. Reject the proposal, continue the thread, verify no changes in release or service health.
12. Test repeated execution, malformed proposal IDs, insufficient credits, Cominty 401/429, timeouts and browser refresh.
13. Track credits after each run and stop repeated LLM calls if costs are unexpectedly high.

## Connecting the MCP server

**How authentication works** (`backend/app/mcp_auth.py`, tests in `backend/tests/test_mcp_auth.py`):

- `POST /mcp` without a token returns `401` with `WWW-Authenticate: Bearer ... resource_metadata="<public>/.well-known/oauth-protected-resource/mcp"`. That RFC 9728 document names this same server as the authorization server, whose RFC 8414 metadata is at `/.well-known/oauth-authorization-server`. This is the MCP authorization spec flow that "automatic authentication detection" follows.
- Grant: authorization code + PKCE (S256) only. `/authorize` never grants by itself; it opens `/oauth/consent`, where the account owner must enter `CLOUDPILOT_ADMIN_TOKEN` (5 wrong attempts burn the request). Codes are single-use and live for 5 minutes.
- Client: one pre-registered confidential client (`CLOUDPILOT_MCP_OAUTH_CLIENT_ID` / `_SECRET`), with `client_secret_basic` or `client_secret_post` at `/token`. Its only allowed redirect URI is `https://mcp.cominty.com/v2/oauth/callback` (from docs.cominty.ai/mcp/oauth-callback). Dynamic registration is off by default.
- Tokens: opaque, scope `cloudpilot:tools`, bound to `<public>/mcp` (RFC 8707). Access tokens last 1 hour; refresh tokens last 30 days and rotate on each use, which also revokes the old pair. Only SHA-256 hashes are stored, in `mcp_auth.db`.
- Network: the server only binds `127.0.0.1`. Every route rejects a `Host` other than the public host or loopback (`421`). Browser `Origin`s are refused on `/mcp` except loopback. HSTS, `nosniff`, a no-referrer policy and a strict CSP/anti-framing policy on the consent page.
- Not enforced in-app: an IP allowlist. If your tunnel supports it, allow Cominty's published IPs at the edge: `52.212.77.212` (MCP hub), `35.181.33.151` and `15.236.199.198` (API/workers). Keep `/authorize` and `/oauth/consent` open to your own browser.

**Values to enter in Cominty** (agent → Connect MCP → custom server):

| Field | Value |
| --- | --- |
| Server URL | `<CLOUDPILOT_MCP_PUBLIC_URL>/mcp`, e.g. `https://mcp.example.com/mcp` |
| Authentication | automatic detection (OAuth) |
| OAuth client ID | value of `CLOUDPILOT_MCP_OAUTH_CLIENT_ID` |
| OAuth client secret | value of `CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET` |

When Cominty opens the CloudPilot consent page, enter the administrator token and click Approve. Cominty should then list 8 tools. Listing tools is not audited; every tool call is.

**ngrok free tier** (your account's free static domain, kept only in `.env` as `CLOUDPILOT_MCP_PUBLIC_URL`; installed with `brew install ngrok`, v3.39.13):

- Start the server, then `CLOUDPILOT_TUNNEL=ngrok scripts/mcp_tunnel.sh`. It checks for an authtoken, that `/mcp` answers `401`, and asks you to type `expose`. It runs `ngrok http 8001 --url https://<domain> --inspect=false`.
- Add the authtoken once with a hidden prompt (nothing is echoed or saved to shell history): `read -rs "T?ngrok authtoken: "; ngrok config add-authtoken "$T"; unset T`.
- ngrok's free plan puts a "Visit Site" warning page in front of **browser** requests. ngrok documents that API/programmatic clients are not affected, which is how Cominty's server-side calls (metadata, `/token`, `/mcp`) should behave, but that is not verified. Click through it once when the consent page opens in your browser; a cookie then suppresses it for 7 days. ngrok does not allow bypassing it with a traffic-policy header. If Cominty's discovery request receives HTML instead of JSON, this is the cause; the fix is a paid ngrok plan or a Cloudflare tunnel.
- `--inspect=false` keeps ngrok's local inspector (which would record OAuth codes and tokens) off. ngrok's cloud dashboard may still log requests for your account.

**Verified locally on 2026-10-23**: 42 backend tests pass. A live uvicorn server was driven by the official MCP Python client's OAuth implementation (discovery from 401 → PRM → AS metadata → PKCE → consent → token), using Cominty's real callback URL as `redirect_uri` without following the redirect. Both client-auth methods reached the 8 tools, with `decide_proposal` absent and calls audited as `mcp-agent`; a wrong admin token was refused. **Observed later that day**: Cominty's own client (token exchange from `52.212.77.212`) completed consent and the code exchange for scope `cloudpilot:tools`, then called 4 tools from `15.236.199.198`. **Not observed yet**: Cominty using its refresh token.

### Vendor facts versus assumptions (re-checked 2026-10-23)

- **Verified by reading the `cominty-sdk==1.1.0` wheel source**: `AsyncCominty(api_token=, user_id=)` (defaults to `https://ds.cominty.com`, 60 s timeout, rejects malformed user ids locally with `ValueError`), `chat.start` / `chat.send(thread_id, ...)`, `run.result()` returning a `Message` with `status` (`pending|running|success|failed|cancelled`) and `error_code` (e.g. `budget_exhausted`), progress events `events.ToolCall` (`data.name/description/message/error`, `status` running/success/error) and `events.LlmStep`, per-message `max_steps`, `McpCapability` / `McpScope(connections=[...])`, `chat.cancel`. `backend/app/api.py` uses only these.
- **SDK has NO API to create agents or register MCP servers.** Agents and MCP connections are configured in the platform UI only (SDK examples 07/08 say so explicitly).
- **SDK 1.1.0 has NO native approval API.** The marketing page shows `run.approve(...)` / `waiting_approval`, but neither exists in the SDK nor in `MessageStatus`. CloudPilot therefore keeps its own server-side approval gate (the correct design regardless).
- **docs.cominty.ai/mcp/overview documents only Cominty-hosted integrations** via the hub `https://mcp.cominty.com`, authorized with OAuth. A *custom self-hosted MCP server by URL* is **not documented**. The agent builder reportedly has a "Connect MCP" option: confirm in the account UI whether it accepts an arbitrary URL, which transports, and which auth (bearer header? OAuth only?).
- The MCP hub calls out from static IP `52.212.77.212` (eu-west-1) — usable to IP-allowlist our MCP endpoint.
- Pricing page claims execution is billed per run (EUR 0.30/run at time of reading) plus model tokens; verify on your account before running.
- **Verified locally**: `python -m app.mcp_server` serves streamable HTTP at `http://127.0.0.1:8001/mcp`; the official MCP client lists all 8 tools and calls them; every call is written to the `audit` table as `tool_call`.
- **NOT yet validated on this account**: custom MCP connection to our server (OAuth implemented and tested locally only); agent creation; model access; real token/credit spend.

### Non-negotiable scope

Cominty is responsible for all agentic reasoning and tool selection. The FastAPI service stores facts and protects mutations. Do not add a second LLM decision loop or fake Cominty tool traces.
