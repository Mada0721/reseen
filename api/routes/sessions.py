"""
Reseen — Sessions Routes
Work session reconstruction from capture history.
"""
import sys, os, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Optional

from db import db
from sessions import build_sessions, day_start

router = APIRouter()


@router.get("/resume")
def get_resume_card():
    from resume import build_resume_card
    return {"card": build_resume_card()}


class ResumeNoteInput(BaseModel):
    source_id: int = Field(..., ge=1)
    expected_version: int = Field(..., ge=0)
    goal: str = Field(default="", max_length=500)
    state: str = Field(default="in_progress", pattern="^(in_progress|blocked|waiting|done)$")
    blocker: str = Field(default="", max_length=500)
    next_step: str = Field(default="", max_length=500)


@router.put("/resume")
def update_resume_note(body: ResumeNoteInput):
    from resume import save_resume_note
    try:
        return {"card": save_resume_note(body.source_id, body.expected_version,
                                         body.goal, body.state, body.blocker, body.next_step)}
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


class PageSelection(BaseModel):
    capture_ids: list[int] = Field(..., min_length=1, max_length=20)


@router.post("/resume/open")
def get_open_pages(body: PageSelection):
    """Which of these saved pages a browser shows now. Titles of other tabs never leave the service."""
    from resume import open_already
    return open_already(body.capture_ids)


@router.get("")
def get_sessions(
    date_ts: Optional[int] = None,
    days: int = 1,
    limit: int = 20,
):
    """
    Return reconstructed work sessions.

    date_ts: Unix timestamp of the target day (defaults to today).
    days:    How many days back to include (default 1 = today only).
    limit:   Max sessions to return.
    """
    if date_ts is None:
        now = int(time.time())
        # Snap to start of today
        date_ts = day_start(now)

    end_ts   = date_ts + days * 86400
    captures = db.get_captures_range(date_ts, end_ts, limit=2000)

    sessions = build_sessions(captures)[:limit]
    return {"sessions": sessions, "total": len(sessions)}


@router.get("/{session_index}/captures")
def get_session_captures(
    session_index: int,
    date_ts: Optional[int] = None,
    days: int = 1,
):
    """Return the individual captures for a specific session (by index)."""
    if date_ts is None:
        now = int(time.time())
        date_ts = day_start(now)

    end_ts   = date_ts + days * 86400
    captures = db.get_captures_range(date_ts, end_ts, limit=2000)
    sessions = build_sessions(captures)

    if session_index < 0 or session_index >= len(sessions):
        return {"captures": [], "total": 0}

    session  = sessions[session_index]
    ids      = set(session.get("capture_ids", []))
    relevant = [c for c in captures if c.get("id") in ids]
    return {"captures": relevant, "total": len(relevant), "session": session}
