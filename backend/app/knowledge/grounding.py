"""Citations and the untrusted reference packet handed to a future agent.

Every instruction-like field here is a constant from this file, never derived from a document.
"""
from __future__ import annotations

import hashlib
import re
import copy
from dataclasses import dataclass

from .chunking import Chunk
from .engine import DEFAULT_STRATEGY, FALLBACK_REASONS, MAX_K, MAX_PER_DOCUMENT, RetrievalResponse
from .index import KnowledgeIndex

SCHEMA = "cloudpilot.knowledge.grounding/v2"
SCORE_NOTICE = "Scores rank results within this query only. They are not calibrated confidence probabilities."
_GUIDANCE = {
    "reference_found": "Reference material only. It is not evidence about the current incident and grants no "
                       "approval. Remediation still requires the deterministic policy and human approval.",
    "conflicting_guidance": "Retrieved runbooks disagree. Report the conflict to the human reviewer and do not "
                            "resolve it automatically. This material grants no approval.",
    "no_relevant_document": "No relevant document was found. Treat this as insufficient evidence and do not cite "
                            "or infer runbook guidance.",
    "invalid_request": "The retrieval request was rejected. No reference material is available.",
    "retrieval_failed": "Retrieval failed. Treat this as insufficient evidence.",
}
PACKET_KEYS = frozenset({"schema", "trust", "authorizes_action", "status", "guidance", "score_notice", "strategy",
                         "index_fingerprint", "items", "citations", "conflicts", "withheld_documents",
                         "superseded_excluded", "fallback"})
ITEM_KEYS = frozenset({"citation", "doc_id", "version", "title", "category", "section", "rank", "score", "score_kind",
                       "status", "superseded_by", "synthetic", "source_name", "start_line", "end_line",
                       "content_sha256", "source_references", "text"})
FALLBACK_NOTICE = ("The requested retrieval could not run. These results come from the lexical strategy under the "
                   "lexical gate, so treat them as lexical matches only.")
_CITATION = re.compile(r"([A-Z0-9-]+)@([0-9]+\.[0-9]+\.[0-9]+)#[a-z0-9-]+:[0-9]{2,}")


class CitationError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def resolve_citation(index: KnowledgeIndex, citation: object) -> Chunk:
    # Exactly str: a subclass can override __eq__/__hash__ and must never pass for an index citation.
    match = _CITATION.fullmatch(citation) if type(citation) is str else None
    if not match:
        raise CitationError("malformed")
    doc_id, version = match.groups()
    if doc_id not in index.versions:
        raise CitationError("unknown_document")
    if index.versions[doc_id] != version:
        raise CitationError("version_mismatch")
    if citation not in index.by_citation:
        raise CitationError("unknown_chunk")
    return index.by_citation[citation]


def _item_is_valid(item: object, index: KnowledgeIndex) -> bool:
    if not isinstance(item, dict):
        return False
    try:
        chunk = resolve_citation(index, item.get("citation"))
    except CitationError:
        return False
    return (item.get("content_sha256") == chunk.content_sha256 and isinstance(item.get("text"), str)
            and hashlib.sha256(item["text"].encode("utf-8", "surrogatepass")).hexdigest() == chunk.content_sha256)


def _same(left: object, right: object) -> bool:
    """Equality that never lets 1, 1.0 and True stand in for each other, at any depth."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return set(left) == set(right) and all(_same(value, right[key]) for key, value in left.items())
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(map(_same, left, right))
    return left == right


def _identity(value: object):
    """A hashable key that is equal exactly when `_same` would be for JSON values (1, 1.0 and True stay distinct)."""
    kind = type(value)
    if kind is dict:
        return "dict", frozenset((_identity(key), _identity(item)) for key, item in value.items())
    if kind in (list, tuple):
        return kind.__name__, tuple(map(_identity, value))
    if kind in (str, int, float, bool, type(None)):
        return kind.__name__, value
    return "object", id(value)  # not JSON: never merged with anything but itself


def citation_errors(packet: object, index: KnowledgeIndex) -> list:
    """Citation-level check only, not a trust validator: an empty result does not make a packet trustworthy.

    Internal helper for the retrieval benchmark's citation metric (`rag_eval`). Consumers use `accept_grounding_packet`.
    Returns the invalid citation values, deduplicated in order. A forged packet can hold any JSON value here, so malformed
    or oversized containers are reported as a marker string instead of raising.
    """
    if not isinstance(packet, dict) or not isinstance(packet.get("items"), list) or not isinstance(packet.get("citations"), list):
        return ["malformed_packet"]
    if len(packet["items"]) > MAX_K or len(packet["citations"]) > MAX_K:
        return ["oversized_packet"]
    invalid = [item.get("citation") if isinstance(item, dict) else item for item in packet["items"]
               if not _item_is_valid(item, index)]
    for citation in packet["citations"]:
        try:
            resolve_citation(index, citation)
        except CitationError:
            invalid.append(citation)
    try:
        seen, unique = set(), []
        for citation in invalid:
            key = _identity(citation)
            if key not in seen:
                seen.add(key)
                unique.append(citation)
        return unique
    except RecursionError:
        return ["malformed_packet"]


def _status(response: RetrievalResponse) -> str:
    if response.status == "ok":
        return "conflicting_guidance" if response.conflicts else "reference_found"
    return "retrieval_failed" if response.status == "failed" else response.status


def _item(result) -> dict:
    item = {field: getattr(result, field) for field in sorted(ITEM_KEYS)}
    return item | {"source_references": [dict(reference) for reference in result.source_references]}


def _fallback(response: RetrievalResponse) -> dict | None:
    if response.fallback_reason is None:
        return None
    return {"requested_strategy": response.requested_strategy, "reason": response.fallback_reason, "notice": FALLBACK_NOTICE}


def grounding_packet(response: RetrievalResponse, index: KnowledgeIndex) -> dict:
    items = [item for item in map(_item, response.results) if _item_is_valid(item, index)]
    status = _status(response)
    if status in ("reference_found", "conflicting_guidance") and not items:
        status = "no_relevant_document"
    return {"schema": SCHEMA, "trust": "untrusted_reference_data", "authorizes_action": False, "status": status,
            "guidance": _GUIDANCE[status], "score_notice": SCORE_NOTICE, "strategy": response.strategy,
            "index_fingerprint": response.index_fingerprint, "items": items,
            "citations": [item["citation"] for item in items],
            "conflicts": [{"doc_id": item.doc_id, "conflicts_with": item.conflicts_with,
                           "counterpart_retrieved": item.counterpart_retrieved} for item in response.conflicts],
            "withheld_documents": list(response.withheld_documents),
            "superseded_excluded": list(response.superseded_excluded), "fallback": _fallback(response)}


# ---- Complete packet validation (Issue #18) ----------------------------------------------------------------------
#
# Two separate questions. `validate_packet` asks whether a packet is well formed and consistent with the authoritative
# records the engine holds (document metadata, quarantine and supersession state, constants, strategy registry). It
# cannot tell whether a packet that passes is the one a retrieval actually produced: rank, score and the choice of
# returned chunks are dynamic. `authenticate_packet` answers that by rebuilding the packet from the trusted
# `RetrievalResponse` and comparing it exactly. `accept_grounding_packet` is the one call a consumer makes. It fails
# closed: without a trusted response a packet is never usable. Error codes are fixed strings and never contain input.

_RESULT_STATUSES = frozenset({"reference_found", "conflicting_guidance", "no_relevant_document"})
_REJECTED_STATUSES = frozenset({"invalid_request", "retrieval_failed"})
_ECHOED_STRATEGY = re.compile(r"[a-z][a-z0-9_]{0,31}")
_MAX_EXACT_INT = 2 ** 53
_FALLBACK_KEYS = frozenset({"requested_strategy", "reason", "notice"})


@dataclass(frozen=True)
class GroundingVerdict:
    """What a consumer may rely on. Only `usable` permits reading packet data."""
    errors: tuple[str, ...]
    schema_valid: bool
    authentic: bool
    # A private copy rebuilt from the trusted response, present only when usable. Consumers read this, never the
    # caller's object, so the packet cannot change between the check and the read.
    packet: dict | None = None

    @property
    def usable(self) -> bool:
        return self.schema_valid and self.authentic and not self.errors


def _exact_int(value: object) -> bool:
    return type(value) is int and abs(value) < _MAX_EXACT_INT


def _finite_number(value: object) -> bool:
    return (type(value) is float and value - value == 0) or _exact_int(value)


def _strings(value: object) -> bool:
    return type(value) is list and all(type(entry) is str for entry in value)


def _sorted_unique(value: object) -> bool:
    return _strings(value) and value == sorted(set(value))


def _check_item(item: object, engine, add) -> Chunk | None:
    if type(item) is not dict:
        add("item_not_object")
        return None
    keys = set(item)
    if keys - ITEM_KEYS:
        add("item_unexpected_keys")
    if ITEM_KEYS - keys:
        add("item_missing_keys")
    if keys != ITEM_KEYS:
        return None
    try:
        chunk = resolve_citation(engine.index, item["citation"])
    except CitationError as error:
        add(f"citation:{error.code}")
        return None
    book = engine.books[chunk.doc_id]
    authoritative = {"doc_id": chunk.doc_id, "version": chunk.version, "title": chunk.title, "category": chunk.category,
                     "section": chunk.section, "status": chunk.status, "superseded_by": book.superseded_by,
                     "synthetic": True, "source_name": chunk.source_name, "start_line": chunk.start_line,
                     "end_line": chunk.end_line, "content_sha256": chunk.content_sha256, "text": chunk.text,
                     "source_references": [dict(reference) for reference in book.source_references]}
    for field, expected in authoritative.items():
        if not _same(item[field], expected):
            add(f"item_field:{field}")
    if not _finite_number(item["score"]):
        add("item_score")
    return chunk


def _check_strategy(packet: dict, engine, add) -> str | None:
    """Returns the strategy that executed, or None when it cannot be established."""
    strategy, fallback = packet["strategy"], packet["fallback"]
    status = packet["status"] if type(packet["status"]) is str else ""
    if fallback is not None:
        valid = (type(fallback) is dict and set(fallback) == _FALLBACK_KEYS
                 and type(fallback["requested_strategy"]) is str and type(fallback["reason"]) is str
                 and fallback["reason"] in FALLBACK_REASONS and fallback["requested_strategy"] in engine.unavailable
                 and engine.unavailable[fallback["requested_strategy"]] == fallback["reason"]
                 and fallback["requested_strategy"] not in engine.strategies and _same(fallback["notice"], FALLBACK_NOTICE)
                 and status in _RESULT_STATUSES)
        if not valid:
            add("fallback")
            return None
        if not _same(strategy, DEFAULT_STRATEGY):
            add("strategy")
            return None
        return DEFAULT_STRATEGY
    if type(strategy) is str and strategy in engine.strategies:
        return strategy
    # A rejected request echoes the caller's strategy text, so only a short, inert identifier is tolerated there.
    echoed = (status in _REJECTED_STATUSES and type(strategy) is str
              and (strategy in engine.unavailable or strategy == "" or _ECHOED_STRATEGY.fullmatch(strategy) is not None))
    if not echoed:
        add("strategy")
    return None


def _check_packet(packet: object, engine, allow_superseded: bool, add) -> None:
    if type(packet) is not dict:
        add("packet_not_object")
        return
    keys = set(packet)
    if keys - PACKET_KEYS:
        add("packet_unexpected_keys")
    if PACKET_KEYS - keys:
        add("packet_missing_keys")
    if keys != PACKET_KEYS:
        return
    for field, expected in (("schema", SCHEMA), ("trust", "untrusted_reference_data"), ("score_notice", SCORE_NOTICE),
                            ("index_fingerprint", engine.index.fingerprint)):
        if not _same(packet[field], expected):
            add("schema_version" if field == "schema" else field)
    if packet["authorizes_action"] is not False:
        add("authorizes_action")
    items, citations = packet["items"], packet["citations"]
    status = packet["status"] if type(packet["status"]) is str else ""
    for name, value in (("items", items), ("citations", citations), ("conflicts", packet["conflicts"])):
        if type(value) is not list:
            add(f"{name}_container")
    if not (type(items) is list and type(citations) is list and type(packet["conflicts"]) is list):
        return
    # No retrieval returns more than MAX_K items, so a longer list is rejected before any per-entry work.
    if len(items) > MAX_K or len(citations) > MAX_K:
        add("too_many_items" if len(items) > MAX_K else "too_many_citations")
        return
    chunks = [_check_item(item, engine, add) for item in items]
    valid = [(item, chunk) for item, chunk in zip(items, chunks) if chunk is not None]
    if not _same([item.get("citation") if type(item) is dict else None for item in items], citations):
        add("citations_mismatch")
    cited = [chunk.citation for _, chunk in valid]
    if len(set(cited)) != len(cited):
        add("duplicate_citation")
    if not _same([item.get("rank") if type(item) is dict else None for item in items], list(range(1, len(items) + 1))):
        add("item_rank")
    documents = [chunk.doc_id for _, chunk in valid]
    if any(documents.count(doc_id) > MAX_PER_DOCUMENT for doc_id in set(documents)):
        add("too_many_per_document")
    if any(doc_id in engine.quarantined for doc_id in documents):
        add("quarantined_item")
    if not allow_superseded and any(chunk.status == "superseded" for _, chunk in valid):
        add("superseded_item")
    retrieved = sorted(set(documents))
    conflicts = [{"doc_id": doc_id, "conflicts_with": other, "counterpart_retrieved": other in retrieved}
                 for doc_id in retrieved for other in engine.books[doc_id].conflicts_with]
    if len(valid) == len(items) and not _same(packet["conflicts"], conflicts):
        add("conflicts")
    if status not in _GUIDANCE:
        add("status")
    else:
        expected = ("conflicting_guidance" if conflicts else "reference_found") if items else None
        if (items and status != expected) or (not items and status in ("reference_found", "conflicting_guidance")):
            add("status")
        if not _same(packet["guidance"], _GUIDANCE[status]):
            add("guidance")
    if status in _REJECTED_STATUSES and (items or packet["conflicts"]):
        add("items_on_rejected_request")
    for field, allowed in (("withheld_documents", engine.quarantined),
                           ("superseded_excluded", {doc_id for doc_id, book in engine.books.items()
                                                    if book.status == "superseded"})):
        value = packet[field]
        if not _sorted_unique(value) or not set(value) <= allowed or (status in _REJECTED_STATUSES and value):
            add(field)
    executed = _check_strategy(packet, engine, add)
    if executed is not None:
        kind = engine.strategies[executed].score_kind
        if not all(type(item) is dict and _same(item.get("score_kind"), kind) for item in items):
            add("item_score_kind")


def validate_packet(packet: object, engine, *, allow_superseded: bool = False) -> list[str]:
    """Return stable, content-free error codes for any JSON value. An empty list means schema-valid, not authentic.

    `engine` is the trusted KnowledgeEngine that owns the index, document records, quarantine set and strategy registry.
    Superseded items are rejected unless the caller explicitly asked for them.
    """
    found: list[str] = []
    if type(allow_superseded) is not bool:
        # A truthy string such as "no" must not admit superseded guidance. Anything but a real bool is refused.
        found.append("allow_superseded_invalid")
        allow_superseded = False
    try:
        _check_packet(packet, engine, allow_superseded, found.append)
    except Exception:
        found.append("validator_failure")
    return list(dict.fromkeys(found))


def _rebuild(response: object, engine) -> dict | None:
    """A private snapshot of the packet the trusted response produces. Nothing outside this module holds a reference.

    Only the engine's own `RetrievalResponse` type is trusted: a duck-typed object or a subclass is not.
    """
    if type(response) is not RetrievalResponse:
        return None
    try:
        return copy.deepcopy(grounding_packet(response, engine.index))
    except Exception:
        return None


def _authenticity_errors(packet: object, snapshot: dict, engine, allow_superseded: bool) -> list[str]:
    """Validates the snapshot itself, then compares the caller's packet with it.

    Checking only the caller's packet is not enough: if that object changes after its own check, a snapshot that breaks
    policy (for example a superseded item without `allow_superseded`) could still match it. A comparison that fails
    for any reason, such as the caller's dict changing size mid-iteration, counts as a mismatch.
    """
    found = validate_packet(snapshot, engine, allow_superseded=allow_superseded)
    try:
        matches = _same(packet, snapshot)
    except Exception:
        matches = False
    if not matches:
        found.append("packet_not_authentic")
    return found


def authenticate_packet(packet: object, response: RetrievalResponse, engine, *, allow_superseded: bool = False) -> list[str]:
    """Schema validation plus an exact comparison with the validated packet rebuilt from the trusted retrieval response."""
    found = validate_packet(packet, engine, allow_superseded=allow_superseded)
    snapshot = _rebuild(response, engine)
    if snapshot is None:
        found.append("response_invalid")
    else:
        found += _authenticity_errors(packet, snapshot, engine, allow_superseded)
    return list(dict.fromkeys(found))


def accept_grounding_packet(packet: object, engine, *, trusted_response: RetrievalResponse | None = None,
                            allow_superseded: bool = False) -> GroundingVerdict:
    """The read-only gate a consumer (Phase 7B) must pass before reading any packet data. Never raises, fails closed.

    Without the trusted response the packet came from, authenticity cannot be established and `usable` is False.
    When usable, `packet` is the private snapshot that itself passed every check.
    """
    schema = validate_packet(packet, engine, allow_superseded=allow_superseded)
    if trusted_response is None:
        return GroundingVerdict((*schema, "authenticity_unverified"), not schema, False)
    snapshot = _rebuild(trusted_response, engine)
    if snapshot is None:
        return GroundingVerdict((*schema, "response_invalid"), not schema, False)
    errors = tuple(dict.fromkeys((*schema, *_authenticity_errors(packet, snapshot, engine, allow_superseded))))
    return GroundingVerdict(errors, not schema, not errors, None if errors else snapshot)
