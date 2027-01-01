"""
Reseen — Timeline Routes
Provides structured timeline data for the visual time machine.
"""
import sys, os, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from typing import List, Dict

from coverage import gaps
from db import BACKGROUND, db
from recall import site_name
from sessions import session_starts
from i18n import tr
from api.models import TimelineRequest, TimelineResponse, CaptureResponse

router = APIRouter()


def _group_into_sessions(captures: List[Dict], gap_seconds: int = 300) -> List[Dict]:
    """Group consecutive captures into sessions (5min gap = new session)."""
    if not captures:
        return []

    sessions = []
    current_session = {
        "start_ts": captures[0]["timestamp"],
        "end_ts": captures[0]["timestamp"],
        "captures": [captures[0]],
        "apps": set([captures[0].get("app_name", "")]),
    }

    for cap in captures[1:]:
        gap = current_session["end_ts"] - cap["timestamp"]
        if gap > gap_seconds:
            # Finalize current session
            current_session["apps"] = list(current_session["apps"])
            current_session["count"] = len(current_session["captures"])
            sessions.append(current_session)
            # Start new session
            current_session = {
                "start_ts": cap["timestamp"],
                "end_ts": cap["timestamp"],
                "captures": [cap],
                "apps": set([cap.get("app_name", "")]),
            }
        else:
            current_session["captures"].append(cap)
            current_session["end_ts"] = cap["timestamp"]
            current_session["apps"].add(cap.get("app_name", ""))

    current_session["apps"] = list(current_session["apps"])
    current_session["count"] = len(current_session["captures"])
    sessions.append(current_session)
    return sessions


def _moment(m: Dict) -> Dict:
    return {"id": m["id"], "timestamp": m["timestamp"], "app": m["app_name"] or "", "site": site_name(m["app_name"], m["url"]),
            "title": (m["window_title"] or "")[:200], "has_image": bool(m["has_image"])}


@router.post("", response_model=TimelineResponse)
def get_timeline(req: TimelineRequest):
    if req.light:
        moments = db.get_moments(req.start_ts, req.end_ts, req.app_filter)
        return JSONResponse({"moments": [_moment(m) for m in moments], "total": len(moments),
                             "starts": session_starts(moments),
                             "gaps": gaps([m["timestamp"] for m in moments], req.start_ts, req.end_ts),
                             "start_ts": req.start_ts, "end_ts": req.end_ts})
    captures = db.get_captures_range(
        req.start_ts, req.end_ts, req.app_filter, req.limit
    )
    return TimelineResponse(
        captures=[CaptureResponse(**c) for c in captures],
        total=len(captures),
        start_ts=req.start_ts,
        end_ts=req.end_ts,
    )


@router.get("/around/{capture_id}")
def get_around(capture_id: int):
    """What came just before and just after a capture, however long ago, and the silence between them when there is one."""
    found = {}
    with db.conn() as c:
        here = c.execute("SELECT timestamp FROM captures WHERE id=? AND +is_private=0", (capture_id,)).fetchone()
        if not here:
            raise HTTPException(status_code=404, detail="Capture not found")
        at = here["timestamp"]
        # Captures of the same second follow each other in the order they were saved.
        for side, sign, order in (("before", "<", "DESC"), ("after", ">", "")):
            row = c.execute(
                "SELECT id, timestamp, app_name, window_title, url, "
                "coalesce(image_path, '') || coalesce(thumbnail_path, '') <> '' AS has_image FROM captures "
                f"WHERE is_private=0 AND timestamp{sign}=? AND (timestamp{sign}? OR id{sign}?) "
                f"AND id NOT IN (SELECT id FROM captures WHERE source_metadata = '{BACKGROUND}') "
                f"ORDER BY timestamp {order}, id {order} LIMIT 1", (at, at, capture_id)).fetchone()
            found[side] = _moment(dict(row)) if row else None
    for side, moment in found.items():
        if moment and (silence := gaps(sorted((moment["timestamp"], at)))):
            moment["gap"] = silence[0]
    return found


@router.get("/sessions")
def get_sessions(
    start_ts: int = None,
    end_ts: int = None,
    limit: int = 1000
):
    if start_ts is None:
        start_ts = int(time.time()) - 86400
    if end_ts is None:
        end_ts = int(time.time())

    captures = db.get_captures_range(start_ts, end_ts, limit=limit)
    sessions = _group_into_sessions(captures)
    return {"sessions": sessions, "total": len(sessions)}


@router.get("/day-summary")
def get_day_summary(date_ts: int = None):
    """AI-powered summary of a day's activity."""
    if date_ts is None:
        date_ts = int(time.time())

    # Get start/end of that day
    import datetime
    dt = datetime.datetime.fromtimestamp(date_ts)
    start = datetime.datetime(dt.year, dt.month, dt.day, 0, 0, 0).timestamp()
    end = datetime.datetime(dt.year, dt.month, dt.day, 23, 59, 59).timestamp()

    captures = db.get_captures_range(int(start), int(end), limit=2000)

    if not captures:
        return {"summary": tr("No activity recorded for this day."), "captures": 0}

    # Aggregate stats
    apps = {}
    for c in captures:
        app = c.get("app_name", "unknown")
        apps[app] = apps.get(app, 0) + 1

    top_apps = sorted(apps.items(), key=lambda x: x[1], reverse=True)[:5]
    total_text = " ".join(c.get("ocr_text", "") for c in captures[:50])

    summary = " ".join((tr("Recorded moments: {count}.", count=len(captures)),
                        tr("Apps: {apps}.", apps=", ".join(a for a, _ in top_apps))))

    return {
        "summary": summary,
        "captures": len(captures),
        "top_apps": [{"app": a, "count": c} for a, c in top_apps],
        "start_ts": int(start),
        "end_ts": int(end),
    }
