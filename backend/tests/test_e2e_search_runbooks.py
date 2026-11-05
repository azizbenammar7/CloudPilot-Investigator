"""Phase 7B T6: end-to-end `search_runbooks` over a real loopback socket with the official MCP Python client.

Path under test: MCP client (OAuthClientProvider + streamable HTTP) -> OAuth discovery, PKCE, admin-token consent and
token exchange -> authenticated tools/call -> runbook search -> BM25 -> grounding packet -> same-call authentication
-> packet response -> sanitized audit row and spans.

Everything is disposable: an ephemeral 127.0.0.1 port, temporary SQLite and OAuth databases, random credentials. No
tunnel, no public endpoint, no Cominty call, and the operational MCP server (127.0.0.1:8001) is never touched.
"""
import asyncio
import json
import re
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
import uvicorn
from mcp.client.auth import OAuthClientProvider
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata

from app import runbook_search, store, telemetry
from app.knowledge import grounding
from app.mcp_auth import SCOPE, load_config
from app.mcp_server import create_http_app

SENTINEL = "SENTINEL-sk_live_e2e_4b3a2c1d"
OPERATIONAL_PORT = 8001


def bound_socket() -> socket.socket:
    """Bind first and hand the socket to uvicorn, so no other process can take the port in between."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    assert listener.getsockname()[1] != OPERATIONAL_PORT
    return listener


class Credentials:
    def __init__(self, port: int):
        self.public = f"http://127.0.0.1:{port}"
        self.client_id = "e2e-" + secrets.token_hex(4)
        self.client_secret = secrets.token_urlsafe(40)
        self.admin = secrets.token_urlsafe(24)
        self.callback = "http://127.0.0.1:9/oauth/callback"  # parsed from the redirect, never contacted


@pytest.fixture
def live_server(tmp_path, monkeypatch):
    listener = bound_socket()
    port = listener.getsockname()[1]
    creds = Credentials(port)
    monkeypatch.setenv("CLOUDPILOT_DB_PATH", str(tmp_path / "sandbox.sqlite"))
    store.initialize()
    telemetry.disable_for_tests()
    exporter = telemetry.configure(enabled=True, capacity=4096)
    config = load_config({"CLOUDPILOT_MCP_PUBLIC_URL": creds.public, "CLOUDPILOT_MCP_PORT": str(port),
                          "CLOUDPILOT_MCP_OAUTH_CLIENT_ID": creds.client_id,
                          "CLOUDPILOT_MCP_OAUTH_CLIENT_SECRET": creds.client_secret,
                          "CLOUDPILOT_ADMIN_TOKEN": creds.admin, "CLOUDPILOT_MCP_OAUTH_REDIRECT_URIS": creds.callback,
                          "CLOUDPILOT_MCP_AUTH_DB_PATH": str(tmp_path / "auth.sqlite")})
    server = uvicorn.Server(uvicorn.Config(create_http_app(config), host="127.0.0.1", port=port, log_level="warning",
                                           access_log=False, lifespan="on"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "test server did not start"
        time.sleep(0.02)
    try:
        yield creds, exporter, tmp_path
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        listener.close()
        telemetry.disable_for_tests()


class MemoryStorage:
    """A pre-registered confidential client, as Cominty is configured (no dynamic registration)."""

    def __init__(self, creds: Credentials):
        self.tokens = None
        self.client = OAuthClientInformationFull(
            client_id=creds.client_id, client_secret=creds.client_secret, redirect_uris=[creds.callback],
            token_endpoint_auth_method="client_secret_post", grant_types=["authorization_code", "refresh_token"],
            response_types=["code"], scope=SCOPE)

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, client_info):
        self.client = client_info


def oauth_provider(creds: Credentials, admin_token: str, consent_log: list):
    """The browser step is replaced by two HTTP requests: follow /authorize to the consent page, then submit it."""
    redirected: dict = {}

    async def redirect_handler(authorization_url: str) -> None:
        async with httpx2.AsyncClient(follow_redirects=False, timeout=10) as browser:
            authorize = await browser.get(authorization_url)
            consent_url = authorize.headers["location"]
            request_id = parse_qs(urlsplit(consent_url).query)["request"][0]
            submitted = await browser.post(f"{creds.public}/oauth/consent",
                                           data={"request": request_id, "admin_token": admin_token, "decision": "approve"})
            consent_log.append(submitted.status_code)
            if submitted.status_code == 303:
                redirected.update({k: v[0] for k, v in parse_qs(urlsplit(submitted.headers["location"]).query).items()})

    async def callback_handler() -> AuthorizationCodeResult:
        if "code" not in redirected:
            raise RuntimeError("consent refused")
        return AuthorizationCodeResult(code=redirected["code"], state=redirected.get("state"), iss=redirected.get("iss"))

    metadata = OAuthClientMetadata(redirect_uris=[creds.callback], client_name="cloudpilot-e2e", scope=SCOPE,
                                   grant_types=["authorization_code", "refresh_token"], response_types=["code"],
                                   token_endpoint_auth_method="client_secret_post")
    storage = MemoryStorage(creds)
    return OAuthClientProvider(f"{creds.public}/mcp", metadata, storage, redirect_handler, callback_handler), storage


async def mcp_session_calls(creds: Credentials, calls, admin_token: str | None = None, consent_log: list | None = None):
    consent_log = [] if consent_log is None else consent_log
    provider, storage = oauth_provider(creds, admin_token or creds.admin, consent_log)
    async with httpx2.AsyncClient(auth=provider, timeout=30) as http:
        async with streamable_http_client(f"{creds.public}/mcp", http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                results = [await step(session) for step in calls]
    return results, consent_log, storage


def search_rows():
    rows = [row for row in store.audit_log() if row["action"] == "tool_call" and row["detail"].startswith("search_runbooks")]
    return sorted(rows, key=lambda row: row["id"])


def packet_of(result) -> dict:
    assert not result.is_error, result
    return json.loads(result.content[0].text)


def test_valid_and_fail_closed_searches_over_oauth(live_server, monkeypatch):
    creds, exporter, tmp_path = live_server
    valid_query = "DNS resolution failures NXDOMAIN"
    forced = grounding.GroundingVerdict(("packet_not_authentic",), True, False)

    def reject_grounding(session):
        monkeypatch.setattr(runbook_search, "accept_grounding_packet", lambda *a, **k: forced)
        return session.call_tool("search_runbooks", {"query": valid_query})

    async def concurrent(session):
        return await asyncio.gather(*(session.call_tool("search_runbooks", {"query": q})
                                      for q in ("TLS certificate expired", "connection pool", "sourdough bread")))

    steps = [
        lambda session: session.list_tools(),
        lambda session: session.call_tool("search_runbooks", {"query": valid_query, "k": 3}),
        lambda session: session.call_tool("search_runbooks", {"query": SENTINEL * 40}),
        lambda session: session.call_tool("search_runbooks", {"query": "dns", "strategy": "semantic_bge"}),
        concurrent,
        reject_grounding,
    ]
    expected_valid = runbook_search.search(valid_query, None, 3).packet
    concurrent_expected = [runbook_search.search(q).packet for q in ("TLS certificate expired", "connection pool",
                                                                      "sourdough bread")]
    (listed, valid, oversized, unexpected, parallel, rejected), consent_log, storage = asyncio.run(
        mcp_session_calls(creds, steps))

    # OAuth really happened: consent approved with the admin token, and a bearer token was issued for the tool scope.
    assert consent_log == [303] and storage.tokens is not None and SCOPE in storage.tokens.scope.split()

    tools = {tool.name: tool for tool in listed.tools}
    assert len(tools) == 11 and "decide_proposal" not in tools
    assert tools["search_runbooks"].annotations.read_only_hint is True
    assert tools["search_runbooks"].annotations.destructive_hint is False
    assert tools["search_runbooks"].input_schema["additionalProperties"] is False

    # Valid search: the authenticated packet, unchanged by transport.
    packet = packet_of(valid)
    assert packet == expected_valid and packet["status"] == "reference_found" and packet["citations"]
    assert packet["authorizes_action"] is False and packet["trust"] == "untrusted_reference_data"

    # Fail-closed searches.
    refused = packet_of(oversized)
    assert refused["status"] == "invalid_request" and refused["items"] == [] and SENTINEL not in oversized.model_dump_json()
    assert unexpected.is_error and "Unexpected arguments" in unexpected.content[0].text
    assert [packet_of(result) for result in parallel] == concurrent_expected
    failed = packet_of(rejected)
    assert failed["status"] == "retrieval_failed" and failed["items"] == [] and failed["citations"] == []

    # Audit: one sanitized row per executed search, correlated with the OAuth client and MCP session.
    rows = search_rows()
    assert len(rows) == 6  # valid, oversized, 3 concurrent, rejected; the unexpected-argument call never ran
    details = [row["detail"] for row in rows]
    assert all(row["actor"] == "mcp-agent" for row in rows)
    assert all(f"client={creds.client_id} session=" in detail and " rpc=" in detail for detail in details)
    assert "status=reference_found grounding=accepted citations=3 error=-" in details[0]
    assert "status=invalid_request grounding=not_attempted citations=0 error=invalid_query" in details[1]
    assert "status=retrieval_failed grounding=rejected citations=0 error=grounding_rejected" in details[-1]
    audit_dump = json.dumps(store.audit_log())
    for secret in (SENTINEL, valid_query, creds.client_secret, creds.admin, storage.tokens.access_token,
                   storage.tokens.refresh_token or "unused-refresh"):
        assert secret not in audit_dump
    assert all(citation not in audit_dump for citation in packet["citations"])

    # Telemetry from the server side of the socket: fixed names and attributes only.
    spans = exporter.snapshot()
    searches = [span for span in spans if span["name"] == "knowledge.runbook.search"]
    assert len(searches) == 6
    assert searches[0]["attributes"]["grounding_outcome"] == "accepted"
    assert {span["attributes"]["audit_event_id"] for span in searches} == {row["id"] for row in rows}
    assert any(span["name"] == "knowledge.grounding.accept" and span["status"] == "ERROR" for span in spans)
    assert any(span["name"] == "mcp.tool.invoke" and span["attributes"].get("tool_name") == "search_runbooks"
               for span in spans)
    span_dump = json.dumps(spans)
    for secret in (SENTINEL, valid_query, creds.client_id, creds.client_secret, storage.tokens.access_token):
        assert secret not in span_dump

    # Read-only: nothing but audit rows changed.
    assert store.get_service()["status"] == "degraded" and store.get_proposals() == []
    assert {row["action"] for row in store.audit_log()} <= {"incident_seeded", "tool_call", "tool_call_rejected"}
    # The unexpected-argument call is refused before dispatch and leaves one allowlisted row (issue #23), no names.
    [refusal] = [row for row in store.audit_log() if row["action"] == "tool_call_rejected"]
    assert refusal["detail"].startswith("search_runbooks reason=unexpected_arguments fields=- client=")


def test_category_wire_values_are_validated_as_sent_over_oauth(live_server):
    """Issue #24 on the wire: the JSON string "null" is refused, a JSON null is an omitted filter, and the SDK's argument
    pre-parsing never turns a JSON-looking string into another value before `runbook_search` sees it."""
    creds, _, _ = live_server
    query = "DNS resolution failures NXDOMAIN"
    cases = [  # (wire arguments, expected status, audited category, audited error)
        ({"query": query}, "reference_found", "-", "-"),
        ({"query": query, "category": None}, "reference_found", "-", "-"),
        ({"query": query, "category": "dns"}, "reference_found", "dns", "-"),
        ({"query": query, "category": "null"}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": " null"}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": "null "}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": "[]"}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": "{}"}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": '["dns"]'}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": ""}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": "nonexistent"}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": json.dumps({"x": SENTINEL})}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": ["dns"]}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": {"category": "dns"}}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": True}, "invalid_request", "invalid", "invalid_category"),
        ({"query": query, "category": 3}, "invalid_request", "invalid", "invalid_category"),
    ]
    steps = [lambda session, arguments=arguments: session.call_tool("search_runbooks", arguments)
             for arguments, *_ in cases]

    async def concurrent(session):
        return await asyncio.gather(*(session.call_tool("search_runbooks", {"query": query, "category": category})
                                      for category in ("null", None, "dns", "null")))

    results, consent_log, storage = asyncio.run(mcp_session_calls(creds, [*steps, concurrent,
        lambda session: session.call_tool("search_runbooks", {"query": "null"})]))
    *singles, parallel, null_query = results
    assert consent_log == [303] and storage.tokens is not None

    for (arguments, status, _, _), result in zip(cases, singles):
        packet = packet_of(result)
        assert packet["status"] == status, arguments
        assert packet == runbook_search.search(arguments["query"], arguments.get("category")).packet, arguments
        assert SENTINEL not in result.model_dump_json()
    assert [packet_of(result)["status"] for result in parallel] == [
        "invalid_request", "reference_found", "reference_found", "invalid_request"]
    assert packet_of(null_query) == runbook_search.search("null").packet

    rows = [row["detail"] for row in search_rows()]
    assert len(rows) == len(cases) + 5
    for (_, _, category, error), detail in zip(cases, rows):
        assert f" category={category} " in detail and f" error={error} " in detail, detail
        assert f"client={creds.client_id} session=" in detail
    assert sorted(re.search(r" category=(\S+) ", detail).group(1) for detail in rows[len(cases):-1]) == [
        "-", "dns", "invalid", "invalid"]
    assert rows[-1].startswith("search_runbooks query_chars=4 ")  # the true length of the string "null"
    assert SENTINEL not in json.dumps(store.audit_log())


def test_unauthenticated_and_forged_bearer_calls_are_refused(live_server):
    creds, _, _ = live_server
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "search_runbooks", "arguments": {"query": "DNS resolution failures"}}}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with httpx2.Client(timeout=10) as raw:
        anonymous = raw.post(f"{creds.public}/mcp", json=body, headers=headers)
        forged = raw.post(f"{creds.public}/mcp", json=body, headers={**headers, "Authorization": "Bearer forged-token"})
        wrong_host = raw.post(f"{creds.public}/mcp", json=body, headers={**headers, "Host": "evil.example"})
    assert anonymous.status_code == 401 and "resource_metadata=" in anonymous.headers["www-authenticate"]
    assert forged.status_code == 401
    assert wrong_host.status_code == 421
    assert search_rows() == []


def test_a_wrong_admin_token_at_consent_issues_no_token(live_server):
    creds, _, _ = live_server
    consent_log: list = []
    with pytest.raises(BaseException) as caught:
        asyncio.run(mcp_session_calls(creds, [lambda s: s.call_tool("search_runbooks", {"query": "dns"})],
                                      admin_token="not-the-admin-token", consent_log=consent_log))
    assert consent_log == [401]  # the consent page refused the token, so no authorization code was issued
    assert "consent refused" in repr(caught.value) or "RuntimeError" in repr(caught.value)
    assert search_rows() == []
