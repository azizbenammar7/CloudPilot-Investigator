"""Render the reviewed static HTML report to a downloadable PDF with Chrome."""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "frontend/demo/public/reports"
HTML = REPORTS / "INC-1042-postmortem.html"
PDF = REPORTS / "INC-1042-postmortem.pdf"


def main() -> None:
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if chrome is None:
        candidate = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if candidate.exists():
            chrome = str(candidate)
    if chrome is None:
        raise RuntimeError("Chrome or Chromium is required to render the public PDF")
    if not HTML.exists():
        raise RuntimeError("Run scripts/build_public_demo.py first")

    class QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(REPORTS.parent)))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="cloudpilot-pdf-") as profile:
            url = f"http://127.0.0.1:{server.server_port}/reports/{HTML.name}"
            subprocess.run([
                chrome, "--headless", "--disable-gpu", "--disable-background-networking",
                "--no-first-run", "--no-default-browser-check", "--no-pdf-header-footer",
                f"--user-data-dir={profile}", f"--print-to-pdf={PDF}", url,
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    finally:
        server.shutdown()
        server.server_close()
    if not PDF.exists() or PDF.stat().st_size < 1000:
        raise RuntimeError("PDF rendering did not produce a usable file")
    print(f"Rendered {PDF.relative_to(ROOT)} ({PDF.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
