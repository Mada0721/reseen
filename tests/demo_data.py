"""Fill an empty data folder with an invented working day, for filming and end-to-end tests.

Every screen is drawn here and goes through the real capture pipeline: OCR, redaction,
storage, then image indexing when the visual model is available. Nothing is read from the
real screen or the real memory, and an existing memory is never touched.

    .venv/Scripts/python.exe tests/demo_data.py <new folder>
"""
import json
import os
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
W, H = 1920, 1080
# Invented values, written on the screens to check that none of them is stored.
SECRETS = {
    "api_key": "sk-proj-Qm7Zt2Lk9Xw4Rb6Vn3Hs8Jd5", "password": "Tr0mbone-Violet-82",
    "card": "4539 1488 0343 6467", "github": "ghp_u7Yt5Re3Wq1Az9Sx7Dc5Fv3Gb1Hn9Jm7Kl5P",
}


def font(size, mono=False, bold=False):
    from PIL import ImageFont
    name = "consola.ttf" if mono else "segoeuib.ttf" if bold else "segoeui.ttf"
    return ImageFont.truetype(name, size)


def window(title, accent, dark=False):
    from PIL import Image, ImageDraw
    paper, ink = ((30, 31, 36), (222, 224, 230)) if dark else ((255, 255, 255), (38, 41, 48))
    image = Image.new("RGB", (W, H), paper)
    draw = ImageDraw.Draw(image)
    if title:
        draw.rectangle((0, 0, W, 56), fill=accent)
        draw.text((28, 11), title, fill="white", font=font(24))
    return image, draw, ink


def article(title, heading, lines, accent=(70, 84, 110)):
    image, draw, ink = window(title, accent)
    draw.text((260, 130), heading, fill=ink, font=font(52, bold=True))
    for row, line in enumerate(lines):
        draw.text((260, 250 + row * 46), line, fill=(70, 74, 84), font=font(26))
    return image


def code(title, lines):
    image, draw, ink = window(title, (50, 52, 62), dark=True)
    draw.rectangle((0, 56, 300, H), fill=(37, 38, 44))
    for row, line in enumerate(lines):
        draw.text((340, 90 + row * 38), line, fill=ink, font=font(24, mono=True))
    return image


def diagram():
    """No text at all: only its look can bring it back."""
    image, draw, _ = window("", None)
    blue, dark = (47, 107, 230), (24, 62, 150)
    boxes = [(x, y) for x in (240, 800, 1360) for y in (260, 660)]
    for (x, y), (x2, y2) in zip(boxes, boxes[2:]):
        draw.line((x + 320, y + 80, x2, y2 + 80), fill=dark, width=8)
        draw.polygon([(x2, y2 + 80), (x2 - 28, y2 + 64), (x2 - 28, y2 + 96)], fill=dark)
    for x, y in boxes:
        draw.rounded_rectangle((x, y, x + 320, y + 160), 22, fill=blue)
    return image


def teacher():
    """A man in front of a whiteboard, as in a video lesson."""
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (W, H), (206, 198, 186))
    draw = ImageDraw.Draw(image)
    draw.rectangle((150, 90, 1500, 760), fill=(250, 250, 250), outline=(120, 120, 124), width=16)
    for x, color in ((300, (30, 80, 200)), (620, (200, 40, 40)), (940, (30, 140, 80))):
        draw.ellipse((x, 200, x + 170, 370), outline=color, width=9)
        draw.line((x + 170, 285, x + 310, 285), fill=color, width=9)
        draw.arc((x - 30, 430, x + 200, 640), 200, 20, fill=color, width=9)
    draw.rounded_rectangle((1330, 520, 1730, 1080), 90, fill=(44, 62, 96))
    draw.rounded_rectangle((1170, 560, 1400, 640), 40, fill=(44, 62, 96))
    draw.ellipse((1130, 556, 1210, 640), fill=(226, 178, 146))
    draw.ellipse((1420, 270, 1640, 530), fill=(226, 178, 146))
    draw.pieslice((1405, 240, 1655, 500), 180, 360, fill=(58, 40, 30))
    draw.ellipse((1475, 380, 1497, 402), fill=(30, 30, 30))
    draw.ellipse((1560, 380, 1582, 402), fill=(30, 30, 30))
    draw.arc((1490, 420, 1570, 480), 20, 160, fill=(140, 60, 50), width=6)
    return image


def checkout():
    image, draw, ink = window("Checkout – Lumen Studio", (36, 120, 96))
    draw.text((560, 130), "Complete your order", fill=ink, font=font(48, bold=True))
    for row, (label, value) in enumerate((("Name", "Camille Martin"), ("Card number", SECRETS["card"]),
                                          ("Password", SECRETS["password"]), ("Total", "€84.50"))):
        top = 270 + row * 150
        draw.text((560, top), label, fill=(100, 104, 114), font=font(24))
        draw.rounded_rectangle((560, top + 38, 1360, top + 104), 10, outline=(190, 194, 202), width=2)
        draw.text((584, top + 51), value, fill=ink, font=font(28))
    return image


BIKES = (("Nomad 500 Electric Bike", "northcycle.example", "€1,899.00", "4.6", "(212 reviews)", "Range up to 90 km, 21 kg, hydraulic brakes"),
         ("Urban Glide Electric Bike", "velocity.example", "€1,499.00", "4.3", "(87 reviews)", "Range up to 60 km, 18 kg, belt drive"),
         ("Trail Runner Electric Bike", "summit.example", "€2,390.00", "4.8", "(341 reviews)", "Range up to 120 km, 24 kg, full suspension"))


def shop(name, price, score, reviews, details):
    image, draw, ink = window("Bikes and accessories", (30, 94, 130))
    draw.rounded_rectangle((180, 170, 900, 800), 24, fill=(232, 238, 242))
    for x in (360, 720):
        draw.ellipse((x - 120, 480, x + 120, 720), outline=(40, 60, 76), width=14)
    draw.line((360, 600, 480, 400, 660, 400, 720, 600, 540, 600, 480, 400), fill=(30, 94, 130), width=14)
    draw.text((1000, 200), name, fill=ink, font=font(44, bold=True))
    draw.text((1000, 320), price, fill=ink, font=font(56, bold=True))
    draw.text((1000, 440), score, fill=ink, font=font(32))
    draw.text((1100, 440), reviews, fill=(100, 104, 114), font=font(32))
    draw.text((1000, 540), details, fill=(70, 74, 84), font=font(28))
    return image


FILLER = ("The minutes list the decisions of the week and the open points.",
          "The home page mockup is approved, the mobile version is next.",
          "The budget for the quarter will be shown to the whole team on Thursday.",
          "Three customers asked for a simpler export of their invoices.",
          "The next version ships after the tests on the computers of the team.",
          "Feedback from the first workshop is sorted by theme and priority.")


def day(now):
    """[(time, app, title, url, image)] for the day before `now`."""
    start = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    at = lambda hour, minute, second=0: start + timedelta(hours=hour, minutes=minute, seconds=second)
    rng = random.Random(7)
    screens = []
    ordinary = (("chrome", "Dashboard – Lumen Studio - Google Chrome", "https://lumen.example/tableau", (36, 120, 96)),
                ("WINWORD", "Minutes.docx - Word", None, (42, 86, 156)),
                ("slack", "product-team – Slack", None, (92, 40, 104)),
                ("Figma", "Home mockup – Figma", None, (60, 60, 68)),
                ("OUTLOOK", "Inbox - Outlook", None, (20, 100, 170)))
    moment = at(8, 40)
    while moment < at(18, 30):
        app, title, url, accent = ordinary[(moment.hour * 60 + moment.minute) // 37 % len(ordinary)]
        if not at(12, 20) < moment < at(13, 30):
            lines = [f"{moment:%H:%M}  {line}" for line in rng.sample(FILLER, 5)]
            screens.append((moment, app, title, url, article(title, title.split(" – ")[0].split(".")[0], lines, accent)))
        moment += timedelta(minutes=8, seconds=rng.randint(0, 90))
    index = "How a SQLite index works"
    screens += [
        (at(11, 12), "Code", ".env — lumen — Visual Studio Code", None, code(".env — lumen — Visual Studio Code", [
            "# Local configuration", "APP_NAME=lumen", f"OPENAI_API_KEY={SECRETS['api_key']}",
            f"GITHUB_TOKEN={SECRETS['github']}", "LOG_LEVEL=info"])),
        (at(14, 6), "chrome", "Checkout – Lumen Studio - Google Chrome", "https://lumen.example/paiement", checkout()),
        (at(15, 21), "chrome", "Architecture notebook - Google Chrome", "https://carnet.example/architecture", diagram()),
        (at(16, 34), "chrome", "Designing a simple product - YouTube - Google Chrome",
         "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=754s", teacher()),
        (at(20, 58), "Code", "search.py — lumen — Visual Studio Code", None, code("search.py — lumen — Visual Studio Code", [
            "def search(words):", "    query = 'SELECT id FROM notes WHERE notes MATCH ?'",
            "    return base.execute(query, [words]).fetchall()"])),
        (at(21, 2), "chrome", f"{index} - YouTube - Google Chrome", "https://www.youtube.com/watch?v=aqz-KE-bpKQ&t=96s",
         article("YouTube", index, ["Lesson 4: trees, pages and reads", "1 min 36 of 12 min 10"], (190, 30, 40))),
        (at(21, 5), "chrome", "Covering indexes explained - Google Chrome", "https://carnet.example/index-couvrants",
         article("Engineering notebook", "Covering indexes explained", [
             "A covering index answers the query without reading the table.",
             "Reads become faster, but each write costs a little more."])),
        (at(21, 9), "Code", "search.py — lumen — Visual Studio Code", None, code("search.py — lumen — Visual Studio Code", [
            "CREATE INDEX idx_notes_date ON notes(date, title);", "# faster: the table is no longer read"])),
    ]
    screens.append((at(18, 40), "chrome", "electric bike - Google Search - Google Chrome", "https://www.google.com/search?q=electric+bike",
                    article("electric bike - Google Search", "electric bike", [f"{name} – {site}" for name, site, *_ in BIKES])))
    for row, (name, site, *details) in enumerate(BIKES):
        address = f"https://{site}/{name.lower().replace(' ', '-')}"
        screens.append((at(18, 42 + 2 * row), "chrome", f"{name} - Google Chrome", address, shop(name, *details)))
    return sorted(screens, key=lambda screen: screen[0])


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    data = Path(sys.argv[1]).resolve()
    if data.exists() and any(data.iterdir()):
        raise SystemExit(f"{data} is not empty: choose a new folder.")
    data.mkdir(parents=True, exist_ok=True)
    os.environ["RESEEN_DATA"] = str(data)
    sys.path.insert(0, str(ROOT / "daemon"))
    # Before any import: the settings are read once, when the first module loads them.
    (data / "config.json").write_text(json.dumps({
        "api_port": int(os.environ.get("RESEEN_TEST_PORT", "47891")),
        "capture_enabled": False, "event_capture_enabled": False, "clipboard_enabled": False,
        "connector_file_enabled": False, "visual_search_enabled": True,
    }), encoding="utf-8")
    import main as daemon
    import visual_search
    from db import db
    screens = day(datetime.now())
    for when, app, title, url, image in screens:
        daemon.process_capture(image, daemon.screen_capture.image_to_hash(image), app, title, url, 1, int(when.timestamp()))
    if visual_search.available():
        visual_search.indexer.scan()
        while visual_search.indexer._queue:
            visual_search.indexer.index_one(visual_search.indexer._queue.popleft())
    with db.conn() as c:
        kept = c.execute("SELECT COUNT(*) FROM captures").fetchone()[0]
        images = c.execute("SELECT COUNT(*) FROM visual_embeddings").fetchone()[0]
    print(f"{kept} of {len(screens)} screens kept, {images} images indexed in {data}")
    print("Shield:", json.dumps(daemon.shield_stats.snapshot()["session"], ensure_ascii=False))


if __name__ == "__main__":
    started = time.perf_counter()
    main()
    print(f"{time.perf_counter() - started:.0f} s")
