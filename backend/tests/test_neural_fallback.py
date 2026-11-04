"""When the model cannot run: the answer is labelled, the lexical gate holds, and nothing passes as neural evidence."""
import sys

import pytest

from app import telemetry
from app.knowledge.corpus import load_corpus
from app.knowledge.engine import FALLBACK_REASONS, KnowledgeEngine
from app.knowledge.grounding import PACKET_KEYS, grounding_packet, citation_errors
from evaluation import neural_eval as neural

ANSWERED = "DNS resolution failures"
OFF_TOPIC = "best sourdough starter hydration ratio for a cold kitchen"
MISSING = {"semantic": "runtime_missing", "hybrid_semantic": "runtime_missing"}


class Open:
    def for_request(self, query, candidates, eligible):
        return lambda position, coverage: True


@pytest.fixture(scope="module")
def books():
    return load_corpus()


@pytest.fixture(scope="module")
def engine(books):
    return KnowledgeEngine(books, unavailable=MISSING)


def test_a_fallback_answer_names_what_ran_and_why(engine):
    response = engine.retrieve(ANSWERED, strategy="semantic")
    assert response.status == "ok" and response.strategy == "bm25"
    assert response.requested_strategy == "semantic" and response.fallback_reason == "runtime_missing"
    assert {result.score_kind for result in response.results} == {"bm25"}


def test_a_normal_answer_carries_no_fallback_label(engine):
    response = engine.retrieve(ANSWERED)
    assert response.requested_strategy is None and response.fallback_reason is None


def test_the_fallback_keeps_the_lexical_gate_even_if_a_looser_gate_was_set(books):
    engine = KnowledgeEngine(books, unavailable=MISSING, gate=Open())
    response = engine.retrieve(OFF_TOPIC, strategy="semantic")
    assert response.status == "no_relevant_document" and not response.results
    assert response.fallback_reason == "runtime_missing"


def test_fallback_results_match_plain_bm25_exactly(books, engine):
    assert ([item.citation for item in engine.retrieve(ANSWERED, strategy="hybrid_semantic").results]
            == [item.citation for item in KnowledgeEngine(books).retrieve(ANSWERED).results])


def test_the_packet_says_it_is_a_fallback_and_stays_non_authorizing(engine):
    packet = grounding_packet(engine.retrieve(ANSWERED, strategy="semantic"), engine.index)
    assert set(packet) == PACKET_KEYS and packet["strategy"] == "bm25"
    assert packet["fallback"]["requested_strategy"] == "semantic" and packet["fallback"]["reason"] == "runtime_missing"
    assert "lexical" in packet["fallback"]["notice"]
    assert packet["authorizes_action"] is False and citation_errors(packet, engine.index) == []


def test_the_packet_schema_names_the_version_that_carries_the_fallback(engine):
    assert grounding_packet(engine.retrieve(ANSWERED), engine.index)["schema"] == "cloudpilot.knowledge.grounding/v2"


def test_a_normal_packet_has_a_null_fallback(engine):
    assert grounding_packet(engine.retrieve(ANSWERED), engine.index)["fallback"] is None


def test_every_citation_keeps_its_provenance_through_the_fallback(engine):
    for item in engine.retrieve(ANSWERED, strategy="semantic").results:
        assert item.citation.startswith(f"{item.doc_id}@{item.version}#") and item.content_sha256 and item.source_name


def test_an_unknown_reason_is_refused(books):
    with pytest.raises(ValueError, match="reason"):
        KnowledgeEngine(books, unavailable={"semantic": "because"})


def test_a_working_strategy_cannot_also_be_unavailable(books):
    with pytest.raises(ValueError, match="registered"):
        KnowledgeEngine(books, unavailable={"bm25": "runtime_missing"})


def test_a_strategy_that_was_never_offered_stays_invalid(engine):
    assert engine.retrieve(ANSWERED, strategy="made_up").failure_category == "invalid_strategy"


def test_the_fallback_is_recorded_in_telemetry(engine):
    exporter = telemetry.configure(enabled=True)
    try:
        engine.retrieve(ANSWERED, strategy="semantic")
        span = next(item for item in exporter.snapshot() if item["name"] == "knowledge.retrieve")
    finally:
        telemetry.disable_for_tests()
    assert span["attributes"]["retrieval_fallback"] == "runtime_missing"
    assert span["attributes"]["retrieval_strategy"] == "bm25"
    assert ANSWERED not in str(span)


def test_a_missing_runtime_is_reported_not_raised(monkeypatch):
    monkeypatch.setitem(sys.modules, "evaluation.onnx_provider", None)
    assert neural.load_provider() == (None, "runtime_missing")


@pytest.mark.parametrize("error", [ValueError("x is missing"), OSError("gone"), RuntimeError("bad graph")])
def test_a_refused_model_is_reported_not_raised(error):
    def fail():
        raise error
    assert neural.load_provider(fail) == (None, "model_unavailable")


def test_the_loader_returns_a_working_provider_untouched():
    marker = object()
    assert neural.load_provider(lambda: marker) == (marker, None)


def test_the_engine_builder_marks_both_neural_strategies_when_the_model_is_gone(books, tmp_path):
    engine = neural.neural_engine(books, tmp_path, lambda: (None, "model_unavailable"))
    assert engine.unavailable == {"semantic": "model_unavailable", "hybrid_semantic": "model_unavailable"}
    assert engine.retrieve(ANSWERED, strategy="semantic").fallback_reason == "model_unavailable"


def test_a_bad_lexicon_is_not_reported_as_a_model_failure(books, tmp_path, monkeypatch):
    monkeypatch.setattr(neural.Lexicon, "load", classmethod(lambda cls: (_ for _ in ()).throw(ValueError("bad lexicon"))))
    with pytest.raises(ValueError, match="lexicon"):
        neural.neural_engine(books, tmp_path, lambda: (object(), None))


def test_every_reason_is_a_telemetry_value():
    assert FALLBACK_REASONS == telemetry._ENUMS["retrieval_fallback"]


def test_a_runtime_error_outside_the_builtin_classes_is_still_reported():
    """ONNX Runtime raises its own classes, which derive directly from Exception."""
    class InvalidGraph(Exception):
        pass

    def fail():
        raise InvalidGraph("unsupported opset")
    assert neural.load_provider(fail) == (None, "model_unavailable")


def test_a_model_that_cannot_encode_the_corpus_falls_back(books, tmp_path):
    class Broken:
        identity, dimension = {"model": "broken"}, 4

        def encode_documents(self, texts):
            raise RuntimeError("inference failed")
    engine = neural.neural_engine(books, tmp_path, lambda: (Broken(), None))
    assert engine.retrieve(ANSWERED, strategy="semantic").fallback_reason == "model_unavailable"
