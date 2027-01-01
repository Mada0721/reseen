import os
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

DAEMON = Path(__file__).resolve().parents[1] / "daemon"
import _isolated  # noqa: F401  (never the real memory)
sys.path.insert(0, str(DAEMON))
import ocr  # noqa: E402
import windows_ocr as native  # noqa: E402

WINDOWS_READY = native.windows_ocr.available()
needs_windows = unittest.skipUnless(WINDOWS_READY, "Windows OCR unavailable")
needs_tesseract = unittest.skipUnless(ocr.TESSERACT_READY, "Tesseract unavailable")

PLACED = {"Bonjour": (100, 90), "Orange": (900, 90), "Facture": (100, 500), "Window": (900, 500)}


def screenshot(background="white", color="black", size=(1400, 700)):
    """Return an image and the exact pixel box of every drawn word."""
    img = Image.new("RGB", size, background)
    canvas = ImageDraw.Draw(img)
    font = ImageFont.truetype("segoeui.ttf", 28)
    boxes = {}
    for text, position in PLACED.items():
        canvas.text(position, text, font=font, fill=color)
        boxes[text] = canvas.textbbox(position, text, font=font)
    return img, boxes


class BoxAssertions(unittest.TestCase):
    def assert_boxes(self, words, expected, tolerance=6):
        found = {word.text: word for word in words}
        for text, (left, top, right, bottom) in expected.items():
            self.assertIn(text, found)
            word = found[text]
            actual = (word.x, word.y, word.x + word.w, word.y + word.h)
            for got, want in zip(actual, (left, top, right, bottom)):
                self.assertAlmostEqual(got, want, delta=tolerance, msg=f"{text}: {actual}")


@needs_windows
class WindowsRecognitionTests(BoxAssertions):
    def setUp(self):
        self.engine = ocr.OCREngine("windows")

    def test_reads_accents_and_keeps_lines(self):
        img = Image.new("RGB", (900, 200), "white")
        ImageDraw.Draw(img).multiline_text(
            (30, 30), "Réunion générale prévue\nThe quick brown fox",
            font=ImageFont.truetype("segoeui.ttf", 26), fill="black", spacing=14)
        result = self.engine.extract(img)
        self.assertEqual(result.engine, "windows")
        self.assertEqual(result.text.split("\n"),
                         ["Réunion générale prévue", "The quick brown fox"])
        self.assertEqual([word.line for word in result.words], [0, 0, 0, 1, 1, 1, 1])

    def test_boxes_match_drawn_words_in_light_and_dark(self):
        for colors in (("white", "black"), ("#1e1e1e", "#d4d4d4")):
            img, boxes = screenshot(*colors)
            self.assert_boxes(self.engine.extract_words(img), boxes)

    def test_boxes_survive_the_engine_size_limit(self):
        img, boxes = screenshot(size=(10500, 700))
        self.assert_boxes(self.engine.extract_words(img), boxes, tolerance=8)

    def test_boxes_follow_a_tilted_image(self):
        img, boxes = screenshot()
        tilted = img.rotate(3, resample=Image.BICUBIC, fillcolor="white")
        ink = {}
        for text, (left, top, right, bottom) in boxes.items():
            mask = Image.new("L", img.size)
            mask.paste(255, (left, top, right, bottom))
            ink[text] = mask.rotate(3).getbbox()
        self.assert_boxes(self.engine.extract_words(tilted), ink, tolerance=8)

    def test_blank_and_tiny_images_are_valid_and_do_not_fall_back(self):
        engine = ocr.OCREngine("auto")
        with patch.object(engine, "_recognize_tesseract") as tesseract:
            for img in (Image.new("RGB", (800, 600), "white"), Image.new("RGBA", (1, 1))):
                self.assertEqual(engine.extract(img), ocr.OCRResult("", [], "windows"))
        tesseract.assert_not_called()

    def test_concurrent_calls_do_not_mix_results(self):
        names = ["Paris", "Londres", "Madrid", "Berlin", "Lisbonne", "Vienne", "Dublin", "Prague"]

        def read(name):
            img = Image.new("RGB", (700, 160), "white")
            ImageDraw.Draw(img).text((40, 50), f"Destination {name}", fill="black",
                                     font=ImageFont.truetype("segoeui.ttf", 28))
            return self.engine.extract_text(img)

        with ThreadPoolExecutor(8) as pool:
            texts = list(pool.map(read, names * 3))
        self.assertEqual(texts, [f"Destination {name}" for name in names * 3])


class FallbackTests(BoxAssertions):
    def setUp(self):
        self.img, self.boxes = screenshot()

    def failing(self):
        return patch.object(ocr.windows_ocr, "recognize",
                            side_effect=native.WindowsOCRError("broken"))

    def test_failure_uses_tesseract_only_in_auto_mode(self):
        fake = ("Texte de secours", [ocr.Word("Texte", 1, 2, 3, 4)])
        with (self.failing(), patch.object(ocr, "TESSERACT_READY", True),
              patch.object(ocr.OCREngine, "_recognize_tesseract", return_value=fake) as run):
            with self.assertLogs("reseen.ocr", "WARNING") as logs:
                engine = ocr.OCREngine("auto")
                self.assertEqual(engine.extract(self.img), ocr.OCRResult(*fake, "tesseract"))
                engine.extract(self.img)
                self.assertEqual(len(logs.output), 1)
                run.reset_mock()
                self.assertIsNone(ocr.OCREngine("windows").extract(self.img).engine)
            run.assert_not_called()

    def test_no_working_engine_is_reported_as_unknown(self):
        with self.failing(), patch.object(ocr, "TESSERACT_READY", False):
            with self.assertLogs("reseen.ocr", "WARNING"):
                self.assertEqual(ocr.OCREngine("auto").extract(self.img), ocr.OCRResult())

    @needs_tesseract
    def test_real_tesseract_fallback_boxes_and_lines(self):
        with self.failing(), self.assertLogs("reseen.ocr", "WARNING"):
            result = ocr.OCREngine("auto").extract(self.img)
        self.assertEqual(result.engine, "tesseract")
        self.assert_boxes(result.words, self.boxes)
        for text in PLACED:
            self.assertIn(text, result.text)

    def test_mode_selection(self):
        with (patch.object(ocr.windows_ocr, "available", return_value=True),
              patch.object(ocr, "TESSERACT_READY", True)):
            for mode, active in (("auto", "windows"), ("windows", "windows"),
                                 ("tesseract", "tesseract")):
                with patch.dict(os.environ, {"RESEEN_OCR": mode}):
                    self.assertEqual(ocr.OCREngine().active_engine, active)
            with self.assertLogs("reseen.ocr", "WARNING"):
                self.assertEqual(ocr.OCREngine("nonsense").mode, "auto")
        with (patch.object(ocr.windows_ocr, "available", return_value=False),
              patch.object(ocr, "TESSERACT_READY", True)):
            self.assertEqual(ocr.OCREngine("auto").active_engine, "tesseract")
            self.assertIsNone(ocr.OCREngine("windows").active_engine)


    def test_says_when_this_computer_has_no_reader(self):
        for missing, answers, tesseract, expected in (
                (False, False, False, True),    # stuck for a minute is not missing
                (True, False, False, False), (True, True, False, True), (True, False, True, True)):
            with (patch.object(ocr.windows_ocr, "missing", missing),
                  patch.object(ocr.windows_ocr, "available", return_value=answers),
                  patch.object(ocr, "TESSERACT_READY", tesseract)):
                self.assertIs(ocr.OCREngine("auto").can_read(), expected)

    @needs_windows
    def test_a_language_added_later_is_noticed(self):
        from winrt.windows.media.ocr import OcrEngine
        engine = native.WindowsOCR()
        with (patch.object(OcrEngine, "try_create_from_user_profile_languages", return_value=None),
              patch.object(OcrEngine, "try_create_from_language", return_value=None)):
            self.assertFalse(engine.available())
        self.assertTrue(engine.missing)
        self.assertFalse(engine.available())   # not asked again at once
        engine._retry_at = 0
        self.assertTrue(engine.available())
        self.assertFalse(engine.missing)


class TimeoutTests(unittest.TestCase):
    def test_hung_call_returns_pauses_and_recovers(self):
        engine = native.WindowsOCR(timeout=0.2)
        release = threading.Event()
        self.addCleanup(release.set)
        img = Image.new("RGB", (50, 50))
        with patch.object(engine, "_recognize", lambda _img: release.wait(30)):
            started = time.monotonic()
            with self.assertRaisesRegex(native.WindowsOCRError, "timed out"):
                engine.recognize(img)
            with self.assertRaisesRegex(native.WindowsOCRError, "paused"):
                engine.recognize(img)
            self.assertLess(time.monotonic() - started, 5)
        # The stuck thread is still blocked: a new one must serve the next call.
        engine._retry_at = 0
        engine.timeout = 10
        with patch.object(engine, "_recognize", lambda _img: ("ok", [])):
            self.assertEqual(engine.recognize(img), ("ok", []))

    def test_unexpected_errors_are_wrapped(self):
        engine = native.WindowsOCR()
        with patch.object(engine, "_recognize", side_effect=OSError("boom")):
            with self.assertRaisesRegex(native.WindowsOCRError, "boom"):
                engine.recognize(Image.new("RGB", (50, 50)))


class ImportTests(unittest.TestCase):
    def test_import_and_use_without_winrt(self):
        script = (
            "import sys; sys.modules['winrt'] = None\n"
            "import ocr\n"
            "from PIL import Image\n"
            "assert ocr.OCREngine('windows').active_engine is None\n"
            "assert ocr.OCREngine('windows').extract(Image.new('RGB', (9, 9))).engine is None\n"
        )
        done = subprocess.run([sys.executable, "-c", script], cwd=DAEMON,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
