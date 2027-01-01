"""User-managed project membership for agent access grants."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from projects import (create_project, list_projects, add_captures,
                      remove_capture, delete_project)

router = APIRouter()


class ProjectInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)


class CaptureSelection(BaseModel):
    capture_ids: list[int] = Field(..., min_length=1, max_length=100)


@router.get("")
def get_projects():
    return {"projects": list_projects()}


@router.post("")
def add_project(body: ProjectInput):
    try:
        return create_project(body.name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/{project_id}/captures")
def add_project_captures(project_id: int, body: CaptureSelection):
    try:
        return add_captures(project_id, body.capture_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/{project_id}/captures/{capture_id}")
def remove_project_capture(project_id: int, capture_id: int):
    if not remove_capture(project_id, capture_id):
        raise HTTPException(404, "Project capture not found")
    return {"removed": True}


@router.delete("/{project_id}")
def remove_project(project_id: int):
    if not delete_project(project_id):
        raise HTTPException(404, "Project not found")
    return {"deleted": True}
