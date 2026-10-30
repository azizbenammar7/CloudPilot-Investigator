"""Serve one sanitized trace projection on loopback, without a trace API route."""
import argparse
import base64
import json
import os
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.trace_correlation import build_projection
from show_offline_trace import capture_mocked


def serve(projection, port=4186, *, demo=False):
    built = ROOT / "frontend" / "dist-explorer"
    index = built / "index.html"
    if not index.is_file():
        raise SystemExit("Build the local explorer first: cd frontend && npm run build:explorer")
    token = os.getenv("CLOUDPILOT_EXPLORER_TEST_TOKEN") if demo else None
    token = token or secrets.token_urlsafe(24)
    encoded = base64.b64encode(json.dumps(projection, separators=(",", ":")).encode("ascii")).decode("ascii")
    page = index.read_text().replace("<!--SNAPSHOT-->",
                                     f'<script id="trace-snapshot" type="application/json">{encoded}</script>')

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                self.send_error(403)
                return
            path = urlsplit(self.path).path
            if path == f"/view/{token}":
                body, mime = page.encode(), "text/html; charset=utf-8"
            elif path.startswith("/assets/") and path[8:] and "/" not in path[8:]:
                asset = built / "assets" / path[8:]
                if not asset.is_file():
                    self.send_error(404)
                    return
                body = asset.read_bytes()
                mime = "text/css" if asset.suffix == ".css" else "text/javascript" if asset.suffix == ".js" else "application/octet-stream"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                             "img-src 'self'; connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            # The private access path must not enter logs.
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Local trace explorer: http://127.0.0.1:{port}/view/{token}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Local-only, read-only Agent Trace Explorer")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true", help="capture a fully mocked disposable investigation")
    source.add_argument("--spans-json", type=Path, help="explicit local sanitized span snapshot")
    parser.add_argument("--db", type=Path, help="private SQLite database for --spans-json")
    parser.add_argument("--session-id", help="required for a reviewer-mode database")
    parser.add_argument("--run-id", type=int, help="select one local run")
    parser.add_argument("--port", type=int, default=4186)
    args = parser.parse_args()
    if args.demo:
        if args.run_id is not None:
            parser.error("--run-id requires --spans-json and --db")
        projection = capture_mocked()["projection"]
    else:
        if not args.db:
            parser.error("--db is required with --spans-json")
        if args.spans_json.stat().st_size > 8 * 1024 * 1024:
            parser.error("Span snapshot exceeds the local 8 MiB limit")
        spans = json.loads(args.spans_json.read_text())
        if isinstance(spans, dict):
            spans = spans.get("spans")
        if not isinstance(spans, list):
            parser.error("Span snapshot must be a JSON list or an object containing 'spans'")
        projection = build_projection(spans, args.db, session_id=args.session_id, selected_run_id=args.run_id)
    serve(projection, args.port, demo=args.demo)


if __name__ == "__main__":
    main()
