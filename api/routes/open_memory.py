"""The memory in an open file, and its return: only for the app itself. The format is in sdk/FORMAT.md.

GET  /api/open-memory           what is going on: idle | working | done (with "result") | failed (with "error")
GET  /api/open-memory/export    ?project_id=  how much a file would hold
POST /api/open-memory/export    {"path", "project_id", "replace"}  → 202, then ask GET
POST /api/open-memory/look      {"path"}  what an import would add and leave out; changes nothing
POST /api/open-memory/import    {"path"}  → 202, then ask GET
Errors carry a code in "detail": place 400, exists | busy 409, damaged | newer 422, no-room 507, failed 500.
"""
import errno
import logging
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import open_memory
from api.routes.evidence import app_only

log = logging.getLogger("reseen.open")
router = APIRouter(dependencies=[Depends(app_only)])

_lock = threading.Lock()
_job = {"state": "idle"}


class Export(BaseModel):
    path: str = Field(..., min_length=1, max_length=1000)
    project_id: int | None = Field(default=None, ge=1)
    replace: bool = False


class Import(BaseModel):
    path: str = Field(..., min_length=1, max_length=1000)


def _code(exc: Exception) -> tuple[int, str]:
    for kind, status, code in ((open_memory.Newer, 422, "newer"), (open_memory.Damaged, 422, "damaged"),
                               (open_memory.Changing, 409, "busy"), (FileExistsError, 409, "exists"),
                               (FileNotFoundError, 400, "place"), (PermissionError, 400, "place"), (ValueError, 400, "place")):
        if isinstance(exc, kind):
            return status, code
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return 507, "no-room"
    return 500, "failed"


def _try(work):
    try:
        return work()
    except Exception as exc:
        status, code = _code(exc)
        raise HTTPException(status, code) from exc


def _begin(work):
    global _job
    with _lock:
        if _job["state"] == "working":
            raise HTTPException(409, "busy")
        job = _job = {"state": "working", "done": 0, "total": 0}

    def run():
        try:
            job.update(result=work(lambda done, total: job.update(done=done, total=total)), state="done")
        except Exception as exc:
            log.error("An open file was not finished: %s", type(exc).__name__)   # its message may quote the file
            job.update(state="failed", error=_code(exc)[1])

    threading.Thread(target=run, daemon=True, name="ReseenOpenFile").start()
    return dict(job)


@router.get("")
def state():
    return dict(_job)


@router.get("/export")
def describe(project_id: int | None = None):
    return _try(lambda: open_memory.describe(project_id))


@router.post("/export", status_code=202)
def export(body: Export):
    _try(lambda: (open_memory.place(body.path, body.replace), open_memory.describe(body.project_id)))
    return _begin(lambda progress: open_memory.write(body.path, body.project_id, body.replace, progress))


@router.post("/look")
def look(body: Import):
    return _try(lambda: open_memory.bring_in(body.path, dry=True))


@router.post("/import", status_code=202)
def bring_in(body: Import):
    return _begin(lambda progress: open_memory.bring_in(body.path, progress=progress))
