"""
Reseen — Local visual search
Finds a screenshot from a description of what it showed, without any text in it.
SigLIP 2 (int8 ONNX) runs on this computer. Indexing is a low-priority background
thread; both encoders load on demand and leave memory after a short idle time.
"""
import io
import ctypes
import hashlib
import json
import re
import half_words
import logging
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import psutil
from PIL import Image

import model_store
from idle import rest
import pictures
from feed_identity import item_key
from picture_match import locate
from compact_vectors import CompactVectors
from config import config
from db import db
from vault import read_picture, sqlite3

log = logging.getLogger("reseen.visual")

# Stored with every vector. Change it with the model or the views: old vectors are then redone.
PREVIOUS_ID = f"siglip2-base-patch16-224-int8@{model_store.VISUAL_REVISION[:7]}+center+pictures"
MODEL_ID = PREVIOUS_ID + "+frames"
EARLIER_ID = PREVIOUS_ID.removesuffix("+pictures")   # the whole screen only: used until it is redone
DIMENSIONS = 768
IMAGE_SIZE = 224      # preprocessor_config.json: bilinear, rescale 1/255, mean = std = 0.5
CENTER_MARGIN = 0.2
TEXT_LENGTH = 64      # fixed padding: the text vector is read at the last position
BUSY_REST = 19        # seconds of rest for each second of work while the computer is used
VISION_THREADS = 1    # runs on the calling thread, so it inherits its low priority
TEXT_THREADS = 4
EYES_THREADS = 4      # for the picture of someone who waits: never held back by the indexing
VISION_IDLE_S = 60
TEXT_IDLE_S = 300
RESCAN_S = 3600
GONE = -1             # a row in memory that another one replaced

# SigLIP cosines are low, and some images score higher than others on any text.
# Subtracting what each image scores on these neutral prompts removes that bias.
NEUTRAL_PROMPTS = [
    "une capture d'écran", "a screenshot", "une image", "an image", "une page web", "a web page",
    "une fenêtre", "a photo", "du texte", "some text", "un objet", "something",
]
# Calibrated with tests/benchmark_visual_search.py on generated scenes.
MIN_SCORE = 0.015
RELATIVE_SCORE = 0.5
# Measured with tests/measure/clues/run_visual.py. Below them, results are only suggestions.
SURE_PICTURE = 0.955  # two pictures this close show the same thing, even without a located area
SURE_LOOK = 0.03      # a description this far above the neutral prompts
WORDS = 0.18          # what words can add to a likeness, and to one that is already nearly certain
WORDS_SURE = 0.06
SAME_PICTURE = 0.06   # sightings of one picture stay this close to the best of them
DISTINCT = 5          # sources a long run of sightings must never push out


COLOUR = re.compile(r"\b(?:(?:light|dark|bright|pale)[ -])?(?:red|green|blue|yellow|orange|purple|violet|pink|brown|black|white|gr[ae]y|"
                    r"rouges?|vert(?:e?s?)|bleue?s?|jaunes?|orangée?s?|violet(?:te)?s?|noire?s?|blanc(?:he)?s?|"
                    r"grise?s?)\b(?:[ -](?:clair|foncé)e?s?\b)?", re.IGNORECASE)


def _unit(vectors: np.ndarray) -> np.ndarray:
    return vectors / np.maximum(np.linalg.norm(vectors, axis=-1, keepdims=True), 1e-12)


class _Lazy:
    """Loads a value on first use and drops it after an idle delay."""

    def __init__(self, load, idle_s):
        self._load, self._idle_s = load, idle_s
        self._lock = threading.RLock()
        self._value = None
        self._used = 0.0

    def use(self, action):
        with self._lock:
            if self._value is None:
                self._value = self._load()
                self._schedule(self._idle_s)
            try:
                return action(self._value)
            finally:
                self._used = time.monotonic()

    def _schedule(self, delay):
        timer = threading.Timer(delay, self._expire)
        timer.daemon = True
        timer.start()

    def _expire(self):
        with self._lock:
            if self._value is None:
                return
            left = self._used + self._idle_s - time.monotonic()
            if left > 0:
                self._schedule(left + 0.1)
            else:
                self._value = None

    @property
    def loaded(self) -> bool:
        return self._value is not None


class SiglipEncoder:
    """Text and image vectors in the same space."""

    def __init__(self):
        self._vision = _Lazy(self._load_vision, VISION_IDLE_S)
        self._eyes = _Lazy(lambda: self._load_vision(EYES_THREADS), VISION_IDLE_S)
        self._text = _Lazy(self._load_text, TEXT_IDLE_S)
        self._neutral = None

    @staticmethod
    def _folder() -> Path:
        folder = model_store.find(model_store.VISUAL_MODEL, model_store.VISUAL_FILES)
        if folder is None:
            raise RuntimeError("Visual model missing")
        return folder

    def _load_vision(self, threads=VISION_THREADS):
        return model_store.open_session(
            self._folder() / "onnx" / "vision_model_int8.onnx", threads)

    def _load_text(self):
        from tokenizers import Tokenizer

        folder = self._folder()
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=TEXT_LENGTH)
        tokenizer.enable_padding(length=TEXT_LENGTH, pad_id=0, pad_token="<pad>")
        return tokenizer, model_store.open_session(
            folder / "onnx" / "text_model_int8.onnx", TEXT_THREADS)

    def encode_image(self, image: Image.Image, centre_too: bool = True, eyes=None) -> np.ndarray:
        """Mean of the whole screen and its centre, so a drawing inside a page still counts."""
        image, eyes = image.convert("RGB"), eyes or self._eyes
        if not centre_too:
            return self._view(image, (0, 0, *image.size), eyes)
        width, height = image.size
        margin = CENTER_MARGIN
        centre = (int(width * margin), int(height * margin),
                  int(width * (1 - margin)), int(height * (1 - margin)))
        return _unit(np.mean([self._view(image, box, eyes) for box in ((0, 0, width, height), centre)], axis=0))

    def _view(self, image: Image.Image, box, eyes) -> np.ndarray:
        view = image.resize((IMAGE_SIZE, IMAGE_SIZE), Image.BILINEAR, box=box)
        pixels = np.asarray(view, dtype=np.float32) / 127.5 - 1.0
        feed = {"pixel_values": pixels.transpose(2, 0, 1)[None]}
        return _unit(eyes.use(lambda s: s.run(["pooler_output"], feed)[0][0]))

    def encode_screen(self, image: Image.Image, boxes=None) -> np.ndarray:
        """One row for the screen, then one for each picture in it (`boxes`): a small photo is
        lost once a whole page is reduced to 224 pixels."""
        image = image.convert("RGB")
        if boxes is None:
            boxes = pictures.find_pictures(image)
        return np.array([self.encode_image(image, centre_too=not boxes, eyes=self._vision),
                         *(self._view(image, box, self._vision) for box in boxes)])

    def encode_text(self, texts: list[str]) -> np.ndarray:
        def run(loaded):
            tokenizer, session = loaded
            # SigLIP 2 was trained on lowercase text; tokenizer.json does not do it.
            ids = np.array([item.ids for item in
                            tokenizer.encode_batch([text.lower() for text in texts])], dtype=np.int64)
            return session.run(["pooler_output"], {"input_ids": ids})[0]
        return _unit(self._text.use(run))

    def query_vector(self, query: str) -> np.ndarray:
        """Vector whose product with an image is its score above the neutral prompts. A colour is easily
        remembered wrong: half of the score ignores it."""
        if self._neutral is None:
            self._neutral = self._neutral_vector()
        plain = " ".join(COLOUR.sub(" ", query).split())
        texts = [query, plain] if plain and plain != " ".join(query.split()) else [query]
        return self.encode_text(texts).mean(axis=0) - self._neutral


    def _neutral_vector(self) -> np.ndarray:
        """Always the same for a model and these prompts, and longer to make than the first question itself."""
        name = "visual_neutral:" + hashlib.sha256("|".join((MODEL_ID, *NEUTRAL_PROMPTS)).encode()).hexdigest()[:16]
        with db.conn() as c:
            row = c.execute("SELECT value FROM settings WHERE key=?", (name,)).fetchone()
        if row:
            return np.frombuffer(bytes.fromhex(row[0]), np.float32)
        vector = self.encode_text(NEUTRAL_PROMPTS).mean(axis=0).astype(np.float32)
        with db.conn() as c:
            c.execute("DELETE FROM settings WHERE key LIKE 'visual_neutral:%'")
            c.execute("INSERT INTO settings(key,value) VALUES(?,?)", (name, vector.tobytes().hex()))
        return vector


class VectorIndex:
    """Image vectors in memory while searches happen, one byte for each dimension; float16 on disk."""

    def __init__(self):
        self._rows = _Lazy(self._load, TEXT_IDLE_S)
        self._added = []
        self._added_lock = threading.Lock()

    def _load(self):
        with self._added_lock:
            self._added.clear()   # already committed, so the queries below return them
        models = (MODEL_ID, EARLIER_ID, PREVIOUS_ID)
        with db.conn() as c:
            c.row_factory = None
            count = c.execute("SELECT coalesce(sum(length(embedding)),0) FROM visual_embeddings WHERE model IN (?,?,?)",
                              models).fetchone()[0] // (2 * DIMENSIONS)
            rows = [np.empty(0, dtype=np.int64), CompactVectors(DIMENSIONS, count)]
            found = c.execute("SELECT capture_id, embedding FROM visual_embeddings WHERE model IN (?,?,?)", models)
            while part := found.fetchmany(1000):
                self._append(rows, [(key, np.frombuffer(blob, np.float16).reshape(-1, DIMENSIONS)) for key, blob in part])
        return rows

    @staticmethod
    def _append(rows, added):
        """added: (capture, one row for the screen and one for each of its pictures)."""
        begin, vectors = len(rows[0]), np.vstack([part for _, part in added]).astype(np.float32)
        if begin + len(vectors) > rows[1].room:
            rows[1].reserve(begin + len(vectors) + 1000, begin)
        rows[1].write_rows(begin, vectors)
        rows[0] = np.concatenate([rows[0], np.repeat(np.array([key for key, _ in added], dtype=np.int64),
                                                     [len(part) for _, part in added])])

    def add(self, capture_id: int, vectors: np.ndarray):
        """vectors: one row for the screen and one for each of its pictures."""
        with self._added_lock:
            if not self._rows.loaded and len(self._added) > 500:
                self._added.clear()   # nobody searches: the next load reads the database
            self._added.append((capture_id, np.atleast_2d(vectors)))

    def rank(self, query: np.ndarray, allowed: np.ndarray | None = None, least: float = MIN_SCORE):
        """(ids, scores) by decreasing score, down to `least`."""
        def run(rows):
            with self._added_lock:
                added = self._added[:]
                self._added.clear()
            if added:
                # Replaces what an earlier version, or a load made meanwhile, had for them.
                latest = dict(added)
                rows[0][np.isin(rows[0], list(latest))] = GONE
                self._append(rows, list(latest.items()))
            ids, vectors = rows
            keep = ids != GONE
            if allowed is not None:
                keep &= np.isin(ids, allowed)
            chosen, scores = vectors.nearest(np.flatnonzero(keep), query, least)
            order = np.argsort(-scores)
            # A screen counts once, for the part of it that fits best.
            order = order[np.sort(np.unique(ids[chosen[order]], return_index=True)[1])]
            return ids[chosen[order]], scores[order]
        return self._rows.use(run)


class VisualIndexer:
    """One background thread. The database says what is missing, so it can always resume."""

    def __init__(self, encoder, index):
        self.encoder, self.index = encoder, index
        self._queue = deque()
        self._failed = set()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._scanned_at = None
        self._error = None
        self._count = (0.0, 0)

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="visual-index", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def enqueue(self, capture_id: int):
        """Constant time, called from the capture loop."""
        if capture_id and config.get("visual_search_enabled", False):
            self._queue.appendleft(capture_id)
            self._wake.set()

    def pause_reason(self) -> str | None:
        if not config.get("visual_search_enabled", False):
            return "disabled"
        if not model_ready():
            return "model_missing"
        if config.get("private_mode", False):
            return "private_mode"
        if config.get("pause_on_battery", True):
            try:
                battery = psutil.sensors_battery()
            except Exception:
                battery = None
            if (battery and not battery.power_plugged
                    and battery.percent < config.get("battery_threshold", 20)):
                return "battery"
        return "error" if self._error else None

    def scan(self) -> int:
        """Queue every visible capture with an image that has no vector yet, newest first."""
        with db.conn() as c:
            done = {row[0] for row in c.execute(
                "SELECT capture_id FROM visual_embeddings WHERE model=?", (MODEL_ID,))}
            wanted = [row[0] for row in c.execute(
                "SELECT id FROM captures WHERE is_private=0 AND image_path<>'' ORDER BY id DESC")]
        just_added, self._queue = self._queue, deque(
            i for i in wanted if i not in done and i not in self._failed)
        self._queue.extendleft(just_added)   # index_one ignores duplicates
        self._scanned_at = time.monotonic()
        return len(self._queue)

    @staticmethod
    def _picture(capture_id: int):
        for last_try in (False, True):
            with db.conn() as c:
                row = c.execute(
                    "SELECT image_path FROM captures WHERE id=? AND is_private=0 AND image_path<>''",
                    (capture_id,)).fetchone()
            if row is None:
                return None
            try:
                with Image.open(io.BytesIO(read_picture(row["image_path"]))) as image:
                    return image.convert("RGB")
            except FileNotFoundError:
                if last_try:   # the first time, it may have just been replaced by its compressed copy
                    raise

    def index_one(self, capture_id: int) -> bool:
        with db.conn() as c:
            if c.execute("SELECT 1 FROM visual_embeddings WHERE capture_id=? AND model=?",
                         (capture_id, MODEL_ID)).fetchone():
                return False
        try:
            picture = self._picture(capture_id)
            if picture is None:
                return False
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            log.debug("Capture %s has no readable image: %s", capture_id, exc)
            self._failed.add(capture_id)
            return False
        boxes = pictures.find_pictures(picture)
        # A video or feed can change completely without changing URL or title.
        vectors = self.encoder.encode_screen(picture, boxes)
        with db.conn() as c:
            # The capture can be deleted or hidden while its image is being encoded.
            stored = c.execute(
                "INSERT OR REPLACE INTO visual_embeddings(capture_id,model,embedding) "
                "SELECT id,?,? FROM captures WHERE id=? AND is_private=0 AND image_path<>''",
                (MODEL_ID, sqlite3.Binary(vectors.astype(np.float16).tobytes()), capture_id)).rowcount
        if stored:
            self.index.add(capture_id, vectors)
        return bool(stored)

    def _run(self):
        try:   # THREAD_PRIORITY_LOWEST: captures and the interface always go first
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentThread.restype = ctypes.c_void_p
            kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), -2)
        except (AttributeError, OSError):
            pass
        while not self._stop.is_set():
            pause = self.pause_reason()
            if pause:
                if pause in ("disabled", "model_missing"):
                    self._queue.clear()
                    self._scanned_at = None   # captures made meanwhile were not queued
                self._stop.wait(60 if pause == "error" else 5)
                self._error = None
                continue
            capture_id = None
            started = time.monotonic()
            try:
                if self._scanned_at is None or (
                        not self._queue and started - self._scanned_at > RESCAN_S):
                    self.scan()
                if self._queue:
                    capture_id = self._queue.popleft()
                    self.index_one(capture_id)
            except Exception as exc:
                log.warning("Visual indexing paused: %s", exc)
                self._error = str(exc)
                if capture_id:
                    self._queue.append(capture_id)
                continue
            if capture_id is None:
                self._wake.wait(30)
                self._wake.clear()
            else:
                rest(self._stop, time.monotonic() - started, BUSY_REST)

    def status(self) -> dict:
        pause = self.pause_reason()
        checked, count = self._count
        if time.monotonic() - checked > 5 or not checked:
            with db.conn() as c:
                count = c.execute("SELECT COUNT(*) FROM visual_embeddings").fetchone()[0]
            self._count = (time.monotonic(), count)
        return {"state": pause or ("indexing" if self._queue else "ready"),
                "indexed": count, "pending": len(self._queue), "failed": len(self._failed),
                "error": self._error}


encoder = SiglipEncoder()
index = VectorIndex()
indexer = VisualIndexer(encoder, index)
start, stop, enqueue = indexer.start, indexer.stop, indexer.enqueue


def model_ready() -> bool:
    return model_store.find(model_store.VISUAL_MODEL, model_store.VISUAL_FILES) is not None


def available() -> bool:
    return bool(config.get("visual_search_enabled", False)) and model_ready()


def search(query: str, limit: int = 20, start_ts: int | None = None,
           end_ts: int | None = None, app_filter: str | None = None) -> list[dict]:
    """Visible captures that look like the description, best first. Empty when nothing does."""
    if not query or not query.strip() or limit < 1 or not available():
        return []
    vector = encoder.query_vector(query.strip())
    return _rank(vector, limit, start_ts, end_ts, app_filter)


def looks(description: str, ids) -> dict[int, float]:
    """Among these captures, those that look like the description. From 1 up, the likeness is convincing."""
    if not description.strip() or not len(ids) or not available():
        return {}
    found, scores = index.rank(encoder.query_vector(description.strip()), np.asarray(ids, dtype=np.int64))
    return {int(i): float(s) / SURE_LOOK for i, s in zip(found, scores) if s >= scores[0] * RELATIVE_SCORE}


def saved_region(capture_id, box):
    row = db.get_capture(capture_id)
    if not row or row["is_private"]:
        raise FileNotFoundError()
    path = row["image_path"] or row["thumbnail_path"]
    if not path:
        raise FileNotFoundError()
    with Image.open(io.BytesIO(read_picture(path))) as frame:
        left, top, right, bottom = box
        if not (0 <= left <= right - 8 <= frame.width - 8 and
                0 <= top <= bottom - 8 <= frame.height - 8):
            raise ValueError()
        region = frame.crop(box).convert("RGB")
        region.thumbnail((640, 640))
        if min(region.size) < 8:
            raise ValueError()
        return region


def _locate(image, hit):
    try:
        with Image.open(io.BytesIO(read_picture(hit["image_path"]))) as frame:
            if frame.width * frame.height <= 20_000_000:
                hit["area"] = locate(image, frame)
    except (OSError, ValueError, Image.DecompressionBombError):
        hit["has_image"] = False


def _site_filter(url):
    """Use only the saved HTTP host. Keep independent subdomains separate by default."""
    try:
        parsed = urlsplit(url or "")
        if parsed.scheme not in ("http", "https") or parsed.username is not None:
            return ""
        host = (parsed.hostname or "").rstrip(".").removeprefix("www.")
        host = host.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        return ""
    if not re.fullmatch(r"[a-z0-9.-]{1,253}", host):
        return ""
    for primary, alias in (("youtube.com", "youtu.be"), ("x.com", "twitter.com")):
        if any(host == name or host.endswith("." + name) for name in (primary, alias)):
            return primary
    return host


def similar(image: Image.Image, limit=30, start_ts=None, end_ts=None, query="", tag="all",
            exclude_id=None, exclude_sites=(), order="relevance"):
    """Rank the query against full frames and stored regions without indexing it.
    "earliest": every sighting of the picture found, over the whole index, the oldest first."""
    if limit < 1 or not available():
        return []
    clues = list(dict.fromkeys(re.findall(r"[^\W_]+", half_words.fold(query))))[:12]
    vector = encoder.encode_image(image)
    limits = dict(start_ts=start_ts, end_ts=end_ts, app_filter=None, by_image=True, tag=tag,
                  exclude_id=exclude_id, exclude_sites=set(exclude_sites))

    def credit(hit):
        """Which words of the query the capture holds, and what they add to its likeness."""
        hit["area"] = None
        hit["matched"], hit["approximate"] = [], []
        if not clues:
            return 0.0
        text = " ".join((hit[field] or "")[:12000] for field in
                        ("window_title", "app_name", "ocr_text"))
        words = set(re.findall(r"[^\W_]+", half_words.fold(text)))
        for clue in clues:
            if clue in words:
                hit["matched"].append(clue)
            elif 5 <= len(clue) <= 24 and any(
                    word[0] == clue[0] and abs(len(word) - len(clue)) <= 1
                    and half_words.distance(clue, word, 1) == 1 for word in words):
                hit["matched"].append(clue)
                hit["approximate"].append(clue)
        return (len(hit["matched"]) - 0.4 * len(hit["approximate"])) / len(clues)

    hits = _rank(vector, max(200 if clues else 60, limit), **limits)
    closest = hits[0] if hits else None
    worth = {hit["id"]: credit(hit) for hit in hits}
    if clues:
        # Keep the original cosine separate. Stable sorting preserves ties.
        weight = WORDS_SURE if closest and closest["score"] >= SURE_PICTURE - 0.02 else WORDS
        hits.sort(key=lambda hit: hit["score"] + weight * worth[hit["id"]], reverse=True)
    if order == "earliest" and hits:
        # The best sighting says how alike they are; all of them are then read in the order of time.
        best = hits[0] if hits[0]["score"] >= closest["score"] - SAME_PICTURE else closest
        hits = _rank(vector, limit, **limits, least=best["score"] - SAME_PICTURE,
                     oldest=lambda hit: credit(hit) >= worth[best["id"]])
    else:
        # Preserve the strongest sighting and still allow browsing repeated appearances.
        first, rest, seen = [], [], set()
        for hit in hits:
            key = item_key(hit)
            if len(first) < DISTINCT and (not key or key not in seen):
                first.append(hit)
                seen.add(key)
            else:
                rest.append(hit)
        if closest and closest not in first and not (item_key(closest) and item_key(closest) in seen):
            # A wrong word can favour other pictures: it never hides the closest one.
            rest.remove(closest)
            rest.insert(0, first.pop())
            first.append(closest)
        hits = first + rest
    with ThreadPoolExecutor(4, "ReseenLocate") as together:
        list(together.map(lambda hit: _locate(image, hit), hits[:min(5, limit)]))
    # Decoding can take time. Recheck visibility and retention before returning.
    if not hits:
        return []
    with db.conn() as c:
        paths = {row[0]: row[1] for row in c.execute(
            "SELECT id,image_path FROM captures WHERE +is_private=0 AND id IN ("
            + ",".join("?" * len(hits)) + ")", [hit["id"] for hit in hits])}
    if exclude_id is not None:
        source = db.get_capture(exclude_id)
        if not source or source["is_private"] or not (source["image_path"] or source["thumbnail_path"]):
            return []
    visible = [hit for hit in hits if hit["has_image"] and paths.get(hit["id"]) == hit["image_path"]]
    return visible[:limit]


def _rank(vector, limit, start_ts, end_ts, app_filter, by_image=False, tag="all", exclude_id=None,
          exclude_sites=(), least=MIN_SCORE, oldest=None):
    """The first visible captures within these limits, best first. With `oldest`, those it accepts,
    in the order of time. No run of sightings of one item ends the search before other sources."""
    allowed = None
    if start_ts is not None or end_ts is not None:
        with db.conn() as c:
            c.row_factory = None
            allowed = np.array(c.execute(
                "SELECT id FROM captures WHERE is_private=0 AND timestamp BETWEEN ? AND ?",
                (start_ts or 0, end_ts if end_ts is not None else 2 ** 62)).fetchall(), dtype=np.int64).reshape(-1)
    if by_image:
        # Image/image cosine values are higher than text/image values.
        # Heuristic for suggestions, never evidence of an exact match.
        least = max(least, 0.5)
    ids, scores = index.rank(vector, allowed, least) if least != MIN_SCORE else index.rank(vector, allowed)
    results, sources = [], set()
    with db.conn() as c:
        if oldest:
            ids, scores = _by_time(c, ids, scores)
        # The database has the last word: deleted and private captures drop out here.
        for begin in range(0, len(ids), 200):
            batch = {int(i): float(s) for i, s in zip(ids[begin:begin + 200], scores[begin:begin + 200])}
            rows = {row["id"]: dict(row) for row in c.execute(
                "SELECT id,timestamp,app_name,window_title,url,source,image_path,thumbnail_path,"
                "ocr_text,tags,importance_score FROM captures "
                f"WHERE +is_private=0 AND image_path<>'' AND id IN ({','.join('?' * len(batch))})", list(batch))}
            for capture_id, score in batch.items():
                if by_image and score < least:
                    if oldest:
                        continue
                    return results
                if capture_id == exclude_id:
                    continue
                row = rows.get(capture_id)
                if row is None or (app_filter and
                                   app_filter.lower() not in (row["app_name"] or "").lower()):
                    continue
                if by_image:
                    row["site_filter"] = _site_filter(row["url"])
                    if row["site_filter"] and row["site_filter"] in exclude_sites:
                        continue
                if tag != "all":
                    try:
                        tags = json.loads(row["tags"] or "[]")
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(tags, list) or tag not in tags:
                        continue
                source = item_key(row) or capture_id
                if by_image and not oldest and len(results) >= limit and source in sources:
                    continue
                if by_image and not Path(row["image_path"]).is_file():
                    continue
                if not oldest and results and score < results[0]["score"] * RELATIVE_SCORE:
                    return results
                row["score"] = round(score, 4)
                if oldest and not oldest(row):
                    continue
                sources.add(source)
                results.append({**row,
                                "has_image": Path(row["image_path"] or row["thumbnail_path"] or "-").is_file()})
                if len(results) >= limit and (oldest or not by_image or len(sources) >= DISTINCT):
                    return results
    return results


def _by_time(c, ids, scores):
    """The same captures, oldest first, with the date the database has now."""
    known = dict(zip(ids.tolist(), scores.tolist()))
    taken = []
    keys = list(known)
    if len(keys) > 2000:   # the dates of all captures are read at once from their index
        taken = [tuple(row) for row in c.execute("SELECT timestamp,id FROM captures WHERE is_private=0") if row[1] in known]
        keys = []
    for begin in range(0, len(keys), 900):
        part = keys[begin:begin + 900]
        taken += [tuple(row) for row in c.execute(
            f"SELECT timestamp,id FROM captures WHERE +is_private=0 AND id IN ({','.join('?' * len(part))})", part)]
    taken.sort()
    return [key for _, key in taken], [known[key] for _, key in taken]


def convincing(hit) -> bool:
    """A picture found by a picture: the fragment is located in it, or nothing but it is that close."""
    return hit["area"] is not None or hit["score"] >= SURE_PICTURE


def covers_from(exclude_sites=()) -> int | None:
    """When the oldest picture that can be found was taken: nothing is known before it. What is hidden,
    deleted or left out does not count, not even for this date."""
    with db.conn() as c:
        for row in c.execute("SELECT c.timestamp,c.url,c.image_path FROM captures c "
                             "WHERE c.is_private=0 AND c.image_path<>'' AND EXISTS (SELECT 1 FROM visual_embeddings v "
                             "WHERE v.capture_id=c.id AND v.model IN (?,?,?)) ORDER BY c.timestamp",
                             (MODEL_ID, EARLIER_ID, PREVIOUS_ID)):
            if exclude_sites and _site_filter(row["url"]) in exclude_sites:
                continue
            if Path(row["image_path"]).is_file():
                return row["timestamp"]
    return None
