"""
Reseen — Database Layer
SQLite with FTS5, vector storage, sessions, importance scoring.
"""
import json
import os
import threading
import time
import struct
import hashlib
from pathlib import Path
from typing import Optional, List, Dict
from contextlib import contextmanager, closing

import numpy as np

import embeddings
from compact_vectors import CompactVectors, pack, size_of
from config import DB_PATH, CAPTURES_DIR, config
from feed_identity import item_key
import half_words
import user_backup
import vault
from screen_windows import clean_title
from text_vectors import WATCHED, PassageVectors, TextVectors
from vault import sqlite3

SUPPORTED_SCHEMA_VERSION = 8
REQUIRED_V3_TABLES = {
    "captures", "embedding_chunks", "captures_fts", "clipboard_entries", "clipboard_fts",
    "settings", "privacy_zones", "entities", "capture_entities", "capture_views",
    "memory_feedback", "memory_proposals", "memory_proposal_evidence", "memory_objects",
    "memory_evidence", "memory_revisions", "agent_grants", "agent_access_log",
    "resume_notes", "file_deletion_queue", "projects", "project_captures",
}
REQUIRED_V3_TRIGGERS = {
    "captures_ai", "captures_ad", "captures_au", "clipboard_ai",
    "memory_capture_deleted",
}
REQUIRED_V3_COLUMNS = {
    "captures": {"id", "timestamp", "source", "is_private", "source_metadata"},
    "agent_grants": {"id", "scopes", "not_before", "source_types", "source_ids", "project_ids"},
    "memory_objects": {"id", "status", "certainty"},
    "memory_evidence": {"memory_id", "capture_id", "quote"},
    "memory_revisions": {"memory_id", "version", "certainty"},
}
REQUIRED_V4_TABLES = {"memory_revision_evidence"}
REQUIRED_V4_COLUMNS = {"memory_revisions": {"evidence_count"}}
REQUIRED_V5_TABLES = {"memory_change_proposals"}
BACKGROUND = '{"background": true}'   # source_metadata of a window that was visible but not in use
REQUIRED_V6_TABLES = {"visual_embeddings"}
REQUIRED_V6_COLUMNS = {"agent_grants": {"expires_at"}}
REQUIRED_V7_TABLES = {"agent_access_items", "import_origins"}
REQUIRED_V8_TABLES = {"text_vectors"}


# ── Type adapters ─────────────────────────────────────────

def adapt_list(lst):  return json.dumps(lst)
def convert_list(b):  return json.loads(b)

sqlite3.register_adapter(list, adapt_list)
sqlite3.register_converter("JSON", convert_list)


# ── Vector helpers ────────────────────────────────────────

def encode_vector(vec: List[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def page_of(row) -> Optional[tuple]:
    """What two captures of the same page have in common; None when a capture stands for itself."""
    if item := item_key(row):
        return item
    title = clean_title(row.get("window_title"))
    if (row.get("source") or "screen") == "screen" and title:
        return row.get("app_name"), title, row.get("url") or ""
    return None


def _within(app_filter=None, start_ts=None, end_ts=None, allowed_ids=None, allowed_source_types=None) -> tuple[str, list]:
    """The limits of a search as SQL conditions on captures c, each starting with AND."""
    sql, params = "", []
    for condition, value in ((" AND c.app_name LIKE ?", app_filter and f"%{app_filter}%"),
                             (" AND c.timestamp >= ?", start_ts), (" AND c.timestamp <= ?", end_ts)):
        if value:
            sql += condition
            params.append(value)
    if allowed_ids is not None:
        sql += f" AND c.id IN ({','.join('?' * len(allowed_ids))})"
        params += allowed_ids
    if allowed_source_types:
        sql += f" AND lower(coalesce(nullif(c.source,''),'screen')) IN ({','.join('?' * len(allowed_source_types))})"
        params += [source.lower() for source in allowed_source_types]
    return sql, params


MANY = 2000          # captures ranked at first for a search: enough unless a few pages fill them
LATEST = 10000        # for words found nearly everywhere, the latest captures ranked, besides those named after them
READING_S = 20        # how long a connection is kept open for the next question


# ── Database ──────────────────────────────────────────────

class Database:
    def __init__(self):
        self.path = DB_PATH
        self.prepared = {}   # what vector_upkeep has looked at already
        self.forgotten = 0   # changes each time something leaves the memory: an answer begun before is out of date
        user_backup.finish()
        vault.encrypt_database(self.path)
        vault.renew_database(self.path)
        self.vectors = TextVectors()
        self.passages = PassageVectors()
        self._watching = False
        self.readers = 0               # connections kept open between two questions: the service raises it
        self._readers = []
        self._readers_lock = threading.Lock()
        self._zones = None             # the rules are read several times for each picture
        self._zones_lock = threading.Lock()
        self._preflight_existing_schema()
        self._upgrade()
        self._watching = True
        self._leave_no_trace()
        self.process_deletion_queue()

    @contextmanager
    def conn(self):
        c = vault.connect(
            self.path,
            detect_types=sqlite3.PARSE_DECLTYPES,
            timeout=10,
        )
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA secure_delete=ON")   # deleted text is overwritten, not only forgotten
        changed = set()
        if self._watching:
            # Whatever deletes, hides or changes a capture, its vector in memory follows.
            c.create_function("capture_changed", 1, changed.add)
            for name, event, row in (("added", "INSERT", "new"), ("gone", "DELETE", "old"),
                                     ("changed", f"UPDATE OF {WATCHED}", "new")):
                c.execute(f"CREATE TEMP TRIGGER capture_{name} AFTER {event} ON main.captures "
                          f"BEGIN SELECT capture_changed({row}.id); END")
        try:
            yield c
            c.commit()
            if changed:
                self.vectors.changed(changed)
                self.passages.changed(changed)
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    @contextmanager
    def reading(self):
        """For questions only. Opening the database, then reading and deciphering its index again, took longer
        than most searches: the same few connections serve again while questions follow each other."""
        with self._readers_lock:
            path, c, _ = self._readers.pop() if self._readers else (None, None, None)
        if c is not None and path != self.path:
            c.close()
            c = None
        if c is None:
            path, c = self.path, vault.connect(self.path, detect_types=sqlite3.PARSE_DECLTYPES, timeout=10, check_same_thread=False)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.rollback()
        except BaseException:
            c.close()
            raise
        with self._readers_lock:
            if len(self._readers) < self.readers:
                self._readers.append((path, c, time.monotonic()))
                c = None
                if len(self._readers) == 1:
                    self._close_later(READING_S)
        if c is not None:
            c.close()

    def _close_later(self, delay: float):
        timer = threading.Timer(delay, self._close_readers, (READING_S,))
        timer.daemon = True
        timer.start()

    def _close_readers(self, unused_for: float = 0):
        """Those not used lately; all of them before something is erased, as they remember pages."""
        limit = time.monotonic() - unused_for
        with self._readers_lock:
            gone = [reader for reader in self._readers if reader[2] <= limit]
            self._readers = [reader for reader in self._readers if reader[2] > limit]
            if self._readers and unused_for:
                self._close_later(self._readers[0][2] - limit + .1)
        for _, c, _ in gone:
            c.close()

    # ── Deleting for good ─────────────────────────────────

    def _leave_no_trace(self):
        """Once per database: the search index overwrites what it drops, and what earlier
        versions left behind goes."""
        with self.conn() as c:
            if c.execute("SELECT 1 FROM settings WHERE key='no_trace'").fetchone():
                return
            for index in ("captures_fts", "clipboard_fts"):
                c.execute(f"INSERT INTO {index}({index}, rank) VALUES('secure-delete', 1)")
            c.execute("INSERT INTO clipboard_fts(clipboard_fts) VALUES('rebuild')")
            c.execute("INSERT INTO captures_fts(captures_fts) VALUES('optimize')")
            self._drop_unused_entities(c)
            c.execute("INSERT INTO settings(key,value) VALUES('no_trace','1')")
        self._rewrite()

    @staticmethod
    def _drop_unused_entities(c):
        c.execute("DELETE FROM entities WHERE NOT EXISTS "
                  "(SELECT 1 FROM capture_entities WHERE entity_id = entities.id)")

    def _empty_journal(self):
        """The journal still holds the pages as they were before the deletion."""
        self._close_readers()
        try:
            with self.conn() as c:
                c.commit()
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass   # someone is reading: emptied at the next deletion, or when the app closes

    def _rewrite(self):
        try:
            c = vault.connect(self.path, timeout=10, isolation_level=None)
            try:
                c.execute("VACUUM")
            finally:
                c.close()
        except sqlite3.Error:
            pass   # in use or no room for a copy: deleted text was overwritten already
        self._empty_journal()

    def remove_unused_files(self, older_than: float = 3600) -> int:
        """Pictures that no capture refers to, for instance after a crash."""
        with self.conn() as c:
            used = {os.path.normcase(os.path.basename(path)) for row in c.execute(
                "SELECT image_path, thumbnail_path FROM captures") for path in row if path}
        removed, limit = 0, time.time() - older_than
        for entry in list(os.scandir(CAPTURES_DIR)) if CAPTURES_DIR.is_dir() else ():
            try:
                if (entry.name.endswith((".webp", ".avif", ".tmp", ".sealing")) and entry.is_file(follow_symlinks=False)
                        and os.path.normcase(entry.name) not in used and entry.stat().st_mtime < limit):
                    os.unlink(entry.path)
                    removed += 1
            except OSError:
                continue
        return removed

    # ── Schema ────────────────────────────────────────────

    def _preflight_existing_schema(self):
        """Refuse a damaged or newer database before IF NOT EXISTS can hide missing objects."""
        if not self.path.exists() or self.path.stat().st_size == 0:
            return
        with closing(vault.connect(self.path)) as c:
            version = c.execute("PRAGMA user_version").fetchone()[0]
            if version > SUPPORTED_SCHEMA_VERSION:
                raise RuntimeError(f"Reseen database version {version} is newer than supported "
                                   f"version {SUPPORTED_SCHEMA_VERSION}")
            if version < 1:
                return
            objects = {(row[0], row[1]) for row in c.execute(
                "SELECT type,name FROM sqlite_master WHERE type IN ('table','trigger')")}
            required_tables = (REQUIRED_V3_TABLES if version >= 3 else
                               {"captures", "captures_fts", "agent_grants", "memory_objects"})
            if version >= 4:
                required_tables = required_tables | REQUIRED_V4_TABLES
            if version >= 5:
                required_tables = required_tables | REQUIRED_V5_TABLES
            if version >= 6:
                required_tables = required_tables | REQUIRED_V6_TABLES
            if version >= 7:
                required_tables = required_tables | REQUIRED_V7_TABLES
            if version >= 8:
                required_tables = required_tables | REQUIRED_V8_TABLES
            missing = sorted(name for name in required_tables if ("table", name) not in objects)
            if version >= 3:
                missing += sorted(name for name in REQUIRED_V3_TRIGGERS
                                  if ("trigger", name) not in objects)
            if missing:
                raise RuntimeError("Missing Reseen schema objects: " + ", ".join(missing))
            if version == 2 and "source_ids" not in {row[1] for row in c.execute("PRAGMA table_info(agent_grants)")}:
                raise RuntimeError("Missing Reseen agent grant source_ids column")
            if version >= 3:
                for table, required in REQUIRED_V3_COLUMNS.items():
                    columns = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    if missing_columns := sorted(required - columns):
                        raise RuntimeError(f"Missing Reseen columns in {table}: "
                                           + ", ".join(missing_columns))
            if version >= 4:
                for table, required in REQUIRED_V4_COLUMNS.items():
                    columns = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    if missing_columns := sorted(required - columns):
                        raise RuntimeError(f"Missing Reseen columns in {table}: "
                                           + ", ".join(missing_columns))

            if version >= 6:
                for table, required in REQUIRED_V6_COLUMNS.items():
                    columns = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                    if missing_columns := sorted(required - columns):
                        raise RuntimeError(f"Missing Reseen columns in {table}: "
                                           + ", ".join(missing_columns))

    def _upgrade(self):
        """Brings the schema to this version in one transaction: a computer switched off, a full disk or an
        error in the middle leaves the memory exactly as it was, still readable by the version that wrote it.
        That is the way back; nothing is written beside the database, where deleted text would survive."""
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            version = c.execute("PRAGMA user_version").fetchone()[0]
            older = version < SUPPORTED_SCHEMA_VERSION
            before = self._everything(c) if older else None
            self._init_base(c)
            self._add_early_columns(c)
            columns = {row["name"] for row in c.execute("PRAGMA table_info(captures_fts)")}
            if version < 1 or not {"url", "tags"}.issubset(columns):
                self._v1_private_index(c)
            for number, change in self.MIGRATIONS:
                if version < number:
                    change(c)
                    c.execute(f"PRAGMA user_version={number}")
            self._init_indexes(c)
            if older:
                after = self._everything(c)
                lost = sorted(name for name, count in before.items() if after.get(name, -1) < count)
                if lost:
                    raise RuntimeError("The upgrade would lose content of: " + ", ".join(lost))

    @staticmethod
    def _everything(c) -> Dict[str, int]:
        """How many rows each table holds, and as a negative number, how many links lead nowhere."""
        names = [row[0] for row in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "AND name NOT LIKE '%\\_fts\\_%' ESCAPE '\\'")]
        found = {name: c.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in names
                 if not name.endswith("_fts")}
        found["links"] = -len(c.execute("PRAGMA foreign_key_check").fetchall())
        return found

    @staticmethod
    def _script(c, text: str):
        """`executescript` would end the transaction in progress."""
        statement = ""
        for line in text.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                c.execute(statement)
                statement = ""

    def _init_base(self, c):
        """Create tables and triggers — no indexes on columns added by migrations."""
        self._script(c, """
                -- Core captures table
                CREATE TABLE IF NOT EXISTS captures (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp         INTEGER NOT NULL,
                    app_name          TEXT,
                    window_title      TEXT,
                    url               TEXT,
                    image_path        TEXT,
                    thumbnail_path    TEXT,
                    image_hash        TEXT UNIQUE,
                    ocr_text          TEXT,
                    vision_description TEXT,
                    embedding         BLOB,
                    tags              TEXT DEFAULT '[]',
                    source            TEXT DEFAULT 'screen',
                    monitor_id        INTEGER DEFAULT 0,
                    is_private        INTEGER DEFAULT 0,
                    importance_score  REAL DEFAULT 50,
                    created_at        INTEGER DEFAULT (unixepoch())
                );

                -- Embedding chunks for granular search
                CREATE TABLE IF NOT EXISTS embedding_chunks (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
                    chunk_idx  INTEGER NOT NULL,
                    chunk_text TEXT NOT NULL,
                    embedding  BLOB,
                    UNIQUE(capture_id, chunk_idx)
                );
                CREATE INDEX IF NOT EXISTS idx_ec_cap ON embedding_chunks(capture_id);

                CREATE INDEX IF NOT EXISTS idx_cap_ts  ON captures(timestamp DESC);
                CREATE INDEX IF NOT EXISTS idx_cap_app ON captures(app_name);

                -- Full-text search (url + tags columns included for richer matching)
                CREATE VIRTUAL TABLE IF NOT EXISTS captures_fts
                    USING fts5(
                        ocr_text,
                        window_title,
                        app_name,
                        vision_description,
                        url,
                        tags,
                        content='captures',
                        content_rowid='id',
                        tokenize='porter unicode61'
                    );

                CREATE TRIGGER IF NOT EXISTS captures_ai AFTER INSERT ON captures BEGIN
                    INSERT INTO captures_fts(rowid, ocr_text, window_title, app_name, vision_description, url, tags)
                    VALUES (new.id, new.ocr_text, new.window_title, new.app_name, new.vision_description, new.url, new.tags);
                END;

                CREATE TRIGGER IF NOT EXISTS captures_ad AFTER DELETE ON captures BEGIN
                    INSERT INTO captures_fts(captures_fts, rowid, ocr_text, window_title, app_name, vision_description, url, tags)
                    VALUES ('delete', old.id, old.ocr_text, old.window_title, old.app_name, old.vision_description, old.url, old.tags);
                END;

                -- Clipboard
                CREATE TABLE IF NOT EXISTS clipboard_entries (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp    INTEGER NOT NULL,
                    content      TEXT NOT NULL,
                    content_hash TEXT UNIQUE,
                    app_name     TEXT,
                    embedding    BLOB,
                    created_at   INTEGER DEFAULT (unixepoch())
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS clipboard_fts
                    USING fts5(
                        content,
                        content='clipboard_entries',
                        content_rowid='id',
                        tokenize='porter unicode61'
                    );

                CREATE TRIGGER IF NOT EXISTS clipboard_ai AFTER INSERT ON clipboard_entries BEGIN
                    INSERT INTO clipboard_fts(rowid, content)
                    VALUES (new.id, new.content);
                END;

                -- Settings / privacy
                CREATE TABLE IF NOT EXISTS settings (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS privacy_zones (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    type       TEXT NOT NULL,
                    pattern    TEXT NOT NULL,
                    created_at INTEGER DEFAULT (unixepoch())
                );

                -- Legacy tables retained for upgrades and deletion of old records
                CREATE TABLE IF NOT EXISTS entities (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    type       TEXT NOT NULL,
                    value      TEXT NOT NULL,
                    UNIQUE(type, value)
                );

                CREATE TABLE IF NOT EXISTS capture_entities (
                    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
                    entity_id  INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
                    PRIMARY KEY (capture_id, entity_id)
                );

                CREATE INDEX IF NOT EXISTS idx_ce_entity  ON capture_entities(entity_id);
                CREATE INDEX IF NOT EXISTS idx_ce_capture ON capture_entities(capture_id);

                -- Importance: track user views
                CREATE TABLE IF NOT EXISTS capture_views (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
                    viewed_at  INTEGER DEFAULT (unixepoch())
                );

                CREATE INDEX IF NOT EXISTS idx_cv_cap ON capture_views(capture_id);

                CREATE TABLE IF NOT EXISTS memory_feedback (
                    context_key TEXT NOT NULL,
                    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
                    action TEXT NOT NULL CHECK(action IN ('useful', 'dismiss')),
                    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    PRIMARY KEY (context_key, capture_id)
                );

                CREATE TABLE IF NOT EXISTS memory_proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL CHECK(kind IN ('project','decision','commitment','question','hypothesis','episode')),
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    proposed_by TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','accepted','rejected')),
                    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    reviewed_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS memory_proposal_evidence (
                    proposal_id INTEGER NOT NULL REFERENCES memory_proposals(id) ON DELETE CASCADE,
                    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
                    quote TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (proposal_id, capture_id)
                );
                CREATE TABLE IF NOT EXISTS memory_objects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    certainty TEXT NOT NULL DEFAULT 'inferred',
                    created_from_proposal INTEGER UNIQUE REFERENCES memory_proposals(id),
                    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    updated_at INTEGER NOT NULL DEFAULT (unixepoch())
                );
                CREATE TABLE IF NOT EXISTS memory_evidence (
                    memory_id INTEGER NOT NULL REFERENCES memory_objects(id) ON DELETE CASCADE,
                    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
                    quote TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (memory_id, capture_id)
                );
                CREATE INDEX IF NOT EXISTS idx_memory_evidence_capture ON memory_evidence(capture_id);
                CREATE TABLE IF NOT EXISTS memory_revisions (
                    memory_id INTEGER NOT NULL REFERENCES memory_objects(id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('active','retracted')),
                    certainty TEXT NOT NULL DEFAULT 'inferred',
                    reason TEXT NOT NULL,
                    evidence_count INTEGER,
                    changed_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    PRIMARY KEY (memory_id, version)
                );
                CREATE TABLE IF NOT EXISTS memory_revision_evidence (
                    memory_id INTEGER NOT NULL,
                    version INTEGER NOT NULL,
                    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
                    quote TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (memory_id, version, capture_id),
                    FOREIGN KEY (memory_id, version)
                        REFERENCES memory_revisions(memory_id, version) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_memory_revision_evidence_capture
                    ON memory_revision_evidence(capture_id);
                CREATE TABLE IF NOT EXISTS memory_change_proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    memory_id INTEGER NOT NULL REFERENCES memory_objects(id) ON DELETE CASCADE,
                    base_version INTEGER NOT NULL,
                    action TEXT NOT NULL CHECK(action IN ('correct','retract')),
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    proposed_by TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending'
                        CHECK(state IN ('pending','accepted','rejected')),
                    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    reviewed_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_memory_change_pending
                    ON memory_change_proposals(state,created_at DESC);
                CREATE TABLE IF NOT EXISTS agent_grants (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    scopes TEXT NOT NULL,
                    not_before INTEGER,
                    source_types TEXT NOT NULL DEFAULT '[]',
                    source_ids TEXT NOT NULL DEFAULT '[]',
                    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    revoked_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS agent_access_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_id INTEGER REFERENCES agent_grants(id) ON DELETE SET NULL,
                    method TEXT NOT NULL,
                    path TEXT NOT NULL,
                    allowed INTEGER NOT NULL,
                    status_code INTEGER,
                    occurred_at INTEGER NOT NULL DEFAULT (unixepoch())
                );
                CREATE INDEX IF NOT EXISTS idx_agent_access_time ON agent_access_log(occurred_at DESC);
                CREATE TABLE IF NOT EXISTS agent_programs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    grant_id INTEGER NOT NULL,
                    identity TEXT NOT NULL,
                    name TEXT NOT NULL,
                    path TEXT NOT NULL,
                    allowed INTEGER NOT NULL,
                    decided_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    UNIQUE(grant_id, identity)
                );
                CREATE TABLE IF NOT EXISTS resume_notes (
                    source_id INTEGER PRIMARY KEY REFERENCES captures(id) ON DELETE CASCADE,
                    goal TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'in_progress'
                        CHECK(state IN ('in_progress','blocked','waiting','done')),
                    blocker TEXT NOT NULL DEFAULT '',
                    next_step TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1,
                    updated_at INTEGER NOT NULL DEFAULT (unixepoch())
                );
                CREATE TABLE IF NOT EXISTS file_deletion_queue (
                    path TEXT PRIMARY KEY,
                    queued_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    error TEXT
                );
                CREATE TRIGGER IF NOT EXISTS memory_capture_deleted BEFORE DELETE ON captures BEGIN
                    DELETE FROM memory_objects WHERE id IN (
                        SELECT memory_id FROM memory_evidence WHERE capture_id = old.id
                    );
                    UPDATE memory_objects SET created_from_proposal=NULL WHERE created_from_proposal IN (
                        SELECT proposal_id FROM memory_proposal_evidence WHERE capture_id = old.id
                    );
                    DELETE FROM memory_proposals WHERE id IN (
                        SELECT proposal_id FROM memory_proposal_evidence WHERE capture_id = old.id
                    );
                END;
            """)

    @classmethod
    def _v1_private_index(cls, c):
        """Rebuild the search index with only non-private captures."""
        cls._script(c, """
                DROP TRIGGER IF EXISTS captures_ai;
                DROP TRIGGER IF EXISTS captures_ad;
                DROP TRIGGER IF EXISTS captures_au;
                DROP TABLE IF EXISTS captures_fts;
                CREATE VIRTUAL TABLE captures_fts
                    USING fts5(
                        ocr_text,
                        window_title,
                        app_name,
                        vision_description,
                        url,
                        tags,
                        content='captures',
                        content_rowid='id',
                        tokenize='porter unicode61'
                    );

                CREATE TRIGGER captures_ai AFTER INSERT ON captures
                WHEN new.is_private = 0 BEGIN
                    INSERT INTO captures_fts(rowid, ocr_text, window_title, app_name, vision_description, url, tags)
                    VALUES (new.id, new.ocr_text, new.window_title, new.app_name, new.vision_description, new.url, new.tags);
                END;

                CREATE TRIGGER captures_ad AFTER DELETE ON captures
                WHEN old.is_private = 0 BEGIN
                    INSERT INTO captures_fts(captures_fts, rowid, ocr_text, window_title, app_name, vision_description, url, tags)
                    VALUES ('delete', old.id, old.ocr_text, old.window_title, old.app_name, old.vision_description, old.url, old.tags);
                END;

                CREATE TRIGGER captures_au AFTER UPDATE ON captures BEGIN
                    INSERT INTO captures_fts(captures_fts, rowid, ocr_text, window_title, app_name, vision_description, url, tags)
                    SELECT 'delete', old.id, old.ocr_text, old.window_title, old.app_name,
                           old.vision_description, old.url, old.tags WHERE old.is_private = 0;
                    INSERT INTO captures_fts(rowid, ocr_text, window_title, app_name, vision_description, url, tags)
                    SELECT new.id, new.ocr_text, new.window_title, new.app_name,
                           new.vision_description, new.url, new.tags WHERE new.is_private = 0;
                END;
                INSERT INTO captures_fts(rowid, ocr_text, window_title, app_name, vision_description, url, tags)
                SELECT id, ocr_text, window_title, app_name, vision_description, url, tags
                FROM captures WHERE is_private = 0;
            """)

    @staticmethod
    def _add_early_columns(c):
        """Columns that came before the numbered changes; unexpected schema errors must stop startup."""
        columns_added = {
            "captures": {
                "thumbnail_path": "TEXT",
                "vision_description": "TEXT",
                "importance_score": "REAL DEFAULT 50",
                "source_metadata": "TEXT DEFAULT '{}'",
            },
            "memory_objects": {"certainty": "TEXT NOT NULL DEFAULT 'inferred'"},
            "memory_revisions": {"certainty": "TEXT NOT NULL DEFAULT 'inferred'"},
            "memory_proposal_evidence": {"quote": "TEXT NOT NULL DEFAULT ''"},
            "memory_evidence": {"quote": "TEXT NOT NULL DEFAULT ''"},
            "agent_grants": {
                "not_before": "INTEGER",
                "source_types": "TEXT NOT NULL DEFAULT '[]'",
            },
        }
        for table, columns in columns_added.items():
            for column, definition in columns.items():
                Database._add_column(c, table, column, definition)

    @staticmethod
    def _add_column(c, table: str, column: str, definition: str):
        existing = {row["name"] for row in c.execute(f"PRAGMA table_info({table})")}
        if not existing:
            raise RuntimeError(f"Missing Reseen table: {table}")
        if column not in existing:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    @staticmethod
    def _v2_selected_captures(c):
        """Explicit capture allowlist for agent grants."""
        Database._add_column(c, "agent_grants", "source_ids", "TEXT NOT NULL DEFAULT '[]'")

    @staticmethod
    def _v3_projects(c):
        """Explicit project membership, never inferred from similar text or titles."""
        Database._add_column(c, "agent_grants", "project_ids", "TEXT NOT NULL DEFAULT '[]'")
        c.execute("CREATE TABLE IF NOT EXISTS projects ("
                  "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                  "name TEXT NOT NULL UNIQUE COLLATE NOCASE, "
                  "created_at INTEGER NOT NULL DEFAULT (unixepoch()))")
        c.execute("CREATE TABLE IF NOT EXISTS project_captures ("
                  "project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE, "
                  "capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE, "
                  "added_at INTEGER NOT NULL DEFAULT (unixepoch()), "
                  "PRIMARY KEY (project_id, capture_id))")
        c.execute("CREATE INDEX IF NOT EXISTS idx_project_captures_capture "
                  "ON project_captures(capture_id)")

    @staticmethod
    def _v4_evidence_of_each_revision(c):
        """Earlier revisions cannot be reconstructed; only the current one receives the known links."""
        Database._add_column(c, "memory_revisions", "evidence_count", "INTEGER")
        latest = c.execute("SELECT memory_id,MAX(version) AS version FROM memory_revisions "
                           "GROUP BY memory_id").fetchall()
        for row in latest:
            evidence = c.execute("SELECT capture_id,quote FROM memory_evidence WHERE memory_id=?",
                                 (row["memory_id"],)).fetchall()
            c.executemany("INSERT OR IGNORE INTO memory_revision_evidence"
                          "(memory_id,version,capture_id,quote) VALUES (?,?,?,?)",
                          [(row["memory_id"], row["version"], e["capture_id"], e["quote"]) for e in evidence])
            c.execute("UPDATE memory_revisions SET evidence_count=? WHERE memory_id=? AND version=?",
                      (len(evidence), row["memory_id"], row["version"]))
        c.execute("DROP TRIGGER memory_capture_deleted")
        c.execute("CREATE TRIGGER memory_capture_deleted BEFORE DELETE ON captures BEGIN "
                  "DELETE FROM memory_objects WHERE id IN ("
                  "SELECT memory_id FROM memory_evidence WHERE capture_id=old.id); "
                  "UPDATE memory_objects SET created_from_proposal=NULL "
                  "WHERE created_from_proposal IN ("
                  "SELECT proposal_id FROM memory_proposal_evidence WHERE capture_id=old.id); "
                  "DELETE FROM memory_proposals WHERE id IN ("
                  "SELECT proposal_id FROM memory_proposal_evidence WHERE capture_id=old.id); "
                  "END")

    @staticmethod
    def _v5_change_proposals(c):
        """Reviewable agent corrections and retractions: their table is in the base schema."""

    @staticmethod
    def _v6_expiry_and_image_vectors(c):
        """Temporary agent grants, and image vectors that disappear with their capture."""
        Database._add_column(c, "agent_grants", "expires_at", "INTEGER")
        c.execute("CREATE TABLE IF NOT EXISTS visual_embeddings ("
                  "capture_id INTEGER PRIMARY KEY REFERENCES captures(id) ON DELETE CASCADE, "
                  "model TEXT NOT NULL, "
                  "embedding BLOB NOT NULL)")

    @staticmethod
    def _v7_items_given_and_items_brought_in(c):
        """What each agent access gave, and where imported items come from. Both hold numbers only: when an
        item is deleted, the first keeps that something was given, the second that it must not come back."""
        c.execute("CREATE TABLE IF NOT EXISTS agent_access_items ("
                  "access_id INTEGER NOT NULL REFERENCES agent_access_log(id) ON DELETE CASCADE, "
                  "capture_id INTEGER REFERENCES captures(id) ON DELETE SET NULL, "
                  "memory_id INTEGER REFERENCES memory_objects(id) ON DELETE SET NULL)")
        for column in ("access_id", "capture_id", "memory_id"):
            c.execute(f"CREATE INDEX IF NOT EXISTS idx_access_items_{column} ON agent_access_items({column})")
        c.execute("CREATE TABLE IF NOT EXISTS import_origins ("
                  "origin TEXT NOT NULL, kind TEXT NOT NULL, number INTEGER NOT NULL, local_id INTEGER, "
                  "PRIMARY KEY (origin, kind, number))")
        c.execute("CREATE INDEX IF NOT EXISTS idx_import_origins_local ON import_origins(kind, local_id)")

    @staticmethod
    def _v8_text_vectors(c):
        """Small vectors, each with the model that made it, away from the pages: reading them all no longer
        reads every page. Those already in captures and embedding_chunks are packed later, in the background."""
        c.execute("CREATE TABLE IF NOT EXISTS text_vectors ("
                  "capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE, "
                  "part INTEGER NOT NULL DEFAULT 0, "   # 0: the capture; otherwise the id of its embedding_chunks row
                  "model TEXT NOT NULL, "
                  "vector BLOB NOT NULL, "
                  "PRIMARY KEY(capture_id, part))")
        c.execute("CREATE TRIGGER IF NOT EXISTS text_vectors_part AFTER DELETE ON embedding_chunks BEGIN "
                  "DELETE FROM text_vectors WHERE capture_id=old.capture_id AND part=old.id; END")
        c.execute("CREATE TRIGGER IF NOT EXISTS text_vectors_changed AFTER UPDATE OF embedding ON captures BEGIN "
                  "DELETE FROM text_vectors WHERE capture_id=new.id AND part=0; END")

    # Never change one that was released: add the next number, and raise SUPPORTED_SCHEMA_VERSION.
    MIGRATIONS = tuple((number, change.__func__) for number, change in (
        (2, _v2_selected_captures), (3, _v3_projects), (4, _v4_evidence_of_each_revision),
        (5, _v5_change_proposals), (6, _v6_expiry_and_image_vectors),
        (7, _v7_items_given_and_items_brought_in), (8, _v8_text_vectors)))

    @staticmethod
    def _init_indexes(c):
        """Create indexes that depend on migrated columns."""
        c.execute("CREATE INDEX IF NOT EXISTS idx_cap_imp ON captures(importance_score DESC)")
        # Source and privacy are stored after the text: without this index, recall
        # would read every page of every capture.
        c.execute("CREATE INDEX IF NOT EXISTS idx_cap_context ON captures"
                  "(is_private,timestamp,app_name,source,window_title,url)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_cap_url ON captures(url)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_file_captures ON captures(id) "
                  "WHERE source='file' AND is_private=0")
        c.execute("CREATE INDEX IF NOT EXISTS idx_cap_background ON captures(id) "
                  f"WHERE source_metadata = '{BACKGROUND}'")

    # ── Captures ──────────────────────────────────────────

    def known_file(self, digest: str) -> Optional[int]:
        """Return the capture id, 0 for an ignored version, or None for a new file."""
        with self.conn() as c:
            row = c.execute("SELECT id FROM captures WHERE image_hash=? UNION ALL "
                            "SELECT 0 FROM settings WHERE key=?", (digest, "ignored-file:" + digest)).fetchone()
            return row[0] if row else None

    def ignored_files(self) -> set:
        with self.conn() as c:
            return {row[0][13:] for row in c.execute("SELECT key FROM settings WHERE key LIKE 'ignored-file:%'")}

    def ignore_file(self, digest: str):
        with self.conn() as c:
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,'1')", ("ignored-file:" + digest,))

    def insert_capture(self, data: dict) -> int:
        sql = """
            INSERT OR IGNORE INTO captures (
                timestamp, app_name, window_title, url,
                image_path, thumbnail_path,
                image_hash, ocr_text, vision_description,
                tags, source, monitor_id,
                importance_score, source_metadata
            ) VALUES (
                :timestamp, :app_name, :window_title, :url,
                :image_path, :thumbnail_path,
                :image_hash, :ocr_text, :vision_description,
                :tags, :source, :monitor_id,
                :importance_score, :source_metadata
            )
        """
        row = {
            "timestamp":         data.get("timestamp", int(time.time())),
            "app_name":          data.get("app_name", ""),
            "window_title":      data.get("window_title", ""),
            "url":               data.get("url", ""),
            "image_path":        data.get("image_path", ""),
            "thumbnail_path":    data.get("thumbnail_path", ""),
            "image_hash":        data.get("image_hash", ""),
            "ocr_text":          data.get("ocr_text", ""),
            "vision_description":data.get("vision_description", ""),
            "tags":              json.dumps(data.get("tags", [])),
            "source":            data.get("source", "screen"),
            "monitor_id":        data.get("monitor_id", 0),
            "importance_score":  data.get("importance_score", 50),
            "source_metadata":   data.get("source_metadata") or "{}",
        }
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            # Seen before everything was deleted, but still waiting to be read or sent then.
            if row["source"] in ("screen", "browser") and c.execute(
                    "SELECT 1 FROM settings WHERE key='cleared_at' AND CAST(value AS INTEGER)>=?",
                    (row["timestamp"],)).fetchone():
                return 0
            if data.get("_file_chunks"):
                if c.execute("SELECT 1 FROM settings WHERE key=?",
                             ("ignored-file:" + row["image_hash"],)).fetchone():
                    return 0
            cur = c.execute(sql, row)
            rowid = cur.lastrowid if cur.rowcount else 0
            if rowid and data.get("embedding"):
                self.keep_vectors(c, [(rowid, 0, data["embedding"])])
            if rowid:
                self._insert_parts(c, rowid, data.get("_file_chunks") or ())
        return rowid

    def ingest_document(self, data: dict) -> int:
        """
        Flexible alias for insert_capture that also accepts source_metadata.
        Used by connectors to ingest documents from any source.
        """
        return self.insert_capture(data)

    def insert_chunks(self, capture_id: int, chunks: list):
        """
        Insert embedding chunks for a capture.
        chunks: list of dicts with keys: chunk_idx, chunk_text, embedding
        """
        try:
            with self.conn() as c:
                self._insert_parts(c, capture_id, [(chunk.get("chunk_idx", 0), chunk.get("chunk_text", ""), chunk.get("embedding"))
                                                   for chunk in chunks])
        except sqlite3.IntegrityError:
            return   # the capture was deleted meanwhile
        self.passages.changed({capture_id})

    @classmethod
    def _insert_parts(cls, c, capture_id: int, parts):
        """parts: (place, text, vector or None)."""
        for place, text, vector in parts:
            # Not REPLACE: it would leave the vector of the row it removes.
            c.execute("DELETE FROM embedding_chunks WHERE capture_id=? AND chunk_idx=?", (capture_id, place))
            row = c.execute("INSERT INTO embedding_chunks(capture_id,chunk_idx,chunk_text) VALUES(?,?,?)",
                            (capture_id, place, text)).lastrowid
            if vector:
                cls.keep_vectors(c, [(capture_id, row, vector)])

    @staticmethod
    def keep_vectors(c, rows):
        """rows: (capture, 0 or the id of its part, vector of the current model)."""
        c.executemany("INSERT OR REPLACE INTO text_vectors(capture_id,part,model,vector) VALUES(?,?,?,?)",
                      [(capture_id, part, embeddings.VECTORS, pack(vector)) for capture_id, part, vector in rows])

    def search_chunks(self, query_embedding: List[float], limit: int = 20) -> List[Dict]:
        """
        The parts of pages closest in meaning: {capture_id, chunk_text, score}. Read from the disk
        each time, a few at once: only questions left without enough answers come here.
        """
        query = np.asarray(query_embedding, dtype=np.float32)
        norm = np.linalg.norm(query)
        if not norm:
            return []
        best = []
        with self.reading() as c:
            c.row_factory = None
            found = c.execute("SELECT part, vector FROM text_vectors WHERE part>0 AND model=? AND length(vector)=?",
                              (embeddings.VECTORS, size_of(len(query))))
            while rows := found.fetchmany(5000):
                table = CompactVectors(len(query), len(rows))
                table.write(0, [row[1] for row in rows])
                chosen, scores = table.nearest(np.arange(len(rows)), query / norm, most=20 * limit)
                best = sorted(best + [(-float(score), rows[i][0]) for i, score in zip(chosen, scores)])[:20 * limit]
            results = []
            for score, part in best:
                row = c.execute("SELECT e.capture_id, e.chunk_text FROM embedding_chunks e JOIN captures c "
                                "ON c.id=e.capture_id AND +c.is_private=0 WHERE e.id=?", (part,)).fetchone()
                if row:
                    results.append({"capture_id": row[0], "chunk_text": row[1], "score": -score})
                if len(results) == limit:
                    break
        return results

    def get_capture(self, capture_id: int) -> Optional[Dict]:
        with self.conn() as c:
            row = c.execute("SELECT * FROM captures WHERE id = ?", (capture_id,)).fetchone()
            return dict(row) if row else None

    def get_captures_range(
        self, start_ts: int, end_ts: int,
        app_name: Optional[str] = None,
        limit: int = 500,
    ) -> List[Dict]:
        sql = """
            SELECT id, timestamp, app_name, window_title, url,
                   image_path, thumbnail_path, ocr_text, tags, source, importance_score
            FROM captures
            WHERE timestamp BETWEEN ? AND ? AND is_private = 0
        """
        params = [start_ts, end_ts]
        if app_name:
            sql += " AND app_name LIKE ?"
            params.append(f"%{app_name}%")
        sql += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, params).fetchall()]

    def get_moments(self, start_ts: int, end_ts: int, app_name: Optional[str] = None,
                    maximum: int = 20000) -> List[Dict]:
        """What was in use during a period: non-private captures, oldest first and without their text.
        Beyond the maximum, moments are thinned evenly rather than cut at one end."""
        sql = ("SELECT id, timestamp, app_name, window_title, url, "
               "coalesce(image_path, '') || coalesce(thumbnail_path, '') <> '' AS has_image FROM captures "
               "WHERE timestamp BETWEEN ? AND ? AND is_private = 0 "
               f"AND id NOT IN (SELECT id FROM captures WHERE source_metadata = '{BACKGROUND}')")
        params: list = [start_ts, end_ts]
        if app_name:
            sql += " AND app_name LIKE ?"
            params.append(f"%{app_name}%")
        with self.conn() as c:
            rows = c.execute(sql + " ORDER BY timestamp, id", params).fetchall()
        return [dict(r) for r in rows[::-(-len(rows) // maximum) or 1]]

    # "+is_private": otherwise SQLite reads the whole index of visible captures to find a few by their id.
    @staticmethod
    def _best(c, ranked: List[tuple], limit: int, pages: bool) -> List[Dict]:
        """The first captures of a ranking of (id, score), each with its score. With `pages`, a page seen many
        times takes one place only. The database has the last word: deleted and private captures drop out."""
        chosen, seen, at, size = {}, set(), 0, max(limit, 50)
        while at < len(ranked) and len(chosen) < limit:
            batch = dict(ranked[at:at + size])
            rows = {row["id"]: dict(row) for row in c.execute(
                "SELECT id, app_name, window_title, url, source FROM captures "
                f"WHERE +is_private=0 AND id IN ({','.join('?' * len(batch))})", list(batch))}
            for capture_id, score in batch.items():
                if capture_id not in rows or len(chosen) == limit:
                    continue
                page = page_of(rows[capture_id]) if pages else None
                if page is None or page not in seen:
                    seen.add(page)
                    chosen[capture_id] = score
            at, size = at + size, min(size * 2, 10000)
        rows = {row["id"]: dict(row) for row in c.execute(
            "SELECT id, timestamp, app_name, window_title, url, source, image_path, thumbnail_path, ocr_text, tags, "
            f"importance_score FROM captures WHERE +is_private=0 AND id IN ({','.join('?' * len(chosen))})", list(chosen))}
        return [{**rows[capture_id], "score": score} for capture_id, score in chosen.items() if capture_id in rows]

    def ids_within(self, **limits) -> np.ndarray:
        """Every visible capture within the limits of a search."""
        sql, params = _within(**limits)
        with self.reading() as c:
            c.row_factory = None
            return np.array(c.execute(f"SELECT c.id FROM captures c WHERE c.is_private=0{sql}", params).fetchall(),
                            dtype=np.int64).reshape(-1)

    def newest_captures(self, query: str = "", limit: int = 400, **limits) -> List[Dict]:
        """The latest non-private captures, among those matching an FTS query when there is one."""
        sql = ("SELECT c.id, c.timestamp, c.app_name, c.window_title, c.url, c.source, c.image_path, "
               "c.thumbnail_path, c.ocr_text, c.tags, c.importance_score FROM ")
        sql += ("captures_fts f CROSS JOIN captures c ON c.id = f.rowid WHERE captures_fts MATCH ? AND "
                if query else "captures c WHERE ") + "c.is_private = 0"
        conditions, params = _within(**limits)
        sql += f"{conditions} ORDER BY {'f.rowid' if query else 'c.timestamp'} DESC LIMIT ?"
        with self.reading() as c:
            return [dict(r) for r in c.execute(sql, [*([query] if query else []), *params, limit]).fetchall()]

    def search_fts(self, query: str, limit: int = 50, pages: bool = False, **limits) -> List[Dict]:
        """Captures matching an FTS query, best first. Limits: app_filter, start_ts, end_ts, allowed_ids and
        allowed_source_types; with `pages`, a page seen many times is one result."""
        conditions, params = _within(**limits)
        # Weights follow the columns of the index: text 5, title 10, application 3, description 2, address 4, tags 1.
        # No weight is enough for a title, because bm25 levels off and favours short texts: a page named after
        # the whole query counts three times. bm25 is negative, the lowest is the best.
        many, titled = max(MANY, 20 * limit), f"{{window_title}} : ({query})"
        sql = f"""
            SELECT captures_fts.rowid, bm25(captures_fts, 5.0, 10.0, 3.0, 2.0, 4.0, 1.0) * CASE WHEN captures_fts.rowid IN
                   (SELECT rowid FROM captures_fts WHERE captures_fts MATCH ?) THEN 3 ELSE 1 END AS score
            FROM captures_fts {"JOIN captures c ON c.id = captures_fts.rowid" if conditions else ""}
            WHERE captures_fts MATCH ?{conditions} AND captures_fts.rowid >= ?
            ORDER BY score, captures_fts.rowid DESC LIMIT ?
        """
        # The capture from which LATEST others hold these words, if there are so many.
        since = f"""
            SELECT captures_fts.rowid FROM captures_fts {"JOIN captures c ON c.id = captures_fts.rowid" if conditions else ""}
            WHERE captures_fts MATCH ?{conditions} ORDER BY captures_fts.rowid DESC LIMIT 1 OFFSET {LATEST}
        """
        with self.reading() as c:
            def ranking(words, after, most):
                return [tuple(row) for row in c.execute(sql, [titled, words, *params, after, most])]

            def many_since(words):
                return (c.execute(since, [words, *params]).fetchone() or (0,))[0]

            newest = c.execute("SELECT max(rowid) FROM captures").fetchone()[0] or 0
            if newest > LATEST and limits.get("allowed_ids") is None:
                # Words found nearly everywhere tell nothing by their number: titles and recent captures do.
                after = many_since(query)
                if after:
                    ranked = sorted({**dict(ranking(titled, many_since(titled), many)), **dict(ranking(query, after, many))}.items(),
                                    key=lambda item: (item[1], -item[0]))
                    results = self._best(c, ranked, limit, pages)
                    if len(results) >= limit:
                        return results
            for most in (many, -1):   # all of them only when the first ones are too few pages
                ranked = ranking(query, 0, most)
                results = self._best(c, ranked, limit, pages)
                if len(results) >= limit or len(ranked) < many:
                    break
            return results

    def search_half(self, words: List[str], limit: int = 50, pages: bool = False,
                    **limits) -> tuple[List[Dict], List[str]]:
        """Captures holding most of these words, or words close to them, and those close words."""
        allowed = set(self.ids_within(**limits).tolist()) if any(v is not None for v in limits.values()) else None
        with self.reading() as c:
            ranked, understood = half_words.rank(c, self.conn, self.path, words, allowed)
            return self._best(c, ranked, limit, pages), understood

    def hide_own_windows(self) -> int:
        """Earlier versions photographed Reseen itself: such captures are no memory of anything."""
        with self.conn() as c:
            hidden = c.execute(
                "UPDATE captures SET is_private = 1 WHERE source = 'screen' AND is_private = 0 "
                "AND lower(app_name) IN ('electron', 'omnimind', 'remivue', 'reseen') "
                "AND (lower(window_title) IN ('omnimind', 'remivue', 'reseen') "
                "OR window_title LIKE 'OmniMind — %' OR window_title LIKE 'Remivue — %' OR window_title LIKE 'Reseen — %')").rowcount
        return hidden

    def forget_vectors(self):
        """Reads every vector again at the next search."""
        self.vectors.forget()
        self.passages.forget()

    def semantic_search(self, query_embedding: List[float], limit: int = 20, pages: bool = False,
                        least: Optional[float] = None, patience: Optional[float] = None, **limits) -> List[Dict]:
        """Captures at least this close in meaning, closest first, with the limits of search_fts.
        None are found when the vectors are not in memory after `patience` seconds: they will be for the next question."""
        if patience is not None and not all([vectors.ready(self.conn, len(query_embedding), patience)
                                             for vectors in (self.vectors, self.passages)]):
            return []
        many = max(MANY, 20 * limit)
        for most in (many, None):   # all of them only when the first ones are too few pages
            ranked = self.vectors.rank(self.conn, query_embedding, least=least, most=most, **limits)
            parts = self.passages.rank(self.conn, query_embedding, least=least, most=most, **limits)
            scores = {key: score for key, score, _ in ranked}
            passages = {}
            for key, score, part in parts:
                if key not in passages:   # the closest passage of a file comes first
                    passages[key] = score, part
                    scores[key] = max(score, scores.get(key, -1.0))
            found = sorted(scores.items(), key=lambda item: (-item[1], -item[0])) if parts else list(scores.items())
            with self.reading() as c:
                rows = self._best(c, found, limit, pages) if found else []
                if len(rows) >= limit or most is None or max(len(ranked), len(parts)) < many:
                    self._locate_passages(c, rows, passages)
                    return rows

    @staticmethod
    def _locate_passages(c, rows, passages):
        """Where the closest passage of each file begins, when it is what brought the file."""
        for row in rows:
            hit = passages.get(row["id"])
            if not hit or hit[0] < row["score"]:
                continue
            chunk = c.execute("SELECT chunk_idx,chunk_text FROM embedding_chunks "
                              "WHERE capture_id=? AND id=?", (row["id"], hit[1])).fetchone()
            if chunk:
                offset, part = chunk
                text = row["ocr_text"] or ""
                if not text.startswith(part, offset):  # legacy sequential chunk numbers
                    offset = text.find(part)
                if offset >= 0:
                    row["_document_offset"] = offset

    def delete_old_captures(self, retention_days: int):
        if not retention_days or retention_days < 0:  # 0 means "keep forever"
            return
        cutoff = int(time.time()) - retention_days * 86400
        with self.conn() as c:
            rows = c.execute(
                "SELECT image_path, thumbnail_path FROM captures WHERE timestamp < ?", (cutoff,)
            ).fetchall()
            c.execute("INSERT OR IGNORE INTO settings(key,value) SELECT 'ignored-file:'||image_hash,'1' "
                      "FROM captures WHERE source='file' AND timestamp < ?", (cutoff,))
            # Renamed afterwards, the same document must not come back under its new name.
            c.execute("INSERT OR IGNORE INTO settings(key,value) SELECT 'ignored-file:bytes:'||json_extract(source_metadata,'$.file_sha256'),'1' "
                      "FROM captures WHERE source='file' AND json_valid(source_metadata) "
                      "AND json_extract(source_metadata,'$.file_sha256') IS NOT NULL AND timestamp < ?", (cutoff,))
            c.execute("DELETE FROM captures WHERE timestamp < ?", (cutoff,))
            self._queue_capture_files(c, rows)
            self._drop_unused_entities(c)
        self.forgotten += bool(rows)
        self._empty_journal()
        self.process_deletion_queue()

    @staticmethod
    def _queue_capture_files(c, rows):
        paths = {row[column] for row in rows
                 for column in ("image_path", "thumbnail_path") if row[column]}
        for path in paths:
            referenced = c.execute(
                "SELECT 1 FROM captures WHERE image_path=? OR thumbnail_path=? LIMIT 1",
                (path, path),
            ).fetchone()
            if not referenced:
                c.execute("INSERT OR IGNORE INTO file_deletion_queue(path) VALUES (?)", (path,))

    def pictures_ending(self, suffix: str) -> List[str]:
        with self.conn() as c:
            return [row[0] for row in c.execute(
                "SELECT DISTINCT image_path FROM captures WHERE substr(image_path, ?) = ? ORDER BY id",
                (-len(suffix), suffix))]

    def replace_picture(self, old: str, new: str) -> bool:
        """False when no capture uses the old picture any longer."""
        with self.conn() as c:
            used = c.execute("UPDATE captures SET image_path=? WHERE image_path=?", (new, old)).rowcount
            if used:
                self._queue_capture_files(c, [{"image_path": old, "thumbnail_path": ""}])
        if used:
            self.process_deletion_queue()
        return bool(used)

    def drop_oldest_files(self, column: str, wanted: int) -> int:
        """Remove the pictures of the oldest captures until `wanted` bytes are freed.
        The captures stay: deleting one would also delete the memories it supports."""
        if column not in ("image_path", "thumbnail_path"):
            raise ValueError("Unknown picture column")
        root = CAPTURES_DIR.resolve()
        chosen, sizes, total = [], {}, 0
        with self.conn() as c:
            for row in c.execute(f"SELECT id, {column} AS path FROM captures "
                                 f"WHERE {column} <> '' ORDER BY timestamp, id"):
                if total >= wanted:
                    break
                path = Path(row["path"]).resolve()
                if path.is_relative_to(root) and path.is_file():
                    chosen.append((row["id"], row["path"]))
                    if path not in sizes:
                        sizes[path] = path.stat().st_size
                        total += sizes[path]
            c.executemany(f"UPDATE captures SET {column}='' WHERE id=?", [(i,) for i, _ in chosen])
            if column == "image_path":
                c.executemany("DELETE FROM visual_embeddings WHERE capture_id=?", [(i,) for i, _ in chosen])
            self._queue_capture_files(c, [{"image_path": path, "thumbnail_path": ""} for _, path in chosen])
        pending = None
        while True:  # the queue is handled by batches; stop when nothing more can go
            state = self.process_deletion_queue()
            if not state["pending"] or not state["removed"] or state["pending"] == pending:
                break
            pending = state["pending"]
        return sum(size for path, size in sizes.items() if not path.exists())

    def process_deletion_queue(self) -> dict:
        """Retry file removal after DB commits, confined to Reseen's capture directory."""
        root = CAPTURES_DIR.resolve()
        removed = 0
        with self.conn() as c:
            paths = [row["path"] for row in c.execute(
                "SELECT path FROM file_deletion_queue ORDER BY queued_at LIMIT 1000"
            ).fetchall()]
        for path in paths:
            try:
                target = Path(path).resolve()
                if not target.is_relative_to(root) or target == root:
                    raise ValueError("Path outside managed capture directory")
                target.unlink(missing_ok=True)
                with self.conn() as c:
                    c.execute("DELETE FROM file_deletion_queue WHERE path=?", (path,))
                removed += 1
            except (OSError, ValueError) as exc:
                with self.conn() as c:
                    c.execute("UPDATE file_deletion_queue SET error=? WHERE path=?",
                              (str(exc)[:200], path))
        with self.conn() as c:
            pending = c.execute("SELECT COUNT(*) FROM file_deletion_queue").fetchone()[0]
        return {"removed": removed, "pending": pending}

    def delete_old_clipboard(self, retention_days: int):
        if not retention_days or retention_days < 0:
            return
        cutoff = int(time.time()) - retention_days * 86400
        with self.conn() as c:
            if c.execute("DELETE FROM clipboard_entries WHERE timestamp < ?", (cutoff,)).rowcount:
                c.execute("INSERT INTO clipboard_fts(clipboard_fts) VALUES('rebuild')")
        self._empty_journal()

    def get_data_inventory(self) -> Dict:
        """Small, content-free inventory for a privacy dashboard."""
        with self.conn() as c:
            sources = c.execute(
                "SELECT source, COUNT(*) AS count FROM captures GROUP BY source ORDER BY count DESC"
            ).fetchall()
            clipboard = c.execute("SELECT COUNT(*) FROM clipboard_entries").fetchone()[0]
            oldest = c.execute("SELECT MIN(timestamp) FROM captures").fetchone()[0]
            newest = c.execute("SELECT MAX(timestamp) FROM captures").fetchone()[0]
            pending_files = c.execute("SELECT COUNT(*) FROM file_deletion_queue").fetchone()[0]
        return {"sources": [dict(row) for row in sources],
                "clipboard_entries": clipboard, "oldest_capture_ts": oldest,
                "newest_capture_ts": newest, "pending_file_deletions": pending_files}

    def get_memory_feedback(self, context_key: str, capture_ids: List[int]) -> Dict[int, str]:
        if not capture_ids:
            return {}
        placeholders = ",".join("?" for _ in capture_ids)
        with self.conn() as c:
            rows = c.execute(
                f"SELECT capture_id, action FROM memory_feedback WHERE context_key = ? "
                f"AND capture_id IN ({placeholders})",
                [context_key, *capture_ids],
            ).fetchall()
        return {row["capture_id"]: row["action"] for row in rows}

    def set_memory_feedback(self, context_key: str, capture_id: int, action: str):
        if action not in ("useful", "dismiss"):
            raise ValueError("Invalid feedback action")
        with self.conn() as c:
            c.execute(
                "INSERT INTO memory_feedback(context_key, capture_id, action, updated_at) "
                "VALUES (?, ?, ?, unixepoch()) ON CONFLICT(context_key, capture_id) "
                "DO UPDATE SET action=excluded.action, updated_at=excluded.updated_at",
                (context_key, capture_id, action),
            )

    def delete_capture(self, capture_id: int):
        with self.conn() as c:
            row = c.execute(
                "SELECT image_path, thumbnail_path FROM captures WHERE id = ?", (capture_id,)
            ).fetchone()
            c.execute("INSERT OR IGNORE INTO settings(key,value) SELECT 'ignored-file:'||image_hash,'1' "
                      "FROM captures WHERE source='file' AND id=?", (capture_id,))
            c.execute("INSERT OR IGNORE INTO settings(key,value) SELECT 'ignored-file:bytes:'||json_extract(source_metadata,'$.file_sha256'),'1' "
                      "FROM captures WHERE source='file' AND json_valid(source_metadata) "
                      "AND json_extract(source_metadata,'$.file_sha256') IS NOT NULL AND id=?", (capture_id,))
            c.execute("DELETE FROM captures WHERE id = ?", (capture_id,))
            if row:
                self._queue_capture_files(c, [row])
            self._drop_unused_entities(c)
        self.forgotten += 1
        self._empty_journal()
        self.process_deletion_queue()

    def get_stats(self) -> Dict:
        with self.conn() as c:
            total = c.execute("SELECT COUNT(*) FROM captures").fetchone()[0]
            today = c.execute(
                "SELECT COUNT(*) FROM captures WHERE timestamp >= CAST(strftime('%s','now','localtime','start of day','utc') AS INTEGER)"
            ).fetchone()[0]
            # Asked at each capture: all of them, then without the few private ones, each time from an index
            # that holds nothing else. One question for both would read the title and address of every page.
            apps = dict(c.execute("SELECT app_name, COUNT(*) FROM captures GROUP BY app_name").fetchall())
            for name, count in c.execute("SELECT app_name, COUNT(*) FROM captures WHERE is_private = 1 GROUP BY app_name"):
                apps[name] -= count
            top = sorted(((name, count) for name, count in apps.items() if count), key=lambda item: -item[1])[:10]
            return {"total_captures": total, "today_captures": today,
                    "top_apps": [{"app_name": name, "cnt": count} for name, count in top]}

    def get_last_capture_meta(self) -> Optional[Dict]:
        with self.conn() as c:
            row = c.execute(
                "SELECT app_name, window_title FROM captures WHERE is_private = 0 ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def purge_all(self, refuse_earlier: bool = False) -> Dict:
        """`refuse_earlier`: what was seen before this moment and is still being read does not enter."""
        with self.conn() as c:
            rows = c.execute("SELECT image_path, thumbnail_path FROM captures").fetchall()
            for table in ("memory_objects", "memory_proposals", "resume_notes", "projects",
                          "memory_feedback", "capture_views", "capture_entities",
                          "text_vectors", "embedding_chunks", "captures", "clipboard_entries",
                          "entities", "agent_access_log", "context_switches", "cognitive_days"):
                if c.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
                    c.execute(f"DELETE FROM {table}")
            c.execute("DELETE FROM settings WHERE key IN ('open_loops_closed','history_apart') OR key LIKE 'ignored-file:%'")
            if refuse_earlier:
                c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('cleared_at',?)", (int(time.time()),))
            self._queue_capture_files(c, rows)
            c.execute("INSERT INTO captures_fts(captures_fts) VALUES('rebuild')")
            c.execute("INSERT INTO clipboard_fts(clipboard_fts) VALUES('rebuild')")
        self.forgotten += 1
        self._rewrite()
        self.forget_vectors()
        files = self.process_deletion_queue()
        self.remove_unused_files(older_than=60)
        user_backup.forget_prepared()
        return {"purged": True, "pending_file_deletions": files["pending"]}

    # ── Importance & Views ────────────────────────────────

    def record_view(self, capture_id: int):
        with self.conn() as c:
            c.execute(
                "INSERT INTO capture_views (capture_id) VALUES (?)", (capture_id,)
            )
            count = c.execute(
                "SELECT COUNT(*) FROM capture_views WHERE capture_id = ?", (capture_id,)
            ).fetchone()[0]
            # Recompute importance score with updated view count
            cap = c.execute(
                "SELECT * FROM captures WHERE id = ?", (capture_id,)
            ).fetchone()
            if cap:
                from importance import compute_importance
                score = compute_importance(
                    {**cap, "embedding": cap["embedding"] or c.execute(
                        "SELECT 1 FROM text_vectors WHERE capture_id=? AND part=0", (capture_id,)).fetchone()}, view_count=count)
                c.execute(
                    "UPDATE captures SET importance_score = ? WHERE id = ?",
                    (score, capture_id)
                )

    def update_importance(self, capture_id: int, score: float):
        with self.conn() as c:
            c.execute(
                "UPDATE captures SET importance_score = ? WHERE id = ?",
                (score, capture_id)
            )

    # ── Clipboard ─────────────────────────────────────────

    def insert_clipboard(self, data: dict) -> int:
        content_hash = hashlib.sha256(data["content"].encode()).hexdigest()
        emb = encode_vector(data["embedding"]) if data.get("embedding") else None
        with self.conn() as c:
            cur = c.execute(
                """INSERT OR IGNORE INTO clipboard_entries
                   (timestamp, content, content_hash, app_name, embedding)
                   VALUES (?, ?, ?, ?, ?)""",
                (data.get("timestamp", int(time.time())),
                 data["content"], content_hash,
                 data.get("app_name", ""), emb),
            )
            return cur.lastrowid

    def search_clipboard_fts(self, query: str, limit: int = 20) -> List[Dict]:
        sql = """
            SELECT c.id, c.timestamp, c.content, c.app_name
            FROM clipboard_fts
            JOIN clipboard_entries c ON clipboard_fts.rowid = c.id
            WHERE clipboard_fts MATCH ?
            ORDER BY rank LIMIT ?
        """
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, (query, limit)).fetchall()]

    # ── Privacy Zones ─────────────────────────────────────

    def get_privacy_zones(self) -> List[Dict]:
        with self._zones_lock:
            if self._zones is None:
                with self.conn() as c:
                    self._zones = [dict(r) for r in c.execute("SELECT * FROM privacy_zones").fetchall()]
            return [dict(zone) for zone in self._zones]

    def add_privacy_zone(self, type_: str, pattern: str):
        with self._zones_lock:
            with self.conn() as c:
                c.execute("INSERT INTO privacy_zones (type, pattern) VALUES (?, ?)", (type_, pattern))
            self._zones = None

    def remove_privacy_zone(self, zone_id: int):
        with self._zones_lock:
            with self.conn() as c:
                c.execute("DELETE FROM privacy_zones WHERE id = ?", (zone_id,))
            self._zones = None


db = Database()
