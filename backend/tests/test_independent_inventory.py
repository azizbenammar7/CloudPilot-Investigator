"""Synthetic negative controls for the production evaluator source inventory."""
import json
import shutil
from pathlib import Path

import pytest

from evaluation import independent_benchmark as bench
from app.knowledge.corpus import load_corpus


def _source_tree(tmp_path: Path, monkeypatch) -> Path:
    """Copy reviewed public sources only; never copy the historical sealed set."""
    original = bench.REPO_ROOT
    root = tmp_path / "source"
    for name in (*bench.EVALUATOR_SOURCE_FILES, *bench.EVALUATOR_ASSET_FILES):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name == bench.ONE_SHOT_EVALUATOR:
            target.write_text("# disposable synthetic evaluator\n")
        else:
            shutil.copyfile(original / name, target)
    monkeypatch.setattr(bench, "REPO_ROOT", root)
    return root


def _inputs(tmp_path: Path) -> dict[str, Path]:
    files = {name: tmp_path / f"{name}.jsonl" for name in
             ("questions", "first", "second", "adjudications", "development", "decisions")}
    for path in files.values():
        path.write_text("")
    files["protocol"] = tmp_path / "protocol.json"
    files["protocol"].write_text((bench.REPO_ROOT / "docs/phase-7a4-benchmark-protocol.json").read_text())
    return files


def test_grounding_change_cannot_escape_a_short_inventory(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    sources = bench.required_evaluator_files()
    frozen = bench._evaluator_pins(sources)
    grounding = root / "backend/app/knowledge/grounding.py"
    grounding.write_text(grounding.read_text() + "\n# changed citation rule\n")
    assert bench._evaluator_pins(sources) != frozen
    with pytest.raises(ValueError, match="evaluator file inventory"):
        bench._evaluator_pins([root / bench.ONE_SHOT_EVALUATOR])


def test_direct_freeze_rejects_incomplete_inventory_before_private_rows(tmp_path):
    files = _inputs(tmp_path)
    with pytest.raises(ValueError, match="evaluator file inventory"):
        bench.freeze(tmp_path / "freeze.json", files, [], [], frozen_at="2026-11-17T00:00:00Z")


def test_direct_verify_rejects_incomplete_inventory(tmp_path):
    files = _inputs(tmp_path)
    manifest = tmp_path / "freeze.json"
    manifest.write_text(json.dumps({"schema": bench.SCHEMA, "file_sha256": {}}))
    with pytest.raises(ValueError, match="evaluator file inventory"):
        bench.verify(manifest, files, [], [])


def test_missing_mandatory_dependency_fails_closed(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    (root / "backend/app/knowledge/grounding.py").unlink()
    with pytest.raises(ValueError, match="evaluator file inventory"):
        bench.required_evaluator_files()


def test_unreviewed_local_import_fails_closed(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    source = root / "backend/app/knowledge/grounding.py"
    source.write_text(source.read_text() + "\nfrom . import new_scoring_rule\n")
    (source.parent / "new_scoring_rule.py").write_text("RULE = 1\n")
    with pytest.raises(ValueError, match="evaluator file inventory omits a local import"):
        bench.required_evaluator_files()


def test_unreviewed_script_import_fails_closed(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    source = root / "scripts/rag_relevance_research.py"
    source.write_text(source.read_text() + "\nimport new_eval_helper\n")
    (source.parent / "new_eval_helper.py").write_text("RULE = 1\n")
    with pytest.raises(ValueError, match="evaluator file inventory omits a local import"):
        bench.required_evaluator_files()


def test_complete_inventory_is_sorted_and_covers_indirect_imports(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    paths = bench.required_evaluator_files()
    names = [path.relative_to(root).as_posix() for path in paths]
    assert names == sorted(set(names))
    assert {"backend/app/knowledge/grounding.py", "backend/app/knowledge/untrusted.py",
            "backend/app/knowledge/text.py", "backend/evaluation/vector_cache.py",
            "backend/evaluation/sealed_eval.py", bench.ONE_SHOT_EVALUATOR} <= set(names)
    assert set(bench._evaluator_pins(paths)) == set(names)


@pytest.mark.parametrize("missing", [
    "backend/app/knowledge/grounding.py", "backend/app/knowledge/rag_eval.py",
    "backend/app/knowledge/corpus.py", "backend/app/knowledge/untrusted.py",
    "backend/evaluation/neural_eval.py", "backend/evaluation/vector_cache.py",
])
def test_mandatory_source_removal_fails(tmp_path, monkeypatch, missing):
    root = _source_tree(tmp_path, monkeypatch)
    (root / missing).unlink()
    with pytest.raises(ValueError, match="evaluator file inventory"):
        bench.required_evaluator_files()


def test_symlink_escape_and_path_traversal_fail(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    file = root / "backend/app/knowledge/grounding.py"
    outside = tmp_path / "outside.py"
    outside.write_text("# outside\n")
    file.unlink()
    file.symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        bench.required_evaluator_files()
    with pytest.raises(ValueError, match="unsafe path"):
        bench._inventory_path("backend/app/knowledge/../grounding.py")


def test_duplicate_short_and_external_caller_sets_fail(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    complete = bench.required_evaluator_files()
    for supplied in ([], [root / bench.ONE_SHOT_EVALUATOR], [*complete, complete[0]],
                     [*complete[:-1], tmp_path / "outside.py"],
                     [*complete[:-1], root / "backend/app/knowledge/../knowledge/grounding.py"]):
        with pytest.raises(ValueError, match="evaluator file inventory"):
            bench._evaluator_pins(supplied)


def test_duplicate_reviewed_entry_and_missing_one_shot_fail(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    monkeypatch.setattr(bench, "EVALUATOR_SOURCE_FILES",
                        (*bench.EVALUATOR_SOURCE_FILES, "backend/app/knowledge/grounding.py"))
    with pytest.raises(ValueError, match="duplicate entries"):
        bench.required_evaluator_files()
    monkeypatch.undo()
    monkeypatch.setattr(bench, "REPO_ROOT", root)
    (root / bench.ONE_SHOT_EVALUATOR).unlink()
    with pytest.raises(ValueError, match="missing or external file"):
        bench.required_evaluator_files()


def test_manifest_hash_replacement_and_changed_set_fail(tmp_path, monkeypatch):
    _source_tree(tmp_path, monkeypatch)
    complete = bench.required_evaluator_files()
    frozen = bench._evaluator_pins(complete)
    changed = dict(frozen)
    changed["backend/app/knowledge/grounding.py"] = "0" * 64
    assert bench._evaluator_pins(complete) != changed
    shortened = dict(frozen)
    shortened.pop("backend/app/knowledge/grounding.py")
    assert bench._evaluator_pins(complete) != shortened
    with pytest.raises(ValueError, match="evaluator file inventory"):
        bench._evaluator_pins(complete[:-1])


def test_changed_repository_protocol_fails_inventory(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    protocol = root / "docs/phase-7a4-benchmark-protocol.json"
    changed = json.loads(protocol.read_text())
    changed["quotas"]["paraphrase"] = 1
    protocol.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="approved benchmark protocol mismatch"):
        bench.required_evaluator_files()


def test_catalog_change_is_in_reviewed_inventory(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    catalog = root / "backend/evaluation/rag_v2/pilot/runbook_catalog.md"
    catalog.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(bench.labeling.PILOT_CATALOG, catalog)
    sources = bench.required_evaluator_files()
    before = bench._evaluator_pins(sources)
    catalog.write_text(catalog.read_text() + "\nchanged reviewer hint\n")
    assert bench._evaluator_pins(sources) != before


@pytest.mark.parametrize("change", ("deleted", "substituted", "external_symlink"))
def test_catalog_cannot_be_missing_substituted_or_symlinked(tmp_path, monkeypatch, change):
    root = _source_tree(tmp_path, monkeypatch)
    catalog = root / bench.REVIEWER_CATALOG
    if change == "deleted":
        catalog.unlink()
    elif change == "substituted":
        catalog.write_text("substituted catalog\n")
        assert bench._evaluator_pins(bench.required_evaluator_files())[
            bench.REVIEWER_CATALOG] != bench.labeling.file_sha256(bench.labeling.PILOT_CATALOG)
        return
    else:
        catalog.unlink()
        outside = tmp_path / "outside.md"
        outside.write_text("external catalog\n")
        catalog.symlink_to(outside)
    with pytest.raises(ValueError, match="evaluator file inventory"):
        bench.required_evaluator_files()


def test_authoritative_runbook_reload_rejects_stale_caller_books(tmp_path, monkeypatch):
    stale = load_corpus()
    original = bench.REPO_ROOT
    root = tmp_path / "source"
    runbooks = root / "backend/knowledge/runbooks"
    shutil.copytree(original / "backend/knowledge/runbooks", runbooks)
    source_doc = root / "docs/AGENT_INSTRUCTIONS.md"
    source_doc.parent.mkdir(parents=True)
    shutil.copyfile(original / "docs/AGENT_INSTRUCTIONS.md", source_doc)
    monkeypatch.setattr(bench, "REPO_ROOT", root)
    assert bench.corpus_pins(bench._checked_books(stale)) == bench.corpus_pins(stale)
    runbook = next(runbooks.glob("*.md"))
    runbook.write_text(runbook.read_text() + "\nChanged guidance.\n")
    with pytest.raises(ValueError, match="authoritative runbook corpus is invalid"):
        bench._checked_books(stale)


def test_short_manifest_and_inventory_errors_do_not_echo_private_data(tmp_path, monkeypatch):
    root = _source_tree(tmp_path, monkeypatch)
    files = _inputs(tmp_path)
    private = tmp_path / "private-question-sentinel.jsonl"
    private.write_text('{"query":"PRIVATE-QUERY-SENTINEL"}\n')
    manifest = tmp_path / "freeze.json"
    manifest.write_text("{}")
    assert bench.verify(manifest, files, [], bench.required_evaluator_files()) == ["manifest integrity receipt is missing"]
    files["questions"] = private
    try:
        bench.verify(manifest, files, [], [root / bench.ONE_SHOT_EVALUATOR])
    except ValueError as error:
        assert "PRIVATE-QUERY-SENTINEL" not in str(error)
        assert str(tmp_path) not in str(error)
    else:
        pytest.fail("short inventory was accepted")
