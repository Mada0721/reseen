"""Optional, small browser artwork. Never persist its transport bytes in metadata."""
import base64
import io
import json
import logging
import math
import re
import uuid

from PIL import Image

import config
from feed_identity import item_key
from ocr import ocr_engine
from privacy import privacy_engine
from redaction import protect
from vault import write_picture

log = logging.getLogger("reseen.feed")


def allowed(app, title, url):
    return (config.config.get("feed_pictures_enabled", False) is True and
            not privacy_engine.is_meeting_mode(app) and
            privacy_engine.should_capture(app, title, url)[0])


def matches(url, metadata, picture):
    if metadata.get("exposure") == "recommendation":
        match = re.fullmatch(r"https://www\.youtube\.com/watch\?v=([\w-]{11})", url, re.ASCII)
        key = match and "youtube:" + match[1]
    elif metadata.get("exposure") == "post":
        match = re.fullmatch(r"https://(?:www\.)?(?:x|twitter)\.com/\w{1,15}/status/(\d{1,22})", url, re.ASCII)
        key = match and "x:" + match[1]
        # Another site: its own address, already written without anything that says where the click came from.
        # A link shown there may also lead to a video or a post, in the exact form these have.
        if not key and (other := item_key({"url": url, "source": "browser"})):
            exact = re.fullmatch(r"https://www\.youtube\.com/watch\?v=[\w-]{11}", url, re.ASCII)
            key = ":".join(other) if other[0] == "web" or (other[0] == "youtube" and exact) else None
    else:
        return False
    return bool(key and key == metadata.get("item_key") == picture.get("item_key"))


def visible(bounds):
    fields = {"left", "top", "right", "bottom", "viewportWidth", "viewportHeight", "scale"}
    return (isinstance(bounds, dict) and set(bounds) == fields and
            all(type(n) in (float, int) and math.isfinite(n) for n in bounds.values()) and
            0 <= bounds["left"] < bounds["right"] <= bounds["viewportWidth"] <= 65536 and
            0 <= bounds["top"] < bounds["bottom"] <= bounds["viewportHeight"] <= 65536 and
            0 < bounds["scale"] <= 32)


def prepare(picture, metadata, app, title, url):
    """Return sanitized WebP bytes and the words read on them, or None to keep the text alone."""
    try:
        if not allowed(app, title, url) or not matches(url, metadata, picture):
            return None
        data = picture.get("jpeg")
        if not visible(picture.get("bounds")) or not isinstance(data, str) or not 1 <= len(data) <= 200000:
            return None
        with Image.open(io.BytesIO(base64.b64decode(data, validate=True)), formats=["JPEG"]) as jpeg:
            if min(jpeg.size) < 24 or max(jpeg.size) > 384:
                return None
            image = jpeg.convert("RGB")
        # Always check the pixels, even if desktop screen capture is disabled.
        result = ocr_engine.extract(image)
        safe = protect(image, result, ocr_engine.extract, ocr_engine.clean_text, window_title=title, url=url)
        if safe.img is None or not privacy_engine.should_store_screen(
                app, title, url, safe.text, textless=bool(result.engine)):
            return None
        output = io.BytesIO()
        safe.img.save(output, format="WEBP", quality=85, method=2)
        return output.getvalue(), (safe.text or "").strip()
    except Exception as exc:
        log.debug("Feed image omitted (%s)", type(exc).__name__)
        return None


def _waiting(db, record):
    """The same appearance of the same item, saved without its picture."""
    with db.conn() as c:
        row = c.execute("SELECT id FROM captures WHERE image_hash=? AND image_path='' AND is_private=0",
                        (record["image_hash"],)).fetchone()
        return row[0] if row else None


def _complete(db, record):
    capture_id = record["image_path"] and _waiting(db, record)
    if not capture_id:
        return None
    with db.conn() as c:
        return capture_id if c.execute(
            "UPDATE captures SET image_path=?, ocr_text=?, source_metadata=? WHERE id=? AND image_path='' AND is_private=0",
            (record["image_path"], record["ocr_text"], record["source_metadata"], capture_id)).rowcount else None


def store(db, record, picture):
    """The usual deletion queue owns the image only after the capture commits."""
    app, title, url = record["app_name"], record["window_title"], record["url"]
    metadata = record["source_metadata"]
    # The text came first, the picture was not entirely in view yet. An item forgotten since stays forgotten.
    completes = picture.get("completes") is True
    if completes and not _waiting(db, record):
        return None
    data, words = prepare(picture, metadata, app, title, url) or (None, "")
    path = None
    capture_id = None
    try:
        if data and allowed(app, title, url):
            path = config.CAPTURES_DIR / f"feed_{uuid.uuid4().hex}.webp"
            try:
                write_picture(path, data)
            except OSError:
                log.warning("Feed image could not be saved")
            else:
                if allowed(app, title, url):
                    record["image_path"] = str(path)
                    metadata["picture_bounds_css"] = picture["bounds"]
                    # Words on the picture are found like the title. They stay only with the picture.
                    text = record["ocr_text"] + "\n" + words
                    if words and privacy_engine.should_store_text(text, app):
                        record["ocr_text"] = text
        if (not privacy_engine.should_capture(app, title, url)[0] or
                not privacy_engine.should_store_text(record["ocr_text"], app)):
            return None
        record["source_metadata"] = json.dumps(metadata)
        capture_id = _complete(db, record) if completes else db.ingest_document(record)
        if capture_id and record["image_path"]:
            import visual_search
            visual_search.enqueue(capture_id)
        return capture_id
    finally:
        if path and not (capture_id and record["image_path"]):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                log.warning("Unused feed artwork left for normal orphan cleanup")
