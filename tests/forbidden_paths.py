"""Every way out of the memory, asked for real over HTTP, /v1, /mcp and the command line.

Started by test_forbidden.py in a process of its own, twice on the same profile: once with warm
caches, once as after a restart. Prints which of the invented words each way gives back.
A new way out belongs in WINDOW or AGENT below.
"""
import base64
import http.client
import io
import json
import os
import subprocess
import sys
import threading
import time
import zipfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]
os.environ["RESEEN_DATA"] = sys.argv[1]       # a folder of the test, never the memory of the person

import numpy as np
from PIL import Image

import main                                    # the whole service, without starting it
import agent_grants
import config as config_module
import embeddings
import llm
import memory_changes
import memory_objects
import programs
import projects
import user_backup
import vault
import visual_search
from api import main as api_main
from config import CAPTURES_DIR, config
from connectors.base import BaseConnector
from db import db
from ocr import OCRResult
from privacy import privacy_engine

COMMON = "lighthouse"      # on every page: what is asked, so that no answer repeats a secret word
SEEN = {"control": "marigold", "deleted": "quokkaberry", "hidden": "zephyrine", "expired": "obsidianne"}
NEVER = {"excluded app": "tourmaline", "excluded site": "wisteriane", "excluded word": "calabashed",
         "private mode": "dragonfruit", "private window": "echidnasky", "paused while read": "foxgloved",
         "private while read": "gingersnap", "app excluded while read": "hollyhocks",
         "site excluded while read": "ibexmountain", "private while a page is saved": "jacarandas",
         "site excluded while a page is saved": "kingfisher",
         "taken before everything was deleted": "nightshades"}
WORDS = SEEN | NEVER
KEY = "k" * 48
now = int(time.time())


# ── A service that can do everything, without a model, a screen or a person ──

class Same:
    """Finds every text close to every other: only the rules can keep one out."""
    def encode(self, texts, **_):
        one = np.ones(embeddings.DIMENSIONS, np.float32)
        return one if isinstance(texts, str) else np.array([one for _ in texts])


async def accepted(*_):
    return True


embeddings._model = Same()
programs.allowed = accepted
visual_search.model_ready = lambda: True
visual_search.locate = lambda *_: None
visual_search.encoder.query_vector = visual_search.encoder.encode_image = lambda *_: np.ones(768, np.float32) / 28
visual_search.encoder.encode_screen = lambda *_: np.ones((1, 768), np.float32) / 28
llm.is_available, llm.state, llm.get_model = lambda: True, lambda: llm.READY, lambda: "echo"
during = []                # what happens while the model writes


def echo(prompt, **_):     # the most indiscreet model there is
    while during:
        during.pop()()
    ids = [part.split("]")[0] for part in prompt.split("[source:")[1:]]
    return prompt + "".join(f" [source:{i}]" for i in ids)


llm.generate = echo
import agent_answer
agent_answer.generate = echo


def serve() -> int:
    import socket
    import uvicorn
    listener = socket.socket()
    listener.bind(("127.0.0.1", int(os.environ.get("RESEEN_TEST_PORT") or 0)))
    port = listener.getsockname()[1]
    os.environ["RESEEN_API_PORT"] = str(port)
    config_module.use_api_token(KEY)
    threading.Thread(target=uvicorn.Server(uvicorn.Config(api_main.app, log_level="error")).run, args=([listener],),
                     daemon=True).start()
    while True:
        try:
            if ask("GET", "/health")[0] == 200:
                return port
        except OSError:
            time.sleep(.1)


def ask(method, path, body=None, key=KEY) -> tuple[int, bytes]:
    link = http.client.HTTPConnection("127.0.0.1", int(os.environ["RESEEN_API_PORT"]), timeout=60)
    link.request(method, path, None if body is None else json.dumps(body).encode(), {
        "Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    answer = link.getresponse()
    if path == "/api/events":
        content = b""
        link.sock.settimeout(2) if link.sock else None
        try:
            while b"heartbeat" not in content and len(content) < 100000:
                content += answer.read1(4096) or b"heartbeat"
        except OSError:
            pass
    else:
        content = answer.read()
    link.close()
    return answer.status, content


def post(path, body=None):
    return lambda ids, key: ask("POST", path, body, key)[1]


def get(path):
    return lambda ids, key: ask("GET", path, None, key)[1]


def each(path, method="GET", body=lambda i: None):
    return lambda ids, key: b" ".join(content for status, content in (
        ask(method, path.format(i), body(i), key) for i in ids) if status == 200)


def day():
    return {"start_ts": now - 3 * 86400, "end_ts": now + 60}


def jpeg():
    content = io.BytesIO()
    Image.new("RGB", (64, 64), "teal").save(content, "JPEG")
    return base64.b64encode(content.getvalue()).decode()


def seen(ids, key):
    """The extension may ask about one address: the name of its project stands for the page."""
    found = [json.loads(ask("POST", "/api/recall/seen", {"url": f"https://{word}.example.org/page"}, key)[1])
             for word in WORDS.values()]
    return " ".join(word for word, answer in zip(WORDS.values(), found) if answer.get("seen")).encode()


def misspelled(path, field="query"):
    """An answer names the words it looked for behind a mistake: a word deleted everywhere is one too much."""
    return lambda ids, key: b" ".join(ask("POST", path, {field: word[:-2] + word[-1]}, key)[1].replace(
        (word[:-2] + word[-1]).encode(), b"") for word in WORDS.values())


def command(*words):
    def run(ids, key):
        return subprocess.run([sys.executable, str(ROOT / "mcp" / "cli.py"), *words], capture_output=True, timeout=60,
                              env={**os.environ, "RESEEN_AGENT_TOKEN": key}, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return run


def tool(name, **arguments):
    """Twice: as a plain web request, and as MCP."""
    return lambda ids, key: ask("POST", f"/v1/tools/{name}", arguments, key)[1] + ask("POST", "/mcp", {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}, key)[1]


WINDOW = {
    "search, words": post("/api/search", {"query": COMMON, "mode": "text"}),
    "search, meaning": post("/api/search", {"query": "something else", "mode": "semantic"}),
    "search, both": post("/api/search", {"query": COMMON}),
    "search, close words": misspelled("/api/search"),
    "search, copied text": get(f"/api/search/clipboard?q={COMMON}"),
    "search, written answer": post("/api/search/agent", {"query": COMMON}),
    "recall": post("/api/recall/search", {"query": COMMON}),
    "recall, by moment": post("/api/recall/search", {"query": "what I read yesterday"}),
    "recall, close words": misspelled("/api/recall/search"),
    "already seen": seen,
    "pictures, description": post("/api/visual/search", {"query": "a teal page"}),
    "pictures, pasted": post("/api/visual/similar", {"jpeg": jpeg()}),
    "pictures, region": each("/api/visual/similar", "POST", lambda i: {"capture_id": i, "box": [0, 0, 40, 40]}),
    "capture": each("/api/captures/{}"),
    "original file": each("/api/captures/{}/original"),
    "just before and just after": each("/api/timeline/around/{}"),
    "full picture": each("/api/captures/{}/image"),
    "preview": each("/api/captures/{}/thumbnail"),
    "captures": get(f"/api/captures?start_ts={now - 3 * 86400}"),
    "timeline": post("/api/timeline", day()),
    "timeline and day film": post("/api/timeline", day() | {"light": True}),
    "timeline, sessions": get(f"/api/timeline/sessions?start_ts={now - 3 * 86400}"),
    "day summary": get(f"/api/timeline/day-summary?date_ts={now - 86400}"),
    "sessions": get(f"/api/sessions?date_ts={now - 3 * 86400}&days=4"),
    "session, captures": get(f"/api/sessions/0/captures?date_ts={now - 3 * 86400}&days=4"),
    "continue": get("/api/sessions/resume"),
    "context pack": post("/api/insights/context-pack", {"query": COMMON, "limit": 12, "max_chars": 20000}),
    "export, day and results": lambda ids, key: ask("POST", "/api/capsules", {"capture_ids": ids}, key)[1],
    "export, table and CSV": lambda ids, key: ask("POST", "/api/comparison", {"capture_ids": ids}, key)[1],
    "coverage": get("/api/coverage"),
    "memories": get("/api/memory"),
    "memory": each("/api/memory/{}"),
    "proposals": get("/api/memory/proposals"),
    "corrections": get("/api/memory/change-proposals"),
    "memories to review": get("/api/memory/review-audit"),
    "projects": get("/api/projects"),
    "status": get("/api/status"),
    "inventory": get("/api/settings/privacy/inventory"),
    "live events": get("/api/events"),
    "backup": lambda ids, key: backed_up(),
    "open file": lambda ids, key: opened(None),
    "open file, project": lambda ids, key: b" ".join(opened(project["id"]) for project in projects.list_projects()),
    "agent access, preview": lambda ids, key: pages("/api/agents/preview", {
        "scopes": ["context.read", "memory.read"], "query": COMMON}, key),
    "agent access, what was given": lambda ids, key: given(),
}
AGENT = {
    "context pack": post("/api/insights/context-pack", {"query": COMMON, "limit": 12, "max_chars": 20000}),
    "search": lambda ids, key: pages("/api/agent-data/search", {"query": COMMON, "limit": 2}, key),
    "recent": get("/api/agent-data/recent?hours=72&limit=100"),
    "recent, page by page": lambda ids, key: pages("/api/agent-data/recent?hours=72&limit=2", None, key),
    "today": get("/api/agent-data/today"),
    "answer": post("/api/agent-data/answer", {"question": COMMON}),
    "memories": get("/api/memory"),
    "memory": each("/api/memory/{}"),
    "tool: search": tool("search_memory", query=COMMON, limit=12),
    "tool: context": tool("get_context_pack", query=COMMON, limit=12, max_chars=20000),
    "tool: current work": tool("get_context_for_current_work", app_name=COMMON),
    "tool: recent": tool("get_recent_captures", hours=72, limit=100),
    "tool: today": tool("get_today_summary"),
    "tool: ask": tool("ask_memory", question=COMMON),
    "tool: memories": tool("list_verified_memories"),
    "command: search": command("search", COMMON),
    "command: ask": command("ask", COMMON),
}


def pages(path, body, key) -> bytes:
    """Every page, to the last one."""
    out, cursor = [], ""
    for _ in range(100):
        content = (ask("GET", path + (f"&cursor={cursor}" if cursor else ""), None, key) if body is None
                   else ask("POST", path, body | {"cursor": cursor}, key))[1]
        out.append(content)
        cursor = json.loads(content).get("next_cursor")
        if not cursor:
            return b" ".join(out)
    raise AssertionError("The pages never end")


def opened(project) -> bytes:
    """An open file as another program finds it, asked from the service as the window does."""
    target = config_module.DATA_DIR.parent / f"open-{os.getpid()}-{time.monotonic_ns()}.jsonl"
    try:
        assert ask("POST", "/api/open-memory/export", {"path": str(target), "project_id": project})[0] == 202
        while (state := json.loads(ask("GET", "/api/open-memory")[1]))["state"] == "working":
            time.sleep(.05)
        assert state["state"] == "done", state
        return target.read_bytes()
    finally:
        target.unlink(missing_ok=True)


def given() -> bytes:
    """An agent reads everything it may, then the person looks at what it received, now and before."""
    grant = agent_grants.create_grant("Logged", ["context.read", "memory.read"])
    for name in ("recent", "search", "memories"):
        AGENT[name]([], grant["token"])
    agent_grants.revoke_grant(grant["id"])
    return ask("GET", "/api/agents/access-log?limit=200")[1]


def backed_up() -> bytes:
    """Every word that a new backup holds, once opened."""
    target = config_module.DATA_DIR.parent / f"copy-{os.getpid()}-{time.monotonic_ns()}.reseen"
    try:
        user_backup.create(target)
        with zipfile.ZipFile(target) as archive:
            key, manifest = user_backup.unlock(archive, vault.recovery_code())
            out = [json.dumps(manifest).encode()] + [
                vault.unseal(archive.read(entry["entry"]), [key]) for entry in manifest["files"] if entry["entry"] != "memory.db"]
            copy = target.with_suffix(".db")
            copy.write_bytes(archive.read("memory.db"))
        with closing(vault.connect(copy, key=key)) as c:
            names = [row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            out += [repr(tuple(row)).encode() for name in names for row in c.execute(f'SELECT * FROM "{name}"')]
        copy.unlink()
        return b" ".join(out)
    finally:
        target.unlink(missing_ok=True)


# ── A life in the memory ──────────────────────────────────

def picture(word, name) -> str:
    content = io.BytesIO()
    Image.new("RGB", (64, 64), "teal").save(content, "WEBP", lossless=True)
    path = CAPTURES_DIR / f"{name}.webp"
    vault.write_picture(path, content.getvalue() + word.encode())
    return str(path)


def fill():
    ids = {}
    for at, (state, word) in enumerate(SEEN.items()):
        for turn, moment in enumerate((now - 86400 + at * 30, now - 50 + at * 10)):
            path = picture(word, f"{word}{turn}")
            ids.setdefault(word, []).append(db.insert_capture({
                "timestamp": moment, "app_name": f"Reader {COMMON} {word}", "window_title": f"{COMMON} {word} {turn}",
                "url": f"https://{word}.example.org/page", "image_path": path, "thumbnail_path": path,
                "image_hash": f"{word}{turn}", "ocr_text": f"The {COMMON} of {word} costs 12 euros",
                "tags": ["web", word], "source": "screen", "embedding": [1.0] * embeddings.DIMENSIONS}))
            visual_search.indexer.index_one(ids[word][-1])
        db.insert_chunks(ids[word][0], [{"chunk_idx": 0, "chunk_text": f"part {word}", "embedding": [1.0] * embeddings.DIMENSIONS}])
        proposal = memory_objects.propose_memory("project", f"{COMMON} {word}", f"About {word}", [ids[word][1]])
        memory = memory_objects.review_proposal(proposal["id"], True)["memory_id"]
        memory_changes.propose_change(memory, 1, "correct", f"{COMMON} {word}", f"More {word}", word, "agent:1")
        memory_objects.propose_memory("question", f"Pending {word}", word, [ids[word][1]])
        projects.add_captures(projects.create_project(f"Project {at}")["id"], ids[word])
        research(word, at)
        ids[word].append(document(word))
        main.push_event("capture", {"capture_id": ids[word][1], "window_title": f"{COMMON} {word}"})
    db.insert_clipboard({"content": f"{COMMON} {SEEN['control']}", "app_name": "Reader"})
    return ids


def document(word) -> int:
    """A file of a followed folder: its result leads back to it."""
    from original_files import fingerprint, look_at
    folder = config_module.DATA_DIR.parent / "papers"
    folder.mkdir(exist_ok=True)
    config.set("connector_file_watch_dirs", [str(folder)])
    path = folder / f"{word}.txt"
    path.write_text(f"The {COMMON} of {word}", encoding="utf-8")
    return db.insert_capture({"timestamp": now - 600, "app_name": "FileSystem", "window_title": f"{COMMON} {path.name}", "source": "file",
                              "image_hash": fingerprint(path)[::-1], "ocr_text": path.read_text(encoding="utf-8"),
                              "source_metadata": json.dumps({"file_path": str(path), "file_sha256": fingerprint(path), **look_at(path)})})


def research(word, at):
    """A search left open some hours ago."""
    for step, (url, title) in enumerate(((f"https://www.google.com/search?q={word}+boats", f"{word} boats - Google"),
                                         (f"https://{word}.shop/{word}-boats", f"{word} boats"))):
        db.insert_capture({"timestamp": now - 30 * 3600 + at * 600 + step * 60, "app_name": "chrome", "window_title": title, "url": url,
                           "image_hash": url, "ocr_text": title, "source": "screen"})


class Page(BaseConnector):
    name = "browser"

    def is_available(self):
        return True


def rules(**changes):
    """Changes the settings, and gives what puts them back."""
    before = {key: config.get(key) for key in changes}
    config.update(changes)
    return lambda: config.update(before)


def refused():
    """Everything the person said no to, before or while it was read."""
    def look(word, app="notes", title=None, url=None, meanwhile=None):
        def read(_img):
            if meanwhile:
                meanwhile()
            return OCRResult(f"The {COMMON} of {word}", [], "windows")
        main.ocr_engine.extract = read
        main.protect = lambda img, result, *_a: main_safe(img, result.text, title or f"{COMMON} {word}", url)
        main.read_pending(Image.new("RGB", (64, 64), "teal"), app_name=app, window_title=title or f"{COMMON} {word}", url=url,
                          monitor_id=0, ts=now - 40, meeting_mode=False)

    def save(word, meanwhile):
        real = embeddings.embed_text
        def slow(text):
            meanwhile()
            return real(text)
        embeddings.embed_text = slow
        try:
            Page().ingest(f"The {COMMON} of {word} is a saved page", {
                "timestamp": now - 40, "app_name": "Browser", "title": f"{COMMON} {word}", "source_type": "browser",
                "url": f"https://{word}.example.org/page"})
        finally:
            embeddings.embed_text = real

    start = rules(capture_enabled=True, clipboard_enabled=True)
    look("rhododendron")                        # the same way in, with nothing against it
    assert db.search_fts('"rhododendron"'), "nothing can enter: the rest would prove nothing"
    for name in ("excluded app", "excluded site", "excluded word"):
        word = NEVER[name]
        if name == "excluded word":
            db.add_privacy_zone("keyword", word)
        back = rules(blacklisted_apps=[word]) if name == "excluded app" else rules(blacklisted_urls=[f"{word}.example.org"])
        look(word, app=word if name == "excluded app" else "chrome", url=f"https://{word}.example.org/page")
        back()
    privacy_engine.private_mode = True
    look(NEVER["private mode"])
    privacy_engine.private_mode = False
    look(NEVER["private window"], app="msedge", title=f"{COMMON} {NEVER['private window']} - InPrivate", url="https://a.example.org")

    def pause():
        privacy_engine.private_mode = True

    look(NEVER["paused while read"], meanwhile=lambda: config.set("capture_enabled", False))
    config.set("capture_enabled", True)
    look(NEVER["private while read"], meanwhile=pause)
    privacy_engine.private_mode = False
    back = rules(blacklisted_apps=[], blacklisted_urls=[])
    word = NEVER["app excluded while read"]
    look(word, app=word, meanwhile=lambda: config.set("blacklisted_apps", [word]))
    word = NEVER["site excluded while read"]
    look(word, app="chrome", url=f"https://{word}.example.org/page", meanwhile=lambda: config.set("blacklisted_urls", [f"{word}.example.org"]))
    save(NEVER["private while a page is saved"], pause)
    privacy_engine.private_mode = False
    word = NEVER["site excluded while a page is saved"]
    save(word, lambda: config.set("blacklisted_urls", [f"{word}.example.org"]))
    back()
    start()


def main_safe(img, text, title, url):
    from types import SimpleNamespace
    return SimpleNamespace(img=img, text=text, focused_text="", window_title=title, url=url, counts={})


def forbid(ids):
    for state in ("deleted", "hidden", "expired"):
        word = SEEN[state]
        with db.conn() as c:
            every = [row[0] for row in c.execute("SELECT id FROM captures WHERE window_title LIKE ?", (f"%{word}%",))]
        if state == "deleted":
            for i in every:
                assert ask("DELETE", f"/api/captures/{i}")[0] == 200
        with db.conn() as c:
            marks = ",".join("?" * len(every))
            if state == "hidden":
                c.execute(f"UPDATE captures SET is_private=1 WHERE id IN ({marks})", every)
            if state == "expired":
                c.execute(f"UPDATE captures SET timestamp=? WHERE id IN ({marks})", (now - 90 * 86400, *every))
    main.run_maintenance()


# ── What comes out ────────────────────────────────────────

def look_everywhere(ids, agent) -> dict:
    found = {}
    numbers = list(range(1, 60))
    for who, ways, key in (("window", WINDOW, KEY), ("agent", AGENT, agent)):
        for name, way in ways.items():
            content = way(numbers if name != "export, day and results" else sum(ids.values(), []), key).decode("utf-8", "replace").lower()
            found[f"{who}: {name}"] = sorted(state for state, word in WORDS.items() if word in content)
    return found


def first():
    out = {}
    config.update({"visual_search_enabled": True, "capture_enabled": False, "retention_days": 30, "auto_purge": True,
                   "blacklisted_urls": [], "blur_sensitive": True})
    serve()
    word = NEVER["taken before everything was deleted"]
    assert ask("DELETE", "/api/settings/purge")[0] == 200
    late = now - 5
    db.insert_capture({"timestamp": late, "window_title": f"{COMMON} {word}", "ocr_text": word, "image_hash": word})
    with db.conn() as c:                         # what follows was lived before, for this test only
        c.execute("DELETE FROM settings WHERE key='cleared_at'")
    ids = fill()
    agent = agent_grants.create_grant("Reader", ["context.read", "memory.read"])["token"]
    out["before"] = look_everywhere(ids, agent)
    refused()
    forbid(ids)
    for at, word in enumerate(SEEN.values()):    # still waiting for a window that was closed
        main.push_event("capture", {"capture_id": ids[word][1], "window_title": f"{COMMON} {word}"})
    out["after"] = look_everywhere(ids, agent)
    out["grants"] = grants(ids)
    out["ids"], out["agent"] = ids, agent
    return out


def grants(ids) -> dict:
    """Keys that no longer open anything, also when that happens during the answer."""
    out, control = {}, ids[SEEN["control"]]
    def new(**limits):
        return agent_grants.create_grant("Other", ["context.read", "memory.read"], **limits)
    def words(content):
        return sorted(state for state, word in WORDS.items() if word in content.decode("utf-8", "replace").lower())
    def through(key):
        return {name: words(way(list(range(1, 60)), key)) for name, way in AGENT.items()}
    grant = new()
    assert any(through(grant["token"]).values())
    agent_grants.revoke_grant(grant["id"])
    out["revoked"] = through(grant["token"])
    grant = new(expires_at=int(time.time()) + 3600)
    with db.conn() as c:
        c.execute("UPDATE agent_grants SET expires_at=? WHERE id=?", (int(time.time()) - 1, grant["id"]))
    out["expired"] = through(grant["token"])
    out["other captures only"] = through(new(source_ids=[db.search_fts('"rhododendron"')[0]["id"]])["token"])
    for state, act in (("revoked during the answer", lambda g: agent_grants.revoke_grant(g["id"])),
                       ("deleted during the answer", lambda g: db.delete_capture(late))):
        out[state] = {}
        for name in ("answer", "tool: ask", "command: ask"):
            grant = new()
            late = db.insert_capture({"timestamp": now, "window_title": f"{COMMON} {NEVER['excluded app']}",
                                      "ocr_text": COMMON, "image_hash": f"{state}{name}"})
            during[:] = [lambda: act(grant)]
            answer = AGENT[name]([], grant["token"])
            out[state][name] = [w for w in words(answer) if state.startswith("revoked") or w != "control"]
            db.delete_capture(late)
    late = db.insert_capture({"timestamp": now, "window_title": f"{COMMON} {NEVER['excluded app']}", "ocr_text": COMMON, "image_hash": "w"})
    during[:] = [lambda: db.delete_capture(late)]
    out["deleted during the answer"]["window"] = [w for w in words(WINDOW["search, written answer"]([], KEY)) if w != "control"]
    return out


if __name__ == "__main__":
    if len(sys.argv) > 2:
        kept = json.loads(sys.argv[2])
        serve()
        result = {"restart": look_everywhere(kept["ids"], kept["agent"])}
    else:
        result = first()
    print("RESULT " + json.dumps(result), flush=True)
    os._exit(0)
