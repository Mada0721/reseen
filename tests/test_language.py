"""English is the source, French is complete, and both are understood whatever the language."""
import ast
import os
import re
import string
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from test_recall import NOW, WithMemory, at     # Sets a temporary RESEEN_DATA before any import.

import capsules
import config as config_module
import i18n
import network_meter
import privacy
import recall
import redaction
import resume
import sessions
from api.main import app
from api.routes import timeline, visual
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SAME = {"IBAN", "secret", "Conversation", "Code", "Document", "service", "interface"}      # Written alike.
TAGS = {"code", "web", "design", "document", "meeting", "email", "chat", "terminal", "video", "image", "calendar",
        "database", "ai", "git", "finance", "social", "reading", "link", "commerce", "date", "file", "config"}
# Keys chosen at run time, by the place that holds them.
CHOSEN = (TAGS | {"after", "before", "during"} | set(redaction.KINDS.values()) | set(visual.MESSAGES.values())
          | {capsules.NOTICE} | set(network_meter.LIMITS)
          | {feature for _, feature in network_meter._FEATURES}
          | {network_meter.SERVICE, network_meter.INTERFACE, network_meter.BRIDGE, network_meter.UNKNOWN_FEATURE}
          | {text for kind in recall.KINDS for text in (kind.label, kind.phrase)}
          | {"Wikipedia", "the browser", "File Explorer"})


def speaking(language):
    return patch.dict(os.environ, {"RESEEN_LANGUAGE": language})


def literal_keys():
    """Every text written inside a call to tr(), including both sides of a condition."""
    keys = {}
    for folder in ("daemon", "api"):
        for path in (ROOT / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr":
                    first = node.args[0]
                    for part in (first.body, first.orelse) if isinstance(first, ast.IfExp) else (first,):
                        if isinstance(part, ast.Constant):
                            keys.setdefault(part.value, path.name)
    return keys


def placeholders(text):
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


class Catalog(unittest.TestCase):
    def test_every_text_is_translated_with_the_same_placeholders(self):
        keys = literal_keys()
        self.assertGreater(len(keys), 40)
        self.assertEqual({key: name for key, name in keys.items() if key not in i18n.FR}, {})
        self.assertEqual(CHOSEN - SAME - set(i18n.FR), set())
        for key, text in i18n.FR.items():
            self.assertEqual(placeholders(key), placeholders(text), key)

    def test_no_translation_is_unused(self):
        self.assertEqual(set(i18n.FR) - set(literal_keys()) - CHOSEN, set())

    def test_typography(self):
        for text in (*i18n.FR, *i18n.FR.values()):
            self.assertNotRegex(text, "[—']", text)

    def test_a_value_may_have_any_name_or_braces(self):
        with speaking("fr"):
            self.assertEqual(i18n.tr("“{text}”", text="{x}"), "« {x} »")
            self.assertEqual(i18n.tr("Not in the catalog {n}", n=1), "Not in the catalog 1")


class Language(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("RESEEN_LANGUAGE", None)

    def test_defaults(self):
        self.assertEqual((config_module.DEFAULTS["language"], config_module.DEFAULTS["appearance"]), ("auto", "light"))

    def test_the_setting_wins_then_windows(self):
        for system in ("en", "fr"):
            with patch.object(i18n, "_system", return_value=system):
                for value, expected in (("en", "en"), ("fr", "fr"), ("auto", system), ("xx", system), (None, system),
                                        (["fr"], system)):
                    with patch.dict(config_module.config._data, {"language": value}):
                        self.assertEqual(i18n.language(), expected, value)
        with patch.dict(config_module.config._data, {"language": "en"}), speaking("fr"):
            self.assertEqual(i18n.language(), "fr")

    def test_windows_without_a_catalog_is_english(self):
        with patch.object(i18n.ctypes, "windll", create=True) as windll:
            for code, expected in ((0x40C, "fr"), (0xC0C, "fr"), (0x409, "en"), (0x407, "en")):
                windll.kernel32.GetUserDefaultUILanguage.return_value = code
                self.assertEqual(i18n._system(), expected)
            windll.kernel32.GetUserDefaultUILanguage.side_effect = OSError
            self.assertEqual(i18n._system(), "en")

    def test_dates(self):
        day, moment = date(2026, 4, 3), int(datetime(2026, 4, 3, 9, 5).timestamp())
        for language, expected in (("en", ("Apr 3", "Friday, Apr 3", "Friday, Apr 3, 2026", "2026-04-03 09:05")),
                                   ("fr", ("3 avr.", "vendredi 3 avr.", "vendredi 3 avr. 2026", "03/04/2026 09:05"))):
            with speaking(language):
                self.assertEqual((i18n.short_day(day), i18n.day_label(day), i18n.day_label(day, year=True),
                                  i18n.date_time(moment)), expected)


@speaking("en")
class EnglishRecall(WithMemory):
    def understood(self, query):
        return {part["type"]: part["label"] for part in recall.parse(query, NOW).understood()}

    def test_sentences(self):
        for query, expected in {
            "the site I was reading just after a YouTube video while VS Code was open last Tuesday evening":
                {"target": "Website", "anchor": "just after a YouTube video", "companion": "VS Code active",
                 "time": "Tuesday, Dec 22, 18:00 to 02:00"},
            "yesterday evening": {"time": "Wednesday, Dec 23, 18:00 to 02:00"},
            "last Tuesday": {"time": "Tuesday, Dec 22"},
            "earlier this week": {"time": "Dec 21 to Dec 24"},
            "before the meeting": {"anchor": "before a meeting"},
            "what did I read before the meeting": {"anchor": "before a meeting"},
            "the page I had open before the meeting with Paul": {"target": "Website", "anchor": "before a meeting with “Paul”"},
            "the document I was writing right before the Zoom call":
                {"target": "Document", "anchor": "just before a Zoom meeting"},
            "the file I edited after the video call": {"target": "Document", "anchor": "after a meeting"},
            "the link I saw with Discord open on the side": {"target": "Website", "companion": "Discord active"},
            "the PDF I was reading while listening to Spotify": {"target": "Document", "companion": "Spotify active"},
            "an email I got half an hour after the Teams meeting":
                {"target": "Email", "anchor": "30 min after a Teams meeting"},
            "code in VS Code yesterday": {"target": "VS Code", "time": "Wednesday, Dec 23"},
            "the website I visited last week about suspension bridges":
                {"target": "Website", "time": "Dec 14 to Dec 20", "words": "words: suspension bridges"},
        }.items():
            self.assertEqual(self.understood(query), expected, query)

    def test_delays(self):
        for query, start, end in (("half an hour ago", "14:20", "14:40"), ("an hour ago", "13:45", "14:15"),
                                  ("a couple of hours ago", "12:30", "13:30")):
            period = recall.parse(query, NOW).period
            self.assertEqual([f"{datetime.fromtimestamp(ts, NOW.tzinfo):%H:%M}" for ts in (period.start, period.end)],
                             [start, end], query)

    def test_ordinary_words_are_not_context(self):
        for query in ("budget before tax", "life after death", "install vs code before python", "good friday",
                      "when does gta 6 come out", "with pleasure", "after effects tutorial"):
            self.assertFalse(recall.parse(query, NOW).associative, query)

    def test_labels_read_as_english(self):
        apps = {app.label: app for app in recall.APPS}
        kinds = {kind.key: kind for kind in recall.KINDS}
        for app, kind, words, expected in (
                ("X", "conversation", (), "an X conversation"), ("Excel", "spreadsheet", (), "an Excel spreadsheet"),
                ("YouTube", "video", ("bridges",), "a YouTube video with “bridges”"),
                ("GitHub", "code", (), "GitHub"), (None, None, ("budget",), "“budget”")):
            self.assertEqual(recall.Ref(apps.get(app), kinds.get(kind), list(words)).label, expected)

    def test_reasons_and_messages(self):
        self.add(at(22, 21, 0), "Browser", "Bridges", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube")
        page = self.add(at(22, 21, 2), "chrome", "Famous bridges - Google Chrome", text="steel")
        self.add(at(22, 21, 4), "code", "main.py - Visual Studio Code")
        sentence = "the site I was reading just after a YouTube video while {} was open last Tuesday evening"
        first = recall.search(sentence.format("VS Code"), NOW)["results"][0]
        self.assertEqual((first["id"], first["reason"]),
                         (page, "2 min after “Bridges” on YouTube, VS Code active at 21:04"))
        for query, reason in (("the video I watched before the site last Tuesday", "2 min before “Famous bridges” in Chrome"),
                              ("steel page last Tuesday", "Tuesday, Dec 22 at 21:02, contains “steel”")):
            self.assertEqual(recall.search(query, NOW)["results"][0]["reason"], reason)
        self.assertEqual(recall.search(sentence.format("Figma"), NOW)["message"],
                         "Figma: never seen active around these moments.")
        self.assertEqual(recall.search("the page before the meeting", NOW)["message"],
                         "No recorded moment for this clue: a meeting.")


class PrivacyMarkers(WithMemory):
    def test_markers_of_both_languages_stay_masked(self):
        for kind in redaction.KINDS:
            for written in ("en", "fr"):
                with speaking(written):
                    marker = redaction.marker(kind)
                self.assertEqual(marker[:9], "[hidden: " if written == "en" else "[masqué :")
                for read in ("en", "fr"):
                    with speaking(read):
                        for text in (marker, f"password: {marker}", f"api_key={marker} next"):
                            self.assertEqual(redaction.redact_text(text), text)
                            self.assertFalse(redaction.contains_secret(text), text)
        for text in ("[masqué : clé API]", "[masqué : mot de passe]", "[masqué : numéro de sécurité sociale]"):
            self.assertRegex(text, redaction._MARKER)       # Already stored by earlier versions.
        self.assertNotRegex("[hidden: hunter2abc]", redaction._MARKER)

    def test_a_marker_is_not_a_sensitive_word_of_the_screen(self):
        with patch.object(privacy, "db", self.db), \
                patch.object(privacy.config, "get", side_effect=lambda key, default=None: default):
            engine = privacy.PrivacyEngine()
            self.db.add_privacy_zone("keyword", "one-time")
            for language in ("en", "fr"):
                with speaking(language):
                    for kind in ("password", "otp"):
                        self.assertTrue(engine.should_capture("editor", f"{redaction.marker(kind)} - Notes", None)[0])
                        self.assertTrue(engine.allows_text(f"Notes {redaction.marker(kind)}"))
            self.assertFalse(engine.should_capture("editor", "[hidden: token] Password - Notes", None)[0])
            self.assertFalse(engine.should_capture("editor", "One-time offer", None)[0])
            self.assertFalse(engine.allows_text("[hidden: token] one-time offer"))


class Texts(WithMemory):
    CAPTURES = [{"id": 1, "timestamp": 0, "app_name": "Code", "tags": ["database", "ai"]},
                {"id": 2, "timestamp": 60, "app_name": "", "tags": '["database"]'}]

    def setUp(self):
        super().setUp()
        for module in (timeline, resume):
            patcher = patch.object(module, "db", self.db)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_session_headline(self):
        for language, expected in (("en", "Database · ai in Code, Unknown app"),
                                   ("fr", "Base de données · IA dans Code, Application inconnue")):
            with speaking(language):
                self.assertEqual(sessions.build_sessions(self.CAPTURES)[0]["headline"], expected)

    def test_day_summary(self):
        self.add(int(datetime(2026, 4, 3, 9).timestamp()), "Code", "x")
        moment = int(datetime(2026, 4, 3, 12).timestamp())
        with speaking("en"):
            self.assertEqual(timeline.get_day_summary(moment)["summary"], "Recorded moments: 1. Apps: Code.")
        with speaking("fr"):
            self.assertEqual(timeline.get_day_summary(moment)["summary"], "Moments enregistrés : 1. Applications : Code.")
            self.assertEqual(timeline.get_day_summary(moment + 7 * 86400)["summary"], "Aucune activité enregistrée ce jour-là.")

    def test_retired_feature_routes_are_absent(self):
        paths = app.openapi()["paths"]
        self.assertIn("/api/insights/context-pack", paths)
        self.assertFalse([p for p in paths if p.startswith(("/api/graph", "/api/brief",
                         "/api/loops", "/api/insights/contradictions", "/api/agent-data/entities"))])

if __name__ == "__main__":
    unittest.main()
