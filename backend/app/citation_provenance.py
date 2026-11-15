"""Offline citation provenance for free-text reports (Phase 2.2 milestone 3, contract §6.3).

Two questions, kept apart from everything else:
1. Identifier validity (Phase 2.1, `citation_check`, unchanged): does a cited identifier name a real chunk?
2. Retrieval provenance (this module): was that exact canonical citation returned by `search_runbooks` inside one
   authenticated, transport-validated MCP session and a bounded audit-id range?

It does not judge relevance or semantic support, and it never attributes anything to a Cominty run: a session is only
a session. Each Phase 2.1 `valid` finding gets one of four statuses:
    retrieved_in_scope      returned in the scope session (the audit ids are listed)
    retrieved_out_of_scope  returned in the range only to other clients or sessions, under the same corpus fingerprint
    not_retrieved           absent from a complete, unambiguous range (not "fabricated": Phase 2.1 already says the
                            identifier is real)
    unverifiable            anything that cannot be proved: an incomplete, ambiguous or unreadable history, another
                            corpus fingerprint, or no snapshot at all
Findings that are not `valid` keep their Phase 2.1 result and get no provenance. Pure and deterministic over a
read-only snapshot: no network, no LLM, no writes. Results hold offsets, canonical index citations and audit ids; never
report text, queries, tokens or session ids.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from . import citation_check, store
from .store import ProvenanceScope, ScopeSnapshot

PROVENANCE_STATUSES = ("retrieved_in_scope", "retrieved_out_of_scope", "not_retrieved", "unverifiable")

__all__ = ["PROVENANCE_STATUSES", "ProvenanceFinding", "ProvenanceReport", "ProvenanceScope", "ScopeSnapshot",
           "assess", "verify_report"]


@dataclass(frozen=True)
class ProvenanceFinding:
    """One Phase 2.1 finding (copied field for field) plus its provenance. `provenance` is None unless the finding is
    Phase 2.1 `valid`."""
    start: int
    end: int
    status: str
    reason: str
    citation: str | None
    doc_id: str | None
    notes: tuple[str, ...]
    duplicate_of: int | None
    provenance: str | None
    provenance_reason: str | None
    audit_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class ProvenanceReport:
    findings: tuple[ProvenanceFinding, ...]
    scope_complete: bool
    scope_reason: str
    fingerprint: str | None
    citation_report: citation_check.CitationReport

    def summary(self) -> dict:
        """Content-free counts, safe to log or store."""
        by_provenance = {status: 0 for status in PROVENANCE_STATUSES}
        for finding in self.findings:
            if finding.provenance is not None:
                by_provenance[finding.provenance] += 1
        return {"by_provenance": by_provenance, "scope_complete": self.scope_complete,
                "scope_reason": self.scope_reason, "fingerprint": self.fingerprint,
                "citation_check": self.citation_report.summary()}

    def to_dict(self) -> dict:
        return {"findings": [asdict(finding) for finding in self.findings], **self.summary()}


def _classify(finding, report: citation_check.CitationReport, snapshot: ScopeSnapshot,
              in_scope: dict[str, tuple[int, ...]]) -> tuple[str | None, str | None, tuple[int, ...]]:
    if finding.status != "valid":
        return None, None, ()
    if not snapshot.complete:
        return "unverifiable", snapshot.reason, ()
    if report.source_fingerprint != snapshot.fingerprint:
        return "unverifiable", "fingerprint_mismatch", ()
    if finding.citation in in_scope:
        return "retrieved_in_scope", "retrieved", in_scope[finding.citation]
    if finding.citation in snapshot.out_of_scope:
        return "retrieved_out_of_scope", "retrieved_elsewhere", ()
    if finding.citation in snapshot.other_fingerprint:
        return "unverifiable", "fingerprint_mismatch", ()
    return "not_retrieved", "absent_from_complete_range", ()


def _report(report: citation_check.CitationReport, snapshot: ScopeSnapshot) -> ProvenanceReport:
    in_scope = dict(snapshot.in_scope)
    findings = []
    for finding in report.findings:
        provenance, reason, audit_ids = _classify(finding, report, snapshot, in_scope)
        findings.append(ProvenanceFinding(finding.start, finding.end, finding.status, finding.reason, finding.citation,
                                          finding.doc_id, tuple(finding.notes), finding.duplicate_of, provenance,
                                          reason, tuple(audit_ids)))
    return ProvenanceReport(tuple(findings), snapshot.complete, snapshot.reason, snapshot.fingerprint, report)


def assess(report: citation_check.CitationReport, snapshot: ScopeSnapshot | None) -> ProvenanceReport:
    """Classify the `valid` findings of a Phase 2.1 report against a snapshot. Never raises: a missing or malformed
    snapshot, or any internal failure, makes every `valid` finding unverifiable."""
    if type(snapshot) is not ScopeSnapshot:
        snapshot = ScopeSnapshot(complete=False, reason="snapshot_unavailable")
    try:
        return _report(report, snapshot)
    except Exception:
        return _report(report, ScopeSnapshot(complete=False, reason="verifier_failure"))


def verify_report(report: object, scope: ProvenanceScope, *, path=None, index=None) -> ProvenanceReport:
    """Read the ledger for `scope` (read-only), run Phase 2.1 against the authoritative index with the snapshot's own
    fingerprint as the expected source set (never one taken from the report), then classify. An incomplete snapshot
    still gets identifier checks, and every `valid` finding is unverifiable."""
    snapshot = store.load_provenance_scope(scope, path=path)
    index = citation_check.load_authoritative_index() if index is None else index
    expected = snapshot.fingerprint if snapshot.complete else None
    return assess(citation_check.check_report(report, index, expected_fingerprint=expected), snapshot)
