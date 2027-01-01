"""The person's own backup and its return: only for the app itself. The format is in daemon/user_backup.py.

GET    /api/backup           what is going on, see `state()`
POST   /api/backup           {"path", "current", "replace"}          → 202, then ask GET
POST   /api/backup/restore   {"path", "recovery_key" or "password"}  → 202, then ask GET
DELETE /api/backup/restore   forgets a return that was prepared
Errors carry a code in "detail": place 400, wrong-key 403, exists | not-empty | renewing | busy 409,
damaged | newer 422, no-room 507, failed 500.
"""
import errno
import logging
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import user_backup
import vault
from api.routes.evidence import app_only
from privacy import privacy_engine

log = logging.getLogger("reseen.backup")
router = APIRouter(dependencies=[Depends(app_only)])

_lock = threading.Lock()
_job = {"state": "idle"}


class Backup(BaseModel):
    path: str = Field(..., min_length=1, max_length=1000)
    current: str = Field("", max_length=500)      # the password of the memory, when it has one
    replace: bool = False


class Return(BaseModel):
    path: str = Field(..., min_length=1, max_length=1000)
    recovery_key: str = Field("", max_length=200)
    password: str = Field("", max_length=500)


def _code(exc: Exception) -> tuple[int, str]:
    for kind, status, code in ((user_backup.WrongKey, 403, "wrong-key"), (vault.NeedsPassword, 403, "wrong-key"),
                               (user_backup.NotEmpty, 409, "not-empty"), (FileExistsError, 409, "exists"),
                               (vault.Renewing, 409, "renewing"), (user_backup.Changing, 409, "busy"),
                               (user_backup.Newer, 422, "newer"), (user_backup.Damaged, 422, "damaged"),
                               (ValueError, 400, "place"), (FileNotFoundError, 400, "place")):
        if isinstance(exc, kind):
            return status, code
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return 507, "no-room"
    return 500, "failed"


def _refuse(exc: Exception):
    status, code = _code(exc)
    raise HTTPException(status, code) from exc


def _begin(kind: str, work):
    """One at a time, away from the request: a large memory takes minutes."""
    global _job
    with _lock:
        if _job["state"] in ("saving", "restoring"):
            raise HTTPException(409, "busy")
        job = _job = {"state": kind, "done": 0, "total": 0}

    def progress(done, total):
        job.update(done=done, total=total)

    def run():
        try:
            result = work(progress)
            job.update(state="saved" if kind == "saving" else "ready", result=result)
        except Exception as exc:
            log.error("Backup or return stopped: %s", type(exc).__name__)
            job.update(state="failed", error=_code(exc)[1])

    threading.Thread(target=run, daemon=True, name="ReseenBackup").start()
    return dict(job)


@router.get("")
def state():
    """state: idle | saving | saved | restoring | ready (restart the service) | failed (with "error").
    at_start: restored | not-empty | null, for a return that was waiting for this start."""
    return {**_job, "at_start": user_backup.outcome, "password": vault.has_password(),
            "can_restore": user_backup.is_empty()}


@router.post("", status_code=202)
def save(body: Backup):
    try:
        user_backup.place(body.path, body.replace)
        vault.check_password(body.current)
        if vault.renewing():
            raise vault.Renewing("The key is being replaced")
    except Exception as exc:
        _refuse(exc)
    return _begin("saving", lambda progress: user_backup.create(body.path, body.current, body.replace, progress))


@router.post("/restore", status_code=202)
def restore(body: Return):
    try:
        if not user_backup.is_empty():
            raise user_backup.NotEmpty("There is already a memory here")
        user_backup.inspect(body.path, body.recovery_key, body.password)
    except Exception as exc:
        _refuse(exc)

    def work(progress):
        paused, privacy_engine._private_mode = privacy_engine._private_mode, True   # for this run only: it must stay empty
        try:
            return user_backup.prepare(body.path, body.recovery_key, body.password, progress)
        except BaseException:
            privacy_engine._private_mode = paused
            raise

    return _begin("restoring", work)


@router.delete("/restore")
def forget():
    global _job
    with _lock:
        if _job["state"] == "restoring":
            raise HTTPException(409, "busy")
        user_backup.forget_prepared()
        _job = {"state": "idle"}
    return {"forgotten": True}
