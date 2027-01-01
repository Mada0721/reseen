"""Draw the Reseen mark for Electron, Windows and Chromium from one outline."""
from math import cos, sin, radians
from pathlib import Path

from PIL import Image, ImageDraw

ASSETS = Path(__file__).resolve().parent
EXTENSION = ASSETS.parents[1] / "browser-extension"
BLUE, INK, POINT = "#3557EA", "#FBFCFF", "#83F0EA"


def arc(r, start, end):
    return [(35 + r * cos(radians(a)), 24 + r * sin(radians(a)))
            for a in range(start, end + (1 if end > start else -1), 2 if end > start else -2)]


# The open counter leaves a line of sight from the eye to the rounded bowl.
OUTLINE = [(14, 10), *arc(14, -90, 62), (52, 54), (40, 54), (29, 38),
           (25, 38), (31, 29), *arc(5, 90, -90), (23, 19), (23, 32), (14, 45)]


def svg():
    points = " ".join(f"{x:.2f},{y:.2f}" for x, y in OUTLINE)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <title>Reseen</title>
  <rect width="64" height="64" rx="15" fill="{BLUE}"/>
  <polygon points="{points}" fill="{INK}"/>
  <circle cx="19" cy="50" r="5" fill="{POINT}"/>
</svg>
"""


def raster():
    scale = 32
    side = 64 * scale
    image = Image.new("RGBA", (side, side))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, side - 1, side - 1), 15 * scale, fill=BLUE)
    draw.polygon([(round(x * scale), round(y * scale)) for x, y in OUTLINE], fill=INK)
    draw.ellipse(tuple(n * scale for n in (14, 45, 24, 55)), fill=POINT)
    return image


if __name__ == "__main__":
    (ASSETS / "mark.svg").write_bytes(svg().encode())
    mark = raster()
    for size in (16, 48, 128):
        mark.resize((size, size), Image.Resampling.LANCZOS).save(EXTENSION / f"icon{size}.png")
    mark.resize((32, 32), Image.Resampling.LANCZOS).save(ASSETS / "tray-icon.png")
    mark.resize((256, 256), Image.Resampling.LANCZOS).save(
        ASSETS / "icon.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
