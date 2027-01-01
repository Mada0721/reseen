"""
Reseen — Comparison table
One row for each page of a selection: its site, the price and the rating read on it, when it
was seen, and its address. Values are copied from what was on screen with the line they come
from; a value that was not read stays empty rather than guessed.
"""
import re
from collections import Counter

from db import db
import unicodedata
from urllib.parse import parse_qs, urlsplit
from screen_windows import clean_title
from memory_broker import _safe_url
from privacy import privacy_engine
from recall import clean_url, site_name
from redaction import redact_text

_PARAMETERS = {"google": "q", "bing": "q", "duckduckgo": "q", "ecosia": "q", "qwant": "q", "startpage": "query",
               "search.brave": "q", "youtube": "search_query", "github": "q", "amazon": "k", "reddit": "q",
               "leboncoin": "text", "ebay": "_nkw"}
_COMMON = set("""the and for with from what how why who when where which that this your you are can best top new vs
les des une aux est sont pour avec dans sur par que qui quoi comment pourquoi quel quelle quels quelles mon mes ton tes
son ses meilleur meilleure meilleurs meilleures avis prix acheter pas cher""".split())
_BROWSER = re.compile(r"\s[-–—]\s(?:Google Chrome|Microsoft\W{0,3}Edge|Mozilla Firefox|Brave|Opera|Vivaldi)$")


def words(text: str) -> set:
    """What a title or a search is about, without accents, short nor common words."""
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    found = {word for word in re.findall(r"[a-z0-9]{3,}", plain) if word not in _COMMON}
    return {word[:-1] if len(word) > 4 and word[-1] in "sx" else word for word in found}


def searched(url: str) -> str:
    """The words typed in a search engine or in the search of a large site."""
    try:
        parts = urlsplit(url if "://" in url else f"https://{url}")
    except ValueError:
        return ""
    host = (parts.hostname or "").removeprefix("www.")
    for name, parameter in _PARAMETERS.items():
        if host.startswith(name + ".") or f".{name}." in f".{host}":
            return " ".join(parse_qs(parts.query).get(parameter, [""])[0].split())[:120]
    return ""


def page_title(title: str, app: str = "") -> str:
    return _BROWSER.sub("", clean_title(title)).strip()


MOST_ROWS = 60
SCREENS_PER_PAGE = 30

_NUMBER = r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})*(?:[.,]\d{2})?|\d+(?:[.,]\d{1,2})?"
_CURRENCIES = {"€": "EUR", "eur": "EUR", "$": "USD", "us$": "USD", "usd": "USD", "£": "GBP", "gbp": "GBP",
               "chf": "CHF", "cad": "CAD", "¥": "JPY"}
_AFTER = re.compile(rf"(?<![\w.,])({_NUMBER}) ?(€|EUR\b|£|USD\b|CHF\b|CAD\b|\$)", re.I)
_BEFORE = re.compile(rf"(?<!\w)(€|£|US\$|\$|¥|EUR\b|USD\b|CHF\b) ?({_NUMBER})(?![\w])", re.I)
_CENTS = re.compile(r"(?<![\w.,])(\d+) ?€ ?(\d{2})(?!\d)")          # 55€50
# Not what the page costs: delivery, savings, thresholds, instalments, price of a unit.
_ASIDE = re.compile(r"(?i)livraison|shipping|delivery|économi|save\b|dès |from [€$£]|à partir de|starting at|b-stock|offert|free|minimum|"
                    r"/ ?(?:mois|month|mo|an|year|kg|l|100)\b|par mois|per month|cashback|bon d.achat|"
                    r"prix le plus bas|lowest price|au lieu|instead of|was |ancien prix|tva|vat|\bl[,.] ")
_OUT_OF = re.compile(r"(?<![\d.,])([0-4][.,]\d{1,2}|5(?:[.,]0{1,2})?) ?(?:/ ?5|sur 5|out of 5|stars|étoiles|★)", re.I)
_ALONE = re.compile(r"(?:★ ?)?([1-4][.,]\d|5[.,]0)(?: ?★)?")
_REVIEWS = re.compile(r"(?i)\(\d[\d .,\u202f]*\)|avis|reviews|évaluations|ratings|votes")


def amount(text: str) -> float | None:
    """1 299,90 · 1,299.90 · 55,50 · 1.299"""
    digits = re.sub(r"[ \u00a0\u202f]", "", text)
    if match := re.fullmatch(r"(.*?)[.,](\d{1,2})", digits):
        whole, cents = re.sub(r"[.,]", "", match[1]), match[2]
    else:
        whole, cents = re.sub(r"[.,]", "", digits), "0"
    try:
        return float(f"{whole or 0}.{cents}")
    except ValueError:
        return None


def prices(text: str) -> list:
    """[(line number, amount, currency, line)] in reading order."""
    found = []
    # Windows OCR often reads the euro sign as "c" or "C".
    euro = "€" in text
    for number, line in enumerate(text.splitlines()):
        clean = " ".join(line.split())
        fixed = re.sub(r"(?<=\d[.,]\d\d) ?[cC](?![\w])", " €", clean) if euro else clean
        fixed = _CENTS.sub(r"\1,\2 €", fixed)
        spans = []
        for pattern, value, sign in ((_AFTER, 1, 2), (_BEFORE, 2, 1)):
            for match in pattern.finditer(fixed):
                if any(match.start() < end and start < match.end() for start, end in spans):
                    continue
                worth = amount(match[value])
                if worth:
                    spans.append(match.span())
                    found.append((number, worth, _CURRENCIES[match[sign].lower()], clean[:160], fixed))
    return [item[:4] for item in found if not _ASIDE.search(item[4])]


def main_price(text: str, about: set):
    """The price the page repeats, by the button and by the choices; else the one nearest to its name."""
    found = prices(text)
    if not found:
        return None
    cents = Counter(round(worth * 100) for _, worth, _, _ in found)
    for worth in [worth for _, worth, _, _ in found if worth == int(worth) >= 100]:
        if int(worth) in cents:   # "750 €" beside "7,50€": OCR lost the comma of small raised cents.
            cents[int(worth)] += cents.pop(round(worth * 100), 0)
    (often, times), *others = cents.most_common(2)
    if times > 1 and (not others or others[0][1] < times):
        return next(item for item in found if round(item[1] * 100) == often)
    lines = text.splitlines()
    named = [i for i, line in enumerate(lines) if about and len(words(line) & about) >= max(1, 0.6 * len(about))]

    def distance(item):
        # A price comes after the name; one above it is often another article.
        return min(((item[0] - i) if item[0] >= i else 3 * (i - item[0]) for i in named), default=item[0])
    return min(found, key=distance)


def rating(text: str):
    """(value out of 5, line). A lone 4.6 counts only beside a number of reviews."""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    for line in lines:
        if match := _OUT_OF.search(line):
            return float(match[1].replace(",", ".")), line[:160]
    for i, line in enumerate(lines):
        if (match := _ALONE.fullmatch(line)) and _REVIEWS.search(" ".join(lines[max(0, i - 1):i + 2]).replace(line, "", 1)):
            return float(match[1].replace(",", ".")), " ".join(lines[max(0, i - 1):i + 2])[:160]
    return None


def _same_page(row) -> tuple:
    try:
        return "url", clean_url(row["url"] or "")[0]
    except ValueError:
        return "title", row["app_name"], page_title(row["window_title"])


def build_table(capture_ids: list) -> dict:
    """One row per page, in the order given, from every visible capture of that page."""
    ids = list(dict.fromkeys(capture_ids))
    marks = ",".join("?" for _ in ids)
    with db.conn() as c:
        chosen = {row["id"]: row for row in c.execute(
            f"SELECT id,timestamp,app_name,window_title,url FROM captures WHERE +is_private=0 AND id IN ({marks})", ids)}
        pages = {}
        for row in (chosen[i] for i in ids if i in chosen):
            if row["url"] and privacy_engine.excludes_address(row["url"]):
                continue
            pages.setdefault(_same_page(row), row)
            if len(pages) == MOST_ROWS:
                break
        rows = []
        for key, row in pages.items():
            # Several addresses can lead to one page, so the title joins its captures.
            screens = c.execute(
                "SELECT id,timestamp,window_title,url,ocr_text FROM captures WHERE is_private=0 AND "
                "app_name=? AND window_title=? AND COALESCE(url,'')=COALESCE(?,'') ORDER BY timestamp DESC LIMIT ?",
                (row["app_name"], row["window_title"], row["url"], SCREENS_PER_PAGE)).fetchall()
            name = page_title(row["window_title"])
            about, price, stars = words(name), None, None
            # A list of results or a video shows the prices of many things.
            one_thing = not searched(row["url"] or "") and "youtube.com" not in (row["url"] or "")
            for screen in screens if one_thing else ():
                text = redact_text(screen["ocr_text"] or "")
                if price is None and (found := main_price(text, about)):
                    price = {"amount": found[1], "currency": found[2], "text": found[3], "capture_id": screen["id"]}
                if stars is None and (found := rating(text)):
                    stars = {"value": found[0], "text": found[1], "capture_id": screen["id"]}
                if price and stars:
                    break
            url = _safe_url(row["url"])
            rows.append({"capture_id": row["id"], "name": redact_text(name)[:200] or row["app_name"],
                         "site": site_name(row["app_name"], row["url"]) or row["app_name"], "url": url,
                         "seen": max(s["timestamp"] for s in screens) if screens else row["timestamp"],
                         "price": price, "rating": stars})
    return {"rows": rows, "with_price": sum(bool(r["price"]) for r in rows),
            "with_rating": sum(bool(r["rating"]) for r in rows)}
