"""Settings hold what the person refused: a power cut must not make the app forget it."""
import _isolated  # noqa: F401
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
from config import Config


class KeptSettings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        config = Config(self.path)
        config.update({"blacklisted_apps": ["Bank"], "retention_days": 7})
        config.update({"capture_enabled": True, "clipboard_enabled": True})

    def refused(self):
        with self.assertLogs("reseen.config", "ERROR"):
            config = Config(self.path)
        self.assertEqual(config["blacklisted_apps"], ["Bank"])
        self.assertEqual(config["retention_days"], 7)
        self.assertFalse(config["capture_enabled"] or config["clipboard_enabled"])

    def test_a_damaged_file_keeps_the_exclusions_and_stops_recording(self):
        for damage in (b"", b"\0" * 400, self.path.read_bytes()[:50], b"[1]"):
            with self.subTest(damage=damage[:5]):
                self.path.write_bytes(damage)
                self.refused()

    def test_a_stop_between_the_two_steps_of_a_save(self):
        self.path.unlink()
        self.refused()

    def test_everything_unreadable_still_records_nothing(self):
        self.path.write_bytes(b"{")
        self.path.with_name("config.json.previous").write_bytes(b"{")
        with self.assertLogs("reseen.config", "ERROR"):
            config = Config(self.path)
        self.assertFalse(config["capture_enabled"] or config["clipboard_enabled"])

    def test_a_healthy_file_is_used_as_it_is(self):
        self.assertTrue(Config(self.path)["capture_enabled"])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["retention_days"], 7)


class Clipboard(unittest.TestCase):
    def test_what_is_refused_at_the_last_moment_is_not_kept(self):
        import main
        for change in ({"allowed": False}, {"on": False}, {}):
            state = {"allowed": True, "on": True}
            kept = []

            def last_step(state=state, change=change):   # the last one before it is saved
                state.update(change)
                return "Notes", "", ""

            with self.subTest(change=change), \
                    patch.object(main, "get_active_window", side_effect=last_step), \
                    patch.object(main.config, "get", side_effect=lambda key, default=None: state["on"]), \
                    patch.object(main.privacy_engine, "should_store_text", side_effect=lambda *_: state["allowed"]), \
                    patch.object(main.db, "insert_clipboard", side_effect=lambda row: kept.append(row) or 1):
                main.on_clipboard_change("an invented sentence")
            self.assertEqual(len(kept), 0 if change else 1)
