"""Offline entry boundary for synthetic trajectory fixtures.

This module only loads local JSON and calls pure scorers. It never opens the
application database, starts MCP, or sends an agent/network request.
"""
from __future__ import annotations

from pathlib import Path

from app import trajectory_eval


def run(path: Path = trajectory_eval.FIXTURES, *, split: str | None = None) -> dict:
    fixtures = trajectory_eval.load_fixtures(path, split=split)
    return trajectory_eval.run_evaluation(fixtures)
