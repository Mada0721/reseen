"""How often a page is found again from half a memory. Prints rates only, never any content.

    RESEEN_DATA=<a copy of a memory> python tests/measure/partial.py

Each question comes from a real page: two or three of its telling words, then damaged the way
people remember. A page counts as found when it, or another capture of it, is in the first five.
"""
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

if "RESEEN_DATA" not in os.environ:
    raise SystemExit("Set RESEEN_DATA to a copy of a memory")
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]

from api.models import SearchRequest
from api.routes.search import search
from db import db
from half_words import fold
from screen_windows import clean_title

PAGES, TOP = 90, 5
rng = random.Random(4)


def typo(word):
    at = rng.randrange(1, len(word) - 1)
    return rng.choice((word[:at] + word[at + 1:],                           # a letter forgotten
                       word[:at] + word[at + 1] + word[at] + word[at + 2:],  # two swapped
                       word[:at] + rng.choice("aeiourst") + word[at + 1:],   # another one
                       word[:at] + word[at] + word[at:]))                    # doubled


def longest(words):
    return max(range(len(words)), key=lambda i: len(words[i]))


def one(words, change):
    at = longest(words)
    return [change(w) if i == at else w for i, w in enumerate(words)]


KINDS = {
    "exact words": lambda w, _: w,
    "one typing mistake": lambda w, _: one(w, typo),
    "a mistake in each word": lambda w, _: [typo(x) for x in w],
    "beginnings of words": lambda w, _: [x[:max(4, len(x) * 2 // 3)] for x in w],
    "a piece from inside": lambda w, _: one(w, lambda x: x[2:]),
    "one wrong word": lambda w, other: w + [other],
    "wrong word and mistake": lambda w, other: one(w, typo) + [other],
}


def page(row):
    return row["app_name"], clean_title(row["window_title"])


def main():
    with db.conn() as c:
        rows = [dict(r) for r in c.execute("SELECT id,app_name,window_title,ocr_text FROM captures "
                                           "WHERE is_private=0 AND length(ocr_text)>200 AND window_title<>''")]
    words_of = {r["id"]: set(re.findall(r"[a-z]{6,16}", fold(r["ocr_text"]))) for r in rows}
    pages, common = {}, Counter()
    for r in rows:
        pages.setdefault(page(r), r)
    for key in pages:
        seen = set().union(*(words_of[r["id"]] for r in rows if page(r) == key)) if len(rows) < 3000 else words_of[pages[key]["id"]]
        common.update(seen)
    chosen = rng.sample(sorted(pages, key=str), min(PAGES, len(pages)))
    vocabulary = sorted(w for w, n in common.items() if n == 1)
    found, asked, times = defaultdict(int), defaultdict(int), []
    for key in chosen:
        telling = sorted(w for w in words_of[pages[key]["id"]] if 1 <= common[w] <= 3)
        if len(telling) < 3:
            continue
        words, other = rng.sample(telling, rng.choice((2, 3))), rng.choice(vocabulary)
        for kind, damage in KINDS.items():
            started = time.perf_counter()
            results = search(SearchRequest(query=" ".join(damage(words, other)), mode="hybrid", limit=30)).results
            times.append(time.perf_counter() - started)
            asked[kind] += 1
            found[kind] += any((r.app_name, clean_title(r.window_title)) == key for r in results[:TOP])
    print(f"{len(rows)} captures, {asked['exact words']} pages asked")
    for kind in KINDS:
        print(f"{kind:26} {100 * found[kind] / asked[kind]:4.0f} %")
    times.sort()
    print(f"median {1000 * times[len(times) // 2]:.0f} ms, slowest {1000 * times[-1]:.0f} ms")


if __name__ == "__main__":
    main()
