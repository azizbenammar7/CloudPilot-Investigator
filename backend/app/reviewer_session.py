"""Fail-closed checks for the opt-in, single-session reviewer environment."""
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


class ReviewerSessionError(RuntimeError):
    pass


def enabled() -> bool:
    value = os.getenv("CLOUDPILOT_REVIEWER_MODE", "")
    if value not in ("", "0", "1"):
        raise ReviewerSessionError("CLOUDPILOT_REVIEWER_MODE must be 0 or 1")
    return value == "1"


def configured_path() -> Path:
    raw = os.getenv("CLOUDPILOT_DB_PATH", "")
    root_raw = os.getenv("CLOUDPILOT_REVIEWER_DATA_ROOT", "")
    if not raw or not root_raw or not Path(raw).is_absolute() or not Path(root_raw).is_absolute():
        raise ReviewerSessionError("Reviewer mode requires absolute database and data-root paths")
    path, root = Path(raw), Path(root_raw).resolve()
    if path.is_symlink() or path.resolve().parent != root or path.name == "cloudpilot.db":
        raise ReviewerSessionError("Reviewer database must be a direct private session file")
    if not path.is_file() or not root.is_dir() or root.stat().st_mode & 0o077 or path.stat().st_mode & 0o077:
        raise ReviewerSessionError("Reviewer database and directory must exist with private permissions")
    return path


def assert_active(allow_expired: bool = False) -> dict:
    """Read the marker before any normal SQLite connection can create or migrate a DB."""
    path = configured_path()
    session_id = os.getenv("CLOUDPILOT_SESSION_ID", "")
    incident_id = os.getenv("CLOUDPILOT_INCIDENT_ID", "")
    if not session_id or not incident_id or incident_id in ("INC-1042", "INC-2043"):
        raise ReviewerSessionError("Reviewer session and fresh incident IDs are required")
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            rows = db.execute("SELECT id,incident_id,scenario,target_release,expires_at,closed_at FROM reviewer_sessions").fetchall()
            incidents = db.execute("SELECT id FROM incidents").fetchall()
            services = db.execute("SELECT id FROM service").fetchall()
    except sqlite3.Error as exc:
        raise ReviewerSessionError("Reviewer session marker is unavailable") from exc
    if len(rows) != 1 or rows[0][0] != session_id or rows[0][1] != incident_id or rows[0][2] != "timeout-regression-v1":
        raise ReviewerSessionError("Reviewer session marker does not match configuration")
    if incidents != [(incident_id,)] or services != [("checkout-api",)]:
        raise ReviewerSessionError("Reviewer fixture is not isolated")
    try:
        expiry = datetime.fromisoformat(rows[0][4].replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ReviewerSessionError("Reviewer session expiry is invalid") from exc
    if rows[0][5] or expiry.tzinfo is None or (not allow_expired and expiry <= datetime.now(timezone.utc)):
        raise ReviewerSessionError("Reviewer session is closed or expired")
    return {"id": rows[0][0], "incident_id": rows[0][1], "target_release": rows[0][3], "expires_at": rows[0][4]}
