"""A text read in the browser shows the picture of the screen at that moment, and never another one."""
import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import _isolated  # noqa: F401
sys.path.insert(0, str(ROOT / "daemon"))

from api.models import RecallRequest
from api.routes.captures import get_capture
from api.routes.recall import recall_search
from db import db

RECIPES = "https://www.bakery.example/recipes"
HOME = "https://www.youtube.com/"
VIDEO = "https://www.youtube.com/watch?v=12345678901"
TITLE = "first time ever in JAPAN | shopping, eating and matcha"


class LentPicture(unittest.TestCase):
    def setUp(self):
        db.purge_all()
        self.now, self.count = int(time.time()) - 3600, 0

    def add(self, source, title, url, text="", at=0, image="", metadata=None):
        self.count += 1
        return db.insert_capture({"timestamp": self.now + at, "app_name": "Browser" if source == "browser" else "chrome",
                                  "window_title": title, "url": url, "ocr_text": text, "source": source, "image_path": image,
                                  "image_hash": f"{self.id()}-{self.count}", "source_metadata": metadata and json.dumps(metadata)})

    def screen(self, url=RECIPES, title="Recipes | Bakery - Google Chrome", text="Northern lights cookies", at=3, image="a.webp"):
        return self.add("screen", title, url, text, at, image)

    def page(self, url=RECIPES):
        return self.add("browser", "Recipes | Bakery", url, "Northern lights iced sugar cookies")

    def item(self, seen=None):
        return self.add("browser", f"YouTube recommendation · {TITLE}", VIDEO, f"YouTube recommendation\n{TITLE}", metadata={
            "exposure": "recommendation", "item_key": "youtube:12345678901", **({"seen_on": {"url": seen}} if seen else {})})

    def lent(self, capture_id):
        return get_capture(capture_id).get("picture_id")

    def test_the_text_of_a_page_shows_the_nearest_picture_of_that_page_in_the_results_and_once_open(self):
        text = self.page()
        self.screen(at=-200)
        self.screen(url="https://www.bakery.example/shop", at=1)
        near = self.screen(url="https://bakery.example/recipes?utm_source=letter", at=5)
        found = {r.id: r.picture_id for r in recall_search(RecallRequest(query="northern lights cookies")).results}
        self.assertEqual(found[text], near)
        self.assertIsNone(found[near])
        self.assertEqual(self.lent(text), near)

    def test_nothing_is_lent_from_another_page_time_or_a_hidden_deleted_or_pictureless_capture(self):
        text = self.page()
        self.screen(url="https://www.bakery.example/recipes/42")
        self.screen(at=3000)
        self.screen(image="")
        hidden, deleted = self.screen(), self.screen()
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (hidden,))
        self.assertEqual(self.lent(text), deleted)
        db.delete_capture(deleted)
        self.assertIsNone(self.lent(text))

    def test_an_item_shows_the_list_it_was_in_only_when_its_title_can_be_read_there(self):
        # As YouTube sends it: without the page that listed it.
        item, placed = self.item(), self.item(HOME)
        self.screen(HOME, "YouTube - Google Chrome", "Top songs, piano playlist for the winter", 1)
        self.screen("https://news.example/", "News - Google Chrome", TITLE, 1)
        self.screen("https://notyoutube.com/", "Copy - Google Chrome", TITLE, 1)
        self.screen(HOME, "YouTube - Google Chrome", TITLE, 120)
        self.assertIsNone(self.lent(item))
        self.screen("https://www.youtube.com/results?search_query=japan", "japan - YouTube - Google Chrome", TITLE, 6)
        self.assertIsNone(self.lent(placed))
        shown = self.screen(HOME, "YouTube - Google Chrome", "Sponsored First time ever in JAPAN I shopping, eating and ma... 2.2M views", 4)
        self.assertEqual([self.lent(item), self.lent(placed)], [shown, shown])

    def test_an_unread_address_bar_falls_back_to_the_title_for_a_page_only(self):
        text, item = self.page(), self.item()
        self.screen(None, "YouTube - Google Chrome", TITLE)
        screen = self.screen(None)
        self.assertEqual(self.lent(text), screen)
        self.assertIsNone(self.lent(item))

    def test_what_has_its_own_picture_keeps_it_and_damaged_metadata_lends_nothing_wrong(self):
        own = self.add("browser", "Recipes | Bakery", RECIPES, "Northern lights", image="own.webp")
        self.screen()
        self.assertIsNone(self.lent(own))
        broken = self.item()
        with db.conn() as c:
            c.execute("UPDATE captures SET source_metadata='{\"exposure\":\"post\",\"seen_on\":3}' WHERE id=?", (broken,))
        self.assertIsNone(self.lent(broken))

    def test_a_large_memory_does_not_slow_the_results(self):
        text = self.page()
        near = self.screen()
        with db.conn() as c:
            c.executemany("INSERT INTO captures(timestamp,app_name,window_title,url,ocr_text,source,image_path,image_hash) "
                          "VALUES (?,'chrome','Other','https://other.example/','text','screen','x',hex(randomblob(9)))",
                          [(self.now - 700 - i * 5,) for i in range(5000)])
        began = time.perf_counter()
        for _ in range(30):
            self.assertEqual(self.lent(text), near)
        self.assertLess(time.perf_counter() - began, 1.5)


if __name__ == "__main__":
    unittest.main()
