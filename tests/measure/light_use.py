"""Processor used by the service while someone reads: a page every half minute, a little scrolling, then nothing moves.

    python tests/measure/light_use.py [seconds] [reading|scrolling] [code to run]

The real threads run on drawn pages: the screen is never looked at. What Windows itself spends to draw a window
for us is therefore missing: the numbers of pictures and glances are printed, with their cost measured apart.
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve()
seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 120
kind = sys.argv[2] if len(sys.argv) > 2 else "reading"
ROOT = Path(sys.argv[3]) if len(sys.argv) > 3 else HERE.parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon"), str(HERE.parent)]
PICTURE, GLANCE, SURVEY = .031, .0016, .010   # seconds of processor for one of each, 1920x1032 on an i7-8750H


def main():
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    os.environ["RESEEN_DATA"] = folder.name
    import logging
    logging.disable(logging.CRITICAL)
    import capture_cost
    sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]   # it puts its own version first
    import event_trigger
    import main as service
    import picture_files
    import visual_search
    from config import config
    from db import db
    from PIL import Image
    from screen_windows import Window
    config.set("visual_search_enabled", True)
    config.set("capture_enabled", True)   # of the temporary memory; the pages are drawn
    config.set("pause_on_battery", False)
    pages = [capture_cost.page(seed, (1920, 6000)) for seed in range(3)]
    count = {"grab": 0, "glance": 0, "survey": 0}
    begun = time.monotonic()

    def now():
        """(number of the page, how far it is scrolled, seconds since it moved)"""
        passed = time.monotonic() - begun
        if kind == "scrolling":   # never stops, down then up, another page every twenty seconds
            place = passed % 20 / 20
            return int(passed / 20), int(4900 * 2 * min(place, 1 - place)), 0.0
        number, inside = int(passed / 30), passed % 30
        top = 0
        for at in (8, 16, 24):    # one second for two thirds of a screen
            top += int(700 * min(1, max(0, inside - at)))
        moved = min(inside - at if inside < at + 1 and inside >= at else inside - at - 1 for at in (-1, 8, 16, 24) if inside >= at)
        return number, top, max(0.0, moved)

    def window():
        return Window(5, "chrome", f"Page {now()[0]}", (0, 0, 1920, 1080), 0, True)

    def picture(_=None):
        count["grab"] += 1
        number, top, _ = now()
        return pages[number % 3].crop((0, top, 1920, top + 1080))

    def seen(name):
        def look(_):
            count[name] += 1
            return hash(now()[:2])
        return look
    screen = service.screen_windows
    screen.targets, screen.grab, screen.unchanged = lambda *_a, **_k: [window()], picture, lambda _: True
    screen.glance, screen.survey = seen("glance"), seen("survey")
    service.window_guard.check = lambda *_: (False, f"https://a.test/{now()[0]}")
    service.idle_seconds = lambda: now()[2]
    picture()
    service.embed_text("a page")
    service.ocr_engine.extract(pages[0].crop((0, 0, 800, 600)))
    visual_search.indexer.encoder.encode_screen(Image.new("RGB", (640, 480)), [])
    count.update(grab=0)
    begun, start = time.monotonic(), time.process_time()
    service.pending.start()
    threading.Thread(target=service.ScrollWatch().run, daemon=True).start()
    event_trigger.EventCaptureTrigger(on_trigger=service.on_event_trigger).start()
    visual_search.start()
    picture_files.start()
    longest = 0
    while time.monotonic() - begun < seconds:
        service.capture_cycle()
        longest = max(longest, len(service.pending))
        time.sleep(2)
    used, passed = time.process_time() - start, time.monotonic() - begun
    kept, left = db.get_stats()["total_captures"], len(service.pending)
    windows = count["grab"] * PICTURE + count["glance"] * GLANCE + count["survey"] * SURVEY
    print(f"  code of {Path(service.__file__).parents[1]}")
    print(f"{kind}, {passed:.0f} s, computer busy at {psutil.cpu_percent(1):.0f} %")
    print(f"  {kept} captures kept, {left} still waiting, {longest} at most; {count}")
    print(f"  {used:.1f} s of processor for us and about {windows:.1f} s for Windows: "
          f"{100 * (used + windows) / passed:.1f} % of one core, {100 * (used + windows) / passed / psutil.cpu_count():.2f} % of the computer")
    sys.stdout.flush()
    os._exit(0)


main()
