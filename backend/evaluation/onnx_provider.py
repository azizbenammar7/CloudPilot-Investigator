"""BGE small through ONNX Runtime. Offline evaluation only: nothing under app/ may import this module.

CPU provider only and one thread. Texts run in batches padded to the longest one, and the attention mask hides that
padding, so a vector does not depend on what shared its batch. Tests hold that to 1e-5.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import onnxruntime
from tokenizers import Tokenizer

from app import telemetry

from .embedding_model import DIMENSION, MAX_TOKENS, MODEL_DIR, QUERY_PREFIX, REVISION, verify

_PROVIDERS = ["CPUExecutionProvider"]
_INPUTS = {"input_ids", "attention_mask", "token_type_ids"}
BATCH_SIZE = 16


def require_settings(pooling: Mapping, sentence: Mapping) -> None:
    """Pooling is a property of the trained model, and getting it wrong raises no error of its own."""
    modes = {name: value for name, value in pooling.items() if name.startswith("pooling_mode_")}
    if modes.get("pooling_mode_cls_token") is not True or sum(value is True for value in modes.values()) != 1:
        raise ValueError("model is not CLS pooled")
    if pooling.get("word_embedding_dimension") != DIMENSION:
        raise ValueError("model has an unexpected dimension")
    if sentence.get("max_seq_length") != MAX_TOKENS or sentence.get("do_lower_case") is not True:
        raise ValueError("model has unexpected tokenizer settings")


def pool_batch(tokens: np.ndarray) -> np.ndarray:
    """The CLS token of every text, unit length. BGE is CLS pooled, so padding never enters the sum."""
    vectors = tokens[:, 0]
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.isfinite(vectors).all() or (lengths == 0).any():
        raise ValueError("model produced an unusable vector")
    return vectors / lengths


class OnnxProvider:
    def __init__(self, directory: Path = MODEL_DIR):
        with telemetry.span("knowledge.embedding.load") as current:
            digests = verify(directory)
            require_settings(json.loads((directory / "1_Pooling" / "config.json").read_text(encoding="utf-8")),
                             json.loads((directory / "sentence_bert_config.json").read_text(encoding="utf-8")))
            self._tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
            self._tokenizer.enable_truncation(max_length=MAX_TOKENS)
            self._tokenizer.enable_padding(pad_id=self._tokenizer.token_to_id("[PAD]"), pad_token="[PAD]")
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = options.inter_op_num_threads = 1
            self._session = onnxruntime.InferenceSession(str(directory / "onnx" / "model.onnx"), options, providers=_PROVIDERS)
            if {item.name for item in self._session.get_inputs()} != _INPUTS:
                raise ValueError("model has unexpected inputs")
            self.dimension = DIMENSION
            self.truncated = 0
            self.identity = {"revision": REVISION, "onnx_sha256": digests["onnx/model.onnx"],
                             "tokenizer_sha256": digests["tokenizer.json"], "query_prefix": QUERY_PREFIX, "pooling": "cls"}
            telemetry.attribute(current, "outcome", "ok")

    def _feed(self, texts: Sequence[str]) -> dict[str, np.ndarray]:
        encodings = self._tokenizer.encode_batch(list(texts))
        self.truncated += sum(bool(item.overflowing) for item in encodings)
        return {name: np.array([getattr(item, field) for item in encodings], dtype=np.int64)
                for name, field in (("input_ids", "ids"), ("attention_mask", "attention_mask"), ("token_type_ids", "type_ids"))}

    def _encode(self, texts: Sequence[str]) -> list[list[float]]:
        # Similar lengths share a batch, which keeps padding short. Results go back in input order.
        order = sorted(range(len(texts)), key=lambda position: len(texts[position]))
        vectors: list[list[float]] = [[] for _ in texts]
        for start in range(0, len(order), BATCH_SIZE):
            members = order[start:start + BATCH_SIZE]
            pooled = pool_batch(self._session.run(["last_hidden_state"], self._feed([texts[item] for item in members]))[0])
            for position, vector in zip(members, pooled.tolist()):
                vectors[position] = vector
        return vectors

    def encode_documents(self, texts: Sequence[str]) -> list[list[float]]:
        with telemetry.span("knowledge.embedding.encode") as current:
            vectors = self._encode(texts)
            telemetry.attribute(current, "encoded_texts", len(vectors))
            telemetry.attribute(current, "truncated_texts", self.truncated)
            return vectors

    def encode_query(self, text: str) -> list[float]:
        with telemetry.span("knowledge.embedding.encode") as current:
            telemetry.attribute(current, "encoded_texts", 1)
            return self._encode([QUERY_PREFIX + text])[0]
