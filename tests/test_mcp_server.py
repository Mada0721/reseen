"""MCP tool wrappers delegate to the scoped HTTP client."""
import asyncio
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

MCP_DIR = Path(__file__).resolve().parents[1] / "mcp"
sys.path.insert(0, str(MCP_DIR))


class MCPServerContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("reseen_scoped_mcp", MCP_DIR / "reseen_tools.py")
        cls.module = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {"RESEEN_AGENT_TOKEN": "oma_test"}):
            spec.loader.exec_module(cls.module)

    def test_search_and_recent_use_only_scoped_endpoints(self):
        with patch.object(self.module, "call_api", return_value={"memories": []}) as called:
            self.module.search_memory("notes", mode="text", limit=4)
            args, _ = called.call_args
            self.assertEqual(args[:2], ("POST", "/api/agent-data/search"))
            self.assertEqual(args[2]["mode"], "text")
        with patch.object(self.module, "call_api", return_value={"captures": []}) as called:
            self.module.get_recent_captures(hours=2, limit=5)
            self.assertEqual(called.call_args.args[:2], ("GET", "/api/agent-data/recent"))
            self.assertEqual(called.call_args.kwargs["params"], {"hours": 2, "limit": 5})

    def test_current_work_uses_context_pack(self):
        with patch.object(self.module, "call_api", return_value={"memories": []}) as called:
            self.module.get_context_for_current_work("Editor", "Project")
        self.assertEqual(called.call_args.args[2]["query"], "Editor Project")

    def test_today_uses_grant_checked_reads(self):
        with patch.object(self.module, "call_api", return_value={"capture_count": 0}) as called:
            self.module.get_today_summary()
            self.assertEqual(called.call_args.args[:2], ("GET", "/api/agent-data/today"))
        self.assertFalse(hasattr(self.module, "search_entities"))

    def test_answer_uses_scoped_api(self):
        with patch.object(self.module, "call_api", return_value={"status": "no_evidence"}) as called:
            self.module.ask_memory("What changed?", time_range_hours=24)
        self.assertEqual(called.call_args.args, ("POST", "/api/agent-data/answer",
                                                 {"question": "What changed?", "time_range_hours": 24}))

    def test_ingest_text_uses_scoped_api(self):
        with patch.object(self.module, "call_api", return_value={"ok": True}) as called:
            self.module.ingest_text("A sufficiently long agent note", "Finding", ["research"])
        self.assertEqual(called.call_args.args, ("POST", "/api/agent-data/note",
                                                 {"content": "A sufficiently long agent note",
                                                  "title": "Finding", "tags": ["research"]}))


class RealProtocol(unittest.TestCase):
    """The program an agent starts, spoken to as an agent does."""

    def test_an_agent_connects_and_reads_why_a_request_failed(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as api:
            threading.Thread(target=api.serve_forever, daemon=True).start()
            answers = asyncio.run(self.talk(api.server_port))
            api.shutdown()
        names, found, refused, closed = answers
        self.assertIn("search_memory", names)
        self.assertIn("a bicycle", found)
        self.assertIn("revoked", refused)
        self.assertIn("not running", closed)

    async def talk(self, port):
        def text(result):
            return "".join(getattr(part, "text", "") for part in result.content)

        async def session(port, token, action):
            program = os.environ.get("RESEEN_MCP_EXE")
            launch = StdioServerParameters(
                command=program or sys.executable, args=[] if program else [str(MCP_DIR / "server.py")],
                env={"RESEEN_AGENT_TOKEN": token, "RESEEN_API_PORT": str(port),
                     "HTTP_PROXY": "http://127.0.0.1:9", "SSL_CERT_FILE": "missing.pem"})
            async with stdio_client(launch) as streams, ClientSession(*streams) as client:
                await client.initialize()
                return await action(client)

        async def search(client):
            return text(await client.call_tool("search_memory", {"query": "bicycle"}))

        async def names_and_search(client):
            return [tool.name for tool in (await client.list_tools()).tools], await search(client)

        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            unused = free.getsockname()[1]
        (names, found), refused, closed = await asyncio.gather(
            session(port, "oma_good", names_and_search), session(port, "oma_old", search),
            session(unused, "oma_good", search))
        return names, found, refused, closed


class ByAddress(unittest.TestCase):
    """The real API with the same tools at /mcp, for agents that take an address."""

    def test_two_agents_at_once_each_keep_to_their_own_key(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            with socket.socket() as free:
                free.bind(("127.0.0.1", 0))
                port = free.getsockname()[1]
            process = subprocess.Popen(
                [sys.executable, "-c", SERVICE, str(port)], cwd=MCP_DIR.parent, text=True,
                env={**os.environ, "RESEEN_DATA": folder, "PYTHONPATH": "daemon;."},
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                keys = json.loads(process.stdout.readline())
                asyncio.run(self.talk(f"http://127.0.0.1:{port}/mcp", keys))
            finally:
                process.kill()
                process.wait()
                process.stdout.close()

    async def talk(self, url, keys):
        def text(result):
            return "".join(getattr(part, "text", "") for part in result.content)

        async def recent(key):
            async with httpx.AsyncClient(headers={"Authorization": f"Bearer {key}"}) as http, \
                    streamable_http_client(url, http_client=http) as streams, \
                    ClientSession(streams[0], streams[1]) as client:
                await client.initialize()
                names = [tool.name for tool in (await client.list_tools()).tools]
                return names, text(await client.call_tool("get_recent_captures", {}))

        async with httpx.AsyncClient() as http:
            for _ in range(40):
                try:
                    await http.get(url.replace("/mcp", "/health"))
                    break
                except httpx.TransportError:
                    await asyncio.sleep(.25)
            answers = await asyncio.gather(*(recent(key) for key in [keys["all"], keys["none"]] * 4))
            for names, _ in answers:
                self.assertIn("search_memory", names)
            for index, (_, found) in enumerate(answers):
                self.assertEqual("Bicycle page" in found, index % 2 == 0, found)
            ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
            good = {"Authorization": f"Bearer {keys['all']}", "Accept": "application/json, text/event-stream"}
            self.assertEqual((await http.post(url, json=ask)).status_code, 401)
            self.assertEqual((await http.post(url, json=ask, headers={
                **good, "Authorization": f"Bearer {keys['app']}"})).status_code, 401)
            for header in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}):
                self.assertGreaterEqual((await http.post(url, json=ask, headers={**good, **header})).status_code, 400)
            self.assertEqual((await http.get(url, headers=good)).status_code, 405)


SERVICE = """
import json, os, sys, time
from db import db
from config import get_api_token
from agent_grants import create_grant
os.environ["RESEEN_API_PORT"] = sys.argv[1]
seen = [db.insert_capture({"window_title": title, "ocr_text": title, "app_name": "chrome.exe", "timestamp": int(time.time()) - i,
                           "image_hash": title})
        for i, title in enumerate(("Bicycle page", "Another page"))]
def key(**limits):
    return create_grant("Agent", ["context.read"], **limits)["token"]
print(json.dumps({"all": key(), "none": key(source_ids=[seen[1]]), "app": get_api_token()}), flush=True)
import threading, uvicorn
import programs
from api.main import app
def person():   # accepts every program that asks
    while True:
        for question in programs.questions():
            programs.answer(question["id"], True)
        time.sleep(.05)
threading.Thread(target=person, daemon=True).start()
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="error")
"""


class _Api(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        allowed = self.headers["Authorization"] == "Bearer oma_good"
        body = b'{"memories": [{"id": 1, "excerpt": "a bicycle"}]}' if allowed else b"{}"
        self.send_response(200 if allowed else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    unittest.main()
