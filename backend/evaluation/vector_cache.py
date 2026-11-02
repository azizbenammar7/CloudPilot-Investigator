"""Cached chunk vectors: a JSON header line, then raw little-endian float32. Never pickle.

The key covers the model and the exact text it read for every chunk, title and tags included, so changed text or a
changed model can never reuse stale vectors. Any mismatch refuses the file, and vectors_for then rebuilds it.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import struct
import tempfile
from pathlib import Path
from typing import Mapping, Sequence

from app.knowledge.chunking import Chunk
from app.knowledge.index import KnowledgeIndex
from app.knowledge.retrievers import EmbeddingProvider

CACHE_DIR = Path(__file__).resolve().parent / "vector_cache"
_FORMAT = "cloudpilot-vectors-v2"


def cache_key(identity: Mapping[str, str], chunks: Sequence[Chunk]) -> str:
    material = {"format": _FORMAT, "identity": dict(identity),
                "chunks": [[chunk.citation, chunk.content_sha256, hashlib.sha256(chunk.index_text.encode()).hexdigest()]
                           for chunk in chunks]}
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def write(path: Path, key: str, vectors: Sequence[Sequence[float]], dimension: int) -> None:
    if any(len(vector) != dimension for vector in vectors):
        raise ValueError("vector has the wrong dimension")
    if not all(math.isfinite(value) for vector in vectors for value in vector):
        raise ValueError("vector is not finite")
    body = b"".join(struct.pack(f"<{dimension}f", *vector) for vector in vectors)
    header = {"format": _FORMAT, "key": key, "dimension": dimension, "count": len(vectors),
              "body_sha256": hashlib.sha256(body).hexdigest()}
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the target and moved into place, so a crash can never leave half a cache under the real name.
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(json.dumps(header, sort_keys=True).encode() + b"\n" + body)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def read(path: Path, key: str, dimension: int, count: int) -> tuple[tuple[float, ...], ...]:
    line, separator, body = path.read_bytes().partition(b"\n")
    try:
        header = json.loads(line)
    except ValueError as error:
        raise ValueError("cache header is unreadable") from error
    expected = {"format": _FORMAT, "key": key, "dimension": dimension, "count": count}
    if not separator or not isinstance(header, dict) or any(header.get(name) != value for name, value in expected.items()):
        raise ValueError("cache header does not match")
    if hashlib.sha256(body).hexdigest() != header.get("body_sha256") or len(body) != dimension * count * 4:
        raise ValueError("cache body does not match")
    return tuple(struct.iter_unpack(f"<{dimension}f", body))


def vectors_for(index: KnowledgeIndex, provider: EmbeddingProvider, directory: Path = CACHE_DIR) -> tuple[tuple[float, ...], ...]:
    key = cache_key(provider.identity, index.chunks)
    path = directory / f"{key}.vec"
    try:
        return read(path, key, provider.dimension, len(index.chunks))
    except (OSError, ValueError):
        pass
    vectors = provider.encode_documents([chunk.index_text for chunk in index.chunks])
    if len(vectors) != len(index.chunks):
        raise ValueError("vector count does not match the index")
    write(path, key, vectors, provider.dimension)
    return read(path, key, provider.dimension, len(index.chunks))
