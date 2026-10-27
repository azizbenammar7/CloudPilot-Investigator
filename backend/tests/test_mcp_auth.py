import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient

from app import store
from app.mcp_auth import COMINTY_CALLBACK, ConfigError, load_config
from app.mcp_server import create_http_app

PUBLIC = "https://mcp.example.test"
CLIENT_ID, CLIENT_SECRET, ADMIN = "cominty-client", "s" * 40, "admin-token"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}}


def env(tmp_path, **overrides):
    values = {"CLOUDPILOT_MCP_PUBLIC_URL": PUBLIC, "CLOUDPILOT_MCP_OAUTH_CLIENT_ID": CLIENT_ID,
              "CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET": CLIENT_SECRET, "CLOUDPILOT_ADMIN_TOKEN": ADMIN,
              "CLOUDPILOT_MCP_AUTH_DB_PATH": str(tmp_path / "auth.sqlite")}
    values.update(overrides)
    return {k: v for k, v in values.items() if v is not None}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    store.initialize()
    with TestClient(create_http_app(load_config(env(tmp_path))), base_url=PUBLIC, follow_redirects=False) as c:
        yield c


def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def start_authorize(c, challenge, **params):
    query = dict(client_id=CLIENT_ID, response_type="code", redirect_uri=COMINTY_CALLBACK, code_challenge=challenge,
                 code_challenge_method="S256", state="xyz", resource=PUBLIC + "/mcp")
    query.update(params)
    return c.get("/authorize", params=query)


def consent_request_id(response):
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == PUBLIC + "/oauth/consent"
    return parse_qs(location.query)["request"][0]


def get_code(c, challenge):
    request_id = consent_request_id(start_authorize(c, challenge))
    r = c.post("/oauth/consent", data={"request": request_id, "admin_token": ADMIN, "decision": "approve"})
    assert r.status_code == 303 and r.headers["location"].startswith(COMINTY_CALLBACK + "?")
    query = parse_qs(urlsplit(r.headers["location"]).query)
    assert query["state"] == ["xyz"] and query["iss"] == [PUBLIC]
    return query["code"][0]


def exchange(c, code, verifier, basic=True):
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": COMINTY_CALLBACK,
            "code_verifier": verifier, "client_id": CLIENT_ID}
    if basic:
        return c.post("/token", data=data, auth=(CLIENT_ID, CLIENT_SECRET))
    return c.post("/token", data={**data, "client_secret": CLIENT_SECRET})


def tokens(c):
    verifier, challenge = pkce()
    r = exchange(c, get_code(c, challenge), verifier)
    assert r.status_code == 200, r.text
    return r.json()


def sse_json(response):
    return json.loads(next(line[5:] for line in response.text.splitlines() if line.startswith("data:")))


def mcp_session(c, access_token):
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {access_token}"}
    r = c.post("/mcp", json=INIT, headers=headers)
    assert r.status_code == 200, r.text
    headers["mcp-session-id"] = r.headers["mcp-session-id"]
    c.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers)
    return headers


def test_config_fails_closed(tmp_path):
    with pytest.raises(ConfigError, match="CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET"):
        load_config(env(tmp_path, CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET=None))
    with pytest.raises(ConfigError, match="https"):
        load_config(env(tmp_path, CLOUDPILOT_MCP_PUBLIC_URL="http://mcp.example.test"))
    with pytest.raises(ConfigError, match="no path"):
        load_config(env(tmp_path, CLOUDPILOT_MCP_PUBLIC_URL=PUBLIC + "/mcp"))
    with pytest.raises(ConfigError, match="32 characters"):
        load_config(env(tmp_path, CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET="short"))
    with pytest.raises(ConfigError, match="https"):
        load_config(env(tmp_path, CLOUDPILOT_MCP_OAUTH_REDIRECT_URIS="http://evil.example/cb"))


def test_unauthenticated_mcp_is_rejected_with_discovery_hint(client):
    r = client.post("/mcp", json=INIT, headers=MCP_HEADERS)
    assert r.status_code == 401
    assert f'resource_metadata="{PUBLIC}/.well-known/oauth-protected-resource/mcp"' in r.headers["www-authenticate"]
    r = client.post("/mcp", json=INIT, headers={**MCP_HEADERS, "Authorization": "Bearer not-a-real-token"})
    assert r.status_code == 401


def test_discovery_metadata_points_at_this_server(client):
    prm = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert prm["resource"] == PUBLIC + "/mcp" and prm["authorization_servers"] == [PUBLIC]
    assert prm["scopes_supported"] == ["cloudpilot:tools"]
    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == PUBLIC
    assert meta["authorization_endpoint"] == PUBLIC + "/authorize" and meta["token_endpoint"] == PUBLIC + "/token"
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert "registration_endpoint" not in meta
    assert client.post("/register", json={"redirect_uris": [COMINTY_CALLBACK]}).status_code in (404, 405)


def test_unknown_host_is_refused(client):
    for host in ("evil.example", "mcp.example.test.evil.example", "mcp.example.test:8443"):
        assert client.get("/.well-known/oauth-authorization-server", headers={"Host": host}).status_code == 421
    assert client.get("/.well-known/oauth-authorization-server", headers={"Host": "mcp.example.test:443"}).status_code == 200


def test_full_flow_reaches_tools_and_is_audited(client):
    headers = mcp_session(client, tokens(client)["access_token"])
    listed = sse_json(client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=headers))
    names = {t["name"] for t in listed["result"]["tools"]}
    assert len(names) == 10 and "decide_proposal" not in names
    assert all(tool["inputSchema"]["additionalProperties"] is False for tool in listed["result"]["tools"])
    called = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                                         "params": {"name": "get_incident", "arguments": {}}})
    assert not sse_json(called)["result"]["isError"]
    assert any(a["actor"] == "mcp-agent" and a["detail"].startswith("get_incident") for a in store.audit_log())


def test_http_mcp_rejects_extra_arguments_before_dispatch(client):
    headers = mcp_session(client, tokens(client)["access_token"])
    response = sse_json(client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "execute_approved_rollback", "arguments": {"proposal_id": "any", "approve": True}}}))
    assert response["result"]["isError"] is True
    assert "Unexpected arguments" in response["result"]["content"][0]["text"]
    assert not any(a["action"] == "tool_call" and a["detail"].startswith("execute_approved_rollback") for a in store.audit_log())


def test_tool_audit_correlates_oauth_client_and_session_without_secrets(client):
    issued = tokens(client)
    headers = mcp_session(client, issued["access_token"])
    client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                               "params": {"name": "get_service_metrics", "arguments": {}}})
    detail = next(a["detail"] for a in store.audit_log() if a["action"] == "tool_call")
    session = headers["mcp-session-id"]
    assert detail.endswith(f"client={CLIENT_ID} session={session[:8]} rpc=7")
    assert session not in detail
    for secret in (issued["access_token"], issued["refresh_token"], CLIENT_SECRET, ADMIN):
        assert secret not in json.dumps(store.audit_log())


def test_both_client_auth_methods_work_and_secret_is_checked(client):
    verifier, challenge = pkce()
    assert exchange(client, get_code(client, challenge), verifier, basic=False).status_code == 200
    verifier, challenge = pkce()
    code = get_code(client, challenge)
    bad = client.post("/token", auth=(CLIENT_ID, "w" * 40), data={"grant_type": "authorization_code", "code": code,
                      "redirect_uri": COMINTY_CALLBACK, "code_verifier": verifier, "client_id": CLIENT_ID})
    assert bad.status_code == 401


def test_code_requires_pkce_and_is_single_use(client):
    verifier, challenge = pkce()
    code = get_code(client, challenge)
    assert exchange(client, code, "wrong-verifier-" + "x" * 40).status_code == 400
    assert exchange(client, code, verifier).status_code == 200
    assert exchange(client, code, verifier).json()["error"] == "invalid_grant"


def test_consent_requires_the_admin_token(client):
    _, challenge = pkce()
    request_id = consent_request_id(start_authorize(client, challenge))
    page = client.get("/oauth/consent", params={"request": request_id})
    assert page.status_code == 200 and "frame-ancestors 'none'" in page.headers["content-security-policy"]
    wrong = client.post("/oauth/consent", data={"request": request_id, "admin_token": "nope", "decision": "approve"})
    assert wrong.status_code == 401 and "location" not in wrong.headers
    for _ in range(4):
        r = client.post("/oauth/consent", data={"request": request_id, "admin_token": "nope", "decision": "approve"})
    assert r.status_code == 403
    # The request is burned after too many failures, even with the right token.
    r = client.post("/oauth/consent", data={"request": request_id, "admin_token": ADMIN, "decision": "approve"})
    assert r.status_code == 400


def test_deny_returns_access_denied_without_code(client):
    _, challenge = pkce()
    request_id = consent_request_id(start_authorize(client, challenge))
    r = client.post("/oauth/consent", data={"request": request_id, "decision": "deny"})
    query = parse_qs(urlsplit(r.headers["location"]).query)
    assert r.status_code == 303 and query["error"] == ["access_denied"] and "code" not in query


def test_unregistered_redirect_and_foreign_resource_are_refused(client):
    _, challenge = pkce()
    r = start_authorize(client, challenge, redirect_uri="https://evil.example/callback")
    assert r.status_code == 400 and "location" not in r.headers
    r = start_authorize(client, challenge, client_id="someone-else")
    assert r.status_code == 400 and "location" not in r.headers
    r = start_authorize(client, challenge, resource="https://other.example/mcp")
    assert r.status_code == 302 and parse_qs(urlsplit(r.headers["location"]).query)["error"] == ["invalid_request"]


def test_refresh_rotates_and_revokes_previous_tokens(client):
    first = tokens(client)
    r = client.post("/token", auth=(CLIENT_ID, CLIENT_SECRET),
                    data={"grant_type": "refresh_token", "refresh_token": first["refresh_token"], "client_id": CLIENT_ID})
    assert r.status_code == 200, r.text
    second = r.json()
    assert second["access_token"] != first["access_token"] and second["refresh_token"] != first["refresh_token"]
    old = client.post("/mcp", json=INIT, headers={**MCP_HEADERS, "Authorization": f"Bearer {first['access_token']}"})
    assert old.status_code == 401
    reuse = client.post("/token", auth=(CLIENT_ID, CLIENT_SECRET),
                        data={"grant_type": "refresh_token", "refresh_token": first["refresh_token"], "client_id": CLIENT_ID})
    assert reuse.json()["error"] == "invalid_grant"
    mcp_session(client, second["access_token"])


def test_only_token_hashes_are_stored(client, tmp_path):
    issued = tokens(client)
    raw = (tmp_path / "auth.sqlite").read_bytes()
    assert issued["access_token"].encode() not in raw and issued["refresh_token"].encode() not in raw


def test_dynamic_registration_is_opt_in_and_allow_listed(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "db.sqlite"))
    store.initialize()
    app = create_http_app(load_config(env(tmp_path, CLOUDPILOT_MCP_ALLOW_DCR="1")))
    with TestClient(app, base_url=PUBLIC) as c:
        assert c.post("/register", json={"redirect_uris": ["https://evil.example/cb"]}).status_code == 400
        assert c.post("/register", json={"redirect_uris": [COMINTY_CALLBACK]}).status_code == 201
