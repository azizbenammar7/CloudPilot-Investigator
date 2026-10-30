"""Corpus parsing and metadata validation. Fixtures are temporary files; no SQLite."""
from pathlib import Path

import pytest

from app.knowledge.corpus import (BANNER, REQUIRED_SECTIONS, RUNBOOK_DIR, CorpusError, load_corpus, parse_runbook)


def document(*, meta_overrides: dict | None = None, drop: tuple[str, ...] = (), body: str | None = None) -> str:
    meta = {"id": '"RB-TEST-ALPHA-001"', "version": '"1.0.0"', "title": '"Alpha runbook"', "category": '"dns"',
            "doc_type": '"runbook"', "status": '"active"', "synthetic": "true", "platforms": '["network"]',
            "tags": '["alpha"]', "owner": '"synthetic-sre-guild"', "last_reviewed": '"2026-10-30"'}
    meta.update(meta_overrides or {})
    lines = [f"{key} = {value}" for key, value in meta.items() if key not in drop]
    sections = "\n\n".join(f"## {name}\n\n- Line about {name.lower()}." for name in REQUIRED_SECTIONS)
    text = body if body is not None else f"{BANNER} Fictional.\n\n{sections}\n"
    return "+++\n" + "\n".join(lines) + "\n\n[[source_references]]\nkind = \"public-concept\"\ntitle = \"Notes\"\n+++\n\n" + text


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def failure(text: str, name: str = "RB-TEST-ALPHA-001.md") -> str:
    with pytest.raises(CorpusError) as caught:
        parse_runbook(text, name)
    return caught.value.code


def test_parses_metadata_sections_and_line_provenance():
    book = parse_runbook(document(), "RB-TEST-ALPHA-001.md")
    assert (book.doc_id, book.version, book.title, book.category) == ("RB-TEST-ALPHA-001", "1.0.0", "Alpha runbook", "dns")
    assert book.synthetic is True and book.status == "active"
    assert [section.name for section in book.sections] == list(REQUIRED_SECTIONS)
    assert book.source_references[0]["kind"] == "public-concept"
    lines = document().split("\n")
    for section in book.sections:
        assert lines[section.heading_line - 1] == f"## {section.name}"


def test_content_hash_changes_with_body_and_is_stable():
    first = parse_runbook(document(), "RB-TEST-ALPHA-001.md")
    assert first.content_sha256 == parse_runbook(document(), "RB-TEST-ALPHA-001.md").content_sha256
    changed = document().replace("Line about symptoms", "Different line about symptoms")
    assert parse_runbook(changed, "RB-TEST-ALPHA-001.md").content_sha256 != first.content_sha256


@pytest.mark.parametrize(("overrides", "code"), [
    ({"id": '"bad id"'}, "invalid_id"),
    ({"version": '"1.0"'}, "invalid_version"),
    ({"category": '"astrology"'}, "invalid_category"),
    ({"category": '["dns"]'}, "invalid_category"),
    ({"category": '{ name = "dns" }'}, "invalid_category"),
    ({"doc_type": '"novel"'}, "invalid_doc_type"),
    ({"doc_type": '["runbook"]'}, "invalid_doc_type"),
    ({"status": '"draft"'}, "invalid_status"),
    ({"status": '["active"]'}, "invalid_status"),
    ({"synthetic": "false"}, "not_synthetic"),
    ({"tags": '"alpha"'}, "invalid_field_type"),
    ({"tags": "[]"}, "invalid_field_type"),
    ({"last_reviewed": '"yesterday"'}, "invalid_date"),
    ({"surprise": '"x"'}, "unknown_field"),
])
def test_incorrect_metadata_is_rejected(overrides, code):
    assert failure(document(meta_overrides=overrides)) == code


@pytest.mark.parametrize("field", ["id", "version", "title", "category", "synthetic", "tags"])
def test_missing_metadata_is_rejected(field):
    assert failure(document(drop=(field,))) == "missing_field"


def test_filename_must_match_document_id():
    assert failure(document(), "RB-TEST-OTHER-001.md") == "filename_mismatch"


def test_frontmatter_and_toml_errors_are_reported():
    assert failure("## Symptoms\n") == "missing_frontmatter"
    assert failure("+++\nid = \n+++\n") == "invalid_frontmatter"


def test_synthetic_banner_is_required():
    sections = "\n\n".join(f"## {name}\n\n- Text." for name in REQUIRED_SECTIONS)
    assert failure(document(body=sections + "\n")) == "missing_synthetic_banner"


def test_sections_must_be_complete_ordered_and_non_empty():
    names = list(REQUIRED_SECTIONS)
    def body(order, empty=None):
        return BANNER + "\n\n" + "\n\n".join(f"## {n}\n\n{'' if n == empty else '- Text.'}" for n in order) + "\n"
    assert failure(document(body=body(names[:-1]))) == "invalid_sections"
    assert failure(document(body=body(list(reversed(names))))) == "invalid_sections"
    assert failure(document(body=body(names, empty="Preconditions"))) == "empty_section"


def test_source_references_are_required_and_typed():
    bare = document().replace('[[source_references]]\nkind = "public-concept"\ntitle = "Notes"\n', "")
    assert failure(bare) == "missing_field"
    bad_kind = document().replace('kind = "public-concept"', 'kind = "rumour"')
    assert failure(bad_kind) == "invalid_source_reference"
    url = document().replace('title = "Notes"', 'title = "Notes"\nurl = "https://example.invalid"')
    assert failure(url) == "invalid_source_reference"


def test_oversized_document_is_rejected():
    assert failure(document() + "x" * 70_000) == "document_too_large"


def test_load_rejects_duplicates_and_dangling_links(tmp_path):
    write(tmp_path, "RB-TEST-ALPHA-001.md", document(meta_overrides={"conflicts_with": '["RB-TEST-GHOST-001"]'}))
    with pytest.raises(CorpusError) as caught:
        load_corpus(tmp_path, repo_root=tmp_path)
    assert caught.value.code == "dangling_link"


def test_load_requires_symmetric_conflicts_and_consistent_supersession(tmp_path):
    other = document(meta_overrides={"id": '"RB-TEST-BETA-001"'})
    write(tmp_path, "RB-TEST-ALPHA-001.md", document(meta_overrides={"conflicts_with": '["RB-TEST-BETA-001"]'}))
    write(tmp_path, "RB-TEST-BETA-001.md", other)
    with pytest.raises(CorpusError) as caught:
        load_corpus(tmp_path, repo_root=tmp_path)
    assert caught.value.code == "asymmetric_conflict"

    write(tmp_path, "RB-TEST-ALPHA-001.md", document(meta_overrides={"status": '"superseded"'}))
    write(tmp_path, "RB-TEST-BETA-001.md", other)
    with pytest.raises(CorpusError) as caught:
        load_corpus(tmp_path, repo_root=tmp_path)
    assert caught.value.code == "inconsistent_supersession"


def test_load_validates_repo_doc_references_inside_repository(tmp_path):
    reference = 'kind = "repo-doc"\ntitle = "Doc"\npath = "docs/missing.md"'
    write(tmp_path, "RB-TEST-ALPHA-001.md", document().replace('kind = "public-concept"\ntitle = "Notes"', reference))
    with pytest.raises(CorpusError) as caught:
        load_corpus(tmp_path, repo_root=tmp_path)
    assert caught.value.code == "missing_source_reference"
    write(tmp_path, "RB-TEST-ALPHA-001.md",
          document().replace('kind = "public-concept"\ntitle = "Notes"', reference.replace("docs/missing.md", "../../etc/hosts")))
    with pytest.raises(CorpusError) as caught:
        load_corpus(tmp_path, repo_root=tmp_path)
    assert caught.value.code == "missing_source_reference"


def test_load_refuses_symlinks_and_empty_directories(tmp_path):
    with pytest.raises(CorpusError) as caught:
        load_corpus(tmp_path, repo_root=tmp_path)
    assert caught.value.code == "empty_corpus"
    target = write(tmp_path, "target.txt", document())
    (tmp_path / "RB-TEST-ALPHA-001.md").symlink_to(target)
    with pytest.raises(CorpusError) as caught:
        load_corpus(tmp_path, repo_root=tmp_path)
    assert caught.value.code == "unsafe_path"


def test_missing_directory_is_a_corpus_error(tmp_path):
    with pytest.raises(CorpusError) as caught:
        load_corpus(tmp_path / "absent", repo_root=tmp_path)
    assert caught.value.code == "missing_corpus"


def test_shipped_corpus_is_valid_synthetic_and_covers_every_required_topic():
    books = load_corpus(RUNBOOK_DIR)
    assert 15 <= len(books) <= 20
    assert all(book.synthetic and BANNER in book.body for book in books)
    assert {"kubernetes-crashloop", "memory-pressure", "timeout-regression", "database-saturation", "dns",
            "tls-certificate", "high-latency", "external-dependency", "deployment-regression", "network",
            "evidence-quality"} == {book.category for book in books}
    by_id = {book.doc_id: book for book in books}
    assert by_id["RB-DB-POOL-001"].superseded_by == "RB-DB-POOL-002"
    assert "RB-DB-POOL-001" in by_id["RB-DB-POOL-002"].supersedes
    assert by_id["RB-APP-RETRY-002"].conflicts_with == ("RB-EXT-RATELIMIT-002",)
