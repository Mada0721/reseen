"""Local management of external agent credentials."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import programs
from agent_data import preview
from agent_grants import LONGEST, create_grant, limits, list_access, list_grants, revoke_grant

router = APIRouter()


class Limits(BaseModel):
    scopes: list[str] = Field(..., min_length=1, max_length=4)
    not_before: int | None = Field(default=None, ge=0)
    source_types: list[str] = Field(default_factory=list, max_length=20)
    source_ids: list[int] = Field(default_factory=list, max_length=100)
    project_ids: list[int] = Field(default_factory=list, max_length=20)
    seconds: int | None = Field(default=None, ge=60, le=LONGEST)

    def policy(self) -> dict:
        return {**self.model_dump(include={"scopes", "not_before", "source_types", "source_ids", "project_ids"}),
                "expires_at": int(time.time()) + self.seconds if self.seconds else None}


class GrantInput(Limits):
    name: str = Field(..., min_length=1, max_length=100)


class PreviewInput(Limits):
    cursor: str = Field(default="", max_length=200)
    query: str = Field(default="", max_length=500)


@router.post("")
def create_agent_grant(body: GrantInput):
    try:
        return create_grant(body.name, **body.policy())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/preview")
def preview_agent_grant(body: PreviewInput):
    """What an agent would receive, before any key exists."""
    try:
        return preview(limits(**body.policy()), body.cursor, body.query)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("")
def get_agent_grants():
    return {"agents": list_grants()}


class Answer(BaseModel):
    allowed: bool


@router.get("/programs")
def get_programs():
    return {"questions": programs.questions(), "programs": programs.known()}


@router.post("/programs/{question_id}")
def answer_program(question_id: str, body: Answer):
    if not programs.answer(question_id, body.allowed):
        raise HTTPException(404, "Question not found")
    return {"allowed": body.allowed}


@router.delete("/programs/{program_id}")
def forget_program(program_id: int):
    if not programs.forget(program_id):
        raise HTTPException(404, "Program not found")
    return {"forgotten": True}


@router.delete("/{grant_id}")
def revoke_agent_grant(grant_id: int):
    if not revoke_grant(grant_id):
        raise HTTPException(404, "Active grant not found")
    return {"revoked": True}


@router.get("/access-log")
def get_agent_access_log(limit: int = 100):
    return {"events": list_access(limit)}
