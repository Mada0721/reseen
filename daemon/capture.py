"""
Reseen — Screen Capture Engine
Decides when a window has changed enough to be kept, and stores its picture.
"""
import io
import time
import hashlib
import uuid
from pathlib import Path
from dataclasses import dataclass
from collections import deque
from threading import Lock

import numpy as np
from PIL import Image

import picture_files
from config import CAPTURES_DIR, config
from vault import write_picture

# Seconds before the same page is looked at again.
PAUSE = 4
LONGEST_PAUSE = 20
BACKGROUND_PAUSE = 60   # a window on another monitor, which nobody is using


@dataclass
class _Seen:
    """What was last looked at on one monitor."""
    page: tuple
    at: float
    look: np.ndarray
    times: int = 1


_SIDE, _KEPT = 64, 16
_WAVES = np.cos(np.pi * (2 * np.arange(_SIDE) + 1) * np.arange(_KEPT)[:, None] / (2 * _SIDE))


def outline(img: Image.Image) -> np.ndarray:
    """256 yes or no answers about the large shapes of a picture (a perceptual hash)."""
    small = np.asarray(img.convert("L").resize((_SIDE, _SIDE), Image.LANCZOS), dtype=np.float64)
    waves = _WAVES @ small @ _WAVES.T   # the slowest waves of a cosine transform
    return waves > np.median(waves)


def preview(img: Image.Image) -> np.ndarray:
    """A small in-memory colour grid. Monochrome hashes lose same-brightness changes."""
    return np.asarray(img.resize((160, 96), Image.Resampling.BOX).convert("RGB"), dtype=np.int16)


def different(before: np.ndarray, after: np.ndarray) -> bool:
    """Detect a cut, or a new compact detail. Ignore scattered noise and a blinking caret."""
    delta = np.abs(after - before)
    if delta.mean() >= 24:
        return True
    pixels = delta.max(axis=2) >= 55
    # A 4x4 cluster may straddle up to four tiles. Count within overlapping 8x8 windows.
    tiles = pixels.reshape(24, 4, 40, 4).sum(axis=(1, 3))
    pairs = tiles[:, :-1] + tiles[:, 1:]
    return bool((pairs[:-1] + pairs[1:] >= 15).any())


class SceneSampler:
    """A short burst for brief changes, then at most one extra frame per interval.

    Only the active page's recent grids stay in RAM. No pixels are persisted here.
    The timer and scroll path still get priority when the reader falls behind.
    """
    def __init__(self):
        self._credit = 2.0
        self._at = None
        self.reset()

    def reset(self):
        self._page = None
        self._recent = deque(maxlen=4)

    def remember(self, page, grid):
        if self._page != page:
            self.reset()
            self._page = page
        self._recent.appendleft(grid)

    def candidate(self, page, img, now, interval):
        if self._at is not None:
            self._credit = min(2, self._credit + (now - self._at) / max(2, interval))
        self._at = now
        if page != self._page:
            self.remember(page, preview(img))
            return None
        if self._credit < 1:
            return None
        grid = preview(img)
        if all(different(known, grid) for known in self._recent):
            return grid
        return None

    def accepted(self, page, grid):
        self._credit -= 1
        self.remember(page, grid)


class ScreenCapture:
    def __init__(self):
        self._seen: dict[int, _Seen] = {}
        self._lock = Lock()
        self._latest = None

    def seed(self, page, grid):
        """Share the last accepted timer preview with the active-window sampler."""
        with self._lock:
            self._latest = (page, grid)

    def take_seed(self, page):
        with self._lock:
            latest, self._latest = self._latest, None
            return latest[1] if latest and latest[0] == page else None

    def retry(self, monitor: int):
        """A saturated queue did not accept this picture. Retry even when it stays still."""
        self._seen.pop(monitor, None)

    def due(self, monitor: int, page: tuple, active: bool = True) -> bool:
        """Whether this page deserves another look: at once when it is new, then less and less often."""
        seen = self._seen.get(monitor)
        if seen is None or seen.page != page:
            return True
        pause = min(LONGEST_PAUSE, PAUSE * seen.times) if active else BACKGROUND_PAUSE
        return time.monotonic() - seen.at >= pause

    def changed(self, monitor: int, page: tuple, img: Image.Image) -> bool:
        """Remember this look; False when the same page still shows the same thing."""
        look = outline(img)
        seen = self._seen.get(monitor)
        if seen is None or seen.page != page:
            self._seen[monitor] = _Seen(page, time.monotonic(), look)
            return True
        if np.mean(look != seen.look) < config.get("change_threshold", 0.15):
            seen.at = time.monotonic()   # the pause starts again
            return False
        self._seen[monitor] = _Seen(page, time.monotonic(), look, seen.times + 1)
        return True

    def image_to_hash(self, img: Image.Image) -> str:
        """SHA256 hash for deduplication."""
        return hashlib.sha256(repr((img.mode, img.size)).encode() + img.tobytes()).hexdigest()

    @staticmethod
    def file_name(timestamp: int, monitor_id: int) -> str:
        """Never the same twice: several parts of a page are kept in the same second."""
        return f"{timestamp}_{monitor_id}_{uuid.uuid4().hex[:8]}"

    def save_image(self, img: Image.Image, name: str) -> Path:
        return picture_files.save(img, name)

    def save_thumbnail(self, img: Image.Image, name: str) -> Path:
        """Save a small 240px-wide thumbnail for search result previews."""
        thumb_w = 240
        ratio = thumb_w / img.width
        thumb = img.resize((thumb_w, int(img.height * ratio)), Image.LANCZOS)
        filename = f"{name}_thumb.webp"
        path = CAPTURES_DIR / filename
        content = io.BytesIO()
        thumb.save(content, format="WEBP", quality=35, method=2)
        write_picture(path, content.getvalue())
        return path


screen_capture = ScreenCapture()
