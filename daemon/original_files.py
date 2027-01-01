"""
Reseen — The original of a followed document
A result must lead back to the very file it came from: renamed, moved, or saved again by a program
that writes a new file in place of the old one. Windows gives each file a number that a rename keeps;
the bytes decide when that number changed. Another file at the old place is never taken for it.
Nothing outside the folders the person chose is looked at.
"""
import ctypes
import hashlib
import json
import logging
import os
import re
import stat as modes
import time
from typing import Dict, Iterator, List, Optional

from config import config
from db import db

log = logging.getLogger("reseen.files")

NOISE = {"node_modules", "__pycache__", "venv"}
# Opened from a result. Everything else is only shown in its folder: some files run, and a table or an
# office document can start something too.
OPENS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff",
         ".txt", ".md", ".markdown", ".rst", ".log"}
_ELSEWHERE = 0x1000 | 0x40000 | 0x400000   # content kept by a cloud service: reading it would download it
_REMOTE = 4                                # GetDriveTypeW
LOOKING = 5.0                              # seconds spent at most to find a file again on request


# ── Identity ──────────────────────────────────────────────

def identity(found: os.stat_result) -> dict:
    return {"file_id": f"{found.st_dev:x}-{found.st_ino:x}" if found.st_ino else "",
            "file_born": getattr(found, "st_birthtime_ns", 0),
            "file_mtime_ns": found.st_mtime_ns, "file_size": found.st_size}


def same_file(known: dict, now: dict) -> bool:
    """The same file, whatever its name and its content. The date of birth is for the disks that give a number again."""
    return bool(known.get("file_id")) and all(known.get(key) == now[key] for key in ("file_id", "file_born"))


def unchanged(known: dict, now: dict) -> bool:
    return same_file(known, now) and all(known.get(key) == now[key] for key in ("file_mtime_ns", "file_size"))


def fingerprint(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def same_bytes(known: dict, path, now: dict) -> bool:
    try:
        return bool(known.get("file_sha256")) and known.get("file_size") == now["file_size"] and \
            fingerprint(path) == known["file_sha256"]
    except OSError:
        return False


# ── Places ────────────────────────────────────────────────

def key(path) -> str:
    return os.path.normcase(os.path.abspath(path))


def chosen_folders() -> List[str]:
    folders = config.get("connector_file_watch_dirs", [])
    return [folder for folder in folders if isinstance(folder, str) and folder.strip()] if isinstance(folders, list) else []


def followed(path, folders: Optional[List[str]] = None) -> bool:
    """Inside a folder the person follows now. It does not touch the disk of a folder that is away."""
    path = key(path)
    for folder in chosen_folders() if folders is None else folders:
        for root in {key(folder), os.path.normcase(os.path.realpath(folder))}:
            if path.startswith(root.rstrip("\\/") + os.sep):
                return True
    return False


def on_this_computer(path: str) -> bool:
    """A plain path of a disk of this computer: no share, no mapped drive, no hidden stream, no device."""
    if not re.match(r"[A-Za-z]:[\\/]", path) or re.search(r'[:*?"<>|\x00-\x1f]', path[2:]):
        return False
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(path[:3].replace("/", "\\")) not in (0, 1, _REMOTE)
    except AttributeError:
        return False


def allowed_name(path) -> bool:
    """The name follows the same rules as when a file is read, private mode aside: nothing is recorded here."""
    from privacy import privacy_engine
    name = os.path.basename(path)
    if privacy_engine.excludes_app("FileSystem") or privacy_engine.text_hits_private_zone(f"{name}\n{path}"):
        return False
    return privacy_engine.private_mode or privacy_engine.should_capture("FileSystem", name, "")[0]


def walk(folder) -> Iterator[os.DirEntry]:
    """Every file under a chosen folder, without hidden folders, links, nor what tools put there."""
    waiting = [str(folder)]
    while waiting:
        try:
            entries = list(os.scandir(waiting.pop()))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.name in NOISE:
                continue
            try:
                if entry.is_symlink() or entry.is_junction():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    waiting.append(entry.path)
                elif entry.is_file(follow_symlinks=False) and not (
                        getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & _ELSEWHERE):
                    yield entry
            except OSError:
                continue   # moved or locked meanwhile


def look_at(path) -> Optional[dict]:
    try:
        found = os.stat(path)
        return identity(found) if modes.S_ISREG(found.st_mode) else None
    except (OSError, ValueError):
        return None


# ── What the memory knows of them ─────────────────────────

def details(row) -> dict:
    try:
        found = row["source_metadata"]
        found = json.loads(found) if isinstance(found, str) else found
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


# Each query has its own index: the source is stored after the text, too far to look for it in every capture.
_VISIBLE = "FROM captures WHERE source='file' AND is_private=0"
_HIDDEN = "FROM captures INDEXED BY idx_cap_context WHERE is_private=1 AND source='file'"


def known_files() -> List[dict]:
    """One entry for each version of each followed file, oldest first."""
    with db.conn() as c:
        rows = [row for where in (_VISIBLE, _HIDDEN) for row in c.execute(f"SELECT id, source_metadata {where}").fetchall()]
    found = [{**details(row), "id": row["id"]} for row in sorted(rows, key=lambda row: row["id"])]
    return [entry for entry in found if isinstance(entry.get("file_path"), str)]


def note(ids: List[int], path: str, now: dict, sha: Optional[str] = None):
    """Where a file is now. Its text, its vectors and its date stay; its former name still finds it."""
    name = os.path.basename(path)
    values = {"file_path": path, **now, **({"file_sha256": sha} if sha else {})} if now else {"file_path": path}
    pairs = [part for item in values.items() for part in (f"$.{item[0]}", item[1])]
    with db.conn() as c:
        for capture in ids:
            row = c.execute("SELECT window_title, tags FROM captures WHERE id=?", (capture,)).fetchone()
            if not row:
                continue
            tags, former = json.loads(row["tags"] or "[]"), row["window_title"]
            if former != name and former and former not in tags:
                tags.append(former)
            c.execute(f"UPDATE captures SET window_title=?, tags=?, source_metadata=json_set(source_metadata"
                      f"{', ?, ?' * len(values)}) WHERE id=?", (name, json.dumps(tags), *pairs, capture))


def apply_rights(folders: Optional[List[str]] = None) -> int:
    """What came from a folder no longer followed leaves every answer; it comes back with the folder."""
    folders = chosen_folders() if folders is None else folders
    place = "json_extract(source_metadata,'$.file_path')"
    with db.conn() as c:
        gone = [row[0] for row in c.execute(f"SELECT id, {place} {_VISIBLE} AND json_valid(source_metadata)")
                if row[1] and not followed(row[1], folders)]
        back = [row[0] for row in c.execute(f"SELECT id, {place} {_HIDDEN} AND json_valid(source_metadata) "
                                            "AND json_extract(source_metadata,'$.revoked')") if followed(row[1], folders)]
        c.executemany("UPDATE captures SET is_private=1, source_metadata=json_set(source_metadata,'$.revoked',1) WHERE id=?",
                      [(i,) for i in gone])
        c.executemany("UPDATE captures SET is_private=0, source_metadata=json_remove(source_metadata,'$.revoked') WHERE id=?",
                      [(i,) for i in back])
    if gone:
        db.forgotten += 1
    if gone or back:
        db.passages.changed({*gone, *back})
        log.info("Documents of folders no longer followed: %d set aside, %d back", len(gone), len(back))
    return len(gone)


# ── Back to the original ──────────────────────────────────

def _elsewhere(known: dict) -> Optional[tuple]:
    end = time.monotonic() + LOOKING
    for folder in chosen_folders():
        if not on_this_computer(os.path.realpath(folder)):
            continue
        for entry in walk(os.path.realpath(folder)):
            if time.monotonic() > end:
                return None
            now = look_at(entry.path)
            if now and (same_file(known, now) or same_bytes(known, entry.path, now)) and allowed_name(entry.path):
                return entry.path, now
    return None


def _others(capture: dict, path: str) -> List[dict]:
    """Other documents of the memory that may be the one looked for: a later version, or one with the same name."""
    with db.conn() as c:
        rows = c.execute(f"SELECT id, window_title, source_metadata {_VISIBLE} AND id<>? AND json_valid(source_metadata) AND "
                         "(window_title=? OR json_extract(source_metadata,'$.file_path')=?) ORDER BY id DESC LIMIT 20",
                         (capture["id"], os.path.basename(path), path)).fetchall()
    found = []
    for row in rows:
        place = details(row).get("file_path")
        if isinstance(place, str) and followed(place) and allowed_name(place):
            found.append({"id": row["id"], "title": row["window_title"], "folder": os.path.basename(os.path.dirname(place))})
    return found[:3]


def locate(capture: dict) -> dict:
    """{"state", "path", "opens", "others"}. state: "same", "changed" since it was read, "other" when something else
    is at its place, "missing", or "" when it may not be looked for."""
    known = details(capture)
    path = known.get("file_path")
    if capture.get("source") != "file" or capture.get("is_private") or not isinstance(path, str) or \
            not on_this_computer(path) or not followed(path) or not allowed_name(path):
        return {"state": ""}
    path = os.path.normpath(path)
    now, state = look_at(path), None
    if now and not known.get("file_id"):    # read by an earlier version, and not looked at since
        modified = known.get("file_mtime")
        state = "same" if modified == now["file_mtime_ns"] // 10**9 else "changed"
        return {"state": state, "path": path, "opens": False, "others": []} if _inside(path) else {"state": ""}
    if now and (unchanged(known, now) or same_bytes(known, path, now)):
        state = "same"
    elif now and same_file(known, now):
        state = "changed"
    elif known.get("file_id") and (found := _elsewhere(known)):
        path, now = found
        state = "same" if unchanged(known, now) or same_bytes(known, path, now) else "changed"
        note([capture["id"]], path, {} if state == "changed" else now)
    if state is None:
        return {"state": "other" if now else "missing", "others": _others(capture, path)}
    if not _inside(path):
        return {"state": ""}
    return {"state": state, "path": path, "opens": os.path.splitext(path)[1].lower() in OPENS, "others": []}


def _inside(path: str) -> bool:
    """A link on the way could lead out of the chosen folders."""
    try:
        real = os.path.realpath(path, strict=True)
    except OSError:
        return False
    return on_this_computer(real) and followed(real) and os.path.splitext(real)[1].lower() == os.path.splitext(path)[1].lower()


def pdf_viewer() -> str:
    """The program Windows opens PDF files with, "" when it is not a plain program."""
    try:
        size = ctypes.c_ulong(1024)
        found = ctypes.create_unicode_buffer(size.value)
        if ctypes.windll.shlwapi.AssocQueryStringW(0, 2, ".pdf", "open", found, ctypes.byref(size)):   # ASSOCSTR_EXECUTABLE
            return ""
        return found.value if os.path.isfile(found.value) else ""
    except (AttributeError, OSError):
        return ""
