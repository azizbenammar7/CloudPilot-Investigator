"""Local production-like static preview, including Cloudflare Pages _headers."""

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist-demo"


def header_rules() -> dict[str, dict[str, str]]:
    rules: dict[str, dict[str, str]] = {}
    pattern = ""
    for line in (DIST / "_headers").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        if not line.startswith(" "):
            pattern = line.strip()
            rules[pattern] = {}
        else:
            key, value = line.strip().split(":", 1)
            rules[pattern][key] = value.strip()
    return rules


def main() -> None:
    if not (DIST / "index.html").exists():
        raise RuntimeError("Run npm run build:demo first")
    rules = header_rules()

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(DIST), **kwargs)

        def end_headers(self):
            headers = dict(rules["/*"])
            if self.path in ("/", "/index.html"):
                headers.update(rules[self.path])
            elif self.path.startswith("/reports/"):
                headers.update(rules["/reports/*"])
            for key, value in headers.items():
                self.send_header(key, value)
            super().end_headers()

        def log_message(self, *_args):
            pass

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 4173
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Serving static demo on http://127.0.0.1:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
