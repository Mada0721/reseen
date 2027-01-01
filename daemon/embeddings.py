"""
Reseen — Semantic Embeddings
One model for everything, because vectors of two models cannot be compared:
all-MiniLM-L6-v2, on ONNX Runtime, or through sentence-transformers in source checkouts.
"""
import importlib
import logging
import os
import threading
import time
import sys
from typing import List, Optional

import model_store

log = logging.getLogger("reseen.embeddings")

_model       = None
_model_name  = None
_model_checked = False
_model_lock = threading.Lock()
_used = 0.0          # when it last worked
_resting = False     # put down while nobody needs it: half of the memory of the service


# ── Local model ────────────────────────────────────────────────────────────────

MODEL = "all-MiniLM-L6-v2"
DIMENSIONS = 384
# Kept with every vector. Change it with the model or with how it is used: older vectors are then left
# out of the search and made again in the background, while the words go on answering.
VECTORS = f"{MODEL}@{model_store.TEXT_REVISION[:7]}"


def _get_model():
    global _model, _model_name, _model_checked, _used, _resting
    _used, model = time.monotonic(), _model
    if model is not None:
        return model
    with _model_lock:
        if _model is not None or _model_checked:
            return _model
        _model_checked = True
        try:
            import onnx_text
            _model = onnx_text.load()
        except Exception as e:
            log.warning("ONNX embedding model could not load: %s", e)
        if _model is not None:
            _model_name, _resting = "all-MiniLM-L6-v2 (ONNX)", False
            log.info("Embedding model loaded: %s", _model_name)
            return _model
        if getattr(sys, "frozen", False):
            return None
        os.environ["HF_HUB_OFFLINE"] = "1"   # read at import: without it, that library asks its server first
        try:
            # Dynamic import: PyInstaller must not follow it and package torch.
            SentenceTransformer = importlib.import_module(
                "sentence_transformers").SentenceTransformer
        except ImportError:
            log.warning("No local embedding model: run daemon/download_embedding_model.py")
            return None
        try:
            _model = SentenceTransformer(MODEL, local_files_only=True)
            _model_name = MODEL
            log.info("Embedding model loaded: %s", MODEL)
        except Exception as e:
            log.debug("Could not load cached %s: %s", MODEL, e)
        return _model


def release(unused_for: float) -> bool:
    """Frees the model when nothing used it for so many seconds. The next text loads it again, in about a second."""
    global _model, _model_checked, _resting
    with _model_lock:
        if _model is None or time.monotonic() - _used < unused_for or not (_model_name or "").endswith("(ONNX)"):
            return False
        _model, _model_checked, _resting = None, False, True
    log.info("Embedding model put down until it is needed")
    return True


# ── Token-level chunking ──────────────────────────────────────────────────────

def split_chunks(text: str, chunk_size: int = 400, overlap: int = 80) -> List[str]:
    """
    Split text into chunks of approximately chunk_size words with overlap.
    Uses word-level splitting as a token approximation.
    """
    words  = text.split()
    chunks = []
    start  = 0
    while start < len(words):
        end = start + chunk_size
        chunks.append(" ".join(words[start:end]))
        start += chunk_size - overlap
        if start >= len(words):
            break
    return chunks if chunks else [text]


# ── Public API ────────────────────────────────────────────────────────────────

def embed_text(text: str) -> Optional[List[float]]:
    """
    Generate an embedding for the given text.
    Returns None when the local model is unavailable.
    """
    if not text or not text.strip():
        return None

    # Cap at first 2000 chars for speed
    truncated = text[:2000]

    model = _get_model()
    if model is None:
        return None
    try:
        vec = model.encode(truncated, convert_to_numpy=True)
        return vec.tolist()
    except Exception as e:
        log.debug(f"embed_text error: {e}")
        return None


def embed_chunks(text: str, chunk_size: int = 400, overlap: int = 80) -> List[dict]:
    """
    Divide text into overlapping chunks and embed each one.
    Returns list of {"chunk_idx": i, "chunk_text": t, "embedding": vec}.
    If text is short enough to fit in one chunk, returns a single-element list.
    """
    if not text or not text.strip():
        return []

    raw_chunks = split_chunks(text, chunk_size=chunk_size, overlap=overlap)
    results    = []

    for i, chunk in enumerate(raw_chunks):
        if not chunk.strip():
            continue
        vec = embed_text(chunk)
        results.append({
            "chunk_idx":  i,
            "chunk_text": chunk,
            "embedding":  vec,
        })

    return results


def embed_batch(texts: List[str]) -> List[Optional[List[float]]]:
    """Batch embed for efficiency. """
    model = _get_model()
    if model is None:
        return [None] * len(texts)
    try:
        truncated = [t[:2000] for t in texts]
        vecs      = model.encode(truncated, convert_to_numpy=True, batch_size=8)
        return [v.tolist() for v in vecs]
    except Exception:
        return [None] * len(texts)


def is_available() -> bool:
    """Report initialized backends without network or model loading on status reads."""
    return _model is not None or _resting


def get_model_name() -> str:
    """Return the name of the active embedding model."""
    return _model_name or "unavailable"
