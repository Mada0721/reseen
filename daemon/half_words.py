"""
Reseen — Finding a page from half a memory
A word nobody ever saw is compared with every word that was: the same beginning, a piece from
the inside, a typing mistake. Pages are then ranked by how much of the question they hold, a
rare word counting more than a common one, so that one wrong word does not hide the page.
"""
import math
import re
import threading
import time
import unicodedata
from contextlib import closing
from itertools import islice

import numpy as np

from vault import sqlite3

CLOSEST = 12          # alternatives kept for each word
SIGNS = "abcdefghijklmnopqrstuvwxyz0123456789"
_SIGN = {sign: i for i, sign in enumerate(SIGNS)}


def fold(text: str) -> str:
    return re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text.lower()))


def stems(words: list[str]) -> list[str]:
    """As the index writes them."""
    with closing(sqlite3.connect(":memory:")) as c:
        c.execute("CREATE VIRTUAL TABLE t USING fts5(w, tokenize='porter unicode61')")
        c.execute("CREATE VIRTUAL TABLE v USING fts5vocab(t, instance)")
        c.executemany("INSERT INTO t(rowid, w) VALUES(?,?)", enumerate(words))
        found = {row[0]: row[1] for row in c.execute("SELECT doc, term FROM v ORDER BY doc, offset DESC")}
    return [found.get(i, word) for i, word in enumerate(words)]


def distance(a: str, b: str, most: int) -> int:
    """Letters to add, remove, change or swap; most + 1 when there are more."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before, row = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        older, before, row = before, row, [i]
        for j, y in enumerate(b, 1):
            cost = min(before[j] + 1, row[j - 1] + 1, before[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, older[j - 2] + 1)
            row.append(cost)
        if min(row) > most:
            return most + 1
    return row[-1]


def _signature(word: str) -> np.ndarray:
    counts = np.zeros(len(SIGNS), dtype=np.int8)
    for sign in word[:60]:
        if sign in _SIGN:
            counts[_SIGN[sign]] += 1
    return counts


class Words:
    """Every word of the index, read again when captures were added."""

    def __init__(self):
        self._lock = threading.Lock()
        self._state = None
        self._until = 0.0
        self._reading = False
        self._known = ({}, [], np.zeros(0, dtype=np.int16), np.zeros((0, len(SIGNS)), dtype=np.int8), "\n")

    def refresh(self, connect, path):
        """Waits for the first reading only: later ones happen behind the search."""
        now = time.monotonic()
        with self._lock:
            ready = self._state and self._state[0] == path
            if ready and (now < self._until or self._reading):
                return
            self._reading = True
        if ready:
            threading.Thread(target=self._read, args=(connect, path), daemon=True, name="ReseenWords").start()
        else:
            self._read(connect, path)

    def _read(self, connect, path):
        started = time.monotonic()
        try:
            with connect() as c:
                c.row_factory = None
                state = (path, *c.execute("SELECT coalesce(max(id),0), count(*) FROM captures").fetchone())
                if state != self._state:
                    c.execute("CREATE VIRTUAL TABLE temp.words USING fts5vocab(main, captures_fts, row)")
                    seen = dict(c.execute("SELECT term, doc FROM temp.words WHERE length(term) BETWEEN 3 AND 40"))
                    terms = list(seen)
                    self._known = (seen, terms, np.fromiter(map(len, terms), dtype=np.int16, count=len(terms)),
                                   np.stack([_signature(term) for term in terms]) if terms
                                   else np.zeros((0, len(SIGNS)), dtype=np.int8),
                                   "\n" + "\n".join(terms) + "\n")
                    self._state = state
        finally:
            self._until = time.monotonic() + max(20.0, 40 * (time.monotonic() - started))
            self._reading = False

    def close_to(self, word: str, stem: str) -> dict[str, float]:
        """Known words that may be the one meant, the most likely first."""
        seen, terms, lengths, counts, text = self._known   # replaced whole, never changed
        found: dict[str, float] = {}

        def add(term, weight):
            found[term] = max(found.get(term, 0), weight)

        if len(word) >= 3:   # a beginning
            for match in re.finditer(r"\n(" + re.escape(word) + r"[^\n]*)", text):
                add(match[1], .9)
        if len(word) >= 4:   # a piece from the inside
            for match in re.finditer(r"\n([^\n]+?" + re.escape(word) + r"[^\n]*)", text):
                add(match[1], .75 * min(1, .4 + len(word) / len(match[1])))
            # The index cuts endings: "youtube" is kept as "youtub", where "tube" is not found.
            for ending in ("es", "e", "s"):
                if word.endswith(ending) and len(word) - len(ending) >= 3:
                    for match in re.finditer(r"\n([^\n]+" + re.escape(word[:-len(ending)]) + r")(?=\n)", text):
                        add(match[1], .75 * min(1, .4 + len(word) / len(match[1])))
        if stem != word and len(stem) >= 4:
            for match in re.finditer(r"\n(" + re.escape(stem) + r"[^\n]*)", text):
                add(match[1], .8)
        # Longer than what the index kept: "notificati" for "notif".
        for size in range(len(word) - 1, max(4, len(word) - 8), -1):
            if word[:size] in seen:
                add(word[:size], .8)
                break
        if len(word) >= 4 and terms:
            most = 1 if len(word) < 8 else 2
            for typed in {word, stem}:
                if len(typed) < 4:
                    continue
                near = np.flatnonzero(
                    (np.abs(lengths - len(typed)) <= most)
                    & (np.abs(counts - _signature(typed)).sum(axis=1) <= 2 * most))
                for i in near:
                    term = terms[i]
                    steps = distance(typed, term, most)
                    if steps <= most:
                        # The first letter is rarely the wrong one.
                        add(term, (.85 if steps == 1 else .6) - (0 if term[0] == typed[0] else .15))
        return {term: found[term] for term in sorted(found, key=lambda term: (-found[term], seen[term]))}


_words = Words()


def prepare(connect, path):
    """Before the first question."""
    _words.refresh(connect, path)


def alternatives(c, connect, path, words: list[str], allowed: set | None = None) -> list[dict[str, float]]:
    """For each word, the indexed words to look for: itself when it was ever seen. With `allowed`,
    only these captures count, so that a word seen elsewhere neither helps nor shows."""
    folded = [fold(word) for word in words]
    roots = stems(folded)
    c.row_factory, factory = None, c.row_factory
    try:
        return _alternatives(c, connect, path, folded, roots, allowed)
    finally:
        c.row_factory = factory


def _alternatives(c, connect, path, folded, roots, allowed):
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.word_places USING fts5vocab(main, captures_fts, instance)")

    def present(term):
        rows = c.execute("SELECT doc FROM temp.word_places WHERE term=?", (term,))
        return any(allowed is None or row[0] in allowed for row in rows)

    known = [present(root) for root in roots]
    if not all(known):
        _words.refresh(connect, path)
    options = []
    for word, root, here in zip(folded, roots, known):
        close = {root: 1.0} if here else _words.close_to(word, root)
        kept = islice((term for term in close if here or allowed is None or present(term)), CLOSEST)
        options.append({term: close[term] for term in kept})
    return options


def places(c, options: dict[str, float], allowed: set | None = None, where: str = "") -> dict[int, float]:
    """Captures holding one of these words, with the weight of the best one."""
    found: dict[int, float] = {}
    for term, weight in options.items():
        for row in c.execute(f"SELECT DISTINCT doc FROM temp.word_places WHERE term=? {where}", (term,)).fetchall():
            if weight > found.get(row[0], 0) and (allowed is None or row[0] in allowed):
                found[row[0]] = weight
    return found


def rank(c, connect, path, words: list[str], allowed: set | None = None) -> tuple[list[tuple[int, float]], list[str]]:
    """Captures holding most of the question, best first, and the words that were understood."""
    options = alternatives(c, connect, path, words, allowed)
    total = c.execute("SELECT count(*) FROM captures").fetchone()[0] if allowed is None else len(allowed)
    score: dict[int, float] = {}
    proof: dict[int, float] = {}
    least = .8 if len(words) > 1 else 0.0   # of several words, one vague likeness is only chance
    full = 0.0
    for choice in options:
        here = places(c, choice, allowed)
        if not here:
            full += math.log(1 + total)
            continue
        rare = math.log(1 + total / len(here)) + .1
        full += rare
        titled = places(c, choice, allowed, "AND col='window_title'")
        for capture, weight in here.items():
            score[capture] = score.get(capture, 0) + (weight + .2 * titled.get(capture, 0)) * rare
            proof[capture] = proof.get(capture, 0) + weight
    best = max(score.values(), default=0)
    # Far behind the best one, a page only shares a common word with the question.
    kept = sorted(((capture, value / full) for capture, value in score.items() if value >= .6 * best and proof[capture] >= least),
                  key=lambda item: (-item[1], -item[0]))
    understood = [term for word, choice in zip(words, options) for term in choice if choice[term] < 1]
    return kept, understood
