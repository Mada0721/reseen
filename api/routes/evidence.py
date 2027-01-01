"""Comparison tables and what the memory covers: only for the app itself."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import comparison


def app_only(request: Request):
    if getattr(request.state, "auth_role", None) != "app":
        raise HTTPException(403, "Application access required")


router = APIRouter(dependencies=[Depends(app_only)])


class Selection(BaseModel):
    capture_ids: list[int] = Field(..., min_length=1, max_length=200)


@router.post("/comparison")
def get_comparison(body: Selection):
    return comparison.build_table(body.capture_ids)


from api.routes import coverage   # here, once `app_only` protects this router

router.include_router(coverage.router)
