"""The last recorded session, the note the person wrote about it, and what it can reopen. Nothing is deduced."""
import re
import time
from os.path import basename, dirname

from comparison import page_title, searched
from db import BACKGROUND, db
from original_files import allowed_name, details, followed
from privacy import privacy_engine
from recall import clean_url, site_name
from sessions import MIN_CAPTURES, SESSION_GAP_SECS

DAYS = 7
MOST_PAGES = 8
MOST_FILES = 6
STATES = ("in_progress", "blocked", "waiting", "done")
_FILE_NAME = re.compile(r"(?i)[^\\/:*?\"<>|\n]{1,120}\.(?:pdf|docx?|xlsx?|pptx?|odt|ods|odp|txt|md|csv|rtf|png|jpe?g|webp|gif|tiff?)")


def _excluded(row) -> bool:
    return privacy_engine.excludes_address(row["url"]) or privacy_engine.excludes_app(row["app_name"])


def _last_session(now: int) -> list:
    """The captures of the last session, oldest first; a capture alone counts only when there is no other.
    A followed file is read by itself: that is no session of the person."""
    with db.conn() as c:
        rows = c.execute("SELECT id,timestamp,app_name,window_title,url,source,source_metadata FROM captures "
                         "WHERE timestamp BETWEEN ? AND ? AND is_private=0 AND source<>'file' AND source_metadata IS NOT ? "
                         "ORDER BY timestamp DESC,id DESC LIMIT 2000", (now - DAYS * 86400, now, BACKGROUND)).fetchall()
    session, alone, known = [], [], {}
    for row in rows:
        if (place := (row["url"], row["app_name"])) not in known:
            known[place] = _excluded(row)
        if known[place]:
            continue
        if session and session[-1]["timestamp"] - row["timestamp"] > SESSION_GAP_SECS:
            if len(session) >= MIN_CAPTURES:
                break
            alone, session = alone or session, []
        session.append(row)
    return (session if len(session) >= MIN_CAPTURES else alone or session)[::-1]


def _address(url: str) -> tuple[str, bool]:
    """(address without what follows the visit, is a video), or nothing for a search and what is no page."""
    try:
        address, video = clean_url(url or "")
    except ValueError:
        return "", False
    return ("", False) if not address.startswith(("https://", "http://")) or searched(address) else (address, video)


def pages_of(captures: list, most: int) -> list:
    """Each page once, the last seen first, a video at its last known second. Suggested items were not opened."""
    pages, read = {}, {}
    for row in reversed(captures):
        if row["url"] not in read:
            read[row["url"]] = ("", False) if len(pages) == most else _address(row["url"])
        address, video = read[row["url"]]
        known = details(row) if address else {}
        if not address or known.get("exposure") in ("recommendation", "post") or address not in pages and len(pages) == most:
            continue
        if address not in pages:
            site = site_name("chrome", address)
            pages[address] = {"capture_id": row["id"], "title": page_title(row["window_title"]) or site, "site": site,
                              "seen": row["timestamp"], "url": address}
        position = known.get("video_position")
        if video and pages[address]["url"] == address and isinstance(position, (int, float)):
            pages[address]["url"] = f"{address}&t={int(position)}s"
    return list(pages.values())


def _files(captures: list) -> list:
    """Followed documents named in the window titles. Two of one name are both offered, with their folder."""
    names = {}
    for row in captures:
        for part in re.split(r"\s[-–—|]\s", row["window_title"] or ""):
            if _FILE_NAME.fullmatch(name := part.strip(" ●*").lower()):
                names[name] = row["timestamp"]
    names = dict(list(names.items())[-200:])
    with db.conn() as c:
        known = c.execute("SELECT id,window_title,source_metadata FROM captures WHERE source='file' AND is_private=0 "
                          f"AND lower(window_title) IN ({','.join('?' * len(names))}) ORDER BY id DESC", list(names)).fetchall()
    files = {}
    for row in known:
        path = details(row).get("file_path")
        if isinstance(path, str) and followed(path) and allowed_name(path):
            files.setdefault(path.lower(), {"capture_id": row["id"], "title": row["window_title"], "folder": basename(dirname(path)),
                                            "seen": names[row["window_title"].lower()]})
    return sorted(files.values(), key=lambda file: -file["seen"])[:MOST_FILES]


def _source(row) -> dict:
    return {"id": row["id"], "timestamp": row["timestamp"], "app_name": row["app_name"] or "", "title": row["window_title"] or ""}


def build_resume_card(now: int | None = None) -> dict | None:
    session = _last_session(int(now or time.time()))
    if not session:
        return None
    ids = {row["id"] for row in session}
    # A note is deleted with the capture it is tied to. One written in an earlier session is still shown, with its date.
    with db.conn() as c:
        rows = c.execute("SELECT n.source_id,n.goal,n.state,n.blocker,n.next_step,n.version,n.updated_at,c.id,c.timestamp,c.app_name,"
                         "c.window_title,c.url FROM resume_notes n JOIN captures c ON c.id=n.source_id WHERE c.is_private=0 "
                         "ORDER BY n.updated_at DESC,n.source_id DESC").fetchall()
    rows = [row for row in rows if not _excluded(row)]
    row = next((row for row in rows if row["id"] in ids), rows[0] if rows else None)
    note = row and {**{key: row[key] for key in ("source_id", "goal", "state", "blocker", "next_step", "version", "updated_at")},
                    "source": _source(row), "earlier": row["id"] not in ids}
    return {"start_ts": session[0]["timestamp"], "end_ts": session[-1]["timestamp"], "capture_count": len(session),
            "user_note": note, "pages": pages_of(session, MOST_PAGES), "files": _files(session),
            "sources": [_source(row) for row in session[-3:][::-1]]}


def save_resume_note(source_id: int, expected_version: int, goal: str, state: str,
                     blocker: str, next_step: str, now: int | None = None) -> dict:
    goal, blocker, next_step = goal.strip(), blocker.strip(), next_step.strip()
    if any(len(value) > 500 for value in (goal, blocker, next_step)):
        raise ValueError("Resume fields must be at most 500 characters")
    if state not in STATES:
        raise ValueError("Invalid work state")
    card = build_resume_card(now)
    if not card or source_id not in {source["id"] for source in card["sources"]} | {(card["user_note"] or {}).get("source_id")}:
        raise ValueError("Source is not in the current resume card")
    with db.conn() as c:
        existing = c.execute(
            "SELECT version FROM resume_notes WHERE source_id=?", (source_id,),
        ).fetchone()
        if existing:
            if existing["version"] != expected_version:
                raise ValueError("Resume note changed; reload before editing")
            c.execute(
                "UPDATE resume_notes SET goal=?,state=?,blocker=?,next_step=?,"
                "version=version+1,updated_at=unixepoch() WHERE source_id=?",
                (goal, state, blocker, next_step, source_id),
            )
        elif expected_version == 0:
            c.execute(
                "INSERT INTO resume_notes(source_id,goal,state,blocker,next_step) "
                "VALUES (?,?,?,?,?)", (source_id, goal, state, blocker, next_step),
            )
        else:
            raise ValueError("Resume note changed; reload before editing")
    return build_resume_card(now)


def open_already(capture_ids: list) -> dict:
    """Which of these saved pages a browser shows now."""
    from open_tabs import already
    with db.conn() as c:
        rows = c.execute("SELECT id,timestamp,window_title,url,source_metadata FROM captures WHERE is_private=0 "
                         f"AND id IN ({','.join('?' * len(capture_ids))}) ORDER BY timestamp", capture_ids).fetchall()
    return already(pages_of(rows, len(rows)))
