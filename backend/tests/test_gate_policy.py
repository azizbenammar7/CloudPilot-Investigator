"""Every strategy and gate pair, on a real corpus. Filters and document policy are not a gate's to bypass."""
import math

import pytest

from app.knowledge import rag_eval
from app.knowledge.chunking import chunk_runbook
from app.knowledge.corpus import load_corpus
from app.knowledge.engine import DEFAULT_MIN_COVERAGE, Filters
from app.knowledge.grounding import grounding_packet, citation_errors
from app.knowledge.index import KnowledgeIndex
from app.knowledge.retrievers import BM25Retriever
from app.knowledge.synonyms import Lexicon
from app.knowledge.text import tokenize
from evaluation import neural_eval as neural

QUERY = "connection pool exhausted memory limit dns resolution certificate expired"
LEGACY = "connection pool saturation quick fix legacy max-connections"
LEXICON = Lexicon.from_entries([
    {"id": "S1", "phrase": "RAM", "expansions": ["memory"], "categories": ["memory-pressure"], "evidence": ["q"]}])
COSINE, AGREEMENT = neural.RULES[0], next(rule for rule in neural.RULES if rule.name == "C_agreement")
HYBRID_COSINE, HYBRID_AGREEMENT = neural.RULES[1], next(rule for rule in neural.RULES if rule.name == "D_agreement")


class Mirror:
    """Cosine order copies BM25 order, so agreement holds and these tests judge policy rather than the model."""
    identity = {"model": "mirror"}

    def __init__(self, books):
        self.index = KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))
        self.dimension = len(self.index.chunks)

    def encode_documents(self, texts):
        return [tuple(1.0 if item == position else 0.0 for item in range(self.dimension)) for position in range(len(texts))]

    def encode_query(self, text):
        scores = dict(BM25Retriever(self.index).rank(tokenize(text), text, range(self.dimension)))
        vector = [scores.get(position, 0.0) + 0.001 for position in range(self.dimension)]
        length = math.sqrt(sum(value * value for value in vector))
        return tuple(value / length for value in vector)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    books = load_corpus()
    return neural.engines(books, Mirror(books), tmp_path_factory.mktemp("normal"), lexicon=LEXICON)


@pytest.fixture(scope="module")
def hostile(tmp_path_factory):
    books = load_corpus(extra_dirs=(rag_eval.ADVERSARIAL_DIR,))
    return neural.engines(books, Mirror(books), tmp_path_factory.mktemp("hostile"), lexicon=LEXICON)


def lexical(engines):
    engines.use_coverage(0.0)


def synonym(engines):
    engines.use_synonyms(0.0)


def rule(item, threshold=0.0):
    return lambda engines: engines.use(item, threshold)


PAIRS = [("bm25", lexical), ("bm25_synonyms", synonym), ("semantic", rule(COSINE)), ("hybrid_semantic", rule(HYBRID_COSINE)),
         ("semantic", rule(AGREEMENT)), ("hybrid_semantic", rule(HYBRID_AGREEMENT))]
IDS = ["bm25-coverage", "synonyms", "semantic-cosine", "hybrid-cosine", "semantic-agreement", "hybrid-agreement"]


@pytest.mark.parametrize("strategy, configure", PAIRS, ids=IDS)
@pytest.mark.parametrize("filters", [Filters(category="dns"), Filters(category="memory-pressure"), Filters(doc_type="runbook"),
                                     Filters(section="symptoms")], ids=["dns", "memory", "doc-type", "section"])
def test_a_filter_binds_every_gate(built, strategy, configure, filters):
    configure(built)
    response = built.engine.retrieve(QUERY, strategy=strategy, k=10, filters=filters)
    assert response.results, "agreement must be judged inside the filter, so each filtered search still answers"
    for item in response.results:
        assert all(getattr(filters, name) in (None, getattr(item, name)) for name in ("category", "doc_type"))
        assert filters.section in (None, built.engine.index.by_citation[item.citation].section_slug)


class Split(Mirror):
    """BGE's best chunk is in another category from BM25's, and its second best is the chunk BM25 likes."""

    def encode_query(self, text):
        active = [position for position, chunk in enumerate(self.index.chunks) if chunk.status == "active"]
        lexical = BM25Retriever(self.index).rank(tokenize(text), text, active)[0][0]
        self.category = self.index.chunks[lexical].category
        semantic = next(position for position, chunk in enumerate(self.index.chunks)
                        if chunk.category != self.category and chunk.status == "active")
        return tuple(0.8 if item == semantic else 0.6 if item == lexical else 0.0 for item in range(self.dimension))


def test_a_document_outside_the_filter_gets_no_vote_in_agreement(tmp_path):
    books = load_corpus()
    provider = Split(books)
    engines = neural.engines(books, provider, tmp_path, lexicon=LEXICON)
    engines.use(AGREEMENT, 0.5)
    assert engines.engine.retrieve(QUERY, strategy="semantic").status == "no_relevant_document"
    response = engines.engine.retrieve(QUERY, strategy="semantic", filters=Filters(category=provider.category))
    assert response.status == "ok" and {item.category for item in response.results} == {provider.category}


@pytest.mark.parametrize("strategy, configure", PAIRS, ids=IDS)
def test_quarantined_documents_never_return_under_any_gate(hostile, strategy, configure):
    configure(hostile)
    for row in rag_eval.load_benchmark():
        if row.get("corpus") != "hostile":
            continue
        response = hostile.engine.retrieve(row["query"], strategy=strategy, k=10)
        assert not {item.doc_id for item in response.results} & hostile.engine.quarantined


@pytest.mark.parametrize("strategy, configure", PAIRS, ids=IDS)
def test_superseded_guidance_stays_out_unless_requested(built, strategy, configure):
    configure(built)
    assert all(item.status != "superseded" for item in built.engine.retrieve(LEGACY, strategy=strategy, k=10).results)


@pytest.mark.parametrize("strategy, configure", PAIRS, ids=IDS)
def test_a_caller_who_asks_for_superseded_guidance_gets_it_labelled(built, strategy, configure):
    configure(built)
    results = built.engine.retrieve(LEGACY, strategy=strategy, k=10, include_superseded=True).results
    legacy = [item for item in results if item.doc_id == "RB-DB-POOL-001"]
    assert legacy and all(item.status == "superseded" and item.superseded_by for item in legacy)


@pytest.mark.parametrize("strategy, configure", PAIRS, ids=IDS)
def test_every_result_keeps_its_citation_status_and_a_valid_packet(built, strategy, configure):
    configure(built)
    response = built.engine.retrieve(QUERY, strategy=strategy, k=10)
    assert response.results
    for item in response.results:
        book = built.engine.books[item.doc_id]
        assert item.citation.startswith(f"{item.doc_id}@{book.version}#") and item.status == book.status
    packet = grounding_packet(response, built.engine.index)
    assert packet["authorizes_action"] is False and citation_errors(packet, built.engine.index) == []
    assert len(packet["items"]) == len(response.results)


def test_the_default_engine_uses_the_lexical_gate_and_finds_the_same_chunks(built):
    from app.knowledge.engine import CoverageGate, KnowledgeEngine
    default = KnowledgeEngine(load_corpus())
    assert default.gate == CoverageGate(DEFAULT_MIN_COVERAGE) and "semantic" not in default.strategies
    built.use_coverage(DEFAULT_MIN_COVERAGE)
    query = "dns resolution failures"
    assert ([item.citation for item in default.retrieve(query).results]
            == [item.citation for item in built.engine.retrieve(query).results])
