"""
Reseen — FastAPI Local Server
Runs on 127.0.0.1:47891 — never exposed to the network.
"""
import sys
import os

# Add both api/ and daemon/ to path so imports work from any working directory
_api_dir    = os.path.dirname(os.path.abspath(__file__))
_daemon_dir = os.path.join(_api_dir, "..", "daemon")
sys.path.insert(0, _api_dir)
sys.path.insert(0, os.path.abspath(_daemon_dir))

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.middleware.cors import CORSMiddleware
import hmac
from config import config, get_api_token, get_ingest_token
from api.agent_address import AgentAddress, lifespan
import programs
from db import db
from agent_data import items_in, still_permitted
from agent_grants import find_grant, log_access, required_scope

from api.routes import search, captures, timeline, settings, status, sessions, events, insights, ingest, memory, agents, projects, agent_data, capsules, recall, visual, shield, evidence, backup, open_memory

app = FastAPI(
    title="Reseen API",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)

# Browser extension IDs differ per install. Bearer authentication is still required.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_origin_regex=r"chrome-extension://[a-p]{32}",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def keep_out_of_caches(request: Request, call_next):
    """The interface must not keep its own copy of a capture that can be deleted here."""
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


def changed():
    return JSONResponse({"detail": "The memory changed. Ask again."}, status_code=409)


@app.middleware("http")
async def require_local_token(request: Request, call_next):
    if request.url.path == "/health" or request.method == "OPTIONS":
        return await call_next(request)
    token = request.headers.get("authorization", "")
    expected = "Bearer " + get_api_token()
    ingest_only = request.method == "POST" and request.url.path in (
        "/api/ingest", "/api/ingest/batch", "/api/ingest/pair-check",
        "/api/recall/seen",  # One address in, dates out: never titles or text.
    )
    ingest_expected = "Bearer " + get_ingest_token() if ingest_only else ""
    if hmac.compare_digest(token, expected):
        request.state.auth_role = "app"
        forgotten = db.forgotten
        response = await call_next(request)
        # A written answer takes seconds: what it quotes may have been deleted meanwhile.
        if request.url.path == "/api/search/agent" and db.forgotten != forgotten:
            return changed()
        return response
    if ingest_only and hmac.compare_digest(token, ingest_expected):
        if not await programs.allowed(request.scope, programs.EXTENSION, ""):
            return JSONResponse({"detail": programs.REFUSED}, status_code=403)
        request.state.auth_role = "ingest"
        return await call_next(request)
    grant = find_grant(token[7:]) if token.startswith("Bearer ") else None
    if not grant:
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    scope = required_scope(request.method, request.url.path)
    if not scope or scope not in grant["scopes"]:
        log_access(grant["id"], request.method, request.url.path, False, 403)
        return JSONResponse({"detail": "Agent scope denied"}, status_code=403)
    if not await programs.allowed(request.scope, grant["id"], grant["name"]):
        log_access(grant["id"], request.method, request.url.path, False, 403)
        return JSONResponse({"detail": programs.REFUSED}, status_code=403)
    request.state.agent_grant = grant
    forgotten = db.forgotten
    response = await call_next(request)
    if not find_grant(token[7:]):   # revoked or expired while the answer was prepared
        log_access(grant["id"], request.method, request.url.path, False, 401)
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    if scope in ("context.read", "memory.read") and db.forgotten != forgotten:
        log_access(grant["id"], request.method, request.url.path, False, 409)
        return changed()
    # The log and the last check read the answer itself: what is sent is what is written down.
    body = b"".join([part async for part in response.body_iterator])
    captures, memories = items_in(request.url.path, body) if response.status_code == 200 else ((), ())
    if captures and not still_permitted(grant, captures):
        log_access(grant["id"], request.method, request.url.path, False, 409)
        return changed()
    log_access(grant["id"], request.method, request.url.path, True, response.status_code, captures, memories)
    return Response(body, response.status_code, dict(response.headers))

app.add_middleware(AgentAddress)

app.include_router(search.router,   prefix="/api/search",   tags=["search"])
app.include_router(captures.router, prefix="/api/captures", tags=["captures"])
app.include_router(timeline.router, prefix="/api/timeline", tags=["timeline"])
app.include_router(settings.router, prefix="/api/settings", tags=["settings"])
app.include_router(status.router,   prefix="/api",          tags=["status"])
app.include_router(sessions.router, prefix="/api/sessions", tags=["sessions"])
app.include_router(events.router,   prefix="/api",          tags=["events"])
app.include_router(insights.router, prefix="/api/insights", tags=["insights"])
app.include_router(ingest.router,    prefix="/api/ingest",    tags=["ingest"])
app.include_router(capsules.router,  prefix="/api/capsules",  tags=["capsules"])
app.include_router(recall.router,    prefix="/api/recall",    tags=["recall"])
app.include_router(visual.router,    prefix="/api/visual",    tags=["visual"])
app.include_router(evidence.router,     prefix="/api",           tags=["evidence"])
app.include_router(backup.router,    prefix="/api/backup",    tags=["backup"])
app.include_router(open_memory.router, prefix="/api/open-memory", tags=["open-memory"])
app.include_router(shield.router,    prefix="/api/shield",    tags=["shield"])
app.include_router(memory.router, prefix="/api/memory", tags=["memory"])
app.include_router(agents.router, prefix="/api/agents", tags=["agents"])
app.include_router(projects.router, prefix="/api/projects", tags=["projects"])
app.include_router(agent_data.router, prefix="/api/agent-data", tags=["agent-data"])


@app.get("/health")
def health():
    # The extension wears the same colours as the windows.
    return {"status": "ok", "service": "reseen", "appearance": config.get("appearance", "light")}
