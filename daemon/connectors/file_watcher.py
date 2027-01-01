"""
Reseen — File Watcher Connector
Indexes documents as they are created or modified on the file system.
Supports: .txt, .md, .py, .js, .ts, .json, .pdf, .docx, .xlsx, .csv, .html
Scanned pages and pictures are read later, see page_reader.
"""
import hashlib, json, os, re, time, threading, logging
from pathlib import Path
from typing import List

import original_files
from config import config
from db import db
from privacy import privacy_engine
from .base import BaseConnector
from .page_reader import MAX_PAGES, PageReader, blank_key, pdf_lock

log = logging.getLogger("reseen.connector.files")

SUPPORTED_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".rst",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java", ".c", ".cpp", ".h",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".env",
    ".html", ".htm", ".css", ".scss",
    ".pdf", ".docx", ".xlsx", ".csv",
    ".log",
}
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

MAX_FILE_SIZE_MB = 10
MAX_PICTURE_SIZE_MB = 50
LARGEST_MB = {".pdf": 200}   # a scan is heavy, and read page by page
EVERY = 30                   # seconds between two looks at the folders
TRIES = 3                    # times a refused file is read before waiting for it, or for the rules, to change
FEW_CHARACTERS = 50          # below it, a page that shows something else is a scan
MAX_TEXT_SIZE = 10 * 1024 * 1024
MAX_PDF_PAGES = 4096


def clean_pdf_text(text: str) -> str:
    """PDFium marks a word cut at the end of a line with 0x02. Put the word back together, so that it can be found."""
    text = text.replace("\r\n", "\n")
    text = re.sub(r"(?<=[^\W\d_])\x02(?=[^\W\d_])", "", text)
    text = text.replace("\x02", "-")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


class FileWatcherConnector(BaseConnector):
    name = "file"

    def __init__(self, watch_dirs: List[str] = None, follow_settings: bool = False):
        super().__init__()
        self.watch_dirs  = watch_dirs or []
        self.follow_settings = follow_settings   # a folder removed in the settings is left at once
        self._thread     = None
        self._seen: dict = {}      # path -> what the folder says of it: date, size, birth
        self._known: dict = None   # capture id -> version of a file in the memory, see original_files
        self._tries: dict = {}     # path -> times it could not enter: an excluded word, a secret
        self._rules = None
        self._ignored: set = set()
        self.reader = PageReader(self._keep_picture)

    def is_available(self) -> bool:
        return bool(self.watch_dirs)

    def start(self):
        super().start()
        self._thread = threading.Thread(target=self._run, daemon=True, name="FileWatcher")
        self._thread.start()
        self.reader.start()

    def stop(self):
        super().stop()
        self.reader.stop()

    def _run(self):
        while self._running:
            try:
                if not self.follow_settings or config.get("connector_file_enabled", False):
                    for watch_dir in self.watch_dirs:
                        self._scan(Path(watch_dir))
            except Exception as e:
                log.debug("scan error: %s", type(e).__name__)
            for _ in range(EVERY // 2):
                time.sleep(2)
                if not self._running or (self.follow_settings and self._folders_changed()):
                    break

    def _folders_changed(self) -> bool:
        folders = original_files.chosen_folders()
        if folders == self.watch_dirs:
            return False
        try:
            original_files.apply_rights(folders)
        except Exception as e:
            log.error("Folder rights could not be applied: %s", type(e).__name__)
            return False                   # tried again in two seconds
        self.watch_dirs = folders
        self._known, self._seen = None, {}
        return True

    # ── What is known already ─────────────────────────────

    def _load(self):
        """Files of the memory, so that a start reads again only what changed meanwhile."""
        self._known, self._by_path, self._by_id, self._by_bytes = {}, {}, {}, {}
        self._ignored = db.ignored_files()
        for entry in original_files.known_files():   # oldest first: the latest version has the path
            self._add(entry)
            if entry.get("pages_to_read"):
                self.reader.add_document(entry["id"], entry["pages_to_read"])

    def _add(self, entry: dict):
        self._known[entry["id"]] = self._by_path[original_files.key(entry["file_path"])] = entry
        if entry.get("file_id"):
            self._by_id.setdefault((entry["file_id"], entry.get("file_born")), set()).add(entry["id"])
        if entry.get("file_sha256"):
            self._by_bytes.setdefault(entry["file_sha256"], set()).add(entry["id"])

    def _entries(self, ids) -> list:
        """Oldest first. An index may keep a number that has changed since: the entry itself decides."""
        return [self._known[i] for i in sorted(ids or ()) if i in self._known]

    def _moved(self, entries: list, path: str, now: dict, sha: str = None):
        """The same file under another name or in another place: its results follow it, nothing is read again."""
        original_files.note([entry["id"] for entry in entries], path, now, sha)
        for entry in entries:
            former = original_files.key(entry["file_path"])
            if self._by_path.get(former) is entry:
                del self._by_path[former]
            entry.update({"file_path": path, **now})
            self._add(entry)
            if entry.get("pages_to_read"):
                self.reader.add_document(entry["id"], self._still_to_read(entry["id"]))

    @staticmethod
    def _still_to_read(capture_id: int) -> list:
        row = db.get_capture(capture_id)
        return original_files.details(row).get("pages_to_read") or [] if row else []

    def _recognize(self, path: str, now: dict):
        """(True when this file needs no reading, its fingerprint when it was computed)."""
        current = self._by_path.get(original_files.key(path))
        if current and original_files.unchanged(current, now):
            return True, None
        same = [entry for entry in self._entries(self._by_id.get((now["file_id"], now["file_born"])))
                if original_files.same_file(entry, now)]
        elsewhere = [entry for entry in same if original_files.key(entry["file_path"]) != original_files.key(path)]
        # A second name of the same file (a hard link) is left to be read as a copy.
        there = original_files.look_at(elsewhere[-1]["file_path"]) if elsewhere else None
        if elsewhere and not (there and original_files.same_file(now, there)):
            if not original_files.allowed_name(path):
                return True, None
            self._moved(elsewhere, path, {})
            if any(original_files.unchanged(entry, now) for entry in same):
                return True, None
        sha = original_files.fingerprint(path)
        for entry in reversed(self._entries(self._by_bytes.get(sha))):
            here = original_files.key(entry["file_path"]) == original_files.key(path)
            if here or (self._gone(entry) and original_files.allowed_name(path)):   # saved again as it was, or moved to another disk
                self._moved([entry], path, now, sha)
                return True, sha
        # Removed from the memory under another name: it stays out.
        return db.known_file("bytes:" + sha) == 0, sha

    def _gone(self, entry: dict) -> bool:
        """Its file left a folder that can still be looked at. A disk that is unplugged proves nothing."""
        path = entry["file_path"]
        if not any(os.path.isdir(folder) and original_files.followed(path, [folder]) for folder in self.watch_dirs):
            return False
        now = original_files.look_at(path)
        return not now or not (original_files.same_file(entry, now) or original_files.same_bytes(entry, path, now))

    # ── One look at a folder ──────────────────────────────

    def _scan(self, directory: Path):
        if not directory.is_dir() or privacy_engine.private_mode:
            return
        if self._known is None:
            self._load()
        rules = (db.get_privacy_zones(), config.get("blacklisted_apps", []))
        if rules != self._rules:
            for path in self._tries:       # what was refused may be allowed now
                self._seen.pop(path, None)
            self._rules, self._tries = rules, {}
        directory = directory.resolve()
        for entry in original_files.walk(directory):
            if privacy_engine.private_mode or (self._thread and not self._running):
                return
            suffix = os.path.splitext(entry.name)[1].lower()
            if suffix not in SUPPORTED_EXTENSIONS and suffix not in PICTURES:
                continue
            try:
                listed = entry.stat(follow_symlinks=False)
                signature = (listed.st_mtime_ns, listed.st_size, getattr(listed, "st_birthtime_ns", 0))
                if self._seen.get(entry.path) == signature or \
                        listed.st_size > LARGEST_MB.get(suffix, MAX_PICTURE_SIZE_MB if suffix in PICTURES else MAX_FILE_SIZE_MB) * 1024 * 1024:
                    continue
                if not Path(entry.path).resolve(strict=True).is_relative_to(directory):
                    continue
                if self._look(Path(entry.path)):
                    self._seen[entry.path] = signature
            except OSError:
                continue  # moved or locked while scanning

    def _look(self, path: Path) -> bool:
        """True when there is nothing more to do for this file until it changes."""
        before = original_files.look_at(path)
        if not before:
            return False
        picture = path.suffix.lower() in PICTURES
        if picture and blank_key(path, before) in self._ignored:
            return True
        done, sha = self._recognize(str(path), before)
        if done:
            return True
        if picture:
            self.reader.add_picture(str(path), before)
            return True
        content, pages, left_out = self._contents(path)
        if original_files.look_at(path) != before:
            return False
        if len(content) > MAX_TEXT_SIZE or not (content.strip() or pages):
            return True
        if self._store(path, content, before, sha, pages, left_out) is not None:
            return True
        if privacy_engine.private_mode:
            return False
        self._tries[str(path)] = self._tries.get(str(path), 0) + 1
        return self._tries[str(path)] >= TRIES

    def _store(self, path: Path, content: str, now: dict, sha: str, pages=(), left_out: int = 0):
        original = {**now, "file_sha256": sha}
        if pages:
            original["pages_to_read"] = list(pages)
        if left_out:
            original["pages_left_out"] = left_out
        former = self._by_path.get(original_files.key(path))
        if pages and former and not former.get("file_id"):
            # Read by an earlier version of the app, which left its scanned pages aside.
            digest = hashlib.sha256(f"file\0{os.path.normcase(os.path.abspath(path))}\0{content}".encode()).hexdigest()
            if known := db.known_file(digest):
                with db.conn() as c:
                    c.execute("UPDATE captures SET source_metadata=json_set(source_metadata,'$.pages_to_read',json(?),"
                              "'$.pages_left_out',?) WHERE id=?", (json.dumps(list(pages)), left_out, known))
                self._remember(known, str(path), original)
                return known
        stored = self.ingest(content, {
            "timestamp":   int(time.time()),
            "file_mtime":  now["file_mtime_ns"] // 10**9,
            "app_name":    "FileSystem",
            "title":       path.name,
            "url":         "",
            "source_type": "file",
            "tags":        self._tags(path),
            "file_path":   str(path),
            "file_type":   path.suffix.lower().lstrip("."),
            "_original":   original,
        })
        if stored:
            self._remember(stored, str(path), original)
        return stored

    def _remember(self, capture_id: int, path: str, original: dict):
        row = db.get_capture(capture_id)
        known = original_files.details(row) if row else {}
        if not isinstance(known.get("file_path"), str):
            return
        if not known.get("file_id") and original_files.key(known["file_path"]) == original_files.key(path):
            original_files.note([capture_id], path, {k: original[k] for k in ("file_id", "file_born", "file_mtime_ns", "file_size")},
                                original["file_sha256"])   # read by an earlier version of the app
            known.update(original)
        entry = {**known, "id": capture_id}
        self._add(entry)
        if entry.get("pages_to_read"):
            self.reader.add_document(capture_id, entry["pages_to_read"])

    def _keep_picture(self, path: str, now: dict, text: str):
        """Called by the reader, for a picture of a followed folder."""
        if text and original_files.look_at(path) == now:
            self._store(Path(path), text, now, original_files.fingerprint(path))
        elif not text:
            db.ignore_file(blank_key(path, now))

    def _contents(self, path: Path):
        """(text, scanned pages still to be read, pages that will not be)."""
        if path.suffix.lower() != ".pdf":
            return self._extract(path), [], 0
        text, scanned = self._read_pdf(path)
        return text, scanned[:MAX_PAGES], max(0, len(scanned) - MAX_PAGES)

    def _extract(self, path: Path) -> str:
        try:
            suffix = path.suffix.lower()
            if suffix == ".pdf":
                return self._extract_pdf(path)
            if suffix == ".docx":
                return self._extract_docx(path)
            if suffix in (".xlsx", ".csv"):
                return self._extract_table(path)
            # Plain text / code
            return path.read_text(encoding="utf-8", errors="ignore")
        except Exception as e:
            log.debug("extract error: %s", type(e).__name__)
            return ""

    def _extract_pdf(self, path: Path) -> str:
        return self._read_pdf(path)[0]

    def _read_pdf(self, path: Path):
        """The text of each page, and the pages that show something without saying it: scans, mostly."""
        try:
            import pypdfium2
        except ImportError:
            log.warning("pypdfium2 is not installed: PDF files are skipped")
            return "", []
        try:
            with pdf_lock:
                document = pypdfium2.PdfDocument(str(path))
                try:
                    if len(document) > MAX_PDF_PAGES:
                        return "", []
                    pages, scanned = [], []
                    size = 0
                    for number, page in enumerate(document, 1):
                        try:
                            text = page.get_textpage()
                            try:
                                size += text.count_chars()
                                if size > MAX_TEXT_SIZE:
                                    return "", []
                                pages.append(clean_pdf_text(text.get_text_bounded()))
                            finally:
                                text.close()
                            if len("".join(pages[-1].split())) < FEW_CHARACTERS and self._shows_more(page):
                                scanned.append(number)
                        finally:
                            page.close()
                finally:
                    document.close()
            return "\f".join(pages), scanned
        except Exception as e:
            log.debug("PDF extract: %s", type(e).__name__)
            return "", []

    @staticmethod
    def _shows_more(page) -> bool:
        from pypdfium2 import raw
        return any(raw.FPDFPageObj_GetType(raw.FPDFPage_GetObject(page, i)) != raw.FPDF_PAGEOBJ_TEXT
                   for i in range(min(raw.FPDFPage_CountObjects(page), 200)))

    def _extract_docx(self, path: Path) -> str:
        try:
            import docx
            doc = docx.Document(str(path))
            return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except ImportError:
            log.debug("python-docx not installed — DOCX skipped")
            return ""
        except Exception as e:
            log.debug("DOCX extract: %s", type(e).__name__)
            return ""

    def _extract_table(self, path: Path) -> str:
        try:
            import csv, io
            if path.suffix.lower() == ".csv":
                text = path.read_text(encoding="utf-8", errors="ignore")
                reader = csv.reader(io.StringIO(text))
                return "\n".join(", ".join(row) for row in reader)
            # xlsx → convert to csv text
            try:
                import openpyxl
                wb   = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
                rows = []
                total = 0
                try:
                    for ws in wb.worksheets:
                        for row in ws.iter_rows(values_only=True):
                            line = ", ".join(str(c) if c is not None else "" for c in row)
                            total += len(line) + 1
                            if total > MAX_TEXT_SIZE:
                                return ""
                            rows.append(line)
                finally:
                    wb.close()
                return "\n".join(rows)
            except ImportError:
                return ""
        except Exception as e:
            log.debug("table extract: %s", type(e).__name__)
            return ""

    def _tags(self, path: Path) -> list:
        tags = ["file"]
        suffix = path.suffix.lower()
        if suffix in (".py", ".js", ".ts", ".go", ".rs", ".java", ".c", ".cpp"):
            tags.append("code")
        elif suffix in (".md", ".txt", ".rst", ".docx"):
            tags.append("document")
        elif suffix == ".pdf":
            tags.append("document")
        elif suffix in (".json", ".yaml", ".yml", ".toml"):
            tags.append("config")
        elif suffix in (".html", ".htm"):
            tags.append("web")
        elif suffix in (".xlsx", ".csv"):
            tags.append("data")
        elif suffix in PICTURES:
            tags.append("image")
        return tags
