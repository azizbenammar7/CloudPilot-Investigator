"""Offline runner for the citation-provenance evaluation v2 (Phase 2.2 milestone 4). Not part of the application.

These metrics evaluate deterministic scoring logic on synthetic labelled fixtures. They do not measure LLM accuracy,
hallucination rate, semantic support or real-agent grounding.

This module is isolated synthetic fixture setup. For each scenario it:
1. creates a fresh temporary directory and a new SQLite file in it, holding only the synthetic audit and ledger rows
   the fixture lists (ledger DDL: `store._LEDGER_SCHEMA`; audit table: the same columns `store.initialize` creates);
2. runs the unchanged production verifier, `citation_provenance.verify_report`, on that file (read-only), with the
   authoritative index;
3. deletes the directory.
Scoring is `app.citation_eval_v2.summarize`. Nothing here classifies provenance itself.

It lives outside `app/` on purpose: inside the application package only `store` may name or write the ledger tables
(test_citation_ledger_schema.py), and no application module imports this one. It never opens any other database: the
scenario path is always explicit, so CLOUDPILOT_DB_PATH and the ledger flag are never consulted. No network, no LLM,
no agent.
"""
from __future__ import annotations

import hashlib
import sqlite3
import tempfile
from pathlib import Path

from app import citation_check, citation_eval_v2, citation_provenance, store
from app.knowledge.index import KnowledgeIndex

# Fixed synthetic corpora; "corpus" is the authoritative index's own fingerprint.
_SYNTHETIC_FINGERPRINTS = {symbol: hashlib.sha256(f"cloudpilot.synthetic-corpus.{symbol}".encode()).hexdigest()
                           for symbol in citation_eval_v2.FINGERPRINT_SYMBOLS if symbol != "corpus"}
# Only the shape the reader depends on is reproduced (action, and the tool name that starts `detail`). The actor says
# honestly that these rows are fixtures.
_AUDIT_DDL = ("CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL, "
              "action TEXT NOT NULL, detail TEXT NOT NULL)")
_AUDIT_ROWS = {
    "search": ("tool_call", "search_runbooks synthetic-fixture-row"),
    "legacy_search": ("tool_call", "search_runbooks synthetic-fixture-row without-ledger"),
    "other_tool": ("tool_call", "get_incident synthetic-fixture-row"),
    "rejected_search": ("tool_call_rejected", "search_runbooks reason=forbidden_tool synthetic-fixture-row"),
}
_ACTOR = "synthetic-fixture"
_AT = "2026-01-01T00:00:00+00:00"


def fingerprints(index: KnowledgeIndex) -> dict:
    values = {"corpus": index.fingerprint, **_SYNTHETIC_FINGERPRINTS}
    if len(set(values.values())) != len(values):
        raise ValueError("synthetic fingerprints collide with the corpus")
    return values


def materialize(ledger: dict, path: Path, fingerprint_values: dict) -> None:
    """Writes exactly the fixture's synthetic rows into a new file at `path`. Refuses an existing file."""
    if ledger["database"] == "missing":
        return
    path = Path(path)
    if path.exists():
        raise ValueError("refusing to write to an existing database")
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(_AUDIT_DDL)
        if ledger["database"] == "present":
            db.executescript(store._LEDGER_SCHEMA)
        with db:
            for event in ledger["events"]:
                action, detail = _AUDIT_ROWS[event["kind"]]
                db.execute("INSERT INTO audit (id, at, actor, action, detail) VALUES (?,?,?,?,?)",
                           (event["audit_id"], _AT, _ACTOR, action, detail))
                if event["kind"] != "search":
                    continue
                citations = event["citations"]
                fingerprint = None if event["fingerprint"] is None else fingerprint_values[event["fingerprint"]]
                db.execute("INSERT INTO runbook_retrievals (audit_id, index_fingerprint, status, citation_count, "
                           "client_ref, session_ref, attribution) VALUES (?,?,?,?,?,?,?)",
                           (event["audit_id"], fingerprint, event["status"],
                            event.get("recorded_citation_count", len(citations)), event["client"],
                            citation_eval_v2.session_ref(event["session"]), event["attribution"]))
                for position, citation in enumerate(citations, start=1):
                    db.execute("INSERT INTO runbook_retrieval_citations (audit_id, position, citation, doc_id) "
                               "VALUES (?,?,?,?)", (event["audit_id"], position, citation, citation.split("@", 1)[0]))
    finally:
        db.close()


def predict(fixture: dict, index: KnowledgeIndex, fingerprint_values: dict) -> dict:
    """The production verifier's answer for one scenario, as plain labels (no report text, no citation strings)."""
    scope = citation_eval_v2.provenance_scope(fixture["scope"])
    with tempfile.TemporaryDirectory(prefix="cloudpilot-citation-v2-") as directory:
        path = Path(directory) / "synthetic-ledger.sqlite"
        materialize(fixture["ledger"], path, fingerprint_values)
        result = citation_provenance.verify_report(fixture["report"], scope, path=path, index=index)
    symbols = {value: symbol for symbol, value in fingerprint_values.items()}
    return {"scope": {"complete": result.scope_complete, "reason": result.scope_reason,
                      "fingerprint": None if result.fingerprint is None
                      else symbols.get(result.fingerprint, "unrecognized")},
            "findings": [{"status": f.status, "reason": f.reason, "notes": list(f.notes),
                          "duplicate_of": f.duplicate_of, "provenance": f.provenance,
                          "provenance_reason": f.provenance_reason, "audit_ids": list(f.audit_ids)}
                         for f in result.findings],
            "input_errors": list(result.citation_report.input_errors)}


def run_evaluation(fixtures: list[dict] | None = None, index=None) -> dict:
    fixtures = citation_eval_v2.load_fixtures() if fixtures is None else fixtures
    index = citation_check.load_authoritative_index() if index is None else index
    if type(index) is not KnowledgeIndex:
        raise ValueError("the authoritative runbook index is unavailable")
    values = fingerprints(index)
    predictions = [predict(fixture, index, values) for fixture in fixtures]
    return citation_eval_v2.summarize(fixtures, predictions, index.fingerprint)
