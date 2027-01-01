"""
Reseen — One search for everyone
The window, the bar and the agents all ask here, so that one question has one answer: what the
sentence says of a moment first (recall), then the words, then the meaning.
"""
import logging
import re
import time
from typing import List, Optional

import recall
from db import db, page_of
from document_passages import explain, preview
from embeddings import embed_batch, embed_text
from half_words import fold
from recall import says_nothing

log = logging.getLogger("reseen.find")

FEW = 3           # below it, pages holding only most of the words are shown too
MEANING = 0.30    # below this likeness, two texts have nothing in common
HELD = .6         # part of the question a page must hold to be a convincing answer
ALIKE = .5        # or how close to it in meaning; both measured with tests/measure/clues.py
PATIENCE = 1.0    # seconds an answer waits for the vectors just after the start: the words answer without them
NEWEST = 400      # captures read to answer a very short beginning of word
ENOUGH = 30       # pages that settle a very short beginning of word
POOL = 100        # pages ranked whatever is asked, so that asking for fewer never changes the first ones
# Part of the scale of each kind of match. Words come before meaning, and never move once shown.
EXACT, BEGUN, CLOSE, MEANT = (.8, 1.0), (.65, .8), (.5, .65), (0.0, .5)
RECENT = .15      # what a page of this very moment gains over one a week old
_ELISION = re.compile(r"^(?:[cdjlmnst]|qu)['’](?=\w{2})", re.IGNORECASE)


# ── Words ─────────────────────────────────────────────────

def groups(query: str) -> List[str]:
    """
    Words of a query as typed, without quotes. Boolean words are dropped,
    except the last one: "not" may be the beginning of "notion".
    """
    found = [_ELISION.sub("", g) for g in query.replace('"', ' ').replace('\0', ' ').split() if re.search(r'[^\W_]', g)]
    last = len(found) - 1
    found = [g for i, g in enumerate(found) if i == last or g.upper() not in ("OR", "AND", "NOT")]
    last = len(found) - 1
    # "la vidéo que je regardais": the small words of a sentence are rarely on the page.
    elided = {g.lower() for g in re.findall(r"(?<!\w)\w['’](\w+)", query)}      # "ai" in "j'ai"
    telling = [g for i, g in enumerate(found)
               if any(not says_nothing(w, "j'" if w.lower() in elided else "", query.isupper())
                      for w in re.findall(r"\w+", g)) or i == last and len(g) < 4]
    return telling if len(found) > 2 and telling else found


def quote(words: List[str]) -> str:
    """FTS5 query where punctuation and operators are plain text."""
    return " ".join(f'"{g}"' for g in words)


def one_per_page(results: List[dict]) -> List[dict]:
    """The same page seen many times is one answer: its best capture."""
    seen, kept = set(), []
    for row in results:
        page = page_of(row)
        if page is None or page not in seen:
            seen.add(page)
            kept.append(row)
    return kept


def search_words(find, query: str, limit: int, newest=None, half=None) -> List[dict]:
    """Exact matches first, completed by those where the last word is only a beginning."""
    typed = groups(query)
    if not typed:
        return []
    exact = quote(typed)
    results = find(exact, limit)
    for r in results:
        r["_kind"] = EXACT
    words = re.findall(r'[^\W_]+', fold(typed[-1]))
    word = words[-1] if words else ""
    if len(word) < 2 or len(results) >= limit:
        return results[:limit]

    beginning = re.compile(r'(?<![^\W_])' + r'[\W_]+'.join(map(re.escape, words)))
    def begins(r):
        return beginning.search(fold(" ".join(
            str(r.get(k) or "") for k in ("ocr_text", "window_title", "app_name", "url", "content"))))

    started = None
    if newest and len(word) <= 3:
        # FTS5 merges every word sharing the beginning, which takes seconds when it is common.
        # But then the latest captures are enough; and when they are not, it is rare and quick.
        latest = newest(quote(typed[:-1]), NEWEST)
        started = one_per_page([r for r in latest if begins(r)])
        if len(latest) == NEWEST and len(started) < min(limit, ENOUGH):
            started = None
    if started is None:
        started = find(f"{exact}*", limit)
    close = []
    if half and len(results) + len(started) < FEW:
        # Half remembered: a mistake, a piece of a word, or a word that was never there.
        close = half([w for g in typed for w in re.findall(r"[^\W_]+", g) if len(w) > 1], limit)
    if not half and not started and not results and sum(bool(re.search(r"\w", g)) for g in query.split()) >= 4:
        # A sentence is a description: without every word, those holding the most of them.
        started = find(" OR ".join(f'"{g}"' for g in typed), limit)
    if not half and not started and not results:
        # The index holds stems: "notificati" is not a beginning of "notif".
        for cut in (2, 4, 6):
            if len(word) - cut < 4 or started:
                break
            started = [r for r in find(f"{quote([*typed[:-1], typed[-1][:-cut]])}*", NEWEST) if begins(r)]

    known = {r["id"] for r in results}
    for kind, rows in ((BEGUN, started), (CLOSE, close)):
        for r in rows:
            if r["id"] not in known:
                known.add(r["id"])
                results.append({**r, "_kind": kind})
    return results[:limit]


# ── Ranking ───────────────────────────────────────────────

def merge(worded: List[dict], meant: List[dict]) -> List[dict]:
    """One list, best first, with a score from 0 to 1 and in "_why" how each page was found."""
    now = time.time()

    def place(row, kind, likeness):
        low, high = kind
        recent = max(0.0, 1.0 - (now - row.get("timestamp", now)) / 604800)
        row["score"] = low + (high - low) * min(1.0, (likeness + RECENT * recent) / (1 + RECENT))

    best = {}   # bm25 has no scale of its own: the best page of each kind gives it
    for row in worded:
        kind = row.setdefault("_kind", EXACT)
        best[kind] = max(best.get(kind, 0.0), abs(row.get("score") or 0.0))
    for row in worded:
        kind = row["_kind"]
        row["_why"] = ["text match"]
        place(row, kind, abs(row.get("score") or 0.0) / best[kind] if best[kind] else 0.0)
    results = one_per_page(sorted(worded, key=lambda row: -row["score"]))

    pages = {key: row for row in results for key in (row["id"], page_of(row)) if key}
    others = []
    for row in meant:
        row["_meaning"] = row["score"]
        page = page_of(row) or row["id"]
        if known := pages.get(row["id"]):
            if "semantic match" not in known["_why"]:
                known["_why"].append("semantic match")
                known["_meaning"] = row["_meaning"]
            if "_document_offset" in row:
                known["_document_offset"] = row["_document_offset"]
            continue
        if page in pages:
            # A different appearance cannot explain why the selected capture matched.
            continue
        row["_why"] = ["semantic match"]
        place(row, MEANT, max(0.0, row["score"]))
        pages[page] = row
        others.append(row)
    return results + sorted(others, key=lambda row: -row["score"])


# ── Questions ─────────────────────────────────────────────

def by_words(query: str, mode: str = "hybrid", limit: int = 30, **limits) -> tuple[List[dict], List[str]]:
    """
    Pages holding these words or close to them in meaning, and the close words that were looked for.
    Limits: app_filter, start_ts, end_ts, allowed_ids, allowed_source_types. They apply inside
    every query, before anything is cut.
    """
    worded, meant, close_words = [], [], []
    pool = max(limit, POOL)

    def half(words, count):
        found, understood = db.search_half(words, count, pages=True, **limits)
        close_words.extend(understood)
        return found

    if mode in ("text", "hybrid"):
        try:
            worded = search_words(lambda words, count: db.search_fts(words, count, pages=True, **limits), query, pool,
                                  newest=lambda words, count: db.newest_captures(words, count, **limits), half=half)
        except Exception as exc:
            log.warning("The search by words failed: %s", type(exc).__name__)   # its message may quote the question
    if mode in ("semantic", "hybrid"):
        vector = embed_text(query)
        if vector:
            meant = db.semantic_search(vector, pool, pages=True, **limits,
                                       **({"least": MEANING, "patience": PATIENCE} if mode == "hybrid" else {}))
    results = explain(merge(worded, meant)[:limit], query, groups(query), close_words, embed_batch)
    return preview(results, groups(query), close_words), close_words


def weak(results: List[dict]) -> bool:
    """No result holds enough of the question, nor is close enough to it: only suggestions."""
    return bool(results) and not any(row.get("_held", 0) >= HELD or row.get("_meaning", 0) >= ALIKE
                                     or row.get("_look", 0) >= 1 for row in results)


def answer(query: str, mode: str = "hybrid", limit: int = 30, start_ts: Optional[int] = None,
           end_ts: Optional[int] = None, allowed_ids: Optional[List[int]] = None,
           allowed_source_types: Optional[List[str]] = None) -> List[dict]:
    """What the window shows for this question, for someone who may see only a part of the memory:
    nothing outside these limits is returned, nor used to explain a result."""
    if mode == "hybrid":
        allowed = None
        if start_ts or allowed_ids is not None or allowed_source_types:
            allowed = db.ids_within(start_ts=start_ts, allowed_ids=allowed_ids, allowed_source_types=allowed_source_types)
        found = recall.search(query, limit=limit, start_ts=start_ts, end_ts=end_ts, allowed=allowed)
        if found["results"]:
            return preview([{**row, "_why": ["context match"]} for row in found["results"]], groups(query))
        if found["associative"] and found["words"]:
            query = " ".join(found["words"])
    return by_words(query, mode, limit, start_ts=start_ts, end_ts=end_ts, allowed_ids=allowed_ids,
                    allowed_source_types=allowed_source_types)[0]
