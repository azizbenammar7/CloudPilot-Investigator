"""Offline, opt-in OpenTelemetry tracing for boundaries controlled by CloudPilot.

No global provider, network exporter, automatic instrumentation, or inbound trace
context extraction is installed. The only exporter retains a bounded safe projection.
"""
from __future__ import annotations

import functools
import hashlib
import hmac
import inspect
import os
import re
import secrets
import threading
import time
from collections import deque
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Status, StatusCode


_ENUMS = {
    "kind": {"investigate", "continue"},
    "decision": {"supported", "unsupported_target", "insufficient_evidence", "approved", "rejected",
                 "needs_more_evidence", "no_action"},
    "outcome": {"success", "failed", "interrupted", "incomplete", "granted", "denied", "conflict", "running",
                "executed", "already_executed", "pending", "approved", "rejected", "error", "ok",
                "healthy", "degraded", "unknown"},
    "tool_name": {"get_incident", "get_service_metrics", "get_recent_logs", "get_deployment_history",
                  "assess_remediation", "propose_rollback", "get_rollback_proposals", "execute_approved_rollback",
                  "verify_service_health", "record_no_action", "search_runbooks"},
    "step_kind": {"tool_call", "llm_step", "result", "unknown"},
    "http_method": {"POST"},
    "http_route": {"/api/investigations", "/api/investigations/{thread_id}/continue"},
    "http_status_class": {"2xx", "4xx", "5xx"},
    "correlation_method": {"run_window", "local_parent"},
    "confidence": {"best_effort", "verified_local"},
    "audit_action": {"run_grant_issued", "run_grant_consumed", "proposal_created", "proposal_approved",
                     "proposal_rejected", "rollback_executed", "investigation_no_action", "tool_call",
                     "agent_run_running", "agent_run_success", "agent_run_failed", "agent_run_interrupted"},
    "retrieval_strategy": {"bm25", "tfidf_vector", "hybrid_rrf", "semantic", "hybrid_semantic", "bm25_synonyms"},
    "retrieval_outcome": {"ok", "no_relevant_document", "invalid_request", "failed"},
    "retrieval_fallback": {"runtime_missing", "model_unavailable"},
    "failure_category": {"invalid_query", "invalid_strategy", "invalid_k", "invalid_filter", "internal_error"},
    "grounding_status": {"reference_found", "conflicting_guidance", "no_relevant_document", "invalid_request",
                         "retrieval_failed"},
    "grounding_outcome": {"accepted", "rejected", "not_attempted"},
    "search_error": {"invalid_query", "invalid_category", "invalid_k", "invalid_filter", "retrieval_failed",
                     "grounding_rejected", "service_unavailable", "audit_failed"},
}
_INTS = {"run_id", "audit_event_id", "evidence_count", "missing_count", "input_tokens", "cached_tokens",
         "output_tokens", "http_status_code", "dropped_step_spans", "returned_chunks", "withheld_documents",
         "indexed_documents", "indexed_chunks", "encoded_texts", "truncated_texts"}
_REFS = {"incident_ref", "session_ref", "thread_ref", "message_ref", "proposal_ref", "database_ref"}
_COST = re.compile(r"^(?:0|[1-9][0-9]*)(?:\.[0-9]{1,12})?$")
_SPAN_NAMES = frozenset({
    "agent.investigation", "cominty.chat.invoke", "cominty.chat.stream", "cominty.progress.step",
    "evaluation.case", "http.investigation", "knowledge.embedding.encode", "knowledge.embedding.load",
    "knowledge.grounding.accept", "knowledge.index.build", "knowledge.retrieve", "knowledge.runbook.search",
    "mcp.tool.invoke",
    "policy.assess", "reviewer.grant.issue", "reviewer.proposal.decide", "reviewer.run.reserve", "service.verify",
    "sqlite.agent_run.record", "sqlite.audit.append", "sqlite.no_action.record",
    "sqlite.proposal.create", "sqlite.rollback.execute",
})
_UNKNOWN_SPAN_NAME = "span.unknown"
_provider: TracerProvider | None = None
_exporter: "BoundedMemoryExporter | None" = None
_key = secrets.token_bytes(32)
_lock = threading.Lock()


def _safe(key: str, value):
    if key in _ENUMS and isinstance(value, str) and value in _ENUMS[key]:
        return value
    if key in _INTS and type(value) is int and 0 <= value <= 10**15:
        return value
    if key in _REFS and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{24}", value):
        return value
    if key == "cost_total" and isinstance(value, str) and _COST.fullmatch(value):
        return value
    return None


def _safe_span_name(name: object) -> str:
    return name if isinstance(name, str) and name in _SPAN_NAMES else _UNKNOWN_SPAN_NAME


def ref(value: object) -> str | None:
    """Process-local HMAC reference; never export a raw external identifier."""
    if value is None or _provider is None:
        return None
    try:
        return hmac.new(_key, str(value).encode(), hashlib.sha256).hexdigest()[:24]
    except Exception:
        return None


def database_ref(path_supplier) -> str | None:
    """Resolve a local database identity without letting tracing affect a call."""
    if _provider is None:
        return None
    try:
        return ref(path_supplier().resolve())
    except Exception:
        return None


class BoundedMemoryExporter(SpanExporter):
    def __init__(self, capacity: int = 256):
        self._spans = deque(maxlen=capacity)
        self._lock = threading.Lock()
        # Relative to this exporter only. The random domain prevents a viewer from
        # aligning independent SDK and MCP processes by accident.
        self._origin_ns = time.time_ns()
        self._clock_domain = secrets.token_hex(8)

    def export(self, spans):
        try:
            with self._lock:
                for item in spans:
                    context = item.get_span_context()
                    parent = item.parent
                    # Second allowlist at the export boundary. Events, exception text,
                    # resource attributes and arbitrary SDK attributes are never retained.
                    attributes = {key: safe for key, value in item.attributes.items()
                                  if (safe := _safe(key, value)) is not None}
                    start, end = item.start_time, item.end_time
                    valid_duration = type(start) is int and type(end) is int and end >= start
                    valid_offset = valid_duration and start >= self._origin_ns
                    self._spans.append({
                        "name": _safe_span_name(item.name),
                        "trace_id": f"{context.trace_id:032x}",
                        "span_id": f"{context.span_id:016x}",
                        "parent_span_id": f"{parent.span_id:016x}" if parent else None,
                        "duration_ms": round((end - start) / 1_000_000, 3) if valid_duration else None,
                        "start_offset_ms": round((start - self._origin_ns) / 1_000_000, 3) if valid_offset else None,
                        "end_offset_ms": round((end - self._origin_ns) / 1_000_000, 3) if valid_offset else None,
                        "clock_domain": self._clock_domain,
                        "status": item.status.status_code.name,
                        "attributes": attributes,
                    })
        except Exception:
            # A broken exporter must not change an authorization or action result.
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def snapshot(self) -> list[dict]:
        with self._lock:
            return list(self._spans)

    def shutdown(self):
        pass


def configure(*, enabled: bool = False, capacity: int = 256) -> BoundedMemoryExporter | None:
    """Idempotent local setup. Never calls trace.set_tracer_provider()."""
    global _provider, _exporter
    if not enabled:
        return None
    if not 1 <= capacity <= 4096:
        raise ValueError("Telemetry capacity must be 1..4096")
    with _lock:
        if _provider is None:
            exporter = BoundedMemoryExporter(capacity)
            provider = TracerProvider(resource=Resource.create({"service.name": "cloudpilot-investigator"}))
            provider.add_span_processor(SimpleSpanProcessor(exporter))
            _provider, _exporter = provider, exporter
        return _exporter


def configure_from_env():
    if os.getenv("CLOUDPILOT_OTEL_ENABLED") != "1":
        return None
    try:
        return configure(enabled=True)
    except Exception:
        # Telemetry setup must not prevent the application from starting.
        return None


def disable_for_tests():
    """Only test fixtures should reset the process-local provider."""
    global _provider, _exporter
    with _lock:
        if _provider is not None:
            _provider.shutdown()
        _provider = _exporter = None


class _Noop:
    def set_attribute(self, *_):
        pass

    def set_status(self, *_):
        pass


@contextmanager
def span(name: str, **attributes):
    provider = _provider
    if provider is None:
        yield _Noop()
        return
    scope = None
    try:
        tracer = provider.get_tracer("cloudpilot.agent_observability")
        scope = tracer.start_as_current_span(_safe_span_name(name), record_exception=False,
                                             set_status_on_exception=False)
        current = scope.__enter__()
    except Exception:
        if scope is not None:
            try:
                scope.__exit__(None, None, None)
            except Exception:
                pass
        yield _Noop()
        return
    for key, value in attributes.items():
        attribute(current, key, value)
    try:
        yield current
    except BaseException:
        mark_error(current)
        raise
    else:
        try:
            if current.status.status_code == StatusCode.UNSET:
                current.set_status(Status(StatusCode.OK))
        except Exception:
            pass
    finally:
        try:
            scope.__exit__(None, None, None)
        except Exception:
            pass


def attribute(current, key: str, value):
    try:
        if (safe := _safe(key, value)) is not None:
            current.set_attribute(key, safe)
    except Exception:
        pass


def mark_error(current):
    """Best-effort error status; instrumentation cannot change application results."""
    try:
        current.set_status(Status(StatusCode.ERROR))
    except Exception:
        pass


def current_span():
    if _provider is None:
        return _Noop()
    try:
        return trace.get_current_span()
    except Exception:
        return _Noop()


def observed(name: str, result_fields=None):
    """Wrap a synchronous policy or SQLite boundary without changing its result."""
    def decorate(function):
        if inspect.iscoroutinefunction(function):
            @functools.wraps(function)
            async def async_wrapped(*args, **kwargs):
                with span(name):
                    return await function(*args, **kwargs)
            return async_wrapped
        @functools.wraps(function)
        def wrapped(*args, **kwargs):
            with span(name) as current:
                result = function(*args, **kwargs)
                if result_fields:
                    try:
                        for key, value in result_fields(result).items():
                            attribute(current, key, value)
                        if isinstance(result, dict) and "error" in result:
                            mark_error(current)
                    except Exception:
                        pass
                return result
        return wrapped
    return decorate
