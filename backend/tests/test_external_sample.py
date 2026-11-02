"""The Stage 1 external sample: exact files, verified bytes, and no path into the engine."""
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from app.knowledge.corpus import RUNBOOK_DIR, load_corpus
from evaluation import external_sample as sample

BACKEND = Path(__file__).resolve().parents[1]


def entry(content=b"data", **overrides):
    base = {"source": "kubernetes-docs", "role": "retrieval_document", "path": "content/en/docs/a.md",
            "stored_as": "kubernetes-docs/rev/docs/a.md", "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(), "upstream_hash_kind": "git-blob-sha1",
            "upstream_hash": sample.git_blob_sha1(content)}
    return base | overrides


def test_git_blob_hash_matches_git():
    assert sample.git_blob_sha1(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


@pytest.mark.parametrize("path", ["../etc/passwd.md", "/etc/passwd.md", "a/../../b.md", "a\\b.md", "", "a//b.md"])
def test_unsafe_paths_are_refused(path):
    with pytest.raises(ValueError, match="path"):
        sample.safe_relative(path)


@pytest.mark.parametrize("path", ["fetch.sh", "eval.py", "policy.rego", "script", "a.md.sh"])
def test_executable_and_unknown_files_are_refused(path):
    with pytest.raises(ValueError, match="type"):
        sample.safe_relative(path)


@pytest.mark.parametrize("path", ["a.md", "b/c.json", "d.tsv", "e.yaml", "f/g.parquet"])
def test_reviewed_file_types_are_accepted(path):
    assert sample.safe_relative(path) == path


def test_ground_truth_and_inputs_never_share_a_tree():
    source_path = "snapshots/sre/v/Scenario-1"
    truth = sample.stored_path("itbench-lite", "rev", f"{source_path}/ground_truth.yaml")
    alert = sample.stored_path("itbench-lite", "rev", f"{source_path}/alerts/alerts_at_x.json")
    events = sample.stored_path("itbench-lite", "rev", f"{source_path}/k8s_events_raw.tsv")
    assert truth == "itbench-lite/rev/ground_truth/Scenario-1/ground_truth.yaml"
    assert alert == "itbench-lite/rev/inputs/Scenario-1/alerts/alerts_at_x.json"
    assert events == "itbench-lite/rev/inputs/Scenario-1/k8s_events_raw.tsv"


def test_roles_follow_the_file_not_the_caller():
    assert sample.role_for("kubernetes-docs", "content/en/docs/a.md") == "retrieval_document"
    assert sample.role_for("itbench-lite", "x/Scenario-1/ground_truth.yaml") == "ground_truth"
    assert sample.role_for("itbench-lite", "x/Scenario-1/alerts/a.json") == "incident_input"
    assert sample.role_for("itbench-lite", "x/Scenario-1/k8s_events_raw.tsv") == "incident_input"
    assert sample.role_for("ragbench", "techqa/train-00000-of-00001.parquet") == "question_source"


def test_an_itbench_file_outside_the_reviewed_kinds_is_refused():
    with pytest.raises(ValueError, match="reviewed"):
        sample.role_for("itbench-lite", "x/Scenario-1/otel_logs_raw.tsv")


def test_a_plan_must_match_the_approved_size_and_count_exactly():
    plan = [entry(), entry(b"more", path="b.md", stored_as="b.md")]
    sample.assert_plan(plan, expected_files=2, expected_bytes=8)
    with pytest.raises(ValueError, match="bytes"):
        sample.assert_plan(plan, expected_files=2, expected_bytes=7)
    with pytest.raises(ValueError, match="files"):
        sample.assert_plan(plan, expected_files=3, expected_bytes=8)


def test_a_plan_cannot_repeat_a_file():
    plan = [entry(), entry()]
    with pytest.raises(ValueError, match="repeat"):
        sample.assert_plan(plan, expected_files=2, expected_bytes=8)


def test_bytes_failing_the_upstream_hash_are_never_written(tmp_path):
    item = entry(b"good")
    with pytest.raises(ValueError, match="upstream"):
        sample.store(tmp_path, item, b"evil")
    assert not list(tmp_path.rglob("*.md"))


def test_bytes_of_the_wrong_size_are_never_written(tmp_path):
    with pytest.raises(ValueError, match="size"):
        sample.store(tmp_path, entry(b"good"), b"longer")
    assert not list(tmp_path.rglob("*.md"))


def test_lfs_files_verify_against_their_sha256(tmp_path):
    content = b"parquet"
    item = entry(content, upstream_hash_kind="lfs-sha256", upstream_hash=hashlib.sha256(content).hexdigest())
    sample.store(tmp_path, item, content)
    assert (tmp_path / item["stored_as"]).read_bytes() == content


def stored(tmp_path, content=b"data"):
    item = entry(content)
    sample.store(tmp_path, item, content)
    return item


def test_verify_passes_on_the_exact_files(tmp_path):
    assert sample.verify_files([stored(tmp_path)], tmp_path) == []


def test_verify_reports_a_missing_file(tmp_path):
    assert any("missing" in item for item in sample.verify_files([entry()], tmp_path))


def test_verify_reports_changed_content_of_the_same_size(tmp_path):
    item = stored(tmp_path)
    (tmp_path / item["stored_as"]).write_bytes(b"DATA")
    assert any("sha256" in item for item in sample.verify_files([item], tmp_path))


def test_verify_reports_a_truncated_file(tmp_path):
    item = stored(tmp_path)
    (tmp_path / item["stored_as"]).write_bytes(b"da")
    assert any("size" in problem for problem in sample.verify_files([item], tmp_path))


def test_verify_reports_a_file_no_manifest_entry_covers(tmp_path):
    item = stored(tmp_path)
    (tmp_path / "kubernetes-docs" / "rev" / "extra.md").write_bytes(b"x")
    assert any("unlisted" in problem for problem in sample.verify_files([item], tmp_path))


def test_verify_ignores_the_manifest_itself(tmp_path):
    item = stored(tmp_path)
    (tmp_path / "manifest.json").write_text("{}", encoding="utf-8")
    assert sample.verify_files([item], tmp_path) == []


# The checked-in manifest.

def manifest():
    return json.loads(sample.MANIFEST.read_text(encoding="utf-8"))


def test_manifest_matches_the_approved_totals():
    data = manifest()
    assert data["file_count"] == len(data["files"]) == sample.EXPECTED_FILES == 259
    assert data["total_bytes"] == sum(item["size"] for item in data["files"]) == sample.EXPECTED_BYTES == 30_276_098


def test_manifest_holds_only_the_three_approved_sources():
    data = manifest()
    assert set(data["sources"]) == {"kubernetes-docs", "itbench-lite", "ragbench"}
    assert {item["source"] for item in data["files"]} == set(data["sources"])


def test_each_source_records_a_pinned_revision_and_its_license():
    for source in manifest()["sources"].values():
        assert len(source["revision"]) == 40 and int(source["revision"], 16)
        assert source["license"] and source["attribution"] and source["repository"]


def test_every_entry_has_a_well_formed_hash_and_a_safe_reviewed_path():
    for item in manifest()["files"]:
        assert len(item["sha256"]) == 64 and int(item["sha256"], 16) >= 0
        sample.safe_relative(item["path"])
        assert item["stored_as"] == sample.stored_path(item["source"], manifest_revision(item), item["path"])
        assert item["role"] == sample.role_for(item["source"], item["path"])


def manifest_revision(item):
    return manifest()["sources"][item["source"]]["revision"]


def test_role_counts_match_the_reviewed_plan():
    roles = [item["role"] for item in manifest()["files"]]
    assert {role: roles.count(role) for role in set(roles)} == {"retrieval_document": 15, "incident_input": 240,
                                                                 "ground_truth": 3, "question_source": 1}


def test_ground_truth_is_stored_apart_from_incident_inputs():
    for item in manifest()["files"]:
        if item["role"] == "ground_truth":
            assert "/ground_truth/" in item["stored_as"] and "/inputs/" not in item["stored_as"]
        if item["role"] == "incident_input":
            assert "/inputs/" in item["stored_as"] and "ground_truth" not in item["stored_as"]


def test_itbench_files_come_only_from_the_sre_snapshot():
    # FinOps also numbers a Scenario-15, and summing by that name once inflated the approved size by 128 bytes.
    paths = [item["path"] for item in manifest()["files"] if item["source"] == "itbench-lite"]
    assert all(path.startswith(sample.ITBENCH_ROOT + "/") for path in paths)


def test_every_downloaded_scenario_is_development_only():
    scenarios = manifest()["itbench_scenarios"]
    assert set(scenarios) == set(sample.ITBENCH_SCENARIOS)
    assert all(item["split"] == "development_only" for item in scenarios.values())


def test_ragbench_annotations_stay_marked_as_model_generated():
    source = manifest()["sources"]["ragbench"]
    assert source["annotation_source"] == "model-generated"
    assert source["independent_human_ground_truth"] is False
    assert source["allowed_columns"] == ["id", "question"]


def test_questionable_records_travel_with_the_data():
    flags = manifest()["review_flags"]
    assert flags["ragbench_held_for_review"] == list(sample.RAGBENCH_HELD_FOR_REVIEW)
    assert len(sample.RAGBENCH_HELD_FOR_REVIEW) == 14
    assert "836 of 1712" in flags["itbench_events_leak_faults"]


def test_no_downloaded_script_or_notebook_is_listed():
    assert not [item["path"] for item in manifest()["files"]
                if Path(item["path"]).suffix not in sample.ALLOWED_SUFFIXES]


# Isolation from the engine.

def git(*args):
    return subprocess.run(["git", *args], cwd=BACKEND, capture_output=True, text=True)


def test_raw_data_is_ignored_and_the_manifest_is_not():
    assert git("check-ignore", "-q", "evaluation/external/ragbench/x/train.parquet").returncode == 0
    assert git("check-ignore", "-q", "evaluation/external/itbench-lite/x/ground_truth/s/ground_truth.yaml").returncode == 0
    assert git("check-ignore", "-q", "evaluation/external/manifest.json").returncode == 1


def test_no_runtime_module_refers_to_external_data():
    for path in (BACKEND / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "evaluation/external" not in text and "external_sample" not in text, path


def test_external_data_is_outside_the_runbook_corpus():
    assert sample.EXTERNAL_DIR.resolve() not in RUNBOOK_DIR.resolve().parents
    assert RUNBOOK_DIR.resolve() not in sample.EXTERNAL_DIR.resolve().parents
    assert len(load_corpus()) == 20
    assert all(book.synthetic for book in load_corpus())


def test_a_download_is_read_only_up_to_its_listed_size(monkeypatch, tmp_path):
    asked = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, limit=-1):
            asked.append(limit)
            return b"x" * 11

    item = {"source": "kubernetes-docs", "path": "a.md", "size": 10, "stored_as": "k/a.md", "upstream_hash": "0" * 40,
            "upstream_hash_kind": "git-blob-sha1", "revision": "r", "repository": "x/y", "role": "retrieval_document"}
    monkeypatch.setattr(sample, "_open", lambda url: Response())
    monkeypatch.setattr(sample, "_url", lambda item: "https://example.invalid")
    with pytest.raises(ValueError):
        sample.fetch([item], tmp_path)
    assert asked == [11]
