"""
Reseen — Event-Driven Capture Trigger
Captures as soon as another window or another page has been opened, instead of waiting
for the timer. Runs in a thread of its own and never overlaps with the timer.
"""
import logging
import threading
from typing import Callable, Optional

from screen_windows import clean_title, screen_windows

log = logging.getLogger("reseen.events")

POLL_SECS = 0.25


class EventCaptureTrigger:
    """Polls the active window: cheaper than a system hook, which needs a message loop."""

    def __init__(self, on_trigger: Callable[[str], None]):
        self._on_trigger = on_trigger
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last = None

    def start(self):
        if self._thread:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="ReseenEventTrigger")
        self._thread.start()
        log.info("Event-driven capture trigger started.")

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(POLL_SECS):
            try:
                self._check()
            except Exception as exc:
                log.debug("EventTrigger: %s", type(exc).__name__)

    def _check(self):
        window = next(iter(screen_windows.targets(every_monitor=False)), None)
        page = window and (window.hwnd, clean_title(window.title))
        if page == self._last or window and not screen_windows.settled(window):
            return
        self._last = page
        if window:
            self._on_trigger("window_or_page_change")
