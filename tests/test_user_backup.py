"""The person's backup: written by one profile, returned to another, through the real service code."""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP = r'''
import json, os, sys, time
from pathlib import Path
sys.path[:0] = [r"%s", r"%s"]
import vault
password = os.environ.get("TEST_PASSWORD")
if password: vault.use_password(password)
from config import config, CAPTURES_DIR, DATA_DIR, DB_PATH, CONFIG_PATH
import user_backup
from db import db
import agent_grants, memory_objects, projects
now = int(time.time())
def state():
    with db.conn() as c:
        rows = [dict(r) for r in c.execute("SELECT id,timestamp,window_title,image_path,ocr_text FROM captures ORDER BY id")]
        out = {"links": len(c.execute("PRAGMA foreign_key_check").fetchall()), "integrity": c.execute("PRAGMA integrity_check").fetchone()[0],
               "version": c.execute("PRAGMA user_version").fetchone()[0], "grants": c.execute("SELECT count(*) FROM agent_grants").fetchone()[0]}
    out["titles"] = [r["window_title"] for r in rows]
    out["pictures"] = [vault.read_picture(r["image_path"]).decode() if r["image_path"] else "" for r in rows]
    out["inside"] = all(Path(r["image_path"]).parent == CAPTURES_DIR for r in rows if r["image_path"])
    out["found"] = len(db.search_fts('"zanzibar"', limit=100))
    out["memories"] = [m["title"] for m in memory_objects.list_memories()]
    out["projects"] = [p["name"] for p in projects.list_projects()]
    out["copied"] = len(db.search_clipboard_fts('zanzibar'))
    out["settings"] = config.all()
    out["outcome"] = user_backup.outcome
    out["files"] = sorted(p.name for p in CAPTURES_DIR.iterdir())
    out["staging"] = user_backup.STAGING.exists()
    return out
def tell(value): print("SAID " + json.dumps(value), flush=True)
''' % (ROOT, ROOT / "daemon")
FILL = r'''
def add(i, **more):
    path = CAPTURES_DIR / f"{i}.webp"
    vault.write_picture(path, b"picture %d" % i)
    return db.insert_capture({"timestamp": now - i * 60, "app_name": "Reader", "window_title": f"Page {i}", "url": f"https://example.org/{i}",
        "image_path": str(path), "thumbnail_path": str(path), "image_hash": f"h{i}", "ocr_text": f"zanzibar {i}", "embedding": [1.0, .5]} | more)
ids = [add(i) for i in range(30)]
add(99, timestamp=now - 20 * 86400)
db.insert_clipboard({"content": "zanzibar copied", "app_name": "Reader"})
memory_objects.review_proposal(memory_objects.propose_memory("decision", "Boat", "Take the boat", ids[:2])["id"], True)
projects.add_captures(projects.create_project("Trip")["id"], ids[:3])
agent_grants.create_grant("Agent", ["context.read"])
config.update({"blacklisted_apps": ["Diary"], "retention_days": 25, "capture_enabled": True, "private_mode": False})
gone = add(50, window_title="Gonequokka", ocr_text="gonequokka")
db.delete_capture(gone)
'''


@unittest.skipUnless(os.name == "nt", "Windows only")
class UserBackup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.file = cls.root / "kept.reseen"
        cls.before, cls.key, cls.made = cls.run_code(cls, "source", FILL + r'''
made = user_backup.create(sys.argv[1])
tell([state(), vault.recovery_code(), made])
''', cls.file)

    def run_code(self, name, code, *words, password="", expect=0):
        done = subprocess.run([sys.executable, "-c", SETUP + code, *map(str, words)], capture_output=True, cwd=self.root, timeout=120,
                              env={**os.environ, "RESEEN_DATA": str(self.root / name), "PYTHONIOENCODING": "utf-8", "TEST_PASSWORD": password},
                              creationflags=subprocess.CREATE_NO_WINDOW)
        assert done.returncode == expect, done.stderr.decode("utf-8", "replace")[-2000:]
        said = [line for line in done.stdout.decode("utf-8", "replace").splitlines() if line.startswith("SAID ")]
        return json.loads(said[-1][5:]) if said else None

    def test_everything_returns_to_another_profile_except_permissions(self):
        found = self.run_code("other", "tell([user_backup.prepare(sys.argv[1], sys.argv[2]), state()])", self.file, self.key)
        self.assertEqual((found[0]["counts"]["captures"], found[0]["pictures"], found[0]["expired"]), (31, 31, 0))
        self.assertEqual(found[1]["titles"], [])                    # nothing moves before the next start
        after = self.run_code("other", "tell(state())")
        for name in ("titles", "pictures", "found", "memories", "projects", "copied", "version", "files"):
            self.assertEqual(after[name], self.before[name], name)
        self.assertEqual((after["integrity"], after["links"], after["outcome"], after["staging"]), ("ok", 0, "restored", False))
        self.assertTrue(after["inside"])
        self.assertEqual((self.before["grants"], after["grants"]), (1, 0))
        self.assertEqual(after["settings"]["retention_days"], 25)
        self.assertFalse(after["settings"]["capture_enabled"])      # decided on each computer
        self.assertEqual(after["settings"]["blacklisted_apps"], ["KeePass", "Bitwarden", "1Password", "LastPass", "mstsc",
                                                                 "CredentialUIBroker", "Diary"])
        self.assertIsNone(self.run_code("other", "tell(state())")["outcome"])

    def test_the_file_shows_nothing_without_its_key(self):
        content = self.file.read_bytes().lower()
        for word in (b"zanzibar", b"example.org", b"page 1", b"diary", b"picture 1", b"boat", self.key.lower().encode()):
            self.assertNotIn(word, content)
        said = self.run_code("source", r'''
import zipfile
from contextlib import closing
with zipfile.ZipFile(sys.argv[1]) as archive:
    key, manifest = user_backup.unlock(archive, sys.argv[2])
    Path("open.db").write_bytes(archive.read("memory.db"))
with closing(vault.connect("open.db", key=key)) as c:
    names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    every = " ".join(repr(tuple(r)) for n in names for r in c.execute(f'SELECT * FROM "{n}"')).lower()
    tell([c.execute("PRAGMA freelist_count").fetchone()[0], "gonequokka" in every, "zanzibar" in every,
          [c.execute(f"SELECT count(*) FROM {n}").fetchone()[0] for n in user_backup.PERMISSIONS], key == vault.master()])
''', self.file, self.key)
        self.assertEqual(said, [0, False, True, [0, 0, 0], False])

    def test_a_damaged_file_is_refused_and_touches_nothing(self):
        whole = self.file.read_bytes()
        said = self.run_code("damaged", r'''
import random
whole, broken = Path(sys.argv[1]).read_bytes(), Path("broken.reseen")
kept = lambda: sorted((str(p.relative_to(DATA_DIR)), p.stat().st_size) for p in DATA_DIR.rglob("*") if p.is_file() and p.suffix not in (".log",))
before, answers, accepted = kept(), {}, 0
random.seed(4)
def attempt(content):
    global accepted
    broken.write_bytes(content)
    try:
        user_backup.prepare(broken, sys.argv[2])
        accepted += 1                          # a byte that means nothing, such as a date of the ZIP
        assert (user_backup.STAGING / "memory.db").exists()
        user_backup.forget_prepared()
    except Exception as exc:
        answers[type(exc).__name__] = answers.get(type(exc).__name__, 0) + 1
    assert kept() == before, "something was left"
for size in (0, 10, 1000, len(whole) // 2, len(whole) - 1):
    attempt(whole[:size])
for at in random.sample(range(len(whole)), 120):
    attempt(whole[:at] + bytes([whole[at] ^ 0x41]) + whole[at + 1:])
tell([answers, accepted, state()["titles"]])
''', self.file, self.key)
        self.assertLessEqual(set(said[0]), {"Damaged", "WrongKey"}, said)
        self.assertLess(said[1], 15)
        self.assertEqual(said[2], [])
        self.assertEqual(self.file.read_bytes(), whole)

    def test_a_part_replaced_by_one_of_another_backup_is_refused(self):
        second = self.root / "second.reseen"
        self.run_code("source", "user_backup.create(sys.argv[1])", second)
        mixed = self.root / "mixed.reseen"
        with zipfile.ZipFile(self.file) as one, zipfile.ZipFile(second) as two, zipfile.ZipFile(mixed, "w") as out:
            for name in one.namelist():
                out.writestr(name, (two if name == "pictures/3" else one).read(name))
        said = self.run_code("damaged", r'''
try: user_backup.prepare(sys.argv[1], sys.argv[2])
except user_backup.Damaged: tell("damaged")''', mixed, self.key)
        self.assertEqual(said, "damaged")

    def test_a_stop_at_any_moment_of_the_return_is_taken_up(self):
        self.run_code("cut", "user_backup.prepare(sys.argv[1], sys.argv[2])", self.file, self.key)
        cut = r'''
import vault
left, real = [int(sys.argv[1])], os.replace
def replace(a, b):
    left[0] -= 1
    if left[0] < 0: os._exit(9)
    return real(a, b)
os.replace = replace
'''
        stopped = 0
        for moment in (0, 1, 10, 19, 1, 1):   # among the pictures, before the settings, before the database
            code = SETUP.replace("import user_backup", cut + "import user_backup", 1)
            done = subprocess.run([sys.executable, "-c", code + "tell(1)", str(moment)], capture_output=True, cwd=self.root, timeout=60,
                                  env={**os.environ, "RESEEN_DATA": str(self.root / "cut")}, creationflags=subprocess.CREATE_NO_WINDOW)
            stopped += done.returncode == 9
        self.assertEqual(stopped, 6)
        after = self.run_code("cut", "tell(state())")
        self.assertEqual((after["titles"], after["pictures"], after["staging"]), (self.before["titles"], self.before["pictures"], False))

    def test_an_incomplete_preparation_is_forgotten_at_the_start(self):
        said = self.run_code("half", r'''
user_backup.prepare(sys.argv[1], sys.argv[2]); (user_backup.STAGING / "ready").unlink()''', self.file, self.key)
        after = self.run_code("half", "tell(state())")
        self.assertEqual((after["titles"], after["staging"], after["outcome"]), ([], False, None))

    def test_a_memory_that_exists_is_never_replaced(self):
        said = self.run_code("source", r'''
try: user_backup.prepare(sys.argv[1], sys.argv[2])
except user_backup.NotEmpty: tell(state()["titles"])''', self.file, self.key)
        self.assertEqual(said, self.before["titles"])
        # Something seen between the preparation and the start matters more than the backup.
        self.run_code("late", r'''user_backup.prepare(sys.argv[1], sys.argv[2]); db.insert_capture({"window_title": "New", "image_hash": "n"})''',
                      self.file, self.key)
        after = self.run_code("late", "tell(state())")
        self.assertEqual((after["titles"], after["outcome"], after["staging"]), (["New"], "not-empty", False))

    def test_what_expired_or_was_deleted_here_does_not_return(self):
        said = self.run_code("strict", FILL.split("ids = ")[0] + r'''
import types
db.insert_capture({"window_title": "Watched", "source": "file", "image_hash": "w1", "ocr_text": "zanzibar file"})
config.update({"retention_days": 7, "auto_purge": True})
add(1, timestamp=now - 10 * 86400); add(2)
user_backup.create(sys.argv[1])
with db.conn() as c: c.execute("DELETE FROM captures")
with db.conn() as c: c.execute("INSERT INTO settings(key,value) VALUES('ignored-file:w1','1')")
tell(user_backup.prepare(sys.argv[1], vault.recovery_code()))
''', self.root / "strict.reseen")
        self.assertEqual(said["expired"], 1)
        after = self.run_code("strict", "tell(state())")
        self.assertEqual((after["titles"], after["pictures"], after["found"]), (["Page 2"], ["picture 2"], 1))

    def test_a_password_opens_it_too_and_is_asked_before(self):
        self.run_code("locked", FILL + "vault.set_password('a long password')")
        target = self.root / "locked.reseen"
        said = self.run_code("locked", r'''
vault.finish_renewal(pause=0)
out = []
for given in ("", "wrong password", "a long password"):
    try: out.append(user_backup.create(sys.argv[1], given)["opens_with"])
    except vault.NeedsPassword: out.append("asked")
tell(out)''', target, password="a long password")
        self.assertEqual(said, ["asked", "asked", ["password", "recovery"]])
        said = self.run_code("unlocked", r'''
out = []
for given in ("", "wrong password", "a long password"):
    try: out.append(user_backup.prepare(sys.argv[1], password=given)["counts"]["captures"])
    except user_backup.WrongKey: out.append("refused")
tell(out)''', target)
        self.assertEqual(said, ["refused", "refused", 31])
        self.assertEqual(self.run_code("unlocked", "tell(state())")["titles"], self.before["titles"])

    def test_what_is_deleted_during_the_copy_is_not_in_it(self):
        said = self.run_code("racing", FILL + r'''
real, done = user_backup._add, []
def add_and_delete(*words):
    if not done: done.append(1); db.delete_capture(ids[5])
    return real(*words)
user_backup._add = add_and_delete
tell([user_backup.create(sys.argv[1])["counts"]["captures"], sorted(p.name for p in Path(sys.argv[1]).parent.glob("racing.reseen*"))])
''', self.root / "racing.reseen")
        self.assertEqual(said, [30, ["racing.reseen"]])

    def test_the_place_is_chosen_with_care(self):
        said = self.run_code("source", r'''
out = []
for path, replace in ((str(DATA_DIR / "a.reseen"), False), ("a.reseen", False), (str(Path.cwd() / "a.txt"), False),
                      (str(Path.cwd() / "none" / "a.reseen"), False), (sys.argv[1], False), (sys.argv[1], True)):
    try: user_backup.place(path, replace); out.append("ok")
    except FileExistsError: out.append("exists")
    except ValueError: out.append("refused")
tell(out)''', self.file)
        self.assertEqual(said, ["refused"] * 4 + ["exists", "ok"])

    def test_the_address_of_the_application(self):
        said = self.run_code("api", FILL + r'''
from fastapi.testclient import TestClient
import config as settings_file, programs
settings_file.use_api_token("k" * 48)
from api.main import app
async def yes(*_): return True
programs.allowed = yes
client = TestClient(app, client=("127.0.0.1", 5000))
mine, target = {"Authorization": "Bearer " + "k" * 48}, sys.argv[1]
agent = {"Authorization": "Bearer " + agent_grants.create_grant("A", ["context.read", "memory.read"])["token"]}
extension = {"Authorization": "Bearer " + settings_file.get_ingest_token()}
def wait():
    while (now := client.get("/api/backup", headers=mine).json())["state"] in ("saving", "restoring"): time.sleep(.05)
    return now
out = {"refused": [client.request(m, p, headers=h, json={"path": target}).status_code for h in (agent, extension, {})
                   for m, p in (("GET", "/api/backup"), ("POST", "/api/backup"), ("POST", "/api/backup/restore"), ("DELETE", "/api/backup/restore"))]}
out["place"] = client.post("/api/backup", headers=mine, json={"path": str(DATA_DIR / "x.reseen")}).json()
out["begun"] = client.post("/api/backup", headers=mine, json={"path": target}).status_code
out["saved"] = wait()
out["exists"] = client.post("/api/backup", headers=mine, json={"path": target}).json()
out["not-empty"] = client.post("/api/backup/restore", headers=mine, json={"path": target, "recovery_key": vault.recovery_code()}).json()
client.delete("/api/settings/purge", headers=mine)
out["wrong"] = [client.post("/api/backup/restore", headers=mine, json={"path": target, "recovery_key": k}).json() for k in ("", "AAAA-BBBB")]
Path("junk.reseen").write_bytes(b"junk")
out["damaged"] = client.post("/api/backup/restore", headers=mine, json={"path": str(Path("junk.reseen").resolve()), "recovery_key": vault.recovery_code()}).json()
out["restoring"] = client.post("/api/backup/restore", headers=mine, json={"path": target, "recovery_key": vault.recovery_code()}).status_code
out["ready"] = wait()
from privacy import privacy_engine
out["paused"] = [privacy_engine.private_mode, config.get("private_mode")]
tell(out)''', self.root / "api.reseen")
        self.assertTrue(set(said["refused"]) <= {401, 403}, said["refused"])
        self.assertEqual([said[name]["detail"] for name in ("place", "exists", "not-empty", "damaged")],
                         ["place", "exists", "not-empty", "damaged"])
        self.assertEqual([answer["detail"] for answer in said["wrong"]], ["wrong-key"] * 2)
        self.assertEqual((said["begun"], said["restoring"], said["saved"]["state"], said["ready"]["state"]), (202, 202, "saved", "ready"))
        self.assertEqual(said["saved"]["result"]["opens_with"], ["recovery"])
        self.assertEqual(said["paused"], [True, False])
        after = self.run_code("api", "tell(state())")
        self.assertEqual((after["titles"], after["outcome"]), (self.before["titles"], "restored"))


if __name__ == "__main__":
    unittest.main()
