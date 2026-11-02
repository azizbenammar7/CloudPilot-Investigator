"""Pinned model files: exact bytes, nothing extra, and no path into the runtime without a verified hash."""
import hashlib

import pytest

from evaluation import embedding_model as model
from evaluation.external_sample import git_blob_sha1


def pins(*items):
    return tuple(model.ModelFile(path, len(content), git_blob=git_blob_sha1(content)) for path, content in items)


def source(files):
    return lambda path: files[path]


def test_the_pin_is_the_approved_revision_and_size():
    assert model.REPOSITORY == "BAAI/bge-small-en-v1.5"
    assert model.REVISION == "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
    assert sum(item.size for item in model.MODEL_FILES) == model.EXPECTED_BYTES == 133_805_871
    assert {item.path for item in model.MODEL_FILES} == {"onnx/model.onnx", "tokenizer.json", "config.json",
                                                         "1_Pooling/config.json", "sentence_bert_config.json"}


def test_only_onnx_and_json_are_pinned_so_no_pickle_can_arrive():
    assert all(item.path.endswith((".onnx", ".json")) for item in model.MODEL_FILES)
    assert all(item.sha256 or item.git_blob for item in model.MODEL_FILES)


def test_urls_use_the_full_revision_never_a_branch():
    url = model.file_url(model.MODEL_FILES[0])
    assert model.REVISION in url and "/main/" not in url and url.startswith("https://huggingface.co/")


def test_verified_bytes_are_written_and_reported(tmp_path):
    files = {"a.json": b"{}"}
    assert model.fetch(tmp_path, pins(*files.items()), source(files)) == {"a.json": hashlib.sha256(b"{}").hexdigest()}
    assert (tmp_path / "a.json").read_bytes() == b"{}"


@pytest.mark.parametrize("served", [b"[]", b"{} "])
def test_bytes_failing_size_or_hash_never_reach_the_disk(tmp_path, served):
    with pytest.raises(ValueError, match="a.json"):
        model.fetch(tmp_path, pins(("a.json", b"{}")), source({"a.json": served}))
    assert not list(tmp_path.iterdir())


def test_lfs_files_verify_against_their_sha256(tmp_path):
    pin = (model.ModelFile("m.onnx", 2, sha256=hashlib.sha256(b"ok").hexdigest()),)
    assert model.fetch(tmp_path, pin, source({"m.onnx": b"ok"}))
    with pytest.raises(ValueError, match="m.onnx"):
        model.fetch(tmp_path / "other", pin, source({"m.onnx": b"no"}))


def test_a_verified_file_is_not_downloaded_again(tmp_path):
    files = {"a.json": b"{}"}
    model.fetch(tmp_path, pins(*files.items()), source(files))
    def refuse(_):
        raise AssertionError("already verified")
    model.fetch(tmp_path, pins(*files.items()), refuse)


def test_verify_refuses_a_changed_file(tmp_path):
    files = {"a.json": b"{}"}
    model.fetch(tmp_path, pins(*files.items()), source(files))
    (tmp_path / "a.json").write_bytes(b"[]")
    with pytest.raises(ValueError, match="a.json"):
        model.verify(tmp_path, pins(*files.items()))


def test_verify_refuses_a_missing_file(tmp_path):
    with pytest.raises(ValueError, match="a.json"):
        model.verify(tmp_path, pins(("a.json", b"{}")))


def test_verify_refuses_a_file_nobody_pinned(tmp_path):
    """A sidecar next to the graph could be loaded as external weights."""
    files = {"a.json": b"{}"}
    model.fetch(tmp_path, pins(*files.items()), source(files))
    (tmp_path / "model.onnx.data").write_bytes(b"x")
    with pytest.raises(ValueError, match="model.onnx.data"):
        model.verify(tmp_path, pins(*files.items()))
