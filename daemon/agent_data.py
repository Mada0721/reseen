"""Small, policy-filtered read models for external agents."""
import base64
import json
import time
from datetime import datetime

import find
from capsules import NOTICE
from db import db
from memory_broker import _safe_excerpt, _safe_url, passage

FOUND = 50          # captures a search can give, over all its pages


def _cursor(**place) -> str:
    return base64.urlsafe_b64encode(json.dumps(place, separators=(",", ":")).encode()).decode()


def _place(cursor: str, **kinds) -> dict:
    """Where the page before stopped. It opens nothing: the limits of the key apply to each page again."""
    try:
        place = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        if (set(place) != set(kinds) or any(type(place[name]) not in kind for name, kind in kinds.items())
                or any(type(i) is not int for i in place.get("seen", []))):
            raise ValueError
        return place
    except (ValueError, TypeError) as exc:
        raise ValueError("Unknown cursor. Start again without it.") from exc


def _scope(grant: dict | None, start: int | None = None,
           end: int | None = None) -> tuple[str | None, list]:
    """Build a capture predicate before aggregation or LIMIT; None means deny all."""
    where = ["c.is_private=0"]
    params: list = []
    if grant and grant.get("not_before") is not None:
        start = max(start or 0, grant["not_before"])
    if start is not None:
        where.append("c.timestamp>=?")
        params.append(start)
    if end is not None:
        where.append("c.timestamp<=?")
        params.append(end)
    if grant:
        sources = grant.get("source_types") or []
        if sources:
            where.append(f"LOWER(COALESCE(c.source,'screen')) IN ({','.join('?' for _ in sources)})")
            params.extend(sources)
        ids = grant.get("source_ids") or []
        if ids:
            where.append(f"c.id IN ({','.join('?' for _ in ids)})")
            params.extend(ids)
        project_ids = grant.get("project_ids") or []
        if project_ids:
            where.append("EXISTS (SELECT 1 FROM project_captures pc "
                         "WHERE pc.capture_id=c.id AND pc.project_id IN (" +
                         ",".join("?" for _ in project_ids) + "))")
            params.extend(project_ids)
    return " AND ".join(where), params


def _newest(grant: dict | None, start: int | None, end: int | None, limit: int, after: tuple | None = None):
    """A page of permitted captures as an agent sees them, newest first, and where the next one begins."""
    where, params = _scope(grant, start, end)
    if after:
        where += " AND (c.timestamp,c.id)<(?,?)"
        params += after
    sql = ("SELECT c.id,c.timestamp,c.app_name,c.window_title,c.url,c.source "
           "FROM captures c WHERE " + where + " ORDER BY c.timestamp DESC,c.id DESC LIMIT ?")
    with db.conn() as c:
        rows = c.execute(sql, [*params, limit + 1]).fetchall()
    more, rows = len(rows) > limit, rows[:limit]
    captures = [{"id": row["id"], "timestamp": row["timestamp"],
                 "app_name": _safe_excerpt(row["app_name"] or "", 120),
                 "title": _safe_excerpt(row["window_title"] or "", 180),
                 "url": _safe_url(row["url"] or ""),
                 "source": _safe_excerpt(row["source"] or "screen", 40)} for row in rows]
    return captures, (rows[-1]["timestamp"], rows[-1]["id"]) if more else None


def recent_captures(grant: dict | None, hours: int = 2, limit: int = 10, cursor: str = "") -> dict:
    hours = min(max(int(hours), 1), 24 * 30)
    limit = min(max(int(limit), 1), 100)
    end = int(time.time())
    start, after = end - hours * 3600, None
    if cursor:   # the same period as the first page, whatever was captured since
        place = _place(cursor, start=(int,), end=(int,), at=(int,), id=(int,))
        start, end, after = place["start"], place["end"], (place["at"], place["id"])
    captures, rest = _newest(grant, start, end, limit, after)
    return {"notice": NOTICE, "captures": captures, "hours": hours, "total": len(captures),
            "next_cursor": _cursor(start=start, end=end, at=rest[0], id=rest[1]) if rest else None}


def search_page(grant: dict | None, query: str, mode: str = "hybrid", limit: int = 8, max_chars: int = 5000,
                start_ts: int | None = None, cursor: str = "") -> dict:
    """What the window finds for this question among the permitted captures, one page at a time. The cursor
    names what was given already, so that a page neither repeats nor skips when something is deleted between two."""
    from agent_grants import allowed_capture_ids
    query = " ".join((query or "").split())[:500]
    if not query:
        raise ValueError("A question is required")
    place = (_place(cursor, start=(int, type(None)), end=(int,), seen=(list,)) if cursor
             else {"start": start_ts, "end": int(time.time()), "seen": []})
    start = max(place["start"] or 0, (grant or {}).get("not_before") or 0) or None
    seen = set(place["seen"])
    found = [row for row in find.answer(
        query, mode, FOUND, start_ts=start, end_ts=place["end"],
        allowed_ids=allowed_capture_ids(grant) if grant else None,
        allowed_source_types=(grant.get("source_types") or None) if grant else None) if row["id"] not in seen]
    remaining, results = max_chars, []
    for row in found[:limit]:
        if results and remaining < 220:
            break
        excerpt = passage(row.get("ocr_text"), query, min(900, max(remaining - 100, 120)))
        remaining -= len(excerpt) + 100
        # No score: it is computed with the words of the whole memory, permitted or not.
        results.append({"id": row["id"], "timestamp": row.get("timestamp"), "source": row.get("source") or "screen",
                        "app_name": _safe_excerpt(row.get("app_name") or "", 120),
                        "title": _safe_excerpt(row.get("window_title") or "", 180),
                        "url": _safe_url(row.get("url") or ""), "excerpt": excerpt,
                        "reasons": row["_why"] + ([_safe_excerpt(row["reason"], 300)] if row.get("reason") else [])})
    given = sorted(seen | {row["id"] for row in results})
    more = len(found) > len(results) and len(given) < FOUND
    return {"notice": NOTICE, "query": query, "memories": results,
            "next_cursor": _cursor(start=place["start"], end=place["end"], seen=given) if more else None}


def preview(policy: dict, cursor: str = "", query: str = "") -> dict:
    """What a key with these limits opens, read exactly as its agent would read it."""
    from memory_objects import list_memories_for_grant
    reads = "context.read" in policy["scopes"]
    after = None
    if cursor:
        place = _place(cursor, at=(int,), id=(int,))
        after = place["at"], place["id"]
    captures, rest = _newest(policy, None, None, 20, after) if reads else ([], None)
    where, params = _scope(policy)
    with db.conn() as c:
        total = c.execute("SELECT COUNT(*) FROM captures c WHERE " + where, params).fetchone()[0] if reads else 0
    memories = list_memories_for_grant(policy, limit=200) if "memory.read" in policy["scopes"] else []
    return {"total": total, "captures": captures,
            "next_cursor": _cursor(at=rest[0], id=rest[1]) if rest else None,
            "memories": [{"id": memory["id"], "title": _safe_excerpt(memory["title"], 200)} for memory in memories],
            **({"search": search_page(policy, query)} if query and reads else {})}


# ── What leaves ───────────────────────────────────────────

def items_in(path: str, body: bytes) -> tuple[set[int], set[int]]:
    """The captures and the memories in an answer, read from what is about to be sent."""
    try:
        answer = json.loads(body)
    except ValueError:
        return set(), set()
    if not isinstance(answer, dict):
        return set(), set()
    def numbers(rows):
        return {row["id"] for row in rows or [] if isinstance(row, dict) and type(row.get("id")) is int}
    captures = numbers(answer.get("captures")) | numbers(answer.get("sources"))
    listed = answer.get("memories")
    if path == "/api/memory":
        for memory in listed or []:
            captures |= numbers(memory.get("sources"))
        return captures, numbers(listed)
    if path.startswith("/api/memory/") and path.rsplit("/", 1)[-1].isdigit():
        return captures, numbers([answer])
    return captures | numbers(listed), set()


def still_permitted(grant: dict, captures) -> bool:
    """Also what left a project, or was hidden, while the answer was prepared."""
    numbers = sorted(captures)
    where, params = _scope(grant)
    with db.conn() as c:
        for i in range(0, len(numbers), 500):
            part = numbers[i:i + 500]
            if c.execute(f"SELECT COUNT(*) FROM captures c WHERE {where} AND c.id IN ({','.join('?' * len(part))})",
                         [*params, *part]).fetchone()[0] != len(part):
                return False
    return True


def today_summary(grant: dict | None, now_ts: int | None = None) -> dict:
    now = int(time.time()) if now_ts is None else now_ts
    midnight = int(datetime.fromtimestamp(now).astimezone().replace(
        hour=0, minute=0, second=0, microsecond=0).timestamp())
    where, params = _scope(grant, midnight, now)
    if where is None:
        return {"notice": NOTICE, "date": datetime.fromtimestamp(now).astimezone().date().isoformat(),
                "capture_count": 0, "work_sessions": 0, "top_apps": []}
    with db.conn() as c:
        total = c.execute("SELECT COUNT(*) FROM captures c WHERE " + where, params).fetchone()[0]
        apps = c.execute(
            "SELECT c.app_name,COUNT(*) AS capture_count FROM captures c WHERE " + where +
            " GROUP BY c.app_name ORDER BY capture_count DESC LIMIT 5", params,
        ).fetchall()
        # Count only groups with 2+ captures, matching the visible session model.
        sessions = c.execute(
            "WITH ordered AS (SELECT c.timestamp, LAG(c.timestamp) OVER "
            "(ORDER BY c.timestamp,c.id) AS previous FROM captures c WHERE " + where + "), "
            "groups AS (SELECT timestamp, SUM(CASE WHEN previous IS NULL OR "
            "timestamp-previous>1800 THEN 1 ELSE 0 END) OVER "
            "(ORDER BY timestamp,previous ROWS UNBOUNDED PRECEDING) AS group_id FROM ordered) "
            "SELECT COUNT(*) FROM (SELECT group_id FROM groups GROUP BY group_id HAVING COUNT(*)>=2)",
            params,
        ).fetchone()[0]
    return {"notice": NOTICE, "date": datetime.fromtimestamp(now).astimezone().date().isoformat(),
            "capture_count": total, "work_sessions": sessions,
            "top_apps": [{"app_name": _safe_excerpt(row["app_name"] or "Unknown", 120),
                          "capture_count": row["capture_count"]} for row in apps]}
