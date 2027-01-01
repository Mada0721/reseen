"""Failures met on a memory used for real: vectors of two models, repeated pages, whole-screen pictures."""
import atexit
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "daemon"), str(ROOT)]
if "config" not in sys.modules:
    os.environ["RESEEN_DATA"] = tempfile.mkdtemp(dir=ROOT / "tests")

import capture
import config
import db as db_module
import find
import screen_windows
import vector_upkeep
from api.models import RecallRequest, SearchRequest
from api.routes import recall as recall_route
from api.routes import search as search_route
from PIL import Image, ImageDraw

assert config.DATA_DIR.resolve().is_relative_to(ROOT.resolve())
NEW = [1.0] + [0.0] * 383


def tearDownModule():
    atexit.register(shutil.rmtree, config.DATA_DIR, ignore_errors=True)


class MemoryCase(unittest.TestCase):
    def setUp(self):
        db_module.db.__init__()
        db_module.db.purge_all()

    def add(self, title, text, vector=None, app="chrome", url="", age=60):
        self.count = getattr(self, "count", 0) + 1
        return db_module.db.insert_capture({
            "timestamp": int(time.time()) - age, "app_name": app, "window_title": title, "url": url,
            "image_hash": f"h{self.count}", "ocr_text": text, "embedding": vector})


class SearchTests(MemoryCase):
    def search(self, query, vector=NEW, **options):
        with patch.object(find, "embed_text", return_value=vector):
            return search_route.search(SearchRequest(query=query, **options)).results

    def test_vectors_of_an_older_model_do_not_stop_the_search(self):
        old = self.add("Ancienne page", "recette de gâteau", [0.5] * 768)
        new = self.add("Page récente", "recette de tarte", NEW)
        self.assertEqual({r.id for r in self.search("recette")}, {old, new})
        self.assertEqual([r["id"] for r in db_module.db.semantic_search(NEW)], [new])
        with patch.object(find, "embed_text", return_value=NEW):
            self.assertTrue(recall_route.recall_search(RecallRequest(query="recette")).results)

    def test_parts_of_a_page_get_their_vectors_in_a_quiet_moment(self):
        page = self.add("Page", "texte", NEW)
        db_module.db.insert_chunks(page, [{"chunk_idx": 0, "chunk_text": "première partie"}])
        self.assertEqual(db_module.db.search_chunks(NEW), [])
        with patch.object(vector_upkeep.embeddings, "embed_batch", side_effect=lambda texts: [NEW] * len(texts)):
            self.assertEqual(vector_upkeep.run(db_module.db, 0, wanted=lambda: False), 0)
            self.assertEqual(vector_upkeep.run(db_module.db, 0), 1)
        self.assertEqual([r["chunk_text"] for r in db_module.db.search_chunks(NEW)], ["première partie"])

    def test_captures_no_longer_build_a_graph(self):
        self.add("Page", "https://example.org", NEW)
        with db_module.db.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM capture_entities").fetchone()[0], 0)
        self.assertFalse(hasattr(db_module.db, "store_entities"))

    def test_older_vectors_are_computed_again_once(self):
        old = self.add("Ancienne page", "recette de gâteau", [0.5] * 768)
        db_module.db.insert_chunks(old, [{"chunk_idx": 0, "chunk_text": "recette", "embedding": [0.5] * 768}])
        missing = self.add("Sans vecteur", "texte")
        with patch.object(vector_upkeep.embeddings, "embed_batch", side_effect=lambda texts: [NEW] * len(texts)):
            self.assertEqual(vector_upkeep.run(db_module.db, rest=0), 3)
            self.assertEqual(vector_upkeep.run(db_module.db, rest=0), 0)
        self.assertEqual({r["id"] for r in db_module.db.semantic_search(NEW)}, {old, missing})
        self.assertEqual(db_module.db.search_chunks(NEW)[0]["capture_id"], old)

    def test_a_page_seen_many_times_is_one_result(self):
        for number in range(6):
            self.add(f"({70 + number}) YouTube - Google Chrome", "vidéos", url="https://youtube.com/")
        other = self.add("Piano - YouTube - Google Chrome", "vidéos de piano", url="https://youtube.com/watch?v=a")
        results = self.search("vidéos")
        self.assertEqual(len(results), 2)
        self.assertIn(other, [r.id for r in results])

    def test_a_sentence_finds_pages_without_its_small_words(self):
        piano = self.add("How To Play Piano - YouTube", "lesson for beginners")
        self.assertEqual([r.id for r in self.search("la leçon de piano que je regardais", None)], [piano])

    def test_unrelated_meanings_are_not_offered(self):
        self.add("Comptabilité", "factures", [0.0, 1.0] + [0.0] * 382)
        self.assertEqual(self.search("zèbre"), [])

    def test_captures_of_reseen_itself_are_set_aside(self):
        for title in ("OmniMind", "omnimind", "OmniMind — Paramètres", "Remivue", "Remivue — Settings", "Reseen", "Reseen — Settings"):
            self.add(title, "youtube", app="electron")
        kept = [self.add("Reseen V1 — Claude", "youtube", app="claude"),
                self.add("Autre app", "youtube", app="electron")]
        self.assertEqual(db_module.db.hide_own_windows(), 7)
        self.assertEqual({r.id for r in self.search("youtube", None)}, set(kept))

    def test_the_timeline_names_the_site_and_leaves_out_what_was_not_in_use(self):
        from api.models import TimelineRequest
        from api.routes.timeline import get_timeline
        import json
        self.add("Piano - YouTube", "a", url="https://www.youtube.com/watch?v=a", age=50)
        self.add("Tour Eiffel", "b", url="https://fr.wikipedia.org/wiki/Tour_Eiffel", age=40)
        self.add("tarte - Recherche Google", "c", url="https://google.com/search?q=tarte", age=30)
        self.add("Hacker News", "d", url="https://news.ycombinator.com/", age=20)
        self.add("main.py", "e", app="code", age=10)
        db_module.db.insert_capture({"timestamp": int(time.time()), "app_name": "chrome", "window_title": "Autre écran",
                                     "image_hash": "bg", "ocr_text": "f", "source_metadata": db_module.BACKGROUND})
        now = int(time.time())
        answer = json.loads(get_timeline(TimelineRequest(start_ts=now - 100, end_ts=now + 9, light=True)).body)
        self.assertEqual([m["site"] for m in answer["moments"]],
                         ["YouTube", "Wikipedia", "Google", "news.ycombinator.com", ""])

    def test_what_was_watched_is_found_without_its_title(self):
        import recall
        self.add("Compte rendu - Word", "la vidéo que je regardais", app="winword", age=5)
        old = self.add("Piano - YouTube - Google Chrome", "x", url="https://www.youtube.com/watch?v=a", age=500)
        new = self.add("Trous noirs - YouTube - Google Chrome", "y", url="https://www.youtube.com/watch?v=b", age=50)
        for query in ("la vidéo que je regardais", "the video I was watching"):
            self.assertEqual([r["id"] for r in recall.search(query)["results"]], [new, old], query)


class RankingTests(unittest.TestCase):
    def test_agreement_between_words_and_meaning_never_lowers_a_result(self):
        now = int(time.time())
        words = [{"id": 1, "score": -7.2, "timestamp": now}, {"id": 2, "score": -6.6, "timestamp": now}]
        meaning = [{"id": 1, "score": 0.35, "timestamp": now}]
        self.assertEqual([r["id"] for r in find.merge(words, meaning)], [1, 2])


class PaceTests(unittest.TestCase):
    def test_a_new_page_is_looked_at_at_once_and_the_same_one_less_and_less(self):
        screen, now = capture.ScreenCapture(), [100.0]
        looks = [Image.effect_noise((200, 200), 90).convert("RGB") for _ in range(3)]
        with patch.object(capture.time, "monotonic", lambda: now[0]):
            self.assertTrue(screen.due(0, ("a",)) and screen.changed(0, ("a",), looks[0]))
            now[0] += 3
            self.assertFalse(screen.due(0, ("a",)))
            self.assertTrue(screen.due(0, ("b",)))
            now[0] += 2
            self.assertTrue(screen.due(0, ("a",)))
            self.assertFalse(screen.due(0, ("a",), active=False))
            self.assertFalse(screen.changed(0, ("a",), looks[0]))
            self.assertTrue(screen.changed(0, ("a",), looks[1]))
            now[0] += 5
            self.assertFalse(screen.due(0, ("a",)))

    def test_a_page_must_stay_before_it_is_photographed(self):
        windows, now = screen_windows.ScreenWindows(), [0.0]
        page = lambda title: screen_windows.Window(1, "chrome", title, (0, 0, 9, 9), 0, True)
        with patch.object(screen_windows.time, "monotonic", lambda: now[0]):
            self.assertFalse(windows.settled(page("(3) A")))
            now[0] = 1
            self.assertTrue(windows.settled(page("(4) A")))
            self.assertFalse(windows.settled(page("B")))
            loading = page("youtube.com/results?search_query=a - Google Chrome")
            self.assertFalse(windows.settled(loading))
            now[0] = 3
            self.assertFalse(windows.settled(loading))
            now[0] = 6
            self.assertTrue(windows.settled(loading))

    def test_faces_and_icons_are_not_hidden_as_unread_text(self):
        import numpy as np
        import redaction
        def drawn(count):
            img = Image.new("L", (900, 200), 255)
            for i in range(count):
                ImageDraw.Draw(img).rectangle((40 + i * 14, 80, 46 + i * 14, 94), fill=0)
            return redaction._unread_text(np.asarray(img), [], redaction.UNREAD_GLYPHS)
        self.assertEqual(drawn(7), [])
        self.assertTrue(drawn(24))


class LightWorkTests(unittest.TestCase):
    """What runs all day must be almost free."""

    def test_an_unchanged_page_waits_before_the_next_look(self):
        from unittest.mock import patch
        import capture
        from PIL import Image
        looks, clock = capture.ScreenCapture(), [100.0]
        page, picture = ("app", "title", None), Image.effect_noise((320, 200), 60)
        with patch.object(capture.time, "monotonic", lambda: clock[0]):
            self.assertTrue(looks.changed(0, page, picture))
            clock[0] += 5
            self.assertTrue(looks.due(0, page))
            self.assertFalse(looks.changed(0, page, picture))
            self.assertFalse(looks.due(0, page))
            clock[0] += 5
            self.assertTrue(looks.due(0, page))
            self.assertTrue(looks.changed(0, page, picture.rotate(180)))

    def test_size_on_disk_is_measured_once_a_minute(self):
        from unittest.mock import patch
        import storage
        with patch.object(storage, "used_bytes", side_effect=[10, 20]) as measure, \
                patch.object(storage, "_measured", (0.0, 0)):
            self.assertEqual((storage.recent_bytes(), storage.recent_bytes()), (10, 10))
            self.assertEqual(measure.call_count, 1)

    def test_a_still_page_is_not_photographed_again(self):
        from unittest.mock import MagicMock, patch
        import main
        from PIL import Image
        window = main.screen_windows.targets and __import__("screen_windows").Window(7, "app", "Page", (0, 0, 800, 600), 0, True)
        follower = MagicMock(busy=False, jumped=False)
        follower.look.return_value = []
        watch = main.ScrollWatch()
        with patch.object(main, "follower", follower), patch.object(main, "capture_allowed", return_value=True), \
                patch.object(main, "idle_seconds", return_value=0), \
                patch.object(main.screen_windows, "targets", return_value=[window]), \
                patch.object(main.screen_windows, "settled", return_value=True), \
                patch.object(main.screen_windows, "unchanged", return_value=True), \
                patch.object(watch, "_read", return_value=("app", "Page", None)), \
                patch.object(main.screen_windows, "glance", side_effect=[1, 1, 1, 2, None, None]), \
                patch.object(main.screen_windows, "grab", return_value=Image.new("RGB", (800, 600))) as grab:
            for photographed in (1, 1, 1, 2, 3, 4):   # and when nothing can be told, it looks
                watch.step()
                self.assertEqual(grab.call_count, photographed)
            follower.knows.return_value = False
            watch.step()
            follower.stop.assert_called()


    def test_a_page_that_jumps_is_looked_at_faster_only_while_someone_moves_it(self):
        from unittest.mock import MagicMock, patch
        import main
        from PIL import Image
        window = __import__("screen_windows").Window(7, "app", "Page", (0, 0, 800, 600), 0, True)
        for idle, hurry in ((0, True), (5, False)):   # a video jumps too, but nobody touches anything
            follower, watch = MagicMock(busy=False, jumped=False), main.ScrollWatch()

            def look(*_args):
                follower.jumped = True
                return []
            follower.look.side_effect = look
            with patch.object(main, "follower", follower), patch.object(main, "capture_allowed", return_value=True), \
                    patch.object(main, "idle_seconds", return_value=0) as seconds, \
                    patch.object(main.screen_windows, "targets", return_value=[window]), \
                    patch.object(main.screen_windows, "settled", return_value=True), \
                    patch.object(main.screen_windows, "unchanged", return_value=True), \
                    patch.object(watch, "_read", return_value=("app", "Page", None)), \
                    patch.object(main.screen_windows, "glance", return_value=1) as glance, \
                    patch.object(main.screen_windows, "grab", return_value=Image.new("RGB", (800, 600))) as grab:
                watch.step()
                self.assertTrue(watch._hurry)
                watch.step()                  # no need to ask again whether it moves
                self.assertEqual((grab.call_count, glance.call_count), (2, 1))
                follower.busy, seconds.return_value = True, idle
                watch.step()
                self.assertEqual(watch._hurry, hurry)


class PromiseTests(unittest.TestCase):
    def test_a_taken_port_is_given_up_and_a_free_one_is_taken(self):
        import socket
        import main
        def exclusive():
            s = socket.socket()
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.addCleanup(s.close)
            return s
        first, second = exclusive(), exclusive()
        self.assertTrue(main._take_port(first, 0))
        port = first.getsockname()[1]
        self.assertFalse(main._take_port(second, port, patience=.4))
        first.close()
        self.assertTrue(main._take_port(second, port, patience=5))

    def test_deletion_after_some_days_follows_the_setting_and_survives_an_error(self):
        from unittest.mock import MagicMock, patch
        import main
        for settings, days in (({"auto_purge": True, "retention_days": 30}, 30), ({"auto_purge": True, "retention_days": 0}, None),
                               ({"auto_purge": False, "retention_days": 30}, None)):
            store = MagicMock()
            with patch.object(main, "db", store), patch.object(main.config, "get", lambda key, default=None: settings.get(key, default)):
                main.run_maintenance()
                self.assertEqual([call.args for call in store.delete_old_captures.call_args_list], [(days,)] if days else [])
                store.delete_old_captures.side_effect = RuntimeError("locked")
                main.run_maintenance()   # the next hour tries again


class FullScreenTests(unittest.TestCase):
    """The floating bar leaves for a film or a game, and stays for an ordinary large window."""

    def answer(self, rect, caption, name="Chrome_WidgetWin_1"):
        import app_context
        import win32api
        import win32con
        from unittest.mock import patch
        with patch.object(app_context.win32gui, "GetForegroundWindow", return_value=5), \
             patch.object(app_context.win32gui, "GetClassName", return_value=name), \
             patch.object(app_context.win32gui, "GetWindowLong", return_value=win32con.WS_CAPTION if caption else 0), \
             patch.object(app_context.win32gui, "GetWindowRect", return_value=rect), \
             patch.object(win32api, "MonitorFromWindow", return_value=1), \
             patch.object(win32api, "GetMonitorInfo", return_value={"Monitor": (0, 0, 1920, 1080)}):
            return app_context.fills_the_screen()

    def test_only_a_window_without_title_bar_that_covers_everything(self):
        self.assertTrue(self.answer((0, 0, 1920, 1080), False))
        self.assertFalse(self.answer((-8, -8, 1928, 1088), True))
        self.assertFalse(self.answer((0, 0, 1920, 1040), False))
        self.assertFalse(self.answer((0, 0, 1920, 1080), False, "WorkerW"))


if __name__ == "__main__":
    unittest.main()
