"""What is scrolled past must be kept, once."""
import random
import sys
import threading
import time
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import _isolated  # noqa: F401  (never the real memory)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
from capture import screen_capture
from capture_queue import CaptureQueue
from scroll import ScrollFollower, signatures

WIDTH, HEIGHT, LENGTH = 1500, 800, 7000


def long_page():
    rng, font = random.Random(1), ImageFont.load_default(16)
    page = Image.new("L", (WIDTH, LENGTH), 255)
    draw = ImageDraw.Draw(page)
    for y in range(20, LENGTH - 20, 26):
        draw.text((420, y), " ".join(str(rng.randint(100, 99999)) for _ in range(18)), font=font, fill=0)
    return page


class ScrollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = long_page()
        cls.side = Image.new("L", (400, HEIGHT), 255)
        draw = ImageDraw.Draw(cls.side)
        for y in range(20, HEIGHT - 20, 50):
            draw.text((20, y), f"menu {y}", font=ImageFont.load_default(16), fill=0)

    def view(self, top):
        image = self.page.crop((0, top, WIDTH, top + HEIGHT))
        image.paste(self.side, (0, 0))  # stays in place while the rest moves
        return image

    def scroll(self, follower, tops, start=0.0):
        """The positions kept, looking every tenth of a second."""
        kept, where = [], {}
        for i, top in enumerate(tops):
            image = self.view(top)
            where[id(image)] = (top, image)
            kept += [where[id(picture)][0] for picture in follower.look("page", image, start + i / 10)]
        return kept

    def test_nothing_scrolled_past_is_missed_and_going_back_keeps_nothing(self):
        end = LENGTH - HEIGHT
        for speed in (50, 240, 480, 760):
            with self.subTest(speed=speed):
                follower = ScrollFollower()
                follower.keep("page", signatures(self.view(0)))
                down = [*range(0, end, speed), *[end] * 3]
                kept = self.scroll(follower, down)
                seen = np.zeros(LENGTH, bool)
                for top in [0, *kept]:
                    seen[top:top + HEIGHT] = True
                self.assertGreater(seen.mean(), 0.98)
                self.assertLess(len(kept), 22)
                self.assertEqual(self.scroll(follower, down[::-1], 60), [])

    def test_more_than_a_screen_between_two_looks_is_a_jump(self):
        follower = ScrollFollower()
        follower.keep("page", signatures(self.view(0)))
        seen = []
        for i, top in enumerate((0, 200, 200, 2400, 4800, 4800)):
            follower.look("page", self.view(top), i / 10)
            seen.append(follower.jumped)
        self.assertEqual(seen, [False, False, False, True, True, False])

    def test_a_video_is_not_a_scroll(self):
        follower, noise = ScrollFollower(), np.random.default_rng(3)
        follower.keep("page", signatures(self.view(0)))
        for i in range(30):
            image = self.view(0)
            image.paste(Image.fromarray(noise.integers(0, 255, (700, 1000), np.uint8).repeat(1, 0)), (420, 50))
            self.assertEqual(follower.look("page", image, i / 10), [])

    def test_new_content_that_stays_is_kept_without_waiting_for_the_timer(self):
        follower = ScrollFollower()
        follower.keep("page", signatures(self.view(0)))
        self.assertEqual(self.scroll(follower, [0, 4000, 4000, 4000]), [4000])


class QueueTests(unittest.TestCase):
    def test_pictures_wait_in_order_and_a_failure_stops_nothing(self):
        seen, done = [], threading.Event()

        def read(img, number):
            time.sleep(0.02)
            seen.append((number, img.getpixel((0, 0))))
            if number == 2:
                raise ValueError("unreadable")
            if number == 5:
                done.set()
        queue = CaptureQueue(read)
        queue.start()
        started = time.monotonic()
        with self.assertLogs("reseen.queue", "ERROR"):
            for number in range(6):
                self.assertTrue(queue.put(Image.new("RGB", (40, 40), (number, 0, 0)), number=number))
            self.assertLess(time.monotonic() - started, 0.1)
            self.assertTrue(done.wait(5))
        self.assertEqual(seen, [(n, (n, 0, 0)) for n in range(6)])

    def test_pictures_of_the_same_second_do_not_overwrite_each_other(self):
        self.assertNotEqual(screen_capture.file_name(100, 0), screen_capture.file_name(100, 0))


if __name__ == "__main__":
    unittest.main()
