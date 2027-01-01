"""
Reseen — Secret Redaction
Single source of secret detection: finds secrets in recognized or plain text and covers
them before anything is written or shared. Imports no database or export module.

One detector serves both cases: plain text is laid out on a character grid, so a value
beside or under its label is found the same way as on a screenshot. Matched values stay
in memory: they are never logged and never part of a repr.
"""
import base64
import datetime
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw

from i18n import FR, tr
from windows_ocr import Word

log = logging.getLogger("reseen.redaction")

KINDS = {
    "card": "payment card",
    "iban": "IBAN",
    "api_key": "API key",
    "token": "token",
    "private_key": "private key",
    "password": "password",
    "otp": "one-time code",
    "national_id": "social security number",
    "secret": "secret",
    # Text that OCR could not read: covered as a precaution, not known to be a secret.
    "unread": "unreadable text",
}
FILL = (0, 0, 0)

# Markers already stored stay recognized when the language changes.
_MARKER = re.compile(r"\[(?:masqué :|hidden:) (?:%s)\]" % "|".join(
    re.escape(name) for kind in KINDS.values() for name in (kind, FR.get(kind, kind))))
_HIDDEN = "█"  # stands for an already masked value while scanning


def marker(kind: str) -> str:
    return tr("[hidden: {kind}]", kind=tr(KINDS[kind]))


def without_markers(text: str) -> str:
    """For keyword rules: "[hidden: password]" is not a window about passwords."""
    return _MARKER.sub(" ", text or "")


def _blank_markers(text: str) -> str:
    return _MARKER.sub(lambda match: _HIDDEN * len(match.group()), text)


@dataclass(frozen=True)
class Secret:
    """spans: (word index, start, end) in the scanned words."""
    kind: str
    spans: Tuple[Tuple[int, int, int], ...]
    values: Tuple[str, ...] = field(default=(), repr=False)


class Unsafe(Exception):
    """The capture cannot be proven clean. `reason` never contains screen content."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ── Layout: segments and visual rows ─────────────────────────────────────────

Box = Tuple[int, int, int, int]  # left, top, right, bottom

_TRANSLATE = str.maketrans({
    "\u00a0": " ", "\u202f": " ", "\t": " ", "’": "'", "‘": "'", "“": '"', "”": '"',
    "«": '"', "»": '"', "–": "-", "—": "-", "‐": "-", "‑": "-", "−": "-", "：": ":",
})


def _plain(text: str) -> str:
    """Normalize punctuation without changing any character position."""
    return text.translate(_TRANSLATE)


class _View:
    """A string whose characters remember the word they come from."""

    def __init__(self, words: Sequence[Word], groups: Iterable[Sequence[int]]):
        text, self.origin = [], []
        for group in groups:
            if text:
                text.append("  ")
                self.origin += [None, None]
            for position, index in enumerate(group):
                if position:
                    text.append(" ")
                    self.origin.append(None)
                text.append(words[index].text)
                self.origin += [(index, offset) for offset in range(len(words[index].text))]
        self.text = _plain("".join(text))

    def spans(self, start: int, end: int):
        found = {}
        for origin in self.origin[start:end]:
            if origin:
                low, high = found.get(origin[0], (origin[1], origin[1]))
                found[origin[0]] = (min(low, origin[1]), max(high, origin[1]))
        return tuple((index, low, high + 1) for index, (low, high) in found.items())


class _Segment(_View):
    """Words of one text line that are close enough to be read together."""

    def __init__(self, words, indexes):
        super().__init__(words, [indexes])
        self.indexes = indexes
        boxes = [words[i] for i in indexes]
        self.left, self.top = min(w.x for w in boxes), min(w.y for w in boxes)
        self.right = max(w.x + w.w for w in boxes)
        self.bottom = max(w.y + w.h for w in boxes)
        self.height = max(1, self.bottom - self.top)


def _overlap(a1, a2, b1, b2) -> float:
    """Shared length relative to the shorter interval."""
    return (min(a2, b2) - max(a1, b1)) / max(1, min(a2 - a1, b2 - b1))


def _segments(words: Sequence[Word]) -> List[_Segment]:
    lines: Dict[int, List[int]] = {}
    for index, word in enumerate(words):
        if word.text:
            lines.setdefault(word.line, []).append(index)
    found = []
    for indexes in lines.values():
        indexes.sort(key=lambda i: words[i].x)
        current = [indexes[0]]
        for index in indexes[1:]:
            previous = words[current[-1]]
            if words[index].x - (previous.x + previous.w) > 2.2 * max(previous.h, words[index].h):
                found.append(_Segment(words, current))
                current = []
            current.append(index)
        found.append(_Segment(words, current))
    return sorted(found, key=lambda s: (s.top, s.left))


def _rows(segments: List[_Segment]) -> List[List[_Segment]]:
    rows: List[List[_Segment]] = []
    for segment in segments:
        for row in reversed(rows[-6:]):
            if _overlap(row[0].top, row[0].bottom, segment.top, segment.bottom) >= 0.6:
                row.append(segment)
                break
        else:
            rows.append([segment])
    for row in rows:
        row.sort(key=lambda s: s.left)
    return rows


def _row_views(words: Sequence[Word]) -> List[_View]:
    return [_View(words, [s.indexes for s in row]) for row in _rows(_segments(words))]


# ── Values with a recognizable shape ─────────────────────────────────────────

_KEY = r"A-Za-z0-9_\-"
# (prefix, kind, characters of the key, how many to expect after the prefix)
_PREFIXES = [(re.compile(r"(?<![A-Za-z0-9])" + prefix), kind, chars, size)
             for prefix, kind, chars, size in (
    (r"(?i:s ?k) ?- ?(?i:ant|proj|svcacct|admin|or) ?- ?", "api_key", _KEY, 40),
    (r"(?i:[spr]k)[-_ ]{1,2}(?i:live|test)[-_ ]{1,2}", "api_key", _KEY, 24),
    (r"(?i:[spr]k) ?[-_] ?", "api_key", _KEY, 16),
    (r"gh[pousr](?: ?_ ?| (?=[A-Za-z0-9]{12}))", "api_key", "A-Za-z0-9", 36),
    (r"github[_ ]pat ?[_ ] ?", "api_key", "A-Za-z0-9_", 40),
    (r"glpat ?[- ] ?", "api_key", _KEY, 20),
    (r"A[KS][I1l]A ?(?=[A-Z0-9 ]{12})", "api_key", "A-Z0-9", 16),
    (r"A[Il1]za ?(?=[A-Za-z0-9_-])", "api_key", _KEY, 35),
    (r"GOCSPX ?- ?", "api_key", _KEY, 24),
    (r"ya29 ?\. ?", "token", _KEY + ".", 30),
    (r"xox[a-z] ?- ?", "token", _KEY, 24),
    (r"hooks\.slack\.com/services/ ?", "token", "A-Za-z0-9/", 30),
    (r"whsec ?[_ ] ?", "api_key", "A-Za-z0-9+/=_", 24),
    (r"hf(?:_ ?| (?=[A-Za-z0-9]{20}))", "api_key", "A-Za-z0-9", 30),
    (r"npm(?:_ ?| (?=[A-Za-z0-9]{20}))", "api_key", "A-Za-z0-9", 36),
    (r"oma(?: ?_ ?| (?=[A-Za-z0-9_-]{20}))", "token", _KEY, 64),
    (r"SG\.(?=[A-Za-z0-9_-]{8})", "api_key", _KEY + ".", 60),
    (r"ey[JI](?=[A-Za-z0-9])", "token", _KEY + ".", 60),
    (r"(?i:bearer) +", "token", _KEY + ".~+/=", 20),
    # Published formats of other services, after the rules of gitleaks (MIT, Zachary Rice).
    # The look-ahead asks for a long value where the prefix alone could start a word.
    (r"gl(?:dt|ft|ffct|rt|rtr|cbt|imt|ptt|agent|soat|oas) ?- ?(?=[A-Za-z0-9_-]{12})", "token", _KEY, 20),
    (r"_gitlab_session ?= ?", "token", "a-z0-9", 32),
    (r"A[B-Z]IA ?(?=[A-Z2-7]{16}(?![A-Za-z0-9]))", "api_key", "A-Z0-9", 16),
    (r"A3T[A-Z0-9](?=[A-Z2-7]{16}(?![A-Za-z0-9]))", "api_key", "A-Z0-9", 16),
    (r"A3-(?=[A-Z0-9]{6}-[A-Z0-9]{5})", "api_key", "A-Z0-9-", 34),
    (r"LTAI ?(?=[A-Za-z0-9]{17})", "api_key", "A-Za-z0-9", 20),
    (r"do[opr]_v1_ ?", "token", "a-f0-9", 64),
    (r"dapi(?=[a-f0-9]{24})", "token", "a-f0-9-", 32),
    (r"(?:lin_api|rdme|rubygems|duffel_(?:test|live)|sntry[su]|sm_[aps]at|shp(?:at|ca|pa|ss))_ ?(?=[A-Za-z0-9])",
     "api_key", _KEY + "=+/", 32),
    (r"(?i:CLOJARS)_(?=[A-Za-z0-9]{20})", "api_key", "A-Za-z0-9", 60),
    (r"api_org_(?=[A-Za-z]{20})", "api_key", "A-Za-z0-9", 34),
    (r"dp\.(?:pt|st|ct|scim)\. ?", "token", _KEY + ".", 43),
    (r"dt0c01\. ?", "token", "A-Za-z0-9.", 88),
    (r"EZ[AT]K(?=[A-Za-z0-9]{40})", "api_key", "A-Za-z0-9", 54),
    (r"FLW(?:SECK|PUBK)(?:_TEST)?-(?=[A-Za-z0-9]{10})", "api_key", _KEY, 32),
    (r"fio-u-(?=[A-Za-z0-9_-]{24})", "token", _KEY + "=", 64),
    (r"s-s4t2(?:ud|af)-", "api_key", "a-f0-9", 64),
    (r"API-(?=[A-Z0-9]{26}(?![A-Za-z0-9]))", "api_key", "A-Z0-9", 26),
    (r"pul-(?=[a-f0-9]{24})", "token", "a-f0-9", 40),
    (r"xkeysib-", "api_key", _KEY, 80),
    (r"xapp-\d-", "token", _KEY, 40),
    (r"v1\.0-(?=[a-f0-9]{24}-)", "api_key", "a-f0-9-", 170),
    (r"sq0(?:atp|csp)-", "token", _KEY, 22),
    (r"EAAA(?=[A-Za-z0-9_-]{40})", "token", _KEY + "=", 60),
    (r"[a-z0-9]{14}\.atlasv1\. ?", "token", _KEY + "=", 60),
    (r"\d{15,16}\|(?=[A-Za-z0-9_-]{24})", "token", _KEY, 27),
    (r"pat(?=[A-Za-z0-9]{14}\.[a-f0-9]{20})", "token", "A-Za-z0-9.", 79),
    (r"sc_(?=[a-z0-9]{5,30}\.[a-z0-9]{4,6}\.acc)", "api_key", _KEY + ".=+/", 60),
    (r"webhook\.office\.com/webhookb2/", "token", _KEY + "@/", 100),
)]
_AUTHORIZATION = re.compile(r"(?i)\bauthorization[\"']? ?[:=] ?[\"']?([^\s\"']+(?: [^\s\"']+)?)")
_URL_LOGIN = re.compile(r": ?/ ?/ ?[^\s/:@]* ?: ?([^\s/]+(?: [^\s/]+){0,2}) ?@")


# Same, when OCR lost the beginning of the address.
_URL_LOGIN_END = re.compile(r": ?((?:[^\s@:/]{1,12} ){0,2}[^\s@:/]{8,}) ?@ ?[\w-]+(?:[.:/]|$)")


# The recovery key of Reseen (vault.recovery_code): eight groups of seven, the last characters
# being a check. OCR may lose or add a character, and a narrow field may cut the end.
_RECOVERY = re.compile(r"(?<![A-Za-z0-9-])[A-Z0-9]{6,8}(?:\s?-\s?[A-Z0-9]{6,8}){3,7}(?:\s?-\s?[A-Z0-9]{1,8})?(?![a-z0-9])-?")
_RECOVERY_LOOSE = re.compile(r"(?<![A-Za-z0-9])(?=((?:[A-Za-z2-7][\W_]{0,3}){55}[A-Za-z2-7])(?![A-Za-z0-9]))")


def _recovery_keys(text: str):
    for match in _RECOVERY.finditer(text):
        groups = re.findall(r"[A-Z0-9]+", match.group())
        if sum(any(c.isdigit() for c in g) for g in groups) >= 2 and any(c.isalpha() for c in match.group()):
            yield match.span()
    for match in _RECOVERY_LOOSE.finditer(text):   # typed another way: the check tells it from words
        raw = base64.b32decode("".join(c for c in match.group(1).upper() if c.isalnum()))
        if hashlib.sha256(raw[:32]).digest()[:3] == raw[32:]:
            yield match.span(1)


def _looks_random(chunk: str) -> bool:
    """Digits mixed with letters, or case changes no ordinary word has."""
    has_digit = any(c.isdigit() for c in chunk)
    has_alpha = any(c.isalpha() for c in chunk)
    return (has_digit and has_alpha) or bool(re.search(r"[a-z][A-Z]+[a-z]|[A-Z]{2,}[a-z]", chunk))


_ADDRESS = re.compile(r"://|^\W?(?:[\w-]+\.)+[a-z]{2,}/")


def _opaque(token: str) -> bool:
    """A long random-looking string, such as a key whose prefix OCR lost.

    Hashes, UUIDs, identifiers and file names lack one of the three character classes
    or the frequent changes between them.
    """
    classes = "".join("d" if c.isdigit() else "u" if c.isupper() else "l" for c in token if c.isalnum())
    changes = sum(a != b for a, b in zip(classes, classes[1:]))
    return (len(classes) >= 24 and min(map(classes.count, "dul")) >= 3 and changes >= 0.35 * len(classes)
            and len(re.findall("d+", classes)) >= 3)


def _key_end(text: str, start: int, chars: str, expected: int) -> Tuple[int, int]:
    """Consume a key, crossing the single spaces OCR inserts. Returns (end, characters)."""
    chunk = re.compile(f"[{chars}]+")
    match = chunk.match(text, start)
    if not match:
        return start, 0
    end, total = match.end(), match.end() - start
    while text[end:end + 1] == " " and (match := chunk.match(text, end + 1)):
        piece = match.group()
        glued = piece[0] in "-_." or text[end - 1] in "-_."
        missing = total < expected and any(c.isdigit() or c == "_" for c in piece)
        if not (glued or missing or _looks_random(piece) and (total < expected or len(piece) >= 6)):
            break
        end, total = match.end(), total + len(piece)
    return end, total


def _shaped(text: str):
    for pattern, kind, chars, expected in _PREFIXES:
        for match in pattern.finditer(text):
            end, total = _key_end(text, match.end(), chars, expected)
            value = text[match.end():end]
            # A cut-off key is still worth hiding; a word after the prefix is not.
            if total < expected:  # a misread character must not leave the rest visible
                end = re.compile(r"[^\s\"'`;,<>@]*").match(text, end).end()
            if total >= 8 and (_looks_random(value) or any(c.isdigit() for c in value)):
                yield kind, match.start(), end
    for start, end in _recovery_keys(text):
        yield "secret", start, end
    for match in re.finditer(r"[\w+/=.~-]{24,}", text):
        # Addresses carry long page identifiers; their secrets are found by other rules.
        address = re.search(r"\S*$", text[:match.start()]).group() + match.group()
        if _opaque(match.group()) and not _ADDRESS.search(address):
            yield "token", *match.span()
    for match in _AUTHORIZATION.finditer(text):
        value = match.group(1)
        if len(value) >= 6 and _HIDDEN not in value and not re.search(r"[<{$(]", value):
            yield "token", *match.span(1)
    for match in _URL_LOGIN.finditer(text):
        if _HIDDEN not in match.group(1) and not match.group(1).startswith(("$", "<", "{")):
            yield "password", *match.span(1)
    for match in _URL_LOGIN_END.finditer(text):
        if _looks_random(match.group(1).split(" ")[-1]):
            yield "password", *match.span(1)


_DIGIT_LOOKALIKES = str.maketrans("OoeQlI|iSBZ", "00001111582")


def _digits_view(text: str) -> str:
    """Undo letter-for-digit OCR errors inside tokens that are mostly digits."""
    def fix(match):
        token = match.group()
        if len(token) < 3 or token.isalpha():   # nearly every word
            return token
        digits = sum(c.isdigit() for c in token)
        return token.translate(_DIGIT_LOOKALIKES) if digits * 2 >= len(token) else token
    text = re.sub(r"(?<=\d )[oO]{2,4}(?= \d)", lambda match: "0" * len(match.group()), text)
    return re.sub(r"[^\s-]+", fix, text)


def _luhn(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char) * (2 if position % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


_BRANDS = re.compile(
    r"4(?:\d{12}|\d{15}|\d{18})|5[1-5]\d{14}|2[2-7]\d{14}|3[47]\d{13}|3(?:0[0-5]|[689]\d)\d{11}"
    r"|35\d{14}|6(?:011|4[4-9]\d|5\d\d)\d{12,15}|62\d{14,17}|(?:5[06-9]|6\d)\d{11,17}")
_DIGIT_RUN = re.compile(r"(?<![\w.,/])\d(?:\d|[ -]{1,3}(?=\d))*(?!\w)")


def _cards(text: str, context: bool):
    view = _digits_view(text)
    for run in _DIGIT_RUN.finditer(view):
        groups = [(m.start() + run.start(), m.end() + run.start())
                  for m in re.finditer(r"\d+", run.group())]
        first = 0
        while first < len(groups):
            for last in range(min(len(groups), first + 19), first, -1):
                picked = groups[first:last]
                digits = "".join(view[a:b] for a, b in picked)
                if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
                    continue
                edges, total = set(), 0
                for a, b in picked:
                    total += b - a
                    edges.add(total)
                # Extra or missing spaces are OCR noise; without the usual groups it is another number.
                grouped = len(picked) == 1 or len({4, 8, 12} & edges) > 1 or {4, 10} <= edges
                if grouped and (_BRANDS.fullmatch(digits) and _luhn(digits)
                                or context and len(digits) in (15, 16)):
                    yield "card", picked[0][0], picked[-1][1]
                    first = last - 1
                    break
            first += 1


_IBAN_START = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2}) ?([0-9OIl] ?[0-9OIl])(?=[ -]?[A-Z0-9])")
_IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22,
    "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22, "GI": 23, "GR": 27, "HR": 21,
    "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27,
    "MT": 31, "NL": 18, "NO": 15, "PL": 28, "PT": 25, "RO": 24, "SA": 24, "SE": 24, "SI": 19,
    "SK": 24, "SM": 27, "TN": 24, "TR": 26,
}


def _iban_valid(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]+", value)) and \
        int("".join(str(int(c, 36)) for c in value[4:] + value[:4])) % 97 == 1


def _ibans(text: str, context: bool):
    for match in _IBAN_START.finditer(text):
        length = _IBAN_LENGTHS.get(match.group(1))
        if not length:
            continue
        value, position = "", match.start()
        while position < len(text) and len(value) < length:
            char = text[position]
            if char.isascii() and char.isalnum():
                value += char
            elif char not in " -":
                break
            position += 1
        repaired = value[:2] + value[2:].translate(_DIGIT_LOOKALIKES)
        if (len(value) == length and (_iban_valid(value.upper()) or _iban_valid(repaired))
                or context and len(value) >= 14 and sum(c.isdigit() for c in value) >= 8):
            yield "iban", match.start(), position


_NIR = re.compile(r"(?<![\w.,/-])[12] ?\d{2} ?(?:0[1-9]|1[0-2]|[2-9]\d) ?(?:\d{2}|2[AB]) ?\d{3} ?\d{3}"
                  r"(?: ?(\d{2}))?(?!\w)")
_SSN = re.compile(r"(?<![\w-])\d{3}[ -]?\d{2}[ -]?\d{4}(?![\w-])")
_ID_CONTEXT = re.compile(r"(?i)\bssn\b|social security|s[eé]curit[eé] sociale|\bNIR\b|num[eé]ro de s[eé]cu\b")


def _national_ids(text: str, context: bool):
    view = _digits_view(text)
    for match in _NIR.finditer(view):
        body = match.group().replace(" ", "")[:13].replace("2A", "19").replace("2B", "18")
        valid = match.group(1) and body.isdigit() and 97 - int(body) % 97 == int(match.group(1))
        if valid or context:
            yield "national_id", *match.span()
    if context:
        for match in _SSN.finditer(view):
            yield "national_id", *match.span()


# ── Values announced by a label ──────────────────────────────────────────────

_LABELS = [(re.compile(pattern, re.IGNORECASE), kind) for pattern, kind in (
    (r"[\w.-]{0,40}(?:pass ?word|passwd|passphrase|passcode)(?![a-z])(?:[_-][\w-]{1,40}|\d+)?"
     r"|(?<![a-z])(?:[\w.-]{0,40}[_.-])?(?:pwd|pass|mdp|pgpassword)(?=[_ ]*[\"']? ?[:=])"
     r"|\bmdp\b|\bmots? de passe\b|\bphrase (?:de passe|secr[eèé]te)\b"
     r"|\bcode (?:secret|pin|confidentiel)\b|\bpin(?: code)?\b(?= ?[:=]|$)", "password"),
    (r"[\w.-]{0,40}(?:api|access|secret|private|signing|encryption|account|master|shared|auth)[ _-]?key(?![a-z])"
     r"|\bcl[eéè]s? (?:d ?' ?)?(?:api|acc[eèé]s|secr[eèé]te|priv[eéè]e|de chiffrement)\b", "api_key"),
    (r"[\w.-]{0,40}(?:token|secret)(?![a-z])(?:_(?:key|id|value))?"
     r"|\bjeton(?: d ?' ?acc[eèé]s| secret)?\b", "token"),
    (r"\b(?:otp|2fa|totp)\b"
     r"|\b(?:verification|security|authentication|confirmation|one-time|login|sign-in) (?:pass)?code\b"
     r"|\bcode (?:de |d ?' ?)?(?:v[eéè]rification|s[eéè]curit[eéè]|validation|confirmation|connexion|authentification)\b"
     r"|\bcode [aà] usage unique\b|\b(?:votre|your) code\b", "otp"),
    (r"\b(?:cvv2?|cvc2?|cryptogramme(?: visuel)?|security code|code de s[eéè]curit[eéè])\b", "cvv"),
    (r"\b(?:num[eéè]ro|n[°ºo]\.?) (?:de )?(?:la |votre )?carte\b|\bcard (?:number|no\.?|#)"
     r"|\bcarte (?:bancaire|de cr[eéè]dit|bleue)\b|\b(?:credit|debit) card\b", "card"),
    (r"\biban\b", "iban"),
)]
_CARD_CONTEXT = re.compile(r"(?i)\b(?:cvv2?|cvc2?|cryptogramme)\b")
_SEPARATOR = re.compile(r"[\"'`\])]* ?(?::=|=>|->|[:=]) ?|>(?=\S)")
_INTERMEDIATE = re.compile(r"(?: ?\([^)]{0,30}\)| [\w'@.-]+){1,3} ?[:=] ?")
_COPULA = re.compile(r"(?: [\w'@.-]+){0,3} (?:is|est|c'est) ?:? ")
_FILLER = re.compile(
    r"(?i)\b(?:your|my|new|current|confirm|repeat|enter|the|user|admin|root|account|wi-?fi|database|server"
    r"|votre|mon|ma|nouveau|nouvelle|actuel|confirmer|confirmez|saisir|saisissez|entrez|le|la|du|de|compte"
    r"|utilisateur|serveur|production|test|live|visa|mastercard)\b|[^\w]")
_BLANK_VALUE = re.compile(r"[•●∙·○*.xX…_-]+")
_NOT_A_VALUE = set("""
none null nil true false undefined string str text int bool boolean bytes any object optional
required requis requise obligatoire optionnel forgot oublié oubliée reset show hide afficher masquer
change changer modifier invalid invalide incorrect incorrecte wrong expired expiré is est the le la les
un une a an of de du des for pour and et or ou must doit your votre enter entrez saisissez minimum
hidden masqué redacted n/a voir see input function async await new return const let var self this
password passwd token secret value placeholder empty vide aucun aucune not non with avec by par to in on
""".split())
_CODE_REFERENCE = re.compile(
    r"\$\{|\$\(|\$env:|\$[A-Z_]{2,}\b|\$(?:password|passwd|pwd|token|secret)\b|%[A-Z_]+%|\{\{|<[\w ]+>|\[|\{|\("
    r"|(?:self|this|req|request|config|settings|user|data|event|ctx|os|process|env|args|options|props"
    r"|params|body|res|response|secrets|vault)[.\[]|[A-Za-z_][\w.]*\(")


def _strong(token: str) -> bool:
    """Reads like a password rather than a word, number, version, e-mail or link."""
    if len(token) < 6 or re.fullmatch(r"v?\d+(?:[.:/,-]\d+)*[a-z%€$]?|[^@\s]+@[^@\s]+\.\w+", token, re.I):
        return False
    if "://" in token or token.startswith(("www.", "/", "\\")):
        return False
    return any(c.isalpha() for c in token) and (
        any(c.isdigit() for c in token)
        or bool(re.search(r"\w[!@#$%^&*+=?~]|[!@#$%^&*+=?~]\w|[a-z][A-Z]+[a-z]", token)))


_KEEP_LOOKING, _NOTHING = None, ()


def _plain_link(token: str) -> bool:
    """The page where a key is obtained ("API key: https://site.example/keys"), not the key."""
    if not re.fullmatch(r"(?:https?://(?:[\w-]+\.)+[a-z]{2,}|(?:[\w-]+\.)+[a-z]{2,}(?=/))(?:/[\w./-]*)?", token):
        return False
    return not any(len(part) >= 8 and _looks_random(part) for part in re.split(r"[/.]", token))


def _value(text: str, start: int, kind: str, explicit: bool, alone: bool = False):
    """Locate the value beginning at `start`.

    Returns (start, end), _NOTHING when what follows is known not to be a secret,
    or _KEEP_LOOKING when there is no value here.
    """
    while text[start:start + 1] == " ":
        start += 1
    rest = text[start:]
    if not rest or kind in ("card", "iban"):  # numbers are matched by shape
        return _KEEP_LOOKING
    if rest[0] == _HIDDEN:
        return _NOTHING
    if kind == "cvv":
        match = re.match(r"\d{3,4}(?![\d/.,:-])", _digits_view(rest))
        return (start, start + match.end()) if match else _KEEP_LOOKING
    if kind == "otp":
        match = re.match(r"(?:[A-Z]-)?(?:\d{3}[ -]\d{3}|\d{4,8}|\d(?: \d){3,7})(?![\d/]|[.,:]\d| ?[€$%])",
                         _digits_view(rest))
        if not match and explicit:
            match = re.match(r"(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{5,8}\b", rest)
        return (start, start + match.end()) if match else _KEEP_LOOKING

    # A closing quote read apart from its key: `'password : ' " 'value"`.
    if stray := re.match(r"[\"'`] [\"'`] ?[\"'`]?(?=[^\s\"'`,;])", rest):
        start, rest = start + stray.end(), rest[stray.end():]
    quote = rest[0] if rest[0] in "\"'`" else ""
    if quote:
        close = rest.find(quote, 1)
        inner = 1 + len(rest[1:]) - len(rest[1:].lstrip())
        body = rest[inner:close].rstrip() if close > 0 else rest[inner:].split(" ")[0]  # quote lost by OCR
        if not body or _BLANK_VALUE.fullmatch(body) or _HIDDEN in body or \
                re.match(r"\$\{|\{\{|<[\w ]+>$", body):
            return _NOTHING
        return (start + inner, start + inner + len(body)) if explicit or _strong(body) else _KEEP_LOOKING

    token = rest.split(" ")[0]
    if "://" in text[:start]:  # one parameter of a link
        token = re.split(r"[&#]", token)[0]
    token = re.split(r"</|\\n", token)[0]
    bare = token.rstrip(",;.)\"'")
    if not bare or _BLANK_VALUE.fullmatch(bare):
        return _NOTHING if bare or explicit else _KEEP_LOOKING
    if bare.lower() in _NOT_A_VALUE or _CODE_REFERENCE.match(token):
        return _NOTHING if explicit else _KEEP_LOOKING
    if kind in ("api_key", "token") and _plain_link(bare):
        return _NOTHING
    end = start + len(token)
    if kind == "password":
        fits = (len(bare) >= 3 if explicit else
                _strong(bare) or alone and len(bare) >= 4 and
                (bare.isdigit() or bool(re.fullmatch(r"[a-zà-ÿ][\wà-ÿ-]{5,}", bare))))
    elif explicit:
        fits = len(bare) >= 6 and not re.fullmatch(r"\d{1,11}|\d[\d.,]*[.,][\d.,]*", bare)
    else:
        fits = len(bare) >= 20 or len(bare) >= 8 and _looks_random(bare)
    if not fits:
        return _KEEP_LOOKING
    # OCR may cut a value in pieces, and a passphrase has spaces of its own.
    phrase = kind == "password" and explicit and re.fullmatch(r"[A-Za-zà-ÿ]+", token)
    following = re.compile(r" ([^ ]+)")
    count = 1
    while (match := following.match(text, end)) and count < 8:
        piece = match.group(1)
        if re.search(r"[:=]$|^[\"'(|]|^-{1,2}[a-z]", piece) or _HIDDEN in piece:
            break
        joined = not token[-1].isalnum() and token[-1] not in ",;.)" or not piece[0].isalnum()
        if not (phrase or joined or len(piece) >= 6 and _looks_random(piece)):
            break
        token, end, count = piece, match.end(), count + 1
    return start, end


class _Scanner:
    """Finds the secrets of a set of positioned words.

    neighbours=False limits labels to their own line, for text whose line order does
    not reflect the layout of the screen.
    """

    def __init__(self, words: Sequence[Word], neighbours: bool = True):
        self.words = words
        self.neighbours = neighbours
        self.segments = _segments(words)
        self.rows = _rows(self.segments)
        self.found: List[Secret] = []
        self.open_fields: List[Tuple[_Segment, Tuple[float, float]]] = []
        self._taken: Dict[int, List[Tuple[int, int]]] = {}

    def run(self) -> List[Secret]:
        rows = [_View(self.words, [s.indexes for s in row]) for row in self.rows]
        everything = "\n".join(row.text for row in rows)
        contexts = {kind: any(p.search(everything) for p, k in _LABELS if k == kind)
                    for kind in ("card", "iban")}
        contexts["card"] = contexts["card"] or bool(_CARD_CONTEXT.search(everything))
        identity = bool(_ID_CONTEXT.search(everything))

        self._private_keys()
        for segment in self.segments:
            for kind, start, end in _shaped(segment.text):
                self._add(kind, segment, start, end, wraps=True)
        for row in rows:
            for kind, start, end in (*_ibans(row.text, contexts["iban"]),
                                     *_cards(row.text, contexts["card"]),
                                     *_national_ids(row.text, identity)):
                self._add(kind, row, start, end)
        for segment in self.segments:
            text = _blank_markers(segment.text)
            for pattern, kind in _LABELS:
                for match in pattern.finditer(text):
                    if not any(map(self._covered, segment.spans(*match.span()))):
                        self._after_label(segment, text, match, kind)
        self._repeat(rows)
        return self.found

    def hide(self, kind, spans, values) -> bool:
        """Record a secret unless every part of it is already covered."""
        if not spans or all(map(self._covered, spans)):
            return False
        for index, low, high in spans:
            self._taken.setdefault(index, []).append((low, high))
        self.found.append(Secret(kind, tuple(spans), tuple(values)))
        return True

    def _covered(self, span) -> bool:
        index, low, high = span
        return any(a <= low and high <= b for a, b in self._taken.get(index, ()))

    def _add(self, kind, view, start, end, wraps=False):
        spans, values = view.spans(start, end), [view.text[start:end]]
        if wraps and end >= len(view.text) and end - start >= 20:
            for below in self._under(view, 1.2, aligned=True):
                piece = re.match(r"[\w+/=.~-]+", below.text)
                if (not piece or len(piece.group()) < 4 or re.match(r"\w+=[^=]", below.text)
                        or not (_looks_random(piece.group()) or len(piece.group()) >= 24)):
                    break
                spans += below.spans(0, piece.end())
                values.append(piece.group())
                if piece.end() < len(below.text) or len(piece.group()) < 0.6 * len(values[0]):
                    break
        self.hide(kind, spans, values)

    def _under(self, origin, reach, aligned=False):
        """Segments below `origin`, nearest first, each within `reach` heights of the last."""
        bottom, height = origin.bottom, origin.height
        for segment in self.segments:
            if segment is origin or segment.top < bottom - 0.3 * height:
                continue
            if segment.top - bottom > reach * height:
                return
            if aligned:
                if abs(segment.left - origin.left) > 2 * height:
                    continue
            elif min(origin.right, segment.right) < max(origin.left, segment.left) - height:
                continue
            yield segment
            bottom = segment.bottom

    def _beside(self, origin) -> Optional[_Segment]:
        """Nearest segment to the right on the same visual row."""
        row = next(row for row in self.rows if origin in row)
        for segment in row:
            # OCR may split a line into two that overlap by a few characters.
            if segment.left > origin.left and segment.right > origin.right:
                return segment if segment.left - origin.right <= 30 * origin.height else None
        return None

    def _private_keys(self):
        for origin in self.segments:
            begin = re.search(r"(?i)BEGIN (?:\w+ ){0,2}PRIVATE KEY", origin.text)
            match = begin or re.search(r"(?i)END (?:\w+ ){0,2}PRIVATE KEY", origin.text)
            if not match:
                continue
            slack = 0.3 * origin.height
            near = [s for s in self.segments if s is not origin
                    and abs(s.left - origin.left) <= 4 * origin.height
                    and (s.top >= origin.bottom - slack if begin else s.bottom <= origin.top + slack)]
            spans, values, edge = (), [], origin
            tail = origin.text[match.end():].strip(" -")
            if len(tail) >= 16:  # the whole block on one line, as in .env and JSON files
                spans += origin.spans(match.end(), len(origin.text))
                values.append(tail)
            for segment in near if begin else reversed(near):
                gap = segment.top - edge.bottom if begin else edge.top - segment.bottom
                compact = segment.text.replace(" ", "")
                if (gap > 2.5 * origin.height or re.search(r"(?i)(?:BEGIN|END) .*KEY", segment.text)
                        or not re.fullmatch(r"[\w+/=.:,|-]{2,}", compact)
                        or len(compact) < 16 and not _looks_random(compact) and "=" not in compact):
                    break
                spans += segment.spans(0, len(segment.text))
                values.append(segment.text)
                edge = segment
            self.hide("private_key", spans, values)

    def _after_label(self, segment, text, match, kind):
        target = "card" if kind == "cvv" else kind
        wraps = kind in ("api_key", "token")
        separator = _SEPARATOR.match(text, match.end())
        explicit = bool(separator) or match.group().startswith("--") or text[:match.start()].endswith("--")
        start = separator.end() if separator else match.end()
        # An opening quote alone means that the value was read as another line.
        if text[start:].strip() not in ("", '"', "'", "`"):
            result = _value(text, start, kind, explicit)
            if result is _KEEP_LOOKING and not separator:
                for bridge in (_INTERMEDIATE, _COPULA):
                    if other := bridge.match(text, match.end()):
                        result = _value(text, other.end(), kind, kind == "otp")
                        if result is not _KEEP_LOOKING:
                            break
            if result:
                self._add(target, segment, *result, wraps=wraps)
            if result is not _KEEP_LOOKING or separator:
                return
        if kind == "otp":  # "482913 is your verification code"
            before = re.search(r"(?<![\w/.,:])(\d{3}[ -]\d{3}|\d{4,8}) (?:is|est)(?: \w+){0,3} ?$",
                               text[:match.start()], re.IGNORECASE)
            if before:
                self._add(target, segment, *before.span(1))
                return
        # Nothing on the line: look in the field beside or under a label standing alone.
        around = _FILLER.sub("", text[:match.start()] + text[match.end():])
        # "Expires 09/28   CVV" is one line for OCR.
        if not self.neighbours or len(around) > {"otp": 60, "cvv": 30}.get(kind, 3):
            return
        beside = self._beside(segment)
        for other in (beside, next(self._under(segment, 3.5), None)):
            if other is None:
                continue
            content = _blank_markers(other.text)
            if kind in ("card", "iban"):
                if _HIDDEN in content or any(i in self._taken for i in other.indexes):
                    return
                continue
            if any(p.match(content) for p, _ in _LABELS):
                continue  # the next label, not a value
            result = _value(content, 0, kind, explicit and other is beside, " " not in content)
            if result:
                self._add(target, other, *result, wraps=wraps)
                if other is not beside and kind in ("password", "api_key", "token"):
                    self._column(target, other, kind, wraps)
            if result is not _KEEP_LOOKING:
                return
        if kind != "otp":
            under = next(self._under(segment, 4.5), None)
            reach = segment.right + 30 * segment.height
            self.open_fields.append((segment, (
                min(beside.left, reach) if beside else reach,
                under.top if under else segment.bottom + 4.5 * segment.height)))

    def _column(self, target, first, kind, wraps):
        """The label heads a table: what stands under its first value is secret too."""
        below = [s for s in self._under(first, 3.5) if abs(s.left - first.left) <= 1.5 * first.height]
        for cell in below[:200]:
            content = _blank_markers(cell.text)
            result = _value(content, 0, kind, False, " " not in content)
            if result is _KEEP_LOOKING:
                return   # the table is over
            if result:
                self._add(target, cell, *result, wraps=wraps)

    def bridge(self, holes: Sequence[Box]):
        """Extend a secret to the rest of the same value, across unread holes."""
        for left, top, right, bottom in sorted(holes):
            reach = 1.5 * (bottom - top)
            row = sorted((w.x, i) for i, w in enumerate(self.words)
                         if _overlap(w.y, w.y + w.h, top, bottom) > 0.5)
            kind = next((s.kind for s in self.found for i, _, _ in s.spans
                         if any(i == j for _, j in row)
                         and abs(left - self.words[i].x - self.words[i].w) <= reach), None)
            for x, index in row if kind else ():
                word = self.words[index]
                if left <= x <= right + reach:
                    self.hide(kind, [(index, 0, len(word.text))], [word.text])
                    right = max(right, x + word.w)
        for row in self.rows:  # the start or end of a key OCR cut in pieces
            order = [i for segment in row for i in segment.indexes]
            for step in (1, -1):
                for before, index in zip(order[::step], order[::step][1:]):
                    first, word = self.words[before], self.words[index]
                    gap = max(word.x - first.x - first.w, first.x - word.x - word.w)
                    if (before in self._taken and index not in self._taken and gap <= first.h
                            and len(word.text) >= 12 and _looks_random(word.text)):
                        self.hide("token", [(index, 0, len(word.text))], [word.text])

    def _repeat(self, rows):
        """Hide the same value wherever else it appears without its label."""
        for secret in list(self.found):
            for value in filter(_distinctive, secret.values):
                for row in rows:
                    for start, end in _occurrences(row.text, value):
                        self._add(secret.kind, row, start, end)


# ── Comparing readings of the same value ─────────────────────────────────────

_FOLD = str.maketrans("oqlisbz", "0011582")


def _compact(text: str) -> str:
    return re.sub(r"[^0-9a-zà-ÿ]", "", _plain(text).lower()).translate(_FOLD)


def _distinctive(value: str) -> bool:
    """Long or unusual enough that another occurrence is the same secret."""
    return len(value) >= 6 and (_strong(value) or len(_compact(value)) >= 12)


def _folded(text: str) -> Tuple[str, List[int]]:
    folded, positions = [], []
    for position, char in enumerate(text):
        if piece := _compact(char):
            folded.append(piece[0])
            positions.append(position)
    return "".join(folded), positions


def _occurrences(text: str, value: str):
    needle = _compact(value)
    haystack, positions = _folded(text)
    start = haystack.find(needle) if needle else -1
    while start >= 0:
        yield positions[start], positions[start + len(needle) - 1] + 1
        start = haystack.find(needle, start + len(needle))


def _locate(words: Sequence[Word], rows: Sequence[_View], value: str) -> List[Tuple[int, int, int]]:
    """Find a known value in OCR words, tolerating a few misread characters."""
    needle = _compact(value)
    if len(needle) < 6:
        return [(i, 0, len(w.text)) for i, w in enumerate(words) if needle and _compact(w.text) == needle]
    spans = []
    for view in rows:
        ranges = list(_occurrences(view.text, value))
        if not ranges:
            haystack, positions = _folded(view.text)
            matcher = SequenceMatcher(None, haystack, needle, autojunk=False)
            block = matcher.find_longest_match(0, len(haystack), 0, len(needle))
            if block.size >= max(5, 0.3 * len(needle)):
                low = max(0, block.a - block.b)
                high = min(len(haystack), low + len(needle))
                if SequenceMatcher(None, haystack[low:high], needle, autojunk=False).ratio() >= 0.75:
                    ranges = [(positions[low], positions[high - 1] + 1)]
        for start, end in ranges:
            spans += view.spans(start, end)
    return spans


# ── Plain text ───────────────────────────────────────────────────────────────

def _grid(text: str) -> Tuple[List[Word], List[int]]:
    """Place the tokens of a text on a character grid; also return their offsets."""
    words, offsets, start = [], [], 0
    text = _blank_markers(text)
    for number, line in enumerate(text.splitlines(keepends=True)):
        for match in re.finditer(r"\S+", line):
            words.append(Word(match.group(), match.start() * 10, number * 20,
                              len(match.group()) * 10, 16, number))
            offsets.append(start + match.start())
        start += len(line)
    return words, offsets


def find(text: Optional[str], neighbours: bool = True) -> List[Secret]:
    """Precise detection, as used on screenshots."""
    return _Scanner(_grid(text or "")[0], neighbours).run()


def contains_secret(text: Optional[str], neighbours: bool = True) -> bool:
    return bool(find(text, neighbours))


def _mask(text: str, known: Sequence[Secret] = ()) -> Tuple[str, List[Secret]]:
    """Replace the secrets of a text, plus every occurrence of already `known` ones."""
    words, offsets = _grid(text)
    found = _Scanner(words).run()
    ranges = [(offsets[i] + a, offsets[i] + b, s.kind) for s in found for i, a, b in s.spans]
    ranges += [(a, b, s.kind) for s in known for value in filter(_distinctive, s.values)
               for a, b in _occurrences(text, value)]
    merged = []
    for start, end, kind in _merge(ranges):
        # Pieces of one value separated by spaces share a single marker.
        if merged and merged[-1][2] == kind and not text[merged[-1][1]:start].strip(" "):
            merged[-1][1] = end
        else:
            merged.append([start, end, kind])
    for start, end, kind in reversed(merged):
        text = text[:start] + marker(kind) + text[end:]
    return text, found


def _merge(ranges):
    merged = []
    for start, end, kind in sorted(ranges):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end, kind])
    return merged


# Broad patterns for text that leaves the application or is refused as a whole, where
# hiding or refusing too much is acceptable. Group 1, when present, is what gets masked.
_BROAD = [re.compile(pattern, re.IGNORECASE | re.DOTALL) for pattern in (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----(.*?)(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    r"\b[a-z][a-z0-9+.-]{0,20}://([^\s/@:]*:[^\s/]+)@",
    r"\bAuthorization[\"']?\s*[:=]\s*(\S+(?:[ \t]+\S+)?)",
    r"\bBearer\s+([A-Za-z0-9\-._~+/]+=*)",
    r"[\w-]{0,40}(?:password|passwd|pwd|passphrase|mots?[ _-]de[ _-]passe|secret|token|api[ _-]?key|access[ _-]?key)"
    r"[\w-]{0,40}[\"']?\s*[:=]\s*(\"[^\"\n]*\"?|'[^'\n]*'?|\S+)",
    r"\beyJ[\w-]{8,}\.[\w-]+(?:\.[\w-]*)?",
    r"\b(?:sk|pk|rk|oma)[-_][\w-]{16,}|\bgh[pousr]_\w{20,}|\bgithub_pat_\w{20,}"
    r"|\bglpat-[\w-]{16,}|\bxox[a-z]-[\w-]{10,}|\bAKIA[A-Z0-9]{16}\b|\bAIza[\w-]{30,}|\bwhsec_\w{8,}",
    r"\b(?:otp|2fa|verification code|code de vérification)\b\s*[:=-]?\s*(\d{4,8})\b",
    r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b",
    r"\b(?:\d[ -]?){12,18}\d\b",
    r"\b\d{3}[\s-]?\d{2}[\s-]?\d{4}\b",
)]


# The number of a post, an article, a product or a thread is as long as a card number, an account or a social security
# number. In the path of an ordinary page (https, no name nor password before the site), digits stay suspect only
# when they make a real card number, or are written in groups. The exact form of a post on X says what its number is:
# one in ten of the older ones would pass for a card. What follows "?" or "#" is examined as before.
_PAGE_PATH = re.compile(r"\bhttps://(?:[a-z0-9_](?:[a-z0-9_-]{0,62})\.)+[a-z][a-z0-9-]{1,62}(?=/)([^\s?#\"'<>\\]*)", re.IGNORECASE)
_POST_PATH = re.compile(r"https://(?:(?:www|mobile)\.)?(?:x|twitter)\.com/\w{1,15}/status/(\d{1,20})(?=[/),\]}]|$)", re.IGNORECASE)
_PATH_DIGITS = re.compile(r"(?<!\d)\d+(?:[ -]\d+)*(?!\d)")


def _ordinary(run: str) -> bool:
    """Digits of a path that are neither a card number, whole or in part, nor a grouped personal number."""
    groups = run.split("-")
    for first in range(len(groups)):
        for last in range(first + 1, len(groups) + 1):
            digits = "".join(groups[first:last])
            if len(digits) > 19:
                break
            if 13 <= len(digits) and _BRANDS.fullmatch(digits) and _luhn(digits):
                return False
            if last - first > 1 and [len(group) for group in groups[first:last]] in ([3, 2, 4], [4, 4, 4, 4]):
                return False
    return True


def _blank_path(match) -> str:
    post = _POST_PATH.match(match[0])
    start = post.end(1) if post else match.start(1) - match.start()
    known = post[0][:post.start(1)] + "x" * len(post[1]) if post else match[0][:start]
    return known + _PATH_DIGITS.sub(lambda run: re.sub(r"\d", "x", run[0]) if _ordinary(run[0]) else run[0], match[0][start:])


def _blank_known(text: str) -> str:
    """The same text, of the same length, without the markers nor the numbers that name a public page."""
    return _PAGE_PATH.sub(_blank_path, _blank_markers(text))


def redact_text(value: str) -> str:
    """Replace every secret of a text by a marker such as "[hidden: API key]".

    Meant for exports and stored text: the precise detector first, then broad patterns.
    Applying it twice changes nothing more.
    """
    if not value:
        return value or ""
    text, _ = _mask(value)
    for start, end in sorted(_recovery_keys(text), reverse=True):   # written on several lines
        text = text[:start] + marker("secret") + text[end:]
    for pattern in _BROAD:
        blank = _blank_known(text)
        for match in reversed(list(pattern.finditer(blank))):
            start, end = match.span(1 if pattern.groups else 0)
            if start < end and _HIDDEN not in blank[start:end]:
                text = text[:start] + marker("secret") + text[end:]
    return text


def contains_credentials(text: str) -> bool:
    """Broad detection, for sources that are refused as a whole."""
    return redact_text(text) != (text or "")


# ── Images ───────────────────────────────────────────────────────────────────

def _boxes(gray: np.ndarray, words: Sequence[Word], secret: Secret, masked: set) -> List[Box]:
    """One padded rectangle per text line; whole words, never part of one."""
    lines: Dict[int, List[Word]] = {}
    for index, _, _ in secret.spans:
        lines.setdefault(words[index].line, []).append(words[index])
    boxes = []
    for line in lines.values():
        box = (min(w.x for w in line), min(w.y for w in line),
               max(w.x + w.w for w in line), max(w.y + w.h for w in line))
        if secret.kind in ("api_key", "token", "private_key", "password"):
            box = _stretch(gray, box, [w for i, w in enumerate(words) if i not in masked])
        boxes.append(_padded(box, gray.shape[::-1]))
    return boxes


def _stretch(gray: np.ndarray, box: Box, others: Sequence[Word]) -> Box:
    """Follow the characters touching a value: OCR may have skipped its first or last ones."""
    left, top, right, bottom = box
    height, width = bottom - top, gray.shape[1]
    gap = max(2, round(0.35 * height))
    # Punctuation and ordinary words mark the limits of the value.
    fixed = [w for w in others if _overlap(w.y, w.y + w.h, top, bottom) > 0.5
             and (re.search(r"[:=\"'(>\[{,;]$", w.text) or len(w.text) > 1 and w.text.isalpha())]
    low = max([0, left - 40 * height, *(w.x + w.w for w in fixed if w.x + w.w <= left + 2)])
    high = min([width, right + 40 * height, *(w.x for w in fixed if w.x >= right - 2)])
    strip = gray[top:bottom, low:high].astype(np.int16)
    inside = gray[top:bottom, left:right]
    if not strip.size or not inside.size:
        return box
    background = int(np.argmax(np.bincount(inside.ravel() >> 3, minlength=32))) * 8 + 4
    drawn = np.flatnonzero((np.abs(strip - background) > 40).any(axis=0)) + low
    for column in drawn[drawn >= right].tolist():
        if column - right > gap:
            break
        right = column + 1
    for column in drawn[drawn < left][::-1].tolist():
        if left - column > gap:
            break
        left = column
    return left, top, right, bottom


def _runs(active: np.ndarray, gap: int) -> List[Tuple[int, int]]:
    positions = np.flatnonzero(active)
    if not positions.size:
        return []
    breaks = np.flatnonzero(np.diff(positions) > gap)
    starts = np.r_[positions[0], positions[breaks + 1]]
    ends = np.r_[positions[breaks], positions[-1]] + 1
    return list(zip(starts.tolist(), ends.tolist()))


def _text_boxes(patch: np.ndarray, glyphs_needed: int) -> List[Box]:
    """Lines of drawn characters in a gray patch with a flat background."""
    patch = patch.astype(np.int16)
    histogram = np.bincount((patch >> 3).ravel(), minlength=32)
    background = int(np.argmax(histogram)) * 8 + 4
    ink = np.abs(patch - background) > 32
    if ink.mean() > 0.45:  # a picture, or not a background at all
        return []
    ink[ink.mean(axis=1) > 0.75, :] = False  # field borders and rules
    if patch.shape[0] > 12:
        ink[:, ink.mean(axis=0) > 0.95] = False
    boxes = []
    for top, bottom in _runs(ink.any(axis=1), 1):
        height = bottom - top
        if height < 5:
            continue
        glyphs, group = _runs(ink[top:bottom].any(axis=0), 1), []
        for glyph in [*glyphs, None]:
            if group and (glyph is None or glyph[0] - group[-1][1] > 2 * height):
                widths = [end - start for start, end in group]
                gaps = [after[0] - before[1] for before, after in zip(group, group[1:])]
                if (len(group) >= glyphs_needed and group[-1][1] - group[0][0] >= glyphs_needed * height / 2.4
                        and np.median(widths) <= 1.1 * height and np.median(gaps) <= 0.6 * height):
                    boxes.append((group[0][0], top, group[-1][1], bottom))
                group = []
            if glyph:
                group.append(glyph)
    return boxes


def _unread_text(gray: np.ndarray, words: Sequence[Word], glyphs_needed: int = 6) -> List[Box]:
    """Where the image shows a line of text that no recognized word covers."""
    height, width = gray.shape
    step = max(4, round(width / 480))
    edges = np.zeros(gray.shape, dtype=bool)
    edges[:, 1:] = np.abs(np.diff(gray.astype(np.int16), axis=1)) > 32
    free = np.ones(gray.shape, dtype=bool)
    for word in words:
        pad = max(2, word.h // 5)
        free[max(0, word.y - pad):word.y + word.h + pad,
             max(0, word.x - pad):word.x + word.w + pad] = False
    edges &= free
    rows, columns = height // step, width // step
    cells = edges[:rows * step, :columns * step].reshape(rows, step, columns, step).any(axis=(1, 3))

    regions, active = [], []  # grow regions of touching cells, row by row
    for y in np.flatnonzero(cells.any(axis=1)).tolist():
        active = [region for region in active if region[3] >= y - 1]
        for start, end in _runs(cells[y], 4):
            touching = [r for r in active if r[0] <= end and start <= r[2]]
            merged = [min([start, *(r[0] for r in touching)]), min([y, *(r[1] for r in touching)]),
                      max([end, *(r[2] for r in touching)]), y]
            active = [r for r in active if r not in touching] + [merged]
            regions = [r for r in regions if r not in touching] + [merged]
    found = []
    for left, top, right, bottom in regions:
        if right - left < 5:
            continue
        x, y = max(0, (left - 1) * step), max(0, (top - 1) * step)
        area = (slice(y, (bottom + 2) * step), slice(x, (right + 1) * step))
        patch = np.where(free[area], gray[area], np.median(gray[area]).astype(np.uint8))
        limit = max(48, height // 18)
        found += [(x + l, y + t, x + r, y + b) for l, t, r, b in _text_boxes(patch, glyphs_needed) if b - t <= limit]
    return found


MAX_REREADS = 12
# Letters may touch, so a key counts for fewer. Below that: faces, icons and photos look like that. A short
# password is recognized by its label, and looked for next to it by _unread_fields.
UNREAD_GLYPHS = 8


def _complete(img: Image.Image, gray: np.ndarray, words: List[Word], recognize: Callable):
    """Read again, line by line, the text OCR skipped. Returns (words, still unread).

    Windows OCR drops lines or parts of lines that look like no language, which is
    precisely what keys and card numbers look like. Alone, most of them are readable.
    """
    missing = _unread_text(gray, words)
    if not missing:
        return words, []
    words = list(words)
    for box in missing[:MAX_REREADS]:
        left, top, right, bottom = box
        height = bottom - top
        line, taken, grown = [], set(), True
        near = [w for w in words if _overlap(w.y, w.y + w.h, top, bottom) > 0.5]
        while grown:  # take the words around it: they may hold the label
            grown = False
            for word in near:
                if id(word) not in taken and word.x <= right + 1.5 * height and word.x + word.w >= left - 1.5 * height:
                    line.append(word)
                    taken.add(id(word))
                    left, right = min(left, word.x), max(right, word.x + word.w)
                    grown = True
        margin = height
        origin = (max(0, left - margin), max(0, top - margin))
        crop = img.crop((*origin, min(img.width, right + margin), min(img.height, bottom + margin)))
        spare = max((w.line for w in words), default=0) + 1
        read = [Word(w.text, w.x + origin[0], w.y + origin[1], w.w, w.h, w.line + spare)
                for w in recognize(crop).words]
        read = [w for w in read if _overlap(w.y, w.y + w.h, top, bottom) > 0.5]
        if sum(len(w.text) for w in read) <= sum(len(w.text) for w in line):
            continue
        position = next((i for i, w in enumerate(words) if id(w) in taken),
                        next((i for i, w in enumerate(words) if w.y > bottom), len(words)))
        words[position:] = read + [w for w in words[position:] if id(w) not in taken]
    return words, _unread_text(gray, words, UNREAD_GLYPHS)


def _unread_fields(gray: np.ndarray, scanner: _Scanner) -> List[Box]:
    """The same for a sensitive field, where even three unread characters matter."""
    boxes = []
    for label, (right, bottom) in scanner.open_fields:
        height = label.height
        for region in ((label.right + max(2, height // 4), label.top - height / 2,
                        right - 2, label.bottom + height / 2),
                       (label.left - height, label.bottom + 2,
                        label.left + 30 * height, bottom - 1)):
            x, y = max(0, int(region[0])), max(0, int(region[1]))
            patch = gray[y:max(y, int(region[3])), x:max(x, int(region[2]))]
            if min(patch.shape) < 5:
                continue
            found = [box for box in _text_boxes(patch, 3)
                     if 0.3 * height <= box[3] - box[1] <= 2.5 * height]
            if found:
                l, t, r, b = found[0]
                boxes.append((x + l, y + t, x + r, y + b))
                break
    return boxes


def _padded(box: Box, size) -> Box:
    pad = max(3, round(0.35 * (box[3] - box[1])))
    return (max(0, box[0] - pad), max(0, box[1] - pad),
            min(size[0], box[2] + pad), min(size[1], box[3] + pad))


def cover(img: Image.Image, boxes: Iterable[Box]) -> Image.Image:
    """Paint opaque rectangles on a copy: unlike a blur, nothing can be recovered."""
    img = img.convert("RGB") if img.mode != "RGB" else img.copy()
    canvas = ImageDraw.Draw(img)
    for left, top, right, bottom in boxes:
        if right > left and bottom > top:
            canvas.rectangle((left, top, right - 1, bottom - 1), fill=FILL)
    return img


def _render(words: Sequence[Word], secrets: Sequence[Secret]) -> str:
    """Text of the words, one line per text line, with secrets replaced."""
    masks: Dict[int, List] = {}
    for secret in secrets:
        for index, start, end in secret.spans:
            masks.setdefault(index, []).append((start, end, secret.kind))
    lines: Dict[int, List[int]] = {}
    for index, word in enumerate(words):
        lines.setdefault(word.line, []).append(index)
    rendered = []
    for indexes in lines.values():
        parts, open_kind = [], None
        for index in indexes:
            text, position, output = words[index].text, 0, ""
            merged = _merge(masks.get(index, ()))
            for number, (start, end, kind) in enumerate(merged):
                output += text[position:start]
                if number or start or kind != open_kind:  # else the previous marker goes on
                    output += marker(kind)
                position = end
            output += text[position:]
            open_kind = merged[-1][2] if merged and merged[-1][1] == len(text) else None
            if output:
                parts.append(output)
        rendered.append(" ".join(parts))
    return "\n".join(rendered)


@dataclass
class Protected:
    img: Optional[Image.Image]
    text: str
    focused_text: str
    window_title: str
    url: Optional[str]
    counts: Counter


def _with_masks(words: Sequence[Word], boxes: Sequence[Box]) -> List[Word]:
    """Second reading: drop what OCR sees in the masks and put a neutral word there."""
    kept = [w for w in words if not any(
        left <= w.x + w.w / 2 <= right and top <= w.y + w.h / 2 <= bottom
        for left, top, right, bottom in boxes)]
    spare = max((w.line for w in words), default=0) + 1
    masks = []
    for number, (left, top, right, bottom) in enumerate(boxes):
        line = next((w.line for w in kept if _overlap(w.y, w.y + w.h, top, bottom) > 0.6),
                    spare + number)
        masks.append(Word(_HIDDEN * 4, left, top, right - left, bottom - top, line))
    return kept + masks


def protect(img: Optional[Image.Image], result, recognize: Callable, clean: Callable,
            focused_text: str = "", window_title: str = "", url: Optional[str] = None) -> Protected:
    """Return a capture without its secrets, or raise Unsafe.

    `result` is the recognition of the full-size `img`; pass img=None to protect text
    only. `recognize` reads an image again and is called only when something was covered.
    """
    if result.engine is None:
        raise Unsafe("unreadable")
    words, text, unread = result.words, result.text, []
    if img is not None:
        gray = np.asarray(img.convert("L"))
        words, unread = _complete(img, gray, words, recognize)
        if words is not result.words:
            text = clean(_render(words, ()))
    scanner = _Scanner(words)
    scanner.run()
    scanner.bridge(unread)
    rows = _row_views(words)

    # Secrets known from an exact source must also be hidden on the image.
    exact = find(text, neighbours=False) + find(focused_text)
    for secret in exact:
        for value in secret.values:
            spans = _locate(words, rows, value)
            if not spans:
                raise Unsafe("unlocated")
            scanner.hide(secret.kind, spans, [value])
    # A title or address is not always visible on screen.
    context = find(window_title) + find(url)
    for secret in context:
        for value in secret.values:
            scanner.hide(secret.kind, _locate(words, rows, value), [value])

    secrets = scanner.found
    known = [*secrets, *exact, *context]
    if secrets:
        text = clean(_render(words, secrets))
    focused_text, window_title, url = (
        _mask(value, known)[0] if value else value for value in (focused_text, window_title, url))
    if contains_secret(text, neighbours=False) or \
            any(contains_secret(value) for value in (focused_text, window_title, url)):
        raise Unsafe("still_visible")

    counts = Counter(secret.kind for secret in secrets or context)
    if img is not None:
        unread += _unread_fields(gray, scanner)
        if unread:
            counts["unread"] = len(unread)
        masked = {index for secret in secrets for index, _, _ in secret.spans}
        boxes = [box for secret in secrets for box in _boxes(gray, words, secret, masked)]
        boxes += [_padded(box, img.size) for box in unread]
        if boxes:
            img = cover(img, boxes)
            second = recognize(img)
            if second.engine is None:
                raise Unsafe("unreadable")
            remaining = _with_masks(second.words, boxes)
            views = _row_views(remaining)
            if _Scanner(remaining).run() or any(
                    next(_occurrences(view.text, value), None) for secret in secrets
                    for value in filter(_distinctive, secret.values) for view in views):
                raise Unsafe("still_visible")
    return Protected(img, text, focused_text, window_title, url, counts)


# ── Counters ─────────────────────────────────────────────────────────────────

class ShieldStats:
    """Counts only. Today's totals survive a restart in a small JSON file."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self._since = int(time.time())
        self._session = {"redactions": Counter(), "dropped": Counter()}
        self._today = self._empty()
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved["date"] == self._today["date"]:
                for group in ("redactions", "dropped"):
                    self._today[group].update({str(k): int(v) for k, v in saved[group].items()})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    @staticmethod
    def _empty() -> dict:
        return {"date": datetime.date.today().isoformat(),
                "redactions": Counter(), "dropped": Counter()}

    def redacted(self, counts: Dict[str, int]):
        self._record("redactions", counts)

    def dropped(self, reason: str):
        self._record("dropped", {reason: 1})

    def _roll(self):
        fresh = self._empty()
        if self._today["date"] != fresh["date"]:
            self._today = fresh

    def _record(self, group: str, counts: Dict[str, int]):
        if not counts:
            return
        with self._lock:
            self._roll()
            self._session[group].update(counts)
            self._today[group].update(counts)
            temporary = self._path.with_suffix(".tmp")
            try:
                temporary.write_text(json.dumps(self._today), encoding="utf-8")
                os.replace(temporary, self._path)
            except OSError as exc:
                log.debug("Shield counters not saved: %s", exc)

    def snapshot(self) -> dict:
        def view(source):
            kinds = Counter(source["redactions"])
            unread = kinds.pop("unread", 0)
            return {"redactions": dict(kinds), "redactions_total": sum(kinds.values()),
                    "unread_covered": unread,
                    "dropped": dict(source["dropped"]),
                    "dropped_total": sum(source["dropped"].values())}
        with self._lock:
            self._roll()
            return {"today": view(self._today), "session": {**view(self._session), "since": self._since}}
