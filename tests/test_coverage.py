"""Why a search is empty: the cause that was recorded, never a guess, never what was refused."""
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import _isolated  # noqa: F401
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "daemon"), str(ROOT)]

import coverage
from config import config
from db import db
from privacy import privacy_engine

NOON = int(datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
MINUTE, HOUR, DAY = 60, 3600, 86400


class Case(unittest.TestCase):
    def setUp(self):
        db.purge_all()
        with db.conn() as c:
            c.execute("DELETE FROM settings WHERE key IN ('coverage','cleared_at')")
        before = config.all()
        self.addCleanup(config.update, before)
        config.update({"capture_enabled": True, "pause_on_battery": True, "retention_days": 30, "auto_purge": True})
        privacy_engine._private_mode = False
        self.addCleanup(setattr, privacy_engine, "_private_mode", False)
        self.battery = patch.object(coverage.psutil, "sensors_battery", return_value=None).start()
        self.addCleanup(patch.stopall)
        coverage.watch.__init__()

    def add(self, at, **more):
        return db.insert_capture({"timestamp": at, "app_name": "Reader", "window_title": f"Page {at}", "url": None, "image_hash": f"h{at}",
                                  "ocr_text": "zanzibar", "embedding": [.1] * 384, **more})

    def live(self, start, end):
        for at in range(start, end + 1, coverage.LOOK):
            coverage.watch.look(at)


class Causes(Case):
    def test_a_pause_a_low_battery_and_a_closed_app_are_told_apart(self):
        self.add(NOON - HOUR)
        self.live(NOON - HOUR, NOON)
        config.set("capture_enabled", False)
        self.live(NOON + 15, NOON + HOUR)
        config.set("capture_enabled", True)
        self.live(NOON + HOUR + 15, NOON + 2 * HOUR)
        self.battery.return_value = type("Battery", (), {"power_plugged": False, "percent": 9})
        self.live(NOON + 2 * HOUR + 15, NOON + 3 * HOUR)
        self.battery.return_value = None
        self.live(NOON + 3 * HOUR + 15, NOON + 4 * HOUR)
        coverage.watch.__init__()                        # closed, then opened again
        self.live(NOON + 6 * HOUR, NOON + 7 * HOUR)
        now = NOON + 7 * HOUR
        ask = lambda a, b: coverage.why(NOON + a * HOUR, NOON + b * HOUR, now=now)
        self.assertEqual([ask(0, 1)["reason"], ask(1, 2)["reason"], ask(2, 3)["reason"], ask(4, 6)["reason"], ask(6, 7)["reason"]],
                         ["paused", "nothing_then", "battery", "closed", "nothing_then"])
        said = ask(0, 1)
        self.assertLessEqual(abs(said["from"] - NOON) + abs(said["to"] - NOON - HOUR), 30)
        self.assertFalse(said["going_on"])
        for at in (NOON - 60, NOON + HOUR + 60, NOON + 2 * HOUR - 60, NOON + 3 * HOUR + 60, NOON + 4 * HOUR - 60, NOON + 6 * HOUR + 60):
            self.add(at)
        self.assertEqual([gap.get("reason") for gap in coverage.today(now)["gaps"]], [None, "paused", None, "battery", None, "closed"])

    def test_a_pause_that_goes_on_is_said_so(self):
        self.add(NOON - DAY)
        privacy_engine._private_mode = True
        self.live(NOON, NOON + HOUR)
        said = coverage.why(NOON + 600, now=NOON + HOUR)
        self.assertEqual((said["reason"], said["going_on"]), ("paused", True))
        self.assertEqual(coverage.why(now=NOON + HOUR), {"reason": "off", "last": NOON - DAY})
        with db.conn() as c:
            c.execute("DELETE FROM settings WHERE key='coverage'")   # off since before anything was noted
        self.assertEqual(coverage.why(NOON - HOUR, now=NOON + HOUR), {"reason": "off", "last": NOON - DAY})
        self.assertEqual(coverage.why(NOON - HOUR, NOON, now=NOON + HOUR), {"reason": "nothing_then"})

    def test_a_night_closed_does_not_explain_a_day_that_was_kept(self):
        self.live(NOON - DAY, NOON - DAY + HOUR)
        coverage.watch.__init__()
        self.live(NOON, NOON + HOUR)
        self.add(NOON - DAY + 60)
        self.assertEqual(coverage.why(NOON - DAY, NOON, now=NOON + HOUR)["reason"], "since")

    def test_what_was_refused_is_never_a_reason(self):
        """Private keyword, excluded app, dropped by the shield: only the silence is said."""
        self.live(NOON - HOUR, NOON)
        self.add(NOON - DAY)
        hidden = self.add(NOON - 600, window_title="Secretquokka")
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (hidden,))
        coverage.shield_stats.dropped("secret")
        said = coverage.why(NOON - 1200, NOON, now=NOON)
        self.assertEqual(said, {"reason": "nothing_then"})
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1")
        self.assertEqual(coverage.why(now=NOON), {"reason": "empty", "paused": False})   # not even that something is hidden
        self.assertGreaterEqual(coverage.today(NOON)["dropped"], 1)

    def test_deleting_everything_deletes_the_periods(self):
        config.set("capture_enabled", False)
        self.live(NOON - 2 * HOUR, NOON - HOUR)
        with patch("db.time.time", return_value=NOON - HOUR + 30):
            db.purge_all(refuse_earlier=True)
        with db.conn() as c:
            self.assertEqual(coverage._recorded(c)["periods"], [])
        coverage.watch.look(NOON - 30 * MINUTE)
        with db.conn() as c:
            kept = c.execute("SELECT value FROM settings WHERE key='coverage'").fetchone()[0]
        self.assertNotIn(str(NOON - 2 * HOUR), kept)

    def test_a_note_is_small_and_rare(self):
        config.set("capture_enabled", False)
        with patch.object(db, "conn", wraps=db.conn) as opened:
            self.live(NOON, NOON + 10 * HOUR)
        self.assertLessEqual(opened.call_count, 10 * 30 + 1)
        with db.conn() as c:
            self.assertEqual(len(coverage._recorded(c)["periods"]), 1)


class Limits(Case):
    def test_before_the_first_capture_and_after_retention(self):
        self.add(NOON - 3 * DAY)
        said = coverage.why(NOON - 9 * DAY, NOON - 8 * DAY, now=NOON)
        self.assertEqual(said, {"reason": "before", "since": NOON - 3 * DAY, "days": 30})
        config.set("auto_purge", False)
        self.assertEqual(coverage.why(now=NOON), {"reason": "since", "since": NOON - 3 * DAY, "days": 0})

    def test_the_index_the_model_and_the_files(self):
        self.add(NOON - 60)
        self.assertEqual(coverage.why(files=True, now=NOON)["reason"], "files_off")
        config.update({"connector_file_enabled": True, "connector_file_watch_dirs": ["C:/x"]})
        self.assertEqual(coverage.why(files=True, now=NOON)["reason"], "since")
        self.assertEqual(coverage.why(meaning="damaged", now=NOON)["reason"], "meaning_damaged")
        self.add(NOON - 30, embedding=None)
        self.assertEqual(coverage.why(now=NOON), {"reason": "indexing", "count": 1})
        with patch.object(coverage.embeddings, "VECTORS", "another model"):    # what the one before it made is of no use
            self.assertEqual(coverage.why(now=NOON), {"reason": "indexing", "count": 2})
        self.assertEqual(coverage.today(NOON)["unindexed"], 1)


class Access(Case):
    def test_the_question_is_read_for_its_period_and_only_the_app_may_ask(self):
        from fastapi.testclient import TestClient
        from api.main import app, get_api_token, get_ingest_token
        self.add(int(datetime.now().timestamp()) - 60)
        client = TestClient(app, base_url="http://127.0.0.1:47891")
        ask = lambda token, **body: client.post("/api/coverage/search", json=body, headers={"Authorization": f"Bearer {token}"})
        day = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")
        self.assertEqual(ask(get_api_token(), query="the invoice I read yesterday").json()["reason"], "before", day)
        self.assertEqual(ask(get_api_token(), query="the invoice I read yesterday", ignore=["time"]).json().keys() & {"from"}, set())
        self.assertNotEqual(ask(get_api_token(), query="the invoice I read yesterday", words_only=True).json()["reason"], "before")
        self.assertEqual(ask(get_ingest_token(), query="x").status_code, 401)
        self.assertEqual(client.post("/api/coverage/search", json={"query": "x"}).status_code, 401)
        self.assertIsNone(coverage.watch._thread)        # importing the service notes nothing
        with client:
            self.assertIsNotNone(coverage.watch._thread)
        self.assertIsNone(coverage.watch._thread)


if __name__ == "__main__":
    unittest.main()
