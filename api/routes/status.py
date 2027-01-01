"""
Reseen — Status Route
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter
import embeddings
import model_store
from config import config
from db import db
from embeddings import is_available as embeddings_available
from ocr import ocr_engine
from privacy import privacy_engine
from storage import recent_bytes
from api.models import StatusResponse

router = APIRouter()


def _meaning() -> str:
    if embeddings_available():
        return "ready"
    if not model_store.find(model_store.TEXT_MODEL, model_store.TEXT_FILES):
        return "missing"
    tried = embeddings._model_checked and not embeddings._model_lock.locked()
    return "damaged" if tried else "loading"


@router.get("/status", response_model=StatusResponse)
def get_status():
    stats = db.get_stats()
    last  = db.get_last_capture_meta()

    # Connector status
    connectors = []
    try:
        import sys, os
        daemon_dir = os.path.join(os.path.dirname(__file__), "..", "..", "daemon")
        if daemon_dir not in sys.path:
            sys.path.insert(0, daemon_dir)
        from connector_manager import connector_manager
        connectors = connector_manager.status()
    except Exception:
        connectors = []

    return StatusResponse(
        daemon_running=True,
        capture_enabled=config.get("capture_enabled", True),
        private_mode=privacy_engine.private_mode,
        total_captures=stats["total_captures"],
        today_captures=stats["today_captures"],
        storage_mb=round(recent_bytes() / (1024 * 1024), 2),
        embedding_available=embeddings_available(),
        meaning=_meaning(),
        can_read=ocr_engine.can_read(),
        last_app_name=last.get("app_name", "") if last else "",
        last_window_title=last.get("window_title", "") if last else "",
        connectors=connectors,
    )
