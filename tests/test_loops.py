"""Comparison table and coverage, from the pages really captured."""
import atexit
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "daemon"), str(ROOT)]
if "config" not in sys.modules:
    os.environ["RESEEN_DATA"] = tempfile.mkdtemp(dir=ROOT / "tests")

import comparison
import config
import coverage
import db as db_module
from privacy import privacy_engine

assert config.DATA_DIR.resolve().is_relative_to(ROOT.resolve())
NOW = int(time.time())
HOUR = 3600


def tearDownModule():
    atexit.register(shutil.rmtree, config.DATA_DIR, ignore_errors=True)


class Case(unittest.TestCase):
    def setUp(self):
        db_module.db.__init__()
        db_module.db.purge_all()

    def add(self, title, url, ago, text="", **extra):
        self.count = getattr(self, "count", 0) + 1
        return db_module.db.insert_capture({"timestamp": NOW - ago, "app_name": "chrome", "window_title": title,
                                            "url": url, "image_hash": f"h{self.count}", "ocr_text": text, **extra})

class ComparisonTests(Case):
    def test_amounts_as_shops_write_them(self):
        for text, expected in (("1 299,90 €", (1299.9, "EUR")), ("$1,299.99", (1299.99, "USD")), ("55€50", (55.5, "EUR")),
                               ("1.299 €", (1299.0, "EUR")), ("£12", (12.0, "GBP")), ("77,35 c\n1 €", (77.35, "EUR"))):
            self.assertEqual(comparison.prices(text)[0][1:3], expected, text)
        for text in ("Livraison 4,99 €", "version 2.50", "9,99 € / mois", "Free shipping from $50"):
            self.assertEqual(comparison.prices(text), [], text)

    def test_one_row_per_page_with_the_line_each_value_comes_from(self):
        text = "Accueil\nCasque Zen\nCasque Zen\n89,90 €\nLivraison 5 €\n(120)\n4.6\nVoir aussi\nAutre 20,00 €"
        first = self.add("Casque Zen - Google Chrome", "https://son.test/zen", 300, text)
        again = self.add("Casque Zen - Google Chrome", "https://son.test/zen", 200, text)
        other = self.add("Guide des casques - Google Chrome", "https://guide.test/", 100, "Aucun chiffre")
        table = comparison.build_table([again, first, other])
        self.assertEqual([(r["name"], r["price"] and r["price"]["amount"], r["rating"] and r["rating"]["value"]) for r in table["rows"]],
                         [("Casque Zen", 89.9, 4.6), ("Guide des casques", None, None)])
        self.assertEqual((table["rows"][0]["price"]["text"], table["rows"][0]["url"]), ("89,90 €", "https://son.test/zen"))

    def test_the_price_a_real_shop_repeats_wins(self):
        """Seen on real product pages: other states and formats of the article come first."""
        used_book = "Le Poulpe\nParfait\n11,32 €\nPoche\n5,01 €\nBon\n5,01 €\nPrix standard\n5,01 €\nAutres offres\n3,03 €"
        formats = "Le Petit Prince\nBroché\n9,90€\nPoche\n7,50€\nCD\n16,50€\nAcheter neuf\n750 €\nEn stock"
        self.assertEqual(comparison.main_price(used_book, {"poulpe"})[1], 5.01)
        self.assertEqual(comparison.main_price(formats, {"petit", "prince"})[1], 7.5)
        self.assertIsNone(comparison.main_price("Shure SM57\nB-Stock disponible à partir de 102 €", {"shure"}))
        self.assertEqual(comparison.main_price("Television\n750 €\nCable\n12 €", {"television"})[1], 750)

    def test_lists_of_results_give_no_price_and_private_pages_no_row(self):
        results = self.add("casque - Recherche Google", "https://www.google.com/search?q=casque", 100, "Casque 20,00 €")
        hidden = self.add("Casque", "https://son.test/x", 100, "20,00 €")
        with db_module.db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (hidden,))
        rows = comparison.build_table([results, hidden, 999])["rows"]
        self.assertEqual([(r["capture_id"], r["price"]) for r in rows], [(results, None)])


class CoverageAndAccessTests(Case):
    def test_gaps_are_the_periods_without_capture(self):
        noon = int(datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
        for at in (noon, noon + 60, noon + 3600):
            self.add("Page", "https://a.test/", NOW - at)
        data = coverage.today(noon + 4000)
        self.assertEqual((data["captures"], data["gaps"]), (3, [{"from": noon + 60, "to": noon + 3600}]))

    def test_only_the_app_reads_them(self):
        from fastapi.testclient import TestClient
        from api.main import app
        from api.main import get_api_token, get_ingest_token
        client = TestClient(app, base_url="http://127.0.0.1:47891")
        for token, expected in ((get_api_token(), 200), (get_ingest_token(), 401)):
            for method, path, body in (("GET", "/api/coverage", None),
                                       ("POST", "/api/comparison", {"capture_ids": [1]})):
                answer = client.request(method, path, json=body, headers={"Authorization": f"Bearer {token}"})
                self.assertEqual(answer.status_code, expected, path)


if __name__ == "__main__":
    unittest.main()
