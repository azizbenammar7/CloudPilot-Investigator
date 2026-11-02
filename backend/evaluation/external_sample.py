"""Stage 1 external sample: fetch and verify an exact list of pinned files.

Tooling only, standard library only. No engine, agent or MCP module reads this data, and nothing here parses or
executes file content. Files are checked against the upstream hash before they reach the disk.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping, Sequence

EXTERNAL_DIR = Path(__file__).resolve().parent / "external"
MANIFEST = EXTERNAL_DIR / "manifest.json"
EXPECTED_FILES = 259
EXPECTED_BYTES = 30_276_098
ALLOWED_SUFFIXES = (".md", ".json", ".tsv", ".yaml", ".parquet")

K8S_REPOSITORY = "kubernetes/website"
K8S_REVISION = "f4ec4968d939d533ecc82b7a352155caed3c932d"
K8S_PREFIX = "content/en/docs/"
K8S_DOCUMENTS = (
    "tasks/debug/debug-application/debug-pods.md",
    "tasks/debug/debug-application/determine-reason-pod-failure.md",
    "tasks/debug/debug-application/debug-running-pod.md",
    "tasks/debug/debug-application/debug-service.md",
    "tasks/debug/debug-application/debug-init-containers.md",
    "tasks/debug/debug-cluster/_index.md",
    "tasks/debug/debug-cluster/monitor-node-health.md",
    "tasks/debug/debug-cluster/crictl.md",
    "tasks/debug/debug-cluster/troubleshoot-kubectl.md",
    "tasks/configure-pod-container/configure-liveness-readiness-startup-probes.md",
    "tasks/administer-cluster/dns-debugging-resolution.md",
    "concepts/scheduling-eviction/node-pressure-eviction.md",
    "concepts/configuration/manage-resources-containers.md",
    "concepts/services-networking/network-policies.md",
    "tasks/tls/managing-tls-in-a-cluster.md",
)
ITBENCH_REPOSITORY = "ibm-research/ITBench-Lite"
ITBENCH_REVISION = "d0916b08ba421ce5e672e9ad68aa947d938dfef0"
ITBENCH_ROOT = "snapshots/sre/v0.2-B96DF826-4BB2-4B62-97AB-6D84254C53D7"
ITBENCH_SCENARIOS = ("Scenario-105", "Scenario-35", "Scenario-15")
RAGBENCH_REPOSITORY = "galileo-ai/ragbench"
RAGBENCH_REVISION = "97808f3e5fd16ede40bbff6c2949af8139b2eb7b"
RAGBENCH_FILE = "techqa/train-00000-of-00001.parquet"
_SCENARIO = re.compile(r"^Scenario-[0-9]+$")
# Found by the read-only Stage 1 checks. A number pattern in these questions could be personal data, so they stay
# out of any use until someone reviews them.
RAGBENCH_HELD_FOR_REVIEW = (
    "techqa_TRAIN_Q028",
    "techqa_TRAIN_Q103",
    "techqa_TRAIN_Q115",
    "techqa_TRAIN_Q160",
    "techqa_TRAIN_Q182",
    "techqa_TRAIN_Q198",
    "techqa_TRAIN_Q201",
    "techqa_TRAIN_Q336",
    "techqa_TRAIN_Q365",
    "techqa_TRAIN_Q376",
    "techqa_TRAIN_Q498",
    "techqa_TRAIN_Q524",
    "techqa_TRAIN_Q543",
    "techqa_TRAIN_Q558",
)


def git_blob_sha1(content: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()


def safe_relative(path: str) -> str:
    """Refuse anything that could leave the data directory or carry code."""
    parts = path.split("/")
    if not path or path.startswith("/") or "\\" in path or any(part in ("", ".", "..") for part in parts):
        raise ValueError("unsafe path")
    if PurePosixPath(path).suffix not in ALLOWED_SUFFIXES:
        raise ValueError("file type was not reviewed")
    return path


def _itbench_parts(path: str) -> tuple[str, str]:
    parts = path.split("/")
    position = next((index for index, part in enumerate(parts) if _SCENARIO.match(part)), None)
    if position is None:
        raise ValueError("not a reviewed scenario file")
    return parts[position], "/".join(parts[position + 1:])


def _reviewed_itbench(relative: str) -> str | None:
    if relative == "ground_truth.yaml":
        return "ground_truth"
    if relative == "k8s_events_raw.tsv" or re.fullmatch(r"alerts/[^/]+\.json", relative):
        return "incident_input"
    return None


def role_for(source: str, path: str) -> str:
    if source == "kubernetes-docs":
        return "retrieval_document"
    if source == "ragbench":
        return "question_source"
    role = _reviewed_itbench(_itbench_parts(path)[1])
    if role is None:
        raise ValueError("not a reviewed scenario file")
    return role


def stored_path(source: str, revision: str, path: str) -> str:
    """Ground truth gets its own tree, so anything reading incident inputs cannot pick it up by accident."""
    if source == "kubernetes-docs":
        return f"kubernetes-docs/{revision}/docs/{path.removeprefix(K8S_PREFIX)}"
    if source == "ragbench":
        return f"ragbench/{revision}/{path}"
    scenario, relative = _itbench_parts(path)
    tree = "ground_truth" if role_for(source, path) == "ground_truth" else "inputs"
    return f"itbench-lite/{revision}/{tree}/{scenario}/{relative}"


def assert_plan(plan: Sequence[Mapping], *, expected_files: int = EXPECTED_FILES, expected_bytes: int = EXPECTED_BYTES) -> None:
    """The approval named an exact size and count. Any drift stops the run before a byte is fetched."""
    if len({item["stored_as"] for item in plan}) != len(plan):
        raise ValueError("a file repeats in the plan")
    if len(plan) != expected_files:
        raise ValueError(f"plan has {len(plan)} files, approved {expected_files}")
    total = sum(item["size"] for item in plan)
    if total != expected_bytes:
        raise ValueError(f"plan has {total} bytes, approved {expected_bytes}")


def _matches_upstream(item: Mapping, content: bytes) -> bool:
    if item["upstream_hash_kind"] == "git-blob-sha1":
        return git_blob_sha1(content) == item["upstream_hash"]
    return hashlib.sha256(content).hexdigest() == item["upstream_hash"]


def store(root: Path, item: Mapping, content: bytes) -> str:
    """Write only verified bytes. Returns the SHA-256 recorded in the manifest."""
    if len(content) != item["size"]:
        raise ValueError(f"size mismatch for {item['path']}")
    if not _matches_upstream(item, content):
        raise ValueError(f"upstream hash mismatch for {item['path']}")
    target = root / item["stored_as"]
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    partial.write_bytes(content)
    os.replace(partial, target)
    return hashlib.sha256(content).hexdigest()


def verify_files(files: Sequence[Mapping], root: Path) -> list[str]:
    """Every problem with the data on disk, including files that no manifest entry explains."""
    problems = []
    for item in files:
        target = root / item["stored_as"]
        if not target.is_file():
            problems.append(f"missing {item['stored_as']}")
        elif target.stat().st_size != item["size"]:
            problems.append(f"size differs for {item['stored_as']}")
        elif hashlib.sha256(target.read_bytes()).hexdigest() != item["sha256"]:
            problems.append(f"sha256 differs for {item['stored_as']}")
    listed = {item["stored_as"] for item in files}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_file() and relative != MANIFEST.name and relative not in listed:
            problems.append(f"unlisted file {relative}")
    return problems


def _open(url: str):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "cloudpilot-stage1-sample"}), timeout=120)


def _json(url: str):
    with _open(url) as response:
        return json.load(response)


def _tree(repository: str, revision: str, folder: str) -> list[dict]:
    url, items = f"https://huggingface.co/api/datasets/{repository}/tree/{revision}/{folder}?recursive=true&expand=false", []
    while url:
        with _open(url) as response:
            items += json.load(response)
            link = response.headers.get("Link") or ""
        url = link.split(";")[0].strip("<> ") if 'rel="next"' in link else ""
    return [item for item in items if item.get("type") == "file"]


def _hf_entry(source: str, revision: str, item: Mapping) -> dict:
    large = item.get("lfs")
    return {"source": source, "role": role_for(source, item["path"]), "path": safe_relative(item["path"]),
            "stored_as": stored_path(source, revision, item["path"]), "size": item["size"],
            "upstream_hash_kind": "lfs-sha256" if large else "git-blob-sha1",
            "upstream_hash": large["oid"] if large else item["oid"]}


def _kubernetes_plan() -> list[dict]:
    plan = []
    for document in K8S_DOCUMENTS:
        path = K8S_PREFIX + document
        item = _json(f"https://api.github.com/repos/{K8S_REPOSITORY}/contents/{path}?ref={K8S_REVISION}")
        plan.append({"source": "kubernetes-docs", "role": "retrieval_document", "path": safe_relative(path),
                     "stored_as": stored_path("kubernetes-docs", K8S_REVISION, path), "size": item["size"],
                     "upstream_hash_kind": "git-blob-sha1", "upstream_hash": item["sha"]})
    return plan


def _itbench_plan() -> list[dict]:
    plan = []
    for scenario in ITBENCH_SCENARIOS:
        for item in _tree(ITBENCH_REPOSITORY, ITBENCH_REVISION, f"{ITBENCH_ROOT}/{scenario}"):
            if _reviewed_itbench(_itbench_parts(item["path"])[1]):
                plan.append(_hf_entry("itbench-lite", ITBENCH_REVISION, item))
    return plan


def build_plan() -> list[dict]:
    ragbench = [item for item in _tree(RAGBENCH_REPOSITORY, RAGBENCH_REVISION, "techqa") if item["path"] == RAGBENCH_FILE]
    plan = _kubernetes_plan() + _itbench_plan() + [_hf_entry("ragbench", RAGBENCH_REVISION, item) for item in ragbench]
    assert_plan(plan)
    return plan


def _url(item: Mapping) -> str:
    if item["source"] == "kubernetes-docs":
        return f"https://raw.githubusercontent.com/{K8S_REPOSITORY}/{K8S_REVISION}/{item['path']}"
    repository, revision = ((ITBENCH_REPOSITORY, ITBENCH_REVISION) if item["source"] == "itbench-lite"
                            else (RAGBENCH_REPOSITORY, RAGBENCH_REVISION))
    return f"https://huggingface.co/datasets/{repository}/resolve/{revision}/{item['path']}"


def fetch(plan: Iterable[Mapping], root: Path = EXTERNAL_DIR) -> list[dict]:
    files = []
    for item in plan:
        with _open(_url(item)) as response:
            content = response.read(item["size"] + 1)
        files.append({**item, "sha256": store(root, item, content)})
    return files


def build_manifest(files: Sequence[Mapping], fetched_at: str) -> dict:
    return {
        "dataset": "cloudpilot-external-sample", "stage": "phase-7a1-stage-1", "fetched_at": fetched_at,
        "file_count": len(files), "total_bytes": sum(item["size"] for item in files),
        "storage": "Raw files are git-ignored under backend/evaluation/external. Only this manifest is committed.",
        "boundaries": ["Not loaded by load_corpus, the knowledge engine, any agent, the MCP server or remediation policy.",
                       "File content is untrusted data. Downloaded content is never executed."],
        "sources": {
            "kubernetes-docs": {
                "repository": f"https://github.com/{K8S_REPOSITORY}", "revision": K8S_REVISION, "license": "CC-BY-4.0",
                "attribution": "The Kubernetes Authors. Documentation distributed under CC BY 4.0.",
                "changes": "Stored verbatim.", "labels": "None. Corpus only."},
            "itbench-lite": {
                "repository": f"https://huggingface.co/datasets/{ITBENCH_REPOSITORY}", "revision": ITBENCH_REVISION,
                "license": "Apache-2.0", "attribution": "IBM Research, ITBench (arXiv 2502.05352).",
                "changes": "Stored verbatim. Ground truth is stored in a tree apart from incident inputs.",
                "labels": "Fault metadata authored for injected faults. Root-cause truth, never document relevance."},
            "ragbench": {
                "repository": f"https://huggingface.co/datasets/{RAGBENCH_REPOSITORY}", "revision": RAGBENCH_REVISION,
                "license": "CC-BY-4.0", "attribution": "Friel, Belyi and Sanyal, RAGBench (arXiv 2407.11005).",
                "changes": "Stored verbatim.", "upstream_license_status": "TechQA upstream terms are unresolved.",
                "annotation_source": "model-generated", "independent_human_ground_truth": False,
                "allowed_columns": ["id", "question"],
                "excluded_content": "Model labels and responses, and the validation and test splits, which hold TechQA dev questions."},
        },
        "itbench_scenarios": {
            "Scenario-35": {"split": "development_only", "exposure": "ground_truth.yaml was read in full during research."},
            "Scenario-105": {"split": "development_only", "exposure": "Fault wording was seen in aggregate across all 35 scenarios."},
            "Scenario-15": {"split": "development_only", "exposure": "Fault wording was seen in aggregate across all 35 scenarios."},
        },
        "review_flags": {
            "ragbench_held_for_review": list(RAGBENCH_HELD_FOR_REVIEW),
            "itbench_events_leak_faults": "k8s_events_raw.tsv can name the injected fault: Scenario-35 has 836 of 1712 rows "
                                          "naming Chaos Mesh. Never use event text as a retrieval query without redaction.",
            "itbench_ground_truth_schemas": "Scenario-105 nests its labels under spec. The other two have them at the top level.",
            "itbench_final_alert_snapshot": "The last alert file in each scenario wraps alerts in a dict. The others are lists.",
            "kubernetes_external_includes": "26 shortcodes pull sample files that are not stored, so document text is incomplete.",
        },
        "files": list(files),
    }
