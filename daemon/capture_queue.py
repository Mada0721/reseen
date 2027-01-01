"""
Reseen — Pictures waiting to be read
Taking a picture is quick, reading and masking it takes about a second. Pictures wait here,
in memory only and compressed, so that a fast scroll is never cut short by the reading.
"""
import io
import logging
import queue
import threading
from typing import Callable

from PIL import Image

log = logging.getLogger("reseen.queue")

LONGEST = 200   # about 60 MB
UNPACKED = 12   # about 60 MB too, for the instant it takes to compress them


def _give_way():
    """Reading comes after what the person is doing."""
    try:
        import win32api
        import win32process
        win32process.SetThreadPriority(win32api.GetCurrentThread(), win32process.THREAD_PRIORITY_BELOW_NORMAL)
    except Exception:
        pass  # only slower for the others


class CaptureQueue:
    def __init__(self, process: Callable):
        self._process = process
        self._fresh = queue.Queue(maxsize=UNPACKED)
        self._waiting = queue.Queue(maxsize=LONGEST)
        self._thread = None

    def start(self):
        if not self._thread:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="ReseenReader")
            self._thread.start()
            threading.Thread(target=self._pack, daemon=True, name="ReseenPacker").start()

    @property
    def full(self) -> bool:
        return self._fresh.full() or self._waiting.full()

    def __len__(self):
        return self._fresh.qsize() + self._waiting.qsize()

    def put(self, img: Image.Image, **details) -> bool:
        """False when too many pictures wait already. Processed at once if nothing was started."""
        if not self._thread:
            self._process(img, **details)
            return True
        try:
            self._fresh.put_nowait((img, details))
            return True
        except queue.Full:
            return False

    def _pack(self):
        while True:
            img, details = self._fresh.get()
            packed = io.BytesIO()
            img.save(packed, "PNG", compress_level=1)
            del img
            self._waiting.put((packed, details))

    def _loop(self):
        _give_way()
        while True:
            packed, details = self._waiting.get()
            try:
                with Image.open(packed) as img:
                    self._process(img.convert("RGB"), **details)
            except Exception as exc:  # never let an error message carry screen content
                log.error("A capture could not be read: %s", type(exc).__name__)
            finally:
                self._waiting.task_done()
