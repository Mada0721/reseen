"""
Reseen — Ingest API
Receives documents from external sources:
- Browser extension (web pages, YouTube transcripts)
- Any external tool via POST
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from typing import Optional, List
from urllib.parse import urlsplit
from ingest_metadata import build_ingest_metadata, source_allowed_for_role

router = APIRouter()


@router.post("/pair-check")
def pair_check():
    """Authenticate an ingestion-only extension key without saving content."""
    return {"ok": True, "scope": "ingest"}


class IngestRequest(BaseModel):
    content:     str
    source_type: str = "browser"    # browser | youtube | file | custom
    title:       str = ""
    url:         str = ""
    app_name:    str = "Browser"
    timestamp:   Optional[int] = None
    tags:        List[str] = []
    metadata:    dict = {}
    feed_picture: Optional[dict] = None


def _place(req: IngestRequest) -> bool:
    """Check the page a feed item was seen on like any page. False refuses the item with it."""
    seen = req.metadata.pop("seen_on", None)
    if req.source_type != "browser" or req.metadata.get("exposure") not in ("recommendation", "post"):
        return True
    if not isinstance(seen, dict) or not isinstance(seen.get("url"), str) or len(seen["url"]) > 2000:
        return True
    from feed_identity import youtube_id
    from privacy import privacy_engine
    try:
        address = urlsplit(seen["url"])
        video = youtube_id(address)
    except ValueError:
        return True
    if address.scheme != "https":
        return True
    title = seen["title"][:300] if isinstance(seen.get("title"), str) else ""
    page = f"{address.scheme}://{address.netloc}{address.path}"
    # A word of a search can match an excluded address or hold a secret typed by mistake.
    # The page is then forgotten, and the item is kept if the rest of the page allows it.
    searched = privacy_engine.excludes_address(seen["url"]) and not privacy_engine.excludes_address(page)
    if not privacy_engine.should_capture(req.app_name, title, page if searched else seen["url"])[0]:
        return False
    if not searched and privacy_engine.should_store_text(f"{title}\n{seen['url']}", req.app_name):
        req.metadata["seen_on"] = {"url": seen["url"], **({"title": title} if title else {}),
                                   **({"video_id": video} if video else {})}
    return True


@router.post("")
def ingest(req: IngestRequest, request: Request):
    """
    Universal ingestion endpoint.
    Called by the browser extension, file watcher, etc.
    """
    if not req.content or len(req.content.strip()) < 20:
        return {"ok": False, "reason": "content too short"}
    if not source_allowed_for_role(request.state.auth_role, req.source_type):
        raise HTTPException(status_code=403, detail="Source type unavailable for this credential")

    if not _place(req):
        return {"ok": False, "reason": "excluded page"}

    from connectors.base import BaseConnector
    # Instantiate a lightweight ad-hoc connector for the pipeline
    class _AdHoc(BaseConnector):
        name = req.source_type
        def is_available(self): return True

    connector = _AdHoc()
    meta = build_ingest_metadata(req.source_type, req.app_name, req.title, req.url,
                                 req.tags or _auto_tags(req), req.timestamp, req.metadata)
    # Transport bytes are never part of a searchable document or its metadata.
    for key in ("feed_picture", "picture_bounds_css", "jpeg"):
        meta.pop(key, None)
    if request.state.auth_role == "ingest" and req.source_type == "browser" and req.feed_picture:
        capture_id = connector.ingest(req.content, meta, feed_picture=req.feed_picture)
    else:
        capture_id = connector.ingest(req.content, meta)
    return {"ok": bool(capture_id), "capture_id": capture_id}


@router.post("/batch")
def ingest_batch(items: List[IngestRequest], request: Request):
    """Batch ingestion for efficiency."""
    if any(not source_allowed_for_role(request.state.auth_role, item.source_type)
           for item in items):
        raise HTTPException(status_code=403, detail="Source type unavailable for this credential")
    results = []
    for item in items:
        r = ingest(item, request)
        results.append(r)
    return {"ok": True, "results": results, "total": len(results)}


def _auto_tags(req: IngestRequest) -> list:
    tags = [req.source_type]
    url = (req.url or "").lower()
    if "youtube.com" in url or "youtu.be" in url:
        tags.append("video")
    if "github.com" in url:
        tags.append("code")
    if "notion.so" in url or "obsidian" in url:
        tags.append("notes")
    return tags
