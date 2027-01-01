"""Measures for followed folders: reading of scanned pages in French and English, its cost, and how often a
result reopens the right file after renames, moves, copies, replacements and exchanges.

    python tests/measure/scans.py [dpi ...]
"""
import os
import random
import re
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "daemon")]
import _isolated
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import idle
from config import config
from connectors import page_reader
from connectors.file_watcher import FileWatcherConnector
from db import db
from half_words import fold
from original_files import locate
from test_pdf import pdf

TEXTS = {
    "fr": "Le présent contrat est conclu entre la société de menuiserie et le propriétaire de l'appartement. Les travaux "
          "débuteront après réception de l'acompte et seront achevés avant la fin de l'été. Une pénalité de retard sera "
          "appliquée au-delà de trois semaines. Le règlement s'effectue par virement bancaire à trente jours. Toute "
          "réclamation doit être adressée par courrier recommandé à l'adresse du siège. ",
    "en": "This agreement is made between the carpenter and the owner of the apartment. The work will begin once the "
          "deposit has been received and will be completed before the end of summer. A late fee applies beyond three "
          "weeks. Payment is due by bank transfer within thirty days. Any claim must be sent by registered mail to the "
          "address of the head office. "}


def sheet(text, font, size, seed):
    """An A4 page at 200 dpi, slightly turned, grey and noisy, as an office scanner gives it."""
    dice = random.Random(seed)
    page = Image.new("L", (1654, 2339), 245)
    draw, letter = ImageDraw.Draw(page), ImageFont.truetype(font, size)
    words, line, y = (text * 6).split(), "", 170
    shown = []
    for word in words:
        if draw.textlength(f"{line} {word}", font=letter) > 1330:
            draw.text((160, y), line, 40, font=letter)
            shown += line.split()
            line, y = "", y + int(size * 1.5)
            if y > 2100:
                break
        line = f"{line} {word}".strip()
    page = page.rotate(dice.uniform(-1, 1), fillcolor=245, resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(.6))
    return Image.blend(page, Image.effect_noise(page.size, 60).convert("L"), .12), shown


def words(text):
    return re.findall(r"[^\W_]{2,}", text.lower())


def recall(expected, found):
    found = words(found)
    def share(change):
        there = {change(word) for word in found}
        wanted = [change(word) for word in words(" ".join(expected))]
        return sum(word in there for word in wanted) / len(wanted)
    return share(str), share(fold)


def reading(folder, resolutions):
    for dpi in resolutions:
        page_reader.DPI = dpi
        for language, text in TEXTS.items():
            exact, plain, took = [], [], []
            for at, (font, size) in enumerate((("arial.ttf", 30), ("times.ttf", 32), ("calibri.ttf", 26), ("cour.ttf", 26), ("times.ttf", 22))):
                image, shown = sheet(text, font, size, at)
                path = folder / f"{language}{at}.pdf"
                image.save(path, "PDF", resolution=200, quality=50)
                started, cpu = time.perf_counter(), time.process_time()
                found = page_reader.read(page_reader.render(path, 1), path.name)
                took.append((time.perf_counter() - started, time.process_time() - cpu))
                a, b = recall(shown, found)
                exact.append(a), plain.append(b)
            print(f"{dpi} dpi {language}: words exact {statistics.mean(exact):.1%} (worst {min(exact):.1%}), without accents "
                  f"{statistics.mean(plain):.1%}; {statistics.median(t for t, _ in took):.2f} s a page, processor "
                  f"{statistics.median(c for _, c in took):.2f} s", flush=True)


def pace(folder, pages=6):
    """The real background thread on a long scan, with its rests."""
    sheets = [sheet(TEXTS["fr"], "arial.ttf", 30, at)[0] for at in range(pages)]
    sheets[0].save(folder / "contract.pdf", "PDF", save_all=True, append_images=sheets[1:], resolution=200, quality=50)
    idle.at_rest = lambda: True
    watcher = FileWatcherConnector([str(folder)])
    watcher._scan(folder)
    started, cpu, first = time.perf_counter(), time.process_time(), None
    watcher.reader.start()
    while watcher.reader.waiting() and time.perf_counter() - started < 120:
        time.sleep(.05)
        first = first or (time.perf_counter() - started if db.search_fts('"menuiserie"') else None)
    took, used = time.perf_counter() - started, time.process_time() - cpu
    watcher.stop()
    print(f"in the background: {pages / took * 60:.0f} pages a minute, {used / took:.0%} of one core "
          f"({used / took / os.cpu_count():.1%} of the computer), first page found after {first:.1f} s")


# ── Reopening ─────────────────────────────────────────────

def cases(folder, away):
    """name -> (what happens to `a`, where the right answer is now, or None when nothing may be opened)."""
    def moved(to):
        return lambda a, b: a.rename(to(a)) and to(a)
    def exchange(a, b):
        third = a.with_name("third.pdf")
        a.rename(third), b.rename(a), third.rename(b)
        return b
    def replaced(a, b):
        copy = away / f"copy-{a.name}"
        shutil.copyfile(a, copy), os.replace(copy, a)
        return a
    def another(a, b):
        gone = a.rename(away / f"gone-{a.name}")
        a.write_bytes(pdf(["Another", "document"]))
        return None if gone else None
    def another_and_moved(a, b):
        there = a.rename(folder / "deep" / a.name)
        a.write_bytes(pdf(["Another", "document"]))
        return there
    def crossed(a, b):                                    # as from another disk: new number, same bytes
        there = folder / "deep" / a.name
        shutil.copyfile(a, there), a.unlink()
        return there
    def copied(a, b):
        shutil.copyfile(a, folder / "deep" / f"copy-{a.name}")
        return a
    def over(a, b):
        os.replace(b, a)
        return None
    return {"left alone": lambda a, b: a, "renamed": moved(lambda a: a.with_name("new-" + a.name)),
            "moved": moved(lambda a: folder / "deep" / a.name), "renamed and moved": moved(lambda a: folder / "deep" / ("n-" + a.name)),
            "folder renamed": None, "copied": copied, "moved from another disk": crossed, "saved in place of itself": replaced,
            "names exchanged": exchange, "another file at its place": another, "moved, another at its place": another_and_moved,
            "overwritten by another": over, "moved out": moved(lambda a: away / a.name) and (lambda a, b: a.rename(away / a.name) and None),
            "deleted": lambda a, b: a.unlink()}


def reopening(folder, away):
    (folder / "deep").mkdir()
    right = {"before": 0, "at once": 0, "after a look": 0}
    wrong, total = dict.fromkeys(right, 0), 0
    slowest = 0
    for number, (name, act) in enumerate(cases(folder, away).items()):
        home = folder / f"case{number}"
        home.mkdir()
        a, b = home / f"a{number}.pdf", home / f"b{number}.pdf"
        a.write_bytes(pdf([f"first"], [f"alpha{number}"])), b.write_bytes(pdf([f"first"], [f"beta{number}"]))
        content = a.read_bytes()
        FileWatcherConnector([str(folder)])._scan(folder)
        row, = db.search_fts(f'"alpha{number}"')
        if act:
            expected = act(a, b)
        else:
            home.rename(folder / f"other{number}")
            expected = folder / f"other{number}" / a.name
        total += 1
        def judge(kind, opened):
            good = opened is None if expected is None else opened is not None and os.path.samefile(opened, expected)
            right[kind] += good
            wrong[kind] += opened is not None and Path(opened).read_bytes() != content
        judge("before", str(a) if a.is_file() else None)    # what earlier versions showed: the saved place
        started = time.perf_counter()
        for kind in ("at once", "after a look"):
            found = locate(db.get_capture(row["id"]))
            judge(kind, found.get("path") if found.get("opens") else None)
            slowest = max(slowest, time.perf_counter() - started)
            FileWatcherConnector([str(folder)])._scan(folder)
            started = time.perf_counter()
    for kind in right:
        print(f"reopening, {kind}: {right[kind]}/{total} right, {wrong[kind]} wrong file")
    print(f"slowest answer {slowest * 1000:.0f} ms")


def many(folder, files=5000):
    for at in range(files):
        if at % 100 == 0:
            (folder / f"f{at // 100}").mkdir()
        (folder / f"f{at // 100}" / f"{at}.txt").write_text(f"note number {at}", encoding="utf-8")
    watcher = FileWatcherConnector([str(folder)])
    watcher._load()
    for entry in folder.rglob("*.txt"):
        found = entry.stat()
        watcher._seen[str(entry)] = found.st_mtime_ns, found.st_size, found.st_birthtime_ns
    started = time.perf_counter()
    watcher._scan(folder)
    print(f"one look at {files} unchanged files: {(time.perf_counter() - started) * 1000:.0f} ms")
    started = time.perf_counter()
    from original_files import _elsewhere
    _elsewhere({"file_id": "none", "file_size": 1})
    print(f"looking for a lost file among them: {(time.perf_counter() - started) * 1000:.0f} ms")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=os.environ.get("RESEEN_MEASURE") or None, ignore_cleanup_errors=True) as temp:
        temp = Path(temp).resolve()
        folders = [temp / name for name in ("read", "pace", "again", "away", "many")]
        for folder in folders:
            folder.mkdir()
        config.set("connector_file_watch_dirs", [str(folder) for folder in folders if folder.name != "away"])
        import embeddings
        embeddings._get_model = lambda: None     # the meaning is prepared elsewhere: not measured here
        usual = page_reader.DPI
        reading(folders[0], [int(word) for word in sys.argv[1:]] or [usual])
        page_reader.DPI = usual
        pace(folders[1])
        reopening(folders[2], folders[3])
        many(folders[4])
