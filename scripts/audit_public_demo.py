"""Fail closed on sensitive material in the deployable static output."""

import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend/dist-demo"
SOURCE = json.loads((ROOT / "docs/evidence/live-execution.json").read_text(encoding="utf-8"))


def main() -> None:
    if not (DIST / "index.html").exists():
        raise RuntimeError("Build the public demo before auditing it")
    files = [path for path in DIST.rglob("*") if path.is_file()]
    banned_suffixes = {".db", ".sqlite", ".sqlite3", ".env", ".map", ".pem", ".key"}
    sensitive = {
        SOURCE["source"]["snapshot_sha256"],
        SOURCE["verified_sandbox_state"]["proposal"]["id"],
    }
    for run in SOURCE["verified_sandbox_state"]["agent_runs"]:
        sensitive.add(run["thread_id"])
        sensitive.add(run["message_id"])
    patterns = [
        re.compile(rb"(?i)(CLOUDPILOT_ADMIN_TOKEN|COMINTY_API_KEY|MCP_OAUTH_CLIENT|VITE_API_URL|/api/|/mcp|/oauth|/authorize)"),
        re.compile(rb"(?i)(/Users/|/home/|[A-Z]:\\Users\\|\.env(?:\b|/)|(?:bearer\s+[A-Za-z0-9._~-]{8,}))"),
        re.compile(rb"(?i)(gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]+PRIVATE KEY-----)"),
        re.compile(rb"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"),
    ]
    for path in files:
        if path.suffix.lower() in banned_suffixes or path.name.startswith(".env"):
            raise ValueError(f"Forbidden public file: {path.relative_to(DIST)}")
        raw = path.read_bytes()
        for value in sensitive:
            if value.encode() in raw:
                raise ValueError(f"Private identifier in public file: {path.relative_to(DIST)}")
        if path.suffix.lower() in {".js", ".json", ".html", ".md", ".css", ""}:
            for pattern in patterns:
                if pattern.search(raw):
                    raise ValueError(f"Sensitive pattern in public file: {path.relative_to(DIST)}")
    replay = json.loads((ROOT / "frontend/demo/src/data/replay.json").read_text(encoding="utf-8"))
    evaluation = json.loads((ROOT / "frontend/demo/src/data/evaluations.json").read_text(encoding="utf-8"))
    if len(replay["events"]) != 35 or len(evaluation["cases"]) != 26:
        raise ValueError("Public event or case count changed")
    if not (DIST / "reports/INC-1042-postmortem.pdf").read_bytes().startswith(b"%PDF-"):
        raise ValueError("Missing or invalid public PDF")
    if (DIST / "_headers").read_text(encoding="utf-8").count("connect-src 'none'") < 2:
        raise ValueError("Static document network policy missing")
    print(f"Public artifact audit passed: {len(files)} static files, 35 events, 26 scenarios")


if __name__ == "__main__":
    main()
