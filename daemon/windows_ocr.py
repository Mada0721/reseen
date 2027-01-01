"""
Reseen — Native Windows OCR
Thread-safe wrapper over Windows.Media.Ocr. Importing it is safe without winrt.
"""
import math
import queue
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import List, Optional, Tuple
from PIL import Image

DEFAULT_TIMEOUT = 10.0
# Chosen with tests/benchmark_ocr.py: enlarging rescues text under 12px (common once a
# large screen is reduced to 1920px) for about 80 ms more. Bigger images gain nothing.
UPSCALE = 1.75
UPSCALE_MAX_SIDE = 3360
RETRY_WITHOUT_LANGUAGE = 10.0  # the person may be adding one in the Windows settings
RETRY_AFTER_TIMEOUT = 60.0  # leave a stuck engine alone instead of delaying every capture


class WindowsOCRError(RuntimeError):
    """Windows OCR is unavailable, failed, or timed out. Never means "no text"."""


@dataclass(frozen=True)
class Word:
    """One recognized word.

    x, y, w, h are integer pixels in the image given to the OCR call, rounded
    outwards and clipped to it. Words sharing `line` are on the same text line;
    line numbers follow reading order, starting at 0.
    """
    text: str
    x: int
    y: int
    w: int
    h: int
    line: int = 0


def make_word(text: str, box: Tuple[float, float, float, float], line: int,
              size: Tuple[int, int]) -> Word:
    """Build a Word from float (left, top, right, bottom) edges and the image size."""
    left, top = (min(max(0, math.floor(v)), limit) for v, limit in zip(box[:2], size))
    right, bottom = (min(max(0, math.ceil(v)), limit) for v, limit in zip(box[2:], size))
    return Word(text, left, top, max(0, right - left), max(0, bottom - top), line)


class _Worker:
    """One daemon thread in a multithreaded apartment, where blocking on WinRT is allowed."""

    def __init__(self):
        self._jobs = queue.SimpleQueue()
        threading.Thread(target=self._run, name="windows-ocr", daemon=True).start()

    def submit(self, fn, *args) -> Future:
        future = Future()
        self._jobs.put((future, fn, args))
        return future

    def retire(self):
        self._jobs.put(None)

    def _run(self):
        startup_error = None
        try:
            from winrt.runtime import ApartmentType, init_apartment
            init_apartment(ApartmentType.MULTI_THREADED)
        except Exception as exc:
            startup_error = exc
        while (job := self._jobs.get()) is not None:
            future, fn, args = job
            if not future.set_running_or_notify_cancel():
                continue
            try:
                if startup_error is not None:
                    raise WindowsOCRError(f"WinRT unavailable: {startup_error}")
                future.set_result(fn(*args))
            except Exception as exc:
                future.set_exception(exc)
            del job, future, args  # do not keep a screenshot alive while idle


class WindowsOCR:
    def __init__(self, timeout: float = DEFAULT_TIMEOUT, upscale: float = UPSCALE):
        self.timeout = timeout
        self.upscale = upscale
        self._lock = threading.Lock()
        self._worker: Optional[_Worker] = None
        self._engine = None
        self._unavailable: Optional[str] = None
        self._retry_at = 0.0
        self.missing = False   # this Windows has no text reader; a busy or stuck one is not missing

    def available(self) -> bool:
        """True when the next recognize() call can be attempted."""
        try:
            self._call(self._get_engine)
            return True
        except WindowsOCRError:
            return False

    @property
    def language(self) -> Optional[str]:
        """BCP-47 tag of the recognizer in use, or None when unavailable."""
        try:
            return self._call(lambda: self._get_engine().recognizer_language.language_tag)
        except WindowsOCRError:
            return None

    def recognize(self, img: Image.Image) -> Tuple[str, List[Word]]:
        """Return (text with one line per text line, words in input coordinates).

        A blank image returns ("", []). Any failure, including exceeding
        `timeout` seconds, raises WindowsOCRError.
        """
        return self._call(self._recognize, img)

    def _call(self, fn, *args):
        with self._lock:
            if self._unavailable:
                raise WindowsOCRError(self._unavailable)
            if time.monotonic() < self._retry_at:
                raise WindowsOCRError("No Windows OCR language is installed" if self.missing
                                      else "Windows OCR paused after a timeout")
            if self._worker is None:
                self._worker = _Worker()
            worker = self._worker
            future = worker.submit(fn, *args)
        try:
            return future.result(self.timeout)
        except FutureTimeout as exc:
            future.cancel()
            with self._lock:
                # The thread may be stuck in native code: abandon it, start fresh later.
                if self._worker is worker:
                    worker.retire()
                    self._worker = None
                    self._engine = None
                    self._retry_at = time.monotonic() + RETRY_AFTER_TIMEOUT
            raise WindowsOCRError(f"Windows OCR timed out after {self.timeout:g}s") from exc
        except WindowsOCRError:
            raise
        except Exception as exc:
            raise WindowsOCRError(f"Windows OCR failed: {exc}") from exc

    # Everything below runs on the worker thread.

    def _get_engine(self):
        if self._engine is not None:
            return self._engine
        try:
            import winrt.windows.foundation  # noqa: F401  (needed by the projections below)
            import winrt.windows.foundation.collections  # noqa: F401
            import winrt.windows.globalization  # noqa: F401
            import winrt.windows.graphics.imaging  # noqa: F401
            import winrt.windows.storage.streams  # noqa: F401
            from winrt.windows.media.ocr import OcrEngine
        except Exception as exc:
            self.missing = True
            self._unavailable = f"WinRT OCR packages unavailable: {exc}"
            raise WindowsOCRError(self._unavailable) from exc
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            for language in OcrEngine.available_recognizer_languages:
                engine = OcrEngine.try_create_from_language(language)
                if engine is not None:
                    break
        if engine is None:
            self.missing = True
            self._retry_at = time.monotonic() + RETRY_WITHOUT_LANGUAGE
            raise WindowsOCRError("No Windows OCR language is installed")
        self.missing = False
        self._engine = engine
        return engine

    def _recognize(self, img: Image.Image) -> Tuple[str, List[Word]]:
        engine = self._get_engine()
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import Buffer

        size = img.size
        if not all(size):
            return "", []
        longest = max(size)
        ratio = min(max(1.0, min(self.upscale, UPSCALE_MAX_SIDE / longest)),
                    OcrEngine.max_image_dimension / longest)
        # Gray gives the same words as BGRA and is faster to copy and recognize.
        gray = img.convert("L")
        if ratio != 1:
            gray = gray.resize(tuple(max(1, int(v * ratio)) for v in size), Image.BICUBIC)
        raw = gray.tobytes()
        buffer = Buffer(len(raw))
        buffer.length = len(raw)
        memoryview(buffer)[:] = raw
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buffer, BitmapPixelFormat.GRAY8, gray.width, gray.height)
        result = engine.recognize_async(bitmap).get()

        scale_x, scale_y = size[0] / gray.width, size[1] / gray.height
        lines, words = [], []
        for number, line in enumerate(result.lines):
            lines.append(line.text)
            for word in line.words:
                left, top, right, bottom = _unrotate(
                    word.bounding_rect, result.text_angle, gray.size)
                words.append(make_word(
                    word.text,
                    (left * scale_x, top * scale_y, right * scale_x, bottom * scale_y),
                    number, size))
        return "\n".join(lines), words


def _unrotate(rect, angle: Optional[float], size) -> Tuple[float, float, float, float]:
    """Windows reports boxes after straightening the text; map one back onto the image."""
    left, top = rect.x, rect.y
    right, bottom = left + rect.width, top + rect.height
    if not angle:
        return left, top, right, bottom
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    cx, cy = size[0] / 2, size[1] / 2
    corners = [(cx + (x - cx) * cos - (y - cy) * sin, cy + (x - cx) * sin + (y - cy) * cos)
               for x in (left, right) for y in (top, bottom)]
    xs, ys = zip(*corners)
    return min(xs), min(ys), max(xs), max(ys)


windows_ocr = WindowsOCR()
