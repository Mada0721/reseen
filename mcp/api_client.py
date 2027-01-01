"""The scoped MCP bridge uses the same authenticated HTTP API as other agents."""
import json
import os
from contextvars import ContextVar
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import (HTTPDefaultErrorHandler, HTTPErrorProcessor, HTTPHandler,
                            OpenerDirector, Request)
from urllib.parse import urlencode

agent_key: ContextVar[str] = ContextVar("agent_key", default="")   # set when the agent came by address


def port() -> int:
    return int(os.environ.get("RESEEN_API_PORT") or 47891)


ALLOWED = {
    ("POST", "/api/insights/context-pack"),
    ("POST", "/api/agent-data/search"),
    ("GET", "/api/memory"),
    ("POST", "/api/memory/proposals"),
    ("POST", "/api/memory/change-proposals"),
    ("GET", "/api/agent-data/recent"),
    ("GET", "/api/agent-data/today"),
    ("POST", "/api/agent-data/answer"),
    ("POST", "/api/agent-data/note"),
}


READS = ("/api/insights/context-pack", "/api/agent-data/answer", "/api/agent-data/search")

# Plain HTTP to this computer: no certificate, no proxy, no redirection.
_opener = OpenerDirector()
for handler in (HTTPHandler, HTTPDefaultErrorHandler, HTTPErrorProcessor):
    _opener.add_handler(handler())
urlopen = _opener.open


def ask_plain(path: str, payload: dict | None = None):
    """The /v1 address, for the command line: its answer, whether it worked, and nothing hidden."""
    request = Request(f"http://127.0.0.1:{port()}/v1{path}", method="GET" if payload is None else "POST",
                      data=None if payload is None else json.dumps(payload).encode("utf-8"),
                      headers={"Authorization": "Bearer " + os.environ.get("RESEEN_AGENT_TOKEN", ""),
                               "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=130) as response:
            return True, response.read().decode("utf-8")
    except HTTPError as exc:
        return False, exc.read().decode("utf-8", "replace")
    except URLError:
        return False, json.dumps({"error": "Reseen is not running on this computer. Ask the user to open it."})
    except (OSError, HTTPException):
        return False, json.dumps({"error": "The connection with Reseen was lost. Try again."})


def call_api(method: str, path: str, payload: dict | None = None,
             params: dict | None = None, again: bool = True) -> dict:
    if (method, path) not in ALLOWED:
        raise ValueError("MCP operation is not supported by the scoped bridge")
    token = agent_key.get() or os.environ.get("RESEEN_AGENT_TOKEN", "")
    if not token.startswith("oma_"):
        raise RuntimeError("Set RESEEN_AGENT_TOKEN to a key from Reseen Agent access")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    url = f"http://127.0.0.1:{port()}{path}"   # always this computer
    url += (("?" + urlencode(params)) if params else "")
    request = Request(
        url, data=data, method=method,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"},
    )
    try:
        timeout = 100 if path == "/api/agent-data/answer" else 45   # the user may have to accept this program
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 409 and again and (method == "GET" or path in READS):   # something was deleted meanwhile
            return call_api(method, path, payload, params, again=False)
        if exc.code == 403 and b"not allowed yet" in exc.read(2000):
            raise RuntimeError("Reseen asked the user whether this program may read their memory. "
                               "Ask them to answer the Reseen window, then try again.") from exc
        if exc.code in (400, 409) and path not in READS[:2]:   # a stale version, an unknown cursor: words of ours
            try:
                detail = json.loads(exc.read(2000)).get("detail")
            except ValueError:
                detail = None
            if isinstance(detail, str):
                raise RuntimeError(detail) from exc
        raise RuntimeError(
            "This Reseen key was revoked, has expired or does not allow this. Ask the user for a new one."
            if exc.code in (401, 403) else f"Reseen rejected the request (HTTP {exc.code})") from exc
    except URLError as exc:
        raise RuntimeError("Reseen is not running on this computer. Ask the user to open it.") from exc
