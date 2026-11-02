"""The vector cache: never pickle, and any mismatch means the stored vectors are not used."""
import json
import math
from dataclasses import dataclass

import pytest

from evaluation import vector_cache as cache

IDENTITY = {"revision": "r", "onnx_sha256": "o", "tokenizer_sha256": "t", "query_prefix": "q", "pooling": "cls"}
VECTORS = ((1.0, 0.0), (0.0, 1.0), (0.6, 0.8))


@dataclass(frozen=True)
class Chunk:
    citation: str
    content_sha256: str
    index_text: str = "text"


class Index:
    chunks = (Chunk("a", "1"), Chunk("b", "2"), Chunk("c", "3"))


class Provider:
    identity, dimension = IDENTITY, 2

    def __init__(self):
        self.calls = 0

    def encode_documents(self, texts):
        self.calls += 1
        return VECTORS[:len(texts)]


def key():
    return cache.cache_key(IDENTITY, Index.chunks)


def stored(tmp_path):
    path = tmp_path / "v.vec"
    cache.write(path, key(), VECTORS, 2)
    return path


def test_vectors_survive_a_round_trip(tmp_path):
    loaded = cache.read(stored(tmp_path), key(), 2, 3)
    assert [pytest.approx(item, abs=1e-6) for item in loaded] == list(VECTORS)


def test_the_header_is_json_and_the_body_is_raw_float32(tmp_path):
    header, body = stored(tmp_path).read_bytes().split(b"\n", 1)
    assert json.loads(header)["count"] == 3 and len(body) == 3 * 2 * 4


@pytest.mark.parametrize("field", sorted(IDENTITY))
def test_every_identity_field_changes_the_key(field):
    assert cache.cache_key(IDENTITY | {field: "other"}, Index.chunks) != key()


def test_chunk_content_order_and_citation_change_the_key():
    first, second, third = Index.chunks
    assert cache.cache_key(IDENTITY, (Chunk("a", "9"), second, third)) != key()
    assert cache.cache_key(IDENTITY, (second, first, third)) != key()
    assert cache.cache_key(IDENTITY, (Chunk("z", "1"), second, third)) != key()


@pytest.mark.parametrize("arguments", [("other", 2, 3), (key(), 3, 3), (key(), 2, 2)], ids=["key", "dimension", "count"])
def test_a_mismatch_refuses_the_load(tmp_path, arguments):
    with pytest.raises(ValueError):
        cache.read(stored(tmp_path), *arguments)


def test_a_changed_body_refuses_the_load(tmp_path):
    path = stored(tmp_path)
    content = bytearray(path.read_bytes())
    content[-1] ^= 1
    path.write_bytes(content)
    with pytest.raises(ValueError, match="body"):
        cache.read(path, key(), 2, 3)


def test_a_truncated_file_refuses_the_load(tmp_path):
    path = stored(tmp_path)
    path.write_bytes(path.read_bytes()[:-4])
    with pytest.raises(ValueError):
        cache.read(path, key(), 2, 3)


def test_a_file_that_is_not_a_cache_refuses_the_load(tmp_path):
    path = tmp_path / "v.vec"
    path.write_bytes(b"\x80\x04not json")
    with pytest.raises(ValueError):
        cache.read(path, key(), 2, 3)


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_a_non_finite_vector_is_never_stored(tmp_path, bad):
    with pytest.raises(ValueError, match="finite"):
        cache.write(tmp_path / "v.vec", key(), ((bad, 0.0),), 2)


def test_a_cold_cache_encodes_and_a_warm_cache_does_not(tmp_path):
    provider = Provider()
    first = cache.vectors_for(Index, provider, tmp_path)
    second = cache.vectors_for(Index, provider, tmp_path)
    assert provider.calls == 1 and first == second


def test_a_corrupt_cache_is_rebuilt_and_never_used(tmp_path):
    provider = Provider()
    cache.vectors_for(Index, provider, tmp_path)
    path = next(tmp_path.iterdir())
    path.write_bytes(path.read_bytes()[:-1])
    cache.vectors_for(Index, provider, tmp_path)
    assert provider.calls == 2
    assert cache.read(path, key(), 2, 3)


def test_a_provider_returning_the_wrong_count_is_refused(tmp_path):
    class Short(Provider):
        def encode_documents(self, texts):
            return VECTORS[:1]
    with pytest.raises(ValueError, match="count"):
        cache.vectors_for(Index, Short(), tmp_path)


def test_changed_title_or_tags_change_the_key_even_when_the_body_does_not():
    """The model reads the title, section and tags as well, so a header edit must never reuse the old vector."""
    same_body = (Chunk("a", "1", "new title"), *Index.chunks[1:])
    assert cache.cache_key(IDENTITY, same_body) != key()


def test_a_cache_from_the_previous_format_is_refused(tmp_path):
    path = stored(tmp_path)
    header, body = path.read_bytes().split(b"\n", 1)
    path.write_bytes(json.dumps(json.loads(header) | {"format": "cloudpilot-vectors-v1"}).encode() + b"\n" + body)
    with pytest.raises(ValueError, match="header"):
        cache.read(path, key(), 2, 3)


def test_a_failed_write_leaves_no_partial_cache(tmp_path, monkeypatch):
    path = tmp_path / "v.vec"
    monkeypatch.setattr(cache.os, "replace", lambda *_: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        cache.write(path, key(), VECTORS, 2)
    assert list(tmp_path.iterdir()) == []
