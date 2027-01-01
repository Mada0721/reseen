"""
Reseen — Server-Sent Events endpoint
GET /api/events  →  text/event-stream

Replaces the 5-second polling in the UI. The daemon pushes events via the
shared events.py queue; this endpoint streams them to connected clients.
"""
import asyncio
import json
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from db import db
from events import get_queue

router = APIRouter()

_HEARTBEAT_SECS = 15   # Send a keep-alive comment every N seconds
_POLL_INTERVAL  = 0.15  # How often to check the queue (seconds)


def _still_there(event: dict) -> bool:
    capture_id = event["data"].get("capture_id") if event["type"] == "capture" else None
    if not capture_id:
        return True
    capture = db.get_capture(capture_id)
    return bool(capture) and not capture.get("is_private")


@router.get("/events")
async def stream_events(request: Request):
    """
    SSE endpoint. Each event is a JSON object:
      data: {"type": "status"|"capture"|"private_mode", "data": {...}, "ts": float}

    The stream stays open indefinitely; clients should reconnect on disconnect.
    """
    async def generator():
        q = get_queue()
        last_heartbeat = asyncio.get_event_loop().time()

        # Initial connection acknowledgement
        yield 'data: {"type":"connected"}\n\n'

        while True:
            # Check if client disconnected
            if await request.is_disconnected():
                break

            # Drain all pending events from the queue
            flushed = False
            for _ in range(20):          # max 20 events per poll cycle
                try:
                    event = q.get_nowait()
                    if not _still_there(event):   # deleted while no window was listening
                        continue
                    yield f"data: {json.dumps(event)}\n\n"
                    flushed = True
                except Exception:
                    break

            # Heartbeat keep-alive (comment line, ignored by clients)
            now = asyncio.get_event_loop().time()
            if now - last_heartbeat >= _HEARTBEAT_SECS:
                yield ": heartbeat\n\n"
                last_heartbeat = now

            await asyncio.sleep(_POLL_INTERVAL)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control":    "no-cache",
            "X-Accel-Buffering": "no",
            "Connection":       "keep-alive",
        },
    )
