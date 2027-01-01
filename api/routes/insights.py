"""On-demand context packs and explicit search feedback."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from typing import Optional

from db import db

router = APIRouter()


class ContextPackRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    mode: str = Field(default="hybrid", pattern="^(text|semantic|hybrid)$")
    app_name: str = Field(default="", max_length=200)
    window_title: str = Field(default="", max_length=500)
    limit: int = Field(default=5, ge=1, le=12)
    max_chars: int = Field(default=5000, ge=400, le=20000)
    start_ts: Optional[int] = None


@router.post("/context-pack")
def context_pack(req: ContextPackRequest, request: Request):
    from memory_broker import build_context_pack
    from agent_grants import allowed_capture_ids
    grant = getattr(request.state, "agent_grant", None)
    earliest = grant.get("not_before") if grant else None
    start_ts = max(req.start_ts or 0, earliest or 0) or None
    from capsules import NOTICE
    return {"notice": NOTICE} | build_context_pack(req.query, req.app_name, req.window_title,
                              req.limit, req.max_chars, start_ts,
                              grant.get("source_types") if grant else None,
                              allowed_capture_ids(grant) if grant else None,
                              req.mode)


class MemoryFeedbackRequest(BaseModel):
    capture_id: int = Field(..., ge=1)
    app_name: str = Field(default="", max_length=200)
    window_title: str = Field(default="", max_length=500)
    action: str = Field(..., pattern="^(useful|dismiss)$")


@router.post("/memory-feedback")
def memory_feedback(req: MemoryFeedbackRequest):
    from fastapi import HTTPException
    from memory_broker import context_key
    if not db.get_capture(req.capture_id):
        raise HTTPException(404, "Capture not found")
    if not req.app_name and not req.window_title:
        raise HTTPException(400, "Context required")
    db.set_memory_feedback(context_key(req.app_name, req.window_title),
                           req.capture_id, req.action)
    return {"ok": True}
