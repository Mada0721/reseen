"""Finding a picture from a fragment or a description, with misleading clues. Drawn scenes only.

    python tests/measure/clues/run_visual.py dev|heldout [-v]

dev holds one half of the scenes of benchmark_visual_search.py, heldout the other half with other
drawings of them: never tune with heldout. What is searched for and absent comes from the half that
is not in the memory. Each scene was seen three times: an old, badly compressed thumbnail, inside a
page, then a clean thumbnail. Everything goes through the real index and the real search.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon"), str(ROOT / "tests")]
COLOURS = {"blue": "yellow", "red": "green", "green": "purple", "orange": "blue", "bleu": "jaune", "bleue": "jaune",
           "rouge": "vert", "rouges": "vertes", "vert": "violet", "verte": "violette"}
NAMES = ("Artemis Borealis Cassini Discovery Europa Falcon Galileo Hubble Jupiter Kepler Mercury Neptune "
         "Orion Pallas Quasar Rosetta Sputnik Triton Umbra Voyager Wolfram Xenon Ymir Zenith").split()


def main():
    name = sys.argv[1]
    half, seed = (0, 3) if name == "dev" else (1, 41)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.environ["RESEEN_DATA"] = folder
        import logging
        logging.disable(logging.WARNING)
        import benchmark_visual_search as scenes
        import visual_search as visual
        from config import config
        from db import db
        if not visual.model_ready():
            raise SystemExit("Set RESEEN_MODELS to a prepared model folder")
        visual.available = lambda: True
        drawn = list(scenes.SCENES.items())
        here = [(i, *item) for i, item in enumerate(drawn) if i % 2 == half]
        missing = [(i, *item) for i, item in enumerate(drawn) if i % 2 != half]

        def keep(image, ts, title, url, quality=88, size=384):
            image = image.copy()
            image.thumbnail((size, size))
            path = Path(folder) / f"{ts}.jpg"
            image.save(path, "JPEG", quality=quality)
            key = db.insert_capture(dict(timestamp=ts, app_name="chrome", window_title=title, url=url, source="browser",
                                         image_path=str(path), image_hash=str(ts)))
            visual.indexer.index_one(key)
            return key

        def crop(image, part, dx, dy):
            w, h = image.size
            left, top = round((1 - part) * w * dx), round((1 - part) * h * dy)
            return image.crop((left, top, left + round(part * w), top + round(part * h)))

        seen, pictures = {}, {}
        for i, draw, _ in here:
            url = f"https://www.youtube.com/watch?v={i:011d}"
            picture = pictures[i] = scenes.render(draw, seed, False)
            seen[i] = [keep(picture, 1000 + i, NAMES[i], url, 45, 320),
                       keep(scenes.render(draw, seed, True), 5000 + i, f"{NAMES[i]} page", f"https://page.test/{i}", 85, 1280),
                       keep(picture, 9000 + i, NAMES[i], url)]
        for n in range(60):
            keep(scenes.render(scenes.distractor, seed * 1000 + n, n % 3 == 0), 2000 + n * 100, f"other {n}", f"https://other.test/{n}")

        def look(kind, found, right=None):
            ids = [hit["id"] for hit in found]
            place = min((ids.index(key) for key in seen[right] if key in ids), default=99) if right is not None else 99
            return place

        table, spent = {}, []

        def note(kind, *values):
            table.setdefault(kind, []).append(values)

        def similar(*args, **options):
            started = time.perf_counter()
            hits = visual.similar(*args, **options)
            spent.append(1000 * (time.perf_counter() - started))
            return hits, bool(hits) and not any(map(visual.convincing, hits))

        for n, (i, draw, (fr, en)) in enumerate(here):
            other = NAMES[here[(n + 1) % len(here)][0]]
            for kind, part in (("fragment, 64% of it", .8), ("fragment, 25% of it", .5)):
                piece = crop(pictures[i], part, .3 + .4 * (n % 2), .5)
                hits, weak = similar(piece)
                note(kind, look(kind, hits, i), weak, hits[0]["score"] if hits else 0, any(h["area"] for h in hits[:5]))
                hits, weak = similar(piece, query=other)
                note(kind + " and a wrong word", look(kind, hits, i), weak, 0, 0)
            hits, weak = similar(crop(pictures[i], .8, .5, .5), order="earliest")
            note("the earliest of three", 0 if hits and hits[0]["id"] == seen[i][0] else 99, weak, 0, 0)
            for text in (fr, en):
                wrong = " ".join(COLOURS.get(word, word) for word in text.split())
                for kind, words in (("description", text), *([("description, wrong colour", wrong)] if wrong != text else [])):
                    hits = visual.search(words)
                    note(kind, look(kind, hits, i), bool(hits) and hits[0]["score"] < visual.SURE_LOOK, hits[0]["score"] if hits else 0, 0)
        for n, (i, draw, texts) in enumerate(missing):
            for part in (.8, .5):
                hits, weak = similar(crop(scenes.render(draw, seed, False), part, .3 + .4 * (n % 2), .5))
                note("absent fragment", 99, weak or not hits, hits[0]["score"] if hits else 0, any(h["area"] for h in hits[:5]))
            for text in texts:
                hits = visual.search(text)
                note("absent description", 99, not hits or hits[0]["score"] < visual.SURE_LOOK, hits[0]["score"] if hits else 0, 0)
        for pair in scenes.ABSENT:
            for text in pair:
                hits = visual.search(text)
                note("absent description", 99, not hits or hits[0]["score"] < visual.SURE_LOOK, hits[0]["score"] if hits else 0, 0)
        print(f"{name}: {len(here)} scenes seen 3 times, 60 other pictures")
        for kind, rows in table.items():
            total = len(rows)
            weak = sum(bool(row[1]) for row in rows)
            if kind.startswith("absent"):
                print(f"  {kind:38} labelled or empty {weak}/{total}, false alarms {total - weak}")
            else:
                good = [row for row in rows if row[0] < 5]
                print(f"  {kind:38} first {sum(row[0] == 0 for row in rows)}/{total}, first five {len(good)}/{total}, "
                      f"found but weak {sum(bool(row[1]) for row in good)}")
            if "-v" in sys.argv:
                print("     ", " ".join(f"{row[2]:.3f}{'*' if row[3] else ''}" for row in sorted(rows, key=lambda r: r[2])))
        print(f"  picture search {np.median(spent):.0f} ms median, model included")


main()
