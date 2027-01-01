"""Items of any site: the same address on both sides, numbers that are not cards, cards that still are."""
import _isolated  # noqa: F401
import json
import random
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
from feed_identity import item_key, public_page  # noqa: E402
from redaction import _BRANDS, _luhn, contains_credentials, redact_text  # noqa: E402

SHAPES = {   # kind of site -> address with a number of this many digits
    "short videos": ("https://www.tiktok.com/@studio/video/{}", 19, "7"),
    "photos": ("https://photos.example/photos/lea/{}/", 11, "5"),
    "news": ("https://www.daily.example/monde/article/2026/12/30/le-phare-rouvre_{}_3210.html", 7, "6"),
    "news by number": ("https://actu.example/a/{}", 9, None),
    "video news": ("https://www.info.example/news/world-europe-{}", 8, "6"),
    "shop": ("https://www.shop.example/p/mug/{}", 13, None),
    "marketplace": ("https://www.market.example/itm/{}", 12, None),
    "wholesale": ("https://www.wholesale.example/item/{}.html", 16, "1005"),
    "forum": ("https://forum.example/threads/semis-de-tomates.{}/page-2", 9, None),
    "homes": ("https://homes.example/for-sale/details/{}/", 9, None),
    "posts": ("https://social.example/@marin/{}", 18, "11"),
    "stories": ("https://stories.example/p/{}-un-titre-en-mots", 14, None),
    "dated": ("https://blog.example/2026-12-30-{}", 10, None),
}


def generated(count=400):
    numbers = random.Random(7)
    for kind, (shape, digits, start) in SHAPES.items():
        for _ in range(count):
            number = (start or str(numbers.randrange(1, 10))) + "".join(str(numbers.randrange(10)) for _ in range(digits))
            yield kind, shape.format(number[:digits]), number[:digits]


def cards():
    """The numbers payment companies publish for tests, of every length."""
    return ["4111111111111111", "4012888888881881", "4222222222222", "5555555555554444", "5105105105105100", "378282246310005",
            "371449635398431", "6011111111111117", "3530111333300000", "30569309025904", "2223003122003222", "6200000000000005"]


class Addresses(unittest.TestCase):
    def test_the_numbers_of_pages_are_kept(self):
        refused, total = {}, 0
        for kind, address, number in generated():
            total += 1
            text = json.dumps({"title": "Le phare", "url": address})
            if contains_credentials(text):
                refused.setdefault(kind, []).append(address)
                # Only a number that really could be a card, one in ten of those that start like one.
                self.assertTrue(_BRANDS.fullmatch(number) and _luhn(number), address)
            else:
                self.assertEqual(redact_text(text), text)
        self.assertGreater(total, 5000)
        self.assertLess(sum(map(len, refused.values())) / total, 0.01, {k: len(v) for k, v in refused.items()})

    def test_cards_and_personal_numbers_stay_refused_in_and_around_an_address(self):
        for card in cards():
            self.assertTrue(_luhn(card) and _BRANDS.fullmatch(card), card)
            groups = "-".join(card[i:i + 4] for i in range(0, len(card), 4))
            for text in (card, f"https://shop.example/pay/{card}", f"https://shop.example/pay/{card}/done", f"https://shop.example/a-{card}",
                         f"https://shop.example/pay/{groups}", f"https://shop.example/a/123456789012345?c={card}", f"https://shop.example/a#{card}",
                         f"https://shop.example/a/123456789 {card}", f"{card} https://shop.example/a/123456789", f"https://shop.example/a?id={card}",
                         f"shop.example/pay/{card}", f"http://shop.example/pay/{card}"):
                with self.subTest(text=text):
                    self.assertTrue(contains_credentials(text))
                    self.assertNotIn(card, redact_text(text).replace("-", ""))
        for text in ("https://shop.example/a?id=1234567890123456", "https://shop.example/a?n=123456789", "https://shop.example/u/123-45-6789",
                     "1234567890123456", "123-45-6789", "123456789", "https://192.168.1.1/a/1234567890123456", "https://localhost/a/1234567890123456",
                     "http://shop.example/a/1234567890123456"):
            self.assertTrue(contains_credentials(text), text)

    def test_secrets_in_an_address_stay_refused(self):
        key = "sk-proj-" + "a1B2c3D4e5F6g7H8" * 3
        for text in (f"https://api.example/v1/{key}", f"https://site.example/a/123456789?access_token={key}", "https://lea:hunter22@site.example/a/123456789",
                     "https://site.example/reset/token=abcdef123456", "https://site.example/a/123456789?password=hunter22",
                     "https://site.example/a/ghp_" + "a1B2c3D4e5" * 4, "https://site.example/cb/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.abc"):
            self.assertTrue(contains_credentials(text), text)

    def test_the_two_sides_agree_on_the_address_of_an_item(self):
        links = [address for _, address, _ in generated(5)] + [
            "https://www.shop.example/Livre-de-cuisine/dp/B0CX23V2ZK/ref=sr_1_3?crid=2X&dib=ey&keywords=x&sr=8-3", "https://news.example/item?id=4242",
            "https://forum.example/viewtopic.php?f=1&t=33&sid=0af3", "https://forum.example/showthread.php?12345-Un-titre", "https://a.example/x?code=12",
            "https://a.example/p/shirt?variant=12&ref=home", "https://a.example/p/blue-shirt-xl?variant=12&ref=home", "https://a.example/#/x/1",
            "https://a.example/une-page-de-blog/?utm_source=x&gclid=1#more", "https://a.example/caf%C3%A9/le%20phare", "https://a.example/été", "https://a.example/?p=12",
            "https://a.example/", "http://10.0.0.1/a/12345", "https://nas.local/a/12345", "https://a.example:8443/a/12345", "https://x@a.example/a/12345",
            "https://youtu.be/12345678901?si=abc", "https://x.com/a/status/123/photo/1", "https://a.example/e?storyId=5&at_medium=x", "https://A.Example/b?q=a+b&"]
        script = ("const p=require('./browser-extension/capture-policy.js');const links=JSON.parse(require('fs').readFileSync(0,'utf8'));"
                  "process.stdout.write(JSON.stringify(links.map(l=>{const c=p.canonical(l);return [c,c&&p.itemKey(c),p.itemKey(l)]})))")
        answers = json.loads(subprocess.run(["node", "-e", script], cwd=ROOT, input=json.dumps(links), capture_output=True, encoding="utf-8", check=True).stdout)
        kept = 0
        for link, (address, key, as_given) in zip(links, answers):
            with self.subTest(link=link):
                if address:
                    kept += 1
                    found = item_key({"url": address, "source": "browser"})
                    self.assertEqual(":".join(found) if found else None, key)
                if as_given is None or as_given.startswith("web:"):   # not in its final form: no key on either side
                    found = item_key({"url": link, "source": "browser"})
                    self.assertEqual(":".join(found) if found else None, as_given)
        self.assertGreater(kept, 70)
        self.assertEqual(answers[len(SHAPES) * 5][0], "https://www.shop.example/Livre-de-cuisine/dp/B0CX23V2ZK")
        self.assertIsNone(answers[links.index("https://a.example/x?code=12")][0])   # without its code, another page

    def test_an_item_of_any_site_is_not_a_page_known_to_be_public(self):
        """The rule on words such as "bank" in a title keeps applying everywhere but on videos and posts."""
        self.assertIsNotNone(item_key({"url": "https://bank.example/accounts/12345", "source": "browser"}))
        self.assertFalse(public_page("https://bank.example/accounts/12345"))
        self.assertIsNone(item_key({"url": "https://a.example/a/12345", "source": "screen"}))


if __name__ == "__main__":
    unittest.main()
