"""OAuth 2.1 protection for the CloudPilot MCP endpoint (MCP authorization spec, RFC 9728 discovery).

This process is both the authorization server and the resource server:
- An unauthenticated request to /mcp gets 401 + WWW-Authenticate pointing at
  /.well-known/oauth-protected-resource/mcp, which is what MCP clients (Cominty's
  "automatic authentication detection") use to find /authorize and /token.
- /authorize never grants on its own: it sends the browser to /oauth/consent, where the
  account owner must enter CLOUDPILOT_ADMIN_TOKEN. Only then is a code issued.
- Codes need PKCE (S256), are single-use and live 5 minutes. Access tokens are opaque,
  bound to this resource, live 1 hour; refresh tokens rotate. Only SHA-256 hashes of
  tokens are stored, in a SQLite file separate from the sandbox.
- One confidential client is pre-registered from the environment (the client ID and
  secret you paste into Cominty). Dynamic client registration is off unless explicitly
  enabled, and even then only allow-listed redirect URIs are accepted.
"""
import contextvars
import hashlib
import hmac
import html
import ipaddress
import logging
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response

from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
                                      RefreshToken, RegistrationError, TokenError, construct_redirect_uri)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from . import reviewer_session
from .tool_access import KNOWLEDGE, OPERATOR

log = logging.getLogger("cloudpilot.mcp_auth")

SCOPE = "cloudpilot:tools"
# Clients commonly also ask for offline_access to get a refresh token; accepting it grants nothing extra.
ALLOWED_SCOPES = [SCOPE, "offline_access"]
COMINTY_CALLBACK = "https://mcp.cominty.com/v2/oauth/callback"
CODE_TTL = 300
CONSENT_TTL = 600
ACCESS_TTL = 3600
REFRESH_TTL = 30 * 24 * 3600
MAX_CONSENT_FAILURES = 5
LOOPBACK = ("127.0.0.1", "localhost", "::1", "[::1]")

# Set per request by SecurityMiddleware: lets the pre-registered client authenticate at /token with
# either client_secret_basic or client_secret_post, both of which the SDK advertises in its metadata.
_basic_auth = contextvars.ContextVar("cloudpilot_basic_auth", default=False)


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class KnowledgeClient:
    """A pre-registered confidential client limited to the read-only knowledge profile (tool_access.KNOWLEDGE).
    Phase 7C A1 builds these only programmatically (tests); load_config never reads one from the environment, so the
    operational server has none until an owner-approved configuration change (A2, gate G5)."""
    client_id: str
    client_secret: str
    name: str


@dataclass(frozen=True)
class AuthConfig:
    public_url: str          # e.g. https://mcp.example.com — what Cominty connects to, without /mcp
    client_id: str
    client_secret: str
    admin_token: str
    redirect_uris: tuple[str, ...]
    allow_dcr: bool
    db_path: Path
    port: int
    knowledge_clients: tuple[KnowledgeClient, ...] = ()

    def __post_init__(self):
        ids = [self.client_id] + [k.client_id for k in self.knowledge_clients]
        if (len(set(ids)) != len(ids) or not all(type(k) is KnowledgeClient and k.client_id and k.name and
                                                  len(k.client_secret) >= 32 for k in self.knowledge_clients)):
            raise ConfigError("Knowledge clients need distinct ids, a name and a secret of at least 32 characters")

    def client_profiles(self) -> dict[str, str]:
        """Configured client id -> tool profile. Any other client (DCR included) gets no tools."""
        return {self.client_id: OPERATOR, **{k.client_id: KNOWLEDGE for k in self.knowledge_clients}}

    @property
    def resource_url(self) -> str:
        return self.public_url + "/mcp"

    @property
    def public_host(self) -> str:
        return urlsplit(self.public_url).netloc

    def allowed_hosts(self) -> list[str]:
        # An https client may spell the default port out; the tunnel passes the Host header through unchanged.
        public = [self.public_host] + ([f"{self.public_host}:443"] if self.public_url.startswith("https://") else [])
        return public + [f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"]

    def auth_settings(self) -> AuthSettings:
        return AuthSettings(
            # Strings, not AnyHttpUrl(...): AuthSettings keeps a path-less issuer exactly as written, so the
            # metadata `issuer`, the PRM `authorization_servers` entry and the RFC 9207 `iss` all match.
            issuer_url=self.public_url,
            resource_server_url=self.resource_url,
            validate_token_resource=True,
            required_scopes=[SCOPE],
            client_registration_options=ClientRegistrationOptions(
                enabled=self.allow_dcr, valid_scopes=ALLOWED_SCOPES, default_scopes=[SCOPE]),
            revocation_options=RevocationOptions(enabled=True),
        )

    def transport_security(self) -> TransportSecuritySettings:
        # Server-to-server MCP clients send no Origin; browsers are only allowed from loopback (MCP Inspector).
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=self.allowed_hosts(),
            allowed_origins=[f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"],
        )


def load_config(env=os.environ) -> AuthConfig:
    """Fail closed: the server does not start without complete auth settings. Messages name variables, never values."""
    names = ["CLOUDPILOT_MCP_PUBLIC_URL", "CLOUDPILOT_MCP_OAUTH_CLIENT_ID", "CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET",
             "CLOUDPILOT_ADMIN_TOKEN"]
    missing = [n for n in names if not env.get(n, "").strip()]
    if missing:
        raise ConfigError("Missing required settings: " + ", ".join(missing))
    public_url = env["CLOUDPILOT_MCP_PUBLIC_URL"].strip().rstrip("/")
    parts = urlsplit(public_url)
    if parts.path or parts.query or parts.fragment or not parts.hostname:
        raise ConfigError("CLOUDPILOT_MCP_PUBLIC_URL must be an origin like https://mcp.example.com (no path)")
    if parts.scheme != "https" and parts.hostname not in LOOPBACK:
        raise ConfigError("CLOUDPILOT_MCP_PUBLIC_URL must use https unless it is a loopback address")
    secret = env["CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET"].strip()
    if len(secret) < 32:
        raise ConfigError("CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET must be at least 32 characters")
    redirects = tuple(u.strip() for u in env.get("CLOUDPILOT_MCP_OAUTH_REDIRECT_URIS", COMINTY_CALLBACK).split(",")
                      if u.strip())
    if not redirects or any(urlsplit(u).scheme != "https" and urlsplit(u).hostname not in LOOPBACK for u in redirects):
        raise ConfigError("CLOUDPILOT_MCP_OAUTH_REDIRECT_URIS must be https URLs")
    auth_path = Path(env.get("CLOUDPILOT_MCP_AUTH_DB_PATH", "mcp_auth.db"))
    if reviewer_session.enabled():
        reviewer_session.assert_active()
        if redirects != (COMINTY_CALLBACK,) or env.get("CLOUDPILOT_MCP_ALLOW_DCR", "") == "1":
            raise ConfigError("Reviewer MCP requires the fixed Cominty callback and disabled client registration")
        root = Path(os.environ["CLOUDPILOT_REVIEWER_DATA_ROOT"]).resolve()
        if not auth_path.is_absolute() or auth_path.resolve().parent != root or auth_path == reviewer_session.configured_path():
            raise ConfigError("Reviewer OAuth storage must be a separate private session file")
    return AuthConfig(public_url=public_url, client_id=env["CLOUDPILOT_MCP_OAUTH_CLIENT_ID"].strip(),
                      client_secret=secret, admin_token=env["CLOUDPILOT_ADMIN_TOKEN"].strip(), redirect_uris=redirects,
                      allow_dcr=env.get("CLOUDPILOT_MCP_ALLOW_DCR", "") == "1",
                      db_path=auth_path,
                      port=int(env.get("CLOUDPILOT_MCP_PORT", "8001")))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class CloudPilotOAuthProvider:
    """Implements the SDK's OAuthAuthorizationServerProvider protocol."""

    def __init__(self, config: AuthConfig):
        self.config = config
        self._codes: dict[str, AuthorizationCode] = {}
        self._consents: dict[str, dict] = {}
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS oauth_clients(client_id TEXT PRIMARY KEY, info TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS oauth_tokens(token_hash TEXT PRIMARY KEY, kind TEXT NOT NULL,
              client_id TEXT NOT NULL, scopes TEXT NOT NULL, resource TEXT NOT NULL, expires_at INTEGER NOT NULL,
              grant_id TEXT NOT NULL);
            """)

    @contextmanager
    def _db(self):
        path = self.config.db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if reviewer_session.enabled() and not path.exists():
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
        if reviewer_session.enabled() and (path.is_symlink() or path.stat().st_mode & 0o077):
            raise ConfigError("Reviewer OAuth storage must have private permissions")
        db = sqlite3.connect(path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    # --- clients ---------------------------------------------------------------------------------
    def _preregistered(self, client_id: str, client_secret: str, name: str) -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id=client_id, client_secret=client_secret, client_name=name,
            redirect_uris=list(self.config.redirect_uris), grant_types=["authorization_code", "refresh_token"],
            response_types=["code"], scope=" ".join(ALLOWED_SCOPES),
            token_endpoint_auth_method="client_secret_basic" if _basic_auth.get() else "client_secret_post")

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if hmac.compare_digest(client_id.encode(), self.config.client_id.encode()):
            return self._preregistered(self.config.client_id, self.config.client_secret, "Cominty")
        for known in self.config.knowledge_clients:
            if hmac.compare_digest(client_id.encode(), known.client_id.encode()):
                return self._preregistered(known.client_id, known.client_secret, known.name)
        if not self.config.allow_dcr:
            return None
        with self._db() as db:
            row = db.execute("SELECT info FROM oauth_clients WHERE client_id=?", (client_id,)).fetchone()
        return OAuthClientInformationFull.model_validate_json(row["info"]) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        # Only reachable when CLOUDPILOT_MCP_ALLOW_DCR=1 (the SDK does not mount /register otherwise).
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not uris or any(u not in self.config.redirect_uris for u in uris):
            raise RegistrationError("invalid_redirect_uri", "redirect_uri is not on this server's allow-list")
        with self._db() as db:
            db.execute("INSERT INTO oauth_clients(client_id, info) VALUES (?,?)",
                       (client_info.client_id, client_info.model_dump_json()))
        log.info("Registered OAuth client %s", client_info.client_id)

    # --- authorization + owner consent ---------------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource and params.resource.rstrip("/") != self.config.resource_url:
            raise AuthorizeError("invalid_request", "resource does not identify this MCP server")
        now = time.time()
        self._consents = {k: v for k, v in self._consents.items() if v["expires_at"] > now}
        request_id = secrets.token_urlsafe(24)
        self._consents[request_id] = {"client_id": client.client_id, "client_name": client.client_name or "",
                                      "params": params, "expires_at": now + CONSENT_TTL, "failures": 0}
        return f"{self.config.public_url}/oauth/consent?request={request_id}"

    def _consent_headers(self, redirect_uri: str | None = None) -> dict[str, str]:
        targets = "'self'"
        if redirect_uri:
            p = urlsplit(redirect_uri)
            targets += f" {p.scheme}://{p.netloc}"
        # form-action must include the client's callback origin because the POST answers with a redirect there.
        return {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": f"default-src 'none'; style-src 'unsafe-inline'; form-action {targets}; "
                                           "frame-ancestors 'none'; base-uri 'none'"}

    def _render_consent(self, request_id: str, pending: dict, error: str = "", status: int = 200) -> HTMLResponse:
        params: AuthorizationParams = pending["params"]
        e = html.escape
        body = f"""<!doctype html><html><head><meta charset="utf-8"><title>Authorize MCP access</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{{font-family:system-ui,sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem;line-height:1.5}}
code{{background:#eee;padding:0 .25rem}} input{{width:100%;padding:.5rem;box-sizing:border-box}}
button{{padding:.5rem 1rem;margin:.75rem .5rem 0 0}} .err{{color:#b00020}}</style></head><body>
<h1>Connect CloudPilot MCP</h1>
<p><strong>{e(pending["client_name"] or pending["client_id"])}</strong> is asking for access to the CloudPilot sandbox
tools (scope <code>{e(SCOPE)}</code>). Tokens will be sent to <code>{e(urlsplit(str(params.redirect_uri)).netloc)}</code>.</p>
<p>Rollbacks still require a separate human approval in the CloudPilot dashboard.</p>
{f'<p class="err">{e(error)}</p>' if error else ''}
<form method="post" action="/oauth/consent">
<input type="hidden" name="request" value="{e(request_id)}">
<label>Administrator token<br><input type="password" name="admin_token" autocomplete="off" required></label>
<button type="submit" name="decision" value="approve">Approve</button>
<button type="submit" name="decision" value="deny" formnovalidate>Deny</button>
</form></body></html>"""
        return HTMLResponse(body, status_code=status, headers=self._consent_headers(str(params.redirect_uri)))

    def _pending(self, request_id: str) -> dict | None:
        pending = self._consents.get(request_id)
        if pending and pending["expires_at"] > time.time():
            return pending
        self._consents.pop(request_id, None)
        return None

    async def consent(self, request: Request) -> Response:
        form = await request.form() if request.method == "POST" else None
        request_id = str(form.get("request", "")) if form is not None else request.query_params.get("request", "")
        pending = self._pending(request_id)
        if not pending:
            return PlainTextResponse("This authorization request expired. Start the connection again from Cominty.",
                                     status_code=400, headers=self._consent_headers())
        if form is None:
            return self._render_consent(request_id, pending)
        params: AuthorizationParams = pending["params"]
        redirect_uri = str(params.redirect_uri)
        if form.get("decision") != "approve":
            self._consents.pop(request_id, None)
            log.info("OAuth consent denied for client %s", pending["client_id"])
            return RedirectResponse(construct_redirect_uri(redirect_uri, error="access_denied", state=params.state,
                                                           iss=self.config.public_url),
                                    status_code=303, headers=self._consent_headers(redirect_uri))
        supplied = str(form.get("admin_token", ""))
        if not hmac.compare_digest(supplied.encode(), self.config.admin_token.encode()):
            pending["failures"] += 1
            log.warning("OAuth consent: wrong administrator token for client %s", pending["client_id"])
            if pending["failures"] >= MAX_CONSENT_FAILURES:
                self._consents.pop(request_id, None)
                return PlainTextResponse("Too many failed attempts. Start the connection again from Cominty.",
                                         status_code=403, headers=self._consent_headers())
            return self._render_consent(request_id, pending, "Incorrect administrator token.", status=401)
        self._consents.pop(request_id, None)
        scopes = [s for s in (params.scopes or []) if s in ALLOWED_SCOPES]
        if SCOPE not in scopes:
            scopes.insert(0, SCOPE)
        code = secrets.token_urlsafe(32)
        self._codes[code] = AuthorizationCode(
            code=code, scopes=scopes, expires_at=time.time() + CODE_TTL, client_id=pending["client_id"],
            code_challenge=params.code_challenge, redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly, resource=self.config.resource_url)
        log.info("OAuth consent approved for client %s", pending["client_id"])
        return RedirectResponse(construct_redirect_uri(redirect_uri, code=code, state=params.state,
                                                       iss=self.config.public_url),
                                status_code=303, headers=self._consent_headers(redirect_uri))

    # --- tokens --------------------------------------------------------------------------------
    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AuthorizationCode | None:
        code = self._codes.get(authorization_code)
        return code if code and code.client_id == client.client_id else None

    def _issue(self, db, client_id: str, scopes: list[str], grant_id: str) -> OAuthToken:
        access, refresh, now = secrets.token_urlsafe(32), secrets.token_urlsafe(48), int(time.time())
        rows = [(_hash(access), "access", client_id, " ".join(scopes), self.config.resource_url, now + ACCESS_TTL,
                 grant_id),
                (_hash(refresh), "refresh", client_id, " ".join(scopes), self.config.resource_url, now + REFRESH_TTL,
                 grant_id)]
        db.execute("DELETE FROM oauth_tokens WHERE expires_at < ?", (now,))
        db.executemany("INSERT INTO oauth_tokens VALUES (?,?,?,?,?,?,?)", rows)
        return OAuthToken(access_token=access, expires_in=ACCESS_TTL, scope=" ".join(scopes), refresh_token=refresh)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        if self._codes.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "authorization code already used")
        with self._db() as db:
            return self._issue(db, client.client_id, authorization_code.scopes, secrets.token_urlsafe(16))

    def _load(self, token: str, kind: str):
        with self._db() as db:
            return db.execute("SELECT * FROM oauth_tokens WHERE token_hash=? AND kind=? AND expires_at>=?",
                              (_hash(token), kind, int(time.time()))).fetchone()

    def _configured(self, client_id: str) -> bool:
        """Revocation by configuration: a token is honoured only while its client is still configured (or, with DCR on,
        still registered). Removing a client from the configuration ends its access at once, not when tokens expire."""
        if client_id in self.config.client_profiles():
            return True
        if not self.config.allow_dcr:
            return False
        with self._db() as db:
            return db.execute("SELECT 1 FROM oauth_clients WHERE client_id=?", (client_id,)).fetchone() is not None

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = self._load(refresh_token, "refresh")
        if not row or row["client_id"] != client.client_id or not self._configured(row["client_id"]):
            return None
        return RefreshToken(token=refresh_token, client_id=row["client_id"], scopes=row["scopes"].split(),
                            expires_at=row["expires_at"], resource=row["resource"])

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT grant_id FROM oauth_tokens WHERE token_hash=? AND kind='refresh'",
                             (_hash(refresh_token.token),)).fetchone()
            if not row:
                raise TokenError("invalid_grant", "refresh token does not exist")
            # Rotation: the old refresh token and every access token from this grant stop working.
            db.execute("DELETE FROM oauth_tokens WHERE grant_id=?", (row["grant_id"],))
            return self._issue(db, client.client_id, scopes, row["grant_id"])

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = self._load(token, "access")
        if not row or not self._configured(row["client_id"]):
            return None
        return AccessToken(token=token, client_id=row["client_id"], scopes=row["scopes"].split(),
                           expires_at=row["expires_at"], resource=row["resource"])

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        with self._db() as db:
            row = db.execute("SELECT grant_id FROM oauth_tokens WHERE token_hash=?", (_hash(token.token),)).fetchone()
            if row:
                db.execute("DELETE FROM oauth_tokens WHERE grant_id=?", (row["grant_id"],))

    def add_routes(self, server) -> None:
        server.custom_route("/oauth/consent", methods=["GET", "POST"], include_in_schema=False)(self.consent)


class SecurityMiddleware:
    """Outermost ASGI layer: Host allow-list for every route (the SDK only checks /mcp), baseline response
    headers, and the per-request client-auth-method hint used by get_client."""

    def __init__(self, app, config: AuthConfig):
        self.app = app
        self.allowed_hosts = set(config.allowed_hosts())
        self.hsts = urlsplit(config.public_url).scheme == "https"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if reviewer_session.enabled():
            try:
                reviewer_session.assert_active()
            except reviewer_session.ReviewerSessionError:
                return await PlainTextResponse("Reviewer session closed", status_code=410)(scope, receive, send)
            try:
                local_peer = ipaddress.ip_address(scope.get("client", (None,))[0]).is_loopback
            except (ValueError, TypeError):
                local_peer = False
            if not local_peer:
                return await PlainTextResponse("Reviewer MCP accepts loopback clients only", status_code=403)(scope, receive, send)
        headers = Headers(scope=scope)
        if headers.get("host") not in self.allowed_hosts:
            return await PlainTextResponse("Invalid Host header", status_code=421)(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                extra = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]
                if self.hsts:
                    extra.append((b"strict-transport-security", b"max-age=31536000"))
                present = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = list(message.get("headers", [])) + [h for h in extra if h[0] not in present]
            await send(message)

        token = _basic_auth.set(headers.get("authorization", "").lower().startswith("basic "))
        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            _basic_auth.reset(token)
