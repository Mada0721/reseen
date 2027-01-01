"""Context capsules and temporary agent handoff."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from agent_grants import revoke_grant
from capsules import MAX_CAPTURES, build_capsule, create_handoff

router = APIRouter()


class CapsuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capture_ids: list[int] = Field(..., min_length=1, max_length=MAX_CAPTURES)
    query: str = Field(default="", max_length=500)


class HandoffInput(BaseModel):
    # Scopes and other limits are fixed by the server; a request cannot ask for more.
    model_config = ConfigDict(extra="forbid")
    capture_ids: list[int] = Field(..., min_length=1, max_length=MAX_CAPTURES)
    seconds: int = 3600


@router.post("")
def post_capsule(body: CapsuleInput):
    return build_capsule(body.capture_ids, body.query)


@router.post("/handoff")
def post_handoff(body: HandoffInput):
    try:
        grant = create_handoff(body.capture_ids, body.seconds)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {key: grant[key] for key in ("id", "name", "token", "source_ids", "expires_at")}


@router.delete("/handoff/{grant_id}")
def delete_handoff(grant_id: int):
    if not revoke_grant(grant_id, temporary_only=True):
        raise HTTPException(404, "Active temporary access not found")
    return {"revoked": True}
