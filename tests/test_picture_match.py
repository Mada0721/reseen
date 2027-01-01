"""A visual suggestion must earn its location independently of its rank."""
import _isolated  # noqa: F401  (never the real memory)
import sys
import unittest
from pathlib import Path
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
from picture_match import locate


class PictureMatch(unittest.TestCase):
    def test_flat_or_unrelated_images_are_not_evidence(self):
        flat = Image.new("RGB", (320, 180), "red")
        self.assertIsNone(locate(flat, flat))
        self.assertIsNone(locate(flat, self.tile()))
        self.assertIsNone(locate(self.tile(), self.tile().transpose(Image.Transpose.FLIP_LEFT_RIGHT)))

    def tile(self):
        image = Image.new("RGB", (160, 90), "blue")
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 45, 80), "gold")
        draw.ellipse((50, 30, 140, 80), "red")
        return image

    def test_find_off_center_rescaled_fragment(self):
        frame = Image.new("RGB", (640, 360), "white")
        frame.paste(self.tile(), (351, 78))
        found = locate(self.tile().resize((320, 180)), frame)
        self.assertIsNotNone(found)
        for actual, expected in zip(found, [351/640, 78/360, 511/640, 168/360]):
            self.assertAlmostEqual(actual, expected, delta=.025)
