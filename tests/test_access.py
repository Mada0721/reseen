"""Attacks the running service the way another program of the same person would."""
import ctypes
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
# The packaged service instead of the sources, to attack what people install.
SERVICE = ([os.environ["RESEEN_DAEMON_EXE"]] if os.environ.get("RESEEN_DAEMON_EXE")
           else [sys.executable, str(ROOT / "daemon" / "main.py")])
ASK = """
import json, sys, urllib.request, urllib.error
url, key, extra = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode() if url.endswith("/mcp") else None
request = urllib.request.Request(url, data=body, headers={"Authorization": "Bearer " + key,
    "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **extra})
try:
    print(urllib.request.urlopen(request, timeout=60).status)
except urllib.error.HTTPError as error:
    print(error.code)
"""


@unittest.skipUnless(os.name == "nt", "Windows only")
class AnotherProgram(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.data = Path(cls.temp.name) / "data"
        cls.data.mkdir()
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            cls.port = free.getsockname()[1]
        (cls.data / "config.json").write_text(json.dumps({
            "api_port": cls.port, "capture_enabled": False, "event_capture_enabled": False,
            "clipboard_enabled": False, "connector_file_enabled": False}), encoding="utf-8")
        (cls.data / "api-token").write_text("left by an earlier version", encoding="ascii")
        cls.key = secrets.token_urlsafe(48)
        cls.service = subprocess.Popen(
            SERVICE, cwd=ROOT, stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "RESEEN_DATA": str(cls.data), "RESEEN_LAUNCH": "stdin",
                 "RESEEN_PARENT_PID": str(os.getpid()), "HF_HUB_OFFLINE": "1"})
        cls.addClassCleanup(cls.close_the_window)
        cls.service.stdin.write(json.dumps({"key": cls.key}).encode() + b"\n")
        cls.service.stdin.flush()
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:
                urllib.request.urlopen(cls.url("/health"), timeout=2)
                break
            except OSError:
                time.sleep(.3)
        cls.pid = next(c.pid for c in psutil.net_connections("tcp4")
                       if c.status == psutil.CONN_LISTEN and c.laddr.port == cls.port)

    @classmethod
    def close_the_window(cls):
        cls.service.stdin.close()
        cls.service.wait(timeout=15)
        if psutil.pid_exists(cls.pid):
            psutil.wait_procs([psutil.Process(cls.pid)], timeout=10)
        assert not psutil.pid_exists(cls.pid), "the service outlived the window"

    @classmethod
    def url(cls, path):
        return f"http://127.0.0.1:{cls.port}{path}"

    def app(self, method, path, body=None):
        request = urllib.request.Request(self.url(path), method=method, headers={
            "Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
            data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)

    def program(self, name, path, key, extra=None):
        script = Path(self.temp.name) / name
        script.write_text(ASK, encoding="utf-8")
        return subprocess.Popen([sys.executable, str(script), self.url(path), key, json.dumps(extra or {})],
                                stdout=subprocess.PIPE, text=True)

    def question(self):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if found := self.app("GET", "/api/agents/programs")["questions"]:
                return found[0]
            time.sleep(.1)
        self.fail("The person was not asked")

    def grant(self):
        return self.app("POST", "/api/agents", {"name": "My agent", "scopes": ["context.read"]})["token"]

    def test_the_key_of_the_application_is_nowhere(self):
        self.assertFalse((self.data / "api-token").exists())
        for file in self.data.rglob("*"):
            if file.is_file():
                self.assertNotIn(self.key.encode(), file.read_bytes(), file.name)
        self.assertNotIn(self.key, " ".join(psutil.Process(self.service.pid).cmdline()))

    @unittest.skipIf(ctypes.windll.shell32.IsUserAnAdmin(), "an administrator may read any process")
    def test_its_memory_cannot_be_read_nor_opened_up(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        for right in (0x0010, 0x0020, 0x0008, 0x0040, 0x0002, 0x0200, 0x40000, 0x80000, 0x1F0FFF):
            handle = kernel.OpenProcess(right, False, self.pid)
            self.assertFalse(handle, hex(right))
        handle = kernel.OpenProcess(0x1000, False, self.pid)
        self.assertTrue(handle, "its name may be asked")
        kernel.CloseHandle(handle)

    @unittest.skipIf(ctypes.windll.shell32.IsUserAnAdmin(), "an administrator may read any process")
    def test_the_processes_of_the_window_are_closed_and_no_other(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)

        def readable(process):
            handle = kernel.OpenProcess(0x0010, False, process.pid)
            kernel.CloseHandle(handle)
            return bool(handle)
        # Here the test plays the window: its own children have the same program file.
        page = subprocess.Popen([sys._base_executable, "-c", "input()"], stdin=subprocess.PIPE)
        stranger = subprocess.Popen(["cmd", "/c", "pause"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        try:
            self.assertTrue(readable(page) and readable(stranger))
            for _ in range(2):   # said twice after a restart of the service
                self.service.stdin.write(json.dumps({"close": [page.pid, stranger.pid, 4, 999999]}).encode() + b"\n")
                self.service.stdin.flush()
            deadline = time.monotonic() + 10
            while readable(page) and time.monotonic() < deadline:
                time.sleep(.1)
            self.assertFalse(readable(page))
            self.assertTrue(readable(stranger))
            self.assertEqual(self.app("GET", "/api/agents/programs")["questions"], [], "the service goes on")
            # The installer closes the application this way before an update.
            subprocess.run(["taskkill", "/F", "/PID", str(page.pid)], capture_output=True, check=True)
        finally:
            for process in (page, stranger):
                process.kill()
                process.communicate()

    def test_a_stolen_key_does_not_work_in_another_program(self):
        for path in ("/api/agent-data/recent", "/mcp"):
            key = self.grant()
            mine = self.program("agent.py", path, key)
            question = self.question()
            self.assertEqual((question["name"], question["key"]), ("agent.py", "My agent"))
            self.app("POST", f"/api/agents/programs/{question['id']}", {"allowed": True})
            self.assertEqual(mine.communicate(timeout=30)[0].strip(), "200")
            thief = self.program("thief.py", path, key, {"X-Forwarded-For": "testclient", "User-Agent": "agent.py"})
            question = self.question()
            self.assertEqual(question["name"], "thief.py")
            self.app("POST", f"/api/agents/programs/{question['id']}", {"allowed": False})
            self.assertEqual(thief.communicate(timeout=30)[0].strip(), "403")
            started = time.monotonic()   # refused for good, without asking again
            self.assertEqual(self.program("thief.py", path, key).communicate(timeout=30)[0].strip(), "403")
            self.assertLess(time.monotonic() - started, 10)
            self.assertEqual(self.app("GET", "/api/agents/programs")["questions"], [])
            self.assertEqual(self.program("agent.py", path, key).communicate(timeout=30)[0].strip(), "200")

    def test_a_shell_that_nobody_holds_is_asked_about_each_time(self):
        key, folder = self.grant(), Path(self.temp.name)
        commands, starter = folder / "typed.txt", folder / "starter.py"
        commands.write_text(f'curl.exe -s -o NUL -w "%{{http_code}}" -H "Authorization: Bearer {key}" '
                            f'{self.url("/api/agent-data/recent")} | Out-File -Encoding ascii "$env:ANSWER"\n', encoding="ascii")
        # It leaves at once: Windows no longer knows who started the shell.
        starter.write_text("import subprocess,sys\nsubprocess.Popen(['powershell','-NoProfile'],stdin=open(sys.argv[1]),"
                           "stdout=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)\n", encoding="utf-8")
        for number, allowed in enumerate((True, False)):
            answer = folder / f"answer{number}.txt"
            subprocess.run([sys.executable, str(starter), str(commands)], check=True, env={**os.environ, "ANSWER": str(answer)})
            question = self.question()
            self.assertEqual((question["name"], question["once"]), ("powershell", True))
            self.app("POST", f"/api/agents/programs/{question['id']}", {"allowed": allowed})
            deadline = time.monotonic() + 30
            while not (answer.exists() and answer.read_text().strip()) and time.monotonic() < deadline:
                time.sleep(.2)
            self.assertEqual(answer.read_text().strip(), "200" if allowed else "403")
        self.assertNotIn("powershell", [p["name"] for p in self.app("GET", "/api/agents/programs")["programs"]])

    def test_the_key_of_the_extension_follows_the_same_rule(self):
        key = self.app("GET", "/api/settings/privacy/extension-key")["key"]
        self.assertNotIn(key.encode(), (self.data / "ingest-token").read_bytes())
        url = self.url("/api/recall/seen")
        code = f"import urllib.request as u;u.urlopen(u.Request({url!r},b'{{}}',{{'Authorization':'Bearer {key}'}}))"
        thief = subprocess.Popen([sys.executable, "-c", code], stderr=subprocess.PIPE, text=True)
        question = self.question()
        self.assertEqual(question["grant_id"], 0)
        self.app("POST", f"/api/agents/programs/{question['id']}", {"allowed": False})
        self.assertIn("403", thief.communicate(timeout=30)[1])

    def test_nobody_else_can_listen_at_its_address(self):
        with socket.socket() as other:
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with self.assertRaises(OSError):
                other.bind(("127.0.0.1", self.port))


if __name__ == "__main__":
    unittest.main()
