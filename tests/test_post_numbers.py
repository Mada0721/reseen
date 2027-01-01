"""A post keeps its address: its public number is as long as a card number and is not one."""
import _isolated  # noqa: F401
import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
from redaction import contains_credentials, redact_text  # noqa: E402

CARD = "4111 1111 1111 1111"
POST = "https://x.com/studio/status/1873429871234567890"


class PostNumbers(unittest.TestCase):
    def test_the_address_of_a_post_is_kept_whatever_its_number(self):
        numbers = random.Random(1)
        for _ in range(300):
            number = numbers.randrange(10 ** 14, 21 * 10 ** 17)
            for address in (f"https://x.com/studio/status/{number}", f"https://twitter.com/a_b/status/{number}/photo/1",
                            f"https://mobile.twitter.com/a/status/{number}?s=20"):
                self.assertFalse(contains_credentials(address), address)
        for text in (f"A green motor {POST}", f"({POST})", json.dumps({"url": POST, "seen_on": {"url": POST}})):
            self.assertEqual(redact_text(text), text)

    def test_a_card_is_hidden_everywhere_else(self):
        for text in (CARD, CARD.replace(" ", ""), f"{POST} {CARD}", f"{CARD} {POST}", f"{POST}?card={CARD.replace(' ', '')}",
                     f"{POST}-4111-1111-1111-1111", f"{POST} 4111111111111111", "1873429871234567890",
                     f"https://shop.example/studio/status/{CARD.replace(' ', '')}",
                     f"https://x.com.shop.example/studio/status/{CARD.replace(' ', '')}",
                     f"https://x.com/studio/pay/{CARD.replace(' ', '')}",
                     "https://user:hunter22@x.com/studio/status/1873429871234567890"):
            self.assertTrue(contains_credentials(text), text)
            hidden = redact_text(text)
            self.assertNotIn("4111", hidden.replace(" ", ""))
            self.assertEqual(redact_text(hidden), hidden)


if __name__ == "__main__":
    unittest.main()
