"""The judge itself: a frozen, balanced and independent set, and no loss without a reason."""
import re
import sys
import unicodedata
import unittest
from collections import Counter
from pathlib import Path

import _isolated  # noqa: F401  (never the real memory)

RECOVERY = Path(__file__).resolve().parent / "measure" / "recovery"
sys.path.insert(0, str(RECOVERY))
import people  # noqa: E402
import run  # noqa: E402
import tasks  # noqa: E402


def words(text):
    text = unicodedata.normalize("NFD", (text or "").casefold().replace("œ", "oe"))
    return re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)))


def asked(name):
    return [task for session in tasks.build(name) for task in session["tasks"]]


class FrozenSet(unittest.TestCase):
    def test_the_held_out_part_did_not_change(self):
        self.assertEqual(tasks.frozen_digest(), tasks.FROZEN_SHA256,
                         "The held-out part is frozen. A real correction needs a new version and a new baseline in docs/measurements.md.")

    def test_it_holds_100_balanced_tasks_with_one_address_each(self):
        rows = asked("held-out")
        self.assertGreaterEqual(len(rows), 100)
        self.assertEqual(len({row["item"] for row in rows}), len(rows))
        self.assertEqual(set(Counter((r["site"], r["language"]) for r in rows).values()), {len(rows) // 4})
        self.assertEqual(set(Counter(r["kind"] for r in rows).values()), {len(rows) // len(tasks.KINDS)})

    def test_a_clue_never_copies_the_title(self):
        for name in tasks.PARTS:
            for row in asked(name):
                clue, title = words(row["clue"]), " " + " ".join(words(row["title"])) + " "
                with self.subTest(row["name"]):
                    self.assertEqual(row["clue"] is None, row["kind"] == "crop")
                    self.assertFalse(clue and f" {' '.join(clue)} " in title)
                    self.assertFalse(any(f" {' '.join(clue[i:i + 4])} " in title for i in range(len(clue) - 3)))

    def test_the_two_parts_share_neither_subject_nor_layout(self):
        held, development = (tasks.build(name) for name in ("held-out", "development"))
        for field in (lambda s: {s["layout"]}, lambda s: {c["title"] for c in s["cards"] if c["role"] != "filler" and len(words(c["title"])) > 3}, lambda s: {t["item"] for t in s["tasks"]}):
            self.assertFalse(set().union(*map(field, held)) & set().union(*map(field, development)))
        self.assertFalse(set(tasks.PARTS["held-out"].OBJECTS) & set(tasks.PARTS["development"].OBJECTS))

    def test_every_expected_address_is_the_length_of_a_real_one(self):
        for row in asked("held-out"):
            self.assertRegex(row["item"], r"^(youtube:[\w-]{11}|x:\d{19})$")


class Accounting(unittest.TestCase):
    def row(self, **changes):
        return {"visible_ms": 900, "delivered": True, "indexed": True, "picture_kept": True, "rank_list": 1,
                "rank_strip": None, "linked": True, **changes}

    def test_every_loss_has_the_reason_of_its_first_stage(self):
        for changes, attempts, flag, expected in (
                ({}, [], 1, None),
                ({"visible_ms": 499, "linked": False}, [], 1, "visible"),
                ({"delivered": False, "indexed": False, "linked": False}, [], 1, "delivered: nothing"),
                ({"delivered": False, "indexed": False, "linked": False}, [{}], 1, "delivered: the memory was offline"),
                ({"indexed": False, "linked": False}, [{}], 1, "indexed"),
                ({"rank_list": None, "picture_kept": False, "linked": False}, [], 2, "ranked: the clue is about the picture"),
                ({"rank_list": None, "linked": False}, [], 1, "ranked: kept, absent"),
                ({"rank_list": 6, "linked": False}, [], 1, "ranked: found below"),
                ({"linked": False}, [], 1, "opened")):
            with self.subTest(expected):
                found = tasks.reason(self.row(**changes), attempts, flag)
                self.assertTrue(found is None if expected is None else found.startswith(expected), found)

    def test_stages_share_one_denominator_and_brief_items_stay_apart(self):
        rows = [self.row(reason=None), self.row(rank_list=7, rank_strip=3, reason=None),
                self.row(rank_list=None, linked=False, reason="ranked"), self.row(visible_ms=100, linked=False, reason="visible"),
                self.row(linked=False, reason=None)]
        found = run.stages(rows)
        self.assertEqual([found[k] for k in ("eligible", "returned", "first_five", "first", "right_link", "too_brief", "unexplained")],
                         [4, 3, 3, 2, 2, 1, 1])

    def test_wilson_interval(self):
        low, high = tasks.wilson(8, 10)
        self.assertAlmostEqual(low, 0.4902, 3)
        self.assertAlmostEqual(high, 0.9433, 3)
        self.assertEqual(tasks.wilson(0, 10)[0], 0)
        self.assertEqual(tasks.wilson(0, 0), (0, 1))


class People(unittest.TestCase):
    ITEMS = [{"site": site, "seen": i} for i in range(4) for site in ("x.com", "youtube.com")]

    def test_methods_and_orders_are_counterbalanced(self):
        first, met = Counter(), Counter()
        for participant in range(4):
            plan = people.order(participant, self.ITEMS)
            self.assertEqual(sorted(i for i, _ in plan), list(range(8)))
            for (a, one), (b, other) in zip(plan[::2], plan[1::2]):
                self.assertEqual({one, other}, set(people.METHODS))
                self.assertEqual(self.ITEMS[a]["site"], self.ITEMS[b]["site"])
                first[one] += 1
            met.update(plan)
        self.assertEqual(first["reseen"], first["usual"])
        self.assertEqual(set(met.values()), {2})

    def test_only_the_expected_item_in_time_is_a_success(self):
        video = "https://www.youtube.com/watch?v=abcdefghijk"
        self.assertEqual(people.outcome("https://youtube.com/watch?v=abcdefghijk&t=9", video, 12)["result"], "found")
        self.assertEqual(people.outcome("https://www.youtube.com/watch?v=abcdefghijK", video, 12), {"result": "wrong item", "seconds": 300})
        self.assertEqual(people.outcome(video, video, 301)["result"], "timeout")
        self.assertEqual(people.outcome(" ", video, 3), {"result": "gave up", "seconds": 300})

    def test_no_speed_is_claimed_when_the_usual_tools_fail(self):
        def person(usual):
            return {"searches": [{"method": "reseen", "result": "found", "seconds": 9}, {"method": "usual", **usual}] * 4}
        failed = people.numbers([person({"result": "timeout", "seconds": 300})])
        self.assertIsNone(failed["times_faster"])
        self.assertEqual((failed["found_by_one_method_only"], failed["p_value"]), ({"reseen": 4, "usual": 0}, 0.125))
        self.assertEqual(people.numbers([person({"result": "found", "seconds": 90})])["times_faster"], 10)

    def test_a_copied_title_is_not_a_memory(self):
        self.assertTrue(people.copied("the old stone bridge", "Crossing The Old  Stone river"))
        self.assertFalse(people.copied("an old bridge in stone", "Crossing the old stone bridge"))


if __name__ == "__main__":
    unittest.main()
