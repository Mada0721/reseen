"""
Reseen — Scanned pages and pictures of followed folders
A scan has pages without text. They are read with the same reader and the same shield as the screen,
one at a time, only while nobody uses the computer and it is not on battery. What is still to be read
is written with the document, so nothing is read twice and nothing is claimed to be read that was not.
"""
import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path

import idle
from db import db
from original_files import allowed_name, details, followed, look_at, unchanged

log = logging.getLogger("reseen.pages")

MAX_PAGES = 300          # pages read for one file; the others are counted as not read
DPI = 200                # tests/measure/scans.py: finer pages take longer and read no better
LONGEST = 3000           # pixels of the longest side, for a plan or a large photo
SMALLEST = 10_000        # pixels of a picture that may hold text
AT_ONCE = 16             # pages read, at most, before they are written
EMBEDDED = 2000          # the vector of a document says what its first characters mean, not more
PATIENCE = 600           # seconds before trying again when Windows cannot read any text
_WORD = re.compile(r"[^\W\d_]{3,}")

pdf_lock = threading.Lock()   # PDFium answers one thread at a time.


class Forbidden(Exception):
    """The page holds something the person excluded: the whole document leaves."""


class Unreadable(Exception):
    pass


class NoReader(Exception):
    pass


def blank_key(path, now) -> str:
    """Remembers a picture without text, by a digest: a folder of photos is read once."""
    return hashlib.sha256(f"blank\0{path}\0{now['file_mtime_ns']}\0{now['file_size']}".encode()).hexdigest()


def render(path, page: int):
    """The file is open only for this moment: its owner can still move or delete it."""
    import pypdfium2
    with pdf_lock:
        document = pypdfium2.PdfDocument(str(path))
        try:
            sheet = document[page - 1]
            try:
                width, height = sheet.get_size()
                scale = min(DPI / 72, LONGEST / max(width, height, 1))
                bitmap = sheet.render(scale=scale, grayscale=True)
                try:
                    return bitmap.to_pil().copy()
                finally:
                    bitmap.close()
            finally:
                sheet.close()
        finally:
            document.close()


def frames(path):
    """A photo upright, or each sheet of a fax or a scan kept as one TIFF."""
    from PIL import Image, ImageOps, ImageSequence
    with Image.open(path) as picture:
        if picture.width * picture.height < SMALLEST:
            return
        many = picture.format == "TIFF"
        for number, frame in enumerate(ImageSequence.Iterator(picture) if many else (picture,)):
            if number == MAX_PAGES:
                return
            frame.draft("L", (LONGEST, LONGEST)) if hasattr(frame, "draft") else None
            upright = ImageOps.exif_transpose(frame).convert("L")
            upright.thumbnail((LONGEST, LONGEST))
            yield upright


def read(image, name: str) -> str:
    """The text of one page without its secrets."""
    from ocr import ocr_engine
    from privacy import privacy_engine, shield_stats
    from redaction import Unsafe, contains_credentials, protect
    result = ocr_engine.extract(image)
    if result.engine is None:
        raise Unreadable() if ocr_engine.active_engine else NoReader()
    if result.text and not privacy_engine.private_mode and not privacy_engine.allows_text(result.text, "FileSystem"):
        raise Forbidden()
    try:
        safe = protect(None, result, ocr_engine.extract, ocr_engine.clean_text, "", name)
    except Unsafe as exc:
        shield_stats.dropped(exc.reason)
        raise Unreadable() from None
    if contains_credentials(safe.text):
        shield_stats.dropped("still_visible")
        raise Unreadable()
    if safe.counts:
        shield_stats.redacted(safe.counts)
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", safe.text).strip()


class PageReader:
    def __init__(self, keep_picture):
        self._keep_picture = keep_picture   # (path, identity, text) -> stored or refused
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._documents = {}                # capture id -> pages to read
        self._pictures = {}                 # path -> identity
        self._read = {}                     # what was read of the current document: page -> text, or None
        self._current = None
        self._written = 0

    # ── What there is to read ─────────────────────────────

    def add_document(self, capture_id: int, pages: list):
        with self._lock:
            self._documents[capture_id] = list(pages)

    def add_picture(self, path: str, now: dict):
        with self._lock:
            self._pictures[path] = now

    def waiting(self) -> int:
        with self._lock:
            return sum(map(len, self._documents.values())) + len(self._pictures)

    # ── When ──────────────────────────────────────────────

    def start(self):
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="ReseenPages")
            self._thread.start()

    def stop(self):
        self._stop.set()

    def _may_read(self) -> bool:
        from privacy import privacy_engine
        return not self._stop.is_set() and not privacy_engine.private_mode and idle.at_rest()

    def _run(self):
        while not self._stop.is_set():
            started, worked = time.monotonic(), False
            try:
                if self.waiting() and self._may_read():
                    worked = self.step()
                elif self._read:
                    self.write()
            except NoReader:
                self._stop.wait(PATIENCE)
            except Exception as exc:
                log.warning("A page could not be read: %s", type(exc).__name__)
                self._forget_current()
            if worked:
                idle.rest(self._stop, time.monotonic() - started, idle.QUIET)
            else:
                self._stop.wait(5)

    # ── One page ──────────────────────────────────────────

    def step(self) -> bool:
        """Reads one page or one picture. False when nothing is left."""
        with self._lock:
            if self._current not in self._documents:
                self._current = min(self._documents, key=lambda i: len(self._documents[i])) if self._documents else None
                self._read, self._written = {}, 0
            document = self._current
            pages = self._documents.get(document, [])
            path = None if document is not None else next(iter(self._pictures), None)
        if document is not None:
            self._page(document, pages)
            return True
        if path is None:
            return False
        self._picture(path)
        return True

    def _forget_current(self):
        with self._lock:
            self._documents.pop(self._current, None)
        self._current, self._read = None, {}

    def _page(self, document: int, pages: list):
        with db.conn() as c:
            row = c.execute("SELECT is_private, source_metadata FROM captures WHERE id=?", (document,)).fetchone()
        known = details(row) if row and not row["is_private"] else {}
        path = known.get("file_path")
        now = look_at(path) if path and followed(path) and allowed_name(path) else None
        if not pages or not now or not unchanged(known, now):
            self._forget_current()          # deleted, moved or changed: the next look at the folder says which
            return
        page = pages[0]
        try:
            text = read(render(path, page), Path(path).name)
        except Forbidden:
            self._forget_current()
            db.delete_capture(document)
            return
        except NoReader:
            raise
        except Exception as exc:            # a damaged page, or one whose secrets cannot be hidden for sure
            log.info("A scanned page stays unread: %s", type(exc).__name__)
            text = None
        self._read[page] = text
        with self._lock:
            self._documents[document] = pages[1:]
        # The first page can be found at once, then twice as many each time: a long book is not written 300 times.
        if len(self._read) >= min(AT_ONCE, max(1, self._written)) or not pages[1:]:
            self.write()

    def write(self):
        """Puts the pages read in their place in the text. Nothing already prepared for search is computed again."""
        from document_passages import slices
        from privacy import privacy_engine
        document, read_pages = self._current, self._read
        self._read = {}
        if not read_pages:
            return
        if privacy_engine.private_mode:     # nothing enters now: read again afterwards
            with self._lock:
                self._documents[document] = sorted({*read_pages, *self._documents.get(document, [])})
            return
        added = "\n".join(text for text in read_pages.values() if text)
        if added and not privacy_engine.allows_text(added, "FileSystem"):   # excluded while it was read
            self._forget_current()
            db.delete_capture(document)
            return
        with db.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT ocr_text, source_metadata FROM captures WHERE id=? AND is_private=0", (document,)).fetchone()
            if row:
                known, parts = details(row), (row["ocr_text"] or "").split("\f")
                left = [page for page in known.get("pages_to_read", []) if page not in read_pages]
                lost = int(known.get("pages_left_out") or 0) + sum(text is None for text in read_pages.values())
                for page, text in read_pages.items():
                    if text and page <= len(parts):
                        parts[page - 1] = "\n".join(filter(None, (parts[page - 1].strip(), text)))
                whole = "\f".join(parts)
                c.execute("UPDATE captures SET source_metadata=json_set(source_metadata,'$.pages_to_read',json(?),'$.pages_left_out',?) "
                          "WHERE id=?", (json.dumps(left), lost, document))
                if added:
                    same = whole[:EMBEDDED] == (row["ocr_text"] or "")[:EMBEDDED]
                    c.execute(f"UPDATE captures SET ocr_text=?{'' if same else ', embedding=NULL'} WHERE id=?", (whole, document))
                    ready = {text: tuple(vector) for text, *vector in c.execute(
                        "SELECT e.chunk_text, v.model, v.vector FROM embedding_chunks e JOIN text_vectors v "
                        "ON v.capture_id=e.capture_id AND v.part=e.id WHERE e.capture_id=?", (document,))}
                    c.execute("DELETE FROM embedding_chunks WHERE capture_id=?", (document,))
                    for offset, part in slices(whole):
                        key = c.execute("INSERT INTO embedding_chunks(capture_id,chunk_idx,chunk_text) VALUES(?,?,?)",
                                        (document, offset, part)).lastrowid
                        if part in ready:
                            c.execute("INSERT INTO text_vectors(capture_id,part,model,vector) VALUES(?,?,?,?)", (document, key, *ready[part]))
        self._written += len(read_pages)
        if not row:
            self._forget_current()
            return
        if added:
            db.passages.changed({document})
        with self._lock:
            if not self._documents.get(document):
                self._documents.pop(document, None)

    def _picture(self, path: str):
        with self._lock:
            now = self._pictures.pop(path)
        if look_at(path) != now or not followed(path) or not allowed_name(path):
            return
        try:
            texts = [read(image, Path(path).name) for image in frames(path)]
        except Forbidden:
            texts = []
        except NoReader:
            self.add_picture(path, now)
            raise
        except Exception as exc:
            log.info("A picture stays unread: %s", type(exc).__name__)
            texts = []
        text = "\f".join(texts)
        self._keep_picture(path, now, text if len(_WORD.findall(text)) >= 2 else "")
