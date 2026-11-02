"""Context-aware synonyms: they widen the search, they cannot inflate coverage, and the default engine never sees them."""
import json
from pathlib import Path

import pytest

from app.knowledge import synonyms
from app.knowledge.chunking import chunk_runbook
from app.knowledge.corpus import load_corpus
from app.knowledge.engine import DEFAULT_MIN_COVERAGE, CoverageGate, KnowledgeEngine
from app.knowledge.grounding import grounding_packet, verify_packet
from app.knowledge.index import KnowledgeIndex
from app.knowledge.retrievers import BM25Retriever
from app.knowledge.text import tokenize

BACKEND = Path(__file__).resolve().parents[1]
RAM = {"id": "S1", "phrase": "RAM", "expansions": ["memory"], "categories": ["memory-pressure"], "evidence": ["q-1"]}
RATE = {"id": "S2", "phrase": "too many requests", "expansions": ["429", "throttling"],
        "categories": ["external-dependency"], "evidence": ["q-2", "q-3"]}


@pytest.fixture(scope="module")
def books():
    return load_corpus()


@pytest.fixture(scope="module")
def index(books):
    return KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))


@pytest.fixture()
def lexicon():
    return synonyms.Lexicon.from_entries([RAM, RATE])


def positions(index, category):
    return [position for position, chunk in enumerate(index.chunks) if chunk.category == category]


def test_a_single_word_entry_matches_its_stem(lexicon):
    assert [item.id for item in lexicon.matches(tokenize("container uses too much RAM"))] == ["S1"]


def test_a_phrase_matches_only_when_its_terms_are_adjacent(lexicon):
    assert [item.id for item in lexicon.matches(tokenize("vendor said too many requests today"))] == ["S2"]
    assert lexicon.matches(tokenize("too many users sent requests")) == ()


def test_an_absent_term_matches_nothing(lexicon):
    assert lexicon.matches(tokenize("dns failure")) == ()


def test_expansion_reaches_a_chunk_in_context_that_plain_bm25_misses(index, lexicon):
    query = "container exceeded its ram"
    plain = dict(BM25Retriever(index).rank(tokenize("ram"), "ram", range(len(index.chunks))))
    expanded = dict(synonyms.SynonymRetriever(index, lexicon).rank(tokenize(query), query, range(len(index.chunks))))
    assert not plain and any(position in expanded for position in positions(index, "memory-pressure"))


def test_expansion_never_touches_a_chunk_outside_its_context(index, lexicon):
    query = "ram"
    ranked = synonyms.SynonymRetriever(index, lexicon).rank(tokenize(query), query, range(len(index.chunks)))
    assert ranked and {index.chunks[position].category for position, _ in ranked} == {"memory-pressure"}


def test_a_query_with_no_synonym_ranks_exactly_like_bm25(index, lexicon):
    query = "dns resolution failures"
    assert (synonyms.SynonymRetriever(index, lexicon).rank(tokenize(query), query, range(len(index.chunks)))
            == BM25Retriever(index).rank(tokenize(query), query, range(len(index.chunks))))


def test_a_synonym_scores_below_the_real_word(index, lexicon):
    retriever = synonyms.SynonymRetriever(index, lexicon)
    real = dict(retriever.rank(tokenize("memory"), "memory", range(len(index.chunks))))
    for position, score in retriever.rank(tokenize("ram"), "ram", range(len(index.chunks))):
        assert score == pytest.approx(real[position] * synonyms.SYNONYM_WEIGHT)


def test_retrievers_rank_only_the_candidates_they_were_given(index, lexicon):
    allowed = positions(index, "dns")
    assert synonyms.SynonymRetriever(index, lexicon).rank(tokenize("ram"), "ram", allowed) == []


def test_coverage_credits_the_original_term_and_keeps_the_original_denominator(books, index, lexicon):
    engine = KnowledgeEngine(books)
    query = "ram sourdough"
    terms = sorted(set(tokenize(query)))
    position = next(item for item in positions(index, "memory-pressure") if "memor" in index.term_counts[item])
    gate = synonyms.SynonymCoverageGate(index, lexicon, 0.0)
    assert engine._coverage(terms, position) == 0.0
    # Both unknown words weigh the same, so credit for one of the two original terms is exactly a half.
    assert gate.credited_coverage(query, position) == pytest.approx(0.5)


def test_extra_expansions_cannot_lift_coverage_above_the_terms_they_replace(index):
    wide = synonyms.Lexicon.from_entries([RAM | {"expansions": ["memory", "oom", "heap", "leak", "container"]}])
    narrow = synonyms.Lexicon.from_entries([RAM])
    query = "ram sourdough"
    position = next(item for item in positions(index, "memory-pressure") if "memor" in index.term_counts[item])
    assert (synonyms.SynonymCoverageGate(index, wide, 0.0).credited_coverage(query, position)
            == synonyms.SynonymCoverageGate(index, narrow, 0.0).credited_coverage(query, position))


def test_no_credit_outside_the_context(index, lexicon):
    position = next(item for item in positions(index, "dns"))
    assert synonyms.SynonymCoverageGate(index, lexicon, 0.0).credited_coverage("ram sourdough", position) == 0.0


def test_the_gate_applies_its_threshold(index, lexicon):
    position = next(item for item in positions(index, "memory-pressure") if "memor" in index.term_counts[item])
    assert synonyms.SynonymCoverageGate(index, lexicon, 0.5).accepts("ram sourdough", position, 0.0)
    assert not synonyms.SynonymCoverageGate(index, lexicon, 0.51).accepts("ram sourdough", position, 0.0)


def test_the_gate_reads_a_query_once_however_many_chunks_it_judges(index, lexicon):
    class Counting(synonyms.Lexicon):
        calls = 0

        def matches(self, tokens):
            Counting.calls += 1
            return super().matches(tokens)
    gate = synonyms.SynonymCoverageGate(index, Counting(lexicon.entries), 0.35)
    for position in range(10):
        gate.accepts("ram sourdough", position, 0.0)
    assert Counting.calls == 1


def test_results_keep_real_citations_and_report_uncredited_coverage(books, index, lexicon):
    retriever = synonyms.SynonymRetriever(index, lexicon)
    engine = KnowledgeEngine(books, retrievers=(retriever,), gate=synonyms.SynonymCoverageGate(index, lexicon, DEFAULT_MIN_COVERAGE))
    response = engine.retrieve("ram", strategy=retriever.name)
    packet = grounding_packet(response, engine.index)
    assert response.status == "ok" and verify_packet(packet, engine.index) == []
    assert all(item.query_coverage == 0.0 and item.citation.startswith(f"{item.doc_id}@{item.version}#") for item in response.results)
    assert all(item.score_kind == "bm25_synonyms" for item in response.results)


def test_quarantine_and_superseded_policy_still_apply(index, books, lexicon):
    engine = KnowledgeEngine(books, retrievers=(synonyms.SynonymRetriever(index, synonyms.Lexicon.from_entries([
        {"id": "S9", "phrase": "handle", "expansions": ["connection"], "categories": ["database-saturation"], "evidence": ["q"]}])),),
        gate=CoverageGate(0.0))
    response = engine.retrieve("handle exhausted", strategy="bm25_synonyms", k=10)
    assert "RB-DB-POOL-001" not in {item.doc_id for item in response.results}


def test_the_default_engine_has_no_synonym_strategy(books):
    engine = KnowledgeEngine(books)
    assert "bm25_synonyms" not in engine.strategies and type(engine.gate) is CoverageGate


def test_a_jackknife_drops_only_entries_backed_by_that_row_alone(lexicon):
    assert [item.id for item in lexicon.without_row("q-1").entries] == ["S2"]
    assert [item.id for item in lexicon.without_row("q-2").entries] == ["S1", "S2"]


@pytest.mark.parametrize("change, message", [
    ({"id": ""}, "id"), ({"phrase": "the"}, "phrase"), ({"expansions": []}, "expansion"),
    ({"categories": []}, "categor"), ({"evidence": []}, "evidence"), ({"expansions": ["ram"]}, "itself"),
], ids=["id", "stopword-phrase", "no-expansions", "no-context", "no-evidence", "self"])
def test_a_malformed_entry_is_refused(change, message):
    with pytest.raises(ValueError, match=message):
        synonyms.Lexicon.from_entries([RAM | change])


def test_duplicate_ids_are_refused():
    with pytest.raises(ValueError, match="duplicate"):
        synonyms.Lexicon.from_entries([RAM, RAM])


def test_an_expansion_absent_from_the_corpus_is_refused(index):
    lexicon = synonyms.Lexicon.from_entries([RAM | {"expansions": ["zzzz"]}])
    with pytest.raises(ValueError, match="corpus"):
        synonyms.require_corpus_terms(lexicon, index)


def test_an_unknown_category_is_refused(index):
    lexicon = synonyms.Lexicon.from_entries([RAM | {"categories": ["nowhere"]}])
    with pytest.raises(ValueError, match="categor"):
        synonyms.require_corpus_terms(lexicon, index)


def test_the_stored_lexicon_is_valid_for_this_corpus(index):
    document = json.loads(synonyms.LEXICON_FILE.read_text(encoding="utf-8"))
    assert document["version"] == "sre-synonyms-v1" and document["status"] in ("pending_owner_review", "owner_reviewed")
    synonyms.require_corpus_terms(synonyms.Lexicon.load(), index)


def test_every_stored_entry_cites_development_paraphrases_only():
    from evaluation import neural_eval as neural
    paraphrases = {row["id"] for row in neural.tuning_rows() if row["type"] == "paraphrase"}
    for entry in synonyms.Lexicon.load().entries:
        assert set(entry.evidence) <= paraphrases, entry.id
