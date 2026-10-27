"""Generate the reviewed, static-only Phase 4D evidence bundle.

This script reads committed sanitized inputs. It never opens the live SQLite
database and the generated output is deliberately smaller than either source.
"""

import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.replay import build_replay, html_report, markdown_report, read_export  # noqa: E402

OUT = ROOT / "frontend/demo"
PUBLIC = OUT / "public"
REPORTS = PUBLIC / "reports"


def public_text(value: str, proposal_id: str, snapshot_hash: str) -> str:
    value = re.sub(
        r"Snapshot SHA-256: (?:`|<code>)?" + re.escape(snapshot_hash) + r"(?:`|</code>)?",
        "Private snapshot fingerprint omitted from this public copy",
        value,
    )
    return value.replace(proposal_id, "recorded-proposal").replace(snapshot_hash, "[private snapshot hash omitted]")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> None:
    source = read_export()
    proposal_id = source["verified_sandbox_state"]["proposal"]["id"]
    snapshot_hash = source["source"]["snapshot_sha256"]
    replay = build_replay(source)
    if len(replay["events"]) != 35:
        raise ValueError("Expected 35 source-backed historical replay steps")
    public_replay = {
        "scope": replay["scope"],
        "events": replay["events"],
        "comparison": replay["comparison"],
        "limitations": replay["limitations"],
    }
    replay_text = public_text(json.dumps(public_replay, ensure_ascii=False, indent=2), proposal_id, snapshot_hash)
    write_text(OUT / "src/data/replay.json", replay_text + "\n")

    evaluation = json.loads((ROOT / "frontend/src/evaluation-report.json").read_text(encoding="utf-8"))
    if evaluation["summary"]["total"] != 22:
        raise ValueError("Expected 22 offline evaluation cases")
    public_evaluation = {
        "summary": evaluation["summary"],
        "limitations": evaluation["limitations"],
        "cases": [
            {key: case[key] for key in ("scenario_id", "category", "test_mode", "status", "expected_behavior")}
            for case in evaluation["cases"]
        ],
    }
    write_text(OUT / "src/data/evaluations.json", json.dumps(public_evaluation, ensure_ascii=False, indent=2) + "\n")

    markdown = public_text(markdown_report(source), proposal_id, snapshot_hash)
    html = public_text(html_report(source), proposal_id, snapshot_hash)
    style = re.search(r"<style>(.*?)</style>", html, re.DOTALL)
    if not style:
        raise ValueError("Expected report stylesheet")
    html = html.replace(style.group(0), '<link rel="stylesheet" href="/reports/report.css">')
    write_text(REPORTS / "INC-1042-postmortem.md", markdown)
    write_text(REPORTS / "INC-1042-postmortem.html", html)
    mobile_style = "@media(max-width:600px){body{margin:1rem auto;padding:0 1rem;font-size:14px}h1{font-size:1.65rem;line-height:1.3}h2{font-size:1.25rem}table{font-size:8px}}"
    write_text(REPORTS / "report.css", style.group(1) + "\n" + mobile_style + "\n")


if __name__ == "__main__":
    main()
