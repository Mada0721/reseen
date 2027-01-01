"""Privacy shield status: redactions and measured network traffic."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException, Request
from config import config
from network_meter import network_meter
from privacy import privacy_engine, shield_stats
from i18n import tr
from redaction import KINDS

router = APIRouter()


@router.get("")
def get_shield(request: Request):
    """Counts and destinations only: no matched value exists outside the capture pipeline."""
    if getattr(request.state, "auth_role", None) != "app":
        raise HTTPException(403, "Application access required")
    return {
        **shield_stats.snapshot(),
        "labels": {kind: label[0].upper() + label[1:] for kind, label in ((kind, tr(name)) for kind, name in KINDS.items())
                   if kind != "unread"},
        "network": network_meter.snapshot(),
        "protections": {
            "redaction": bool(config.get("blur_sensitive", True)),
            "drops_when_unsure": True,
            "private_windows": True,
            "private_mode": privacy_engine.private_mode,
            "excluded_apps": len(config.get("blacklisted_apps", [])),
            "excluded_urls": len(config.get("blacklisted_urls", [])),
        },
    }
