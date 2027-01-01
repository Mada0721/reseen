"""Associative recall, "already seen" lookups and the light timeline."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]
_IMPORT_DATA = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-", ignore_cleanup_errors=True)
if "config" not in sys.modules:
    os.environ["RESEEN_DATA"] = _IMPORT_DATA.name

from dateutil.zoneinfo import get_zonefile_instance

import agent_grants
import config as config_module
import db as db_module
import find
import recall
from fastapi.testclient import TestClient
from api import main as api_main
from api.routes import search as search_routes
from api.routes import timeline as timeline_routes

ZoneInfo = get_zonefile_instance().get   # Windows has no time zone files of its own
PARIS = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 12, 24, 15, 0, tzinfo=PARIS)        # A Thursday.


def setUpModule():
    language = patch.dict(os.environ, {"RESEEN_LANGUAGE": "fr"})     # The expected texts are French.
    language.start()
    unittest.addModuleCleanup(language.stop)


def at(day, hour, minute=0, month=12, second=0):
    return int(datetime(2026, month, day, hour, minute, second, tzinfo=PARIS).timestamp())


def understood(query, now=NOW, known=()):
    return {part["type"]: part["label"] for part in recall.parse(query, now, known).understood()}


class Parsing(unittest.TestCase):
    def assertPeriod(self, query, start, end, now=NOW):
        period = recall.parse(query, now).period
        self.assertIsNotNone(period, query)
        self.assertEqual((datetime.fromtimestamp(period.start, PARIS).strftime("%d/%m %H:%M"),
                          datetime.fromtimestamp(period.end, PARIS).strftime("%d/%m %H:%M")), (start, end), query)

    def test_the_reference_sentence_in_both_languages(self):
        for query in (
            "le site que je lisais juste après une vidéo YouTube pendant que VS Code était ouvert mardi soir",
            "Le site que je lisais juste après une vidéo Youtube, vscode ouvert, mardi soir",
            "mardi soir, le site que je lisais juste apres une video YouTube avec VS Code ouvert",
            "the site I was reading right after a YouTube video while VS Code was open Tuesday evening",
        ):
            self.assertEqual(understood(query), {
                "target": "Site web", "anchor": "juste après une vidéo YouTube", "companion": "VS Code actif",
                "time": "mardi 22 déc., de 18:00 à 02:00"}, query)

    def test_relations_and_anchors(self):
        for query, expected in {
            "la page consultée juste avant la réunion Zoom": "juste avant une réunion Zoom",
            "le document ouvert 10 minutes après l'appel avec Paul": "10 min après une réunion « Paul »",
            "le repo vu pendant une visio Teams": "pendant une réunion Teams",
            "le site consulté après la réunion budget": "après une réunion « budget »",
            "la conversation Slack juste avant la présentation du budget": "juste avant « présentation budget »",
            "l’article lu juste après avoir codé sur PyCharm": "juste après PyCharm",
            "la page lue avant d’ouvrir Excel": "avant Excel",
            "juste après github": "juste après GitHub",
            "the page I saw before the meeting": "avant une réunion",
        }.items():
            self.assertEqual(understood(query).get("anchor"), expected, query)

    def test_companion_apps_known_or_only_seen_in_captures(self):
        for query, expected in {
            "ce que je regardais pendant que Figma était ouvert": "Figma actif",
            "le code que j'écrivais quand j'étais sur ChatGPT": "ChatGPT actif",
            "le lien vu avec Discord ouvert à côté": "Discord actif",
            "site de recettes, Spotify ouvert": "Spotify actif",
            "page vue pendant que Krita était ouvert": "Krita actif",
        }.items():
            self.assertEqual(understood(query, known=["krita"]).get("companion"), expected, query)

    def test_ordinary_words_are_not_context(self):
        for query in ("budget 2026", "after effects tutorial", "recette avant cuisson", "la vie après la mort",
                      "installer vs code avant python", "avant garde musique", "black friday deals",
                      "quand sort gta 6", "mardi gras", "avec plaisir", "vidéo recette", "24/7 support"):
            self.assertFalse(recall.parse(query, NOW).associative, query)

    def test_remaining_words_stay_searchable(self):
        intent = recall.parse("article sur les ponts suspendus lu avant-hier soir", NOW)
        self.assertEqual(intent.target.words, ["ponts", "suspendus"])
        self.assertEqual(recall.parse("code promo hier", NOW).target.words, ["code", "promo"])

    def test_periods_in_local_time(self):
        for query, start, end in (
            ("hier", "23/12 00:00", "24/12 00:00"),
            ("aujourd’hui", "24/12 00:00", "25/12 00:00"),
            ("avant-hier soir", "22/12 18:00", "23/12 02:00"),
            ("hier après-midi", "23/12 12:00", "23/12 18:00"),
            ("ce matin", "24/12 05:00", "24/12 12:00"),
            ("cette nuit", "23/12 22:00", "24/12 06:00"),
            ("mardi soir", "22/12 18:00", "23/12 02:00"),
            ("jeudi", "17/12 00:00", "18/12 00:00"),        # Today is Thursday: the past one.
            ("last monday morning", "21/12 05:00", "21/12 12:00"),
            ("il y a 3 jours", "21/12 00:00", "22/12 00:00"),
            ("two hours ago", "24/12 12:30", "24/12 13:30"),
            ("il y a deux semaines", "08/12 00:00", "13/12 00:00"),
            ("cette semaine", "21/12 00:00", "25/12 00:00"),
            ("la semaine dernière", "14/12 00:00", "21/12 00:00"),
            ("ce week-end", "19/12 00:00", "21/12 00:00"),
            ("les 3 derniers jours", "21/12 00:00", "25/12 00:00"),
            ("le mois dernier", "01/11 00:00", "01/12 00:00"),
            ("le 12 décembre", "12/12 00:00", "13/12 00:00"),
            ("december 12", "12/12 00:00", "13/12 00:00"),
            ("vu vers 21h hier", "23/12 20:15", "23/12 21:45"),
            ("vers 16h30", "23/12 15:45", "23/12 17:15"),   # Still to come today.
            ("entre 14h et 16h le 12 décembre", "12/12 14:00", "12/12 16:00"),
        ):
            self.assertPeriod(query, start, end)

    def test_a_date_still_to_come_means_last_year(self):
        period = recall.parse("le 30 décembre", NOW).period
        self.assertEqual(datetime.fromtimestamp(period.start, PARIS).date().isoformat(), "2025-12-30")
        self.assertIsNone(recall.parse("le 31 février", NOW).period)

    def test_day_boundaries_around_midnight_and_clock_changes(self):
        midnight = datetime(2026, 12, 24, 0, 5, tzinfo=PARIS)
        self.assertPeriod("hier soir", "23/12 18:00", "24/12 02:00", midnight)
        # 25 October 2026 lasts 25 hours in Paris, 29 March 23 hours.
        for now, hours in ((datetime(2026, 10, 26, 9, tzinfo=PARIS), 25), (datetime(2026, 3, 30, 9, tzinfo=PARIS), 23)):
            period = recall.parse("hier", now).period
            self.assertEqual(period.end - period.start, hours * 3600)
        tokyo = recall.parse("hier", datetime(2026, 12, 24, 15, tzinfo=ZoneInfo("Asia/Tokyo"))).period
        self.assertEqual(tokyo.start - recall.parse("hier", NOW).period.start, -8 * 3600)

    def test_a_misunderstood_part_can_be_removed(self):
        intent = recall.parse("le site vu juste après une vidéo YouTube mardi soir", NOW).without({"time", "target"})
        self.assertEqual([part["type"] for part in intent.understood()], ["anchor"])


class WithMemory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with patch.object(db_module, "DB_PATH", self.root / "memory.db"):
            self.db = db_module.Database()
        for module in (find, recall, search_routes, timeline_routes, agent_grants):
            patcher = patch.object(module, "db", self.db)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add(self, ts, app, title, url="", source="screen", text="", private=0, meta=None, image=""):
        with self.db.conn() as c:
            return c.execute(
                "INSERT INTO captures(timestamp,app_name,window_title,url,source,ocr_text,is_private,source_metadata,"
                "image_path,image_hash) VALUES (?,?,?,?,?,?,?,?,?,hex(randomblob(8)))",
                (ts, app, title, url, source, text, private, json.dumps(meta or {}), image)).lastrowid


class Ranking(WithMemory):
    SENTENCE = "le site que je lisais juste après une vidéo YouTube pendant que VS Code était ouvert mardi soir"

    def setUp(self):
        super().setUp()
        self.video = self.add(at(22, 21, 0), "Browser", "Les ponts suspendus", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=60s",
                              "youtube")
        self.near = self.add(at(22, 21, 2), "chrome", "Ponts célèbres - Wikipédia - Google Chrome", text="pont architecture")
        self.add(at(22, 21, 4), "code", "main.py - Visual Studio Code")
        self.add(at(22, 21, 16), "code", "main.py - Visual Studio Code")
        self.far = self.add(at(22, 21, 20), "chrome", "Recette de crêpes - Google Chrome", text="farine lait")
        self.add(at(21, 21, 1), "chrome", "Lundi soir - Google Chrome")

    def search(self, query, **options):
        return recall.search(query, NOW, **options)

    def test_closest_page_wins_and_says_why(self):
        answer = self.search(self.SENTENCE)
        self.assertEqual([r["id"] for r in answer["results"]], [self.near, self.far])
        self.assertEqual(answer["results"][0]["reason"],
                         "2 min après « Les ponts suspendus » sur YouTube, VS Code actif à 21:04")
        self.assertEqual(answer["results"][0]["anchor_id"], self.video)

    def test_words_outrank_proximity(self):
        answer = self.search("la page avec farine juste après une vidéo YouTube mardi soir")
        self.assertEqual(answer["results"][0]["id"], self.far)
        self.assertIn("contient « farine »", answer["results"][0]["reason"])

    def test_before_and_during(self):
        self.assertEqual(self.search("la page juste avant du code sur VS Code mardi soir")["results"][0]["id"], self.near)
        self.add(at(23, 10, 0), "zoom", "Point hebdo")
        page = self.add(at(23, 10, 10), "chrome", "Devis - Google Chrome")
        self.add(at(23, 10, 15), "zoom", "Point hebdo")
        self.add(at(23, 12, 0), "chrome", "Plus tard - Google Chrome")
        answer = self.search("la page vue pendant la réunion hier")
        self.assertEqual([r["id"] for r in answer["results"]], [page])
        self.assertEqual(answer["results"][0]["reason"], "Pendant « Point hebdo » dans Zoom")

    def test_a_given_delay_is_preferred(self):
        self.assertEqual(self.search("la page vue 20 minutes après une vidéo YouTube mardi")["results"][0]["id"], self.far)

    def test_private_captures_never_appear_nor_explain(self):
        with self.db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (self.near,))
        self.assertNotIn(self.near, [r["id"] for r in self.search(self.SENTENCE)["results"]])
        with self.db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (self.video,))
        answer = self.search(self.SENTENCE)
        self.assertEqual(answer["results"], [])
        self.assertIn("Aucun moment enregistré pour ce repère", answer["message"])
        with self.db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE app_name='code'")
        self.assertNotIn("VS Code actif", str(self.search("page vue pendant que VS Code était ouvert mardi")["results"]))

    def test_an_app_never_seen_is_said_and_not_claimed(self):
        answer = self.search("la page lue juste après une vidéo YouTube pendant que Figma était ouvert mardi soir")
        self.assertEqual(answer["results"][0]["id"], self.near)
        self.assertNotIn("Figma", answer["results"][0]["reason"])
        self.assertIn("Figma : jamais vu actif", answer["message"])

    def test_nothing_recognized_is_said(self):
        answer = self.search("ponts célèbres")
        self.assertFalse(answer["associative"])
        self.assertIn("Aucun repère de contexte reconnu", answer["message"])

    def test_the_same_page_is_listed_once(self):
        self.add(at(22, 21, 3), "Browser", "Ponts célèbres - Wikipédia", "https://fr.wikipedia.org/wiki/Pont", "browser")
        titles = [recall._clean_title(r["window_title"]) for r in self.search(self.SENTENCE)["results"]]
        self.assertEqual(len(titles), len(set(titles)))

    def test_lookups_use_the_covering_index(self):
        with self.db.conn() as c:
            plan = " ".join(row[3] for row in c.execute(
                "EXPLAIN QUERY PLAN SELECT c.timestamp,c.id FROM captures c WHERE c.is_private=0 AND "
                + recall._pattern_sql(recall.APPS[0])[0], recall._pattern_sql(recall.APPS[0])[1]))
        self.assertIn("COVERING INDEX idx_cap_context", plan)


class TextSearch(WithMemory):
    def search(self, query, mode="text", semantic=()):
        with patch.object(find, "embed_text", return_value=[1.0] if semantic else None), \
                patch.object(self.db, "semantic_search", return_value=[dict(r) for r in semantic]):
            return [r.id for r in search_routes.search(search_routes.SearchRequest(query=query, mode=mode)).results]

    def test_the_last_word_matches_as_a_beginning(self):
        hook = self.add(1, "code", "Notes", text="configurer le webhook Stripe")
        self.assertEqual(self.search("webh"), [hook])
        self.assertEqual(self.search("stripe we"), [hook])
        self.assertEqual(self.search("webh stripe"), [hook], "any word may be unfinished")
        self.assertEqual(self.search("w"), [], "one letter is not enough")

    def test_exact_words_stay_ahead_of_beginnings(self):
        now = int(datetime.now().timestamp())
        exact = self.add(now - 90 * 86400, "chrome", "x", text="web " + "autre " * 200)
        begun = self.add(now, "chrome", "webhook webhook", text="webhook webhook webhook")
        self.assertEqual(self.search("web"), [exact, begun])
        meaning = [{"id": begun, "timestamp": now, "score": 1.0}]
        self.assertEqual(self.search("web", mode="hybrid", semantic=meaning), [exact, begun])

    def test_quotes_punctuation_accents_and_operators_are_plain_text(self):
        note = self.add(1, "code", "Notes", text="l'aperçu node.js coûte 12,50 € and the C++ notion mémoire")
        for query in ("l'aperçu", "l’aperc", 'node.js "mém', '"mémoire"', "MEMOIRE", "apercu", "node.js", "12,50", "c++ notion",
                      "aperçu AND mémoire", "notion*", "mémoire)", "(mémoire", "ocr_text NEAR/2 : ^mémoire", "ocr_text:mémoire", "not", "mémoire -",
                      "aperçu\0mém"):
            self.assertEqual(self.search(query), [note], query)
        for query in ('"', '"""', "*", "()", "-", "_", "' OR 1=1 --", "NEAR(", "node.j", "{a b}:c"):
            self.assertEqual(self.search(query), [], query)
            self.db.search_fts(find.quote(find.groups(query)) or '"x"')     # Never a syntax error.

    def test_a_word_is_found_all_along_its_typing(self):
        note = self.add(1, "code", "Notes", text="une notification de développement, configuration des embeddings")
        for word in ("notification", "développement", "configuration", "embeddings"):
            for size in range(2, len(word) + 1):
                self.assertEqual(self.search(word[:size]), [note], word[:size])
        self.assertEqual(self.search("notificatx"), [note], "a typing mistake")

    def test_a_short_beginning_reads_the_latest_captures_then_the_index(self):
        with patch.object(find, "NEWEST", 3):
            old = self.add(1, "code", "x", text="webhook")
            private = self.add(2, "code", "x", text="webhook", private=1)
            for i in range(5):
                self.add(10 + i, "code", "x", text="cobweb rien")
            self.assertEqual(self.search("we"), [old], "rare: older than the latest ones")
            self.assertNotIn(old, self.search("rien we"))
            common = [self.add(20 + i, "code", f"Site {i}", text="website") for i in range(4)]
            with patch.object(self.db, "search_fts", side_effect=lambda words, **_: self.assertNotIn("*", words) or []):
                found = [r["id"] for r in find.search_words(
                    lambda words, limit: self.db.search_fts(words), "we", 3, self.db.newest_captures)]
            self.assertEqual(found, common[:0:-1], "common: newest first, without the index")
            self.assertNotIn(private, self.search("we"))

    def test_the_clipboard_follows_the_same_rule(self):
        with self.db.conn() as c:
            c.execute("INSERT INTO clipboard_entries(timestamp,content,content_hash) VALUES (1,'mon webhook','a')")
        found = search_routes.search_clipboard("webh")
        self.assertEqual(found["total"], 1)
        self.assertEqual(set(found["results"][0]), {"id", "timestamp", "content", "app_name"})


class Api(WithMemory):
    PAGE = "https://example.com/a?q=1"

    def setUp(self):
        super().setUp()
        (self.root / "ingest-token").write_text("ingest-token-value", encoding="ascii")
        for name, value in (("_api_token", "api-token-value"), ("INGEST_TOKEN_PATH", self.root / "ingest-token")):
            patcher = patch.object(config_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(api_main.app)

    def post(self, path, body, key="ingest-token-value"):
        return self.client.post(path, json=body, headers={"Authorization": f"Bearer {key}"})

    def test_seen_returns_only_dates_count_project_and_position(self):
        now = int(datetime.now().timestamp())
        first = self.add(now - 20 * 86400, "Browser", "Titre secret", self.PAGE, "browser", "Texte secret")
        self.add(now - 5 * 86400, "Browser", "Titre secret", self.PAGE, "browser", "Texte secret")
        self.add(now - 60, "Browser", "Titre secret", self.PAGE, "browser", "Texte secret")
        with self.db.conn() as c:
            c.execute("INSERT INTO projects(name) VALUES ('Ponts')")
            c.execute("INSERT INTO project_captures(project_id,capture_id) VALUES (1,?)", (first,))
        response = self.post("/api/recall/seen", {"url": self.PAGE + "&utm_source=x&access_token=y#top"})
        self.assertEqual(response.json(), {"seen": True, "first_ts": now - 20 * 86400, "last_ts": now - 5 * 86400,
                                           "count": 2, "project": "Ponts", "video_position": None})
        self.assertNotIn("secret", response.text)

    def test_seen_ignores_the_current_visit_private_captures_and_other_pages(self):
        now = int(datetime.now().timestamp())
        self.add(now - 10 * 60, "Browser", "", self.PAGE, "browser")
        self.add(now - 86400, "Browser", "", self.PAGE, "browser", private=1)
        self.add(now - 86400, "Browser", "", self.PAGE + "&page=2", "browser")
        self.add(now - 86400, "Browser", "", "https://example.com/a", "browser")
        self.assertEqual(self.post("/api/recall/seen", {"url": self.PAGE}).json(), {"seen": False})

    def test_a_recommendation_is_not_a_visit(self):
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        self.add(100, "Browser", "Preview", url, "browser", meta={"exposure": "recommendation"})
        self.assertEqual(recall.seen(url, now=9000), {"seen": False})
        self.add(200, "Browser", "Video", url, "youtube", meta={"video_position": 74})
        self.assertEqual(recall.seen(url, now=9000)["count"], 1)

    def test_seen_finds_a_video_at_any_second(self):
        now = int(datetime.now().timestamp())
        for age, position in ((9, 60), (3, 754)):
            self.add(now - age * 86400, "Browser", "", f"https://www.youtube.com/watch?v=dQw4w9WgXcQ&t={position}s",
                     "youtube", meta={"video_position": position})
        self.add(now - 86400, "Browser", "", "https://www.youtube.com/watch?v=dQw4w9WgXcR&t=9s", "youtube")
        for url in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=x&t=3", "https://youtu.be/dQw4w9WgXcQ"):
            answer = self.post("/api/recall/seen", {"url": url}).json()
            self.assertEqual((answer["count"], answer["video_position"]), (2, 754))

    def test_seen_accepts_exactly_one_address(self):
        for body in ({}, {"url": ""}, {"url": [self.PAGE]}, {"url": self.PAGE, "query": "x"}, {"url": "budget"},
                     {"url": f"{self.PAGE} {self.PAGE}"}, {"url": "file:///C:/a"}, {"url": "https://a.fr/" + "x" * 2048},
                     {"url": "https://a.fr:bad/"}):
            self.assertEqual(self.post("/api/recall/seen", body).status_code, 422, body)

    def test_the_extension_key_opens_this_path_only(self):
        self.assertEqual(self.post("/api/recall/seen", {"url": self.PAGE}).status_code, 200)
        for path, body in (("/api/recall/search", {"query": "hier"}), ("/api/search", {"query": "a"}),
                           ("/api/timeline", {"start_ts": 0, "end_ts": 1}), ("/api/recall/seen/", {"url": self.PAGE}),
                           ("/api/recall/seen/x", {}), ("/api/memory/proposals", {})):
            self.assertEqual(self.post(path, body).status_code, 401, path)
        for path in ("/api/recall/seen", "/api/captures", "/api/captures/1", "/api/status", "/api/settings"):
            response = self.client.get(path, headers={"Authorization": "Bearer ingest-token-value"})
            self.assertEqual(response.status_code, 401, path)
        self.assertEqual(self.post("/api/recall/seen", {"url": self.PAGE}, key="wrong").status_code, 401)

    def test_agents_cannot_probe_addresses_or_context(self):
        token = agent_grants.create_grant("agent", ["context.read", "memory.read"])["token"]
        for path, body in (("/api/recall/seen", {"url": self.PAGE}), ("/api/recall/search", {"query": "hier"})):
            self.assertEqual(self.post(path, body, key=token).status_code, 403)

    def test_search_falls_back_to_words_and_says_so(self):
        self.add(1000, "code", "budget.py", text="budget prévisionnel")
        with patch.object(find, "embed_text", return_value=None):
            plain = self.post("/api/recall/search", {"query": "budget"}, key="api-token-value").json()
            missing = self.post("/api/recall/search", {"query": "le budget vu juste après une vidéo YouTube"},
                                key="api-token-value").json()
        self.assertEqual((plain["associative"], plain["fallback"], plain["total"]), (False, True, 1))
        self.assertEqual((missing["associative"], missing["fallback"], missing["total"]), (True, True, 1))
        self.assertIn("Aucun moment enregistré pour ce repère", missing["message"])

    def test_light_timeline_has_every_moment_without_text(self):
        with self.db.conn() as c:
            c.executemany("INSERT INTO captures(timestamp,app_name,window_title,ocr_text,image_path) "
                          "VALUES (?,'code',?,'Texte secret',?)",
                          [(1000 + i, f"Titre {i}", "x.webp" if i % 2 else "") for i in range(2500)])
        self.add(1500, "code", "Privé", private=1)
        body = {"start_ts": 1000, "end_ts": 9000, "light": True}
        data = self.post("/api/timeline", body, key="api-token-value").json()
        self.assertEqual(data["total"], 2500)
        self.assertEqual(data["moments"][1], {"id": 2, "timestamp": 1001, "app": "code", "site": "", "title": "Titre 1",
                                              "has_image": True})
        self.assertNotIn("Privé", str(data))
        full = self.post("/api/timeline", {"start_ts": 1000, "end_ts": 9000}, key="api-token-value").json()
        self.assertEqual((full["total"], full["captures"][0]["ocr_text"]), (500, "Texte secret"))
        thinned = self.db.get_moments(0, 9000, maximum=1000)
        self.assertLessEqual(len(thinned), 1000)
        self.assertGreater(thinned[-1]["timestamp"], 3400)


if __name__ == "__main__":
    unittest.main()
