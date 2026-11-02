#!/usr/bin/env python3
"""Build the provisional evaluation set. Prints counts only, because this session must not read the holdout."""
import argparse
import json
import re
import secrets
import shutil
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.knowledge.chunking import chunk_runbook  # noqa: E402
from app.knowledge.corpus import RUNBOOK_DIR, load_corpus  # noqa: E402
from app.knowledge.index import KnowledgeIndex  # noqa: E402
from app.knowledge.rag_eval import DATASET  # noqa: E402
from evaluation import labeling, sealed_eval as sealed  # noqa: E402

PROMPTS = sealed.MANIFEST.parent / "prompts"
# Questions on these topics might be answerable from our runbooks, so they cannot be assumed to be negatives.
TOPICAL = re.compile(r"\b(ssl|tls|certificate|keystore|truststore|x509|out ?of ?memory|oom|heap|memory leak|connection pool"
                     r"|jdbc|deadlock|dns|connection refused|timed? ?out|kubernetes|k8s|docker|pod)\b", re.IGNORECASE)
DEV_FILE = ROOT / "backend" / "evaluation" / "rag_v2" / "dev_v1.jsonl"
LABELERS = {"stage_l1": "claude-code-l1-opus-ai-generated", "stage_l2": "claude-code-l2-sonnet-ai-generated"}
MODELS = {"generator_g1": "claude-sonnet-5-5", "generator_g2": "claude-sonnet-5-5", "labeler_l1": "claude-opus-5-5",
          "labeler_l2": "claude-sonnet-5-5"}


def _ragbench_questions() -> list[dict]:
    """Read-only, in memory. Used only to count near-duplicates against this external source."""
    questions = {}
    for offset in range(0, 1192, 100):
        url = ("https://datasets-server.huggingface.co/rows?dataset=galileo-ai%2Fragbench&config=techqa&split=train"
               f"&offset={offset}&length=100")
        for attempt in range(5):
            try:
                with urllib.request.urlopen(url, timeout=60) as response:
                    rows = json.load(response)["rows"]
                break
            except urllib.error.HTTPError:
                if attempt == 4:
                    raise
                time.sleep(2 + 2 * attempt)
        for row in rows:
            questions.setdefault(row["row"]["id"], row["row"]["question"])
    return [{"id": key, "query": value} for key, value in questions.items()]


def stage_generators(folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "salt.txt").write_text(secrets.token_hex(32), encoding="utf-8")
    shutil.copytree(RUNBOOK_DIR, folder / "stage_g1" / "runbooks")
    titles = [f"- {book.title}" for book in load_corpus() if book.status == "active"]
    (folder / "stage_g2").mkdir()
    (folder / "stage_g2" / "titles.md").write_text("# Runbook titles\n\n" + "\n".join(titles) + "\n", encoding="utf-8")
    print(f"Staged generators: {len(titles)} active titles. Requested per class: {sealed.GENERATOR_REQUESTS}")
    return 0


def _read_candidates(path: Path) -> list[dict]:
    import csv
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def screen(folder: Path) -> int:
    candidates = _read_candidates(folder / "g1.csv") + _read_candidates(folder / "g2.csv")
    pilot = labeling.read_sheet(labeling.PILOT_SHEET)
    seen = json.loads(DATASET.read_text(encoding="utf-8"))["queries"] + pilot + _ragbench_questions()
    reference = "\n".join(book.body for book in load_corpus())
    kept, reasons = sealed.screen(candidates, seen, reference)
    sheet, targets = sealed.build_sheet(kept, (folder / "salt.txt").read_text(encoding="utf-8"))
    (folder / "targets.json").write_text(json.dumps(targets, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for stage in LABELERS:
        target = folder / stage
        shutil.copytree(RUNBOOK_DIR, target / "runbooks")
        shutil.copy(labeling.CURRENT_GUIDE, target / "RAG_LABELING_GUIDE.md")
        shutil.copy(labeling.PILOT_CATALOG, target / "runbook_catalog.md")
        labeling.write_sheet(target / "labels.csv", sheet)
    print(json.dumps({"candidates": len(candidates), "by_target": dict(Counter(item["target_class"] for item in candidates)),
                      "kept": len(kept), "kept_by_target": dict(Counter(item["target_class"] for item in kept)),
                      "rejected_by_reason": dict(reasons), "seen_queries_checked": len(seen)}, indent=2, sort_keys=True))
    return 0


def _pass(folder: Path, stage: str, known: set, withdrawn: set) -> list[dict]:
    rows = labeling.read_sheet(folder / stage / "labels.csv")
    problems = labeling.validate_rows(rows, known, withdrawn, required_labeler=LABELERS[stage])
    if problems or labeling.labelled_count(rows) != len(rows):
        codes = Counter(problem.split(": ", 1)[1].split(" RB-")[0][:40] for problem in problems)
        raise ValueError(f"{stage}: {len(problems)} problems, {len(rows) - labeling.labelled_count(rows)} unlabelled: {dict(codes)}")
    return rows


def resolve(folder: Path) -> int:
    books = load_corpus()
    known, withdrawn = {book.doc_id for book in books}, {book.doc_id for book in books if book.status == "superseded"}
    first, second = _pass(folder, "stage_l1", known, withdrawn), _pass(folder, "stage_l2", known, withdrawn)
    targets = json.loads((folder / "targets.json").read_text(encoding="utf-8"))
    resolved = sealed.resolve(first, second, targets)
    salt = (folder / "salt.txt").read_text(encoding="utf-8")
    holdout, dev = sealed.split(resolved, sealed.HOLDOUT_QUOTAS, sealed.DEV_QUOTAS, salt)
    sealed.write_rows(folder / "holdout.jsonl", holdout)
    sealed.write_rows(DEV_FILE, dev)
    report = {"consistency": sealed.consistency(first, second), "holdout": sealed.summary(resolved, holdout),
              "dev": sealed.summary(resolved, dev),
              "unused_by_target_and_status": {f"{key[0]}/{key[1]}": value for key, value in sorted(Counter(
                  (row["query_class"], row["status"]) for row in resolved if row["status"] in sealed._UNUSED).items())}}
    (folder / "resolve_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def cross_domain(folder: Path) -> int:
    held = set(json.loads((ROOT / "backend/evaluation/external/manifest.json").read_text(encoding="utf-8"))["review_flags"]["ragbench_held_for_review"])
    clean = [item["id"] for item in _ragbench_questions() if item["id"] not in held and not TOPICAL.search(item["query"])]
    split = sealed.split_ids(clean, (folder / "salt.txt").read_text(encoding="utf-8"))
    sealed.CROSS_DOMAIN_SPLIT.write_text(json.dumps(split, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Cross-domain ids: {len(split['dev'])} dev, {len(split['holdout'])} holdout")
    return 0


def freeze(folder: Path) -> int:
    books = load_corpus()
    index = KnowledgeIndex(chunk for book in books for chunk in chunk_runbook(book))
    pins = {"models": MODELS, "labelers": LABELERS, "guide_version": labeling.CURRENT_GUIDE_VERSION,
            "guide_sha256": labeling.file_sha256(labeling.CURRENT_GUIDE), "corpus_fingerprint": index.fingerprint,
            "regression_queries_sha256": labeling.file_sha256(DATASET),
            "pilot_labels_sha256": labeling.file_sha256(labeling.PILOT_SHEET),
            "external_manifest_sha256": labeling.file_sha256(ROOT / "backend/evaluation/external/manifest.json"),
            "labels_l1_sha256": labeling.file_sha256(folder / "stage_l1" / "labels.csv"),
            "labels_l2_sha256": labeling.file_sha256(folder / "stage_l2" / "labels.csv"),
            "targets_sha256": labeling.file_sha256(folder / "targets.json"),
            "adoption_rules_sha256": labeling.file_sha256(sealed.ADOPTION_RULES),
            "cross_domain_split_sha256": labeling.file_sha256(sealed.CROSS_DOMAIN_SPLIT),
            "salt_sha256": labeling.file_sha256(folder / "salt.txt"),
            "prompts_sha256": {path.name: labeling.file_sha256(path) for path in sorted(PROMPTS.glob("*.md"))}}
    counts = json.loads((folder / "resolve_report.json").read_text(encoding="utf-8"))
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest = sealed.build_manifest(folder / "holdout.jsonl", DEV_FILE, counts, pins, stamp)
    sealed.write_manifest(sealed.MANIFEST, manifest)
    print(f"Frozen {stamp}. Holdout sha256 {manifest['sealed_sha256']}. Dev sha256 {manifest['dev_sha256']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("stage-generators", "screen", "resolve", "cross-domain", "freeze"))
    parser.add_argument("--dir", type=Path, required=True)
    args = parser.parse_args()
    commands = {"stage-generators": stage_generators, "screen": screen, "resolve": resolve, "cross-domain": cross_domain, "freeze": freeze}
    try:
        return commands[args.command](args.dir)
    except ValueError as error:
        print(f"FAIL {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
