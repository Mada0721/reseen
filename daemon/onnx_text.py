"""
Reseen — MiniLM text embeddings on ONNX Runtime
Same tokenization, mean pooling and normalization as the sentence-transformers
model, without torch or transformers.
"""
import threading
from pathlib import Path

import numpy as np

import model_store

MAX_TOKENS = 256   # max_seq_length in sentence_bert_config.json; tokenizer.json says 128
THREADS = 1   # four answer in half the time, for almost twice the work


class OnnxTextModel:
    def __init__(self, folder: Path, filename: str = "onnx/model.onnx", threads: int = THREADS):
        from tokenizers import Tokenizer

        self._tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self._tokenizer.enable_truncation(max_length=MAX_TOKENS)
        self._tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")   # longest in batch
        # A tokenizer is not safe to share while it encodes; sessions are.
        self._lock = threading.Lock()
        self._session = model_store.open_session(folder / filename, threads)

    def encode(self, texts, batch_size: int = 32, **_):
        """Unit vectors: (384,) for one string, (N, 384) for a list."""
        if isinstance(texts, str):
            return self._run([texts])[0]
        if not texts:
            return np.empty((0, 384), dtype=np.float32)
        order = sorted(range(len(texts)), key=lambda i: -len(texts[i]))   # less padding
        output = np.empty((len(texts), 384), dtype=np.float32)
        for start in range(0, len(order), batch_size):
            batch = order[start:start + batch_size]
            output[batch] = self._run([texts[i] for i in batch])
        return output

    def _run(self, texts: list[str]) -> np.ndarray:
        with self._lock:
            encoded = self._tokenizer.encode_batch(texts)
        ids = np.array([item.ids for item in encoded], dtype=np.int64)
        mask = np.array([item.attention_mask for item in encoded], dtype=np.int64)
        hidden = self._session.run(["last_hidden_state"], {
            "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids),
        })[0]
        weights = mask[..., None].astype(np.float32)
        pooled = (hidden * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1e-9)
        return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)


def load() -> OnnxTextModel | None:
    folder = model_store.find(model_store.TEXT_MODEL, model_store.TEXT_FILES)
    return OnnxTextModel(folder) if folder else None
