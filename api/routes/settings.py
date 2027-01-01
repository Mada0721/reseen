"""
Reseen — Settings Routes
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from db import db
import vault
from config import config, get_ingest_token
from api.models import SettingsUpdate, SettingsBulkUpdate, PrivacyZone
from privacy import privacy_engine
from events import push as push_event

router = APIRouter()


class PrivacyPreview(BaseModel):
    app_name: str = Field(default="", max_length=200)
    window_title: str = Field(default="", max_length=500)
    url: str = Field(default="", max_length=2000)
    sample_text: str = Field(default="", max_length=10000)


@router.post("/privacy/preview")
def preview_privacy(body: PrivacyPreview):
    """Explain what the capture policy would do without storing the sample."""
    allowed, reason = privacy_engine.should_capture(
        body.app_name, body.window_title, body.url or None
    )
    text_allowed = privacy_engine.should_store_text(body.sample_text, body.app_name) if body.sample_text else None
    return {"capture_allowed": allowed, "reason": reason,
            "text_allowed": text_allowed}


@router.get("/privacy/inventory")
def privacy_inventory():
    return db.get_data_inventory()


@router.get("/privacy/extension-key")
def extension_key():
    return {"key": get_ingest_token()}


class PasswordChange(BaseModel):
    current: str = Field("", max_length=500)
    new: str = Field("", max_length=500)


@router.get("/privacy/password")
def password_state():
    return {"set": vault.has_password(), "renewing": vault.renewing()}


@router.post("/privacy/password")
def change_password(body: PasswordChange):
    """Asked at each start. An empty new password takes it away."""
    try:
        vault.set_password(body.new, body.current)
    except vault.NeedsPassword as exc:
        raise HTTPException(403, "Wrong password") from exc
    except ValueError as exc:
        raise HTTPException(400, "Too short") from exc
    return {"set": bool(body.new)}


def _recovery_code() -> str:
    try:
        return vault.recovery_code()
    except vault.Renewing as exc:   # the earlier one is about to be worthless, the new one opens a part only
        raise HTTPException(409, "The key is being replaced") from exc


class RecoveryRequest(BaseModel):
    current: str = Field("", max_length=500)


@router.get("/privacy/recovery-key")
def recovery_key():
    """Opens the memory without this Windows account. Shown to the application only."""
    if vault.has_password():
        raise HTTPException(403, "Password required")
    return {"key": _recovery_code()}


@router.post("/privacy/recovery-key")
def recovery_key_with_password(body: RecoveryRequest):
    """The same, for a memory protected by a password: an open window is not enough."""
    try:
        vault.check_password(body.current)
    except vault.NeedsPassword as exc:
        raise HTTPException(403, "Wrong password") from exc
    return {"key": _recovery_code()}


@router.get("")
def get_settings():
    return config.all()


@router.patch("")
def update_settings(body: SettingsBulkUpdate):
    config.update(body.settings)
    return {"updated": True, "settings": body.settings}


@router.put("/{key}")
def set_setting(key: str, body: SettingsUpdate):
    config.set(key, body.value)
    return {"key": key, "value": body.value}


@router.post("/private-mode/toggle")
def toggle_private_mode():
    new_state = privacy_engine.toggle_private_mode()
    stats = db.get_stats()
    push_event("status", {
        "private_mode":    new_state,
        "capture_enabled": config.get("capture_enabled", True),
        "today_captures":  stats["today_captures"],
        "total_captures":  stats["total_captures"],
    })
    return {"private_mode": new_state}


@router.get("/privacy/zones")
def get_privacy_zones():
    return db.get_privacy_zones()


@router.post("/privacy/zones")
def add_privacy_zone(zone: PrivacyZone):
    db.add_privacy_zone(zone.type, zone.pattern)
    return {"added": True, "zone": zone.dict()}


@router.delete("/privacy/zones/{zone_id}")
def remove_privacy_zone(zone_id: int):
    db.remove_privacy_zone(zone_id)
    return {"deleted": True, "id": zone_id}


@router.delete("/purge")
def purge_all_data():
    return db.purge_all(refuse_earlier=True)
