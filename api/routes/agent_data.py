"""Source-linked, scoped reads for MCP and HTTP agents."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
from agent_data import recent_captures, search_page, today_summary
from agent_answer import answer_question
from agent_ingest import save_agent_note

router = APIRouter()


class NoteRequest(BaseModel):
    content: str = Field(min_length=20, max_length=20000)
    title: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=10)


@router.post("/note")
def post_note(body: NoteRequest, request: Request):
    grant = getattr(request.state, "agent_grant", None)
    if grant is None:
        raise HTTPException(403, "An agent key is required")
    try:
        return save_agent_note(body.content, body.title, body.tags, grant)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    time_range_hours: int = Field(default=0, ge=0, le=720)


@router.post("/answer")
def post_answer(body: AnswerRequest, request: Request):
    return answer_question(body.question, getattr(request.state, "agent_grant", None),
                           body.time_range_hours)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    mode: str = Field(default="hybrid", pattern="^(text|semantic|hybrid)$")
    limit: int = Field(default=8, ge=1, le=12)
    max_chars: int = Field(default=5000, ge=400, le=20000)
    start_ts: int | None = Field(default=None, ge=0)
    cursor: str = Field(default="", max_length=4000)


@router.post("/search")
def post_search(body: SearchRequest, request: Request):
    try:
        return search_page(getattr(request.state, "agent_grant", None), **body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/recent")
def get_recent(request: Request, hours: int = 2, limit: int = 10, cursor: str = ""):
    grant = getattr(request.state, "agent_grant", None)
    try:
        return recent_captures(grant, hours, limit, cursor)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/today")
def get_today(request: Request):
    return today_summary(getattr(request.state, "agent_grant", None))
