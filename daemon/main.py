"""
Reseen — Main Daemon
Orchestrates capture, OCR, vision, embeddings, storage, and the API server.
"""
from network_meter import network_meter
network_meter.install()  # before anything else can open a connection

import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")   # numpy would keep 700 MB aside for threads it never needs
import time
import signal
import socket
import threading
import logging
import sys
import schedule
import psutil
from pathlib import Path

from config import API_TOKEN_PATH, config, DATA_DIR, INGEST_TOKEN_PATH, get_ingest_token
# ── Logging ──────────────────────────────────────────────────────────────────
_LOG_PATH = DATA_DIR / "daemon.log"
_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(_LOG_PATH, encoding="utf-8"),
    ],
)
log = logging.getLogger("reseen.daemon")

import vault
import launch
launch.read()
try:
    from db import BACKGROUND, db
except vault.NeedsPassword as reason:
    log.info("The memory waits for its password: %s", reason)
    sys.exit(79)   # the interface asks for it
except vault.Locked as reason:
    log.error("The memory stays closed: %s", reason)
    sys.exit(78)   # the interface explains it
from capture import SceneSampler, preview, screen_capture
from capture_queue import CaptureQueue
from scroll import REMAINDER, ScrollFollower, signatures
from ocr import ocr_engine
import embeddings
from embeddings import embed_text, split_chunks
from clipboard_watcher import ClipboardWatcher
from privacy import privacy_engine, shield_stats, window_guard
from redaction import Unsafe, protect, redact_text
from app_context import get_active_window
from screen_windows import clean_title, screen_windows
from vision import vision_engine
import storage
import vector_upkeep
from recall import KINDS, clean_url
import visual_search
import half_words
import picture_files
from importance import compute_importance
from event_trigger import EventCaptureTrigger
from events import push as push_event
from idle import QUIET, RESTING, get_idle_seconds as idle_seconds

UNUSED = 180   # seconds after which a model is put down, once nobody is there

# ── Helpers ───────────────────────────────────────────────────────────────────

def is_battery_low() -> bool:
    try:
        battery = psutil.sensors_battery()
        if battery and not battery.power_plugged:
            return battery.percent < config.get("battery_threshold", 20)
    except Exception:
        pass
    return False


# ── Core capture + process pipeline ───────────────────────────────────────────

def process_capture(img, img_hash, app_name, window_title, url, monitor_id, ts,
                    meeting_mode=False, focused_text: str = "", background: bool = False,
                    scrolling: bool = False, queued: bool = False):
    """
    Full pipeline: OCR → Redaction → Vision → Embedding → Tags → Entities → Importance → Store.
    Shared by both the timer loop and the event trigger.
    scrolling: one of many pictures of a page, too many for the vision model.
    background: in front of another monitor while the person uses a different window.
    focused_text: exact text of the focused element, when a caller has it
                  (much cleaner than OCR for code editors, terminals, document editors).
    """
    # Keep the page, not its session or tracking parameters.
    try:
        url = clean_url(url)[0]
    except ValueError:
        url = None

    result = ocr_engine.extract(img)
    # Exclusions apply to what was really on screen, before any of it is masked.
    if not all(privacy_engine.allows_text(value, app_name)
               for value in (result.text, focused_text) if value):
        return
    text = result.text
    redactions = {}
    # An image without text is worth keeping only when it can be found by its look,
    # and only once the shield has checked that it holds no unread text.
    textless = False
    if config.get("blur_sensitive", True):
        try:
            safe = protect(None if meeting_mode else img, result, ocr_engine.extract,
                           ocr_engine.clean_text, focused_text, window_title, url)
        except Unsafe as exc:
            shield_stats.dropped(exc.reason)
            log.info("Capture dropped by the privacy shield: %s", exc.reason)
            return
        except Exception as exc:  # never let an error message carry screen content
            shield_stats.dropped("error")
            log.error("Privacy shield failed (%s); capture dropped", type(exc).__name__)
            return
        if safe.img is not None and safe.img is not img:
            # A hash of the original could confirm a guess of what was masked.
            img, img_hash = safe.img, screen_capture.image_to_hash(safe.img)
        text, focused_text, window_title, url = (
            safe.text, safe.focused_text, safe.window_title, safe.url)
        redactions = safe.counts
        textless = not meeting_mode and bool(result.engine) and visual_search.available()
    elif privacy_engine.should_capture(app_name, window_title, url)[0] and text.strip() and \
            not privacy_engine.should_store_screen(app_name, window_title, url, text, focused_text):
        shield_stats.dropped("redaction_disabled")
        return
    if not privacy_engine.should_store_screen(app_name, window_title, url, text, focused_text,
                                              textless=textless):
        return
    image_path = ""
    thumbnail_path = ""

    # Vision description (opt-in)
    vision_desc = None
    if config.get("vision_enabled", False) and not meeting_mode and not scrolling and img is not None:
        vision_desc = vision_engine.describe(img)
        if vision_desc:
            vision_desc = redact_text(vision_desc)
            log.debug("Vision description generated")

    # A pause can arrive while OCR or a description is still running.
    if queued and not config.get("capture_enabled", False):
        return
    if (queued or vision_desc) and not privacy_engine.should_store_screen(
            app_name, window_title, url, text, focused_text, vision_desc, textless):
        return
    if not meeting_mode:
        name = screen_capture.file_name(ts, monitor_id)
        image_path = str(screen_capture.save_image(img, name))
        thumbnail_path = str(screen_capture.save_thumbnail(img, name))

    # Tags + URLs (computed before embedding so tags are included in embed text)
    tags = ocr_engine.auto_tag(text, app_name, window_title, url or "")

    # Embedding: include all metadata so every field is semantically searchable.
    # Prefer UIAutomation text (exact, clean) over OCR (noisy) when available.
    primary_text = focused_text[:1600] if focused_text else text[:1600]
    embed_parts = [
        f"App: {app_name}",
        f"Window: {window_title}",
        f"URL: {url or ''}",
        f"Tags: {', '.join(tags)}",
        "",
        primary_text,
    ]
    if focused_text and text:
        # Append some OCR context too (catches on-screen elements not in focused area)
        embed_parts.append(text[:400])
    if vision_desc:
        embed_parts.append(f"\nVisual: {vision_desc[:400]}")
    search_text = "\n".join(embed_parts)
    embedding = embed_text(search_text) if search_text.strip() else None


    # Importance score (preliminary — no view count yet)
    draft_capture = {
        "ocr_text":   text,
        "image_path": image_path,
        "embedding":  embedding,
        "tags":       tags,
    }
    importance = compute_importance(draft_capture)

    # Store
    if queued and (not config.get("capture_enabled", False) or
                   not privacy_engine.should_capture(app_name, window_title, url)[0]):
        for path in filter(None, (image_path, thumbnail_path)):
            Path(path).unlink(missing_ok=True)
        return
    capture_id = db.insert_capture({
        "timestamp":         ts,
        "app_name":          app_name,
        "window_title":      window_title,
        "url":               url,  # never one merely written on the page
        "image_path":        image_path,
        "thumbnail_path":    thumbnail_path,
        "image_hash":        img_hash,
        "ocr_text":          text,
        "vision_description":vision_desc or "",
        "embedding":         embedding,
        "tags":              tags,
        "source":            "screen",
        "monitor_id":        monitor_id,
        "importance_score":  importance,
        "source_metadata":   BACKGROUND if background else None,
    })

    if not capture_id:   # already stored: nothing refers to these files
        for path in filter(None, (image_path, thumbnail_path)):
            Path(path).unlink(missing_ok=True)
        return
    if capture_id:
        visual_search.enqueue(capture_id)
        shield_stats.redacted(redactions)
        log.debug(f"Captured #{capture_id} [{app_name}] {len(text)} chars, score={importance}")
        # Parts of the page, for a finer search: their vectors wait for a quiet moment
        if text and len(text) > 200:
            try:
                db.insert_chunks(capture_id, [{"chunk_idx": i, "chunk_text": part}
                                              for i, part in enumerate(split_chunks(text))])
            except Exception as e:
                log.debug(f"Parts not stored: {type(e).__name__}")
        # Push real-time status event to SSE subscribers
        try:
            stats = db.get_stats()
            push_event("capture", {
                "capture_id":      capture_id,
                "app_name":        app_name,
                "window_title":    window_title,
                "today_captures":  stats["today_captures"],
                "total_captures":  stats["total_captures"],
                "private_mode":    False,
                "capture_enabled": True,
            })
        except Exception:
            pass


# ── Capture cycle ─────────────────────────────────────────────────────────────

_capturing = threading.Lock()  # the timer and the trigger must not store the same page twice


def read_pending(img, **details):
    # A pause or an exclusion may have come after the picture entered the queue.
    if config.get("capture_enabled", False) and privacy_engine.should_capture(
            details["app_name"], details["window_title"], details["url"])[0]:
        process_capture(img, screen_capture.image_to_hash(img), queued=True, **details)


pending = CaptureQueue(read_pending)
follower = ScrollFollower()


def capture_allowed() -> bool:
    if not config.get("capture_enabled", True) or privacy_engine.private_mode:
        return False
    if not ocr_engine.can_read():
        return False   # its secrets could not be found, nor the page
    return not (is_battery_low() and config.get("pause_on_battery", True))


def send(img, window, title, url, **more) -> bool:
    return pending.put(img, app_name=window.app, window_title=title, url=url, monitor_id=window.monitor,
                       ts=int(time.time()), meeting_mode=privacy_engine.is_meeting_mode(window.app), **more)


def capture_cycle():
    """Look at the active window, and at the front window of each other monitor."""
    if not capture_allowed():
        return
    if not _capturing.acquire(blocking=False):
        return
    try:
        for window in screen_windows.targets(config.get("capture_all_monitors", True)):
            capture_window(window)
    finally:
        _capturing.release()


def capture_window(window):
    if not screen_windows.settled(window):
        return
    title = clean_title(window.title)
    refused, url = window_guard.check(window.hwnd, window.app, window.title)
    if refused or not privacy_engine.should_capture(window.app, title, url)[0]:
        return
    page = (window.app, title, url)
    if not screen_capture.due(window.monitor, page, window.active):
        return
    img = screen_windows.grab(window)
    # Another page may have been opened while the picture was taken.
    if img is None or not screen_windows.unchanged(window) or window_guard.check(
            window.hwnd, window.app, window.title) != (False, url):
        return
    if not screen_capture.changed(window.monitor, page, img):
        return
    rows = signatures(img)
    if follower.knows(page) and follower.fresh(page, rows).max() < REMAINDER:
        return  # already kept while it was scrolled
    if send(img, window, title, url, background=not window.active):
        follower.keep(page, rows)
        if window.active and not privacy_engine.is_meeting_mode(window.app):
            screen_capture.seed(page, preview(img))
    else:
        screen_capture.retry(window.monitor)


_VIDEO = next(kind for kind in KINDS if kind.key == "video")


def video_page(page):
    """Use the same player and site vocabulary as search, including local players."""
    app, _, url = page
    return app in _VIDEO.processes or any(pattern.strip("%") in (url or "").lower()
                                          for pattern in _VIDEO.urls)


class ScrollWatch:
    """Looks at the active page many times a second while it is being used, so that what
    is scrolled past between two looks of the timer is kept too."""

    FAST, SLOW, STILL, AWAY = 0.1, 0.25, 0.8, 60   # seconds; still, away: no mouse nor keyboard for that long
    CERTAIN = 5.0          # a page that seems not to change at all is photographed again after this long

    def __init__(self):
        self._window = None    # what `_page` was read from
        self._page = None      # (app, title, address), or None when it must not be captured
        self._read_at = 0.0
        self._glance = None
        self._hurry = False    # the person moves through the page faster than it is looked at
        self._sampled = float("-inf")
        self._surveyed = None  # the whole page as it was then, seen from far
        self._last_probe = float("-inf")
        self._scenes = SceneSampler()

    def _reset(self):
        self._window = self._page = self._glance = None
        self._scenes.reset()
        screen_capture.take_seed(None)
        follower.stop()

    def run(self):
        started = 0.0
        while True:
            pause = self.FAST if follower.busy or self._hurry else self.SLOW
            time.sleep(max(0.02, pause - (time.monotonic() - started)) if started else pause)
            started, self._hurry = time.monotonic(), False
            try:
                self.step()
            except Exception as exc:
                log.debug("ScrollWatch: %s", type(exc).__name__)

    def step(self):
        if not config.get("event_capture_enabled", True) or not capture_allowed() or pending.full:
            self._reset()
            return
        now = time.monotonic()
        idle = idle_seconds()
        if idle > self.AWAY:
            follower.stop()   # a terminal may scroll by itself for hours
        passive = idle > self.STILL and not follower.busy
        if passive and now - self._last_probe < 0.5:
            return
        self._last_probe = now
        window = next(iter(screen_windows.targets(every_monitor=False)), None)
        if window is None or not screen_windows.settled(window) or privacy_engine.is_meeting_mode(window.app):
            self._reset()
            return
        title = clean_title(window.title)
        if self._window != (window.hwnd, title) or now - self._read_at > 1:
            self._window, self._page, self._read_at = (window.hwnd, title), self._read(window, title), now
        # The first picture of a page is taken by the timer or the trigger.
        if self._page is None or not follower.knows(self._page):
            follower.stop()
            return
        video = video_page(self._page)
        if passive and (not video and idle > 5 or len(pending) >= 6):
            return
        initial = screen_capture.take_seed(self._page)
        if initial is not None:
            self._scenes.remember(self._page, initial)
        if follower.busy or follower.jumped:
            self._glance = None   # it moves: no need to ask
        else:
            glance = (self._page, screen_windows.glance(window))
            still = glance == self._glance and glance[1] is not None
            if still and now - self._sampled < (2 if idle > 5 else 0.5):
                return   # nothing moved since the last picture
            self._glance = glance
            # A recommendation outside both bands can change without moving either one: the whole page is
            # looked at from far. A video may be drawn where that look finds nothing.
            surveyed = (self._page, screen_windows.survey(window)) if still and not video else (None, None)
            if surveyed[1] is not None and surveyed == self._surveyed and now - self._sampled < self.CERTAIN:
                return
            self._surveyed = surveyed
        img = screen_windows.grab(window)
        if img is None:
            return
        self._sampled = now
        # A previous picture can be emitted by the scroll detector on its next call.
        # Validate before it is buffered, including looks that yield nothing this time.
        if not screen_windows.unchanged(window) or self._read(window, title) != self._page:
            self._reset()
            return
        pictures = [] if passive else follower.look(self._page, img, now)
        self._hurry = follower.jumped and idle <= self.STILL   # a video jumps too, but nobody touches anything
        scene = None
        if not pictures and not follower.busy and len(pending) < 6:
            scene = self._scenes.candidate(self._page, img, now, config.get("capture_interval_ms", 2000) / 1000)
            if scene is not None:
                pictures = [img]
        if pictures and not capture_allowed():
            self._reset()
            return
        for picture in pictures:
            if send(picture, window, title, self._page[2], scrolling=True):
                if scene is not None:
                    self._scenes.accepted(self._page, scene)
                    if not video:
                        follower.keep(self._page, signatures(picture))
                else:
                    self._scenes.remember(self._page, preview(picture))

    @staticmethod
    def _read(window, title):
        refused, url = window_guard.check(window.hwnd, window.app, window.title)
        allowed = not refused and privacy_engine.should_capture(window.app, title, url)[0]
        return (window.app, title, url) if allowed else None


def on_event_trigger(reason: str):
    """Called by EventCaptureTrigger once another window or page is settled."""
    if config.get("event_capture_enabled", True):
        capture_cycle()


# ── Clipboard handler ─────────────────────────────────────────────────────────

def on_clipboard_change(content: str):
    app_name, _, _ = get_active_window()
    if not config.get("clipboard_enabled", False) or not privacy_engine.should_store_text(content, app_name):
        return
    entry_id = db.insert_clipboard({
        "timestamp": int(time.time()),
        "content":   content,
        "app_name":  app_name,
    })
    if entry_id:
        log.debug(f"Clipboard #{entry_id}: {len(content)} chars")


# ── Maintenance ───────────────────────────────────────────────────────────────

def run_maintenance():
    if not config.get("auto_purge", True):
        return
    retention = config.get("retention_days", 30)
    if not retention:
        return  # kept forever
    try:
        db.delete_old_captures(retention)
        db.delete_old_clipboard(retention)
    except Exception as exc:  # the next hour tries again
        log.error("Expired captures could not be deleted: %s", type(exc).__name__)


def close_every_file():
    """What an earlier version left readable, then what an older key still opens."""
    vault.encrypt_pictures()
    vault.finish_renewal(others=[INGEST_TOKEN_PATH])


def run_storage_limit():
    try:
        db.remove_unused_files()
        storage.enforce_limit()
    except Exception as exc:  # never stop the capture loop for a cleanup
        log.error("Storage limit could not be applied: %s", type(exc).__name__)


# ── API server ────────────────────────────────────────────────────────────────

def _take_port(listener, port, patience: float = 15) -> bool:
    """The service of a window that was just closed may need a moment to leave."""
    end = time.monotonic() + patience
    while True:
        try:
            listener.bind(("127.0.0.1", port))
            return True
        except OSError:
            if time.monotonic() >= end:
                return False
            time.sleep(.3)


# Someone who starts Reseen waits for its window. What can wait starts after the window has its answers.
answering = threading.Event()


def once_answering(run, *args):
    def later():
        answering.wait(30)
        run(*args)
    return later


def start_api_server():
    import uvicorn
    daemon_dir = os.path.dirname(os.path.abspath(__file__))
    project_dir = os.path.abspath(os.path.join(daemon_dir, ".."))
    if project_dir not in sys.path:
        sys.path.insert(0, project_dir)
    from api.main import app
    # Settings reads these files directly, before any request would create them.
    get_ingest_token()
    if API_TOKEN_PATH.exists():
        vault.shred(API_TOKEN_PATH)
    port = config.get("api_port", 47891)
    os.environ["RESEEN_API_PORT"] = str(port)   # read by the agent tools
    # Nobody else may listen at the same address, and no header may pretend to come from elsewhere.
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    if not _take_port(listener, port):
        log.error("Port %s is used by another program: Reseen stops", port)
        os._exit(3)   # capturing on, with no window able to show or stop it, would be worse
    log.info(f"API server on port {port}")
    threading.Timer(1, answering.set).start()    # the window has received its first answers
    uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, proxy_headers=False)).run([listener])


# ── Entry point ───────────────────────────────────────────────────────────────

def _check_startup_warnings():
    """Log actionable warnings at startup so the user knows what's degraded."""
    engine = ocr_engine.active_engine
    if engine:
        log.info(f"OCR engine: {engine}")
    else:
        log.warning(
            f"No text reader (mode: {ocr_engine.mode}): nothing is captured. "
            "Add text recognition to a language in Windows Settings > Time & language, "
            "or install Tesseract (https://github.com/UB-Mannheim/tesseract/wiki)."
        )


def main():
    log.info("Reseen daemon starting…")
    network_meter.start_sampling()
    db.readers = 4
    try:
        launch.protect_process()
    except Exception as exc:
        log.warning("This process could not be closed to other programs: %s", type(exc).__name__)
    _check_startup_warnings()

    if hidden := db.hide_own_windows():
        log.info("Captures of Reseen itself set aside: %d", hidden)

    # Clipboard watcher
    clipboard = ClipboardWatcher(on_change=on_clipboard_change, wanted=lambda: config.get("clipboard_enabled", False)
                                 and not privacy_engine.private_mode)
    clipboard.start()

    # Event-driven capture
    pending.start()
    threading.Thread(target=ScrollWatch().run, daemon=True, name="ReseenScroll").start()
    event_trigger = EventCaptureTrigger(on_trigger=on_event_trigger)
    event_trigger.start()  # on_event_trigger follows the setting, so a change applies at once

    # Connector manager (multi-source ingestion)
    try:
        from connector_manager import connector_manager
        connector_manager.build()
        connector_manager.start_all()
    except Exception as e:
        log.error(f"Connector manager failed to start: {e}")

    # Captures past their date leave within the hour, and first those that expired while the computer was off.
    threading.Thread(target=once_answering(run_maintenance), daemon=True, name="ReseenRetention").start()
    schedule.every().hour.do(run_maintenance)
    schedule.every(10).minutes.do(run_storage_limit)

    # API server thread
    api_thread = threading.Thread(target=start_api_server, daemon=True)
    api_thread.start()
    threading.Thread(target=once_answering(visual_search.start), daemon=True).start()
    threading.Thread(target=once_answering(picture_files.start), daemon=True).start()
    threading.Thread(target=once_answering(half_words.prepare, db.conn, db.path), daemon=True, name="ReseenWords").start()
    threading.Thread(target=once_answering(close_every_file), daemon=True, name="ReseenVault").start()

    def warm_local_embeddings():
        try:
            if embeddings._get_model() is None:
                log.warning("No cached embedding model available; text search remains available.")
        except Exception as exc:
            log.warning("Local embedding model unavailable: %s", exc)

        try:   # or the first question would wait for every vector to be read
            db.vectors.prepare(db.conn)
            db.passages.prepare(db.conn)
        except Exception as exc:
            log.warning("Vectors could not be read ahead: %s", type(exc).__name__)

        wanted, pause = (lambda: True), 1   # older memories soon, then only what quiet moments allow
        while True:
            try:
                vector_upkeep.run(db, pause, wanted)
            except Exception as exc:
                log.error("Memories could not be prepared for search: %s", type(exc).__name__)
            wanted, pause = (lambda: idle_seconds() >= RESTING), QUIET
            if wanted():   # the first page seen when they come back loads it again
                embeddings.release(UNUSED)
            time.sleep(30)
            while not wanted():
                time.sleep(10)

    threading.Thread(target=once_answering(warm_local_embeddings), daemon=True).start()

    # Graceful shutdown
    def shutdown(signum, frame):
        log.info("Shutting down…")
        clipboard.stop()
        visual_search.stop()
        picture_files.stop()
        event_trigger.stop()
        try:
            from connector_manager import connector_manager
            connector_manager.stop_all()
        except Exception:
            pass
        sys.exit(0)

    signal.signal(signal.SIGINT,  shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    answering.wait(30)
    log.info("Capture loop started")

    while True:
        try:
            capture_cycle()
            schedule.run_pending()
        except Exception as e:
            log.error(f"Cycle error: {e}", exc_info=True)
        time.sleep(max(1.0, config.get("capture_interval_ms", 2000) / 1000.0))


def end_with(pid: int):
    """Stops this service when the app that started it is gone, whatever ended it."""
    try:
        psutil.Process(pid).wait()
    except psutil.Error:
        pass  # already gone
    log.info("The app is closed: the service stops.")
    launch.stop_now()


if __name__ == "__main__":
    parent = os.environ.get("RESEEN_PARENT_PID", "")
    if parent.isdigit():
        threading.Thread(target=end_with, args=(int(parent),), daemon=True).start()
    main()
