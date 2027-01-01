"""Profiles written by the earlier versions of this repository, opened by the current one.

Each profile is made by the code of its time, taken from the git history, then compared row by row.
"""
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CURRENT = ROOT / "daemon"
# The first commit of each schema, then of each way of writing the files.
VERSIONS = {
    "03dd815": (1, False), "d3a22eb": (2, False), "4eab359": (3, False), "c461ea5": (4, False),
    "60a4eea": (5, False), "c300957": (6, False), "f978703": (6, False), "e591158": (6, True), "49c53ce": (6, True)}
SKIPPED = {"evidence_count"}   # filled in for older revisions by v4

FILL = r'''
import json, sys, time, hashlib, inspect, struct
sys.path.insert(0, sys.argv[1])
from db import db
from config import config, CAPTURES_DIR
import memory_objects, agent_grants
try:
    import vault
    keep = vault.write_picture
except ImportError:
    keep = lambda path, content: path.write_bytes(content)
now, ids = int(time.time()), []
for i in range(40):
    picture = CAPTURES_DIR / f"{i}.webp"
    keep(picture, b"picture %d" % i)
    ids.append(db.insert_capture({"timestamp": now - i * 60, "app_name": "Reader", "window_title": f"Page {i}",
        "url": f"https://example.org/{i}", "image_path": str(picture), "thumbnail_path": str(picture),
        "image_hash": f"hash{i}", "ocr_text": f"zanzibar number {i} caf\u00e9", "tags": ["web"],
        "embedding": [0.1 * i, 0.2, 0.3], "source": "screen"}))
    with db.conn() as c:
        for value in ("example.org", f"P{i}"):
            c.execute("INSERT OR IGNORE INTO entities(type,value) VALUES('domain',?)", (value,))
            c.execute("INSERT INTO capture_entities SELECT ?,id FROM entities WHERE value=?", (ids[-1], value))
db.insert_chunks(ids[0], [{"chunk_idx": 0, "chunk_text": "zanzibar part", "embedding": [1.0, 0.0]}])
db.insert_clipboard({"content": "copied zanzibar", "app_name": "Reader"})
db.record_view(ids[1]); db.set_memory_feedback("k", ids[2], "useful")
db.add_privacy_zone("keyword", "secret garden")
quoted = "source_quotes" in inspect.signature(memory_objects.propose_memory).parameters
first = memory_objects.propose_memory("decision", "Zanzibar", "Go to Zanzibar", ids[:2], **({"source_quotes": {ids[0]: "zanzibar"}} if quoted else {}))
memory = memory_objects.review_proposal(first["id"], True)["memory_id"]
memory_objects.revise_memory(memory, 1, "Zanzibar 2", "Go in May", "active", "dates known")
memory_objects.propose_memory("question", "Pending", "Which boat?", [ids[3]])
token = agent_grants.create_grant("Reader agent", ["context.read", "memory.read"], now - 86400, ["screen"])["token"]
gone = agent_grants.create_grant("Gone", ["context.read"]); agent_grants.revoke_grant(gone["id"])
with db.conn() as c:
    c.execute("UPDATE captures SET is_private=1 WHERE id=?", (ids[-1],))
    c.execute("INSERT INTO resume_notes(source_id,goal) VALUES(?,?)", (ids[0], "book"))
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
    if "projects" in names:
        c.execute("INSERT INTO projects(name) VALUES('Trip')"); c.execute("INSERT INTO project_captures(project_id,capture_id) VALUES(1,?)", (ids[0],))
    if "visual_embeddings" in names:
        c.execute("INSERT INTO visual_embeddings VALUES(?,?,?)", (ids[0], "m", b"xy"))
config.set("blacklisted_apps", ["KeePass", "Diary"]); config.set("retention_days", 77)
print("TOKEN " + token)
'''
READ = r'''
import base64, json, sys
sys.path.insert(0, sys.argv[1])
from db import db
from config import config, CAPTURES_DIR
def plain(v): return "b:" + base64.b64encode(v).decode() if isinstance(v, bytes) else v
out = {"tables": {}}
with db.conn() as c:
    out["version"] = c.execute("PRAGMA user_version").fetchone()[0]
    out["integrity"] = c.execute("PRAGMA integrity_check").fetchone()[0]
    out["links"] = len(c.execute("PRAGMA foreign_key_check").fetchall())
    for (name,) in [tuple(r) for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%fts%'")]:
        out["tables"][name] = [{k: plain(r[k]) for k in r.keys()} for r in c.execute(f"SELECT * FROM {name} ORDER BY rowid")]
out["found"] = len(db.search_fts('"zanzibar"', limit=100))
out["settings"] = [config.get("blacklisted_apps"), config.get("retention_days")]
out["pictures"] = {}
try:
    from vault import read_picture
except ImportError:
    read_picture = lambda path: open(path, "rb").read()
for row in out["tables"]["captures"]:
    out["pictures"][row["id"]] = read_picture(row["image_path"]).decode()
if len(sys.argv) > 2:
    import agent_grants
    out["grant"] = (agent_grants.find_grant(sys.argv[2]) or {}).get("name")
print("DATA " + json.dumps(out))
'''
# Stops like a power cut, before the Nth order given to the database.
CUT = r'''
import os, sys
sys.path.insert(0, sys.argv[1])
import vault
left, real = [int(sys.argv[2])], vault.connect
def count(_):
    left[0] -= 1
    if left[0] < 0:
        os._exit(9)
def connect(*a, **k):
    c = real(*a, **k); c.set_trace_callback(count); return c
vault.connect = connect
import db
print("LEFT", left[0])
'''
BROKEN = r'''
import sys
sys.path.insert(0, sys.argv[1])
import vault
from pathlib import Path
import re, types
source = Path(sys.argv[1], "db.py").read_text(encoding="utf-8")
later = int(re.search(r"(?m)^SUPPORTED_SCHEMA_VERSION = (\d+)", source)[1]) + 1    # whatever the current one is
source, raised = re.subn(r"(?m)^SUPPORTED_SCHEMA_VERSION = \d+", f"SUPPORTED_SCHEMA_VERSION = {later}", source)
source, added = re.subn(rf"(\({later - 1}, _v\w+\))(?=\)\))", rf"\1, ({later}, _later)", source)
assert raised == added == 1
source = source.replace("    # Never change one", "    @staticmethod\n    def _later(c):\n        c.execute('DELETE FROM captures WHERE id>5')\n        c.execute('ALTER TABLE captures ADD COLUMN later TEXT')\n\n    # Never change one")
exec(compile(source, "db.py", "exec"), types.ModuleType("db").__dict__ | {"__name__": "db"})
'''


def git(*words):
    return subprocess.run(["git", "-C", str(ROOT), *words], capture_output=True, check=True).stdout


def history() -> bool:
    try:
        for commit in VERSIONS:
            git("cat-file", "-e", commit + "^{commit}")
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


@unittest.skipUnless(os.name == "nt" and history(), "Needs Windows and the whole git history")
class Upgrades(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        cls.root, cls.made = Path(temp.name), {}

    def run_code(self, code, daemon, data, *words, expect=0):
        done = subprocess.run([sys.executable, "-c", code, str(daemon), *map(str, words)], capture_output=True,
                              cwd=self.root, env={**os.environ, "OMNIMIND_DATA": str(data), "RESEEN_DATA": str(data), "PYTHONIOENCODING": "utf-8"},
                              creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
        output = done.stdout.decode("utf-8", "replace")
        if expect is not None:
            self.assertEqual(done.returncode, expect, done.stderr.decode("utf-8", "replace")[-1500:])
        return done.returncode, output

    def read(self, daemon, data, *words):
        output = self.run_code(READ, daemon, data, *words)[1]
        return json.loads(next(line for line in output.splitlines() if line.startswith("DATA "))[5:])

    def profile(self, commit):
        """(code of that time, a fresh copy of the profile it wrote, what it held, a key it gave)."""
        if commit not in self.made:
            code = self.root / f"code-{commit}"
            with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", commit, "daemon"))) as archive:
                archive.extractall(code)
            # Absolute paths are kept in the database, so each profile stays at one place.
            data = self.root / f"data-{commit}"
            output = self.run_code(FILL, code / "daemon", data)[1]
            token = next(line for line in output.splitlines() if line.startswith("TOKEN "))[6:]
            before = self.read(code / "daemon", data)
            shutil.copytree(data, self.root / f"kept-{commit}")
            self.made[commit] = code / "daemon", data, before, token
        code, data, before, token = self.made[commit]
        shutil.rmtree(data)
        shutil.copytree(self.root / f"kept-{commit}", data)
        return code, data, before, token

    def same(self, before, after):
        self.assertEqual((after["integrity"], after["links"]), ("ok", 0))
        self.assertEqual(after["settings"], before["settings"])
        self.assertEqual(after["pictures"], before["pictures"])
        self.assertEqual((before["found"], after["found"]), (39, 39))   # the hidden one stays out
        for name, rows in before["tables"].items():
            kept = [{key: value for key, value in row.items() if key in (rows[0] if rows else ()) and key not in SKIPPED}
                    for row in after["tables"][name]]
            wanted = [{key: value for key, value in row.items() if key not in SKIPPED} for row in rows]
            if name == "settings":
                kept = [row for row in kept if row in wanted]
            self.assertEqual(kept, wanted, name)

    def test_every_earlier_version_keeps_every_row_picture_key_and_setting(self):
        self.every_row_is_kept(list(VERSIONS.items())[::2])

    def test_every_other_earlier_version_keeps_them_too(self):
        self.every_row_is_kept(list(VERSIONS.items())[1::2])

    def every_row_is_kept(self, versions):
        for commit, (version, sealed) in versions:
            with self.subTest(commit=commit, version=version, sealed=sealed):
                _, data, before, token = self.profile(commit)
                self.assertEqual(before["version"], version)
                self.assertEqual((data / "omnimind.db").read_bytes()[:6] != b"SQLite", sealed)
                after = self.read(CURRENT, data, token)
                self.assertEqual(after["grant"], "Reader agent")
                self.assertEqual([grant["revoked_at"] is not None for grant in after["tables"]["agent_grants"]], [False, True])
                self.same(before, after)
                self.assertNotEqual((data / "omnimind.db").read_bytes()[:6], b"SQLite")
                self.assertEqual(self.read(CURRENT, data)["tables"], after["tables"])   # and nothing at the next start

    def test_a_power_cut_at_any_moment_loses_nothing(self):
        self.power_cuts("03dd815")

    def test_a_power_cut_at_any_moment_loses_nothing_from_a_later_version(self):
        self.power_cuts("c461ea5")

    def power_cuts(self, *commits):
        for commit in commits:
            _, data, before, token = self.profile(commit)
            total = 1000 - int(self.run_code(CUT, CURRENT, data, 1000)[1].split()[-1])
            self.assertGreater(total, 100)
            for moment in range(3, total, max(1, total // 14)):
                with self.subTest(commit=commit, moment=moment):
                    _, data, before, token = self.profile(commit)
                    self.run_code(CUT, CURRENT, data, moment, expect=9)
                    after = self.read(CURRENT, data, token)
                    self.assertEqual(after["grant"], "Reader agent")
                    self.same(before, after)

    def test_an_upgrade_that_fails_leaves_the_memory_to_the_version_that_wrote_it(self):
        for commit in ("e591158", "49c53ce"):
            code, data, before, token = self.profile(commit)
            self.assertEqual(self.run_code(BROKEN, CURRENT, data, expect=None)[0], 1)
            self.assertEqual(self.read(code, data), before)
            self.same(before, self.read(CURRENT, data, token))

    def test_an_older_version_refuses_a_newer_memory_and_changes_nothing(self):
        newer = self.root / "newer"
        newer.mkdir()
        (newer / "omnimind.db").touch()      # the name these versions look for
        self.run_code(FILL, CURRENT, newer)
        self.run_code("import sys; sys.path.insert(0, sys.argv[1]); import vault\n"
                      "c = vault.connect(isolation_level=None); c.execute('PRAGMA user_version=99'); c.close()", CURRENT, newer)
        files = lambda: {path.relative_to(newer): hashlib.sha256(path.read_bytes()).hexdigest()
                         for path in newer.rglob("*") if path.is_file() and path.suffix != ".log"
                         and not path.name.endswith(("-shm", "-wal"))}
        kept = files()
        for commit in ("c300957", "e591158", "49c53ce", None):   # the first one knows nothing of encryption
            with self.subTest(commit=commit):
                code = self.profile(commit)[0] if commit else CURRENT
                self.assertEqual(self.run_code(READ, code, newer, expect=None)[0], 1)
                self.assertEqual(files(), kept)


if __name__ == "__main__":
    unittest.main()
