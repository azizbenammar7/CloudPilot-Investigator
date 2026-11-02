"""Fetch and verify the pinned embedding model. Standard library only, and offline evaluation only.

No weights in a pickle format are listed, so none can arrive. Bytes are checked before they reach the disk, and the
whole directory is checked again on every load, including for files nobody pinned.
"""
from __future__ import annotations

import hashlib
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

from .external_sample import git_blob_sha1

REPOSITORY = "BAAI/bge-small-en-v1.5"
REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
MODEL_DIR = Path(__file__).resolve().parent / "models" / "bge-small-en-v1.5" / REVISION
EXPECTED_BYTES = 133_805_871
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
MAX_TOKENS = 512
DIMENSION = 384


@dataclass(frozen=True)
class ModelFile:
    path: str
    size: int
    sha256: str = ""
    git_blob: str = ""


MODEL_FILES = (
    ModelFile("onnx/model.onnx", 133_093_490, sha256="828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35"),
    ModelFile("tokenizer.json", 711_396, git_blob="688882a79f44442ddc1f60d70334a7ff5df0fb47"),
    ModelFile("config.json", 743, git_blob="3992bf890728a92476c700e6e657fd696eb94160"),
    ModelFile("1_Pooling/config.json", 190, git_blob="1da070f0993788c8851a652170ff013aa54dd519"),
    ModelFile("sentence_bert_config.json", 52, git_blob="ea85692bff64b0d1917833c31ddbca8ab10f5455"),
)


def file_url(item: ModelFile) -> str:
    return f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{item.path}"


def _download(path: str) -> bytes:
    item = next(entry for entry in MODEL_FILES if entry.path == path)
    with urllib.request.urlopen(file_url(item), timeout=300) as response:
        return response.read(item.size + 1)


def _matches(item: ModelFile, content: bytes) -> bool:
    if len(content) != item.size:
        return False
    if item.sha256:
        return hashlib.sha256(content).hexdigest() == item.sha256
    return git_blob_sha1(content) == item.git_blob


def fetch(target: Path = MODEL_DIR, files: Sequence[ModelFile] = MODEL_FILES,
          read: Callable[[str], bytes] = _download) -> Mapping[str, str]:
    for item in files:
        path = target / item.path
        if path.is_file() and _matches(item, path.read_bytes()):
            continue
        content = read(item.path)
        if not _matches(item, content):
            raise ValueError(f"{item.path} failed its pinned hash")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return verify(target, files)


def verify(target: Path = MODEL_DIR, files: Sequence[ModelFile] = MODEL_FILES) -> Mapping[str, str]:
    """SHA-256 of every pinned file. Anything missing, changed or unpinned refuses the whole directory."""
    pinned = {item.path for item in files}
    present = {path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()} if target.is_dir() else set()
    if present - pinned:
        raise ValueError(f"unpinned file: {sorted(present - pinned)[0]}")
    digests = {}
    for item in files:
        if item.path not in present:
            raise ValueError(f"{item.path} is missing")
        content = (target / item.path).read_bytes()
        if not _matches(item, content):
            raise ValueError(f"{item.path} failed its pinned hash")
        digests[item.path] = hashlib.sha256(content).hexdigest()
    return digests
