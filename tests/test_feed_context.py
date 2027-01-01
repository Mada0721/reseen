"""The title of a public video is not the title of a sign-in page, and the page around it counts."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from test_recall import WithMemory, db_module, find
from api.routes import captures
from api.routes.ingest import IngestRequest, ingest
import embeddings
import privacy
from feed_identity import public_page

VIDEO = "https://www.youtube.com/watch?v=12345678901"
WATCHED = "https://www.youtube.com/watch?v=ABCDEFGHIJK"


class FeedContext(WithMemory):
    def setUp(self):
        super().setUp()
        for module in (db_module, captures, privacy):
            self.enterContext(patch.object(module, "db", self.db))
        self.enterContext(patch.object(embeddings, "embed_text", return_value=None))
        self.enterContext(patch.object(embeddings, "embed_chunks", return_value=[]))
        self.clock = 1775000000

    def save(self, title, url=VIDEO, seen_on=None, app_name="Browser", **metadata):
        self.clock += 1
        kind = "post" if "x.com" in url else "recommendation"
        result = ingest(IngestRequest(content="YouTube recommendation\n" + title, title=title, url=url,
                                      app_name=app_name, timestamp=self.clock,
                                      metadata={"exposure": kind, "seen_on": seen_on, **metadata}),
                        SimpleNamespace(state=SimpleNamespace(auth_role="ingest")))
        return self.db.get_capture(result["capture_id"]) if result["ok"] else None

    def test_public_items_with_everyday_words_are_kept_and_found(self):
        for title, url in [("Banksy in ten works", VIDEO), ("Inside a bank vault", VIDEO),
                           ("Secure your bike with a knot", "https://x.com/studio/status/456"),
                           ("Why login pages look alike", "https://www.youtube.com/watch?v=12345678902")]:
            row = self.save("YouTube recommendation \u00b7 " + title, url)
            self.assertIsNotNone(row, title)
            hits, _ = find.by_words(title, "text", 5)
            self.assertIn(url, [hit["url"] for hit in hits], title)

    def test_real_sign_in_and_bank_pages_stay_refused(self):
        for title, url in [("My bank - accounts", "https://bank.example/accounts"),
                           ("Login", "https://x.com/i/flow/login"), ("Sign in - YouTube", "https://www.youtube.com/signin"),
                           ("Secure payment", "https://shop.example/watch?v=12345678901"),
                           ("Bank login", "https://www.youtube.com.bank.example/watch?v=12345678901"),
                           ("Bank login", "https://user@www.youtube.com/watch?v=12345678901")]:
            self.assertIsNone(self.save(title, url), url)
        # The screen of a browser keeps its rule, whatever address was read in its bar.
        for app in ("chrome", "chrome.exe", "msedge.exe"):
            self.assertFalse(privacy.privacy_engine.should_capture(app, "Bank login", VIDEO)[0], app)

    def test_exclusions_of_the_person_apply_to_public_items(self):
        with patch.object(self.db, "get_privacy_zones", return_value=[{"type": "keyword", "pattern": "banksy"}]):
            self.assertIsNone(self.save("Banksy in ten works"))
        with patch.object(self.db, "get_privacy_zones", return_value=[{"type": "url", "pattern": "youtube.com"}]):
            self.assertIsNone(self.save("Green motor"))

    def test_the_video_being_watched_is_kept_with_the_card(self):
        row = self.save("Green motor", seen_on={"url": WATCHED, "title": "How AI works", "video_id": "forged", "more": 1})
        self.assertEqual(json.loads(row["source_metadata"])["seen_on"],
                         {"url": WATCHED, "title": "How AI works", "video_id": "ABCDEFGHIJK"})
        # The page is not the item: it is neither its address nor its text.
        self.assertEqual(row["url"], VIDEO)
        self.assertNotIn("AI", row["ocr_text"])

    def test_the_page_counts_like_any_page(self):
        for page in ({"url": "https://x.com/home", "title": "Login to X"},
                     {"url": "https://bank.example/", "title": "Accounts"}):
            zones = [{"type": "url", "pattern": "bank.example"}]
            with patch.object(self.db, "get_privacy_zones", return_value=zones):
                self.assertIsNone(self.save("Green motor", seen_on=page), page)
        with patch.object(self.db, "get_privacy_zones", return_value=[{"type": "keyword", "pattern": "surprise"}]):
            self.assertIsNone(self.save("Green motor", seen_on={"url": WATCHED, "title": "A surprise party"}))
        # A video or a search with such a word is a public page too.
        for page in ({"url": WATCHED, "title": "Banksy in ten works"},
                     {"url": "https://www.youtube.com/results?search_query=secure+knot", "title": "secure knot"}):
            row = self.save("Green motor", seen_on=page)
            self.assertEqual(json.loads(row["source_metadata"])["seen_on"]["url"], page["url"])
        # "bank" is an excluded address by default: the search is forgotten, the card stays.
        row = self.save("Green motor", seen_on={"url": "https://www.youtube.com/results?search_query=banksy", "title": "banksy"})
        self.assertNotIn("banksy", row["source_metadata"])

    def test_a_secret_or_an_unreadable_page_leaves_the_card_alone(self):
        secret = "sk-proj-" + "a1B2c3D4e5F6g7H8" * 3
        for page in ({"url": "https://www.youtube.com/results?search_query=" + secret, "title": secret},
                     {"url": "http://[", "title": "x"}, {"url": "file:///c:/a"}, "text", {"title": "x"}, None):
            row = self.save("Green motor", seen_on=page)
            self.assertIsNotNone(row, page)
            self.assertNotIn("seen_on", json.loads(row["source_metadata"]))
            self.assertNotIn(secret, json.dumps(row, default=str))

    def test_only_items_and_searches_are_public(self):
        for url in (VIDEO, "https://youtu.be/12345678901", "https://x.com/a/status/12",
                    "https://www.youtube.com/results?search_query=bank", "https://x.com/search?q=bank"):
            self.assertTrue(public_page(url), url)
        for url in ("", None, "http://[", "https://x.com/i/flow/login", "https://x.com/messages", "https://www.youtube.com/",
                    "https://accounts.google.com/watch?v=12345678901", "http://www.youtube.com/results?q=1"):
            self.assertFalse(public_page(url), url)


if __name__ == "__main__":
    unittest.main()
