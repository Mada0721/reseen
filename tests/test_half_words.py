"""A page is found again from half a memory."""
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import _isolated  # noqa: F401
sys.path.insert(0, str(ROOT / "daemon"))

import half_words
import recall
from api.models import SearchRequest
from api.routes.search import search
from db import db

NOW = int(datetime.now().timestamp())
PAGES = {
    "recipe": ("Tarte aux framboises - Marmiton", "préchauffer le four, garniture amande et framboises"),
    "bike": ("Vélo électrique Moustache", "autonomie batterie cadre aluminium livraison offerte"),
    "code": ("reseen/daemon - GitHub", "notifications websocket handler retry exponential"),
    "video": ("Comment jouer du piano - YouTube", "tutoriel débutant accords mineurs"),
    "news": ("Actualités du jour", "le four de la verrerie rallumé, livraison retardée"),
}


class HalfWords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ids = {}
        for i, (name, (title, text)) in enumerate(PAGES.items()):
            cls.ids[db.insert_capture({"timestamp": NOW - 60 * i, "app_name": "chrome", "window_title": title,
                                       "ocr_text": text, "image_hash": name,
                                       "url": f"https://{name}.example/"})] = name
        private = db.insert_capture({"timestamp": NOW, "app_name": "chrome", "window_title": "Secret framboisier",
                                     "ocr_text": "framboisier", "image_hash": "private"})
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (private,))

    def ask(self, query, **limits):
        answer = search(SearchRequest(query=query, mode="text", **limits))
        return [self.ids[r.id] for r in answer.results], answer.close_words

    def test_mistakes_pieces_and_wrong_words(self):
        for query, page in (("franboises", "recipe"), ("framobises", "recipe"), ("marmitton", "recipe"),
                            ("mousta", "bike"), ("tricité électrique moustache", "bike"), ("lectrique", "bike"),
                            ("notificati", "code"), ("websoket", "code"), ("exponentielle retry", "code"),
                            ("piano guitare", "video"), ("tube", "video"), ("debutent piano", "video"), ("garniture au chocolat amande", "recipe")):
            with self.subTest(query):
                self.assertEqual(self.ask(query)[0][:1], [page])

    def test_exact_words_stay_first_and_nothing_is_invented(self):
        found, close = self.ask("livraison offerte")
        self.assertEqual(found[0], "bike")
        self.assertEqual(self.ask("zzqxwvk"), ([], []))
        self.assertEqual(self.ask("four")[1], [])
        self.assertEqual(self.ask("zzqxwvk iano")[0], [], "one vague likeness in two words")

    def test_the_word_understood_is_told_and_private_pages_never_come(self):
        found, close = self.ask("franboises")
        self.assertEqual(found, ["recipe"])
        self.assertTrue(any(word.startswith("frambois") for word in close))
        self.assertEqual(self.ask("framboisie")[0], ["recipe"])

    def test_limits_of_time_and_application_still_hold(self):
        self.assertEqual(self.ask("franboises", end_ts=NOW - 600)[0], [])
        self.assertEqual(self.ask("franboises", app_filter="code")[0], [])

    def test_a_sentence_with_a_moment_accepts_a_mistake(self):
        found = recall.search("la page avec les franboises aujourd'hui", datetime.now())["results"]
        self.assertEqual([self.ids[r["id"]] for r in found][:1], ["recipe"])

    def test_distance(self):
        for a, b, steps in (("figma", "figma", 0), ("fgima", "figma", 1), ("figa", "figma", 1), ("figmas", "figma", 1),
                            ("pigna", "figma", 2), ("notion", "figma", 3)):
            self.assertEqual(half_words.distance(a, b, 2), steps, (a, b))


if __name__ == "__main__":
    unittest.main()
