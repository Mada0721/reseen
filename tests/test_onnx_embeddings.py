"""MiniLM on ONNX Runtime: pooling contract, loading rules, and the real model when present."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
_IMPORT_DATA = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-")
os.environ.setdefault("RESEEN_DATA", _IMPORT_DATA.name)

import embeddings
import model_store
import onnx_text


class _Encoding:
    def __init__(self, length, padded):
        self.ids = [7] * length + [0] * (padded - length)
        self.attention_mask = [1] * length + [0] * (padded - length)


class _Tokenizer:
    def encode_batch(self, texts):
        longest = max(len(text) for text in texts)
        return [_Encoding(len(text), longest) for text in texts]


class _Session:
    def run(self, _, feed):
        """Token vectors that differ by position, with large values on the padding."""
        ids = feed["input_ids"]
        hidden = np.zeros((*ids.shape, 384), dtype=np.float32)
        hidden[..., 0] = np.arange(1, ids.shape[1] + 1)
        hidden[..., 1] = np.where(ids == 0, 1000, 1)
        return [hidden]


class OnnxTextContract(unittest.TestCase):
    def test_mean_pooling_ignores_padding_and_batches_keep_their_order(self):
        import threading
        model = object.__new__(onnx_text.OnnxTextModel)
        model._tokenizer, model._session, model._lock = _Tokenizer(), _Session(), threading.Lock()
        texts = ["a", "abcdef", "abc"]
        batch = model.encode(texts, batch_size=2)
        self.assertEqual(batch.shape, (3, 384))
        for text, vector in zip(texts, batch):
            mean = (len(text) + 1) / 2
            np.testing.assert_allclose(vector[:2], np.array([mean, 1]) / np.hypot(mean, 1), rtol=1e-5)
            np.testing.assert_allclose(vector, model.encode(text), rtol=1e-6)

    def test_packaged_app_never_imports_sentence_transformers(self):
        with patch.object(embeddings, "_model", None), patch.object(embeddings, "_model_checked", False), \
             patch.object(embeddings, "_model_name", None), patch.object(onnx_text, "load", return_value=None), \
             patch.object(sys, "frozen", True, create=True), \
             patch.object(embeddings.importlib, "import_module", side_effect=AssertionError("imported")):
            self.assertIsNone(embeddings._get_model())

    def test_the_model_is_put_down_when_unused_and_comes_back_by_itself(self):
        import onnx_text

        class Small:
            def encode(self, texts, **_):
                return np.ones(3, np.float32)
        with patch.object(onnx_text, "load", side_effect=Small) as load, patch.multiple(
                embeddings, _model=None, _model_checked=False, _model_name=None, _used=0.0, _resting=False):
            self.assertFalse(embeddings.release(0))
            self.assertEqual(embeddings.embed_text("page"), [1, 1, 1])
            self.assertFalse(embeddings.release(60))    # just used
            self.assertTrue(embeddings.release(0))
            self.assertIsNone(embeddings._model)
            self.assertTrue(embeddings.is_available(), "it is still there for whoever asks")
            self.assertEqual(embeddings.embed_text("page"), [1, 1, 1])
            self.assertEqual(load.call_count, 2)


@unittest.skipUnless(model_store.find(model_store.TEXT_MODEL, model_store.TEXT_FILES),
                     "MiniLM ONNX files not installed (set RESEEN_MODELS)")
class OnnxTextModelIntegration(unittest.TestCase):
    def test_embeddings_use_onnx_without_loading_torch(self):
        code = (
            "import sys; sys.path.insert(0, 'daemon')\n"
            "import embeddings as e\n"
            "v = e.embed_text('apple pie recipe'); w = e.embed_text('fruit dessert with pastry')\n"
            "x = e.embed_text('database connection error'); b = e.embed_batch(['a', 'b'])\n"
            "dot = lambda a, b: sum(i * j for i, j in zip(a, b))\n"
            "assert len(v) == 384 and abs(dot(v, v) - 1) < 1e-4 and dot(v, w) > dot(v, x)\n"
            "assert len(b) == 2 and 'ONNX' in e.get_model_name()\n"
            "bad = {'torch', 'transformers', 'sentence_transformers', 'scipy', 'sklearn'} & set(sys.modules)\n"
            "assert not bad, bad\n")
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_text_beyond_256_tokens_is_ignored_like_the_reference_model(self):
        model = onnx_text.load()
        base = "mot " * 300
        np.testing.assert_allclose(model.encode(base), model.encode(base + "différent"), atol=1e-6)
        self.assertGreater(np.abs(model.encode("mot " * 100) - model.encode("mot " * 200)).max(), 1e-4)


if __name__ == "__main__":
    unittest.main()
