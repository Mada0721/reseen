"""The open file: what leaves, what returns, and what never does."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import open_reader

SETUP = r'''
import json, os, sys, time
from pathlib import Path
sys.path[:0] = [r"%s", r"%s"]
from config import config
from db import db
import agent_grants, memory_changes, memory_objects, open_memory, projects
now = int(time.time())
def rows(sql, *values):
    with db.conn() as c:
        return [dict(r) for r in c.execute(sql, values)]
def state():
    return {"captures": rows("SELECT timestamp,created_at,source,app_name,window_title,url,ocr_text,tags FROM captures ORDER BY timestamp"),
            "memories": [{"title": m["title"], "body": m["body"], "version": m["version"], "status": m["status"],
                          "created_at": m["created_at"], "quotes": sorted(s["quote"] or "" for s in m["sources"])}
                         for m in memory_objects.list_memories(include_retracted=True)],
            "projects": [(p["name"], len(rows("SELECT 1 FROM project_captures WHERE project_id=?", p["id"]))) for p in projects.list_projects()],
            "grants": rows("SELECT count(*) AS n FROM agent_grants")[0]["n"], "links": len(rows("PRAGMA foreign_key_check")),
            "found": sorted(r["id"] for r in db.search_fts('"zanzibar"', limit=100))}
def attempt(work):
    try: return work()
    except Exception as exc: return type(exc).__name__
def tell(value): print("SAID " + json.dumps(value), flush=True)
''' % (ROOT, ROOT / "daemon")
FILL = r'''
def add(i, title, text, **more):
    return db.insert_capture({"timestamp": now - i * 60, "app_name": "Reader", "window_title": title, "url": f"https://example.org/{i}",
        "image_hash": f"h{i}", "ocr_text": text, "tags": ["trip"], "source": "browser", "source_metadata": json.dumps({"domain": "example.org"})} | more)
a = add(1, "Évasion à Zürich", "zanzibar L'été, le bateau part à 9 h. Réservé.")
b = add(2, "旅行の計画", "zanzibar 船は九時に出発します")
c_ = add(3, "رحلة", "zanzibar السفينة تغادر 🚢 e\u0301")
hidden = add(4, "Hiddenquokka", "hiddenquokka zanzibar")
gone = add(5, "Gonequokka", "gonequokka zanzibar")
late = add(6, "Neighbour", "neighbourquokka zanzibar")
def remember(title, ids, quotes=None):
    made = memory_objects.propose_memory("decision", title, "Prendre le bateau, 船", ids, source_quotes=quotes)
    return memory_objects.review_proposal(made["id"], True)
remember("Bateau à 9 h", [a, b], {a: "le bateau part à 9 h"})
remember("Outside claim", [a, late])
with db.conn() as c:
    c.execute("INSERT INTO settings(key,value) VALUES('secretquokka','1')")
    c.execute("UPDATE captures SET is_private=1 WHERE id=?", (hidden,))
corrected = memory_changes.propose_change(1, 1, "correct", "Bateau à 9 h", "Prendre le bateau à quai, 船", "précision", "agent")
memory_changes.review_change(corrected["id"], True)
trip = projects.create_project("Voyage 船")["id"]
projects.add_captures(trip, [a, b, c_])
agent_grants.create_grant("Agentquokka", ["context.read"], project_ids=[trip])
memory_objects.propose_memory("decision", "Waitingquokka", "Not approved", [a])
db.delete_capture(gone)
'''


@unittest.skipUnless(os.name == "nt", "Windows only")
class OpenMemory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.file, cls.trip = cls.root / "all.jsonl", cls.root / "trip.jsonl"
        cls.before = cls.run_code(cls, "source", FILL + r'''
open_memory.write(sys.argv[1]); open_memory.write(sys.argv[2], trip); tell(state())''', cls.file, cls.trip)

    def run_code(self, name, code, *words):
        done = subprocess.run([sys.executable, "-c", SETUP + code, *map(str, words)], capture_output=True, cwd=self.root, timeout=120,
                              env={**os.environ, "RESEEN_DATA": str(self.root / name), "PYTHONIOENCODING": "utf-8"},
                              creationflags=subprocess.CREATE_NO_WINDOW)
        assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-3000:]
        return json.loads([x for x in done.stdout.decode("utf-8").splitlines() if x.startswith("SAID ")][-1][5:])

    def of(self, records, kind):
        return [record for record in records if record["record"] == kind]

    def test_a_reader_written_from_the_page_alone_finds_everything_permitted_and_nothing_else(self):
        self.assertNotIn("daemon", (ROOT / "tests" / "open_reader.py").read_text(encoding="utf-8"))
        records = open_reader.read(self.file)
        self.assertEqual([r["title"] for r in self.of(records, "observation")], ["Évasion à Zürich", "旅行の計画", "رحلة", "Neighbour"])
        self.assertEqual(self.of(records, "observation")[2]["text"], "zanzibar السفينة تغادر 🚢 e\u0301")
        self.assertEqual({r["title"] for r in self.of(records, "claim")}, {"Bateau à 9 h", "Outside claim"})
        self.assertIn({"record": "deletion", "of": "observation", "from": 5, "to": 5}, records)
        self.assertIn("Prendre le bateau, 船", [r["body"] for r in self.of(records, "revision")])
        self.assertIn("le bateau part à 9 h", [r["quote"] for r in self.of(records, "evidence")])
        content = self.file.read_text(encoding="utf-8").lower()
        for word in ("hiddenquokka", "gonequokka", "agentquokka", "waitingquokka", "secretquokka", "oma_"):
            self.assertNotIn(word, content)

    def test_everything_survives_the_other_program_except_permissions(self):
        again = self.root / "again.jsonl"
        subprocess.run([sys.executable, "-I", str(ROOT / "tests" / "open_reader.py"), str(self.file), str(again)], check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertNotEqual(self.file.read_bytes(), again.read_bytes())
        looked, first, second, after = self.run_code("other", r'''
looked = open_memory.bring_in(sys.argv[1], dry=True)
assert not rows("SELECT 1 FROM captures")
tell([looked, open_memory.bring_in(sys.argv[1]), open_memory.bring_in(sys.argv[1]), state()])''', again)
        self.assertEqual(looked, first)
        self.assertEqual((first["observations"], first["claims"], first["projects"]), (4, 2, 1))
        self.assertEqual((second["observations"], second["claims"], second["projects"], second["already_here"]), (0, 0, 0, 6))
        visible = [row for row in self.before["captures"] if row["window_title"] != "Hiddenquokka"]
        self.assertEqual(after["captures"], visible)
        order = lambda memories: sorted(memories, key=lambda m: m["title"])
        self.assertEqual(order(after["memories"]), order(self.before["memories"]))
        self.assertEqual({m["version"] for m in after["memories"]}, {1, 2})
        self.assertEqual((after["projects"], after["grants"], after["links"], len(after["found"])), ([["Voyage 船", 3]], 0, 0, 4))

    def test_identity_is_kept_over_two_roads(self):
        third = self.root / "third.jsonl"
        self.run_code("middle", "open_memory.bring_in(sys.argv[1]); open_memory.write(sys.argv[2]); tell(1)", self.file, third)
        first, last = open_reader.read(self.file), open_reader.read(third)
        source = first[0]["origin"]
        self.assertNotEqual(last[0]["origin"], source)
        self.assertEqual([r["imported"] for r in self.of(last, "observation")],
                         [{"origin": source, "id": r["id"]} for r in self.of(first, "observation")])
        there, home = self.run_code("both", "tell([open_memory.bring_in(sys.argv[1]), open_memory.bring_in(sys.argv[2])])", self.file, third)
        self.assertEqual((there["observations"], home["observations"], home["already_here"]), (4, 0, 6))

    def test_nothing_deleted_comes_back(self):
        source = [r for r in open_reader.read(self.file)]
        forged = self.root / "forged.jsonl"     # an old copy, or a hostile one, that still holds the deleted capture
        ghost = {**self.of(source, "observation")[0], "id": 5, "title": "Gonequokka"}
        at = source.index(self.of(source, "observation")[0])
        open_reader.write(forged, [r for r in source[:at] if r["record"] != "deletion"] + [ghost] + source[at:])
        said = self.run_code("source", "tell([open_memory.bring_in(sys.argv[1]), rows('SELECT window_title FROM captures')])", forged)
        self.assertEqual((said[0]["observations"], said[0]["deleted_here"]), (0, 1))
        self.assertNotIn("Gonequokka", str(said[1]))
        # Deleted where it was imported; and said deleted by a newer file before an older one arrives.
        said = self.run_code("deletes", r'''
open_memory.bring_in(sys.argv[1])
db.delete_capture(rows("SELECT id FROM captures WHERE window_title='Neighbour'")[0]["id"])
tell([open_memory.bring_in(sys.argv[1]), open_memory.bring_in(sys.argv[2]), [r["window_title"] for r in rows("SELECT window_title FROM captures")]])''',
                             self.file, forged)
        self.assertEqual([(s["observations"], s["claims"]) for s in said[:2]], [(0, 0), (0, 0)])
        self.assertEqual((said[1]["deleted_here"] >= 2, "Neighbour" in said[2], "Gonequokka" in said[2]), (True, False, False))

    def test_another_version_or_a_damaged_file_changes_nothing(self):
        records = open_reader.read(self.file)
        def altered(change):
            copy = json.loads(json.dumps(records))
            return change(copy) or copy
        def put(record, **fields):
            record.update(fields)
        cases = {
            "newer": altered(lambda r: put(r[0], version=2, colour="blue")),
            "field": altered(lambda r: put(self.of(r, "observation")[-1], colour="blue")),
            "record": altered(lambda r: r[-2].update(record="dream")),
            "link": altered(lambda r: put(self.of(r, "evidence")[-1], observation=999)),
            "type": altered(lambda r: put(self.of(r, "observation")[-1], id=True)),
            "twice": altered(lambda r: r[:-1] + [self.of(r, "observation")[0], r[-1]]),
        }
        paths = []
        for name, content in cases.items():
            paths.append(self.root / f"bad-{name}.jsonl")
            open_reader.write(paths[-1], content)
        whole = self.file.read_bytes()
        for name, content in (("cut", whole[:-40]), ("short", whole[:whole[:-1].rindex(b"\n") + 1]),
                              ("changed", whole.replace(b"Neighbour", b"Neighbous")), ("more", whole + b"{}\n"), ("other", b"PK\x03\x04\n"), ("empty", b"")):
            paths.append(self.root / f"bad-{name}.jsonl")
            paths[-1].write_bytes(content)
        said, after = self.run_code("bad", "tell([[attempt(lambda: open_memory.bring_in(p)) for p in sys.argv[1:]], state()])", *paths)
        self.assertEqual(said, ["Newer"] + ["Damaged"] * (len(paths) - 1))
        self.assertEqual((after["captures"], after["memories"], after["projects"]), ([], [], []))
        self.assertEqual(paths[0].read_bytes()[:1], b"{")      # the file itself stays too

    def test_one_project_takes_nothing_of_its_neighbours(self):
        records = open_reader.read(self.trip)
        self.assertEqual((records[0]["scope"], len(self.of(records, "observation")), self.of(records, "deletion")), ("project", 3, []))
        self.assertEqual([r["title"] for r in self.of(records, "claim")], ["Bateau à 9 h"])
        content = self.trip.read_text(encoding="utf-8")
        for word in ("neighbourquokka", "Outside claim", "Hiddenquokka", ".webp", "file_path"):
            self.assertNotIn(word, content)

    def test_an_import_never_widens_an_access_nor_passes_an_exclusion(self):
        said = self.run_code("reader", r'''
mine = projects.create_project("Voyage 船")["id"]
key = agent_grants.create_grant("Local", ["context.read"], project_ids=[mine])
config.update({"blacklisted_urls": ["example.org/2"]})
done = open_memory.bring_in(sys.argv[1])
import agent_data
tell([done, agent_data.recent_captures(agent_grants.find_grant(key["token"]), 24)["captures"], state()["projects"]])''', self.trip)
        self.assertEqual((said[0]["excluded"], said[0]["observations"], said[0]["claims"], said[0]["claims_left_out"]), (1, 2, 0, 1))
        self.assertEqual(said[1], [])
        self.assertEqual(sorted(map(tuple, said[2])), [("Voyage 船", 0), ("Voyage 船 (2)", 2)])

    def test_secrets_and_places_on_the_disk_stay(self):
        secret = "ghp_" + "a1B2" * 9
        out = self.root / "secret.jsonl"
        self.run_code("secret", r'''
key = sys.argv[2]
db.insert_capture({"timestamp": now, "app_name": "FileSystem", "window_title": "Plan.pdf", "source": "file", "image_hash": "f", "ocr_text": "token " + key,
    "url": "https://example.org/?token=" + key, "source_metadata": json.dumps({"file_path": "C:/Users/someone/Plan.pdf", "file_type": "pdf", "note": key})})
open_memory.write(sys.argv[1]); tell(1)''', out, secret)
        content = out.read_text(encoding="utf-8")
        self.assertNotIn(secret, content)
        self.assertNotIn("someone", content)
        self.assertEqual(self.of(open_reader.read(out), "observation")[0]["metadata"]["file_type"], "pdf")

    def test_what_is_deleted_while_the_file_is_written_is_not_in_it(self):
        out = self.root / "moving.jsonl"
        said = self.run_code("moving", FILL + r'''
real, cleaned = open_memory.redact_text, []
def slow(text):
    cleaned.append(text)
    if "neighbourquokka" in text and late: db.delete_capture(late); globals().update(late=0)
    return real(text)
open_memory.redact_text = slow
made = open_memory.write(sys.argv[1])
tell([made["observations"], sum("L'été" in text for text in cleaned)])''', out)
        self.assertEqual(said, [3, 1])                              # what was clean is not cleaned again
        records = open_reader.read(out)
        self.assertNotIn("neighbourquokka", out.read_text(encoding="utf-8"))
        self.assertEqual([r["title"] for r in self.of(records, "claim")], ["Bateau à 9 h"])
        self.assertEqual(self.of(records, "evidence")[0]["quote"], "le bateau part à 9 h")
        self.assertIn({"record": "deletion", "of": "observation", "from": 5, "to": 6}, records)
        self.assertEqual(list(self.root.glob("*.part")), [])

    def test_where_it_may_be_written(self):
        said = self.run_code("places", r'''
from config import DATA_DIR
here = Path(sys.argv[1])
(here / "kept.jsonl").write_text("mine")
tell([attempt(lambda: open_memory.write(p)) for p in (DATA_DIR / "a.jsonl", here / "a.txt", "a.jsonl", here / "none" / "a.jsonl", here / "kept.jsonl")])''', self.root)
        self.assertEqual(said, ["ValueError"] * 4 + ["FileExistsError"])
        self.assertEqual((self.root / "kept.jsonl").read_text(), "mine")
        self.assertEqual(list(self.root.glob("*.part")), [])


if __name__ == "__main__":
    unittest.main()
