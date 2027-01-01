"""The past as it was: silences and sessions, each with its evidence."""
import json
import os
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _isolated  # noqa: F401
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "daemon"), str(ROOT), str(ROOT / "tests" / "measure")]

from fastapi.testclient import TestClient

import coverage
from api.main import app
from config import config, use_api_token
from connectors.file_watcher import FileWatcherConnector
from db import BACKGROUND, db
from privacy import privacy_engine
from session_days import LEARNED, UNSEEN, captures, score, silence_only
from sessions import build_sessions, session_starts

KEY = "p" * 40
T = int(datetime(2026, 3, 2, 10).timestamp())
MINUTE, HOUR, DAY = 60, 3600, 86400
PAGE = "https://shop.example/headphones"


class Case(unittest.TestCase):
    def setUp(self):
        db.purge_all()
        with db.conn() as c:
            c.execute("DELETE FROM settings WHERE key IN ('coverage','cleared_at')")
        before = config.all()
        self.addCleanup(config.update, before)
        use_api_token(KEY)
        self.client = TestClient(app, base_url="http://127.0.0.1", headers={"Authorization": f"Bearer {KEY}"})
        self.count = 0

    def add(self, at, text="", source="browser", url=PAGE, app_name="Browser", title="Aurora headphones", **more):
        self.count += 1
        return db.insert_capture({"timestamp": at, "app_name": app_name, "window_title": title, "url": url, "source": source,
                                  "image_hash": f"past{self.count}", "ocr_text": text, "embedding": [.1] * 384, **more})


class Moments(Case):
    def test_between_two_sessions_with_a_tie_and_a_pause(self):
        privacy_engine._private_mode = False
        first = self.add(T, "one", url=PAGE + "/1", source="screen", app_name="chrome")
        tied = self.add(T, "two", url=PAGE + "/2", source="screen", app_name="chrome")
        hidden = self.add(T + HOUR, "secret", url="https://secret.example/", title="Secret")
        behind = self.add(T + 2 * HOUR, "behind", title="Behind", source_metadata=BACKGROUND)
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (hidden,))
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('coverage',?)",
                      (json.dumps({"beat": T + 9 * HOUR, "periods": [[T + 60, T + 3 * HOUR, "paused"]]}),))
        after = self.add(T + 3 * HOUR, "three", url=PAGE + "/3", source="screen", app_name="chrome")
        late = self.add(T + 5 * HOUR, "four", url=PAGE + "/4", source="screen", app_name="chrome")
        around = lambda i: self.client.get(f"/api/timeline/around/{i}").json()
        self.assertEqual((around(first)["before"], around(first)["after"]["id"]), (None, tied))
        self.assertEqual((around(tied)["before"]["id"], around(tied)["after"]["id"]), (first, after))
        self.assertEqual(around(tied)["after"]["gap"], {"from": T, "to": T + 3 * HOUR, "reason": "paused"})
        self.assertEqual(around(after)["after"]["gap"], {"from": T + 3 * HOUR, "to": T + 5 * HOUR})   # no cause: said without one
        self.assertNotIn("Secret", json.dumps(around(tied)) + json.dumps(around(after)))
        self.assertEqual(self.client.get(f"/api/timeline/around/{hidden}").status_code, 404)
        self.assertEqual(around(behind)["before"]["id"], tied)
        ask = lambda a, b: self.client.post("/api/timeline", json={"start_ts": a, "end_ts": b, "light": True}).json()
        day = ask(T - HOUR, T + 6 * HOUR)
        self.assertEqual([m["id"] for m in day["moments"]], [first, tied, after, late])
        self.assertEqual([gap.get("reason") for gap in day["gaps"]], ["paused", None])
        self.assertEqual(day["starts"], [0, 2, 3])
        self.assertEqual(ask(T + HOUR, T + 2 * HOUR)["gaps"], [{"from": T + HOUR, "to": T + 2 * HOUR, "reason": "paused"}])


class Sessions(Case):
    def test_boundaries_against_the_labelled_days(self):
        for days, precision, recall in ((LEARNED, 1, 1), (UNSEEN, .9, .8)):
            right, found, expected = score(days, session_starts)
            self.assertGreaterEqual(right / found, precision)
            self.assertGreaterEqual(right / expected, recall)
            self.assertLess(score(days, silence_only)[0] / expected, .2)

    def test_two_folders_in_one_editor_are_not_mixed(self):
        rows, _ = captures(LEARNED["two folders in one editor"])
        folders = [{title.split(" - ")[1] for i in found["capture_ids"] for title in [rows[i - 1]["window_title"]]}
                   for found in reversed(build_sessions(rows))]
        self.assertEqual(folders[0], {"atlas"})
        self.assertEqual(folders[2], {"atlas"})
        self.assertEqual(len(folders), 3)

    def test_later_evidence_never_appears_in_an_earlier_reconstruction(self):
        for day in {**LEARNED, **UNSEEN}.values():
            rows, _ = captures(day)
            whole = session_starts(rows)
            for known in range(1, len(rows) + 1):
                then = session_starts(rows[:known])
                self.assertEqual(then, whole[:len(then)])
            until = rows[len(rows) // 2]["timestamp"]
            self.assertEqual(build_sessions(rows, until), build_sessions([r for r in rows if r["timestamp"] <= until]))
            self.assertLessEqual(max(s["end_ts"] for s in build_sessions(rows, until)), until)


if __name__ == "__main__":
    unittest.main()
