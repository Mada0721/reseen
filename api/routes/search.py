"""
Reseen — Search Routes
Full-text, semantic, and hybrid search.
"""
import time
from typing import List, Optional
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter

import find
from db import db
from api.models import SearchRequest, SearchResponse, CaptureResponse

router = APIRouter()


class FoundCapture(CaptureResponse):
    passage: str = ""                 # The part of the saved text that matched, or came closest in meaning.
    passage_words: List[str] = []     # Its words that answer the query, as written; none for a meaning alone.
    page: Optional[int] = None        # Page of a PDF file that holds the passage.


class FoundResponse(SearchResponse):
    results: List[FoundCapture]
    weak: bool = False                # No result is convincing: they are only suggestions.


@router.post("", response_model=FoundResponse)
def search(req: SearchRequest):
    t0 = time.perf_counter()
    results, close_words = find.by_words(req.query, req.mode, req.limit, app_filter=req.app_filter,
                                         start_ts=req.start_ts, end_ts=req.end_ts)
    return FoundResponse(
        query=req.query,
        mode=req.mode,
        results=[FoundCapture(**r) for r in results],
        total=len(results),
        elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
        close_words=close_words[:20],
        weak=find.weak(results),
    )


@router.get("/clipboard")
def search_clipboard(q: str, limit: int = 20):
    try:
        results = find.search_words(db.search_clipboard_fts, q, limit)
    except Exception:
        results = []
    for r in results:
        r.pop("_kind", None)
    return {"results": results, "total": len(results)}


@router.post("/agent")
def agent_search(req: SearchRequest):
    """
    Agentic search: LLM decomposes query, retrieves from all sources,
    synthesizes a natural language answer.
    """
    from search_agent import agentic_search
    return agentic_search(
        query=req.query,
        db=db,
        limit=req.limit,
        time_range_hours=0,
    )
