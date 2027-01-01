"""
Reseen — What the memory covers, and why a search may find nothing
Counts, times and causes only, never a title. A cause is given only when it was recorded: the capture
turned off, a low battery, the app closed. A period that stays unexplained is said to be so. An excluded
or private window is one of them: naming it would reveal that something was there.
"""
import json
import logging
import threading
import time

import psutil

import embeddings
from compact_vectors import size_of
from config import config
from db import db
from privacy import privacy_engine, shield_stats
from sessions import day_start
from storage import used_bytes
from text_vectors import FIRST_MODEL
from vector_upkeep import SIZE

log = logging.getLogger("reseen.coverage")

GAP = 15 * 60
LOOK, WRITE = 15, 120        # seconds between two looks, and between two notes on the disk
SILENCE = 5 * 60             # no note for so long: the app was closed, or the computer slept
MOST, OLDEST = 400, 90 * 86400
LATEST = 2000
SHORT = 2 * 86400            # in a longer period, one pause explains little
KEY = "coverage"
VISIBLE = "FROM captures WHERE is_private=0"


# ── Periods without capture, as they happen ───────────────

def _not_capturing() -> str:
    if not config.get("capture_enabled", True) or privacy_engine.private_mode:
        return "paused"
    try:
        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    low = battery and not battery.power_plugged and battery.percent < config.get("battery_threshold", 20)
    return "battery" if low and config.get("pause_on_battery", True) else ""


def _recorded(c) -> dict:
    """What was noted since the memory was last emptied."""
    found = dict(c.execute("SELECT key,value FROM settings WHERE key IN (?,'cleared_at')", (KEY,)).fetchall())
    try:
        notes = json.loads(found.get(KEY) or "{}")
        periods = [(int(a), int(b), str(why)) for a, b, why in notes.get("periods", [])]
        beat = int(notes.get("beat", 0))
    except (ValueError, TypeError, AttributeError):
        return {"beat": 0, "periods": []}
    cleared = int(found.get("cleared_at") or 0)
    return {"beat": beat, "periods": [(max(a, cleared), b, why) for a, b, why in periods if b > cleared]}


class Watch:
    """Notes when nothing is captured and why, in the encrypted database."""

    def __init__(self):
        self._stop = threading.Event()
        self._thread = None
        self._state = None
        self._written = 0

    def start(self):
        if not self._thread:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="ReseenCoverage")
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread = None

    def _run(self):
        while not self._stop.is_set():
            try:
                self.look(int(time.time()))
            except Exception as exc:   # never stop for a note
                log.debug("Coverage was not noted: %s", type(exc).__name__)
            self._stop.wait(LOOK)

    def look(self, now: int):
        state = _not_capturing()
        if state == self._state and 0 <= now - self._written < WRITE:
            return
        with db.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            notes = _recorded(c)
            beat, periods = notes["beat"], notes["periods"]
            if beat and now - beat > SILENCE:
                periods.append((beat, now, "closed"))
            elif beat and self._state and now > beat:   # what was going on until now
                last = periods[-1] if periods else None
                if last and last[2] == self._state and last[1] >= beat:
                    periods[-1] = (last[0], now, self._state)
                else:
                    periods.append((beat, now, self._state))
            periods = [period for period in periods if period[1] > now - OLDEST][-MOST:]
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                      (KEY, json.dumps({"beat": now, "periods": periods})))
        self._state, self._written = state, now


watch = Watch()


def _known_gaps(c, now: int) -> list:
    """The recorded periods, up to now."""
    notes = _recorded(c)
    periods = notes["periods"]
    if notes["beat"] and now > notes["beat"] and watch._state and now - notes["beat"] <= SILENCE:
        periods = [*periods, (notes["beat"], now, watch._state)]
    joined = []
    for start, end, why in periods:
        if joined and joined[-1][2] == why and start - joined[-1][1] <= SILENCE:
            joined[-1] = (joined[-1][0], end, why)
        else:
            joined.append((start, end, why))
    return joined


def _cause(known: list, start: int, end: int, but: tuple = ()):
    """((from, to, reason), seconds in common) for the recorded period that covers the most of this one."""
    common = lambda period: min(period[1], end) - max(period[0], start)
    longest = max((period for period in known if period[2] not in but), key=common, default=None)
    return (longest, common(longest)) if longest and common(longest) > 0 else (None, 0)


# ── What is kept ──────────────────────────────────────────

def _unindexed(c) -> int:
    """Captures whose text is found by its words, not yet by its meaning, among the latest: the oldest are
    prepared first (vector_upkeep.py), and reading a whole memory for a count would take seconds."""
    earlier = SIZE if embeddings.VECTORS == FIRST_MODEL else -1     # written by an earlier version, and still read
    return c.execute(f"SELECT count(*) FROM (SELECT id,embedding,ocr_text FROM captures WHERE +is_private=0 "
                     f"ORDER BY id DESC LIMIT {LATEST}) n WHERE coalesce(length(embedding),0)<>? AND ocr_text<>'' "
                     "AND NOT EXISTS (SELECT 1 FROM text_vectors WHERE capture_id=n.id AND part=0 AND model=? AND length(vector)=?)",
                     (earlier, embeddings.VECTORS, size_of(embeddings.DIMENSIONS))).fetchone()[0]


def _kept_days() -> int:
    return config.get("retention_days", 30) if config.get("auto_purge", False) else 0


def today(now: int | None = None) -> dict:
    now = int(now or time.time())
    with db.conn() as c:
        rows = c.execute("SELECT timestamp,app_name FROM captures WHERE source='screen' AND is_private=0 "
                         "AND timestamp BETWEEN ? AND ? ORDER BY timestamp", (day_start(now), now)).fetchall()
        total, oldest = c.execute("SELECT COUNT(*),MIN(timestamp) FROM captures").fetchone()
        known, unindexed = _known_gaps(c, now), _unindexed(c)
    times = [row["timestamp"] for row in rows]
    apps = {}
    for row in rows:
        apps[row["app_name"] or ""] = apps.get(row["app_name"] or "", 0) + 1
    return {
        "capturing": bool(config.get("capture_enabled", True)) and not privacy_engine.private_mode,
        "private_mode": privacy_engine.private_mode,
        "captures": len(times), "first": times[0] if times else None, "last": times[-1] if times else None,
        "gaps": _between(times, known)[-8:],
        "apps": sorted(({"name": name, "captures": n} for name, n in apps.items() if name),
                       key=lambda app: -app["captures"])[:6],
        "total": total, "oldest": oldest, "unindexed": unindexed,
        "dropped": shield_stats.snapshot()["today"]["dropped_total"],   # refused today by the privacy shield
        "excluded_apps": len(config.get("blacklisted_apps", [])),
        "excluded_sites": len(config.get("blacklisted_urls", [])),
        "storage_mb": round(used_bytes() / 1048576, 1), "limit_gb": config.get("max_storage_gb", 10),
        "retention_days": _kept_days(),
    }


def _between(times: list, known: list) -> list:
    """The long silences between these times, each with its cause when one was recorded for most of it."""
    gaps = []
    for a, b in zip(times, times[1:]):
        if b - a >= GAP:
            cause, common = _cause(known, a, b)
            gaps.append({"from": a, "to": b, **({"reason": cause[2]} if common >= (b - a) / 2 else {})})
    return gaps


def gaps(times: list, start: int | None = None, end: int | None = None, now: int | None = None) -> list:
    """The same for moments in their order. A period without any moment is one silence, up to now."""
    now = int(now or time.time())
    if not times and start is not None and end is not None:
        times = [start, min(end, now)]
    if not any(b - a >= GAP for a, b in zip(times, times[1:])):
        return []
    with db.conn() as c:
        known = _known_gaps(c, now)
    return _between(times, known)


def why(start: int | None = None, end: int | None = None, files: bool = False, meaning: str = "ready",
        now: int | None = None) -> dict:
    """The most likely cause of a search that found nothing: one reason, and what its sentence needs.
    start, end: the period that was asked, end excluded. files: documents were asked."""
    now = int(now or time.time())
    end = min(end or now, now)
    with db.conn() as c:
        since, last = c.execute(f"SELECT MIN(timestamp),MAX(timestamp) {VISIBLE}").fetchone()
        paused = _not_capturing() == "paused"
        if since is None:
            return {"reason": "empty", "paused": paused}
        kept = {"since": since, "days": _kept_days()}
        if start is not None:
            if end <= since:
                return {"reason": "before", **kept}
            nothing = not c.execute(f"SELECT 1 {VISIBLE} AND timestamp>=? AND timestamp<? LIMIT 1", (start, end)).fetchone()
            # The app is closed every night: that explains nothing when the day itself was kept.
            cause, common = _cause(_known_gaps(c, now), start, end, () if nothing else ("closed",)) \
                if nothing or end - start <= SHORT else (None, 0)
            if cause and common >= min(GAP, (end - start) / 2):
                return {"reason": cause[2], "from": cause[0], "to": cause[1], "going_on": cause[1] >= now - LOOK}
            if nothing and paused and last < start and end > now - SILENCE:
                return {"reason": "off", "last": last}
            if nothing:
                return {"reason": "nothing_then"}
        if files and not (config.get("connector_file_enabled", False) and config.get("connector_file_watch_dirs", [])):
            return {"reason": "files_off"}
        if paused and now - last > 3600:
            return {"reason": "off", "last": last}
        if meaning in ("missing", "damaged", "loading"):
            return {"reason": f"meaning_{meaning}"}
        if waiting := _unindexed(c):
            return {"reason": "indexing", "count": waiting}
    return {"reason": "since", **kept}
