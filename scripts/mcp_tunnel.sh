#!/usr/bin/env bash
# Opens the PUBLIC HTTPS tunnel to the local MCP server. Running this exposes the server to the internet:
# only do it once the account owner has approved. Nothing here installs software or stores credentials.
#
#   Cloudflare named tunnel (recommended, stable hostname; needs a domain on Cloudflare):
#     brew install cloudflared && cloudflared tunnel login
#     cloudflared tunnel create cloudpilot-mcp && cloudflared tunnel route dns cloudpilot-mcp mcp.example.com
#     CLOUDPILOT_TUNNEL=cloudflared CLOUDPILOT_TUNNEL_NAME=cloudpilot-mcp scripts/mcp_tunnel.sh
#   ngrok with your free static domain (CLOUDPILOT_MCP_PUBLIC_URL must be https://<that domain>):
#     brew install ngrok
#     read -rs "T?ngrok authtoken: "; ngrok config add-authtoken "$T"; unset T   # hidden prompt, nothing in history
#     CLOUDPILOT_TUNNEL=ngrok scripts/mcp_tunnel.sh
#   ngrok's free plan shows a one-time "Visit Site" warning page to browsers (not to API clients); click through it
#   once when the consent page opens. The local inspector (127.0.0.1:4040) is disabled because it would record
#   OAuth codes and tokens.
#
# The hostname must equal CLOUDPILOT_MCP_PUBLIC_URL in .env, and the tunnel must forward the original Host
# header (both tools do by default); the server answers 421 to any other Host.
set -euo pipefail
cd "$(dirname "$0")/.."

read_env() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true; }
PUBLIC_URL="${CLOUDPILOT_MCP_PUBLIC_URL:-$(read_env CLOUDPILOT_MCP_PUBLIC_URL)}"
PORT="${CLOUDPILOT_MCP_PORT:-$(read_env CLOUDPILOT_MCP_PORT)}"
PORT="${PORT:-8001}"
LOCAL="http://127.0.0.1:${PORT}"

case "$PUBLIC_URL" in
  https://*) ;;
  *) echo "CLOUDPILOT_MCP_PUBLIC_URL must be the https:// tunnel origin (set it in .env)." >&2; exit 1 ;;
esac
HOST="${PUBLIC_URL#https://}"

# Refuse to publish anything that is not the authenticated server: /mcp must demand a token.
status="$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Host: ${HOST}" \
  -H 'Accept: application/json, text/event-stream' -H 'Content-Type: application/json' -d '{}' "${LOCAL}/mcp" || true)"
if [ "$status" != "401" ]; then
  echo "Expected 401 from ${LOCAL}/mcp with Host ${HOST}, got '${status}'." >&2
  echo "Start it first: cd backend && .venv/bin/python -m app.mcp_server --env-file ../.env" >&2
  exit 1
fi

confirm() {
  read -r -p "This makes ${PUBLIC_URL}/mcp reachable from the internet. Type 'expose' to continue: " answer
  [ "$answer" = "expose" ] || { echo "Aborted."; exit 1; }
}

case "${CLOUDPILOT_TUNNEL:-}" in
  cloudflared) confirm; exec cloudflared tunnel --no-autoupdate run --url "$LOCAL" "${CLOUDPILOT_TUNNEL_NAME:?set CLOUDPILOT_TUNNEL_NAME}" ;;
  ngrok)
    command -v ngrok >/dev/null || { echo "ngrok is not installed (brew install ngrok)." >&2; exit 1; }
    have_token=no
    [ -n "${NGROK_AUTHTOKEN:-}" ] && have_token=yes
    for cfg in "$HOME/Library/Application Support/ngrok/ngrok.yml" "$HOME/.config/ngrok/ngrok.yml"; do
      grep -qs '^[[:space:]]*authtoken' "$cfg" && have_token=yes
    done
    if [ "$have_token" != yes ]; then
      echo "No ngrok authtoken configured. Run: read -rs \"T?ngrok authtoken: \"; ngrok config add-authtoken \"\$T\"; unset T" >&2
      exit 1
    fi
    confirm
    exec ngrok http "$LOCAL" --url "$PUBLIC_URL" --inspect=false --log stdout --log-format logfmt ;;
  *)           echo "Set CLOUDPILOT_TUNNEL=cloudflared or CLOUDPILOT_TUNNEL=ngrok." >&2; exit 1 ;;
esac
