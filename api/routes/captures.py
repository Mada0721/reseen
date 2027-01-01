"""
Reseen — Captures Routes
CRUD operations for individual captures.
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from db import db
from lent_picture import lend
from vault import read_picture

router = APIRouter()


_EXCLUDE = {"embedding"}  # BLOB — not JSON-serializable, never needed by the UI


def _kind(path: str) -> str:
    return "image/avif" if path.lower().endswith(".avif") else "image/webp"


def _picture(path: str) -> Response:
    try:
        return Response(read_picture(path), media_type=_kind(path))
    except OSError:   # removed by the storage limit, or damaged
        raise HTTPException(status_code=404, detail="Image not found")


def _safe(capture: dict) -> dict:
    """Strip non-serializable fields before returning to the renderer."""
    return {k: v for k, v in capture.items() if k not in _EXCLUDE}


def _visible(capture_id: int):
    capture = db.get_capture(capture_id)
    return None if not capture or capture.get("is_private") else capture


@router.get("/{capture_id}")
def get_capture(capture_id: int):
    capture = _visible(capture_id)
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found")
    return lend([_safe(capture)])[0]


@router.get("/{capture_id}/original")
def find_original(capture_id: int):
    """Where the file behind a document is now: asked by the desktop process, which alone may open it."""
    from original_files import locate, pdf_viewer
    capture = _visible(capture_id)
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found")
    found = locate(capture)
    if found.get("opens") and found["path"].lower().endswith(".pdf"):
        found["viewer"] = pdf_viewer()
    return found


@router.get("/{capture_id}/image")
def get_capture_image(capture_id: int):
    capture = _visible(capture_id)
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found")
    # The storage limit removes old full-size images first and keeps their thumbnail.
    path = capture.get("image_path", "") or capture.get("thumbnail_path", "")
    return _picture(path)


@router.get("/{capture_id}/thumbnail")
def get_capture_thumbnail(capture_id: int):
    capture = _visible(capture_id)
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found")
    # Prefer dedicated thumbnail; fall back to full image
    path = capture.get("thumbnail_path", "") or capture.get("image_path", "")
    return _picture(path)


@router.post("/{capture_id}/view")
def record_view(capture_id: int):
    """Track that the user opened this capture (updates importance score)."""
    capture = _visible(capture_id)
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found")
    db.record_view(capture_id)
    return {"ok": True}


@router.delete("/{capture_id}")
def delete_capture(capture_id: int):
    capture = db.get_capture(capture_id)
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found")
    db.delete_capture(capture_id)
    return {"deleted": True, "id": capture_id}


@router.get("")
def list_captures(
    start_ts: int = None,
    end_ts: int = None,
    app_name: str = None,
    limit: int = 100
):
    import time
    if start_ts is None:
        start_ts = int(time.time()) - 86400  # Last 24h by default
    if end_ts is None:
        end_ts = int(time.time())

    results = db.get_captures_range(start_ts, end_ts, app_name, limit)
    return {"captures": [_safe(r) for r in results], "total": len(results)}
