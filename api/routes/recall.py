"""Associative recall and ambient "already seen" lookups."""
import os
import sys
import time
from typing import List, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException

import find
import recall
from lent_picture import lend
from api.models import RecallRequest, RecallResponse, RecallResult, SearchRequest, SeenRequest, SeenResponse
from api.routes.search import FoundCapture, search as search_words

router = APIRouter()


class RecalledCapture(RecallResult, FoundCapture):
    picture_id: Optional[int] = None  # The capture whose picture stands for a text that has none.


class RecalledResponse(RecallResponse):
    results: List[RecalledCapture]
    weak: bool = False        # No result is convincing: they are only suggestions.


@router.post("/search", response_model=RecalledResponse)
def recall_search(req: RecallRequest):
    """Search by context, or by words when no context is recognized or nothing matches it."""
    t0 = time.perf_counter()
    answer = recall.search(req.query, limit=req.limit, start_ts=req.start_ts, end_ts=req.end_ts, ignore=req.ignore)
    fallback = not answer["results"]
    weak = False
    if answer["results"] and answer["words"]:
        weak = find.weak(find.explain(answer["results"], req.query, answer["words"], answer["close_words"]))
    elif answer["results"]:     # Found by what happened around: no word was asked.
        find.explain(answer["results"], req.query, [])
    else:
        words = " ".join(answer["words"]) if answer["associative"] else ""
        found = search_words(SearchRequest(
            query=words or req.query, limit=req.limit, start_ts=req.start_ts, end_ts=req.end_ts))
        answer["results"] = [result.model_dump() for result in found.results]
        answer["close_words"], weak = found.close_words, found.weak
    lend(answer["results"])
    return RecalledResponse(**answer, weak=weak, query=req.query, fallback=fallback, total=len(answer["results"]),
                          elapsed_ms=round((time.perf_counter() - t0) * 1000, 2))


@router.post("/seen", response_model=SeenResponse, response_model_exclude_unset=True)
def already_seen(req: SeenRequest):
    """The only question the extension key may ask about memory: one address, no title, no text."""
    try:
        return SeenResponse(**recall.seen(req.url))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="One web address is required") from exc
