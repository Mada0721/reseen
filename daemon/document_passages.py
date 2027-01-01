"""Passages are slices of one authorized document, never independent captures."""
import math
import re

import numpy as np

from half_words import distance, fold, stems


WIDTH = 640
OVERLAP = 96
MAX_PASSAGES = 512
PREVIEW = 520
PASSAGE = 240         # characters of a result shown with the words that matched
EMBEDDED = 1000       # a capture's vector says what its first characters mean, not more
COMPARED = 2          # results whose passages are compared in meaning: each costs some 100 ms
WORD = r"[^\W_]+"


def slices(text):
    """Keep offsets, including blank PDF pages. Never embed across page boundaries.

    The full document remains in FTS. For exceptionally long files distribute the
    available vectors over the entire document, including its final passage.
    """
    spans = []
    start = 0
    while start < len(text):
        end = text.find("\f", start)
        if end == -1:
            end = len(text)
        while start < end:
            stop = min(start + WIDTH, end)
            if text[start:stop].strip():
                spans.append((start, stop))
            if stop == end:
                break
            start = stop - OVERLAP
        start = end + 1
    if len(spans) > MAX_PASSAGES:
        spans = [spans[i * (len(spans) - 1) // (MAX_PASSAGES - 1)] for i in range(MAX_PASSAGES)]
    return [(start, text[start:end]) for start, end in spans]


def _locate(text, words):
    """Find a nearby group of query terms, keeping offsets into the original Unicode."""
    wanted = set(re.findall(r"[^\W_]+", fold(" ".join(words))))
    if not wanted:
        return None
    best, count = None, 0
    hits = {}
    for token in re.finditer(r"[^\W_]+", text):
        word = fold(token.group())
        if word not in wanted:
            continue
        at = token.start()
        hits = {w: pos for w, pos in hits.items()
                if at - pos < PREVIEW // 2 and text.find("\f", pos, at) < 0}
        hits[word] = at
        if len(hits) > count:
            count, best = len(hits), min(hits.values())
            if count == len(wanted):
                break
    return best


def page_at(row, text, offset):
    """Page of a PDF file holding this character of its whole text, to open it there; None for anything else."""
    if row.get("source") == "file" and re.search(r"\.pdf( · p\. \d+)?$", row.get("window_title") or "", re.IGNORECASE):
        return 1 + text.count("\f", 0, offset)
    return None


def preview(rows, words, alternatives=()):
    """Present just the matching passage. Opening the capture still reads the original."""
    for row in rows:
        if row.get("source") != "file":
            continue
        text = row.get("ocr_text") or ""
        semantic = row.pop("_document_offset", None)
        offset = row.pop("_passage_at", None)   # the page announced is the one of the passage shown
        if offset is None and row.get("_why") != ["semantic match"]:
            offset = _locate(text, words)
            if offset is None and alternatives:
                offset = _locate(text, alternatives)
        if offset is None:
            offset = semantic
        if offset is None:
            continue  # title match or a legacy chunk without an exact anchor
        left, right = text.rfind("\f", 0, offset) + 1, text.find("\f", offset)
        right = len(text) if right == -1 else right
        title = row.get("window_title") or ""
        if page := page_at(row, text, offset):
            row["page"] = page
            if "\f" in text:
                row["window_title"] = f"{title} · p. {page}"
        start = max(left, offset - (0 if offset == semantic else 110))
        end = min(right, start + (WIDTH if offset == semantic else PREVIEW))
        row["ocr_text"] = ("…" if start > left else "") + text[start:end].strip() + ("…" if end < right else "")
    return rows


# ── Which words matched, and where ────────────────────────

class Clues:
    """The telling words of a question, recognized in a text as the search itself does."""

    def __init__(self, words, close=()):
        self.words = list(dict.fromkeys(re.findall(WORD, fold(" ".join(words)))))
        self._stems = dict(zip(self.words, stems(self.words))) if self.words else {}
        self._close = {fold(word) for word in close}
        self._known = {}

    def _meaning(self, words):
        """For each folded word of a text, the clue it answers and how surely, or None."""
        new = [word for word in words if word not in self._known]
        roots = {}
        if new:
            starts = {clue[:3] for clue in self.words} | {close[:3] for close in self._close}
            near = [word for word in new if word[:3] in starts]
            roots = dict(zip(near, stems(near))) if near else {}
        for word in new:
            self._known[word] = self._compare(word, roots.get(word, word))
        return self._known

    def _compare(self, word, root):
        best = None
        for clue in self.words:
            if word == clue or root == self._stems[clue]:
                return clue, 1.0
            if len(clue) >= 4 and word.startswith(clue):
                sure = .9
            elif len(clue) >= 5 and word[0] == clue[0] and distance(clue, word, 1 if len(clue) < 8 else 2) <= (
                    1 if len(clue) < 8 else 2):
                sure = .7
            elif root in self._close and (clue in word or word[:3] == clue[:3]):
                sure = .6
            else:
                continue
            if best is None or sure > best[1]:
                best = clue, sure
        return best

    def found(self, text) -> dict:
        """{word as written: (clue, how surely)} for the words of a text that answer a clue."""
        if not self.words or not text:
            return {}
        written = {word: fold(word) for word in set(re.findall(WORD, text))}
        known = self._meaning(set(written.values()))
        return {word: known[folded] for word, folded in written.items() if known[folded]}

    def held(self, *texts) -> float:
        """Part of the clues these texts hold, from 0 to 1. Longer words say more than short ones."""
        best = {}
        for text in texts:
            for clue, sure in self.found(text).values():
                best[clue] = max(best.get(clue, 0), sure)
        total = sum(map(_weight, self.words))
        return sum(_weight(clue) * sure for clue, sure in best.items()) / total if total else 0.0


def _weight(clue):
    return min(len(clue), 8)


def _cut(text, left, right, first, last):
    """About PASSAGE characters around text[first:last], inside one page and between two words."""
    spare = max(0, PASSAGE - 2 - (last - first))
    begin = max(left, min(first - spare // 2, right - (PASSAGE - 2)))
    end = min(right, max(last, begin + PASSAGE - 2))
    if begin > left and (space := re.search(r"\s", text[begin:first])):
        begin += space.end()
    if end < right and (space := re.search(r"\s\S*$", text[last:end])):
        end = last + space.start()
    return ("…" if begin > left else "") + " ".join(text[begin:end].split()) + ("…" if end < right else "")


def _page(text, at):
    left, right = text.rfind("\f", 0, at) + 1, text.find("\f", at)
    return left, len(text) if right == -1 else right


def passage_of(text, clues):
    """The passage holding the most telling clues, its words that answer them, and where they begin; None without any."""
    found = clues.found(text)
    if not found:
        return None
    pattern = re.compile(r"(?<![^\W_])(?:" + "|".join(map(re.escape, sorted(found, key=len, reverse=True))) + r")(?![^\W_])")
    hits = [(m.start(), m.end(), *found[m.group()]) for m in pattern.finditer(text)]
    often = {}
    for _, _, clue, _ in hits:
        often[clue] = often.get(clue, 0) + 1
    worth = {clue: _weight(clue) / (1 + math.log(count)) for clue, count in often.items()}
    best, chosen, begin = 0, None, 0
    for end in range(len(hits)):
        while hits[end][1] - hits[begin][0] > PASSAGE - 2 and begin < end or text.find(
                "\f", hits[begin][0], hits[end][0]) >= 0:
            begin += 1
        sure = {}
        for _, _, clue, how in hits[begin:end + 1]:
            sure[clue] = max(sure.get(clue, 0), how)
        value = sum(worth[clue] * how for clue, how in sure.items())
        if value > best + 1e-9:
            best, chosen = value, (hits[begin][0], hits[end][1])
    passage = _cut(text, *_page(text, chosen[0]), *chosen)
    return passage, list(dict.fromkeys(m.group() for m in pattern.finditer(passage))), chosen[0]


def _trigrams(text):
    text = " ".join(re.findall(WORD, fold(text)))
    return {text[i:i + 3] for i in range(len(text) - 2)}


def _closest(text, query, embed):
    """The passage nearest in meaning, or in spelling when `embed` is None."""
    spans, start = [], 0
    while start < min(len(text), EMBEDDED):
        spans.append((start, min(len(text), start + PASSAGE - 2)))
        start += PASSAGE - 2
    spans = [(a, b) for a, b in spans if text[a:b].strip()][:4]
    if not spans:
        return ""
    likeness = None
    if embed and len(spans) > 1:
        vectors = embed([query, *(text[a:b] for a, b in spans)])
        if all(vectors):
            rows = np.array(vectors)
            likeness = rows[1:] @ rows[0]
    if likeness is None:
        asked = _trigrams(query)
        likeness = [len(asked & _trigrams(text[a:b])) for a, b in spans]
    a, b = spans[int(np.argmax(likeness))]
    return _cut(text, *_page(text, a), a, b)


def explain(rows, query, words, close=(), embed=None):
    """Adds to each result the passage that matched, its matching words, and in "_held" the part of
    the question the whole page holds. Call it before `preview`, which shortens the texts."""
    clues, compared = Clues(words, close), 0
    for row in rows:
        text = row.get("ocr_text") or ""
        row["_held"] = clues.held(text, row.get("window_title"), row.get("app_name"), row.get("url"))
        offset = row.get("_document_offset")
        meant = row.get("_why") == ["semantic match"]
        found = None if meant else passage_of(text, clues)
        if found:
            row["passage"], row["passage_words"], at = found
            if row.get("source") == "file":
                row["_passage_at"], row["page"] = at, page_at(row, text, at)
            continue
        row["passage_words"] = []
        if offset is not None:
            row["page"] = page_at(row, text, offset)
            left, right = _page(text, offset)
            row["passage"] = _cut(text, left, right, offset, min(right, offset + PASSAGE - 2))
        else:
            use = embed if meant and compared < COMPARED else None
            compared += bool(use)
            row["passage"] = _closest(text, query if clues.words else "", use)
    return rows
