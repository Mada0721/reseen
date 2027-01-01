"""A memory that cannot be opened, broken for real in each way: the window must read the true cause."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILL = """
import sys; sys.path[:0] = [r"%s", r"%s"]
from db import db
import vault
db.insert_capture({"timestamp": 1767000000, "app_name": "Reader", "window_title": "Page", "image_hash": "h", "ocr_text": "zanzibar"})
print("KEY " + vault.recovery_code())
""" % (ROOT, ROOT / "daemon")
NEWER = FILL + "\nwith db.conn() as c: c.execute('PRAGMA user_version=99')"
INCOMPLETE = FILL + "\nwith db.conn() as c: c.execute('DROP TABLE agent_grants')"
CLASSIFY = ("const {startupCause}=require('./ui/startup-cause');let s='';process.stdin.on('data',d=>{s+=d})"
            ".on('end',()=>process.stdout.write(startupCause(Number(process.argv[1]),s.slice(-8000))))")


@unittest.skipUnless(os.name == "nt" and shutil.which("node"), "Windows and Node only")
class StartupCauses(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "memory"
        self.env = {**os.environ, "RESEEN_DATA": str(self.data), "PYTHONIOENCODING": "utf-8"}
        self.env.pop("RESEEN_LAUNCH", None)

    def python(self, *words):
        return subprocess.run([sys.executable, *words], capture_output=True, env=self.env, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)

    def fill(self, code=FILL):
        done = self.python("-c", code)
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        return next(line[4:] for line in done.stdout.decode().splitlines() if line.startswith("KEY "))

    def cause(self):
        """The real service, started as the window starts it. It must stop before it opens anything."""
        before = (self.data / "reseen.db").read_bytes()
        done = self.python(str(ROOT / "daemon" / "main.py"))
        self.assertEqual((self.data / "reseen.db").read_bytes(), before)
        said = subprocess.run(["node", "-e", CLASSIFY, str(done.returncode)], input=done.stdout + done.stderr, capture_output=True, cwd=ROOT, timeout=30)
        return said.stdout.decode()

    def test_written_by_a_newer_version(self):
        self.fill(NEWER)
        self.assertEqual(self.cause(), "newer")

    def test_damaged(self):
        self.fill()
        database = self.data / "reseen.db"
        content = bytearray(database.read_bytes())
        content[:4096] = os.urandom(4096)
        database.write_bytes(content)
        self.assertEqual(self.cause(), "damaged")

    def test_incomplete(self):
        self.fill(INCOMPLETE)
        self.assertEqual(self.cause(), "damaged")

    def test_the_key_is_lost_foreign_or_wrong(self):
        self.fill()
        key = self.data / "memory.key"
        kept = key.read_bytes()
        key.write_bytes(os.urandom(len(kept)))      # what another Windows account sees
        self.assertEqual(self.cause(), "locked")
        key.unlink()
        self.assertEqual(self.cause(), "lost-key")
        (self.data / "recovery-key.txt").write_text("AAAAAAA-BBBBBBB", encoding="utf-8")
        self.assertEqual(self.cause(), "wrong-key")

    def test_the_port_is_taken(self):
        self.fill()
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            (self.data / "config.json").write_text(json.dumps({"api_port": other.getsockname()[1], "capture_enabled": False}), encoding="utf-8")
            done = self.python(str(ROOT / "daemon" / "main.py"))
        self.assertEqual(done.returncode, 3)


if __name__ == "__main__":
    unittest.main()
