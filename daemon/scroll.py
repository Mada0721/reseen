"""
Reseen — What is new on a page while it scrolls
A page is cut in vertical strips and each row of a strip gets a signature. A row already
kept, wherever it now stands, is not new: scrolling down shows new rows, scrolling back
up shows none, and a side bar that stays still does not hide what moves next to it.
"""
import threading
from collections import OrderedDict

import numpy as np
from PIL import Image

STRIPS = 6
CELLS = 16             # brightness samples across one strip
SCROLLBAR = 24         # pixels ignored on the right
ENOUGH = 0.7           # share of a strip that must be new while it moves
REMAINDER = 0.12       # same, once it has stopped: the end of a page counts too
LOST_SECS = 1.0        # a faster scroll is not recognized for an instant; a video never is
PAGES = 12             # pages whose rows are remembered

_WEIGHTS = np.random.default_rng(7).integers(1, 2 ** 62, CELLS, dtype=np.int64) | 1


def signatures(img: Image.Image) -> np.ndarray:
    """One number for each row of each strip; 0 for a row without anything on it."""
    cell = max(1, (img.width - SCROLLBAR) // (STRIPS * CELLS))
    # Averaged by Pillow, several times faster than by numpy: this runs up to 10 times a second.
    used = img.convert("L").crop((0, 0, cell * STRIPS * CELLS, img.height)).reduce((cell, 1))
    cells = np.asarray(used).reshape(img.height, STRIPS, CELLS)
    drawn = np.ptp(cells, axis=2) >= 6
    with np.errstate(over="ignore"):
        rows = ((cells // 6).astype(np.int64) + 1) @ _WEIGHTS
    return np.where(drawn, rows, 0)


def moved(before: np.ndarray, after: np.ndarray) -> bool:
    """Whether the rows of a strip are the same ones, higher or lower."""
    values, first, count = np.unique(before, return_index=True, return_counts=True)
    single = (count == 1) & (values != 0)
    values, first = values[single], first[single]
    if len(values) < 12:
        return False
    at = np.minimum(np.searchsorted(values, after), len(values) - 1)
    rows = np.flatnonzero(values[at] == after)
    if len(rows) < 12:
        return False
    offsets, votes = np.unique(rows - first[at[rows]], return_counts=True)
    best = votes.argmax()
    return offsets[best] != 0 and votes[best] >= max(12, 0.3 * len(rows))


class ScrollFollower:
    """Decides, look after look, which pictures of a page must be kept to miss none of it."""

    def __init__(self):
        self._lock = threading.RLock()   # the timer also tells what it kept
        self._kept = OrderedDict()   # page -> one sorted array of known rows per strip
        self._page = None
        self._last = None            # (signatures, picture) of the previous look
        self._moving = np.zeros(STRIPS, bool)   # strips scrolled since the last picture kept
        self._moved_at = 0.0
        self.jumped = False          # most of the last look was new: perhaps more than a screen was scrolled

    def keep(self, page, rows: np.ndarray):
        """These rows are stored: they are no longer new."""
        with self._lock:
            known = self._kept.pop(page, None) or [np.empty(0, np.int64)] * STRIPS
            self._kept[page] = [np.union1d(known[i], rows[:, i]) for i in range(STRIPS)]
            while len(self._kept) > PAGES:
                self._kept.popitem(last=False)

    def knows(self, page) -> bool:
        return page in self._kept

    def fresh(self, page, rows: np.ndarray) -> np.ndarray:
        """Share of each strip that no picture of this page holds yet."""
        known = self._kept.get(page)
        if known is None:
            return np.ones(STRIPS)
        share = np.zeros(STRIPS)
        for i in range(STRIPS):
            drawn = rows[:, i][rows[:, i] != 0]
            if len(drawn) >= max(20, 0.05 * len(rows)):
                share[i] = 1 - np.isin(drawn, known[i]).mean()
        return share

    @property
    def busy(self) -> bool:
        """Scrolling, or the end of it not looked at yet."""
        return bool(self._moving.any())

    def stop(self):
        """The page is no longer looked at."""
        self._last = None
        self._moved_at = 0.0
        self._moving = np.zeros(STRIPS, bool)
        self.jumped = False

    def look(self, page, img: Image.Image, now: float) -> list:
        """The pictures to keep after this look: none, this one, or the previous one as well."""
        rows = signatures(img)
        last, self._last = self._last, (rows, img)
        if page != self._page or last is None or last[0].shape != rows.shape:
            self._page, self._moving, self.jumped = page, np.zeros(STRIPS, bool), False
            return []
        same = np.array([(last[0][:, i] == rows[:, i]).mean() > 0.97 for i in range(STRIPS)])
        shifted = np.array([not same[i] and moved(last[0][:, i], rows[:, i]) for i in range(STRIPS)])
        self.jumped = np.count_nonzero(~same & ~shifted) * 2 >= STRIPS
        if shifted.any():
            self._moving |= shifted
            self._moved_at = now
        # A strip that changes without scrolling nor stopping is a video: the timer handles it.
        counted = self._moving | same
        share = self.fresh(page, rows)
        stopped = self._moving.any() and (same[self._moving].all() or now - self._moved_at >= LOST_SECS)
        if stopped:
            self._moving = self._moving & False
        new = (share * counted).max()
        if new < (REMAINDER if stopped else ENOUGH):
            return []
        out = []
        if new > 0.93 and self._moved_at and (self.fresh(page, last[0]) * counted).max() >= REMAINDER:
            # So fast that this picture may not touch the last one kept.
            out.append(last[1])
            self.keep(page, last[0])
        self.keep(page, rows)
        out.append(img)
        return out
