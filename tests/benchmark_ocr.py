"""Compare OCR engines on synthetic screenshots with known text.

Run from the repository root with: .venv/Scripts/python.exe tests/benchmark_ocr.py
"""
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import _isolated  # noqa: F401  (never the real memory)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
import ocr  # noqa: E402
from windows_ocr import WindowsOCR  # noqa: E402

SIZE = (1920, 1080)
RUNS = 3

FRENCH = """Réunion générale prévue à Orléans le 14 février
L'équipe a validé le côté créatif du projet français
Où êtes-vous allés cet été, déjà près de la forêt ?
Le garçon reçoit une lettre sans intérêt à Noël
Vérifiez les paramètres avant de démarrer la capture
Le détail des coûts figure dans le dossier partagé"""
ENGLISH = """The quarterly report shows steady growth this year
Please review the attached proposal before Thursday
Search results appear while you type your question
Every screenshot stays on this computer by default
Our customers want faster answers and clear pricing
Open the settings page to change keyboard shortcuts"""
CODE = """def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        values = json.load(handle)
    if values.get("api_port") != 47891:
        raise ValueError(f"unexpected port in {path}")
    return {key: value for key, value in values.items()}
const token = await fetch(url, { method: "POST" });
git commit -m "Fix parser" && npm run build"""


def draw(blocks, background="white", color="#202020"):
    """blocks: (text, position, font file, font size, line spacing)."""
    img = Image.new("RGB", SIZE, background)
    canvas = ImageDraw.Draw(img)
    for text, position, font, size, spacing in blocks:
        canvas.multiline_text(position, text, fill=color, spacing=spacing,
                              font=ImageFont.truetype(font, size))
    return img, " ".join(block[0] for block in blocks)


def cases():
    ui, mono = "segoeui.ttf", "consola.ttf"
    return {
        "French, accents": draw([(FRENCH, (80, 80), ui, 20, 12)]),
        "English": draw([(ENGLISH, (80, 80), ui, 20, 12)]),
        "Dark mode, FR+EN": draw([(FRENCH + "\n" + ENGLISH, (80, 80), ui, 18, 12)],
                                 "#1e1e1e", "#d4d4d4"),
        "Code, light": draw([(CODE, (80, 80), mono, 18, 8)]),
        "Code, dark": draw([(CODE, (80, 80), mono, 18, 8)], "#1e1e1e", "#d4d4d4"),
        "Small text, 12px": draw([(FRENCH + "\n" + ENGLISH, (80, 80), ui, 12, 6)]),
        "Tiny text, 10px": draw([(FRENCH + "\n" + ENGLISH, (80, 80), ui, 10, 5)]),
        "Small code, 13px": draw([(CODE, (80, 80), mono, 13, 5)]),
        "Two columns": draw([(FRENCH, (80, 80), ui, 18, 10),
                             (ENGLISH, (1000, 80), ui, 18, 10)]),
    }


def tokens(text):
    return Counter(re.findall(r"\w+", text.lower()))


def recall(expected, actual):
    expected = tokens(expected)
    return sum((expected & tokens(actual)).values()) / sum(expected.values())


def engines():
    found = {}
    if ocr.windows_ocr.available():
        engine = ocr.OCREngine("windows")
        found["Windows"] = engine.extract_text
        # Variants behind the choice made in windows_ocr.py: no enlargement, and
        # Tesseract's preprocessing (inversion, contrast, sharpening) on top of it.
        found["Win no upscale"] = lambda img, raw=WindowsOCR(upscale=1): raw.recognize(img)[0]
        found["Win preprocess"] = lambda img: ocr.windows_ocr.recognize(engine.preprocess(img))[0]
    if ocr.TESSERACT_READY:
        found["Tesseract"] = ocr.OCREngine("tesseract").extract_text
    return found


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    contenders = engines()
    if not contenders:
        raise SystemExit("No OCR engine available")
    print(f"Word recall / median latency over {RUNS} runs, {SIZE[0]}x{SIZE[1]}, "
          f"Windows language: {ocr.windows_ocr.language}")
    print(f"{'':18}" + "".join(f"{name:>17}" for name in contenders))
    totals = {name: [] for name in contenders}
    first = next(iter(cases().values()))[0]
    for run in contenders.values():
        run(first)  # exclude one-time engine start-up
    for label, (img, truth) in cases().items():
        row = f"{label:18}"
        for name, run in contenders.items():
            times = []
            for _ in range(RUNS):
                started = time.perf_counter()
                text = run(img)
                times.append(time.perf_counter() - started)
            score, latency = recall(truth, text), statistics.median(times)
            totals[name].append((score, latency))
            row += f"{score:>8.1%}{latency * 1000:>7.0f}ms"
        print(row)
    print(f"{'Mean':18}" + "".join(
        f"{statistics.mean(s for s, _ in rows):>8.1%}"
        f"{statistics.mean(t for _, t in rows) * 1000:>7.0f}ms" for rows in totals.values()))


if __name__ == "__main__":
    main()
