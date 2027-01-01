"""Images from an authorized feed follow the same lifetime as the displayed link."""
import base64
import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_recall import WithMemory, db_module, config_module, find
from api.routes import captures
from api.routes.ingest import IngestRequest, ingest
from ocr import OCRResult, ocr_engine
from PIL import Image
import embeddings
import feed_picture
import privacy
import vault
import visual_search

ROOT = Path(__file__).resolve().parents[1]


def jpeg(size=(160, 90)):
    content = io.BytesIO()
    Image.new("RGB", size, "#009933").save(content, format="JPEG")
    return base64.b64encode(content.getvalue()).decode("ascii")


class FeedPicture(WithMemory):
    def setUp(self):
        super().setUp()
        self.folder = self.root / "captures"
        self.folder.mkdir()
        for module, name, value in [(db_module, "db", self.db), (captures, "db", self.db),
                                    (privacy, "db", self.db), (db_module, "CAPTURES_DIR", self.folder),
                                    (config_module, "CAPTURES_DIR", self.folder)]:
            self.enterContext(patch.object(module, name, value))
        self.settings = self.enterContext(patch.dict(config_module.config._data, {
            "feed_pictures_enabled": True, "capture_enabled": False, "clipboard_enabled": False}))
        self.ocr = self.enterContext(patch.object(ocr_engine, "extract", return_value=OCRResult(engine="windows")))
        self.index = self.enterContext(patch.object(visual_search, "enqueue"))
        self.enterContext(patch.object(embeddings, "embed_text", return_value=None))
        self.enterContext(patch.object(embeddings, "embed_chunks", return_value=[]))
        self.bounds = dict(left=10, top=20, right=170, bottom=110, viewportWidth=800, viewportHeight=600, scale=1)
        self.picture = {"item_key": "youtube:12345678901", "bounds": self.bounds, "jpeg": jpeg()}

    def save(self, role="ingest", **changes):
        data = dict(content="The little green motor in a workshop", title="Green motor",
                    url="https://www.youtube.com/watch?v=12345678901", timestamp=1775000000,
                    metadata={"item_key": "youtube:12345678901", "exposure": "recommendation"},
                    feed_picture=self.picture)
        result = ingest(IngestRequest(**{**data, **changes}), SimpleNamespace(state=SimpleNamespace(auth_role=role)))
        return self.db.get_capture(result["capture_id"]) if result["ok"] else None

    def any_site(self, url="https://www.shop.example/p/blue-mug-482100123456789", **changes):
        key = "web:" + url
        data = dict(content="Displayed\nThe little blue mug from the workshop", title="Blue mug", url=url, tags=["web", "item"],
                    metadata={"item_key": key, "exposure": "post"}, feed_picture={**self.picture, "item_key": key})
        return self.save(**{**data, **changes})

    def test_an_item_of_any_site_keeps_its_picture_with_its_own_address(self):
        row = self.any_site()     # its number is as long as a card number and is not one
        self.assertTrue(row["image_path"])
        self.assertEqual(json.loads(row["source_metadata"])["item_key"], "web:" + row["url"])
        hits, _ = find.by_words("little blue mug", "text", 5)
        self.assertEqual([hit["url"] for hit in hits], [row["url"]])
        # A link of such a site may lead to a video: it joins the other appearances of that video.
        video = "https://www.youtube.com/watch?v=12345678901"
        self.assertTrue(self.any_site(video, metadata={"item_key": "youtube:12345678901", "exposure": "post"}, feed_picture=self.picture)["image_path"])

    def test_a_picture_is_refused_without_the_exact_key_of_its_item(self):
        url = "https://www.shop.example/p/blue-mug-1234"
        for metadata, picture in [({"item_key": "web:" + url + "5", "exposure": "post"}, self.picture),
                                  ({"item_key": "web:" + url, "exposure": "post"}, {**self.picture, "item_key": "web:" + url + "5"}),
                                  ({"item_key": "web:" + url, "exposure": "recommendation"}, {**self.picture, "item_key": "web:" + url}),
                                  ({"exposure": "post", "link": "page"}, {**self.picture, "item_key": None})]:
            self.clock = getattr(self, "clock", 1775000000) + 1
            row = self.any_site(url, metadata=metadata, feed_picture=picture, timestamp=self.clock)
            self.assertEqual(row["image_path"], "", metadata)

    def test_an_item_that_must_stay_private_is_not_kept(self):
        card = "4111111111111111"
        self.assertIsNone(self.any_site(f"https://www.shop.example/p/{card}"))
        self.assertIsNone(self.any_site(content=f"Displayed\nPaid with {card} at the shop"))
        self.assertIsNone(self.any_site("https://www.my-bank.example/p/loan-1234"))
        with patch.object(self.db, "get_privacy_zones", return_value=[{"type": "url", "pattern": "shop.example"}]):
            self.assertIsNone(self.any_site())
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_confirmed_picture_is_encrypted_searchable_and_deleted_with_its_source(self):
        row = self.save()
        self.assertTrue(row["image_path"])
        path = Path(row["image_path"])
        self.assertEqual(self.folder, path.parent)
        self.assertTrue(path.read_bytes().startswith(vault.SEALED))
        self.assertNotIn(self.picture["jpeg"], row["source_metadata"])
        self.assertEqual(json.loads(row["source_metadata"])["picture_bounds_css"], self.bounds)
        self.assertFalse(self.settings["capture_enabled"])
        self.index.assert_called_once_with(row["id"])
        body = captures.get_capture_thumbnail(row["id"]).body
        with Image.open(io.BytesIO(body)) as image:
            self.assertEqual(image.size, (160, 90))
            self.assertGreater(image.getpixel((40, 40))[1], 120)
        self.assertIsNone(self.save())
        self.assertEqual(list(self.folder.iterdir()), [path])
        self.db.delete_capture(row["id"])
        self.assertFalse(path.exists())

    def test_a_post_with_a_real_number_is_kept_and_a_card_in_it_is_not(self):
        number = "1873429871234567890"
        post = dict(url=f"https://x.com/studio/status/{number}", feed_picture={**self.picture, "item_key": "x:" + number},
                    metadata={"item_key": "x:" + number, "exposure": "post", "seen_on": {"url": "https://x.com/home", "title": "Home / X"}})
        row = self.save(**post)
        self.assertEqual(row["url"], post["url"])
        self.assertTrue(row["image_path"])
        for change in ({"content": "Pay with 4111 1111 1111 1111 in the workshop"}, {"title": "4111111111111111"},
                       {"metadata": {**post["metadata"], "item_key": "x:4111111111111111"}},
                       {"metadata": {**post["metadata"], "note": number}}):
            self.assertIsNone(self.save(**{**post, "url": post["url"].replace("7890", "7891"), **change}), change)

    def test_words_on_the_picture_are_found_and_never_without_it(self):
        self.ocr.return_value = OCRResult(text="GREEN DIAGRAM EXPLAINED", engine="windows")
        with patch.object(feed_picture, "protect", side_effect=lambda image, result, *_, **__:
                          SimpleNamespace(img=image, text=result.text)):
            row = self.save()
            self.assertEqual(row["ocr_text"], "The little green motor in a workshop\nGREEN DIAGRAM EXPLAINED")
            with patch.object(db_module, "db", self.db):
                hits, _ = find.by_words("diagram explained", "text", 5)
            self.assertEqual([hit["url"] for hit in hits], [row["url"]])
            # Pictures refused on the desktop: their words are not kept either.
            self.settings["feed_pictures_enabled"] = False
            self.assertNotIn("DIAGRAM", self.save(timestamp=1775000001)["ocr_text"])
            self.settings["feed_pictures_enabled"] = True
            # A zone of the person withdraws the picture and its words, not the item.
            with patch.object(self.db, "get_privacy_zones", return_value=[{"type": "keyword", "pattern": "diagram"}]):
                kept = self.save(timestamp=1775000002)
            self.assertFalse(kept["image_path"])
            self.assertNotIn("DIAGRAM", kept["ocr_text"])

    def test_a_late_picture_joins_its_item_and_never_brings_back_a_forgotten_one(self):
        late = {**self.picture, "completes": True}
        self.assertIsNone(self.save(feed_picture=late))
        row = self.save(feed_picture=None)
        self.assertFalse(row["image_path"])
        self.ocr.return_value = OCRResult(text="GREEN DIAGRAM", engine="windows")
        with patch.object(feed_picture, "protect", side_effect=lambda image, result, *_, **__:
                          SimpleNamespace(img=image, text=result.text)):
            self.assertIsNone(self.save(feed_picture=late, timestamp=1775000001))
            done = self.save(feed_picture=late)
        self.assertEqual(done["id"], row["id"])
        self.assertTrue(Path(done["image_path"]).is_file())
        self.assertEqual(json.loads(done["source_metadata"])["picture_bounds_css"], self.bounds)
        with patch.object(db_module, "db", self.db):
            self.assertEqual([hit["id"] for hit in find.by_words("diagram", "text", 5)[0]], [row["id"]])
        self.index.assert_called_once_with(row["id"])
        # Once only, and nothing after a deletion.
        self.assertIsNone(self.save(feed_picture=late))
        self.assertEqual(len(list(self.folder.iterdir())), 1)
        self.db.delete_capture(row["id"])
        self.assertIsNone(self.save(feed_picture=late))
        self.assertFalse(list(self.folder.iterdir()))

    def test_a_secret_on_the_picture_never_reaches_the_text(self):
        secret = "sk-proj-" + "a1B2c3D4e5F6g7H8" * 3
        self.ocr.return_value = OCRResult(text="API key " + secret, engine="windows")
        row = self.save()
        self.assertNotIn(secret, row["ocr_text"] + row["source_metadata"])
        self.assertTrue(row["ocr_text"].startswith("The little green motor"))

    def test_no_opt_in_invalid_images_and_different_sources_keep_only_text(self):
        self.settings["feed_pictures_enabled"] = False
        self.assertFalse(self.save()["image_path"])
        self.settings["feed_pictures_enabled"] = True
        for i, changes in enumerate([
            {"role": "app"}, {"source_type": "youtube"}, {"metadata": {}},
            {"url": "https://example.com/12345678901"},
            {"feed_picture": {**self.picture, "item_key": "youtube:12345678900"}},
            {"feed_picture": {**self.picture, "bounds": {**self.bounds, "top": -1}}},
            {"feed_picture": {**self.picture, "jpeg": "bad-data"}},
            {"feed_picture": {**self.picture, "jpeg": jpeg((409, 120))}},
        ]):
            self.assertFalse(self.save(timestamp=1775000001 + i, **changes)["image_path"])
        self.ocr.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_failed_ocr_and_permission_change_during_ocr_leave_no_pixels(self):
        self.ocr.return_value = OCRResult()
        self.assertFalse(self.save()["image_path"])
        def revoke(_):
            self.settings["feed_pictures_enabled"] = False
            return OCRResult(engine="windows")
        self.ocr.side_effect = revoke
        self.assertFalse(self.save(timestamp=1775000001)["image_path"])
        self.assertFalse(self.settings["feed_pictures_enabled"])
        self.assertFalse(list(self.folder.iterdir()))
        self.index.assert_not_called()

    def test_pause_during_processing_blocks_the_whole_item(self):
        with patch.object(privacy.privacy_engine, "_private_mode", False):
            def pause(_):
                privacy.privacy_engine._private_mode = True
                return OCRResult(engine="windows")
            self.ocr.side_effect = pause
            self.assertIsNone(self.save())
        self.assertFalse(list(self.folder.iterdir()))
        self.index.assert_not_called()

    @unittest.skipUnless(visual_search.model_ready(), "Optional SigLIP model is absent")
    def test_two_identically_named_cards_reopen_the_right_source_after_reloading_index(self):
        import benchmark_visual_search as scenes
        self.settings["visual_search_enabled"] = True
        self.enterContext(patch.object(visual_search, "db", self.db))
        encoder = visual_search.SiglipEncoder()
        self.enterContext(patch.object(visual_search, "encoder", encoder))
        indexer = visual_search.VisualIndexer(encoder, visual_search.VectorIndex())
        self.addCleanup(indexer.stop)
        drawings = (scenes.sunset, scenes.blue_diagram)
        images = [scenes.render(draw, 3, False) for draw in drawings]
        documents = {}
        if os.environ.get("RESEEN_TEST_CHROMIUM") == "1":
            for i, image in enumerate(images, start=1):
                image.save(self.root / (str(i) * 11 + ".png"))
            electron = os.environ.get("RESEEN_ELECTRON") or ROOT / "ui/node_modules/electron/dist/electron.exe"
            script = ROOT / "browser-extension/tests/chromium-feed.cjs"
            subprocess.run([electron, script], env=dict(os.environ, RESEEN_TEST_SCENES=str(self.root)),
                           check=True, timeout=40, creationflags=subprocess.CREATE_NO_WINDOW)
            messages = json.loads((self.root / "messages.json").read_text("utf8"))
            documents = {doc["url"]: doc for doc in messages}
            self.assertEqual(len(documents), 3)
            self.assertEqual(len({doc["title"] for doc in messages}), 1)
            blocked = documents["https://www.youtube.com/watch?v=33333333333"]
            self.assertNotIn("feed_picture", blocked)
            text_only = self.save(**blocked, feed_picture=None)
            self.assertIsNotNone(text_only, blocked)
            self.assertFalse(text_only["image_path"])
        targets = []
        for i, draw in enumerate(drawings):
            video = str(i + 1) * 11
            url = "https://www.youtube.com/watch?v=" + video
            if documents:
                row = self.save(**documents[url])
            else:
                key = "youtube:" + video
                jpeg_data = io.BytesIO()
                images[i].thumbnail((384, 384))
                images[i].save(jpeg_data, format="JPEG", quality=82)
                picture = dict(self.picture, item_key=key, jpeg=base64.b64encode(jpeg_data.getvalue()).decode())
                row = self.save(url=url, feed_picture=picture, metadata=dict(item_key=key, exposure="recommendation"))
            self.assertIsNotNone(row, url)
            self.assertTrue(indexer.index_one(row["id"]))
            targets.append((row["id"], url, draw))
        # A fresh index reads the persisted embeddings. No title disambiguates these items.
        self.enterContext(patch.object(visual_search, "index", visual_search.VectorIndex()))
        selected, expected = [], []
        for capture_id, url, draw in targets:
            original = images[drawings.index(draw)]
            w, h = original.size
            crop = original.crop((w // 10, h // 10, w * 9 // 10, h * 9 // 10))
            similar = visual_search.similar(crop, limit=2)
            self.assertTrue(similar)
            self.assertEqual(similar[0]["url"], url)
            selected.append(captures.get_capture(similar[0]["id"]))
            expected.append(url)
            for clue in scenes.SCENES[draw]:
                hits = visual_search.search(clue, limit=2)
                self.assertTrue(hits, clue)
                self.assertEqual((hits[0]["id"], hits[0]["url"]), (capture_id, url), clue)
                selected.append(captures.get_capture(hits[0]["id"]))
                expected.append(url)
        result = subprocess.run(["node", ROOT / "ui/tests/reopen.js"], input=json.dumps(selected),
                                capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), expected)
        self.db.delete_capture(targets[0][0])
        self.assertNotIn(targets[0][1], [row["url"] for row in visual_search.search("a sunset over the sea")])

    @unittest.skipUnless(visual_search.model_ready(), "Optional SigLIP model is absent")
    def test_same_thumbnail_different_sources_with_a_misspelled_clue(self):
        import benchmark_visual_search as scenes
        self.settings["visual_search_enabled"] = True
        self.enterContext(patch.object(visual_search, "db", self.db))
        encoder = visual_search.SiglipEncoder()
        self.enterContext(patch.object(visual_search, "encoder", encoder))
        indexer = visual_search.VisualIndexer(encoder, visual_search.VectorIndex())
        self.addCleanup(indexer.stop)
        image = scenes.render(scenes.sunset, 3, False)
        image.thumbnail((384, 384))
        data = io.BytesIO()
        image.save(data, format="JPEG", quality=82)
        encoded = base64.b64encode(data.getvalue()).decode()
        names = ["Artemis", "Borealis", "Cassini", "Discovery", "Europa", "Falcon",
                 "Galileo", "Hubble", "Jupiter", "Kepler", "Mercury", "Neptune"]
        targets = {}
        for i, name in enumerate(names):
            video = f"X{i:010d}"
            key = "youtube:" + video
            url = "https://www.youtube.com/watch?v=" + video
            row = self.save(title="Launch " + name, url=url, timestamp=1775000000 + i,
                            feed_picture=dict(self.picture, item_key=key, jpeg=encoded),
                            metadata=dict(item_key=key, exposure="recommendation"))
            self.assertTrue(indexer.index_one(row["id"]))
            targets[name] = url
        self.enterContext(patch.object(visual_search, "index", visual_search.VectorIndex()))
        w, h = image.size
        crop = image.crop((w // 10, h // 10, 9 * w // 10, 9 * h // 10))
        baseline = visual_search.similar(crop)
        self.assertEqual({r["url"] for r in baseline}, set(targets.values()))
        self.assertEqual(sum(baseline[0]["url"] == url for url in targets.values()), 1)
        earlier = visual_search.similar(crop, start_ts=1775000002, end_ts=1775000004)
        self.assertEqual({r["url"] for r in earlier}, {targets[name] for name in names[2:5]})
        self.assertEqual(visual_search.similar(crop, exclude_sites=["youtube.com"]), [])
        for name, url in targets.items():
            typo = name[:2] + name[3:]
            top = visual_search.similar(crop, limit=1, query=typo)[0]
            self.assertEqual(top["url"], url, typo)
            self.assertEqual(top["approximate"], [typo.lower()])
