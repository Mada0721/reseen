"""The last session after a day away: its times, its sources, the note of the person, and what it can reopen."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "daemon"), str(ROOT)]

import _isolated
import open_tabs
import original_files
import resume
from config import config
from db import BACKGROUND, db

NOW = int(datetime(2026, 12, 11, 9, 0).timestamp())
YESTERDAY = NOW - 86400


class Memory(unittest.TestCase):
    def setUp(self):
        self.assertTrue(Path(db.path).resolve().is_relative_to(ROOT / "tests"))
        db.purge_all()
        self.count = 0

    def see(self, when, app, title, url="", **extra):
        self.count += 1
        return db.insert_capture({"timestamp": when, "app_name": app, "window_title": title, "url": url, "ocr_text": title,
                                  "image_hash": f"r{self.count}", "source": "screen", **extra})

    def hide(self, capture):
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (capture,))


class Session(Memory):
    def save(self, source, version=0, **written):
        return resume.save_resume_note(source, version, written.get("goal", ""), written.get("state", "in_progress"),
                                       written.get("blocker", ""), written.get("next", ""), NOW)

    def test_the_last_session_with_its_times_even_across_midnight(self):
        night = int(datetime(2026, 12, 10, 23, 50).timestamp())
        self.see(night - 7200, "code", "earlier"), self.see(night - 7100, "code", "earlier")
        ids = [self.see(night + at * 600, "code", f"file {at}") for at in range(4)]
        card = resume.build_resume_card(NOW)
        self.assertEqual((card["start_ts"], card["end_ts"], card["capture_count"]), (night, night + 1800, 4))
        self.assertEqual([source["id"] for source in card["sources"]], ids[:0:-1])

    def test_a_moment_alone_does_not_hide_the_session_before(self):
        self.see(NOW - 60, "code", "alone")
        self.assertEqual(resume.build_resume_card(NOW)["capture_count"], 1)
        self.see(YESTERDAY, "code", "work"), self.see(YESTERDAY + 5, "code", "work")
        self.assertEqual(resume.build_resume_card(NOW)["end_ts"], YESTERDAY + 5)

    def test_files_read_by_themselves_are_no_session(self):
        seen = self.see(YESTERDAY, "code", "work")
        for at in (0, 5):
            self.see(NOW - 60 + at, "FileSystem", "report.pdf", source="file")
            self.see(NOW - 60 + at, "chrome", "background", source_metadata=BACKGROUND)
        self.assertEqual([source["id"] for source in resume.build_resume_card(NOW)["sources"]], [seen])

    def test_nothing_private_or_excluded(self):
        self.see(YESTERDAY, "code", "visible"), self.see(YESTERDAY + 5, "code", "visible")
        hidden = self.see(YESTERDAY + 10, "code", "zephyrine")
        self.save(hidden, next="zephyrine")
        self.hide(hidden)
        self.see(YESTERDAY + 20, "chrome", "tourmaline", "https://bank.test/x")
        before = config.get("blacklisted_urls")
        config.update({"blacklisted_urls": ["bank.test"]})
        self.addCleanup(config.update, {"blacklisted_urls": before})
        card = resume.build_resume_card(NOW)
        self.assertEqual((card["capture_count"], card["user_note"], card["pages"]), (2, None, []))
        self.assertNotRegex(json.dumps(card), "zephyrine|tourmaline")

    def test_an_edited_note_stays_after_a_restart(self):
        source = self.see(YESTERDAY, "code", "work")
        self.save(source, next="call Lea")
        self.save(source, 1, next="call Marie", state="waiting")
        read = f"import sys,json; sys.path[:0]=['daemon','.']; import resume; print('CARD'+json.dumps(resume.build_resume_card({NOW})))"
        done = subprocess.run([sys.executable, "-c", read], capture_output=True, cwd=ROOT, timeout=60,
                              env={**os.environ, "RESEEN_DATA": str(Path(db.path).parent)}, creationflags=subprocess.CREATE_NO_WINDOW)
        note = json.loads(done.stdout.decode().split("CARD")[1])["user_note"]
        self.assertEqual((note["next_step"], note["state"], note["version"], note["earlier"]), ("call Marie", "waiting", 2, False))

    def test_a_note_of_an_earlier_session_is_shown_until_one_is_written_here(self):
        first = self.see(YESTERDAY, "code", "work")
        self.save(first, next="call Lea")
        self.see(NOW - 60, "code", "today")
        today = self.see(NOW - 30, "code", "today")
        note = resume.build_resume_card(NOW)["user_note"]
        self.assertEqual((note["next_step"], note["earlier"], note["source"]["id"]), ("call Lea", True, first))
        self.assertEqual(self.save(today, next="write")["user_note"]["next_step"], "write")

    def test_a_stale_window_and_another_source_are_refused(self):
        other = self.see(YESTERDAY - 9000, "code", "other")
        source = self.see(YESTERDAY, "code", "work"), self.see(YESTERDAY + 1, "code", "work")
        self.save(source[1], next="one")
        for target in ((source[1], 0), (other, 0)):
            with self.assertRaises(ValueError):
                self.save(*target, next="two")
        self.assertEqual(resume.build_resume_card(NOW)["user_note"]["next_step"], "one")

    def test_a_note_leaves_with_its_source(self):
        self.see(YESTERDAY, "code", "work")
        source = self.see(YESTERDAY + 1, "code", "work")
        self.save(source, next="one")
        db.delete_capture(source)
        self.assertIsNone(resume.build_resume_card(NOW)["user_note"])

    def test_agents_have_no_way_to_the_open_tabs(self):
        from agent_grants import required_scope
        self.assertIsNone(required_scope("POST", "/api/sessions/resume/open"))


class Reopen(Memory):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-resume-", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.follow("papers", "other")
        self.addCleanup(lambda: config.set("connector_file_watch_dirs", []))

    def follow(self, *names):
        for name in names:
            (self.root / name).mkdir(exist_ok=True)
        config.set("connector_file_watch_dirs", [str(self.root / name) for name in names])

    def file(self, folder, name):
        path = self.root / folder / name
        path.write_text(f"{folder} {name}", encoding="utf-8")
        self.see(YESTERDAY - 5000, "FileSystem", name, source="file", source_metadata=json.dumps(
            {"file_path": str(path), "file_sha256": original_files.fingerprint(path), **original_files.look_at(path)}))
        return path

    def test_files_named_by_the_work_homonyms_apart_and_revoked_folder_left_out(self):
        gone, _ = self.file("papers", "quote.pdf"), self.file("other", "quote.pdf")
        for at in (0, 60):
            self.see(YESTERDAY + at, "acrobat", "quote.pdf - Reader")
        files = resume.build_resume_card(NOW)["files"]
        self.assertEqual({file["folder"] for file in files}, {"papers", "other"})
        gone.unlink()
        states = {file["folder"]: original_files.locate(db.get_capture(file["capture_id"]))["state"] for file in files}
        self.assertEqual(states, {"papers": "missing", "other": "same"})
        self.follow("papers")
        card = resume.build_resume_card(NOW)
        self.assertEqual({file["folder"] for file in card["files"]}, {"papers"})
        revoked = next(file for file in files if file["folder"] == "other")
        self.assertNotIn(original_files.locate(db.get_capture(revoked["capture_id"]))["state"], ("same", "changed"))

    def test_pages_once_each_without_searches(self):
        for at, path in enumerate(("a", "b", "a")):
            self.see(YESTERDAY + at * 60, "chrome", f"Page {path} - Google Chrome", f"https://shop.test/{path}")
        self.see(YESTERDAY + 200, "chrome", "tiles - Google", "https://www.google.com/search?q=tiles")
        pages = resume.build_resume_card(NOW)["pages"]
        self.assertEqual([page["url"] for page in pages], ["https://shop.test/a", "https://shop.test/b"])

    def test_a_video_reopens_where_it_was(self):
        self.see(YESTERDAY, "chrome", "Piano - YouTube", "https://www.youtube.com/watch?v=aaaaaaaaaaa", source="youtube",
                 source_metadata=json.dumps({"video_position": 400, "video_duration": 1000}))
        self.see(YESTERDAY + 60, "chrome", "Piano - YouTube", "https://www.youtube.com/watch?v=aaaaaaaaaaa")
        self.assertEqual([page["url"] for page in resume.build_resume_card(NOW)["pages"]], ["https://www.youtube.com/watch?v=aaaaaaaaaaa&t=400s"])

    def test_an_open_tab_is_known_by_its_address_else_only_by_its_title(self):
        pages = [{"capture_id": at, "url": f"https://www.shop.test/{path}/", "title": f"Page {path}"} for at, path in enumerate("abcd")]
        known = {"addresses": {"shop.test/a"}, "titles": ["Page b", "Page c - Audio playing", "Page dd"], "unread": 1}
        self.assertEqual(open_tabs.already(pages, known), {"open": {0: "address", 1: "title", 2: "title"}, "unread": 1})

    def test_a_private_window_is_never_listed(self):
        for title in ("Bank - Google Chrome (Incognito)", "Banque — [InPrivate]"):
            self.assertTrue(open_tabs.is_private_title("msedge.exe" if "InPrivate" in title else "chrome.exe", title), title)

    def test_hidden_pages_are_not_looked_up(self):
        shown = self.see(YESTERDAY, "chrome", "Shown", "https://shop.test/a")
        hidden = self.see(YESTERDAY, "chrome", "Hidden", "https://shop.test/b")
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (hidden,))
        with patch.object(open_tabs, "read", return_value={"addresses": {"shop.test/a", "shop.test/b"}, "titles": [], "unread": 0}):
            self.assertEqual(resume.open_already([shown, hidden])["open"], {shown: "address"})


class Trial(unittest.TestCase):
    """The count of a trial with people. No such trial was run: only its arithmetic is checked here."""

    def test_the_plan_is_balanced(self):
        from measure.continuity import plan
        rows = plan(8)
        for order in (1, 2):
            for way in ("continue", "usual"):
                for task in "AB":
                    self.assertEqual(sum((row["order"], row["way"], row["task"]) == (order, way, task) for row in rows), 2)
        for person in range(1, 9):
            mine = [row for row in rows if row["person"] == person]
            self.assertEqual(({row["way"] for row in mine}, {row["task"] for row in mine}), ({"continue", "usual"}, {"A", "B"}))

    def test_a_reopened_window_alone_or_a_timeout_is_not_a_success(self):
        from measure.continuity import count
        found = count([{"way": "continue", "seconds": 20, "false_starts": 1}, {"way": "continue", "seconds": 3, "reopened_only": True},
                       {"way": "continue", "seconds": None, "timeout": True, "missing_evidence": 2}])["continue"]
        self.assertEqual(found, {"interruptions": 3, "resumed": 1, "median_seconds": 20, "false_starts": 1, "missing_evidence": 2,
                                 "timeouts": 1, "reopened_only": 1})


if __name__ == "__main__":
    unittest.main()
