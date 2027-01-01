"""Local visual search over screenshots."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

import logging
import base64
import io
from PIL import Image
import time
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import model_store
from i18n import tr
import recall
import visual_search

router = APIRouter()
log = logging.getLogger("reseen.visual")

MESSAGES = {
    "disabled": "Visual search is off.",
    "model_missing": "The visual model is not installed yet.",
    "private_mode": "Indexing paused: private mode is on.",
    "battery": "Indexing paused: low battery.",
    "error": "Indexing paused after an error, retrying automatically.",
    "indexing": "Indexing captures in the background.",
    "ready": "Visual search is ready.",
}


class ModelRequest(BaseModel):
    action: Literal["download", "cancel"] = "download"


class VisualSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    limit: int = Field(default=20, ge=1, le=100)
    start_ts: Optional[int] = Field(default=None, ge=0)
    end_ts: Optional[int] = Field(default=None, ge=0)


class ImageQuery(BaseModel):
    exclude_sites: list[Annotated[str, Field(pattern=r"^[a-z0-9.-]{1,253}$")]] = Field(
        default_factory=list, max_length=12, repr=False)
    query: str = Field(default="", max_length=500, repr=False)
    tag: Literal["all", "web", "code", "document", "design", "meeting"] = "all"
    capture_id: Optional[int] = Field(default=None, gt=0, le=2**63 - 1)
    box: Optional[tuple[int, int, int, int]] = None
    jpeg: Optional[str] = Field(default=None, min_length=1, max_length=900000, repr=False)
    start_ts: Optional[int] = Field(default=None, ge=0)
    end_ts: Optional[int] = Field(default=None, ge=0)
    order: Literal["relevance", "earliest"] = "relevance"


@router.post("/similar")
def similar(req: ImageQuery, request: Request):
    if getattr(request.state, "auth_role", None) != "app":
        raise HTTPException(403, tr("Only the Reseen app can do this."))
    if not visual_search.available():
        state = visual_search.indexer.status()["state"]
        return {"results": [], "message": tr(MESSAGES[state]), "covers_from": None, "weak": False}
    if req.jpeg is None:
        if req.capture_id is None or req.box is None:
            raise HTTPException(400, "Missing region")
        try:
            pixels = visual_search.saved_region(req.capture_id, req.box)
        except (OSError, Image.DecompressionBombError):
            raise HTTPException(404, "Image not found") from None
        except ValueError:
            raise HTTPException(400, "Invalid region") from None
    elif req.capture_id is not None or req.box is not None:
        raise HTTPException(400, "Choose one image source")
    else:
        pixels = _decode(req.jpeg)
    return _find(req, pixels)


def _decode(jpeg):
    try:
        with Image.open(io.BytesIO(base64.b64decode(jpeg, validate=True)), formats=["JPEG"]) as image:
            if max(image.size) > 1024 or min(image.size) < 8:
                raise ValueError()
            return image.convert("RGB")
    except (ValueError, OSError, Image.DecompressionBombError, SyntaxError):
        raise HTTPException(400, "Invalid image") from None


def _find(req, pixels):
    try:
        words, first, last = recall.split_period(req.query)
        starts = [ts for ts in (req.start_ts, first) if ts is not None]
        ends = [ts for ts in (req.end_ts, last) if ts is not None]
        hits = visual_search.similar(
            pixels, start_ts=max(starts, default=None), end_ts=min(ends, default=None),
            query="" if first is not None and words == req.query else words, tag=req.tag,
            exclude_id=req.capture_id, exclude_sites=req.exclude_sites, order=req.order)
        covers_from = visual_search.covers_from(set(req.exclude_sites))
    except Exception:
        raise HTTPException(503, tr("The visual model could not be used.")) from None
    finally:
        pixels.close()
    keys = ("id", "timestamp", "app_name", "window_title", "url", "source", "tags", "has_image",
            "matched", "approximate", "area", "site_filter")
    # "covers_from" is where this memory of pictures begins: never proof of a first appearance anywhere.
    return {"results": [{key: hit[key] for key in keys} for hit in hits], "covers_from": covers_from,
            "weak": bool(hits) and not any(map(visual_search.convincing, hits))}


@router.get("/status")
def status():
    state = visual_search.indexer.status()
    download = model_store.visual_download.status()
    return {**state, "enabled": state["state"] != "disabled",
            "message": tr(MESSAGES[state["state"]]),
            "model": {"name": visual_search.MODEL_ID, "ready": visual_search.model_ready(),
                      "download": download}}


@router.post("/model")
def model(body: ModelRequest, request: Request):
    """The only code path that downloads the model, on an explicit user action."""
    if getattr(request.state, "auth_role", None) != "app":
        raise HTTPException(403, tr("Only the Reseen app can do this."))
    if body.action == "cancel":
        model_store.visual_download.cancel()
    elif not visual_search.model_ready():
        model_store.visual_download.start()
    return status()


@router.post("/search")
def search(req: VisualSearchRequest):
    started = time.perf_counter()
    state = visual_search.indexer.status()
    results, message = [], tr(MESSAGES.get(state["state"], ""))
    if visual_search.available():
        try:
            # "un schéma bleu vu hier": the date limits the search, only the rest describes the image.
            description, first, last = recall.split_period(req.query)
            starts = [ts for ts in (req.start_ts, first) if ts is not None]
            ends = [ts for ts in (req.end_ts, last) if ts is not None]
            results = visual_search.search(description, req.limit, max(starts, default=None), min(ends, default=None))
        except Exception as exc:
            log.warning("Visual search failed: %s", exc)
            raise HTTPException(503, tr("The visual model could not be used.")) from exc
        message = None
        if not results:
            message = tr("No picture looks enough like this description.")
            if state["pending"]:
                message += " " + tr("Captures still to index: {count}.", count=state["pending"])
    keys = ("id", "timestamp", "app_name", "window_title", "url", "score", "has_image")
    return {"query": req.query, "state": state["state"], "message": message,
            "results": [{key: item[key] for key in keys} for item in results],
            "weak": bool(results) and results[0]["score"] < visual_search.SURE_LOOK,
            "total": len(results),
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
