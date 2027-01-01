"""Agent-authored notes with fixed provenance and the shared privacy pipeline."""
from agent_grants import Ended, writing
from connectors.base import BaseConnector
from db import db
from i18n import tr


class _AgentNoteConnector(BaseConnector):
    name = "agent_note"

    def is_available(self):
        return True


def save_agent_note(content: str, title: str, tags: list[str], grant: dict) -> dict:
    content = content.strip()
    title = title.strip()
    if len(content) < 20 or len(content) > 20000:
        raise ValueError("Note content must contain 20–20000 characters")
    if len(title) > 200:
        raise ValueError("Note title must contain at most 200 characters")
    if len(tags) > 10 or any(not tag.strip() or len(tag) > 40 for tag in tags):
        raise ValueError("Use at most ten nonempty tags of 40 characters")
    if "capture.write" not in grant.get("scopes", []):
        raise ValueError("Writing is not permitted")
    if grant.get("source_types") and "agent_note" not in grant["source_types"]:
        raise ValueError("Agent notes are outside permitted source types")
    capture_id = _AgentNoteConnector().ingest(content, {
        "source_type": "agent_note", "app_name": "Reseen Agent",
        "title": title or tr("Agent note"), "tags": [tag.strip() for tag in tags],
        "agent_id": grant["id"], "agent_name": grant["name"],
    })
    if not capture_id:
        return {"ok": False, "reason": "Blocked by privacy policy or ingestion failed"}
    try:
        with writing(grant):
            pass
    except Ended:   # revoked while the note was prepared
        db.delete_capture(capture_id)
        raise
    return {"ok": True, "capture_id": capture_id, "source": "agent_note"}
