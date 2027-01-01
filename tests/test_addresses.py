"""Address bar reading and exclusions by site during screen capture."""
import atexit
import logging
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "daemon"), str(ROOT)]
if "config" not in sys.modules:  # another test module may already have chosen a directory
    os.environ["RESEEN_DATA"] = tempfile.mkdtemp(dir=ROOT / "tests")

import app_context
import config
import db as db_module
import privacy
import recall
import screen_windows
from PIL import Image

assert config.DATA_DIR.resolve().is_relative_to(ROOT.resolve())
main = None


def setUpModule():
    global main
    config.CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    db_module.db.__init__()
    main = __import__("main")


def tearDownModule():
    for handler in list(logging.getLogger().handlers):
        if isinstance(handler, logging.FileHandler):
            logging.getLogger().removeHandler(handler)
            handler.close()
    atexit.register(shutil.rmtree, config.DATA_DIR, ignore_errors=True)  # other modules may share it


def settings(**values):
    values = {"capture_enabled": True, "pause_on_battery": False, "blacklisted_urls": ["banque.example"], **values}
    return patch.object(config.config, "get", side_effect=lambda key, default=None: values.get(key, default))


class ReaderTests(unittest.TestCase):
    def test_the_hidden_scheme_is_restored_and_other_text_is_refused(self):
        for shown, expected in (
            ("site.example/a?b=1", "https://site.example/a?b=1"), ("http://site.example/", "http://site.example/"),
            ("localhost:3000/x", "http://localhost:3000/x"), ("127.0.0.1:8080", "http://127.0.0.1:8080"),
            ("chrome://settings", "chrome://settings"), ("about:blank", "about:blank"),
            ("site.example:8443/x", "https://site.example:8443/x"),
            ("recette de crêpes", None), ("", None), (None, None),
        ):
            with self.subTest(shown=shown):
                self.assertEqual(app_context.full_address(shown), expected)

    def test_an_unreadable_bar_keeps_the_address_only_for_the_same_page(self):
        reader = app_context.AddressReader()
        with patch.object(reader, "_read", side_effect=["https://a.example/", None, OSError("gone"), None]):
            self.assertEqual(reader.read(1, "Page A"), "https://a.example/")
            self.assertEqual(reader.read(1, "Page A"), "https://a.example/")
            self.assertEqual(reader.read(1, "Page A"), "https://a.example/")
            self.assertIsNone(reader.read(1, "Page B"))

    def test_a_frozen_browser_does_not_stop_the_daemon(self):
        reader, release = app_context.AddressReader(), threading.Event()
        self.addCleanup(release.set)
        with patch.object(app_context, "READ_TIMEOUT", 0.05), patch.object(reader, "_read", lambda hwnd: release.wait(5)):
            self.assertIsNone(reader.read(1, "Page"))

    def test_text_being_typed_is_not_an_address(self):
        bar = MagicMock(CurrentHasKeyboardFocus=1)
        bar.GetCurrentPropertyValue.return_value = "banq"
        self.assertIsNone(app_context.AddressReader()._value(1, bar))


class ExclusionTests(unittest.TestCase):
    def cycle(self, app, url, title="Page", private=False):
        """True when the window is photographed, by the timer and by the event trigger alike."""
        window = screen_windows.Window(7, app, title, (0, 0, 800, 600), 0, True)
        with patch.object(main.screen_windows, "targets", return_value=[window]), \
                patch.object(main.screen_windows, "settled", return_value=True), \
                patch.object(privacy.address_reader, "read", return_value=url), \
                patch.object(main.window_guard, "_is_private", return_value=private), \
                patch.object(main.screen_windows, "grab", return_value=None) as grab:
            main.capture_cycle()
            main.on_event_trigger("test")
        self.assertIn(grab.call_count, (0, 2))
        return bool(grab.call_count)

    def test_excluded_and_unknown_addresses_are_never_captured(self):
        with settings():
            for app, url, read in (
                ("chrome", "https://site.example/", True), ("chrome", "https://www.banque.example/compte", False),
                ("firefox", "https://banque.example/", False), ("chrome", None, False), ("editor", None, True),
            ):
                with self.subTest(app=app, url=url):
                    self.assertEqual(self.cycle(app, url), read)
        with settings(blacklisted_urls=[]):  # nothing to protect: an unknown address is no reason to stop
            self.assertTrue(self.cycle("chrome", None))

    def test_patterns_ignore_what_the_browser_hides(self):
        for pattern in ("https://www.banque.example/", "www.banque.example", "BANQUE.example"):
            with self.subTest(pattern=pattern), settings(blacklisted_urls=[pattern]):
                self.assertTrue(privacy.privacy_engine.excludes_address("https://banque.example/compte"))
                self.assertFalse(privacy.privacy_engine.excludes_address("https://site.example/"))
        with settings(blacklisted_urls=["", "https://"]):
            self.assertFalse(privacy.privacy_engine.excludes_address("https://site.example/"))

    def test_address_zones_apply_too(self):
        zones = [{"type": "url", "pattern": "https://*.sante.example/*"}]
        with settings(blacklisted_urls=[]), patch.object(privacy.db, "get_privacy_zones", return_value=zones):
            self.assertEqual(privacy.privacy_engine.should_capture("chrome", "x", "https://mon.sante.example/a"),
                             (False, "excluded_address"))
            self.assertTrue(privacy.privacy_engine.address_missing("chrome", None))

    def test_excluded_apps_and_private_windows_are_never_photographed(self):
        with settings(blacklisted_apps=["KeePass"]):
            self.assertFalse(self.cycle("keepassxc", None))
            self.assertTrue(self.cycle("notepad", None))
            self.assertFalse(self.cycle("chrome", "https://site.example/", private=True))

    def test_a_page_opened_during_the_photo_is_not_filed_under_the_previous_one(self):
        window = screen_windows.Window(7, "chrome", "Page", (0, 0, 800, 600), 0, True)
        picture = Image.new("RGB", (800, 600))
        for addresses, same_title in ((["https://site.example/a", "https://banque.example/"], True),
                                      (["https://site.example/a"] * 2, False)):
            with self.subTest(addresses=addresses), settings(), \
                    patch.object(main.screen_windows, "settled", return_value=True), \
                    patch.object(main.screen_windows, "grab", return_value=picture), \
                    patch.object(main.screen_windows, "unchanged", return_value=same_title), \
                    patch.object(main.window_guard, "_is_private", return_value=False), \
                    patch.object(privacy.address_reader, "read", side_effect=addresses), \
                    patch.object(main, "process_capture") as process:
                main.capture_window(window)
                process.assert_not_called()


class ScrollWatchTests(unittest.TestCase):
    def kept(self, addresses, same_title=True, private_mode=False, **more):
        """Pictures sent while a page already known is scrolled; `addresses` are read in turn."""
        window = screen_windows.Window(7, "chrome", "Page", (0, 0, 800, 600), 0, True)
        picture = Image.new("RGB", (800, 600))
        follower = MagicMock(busy=True)
        follower.knows.return_value = True
        follower.look.return_value = [picture]
        with settings(event_capture_enabled=True, capture_enabled=True, **more), \
                patch.object(main, "follower", follower), patch.object(main, "is_battery_low", return_value=False), \
                patch.object(type(main.privacy_engine), "private_mode", private_mode), \
                patch.object(main.screen_windows, "targets", return_value=[window]), \
                patch.object(main.screen_windows, "settled", return_value=True), \
                patch.object(main.screen_windows, "unchanged", return_value=same_title), \
                patch.object(main.screen_windows, "grab", return_value=picture), \
                patch.object(main.window_guard, "_is_private", return_value=False), \
                patch.object(privacy.address_reader, "read", side_effect=addresses), \
                patch.object(main, "send") as send:
            main.ScrollWatch().step()
        return send.call_count

    def test_only_an_allowed_page_is_followed(self):
        site, bank = "https://site.example/a", "https://banque.example/"
        self.assertEqual(self.kept([site, site]), 1)
        self.assertEqual(self.kept([bank, bank]), 0)
        self.assertEqual(self.kept([site, bank]), 0)          # opened while the picture was taken
        self.assertEqual(self.kept([site, site], same_title=False), 0)
        self.assertEqual(self.kept([site, site], private_mode=True), 0)


class StorageTests(unittest.TestCase):
    def stored(self, url):
        result = MagicMock(text="Compte rendu de la réunion de lundi", engine="test")
        shield = lambda *args: MagicMock(img=None, text=result.text, focused_text="", window_title="Page",
                                         url=args[6], counts={})
        with settings(blur_sensitive=True), patch.object(main.ocr_engine, "extract", return_value=result), \
                patch.object(main, "protect", side_effect=shield), patch.object(main, "embed_text", return_value=None), \
                patch.object(main.screen_capture, "save_image", return_value=""), \
                patch.object(main.screen_capture, "save_thumbnail", return_value=""), \
                patch.object(main.db, "insert_capture", return_value=None) as insert:
            main.process_capture(Image.new("RGB", (20, 20)), "h", "chrome", "Page", url, 0, 1)
        return insert.call_args[0][0]["url"]

    def test_only_the_page_is_kept(self):
        self.assertEqual(self.stored("https://site.example/a?id=2&utm_source=x&access_token=y#z"),
                         "https://site.example/a?id=2")
        self.assertIsNone(self.stored("chrome://settings"))
        self.assertIsNone(self.stored(None))

    def test_a_page_captured_without_www_is_recognized(self):
        db_module.db.insert_capture({"timestamp": 1000, "app_name": "chrome", "window_title": "Page",
                                     "url": "https://site.example/www", "image_hash": "www", "ocr_text": "x"})
        self.assertTrue(recall.seen("https://www.site.example/www")["seen"])
        self.assertFalse(recall.seen("https://autre.example/www")["seen"])


if __name__ == "__main__":
    unittest.main()
