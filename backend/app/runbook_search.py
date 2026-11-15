"""Read-only runbook search behind the `search_runbooks` MCP tool (Phase 7B).

One request: strict argument checks, BM25 retrieval at the 0.35 coverage gate, a grounding packet, and authentication of
that packet against the retrieval response from the same call. Only `verdict.packet` from a usable verdict is returned;
everything else becomes a refusal packet with the same keys and a fixed error category.

Runbooks are synthetic reference material, never observations about the current incident, and they grant no approval.
This module holds no SQLite connection and imports nothing that can change incident, approval, rollback or OAuth state.
`search` never raises and never returns caller input in any field other than the validated packet.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import secrets
import threading
import unicodedata
from dataclasses import dataclass

from . import telemetry
from .knowledge.corpus import CATEGORIES, load_corpus
from .knowledge.engine import (DEFAULT_MIN_COVERAGE, DEFAULT_STRATEGY, CoverageGate, Filters, KnowledgeEngine,
                               RetrievalResponse)
from .knowledge.retrievers import BM25Retriever
from .knowledge.grounding import (SCHEMA, SCORE_NOTICE, _GUIDANCE, accept_grounding_packet, grounding_packet,
                                  resolve_citation)

MAX_QUERY_CHARS = 500
DEFAULT_K = 3
MAX_K = 5
ERRORS = frozenset({"invalid_query", "invalid_category", "invalid_k", "invalid_filter", "retrieval_failed",
                    "grounding_rejected", "service_unavailable"})
_REFUSALS = frozenset({"invalid_request", "retrieval_failed"})
_ALLOWED_CONTROLS = frozenset("\t\n\r")
# Unicode "other" categories: controls, format characters (zero-width, bidi overrides), surrogates, private use, unassigned.
_REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})
# Keys the audit query reference. Process-local and never persisted or logged, so a stored reference cannot be
# reversed by hashing guessed queries. References correlate calls within one server process only.
_QUERY_KEY = secrets.token_bytes(32)


@dataclass(frozen=True)
class SearchOutcome:
    """`packet` is what the caller receives. The other fields are content-free metadata for audit and telemetry."""
    packet: dict
    status: str
    grounding: str            # "accepted" | "rejected" | "not_attempted"
    error: str | None         # one of ERRORS
    citations: int
    query_chars: int          # capped at MAX_QUERY_CHARS + 1
    query_ref: str            # keyed digest, or "-" when the query is unusable
    audit_category: str       # the exact enum value, "-" when omitted, "invalid" otherwise
    audit_k: int | str        # the validated integer, or "-"


def refusal_packet(status: str, index_fingerprint: str) -> dict:
    """The fail-closed packet: the validator's schema with no items, citations, conflicts or document lists."""
    if status not in _REFUSALS:
        raise ValueError("refusals are invalid_request or retrieval_failed")
    return {"schema": SCHEMA, "trust": "untrusted_reference_data", "authorizes_action": False, "status": status,
            "guidance": _GUIDANCE[status], "score_notice": SCORE_NOTICE, "strategy": DEFAULT_STRATEGY,
            "index_fingerprint": index_fingerprint, "items": [], "citations": [], "conflicts": [],
            "withheld_documents": [], "superseded_excluded": [], "fallback": None}


def _query_problem(query: object) -> bool:
    if type(query) is not str or not query.strip() or len(query) > MAX_QUERY_CHARS:
        return True
    return any(unicodedata.category(char) in _REFUSED_CATEGORIES and char not in _ALLOWED_CONTROLS for char in query)


def _query_metadata(query: object) -> tuple[int, str]:
    if type(query) is not str:
        return 0, "-"
    if len(query) > MAX_QUERY_CHARS:
        return MAX_QUERY_CHARS + 1, "-"
    try:
        digest = hmac.new(_QUERY_KEY, query.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    except UnicodeEncodeError:  # lone surrogates
        digest = "-"
    return len(query), digest


def _known_category(category: object) -> bool:
    return type(category) is str and category in CATEGORIES


def _valid_k(k: object) -> bool:
    return type(k) is int and 1 <= k <= MAX_K


def _metadata(query: object, category: object, k: object) -> tuple:
    """Audit-safe summaries of every argument, each judged on its own (one invalid argument never hides another)."""
    audit_category = "-" if category is None else category if _known_category(category) else "invalid"
    return (*_query_metadata(query), audit_category, k if _valid_k(k) else "-")


def _argument_error(query: object, category: object, k: object) -> str | None:
    if _query_problem(query):
        return "invalid_query"
    if category is not None and not _known_category(category):
        return "invalid_category"
    if not _valid_k(k):
        return "invalid_k"
    return None


class RunbookSearch:
    def __init__(self, engine: KnowledgeEngine):
        # Only the shipped default: BM25 at coverage 0.35. Experimental gates and retrievers cannot be wrapped, including
        # a replacement registered under the "bm25" name.
        if (type(engine) is not KnowledgeEngine or type(engine.gate) is not CoverageGate
                or engine.gate.min_coverage != DEFAULT_MIN_COVERAGE or engine.min_coverage != DEFAULT_MIN_COVERAGE
                or type(engine.strategies.get(DEFAULT_STRATEGY)) is not BM25Retriever):
            raise ValueError("runbook search requires the default BM25 engine at coverage 0.35")
        self.engine = engine

    def _outcome(self, packet: dict, grounding: str, error: str | None, metadata: tuple) -> SearchOutcome:
        return SearchOutcome(packet, packet["status"], grounding, error, len(packet["items"]), *metadata)

    def _refuse(self, status: str, grounding: str, error: str, metadata: tuple) -> SearchOutcome:
        return self._outcome(refusal_packet(status, self.engine.index.fingerprint), grounding, error, metadata)

    def search(self, query: object, category: object = None, k: object = DEFAULT_K) -> SearchOutcome:
        metadata = _metadata(query, category, k)
        error = _argument_error(query, category, k)
        if error:
            return self._refuse("invalid_request", "not_attempted", error, metadata)
        try:
            response = self.engine.retrieve(query, strategy=DEFAULT_STRATEGY, k=k, filters=Filters(category=category),
                                            include_superseded=False)
        except Exception:
            return self._refuse("retrieval_failed", "not_attempted", "retrieval_failed", metadata)
        with telemetry.span("knowledge.grounding.accept") as current:
            try:
                packet = grounding_packet(response, self.engine.index)
                verdict = accept_grounding_packet(packet, self.engine, trusted_response=response)
                snapshot = verdict.packet if verdict.usable is True else None
            except Exception:
                snapshot = None
            accepted = type(snapshot) is dict
            telemetry.attribute(current, "grounding_outcome", "accepted" if accepted else "rejected")
            if not accepted:
                telemetry.mark_error(current)
        if not accepted:
            return self._refuse("retrieval_failed", "rejected", "grounding_rejected", metadata)
        # The verdict's snapshot is already private; copy again so no two callers ever share one object.
        packet = copy.deepcopy(snapshot)
        return self._outcome(packet, "accepted", _response_error(response), metadata)


def _response_error(response: RetrievalResponse) -> str | None:
    if response.status == "failed":
        return "retrieval_failed"
    if response.status == "invalid_request":
        return response.failure_category if response.failure_category in ERRORS else "retrieval_failed"
    return None


_default: RunbookSearch | None = None
_lock = threading.Lock()


def default_service() -> RunbookSearch | None:
    """The process-wide service over the shipped corpus, built once. None (and retried next call) if it cannot load."""
    global _default
    if _default is not None:  # set once; the lock only serialises the first build (or a retry after a failed one)
        return _default
    with _lock:
        if _default is None:
            try:
                _default = RunbookSearch(KnowledgeEngine(load_corpus()))
            except Exception:
                return None
        return _default


def search(query: object, category: object = None, k: object = DEFAULT_K) -> SearchOutcome:
    """The tool's entry point. Never raises: any unexpected failure becomes a retrieval_failed refusal."""
    service = default_service()
    if service is None:
        return SearchOutcome(refusal_packet("retrieval_failed", ""), "retrieval_failed", "not_attempted",
                             "service_unavailable", 0, *_metadata(query, category, k))
    try:
        return service.search(query, category, k)
    except Exception:
        return service._refuse("retrieval_failed", "not_attempted", "retrieval_failed", _metadata(query, category, k))


class CitationAuthority:
    """A read-only view of the serving index for the Phase 2.2 citation ledger: its fingerprint and an exact citation
    lookup. The store validates ledger records against this without importing the knowledge package (the MCP server is
    the only bridge between the two). It exposes no text and cannot change the index."""
    __slots__ = ("_index",)

    def __init__(self, index):
        self._index = index

    @property
    def fingerprint(self) -> str:
        return self._index.fingerprint

    def resolve(self, citation: object) -> tuple[str, str] | None:
        """(canonical citation, doc_id) of the chunk the citation names exactly, or None. Never raises."""
        try:
            chunk = resolve_citation(self._index, citation)
        except Exception:
            return None
        return chunk.citation, chunk.doc_id


def citation_authority() -> CitationAuthority | None:
    """The authority over the index `search` serves from, or None while the service cannot load."""
    service = default_service()
    return CitationAuthority(service.engine.index) if service is not None else None
