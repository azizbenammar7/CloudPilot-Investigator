"""The real model. These tests skip unless the separate runtime and the pinned files are present.

    cd backend && PYTHONPATH=.:.venv-embed/lib/python3.13/site-packages .venv/bin/python -m pytest -q tests/test_neural_runtime.py
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("onnxruntime")
pytest.importorskip("tokenizers")

from evaluation import embedding_model as model  # noqa: E402
from evaluation import onnx_provider  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
GOLDEN = BACKEND / "tests" / "fixtures" / "bge_golden.json"
COS_PAIR = ("my container keeps dying right after it boots and Kubernetes waits longer each time",
            "A pod reports CrashLoopBackOff and the restart count climbs on every check. The kubelet waits longer between "
            "attempts, up to the five minute back-off ceiling.")
SANDBOX = "/usr/bin/sandbox-exec"
POOLING = {"word_embedding_dimension": 384, "pooling_mode_cls_token": True, "pooling_mode_mean_tokens": False}
SENTENCE = {"max_seq_length": 512, "do_lower_case": True}


def test_pooling_takes_the_first_token_at_unit_length():
    tokens = np.array([[[3.0, 4.0], [100.0, 100.0], [7.0, 7.0]]], dtype=np.float32)
    assert onnx_provider.pool_batch(tokens)[0].tolist() == pytest.approx([0.6, 0.8])


@pytest.mark.parametrize("bad", [[[[0.0, 0.0]]], [[[float("nan"), 1.0]]], [[[float("inf"), 1.0]]]])
def test_pooling_refuses_an_unusable_vector(bad):
    with pytest.raises(ValueError, match="unusable"):
        onnx_provider.pool_batch(np.array(bad, dtype=np.float32))


def test_settings_pass_for_the_pinned_model():
    onnx_provider.require_settings(POOLING, SENTENCE)


@pytest.mark.parametrize("pooling, sentence", [
    (POOLING | {"pooling_mode_cls_token": False, "pooling_mode_mean_tokens": True}, SENTENCE),
    (POOLING | {"pooling_mode_mean_tokens": True}, SENTENCE),
    (POOLING | {"word_embedding_dimension": 768}, SENTENCE),
    (POOLING, SENTENCE | {"max_seq_length": 256}),
    (POOLING, SENTENCE | {"do_lower_case": False}),
], ids=["mean", "two-modes", "dimension", "length", "case"])
def test_settings_refuse_any_other_model(pooling, sentence):
    with pytest.raises(ValueError, match="model"):
        onnx_provider.require_settings(pooling, sentence)


def test_a_missing_model_is_refused_with_a_named_reason(tmp_path):
    with pytest.raises(ValueError, match="missing"):
        onnx_provider.OnnxProvider(tmp_path)


@pytest.fixture(scope="module")
def provider():
    try:
        model.verify()
    except ValueError:
        pytest.skip("the pinned model is not present")
    return onnx_provider.OnnxProvider()


def test_only_the_cpu_provider_runs(provider):
    assert provider._session.get_providers() == ["CPUExecutionProvider"]


def test_identity_covers_everything_that_changes_a_vector(provider):
    assert provider.identity == {"revision": model.REVISION,
                                 "onnx_sha256": "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
                                 "tokenizer_sha256": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
                                 "query_prefix": model.QUERY_PREFIX, "pooling": "cls"}


def test_vectors_have_the_right_shape_and_unit_length(provider):
    vector = np.array(provider.encode_query("dns failure"))
    assert vector.shape == (384,) and np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-6)


def test_the_prefix_goes_on_queries_and_not_on_documents(provider):
    query = provider.encode_query("dns failure")
    assert query == provider.encode_documents([model.QUERY_PREFIX + "dns failure"])[0]
    assert query != provider.encode_documents(["dns failure"])[0]


def test_encoding_is_repeatable_exactly(provider):
    assert provider.encode_documents(COS_PAIR) == provider.encode_documents(COS_PAIR)


def test_a_batch_matches_one_text_at_a_time(provider):
    """Lengths differ, so the short text carries padding that the attention mask has to hide."""
    texts = ["dns failure", COS_PAIR[1], "certificate expired on the load balancer"]
    alone = [provider.encode_documents([text])[0] for text in texts]
    assert np.abs(np.array(provider.encode_documents(texts)) - np.array(alone)).max() < 1e-5


def test_batches_keep_the_input_order_across_batch_boundaries(provider):
    texts = [f"{'word ' * (index % 7 + 1)}{index}" for index in range(onnx_provider.BATCH_SIZE * 2 + 3)]
    alone = [provider.encode_documents([text])[0] for text in texts]
    assert np.abs(np.array(provider.encode_documents(texts)) - np.array(alone)).max() < 1e-5


def test_padding_is_masked_out_of_the_model_input(provider):
    feed = provider._feed(["dns failure", COS_PAIR[1]])
    lengths = feed["attention_mask"].sum(axis=1)
    assert feed["input_ids"].shape == feed["attention_mask"].shape == feed["token_type_ids"].shape
    assert lengths[0] < feed["input_ids"].shape[1] and lengths[1] == feed["input_ids"].shape[1]
    assert (feed["input_ids"][0, lengths[0]:] == 0).all() and (feed["attention_mask"][0, lengths[0]:] == 0).all()


def test_pooling_a_batch_normalizes_every_row():
    tokens = np.array([[[3.0, 4.0], [9.0, 9.0]], [[0.0, 2.0], [9.0, 9.0]]], dtype=np.float32)
    assert onnx_provider.pool_batch(tokens).tolist() == pytest.approx([pytest.approx([0.6, 0.8]), pytest.approx([0.0, 1.0])])


def test_pooling_a_batch_refuses_any_unusable_row():
    with pytest.raises(ValueError, match="unusable"):
        onnx_provider.pool_batch(np.array([[[1.0, 0.0]], [[0.0, 0.0]]], dtype=np.float32))


def test_an_empty_batch_runs_nothing(provider):
    assert provider.encode_documents([]) == []


def test_vectors_match_the_stored_golden_values(provider):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for item in golden["documents"]:
        actual = provider.encode_documents([item["text"]])[0]
        assert actual[:8] == pytest.approx(item["first_eight"], abs=1e-5)


def test_meaning_outranks_an_unrelated_passage(provider):
    question, passage = COS_PAIR
    query = np.array(provider.encode_query(question))
    related, unrelated = provider.encode_documents([passage, "The quarterly sales forecast for EMEA grew by four percent."])
    assert query @ np.array(related) > query @ np.array(unrelated) + 0.2


def test_over_long_text_is_truncated_and_counted(provider):
    before = provider.truncated
    provider.encode_documents(["word " * 600])
    assert provider.truncated == before + 1


def test_no_network_client_is_loaded():
    script = ("import sys\n"
              "from evaluation import onnx_provider\n"
              "print(sorted({'huggingface_hub', 'requests', 'httpx', 'hf_xet'} & {name.split('.')[0] for name in sys.modules}))\n")
    result = subprocess.run([sys.executable, "-c", script], cwd=BACKEND, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and result.stdout.strip() == "[]"


def test_inference_works_with_sockets_blocked(provider):
    script = ("import socket\n"
              "from evaluation.onnx_provider import OnnxProvider\n"
              "def refuse(*_, **__):\n"
              "    raise AssertionError('network use')\n"
              "socket.socket = socket.create_connection = socket.getaddrinfo = refuse\n"
              "print(len(OnnxProvider().encode_query('dns failure')))\n")
    result = subprocess.run([sys.executable, "-c", script], cwd=BACKEND, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and result.stdout.strip() == "384"


@pytest.mark.skipif(not Path(SANDBOX).exists(), reason="macOS sandbox not available")
def test_inference_works_when_the_kernel_denies_all_network_use(provider):
    """A socket patch cannot see native code, and ONNX Runtime is native."""
    script = "from evaluation.onnx_provider import OnnxProvider; print(len(OnnxProvider().encode_query('dns failure')))"
    result = subprocess.run([SANDBOX, "-p", "(version 1)(allow default)(deny network*)", sys.executable, "-c", script],
                            cwd=BACKEND, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and result.stdout.strip() == "384"


@pytest.mark.skipif(not Path(SANDBOX).exists(), reason="macOS sandbox not available")
def test_the_sandbox_really_denies_network_use():
    script = "import socket; socket.create_connection(('127.0.0.1', 9), timeout=2)"
    result = subprocess.run([SANDBOX, "-p", "(version 1)(allow default)(deny network*)", sys.executable, "-c", script],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode != 0 and "PermissionError" in result.stderr
