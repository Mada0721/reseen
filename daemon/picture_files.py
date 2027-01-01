"""
Reseen — Picture files
A capture is first written without loss, which is quick but takes much room. It is then
compressed as AVIF in a quiet moment: half the size of the WebP it replaces for the same
text, but half a second of work. Compressing a lossy copy again would blur the text twice.
"""
import ctypes
import io
import logging
import threading
import time
from pathlib import Path

from PIL import Image, features

from config import CAPTURES_DIR, config
from db import db
from idle import rest
from vault import read_picture, write_picture

log = logging.getLogger("reseen.pictures")

PROVISIONAL = "_new.webp"
LOWEST = 45          # below it, small text is no longer readable on some pages
SPEED = 7            # three times quicker than 6 for the same size; faster ones make larger files
MANY = 300           # about 100 MB waiting: do not wait for a quiet moment any longer
BUSY_REST, HURRIED_REST = 19, 3   # seconds of rest for each second of work


def quality() -> int:
    try:
        return max(LOWEST, min(95, int(config.get("image_quality", LOWEST))))
    except (TypeError, ValueError):
        return LOWEST


def save(img: Image.Image, name: str) -> Path:
    """Without loss, until `pack` has done its work."""
    content = io.BytesIO()
    if features.check("avif"):
        path = CAPTURES_DIR / f"{name}{PROVISIONAL}"
        img.save(content, format="WEBP", lossless=True, quality=0, method=0)
    else:
        path = CAPTURES_DIR / f"{name}.webp"
        img.save(content, format="WEBP", quality=quality(), method=2)
    write_picture(path, content.getvalue())
    return path


def pack(path: str) -> bool:
    """Replace a provisional picture by its final one. False when the capture is gone."""
    source = Path(path)
    original = read_picture(source)
    with Image.open(io.BytesIO(original)) as img:
        packed = io.BytesIO()
        img.convert("RGB").save(packed, format="AVIF", quality=quality(), speed=SPEED, max_threads=1)
    stem = source.name.removesuffix(PROVISIONAL)
    if packed.tell() < len(original):
        final, content = source.with_name(f"{stem}.avif"), packed.getvalue()
    else:   # a few flat colors: already smaller without loss
        final, content = source.with_name(f"{stem}.webp"), original
    write_picture(final, content)
    try:
        replaced = db.replace_picture(path, str(final))
    except Exception:
        final.unlink(missing_ok=True)
        raise
    if not replaced:   # deleted, or given up to free space, meanwhile
        final.unlink(missing_ok=True)
    return replaced


class Packer:
    def __init__(self):
        self._stop = threading.Event()
        self._failed = set()
        self._thread = None

    def start(self):
        if not self._thread and features.check("avif"):
            self._thread = threading.Thread(target=self._run, daemon=True, name="ReseenPictures")
            self._thread.start()

    def stop(self):
        self._stop.set()

    def step(self) -> int:
        """Compress the oldest provisional picture. Returns how many were waiting."""
        waiting = [p for p in db.pictures_ending(PROVISIONAL) if p not in self._failed]
        if waiting:
            try:
                pack(waiting[0])
            except Exception as exc:   # full disk, damaged file: the provisional one stays
                self._failed.add(waiting[0])
                log.warning("A picture could not be compressed: %s", type(exc).__name__)
        return len(waiting)

    def _run(self):
        try:   # THREAD_PRIORITY_LOWEST
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentThread.restype = ctypes.c_void_p
            kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), -2)
        except (AttributeError, OSError):
            pass
        while not self._stop.is_set():
            started, waiting = time.monotonic(), 0
            try:
                waiting = self.step()
            except Exception as exc:
                log.warning("Pictures not compressed: %s", type(exc).__name__)
            if waiting:
                rest(self._stop, time.monotonic() - started, HURRIED_REST if waiting > MANY else BUSY_REST)
            else:
                self._stop.wait(30)


packer = Packer()
start, stop = packer.start, packer.stop
