"""A text saved by the browser extension has no picture. The screen was often captured at that moment:
its picture is lent to the text when shown, never copied, so it disappears with the capture it comes from."""
import json
import re

import recall
from db import db
from half_words import fold
from screen_windows import clean_title

PAGE_S = 600   # the text of a page is saved once, its screen may be captured a little before or after
ITEM_S = 30    # one item of a list: the list has moved on soon after
SHOWN = 0.6    # part of the words of its title that the screen must hold


def _address(url) -> str:
    try:
        return re.sub(r"^https?://(?:www\.)?", "", recall.clean_url(url or "")[0]).rstrip("/")
    except ValueError:
        return ""


def _words(text) -> set:
    return {word for word in re.findall(r"[^\W_]+", fold(text or "")) if len(word) > 2}


def _shows(title: set, text) -> bool:
    held = len(title & _words(text))
    return bool(title) and held >= min(2, len(title)) and held >= SHOWN * len(title)


def _lender(c, row, metadata):
    """The capture nearest in time that shows the same page, or for an item the page that listed it and its title."""
    item = metadata.get("exposure") in ("recommendation", "post")
    seen = metadata.get("seen_on") if item else None
    place = _address(seen.get("url") if isinstance(seen, dict) else None if item else row["url"])
    # YouTube and X do not say which of their pages listed the item: any page of the site that shows its title will do.
    site = _address(row["url"]).split("/")[0] if item and not seen else ""
    name = clean_title(row["window_title"])
    title = _words(name.split(" · ", 1)[-1]) if item else set()
    if not (place or site) or (item and not title):
        return None
    at, reach = row["timestamp"], ITEM_S if item else PAGE_S
    # "+is_private" and the index on time: a few rows are read, whatever the size of the memory.
    near = c.execute(
        f"SELECT id,url,window_title{',ocr_text' if item else ''} FROM captures WHERE timestamp BETWEEN ? AND ? "
        "AND +is_private=0 AND source='screen' AND coalesce(image_path,'') || coalesce(thumbnail_path,'') <> '' "
        "ORDER BY abs(timestamp - ?), id", (at - reach, at + reach, at)).fetchall()
    for other in near:
        if other["url"]:
            address = _address(other["url"])
            same = address.split("/")[0] == site if site else address == place
        else:   # the address bar could not be read
            same = not item and len(name) >= 12 and clean_title(other["window_title"]).startswith(name)
        if same and (not item or _shows(title, other["ocr_text"])):
            return other["id"]
    return None


def lend(rows: list) -> list:
    """Adds "picture_id", the capture whose picture may stand for this text, to rows that have none."""
    bare = {row["id"]: row for row in rows if row.get("source") in ("browser", "youtube")
            and not (row.get("image_path") or row.get("thumbnail_path"))}
    if bare:
        with db.reading() as c:
            for saved in c.execute("SELECT id,timestamp,url,window_title,source_metadata FROM captures WHERE +is_private=0 "
                                   f"AND id IN ({','.join('?' * len(bare))})", list(bare)).fetchall():
                try:
                    metadata = json.loads(saved["source_metadata"] or "{}")
                except ValueError:
                    metadata = {}
                if lender := _lender(c, saved, metadata if isinstance(metadata, dict) else {}):
                    bare[saved["id"]]["picture_id"] = lender
    return rows
