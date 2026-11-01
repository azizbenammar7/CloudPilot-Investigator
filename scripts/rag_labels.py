#!/usr/bin/env python3
"""Check, freeze and compare the Phase 7A.1 labelling sheet. Runs no retriever, gate, network, LLM or agent call."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.knowledge.corpus import load_corpus  # noqa: E402
from app.knowledge.rag_eval import DATASET  # noqa: E402
from evaluation import labeling  # noqa: E402


def check() -> int:
    rows = labeling.read_sheet(labeling.PILOT_SHEET)
    books = load_corpus()
    problems = labeling.validate_rows(rows, {book.doc_id for book in books},
                                      {book.doc_id for book in books if book.status == "superseded"},
                                      required_labeler=labeling.AI_LABELER)
    regression = json.loads(DATASET.read_text(encoding="utf-8"))["queries"]
    for row in rows:
        closest, overlap = labeling.closest_regression(row["query"], regression)
        if overlap >= labeling.MAX_REGRESSION_OVERLAP:
            problems.append(f"{row['id']}: repeats regression query {closest} (overlap {overlap})")
    manifest = json.loads(labeling.PILOT_MANIFEST.read_text(encoding="utf-8"))
    digest = labeling.query_set_sha256(rows)
    if manifest["query_set_sha256"] != digest:
        problems.append("questions differ from the manifest: run `refresh` if the edit was deliberate")
    print(f"Labelled {labeling.labelled_count(rows)} of {len(rows)}. Question set sha256: {digest}")
    if labeling.PILOT_FREEZE.exists():
        try:
            labeling.assert_frozen(labeling.PILOT_SHEET, labeling.PILOT_FREEZE)
            print(f"Frozen. Labels sha256: {labeling.file_sha256(labeling.PILOT_SHEET)}")
        except ValueError as error:
            problems.append(str(error))
    for problem in problems:
        print(f"FAIL {problem}")
    return 1 if problems else 0


def freeze() -> int:
    if check():
        print("FAIL refusing to freeze an invalid sheet")
        return 1
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = labeling.write_freeze(labeling.PILOT_SHEET, labeling.PILOT_FREEZE, stamp)
    print(f"Froze {record['rows']} rows at {stamp}. Labels sha256: {record['labels_sha256']}")
    return 0


def compare() -> int:
    """Reads the author's answers only after the freeze proves the labels can no longer move toward them."""
    labeling.assert_frozen(labeling.PILOT_SHEET, labeling.PILOT_FREEZE)
    result = labeling.compare_rows(labeling.read_sheet(labeling.PILOT_SHEET), labeling.read_sheet(labeling.PILOT_INTENT))
    labeling.PILOT_COMPARISON.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "disagreements"}, indent=2, sort_keys=True))
    print(f"Disagreements: {len(result['disagreements'])}. Written to {labeling.PILOT_COMPARISON.name}")
    return 0


def refresh() -> int:
    books = load_corpus()
    manifest = labeling.build_manifest(labeling.read_sheet(labeling.PILOT_SHEET), books)
    labeling.PILOT_MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    labeling.PILOT_CATALOG.write_text(labeling.render_catalog(books), encoding="utf-8")
    print(f"Refreshed {labeling.PILOT_MANIFEST.name} and {labeling.PILOT_CATALOG.name}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "freeze", "compare", "refresh"))
    try:
        return {"check": check, "freeze": freeze, "compare": compare, "refresh": refresh}[parser.parse_args().command]()
    except ValueError as error:
        print(f"FAIL {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
