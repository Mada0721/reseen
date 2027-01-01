"""Work of the processor for one screen capture, stage by stage, on drawn pages. Never reads the person's memory.

    python tests/measure/capture_cost.py [pages]

Seconds of processor, not of waiting: a computer busy with something else changes them much less than a clock.
The real readers and models are used when they are installed (RESEEN_MODELS for the models).
"""
import os
import random
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import psutil
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon"), str(ROOT / "tests")]
WORDS = ("garden budget meeting recipe travel invoice window music history science market camera forest "
         "station library kitchen project report season harbour").split()


def page(seed, size=(1920, 1080)):
    """An article with a side bar and two photos."""
    import numpy as np
    rng = random.Random(seed)
    image = Image.new("RGB", size, "white")
    draw, font = ImageDraw.Draw(image), ImageFont.truetype("segoeui.ttf", 18)
    for y in range(90, size[1] - 40, 28):
        draw.text((330, y), " ".join(rng.choice(WORDS) for _ in range(11)), font=font, fill=(30, 30, 30))
        if y % 56 < 28:
            draw.text((30, y), " ".join(rng.choice(WORDS) for _ in range(2)), font=font, fill=(60, 60, 90))
    noise = np.random.default_rng(seed)
    for top in (90, 560):
        small = Image.fromarray(noise.integers(0, 255, (9, 13, 3), np.uint8)).resize((560, 380), Image.BICUBIC)
        image.paste(small, (1320, top))
    return image


def main(count):
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    os.environ["RESEEN_DATA"] = folder.name
    import logging
    logging.disable(logging.CRITICAL)
    import main as service
    import picture_files
    import vector_upkeep
    import visual_search
    from config import config
    from db import db
    config.set("visual_search_enabled", True)
    spent, inside = defaultdict(float), []

    def watch(owner, name, label):
        real = getattr(owner, name)

        def timed(*args, **more):
            begin, before = time.process_time(), len(inside)
            inside.append(0.0)
            try:
                return real(*args, **more)
            finally:
                total = time.process_time() - begin
                spent[label] += total - inside.pop()
                if before:
                    inside[-1] += total
        setattr(owner, name, timed)

    watch(service.ocr_engine, "extract", "reading the text")
    watch(service, "protect", "hiding secrets, without reading")
    watch(service.screen_capture, "image_to_hash", "fingerprint")
    watch(service.screen_capture, "save_image", "picture written")
    watch(service.screen_capture, "save_thumbnail", "thumbnail")
    watch(service, "embed_text", "meaning of the page")
    watch(service.db, "insert_capture", "written to the memory")
    watch(service.db, "insert_chunks", "written to the memory")
    watch(service.db, "get_stats", "counts for the window")
    pages = [page(seed) for seed in range(count + 1)]
    print(f"computer busy at {psutil.cpu_percent(1):.0f} %, reader {service.ocr_engine.active_engine}, "
          f"picture model {'ready' if visual_search.model_ready() else 'missing'}")
    for number, image in enumerate(pages):
        if number == 1:
            spent.clear()   # the first one loads the models
            begun, clock = time.process_time(), time.perf_counter()
        service.process_capture(image, service.screen_capture.image_to_hash(image), "chrome", f"Page {number}",
                                f"https://a.test/{number}", 0, int(time.time()) + number)
        if number == 0:
            visual_search.indexer.index_one(1)
            db.prepared.clear()
            vector_upkeep.run(db, 0)
    at_once, waited = time.process_time() - begun, time.perf_counter() - clock
    spent["the rest"] = at_once - sum(spent.values())
    with db.conn() as c:
        ids = [row[0] for row in c.execute("SELECT id FROM captures WHERE id>1")]
    assert len(ids) == count, f"{len(ids)} captures of {count} kept"
    later = {}
    begun = time.process_time()
    for key in ids:
        visual_search.indexer.index_one(key)
    later["look of the picture"] = time.process_time() - begun
    begun = time.process_time()
    for path in db.pictures_ending(picture_files.PROVISIONAL)[1:]:
        picture_files.pack(path)
    later["picture compressed"] = time.process_time() - begun
    begun = time.process_time()
    vector_upkeep.run(db, 0)
    later["meaning of its parts"] = time.process_time() - begun
    for title, stages in ((f"at once ({waited / count:.2f} s by the clock)", spent), ("later, in quiet moments", later)):
        print(f"{title}: {sum(stages.values()) / count:.2f} s of processor for each capture")
        for label, seconds in sorted(stages.items(), key=lambda item: -item[1]):
            print(f"  {label:34} {seconds / count:6.3f}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8)
