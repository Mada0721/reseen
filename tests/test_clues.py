"""Imperfect or misleading clues: the right page is shown, with the passage that matched, or the
answer says that nothing is convincing. A private page changes none of it."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT), str(ROOT / "daemon")]

from test_recall import NOW, WithMemory, at, setUpModule as _french   # noqa: F401
import db as db_module
import document_passages
import find
import recall
import visual_search
from api.models import RecallRequest, SearchRequest
from api.routes.recall import recall_search
from api.routes.search import search


def setUpModule():
    _french()


class Clues(WithMemory):
    def setUp(self):
        super().setUp()
        for name in ("embed_text", "embed_batch"):
            patcher = patch.object(find, name, side_effect=lambda value: None if isinstance(value, str) else [None] * len(value))
            patcher.start()
            self.addCleanup(patcher.stop)
        clock = patch.object(recall, "datetime", wraps=recall.datetime)
        clock.start().now.side_effect = lambda tz=None: NOW
        self.addCleanup(clock.stop)

    def ask(self, query, **options):
        answer = recall_search(RecallRequest(query=query, **options)).model_dump()
        answer.pop("elapsed_ms")
        return answer


class Passages(Clues):
    LONG = "Introduction sans rapport. " * 30 + "Le devis pour la rénovation de la toiture arrive jeudi. " + "Suite du courrier. " * 30

    def test_the_passage_that_matched_and_its_words_as_written(self):
        self.add(at(20, 10), "chrome", "Courrier", "https://mail.test/1", text=self.LONG)
        for query, words in (("renovation toiture", ["rénovation", "toiture"]), ("rennovation toiture", ["rénovation", "toiture"])):
            answer = search(SearchRequest(query=query))
            hit, = answer.results
            self.assertEqual(hit.passage_words, words, query)
            self.assertIn("devis pour la rénovation de la toiture arrive", hit.passage)
            self.assertLessEqual(len(hit.passage), 240)
            self.assertFalse(answer.weak)

    def test_context_results_carry_a_passage_too(self):
        self.add(at(22, 21), "chrome", "Courrier", "https://mail.test/1", text=self.LONG)
        hit, = self.ask("la page sur la toiture mardi soir")["results"]
        self.assertEqual(hit["passage_words"], ["toiture"])
        hit, = self.ask("la page vue mardi soir")["results"]
        self.assertEqual((hit["passage_words"], hit["passage"][:12]), ([], "Introduction"))

    def test_a_meaning_alone_names_no_word(self):
        text = "Horaires et tarifs du musée. " * 10 + "Le chat dort sur le canapé du salon. " * 7
        row = {"id": 1, "ocr_text": text, "_why": ["semantic match"]}
        closest = lambda texts: [[1., 0.] if "chat" in t.split() or t == "félin" else [0., 1.] for t in texts]
        document_passages.explain([row], "félin", ["félin"], (), closest)
        self.assertIn("chat", row["passage"])
        self.assertEqual(row["passage_words"], [])

    def test_never_across_the_pages_of_a_document(self):
        row = {"id": 1, "ocr_text": "budget\fchantier annexe\fbudget du chantier"}
        document_passages.explain([row], "", ["budget", "chantier"])
        self.assertEqual((row["passage"], row["passage_words"]), ("budget du chantier", ["budget", "chantier"]))


class Misleading(Clues):
    def setUp(self):
        super().setUp()
        self.right = self.add(at(18, 11), "chrome", "Phare de Cordouan", "https://fr.wikipedia.org/wiki/Cordouan",
                              text="chapelle et lentille au large de la Gironde")
        for hour in range(8, 14):   # yesterday, pages with one of the words only
            self.add(at(23, hour), "chrome", f"Visite numéro {hour}", f"https://site.test/{hour}", text="une chapelle en ville")

    def first(self, query):
        return self.ask(query)["results"][0]

    def test_a_wrong_day_word_or_site_does_not_hide_the_page(self):
        for query in ("chapelle cordouan gironde hier", "chapelle cordouan gironde pyramide hier",
                      "la page sur youtube chapelle cordouan gironde", "cordouan gironde pyramide",
                      "la page reddit chapelle cordouan gironde hier"):
            answer = self.ask(query)
            self.assertIn(self.right, [hit["id"] for hit in answer["results"][:5]], query)
            self.assertFalse(answer["weak"], query)
        hit = self.first("chapelle cordouan gironde hier")
        self.assertEqual(hit["id"], self.right)
        self.assertIn("ne correspond pas à tous les repères", hit["reason"])
        self.assertIn("18 déc.", hit["reason"])

    def test_a_right_day_still_comes_first(self):
        answer = self.ask("chapelle ville hier")
        self.assertNotIn(self.right, [hit["id"] for hit in answer["results"]])
        # Dates chosen in the window are limits, not memories: nothing outside is shown.
        answer = self.ask("chapelle cordouan gironde hier", start_ts=at(23, 0))
        self.assertNotIn(self.right, [hit["id"] for hit in answer["results"]])

    def test_the_landmark_is_never_the_answer(self):
        video = self.add(at(22, 21), "chrome", "Chapelle et phare - YouTube", "https://www.youtube.com/watch?v=aaaaaaaaaaa", "youtube",
                         text="chapelle phare gironde lentille")
        self.add(at(22, 21, 5), "chrome", "Une chapelle", "https://site.test/after", text="chapelle")
        found = [hit["id"] for hit in self.ask("la page chapelle gironde lentille juste après une vidéo phare")["results"]]
        self.assertNotIn(video, found)
        self.assertIn(self.right, found)

    def test_nothing_convincing_is_said(self):
        self.assertTrue(self.ask("chapelle sixtine michel ange plafond")["weak"])
        self.assertTrue(self.ask("chapelle sixtine michel ange plafond hier")["weak"])
        self.assertFalse(self.ask("xylophone")["weak"])    # no result at all: nothing to label

    def test_a_private_page_changes_nothing(self):
        queries = ("chapelle cordouan gironde hier", "cordouan pyramide secrète", "chapelle sixtine plafond", "pyramide")
        before = [self.ask(query) for query in queries]
        for day in (18, 23):
            self.add(at(day, 12), "chrome", "Pyramide secrète Cordouan", "https://secret.test/", private=1,
                     text="pyramide chapelle cordouan gironde sixtine plafond")
        self.assertEqual([self.ask(query) for query in queries], before)

    def test_what_an_agent_may_not_see_changes_nothing(self):
        allowed = [row[0] for row in self._ids()]
        before = [(r["id"], r.get("reason")) for r in find.answer("chapelle cordouan gironde hier", allowed_ids=allowed)]
        self.add(at(23, 12), "chrome", "Cordouan ailleurs", "https://secret.test/", text="chapelle cordouan gironde")
        self.assertEqual([(r["id"], r.get("reason")) for r in find.answer(
            "chapelle cordouan gironde hier", allowed_ids=allowed)], before)
        self.assertEqual(before[0][0], self.right)

    def _ids(self):
        with self.db.conn() as c:
            return [tuple(row) for row in c.execute("SELECT id FROM captures")]


class Surroundings(Clues):
    QUERY = "a green diagram on a dark thumbnail, just after a video about AI"

    def test_a_picture_described_by_what_was_watched_before_it(self):
        self.add(at(22, 21, 0), "chrome", "AI agents explained - YouTube", "https://www.youtube.com/watch?v=aaaaaaaaaaa", "youtube")
        shown = {"exposure": "recommendation"}
        target = self.add(at(22, 21, 6), "Browser", "How it all connects", "https://www.youtube.com/watch?v=bbbbbbbbbbb", "browser",
                          text="How it all connects, 12 minutes", meta=shown)
        nearer = self.add(at(22, 21, 1), "Browser", "AI news of the week", "https://www.youtube.com/watch?v=ccccccccccc", "browser",
                          text="AI news of the week, 8 minutes", meta=shown)
        twin = self.add(at(12, 9), "Browser", "Another chart", "https://www.youtube.com/watch?v=ddddddddddd", "browser", meta=shown)
        hidden = self.add(at(22, 21, 5), "Browser", "Hidden", "https://secret.test", "browser", private=1)
        asked = []

        def looks(description, ids):
            asked.append((description, set(int(i) for i in ids)))
            return {key: 1.4 for key in (target, twin) if key in ids}
        with patch.object(recall, "_looks", side_effect=looks):
            answer = self.ask(self.QUERY)
        first = answer["results"][0]
        self.assertEqual(first["id"], target)
        self.assertIn("après « AI agents explained »", first["reason"])
        self.assertIn("ressemble à « a green diagram on a dark thumbnail »", first["reason"])
        self.assertFalse(answer["weak"])
        description, candidates = asked[0]
        self.assertEqual(description, "a green diagram on a dark thumbnail")
        self.assertIn(nearer, candidates)      # a card about AI was displayed, not watched: no landmark
        self.assertFalse(candidates & {twin, hidden})
        with patch.object(recall, "_looks", return_value={}):    # without the visual model: what is closest in time
            answer = self.ask(self.QUERY)
        self.assertEqual([hit["id"] for hit in answer["results"]], [nearer, target])
        self.assertTrue(answer["weak"])


    @unittest.skipUnless(visual_search.model_ready(), "Optional SigLIP model is absent")
    def test_the_whole_sentence_with_the_real_model(self):
        import random
        import benchmark_visual_search as scenes
        from PIL import Image, ImageDraw

        def green_diagram(d, _):
            d.rectangle((0, 0, scenes.W, scenes.H), fill=(18, 20, 24))
            boxes = [(120, 180), (520, 180), (920, 180), (320, 460), (720, 460)]
            for x, y in boxes:
                d.rounded_rectangle((x, y, x + 230, y + 110), 14, fill=(30, 170, 80))
            for (x, y), (x2, y2) in zip(boxes, boxes[1:]):
                d.line((x + 230, y + 55, x2, y2 + 55), fill=(120, 230, 150), width=5)

        for name, value in (("db", self.db), ("available", lambda: True), ("index", visual_search.VectorIndex())):
            self.enterContext(patch.object(visual_search, name, value))
        indexer = visual_search.VisualIndexer(visual_search.encoder, visual_search.index)
        videos = {}

        def card(when, title, draw):
            image = Image.new("RGB", (scenes.W, scenes.H), "white")
            draw(ImageDraw.Draw(image), random.Random(2))
            image.thumbnail((384, 384))
            path = self.root / f"{len(videos)}.jpg"
            image.save(path, "JPEG", quality=82)
            url = f"https://www.youtube.com/watch?v={len(videos):011d}"
            key = videos[title] = self.add(when, "Browser", title, url, "browser", text=title + ", 12 minutes",
                                           meta={"exposure": "recommendation"}, image=str(path))
            self.assertTrue(indexer.index_one(key))

        self.add(at(22, 21, 0), "chrome", "AI agents explained - YouTube", "https://www.youtube.com/watch?v=aaaaaaaaaaa", "youtube")
        self.add(at(21, 21, 0), "chrome", "Bread at home - YouTube", "https://www.youtube.com/watch?v=eeeeeeeeeee", "youtube")
        for n, draw in enumerate((scenes.sunset, scenes.cat, scenes.red_car, scenes.house)):
            card(at(22, 21, 1 + n), f"Card {n}", draw)
        card(at(22, 21, 7), "How it all connects", green_diagram)
        card(at(21, 21, 2), "The same drawing after another video", green_diagram)
        for query in ("a green diagram on a dark thumbnail, just after a video about AI",
                      "un schéma vert sur une miniature sombre, juste après une vidéo sur AI"):
            answer = self.ask(query)
            self.assertEqual(answer["results"][0]["id"], videos["How it all connects"], query)
            self.assertIn("AI agents explained", answer["results"][0]["reason"])
            # Found first in both languages; the French words score just under "convincing" (0.026 for 0.03).
            self.assertEqual(answer["weak"], query.startswith("un "), query)


class SmallWords(unittest.TestCase):
    def test_ai_is_a_subject_unless_it_is_french_grammar(self):
        for query, words in (("a video about AI", ["AI"]), ("a video about ai agents", ["ai", "agents"]),
                             ("la recette que j'ai lue", ["recette"]), ("la recette que j’ai lue", ["recette"]),
                             ("ce que je n'ai pas lu sur la recette", ["recette"])):
            self.assertEqual(recall.parse(query, NOW).target.words, words, query)
        self.assertEqual(find.groups("the news about AI agents"), ["news", "AI", "agents"])
        self.assertEqual(find.groups("la recette que j'ai trouvée hier"), ["recette", "trouvée", "hier"])
        self.assertEqual(find.groups("la recette que j’ai trouvée hier"), ["recette", "trouvée", "hier"])


class Many(Clues):
    def test_words_found_everywhere_keep_the_pages_named_after_them(self):
        named = self.add(at(1, 8), "chrome", "Pelican", "https://a.test/named", text="pelican")
        with self.db.conn() as c:
            c.executemany("INSERT INTO captures(timestamp,app_name,window_title,url,source,ocr_text,image_hash) VALUES (?,?,?,?,?,?,?)",
                          [(at(2, 8) + n, "chrome", f"Page {n}", f"https://a.test/{n}", "screen", "pelican " + "mot " * 20, str(n))
                           for n in range(700)])
        with patch.object(db_module, "LATEST", 100), patch.object(db_module, "MANY", 60):
            rows = self.db.search_fts("pelican", 3, pages=True)
            self.assertEqual(rows[0]["id"], named)
            self.assertEqual(len(rows), 3)
            # One page filling the first places does not end the search.
            with self.db.conn() as c:
                c.execute("UPDATE captures SET window_title='Same', url='https://a.test/same' WHERE id>?", (named + 5,))
            self.assertEqual(len(self.db.search_fts("pelican", 5, pages=True)), 5)

    def test_every_application_is_known_except_the_hidden_ones(self):
        for n, (app, private) in enumerate((("krita", 0), ("krita", 0), ("secretapp", 1), ("zed", 0), ("", 0))):
            self.add(100 + n, app, "x", private=private)
        self.assertEqual({name for name in recall._known_apps() if name}, {"krita", "zed"})


if __name__ == "__main__":
    unittest.main()
