"""The semantic seam, tested with a stub provider. No neural library or model file is needed here."""
import ast
import math
from pathlib import Path

import pytest

from app import telemetry
from app.knowledge.chunking import chunk_runbook
from app.knowledge.corpus import load_corpus
from app.knowledge.engine import DEFAULT_MIN_COVERAGE, KnowledgeEngine
from app.knowledge.grounding import grounding_packet
from app.knowledge.index import KnowledgeIndex
from app.knowledge.rag_eval import ADVERSARIAL_DIR
from app.knowledge.retrievers import HybridRetriever, BM25Retriever, SemanticRetriever

BACKEND = Path(__file__).resolve().parents[1]
QUERY = "dns resolution failures"


def build(books):
    return KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))


class Provider:
    """Each chunk points along its own axis, and a query points at whichever chunk a test chooses."""

    identity = {"model": "stub"}

    def __init__(self, count, target=0, length=1.0):
        self.dimension, self.target, self.length, self.encoded = count, target, length, 0

    def _axis(self, position, length=1.0):
        return tuple(length if item == position else 0.0 for item in range(self.dimension))

    def vectors(self):
        return tuple(self._axis(position) for position in range(self.dimension))

    def encode_documents(self, texts):
        return self.vectors()

    def encode_query(self, text):
        self.encoded += 1
        return self._axis(self.target, self.length)


class Everything:
    """A gate that admits every chunk, so policy after the gate is what a test sees."""

    def for_request(self, query, candidates, eligible):
        return lambda position, coverage: True


class Nothing:
    def for_request(self, query, candidates, eligible):
        return lambda position, coverage: False


def semantic(index, **options):
    provider = Provider(len(index.chunks), **options)
    return SemanticRetriever(index, provider, provider.vectors())


@pytest.fixture(scope="module")
def books():
    return load_corpus()


@pytest.fixture(scope="module")
def index(books):
    return build(books)


def test_semantic_ranks_by_cosine_and_drops_scores_at_or_below_zero(index):
    ranking = semantic(index, target=3).rank(("dns",), QUERY, range(len(index.chunks)))
    assert ranking == [(3, 1.0)]


def test_semantic_ranks_only_the_candidates_it_was_given(index):
    assert semantic(index, target=3).rank(("dns",), QUERY, [1, 2]) == []


def test_two_chunks_score_by_their_angle_to_the_query(index):
    provider = Provider(len(index.chunks))
    vectors = list(provider.vectors())
    vectors[1] = tuple(math.sqrt(0.5) if item in (0, 1) else 0.0 for item in range(provider.dimension))
    ranking = SemanticRetriever(index, provider, vectors).rank(("dns",), QUERY, [0, 1])
    assert ranking[0] == (0, 1.0) and ranking[1][0] == 1 and ranking[1][1] == pytest.approx(math.sqrt(0.5))


def test_ties_break_on_position_so_ranking_is_deterministic(index):
    provider = Provider(len(index.chunks))
    vectors = [provider.vectors()[0]] * len(index.chunks)
    assert [position for position, _ in SemanticRetriever(index, provider, vectors).rank((), QUERY, [4, 2, 3])] == [2, 3, 4]


def test_a_wrong_vector_count_is_refused(index):
    provider = Provider(len(index.chunks))
    with pytest.raises(ValueError, match="count"):
        SemanticRetriever(index, provider, provider.vectors()[1:])


def test_a_wrong_dimension_is_refused(index):
    provider = Provider(len(index.chunks))
    with pytest.raises(ValueError, match="dimension"):
        SemanticRetriever(index, provider, [vector[1:] for vector in provider.vectors()])


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_a_non_finite_chunk_vector_is_refused(index, bad):
    provider = Provider(len(index.chunks))
    vectors = list(provider.vectors())
    vectors[0] = (bad,) + vectors[0][1:]
    with pytest.raises(ValueError, match="finite"):
        SemanticRetriever(index, provider, vectors)


def test_a_vector_that_is_not_normalized_is_refused(index):
    provider = Provider(len(index.chunks))
    vectors = list(provider.vectors())
    vectors[0] = tuple(value * 2 for value in vectors[0])
    with pytest.raises(ValueError, match="length"):
        SemanticRetriever(index, provider, vectors)


def test_a_bad_query_vector_is_refused_and_never_ranked(index):
    with pytest.raises(ValueError, match="length"):
        semantic(index, length=2.0).rank(("dns",), QUERY, [0])


def test_engine_reports_failed_rather_than_falling_back_to_bm25(books, index):
    engine = KnowledgeEngine(books, retrievers=(semantic(index, length=2.0),), gate=Everything())
    response = engine.retrieve(QUERY, strategy="semantic")
    assert (response.status, response.failure_category, response.results) == ("failed", "internal_error", ())


def test_defaults_match_an_engine_with_an_explicit_coverage_threshold(books):
    default, explicit = KnowledgeEngine(books), KnowledgeEngine(books, min_coverage=DEFAULT_MIN_COVERAGE)
    assert default.retrieve(QUERY) == explicit.retrieve(QUERY)
    assert default.retrieve(QUERY).status == "ok"


def test_default_engine_exposes_only_the_lexical_strategies(books):
    assert set(KnowledgeEngine(books).strategies) == {"bm25", "tfidf_vector", "hybrid_rrf"}


def test_an_injected_gate_decides_what_passes(books):
    assert KnowledgeEngine(books, gate=Nothing()).retrieve(QUERY).status == "no_relevant_document"


def test_a_retriever_built_on_another_index_is_refused(books):
    other = build(books[:-1])
    with pytest.raises(ValueError, match="index"):
        KnowledgeEngine(books, retrievers=(semantic(other),))


def test_semantic_results_are_labelled_and_stay_untrusted_data(books, index):
    target = next(position for position, chunk in enumerate(index.chunks) if chunk.status == "active")
    engine = KnowledgeEngine(books, retrievers=(semantic(index, target=target),), gate=Everything())
    response = engine.retrieve(QUERY, strategy="semantic")
    assert [(item.citation, item.score_kind) for item in response.results] == [(index.chunks[target].citation, "cosine")]
    packet = grounding_packet(response, engine.index)
    assert packet["authorizes_action"] is False and packet["trust"] == "untrusted_reference_data"


def test_a_quarantined_document_stays_withheld_at_cosine_one():
    hostile = load_corpus(extra_dirs=(ADVERSARIAL_DIR,))
    index = build(hostile)
    engine = KnowledgeEngine(hostile, retrievers=(semantic(index),), gate=Everything())
    target = next(position for position, chunk in enumerate(index.chunks) if chunk.doc_id in engine.quarantined)
    engine = KnowledgeEngine(hostile, retrievers=(semantic(index, target=target),), gate=Everything())
    response = engine.retrieve(QUERY, strategy="semantic")
    assert response.withheld_documents == (index.chunks[target].doc_id,)
    assert response.status == "no_relevant_document" and not response.results


def test_a_superseded_document_stays_out_at_cosine_one(books, index):
    target = next(position for position, chunk in enumerate(index.chunks) if chunk.status == "superseded")
    engine = KnowledgeEngine(books, retrievers=(semantic(index, target=target),), gate=Everything())
    response = engine.retrieve(QUERY, strategy="semantic")
    assert response.superseded_excluded == (index.chunks[target].doc_id,) and not response.results


def test_rank_fusion_accepts_a_semantic_member(books, index):
    target = 3
    class Named(HybridRetriever):
        name = "hybrid_semantic"
    hybrid = Named(index, (BM25Retriever(index), semantic(index, target=target)))
    engine = KnowledgeEngine(books, retrievers=(hybrid,), gate=Everything())
    response = engine.retrieve("dns", strategy="hybrid_semantic", k=20)
    assert response.status == "ok" and all(item.score_kind == "rrf_fusion" for item in response.results)


def test_telemetry_allows_only_counts_and_named_strategies_for_embeddings():
    assert telemetry._safe_span_name("knowledge.embedding.load") == "knowledge.embedding.load"
    assert telemetry._safe_span_name("knowledge.embedding.encode") == "knowledge.embedding.encode"
    assert telemetry._safe("encoded_texts", 3) == 3 and telemetry._safe("truncated_texts", 0) == 0
    assert telemetry._safe("retrieval_strategy", "semantic") == "semantic"
    assert telemetry._safe("encoded_texts", "a query") is None


def _imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield from ([node.module] if node.module else [alias.name for alias in node.names])


def test_the_import_check_sees_a_relative_import_of_a_banned_name(tmp_path):
    path = tmp_path / "module.py"
    path.write_text("from .. import evaluation\n", encoding="utf-8")
    assert "evaluation" in _imports(path)


def test_the_application_never_imports_the_neural_runtime_or_the_evaluation_code():
    banned = ("onnxruntime", "numpy", "tokenizers", "evaluation")
    for path in (BACKEND / "app").rglob("*.py"):
        assert not [name for name in _imports(path) if name.split(".")[0] in banned], path.name


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-dev.txt", "requirements.lock.txt",
                                  "requirements-dev.lock.txt"])
def test_production_requirements_stay_free_of_the_neural_runtime(name):
    text = (BACKEND / name).read_text(encoding="utf-8").lower()
    assert not any(package in text for package in ("onnxruntime", "numpy", "tokenizers"))
