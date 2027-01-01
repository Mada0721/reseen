"""
Reseen — Local model files
Locates ONNX models, opens bounded CPU sessions, and downloads the optional
visual model after an explicit request. Nothing here runs a download by itself.
"""
import hashlib
import logging
import os
import shutil
import sys
import threading
import urllib.request
from pathlib import Path

from config import DATA_DIR
from i18n import tr

log = logging.getLogger("reseen.models")

TEXT_MODEL = "all-MiniLM-L6-v2"
TEXT_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
TEXT_BASE_URL = ("https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/"
                 f"resolve/{TEXT_REVISION}/")
VISUAL_MODEL = "siglip2-base-patch16-224"
VISUAL_REVISION = "dedd1e35000301332db9d8d769b3c0f9d5af72ad"
VISUAL_BASE_URL = ("https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/"
                   f"resolve/{VISUAL_REVISION}/")
# name -> (size, sha256) at the pinned revisions
TEXT_FILES = {
    "tokenizer.json": (
        466247, "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"),
    "onnx/model.onnx": (
        90405214, "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452"),
}
VISUAL_FILES = {
    "tokenizer.json": (
        34363039, "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322"),
    "onnx/vision_model_int8.onnx": (
        94553333, "0dd31785a2713f1113ef2272472165c69d580473dae38d7b47568ac587795e70"),
    "onnx/text_model_int8.onnx": (
        283438275, "3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400"),
}


def _roots() -> list[Path]:
    """Development override, downloaded models, then models shipped with the app."""
    override = os.environ.get("RESEEN_MODELS")
    bundled = (Path(sys.executable).parent / "models" if getattr(sys, "frozen", False)
               else Path(__file__).resolve().parents[1] / "ui" / "assets" / "models")
    return ([Path(override)] if override else []) + [DATA_DIR / "models", bundled]


def find(model: str, files: dict) -> Path | None:
    """First folder holding every file at its expected size."""
    for root in _roots():
        folder = root / model
        try:
            if all((folder / name).stat().st_size == size
                   for name, (size, _) in files.items()):
                return folder
        except OSError:
            continue
    return None


def open_session(path: Path, threads: int):
    """CPU-only ONNX session that keeps no memory arena, so unloading frees the RAM."""
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.log_severity_level = 3   # errors only
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


class ModelDownload:
    """One cancellable download at a time. A file appears only once its hash is right."""

    def __init__(self, model=VISUAL_MODEL, files=None, base_url=VISUAL_BASE_URL, root=None):
        self.files = VISUAL_FILES if files is None else files
        self.base_url = base_url
        self.target = (root or DATA_DIR / "models") / model
        self.total = sum(size for size, _ in self.files.values())
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self._state = {"state": "idle", "downloaded_bytes": 0, "error": None}

    def status(self) -> dict:
        with self._lock:
            return {**self._state, "total_bytes": self.total}

    def _set(self, **values):
        with self._lock:
            self._state.update(values)

    def start(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._cancel.clear()
            self._state = {"state": "downloading", "downloaded_bytes": 0, "error": None}
            self._thread = threading.Thread(target=self._run, name="model-download", daemon=True)
            self._thread.start()
            return True

    def cancel(self):
        self._cancel.set()

    def wait(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)

    def _run(self):
        try:
            missing = [name for name, (size, _) in self.files.items()
                       if not self._has(name, size)]
            done = self.total - sum(self.files[name][0] for name in missing)
            self.target.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.target).free < self.total - done + 200 * 1024 ** 2:
                raise OSError(tr("Not enough disk space for the model."))
            for name in missing:
                self._set(downloaded_bytes=done)
                if not self._fetch(name, done):
                    self._set(state="cancelled", downloaded_bytes=0)
                    return
                done += self.files[name][0]
            self._set(state="ready", downloaded_bytes=done)
            log.info("Model downloaded and verified: %s", self.target.name)
        except Exception as exc:
            log.warning("Model download failed: %s", exc)
            self._set(state="error", error=tr("Download interrupted: {error}", error=exc))

    def _has(self, name, size) -> bool:
        path = self.target / name
        return path.is_file() and path.stat().st_size == size

    def _fetch(self, name, done) -> bool:
        size, expected = self.files[name]
        path = self.target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        digest, received = hashlib.sha256(), 0
        try:
            with urllib.request.urlopen(self.base_url + name, timeout=30) as response, \
                    part.open("wb") as handle:
                while chunk := response.read(256 * 1024):
                    if self._cancel.is_set():
                        return False
                    received += len(chunk)
                    if received > size:
                        break
                    digest.update(chunk)
                    handle.write(chunk)
                    self._set(downloaded_bytes=done + received)
            if received != size or digest.hexdigest() != expected:
                raise ValueError(tr("file {name} is incomplete or altered, nothing was installed", name=name))
            os.replace(part, path)
            return True
        finally:
            part.unlink(missing_ok=True)


visual_download = ModelDownload()
