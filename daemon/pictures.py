"""
Reseen — Pictures inside a screen
A photo or a drawing fills its area with many shades; text and controls are a few shades
on a plain background. Cells with many shades that touch each other make one picture.
"""
import numpy as np
from PIL import Image

CELL = 16
SMALLEST = 5       # cells: pictures under 80 pixels are icons
MOST = 6           # pictures kept, the largest first
WHOLE = 0.6        # a picture that fills the screen is already the whole screen


def _groups(cells: np.ndarray):
    """Bounding boxes (top, left, bottom, right) of the cells that touch each other."""
    seen, boxes = np.zeros_like(cells), []
    height, width = cells.shape
    for start in zip(*np.nonzero(cells)):
        if seen[start]:
            continue
        seen[start] = True
        waiting, rows, columns = [start], [], []
        while waiting:
            y, x = waiting.pop()
            rows.append(y)
            columns.append(x)
            for a, b in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= a < height and 0 <= b < width and cells[a, b] and not seen[a, b]:
                    seen[a, b] = True
                    waiting.append((a, b))
        boxes.append((min(rows), min(columns), max(rows) + 1, max(columns) + 1, len(rows)))
    return boxes


def find_pictures(image: Image.Image) -> list:
    """Boxes (left, top, right, bottom) of the pictures shown in a screen, largest first."""
    gray = np.asarray(image.convert("L"))
    height, width = gray.shape[0] // CELL, gray.shape[1] // CELL
    if height < SMALLEST or width < SMALLEST:
        return []
    cells = gray[:height * CELL, :width * CELL].reshape(height, CELL, width, CELL).swapaxes(1, 2)
    levels = np.sort((cells // 6).reshape(height, width, -1), axis=2)
    shades = 1 + (np.diff(levels, axis=2) != 0).sum(axis=2)
    # Share of the most frequent shade: the background behind a text, absent from a photo.
    same = np.zeros((height, width))
    for level in range(43):
        same = np.maximum(same, (levels == level).mean(axis=2))
    rich = (shades >= 4) & (same < 0.4)
    core = rich.copy()
    # Skies and walls are plain: a cell between rich ones belongs to the same picture.
    near = np.zeros((height + 2, width + 2), int)
    near[1:-1, 1:-1] = rich
    around = near[:-2, 1:-1] + near[2:, 1:-1] + near[1:-1, :-2] + near[1:-1, 2:]
    rich |= (around >= 3) & (shades >= 2)
    found = []
    for top, left, bottom, right, count in _groups(rich):
        tall, wide = bottom - top, right - left
        if min(tall, wide) < SMALLEST or count < 0.55 * tall * wide or max(tall, wide) > 6 * min(tall, wide):
            continue
        if core[top:bottom, left:right].mean() < 0.5:
            continue
        if tall * wide > WHOLE * height * width:
            continue
        found.append(tuple(int(edge) * CELL for edge in (left, top, right, bottom)))
    return sorted(found, key=lambda b: (b[0] - b[2]) * (b[3] - b[1]))[:MOST]
