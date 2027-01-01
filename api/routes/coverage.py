"""What the memory covers, and why a search found nothing: only for the app itself (see evidence.py)."""
import os
import sys
from contextlib import asynccontextmanager
from typing import Literal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter
from pydantic import BaseModel, Field

import coverage
import recall
from api.routes.status import _meaning


@asynccontextmanager
async def _watching(_app):
    """The periods without capture are noted while the service runs, not when a test imports it."""
    coverage.watch.start()
    try:
        yield
    finally:
        coverage.watch.stop()


router = APIRouter(lifespan=_watching)


class Asked(BaseModel):
    query: str = Field("", max_length=500)      # read for its period, never kept
    start_ts: int | None = None
    end_ts: int | None = None
    files: bool = False                         # the filter on documents
    words_only: bool = False
    ignore: list[Literal["target", "anchor", "companion", "time", "words"]] = []


@router.get("/coverage")
def get_coverage():
    return coverage.today()


@router.post("/coverage/search")
def why_nothing(asked: Asked):
    start, end, files = asked.start_ts, asked.end_ts + 1 if asked.end_ts else None, asked.files
    if asked.query.strip() and not asked.words_only:
        intent = recall.parse(asked.query).without(set(asked.ignore))
        if intent.period:
            start = max(start or 0, intent.period.start)
            end = min(end or intent.period.end, intent.period.end)
        files = files or bool(intent.target.kind and intent.target.kind.key == "document")
    return coverage.why(start, end, files, "ready" if asked.words_only else _meaning())
