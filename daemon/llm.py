"""
Reseen — Lightweight Ollama LLM Client

Calls Ollama's local HTTP API (http://127.0.0.1:11434).
Completely optional — every feature degrades gracefully if Ollama is absent.

What it receives is the text of the memory. So before a word is sent, Windows names the program at
the other end of the connection: it must be Ollama, where its installer puts it and signed by its
publisher. No proxy, no redirection, and no model that Ollama would run on another computer.

Recommended models (auto-selected, smallest first):
  qwen2.5:1.5b   ~900 MB  — fastest, very capable for summarisation
  phi3.5         ~2.2 GB  — higher quality
  llama3.2:1b    ~1.3 GB  — good all-rounder
"""
import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from typing import Optional, Generator

import psutil

from publisher import signed_by

log = logging.getLogger("reseen.llm")

HOST, PORT = "127.0.0.1", 11434
PUBLISHER = "Ollama Inc."
READY, ABSENT, UNKNOWN_PROGRAM, NO_LOCAL_MODEL = "ready", "absent", "unknown_program", "no_local_model"

# Ordered by preference: smallest / lightest first
_PREFERRED = [
    "qwen2.5:1.5b",
    "qwen2.5:3b",
    "phi3.5",
    "phi3:mini",
    "llama3.2:1b",
    "llama3.2:3b",
    "gemma2:2b",
    "mistral:7b-instruct-q4_0",
]

_lock          = threading.Lock()
_cached_model: Optional[str] = None
_last_check:   float = 0.0
_CHECK_TTL     = 60.0   # recheck every 60 s
_state         = ABSENT
_genuine: dict[tuple, bool] = {}   # one check per running program: reading its file takes a moment


# ── The other end ─────────────────────────────────────────────────────────────

class NotOllama(RuntimeError):
    """Another program answers at the address of Ollama."""


def _places() -> list[str]:
    roots = [(os.environ.get("LOCALAPPDATA"), "Programs"), (os.environ.get("ProgramFiles"), "")]
    return [os.path.normcase(Path(root, below, "Ollama", "ollama.exe")) for root, below in roots if root]


def _is_ollama(my_port: int) -> bool:
    """Asks about the program that holds this very connection, not about any that listens."""
    pid = None
    for _ in range(10):   # Windows may list a new connection a moment later
        pid = next((c.pid for c in psutil.net_connections("tcp4") if c.laddr and c.raddr
                    and tuple(c.laddr) == (HOST, PORT) and tuple(c.raddr) == (HOST, my_port)), None)
        if pid:
            break
        time.sleep(.05)
    if not pid:
        return False
    try:
        process = psutil.Process(pid)
        key = pid, process.create_time()
        genuine = _genuine.get(key)
        if genuine is None:
            path = process.exe()
            genuine = os.path.normcase(path) in _places() and signed_by(path) == PUBLISHER
            _genuine.clear()
            _genuine[key] = genuine
        return genuine
    except (psutil.Error, OSError):
        return False


@contextmanager
def _ollama(patience: float):
    link = HTTPConnection(HOST, PORT, timeout=2)
    try:
        link.connect()
        link.auto_open = 0   # a second connection would reach a program that nobody checked
        if not _is_ollama(link.sock.getsockname()[1]):
            raise NotOllama("The program on the port of Ollama is not Ollama")
        link.sock.settimeout(patience)
        yield link
    finally:
        link.close()


def _ask(link, method: str, path: str, payload: dict | None = None):
    link.request(method, path, body=None if payload is None else json.dumps(payload),
                 headers={"Content-Type": "application/json"})
    response = link.getresponse()
    if response.status != 200:
        raise RuntimeError(f"Ollama answered {response.status}")
    return response


def _elsewhere(name: str, facts: dict) -> bool:
    """Ollama also lists models that run on its own servers."""
    return (name.lower().endswith(("-cloud", ":cloud"))
            or bool(facts.get("remote_host") or facts.get("remote_model")))


def _runs_here(link, model: str) -> bool:
    """Asked again before each text: a model can be replaced under the same name."""
    if _elsewhere(model, json.load(_ask(link, "POST", "/api/show", {"model": model}))):
        log.warning("A model that runs on another computer was refused")
        return False
    return True


# ── Discovery ─────────────────────────────────────────────────────────────────

def _list_models() -> list[str]:
    """The models that run on this computer. Also notes why there is none."""
    global _state
    try:
        with _ollama(5) as link:
            models = [m["name"] for m in json.load(_ask(link, "GET", "/api/tags")).get("models") or []
                      if not _elsewhere(m["name"], m)]
        _state = READY if models else NO_LOCAL_MODEL
        return models
    except NotOllama as exc:
        _state = UNKNOWN_PROGRAM
        log.warning("%s: nothing was sent to it", exc)
    except Exception:
        _state = ABSENT
    return []


def state() -> str:
    """Why the local model can be used or not, for the interface."""
    return READY if is_available() else _state


def is_available() -> bool:
    """True if the real Ollama is running and has a model of this computer."""
    global _cached_model, _last_check
    with _lock:
        now = time.time()
        if now - _last_check < _CHECK_TTL and _cached_model is not None:
            return True
        models = _list_models()
        if not models:
            _last_check = now
            _cached_model = None
            return False
        for pref in _PREFERRED:
            for m in models:
                if m.startswith(pref.split(":")[0]):
                    _cached_model = m
                    _last_check   = now
                    log.info(f"Ollama model: {_cached_model}")
                    return True
        _cached_model = models[0]
        _last_check   = now
        return True


def get_model() -> Optional[str]:
    if is_available():
        return _cached_model
    return None


# ── Generation ────────────────────────────────────────────────────────────────

def generate(
    prompt:      str,
    system:      str   = "",
    model:       Optional[str] = None,
    max_tokens:  int   = 600,
    temperature: float = 0.3,
) -> Optional[str]:
    """
    Blocking completion — returns text or None.
    Run in a thread if you need non-blocking behaviour.
    """
    m = model or get_model()
    if not m:
        return None
    try:
        payload: dict = {
            "model":  m,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_predict": max_tokens,
                "temperature": temperature,
                "top_p":       0.9,
            },
        }
        if system:
            payload["system"] = system
        with _ollama(90) as link:
            if _runs_here(link, m):
                return json.load(_ask(link, "POST", "/api/generate", payload)).get("response", "").strip() or None
    except Exception as e:
        log.debug(f"LLM generate: {e}")
    return None


def generate_stream(
    prompt:     str,
    system:     str = "",
    model:      Optional[str] = None,
    max_tokens: int = 600,
) -> Generator[str, None, None]:
    """Yields text chunks as they arrive (streaming)."""
    m = model or get_model()
    if not m:
        return
    try:
        payload: dict = {
            "model":  m,
            "prompt": prompt,
            "stream": True,
            "options": {"num_predict": max_tokens},
        }
        if system:
            payload["system"] = system
        with _ollama(120) as link:
            if not _runs_here(link, m):
                return
            for line in _ask(link, "POST", "/api/generate", payload):
                if line.strip():
                    chunk = json.loads(line)
                    if token := chunk.get("response"):
                        yield token
                    if chunk.get("done"):
                        break
    except Exception as e:
        log.debug(f"LLM stream: {e}")
