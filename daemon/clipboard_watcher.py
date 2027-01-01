"""
Reseen — Clipboard Watcher
Monitors clipboard for new content and indexes it automatically.
"""
import ctypes
import os
import time
import threading
from typing import Callable, Optional

try:
    import pyperclip
    if os.name == "nt":
        pyperclip.set_clipboard("windows")   # else it asks which system this is, through a command
    PYPERCLIP_AVAILABLE = True
except ImportError:
    PYPERCLIP_AVAILABLE = False


def _changes() -> Optional[int]:
    """How many times the clipboard changed, told by Windows without opening it."""
    return ctypes.windll.user32.GetClipboardSequenceNumber() if os.name == "nt" else None


class ClipboardWatcher:
    """Reads the clipboard only while `wanted` says so, and never what was copied before."""

    def __init__(self, on_change: Callable[[str], None], poll_interval: float = 0.8,
                 wanted: Callable[[], bool] = lambda: True):
        self._on_change = on_change
        self._wanted = wanted
        self._poll_interval = poll_interval
        self._last_content: Optional[str] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False

    def start(self):
        if not PYPERCLIP_AVAILABLE:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)

    def _run(self):
        self._seen, self._on = None, False
        while self._running:
            try:
                self._look()
            except Exception:
                pass
            time.sleep(self._poll_interval)

    def _look(self):
        if not self._wanted():
            self._on, self._last_content = False, None
            return
        seen = _changes()
        if self._on and seen is not None and seen == self._seen:
            return
        started, self._on = self._on, True
        content = pyperclip.paste() if started or seen is None else None
        self._seen = seen
        if not started:   # what is there was copied before it was allowed
            self._last_content = content
        elif content and content != self._last_content:
            self._last_content = content
            if self._is_meaningful(content):
                self._on_change(content)

    def _is_meaningful(self, content: str) -> bool:
        """Filter out trivial clipboard content."""
        if len(content) < 3:
            return False
        if len(content) > 50_000:
            return False  # Skip huge pastes (binary/encoded)
        # Skip if it looks like a file path with no other content
        if content.count('\n') == 0 and content.startswith(('C:\\', '/', '~')):
            return len(content) > 50  # Only save long paths
        return True
