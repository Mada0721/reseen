"""
Reseen — Which program is asking, and did the person agree
A key alone is not enough: agents keep theirs in readable files that any program can copy. The
program at the other end of the connection is named by Windows, and the person answers once for
each program and key in a window of Reseen. No answer is a refusal.
A shell, a command typed by hand or a bridge that nobody holds names no one: its answer is only
worth for that running process, and is never written.
"""
import asyncio
import logging
import os
import re
import secrets
import shutil
import sys
import threading
import time
from pathlib import Path

import psutil

from db import db
from events import push as push_event

log = logging.getLogger("reseen.programs")

EXTENSION = 0             # stands for the key of the browser extension
PATIENCE = 25             # seconds a request waits for the answer
WAITING = 20              # questions kept at most
EXPIRES = 300             # seconds a question stays open after the last request
AGAIN = 5                 # seconds before the same question is announced again
SELF = "self"
REFUSED = "This program is not allowed yet. The user must accept it in the Reseen window."
# These run any script: the script is the program, not they.
INTERPRETERS = ("python", "pythonw", "py", "node", "bun", "deno", "powershell", "pwsh", "cmd", "wscript", "cscript",
                "java", "javaw", "ruby", "perl", "bash", "sh", "wsl", "mshta", "rundll32")
SENDERS = ("curl", "wget")   # they only carry the request of the program that started them
# These start whatever the person opens: going back further would name no one.
STARTERS = ("explorer", "windowsterminal", "openconsole", "conhost", "svchost", "services", "wininit", "winlogon",
            "userinit", "sihost", "runtimebroker", "taskhostw", "dllhost", "wmiprvse")
INLINE = ("-c", "-lc", "-ic", "-e", "-p", "-pe", "--eval", "--print", "-")
# PowerShell takes any beginning of -Command and -EncodedCommand; all that follows is code.
CODE = re.compile(r"[-/\u2013-\u2015]+(?:c(?!on)|e(?!x|p))|-$")
HARMLESS = ("-u", "-b", "-o", "-oo", "-e", "-i", "-s", "-l")   # of Python, before the name of the script
SOURCE_BRIDGES = [Path(__file__).resolve().parents[1] / "mcp" / name for name in ("server.py", "cli.py")]

_lock = threading.Lock()
_questions: dict[str, dict] = {}
_running: dict[tuple[int, str], tuple[int, bool]] = {}   # answers for one running process: (pid, allowed)


def _same(a, b) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _is_bridge(process) -> bool:
    """Reseen's own programs, started by the agent: the agent is the one asking."""
    try:
        if getattr(sys, "frozen", False):
            return any(_same(process.exe(), Path(sys.executable).with_name(name))
                       for name in ("reseen-mcp.exe", "reseen-cli.exe"))
        return any(_same(part, bridge) for part in process.cmdline()[1:3] for bridge in SOURCE_BRIDGES)
    except (psutil.Error, OSError):
        return False


def _kind(process) -> str:
    return Path(process.exe()).stem.lower()


def _script(process) -> str:
    """The file an interpreter runs, or nothing when the code came another way."""
    line = process.cmdline()[1:]
    kind = _kind(process)
    if kind == "cmd":
        return _batch(process) or ""
    if kind in ("powershell", "pwsh"):
        flags = [part.lower() for part in line]
        at = next((i for i, flag in enumerate(flags) if "-file".startswith(flag) and len(flag) > 1 or CODE.match(flag)), None)
        if at is not None:
            line = [] if CODE.match(flags[at]) else line[at + 1:]
        elif kind == "powershell":   # without -File, the whole line is code
            line = []
    elif kind.startswith("py"):
        while line and line[0].lower() in HARMLESS:
            line = line[1:]
    if not line or line[0].startswith("-"):   # another option may load something else first
        return ""
    full = os.path.abspath(os.path.join(process.cwd(), line[0]))
    return full if os.path.isfile(full) else ""


def _batch(process) -> str | None:
    """The batch file that `cmd /c` runs, "" when there is none, and None when it could be one among
    other things: naming it then would let any command hide behind an accepted file."""
    line = process.cmdline()[1:]
    at = next((i for i, part in enumerate(line) if part.lower() == "/c"), len(line))
    text, folder = " ".join(line[at + 1:]).replace('"', "").strip(), process.cwd()

    def full(name):   # the ending may be left out, as in "build" for build.bat
        found = (shutil.which(os.path.abspath(os.path.join(folder, name)))
                 or shutil.which(name, path=folder + os.pathsep + os.environ.get("PATH", "")))
        return found if found and found.lower().endswith((".bat", ".cmd")) else ""

    ends = [match.end() for match in re.finditer(r"\.(?:bat|cmd)(?![\w.])", text, re.IGNORECASE)]
    first = re.match(r"[^\s&|<>()]+", text)
    for end in ends + [first.end()] if first else ends:
        if found := full(text[:end]):
            return None if re.search(r"[&|<>^%!()\n]", text[end:]) else found
    commands = re.findall(r"(?:[&|(]|\b(?:call|start)\s)\s*([^\s&|<>()]+)", text, re.IGNORECASE)
    return None if ends or any(map(full, commands)) else ""


def _carries(process) -> bool:
    """It works for the program that started it: our bridge, curl, or code given on a command line."""
    kind = _kind(process)
    if _is_bridge(process) or kind in SENDERS:
        return True
    line = [part.lower() for part in process.cmdline()[1:]]
    if kind == "cmd":
        flags = line[:next((i for i, part in enumerate(line) if part[:1] != "/"), len(line))]
        return "/c" in flags and not any(part.startswith("/k") for part in flags) and _batch(process) == ""
    if kind.rstrip("0123456789.") not in INTERPRETERS or _script(process):
        return False
    if kind in ("powershell", "pwsh"):
        if any(part.startswith(("-noe", "/noe")) for part in line) or re.search(r"\.ps1\b", " ".join(line)):
            return False   # a window where someone types, or a script file among other commands
        return any(map(CODE.match, line))
    # What follows the first word belongs to the program run.
    line = line[:next((i for i, part in enumerate(line) if part[:1] != "-"), len(line))]
    if "-i" in line and kind.startswith(("py", "node")):
        return False
    return any(part in INLINE for part in line)


def _asker(process):
    """An agent uses a shell, curl or our command: it is the agent that asks, not they."""
    while _carries(process):
        try:
            parent = process.parent()
            if not parent or _kind(parent) in STARTERS:
                break
            parent.cmdline()
        except (psutil.Error, OSError):
            break
        process = parent
    return process


def describe(process) -> dict:
    """`once`: nothing tells this program from another one, so the answer ends with the process."""
    path, kind, once = process.exe(), _kind(process), False
    name, identity = Path(path).stem, os.path.normcase(path)
    if kind.rstrip("0123456789.") in INTERPRETERS or kind in SENDERS or _is_bridge(process):
        if full := "" if kind in SENDERS or _is_bridge(process) else _script(process):
            identity += "|" + os.path.normcase(full)
            path, name = full, Path(full).name
        else:   # a shell, code given on the command line, or options before the script
            once = True
            identity += f"|{process.pid}|{process.create_time()}"
            path = (path + " " + " ".join(process.cmdline()[1:]))[:300]
    return {"identity": identity, "name": name[:80], "path": path[:400], "once": once, "pid": process.pid}


def caller(client, server_port: int) -> dict | None:
    """The program that holds the other end of this connection."""
    pid = next((c.pid for c in psutil.net_connections("tcp4")
                if c.laddr and c.raddr and c.laddr.port == client[1] and c.raddr.port == server_port
                and c.laddr.ip == client[0]), None)
    if not pid:
        return None
    if pid == os.getpid():
        return {"identity": SELF}
    try:
        return describe(_asker(psutil.Process(pid)))
    except (psutil.Error, OSError):
        return None


def decision(grant_id: int, program: dict) -> bool | None:
    if program["once"]:
        with _lock:
            return _running.get((grant_id, program["identity"]), (0, None))[1]
    with db.conn() as c:
        row = c.execute("SELECT allowed FROM agent_programs WHERE grant_id=? AND identity=?",
                        (grant_id, program["identity"])).fetchone()
    return bool(row[0]) if row else None


def _forget_the_unanswered():
    end = time.monotonic() - EXPIRES
    for question_id in [key for key, question in _questions.items() if question["wanted"] < end]:
        del _questions[question_id]


def _ask(grant_id: int, key_name: str, program: dict) -> bool:
    now = time.monotonic()
    with _lock:
        _forget_the_unanswered()
        question = next((q for q in _questions.values()
                         if q["grant_id"] == grant_id and q["identity"] == program["identity"]), None)
        if not question:
            if len(_questions) >= WAITING:
                return False
            # Not a number that starts again with the service: a late click would accept another program.
            question = {**program, "id": secrets.token_hex(16), "grant_id": grant_id, "key": key_name,
                        "asked_at": time.time(), "announced": float("-inf")}
            _questions[question["id"]] = question
        question["wanted"] = now
        if now - question["announced"] < AGAIN:
            return True
        question["announced"] = now   # the window may have been closed without an answer
    push_event("agent_access", {})
    return True


def questions() -> list[dict]:
    with _lock:
        _forget_the_unanswered()
        return [{name: q[name] for name in ("id", "grant_id", "key", "name", "path", "once", "asked_at")}
                for q in _questions.values()]


def answer(question_id: str, allowed: bool) -> bool:
    with _lock:
        _forget_the_unanswered()
        question = _questions.pop(question_id, None)
        if not question:
            return False
        if question["once"]:
            for key in [key for key, (pid, _) in _running.items() if not psutil.pid_exists(pid)]:
                del _running[key]
            _running[question["grant_id"], question["identity"]] = question["pid"], allowed
    if not question["once"]:
        with db.conn() as c:
            c.execute("INSERT OR REPLACE INTO agent_programs(grant_id,identity,name,path,allowed) VALUES (?,?,?,?,?)",
                      (question["grant_id"], question["identity"], question["name"], question["path"], int(allowed)))
    log.info("Access %s for a program", "accepted" if allowed else "refused")
    return True


def forget_the_shells():
    """An earlier version remembered them by their command line, which any program can repeat."""
    with db.conn() as c:
        c.execute("DELETE FROM agent_programs WHERE identity GLOB ?", ("*|" + "[0-9a-f]" * 64,))


def known() -> list[dict]:
    with db.conn() as c:
        return [dict(row) for row in c.execute(
            "SELECT p.id,p.grant_id,p.name,p.path,p.allowed,p.decided_at,g.name AS key FROM agent_programs p "
            "LEFT JOIN agent_grants g ON g.id=p.grant_id "
            "WHERE p.grant_id=0 OR (g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at>unixepoch())) "
            "ORDER BY p.id DESC LIMIT 100")]


def forget(program_id: int) -> bool:
    """It will be asked again."""
    with db.conn() as c:
        return c.execute("DELETE FROM agent_programs WHERE id=?", (program_id,)).rowcount == 1


async def allowed(scope, grant_id: int, key_name: str) -> bool:
    client = scope.get("client")
    if not client:
        return False
    if client[0] == "testclient":   # the test client of FastAPI: a real connection always has an address
        return True
    port = (scope.get("server") or (None, 0))[1]
    program = await asyncio.to_thread(caller, client, port)
    if not program:
        return False
    if program["identity"] == SELF:
        return True                 # the tools at /mcp, whose own caller was already checked
    known_answer = await asyncio.to_thread(decision, grant_id, program)
    if known_answer is not None:
        return known_answer
    if not _ask(grant_id, key_name, program):
        return False
    end = time.monotonic() + PATIENCE
    while time.monotonic() < end:
        await asyncio.sleep(.25)
        known_answer = decision(grant_id, program)
        if known_answer is not None:
            return known_answer
    return False
