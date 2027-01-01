"""
Reseen — Work Session Reconstruction
Groups consecutive captures into coherent work sessions, from what was observed only: a long silence, or a
passage to another piece of work, told by the titles and the addresses. What clearly belongs to other work
starts a session; anything else only extends the one in progress. Captures are read in their order, and a
session that is over never changes with what comes after it.
"""
from datetime import datetime
import json
import re
from collections import Counter
from typing import List, Dict, Optional
from urllib.parse import unquote, urlsplit

from i18n import tr

SESSION_GAP_SECS = 30 * 60   # 30-minute silence → new session
MIN_CAPTURES     = 2          # Ignore single-capture micro-sessions
STAY             = 60         # Seconds in other named work before it is a session, and not a glance
STAY_UNNAMED     = 120        # The same when only the words of the titles say that it is other work
STAY_ONE_PAGE    = 300        # The same for a single page, that nothing links to the work in progress
REMEMBERED       = 12         # Earlier pieces of work that a return is recognized from

_BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "browser"}
_EDITORS  = {"code", "code - insiders", "cursor", "windsurf", "vscodium", "codium"}
_JETBRAINS = {"idea64", "pycharm64", "webstorm64", "phpstorm64", "rider64", "goland64", "clion64", "studio64"}
_DOCUMENT = re.compile(r"([^\\/:*?\"<>|]+)\.(?:docx?|odt|rtf|xlsx?|ods|csv|pptx?|odp|pdf|psd|ai|blend|dwg|fig|txt|md)\b", re.I)
_DASH     = re.compile(r"\s+[-–—|·]\s+")
# Said by every window, or by the tool rather than by the work.
_COMMON   = set("""about accueil account aide all aperçu back bienvenue boite browser chez com compte connexion copie copy
default dialog document documents docs dossier edge edit explorer fichier file files for from google help home inbox index
login main menu microsoft mode modifie mozilla new nouveau nouvel onglet open page pages parametres private profil protege
read reading recherche rechercher results sans saved search settings sheets slides start tab terminal test titre untitled
view welcome window with word excel powerpoint www youtube your the and les des une aux est pour avec dans sur par que qui
docx doc odt rtf xlsx xls ods csv pptx ppt odp pdf txt html htm php aspx
how what why comment quel quelle vos votre notre our mes mon best meilleur meilleure top avis""".split())


def day_start(timestamp: float) -> int:
    """Midnight on the clock of this computer, not in UTC."""
    return int(datetime.fromtimestamp(timestamp).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


# ── What a window says of the work ────────────────────────

def _words(text: str) -> frozenset:
    from half_words import fold
    found = (word for word in re.findall(r"[^\W\d_]{3,}", fold(text)) if word not in _COMMON)
    return frozenset(word[:-1] if len(word) > 4 and word[-1] in "sx" else word for word in found)


def _about(app: str, title: str, url: str) -> tuple:
    """(name of the work, words of a document or None, words) that this window shows. The name is given by the
    tool itself: the folder open in an editor, a repository."""
    from screen_windows import clean_title
    app = (app or "").lower().removesuffix(".exe")
    if app in ("filesystem", "agent"):     # read by itself, whatever the person was doing
        return "", None, frozenset()
    parts = [part for part in _DASH.split(clean_title(title).lstrip("●* ")) if part]
    name, document = "", None
    if app in _EDITORS:
        if len(parts) > 1 and "code" in parts[-1].lower() or parts and parts[-1].lower() == app:
            parts.pop()
        name = parts[-1] if len(parts) > 1 else ""
    elif app in _JETBRAINS:
        name = parts[0] if len(parts) > 1 else ""
    elif app not in _BROWSERS and len(parts) > 1:
        parts.pop()                        # the name of the program
    text, site = " ".join(parts), ""
    if url:
        try:
            address = urlsplit(url if "://" in url else f"https://{url}")
            host, path = (address.hostname or "").removeprefix("www."), unquote(address.path)
        except ValueError:
            host = path = ""
        site = host
        steps = [step for step in path.split("/") if step]
        if host in ("github.com", "gitlab.com") and len(steps) > 1:
            name = steps[1]
        text += " " + " ".join(step for step in steps if not re.search(r"\d{4,}|[A-Za-z0-9_-]{20,}", step) or "-" in step)
    elif found := _DOCUMENT.search(text):
        document = _words(found[1]) or None
    name = name.lower().strip()
    if name in ("untitled", "welcome", "settings"):
        name = ""
    return name, document, _words(text) - _words(site.replace(".", " "))


class _Work:
    """One piece of work: how its tools name it, and the words of what clearly belonged to it."""

    def __init__(self):
        self.names, self.words, self.documents = set(), set(), False

    def add(self, about):
        name, document, words = about
        self.names |= {name} if name else set()
        self.words |= words
        self.documents |= document is not None

    def holds(self, about) -> bool:
        name, _, words = about
        if name and self.names:
            return name in self.names
        # A browser page that says the name of the project belongs to it.
        return bool(words & self.words)


class _Other:
    """What may be the beginning of another session, until it lasts."""

    def __init__(self, at: int, about, work: Optional[_Work], strong: bool):
        self.at, self.work, self.strong = at, work, strong
        self.seen, self.titles = _Work(), set()
        self.count = 0
        self.add(about)

    def add(self, about):
        self.seen.add(about)
        self.titles.add(about)
        self.count += 1

    def holds(self, about) -> bool:
        return self.seen.holds(about) or bool(self.work and self.work.holds(about))

    def lasts(self, seconds: int) -> bool:
        least = STAY if self.strong else STAY_UNNAMED if len(self.titles) > 1 else STAY_ONE_PAGE
        return self.count > 1 and seconds >= least


def session_starts(moments: List[Dict]) -> List[int]:
    """Where each session begins in these moments, oldest first."""
    starts, known, current, other, before = [], [], _Work(), None, None
    read = {}     # the same window comes back often
    for at, moment in enumerate(moments):
        time = moment.get("timestamp", 0)
        window = moment.get("app_name") or "", moment.get("window_title") or "", moment.get("url") or ""
        about = read.get(window) or read.setdefault(window, _about(*window))
        says = bool(about[0] or about[2])
        if before is None or time - before > SESSION_GAP_SECS:
            starts.append(at)
            current, other = next((work for work in known if says and work.holds(about)), None) or _Work(), None
            _remember(known, current)
        before = time
        if not says:
            continue
        if not (current.names or current.words) or current.holds(about):
            current.add(about)
            other = None
            continue
        if other and other.holds(about):
            other.add(about)
        else:
            work = next((work for work in known if work is not current and work.holds(about)), None)
            strong = bool(work or (about[0] and current.names) or (about[1] and current.documents))
            if other and other.strong and not strong:
                pass                                # it says nothing against what may have begun
            elif about[0] and not current.names:
                current.add(about)                  # the tool gives a name to the work in progress
                other = None
                continue
            else:
                other = _Other(at, about, work, strong)
        if other.lasts(time - moments[other.at].get("timestamp", 0)):
            starts.append(other.at)
            current = other.work or _Work()
            current.names |= other.seen.names
            current.words |= other.seen.words
            current.documents |= other.seen.documents
            _remember(known, current)
            other = None
    return starts


def _remember(known: list, work: _Work):
    if work in known:
        known.remove(work)
    known.insert(0, work)
    del known[REMEMBERED:]


def build_sessions(captures: List[Dict], until: Optional[float] = None) -> List[Dict]:
    """
    Input:  list of capture dicts (any order).
    Output: list of session dicts, sorted newest-first.
    until:  the sessions as they were known at that time; what was captured later is left out.
    """
    ordered = sorted((c for c in captures if until is None or c.get("timestamp", 0) <= until),
                     key=lambda c: (c.get("timestamp", 0), c.get("id") or 0))
    starts = session_starts(ordered)
    groups = [ordered[start:end] for start, end in zip(starts, [*starts[1:], len(ordered)])]
    return [_summarise(group) for group in reversed(groups) if len(group) >= MIN_CAPTURES]


def _summarise(captures: List[Dict]) -> Dict:
    apps  = Counter(c.get("app_name") or tr("Unknown app") for c in captures)
    start = captures[0].get("timestamp", 0)
    end   = captures[-1].get("timestamp", 0)
    dur_m = max(1, (end - start) // 60)

    # Tags
    all_tags: List[str] = []
    for c in captures:
        raw = c.get("tags") or []
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                raw = []
        all_tags.extend(raw)
    tag_counts = Counter(all_tags)
    top_tags = [t for t, _ in tag_counts.most_common(3)]

    # Headline
    top_app = apps.most_common(1)[0][0]
    app_parts = ", ".join(a for a, _ in apps.most_common(3))
    activity = " · ".join(tr(tag) for tag in top_tags[:2]) if top_tags else tr("Work")
    headline = tr("{activity} in {apps}", activity=activity[:1].upper() + activity[1:], apps=app_parts)

    # Monochrome bar accent (B&W design system)
    color_map = {
        "code":     "#FFFFFF",
        "meeting":  "#FF4444",
        "design":   "#CCCCCC",
        "document": "#AAAAAA",
        "web":      "#888888",
        "terminal": "#666666",
    }
    bar_color = next(
        (color_map[t] for t in top_tags if t in color_map),
        "#444444"
    )

    return {
        "start_ts":      start,
        "end_ts":        end,
        "duration_min":  dur_m,
        "capture_count": len(captures),
        "dominant_app":  top_app,
        "apps":          dict(apps.most_common(5)),
        "tags":          top_tags,
        "headline":      headline,
        "bar_color":     bar_color,
        "capture_ids":   [c["id"] for c in captures if c.get("id")],
    }
