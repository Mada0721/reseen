"""One question has one answer, whoever asks, and nothing hidden or deleted comes back."""
import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import _isolated  # noqa: F401
sys.path.insert(0, str(ROOT / "daemon"))

import find
import half_words
import recall
import search_agent
from api.models import RecallRequest, SearchRequest
from api.routes.recall import recall_search
from api.routes.search import search
from db import db, encode_vector
from memory_broker import build_context_pack, passage

MENU = "Accueil Menu Profil Aide Connexion " * 60


class WithPages(unittest.TestCase):
    vector = None

    def setUp(self):
        db.purge_all()
        self.count = 0
        patcher = patch.object(find, "embed_text", side_effect=lambda text: self.vector)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add(self, title, text="", vector=None, app="chrome", url="", age=3600, source="screen", at=None):
        self.count += 1
        half_words._words._state = None   # known words are otherwise read again every 20 s only
        return db.insert_capture({"timestamp": int(at.timestamp()) if at else int(time.time()) - age, "app_name": app,
                                  "window_title": title, "url": url, "ocr_text": text, "source": source,
                                  "image_hash": f"{self.id()}-{self.count}", "embedding": vector})

    def many(self, count, title, text, vector=None):
        with db.conn() as c:
            c.executemany("INSERT INTO captures(timestamp,app_name,window_title,ocr_text,url,image_hash,embedding) "
                          "VALUES (?,'chrome',?,?,'https://feed.example/',hex(randomblob(9)),?)",
                          [(int(time.time()) - i, title, text, encode_vector(vector) if vector else None)
                           for i in range(count)])

    def shown(self, query, mode="hybrid"):
        return [r.id for r in search(SearchRequest(query=query, mode=mode)).results]


class SameAnswer(WithPages):
    def setUp(self):
        super().setUp()
        night = (datetime.now() - timedelta(days=1)).replace(hour=21, minute=0)
        self.lease = self.add("Contract Dupont.docx - Word", MENU + "the deposit of the tenant", app="winword", age=9 * 86400)
        self.forum = self.add("Forum", "contract " * 3)
        self.sketch = self.add("Notion", MENU + "l'aperçu du budget prévisionnel")
        self.video = self.add("Piano - YouTube", "accords", url="https://www.youtube.com/watch?v=aaaaaaaaaaa", at=night)
        self.bridge = self.add("Ponts célèbres", "architecture", at=night + timedelta(minutes=2))

    def test_the_window_and_an_agent_get_the_same_pages_in_the_same_order(self):
        for query, first in (("contract", self.lease), ("word contract ?", self.lease), ("contrcat", self.lease),
                             ("l'aperçu", self.sketch), ("l’aperçu du budget", self.sketch), ("previsionel", self.sketch),
                             ("qu'est-ce que le budget ?", self.sketch), ("tenan", self.lease),
                             ("the page just after a YouTube video last night", self.bridge)):
            with self.subTest(query):
                window = [r.id for r in recall_search(RecallRequest(query=query)).results]
                agent = [m["id"] for m in build_context_pack(query)["memories"]]
                self.assertEqual(window[:1], [first])
                self.assertEqual(agent, window[:5])
                with patch.object(search_agent, "_decompose_query", side_effect=lambda q: [q]), \
                        patch.object(search_agent, "embed_text", return_value=None), \
                        patch.object(search_agent, "_synthesize", return_value=("", False)):
                    self.assertEqual([s["id"] for s in search_agent.agentic_search(query, db)["sources"]], window[:6])

    def test_words_alone_and_words_with_meaning_agree(self):
        self.vector = [1.0] + [0.0] * 383
        near = self.add("Bail", "location", self.vector)
        self.assertEqual(self.shown("contract", "text"), [self.lease, self.forum])
        self.assertEqual(self.shown("contract"), [self.lease, self.forum, near])

    def test_asking_for_fewer_never_changes_the_first_ones(self):
        for i in range(40):
            self.add(f"Page {i}", "garage " * (i % 7 + 1) + "mot " * i, age=i * 40000)
        many = [r["id"] for r in find.answer("garage", limit=30)]
        self.assertEqual([r["id"] for r in find.answer("garage", limit=4)], many[:4])

    def test_an_agent_reads_the_passage_that_answers_with_its_secrets_masked(self):
        self.add("Réglages", MENU + "password: hunter2secret la chaudière " + MENU)
        pack = build_context_pack("chaudiere", max_chars=400)["memories"][0]
        self.assertIn("chaudière", pack["excerpt"])
        self.assertNotIn("hunter2", pack["excerpt"])
        self.assertIn("chaudière", passage(MENU + "la chaudière", "chaudieres", 200), "another form of the word")
        self.assertIn("deux mots proches", passage(f"mots {MENU} deux mots proches", "deux mots proches", 100))


class OnePagePerPlace(WithPages):
    def test_a_page_captured_all_day_does_not_hide_the_others(self):
        close, less = [1.0] + [0.0] * 383, [0.9, 0.4] + [0.0] * 382
        others = {self.add(f"Page {i}", "hortensias " + "jardin " * 60, less, url=f"https://a.example/{i}", age=86400) for i in range(5)}
        self.many(700, "Fil", "hortensias hortensias hortensias", close)
        self.vector = close
        for query, mode in (("hortensias", "text"), ("horten", "text"), ("ho", "text"), ("hortansias", "text"),
                            ("fleurs", "semantic"), ("hortensias", "hybrid")):
            with self.subTest(query=query, mode=mode):
                found = self.shown(query, mode)
                self.assertEqual(len(found), 6)
                self.assertTrue(others < set(found))
        self.assertTrue(others < {r["id"] for r in recall.search("hortensias ces 3 derniers jours")["results"]})

    def test_only_screen_captures_are_grouped(self):
        mails = {self.add("Facture", "montant", source="email", age=i) for i in range(3)}
        self.assertEqual(set(self.shown("montant")), mails)

    def test_a_page_named_after_the_word_comes_before_those_that_mention_it(self):
        named = self.add("Contrats", MENU * 5, age=80 * 86400)
        self.add("Forum", "contrats", age=10)
        self.add("Fil", "contrats " * 50, age=10)
        for query in ("contrats", "contra", "contrast"):
            self.assertEqual(self.shown(query)[0], named, query)
        self.assertEqual(recall.search("contrats ces 90 derniers jours")["results"][0]["id"], named)


class Vectors(WithPages):
    A, B = [1.0] + [0.0] * 383, [0.0, 1.0] + [0.0] * 382

    def near(self, vector=None, **limits):
        return [r["id"] for r in db.semantic_search(vector or self.A, **limits)]

    def setUp(self):
        super().setUp()
        self.first = self.add("Un", vector=self.A, age=50 * 86400)
        self.second = self.add("Deux", vector=[0.9, 0.1] + [0.0] * 382, app="code", source="email")
        self.assertEqual(self.near(), [self.first, self.second])

    def test_a_new_capture_costs_one_row(self):
        with patch.object(db.vectors, "_append", wraps=db.vectors._append) as read:
            third = self.add("Trois", vector=self.A)
            self.assertEqual(self.near(), [third, self.first, self.second])
            self.near()
        self.assertEqual([len(call.args[0]) for call in read.call_args_list], [1])

    def test_whatever_removes_a_capture_removes_it_at_once(self):
        def hide():
            with db.conn() as c:
                c.execute("UPDATE captures SET is_private=1 WHERE id=?", (self.first,))

        def erase():
            with db.conn() as c:
                c.execute("DELETE FROM captures WHERE id=?", (self.first,))

        for name, remove in (("deleted", lambda: db.delete_capture(self.first)), ("too old", lambda: db.delete_old_captures(30)),
                             ("made private", hide), ("deleted directly", erase)):
            with self.subTest(name):
                remove()
                self.assertEqual(self.near(), [self.second])
                self.assertNotIn(self.first, db.vectors._ids[:db.vectors._count])
                self.first = self.add("Encore", vector=self.A, age=50 * 86400)
                self.assertEqual(self.near(), [self.first, self.second])
        db.purge_all()
        self.assertEqual(self.near(), [])

    def test_windows_of_reseen_are_hidden_at_once(self):
        own = self.add("Reseen", vector=self.A, app="electron")
        self.assertIn(own, self.near())
        db.hide_own_windows()
        self.assertEqual(self.near(), [self.first, self.second])

    def test_the_database_has_the_last_word(self):
        with patch.object(db.vectors, "changed"):   # as if another program had written
            with db.conn() as c:
                c.execute("UPDATE captures SET is_private=1 WHERE id=?", (self.first,))
            db.delete_capture(self.second)
        self.assertEqual(self.near(), [])

    def test_a_changed_capture_is_found_by_what_it_became(self):
        with db.conn() as c:
            c.execute("UPDATE captures SET embedding=?, app_name='word', timestamp=5 WHERE id=?",
                      (encode_vector(self.B), self.first))
        self.assertEqual(self.near(self.B)[0], self.first)
        self.assertEqual(self.near(app_filter="WOR"), [self.first])
        self.assertEqual(self.near(end_ts=10), [self.first])
        with db.conn() as c:
            c.execute("UPDATE captures SET embedding=NULL WHERE id=?", (self.first,))
        self.assertEqual(self.near(), [self.second])

    def test_a_cancelled_change_changes_nothing(self):
        with self.assertRaises(ZeroDivisionError), db.conn() as c:
            c.execute("DELETE FROM captures")
            1 / 0
        self.assertEqual(self.near(), [self.first, self.second])

    def test_limits_apply_before_the_best_are_chosen(self):
        self.many(200, "Fil", "x", self.A)
        self.assertEqual(self.near(limit=1, allowed_ids=[self.second]), [self.second])
        self.assertEqual(self.near(limit=1, allowed_source_types=["Email"]), [self.second])
        self.assertEqual(self.near(limit=1, app_filter="cod"), [self.second])
        self.assertEqual(self.near(limit=1, end_ts=int(time.time()) - 86400), [self.first])
        self.assertEqual(self.near(allowed_ids=[]), [])

    def test_room_is_made_when_many_arrive(self):
        self.many(1500, "Fil", "x", self.A)
        self.assertEqual(len(self.near(limit=5000)), 1502)


class Limits(WithPages):
    def setUp(self):
        super().setUp()
        night = (datetime.now() - timedelta(days=1)).replace(hour=21, minute=0)
        self.video = self.add("Vidéo secrète - YouTube", "accords", url="https://www.youtube.com/watch?v=aaaaaaaaaaa", at=night)
        self.bridge = self.add("Ponts célèbres", "architecture framboise", at=night + timedelta(minutes=2))
        self.mail = self.add("Courrier", "framboisier", source="email")

    def ask(self, query, **limits):
        return build_context_pack(query, **limits)["memories"]

    def test_what_is_outside_a_grant_neither_shows_nor_explains(self):
        question = "la page juste après une vidéo YouTube hier soir"
        self.assertIn("secrète", str(self.ask(question)))
        for limits in ({"allowed_source_ids": [self.bridge, self.mail]},
                       {"start_ts": db.get_capture(self.bridge)["timestamp"]}):
            answer = self.ask(question, **limits)
            self.assertNotIn(self.video, [m["id"] for m in answer])
            self.assertNotIn("secrète", str(answer))
        self.assertEqual(self.ask(question, allowed_source_ids=[]), [])

    def test_a_mistake_is_understood_inside_the_grant_only(self):
        self.assertEqual([m["id"] for m in self.ask("framboizier", allowed_source_types=["email"])], [self.mail])
        self.assertEqual([m["id"] for m in self.ask("framboise", allowed_source_ids=[self.mail])], [self.mail],
                         "a word seen only elsewhere is as never seen")
        self.assertEqual([m["id"] for m in self.ask("framboise hier", allowed_source_ids=[self.bridge])], [self.bridge])
        self.assertEqual(self.ask("accords", allowed_source_types=["email"]), [])

    def test_what_was_set_aside_leaves_its_place(self):
        from memory_broker import context_key
        ids = [self.add(f"Page {i}", "garage") for i in range(3)]
        first = self.ask("garage", app_name="code", limit=1)[0]["id"]
        db.set_memory_feedback(context_key("code", ""), first, "dismiss")
        again = self.ask("garage", app_name="code", limit=2)
        self.assertEqual({m["id"] for m in again}, set(ids) - {first})
        db.set_memory_feedback(context_key("code", ""), again[1]["id"], "useful")
        self.assertEqual(self.ask("garage", app_name="code", limit=1)[0]["id"], again[1]["id"])


class Dates(unittest.TestCase):
    def test_a_picture_search_understands_accents_and_keeps_them_in_the_description(self):
        now = datetime(2026, 12, 24, 15)
        for query, rest, first, last in (
                ("schéma bleu en août", "schéma bleu", "2026-08-01", "2026-08-31"),
                ("schéma bleu en aou\u0302t", "schéma bleu", "2026-08-01", "2026-08-31"),
                ("la forêt la semaine dernière", "la forêt", "2026-12-14", "2026-12-20"),
                ("Schéma vu hier après-midi", "Schéma vu", "2026-12-23", "2026-12-23"),
                ("cet après-midi, une carte", ", une carte", "2026-12-24", "2026-12-24")):
            with self.subTest(query):
                found, start, end = recall.split_period(query, now)
                self.assertEqual(found, rest)
                self.assertEqual([datetime.fromtimestamp(ts).date().isoformat() for ts in (start, end)], [first, last])
        self.assertEqual(recall.split_period("un schéma", now), ("un schéma", None, None))


if __name__ == "__main__":
    unittest.main()
