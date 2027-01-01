"""
Reseen — Shared Event Bus
Thread-safe queue that lets the daemon push real-time events to the API's
SSE endpoint without any asyncio coupling.
"""
import queue
import time
import logging

log = logging.getLogger("reseen.events")

# Single global queue — shared across threads in the same process.
# The API server (uvicorn thread) reads from it; the daemon writes to it.
_event_queue: queue.Queue = queue.Queue(maxsize=200)


def push(event_type: str, data: dict) -> None:
    """
    Push an event from any thread (daemon, settings route, etc.).
    Silently drops events when the queue is full to avoid back-pressure.
    """
    try:
        _event_queue.put_nowait({
            "type":  event_type,
            "data":  data,
            "ts":    time.time(),
        })
    except queue.Full:
        log.debug("Event queue full — dropping event '%s'", event_type)


def get_queue() -> queue.Queue:
    return _event_queue
