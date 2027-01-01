"""Associative recall: find a moment from what surrounded it, without any language model.

`parse` turns a French or English sentence into a target, an anchor in time, apps seen
active nearby and a period. `search` ranks non-private captures against it and says why
each one matched. `seen` answers whether one exact page is already in memory.
"""
import json
import logging
import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from datetime import time as clock
from fnmatch import fnmatchcase
from urllib.parse import unquote, urlsplit

import numpy as np

import half_words
from db import db
from feed_identity import item_key, youtube_id
from i18n import day_label, language, short_day, tr

log = logging.getLogger("reseen.recall")

MINUTE, HOUR, DAY = 60, 3600, 86400
CURRENT_VISIT = 30 * MINUTE
COMPANION_REACH = 15 * MINUTE
OTHERWISE = 3         # results shown although one clue about them is wrong
TELLING = .6          # part of the words a page must hold to come before those holding more
SPANS = 500           # periods read one by one around the landmarks
RARE = 5000           # captures holding words that are rare enough to be read by themselves
COMMON = 50000        # latest captures holding a word, when looking beyond the other clues
BETTER = .15          # how much more of the words they must hold than those fitting every clue

WEEKDAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def fold(text: str) -> str:
    """Lowercase without accents, keeping one character per character of the original."""
    out = []
    for char in text.replace("’", "'"):
        base = unicodedata.normalize("NFKD", char)[0].lower()
        out.append(base if len(base) == 1 else char)
    return "".join(out)


# ── Vocabulary ────────────────────────────────────────────

BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "librewolf", "zen",
            "browser", "google chrome", "microsoft edge", "mozilla firefox", "safari")


@dataclass(frozen=True)
class App:
    label: str
    names: tuple                 # How a person writes it, folded.
    processes: tuple = ()        # Lowercase application names stored with captures.
    urls: tuple = ()             # LIKE patterns, for services used in a browser.
    titles: tuple = ()
    sources: tuple = ()


APPS = (
    App("YouTube", ("youtube", "you tube"), urls=("%youtube.com%", "%youtu.be/%"),
        titles=("%- YouTube%", "YouTube%"), sources=("youtube",)),
    App("VS Code", ("visual studio code", "vs code", "vscode"),
        ("code", "code - insiders", "vscode", "vs code", "visual studio code")),
    App("Visual Studio", ("visual studio",), ("devenv", "visual studio")),
    App("Cursor", ("cursor",), ("cursor",)),
    App("PyCharm", ("pycharm",), ("pycharm", "pycharm64")),
    App("IntelliJ", ("intellij",), ("idea64", "intellij", "intellij idea")),
    App("Figma", ("figma",), ("figma",), ("%figma.com%",), ("%Figma%",)),
    App("Photoshop", ("photoshop",), ("photoshop",)),
    App("After Effects", ("after effects",), ("afterfx", "after effects")),
    App("Blender", ("blender",), ("blender",)),
    App("Notion", ("notion",), ("notion",), ("%notion.so%", "%notion.site%"), ("%Notion%",)),
    App("Obsidian", ("obsidian",), ("obsidian",)),
    App("Word", ("microsoft word", "word"), ("winword", "word", "microsoft word")),
    App("Excel", ("excel",), ("excel", "microsoft excel")),
    App("PowerPoint", ("powerpoint", "power point"), ("powerpnt", "powerpoint", "microsoft powerpoint")),
    App("Outlook", ("outlook",), ("outlook", "olk"), ("%outlook.live.com%", "%outlook.office%"), ("%Outlook%",)),
    App("Gmail", ("gmail",), (), ("%mail.google.com%",), ("%Gmail%",)),
    App("Slack", ("slack",), ("slack",), ("%app.slack.com%",), ("%Slack%",), ("slack",)),
    App("Discord", ("discord",), ("discord",), ("%discord.com%",), ("%Discord%",)),
    App("WhatsApp", ("whatsapp",), ("whatsapp",), ("%web.whatsapp.com%",), ("%WhatsApp%",)),
    App("Telegram", ("telegram",), ("telegram",), ("%web.telegram.org%",)),
    App("Teams", ("microsoft teams", "teams"), ("teams", "ms-teams", "msteams"), ("%teams.microsoft.com%",)),
    App("Zoom", ("zoom",), ("zoom",), ("%zoom.us/%",)),
    App("Google Meet", ("google meet",), (), ("%meet.google.com%",), ("Meet %",)),
    App("Spotify", ("spotify",), ("spotify",), ("%open.spotify.com%",), ("%Spotify%",)),
    App("VLC", ("vlc",), ("vlc",)),
    App("Terminal", ("windows terminal", "powershell", "terminal"),
        ("windowsterminal", "wt", "powershell", "pwsh", "cmd", "terminal")),
    App("Docker", ("docker",), ("docker desktop", "docker"), ("%hub.docker.com%",)),
    App("Chrome", ("google chrome", "chrome"), ("chrome", "google chrome")),
    App("Edge", ("microsoft edge", "edge"), ("msedge", "microsoft edge")),
    App("Firefox", ("firefox",), ("firefox", "mozilla firefox")),
    App("Brave", ("brave",), ("brave",)),
    App("GitHub", ("github",), ("githubdesktop",), ("%github.com%",), ("%GitHub%",)),
    App("GitLab", ("gitlab",), (), ("%gitlab.%",), ("%GitLab%",)),
    App("Stack Overflow", ("stack overflow", "stackoverflow"), (), ("%stackoverflow.com%",), ("%Stack Overflow%",)),
    App("Reddit", ("reddit",), (), ("%reddit.com%",), ("%reddit%",)),
    App("Wikipedia", ("wikipedia",), (), ("%wikipedia.org%",), ("%Wikip_dia%",)),
    App("LinkedIn", ("linkedin",), (), ("%linkedin.com%",), ("%LinkedIn%",)),
    App("X", ("twitter", "tweet"), (), ("%://x.com/%", "%twitter.com%"), ("%/ X%",)),
    App("ChatGPT", ("chatgpt",), ("chatgpt",), ("%chatgpt.com%", "%chat.openai.com%"), ("%ChatGPT%",)),
    App("Claude", ("claude",), ("claude",), ("%claude.ai%",), ("%- Claude%",)),
)
PROCESS_LABELS = {process: app.label for app in APPS for process in app.processes}
PROCESS_LABELS.update({"browser": "the browser", "explorer": "File Explorer"})


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    phrase: str
    pattern: str
    processes: tuple = ()
    urls: tuple = ()
    titles: tuple = ()
    sources: tuple = ()


KINDS = (
    Kind("video", "Video", "a video", r"videos?|films?|movies?|clips?",
         ("vlc", "mpv", "mpc-hc", "mpc-hc64", "potplayermini64"),
         ("%youtube.com/watch%", "%youtube.com/shorts/%", "%youtube.com/live/%", "%youtu.be/%", "%vimeo.com/%",
          "%twitch.tv/%", "%dailymotion.com/video%", "%netflix.com/watch%"),
         ("%_ - YouTube%",), ("youtube",)),
    Kind("site", "Website", "a website", r"sites?(?: web| internet)?|pages?(?: web)?|articles?|onglets?|liens?|"
         r"blogs?|websites?|web ?pages?|tabs?|links?"),
    Kind("email", "Email", "an email", r"e-?mails?|mails?|courriels?", ("outlook", "olk", "thunderbird", "mail"),
         ("%mail.google.com%", "%outlook.live.com%", "%outlook.office%", "%mail.proton.me%"),
         ("%Gmail%",)),
    Kind("meeting", "Meeting", "a meeting", r"reunions?|visios?|appels?|(?:video |phone )?(?:meetings?|calls?)",
         ("zoom", "teams", "ms-teams", "msteams", "webex"),
         ("%meet.google.com%", "%zoom.us/%", "%teams.microsoft.com%"), ("Meet %",)),
    Kind("conversation", "Conversation", "a conversation", r"conversations?|discussions?|messages?|chats?",
         ("slack", "discord", "whatsapp", "telegram", "teams", "ms-teams", "signal"),
         ("%app.slack.com%", "%web.whatsapp.com%", "%discord.com/channels%", "%web.telegram.org%"), (), ("slack",)),
    Kind("spreadsheet", "Spreadsheet", "a spreadsheet", r"tableurs?|feuilles? de calcul|spreadsheets?",
         ("excel", "scalc"), ("%docs.google.com/spreadsheets%",), ("%.xlsx%", "%.csv%")),
    Kind("slides", "Presentation", "a presentation", r"diapos?|diaporamas?|slides?|slide ?decks?",
         ("powerpnt", "powerpoint"), ("%docs.google.com/presentation%",), ("%.pptx%",)),
    Kind("design", "Mockup", "a mockup", r"maquettes?|mockups?",
         ("figma", "photoshop", "illustrator", "affinity"), ("%figma.com%",)),
    Kind("code", "Code", "some code", r"(?:bouts?|morceaux?|fichiers?|lignes?) de code|repos?|depots?|scripts?|"
         r"source files?|code(?! (?:promo|postal|pin|barres?|wifi))",
         ("code", "code - insiders", "vscode", "vs code", "visual studio code", "cursor", "devenv", "pycharm", "pycharm64", "idea64",
          "webstorm64", "rider64", "sublime_text", "nvim"), ("%github.com/%", "%gitlab.%")),
    Kind("document", "Document", "a document", r"documents?|docs?|pdfs?|fichiers?|files?|notes?",
         ("winword", "word", "microsoft word", "acrobat", "acrord32", "sumatrapdf", "foxitpdfreader", "onenote",
          "obsidian", "notion", "notepad", "typora", "swriter"),
         ("%docs.google.com/document%", "%.pdf%", "%notion.so%"), ("%.pdf%", "%.docx%"), ("file",)),
)

STOP = set("""
a ai ait an and are as at au aussi autour aux avais avait avec avoir be been but by c ca ce cela ces cet cette ceux
chose consultais consultait consulte consultee d dans de des du durant elle en environ est et etais etait etaient ete
etre eu faisais fait for from had has have her i il ils in is it j je juste l la le les leur lisais lisait lu lue lus
lire m ma me mes moment mon my n ne nos notre nous of on ont ou ouvrais par pas pour qu quand que quel quelle qui
reading read regardais regardait regarde regardee regardees retrouve retrouver retrouve moi s sa se ses son sont sur
t ta te that the then there this to travaillais tu un une utilisais utilisait vers visitais visite visitee voir
voyais vu vue vues vus was watched watching were when where which while with y you
saw seen looking looked what ecrire ecrivais ecrit ecris ouvrir ouvert ouverte ouverts ouvertes opened using used working worked find show cherche cherchais codais bossais trouve trouvais
did do does doing done open see got get writing wrote written edited editing coding coded listening listened visited visiting
browsed browsing closed checked checking about earlier some any our your over
""".split())
CLAUSE_STOP = set("actif active open running tournait lance lancee cote fond "
                  "ecran background side alongside juste fini terminer finir finished".split())
OPEN_WORDS = r"(?:ouverte?s?|actifs?|actives?|open(?:ed)?|running|lancee?|a cote|en fond|en arriere[- ]plan)"
VIEWING = re.compile(r"\b(?:(?:je|on|i)\s+|j')\w+|\b(?:vue?s?|lue?s?|consultee?s?|regardee?s?|visitee?s?|seen|saw|"
                     r"read|watched)\b")
NUMBERS = {"un": 1, "une": 1, "a": 1, "an": 1, "one": 1, "half an": .5, "a couple of": 2, "deux": 2, "two": 2, "trois": 3, "three": 3, "quatre": 4,
           "four": 4, "cinq": 5, "five": 5, "six": 6, "sept": 7, "seven": 7, "huit": 8, "eight": 8, "neuf": 9,
           "nine": 9, "dix": 10, "ten": 10, "quinze": 15, "vingt": 20, "trente": 30, "thirty": 30}
NUMBER = r"(?:\d{1,3}|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + ")"


def _number(text: str) -> float:
    return int(text) if text.isdigit() else NUMBERS[text]


# ── Time expressions ──────────────────────────────────────

DAY_NAMES = {name: i for i, name in enumerate(WEEKDAYS)}
DAY_NAMES.update({name: i for i, name in enumerate(
    ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])})
MONTH_NAMES = {}
for _i, _names in enumerate((
        "janvier january janv jan", "fevrier february fevr fev feb", "mars march mar", "avril april avr apr",
        "mai may", "juin june jun", "juillet july juil jul", "aout august aug", "septembre september sept sep",
        "octobre october oct", "novembre november nov", "decembre december dec"), 1):
    MONTH_NAMES.update({name: _i for name in _names.split()})
_DAY = "|".join(DAY_NAMES)
_MONTH = "|".join(sorted(MONTH_NAMES, key=len, reverse=True))
PERIODS = {"matin": (5, 12), "midi": (11.5, 14), "aprem": (12, 18), "soir": (18, 26), "nuit": (22, 30)}
_PERIOD_WORDS = (("aprem", r"apres[- ]?midi|aprem|afternoon"), ("matin", r"matinee|matin|morning"),
                 ("midi", r"midi|noon|lunchtime"), ("soir", r"soiree|soir|evening"), ("nuit", r"nuit|night"))
_PERIOD = "|".join(pattern for _, pattern in _PERIOD_WORDS)
_THEN = rf"(?:\s+(?:au |en |le |dans la |dans l'|in the )?(?P<period>{_PERIOD})\b)?"
_HOUR = r"(\d{1,2})(?:\s*(?:h(?:eures?)?|:)\s*(\d{2})?|(?::(\d{2}))?\s*([ap]m))(?!\w)"
_AT = re.compile(rf"\b(vers|autour de|a|around|about|at)\s+{_HOUR}")
_BETWEEN = re.compile(rf"\b(?:entre|between)\s+{_HOUR}\s+(?:et|and)\s+{_HOUR}")

_TODAY = re.compile(r"\b(?:aujourd'?\s?hui|today)\b" + _THEN)
_THIS = re.compile(rf"\b(?:(?:ce|cet|cette|this)\s+(?P<period>{_PERIOD})|(?P<tonight>tonight))\b")
_YESTERDAY = re.compile(r"\b(?:(?P<before>avant[- ]hier|the day before yesterday)|(?P<last>last night)|hier|yesterday)\b"
                        + _THEN)
_WEEKDAY = re.compile(rf"(?<!black )(?<!cyber )(?<!good )\b(?:(?:le|last|on|ce|de)\s+)?(?P<day>{_DAY})\b(?!\s+gras)"
                      r"(?:\s+(?:dernier|passe))?" + _THEN)
_AGO = re.compile(rf"\b(?:il y a\s+(?:environ |a peu pres )?(?P<n1>{NUMBER}|quelques)\s+"
                  r"(?P<u1>minutes?|min|heures?|h|jours?|semaines?|mois|ans?)"
                  rf"|(?:about )?(?P<n2>{NUMBER}|a few)\s+(?P<u2>minutes?|hours?|days?|weeks?|months?|years?) ago)\b" + _THEN)
_LAST_DAYS = re.compile(rf"\b(?:ces|les|the)?\s*(?:(?P<n1>{NUMBER})\s+derniers jours|derniers jours|"
                        rf"(?:last|past)\s+(?P<n2>{NUMBER}|few)\s+days)\b")
_WEEK = re.compile(r"\b(?:(?P<this>cette semaine|this week)|la semaine (?:derniere|passee)|last week)\b")
_WEEKEND = re.compile(r"\b(?:(?P<last>(?:le |ce )?week-?\s?end (?:dernier|passe)|last weekend)|"
                      r"(?:ce|le|this|the) week-?\s?end)\b")
_THIS_MONTH = re.compile(r"\b(?:(?P<this>ce mois(?:[- ]ci)?|this month)|le mois (?:dernier|passe)|last month)\b")
_DATE = re.compile(rf"\b(?:(?:le |on )?(?P<d1>\d{{1,2}})(?:er|st|nd|rd|th)?\s+(?P<m1>{_MONTH})\b\.?(?:\s+(?P<y1>20\d\d))?"
                   rf"|(?P<m2>{_MONTH})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y2>20\d\d))?"
                   r"|le (?P<d3>\d{1,2})/(?P<m3>\d{1,2})(?:/(?P<y3>20\d\d))?\b)" + _THEN)
_MONTH_ONLY = re.compile(rf"\b(?:en|in|au mois de|au mois d')\s*(?P<month>{_MONTH})\b(?:\s+(?P<year>20\d\d))?")


@dataclass
class Period:
    start: int
    end: int            # Exclusive.
    label: str


def _midnight(day: date, now: datetime) -> datetime:
    return datetime.combine(day, clock(), tzinfo=now.tzinfo)


def _day_label(day: date, now: datetime) -> str:
    return day_label(day, year=day.year != now.year)


def _period_key(match) -> str | None:
    word = match.groupdict().get("period")
    return next((key for key, pattern in _PERIOD_WORDS if word and re.fullmatch(pattern, word)), None)


def _parse_time(text: str, now: datetime) -> tuple[Period | None, str]:
    """Resolve the first time expression in local wall-clock time and mask it with '|'."""
    today = now.date()
    spans, first, last, period, fuzzy = [], None, None, None, None

    def take(pattern):
        match = pattern.search(text)
        if match:
            spans.append(match.span())
        return match

    def past(month: int, day: int, year: str | None) -> date | None:
        try:
            found = date(int(year) if year else today.year, month, day)
            return found if year or found <= today else date(today.year - 1, month, day)
        except ValueError:
            return None

    if match := take(_YESTERDAY):
        first = today - timedelta(days=2 if match["before"] else 1)
        period = "soir" if match["last"] else _period_key(match)
    elif match := take(_TODAY):
        first, period = today, _period_key(match)
    elif match := take(_THIS):
        first, period = today, "soir" if match["tonight"] else _period_key(match)
        if period == "nuit" and now.hour < 22:
            first -= timedelta(days=1)
    elif match := take(_AGO):
        unit, count = match["u1"] or match["u2"], match["n1"] or match["n2"]
        few = count in ("quelques", "a few")
        count = 4 if few else _number(count)
        size = (MINUTE if unit.startswith("min") else HOUR if unit.startswith("h") else
                DAY if unit[0] in "jd" else 7 * DAY if unit[0] in "sw" else 30 * DAY if unit.startswith("mo") else 365 * DAY)
        if size == DAY and not few:
            first, period = today - timedelta(days=count), _period_key(match)
        elif size >= DAY:
            middle = today - timedelta(days=count * size // DAY)
            slack = 3 if few else max(1, count * size // DAY // 7)
            first, last = middle - timedelta(days=slack), min(today, middle + timedelta(days=slack))
        else:
            middle, slack = now - timedelta(seconds=count * size), max(10 * MINUTE, count * size // 4)
            fuzzy = middle - timedelta(seconds=slack), min(now, middle + timedelta(seconds=slack))
    elif match := take(_LAST_DAYS):
        count = match["n1"] or match["n2"]
        first, last = today - timedelta(days=_number(count) if count and count != "few" else 7), today
    elif match := take(_WEEKEND):
        saturday = today - timedelta(days=(today.weekday() - 5) % 7)
        if match["last"] and today.weekday() >= 5:
            saturday -= timedelta(days=7)
        first, last = saturday, saturday + timedelta(days=1)
    elif match := take(_WEEK):
        monday = today - timedelta(days=today.weekday())
        first, last = (monday, today) if match["this"] else (monday - timedelta(days=7), monday - timedelta(days=1))
    elif match := take(_THIS_MONTH):
        start = today.replace(day=1)
        first, last = (start, today) if match["this"] else ((start - timedelta(days=1)).replace(day=1),
                                                            start - timedelta(days=1))
    elif match := _DATE.search(text):
        month = match["m1"] or match["m2"] or match["m3"]
        first = past(int(month) if month.isdigit() else MONTH_NAMES[month],
                     int(match["d1"] or match["d2"] or match["d3"]), match["y1"] or match["y2"] or match["y3"])
        if first:
            spans.append(match.span())
            period = _period_key(match)
    elif match := take(_WEEKDAY):
        # The most recent past one: said on a Tuesday, "mardi" is last week's.
        first = today - timedelta(days=(today.weekday() - DAY_NAMES[match["day"]] - 1) % 7 + 1)
        period = _period_key(match)
    elif match := take(_MONTH_ONLY):
        first = past(MONTH_NAMES[match["month"]], 1, match["year"])
        last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)

    hours = None
    if not last and not fuzzy:
        def hour(groups) -> float | None:
            value = int(groups[0]) + int(groups[1] or groups[2] or 0) / 60
            if groups[3] == "pm" and value < 12:
                value += 12
            elif groups[3] == "am" and value >= 12:
                value -= 12
            elif not groups[3] and period in ("soir", "aprem") and value < 12:
                value += 12
            return value if value < 24 else None

        match = _BETWEEN.search(text)
        if match:
            start, end = hour(match.groups()[:4]), hour(match.groups()[4:])
            hours = (start, end if end > start else end + 24) if None not in (start, end) else None
        elif match := _AT.search(text):
            middle = hour(match.groups()[1:])
            slack = .5 if match[1] in ("a", "at") else .75
            hours = (middle - slack, middle + slack) if middle is not None else None
        if hours:
            spans.append(match.span())
            if not first:
                first = today
                if _midnight(today, now) + timedelta(hours=hours[0]) > now:
                    first -= timedelta(days=1)

    if fuzzy:
        start, end = fuzzy
    elif first:
        bounds = hours or PERIODS.get(period, (0, 24))
        start = _midnight(first, now) + timedelta(hours=bounds[0])
        end = (_midnight(last + timedelta(days=1), now) if last else
               _midnight(first, now) + timedelta(hours=bounds[1]))
    else:
        return None, text
    if last:
        label = tr("{start} to {end}", start=short_day(first), end=short_day(last))
    else:
        label = _day_label(start.date() if fuzzy else first, now)
        if fuzzy or hours or period:
            label = tr("{day}, {start} to {end}", day=label, start=f"{start:%H:%M}", end=f"{end:%H:%M}")
    for a, b in spans:
        text = text[:a] + "|" * (b - a) + text[b:]
    return Period(int(start.timestamp()), int(end.timestamp()), label), text


# ── Parsing ───────────────────────────────────────────────

@dataclass
class Ref:
    """Something recognizable among captures: an app, a kind of content and/or words."""
    app: App | None = None
    kind: Kind | None = None
    words: list = field(default_factory=list)

    @property
    def label(self) -> str:
        words = _quoted(self.words) if self.words else ""
        kind = tr(self.kind.phrase) if self.kind and not (self.app and self.kind.key == "code") else ""
        app = tr(self.app.label) if self.app else ""
        if kind and app and language() == "en":     # "a YouTube video", not "a video YouTube".
            what = f"{'an' if app[0] in 'AEIO' or app == 'X' else 'a'} {app} {kind.split(' ', 1)[1]}"
        else:
            what = " ".join(filter(None, (kind, app)))
        return tr("{what} with {words}", what=what, words=words) if what and words else what or words


@dataclass
class Intent:
    target: Ref = field(default_factory=Ref)
    relation: str | None = None      # after | before | during
    close: bool = False
    gap: int | None = None           # Seconds, when the person gave a delay.
    anchor: Ref | None = None
    companions: list = field(default_factory=list)
    period: Period | None = None
    viewed: bool = False             # "la vidéo que je regardais": what was used, whatever its words.
    described: str = ""              # The target as written: "a green diagram on a dark thumbnail".

    @property
    def associative(self) -> bool:
        return bool(self.anchor or self.companions or self.period or
                    self.viewed and (self.target.kind or self.target.app))

    def without(self, ignored) -> "Intent":
        if "anchor" in ignored:
            self.anchor = self.relation = self.gap = None
        if "companion" in ignored:
            self.companions = []
        if "time" in ignored:
            self.period = None
        if "target" in ignored:
            self.target = Ref(words=self.target.words)
        if "words" in ignored:
            self.target.words, self.described = [], ""
        return self

    def understood(self) -> list[dict]:
        """What the person can check, and remove when it is wrong."""
        parts = []
        if self.target.kind or self.target.app:
            app = tr(self.target.app.label) if self.target.app else ""
            kind = tr(self.target.kind.label) if self.target.kind and not (app and self.target.kind.key == "code") else ""
            label = f"{app} {kind.lower()}" if app and language() == "en" else f"{kind} {app}"
            parts.append({"type": "target", "label": label.strip()})
        if self.anchor:
            word = tr(self.relation)
            prefix = f"{_duration(self.gap)} " if self.gap else f"{tr('just')} " if self.close and self.relation != "during" else ""
            parts.append({"type": "anchor", "label": f"{prefix}{word} {self.anchor.label}"})
        if self.companions:
            parts.append({"type": "companion", "label": ", ".join(_active(ref) for ref in self.companions)})
        if self.period:
            parts.append({"type": "time", "label": self.period.label})
        if self.target.words:
            parts.append({"type": "words", "label": tr("words: {words}", words=" ".join(self.target.words))})
        return parts


def _quoted(words) -> str:
    return tr("“{text}”", text=words if isinstance(words, str) else " ".join(words))


def _active(ref: Ref) -> str:
    return tr("{what} active" if ref.app and not ref.kind else "during {what}", what=ref.label)


_CONNECTOR = re.compile(
    rf"\b(?:(?:(?P<count>{NUMBER})\s+(?P<unit>minutes?|min|heures?|hours?)\s+)?"
    r"(?:(?P<close>juste|just|right|shortly|soon|tout de suite|immediatement|immediately|directement|aussitot|straight)\s+)?"
    r"(?:(?P<after>apres|after(?!\s+effects))|(?P<before>avant|before))"
    r"|(?P<during>pendant|durant|during|while|au moment ou|en meme temps|alors)"
    r"|(?P<when>quand|lorsque?|when)(?=(?:[\s']+\w+){0,4}?[\s']+(?:etais|etait|etaient|was|were|utilisais|travaillais|"
    r"tournait|regardais|lisais|codais|bossais|using|working|watching)\b)"
    rf"|(?P<with>avec|with)(?=(?:\s+[\w']+){{1,4}}?\s+{OPEN_WORDS}\b))\b")
_DETERMINER = re.compile(r"\s*(?:que |qu'|avoir |d')?(?:je |j'|on |i )?(?:\w+ )?(?:l'|la|le|les|un|une|des|du|mon|ma|mes|"
                         r"ce|cet|cette|the|a|an|my|that)\b")


def says_nothing(word: str, before: str = "", shouted: bool = False) -> bool:
    """A small word of a sentence. "AI" and "IT" written so are names, and "ai" is French only in "j'ai"."""
    folded = fold(word)
    if folded not in STOP or len(word) > 1 and word.isupper() and not shouted:
        return False
    return folded != "ai" or bool(re.search(r"(?:^|\W)\w['’ ]$", before))


def _tokens(text: str, extra=()) -> list[str]:
    words = []
    for match in re.finditer(r"\w+", text):
        word = match.group()
        folded = fold(word)
        if len(word) > 1 and not says_nothing(word, text[:match.start()], text.isupper()) and folded not in extra and word not in words:
            words.append(word)
    return words


def _find_app(folded: str, known_apps=()) -> tuple[App, tuple[int, int]] | None:
    best = None
    for app in APPS:
        for name in app.names:
            match = re.search(rf"\b{re.escape(name)}\b", folded)
            if match and (best is None or (match.start(), -match.end()) < (best[1][0], -best[1][1])):
                best = app, match.span()
    if best:
        return best
    for name in known_apps() if callable(known_apps) else known_apps:
        key = fold(name or "").strip()
        if len(key) > 2 and key not in STOP and key not in ("unknown", "browser"):
            if match := re.search(rf"\b{re.escape(key)}\b", folded):
                return App(name[:1].upper() + name[1:], (key,), (name.lower(),)), match.span()
    return None


def _find_kind(folded: str) -> tuple[Kind, tuple[int, int]] | None:
    found = [(match.start(), -match.end(), kind) for kind in KINDS
             if (match := re.search(rf"\b(?:{kind.pattern})\b", folded))]
    if not found:
        return None
    start, end, kind = min(found, key=lambda item: item[:2])
    return kind, (start, -end)


def _resolve(original: str, folded: str, known_apps=(), extra=CLAUSE_STOP) -> Ref:
    ref = Ref()
    for finder in (lambda text: _find_app(text, known_apps), _find_kind):
        if found := finder(folded):
            thing, (a, b) = found
            if isinstance(thing, App):
                ref.app = thing
            else:
                ref.kind = thing
            blank = " " * (b - a)
            original, folded = original[:a] + blank + original[b:], folded[:a] + blank + folded[b:]
    ref.words = _tokens(original, extra)
    return ref


def parse(query: str, now: datetime | None = None, known_apps=()) -> Intent:
    """Deterministic reading of a sentence. `now` is local time; naive means this computer's zone."""
    now = now or datetime.now()
    query = unicodedata.normalize("NFC", query).replace("’", "'")
    folded = fold(query)
    intent = Intent()
    intent.period, text = _parse_time(folded, now)
    governed = [False] * len(text)

    matches = list(_CONNECTOR.finditer(text))
    leading = text[:matches[0].start()] if matches else text
    strong = bool(_find_kind(leading) or VIEWING.search(text) or intent.period)
    clauses = []
    for index, match in enumerate(matches):
        limit = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        stop = re.search(r"[|,;.?!]", text[match.end():limit])
        end = match.end() + stop.start() if stop else limit
        ref = _resolve(query[match.end():end], text[match.end():end], known_apps)
        precise = strong or match["close"] or match["count"]
        if ref.app or ref.kind:
            valid = precise or not leading.strip(" |")
        else:
            valid = ref.words and len(ref.words) <= 6 and precise and _DETERMINER.match(text[match.end():end])
        if valid:
            clauses.append((match, end, ref))

    for match, end, ref in clauses:
        if (match["after"] or match["before"]) and not intent.anchor:
            intent.relation = "after" if match["after"] else "before"
            intent.close, intent.anchor = bool(match["close"]), ref
            if match["count"]:
                unit = MINUTE if match["unit"].startswith("min") else HOUR
                intent.gap = int(_number(match["count"]) * unit)
        elif match["after"] or match["before"]:
            continue
        else:
            intent.companions.append(ref)
        governed[match.start():end] = [True] * (end - match.start())
    if not intent.anchor:
        # "pendant une réunion" is itself the anchor; an app on its own stays a neighbour.
        anchor = next((ref for ref in intent.companions if ref.kind or not ref.app), None)
        if anchor:
            intent.companions.remove(anchor)
            intent.relation, intent.anchor = "during", anchor

    rest = "".join("|" if hidden else char for char, hidden in zip(text, governed))
    original = "".join("|" if mark == "|" else char for char, mark in zip(query, rest))
    # "…, VS Code ouvert" without any connector.
    for app in APPS:
        for name in app.names:
            match = re.search(rf"\b{re.escape(name)}\s+(?:etait |was )?{OPEN_WORDS}\b", rest)
            if match:
                intent.companions.append(Ref(app=app))
                a, b = match.span()
                rest, original = rest[:a] + "|" * (b - a) + rest[b:], original[:a] + "|" * (b - a) + original[b:]
    intent.target = _resolve(original, rest, extra=())
    intent.described = " ".join(original.replace("|", " ").split()).strip(" ,;.?!")
    intent.viewed = bool(VIEWING.search(rest))
    return intent


# ── Matching ──────────────────────────────────────────────

_APP_NAME, _TITLE = "coalesce(c.app_name,'') COLLATE NOCASE", "coalesce(c.window_title,'')"
_URL, _SOURCE = "coalesce(c.url,'')", "coalesce(nullif(c.source,''),'screen')"


def _in(column, values):
    return f"{column} IN ({','.join('?' for _ in values)})", list(values)


def _any(parts):
    parts = [part for part in parts if part]
    return "(" + " OR ".join(sql for sql, _ in parts) + ")", [value for _, values in parts for value in values]


def _all(parts):
    parts = [part for part in parts if part]
    return "(" + " AND ".join(sql for sql, _ in parts) + ")", [value for _, values in parts for value in values]


def _not(part):
    return f"NOT {part[0]}", part[1]


def _web():
    return _any([_in(_APP_NAME, BROWSERS), _in(_SOURCE, ("browser", "youtube"))])


def _pattern_sql(item):
    pages = [(f"{column} LIKE ?", [pattern]) for column, patterns in ((_URL, item.urls), (_TITLE, item.titles))
             for pattern in patterns]
    return _any([_in(_APP_NAME, item.processes) if item.processes else None,
                 _in(_SOURCE, item.sources) if item.sources else None,
                 _all([_web(), _any(pages)]) if pages else None])


def _kind_sql(kind: Kind):
    if kind.key == "site":
        return _all([_web(), _not(_pattern_sql(KINDS[0]))])
    return _pattern_sql(kind)


def _fts(words, joiner=" "):
    return joiner.join(f'"{word}"*' if len(word) > 3 else f'"{word}"' for word in words)


def _ref_sql(ref: Ref, words=True):
    kind = ref.kind and (ref.kind.key == "video" or not ref.app or ref.app.label in ("Chrome", "Edge", "Firefox", "Brave"))
    return _all([_pattern_sql(ref.app) if ref.app else None,
                 _kind_sql(ref.kind) if kind else None,
                 ("c.id IN (SELECT rowid FROM captures_fts WHERE captures_fts MATCH ?)", [_fts(ref.words)])
                 if words and ref.words else None])


# A card displayed in a feed was not watched: it is no landmark for what came after it.
_WATCHED = ("NOT (c.source='browser' AND json_valid(c.source_metadata) AND "
            "coalesce(json_extract(c.source_metadata,'$.exposure'),'') IN ('recommendation','post'))", [])


def _looks(description, ids) -> dict[int, float]:
    """What the pictures of these captures say of the description; nothing without the visual model."""
    try:
        import visual_search
        return visual_search.looks(description, ids)
    except Exception as exc:
        log.warning("Pictures could not be compared: %s", type(exc).__name__)
        return {}


def _otherwise(words, holders, fitting, landmarks, known, start_ts, end_ts) -> tuple[list[tuple[dict, list]], float]:
    """Pages holding clearly more of the words than those that fit every clue: the date, the site or
    what happened around may be what is remembered wrongly. (row, words held), best first,
    and the part held by the best of those that do fit."""
    everywhere = np.setdiff1d(np.concatenate(holders), landmarks)
    if not everywhere.size:
        return [], 0.0
    weights = [math.log(1 + len(everywhere) / (1 + len(here))) + .1 for here in holders]
    held = np.array([np.isin(everywhere, here) for here in holders])
    part = np.array(weights) @ held / sum(weights)
    best = max(part[np.isin(everywhere, fitting)], default=0.0)
    better = np.flatnonzero(part > best + BETTER)
    better = better[np.lexsort((-everywhere[better], -part[better]))]
    kept = []
    for begin in range(0, len(better), 200):
        rows = _load(everywhere[better[begin:begin + 200]].tolist())
        for i in better[begin:begin + 200]:
            row = rows.get(int(everywhere[i]))
            if not row or start_ts and row["timestamp"] < start_ts or end_ts and row["timestamp"] > end_ts:
                continue
            page = _page(row)
            if page not in known:
                known.add(page)
                kept.append((row, [word for word, here in zip(words, held[:, i]) if here]))
                if len(kept) == OTHERWISE:
                    return kept, best
    return kept, best


def _page(row):
    return item_key(row) or fold(_clean_title(row["window_title"])) or row["url"] or row["id"]


def _spans(times, before, after):
    """The periods around these moments, merged; None when they are too many to read one by one."""
    spans = []
    for moment in times.tolist():
        if spans and moment - before <= spans[-1][1]:
            spans[-1][1] = moment + after
        else:
            spans.append([moment - before, moment + after])
            if len(spans) > SPANS:
                return None
    return spans


def _around(c, condition, spans, start=None, end=None, allowed=None):
    """The same as _moments, reading only these periods."""
    if spans is None:
        return _moments(c, condition, start, end, allowed)
    parts = [_moments(c, condition, max(a, start or a), min(b + 1, end or b + 1), allowed) for a, b in spans]
    return tuple(np.concatenate([part[side] for part in parts]) if parts else np.empty(0, dtype=np.int64) for side in (0, 1))


def _holding(c, expression, first=0, last=2 ** 62, most=-1):
    rows = c.execute("SELECT rowid FROM captures_fts WHERE captures_fts MATCH ? AND rowid BETWEEN ? AND ? "
                     "ORDER BY rowid DESC LIMIT ?", (expression, first, last, most))
    rows.row_factory = None
    return np.array(rows.fetchall(), dtype=np.int64).reshape(-1)


def _landmarks(c, ref, start, end, allowed, displayed=("1", [])):
    """Moments of an anchor. Few captures hold rare words: they are read by themselves."""
    condition = _all([_ref_sql(ref, words=False), displayed]) if ref.app or ref.kind else displayed
    here = _holding(c, _fts(ref.words), most=RARE + 1) if ref.words else None
    if here is None or len(here) > RARE:
        return _moments(c, _all([_ref_sql(ref), displayed]), start, end, allowed)
    if allowed is not None:
        here = here[np.isin(here, allowed)]
    taken = []
    for begin in range(0, len(here), 900):
        part = here[begin:begin + 900].tolist()
        taken += [tuple(row) for row in c.execute(
            f"SELECT c.timestamp,c.id FROM captures c WHERE +c.is_private=0 AND c.id IN ({','.join('?' * len(part))}) "
            f"AND {condition[0]}", part + condition[1])]
    pairs = np.array(sorted(row for row in taken if (start is None or row[0] >= start) and (end is None or row[0] < end)),
                     dtype=np.int64).reshape(-1, 2)
    return pairs[:, 0], pairs[:, 1]


def _moments(c, condition, start=None, end=None, allowed=None):
    """Timestamps and ids of non-private captures, oldest first. Served by idx_cap_context alone."""
    sql, params = "SELECT c.timestamp,c.id FROM captures c WHERE c.is_private=0", []
    if start is not None:
        sql, params = sql + " AND c.timestamp>=?", params + [start]
    if end is not None:
        sql, params = sql + " AND c.timestamp<?", params + [end]
    if condition:
        sql, params = f"{sql} AND {condition[0]}", params + condition[1]
    rows = c.execute(sql + " ORDER BY c.timestamp", params)
    rows.row_factory = None
    pairs = np.array(rows.fetchall(), dtype=np.int64).reshape(-1, 2)
    if allowed is not None:
        pairs = pairs[np.isin(pairs[:, 1], allowed)]
    return pairs[:, 0], pairs[:, 1]


def _nearest(times, moments):
    """For each moment, the index of the closest time on either side and its distance."""
    if not len(times):
        return np.full(len(moments), -1), np.full(len(moments), np.inf)
    right = np.clip(np.searchsorted(times, moments), 0, len(times) - 1)
    left = np.maximum(right - 1, 0)
    index = np.where(np.abs(times[left] - moments) <= np.abs(times[right] - moments), left, right)
    return index, np.abs(times[index] - moments).astype(float)


def _link(times, moments, relation, reach):
    """For each moment, the anchor it follows, precedes or overlaps, and the delay (inf when none)."""
    if relation == "during":
        index, gap = _nearest(times, moments)
        after = np.searchsorted(times, moments, side="right")
        within = (after > 0) & (after < len(times))
        upper, lower = np.clip(after, 0, len(times) - 1), np.maximum(after - 1, 0)
        within &= times[upper] - times[lower] <= 20 * MINUTE
        return index, np.where(within | (gap <= 5 * MINUTE), gap, np.inf)
    index = (np.searchsorted(times, moments, side="right") - 1 if relation == "after"
             else np.searchsorted(times, moments))
    known = (index >= 0) & (index < len(times))
    index = np.clip(index, 0, len(times) - 1)
    gap = np.abs(times[index] - moments).astype(float)
    return index, np.where(known & (gap <= reach), gap, np.inf)


# ── Explanations ──────────────────────────────────────────

_TITLE_SUFFIX = re.compile(r"\s+[-–—]\s+(?:Google Chrome|(?:[^-–—]+[-–—] )?Microsoft\u200b? Edge|Mozilla Firefox|Brave|"
                           r"Opera|Vivaldi|Visual Studio Code|YouTube|Word|Excel|PowerPoint|Figma|Slack)$")


def _clean_title(title: str) -> str:
    title = re.sub(r"^\(\d+\)\s+", "", (title or "").strip())
    while (shorter := _TITLE_SUFFIX.sub("", title)) != title:
        title = shorter
    return title


def _place(row) -> str:
    url, app = row["url"] or "", (row["app_name"] or "").lower()
    if row["source"] == "youtube" or "youtube.com/" in url or (row["window_title"] or "").endswith("- YouTube") or \
            "- YouTube -" in (row["window_title"] or ""):
        return tr("on {site}", site="YouTube")
    if app in BROWSERS or row["source"] == "browser":
        host = urlsplit(url if "://" in url else f"https://{url}").hostname if url else None
        if host:
            return tr("on {site}", site=host.removeprefix("www."))
    label = tr(PROCESS_LABELS[app]) if app in PROCESS_LABELS else row["app_name"] or ""
    return tr("in {app}", app=label) if label else ""


def _describe(row) -> str:
    title = _clean_title(row["window_title"])
    title = _quoted(title[:70].rstrip() + ("…" if len(title) > 70 else "")) if title else ""
    return f"{title} {_place(row)}".strip()


def _duration(seconds: int) -> str:
    minutes = max(1, round(seconds / MINUTE))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h" + (f" {minutes % 60:02d}" if minutes % 60 else "")


def _clock(ts: int, now: datetime) -> datetime:
    return datetime.fromtimestamp(ts, now.tzinfo)


# ── Search ────────────────────────────────────────────────

def _known_apps(allowed=None) -> list[str]:
    with db.reading() as c:
        if allowed is None:
            # One step per application in its index, not one per capture.
            return [row[0] for row in c.execute(
                "WITH RECURSIVE apps(name) AS (SELECT min(app_name) FROM captures UNION ALL "
                "SELECT (SELECT min(app_name) FROM captures WHERE app_name>name) FROM apps WHERE name IS NOT NULL) "
                "SELECT name FROM apps WHERE name IS NOT NULL AND EXISTS "
                "(SELECT 1 FROM captures WHERE app_name=name AND +is_private=0)")]
        ids = set(allowed.tolist())
        return list({row[1]: None for row in c.execute("SELECT id,app_name FROM captures WHERE is_private=0") if row[0] in ids})


def split_period(query: str, now: datetime | None = None) -> tuple[str, int | None, int | None]:
    """(description without its date, first second, last second) for a search that has no words to match."""
    query = unicodedata.normalize("NFC", query)
    period, masked = _parse_time(fold(query), now or datetime.now())
    rest = " ".join("".join(" " if mark == "|" else char for char, mark in zip(query, masked)).split())
    return (rest or query, period.start, period.end - 1) if period else (query, None, None)


def search(query: str, now: datetime | None = None, limit: int = 30, start_ts: int | None = None,
           end_ts: int | None = None, ignore=(), allowed: np.ndarray | None = None) -> dict:
    """With `allowed`, the other captures are as if they did not exist, even to explain a result."""
    now = now or datetime.now()
    intent = parse(query, now, lambda: _known_apps(allowed)).without(set(ignore))
    answer = {"associative": intent.associative, "understood": intent.understood() if intent.associative else [],
              "words": intent.target.words, "close_words": [], "results": [], "message": ""}
    if not intent.associative:
        answer["message"] = tr("No context clue recognized: searching by words.")
        return answer

    start, end = start_ts, end_ts + 1 if end_ts else None
    if intent.period:
        start = max(start or 0, intent.period.start)
        end = min(end or intent.period.end, intent.period.end)
    reach = max(3 * intent.gap, 15 * MINUTE) if intent.gap else (45 * MINUTE if intent.close else 4 * HOUR)
    scale = max(3 * MINUTE, intent.gap // 3) if intent.gap else (6 * MINUTE if intent.close else 30 * MINUTE)
    around = (start - reach if start else None, end + reach if end else None)
    notes = []

    with db.reading() as c:
        anchor_times = anchor_ids = np.empty(0, dtype=np.int64)
        if intent.anchor:
            anchor_times, anchor_ids = _landmarks(c, intent.anchor, *around, allowed, _WATCHED)
            if not len(anchor_ids):
                anchor_times, anchor_ids = _landmarks(c, intent.anchor, *around, allowed)
            if not len(anchor_ids) and intent.anchor.words and (intent.anchor.app or intent.anchor.kind):
                anchor_times, anchor_ids = _moments(c, _ref_sql(intent.anchor, words=False), *around, allowed)
                if len(anchor_ids):
                    notes.append(tr("No clue with {words}: this word is ignored.", words=_quoted(intent.anchor.words)))
            if not len(anchor_ids):
                answer["message"] = tr("No recorded moment for this clue: {what}.", what=intent.anchor.label)
                return answer
            before, after = {"after": (0, reach), "before": (reach, 0)}.get(intent.relation, (20 * MINUTE, 20 * MINUTE))
            spans = _spans(anchor_times, before, after)
        else:
            spans = None
        near_spans = spans and [[a - COMPANION_REACH, b + COMPANION_REACH] for a, b in spans]
        companion_times = [np.unique(_around(c, _ref_sql(ref), near_spans, *around, allowed)[0]) for ref in intent.companions]

        targets = []
        if intent.target.kind and not intent.target.app:
            targets.append(_kind_sql(intent.target.kind))
        elif intent.target.app:
            # The name may be the app itself or the subject of a page.
            named = _fts(re.findall(r"\w+", intent.target.app.names[0]))
            targets.append(_any([_ref_sql(Ref(app=intent.target.app, kind=intent.target.kind)),
                                 ("c.id IN (SELECT rowid FROM captures_fts WHERE captures_fts MATCH ?)", [named])]))
        else:
            # What is being looked for is never the app that was merely active.
            targets += [_not(_ref_sql(ref)) for ref in intent.companions]
        times, ids = _around(c, _all(targets) if targets else None, spans, start, end, allowed)
        bounds = (int(ids.min()), int(ids.max())) if len(ids) else (0, 0)

        words, found, titled, holders = intent.target.words, [], [], []
        visible = None if allowed is None else set(allowed.tolist())

        for word in words:
            here = np.union1d(_holding(c, _fts([word]), *bounds), 
                              _holding(c, _fts([word]), most=COMMON if allowed is None else -1))
            if allowed is not None:
                here = here[np.isin(here, allowed)]
            if not here.size:   # never seen: a mistake, or only a piece of the word
                close = half_words.alternatives(c, db.conn, db.path, [word], visible)[0]
                here = np.array(list(half_words.places(c, close, visible)), dtype=np.int64)
                answer["close_words"] += close
            holders.append(here)
            found.append(np.isin(ids, here))
            titled.append(np.isin(ids, _holding(c, f"{{window_title}} : {_fts([word])}", *bounds)))

    keep = ~np.isin(ids, anchor_ids)
    score = .05 * np.exp(-np.maximum(0, now.timestamp() - times) / (30 * DAY))
    link = gap = None
    if intent.anchor:
        link, gap = _link(anchor_times, times, intent.relation, reach)
        keep &= np.isfinite(gap)
        score += np.exp(-np.abs(gap - (intent.gap or 0)) / scale)
    near = []
    for active in companion_times:
        index, distance = _nearest(active, times)
        close = distance <= COMPANION_REACH
        near.append(np.where(close, index, -1))
        score += np.where(close, .5 * np.exp(-distance / (5 * MINUTE)), 0)
    if near and keep.any():
        complete = keep & np.all([index >= 0 for index in near], axis=0)
        if complete.any():
            keep = complete
        else:
            missing = [ref.label for ref, index in zip(intent.companions, near) if not (index[keep] >= 0).any()]
            notes.append(tr("{what}: never seen active around these moments.",
                            what=tr(" and ").join(missing) or tr("The requested context")))
            if not intent.anchor:
                keep &= np.any([index >= 0 for index in near], axis=0)
    looks, likeness = {}, np.zeros(len(ids))
    if words and keep.any():
        # A rare word says more than one found everywhere.
        weights = [math.log(1 + len(ids) / (1 + hits.sum())) + .1 for hits in found]
        matched = sum(weight * hits for weight, hits in zip(weights, found)) / sum(weights)
        named = sum(weight * hits for weight, hits in zip(weights, titled)) / sum(weights)
        score += np.where(matched > 0, .6 + .6 * matched + .2 * named, 0)   # a title says what the page is about
        if not (keep & (matched > .99)).any():
            # No page says all of it: "a green diagram" may describe a picture instead.
            looks = _looks(intent.described, ids[keep])
            if looks:
                clearest = max(looks.values())
                likeness = np.array([looks.get(int(key), 0) / clearest for key in ids])
                score += likeness
        if (keep & (matched + likeness > 0)).any() or not intent.anchor:
            keep &= matched + likeness > 0
        else:
            notes.append(tr("None of these moments contains {words}.", words=_quoted(words)))

    chosen = np.flatnonzero(keep)
    chosen = chosen[np.lexsort((-times[chosen], -score[chosen]))]
    pages, rows = set(), {}
    for place, i in enumerate(chosen):
        if place % 200 == 0:   # one page may fill many places: read on until there are enough
            batch = chosen[place:place + 200]
            rows = _load({int(ids[k]) for k in batch} | ({int(anchor_ids[link[k]]) for k in batch} if link is not None else set()))
        row = rows.get(int(ids[i]))
        if not row:
            continue
        page = _page(row)
        if page in pages:
            continue
        pages.add(page)
        reasons, anchor = [], rows.get(int(anchor_ids[link[i]])) if link is not None else None
        if anchor:
            delay = tr("Less than a minute") if gap[i] < MINUTE else _duration(gap[i])
            reasons.append(tr("during {what}", what=_describe(anchor)) if intent.relation == "during" else
                           tr("{delay} after {what}" if intent.relation == "after" else "{delay} before {what}",
                              delay=delay, what=_describe(anchor)))
        elif intent.period:
            moment = _clock(row["timestamp"], now)
            reasons.append(tr("{day} at {time}", day=_day_label(moment.date(), now), time=f"{moment:%H:%M}"))
        for ref, active, index in zip(intent.companions, companion_times, near):
            if index[i] >= 0:
                reasons.append(tr("{what} active at {time}", what=ref.label,
                                  time=f"{_clock(int(active[index[i]]), now):%H:%M}"))
        if hits := [word for word, present in zip(words, found) if present[i]]:
            reasons.append(tr("contains {words}", words=_quoted(hits)))
        if likeness[i] > 0:
            reasons.append(tr("looks like {words}", words=_quoted(intent.described)))
        reason = ", ".join(reasons)
        answer["results"].append({**row, "score": round(float(score[i]), 4), "reason": reason[:1].upper() + reason[1:],
                                  "anchor_id": anchor["id"] if anchor else None, "_look": looks.get(row["id"], 0.0)})
        if len(answer["results"]) >= limit:
            break
    if words and answer["results"]:
        others, held = _otherwise(words, holders, ids[keep], anchor_ids, pages, start_ts, end_ts)
        # After the two best, so that a wrong clue hides nothing and a right one still counts first;
        # before them when they hold too little of the question to be what is looked for.
        place = min(2, len(answer["results"])) if held >= TELLING or looks else 0
        below = answer["results"][max(0, place - 1)]["score"]
        for number, (row, hits) in enumerate(others):
            moment = _clock(row["timestamp"], now)
            reason = ", ".join((tr("{day} at {time}", day=_day_label(moment.date(), now), time=f"{moment:%H:%M}"),
                                tr("contains {words}", words=_quoted(hits)), tr("does not fit every clue")))
            answer["results"].insert(place + number, {
                **row, "score": below, "reason": reason[:1].upper() + reason[1:], "anchor_id": None, "_look": 0.0})
        del answer["results"][limit:]
    texts = _load([row["id"] for row in answer["results"]], "ocr_text")
    answer["results"] = [{**row, "ocr_text": texts[row["id"]]["ocr_text"] or ""}
                         for row in answer["results"] if row["id"] in texts]
    if not answer["results"]:
        notes.append(tr("No recorded moment matches this context."))
    answer["message"] = " ".join(notes)
    return answer


def _load(ids, columns="timestamp,app_name,window_title,url,image_path,thumbnail_path,tags,source") -> dict[int, dict]:
    if not ids:
        return {}
    with db.reading() as c:
        return {row["id"]: dict(row) for row in c.execute(
            f"SELECT id,{columns} FROM captures WHERE id IN ({','.join('?' for _ in ids)}) AND +is_private=0", list(ids))}


# ── Already seen ──────────────────────────────────────────

# Same rules as browser-extension/capture-policy.js, applied again on this side.
_SECRET_PARAM = re.compile(r"token|secret|password|passwd|signature|session|api[_-]?key|"
                           r"^(?:key|sig|auth|code|state|sid|otp)$", re.I)
_TRACKING_PARAM = re.compile(r"^(?:utm_.+|gclid|fbclid|msclkid|mc_eid|igshid|_gl|_ga|_gcl_.+|gad_.+|gbraid|wbraid|srsltid)$", re.I)


def clean_url(value: str) -> tuple[str, bool]:
    """Returns (address, is_youtube_video). Raises ValueError unless it is one web address."""
    if not value or re.search(r"[\s\x00-\x1f]", value):
        raise ValueError("One web address is required")
    url = urlsplit(value)
    host = (url.hostname or "").lower()
    if url.scheme not in ("http", "https") or not host:
        raise ValueError("One web address is required")
    params = [part for part in url.query.split("&") if part]
    if video := youtube_id(url):
        return f"https://www.youtube.com/watch?v={video}", True
    if re.fullmatch(r"(?:www\.)?google\.[a-z.]{2,6}", host) and url.path == "/search":
        # What was searched, and among what; the rest changes at each visit.
        params = [part for part in params if part.split("=")[0] in ("q", "tbm", "udm", "start")]
    kept = [part for part in params
            if not any(rule.search(unquote(part.split("=")[0])) for rule in (_SECRET_PARAM, _TRACKING_PARAM))]
    port = f":{url.port}" if url.port else ""
    return f"{url.scheme}://{host}{port}{url.path or '/'}" + (f"?{'&'.join(kept)}" if kept else ""), False


def site_name(app_name: str, url: str | None) -> str:
    """The site shown by a browser, as people call it: "" for anything else."""
    if (app_name or "").lower().removesuffix(".exe") not in BROWSERS or not url:
        return ""
    try:
        host = (urlsplit(url if "://" in url else f"https://{url}").hostname or "").removeprefix("www.")
    except ValueError:
        return ""
    address = f"https://{host}/"
    for app in APPS:
        if any(fnmatchcase(address, pattern.replace("%", "*")) for pattern in app.urls):
            return app.label
    return "Google" if re.fullmatch(r"google\.[a-z.]{2,6}", host) else host


def seen(value: str, now: int | None = None) -> dict:
    """Dates, count, project and video position for one exact page, leaving out the current visit."""
    address, video = clean_url(value)
    now = int(datetime.now().timestamp()) if now is None else now
    # Screen captures keep the address bar text, often without its scheme.
    bare = address.split("://", 1)[1]
    short = bare.removeprefix("www.")  # Chrome shows neither the scheme nor "www."
    exact = list(dict.fromkeys([address, bare, short, f"https://{short}", f"http://{short}"]))
    condition, params = _in("c.url", exact)
    if video:
        # Saved as "…&t=754s". A range, unlike LIKE, uses the index and has no wildcard.
        condition, params = f"({condition} OR (c.url>=? AND c.url<?))", params + [f"{address}&t=", f"{address}&t>"]
    params.append(now - CURRENT_VISIT)
    # A link visible in a feed is evidence of an impression, not a visit.
    where = (f"FROM captures c WHERE {condition} AND c.timestamp<=? AND c.is_private=0 "
             "AND CASE WHEN json_valid(c.source_metadata) THEN "
             "coalesce(json_extract(c.source_metadata,'$.exposure'),'') NOT IN ('recommendation','post') ELSE 1 END")
    with db.reading() as c:
        first, last, count = c.execute(f"SELECT MIN(c.timestamp),MAX(c.timestamp),COUNT(*) {where}", params).fetchone()
        if not count:
            return {"seen": False}
        project = c.execute("SELECT p.name FROM project_captures pc JOIN projects p ON p.id=pc.project_id "
                            f"WHERE pc.capture_id IN (SELECT c.id {where}) ORDER BY pc.added_at DESC,p.id DESC LIMIT 1",
                            params).fetchone()
        position = None
        if video:
            latest = c.execute(f"SELECT c.url,c.source_metadata {where} ORDER BY c.timestamp DESC,c.id DESC LIMIT 1",
                               params).fetchone()
            try:
                position = json.loads(latest["source_metadata"] or "{}").get("video_position")
            except (ValueError, AttributeError):
                pass
            if not isinstance(position, (int, float)):
                match = re.search(r"&t=(\d+)s?$", latest["url"])
                position = int(match[1]) if match else None
    return {"seen": True, "first_ts": first, "last_ts": last, "count": count,
            "project": project["name"] if project else None,
            "video_position": int(position) if position else None}
