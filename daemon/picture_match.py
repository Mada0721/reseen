"""Locate a visually consistent patch. No index, persistence or network access."""
import numpy as np
from PIL import Image


def _sample(image, side):
    return np.asarray(image.resize((side, side), Image.Resampling.BILINEAR), dtype=np.float32)


def locate(query, frame):
    """Return normalized edges or None. Only consider aspect-preserving rectangles."""
    if min(*query.size, *frame.size) < 16:
        return None
    target = _sample(query.convert("RGB"), 32)
    contrast = float(target.std(axis=(0, 1)).mean())
    if contrast < 12:
        return None
    # Search on a small grid, then check candidates at a higher resolution.
    ratio = min(1., 128 / max(frame.size))
    size = tuple(max(1, round(n * ratio)) for n in frame.size)
    small = frame.resize(size, Image.Resampling.BICUBIC, reducing_gap=2.).convert("RGB")
    w, h = small.size
    grid = np.asarray(small, dtype=np.float32)
    sums = np.pad(grid.cumsum(0).cumsum(1), ((1, 0), (1, 0), (0, 0)))
    aspect = query.width / query.height
    longest = min(w, h * aspect)
    ref = target.reshape(8, 4, 8, 4, 3).mean(axis=(1, 3))
    candidates = []
    for scale in (1, .9, .8, .7, .6, .5, .4, 1/3, .3, .25, .2):
        width, height = round(longest * scale), round(longest * scale / aspect)
        if min(width, height) < 8:
            break
        # Include the far edges even when the stride doesn't divide the extent.
        def positions(total, size):
            return np.arange(0, total - size + 2, 2).clip(max=total - size)
        xs, ys = positions(w, width), positions(h, height)
        error = np.zeros((len(ys), len(xs)), dtype=np.float32)
        edges = xs[:, None] + np.rint(np.linspace(0, width, 9)).astype(int)
        rows = np.rint(np.linspace(0, height, 9)).astype(int)
        for j in range(8):
            strip = sums[ys + rows[j + 1]] - sums[ys + rows[j]]
            cells = strip[:, edges]
            line = np.diff(cells, axis=2) / ((rows[j+1] - rows[j]) * np.diff(edges)[0, :, None])
            error += np.abs(line - ref[j]).sum(axis=(2, 3))
        y, x = np.unravel_index(error.argmin(), error.shape)
        candidates.append((error[y, x], int(xs[x]), int(ys[y]), width, height))

    best, match = min(12., contrast * .3), None
    # Always check the full frame first when the aspect ratio agrees.
    if abs(w / h - aspect) < .02 * aspect:
        candidates.insert(0, (-1, 0, 0, w, h))
    boxes = []
    for _, x, y, width, height in sorted(candidates)[:4]:
        boxes.append([x/w, y/h, (x + width)/w, (y + height)/h])
        # Grid rounding can shift fine lines by several pixels on a large capture.
        if abs(x + width/2 - w/2) <= 3 and abs(y + height/2 - h/2) <= 3:
            dx, dy = width/(2*w), height/(2*h)
            boxes.append([.5-dx, .5-dy, .5+dx, .5+dy])
    for bounds in boxes:
        pixels = tuple(round(v * size) for v, size in zip(bounds, frame.size * 2))
        patch = _sample(frame.crop(pixels).convert("RGB"), 32)
        if patch.std(axis=(0, 1)).mean() < contrast * .65:
            continue
        delta = np.abs(target - patch)
        score = float(delta.mean())
        if score < best and float(delta.max(axis=2).mean()) < 23:
            best, match = score, bounds
            if score < 1:
                break
    return match
