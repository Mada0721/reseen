"""Replay scenes through the timer, the fast watcher and the queue boundary, without a desktop."""
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

import _isolated  # noqa: F401
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "daemon"), str(Path(__file__).resolve().parents[1])]
from capture import ScreenCapture
from scroll import ScrollFollower
from screen_windows import Window
from windows_ocr import windows_ocr


class Scenes(unittest.TestCase):
    def setUp(self):
        import main
        self.main = main
        self.now = 10
        self.idle = 0
        self.page = "https://example.com/doc"
        self.window = Window(11, "chrome", "Page", (0, 0, 1280, 768), 0, True)
        self.base = Image.new("RGB", (1280, 768), "white")
        pen = ImageDraw.Draw(self.base)
        for i in range(10, 740, 23):
            pen.text((30, i), f"Reading a long article. Paragraph {i}", fill="black")
        self.frame = self.base
        self.watch = main.ScrollWatch()
        self.saved = []
        self.grabbed = 0
        self.glance = 1
        self.address = lambda *_: (False, self.page)
        for target, key, value in (
                (main, "capture_allowed", lambda: True),
                (main, "idle_seconds", lambda: self.idle),
                (main, "screen_capture", ScreenCapture()),
                (main, "follower", ScrollFollower()),
                (main.window_guard, "check", lambda *args: self.address(*args)),
                (main.privacy_engine, "should_capture", lambda *_: (True, "")),
                (main.screen_windows, "targets", lambda *args, **kw: [self.window]),
                (main.screen_windows, "settled", lambda _: True),
                (main.screen_windows, "unchanged", lambda _: True),
                (main.screen_windows, "grab", self.grab),
                (main.screen_windows, "glance", lambda _: self.glance),
                (main.screen_windows, "survey", lambda _: self.frame.resize((128, 76), Image.Resampling.NEAREST).tobytes()),
                (main.pending, "put", lambda img, **kw: self.saved.append((img, kw["url"])) or True),
                (main.time, "monotonic", lambda: self.now)):
            self.enterContext(patch.object(target, key, value))

    def grab(self, _):
        self.grabbed += 1
        return self.frame

    def step(self, frame, delay=0.5):
        self.frame = frame
        self.now += delay
        self.watch.step()

    def test_corner_thumbnail_changes_twice_without_a_scroll_or_glance_change(self):
        self.main.capture_cycle()
        self.step(self.base)
        # A small tile outside both glance bands. Red and green have the same luminance.
        for colour in ((255, 0, 0), (0, 130, 0)):
            tile = self.base.copy()
            tile.paste(colour, (1150, 100, 1200, 150))
            self.step(tile)
            self.assertIs(self.saved[-1][0], tile)
        self.step(self.base)
        self.step(self.base)
        self.assertEqual(len(self.saved), 3)

    def test_a_still_page_is_rarely_photographed_and_a_small_change_is_still_seen_at_once(self):
        self.main.capture_cycle()
        for _ in range(4):
            self.step(self.base)
        before = self.grabbed
        for _ in range(40):   # twenty seconds
            self.step(self.base)
        self.assertLessEqual(self.grabbed - before, 4)
        for x in range(700, 1201, 97):   # wherever it is
            tile = self.base.copy()
            tile.paste((200, 0, 0), (x, 103 + x // 9, x + 50, 153 + x // 9))
            self.step(tile)
            self.assertIs(self.saved[-1][0], tile)
            for _ in range(5):
                self.step(tile)

    def test_a_video_is_looked_at_as_often_as_before(self):
        self.page = "https://www.youtube.com/watch?v=abcdefghijk"
        self.main.capture_cycle()
        before = self.grabbed
        for _ in range(20):
            self.step(self.base)
        self.assertEqual(self.grabbed - before, 20)

    def test_jump_and_blink(self):
        self.main.capture_cycle()
        caret = self.base.copy()
        caret.paste("black", (20, 120, 22, 137))
        for _ in range(5):
            self.step(caret)
            self.step(self.base)
        slide = Image.new("RGB", self.base.size, "navy")
        self.step(slide)
        self.assertEqual(self.saved, [(self.base, self.page), (slide, self.page)])

    def test_passive_video_scene_changes_and_continuous_motion_are_bounded(self):
        self.page = "https://www.youtube.com/watch?v=abcdefghijk"
        self.idle = 120
        self.main.capture_cycle()
        for n in range(20):
            self.glance += 1
            self.step(Image.new("RGB", self.base.size, (255 - n * 10, 20, n * 10)))
        self.assertIsNot(self.saved[-1][0], self.base)
        self.assertLessEqual(len(self.saved), 1 + 2 + 10 // 2)

    def test_switch_to_excluded_site_during_sample_drops_the_frame(self):
        self.main.capture_cycle()
        self.step(self.base)
        self.address = lambda *_: (True, None)
        self.step(Image.new("RGB", self.base.size, "navy"))
        self.assertEqual(self.saved, [(self.base, self.page)])
        self.assertIsNone(self.main.follower._last)

    def test_retry_after_full_queue_even_if_window_does_not_change(self):
        with patch.object(self.main.pending, "put", return_value=False):
            self.main.capture_cycle()
        self.main.capture_cycle()
        self.assertEqual(self.saved, [(self.base, self.page)])

    def test_disable_before_queue_drains(self):
        with patch.object(self.main.config, "get", return_value=False), patch.object(
                self.main, "process_capture") as process:
            self.main.read_pending(self.base, app_name="chrome", window_title="Page", url=self.page)
            process.assert_not_called()

    @unittest.skipUnless(windows_ocr.available(), "Windows OCR unavailable")
    def test_find_the_glimpsed_caption_and_reopen_its_exact_image(self):
        import config
        import find
        import vault
        from ocr import OCREngine
        self.assertTrue(config.DATA_DIR.resolve().is_relative_to(Path(__file__).resolve().parents[1]))
        config.CAPTURES_DIR.mkdir(exist_ok=True, parents=True)
        self.main.db.__init__()
        self.main.capture_cycle()
        card = self.base.copy()
        card.paste("navy", (840, 44, 1250, 204))
        ImageDraw.Draw(card).text((860, 86), "Lighthouse workshop",
                                  font=ImageFont.truetype("segoeui.ttf", 33), fill="white")
        self.step(card)
        self.step(self.base)
        self.assertEqual(len(self.saved), 2)
        # Replay the accepted transient frame through native OCR, redaction, storage and FTS.
        img, url = self.saved[1]
        with patch.object(self.main, "embed_text", return_value=None), \
                patch.object(self.main, "ocr_engine", OCREngine("windows")):
            self.main.process_capture(img, self.main.screen_capture.image_to_hash(img),
                                      "chrome", "Page", url, 0, 101, scrolling=True)
        hits, _ = find.by_words("Lighthouse workshop", mode="text", start_ts=101, end_ts=102)
        self.assertEqual(len(hits), 1)
        record = self.main.db.get_capture(hits[0]["id"])
        self.addCleanup(self.main.db.delete_capture, record["id"])
        self.assertEqual(record["url"], self.page)
        with Image.open(io.BytesIO(vault.read_picture(record["image_path"]))) as picture:
            self.assertEqual(picture.size, card.size)
            self.assertGreater(picture.getpixel((850, 50))[2], picture.getpixel((850, 50))[0])
