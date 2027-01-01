"""The application lives alone: which code may reach the network, and what the running service really does.

INTENDED names every connection that exists, with what starts it. A new one fails here until it is named.
"""
import ast
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
with socket.socket() as probe:      # never the port of the installed app
    probe.bind(("127.0.0.1", 0))
    PORT = probe.getsockname()[1]
MODELS = Path(os.environ.get("RESEEN_MODELS") or next(     # the last is where download_embedding_model.py puts them
    (folder for folder in (ROOT / "data" / "models", ROOT / "ui" / "assets" / "models") if folder.is_dir()), ROOT / "data" / "models"))
OLLAMA = 11434
OUTSIDE, HERE, LISTENS = "outside", "this computer", "listens"
# file -> (how far, what starts it)
INTENDED = {
    "daemon/model_store.py": (OUTSIDE, "The person clicks Download for the visual model, or a developer runs "
                                       "download_embedding_model.py once in a source checkout; huggingface.co"),
    "daemon/vision.py": (OUTSIDE, "The person turns on picture descriptions, in a source checkout; moondream downloads its model"),
    "daemon/embeddings.py": (HERE, "A source checkout without its model starts: sentence-transformers reads its own copy, told to stay "
                                   "offline. It is not in the installed application"),
    "daemon/llm.py": (HERE, "A written answer or summary, by Ollama on 127.0.0.1:11434"),
    "daemon/main.py": (LISTENS, "The local address of the service"),
    "daemon/check_deps.py": (HERE, "A developer runs it: is the port free"),
    "mcp/api_client.py": (HERE, "An agent uses a tool; the service on 127.0.0.1"),
}
NETWORK = {"socket", "ssl", "urllib.request", "http.client", "requests", "httpx", "aiohttp", "websockets", "websocket", "smtplib",
           "ftplib", "imaplib", "poplib", "telnetlib", "xmlrpc.client", "huggingface_hub", "sentence_transformers", "transformers",
           "moondream", "urllib3", "pycurl", "grpc", "boto3", "sentry_sdk", "posthog"}
START = r'''
import json, os, runpy, sys, traceback
out = open(sys.argv[1], "a", encoding="utf-8", buffering=1)
def seen(event, args):
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo", "socket.gethostbyname", "subprocess.Popen"):
        try:
            where = [f.filename.replace("\\", "/") + ":" + f.name for f in traceback.extract_stack(limit=14)[:-1]]
            what = args[1] if event.startswith(("socket.connect", "socket.send")) else args[0]
            out.write(json.dumps([event, repr(what)[:200], where[::-1]]) + "\n")
        except Exception as exc:
            out.write(json.dumps([event, "unreadable", [type(exc).__name__]]) + "\n")
sys.addaudithook(seen)
sys.modules["sentence_transformers"] = None   # as in the installed application, which does not have it
sys.argv = [sys.argv[2]]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
import pathlib, model_store
model_store._roots = lambda: [pathlib.Path(os.environ["RESEEN_MODELS"])]   # not the copy of a checkout ready to be built
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def imports(path: Path) -> set:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in ("import_module", "__import__"):
            names = [arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
        found |= {known for name in names for known in NETWORK if name == known or name.startswith(known + ".")}
    return found


class Source(unittest.TestCase):
    def test_only_the_named_files_can_reach_a_network(self):
        found = {}
        for folder in ("daemon", "api", "mcp"):
            for path in (ROOT / folder).rglob("*.py"):
                if used := imports(path):
                    found[path.relative_to(ROOT).as_posix()] = used
        self.assertEqual(set(found), set(INTENDED), found)

    def test_the_only_addresses_outside_are_those_of_the_models(self):
        """Addresses the code would open: a constant on its own, or the start of a formatted one."""
        hosts = {}
        for name, (reach, _) in INTENDED.items():
            text = (ROOT / name).read_text(encoding="utf-8-sig")
            for host in re.findall(r"""["'](?:https?|wss?)://([\w.-]+)""", text):
                hosts.setdefault(name, set()).add(host)
        self.assertEqual({name: found - {"127.0.0.1"} for name, found in hosts.items() if found - {"127.0.0.1"}},
                         {"daemon/model_store.py": {"huggingface.co"}})

    def test_the_window_and_the_extension_only_ask_the_service(self):
        for page in (ROOT / "ui" / "src").glob("*.html"):
            policy = re.search(r'Content-Security-Policy" content="([^"]+)"', page.read_text(encoding="utf-8"))
            self.assertIsNotNone(policy, page.name)
            self.assertIn("default-src 'none'", policy[1])          # no connection at all unless it is named
            self.assertEqual(set(re.findall(r"\w+://[\w.:-]+", policy[1])) - {"http://127.0.0.1:47891"}, set(), page.name)
        calls = r"(?:fetch|http\.(?:get|request)|importScripts|new (?:WebSocket|EventSource|XMLHttpRequest)|sendBeacon|net\.request)\(([^)]{0,60})"
        for path in [ROOT / "ui" / "main.js", ROOT / "ui" / "preload.js", *(ROOT / "ui" / "src" / "js").rglob("*.js"),
                     *(ROOT / "browser-extension").glob("*.js")]:
            text = path.read_text(encoding="utf-8")
            for target in re.findall(calls, text):
                with self.subTest(file=path.name, target=target):
                    # The exact address of a picture already on screen, on a page the person allowed: https, a server anyone can
                    # reach, no cookie, no referrer, no redirection, a limited size. browser-extension/tests/any-site.test.js runs it.
                    if path.name == "glimpses.js" and target.startswith("src, "):
                        self.assertRegex(text, r"if \(!imageServer\(address\)\) return null;\s+"
                                               r"const response = await fetch\(src, \{ mode: 'cors', cache: 'force-cache', credentials: 'omit',\s+"
                                               r"referrerPolicy: 'no-referrer', redirect: 'error', signal: AbortSignal\.timeout\(1000\) \}\);\s+"
                                               r"if \(!response\.ok\) return null;\s+const data = kind \? await response\.blob\(\) : await limited\(response\);")
                        self.assertRegex(text, r"imageServer = \(\{ protocol, port, hostname, username \}\) => protocol === 'https:' && !port && !username &&\s+"
                                               r"\(kind \? IMAGE_HOSTS\[kind\]\.test\(hostname\) : OmniPolicy\.publicHost\(hostname\)\);")
                        self.assertRegex(text, r"async function pixels\(\{ img, src \}\) \{\s+const address = new URL\(src\);")
                        self.assertEqual(text.count("src: img.currentSrc"), 1)     # the only origin of that address
                        self.assertEqual(text.count("fetch("), 1)
                        continue
                    self.assertRegex(target, r"^(`\$\{API(_BASE)?\}/|`http://127\.0\.0\.1:|url\b|'i18n\.js')")
            self.assertNotRegex(text, r"autoUpdater|crashReporter\.start")
        main = (ROOT / "ui" / "main.js").read_text(encoding="utf-8")
        self.assertRegex(main, r"API_BASE = `http://127\.0\.0\.1:")
        self.assertEqual(main.count("webPreferences"), main.count("spellcheck: false"))   # else its dictionaries are downloaded


@unittest.skipUnless(os.name == "nt", "Windows only")
class Running(unittest.TestCase):
    """The real service, in a profile of its own, watched from inside (every Python call) and from outside
    (the connections Windows shows for its processes, native libraries included)."""

    def service(self, stages, models=MODELS, **settings):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        data, key, stage = Path(temp.name) / "memory", secrets.token_urlsafe(48), ["startup"]
        data.mkdir()
        self.log = data / "daemon.log"
        (data / "config.json").write_text(json.dumps({"api_port": PORT, "capture_enabled": False, "clipboard_enabled": False,
                                                      "connector_file_enabled": False, **settings}), encoding="utf-8")
        calls = Path(temp.name) / "calls.txt"
        env = {**os.environ, "RESEEN_DATA": str(data), "RESEEN_LAUNCH": "stdin", "RESEEN_MODELS": str(models),
               "HF_HOME": str(Path(temp.name) / "hf"), "PYTHONIOENCODING": "utf-8"}
        env = {name: value for name, value in env.items() if name not in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
        process = subprocess.Popen([sys.executable, "-c", START, str(calls), str(ROOT / "daemon" / "main.py")], cwd=ROOT, env=env,
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        outside, looks = set(), [0]

        def watch():
            family = {}
            while process.poll() is None:
                try:
                    for one in [psutil.Process(process.pid), *psutil.Process(process.pid).children(recursive=True)]:
                        family[one.pid] = one
                    for one in list(family.values()):
                        for c in one.net_connections("inet"):
                            if c.raddr and c.raddr.ip not in ("127.0.0.1", "::1"):
                                outside.add((stage[0], one.name(), c.raddr.ip, c.raddr.port))
                    looks[0] += 1
                except psutil.Error:
                    pass
                time.sleep(.05)

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        process.stdin.write(json.dumps({"key": key}).encode() + b"\n")
        process.stdin.flush()

        def ask(method, path, body=None):
            request = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method=method, headers={
                "Authorization": "Bearer " + key, "Content-Type": "application/json"}, data=None if body is None else json.dumps(body).encode())
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)

        def until(test, seconds=90):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                try:
                    if value := test():
                        return value
                except OSError:
                    pass
                self.assertIsNone(process.poll(), "the service stopped")
                time.sleep(.3)
            self.fail("too long: " + stage[0])

        until(lambda: ask("GET", "/health"))
        try:
            for name, act in stages:
                stage[0] = name
                act(ask, until)
        finally:
            stage[0] = "shutdown"
            process.stdin.close()
            process.wait(timeout=30)
            watcher.join(timeout=5)
        self.assertGreater(looks[0], 20)
        log = (data / "daemon.log").read_text(encoding="utf-8", errors="replace") if (data / "daemon.log").exists() else ""
        return outside, [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()], log

    def explain(self, call):
        """What this call is for, or None."""
        event, what, where = call
        if event == "subprocess.Popen":     # "ver", when Windows is slow to answer Python in another way
            return "a library asks Windows its version" if any(place.endswith("/platform.py:_syscmd_ver") for place in where) else None
        port = int(match[1]) if (match := re.search(r"127\.0\.0\.1'?, (\d+)", what)) else None
        if any(place.endswith(("/socket.py:socketpair", "/socket.py:_fallback_socketpair")) for place in where[:4]) and port:
            return "asyncio wakes its own loop"
        if any("/daemon/llm.py" in place for place in where) and port == OLLAMA:
            return INTENDED["daemon/llm.py"][1]
        if any("/mcp/api_client.py" in place for place in where) and (port == PORT or what == "'127.0.0.1'"):
            return INTENDED["mcp/api_client.py"][1]
        return "a number, no name asked" if event == "socket.getaddrinfo" and what in ("'127.0.0.1'", "None") else None

    def test_no_connection_from_the_start_to_the_end(self):
        def index(ask, until):
            for i in range(12):
                ask("POST", "/api/ingest", {"content": f"The turquoise lighthouse number {i} opens on Thursday at noon.",
                                            "title": f"Lighthouse {i}", "url": f"https://example.org/{i}", "source_type": "browser"})
            until(lambda: ask("GET", "/api/status")["embedding_available"])

        def search(ask, until):
            for mode in ("text", "semantic", "hybrid"):
                self.assertTrue(ask("POST", "/api/search", {"query": "turquoise lighthouse", "mode": mode})["results"], mode)
            ask("POST", "/api/recall/search", {"query": "the lighthouse I saw today"})
            if ask("GET", "/api/visual/status").get("model", {}).get("ready", True):
                ask("POST", "/api/visual/search", {"query": "a lighthouse"})
            ask("POST", "/api/search/agent", {"query": "When does the lighthouse open?"})
            for path in ("/api/sessions/resume", "/api/coverage", "/api/settings"):
                ask("GET", path)

        def idle(ask, until):
            time.sleep(20)
            shown = ask("GET", "/api/shield")["network"]
            self.assertEqual([shown[group] for group in ("outgoing_connections", "destinations", "dns_lookups")], [0, [], []])   # what the person is shown

        outside, calls, _ = self.service((("indexing", index), ("search", search), ("idle", idle)), visual_search_enabled=True)
        self.assertEqual(outside, set())
        reasons = {}
        for call in calls:
            reasons.setdefault(self.explain(call), []).append(call)
        self.assertEqual(reasons.pop(None, []), [])
        self.assertIn("asyncio wakes its own loop", reasons)      # the watch does see calls

    def check_words_without_a_model(self, models, state):
        def words(ask, until):
            ask("POST", "/api/ingest", {"content": "The turquoise lighthouse opens on Thursday at noon.", "title": "Lighthouse",
                                        "url": "https://example.org/", "source_type": "browser"})
            until(lambda: ask("GET", "/api/status")["meaning"] == state)
            for mode in ("text", "hybrid"):
                self.assertEqual(len(ask("POST", "/api/search", {"query": "turquoise lighthouse", "mode": mode})["results"]), 1, mode)
            self.assertEqual(ask("POST", "/api/search", {"query": "a building by the sea", "mode": "semantic"})["results"], [])
            # The model is looked for once the window has its first answers.
            until(lambda: "text search remains available" in self.log.read_text(encoding="utf-8", errors="replace"), 20)

        outside, calls, log = self.service((("search", words),), models=models)
        self.assertEqual((outside, [call for call in calls if not self.explain(call)]), (set(), []))   # nothing is fetched instead
        return log

    def test_a_missing_model_is_said_and_words_still_work(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as empty:
            self.assertIn("text search remains available", self.check_words_without_a_model(empty, "missing"))

    def test_a_damaged_model_is_said_and_words_still_work(self):
        import shutil
        with tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True) as folder:
            target, name = Path(folder) / "all-MiniLM-L6-v2", "onnx/model.onnx"
            (target / "onnx").mkdir(parents=True)
            shutil.copy(MODELS / target.name / "tokenizer.json", target)
            with (target / name).open("wb") as handle:              # the right size, nothing inside
                handle.truncate((MODELS / target.name / name).stat().st_size)
            self.assertIn("text search remains available", self.check_words_without_a_model(folder, "damaged"))


if __name__ == "__main__":
    unittest.main()
