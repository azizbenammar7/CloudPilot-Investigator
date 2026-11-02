"""Two searches at once on one engine. Each test forces the interleaving, so a failure is never down to timing."""
import threading

import pytest

from app.knowledge import synonyms
from app.knowledge.chunking import chunk_runbook
from app.knowledge.corpus import load_corpus
from app.knowledge.engine import KnowledgeEngine
from app.knowledge.index import KnowledgeIndex

RAM = {"id": "S1", "phrase": "RAM", "expansions": ["memory"], "categories": ["memory-pressure"], "evidence": ["q"]}
FIRST, SECOND = "ram", "dns resolution failures"


class PausingCounts:
    """Holds the first search at its first chunk until the second search has finished."""

    def __init__(self, counts):
        self.counts = counts
        self.paused, self.resume = threading.Event(), threading.Event()

    def __getitem__(self, position):
        if threading.current_thread().name == "first" and not self.paused.is_set():
            self.paused.set()
            assert self.resume.wait(10)
        return self.counts[position]


class GateIndex:
    """The real index, except for the counts the gate reads."""

    def __init__(self, index, counts):
        self._index, self.term_counts = index, counts

    def __getattr__(self, name):
        return getattr(self._index, name)


@pytest.fixture(scope="module")
def books():
    return load_corpus()


def engine_with(books, counts_wrapper=None):
    index = KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))
    lexicon = synonyms.Lexicon.from_entries([RAM])
    gate_index = GateIndex(index, counts_wrapper(index.term_counts)) if counts_wrapper else index
    engine = KnowledgeEngine(books, retrievers=(synonyms.SynonymRetriever(index, lexicon),),
                             gate=synonyms.SynonymCoverageGate(gate_index, lexicon, 0.35))
    return engine, gate_index


def citations(response):
    return [item.citation for item in response.results]


def test_a_search_finishing_mid_flight_cannot_change_another_searchs_answer(books):
    serial, _ = engine_with(books)
    expected = citations(serial.retrieve(FIRST, strategy="bm25_synonyms"))
    other = citations(serial.retrieve(SECOND, strategy="bm25_synonyms"))
    assert expected and other and expected != other

    engine, gate_index = engine_with(books, PausingCounts)
    results = {}
    def first():
        results["first"] = engine.retrieve(FIRST, strategy="bm25_synonyms")
    thread = threading.Thread(target=first, name="first")
    thread.start()
    assert gate_index.term_counts.paused.wait(10)
    results["second"] = engine.retrieve(SECOND, strategy="bm25_synonyms")
    gate_index.term_counts.resume.set()
    thread.join(10)
    assert citations(results["second"]) == other
    assert citations(results["first"]) == expected


def test_a_second_open_request_cannot_change_the_first_requests_decisions(books):
    """Every gate, including the neural ones the thread test above does not reach."""
    from app.knowledge.engine import CoverageGate
    from evaluation import neural_eval as neural
    engine, _ = engine_with(books)
    index, lexicon = engine.index, synonyms.Lexicon.from_entries([RAM])
    positions = tuple(range(len(index.chunks)))

    class Semantic:
        index = engine.index

        def scores(self, query, candidates):
            return {position: 0.9 if (position % 2 == 0) == (query == FIRST) else 0.1 for position in candidates}

    gates = [CoverageGate(0.35), synonyms.SynonymCoverageGate(index, lexicon, 0.35), neural.CosineGate(Semantic(), 0.5),
             neural.AgreementGate(Semantic(), engine.strategies["bm25"], 0.5)]
    for gate in gates:
        alone = gate.for_request(FIRST, positions, positions)
        expected = [alone(position, 0.0) for position in positions]
        first = gate.for_request(FIRST, positions, positions)
        second = gate.for_request(SECOND, positions, positions)
        interleaved = []
        for position in positions:
            second(position, 0.0)
            interleaved.append(first(position, 0.0))
        assert interleaved == expected, type(gate).__name__


def test_no_gate_keeps_anything_from_a_search(books):
    """A gate is shared by every request, so its attributes must not change when one runs."""
    from evaluation import neural_eval as neural
    engine, _ = engine_with(books)
    index, lexicon = engine.index, synonyms.Lexicon.from_entries([RAM])

    class Semantic:
        index = engine.index

        def scores(self, query, candidates):
            return {position: 0.5 for position in candidates}

    from app.knowledge.engine import CoverageGate
    candidates = tuple(range(len(index.chunks)))
    gates = [CoverageGate(0.35), synonyms.SynonymCoverageGate(index, lexicon, 0.35), neural.CosineGate(Semantic(), 0.4),
             neural.AgreementGate(Semantic(), engine.strategies["bm25"], 0.4)]
    for gate in gates:
        before = {name: repr(value) if isinstance(value, (dict, list, set)) else id(value) for name, value in vars(gate).items()}
        gate.for_request(FIRST, candidates, candidates)(0, 0.0)
        after = {name: repr(value) if isinstance(value, (dict, list, set)) else id(value) for name, value in vars(gate).items()}
        assert after == before, type(gate).__name__
