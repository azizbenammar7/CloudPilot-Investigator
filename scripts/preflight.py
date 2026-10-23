#!/usr/bin/env python3
"""Read-only readiness check before a live CloudPilot demo. Makes NO Cominty calls (no credits), changes no
state, and never prints secret values: only whether they are set.

    backend/.venv/bin/python scripts/preflight.py

Exit code 1 if anything blocks the API-driven workflow (investigate -> approve -> continue).
"""
import json
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
API = "http://127.0.0.1:8000"
MCP_LOCAL = "http://127.0.0.1:8001/mcp"
failures = 0


def report(ok: bool | None, check: str, hint: str = ""):
    """ok=True pass, False blocks the demo, None is a warning."""
    global failures
    failures += ok is False
    label = {True: "PASS", False: "FAIL", None: "WARN"}[ok]
    print(f"{label}  {check}" + (f"\n      -> {hint}" if hint and ok is not True else ""))


def read_env() -> dict[str, str]:
    values = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("'\"")
    return values


def http(method: str, url: str) -> tuple[int, dict | None]:
    request = urllib.request.Request(url, method=method, data=b"{}" if method == "POST" else None,
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, None


def ro(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


env = read_env()
missing = [k for k in ("COMINTY_API_KEY", "COMINTY_USER_ID", "COMINTY_AGENT_ID", "CLOUDPILOT_ADMIN_TOKEN") if not env.get(k)]
report(not missing, "Cominty and admin settings present in .env", f"empty: {', '.join(missing)} (see docs/COMINTY_SETUP.md step 7)")
if env.get("COMINTY_USER_ID"):
    report(env["COMINTY_USER_ID"].startswith("user_"), "COMINTY_USER_ID has the user_... form", "copy it from Profile, not the agent id")

try:
    _, health = http("GET", f"{API}/api/health")
    report(bool(health and health["agent_configured"]), "API server sees the Cominty settings",
           "restart the API server: uvicorn reads --env-file only at startup")
    _, board = http("GET", f"{API}/api/dashboard")
    report(board["incident"]["status"] == "open" and not board["proposals"], "Sandbox is open with no proposals",
           "reset the sandbox before the demo (dashboard Reset, admin token)")
    coherent = board["incident"].get("detected_at") and all(log.get("at") for log in board["logs"])
    report(True if coherent else None, "Sandbox uses the timestamped seed timeline",
           "seeded before the chronology fix; a reset applies it")
except (urllib.error.URLError, OSError):
    report(False, "API server reachable on :8000", "start it: cd backend && .venv/bin/uvicorn app.api:app --port 8000 --env-file ../.env")

try:
    status, _ = http("POST", MCP_LOCAL)
except (urllib.error.URLError, OSError):
    status = None
report(status == 401, "MCP server running locally and requiring OAuth", "start it: cd backend && .venv/bin/python -m app.mcp_server --env-file ../.env")

pids = subprocess.run(["pgrep", "-f", "app.mcp_server"], capture_output=True, text=True).stdout.split()
if pids:
    started = subprocess.run(["ps", "-o", "lstart=", "-p", pids[0]], capture_output=True, text=True).stdout.strip()
    started_at = datetime.strptime(started, "%a %b %d %H:%M:%S %Y").timestamp()
    newest = max((BACKEND / "app" / f).stat().st_mtime for f in ("mcp_server.py", "mcp_auth.py", "store.py"))
    report(True if started_at >= newest else None, "MCP server runs the current code",
           "code changed after it started; restart it (this briefly drops the public endpoint)")

public = env.get("CLOUDPILOT_MCP_PUBLIC_URL", "").rstrip("/")
if public:
    try:
        status, metadata = http("GET", f"{public}/.well-known/oauth-protected-resource/mcp")
        report(status == 200 and metadata["resource"] == f"{public}/mcp", "Public tunnel serves OAuth discovery",
               "start the tunnel: CLOUDPILOT_TUNNEL=ngrok scripts/mcp_tunnel.sh")
    except (urllib.error.URLError, OSError):
        report(False, "Public tunnel reachable", "start the tunnel: CLOUDPILOT_TUNNEL=ngrok scripts/mcp_tunnel.sh")

auth_db = BACKEND / env.get("CLOUDPILOT_MCP_AUTH_DB_PATH", "./mcp_auth.db")
if auth_db.exists():
    now, client = int(time.time()), env.get("CLOUDPILOT_MCP_OAUTH_CLIENT_ID", "")
    with ro(auth_db) as db:
        live = {r["kind"] for r in db.execute("SELECT kind FROM oauth_tokens WHERE client_id=? AND expires_at>=?", (client, now))}
    if "access" in live:
        report(True, "Cominty holds a valid MCP access token")
    elif "refresh" in live:
        report(None, "Cominty access token expired; it must refresh",
               "refresh is implemented and tested locally but not yet observed from Cominty; if tools fail, reconnect the MCP server in Cominty")
    else:
        report(False, "Cominty has an MCP grant", "connect the MCP server in Cominty and approve the consent page")

print(f"\n{'Ready' if not failures else f'{failures} blocking issue(s)'}. No Cominty calls were made.")
sys.exit(1 if failures else 0)
