"""Phase 7B T0: Low findings carried forward from the PR #20 review of the grounding validator."""
import copy
import dataclasses
import time
import types

import pytest

from app.knowledge import grounding
from app.knowledge.corpus import load_corpus
from app.knowledge.engine import MAX_K, KnowledgeEngine, RetrievalResponse
from app.knowledge.grounding import (CitationError, accept_grounding_packet, authenticate_packet, citation_errors,
                                     grounding_packet, resolve_citation, validate_packet)


@pytest.fixture(scope="module")
def engine():
    return KnowledgeEngine(load_corpus())


def make(engine, query="DNS resolution failures", **kwargs):
    response = engine.retrieve(query, **kwargs)
    return response, copy.deepcopy(grounding_packet(response, engine.index))


class Citation(str):
    """A str subclass can carry its own __eq__/__hash__; it must never pass for an index citation."""


# ---- Trusted response type --------------------------------------------------------------------------------------

def duck(response):
    return types.SimpleNamespace(**{field.name: getattr(response, field.name) for field in dataclasses.fields(response)})


def test_a_duck_typed_trusted_response_is_not_trusted(engine):
    response, packet = make(engine)
    verdict = accept_grounding_packet(packet, engine, trusted_response=duck(response))
    assert verdict.usable is False and verdict.packet is None
    assert "response_invalid" in verdict.errors
    assert "response_invalid" in authenticate_packet(packet, duck(response), engine)


def test_a_subclassed_trusted_response_is_not_trusted(engine):
    @dataclasses.dataclass(frozen=True)
    class Lookalike(RetrievalResponse):
        pass

    response, packet = make(engine)
    forged = Lookalike(**{field.name: getattr(response, field.name) for field in dataclasses.fields(response)})
    assert accept_grounding_packet(packet, engine, trusted_response=forged).usable is False


def test_the_genuine_response_type_is_still_accepted(engine):
    response, packet = make(engine)
    assert accept_grounding_packet(packet, engine, trusted_response=response).usable is True
    assert authenticate_packet(packet, response, engine) == []


# ---- allow_superseded must be a real bool -----------------------------------------------------------------------

@pytest.mark.parametrize("flag", ["no", "false", 1, 0, None, [], 1.0], ids=repr)
def test_allow_superseded_must_be_exactly_true_or_false(engine, flag):
    response, packet = make(engine, "connection pool", k=5, include_superseded=True)
    assert any(item["status"] == "superseded" for item in packet["items"])
    found = validate_packet(packet, engine, allow_superseded=flag)
    assert "allow_superseded_invalid" in found and "superseded_item" in found
    verdict = accept_grounding_packet(packet, engine, trusted_response=response, allow_superseded=flag)
    assert verdict.usable is False
    assert "allow_superseded_invalid" in authenticate_packet(packet, response, engine, allow_superseded=flag)


def test_an_explicit_true_still_admits_superseded_items(engine):
    response, packet = make(engine, "connection pool", k=5, include_superseded=True)
    assert validate_packet(packet, engine, allow_superseded=True) == []
    assert accept_grounding_packet(packet, engine, trusted_response=response, allow_superseded=True).usable is True


def test_an_invalid_flag_on_a_clean_packet_is_still_reported(engine):
    response, packet = make(engine)
    assert validate_packet(packet, engine, allow_superseded="yes") == ["allow_superseded_invalid"]


# ---- Citation type at the trust boundary ------------------------------------------------------------------------

def test_resolve_citation_refuses_a_str_subclass(engine):
    _, packet = make(engine)
    with pytest.raises(CitationError) as caught:
        resolve_citation(engine.index, Citation(packet["citations"][0]))
    assert caught.value.code == "malformed"


def test_validator_refuses_str_subclass_citations_in_items_and_list(engine):
    _, packet = make(engine)
    for item in packet["items"]:
        item["citation"] = Citation(item["citation"])
    packet["citations"] = [item["citation"] for item in packet["items"]]
    assert "citation:malformed" in validate_packet(packet, engine)


# ---- No work past the result limit ------------------------------------------------------------------------------

def counting(monkeypatch, name):
    calls = {"count": 0}
    real = getattr(grounding, name)

    def wrapped(*args, **kwargs):
        calls["count"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(grounding, name, wrapped)
    return calls


def test_oversized_items_are_rejected_without_per_item_work(engine, monkeypatch):
    _, packet = make(engine)
    packet["items"] = packet["items"][:1] * (MAX_K * 500)
    packet["citations"] = [item["citation"] for item in packet["items"]]
    calls = counting(monkeypatch, "_check_item")
    found = validate_packet(packet, engine)
    assert "too_many_items" in found and calls["count"] == 0


def test_oversized_citations_are_rejected_without_per_citation_work(engine, monkeypatch):
    _, packet = make(engine)
    packet["citations"] = packet["citations"][:1] * (MAX_K * 500)
    calls = counting(monkeypatch, "_check_item")
    assert "too_many_citations" in validate_packet(packet, engine)
    assert calls["count"] == 0


def test_a_huge_packet_is_rejected_quickly(engine):
    response, packet = make(engine)
    packet["items"] = packet["items"][:1] * 200_000
    packet["citations"] = ["x"] * 200_000
    started = time.perf_counter()
    verdict = accept_grounding_packet(packet, engine, trusted_response=response)
    assert verdict.usable is False and time.perf_counter() - started < 1.0


def test_a_packet_at_the_limit_is_still_checked_item_by_item(engine, monkeypatch):
    _, packet = make(engine, "connection pool", k=MAX_K)
    calls = counting(monkeypatch, "_check_item")
    assert validate_packet(packet, engine) == []
    assert calls["count"] == len(packet["items"]) > 0


# ---- Citation helper: name, bound, linear dedupe ----------------------------------------------------------------

def test_the_citation_helper_has_an_internal_name():
    assert not hasattr(grounding, "verify_packet")
    assert "not a trust validator" in citation_errors.__doc__


def test_citation_errors_keeps_its_contract_for_genuine_packets(engine):
    _, packet = make(engine)
    assert citation_errors(packet, engine.index) == []
    forged = copy.deepcopy(packet)
    forged["items"][0]["text"] += " tampered"
    assert citation_errors(forged, engine.index) == [forged["items"][0]["citation"]]


def test_citation_errors_bounds_oversized_input(engine, monkeypatch):
    _, packet = make(engine)
    packet["items"] = ["junk"] * (MAX_K * 500)
    calls = counting(monkeypatch, "resolve_citation")
    assert citation_errors(packet, engine.index) == ["oversized_packet"]
    assert calls["count"] == 0


def test_citation_errors_dedupes_by_type_and_value(engine):
    _, packet = make(engine)
    packet["items"] = []
    packet["citations"] = [1, 1.0, True, 1, {"a": [1], "b": None}, {"b": None, "a": [1]}, {"a": [1.0], "b": None},
                           "x", "x"]
    assert citation_errors(packet, engine.index) == [1, 1.0, True, {"a": [1], "b": None}, {"a": [1.0], "b": None}, "x"]


def test_citation_errors_never_raises_on_deeply_nested_values(engine):
    _, packet = make(engine)
    first: list = []
    second: list = []
    for _ in range(100_000):
        first, second = [first], [second]
    packet["items"] = [first, second]  # two distinct values force a deep comparison during dedupe
    packet["citations"] = []
    result = citation_errors(packet, engine.index)
    assert isinstance(result, list) and result
