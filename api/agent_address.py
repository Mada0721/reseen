"""
Reseen — The agent tools at a local address
/mcp for the agents that take an address instead of starting a program, /v1 for everything else.
Same tools, same keys and same checks: each tool calls the scoped API with the key of the request.
"""
import json
import os
import sys
from contextlib import asynccontextmanager

from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.requests import Request
from mcp.server.transport_security import TransportSecuritySettings

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mcp"))
import api_client
from reseen_tools import SCOPES, mcp as tools

import programs
from api import universal
from agent_grants import find_grant, log_refusal

PATH = "/mcp"
PLAIN = "/v1"
LARGEST = 256_000   # bytes in one request
_running = None


@asynccontextmanager
async def lifespan(_app):
    global _running
    programs.forget_the_shells()
    port = api_client.port()
    # A web page that points its own name at this computer is refused by its Host header.
    _running = tools.streamable_http_app(
        streamable_http_path=PATH, stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[f"127.0.0.1:{port}", f"localhost:{port}"], allowed_origins=[]))
    try:
        async with _running.router.lifespan_context(_running):
            yield
    finally:
        _running = None


class AgentAddress:
    """Answers at PATH, before the rest of the API sees the request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope["path"].rstrip("/") if scope["type"] == "http" else ""
        plain = path == PLAIN or path.startswith(PLAIN + "/")
        if path != PATH and not plain or scope.get("method") == "OPTIONS":
            return await self.app(scope, receive, send)
        # How to use the tools is the same for everyone and says nothing about the memory.
        if plain and scope["method"] == "GET" and path == PLAIN:
            return await PlainTextResponse(await universal.guide(), media_type="text/markdown")(scope, receive, send)
        if plain and scope["method"] == "GET" and path == PLAIN + "/openapi.json":
            return await JSONResponse(await universal.openapi())(scope, receive, send)
        header = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
        key = header[7:] if header[:7].lower() == "bearer " else ""
        grant = find_grant(key)
        if not grant:
            _refused(None, scope, path, 401)
            await _received(receive)
            return await JSONResponse(_error("Unauthorized", plain), status_code=401)(scope, receive, send)
        if plain:
            return await self.answer(path, scope, receive, send, key, grant)
        if _running is None:
            return await JSONResponse({"detail": "Not ready"}, status_code=503)(scope, receive, send)
        if scope["method"] != "POST":   # nothing is ever sent without being asked
            return await JSONResponse({"detail": "Method not allowed"}, status_code=405,
                                      headers={"Allow": "POST"})(scope, receive, send)
        if not await programs.allowed(scope, grant["id"], grant["name"]):
            _refused(grant, scope, path, 403)
            return await JSONResponse({"detail": programs.REFUSED}, status_code=403)(scope, receive, send)
        async def watched(message):   # another Host or a web Origin is refused further on
            if message["type"] == "http.response.start" and message["status"] in (401, 403, 421):
                _refused(grant, scope, path, message["status"])
            await send(message)
        token = api_client.agent_key.set(key)
        try:
            await _running({**scope, "path": PATH}, receive, watched)
        finally:
            api_client.agent_key.reset(token)

    async def answer(self, path, scope, receive, send, key, grant):
        async def reply(status, body, **headers):
            await JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store", **headers})(
                scope, receive, send)
        if not await programs.allowed(scope, grant["id"], grant["name"]):
            _refused(grant, scope, path, 403)
            await _received(receive)
            return await reply(403, _error(programs.REFUSED, True))
        request, listing = Request(scope, receive), path == PLAIN + "/tools"
        if listing and scope["method"] == "GET":
            style = request.query_params.get("format", "openai")
            if style not in universal.FORMATS:
                return await reply(400, {"error": "format is one of: " + ", ".join(universal.FORMATS)})
            return await reply(200, await universal.described(grant["scopes"], style))
        if not path.startswith(PLAIN + "/tools/"):
            return await reply(404, {"error": f"Nothing here. GET {PLAIN} explains how to use Reseen."})
        if scope["method"] != "POST":
            return await reply(405, {"error": "Send a POST with the arguments in JSON."}, Allow="POST")
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > LARGEST:
                return await reply(413, {"error": "The request is too large."})
        try:
            arguments = json.loads(body or b"{}")
            if not isinstance(arguments, dict):
                raise ValueError
        except ValueError:   # also a text that is not UTF-8
            return await reply(400, {"error": "The arguments must be a JSON object in UTF-8."})
        token = api_client.agent_key.set(key)
        try:
            status, answer = await universal.run(path.removeprefix(PLAIN + "/tools/"), arguments, grant["scopes"])
            if status == 403:
                _refused(grant, scope, path, 403)
            await reply(status, answer)
        finally:
            api_client.agent_key.reset(token)


def _refused(grant, scope, path: str, status: int):
    """In the access log, with an address of ours and nothing that the caller wrote."""
    known = path in (PATH, PLAIN + "/tools") or path.removeprefix(PLAIN + "/tools/") in SCOPES
    method = scope["method"] if scope["method"] in ("GET", "POST") else "OTHER"
    log_refusal(grant and grant["id"], method, path if known else PLAIN, status)


async def _received(receive):
    """Lets the request arrive before a refusal: a connection closed too early loses the reason."""
    size, more = 0, True
    while more and size <= LARGEST:
        message = await receive()
        size += len(message.get("body", b""))
        more = message.get("more_body", False)


def _error(text: str, plain: bool) -> dict:
    return {"error": text} if plain else {"detail": text}
