"""Phase 2.1: offline citation-reference checks over free-text reports.

The checker answers one question: does each cited identifier resolve against the authoritative runbook index? It does
not judge relevance or factual support. These tests pin the contract, its fail-closed behaviour and its isolation.
"""
import ast
import json
import logging
import random
from pathlib import Path

import pytest

from app import citation_check, telemetry
from app.citation_check import STATUSES, CitationReport, check_report, load_authoritative_index
from app.knowledge import grounding
from app.knowledge.chunking import chunk_runbook
from app.knowledge.corpus import load_corpus, parse_runbook
from app.knowledge.engine import KnowledgeEngine
from app.knowledge.index import KnowledgeIndex
from test_knowledge_corpus import document

BACKEND = Path(__file__).resolve().parents[1]
ADVERSARIAL = BACKEND / "evaluation" / "rag" / "adversarial_runbooks"
DNS = "RB-DNS-RESOLVE-001@1.5.0#symptoms:01"
LAT = "RB-LAT-P95-001@1.2.0#diagnostic-procedures:01"


@pytest.fixture(scope="module")
def index():
    return load_authoritative_index()


@pytest.fixture(scope="module")
def known(index):
    """An oracle independent of the checker: the exact citation strings the index holds."""
    return frozenset(chunk.citation for chunk in index.chunks)


def statuses(report: CitationReport) -> list[tuple[str, str]]:
    return [(finding.status, finding.reason) for finding in report.findings]


# ---- Contract -----------------------------------------------------------------------------------------------------

def test_reuses_the_existing_citation_grammar_and_resolver():
    # One grammar for the whole project: the checker must not drift from what grounding packets emit.
    assert citation_check._CITATION is grounding._CITATION
    assert citation_check.resolve_citation is grounding.resolve_citation


def test_authoritative_index_is_the_one_retrieval_serves(index):
    assert index.fingerprint == KnowledgeEngine(load_corpus()).index.fingerprint


def test_status_vocabulary_is_closed():
    assert STATUSES == ("valid", "malformed", "unknown", "inconsistent", "unverifiable")


def test_valid_citation_resolves_to_the_authoritative_chunk(index):
    report = check_report(f"Cause [{DNS}].", index)
    (finding,) = report.findings
    assert (finding.status, finding.reason, finding.citation, finding.doc_id) == ("valid", "resolved", DNS,
                                                                                  "RB-DNS-RESOLVE-001")
    assert f"Cause [{DNS}]."[finding.start:finding.end] == DNS
    assert report.source_fingerprint == index.fingerprint and report.source_set_asserted is False


@pytest.mark.parametrize(("citation", "expected"), [
    ("RB-DNS-RESOLVE-009@1.5.0#symptoms:01", ("unknown", "unknown_document")),
    ("RB-DNS-RESOLVE-001@1.4.0#symptoms:01", ("inconsistent", "version_mismatch")),
    ("RB-DNS-RESOLVE-001@1.5.0#symptom:01", ("inconsistent", "unknown_section")),
    ("RB-DNS-RESOLVE-001@1.5.0#symptoms:02", ("inconsistent", "unknown_ordinal")),
    ("RB-DNS-RESOLVE-001@1.5.0#symptoms:001", ("inconsistent", "noncanonical_ordinal")),
    ("RB-DNS-RESOLVE-001@1.5.0#symptoms:0001", ("inconsistent", "noncanonical_ordinal")),
    ("RB-DNS-RESOLVE-001@1.5.0#symptoms:" + "0" * 6000 + "2", ("inconsistent", "unknown_ordinal")),
    ("RB-DNS-RESOLVE-001@1.5#symptoms:01", ("malformed", "syntax")),
    ("RB-DNS-RESOLVE-001", None),
])
def test_each_resolution_outcome(index, citation, expected):
    report = check_report(citation, index)
    assert statuses(report) == ([expected] if expected else [])


def test_unresolved_findings_never_carry_a_citation(index):
    report = check_report("RB-X-404@1.0.0#a:01 RB-DNS-RESOLVE-001@1.4.0#symptoms:01 RB-DNS-RESOLVE-001@1.5", index)
    assert [finding.citation for finding in report.findings] == [None, None, None]
    # A known document is named from the index; an unknown or unparsable one is not named at all.
    assert [finding.doc_id for finding in report.findings] == [None, "RB-DNS-RESOLVE-001", None]


def test_superseded_and_quarantined_documents_are_valid_identifiers_with_notes():
    hostile = KnowledgeEngine(load_corpus(extra_dirs=(ADVERSARIAL,)))
    quarantined = next(chunk for chunk in hostile.index.chunks if chunk.doc_id in hostile.quarantined)
    superseded = next(chunk for chunk in hostile.index.chunks if chunk.status == "superseded")
    report = check_report(f"{quarantined.citation} {superseded.citation} {DNS}", hostile.index)
    assert statuses(report) == [("valid", "resolved")] * 3
    assert [finding.notes for finding in report.findings] == [("quarantined_document",), ("superseded_document",), ()]


def test_duplicates_are_examined_once_each_and_linked_to_the_first(index):
    report = check_report(f"{DNS} RB-X-404@1.0.0#a:01 {DNS} RB-X-404@1.0.0#a:01 {LAT}", index)
    assert [finding.duplicate_of for finding in report.findings] == [None, None, 0, 1, None]
    summary = report.summary()
    assert (summary["citations_examined"], summary["unique_citations"], summary["duplicates"]) == (5, 3, 2)
    assert summary["by_status"] == {"valid": 3, "malformed": 0, "unknown": 2, "inconsistent": 0, "unverifiable": 0}


@pytest.mark.parametrize("report", ["", "   \n\t", "Plain prose with no references at all.",
                                    "mail sre-oncall@example.com, issue #24, v1.2.3, @oncall, C#",
                                    "RB-DNS-RESOLVE-001 alone is a document, not a chunk citation."])
def test_no_citations_found(index, report):
    result = check_report(report, index)
    assert result.findings == () and result.input_errors == ()
    assert result.summary()["citations_examined"] == 0


@pytest.mark.parametrize("bad", [None, 42, 4.2, True, b"RB-DNS-RESOLVE-001@1.5.0#symptoms:01", [DNS], {"r": DNS},
                                 object()])
def test_non_text_reports_are_refused_without_raising(index, bad):
    result = check_report(bad, index)
    assert result.findings == () and result.input_errors == ("report_not_text",)


def test_str_subclass_is_refused(index):
    class Sneaky(str):
        def split(self, *args, **kwargs):
            raise AssertionError("must not be called")
    assert check_report(Sneaky(DNS), index).input_errors == ("report_not_text",)


def test_oversized_report_is_refused(index):
    result = check_report(DNS + " " * citation_check.MAX_REPORT_CHARS, index)
    assert result.findings == () and result.input_errors == ("report_too_large",)


def test_lone_surrogates_and_control_characters_are_tolerated(index):
    report = check_report(f"\ud800 {DNS} \x00\x1b[31m RB-X-404@1.0.0#a:01 \udfff RB-Y-404@1.0.0#a:01\udfff", index)
    # A surrogate glued to a citation makes it a malformed attempt, never a resolved one.
    assert statuses(report) == [("valid", "resolved"), ("unknown", "unknown_document"), ("malformed", "syntax")]


# ---- Source resolution and authority -------------------------------------------------------------------------------

def test_well_formed_citations_are_unverifiable_without_a_source(index):
    for missing in (None, "not an index", object()):
        report = check_report(f"{DNS} RB-DNS-RESOLVE-001@1.5", missing)
        assert statuses(report) == [("unverifiable", "source_unavailable"), ("malformed", "syntax")]
        assert report.source_fingerprint is None


def test_an_index_subclass_is_not_an_authority(index):
    class Lenient(KnowledgeIndex):
        pass
    lenient = Lenient(index.chunks)
    assert statuses(check_report(DNS, lenient)) == [("unverifiable", "source_unavailable")]


def test_asserting_a_different_source_set_makes_resolution_unverifiable(index):
    report = check_report(f"{DNS} RB-X-404@1.0.0#a:01", index, expected_fingerprint="0" * 64)
    assert statuses(report) == [("unverifiable", "source_set_mismatch")] * 2
    assert report.source_set_asserted is True


def test_asserting_the_current_source_set(index):
    report = check_report(DNS, index, expected_fingerprint=index.fingerprint)
    assert statuses(report) == [("valid", "resolved")] and report.source_set_asserted is True


@pytest.mark.parametrize("bad", [123, b"abc", ["x"], ""])
def test_an_invalid_fingerprint_assertion_fails_closed(index, bad):
    report = check_report(DNS, index, expected_fingerprint=bad)
    assert statuses(report) == [("unverifiable", "source_set_mismatch")]
    assert report.input_errors == ("fingerprint_invalid",)


def test_status_depends_on_the_authoritative_index_not_on_syntax(index):
    other = KnowledgeIndex(chunk_runbook(parse_runbook(document(), "RB-TEST-ALPHA-001.md")))
    alpha = "RB-TEST-ALPHA-001@1.0.0#symptoms:01"
    assert statuses(check_report(f"{DNS} {alpha}", index)) == [("valid", "resolved"), ("unknown", "unknown_document")]
    assert statuses(check_report(f"{DNS} {alpha}", other)) == [("unknown", "unknown_document"), ("valid", "resolved")]


def test_a_resolver_failure_is_unverifiable_not_valid(index, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("index exploded")
    monkeypatch.setattr(citation_check, "resolve_citation", broken)
    assert statuses(check_report(DNS, index)) == [("unverifiable", "resolution_error")]


def test_a_resolver_returning_the_wrong_chunk_is_not_trusted(index, monkeypatch):
    other = next(chunk for chunk in index.chunks if chunk.citation != DNS)
    monkeypatch.setattr(citation_check, "resolve_citation", lambda *args: other)
    assert statuses(check_report(DNS, index)) == [("unverifiable", "resolution_error")]


def test_an_unexpected_failure_fails_closed(index, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(citation_check, "_tokens", broken)
    report = check_report(DNS, index)
    assert report.findings == () and report.input_errors == ("checker_failure",)


def test_the_corpus_failing_to_load_yields_no_index(monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk gone")
    monkeypatch.setattr(citation_check, "load_corpus", broken)
    assert load_authoritative_index() is None


# ---- Determinism, robustness and no invented matches (seeded fuzzing; no extra dependency) ------------------------

ALPHABET = "RBDNSE-@#.:0123456789abcdefgsymptoxz \n\t[]()`*,;|_~​‐ＲЕ\ud800 \U0001f600"


def random_reports(seed: int, count: int, known) -> list[str]:
    rng = random.Random(seed)
    pool = sorted(known)
    reports = []
    for _ in range(count):
        parts = []
        for _ in range(rng.randint(0, 8)):
            choice = rng.random()
            if choice < 0.35:
                parts.append(rng.choice(pool))
            elif choice < 0.7:
                citation = list(rng.choice(pool))
                for _ in range(rng.randint(1, 3)):
                    position = rng.randrange(len(citation))
                    operation = rng.random()
                    if operation < 0.4:
                        citation[position] = rng.choice(ALPHABET)
                    elif operation < 0.7:
                        del citation[position]
                    else:
                        citation.insert(position, rng.choice(ALPHABET))
                parts.append("".join(citation))
            else:
                parts.append("".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 30))))
        reports.append(rng.choice([" ", "\n", ", ", "; ", " (", ") ", "`"]).join(parts))
    return reports


def test_fuzzed_reports_never_raise_and_never_invent_matches(index, known):
    for report_text in random_reports(20261113, 1500, known):
        report = check_report(report_text, index)
        assert report.input_errors == ()
        previous_end = 0
        for finding in report.findings:
            assert finding.status in STATUSES
            assert previous_end <= finding.start < finding.end <= len(report_text)
            previous_end = finding.end
            token = report_text[finding.start:finding.end]
            if finding.status == "valid":
                # Exact membership in the authoritative set: no normalisation, no nearest match.
                assert token in known and finding.citation == token
            else:
                assert finding.citation is None
                assert token not in known or finding.status == "unverifiable"


def test_every_known_citation_is_valid_and_every_single_edit_is_not(index, known):
    rng = random.Random(7)
    for citation in sorted(known):
        assert statuses(check_report(citation, index)) == [("valid", "resolved")]
        position = rng.randrange(len(citation))
        for replacement in "0Z-x9":
            mutated = citation[:position] + replacement + citation[position + 1:]
            if mutated in known or mutated == citation:
                continue
            result = check_report(mutated, index)
            assert all(finding.status != "valid" for finding in result.findings), "invented a match"


def test_checking_is_deterministic(index, known):
    reports = random_reports(99, 300, known)
    first = [check_report(text, index) for text in reports]
    second = [check_report("".join(list(text)), index) for text in reports]  # equal but distinct string objects
    assert first == second
    assert [json.dumps(item.summary(), sort_keys=True) for item in first] == \
           [json.dumps(item.summary(), sort_keys=True) for item in second]


def test_pathological_input_stays_fast(index):
    import time
    hostile = ("ab-" + "1-" * 40_000 + "@") + " " + "@#" * 40_000 + " " + ("RB-" * 30_000)
    started = time.perf_counter()
    check_report(hostile[:citation_check.MAX_REPORT_CHARS], index)
    assert time.perf_counter() - started < 5


# ---- No leaks, no side effects ------------------------------------------------------------------------------------

SECRET = "sk-live-9f8e7d6c5b4a"


def test_findings_and_summaries_never_echo_report_text(index, caplog):
    telemetry.disable_for_tests()
    exporter = telemetry.configure(enabled=True, capacity=256)
    try:
        with caplog.at_level(logging.DEBUG):
            text = (f"token {SECRET} RB-{SECRET.upper()}-001@1.0.0#symptoms:01 RB-DNS-RESOLVE-001@1.5#{SECRET}:01 "
                    f"RB-DNS-RESOLVE-001@1.5.0#{SECRET}:01 {DNS}")
            report = check_report(text, index)
        assert [status for status, _ in statuses(report)] == ["unknown", "malformed", "inconsistent", "valid"]
        for rendered in (repr(report), json.dumps(report.summary()), json.dumps(report.to_dict())):
            assert SECRET not in rendered and SECRET.upper() not in rendered
        assert SECRET not in caplog.text and caplog.records == []
        assert exporter.snapshot() == []
    finally:
        telemetry.disable_for_tests()


def imports_of(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add("." * node.level + (node.module or ""))
    return found


@pytest.mark.parametrize("module", ["citation_check.py", "citation_eval.py"])
def test_modules_are_offline_and_hold_no_state(module):
    imported = imports_of(BACKEND / "app" / module)
    forbidden = {"sqlite3", "socket", "httpx", "requests", "urllib", "logging", "subprocess", "cominty", ".store", ".api",
                 ".mcp_server", ".mcp_auth", ".telemetry", "..telemetry", ".runbook_search"}
    assert not {name for name in imported if name in forbidden or name.split(".")[0] in {"cominty", "mcp", "openai"}}
