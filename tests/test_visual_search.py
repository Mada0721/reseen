"""Visual search contracts with a fake encoder, then the real model when present."""
import hashlib
import http.server
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "daemon"))
_IMPORT_DATA = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-")
os.environ.setdefault("RESEEN_DATA", _IMPORT_DATA.name)

import config as config_module
import db as db_module
import idle as idle_module
import model_store
import visual_search as visual

COLORS = {"rouge": (255, 0, 0), "vert": (0, 255, 0), "bleu": (0, 0, 255)}


class FakeEncoder:
    """An image is its mean colour; a text is the colour it names, or nothing."""
    images = 0

    def encode_screen(self, image, boxes=None):
        return np.atleast_2d(self.encode_image(image))

    def encode_image(self, image):
        self.images += 1
        return visual._unit(np.asarray(image.convert("RGB"), dtype=np.float32).mean((0, 1)))

    def query_vector(self, query):
        return np.array(COLORS.get(query, (0, 0, 0)), dtype=np.float32) / 255 * 0.1


class VisualTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.captures = self.root / "captures"
        self.captures.mkdir()
        self.settings = {"visual_search_enabled": True, "pause_on_battery": False}
        for target, name, value in (
                (db_module, "DB_PATH", self.root / "memory.db"),
                (db_module, "CAPTURES_DIR", self.captures),
                (visual, "model_ready", lambda: True),
                (visual.config, "get", lambda key, default=None: self.settings.get(key, default))):
            self._patch(target, name, value)
        self.db = db_module.Database()
        self._patch(visual, "db", self.db)
        self.encoder = FakeEncoder()
        dimensions = patch.object(visual, "DIMENSIONS", 3)
        dimensions.start()
        self.addCleanup(dimensions.stop)
        self.index = visual.VectorIndex()
        self.indexer = visual.VisualIndexer(self.encoder, self.index)
        for name in ("encoder", "index", "indexer"):
            self._patch(visual, name, getattr(self, name))
        self.addCleanup(self.indexer.stop)

    def _patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def capture(self, color="rouge", ts=100, private=0, app="chrome"):
        path = self.captures / f"{time.perf_counter_ns()}.webp"
        Image.new("RGB", (64, 36), COLORS[color]).save(path)
        capture_id = self.db.insert_capture({"timestamp": ts, "app_name": app, "url": "https://x.test",
                                             "window_title": color, "image_path": str(path),
                                             "image_hash": path.name})
        if private:
            self.hide(capture_id)
        return capture_id

    def hide(self, capture_id):
        with self.db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (capture_id,))

    def vectors(self):
        with self.db.conn() as c:
            return {row[0] for row in c.execute("SELECT capture_id FROM visual_embeddings")}

    def ids(self, *args, **kwargs):
        return [item["id"] for item in visual.search(*args, **kwargs)]


class VisualSearchContract(VisualTestCase):
    def test_storage_pressure_removes_visual_matches_even_with_a_warm_index(self):
        capture_id = self.capture("rouge")
        self.assertTrue(self.indexer.index_one(capture_id))
        self.assertIn(capture_id, self.ids("rouge"))
        self.assertGreater(self.db.drop_oldest_files("image_path", 1), 0)
        self.assertNotIn(capture_id, self.vectors())
        self.assertNotIn(capture_id, self.ids("rouge"))
        self.assertIsNotNone(self.db.get_capture(capture_id))

    def test_search_filters_time_app_private_and_deleted_captures(self):
        red, late, blue = self.capture(), self.capture(ts=900, app="Code"), self.capture("bleu")
        hidden, removed = self.capture(), self.capture()
        for capture_id in (red, late, blue, hidden, removed):
            self.assertTrue(self.indexer.index_one(capture_id))
        self.assertEqual(set(self.ids("rouge")), {red, late, hidden, removed})
        self.hide(hidden)
        self.db.delete_capture(removed)
        self.assertNotIn(removed, self.vectors())   # cascade
        # The vectors are still in memory here: the database decides.
        self.assertEqual(set(self.ids("rouge")), {red, late})
        self.assertEqual(self.ids("rouge", start_ts=500), [late])
        self.assertEqual(self.ids("rouge", end_ts=500), [red])
        self.assertEqual(self.ids("rouge", app_filter="code"), [late])
        self.assertEqual(len(self.ids("rouge", limit=1)), 1)
        item = visual.search("bleu")[0]
        self.assertEqual((item["id"], item["url"], item["has_image"]), (blue, "https://x.test", True))

    def test_a_picture_inside_a_screen_can_bring_it_back_once(self):
        whole, other = self.capture("rouge"), self.capture("rouge")
        with self.db.conn() as c:   # as an earlier version left it: one row, the screen only
            c.execute("INSERT INTO visual_embeddings(capture_id,model,embedding) VALUES(?,?,?)",
                      (other, visual.EARLIER_ID, np.array([.1, 0, 0], dtype=np.float16).tobytes()))
        self.index.rank(np.zeros(3, dtype=np.float32))   # loads what the database holds
        self.index.add(whole, np.array([[.1, 0, 0], [0, .1, 0], [0, .2, 0]], dtype=np.float32))
        ids, scores = self.index.rank(np.array([.5, 1, 0], dtype=np.float32))
        self.assertEqual(ids.tolist(), [whole, other])
        self.assertAlmostEqual(float(scores[0]), .2, places=3)
        self.assertEqual(self.indexer.scan(), 2)   # the earlier one is waiting to be redone
        self.index.add(other, np.array([[0, .3, 0]], dtype=np.float32))
        self.assertEqual(self.index.rank(np.array([0, 1, 0], dtype=np.float32))[0].tolist(), [other, whole])

    def test_photos_are_found_in_a_page_and_text_is_not(self):
        from PIL import ImageDraw
        page = Image.new("RGB", (1280, 720), "white")
        draw = ImageDraw.Draw(page)
        for y in range(40, 680, 24):
            draw.text((60, y), "Des lignes de texte ordinaires dans une page web " * 2, fill="black")
        self.assertEqual(visual.pictures.find_pictures(page), [])
        noise = np.random.default_rng(1).integers(0, 255, (20, 30, 3), dtype=np.uint8)
        page.paste(Image.fromarray(noise).resize((480, 320), Image.BICUBIC), (740, 200))
        (left, top, right, bottom), *others = visual.pictures.find_pictures(page)
        self.assertEqual(others, [])
        self.assertTrue(abs(left - 740) <= 32 and abs(top - 200) <= 32 and abs(right - 1220) <= 32 and abs(bottom - 520) <= 32)

    def test_someone_who_waits_is_not_held_back_by_the_indexing(self):
        import threading
        encoder, used = visual.SiglipEncoder(), []

        class Session:
            def __init__(self, threads):
                self.threads = threads

            def run(self, *_):
                used.append(self.threads)
                return [np.ones((1, visual.DIMENSIONS), np.float32)]
        busy, free = threading.Event(), threading.Event()
        with patch.object(visual.model_store, "open_session", side_effect=lambda path, threads: Session(threads)), \
                patch.object(encoder, "_folder", return_value=Path(".")):
            indexing = threading.Thread(target=lambda: encoder._vision.use(lambda _: busy.set() or free.wait(20)))
            indexing.start()
            self.assertTrue(busy.wait(10))
            asking = threading.Thread(target=lambda: encoder.encode_image(Image.new("RGB", (64, 64))))
            asking.start()
            asking.join(10)
            self.assertFalse(asking.is_alive())
            free.set()
            indexing.join(10)
            self.assertEqual(used, [visual.EYES_THREADS] * 2)
            encoder.encode_screen(Image.new("RGB", (64, 64)), [])
            self.assertEqual(used[2:], [visual.VISION_THREADS] * 2)

    def test_what_every_question_is_compared_with_is_made_once(self):
        asked = []

        def encode(texts):
            asked.append(len(texts))
            return np.arange(3 * len(texts), dtype=np.float32).reshape(-1, 3)
        found = []
        for _ in range(2):   # as after a restart
            encoder = visual.SiglipEncoder()
            with patch.object(encoder, "encode_text", side_effect=encode):
                found.append(encoder.query_vector("un logo"))
        np.testing.assert_array_equal(*found)
        self.assertEqual(asked, [len(visual.NEUTRAL_PROMPTS), 1, 1])
        with patch.object(visual, "MODEL_ID", "another"), patch.object(encoder, "_neutral", None), \
                patch.object(encoder, "encode_text", side_effect=encode):
            encoder.query_vector("un logo")
        self.assertEqual(asked[3:], [len(visual.NEUTRAL_PROMPTS), 1])
        with self.db.conn() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM settings WHERE key LIKE 'visual_neutral:%'").fetchone()[0], 1)

    def test_a_colour_counts_for_half_of_a_description(self):
        encoder, asked = visual.SiglipEncoder(), []
        with patch.object(encoder, "encode_text", side_effect=lambda texts: (asked.append(texts), np.ones((len(texts), 3)))[1]):
            for query in ("a green diagram", "un schéma bleu foncé", "le rouge", "a bunch of roses"):
                encoder.query_vector(query)
        self.assertEqual(asked[1:], [["a green diagram", "a diagram"], ["un schéma bleu foncé", "un schéma"],
                                     ["le rouge", "le"], ["a bunch of roses"]])

    def test_nothing_similar_returns_nothing(self):
        self.indexer.index_one(self.capture())
        self.assertEqual(self.ids("vert"), [])
        self.assertEqual(self.ids("inconnu"), [])
        self.assertEqual(self.ids("  "), [])

    def test_private_missing_and_broken_images_are_not_indexed(self):
        hidden, no_file = self.capture(private=1), self.capture()
        Path(self.db.get_capture(no_file)["image_path"]).write_bytes(b"not an image")
        text_only = self.db.insert_capture({"timestamp": 1, "ocr_text": "texte"})
        self.assertEqual(self.indexer.scan(), 1)
        for capture_id in (hidden, no_file, text_only, 9999):
            self.assertFalse(self.indexer.index_one(capture_id))
        self.assertEqual((self.vectors(), self.encoder.images), (set(), 0))
        self.indexer._queue.clear()
        self.assertEqual(self.indexer.scan(), 0)   # the broken image is not retried forever

    def test_capture_hidden_or_deleted_during_encoding_is_not_stored(self):
        for change in (self.hide, self.db.delete_capture):
            capture_id = self.capture()
            encode = self.encoder.encode_image
            with patch.object(self.encoder, "encode_image",
                              side_effect=lambda image: (change(capture_id), encode(image))[1]):
                self.assertFalse(self.indexer.index_one(capture_id))
        self.assertEqual(self.vectors(), set())

    def test_backfill_resumes_newest_first_and_new_captures_go_first(self):
        ids = [self.capture() for _ in range(4)]
        self.indexer.index_one(ids[2])
        self.assertEqual(self.indexer.scan(), 3)
        self.assertEqual(list(self.indexer._queue), [ids[3], ids[1], ids[0]])
        self.indexer.enqueue(ids[0])
        self.assertEqual(self.indexer._queue[0], ids[0])

    def test_thread_indexes_existing_and_new_captures(self):
        # Rests grow with the load of the computer: with nobody there, they are the shortest.
        self._patch(idle_module, "get_idle_seconds", lambda: 999)
        old = self.capture()
        self.assertEqual(self.ids("rouge"), [])      # empty index already in memory
        self.indexer.start()
        self.wait_for(lambda: self.vectors() == {old})
        new = self.capture()
        self.indexer.enqueue(new)
        self.wait_for(lambda: self.vectors() == {old, new})
        self.wait_for(lambda: set(self.ids("rouge")) == {old, new})

    def test_paused_or_disabled_never_encodes(self):
        self.capture()
        self.settings["private_mode"] = True
        self.assertEqual(self.indexer.pause_reason(), "private_mode")
        self.indexer.start()
        time.sleep(0.2)
        self.assertEqual(self.encoder.images, 0)
        self.settings.update(private_mode=False, pause_on_battery=True)
        battery = type("Battery", (), {"power_plugged": False, "percent": 10})
        with patch.object(idle_module.psutil, "sensors_battery", return_value=battery):
            self.assertEqual(self.indexer.pause_reason(), "battery")
        self.settings["visual_search_enabled"] = False
        self.assertEqual(self.indexer.pause_reason(), "disabled")
        self.indexer._queue.clear()
        self.indexer.enqueue(1)
        self.assertFalse(self.indexer._queue)
        self.assertEqual(self.ids("rouge"), [])

    def test_the_computer_in_use_gets_long_rests_and_a_quiet_one_short_ones(self):
        waits = []
        stop = type("Stop", (), {"is_set": lambda _: sum(waits) > 60, "wait": lambda _, s: waits.append(s)})()
        clock = [0.0]
        self._patch(idle_module.time, "monotonic", lambda: clock[0] + sum(waits))
        for idle, expected in ((0, 19), (120, idle_module.QUIET)):
            waits.clear()
            with patch.object(idle_module, "get_idle_seconds", return_value=idle), \
                    patch.object(idle_module.psutil, "sensors_battery", return_value=None):
                idle_module.rest(stop, 1.0, visual.BUSY_REST)
            self.assertAlmostEqual(sum(waits), expected, places=3)
        with patch.object(idle_module, "get_idle_seconds", side_effect=[0, 0, 120]), \
                patch.object(idle_module.psutil, "sensors_battery", return_value=None):
            waits.clear()
            idle_module.rest(stop, 1.0, visual.BUSY_REST)   # the person leaves meanwhile: the work goes on
        self.assertEqual(sum(waits), 4)
        unplugged = type("Battery", (), {"power_plugged": False})()
        with patch.object(idle_module, "get_idle_seconds", return_value=120), \
                patch.object(idle_module.psutil, "sensors_battery", return_value=unplugged):
            self.assertFalse(idle_module.at_rest())

    def test_different_scenes_at_one_address_have_independent_vectors(self):
        first, second = self.capture("rouge"), self.capture("bleu", ts=105)
        with self.db.conn() as c:
            c.execute("UPDATE captures SET window_title='Same video'")
        with patch.object(visual.pictures, "find_pictures", return_value=[]):
            for capture_id in (first, second):
                self.assertTrue(self.indexer.index_one(capture_id))
                self.assertFalse(self.indexer.index_one(capture_id))
        self.assertEqual(self.ids("bleu"), [second])
        self.assertEqual(self.ids("rouge"), [first])

    def test_encoder_failure_keeps_the_capture_for_later(self):
        capture_id = self.capture()
        with patch.object(self.encoder, "encode_image", side_effect=RuntimeError("modèle illisible")):
            self.indexer.start()
            self.wait_for(lambda: self.indexer.status()["state"] == "error")
        self.assertIn(capture_id, self.indexer._queue)

    def wait_for(self, condition):
        deadline = time.monotonic() + 60   # the indexing rests in proportion to the load of the computer
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timeout")
            time.sleep(0.02)


class LazyLoading(unittest.TestCase):
    def test_value_leaves_memory_after_idle_and_loads_again(self):
        loads = []
        lazy = visual._Lazy(lambda: loads.append(1) or "model", 0.2)
        self.assertFalse(lazy.loaded)
        self.assertEqual(lazy.use(lambda value: value), "model")
        self.assertTrue(lazy.loaded)
        deadline = time.monotonic() + 5
        while lazy.loaded and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(lazy.loaded)
        lazy.use(lambda value: value)
        self.assertEqual(len(loads), 2)


class VisualApi(VisualTestCase):
    def test_located_patch_and_visibility_after_comparison(self):
        import base64, io
        from vault import write_picture
        key = self.capture()
        image = Image.new("RGB", (160, 90), "blue")
        image.paste("red", (0, 0, 60, 90))
        stream = io.BytesIO()
        image.save(stream, "JPEG")
        write_picture(self.db.get_capture(key)["image_path"], stream.getvalue())
        self.indexer.index_one(key)
        query = {"jpeg": base64.b64encode(stream.getvalue()).decode()}
        def find():
            return self.client.post("/api/visual/similar", json=query).json()["results"]
        self.assertEqual(find()[0]["area"], [0, 0, 1, 1])
        with patch.object(visual, "locate", side_effect=lambda *_: self.hide(key)):
            self.assertEqual(find(), [])

    def test_sightings_do_not_hide_other_visual_sources(self):
        keys = [self.capture() for _ in range(10)]
        with self.db.conn() as c:
            for i, key in enumerate(keys):
                url = ("https://youtu.be/12345678901" if i % 2 else
                       "https://www.youtube.com/watch?v=12345678901") if i < 6 else f"https://x.com/a/status/{i}"
                c.execute("UPDATE captures SET source='browser',url=? WHERE id=?", (url, key))
        with patch.object(self.index, "rank", return_value=(keys, [1.] * len(keys))):
            hits = visual.similar(Image.new("RGB", (64, 36), "red"), limit=5)
            self.assertEqual([r["id"] for r in hits], [keys[0], *keys[6:]])
            self.assertEqual(len(visual.similar(Image.new("RGB", (64, 36), "red"))), 10)

    def test_image_refinements_apply_before_candidate_limit(self):
        import base64, io
        stream = io.BytesIO()
        Image.new("RGB", (64, 36), "red").save(stream, "JPEG")
        jpeg = base64.b64encode(stream.getvalue()).decode()
        keys = [self.capture(ts=100+i) for i in range(71)]
        urls = ["https://www.youtube.com/watch?v=12345678901",
                "https://m.youtube.com/shorts/12345678901", "https://youtu.be/12345678901"]
        sites = ["youtube.com.evil.test", "notyoutube.com", "x.com", "twitter.com", "news.test"]
        with self.db.conn() as c:
            for i, key in enumerate(keys):
                url = urls[i % 3] if i < 66 else "https://" + sites[i-66] + "/watch"
                c.execute("UPDATE captures SET source='browser',url=? WHERE id=?", (url, key))
        def lookup(**options):
            with patch.object(self.index, "rank", return_value=(keys, [1.] * len(keys))):
                res = self.client.post("/api/visual/similar", json=dict(jpeg=jpeg, **options))
            self.assertEqual(res.status_code, 200)
            return res.json()["results"]
        for invalid in (["https://youtube.com"], ["x.com"] * 13, ["*.com"]):
            self.assertEqual(self.client.post("/api/visual/similar",
                json=dict(jpeg=jpeg, exclude_sites=invalid)).status_code, 422)
        hits = lookup(exclude_sites=["youtube.com", "x.com"])
        self.assertEqual([r["id"] for r in hits], [keys[66], keys[67], keys[70]])
        self.assertEqual(hits[0]["site_filter"], "youtube.com.evil.test")
        self.assertEqual(lookup()[0]["site_filter"], "youtube.com")
        self.hide(keys[70])
        self.assertEqual(len(lookup(exclude_sites=["youtube.com", "x.com"])), 2)

    def _jpeg(self, color="red"):
        import base64, io
        stream = io.BytesIO()
        Image.new("RGB", (64, 36), color).save(stream, "JPEG")
        return base64.b64encode(stream.getvalue()).decode()

    def _answer(self, **options):
        res = self.client.post("/api/visual/similar", json=dict(jpeg=self._jpeg(), **options))
        self.assertEqual(res.status_code, 200)
        return res.json()

    def test_the_earliest_sighting_is_found_behind_a_long_run(self):
        # The oldest was saved last, as an import does: neither its place in the index nor its id tells.
        run = [self.capture(ts=1000 + i) for i in range(230)]
        oldest, blue = self.capture(ts=300), self.capture("bleu", ts=100)
        for key in (*run, oldest, blue):
            self.indexer.index_one(key)
        self.assertNotIn(oldest, [hit["id"] for hit in self._answer()["results"]])
        answer = self._answer(order="earliest")
        self.assertEqual([hit["id"] for hit in answer["results"][:3]], [oldest, run[0], run[1]])
        self.assertEqual(answer["covers_from"], 100)     # pictures are known since then, whatever they show
        self.assertFalse(answer["weak"])
        self.assertEqual(self._answer(order="earliest", start_ts=1005)["results"][0]["id"], run[5])
        self.assertEqual(self.client.post("/api/visual/similar", json=dict(jpeg=self._jpeg(), order="first")).status_code, 422)

    def test_a_long_run_does_not_hide_other_sources(self):
        keys = [self.capture(ts=100 + i) for i in range(260)]
        with self.db.conn() as c:
            for i, key in enumerate(keys):
                c.execute("UPDATE captures SET source='browser',url=? WHERE id=?", (
                    "https://youtu.be/12345678901" if i < 256 else f"https://x.com/a/status/{i}", key))
        with patch.object(self.index, "rank", return_value=(keys, [1.] * len(keys))):
            hits = self._answer()["results"]
        self.assertEqual([hit["id"] for hit in hits[:5]], [keys[0], *keys[256:]])

    def test_hidden_and_left_out_pictures_change_nothing(self):
        kept = [self.capture(ts=500), self.capture("bleu", ts=400)]
        for key in kept:
            self.indexer.index_one(key)
        ask = lambda: [self._answer(order=order, exclude_sites=["secret.test"]) for order in ("relevance", "earliest")]
        before = ask()
        self.assertEqual((before[0]["covers_from"], before[1]["results"][0]["id"]), (400, kept[0]))
        excluded, hidden, deleted = (self.capture(ts=ts) for ts in (10, 20, 30))
        with self.db.conn() as c:
            c.execute("UPDATE captures SET url='https://www.secret.test/a' WHERE id=?", (excluded,))
        for key in (excluded, hidden, deleted):
            self.indexer.index_one(key)
        self.assertEqual(self._answer()["covers_from"], 10)
        self.hide(hidden)
        self.db.delete_capture(deleted)
        self.assertEqual(ask(), before)
        for key in kept:
            self.hide(key)
        self.assertEqual([(a["results"], a["covers_from"], a["weak"]) for a in ask()], [([], None, False)] * 2)

    def test_only_suggestions_are_said_to_be_so(self):
        self.indexer.index_one(self.capture())
        with patch.object(self.index, "rank", return_value=([1], [.8])), patch.object(visual, "locate", return_value=None):
            answer = self._answer()
        self.assertEqual((len(answer["results"]), answer["weak"]), (1, True))
        with patch.object(self.index, "rank", return_value=([1], [.8])), patch.object(visual, "locate", return_value=[0, 0, 1, 1]):
            self.assertFalse(self._answer()["weak"])

    def test_a_wrong_word_never_hides_the_closest_picture(self):
        keys = [self.capture(ts=100 + i) for i in range(9)]
        with self.db.conn() as c:
            c.execute("UPDATE captures SET window_title='Artemis' WHERE id>?", (keys[0],))
        for best in (.9, .97):
            with patch.object(self.index, "rank", return_value=(keys, [best, *[.85] * 8])):
                self.assertIn(keys[0], [hit["id"] for hit in self._answer(query="artemis")["results"][:5]])
        self.assertEqual(self._answer(query="artemis")["results"], [])   # nothing was indexed

    def test_region_search(self):
        import io
        from vault import write_picture
        source, blue, red = self.capture(), self.capture("bleu"), self.capture()
        path = self.db.get_capture(source)["image_path"]
        buf = io.BytesIO()
        frame = Image.new("RGB", (64, 36), "blue")
        frame.paste("red", (48, 0, 64, 12))
        frame.save(buf, "PNG")
        write_picture(path, buf.getvalue())
        for key in (blue, red, source):
            self.indexer.index_one(key)
        def search(box, **extra):
            return self.client.post("/api/visual/similar", json=dict(
                capture_id=source, box=box, **extra))
        box = [48, 0, 64, 12]
        self.assertEqual(search([0, 0, 64, 36]).json()["results"][0]["id"], blue)
        self.assertEqual([x["id"] for x in search(box).json()["results"]], [red])
        for bad in ([0, 0, 7, 12], [-1, 0, 20, 20], [48, 0, 65, 12], [50, 20, 10, 10]):
            self.assertEqual(search(bad).status_code, 400)
        self.assertEqual(search(box, jpeg="x").status_code, 400)
        self.hide(source)
        self.assertEqual(search(box).status_code, 404)
        self.db.delete_capture(source)
        self.assertEqual(search(box).status_code, 404)

    def test_picture_with_clues(self):
        import base64, io
        stream = io.BytesIO()
        Image.new("RGB", (64, 36), "red").save(stream, "JPEG")
        jpeg = base64.b64encode(stream.getvalue()).decode()
        def lookup(words="", **options):
            res = self.client.post("/api/visual/similar", json=dict(jpeg=jpeg, query=words, **options))
            self.assertEqual(res.status_code, 200)
            return res.json()["results"]
        keys = [self.capture(ts=100+i) for i in range(36)]
        for key in keys:
            self.indexer.index_one(key)
        first = lookup()
        self.assertEqual(len(first), 30)
        target = next(key for key in keys if key not in {hit["id"] for hit in first})
        with self.db.conn() as c:
            c.execute("UPDATE captures SET window_title=?,ocr_text=?,tags=? WHERE id=?",
                      ("Orbite de Vénus", "Artemis confidential", '["design"]', target))
        for word in ("venus", "artemis", "artmis", "Artemis stranger"):
            hit = lookup(word)[0]
            self.assertEqual(hit["id"], target, word)
            self.assertTrue(hit["matched"])
            self.assertNotIn("confidential", str(hit))
        self.assertEqual(lookup(tag="design")[0]["id"], target)
        self.assertEqual(lookup("unrelated"), first)
        self.assertEqual(lookup("yesterday"), [])
        import recall
        _, yesterday, last = recall.split_period("hier")
        with self.db.conn() as c:
            c.execute("UPDATE captures SET timestamp=? WHERE id=?", (yesterday + 60, target))
        self.assertEqual(lookup("artmis hier", end_ts=last)[0]["approximate"], ["artmis"])
        self.assertEqual(lookup("yesterday", start_ts=yesterday + 61), [])
        self.assertEqual(lookup("hier")[0]["matched"], [])
        self.hide(target)
        self.assertEqual(lookup("artemis", tag="design"), [])

    def test_reverse_image_is_ephemeral_filtered_and_rechecks_deletion(self):
        import base64, io
        endpoint = "/api/visual/similar"
        stream = io.BytesIO()
        Image.new("RGB", (64, 36), "red").save(stream, "JPEG")
        query = {"jpeg": base64.b64encode(stream.getvalue()).decode(), "start_ts": 100}
        old, red, blue = self.capture(ts=90), self.capture(), self.capture("bleu")
        for key in old, red, blue:
            self.indexer.index_one(key)
        files = set(self.captures.iterdir())
        response = self.client.post(endpoint, json=query)
        self.assertEqual(response.status_code, 200)
        for token in ("bad", config_module.get_ingest_token()):
            denied = self.client.post(endpoint, json=query, headers={"Authorization": "Bearer " + token})
            self.assertEqual(denied.status_code, 401)
        data = response.json()
        self.assertEqual([x["id"] for x in data["results"]], [red])
        self.assertNotIn("image_path", data["results"][0])
        self.assertNotIn(query["jpeg"], response.text)
        self.assertEqual(files, set(self.captures.iterdir()))
        self.db.delete_capture(red)
        self.assertEqual(self.client.post(endpoint, json=query).json()["results"], [])
        self.assertEqual(self.client.post(endpoint, json={"jpeg": "bad"}).status_code, 400)
        wide = io.BytesIO()
        Image.new("RGB", (1025, 40)).save(wide, "JPEG")
        self.assertEqual(self.client.post(endpoint, json={"jpeg": base64.b64encode(wide.getvalue()).decode()}).status_code, 400)
        self.settings["visual_search_enabled"] = False
        self.assertEqual(self.client.post(endpoint, json=query).json()["results"], [])

    def setUp(self):
        super().setUp()
        # Another test module may already have removed the shared data directory.
        self._patch(config_module, "INGEST_TOKEN_PATH", self.root / "ingest-token")
        from fastapi.testclient import TestClient
        from api.main import app
        self.client = TestClient(app, headers={"Authorization": "Bearer " + config_module.get_api_token()})

    @patch.dict(os.environ, {"RESEEN_LANGUAGE": "fr"})
    def test_status_search_and_messages(self):
        capture_id = self.capture()
        self.indexer.index_one(capture_id)
        state = self.client.get("/api/visual/status").json()
        self.assertEqual((state["state"], state["indexed"], state["enabled"]), ("ready", 1, True))
        found = self.client.post("/api/visual/search", json={"query": "rouge"}).json()
        self.assertEqual(found["results"][0]["id"], capture_id)
        self.assertNotIn("image_path", found["results"][0])
        nothing = self.client.post("/api/visual/search", json={"query": "vert"}).json()
        self.assertEqual(nothing["results"], [])
        self.assertIn("Aucune image", nothing["message"])
        self.settings["visual_search_enabled"] = False
        self.assertIn("désactivée", self.client.post(
            "/api/visual/search", json={"query": "rouge"}).json()["message"])

    def test_only_the_app_can_start_the_download(self):
        with patch.object(visual, "model_ready", return_value=False), \
             patch.object(model_store.visual_download, "start") as start, \
             patch.object(model_store.visual_download, "cancel") as cancel:
            for token in ("wrong", config_module.get_ingest_token()):
                response = self.client.post("/api/visual/model", json={},
                                            headers={"Authorization": "Bearer " + token})
                self.assertEqual(response.status_code, 401)
            self.client.get("/api/visual/status")
            self.client.post("/api/visual/search", json={"query": "rouge"})
            start.assert_not_called()
            self.assertEqual(self.client.post("/api/visual/model", json={}).status_code, 200)
            start.assert_called_once()
            self.client.post("/api/visual/model", json={"action": "cancel"})
            cancel.assert_called_once()


    def test_a_date_limits_the_search_and_leaves_the_description(self):
        from datetime import datetime, timedelta
        from unittest import mock
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        with mock.patch.object(visual, "available", return_value=True), \
                mock.patch.object(visual, "search", return_value=[]) as search:
            self.client.post("/api/visual/search", json={"query": "un schéma bleu vu hier"})
            self.client.post("/api/visual/search", json={"query": "un schéma bleu", "start_ts": 5})
        description, _, start, end = search.call_args_list[0].args
        self.assertEqual(description, "un schéma bleu vu")
        self.assertEqual(start, int((midnight - timedelta(days=1)).timestamp()))
        self.assertEqual(end, int(midnight.timestamp()) - 1)
        self.assertEqual(search.call_args_list[1].args, ("un schéma bleu", 20, 5, None))


class ModelDownloadContract(unittest.TestCase):
    CONTENT = {"tokenizer.json": b"tokens" * 100, "onnx/model.onnx": os.urandom(600_000)}

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.served = dict(self.CONTENT)
        self.requests = []
        self.gate = threading.Event()
        self.gate.set()
        test = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                name = self.path.removeprefix("/rev/")
                test.requests.append(name)
                body = test.served.get(name)
                self.send_response(200 if body else 404)
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                try:
                    self.wfile.write((body or b"")[:300_000])
                    test.gate.wait(5)
                    self.wfile.write((body or b"")[300_000:])
                except OSError:
                    pass

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        files = {name: (len(body), hashlib.sha256(body).hexdigest())
                 for name, body in self.CONTENT.items()}
        self.download = model_store.ModelDownload(
            "model", files, f"http://127.0.0.1:{server.server_port}/rev/", self.root)

    def run_download(self):
        self.assertTrue(self.download.start())
        self.download.wait(10)
        return self.download.status()

    def test_verified_files_are_installed_once(self):
        status = self.run_download()
        self.assertEqual((status["state"], status["downloaded_bytes"]), ("ready", status["total_bytes"]))
        for name, body in self.CONTENT.items():
            self.assertEqual((self.root / "model" / name).read_bytes(), body)
        self.run_download()
        self.assertEqual(len(self.requests), 2)

    def test_corrupted_truncated_or_missing_file_is_rejected(self):
        good = self.CONTENT["onnx/model.onnx"]
        for body in (b"\0" + good[1:], good[:-1], good + b"x", None):
            self.served["onnx/model.onnx"] = body
            status = self.run_download()
            self.assertEqual(status["state"], "error")
            self.assertTrue(status["error"])
            self.assertEqual(list((self.root / "model" / "onnx").iterdir()), [])

    def test_cancel_leaves_no_partial_file_and_only_one_download_runs(self):
        self.gate.clear()
        self.assertTrue(self.download.start())
        deadline = time.monotonic() + 5
        while self.download.status()["downloaded_bytes"] <= 600 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(self.download.start())
        self.download.cancel()
        self.gate.set()
        self.download.wait(10)
        self.assertEqual(self.download.status()["state"], "cancelled")
        self.assertEqual(list((self.root / "model" / "onnx").iterdir()), [])


@unittest.skipUnless(visual.model_ready(), "SigLIP 2 files not installed (set RESEEN_MODELS)")
class SiglipIntegration(unittest.TestCase):
    def test_french_and_english_descriptions_find_the_right_drawing(self):
        import random
        from PIL import ImageDraw
        import benchmark_visual_search as scenes
        encoder = visual.SiglipEncoder()
        draws = (scenes.blue_diagram, scenes.sunset, scenes.cat, scenes.distractor)
        images = np.array([encoder.encode_image(scenes.render(draw, 3, position % 2 == 0))
                           for position, draw in enumerate(draws)])
        for position, draw in enumerate(draws[:3]):
            for query in scenes.SCENES[draw]:
                scores = images @ encoder.query_vector(query)
                self.assertEqual(int(scores.argmax()), position, query)
                self.assertGreater(scores.max(), visual.MIN_SCORE, query)
        # A single noun must work all the way from either search bar to the real encoder.
        for word in ("chat", "cat"):
            scores = images @ encoder.query_vector(word)
            self.assertEqual(int(scores.argmax()), draws.index(scenes.cat), word)
            self.assertGreater(scores.max(), visual.MIN_SCORE, word)
        self.assertLess((images @ encoder.query_vector("un éléphant")).max(), visual.MIN_SCORE)
        np.testing.assert_allclose(encoder.encode_text(["Un Schéma BLEU"]),
                                   encoder.encode_text(["un schéma bleu"]))


if __name__ == "__main__":
    unittest.main()
