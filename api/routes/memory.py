"""Evidence-backed memories and human review of agent proposals."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "daemon"))

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from memory_objects import (get_memory, get_proposal, list_memories, list_memories_for_grant, list_proposals,
                            propose_memory, review_proposal, revise_memory, review_evidence,
                            replace_memory_evidence)
from agent_grants import memory_allowed, writing
from memory_changes import propose_change, list_changes, get_change, review_change

router = APIRouter()


class ProposalInput(BaseModel):
    kind: str = Field(..., pattern="^(project|decision|commitment|question|hypothesis|episode)$")
    title: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=4000)
    source_ids: list[int] = Field(..., min_length=1, max_length=20)
    source_quotes: dict[int, str] = Field(default_factory=dict)


@router.post("/proposals")
def create_proposal(body: ProposalInput, request: Request):
    try:
        agent = getattr(request.state, "agent_grant", None)
        proposer = f"agent:{agent['id']}:{agent['name']}" if agent else "local-api"
        with writing(agent):
            return propose_memory(body.kind, body.title, body.body,
                                  body.source_ids, proposed_by=proposer,
                                  source_quotes=body.source_quotes, access_policy=agent)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/proposals")
def get_proposals(state: str = "pending", limit: int = 100):
    try:
        return {"proposals": list_proposals(state, limit)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/proposals/{proposal_id}")
def get_proposal_detail(proposal_id: int):
    proposal = get_proposal(proposal_id)
    if not proposal:
        raise HTTPException(404, "Proposal not found")
    return proposal


@router.post("/proposals/{proposal_id}/accept")
def accept_proposal(proposal_id: int):
    try:
        return review_proposal(proposal_id, True)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(proposal_id: int):
    try:
        return review_proposal(proposal_id, False)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


class ChangeProposalInput(BaseModel):
    memory_id: int = Field(..., ge=1)
    expected_version: int = Field(..., ge=1)
    action: str = Field(..., pattern="^(correct|retract)$")
    title: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=4000)
    reason: str = Field(..., min_length=1, max_length=500)


@router.post("/change-proposals")
def create_change_proposal(body: ChangeProposalInput, request: Request):
    try:
        agent = getattr(request.state, "agent_grant", None)
        proposer = f"agent:{agent['id']}:{agent['name']}" if agent else "local-api"
        with writing(agent):
            return propose_change(body.memory_id, body.expected_version, body.action,
                                  body.title, body.body, body.reason, proposer, agent)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/change-proposals")
def get_change_proposals(state: str = "pending", limit: int = 100):
    try:
        return {"proposals": list_changes(state, limit)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/change-proposals/{proposal_id}")
def get_change_proposal(proposal_id: int):
    proposal = get_change(proposal_id)
    if not proposal:
        raise HTTPException(404, "Change proposal not found")
    return proposal


@router.post("/change-proposals/{proposal_id}/accept")
def accept_change_proposal(proposal_id: int):
    try:
        return review_change(proposal_id, True)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/change-proposals/{proposal_id}/reject")
def reject_change_proposal(proposal_id: int):
    try:
        return review_change(proposal_id, False)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("")
def get_memories(request: Request, kind: str = None, limit: int = 100,
                 include_retracted: bool = False, q: str = "",
                 source_id: int | None = None, from_ts: int | None = None,
                 to_ts: int | None = None):
    try:
        agent = getattr(request.state, "agent_grant", None)
        if agent:
            memories = list_memories_for_grant(agent, kind, limit, q,
                                                source_id, from_ts, to_ts)
        else:
            memories = list_memories(kind, limit, include_retracted, query=q,
                                     source_id=source_id, from_ts=from_ts, to_ts=to_ts)
        return {"memories": memories}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/review-audit")
def get_review_audit(stale_after_days: int = 90):
    try:
        return review_evidence(stale_after_days)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class RevisionInput(BaseModel):
    expected_version: int = Field(..., ge=1)
    title: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=4000)
    status: str = Field(..., pattern="^(active|retracted)$")
    certainty: str = Field("inferred", pattern="^(observed|inferred|user_confirmed)$")
    reason: str = Field(..., min_length=1, max_length=500)


class EvidenceRevisionInput(BaseModel):
    expected_version: int = Field(..., ge=1)
    source_ids: list[int] = Field(..., min_length=1, max_length=20)
    source_quotes: dict[int, str] = Field(default_factory=dict)
    reason: str = Field(..., min_length=1, max_length=500)


@router.patch("/{memory_id}/evidence")
def update_memory_evidence(memory_id: int, body: EvidenceRevisionInput):
    try:
        return replace_memory_evidence(memory_id, body.expected_version,
                                       body.source_ids, body.source_quotes, body.reason)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{memory_id}")
def get_memory_detail(memory_id: int, request: Request):
    memory = get_memory(memory_id)
    agent = getattr(request.state, "agent_grant", None)
    if not memory or (agent and (memory["status"] != "active" or not memory_allowed(memory, agent))):
        raise HTTPException(404, "Memory not found")
    if agent:
        # Historical text and proof may predate the agent's current source grant.
        memory.pop("revisions", None)
    return memory


@router.patch("/{memory_id}")
def update_memory(memory_id: int, request: RevisionInput):
    try:
        return revise_memory(memory_id, request.expected_version, request.title,
                             request.body, request.status, request.reason, request.certainty)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
