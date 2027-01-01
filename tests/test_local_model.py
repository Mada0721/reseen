"""The text of the memory only goes to the real Ollama, for a model of this computer."""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import _isolated   # before anything of the service

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
import llm

SECRET = "what the person saw"


class _Server(BaseHTTPRequestHandler):
    models = [{"name": "llama3.2:1b"}]
    details = {}

    def do_GET(self):
        self.answer({"models": self.models})

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.server.received.append((self.path, body))
        if self.path == "/api/show":
            return self.answer(self.details.get(json.loads(body)["model"], {}))
        self.answer({"response": "an answer", "done": True})

    def answer(self, content):
        body = json.dumps(content).encode() + b"\n"
        self.server.received.append((self.path, ""))
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass


class LocalModel(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), type("Server", (_Server,), {}))
        self.server.received = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        for name, value in (("PORT", self.server.server_port), ("_cached_model", None), ("_last_check", 0.0)):
            patcher = patch.object(llm, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        llm._genuine.clear()

    def said(self):
        return [body for _, body in self.server.received if SECRET in body]

    def test_a_program_that_took_the_port_of_ollama_receives_nothing(self):
        self.assertFalse(llm.is_available())
        self.assertEqual(llm.state(), llm.UNKNOWN_PROGRAM)
        self.assertIsNone(llm.generate(SECRET, model="llama3.2:1b"))
        self.assertEqual(list(llm.generate_stream(SECRET, model="llama3.2:1b")), [])
        self.assertEqual(self.server.received, [], "not even a question")

    def test_the_right_place_without_the_right_signature_is_not_enough(self):
        with patch.object(llm, "_places", return_value=[os.path.normcase(llm.psutil.Process().exe())]):
            self.assertFalse(llm.is_available())
            llm._genuine.clear()
            with patch.object(llm, "signed_by", return_value=llm.PUBLISHER):
                self.assertTrue(llm.is_available())
        llm._genuine.clear()
        with patch.object(llm, "signed_by", return_value=llm.PUBLISHER):
            self.assertIsNone(llm.generate(SECRET, model="llama3.2:1b"), "signed, but somewhere else")
        self.assertEqual(self.said(), [])

    def test_no_proxy_stands_in_between(self):
        with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9", "NO_PROXY": ""}), \
                patch.object(llm, "_is_ollama", return_value=True):
            self.assertEqual(llm.generate(SECRET), "an answer")
            self.assertEqual(list(llm.generate_stream(SECRET)), ["an answer"])
        self.assertEqual(len(self.said()), 2)

    def test_a_model_that_runs_elsewhere_is_refused(self):
        server = self.server.RequestHandlerClass
        server.models = [{"name": "gpt-oss:120b-cloud"}, {"name": "kimi-k2:cloud"},
                         {"name": "mine", "remote_host": "https://ollama.com:443"}]
        with patch.object(llm, "_is_ollama", return_value=True):
            self.assertFalse(llm.is_available())
            self.assertEqual(llm.state(), llm.NO_LOCAL_MODEL)
            server.models = [*server.models, {"name": "small"}]
            self.assertEqual(llm.get_model(), "small")
            server.details = {"small": {"remote_host": "https://ollama.com:443"}}   # replaced under the same name
            for model in ("small", "gpt-oss:120b-cloud", "Kimi-K2:Cloud"):
                self.assertIsNone(llm.generate(SECRET, model=model))
                self.assertEqual(list(llm.generate_stream(SECRET, model=model)), [])
        self.assertEqual(self.said(), [])

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_windows_tells_who_signed_a_program_and_sees_a_change(self):
        signed = Path(os.environ["SystemRoot"]) / "explorer.exe"
        self.assertEqual(llm.signed_by(signed), "Microsoft Corporation")
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "copy.exe"
            shutil.copyfile(signed, copy)
            self.assertEqual(llm.signed_by(copy), "Microsoft Corporation")
            with copy.open("r+b") as handle:
                handle.seek(5000)
                byte = handle.read(1)
                handle.seek(5000)
                handle.write(bytes([byte[0] ^ 1]))
            self.assertEqual(llm.signed_by(copy), "")
            self.assertEqual(llm.signed_by(Path(folder) / "missing.exe"), "")


if __name__ == "__main__":
    unittest.main()
