"""
Reseen — A copy of the memory that the person keeps, and its return
One file ending in .reseen. It is a plain ZIP, so that its parts can always be taken out, and
each part is closed the way the memory itself is (vault.py):
  about.json   format, version, and the key of this file, closed once for each thing that opens it:
               the recovery key, and the password when there is one
  manifest     closed: settings, counts, then the name, size and SHA-256 of every other part
  memory.db    the database, SQLCipher
  pictures/N   each picture, AES-256-GCM
Every backup has a key of its own. The keys given to agents, their programs and the key of the
browser extension are left out: they are given again after a return.

A return never writes over a memory: it needs an empty one. Everything is checked and prepared
beside it, then takes its place at the next start, before anything opens the database.
"""
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import struct
import time
import zipfile
from contextlib import closing
from pathlib import Path

import vault
from config import CAPTURES_DIR, DATA_DIR, DB_PATH, DEFAULTS, config

log = logging.getLogger("reseen.backup")

SUFFIX = ".reseen"
FORMAT, VERSION = "reseen-backup", 1
STAGING = DATA_DIR / "restore"
READY = "ready"                     # written last: without it, what was prepared is incomplete
LARGEST_ABOUT, LARGEST_MANIFEST = 1 << 16, 1 << 28
PICTURE = re.compile(r"[A-Za-z0-9_-]{1,150}\.(?:webp|avif)")
PERMISSIONS = ("agent_programs", "agent_access_log", "agent_grants")
MEMORY = ("captures", "clipboard_entries", "memory_objects", "memory_proposals", "projects")
# What starts to collect, downloads or listens is decided on each computer.
OF_THIS_COMPUTER = ("capture_enabled", "clipboard_enabled", "feed_pictures_enabled", "connector_file_enabled",
                    "private_mode", "vision_enabled", "api_port")
ADDED_UP = ("blacklisted_apps", "blacklisted_urls")

outcome = None                      # of the return prepared before this start: restored | not-empty


class Damaged(ValueError):
    """Not a backup, or not whole."""


class Newer(ValueError):
    """Written by a later version."""


class WrongKey(ValueError):
    """Neither this recovery key nor this password opens the file."""


class NotEmpty(ValueError):
    """There is already a memory here."""


class Changing(RuntimeError):
    """Something was deleted while it was copied."""


def _nothing(_done, _total):
    pass


# ── The copy ──────────────────────────────────────────────

def place(target, replace: bool = False) -> Path:
    """Where a backup may be written."""
    target = Path(target)
    if not target.is_absolute() or target.suffix.lower() != SUFFIX or not target.parent.is_dir():
        raise ValueError("Choose a file ending in .reseen in an existing folder")
    if target.resolve().is_relative_to(DATA_DIR.resolve()):
        raise ValueError("Choose a folder outside the memory: a copy beside it is lost with it")
    if target.exists() and not replace:
        raise FileExistsError(str(target.name))
    return target


def create(target, password: str = "", replace: bool = False, progress=_nothing) -> dict:
    """Writes the whole memory in one file, reads it back, and only then gives it its name."""
    target = place(target, replace)
    vault.check_password(password)
    if vault.renewing():
        raise vault.Renewing("The key is being replaced")
    key = secrets.token_bytes(32)
    wraps = {"recovery": vault.seal(key, vault._part("backup"))}
    if vault.has_password():
        salt = secrets.token_bytes(16)
        wraps["password"] = vault._close(key, (salt, vault._stretch(password, salt)))
    about = {"format": FORMAT, "version": VERSION, "opens": {
        name: base64.b64encode(wrap).decode() for name, wrap in wraps.items()}}
    part, snapshot = target.with_name(target.name + ".part"), target.with_name(target.name + ".part-db")
    try:
        for attempt in range(3):
            try:
                manifest = _write(part, snapshot, key, about, progress)
                break
            except Changing:                        # what the person deletes must not be in the file
                if attempt == 2:
                    raise
        with zipfile.ZipFile(part) as archive:
            for entry in manifest["files"]:
                _read(archive, entry)
        vault._move(part, target)
    finally:
        for path in (part, snapshot, snapshot.with_name(snapshot.name + "-journal")):
            path.unlink(missing_ok=True)
    log.info("Backup written: %d captures, %d pictures", manifest["counts"]["captures"], len(manifest["files"]) - 1)
    return {"path": str(target), "bytes": target.stat().st_size, "counts": manifest["counts"],
            "pictures": len(manifest["files"]) - 1, "made_at": manifest["made_at"], "opens_with": sorted(wraps)}


def _snapshot(target: Path, key: bytes):
    """The database at one instant, while the service goes on writing."""
    target.unlink(missing_ok=True)
    with closing(vault.connect(DB_PATH, timeout=10, isolation_level=None)) as c:
        c.execute(f"ATTACH DATABASE ? AS copy KEY \"x'{vault._part('database', key).hex()}'\"", (str(target),))
        c.execute("BEGIN")
        version = c.execute("PRAGMA main.user_version").fetchone()[0]
        c.execute("SELECT sqlcipher_export('copy')").fetchall()
        c.execute(f"PRAGMA copy.user_version={int(version)}")
        c.execute("COMMIT")
        c.execute("DETACH DATABASE copy")


def _open_copy(path: Path, key: bytes):
    c = vault.connect(path, key=key, isolation_level=None)
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA secure_delete=ON")
    return c


def _tables(c) -> set:
    return {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _forget_permissions(c):
    known = _tables(c)
    for table in (*PERMISSIONS, "file_deletion_queue"):
        if table in known:
            c.execute(f"DELETE FROM {table}")


def _counts(c) -> dict:
    known = _tables(c)
    return {table: c.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in MEMORY if table in known}


def _write(part: Path, snapshot: Path, key: bytes, about: dict, progress) -> dict:
    _snapshot(snapshot, key)
    root, files, moved = CAPTURES_DIR.resolve(), [], []
    with closing(_open_copy(snapshot, key)) as c, part.open("wb") as handle:
        _forget_permissions(c)
        rows = c.execute("SELECT id,image_path,thumbnail_path FROM captures ORDER BY id").fetchall()
        seen = set()
        with zipfile.ZipFile(handle, "w") as archive:
            for at, (capture, *paths) in enumerate(rows):
                for column, path in zip(("image_path", "thumbnail_path"), paths):
                    for path in (path, None):
                        path = path or _current(capture, column)   # replaced by its smaller copy meanwhile
                        source = Path(path or "-")
                        if not path or source.name in seen or not PICTURE.fullmatch(source.name) \
                                or not source.resolve().is_relative_to(root):
                            break
                        try:
                            content = vault.read_picture(source)
                        except FileNotFoundError:
                            continue
                        except OSError:
                            log.warning("A damaged picture is not in the backup")
                            break
                        _add(archive, files, f"pictures/{len(files) + 1}", source.name, vault.seal(content, key))
                        seen.add(source.name)
                        break
                    if path and path != paths[column == "thumbnail_path"]:
                        moved.append((column, path, capture))
                if at % 50 == 0:
                    progress(at, len(rows) + 1)
            for column, path, capture in moved:
                c.execute(f"UPDATE captures SET {column}=? WHERE id=?", (path, capture))
            with closing(vault.connect(DB_PATH, timeout=10)) as live:
                if {row[0] for row in rows} - {row[0] for row in live.execute("SELECT id FROM captures")}:
                    raise Changing("Something was deleted during the copy")
            _sound(c)
            manifest = {"format": FORMAT, "version": VERSION, "made_at": int(time.time()), "counts": _counts(c),
                        "schema": c.execute("PRAGMA user_version").fetchone()[0], "settings": config.all(), "files": files}
            c.close()
            digest = _digest(snapshot)
            files.append({"entry": "memory.db", "name": "memory.db", "size": snapshot.stat().st_size, "sha256": digest})
            archive.write(snapshot, "memory.db")
            archive.writestr("manifest", vault.seal(json.dumps(manifest).encode(), key))
            archive.writestr("about.json", json.dumps(about, indent=1))
        handle.flush()
        os.fsync(handle.fileno())
    progress(1, 1)
    return manifest


def _current(capture: int, column: str) -> str:
    with closing(vault.connect(DB_PATH, timeout=10)) as live:
        row = live.execute(f"SELECT {column} FROM captures WHERE id=?", (capture,)).fetchone()
    return row[0] if row and row[0] else ""


def _add(archive, files, entry, name, content):
    archive.writestr(entry, content)
    files.append({"entry": entry, "name": name, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()})


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _sound(c):
    if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or c.execute("PRAGMA foreign_key_check").fetchone():
        raise Damaged("The database of the backup is damaged")


# ── The return ────────────────────────────────────────────

def _read(archive, entry: dict, target: Path | None = None) -> bytes:
    """One part, whole and unchanged since the backup. Large ones go straight to a file."""
    info = archive.getinfo(entry["entry"])
    if info.file_size != entry["size"] or info.compress_type != zipfile.ZIP_STORED:
        raise Damaged("A part of the backup is not the one that was written")
    digest, kept = hashlib.sha256(), []
    with archive.open(info) as source, (target.open("wb") if target else open(os.devnull, "wb")) as out:
        while block := source.read(1 << 20):
            digest.update(block)
            out.write(block)
            if not target and entry["entry"] != "memory.db":
                kept.append(block)
    if digest.hexdigest() != entry["sha256"]:
        raise Damaged("A part of the backup was changed")
    return b"".join(kept)


def unlock(archive, recovery_key: str = "", password: str = "") -> tuple[bytes, dict]:
    """(key, manifest) of a backup. Nothing of the file is believed before one of its keys opened it."""
    try:
        if archive.getinfo("about.json").file_size > LARGEST_ABOUT or archive.getinfo("manifest").file_size > LARGEST_MANIFEST:
            raise Damaged("Not a backup")
        about = json.loads(archive.read("about.json"))
        if about["format"] not in (FORMAT, "remivue-backup"):      # the second, before the release
            raise Damaged("Not a backup")
        if about["version"] > VERSION:
            raise Newer("This backup was written by a later version")
        wraps = {name: base64.b64decode(wrap, validate=True) for name, wrap in about["opens"].items()}
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        if isinstance(exc, (Damaged, Newer)):
            raise
        raise Damaged("Not a backup") from exc
    key = None
    if recovery_key:
        try:
            key = vault.unseal(wraps["recovery"], [vault._part("backup", vault.read_code(recovery_key))])
        except (vault.Locked, OSError, KeyError) as exc:
            raise WrongKey("This recovery key does not open the backup") from exc
    elif password and "password" in wraps:
        try:
            key = vault._open(wraps["password"], password)
        except vault.NeedsPassword as exc:
            raise WrongKey("This password does not open the backup") from exc
    if key is None or len(key) != 32:
        raise WrongKey("The recovery key or the password of the backup is needed")
    try:
        manifest = json.loads(vault.unseal(archive.read("manifest"), [key]))
    except (OSError, ValueError) as exc:
        raise Damaged("The list of the backup is damaged") from exc
    names = [entry["name"] for entry in manifest["files"]]
    if len(set(names)) != len(names) or any(name != "memory.db" and not PICTURE.fullmatch(name) for name in names):
        raise Damaged("The list of the backup is damaged")
    return key, manifest


def inspect(source, recovery_key: str = "", password: str = "") -> dict:
    """What a backup holds, before anything is prepared."""
    from db import SUPPORTED_SCHEMA_VERSION
    try:
        with zipfile.ZipFile(source) as archive:
            _, manifest = unlock(archive, recovery_key, password)
    except (zipfile.BadZipFile, EOFError, NotImplementedError, struct.error) as exc:
        raise Damaged("Not a backup, or not whole") from exc
    if manifest["schema"] > SUPPORTED_SCHEMA_VERSION:
        raise Newer("This backup was written by a later version")
    return {"made_at": manifest["made_at"], "counts": manifest["counts"], "pictures": len(manifest["files"]) - 1}


def is_empty() -> bool:
    if not DB_PATH.exists() or not DB_PATH.stat().st_size:
        return True
    with closing(vault.connect(DB_PATH, timeout=10)) as c:
        return not any(_counts(c).values())


def prepare(source, recovery_key: str = "", password: str = "", progress=_nothing) -> dict:
    """Checks a whole backup and gets it ready beside the memory, which is not touched."""
    if vault.renewing():
        raise vault.Renewing("The key is being replaced")
    if not is_empty():
        raise NotEmpty("There is already a memory here")
    found = inspect(source, recovery_key, password)
    forget_prepared()
    try:
        with zipfile.ZipFile(source) as archive:
            key, manifest = unlock(archive, recovery_key, password)
            size = sum(entry["size"] for entry in manifest["files"])
            database = next((entry for entry in manifest["files"] if entry["entry"] == "memory.db"), None)
            if not database:
                raise Damaged("The backup has no database")
            if shutil.disk_usage(DATA_DIR).free < size + 2 * database["size"] + (100 << 20):
                raise OSError(28, "Not enough room")
            (STAGING / "pictures").mkdir(parents=True)
            _read(archive, database, STAGING / "archive.db")
            pictures = [entry for entry in manifest["files"] if entry is not database]
            for at, entry in enumerate(pictures):
                content = vault.unseal(_read(archive, entry), [key])
                (STAGING / "pictures" / entry["name"]).write_bytes(vault.seal(content))
                if at % 50 == 0:
                    progress(at, len(pictures) + 1)
        found["expired"] = _settle(STAGING / "archive.db", key, manifest, {entry["name"] for entry in pictures})
        (STAGING / "archive.db").unlink()
        vault._write(STAGING / "settings.json", json.dumps(manifest["settings"]).encode())
        vault._write(STAGING / READY, b"1")
    except BaseException as exc:
        forget_prepared()
        if isinstance(exc, (zipfile.BadZipFile, EOFError, KeyError, NotImplementedError, struct.error, vault.sqlite3.DatabaseError)):
            raise Damaged("The backup is damaged") from exc
        raise
    progress(1, 1)
    return found


def _settle(database: Path, key: bytes, manifest: dict, pictures: set) -> int:
    """The restored database for this computer: its folder, its key, and what was refused here.
    Gives how many captures had passed their time since the backup."""
    from db import Database
    settings = manifest["settings"]
    with closing(vault.connect(DB_PATH, timeout=10)) as live:
        kept = live.execute("SELECT key,value FROM settings WHERE key LIKE 'ignored-file:%' OR key='cleared_at'").fetchall() \
            if "settings" in _tables(live) else []
    c, expired = _open_copy(database, key), 0
    try:
        _sound(c)
        if _counts(c) != manifest["counts"] or c.execute("PRAGMA user_version").fetchone()[0] != manifest["schema"]:
            raise Damaged("The database is not the one of this backup")
        c.execute("BEGIN IMMEDIATE")
        _forget_permissions(c)
        for name, value in kept:                    # deleted here once: it does not come back
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET "
                      "value=max(CAST(value AS INTEGER),CAST(excluded.value AS INTEGER))", (name, value))
        c.execute("DELETE FROM captures WHERE source='file' AND 'ignored-file:'||image_hash IN (SELECT key FROM settings)")
        days = settings.get("retention_days") if settings.get("auto_purge") else 0
        if type(days) in (int, float) and days > 0:  # expired since the backup
            cutoff = int(time.time() - days * 86400)
            expired = c.execute("SELECT count(*) FROM captures WHERE timestamp<?", (cutoff,)).fetchone()[0]
            c.execute("DELETE FROM captures WHERE timestamp<?", (cutoff,))
            c.execute("DELETE FROM clipboard_entries WHERE timestamp<?", (cutoff,))
            c.execute("INSERT INTO clipboard_fts(clipboard_fts) VALUES('rebuild')")
        Database._drop_unused_entities(c)
        used = set()
        for column in ("image_path", "thumbnail_path"):
            for capture, path in c.execute(f"SELECT id,{column} FROM captures WHERE {column}<>''").fetchall():
                name = re.split(r"[\\/]", path)[-1]
                used.add(name)
                c.execute(f"UPDATE captures SET {column}=? WHERE id=?",
                          (str(CAPTURES_DIR / name) if name in pictures else "", capture))
        c.execute("COMMIT")
    except BaseException:
        c.close()
        raise
    for name in pictures - used:
        (STAGING / "pictures" / name).unlink()
    vault._copy(c, STAGING / "memory.db")            # closes it, and reads the result back
    return expired


def forget_prepared():
    if STAGING.exists():
        shutil.rmtree(STAGING)


def finish() -> bool:
    """At the start, before the database is opened. A stop at any moment is taken up at the next one:
    the database goes last, and until then the memory in place is the empty one."""
    global outcome
    if not STAGING.is_dir():
        return False
    ready, database = (STAGING / READY).exists(), STAGING / "memory.db"
    if ready and database.exists():
        if not is_empty():                           # something was kept since: it matters more
            log.error("The backup was not restored: the memory is no longer empty")
            outcome = "not-empty"
            forget_prepared()
            return False
        for picture in list((STAGING / "pictures").iterdir()):
            vault._move(picture, CAPTURES_DIR / picture.name)
        settings = json.loads((STAGING / "settings.json").read_text(encoding="utf-8"))
        given = {name: value for name, value in settings.items()
                 if name in DEFAULTS and name not in OF_THIS_COMPUTER and type(value) is type(DEFAULTS[name])}
        for name in ADDED_UP:
            given[name] = list(dict.fromkeys([*config.get(name, []), *given.get(name, [])]))
        config.update(given)
        for ending in ("-wal", "-shm", "-journal"):  # of the empty one: never beside another database
            Path(f"{DB_PATH}{ending}").unlink(missing_ok=True)
        vault._move(database, DB_PATH)
        outcome = "restored"
        log.info("The backup is back")
    elif ready:                                      # stopped once everything was in place
        outcome = "restored"
    forget_prepared()
    return outcome == "restored"
