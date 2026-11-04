"""Context-aware synonyms: they widen the search, they cannot inflate coverage, and the default engine never sees them."""
import hashlib
import json
from pathlib import Path

import pytest

from app.knowledge import synonyms
from app.knowledge.chunking import chunk_runbook
from app.knowledge.corpus import load_corpus
from app.knowledge.engine import DEFAULT_MIN_COVERAGE, CoverageGate, KnowledgeEngine
from app.knowledge.grounding import grounding_packet, citation_errors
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
    assert [item.id for item in lexicon.matches("container uses too much RAM")] == ["S1"]


def test_a_phrase_matches_only_when_its_terms_are_adjacent(lexicon):
    assert [item.id for item in lexicon.matches("vendor said too many requests today")] == ["S2"]
    assert lexicon.matches("too many users sent requests") == ()


@pytest.mark.parametrize("entry, query", [("S11", "how many requests does this service handle"),
                                          ("S16", "we wait for each transaction to commit"),
                                          ("S24", "roll the new image back")])
def test_a_phrase_keeps_its_small_words(entry, query):
    """Stopwords leave the index, but the owner reviewed the whole phrase."""
    assert entry not in {item.id for item in synonyms.Lexicon.load().matches(query)}


@pytest.mark.parametrize("entry, query", [("S11", "vendor keeps answering Too Many Requests"), ("S16", "transactions waiting on each other"),
                                          ("S24", "should we roll back the release")])
def test_a_phrase_still_matches_any_inflection_of_its_words(entry, query):
    assert entry in {item.id for item in synonyms.Lexicon.load().matches(query)}


def test_an_absent_term_matches_nothing(lexicon):
    assert lexicon.matches("dns failure") == ()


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
    assert synonyms.SynonymCoverageGate(index, lexicon, 0.5).for_request("ram sourdough", (), ())(position, 0.0)
    assert not synonyms.SynonymCoverageGate(index, lexicon, 0.51).for_request("ram sourdough", (), ())(position, 0.0)


def test_the_gate_reads_a_query_once_however_many_chunks_it_judges(index, lexicon):
    class Counting(synonyms.Lexicon):
        calls = 0

        def matches(self, text):
            Counting.calls += 1
            return super().matches(text)
    accepts = synonyms.SynonymCoverageGate(index, Counting(lexicon.entries), 0.35).for_request("ram sourdough", (), ())
    for position in range(10):
        accepts(position, 0.0)
    assert Counting.calls == 1


def test_results_keep_real_citations_and_report_uncredited_coverage(books, index, lexicon):
    retriever = synonyms.SynonymRetriever(index, lexicon)
    engine = KnowledgeEngine(books, retrievers=(retriever,), gate=synonyms.SynonymCoverageGate(index, lexicon, DEFAULT_MIN_COVERAGE))
    response = engine.retrieve("ram", strategy=retriever.name)
    packet = grounding_packet(response, engine.index)
    assert response.status == "ok" and citation_errors(packet, engine.index) == []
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
    assert document["version"] == "sre-synonyms-v2" and document["status"] == "owner_reviewed_conditions_unconfirmed"
    synonyms.require_corpus_terms(synonyms.Lexicon.load(), index)


def test_every_stored_entry_cites_development_paraphrases_only():
    from evaluation import neural_eval as neural
    paraphrases = {row["id"] for row in neural.tuning_rows() if row["type"] == "paraphrase"}
    for entry in synonyms.Lexicon.load().entries:
        assert set(entry.evidence) <= paraphrases, entry.id


V1_SHA256 = "8bce488643665e1a0d3dc421bc99f9c7e8d0868d2077e6329ad10a15c20d6c13"
KEEP = {"S01", "S07", "S10", "S11", "S15", "S24"}
CONDITIONAL = {"S06", "S09", "S16", "S17", "S18", "S20", "S22", "S23", "S25", "S26", "S28"}
REMOVED = {"S02", "S03", "S04", "S05", "S08", "S12", "S13", "S14", "S19", "S21", "S27", "S29", "S30"}


def test_the_original_list_is_preserved_byte_for_byte():
    assert hashlib.sha256(synonyms.LEXICON_V1_FILE.read_bytes()).hexdigest() == V1_SHA256
    assert len(synonyms.Lexicon.load(synonyms.LEXICON_V1_FILE).entries) == 30


def test_the_reviewed_list_follows_the_owners_decisions():
    document = json.loads(synonyms.LEXICON_FILE.read_text(encoding="utf-8"))
    active = {entry["id"]: entry for entry in document["entries"]}
    disabled = {entry["id"] for entry in document["disabled"]}
    assert KEEP <= set(active) and not REMOVED & (set(active) | disabled) and set(active) | disabled == KEEP | CONDITIONAL
    assert {name for name, entry in active.items() if entry["review"] == "owner_approved"} == KEEP
    assert all(entry["review"] == "conditional_awaiting_owner_confirmation" and entry["requires_any"]
               for name, entry in active.items() if name in CONDITIONAL)


def test_the_approved_subset_holds_only_what_the_owner_approved():
    assert {entry.id for entry in synonyms.Lexicon.load().owner_approved().entries} == KEEP


def test_a_disabled_entry_is_never_loaded():
    document = json.loads(synonyms.LEXICON_FILE.read_text(encoding="utf-8"))
    assert all(entry["reason"] for entry in document["disabled"])
    assert not {entry["id"] for entry in document["disabled"]} & {entry.id for entry in synonyms.Lexicon.load().entries}


def test_a_condition_blocks_a_match_without_its_context():
    lexicon = synonyms.Lexicon.from_entries([RAM | {"requires_any": ["container"], "excludes": ["battery"]}])
    assert lexicon.matches("container ran out of ram")
    assert not lexicon.matches("ran out of ram")
    assert not lexicon.matches("container battery ram")


def test_a_condition_that_tokenizes_to_nothing_is_refused():
    with pytest.raises(ValueError, match="condition"):
        synonyms.Lexicon.from_entries([RAM | {"requires_any": ["the"]}])


@pytest.mark.parametrize("entry, query", [
    ("S06", "pods cannot resolve the hostname of the database"),
    ("S06", "hostname lookup returns nxdomain from inside the cluster"),
    ("S09", "the https certificate expired last night"),
    ("S09", "https handshake fails for every client"),
    ("S16", "two transactions wait on each other in postgres"),
    ("S18", "we shipped a release and calls began failing"),
    ("S18", "shipped version 2.3 and errors climbed"),
    ("S20", "client calls hit a very short cutoff"),
    ("S20", "the upstream request cutoff looks wrong"),
    ("S22", "after the key rotation half the workers fail"),
    ("S22", "we rotated the signing key last night"),
    ("S23", "auth failures after the key rotation"),
    ("S25", "the orchestrator restarts my container during startup"),
    ("S26", "health check keeps killing a slow app"),
    ("S26", "pod restarts because its health check fails"),
    ("S28", "traffic between two zones keeps getting dropped"),
    ("S28", "packets dropped by the firewall"),
])
def test_a_conditional_entry_fires_in_its_technical_context(entry, query):
    assert entry in {item.id for item in synonyms.Lexicon.load().matches(query)}


@pytest.mark.parametrize("entry, query", [
    ("S06", "hostname mismatch on the tls certificate"),
    ("S06", "change the hostname of a server"),
    ("S09", "https endpoint returns 503 errors"),
    ("S09", "redirect http to https on the site"),
    ("S16", "two services wait on each other during startup"),
    ("S18", "we shipped logs to the new collector and the release pipeline stopped"),
    ("S18", "the order shipped late"),
    ("S20", "the billing cutoff date moved"),
    ("S20", "rate limit cutoff on backend calls"),
    ("S22", "primary key violation after the rotation of logs"),
    ("S22", "cache key misses are climbing"),
    ("S23", "users fail auth after the database outage"),
    ("S23", "auth service latency is high"),
    ("S25", "airflow orchestrator restart loses the workflow"),
    ("S25", "the orchestrator scheduled a report"),
    ("S26", "workers look healthy but the queue grows"),
    ("S26", "load balancer health check fails and the target restarts"),
    ("S26", "service health dashboard is empty"),
    ("S28", "traffic dropped 30 percent suddenly"),
    ("S28", "traffic dropped this morning"),
    ("S28", "we dropped a table between two migrations"),
])
def test_a_conditional_entry_stays_off_outside_its_context(entry, query):
    assert entry not in {item.id for item in synonyms.Lexicon.load().matches(query)}


@pytest.mark.parametrize("query", ["mobile app push notification delivery rate", "errors began right after the push"])
def test_push_stays_disabled_because_generic_failure_words_cannot_prove_a_release(query):
    assert not {item.id for item in synonyms.Lexicon.load().matches(query)} & {"S17"}


def test_a_loaded_lexicon_can_be_traced_to_its_file():
    lexicon = synonyms.Lexicon.load(synonyms.LEXICON_V1_FILE)
    assert lexicon.version == "sre-synonyms-v1" and lexicon.sha256 == V1_SHA256
    derived = synonyms.Lexicon.load().owner_approved()
    assert derived.version == "sre-synonyms-v2" and derived.sha256 == synonyms.Lexicon.load().sha256
