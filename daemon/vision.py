"""
Reseen — Vision Engine
Local visual understanding via Moondream (1.8 GB, CPU-friendly VLM).
Opt-in via config: vision_enabled = true
"""
import logging
from typing import Optional
from PIL import Image

log = logging.getLogger("reseen.vision")

try:
    import moondream as md
    MOONDREAM_AVAILABLE = True
except ImportError:
    MOONDREAM_AVAILABLE = False


class VisionEngine:
    def __init__(self):
        self._model = None
        self._attempted = False

    def _load(self):
        if self._attempted:
            return self._model
        self._attempted = True
        if not MOONDREAM_AVAILABLE:
            log.debug("Moondream not installed (pip install moondream)")
            return None
        try:
            log.info("Loading Moondream vision model (first run downloads ~1.8 GB)…")
            self._model = md.vl(model="moondream-2b")
            log.info("Moondream ready.")
        except Exception as e:
            log.warning(f"Moondream load failed: {e}")
        return self._model

    def describe(self, img: Image.Image) -> Optional[str]:
        """Return a natural-language description of the screenshot."""
        model = self._load()
        if model is None:
            return None
        try:
            # Downscale for speed; Moondream is trained at 378×378 anyway
            if img.width > 512:
                ratio = 512 / img.width
                img = img.resize((512, int(img.height * ratio)), Image.LANCZOS)
            enc = model.encode_image(img)
            caption = model.caption(enc).get("caption", "").strip()
            return caption or None
        except Exception as e:
            log.debug(f"Vision describe error: {e}")
            return None

    def query(self, img: Image.Image, question: str) -> Optional[str]:
        """Ask a specific question about the screenshot."""
        model = self._load()
        if model is None:
            return None
        try:
            if img.width > 512:
                ratio = 512 / img.width
                img = img.resize((512, int(img.height * ratio)), Image.LANCZOS)
            enc = model.encode_image(img)
            return model.query(enc, question).get("answer", "").strip() or None
        except Exception as e:
            log.debug(f"Vision query error: {e}")
            return None

    @property
    def available(self) -> bool:
        return MOONDREAM_AVAILABLE


vision_engine = VisionEngine()
