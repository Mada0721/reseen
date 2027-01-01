"""Privacy Shield: detection, redaction before disk, counters and network measure."""
import atexit
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from collections import Counter, namedtuple
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "daemon"), str(ROOT / "tests"), str(ROOT)]
if "config" not in sys.modules:  # another test module may already have chosen a directory
    os.environ["RESEEN_DATA"] = tempfile.mkdtemp(dir=ROOT / "tests")

import benchmark_shield as corpus
import config
import db as db_module
import network_meter as network
import ocr
import privacy
import redaction
import vault
from connectors.base import BaseConnector
from PIL import Image, ImageDraw, ImageFont
from windows_ocr import Word

assert config.DATA_DIR.resolve().is_relative_to(ROOT.resolve())
needs_windows = unittest.skipUnless(ocr.windows_ocr.available(), "Windows OCR unavailable")
main = None
fake = corpus.Fake(3)
OMA = "oma_" + fake.text(64)


def setUpModule():
    global main
    language = patch.dict(os.environ, {"RESEEN_LANGUAGE": "fr"})     # The expected texts are French.
    language.start()
    unittest.addModuleCleanup(language.stop)
    config.CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    db_module.db.__init__()
    main = corpus.daemon.__globals__["_daemon"] = __import__("main")


def tearDownModule():
    for handler in list(logging.getLogger().handlers):
        if isinstance(handler, logging.FileHandler):
            logging.getLogger().removeHandler(handler)
            handler.close()
    atexit.register(shutil.rmtree, config.DATA_DIR, ignore_errors=True)  # other modules may share it


def words(*lines):
    """Positioned words: (x, y, text) per line, 10 px per character."""
    found = []
    for number, (x, y, text) in enumerate(lines):
        for token in text.split():
            found.append(Word(token, x, y, 10 * len(token), 18, number))
            x += 10 * len(token) + 8
    return found


class DetectionTests(unittest.TestCase):
    def assert_masked(self, kind, text, secret):
        masked = redaction.redact_text(text)
        self.assertNotIn(secret, masked)
        self.assertIn(redaction.marker(kind), masked)
        self.assertEqual(redaction.redact_text(masked), masked)
        self.assertEqual([s.kind for s in redaction.find(text)][:1], [kind])

    def test_each_kind_is_found_in_text(self):
        card, iban, password = fake.grouped_card(), fake.iban(), "Tr0ub4dor&3"
        for kind, template, secret in (
            ("card", "Payer avec {} demain", card), ("card", "CVV : {}", "123"),
            ("card", "Payer avec {} demain", card.replace(" ", "", 1)),
            ("iban", "Virement vers {}", iban), ("iban", "Virement vers {}", iban[:3] + " " + iban[3:]), ("national_id", "Assuré {}", fake.nir()),
            ("national_id", "Numéro de sécurité sociale\n1 85 05 oo {}", "249 421 02"),
            ("national_id", "SSN: {}", "536-22-8471"),
            ("password", "Mot de passe : {}", password), ("password", "DB_PASSWORD={}", password),
            ("password", '{{"user":"bob","password":"{}"}}', password),
            ("password", "'password : ' \" '{}\" ,", password),
            ("password", "Password\n{}", password), ("password", "mysql --password {} shop", password),
            ("password", "Mot de passe : {}", "cheval batterie agrafe correct"),
            ("password", "postgres://admin:{}@db.local/app", password),
            ("otp", "Votre code de vérification est {}", "482 913"),
            ("otp", "{} is your verification code", "482913"),
            ("token", "https://x.io/cb?token={}&page=2", fake.text(20)),
            ("token", "client_secret: {}", fake.text(24)), ("token", "id {} end", fake.jwt()),
        ):
            with self.subTest(template=template):
                self.assert_masked(kind, template.format(secret), secret)

    def test_provider_keys_survive_ocr_separators(self):
        body = fake.text(40)
        for text in (f"sk-{body}", f"sk-proj -{body}", f"sk-ant-api03-{body}", f"pk-{body}", f"rk_live_{body}",
                     f"sk live {body}", f"ghp_{body}", f"ghp {body}", f"gho_{body}", f"github_pat_{body}",
                     f"glpat-{body}", f"xoxb-{body}", f"xoxe - {body}", f"AKIA{body[:16].upper()}",
                     f"AIza{body[:35]}", f"whsec_{body}", f"whsec {body}", f"whsec api_ke7{body}",
                     f"Authorization: Bearer {body}", f"Authorization: Basic {body}", f"Bearer {body}",
                     f"https://user:{body}@example.org/x", OMA, OMA.replace("_", " ", 1)):
            with self.subTest(prefix=text[:12]):
                self.assertNotIn(body[-12:], redaction.redact_text("avant " + text + " après"))
                self.assertTrue(redaction.contains_credentials(text))
        key = "-----BEGIN RSA PRIVATE KEY-----\n" + "\n".join(fake.key_lines()) + "\n-----END RSA PRIVATE KEY-----"
        self.assertNotRegex(redaction.redact_text("a\n" + key + "\nb"), r"[A-Za-z0-9+/]{40}")

    def test_formats_published_for_other_services(self):
        hexa = "0f1e2d3c4b5a69788796a5b4c3d2e1f0" * 2
        body = fake.text(80)
        for text in (f"glptt-{body[:40]}", f"LTAI{body[:20]}", f"dop_v1_{hexa}", f"dapi{hexa[:32]}", f"lin_api_{body[:40]}",
                     f"dp.pt.{body[:43]}", f"pul-{hexa[:40]}", f"xkeysib-{hexa}-{body[:16]}", f"xapp-1-{body[:60]}",
                     f"shpat_{hexa[:32]}", "ASIA" + "Q3J5X7K2M4N6P2R3", "API-" + "Q3J5X7K2M4N6P2R3S5T7V2W4Y6"):
            with self.subTest(prefix=text[:8]):
                masked = redaction.redact_text("avant " + text + " après")
                self.assertNotIn(text[-10:], masked)

    def test_the_recovery_key_of_the_memory_is_a_secret(self):
        for seed in range(40):
            key = hashlib.sha256(bytes([seed])).digest()
            with patch.object(vault, "_master", key):   # the real format, so that both stay the same
                code = vault.recovery_code()
            for text in (code, f"Recovery key: {code}", f"Clé de récupération : {code}.", f"avant {code} après", code.lower(),
                         code.replace("-", " - "), code.replace("-", ""), code.replace("-", " "), code[:35] + "\n" + code[35:],
                         code.replace("-", "\n"), code.replace("-", "–"), code[:-4], code[:20] + "0" + code[21:]):
                with self.subTest(seed=seed, text=text):
                    masked = redaction.redact_text(text)
                    self.assertFalse({part.lower() for part in code.split("-")[:7]} & set(re.findall(r"\w+", masked.lower())))
                    self.assertNotIn(code.replace("-", "")[:20].lower(), masked.lower())
                    self.assertTrue(redaction.contains_credentials(text))
                    self.assertEqual(redaction.redact_text(masked), masked)
            self.assertTrue(redaction.contains_secret(code) and redaction.contains_secret(code.lower()))
        for harmless in ("PROJECT-RELEASE-VERSION-NUMBERS", "machine learning becomes another science through careful example",
                         "550E8400-E29B-41D4-A716-446655440000", "2026-12-29-10-45"):
            self.assertEqual(redaction.redact_text(harmless), harmless)

    def test_a_link_after_the_word_key_is_not_a_key(self):
        for text in ("API key: https://openrouter.ai/keys", "Get free API key: openrouter.ai/keys"):
            self.assertEqual(redaction.find(text), [], text)
        for text, secret in (("API key: https://x.io/cb?token=" + fake.text(24), fake.text(24)), ("password: site.com/9xQ!", "9xQ!")):
            self.assertNotIn(secret, redaction.redact_text(text))

    def test_ordinary_text_is_left_alone(self):
        for scene in corpus.harmless_scenes():
            text = "\n".join(line[2] for line in scene.lines)
            with self.subTest(scene=scene.name):
                self.assertEqual(redaction.find(text), [])

    def test_random_strings_are_masked_but_addresses_stay_usable(self):
        self.assertIn("[masqué", redaction.redact_text("valeur Ab3dE9fGh2JkLm7NpQ4rStU8vWx1"))
        for url in ("https://docs.google.com/document/d/1AbC9dEfG7hIjK5lMnOpQr3sTuV/edit",
                    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=83",
                    "https://drive.google.com/open?id=1AbC9dEfG7hIjK5lMnOpQr3sTuV2w"):
            self.assertEqual(redaction.redact_text(url), url)
            self.assertEqual(redaction.find(url), [])

    def test_seen_on_real_screens(self):
        """Each of these got through in a real window before it was fixed."""
        table = "\n".join(("Site      Login    Password", "Town      lea      Kq7Lm2Xw9Pz!",
                           "Forum     lea      Jry2UWKaXpQa7K!", "Shop      lea      1bC8jjUukqPa7K!", "",
                           "", "", "", "Weekly notes about the garden"))
        masked = redaction.redact_text(table)
        for secret in ("Kq7Lm2Xw9Pz", "Jry2UWKaXpQa7K", "1bC8jjUukqPa7K"):
            self.assertNotIn(secret, masked)
        for kept in ("Town", "Forum", "Shop", "lea", "Weekly notes about the garden"):
            self.assertIn(kept, masked)
        self.assertNotIn("731", redaction.redact_text("Expires 09/28  Cryptogramme\n731"))
        for address in (": / 'admin : ZF S2pgGEMCoE15Ea7K@db.example.corn/app", ": S2pgGEMCoE15Ea7K@db.example.com/app"):
            self.assertNotIn("S2pgGEMCoE15Ea7K", redaction.redact_text(address))
        for harmless in ("Contact: lea.dupont@example.com", "From: noreply@shop.example.com", "Time 10:45 @ office"):
            self.assertEqual(redaction.redact_text(harmless), harmless)

    def test_values_are_never_shown_by_the_objects(self):
        secret = redaction.find("password: hunter2")[0]
        self.assertNotIn("hunter2", repr(secret))
        self.assertNotIn("hunter2", str(redaction.Unsafe("still_visible")))

    def test_the_module_stays_free_of_database_and_exports(self):
        script = ("import sys, redaction; "
                  "assert not {'db', 'config', 'memory_broker', 'capsules', 'privacy'} & set(sys.modules)")
        done = subprocess.run([sys.executable, "-c", script], cwd=ROOT / "daemon", capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_label_and_value_are_matched_by_position(self):
        form = words((100, 100, "E-mail"), (100, 160, "Mot de passe"), (500, 100, "bob@example.org"),
                     (500, 160, "hunter2abc"))
        self.assertEqual([(s.kind, s.values) for s in redaction._Scanner(form).run()],
                         [("password", ("hunter2abc",))])
        split = words((100, 100, "'password : '"), (190, 100, "\" 'hunter2abc\""))
        self.assertIn("hunter2abc", redaction._Scanner(split).run()[0].values[0])
        apart = words((100, 100, "Mot de passe"), (1500, 700, "hunter2abc"))
        self.assertEqual(redaction._Scanner(apart).run(), [])


class PolicyTests(unittest.TestCase):
    def test_clipboard_and_connectors_still_refuse_whole_texts(self):
        config_text = json.dumps({"mcpServers": {"reseen": {"env": {"RESEEN_AGENT_TOKEN": OMA}}}})
        for text in (config_text, OMA, "password: hunter2", "4111 1111 1111 1111", "123 45 6789",
                     "otp 482913", "Bearer abc", "api_key=x"):
            with self.subTest(text=text[:12]):
                self.assertFalse(privacy.privacy_engine.should_store_text(text, "editor"))
        self.assertTrue(privacy.privacy_engine.should_store_text("Compte rendu de réunion", "editor"))
        with patch.object(main.config, "get", side_effect=lambda k, d=None: True if k == "clipboard_enabled" else d), \
                patch.object(main, "get_active_window", return_value=("editor", "", None)), \
                patch.object(main.db, "insert_clipboard") as insert:
            main.on_clipboard_change(config_text)
        insert.assert_not_called()

        class Sample(BaseConnector):
            def is_available(self):
                return True
        self.assertIsNone(Sample().ingest("Notes", {"app_name": "x", "title": OMA}))

    def test_private_browser_windows_are_recognized(self):
        for app, title, private in (
            ("msedge", "Page - [InPrivate] – Microsoft\u200b Edge", True),
            ("firefox", "Page — Navigation privée de Mozilla Firefox", True),
            ("firefox", "Page — Mozilla Firefox Private Browsing", True),
            ("chrome", "Page - Google Chrome (Navigation privée)", True),
            ("chrome", "Page - Google Chrome (Incognito)", True),
            ("chrome", "Page - Google Chrome", False), ("code", "incognito.py", False),
        ):
            with self.subTest(title=title):
                self.assertEqual(privacy.is_private_title(app, title), private)
                if private:
                    self.assertEqual(privacy.privacy_engine.should_capture(app, title, None),
                                     (False, "private_window"))


class PipelineTests(unittest.TestCase):
    """Failure paths, with a scripted OCR."""

    def setUp(self):
        self.img = Image.new("RGB", (800, 300), "white")
        self.stats = redaction.ShieldStats(config.DATA_DIR / "stats-test.json")
        for target, name, value in ((main, "shield_stats", self.stats), (main, "embed_text", lambda text: None)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def capture(self, *readings, **options):
        """Run process_capture; each reading is the word list one OCR call returns."""
        results = [r if isinstance(r, ocr.OCRResult) else
                   ocr.OCRResult("\n".join(" ".join(w.text for w in r if w.line == n)
                                           for n in dict.fromkeys(w.line for w in r)), r, "windows")
                   for r in readings]
        with patch.object(main.ocr_engine, "extract", side_effect=results) as extract, \
                patch.object(main.screen_capture, "save_image", return_value="i.webp") as save, \
                patch.object(main.screen_capture, "save_thumbnail", return_value="t.webp"), \
                patch.object(main.db, "insert_capture", return_value=0) as insert:
            main.process_capture(self.img, "original-hash", "editor", options.pop("title", "Notes"),
                                 options.pop("url", None), 0, 1, **options)
        self.assertEqual(extract.call_count, len(results))
        self.assertEqual(save.called, insert.called and not options.get("meeting_mode"))
        return (save.call_args[0][0] if save.called else None,
                insert.call_args[0][0] if insert.called else None)

    def reasons(self):
        return self.stats.snapshot()["session"]["dropped"]

    def test_a_clean_screen_is_read_once_and_unchanged(self):
        img, row = self.capture(words((50, 50, "Compte rendu")))
        self.assertIs(img, self.img)
        self.assertEqual((row["ocr_text"], row["image_hash"]), ("Compte rendu", "original-hash"))

    def test_an_image_without_text_is_kept_only_for_visual_search(self):
        self.assertEqual(self.capture([]), (None, None))
        with patch.object(main.visual_search, "available", return_value=True):
            img, row = self.capture([])
            self.assertIs(img, self.img)
            self.assertEqual(row["ocr_text"], "")
            # No engine means the text is unknown, not absent.
            self.assertEqual(self.capture(ocr.OCRResult()), (None, None))
            self.assertEqual(self.capture([], meeting_mode=True)[1], None)

    def test_secret_is_covered_and_replaced_everywhere(self):
        read = words((50, 50, "Compte rendu"), (50, 100, "password: hunter2abc"))
        img, row = self.capture(read, read[:3], title="hunter2abc - Notes", url="https://x.io/?token=abcdef123456&id=7",
                                focused_text="password: hunter2abc")
        secret = read[3]
        self.assertEqual(img.crop((secret.x, secret.y, secret.x + secret.w, secret.y + secret.h)).getextrema(),
                         ((0, 0),) * 3)
        self.assertEqual(img.getpixel((60, 60)), (255, 255, 255))
        self.assertEqual(row["ocr_text"], "Compte rendu\npassword: [masqué : mot de passe]")
        self.assertEqual(row["window_title"], "[masqué : mot de passe] - Notes")
        self.assertEqual(row["url"], "https://x.io/?id=7")
        self.assertNotEqual(row["image_hash"], "original-hash")

    @patch.dict(os.environ, {"RESEEN_LANGUAGE": "en"})
    def test_an_english_marker_does_not_drop_the_capture(self):
        read = words((50, 50, "Minutes"), (50, 100, "password: hunter2abc"))
        _, row = self.capture(read, read[:2], title="hunter2abc - Notes", focused_text="password: hunter2abc")
        self.assertEqual(row["ocr_text"], "Minutes\npassword: [hidden: password]")
        self.assertEqual(row["window_title"], "[hidden: password] - Notes")

    def test_uncertain_captures_are_dropped(self):
        read = words((50, 50, "password: hunter2abc"))
        self.assertIsNone(self.capture(ocr.OCRResult())[1])
        self.assertIsNone(self.capture(read, ocr.OCRResult())[1])
        self.assertIsNone(self.capture(words((50, 50, "Notes")), focused_text="password: hunter2abc")[1])
        self.assertEqual(self.reasons(), {"unreadable": 2, "unlocated": 1})

    def test_a_secret_seen_again_after_masking_drops_the_capture(self):
        read = words((50, 50, "password: hunter2abc"))
        elsewhere = words((400, 200, "password: hunter2abc"))
        self.assertIsNone(self.capture(read, elsewhere)[1])
        self.assertEqual(self.reasons(), {"still_visible": 1})

    def test_unexpected_errors_drop_the_capture_without_details(self):
        with patch.object(main, "protect", side_effect=ValueError("hunter2abc")), \
                self.assertLogs("reseen.daemon", "ERROR") as logs:
            self.assertIsNone(self.capture(words((50, 50, "Notes")))[1])
        self.assertNotIn("hunter2abc", str(logs.output))

    def test_disabled_masking_drops_as_before(self):
        real = config.config.get
        with patch.object(config.config, "get", side_effect=lambda k, d=None: False if k == "blur_sensitive" else real(k, d)):
            self.assertIsNone(self.capture(words((50, 50, "password: hunter2abc")))[1])
            self.assertIsNotNone(self.capture(words((50, 50, "Compte rendu")))[1])
        self.assertEqual(self.reasons(), {"redaction_disabled": 1})

    def test_meeting_text_is_redacted_without_an_image(self):
        img, row = self.capture(words((50, 50, "password: hunter2abc")), meeting_mode=True)
        self.assertIsNone(img)
        self.assertEqual(row["ocr_text"], "password: [masqué : mot de passe]")

    def test_counters_keep_counts_only(self):
        path = config.DATA_DIR / "counter.json"
        stats = redaction.ShieldStats(path)
        stats.redacted(Counter(password=2, unread=1))
        stats.dropped("unreadable")
        again = redaction.ShieldStats(path).snapshot()
        self.assertEqual((again["today"]["redactions"], again["today"]["unread_covered"]), ({"password": 2}, 1))
        self.assertEqual(again["session"]["redactions_total"], 0)
        saved = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**saved, "date": "2020-01-01"}), encoding="utf-8")
        self.assertEqual(redaction.ShieldStats(path).snapshot()["today"]["dropped_total"], 0)


@needs_windows
class CorpusTests(unittest.TestCase):
    """A fast part of tests/benchmark_shield.py, with real OCR and files."""

    def test_nothing_of_the_secrets_reaches_the_disk(self):
        scenes = {s.name: s for s in corpus.secret_scenes()}
        for name in ("env file dark", "card form FR light", "private key light", "connection string",
                     "4K terminal at 100 %", "4111 test card, form", "4111 test card, no label"):
            with self.subTest(scene=name):
                result = corpus.run(scenes[name], exhaustive=False)
                self.assertEqual((result["outcome"], result["problems"]), ("kept", []))

    def test_harmless_screens_are_kept_intact(self):
        for scene in corpus.harmless_scenes()[:4]:
            with self.subTest(scene=scene.name):
                result = corpus.run(scene)
                self.assertEqual((result["outcome"], result["kinds"]), ("kept", {}))

    def test_large_captures_use_full_size_coordinates(self):
        img = Image.new("RGB", (3840, 2160), "white")
        canvas, font = ImageDraw.Draw(img), ImageFont.truetype("segoeui.ttf", 40)
        canvas.text((2600, 1700), "Password: hunter2024!", font=font, fill="black")
        box = canvas.textbbox((2600 + font.getlength("Password: "), 1700), "hunter2024!", font=font)
        safe = redaction.protect(img, main.ocr_engine.extract(img), main.ocr_engine.extract, main.ocr_engine.clean_text)
        self.assertTrue(corpus.covered(safe.img, box))
        self.assertFalse(corpus.covered(safe.img, (2600, 1700, 2700, 1750)))


# ── Network ──────────────────────────────────────────────────────────────────

BLOCKED = "192.0.2.1"  # reserved for documentation
_blocking = False


def _block(event, args):
    """Refuse the connection after the meter's hook has seen it: no packet is sent."""
    if _blocking and event == "socket.connect" and args[1][0] == BLOCKED:
        raise OSError("blocked by the test")


class NetworkTests(unittest.TestCase):
    def setUp(self):
        global _blocking
        self.meter = network.NetworkMeter()
        self.meter.install()
        sys.addaudithook(_block)
        _blocking = True
        self.addCleanup(lambda: globals().update(_blocking=False))

    def test_loopback_does_not_count(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            socket.create_connection(server.getsockname()).close()
        report = self.meter.snapshot()
        self.assertEqual((report["outgoing_connections"], report["destinations"]), (0, []))
        for host in ("localhost", "127.4.5.6", "::1", "::ffff:127.0.0.1"):
            self.assertTrue(network.is_local(host), host)
        for host in ("192.168.1.10", "example.org", "10.0.0.1", "fe80::1%4"):
            self.assertFalse(network.is_local(host), host)

    def test_an_outgoing_attempt_is_counted_with_its_feature(self):
        download = compile("socket.create_connection((host, 993), timeout=1)", str(ROOT / "daemon" / "model_store.py"), "exec")
        with self.assertRaises(OSError):
            exec(download, {"socket": socket, "host": BLOCKED})
        with self.assertRaises(OSError):
            socket.create_connection((BLOCKED, 443), timeout=1)
        report = self.meter.snapshot()
        self.assertEqual(report["outgoing_connections"], 2)
        self.assertEqual({(d["host"], d["port"], d["feature"]) for d in report["destinations"]},
                         {(BLOCKED, 993, "Téléchargement de modèle"), (BLOCKED, 443, "origine non identifiée")})

    def test_other_processes_are_sampled_once_per_connection(self):
        Row = namedtuple("Row", "pid laddr raddr")
        Address = namedtuple("Address", "ip port")
        own = os.getpid()
        self.meter._processes = {own: network.SERVICE, 42: network.INTERFACE}
        self.meter._discovered_at = float("inf")
        rows = [Row(42, Address("10.0.0.2", 5000), Address("203.0.113.9", 443)),
                Row(42, Address("127.0.0.1", 5001), Address("127.0.0.1", 47891)),
                Row(7, Address("10.0.0.2", 5002), Address("203.0.113.9", 443)),
                Row(own, Address("0.0.0.0", 47891), ())]
        with patch.object(network.psutil, "net_connections", return_value=rows):
            self.meter.sample()
            self.meter.sample()
        report = self.meter.snapshot()
        self.assertEqual(report["outgoing_connections"], 1)
        self.assertEqual(report["destinations"][0]["process"], network.INTERFACE)
        self.assertTrue(report["measured"])

    def test_no_figure_is_given_without_a_measure(self):
        report = network.NetworkMeter().snapshot()
        self.assertFalse(report["measured"])
        self.assertIsNone(report["outgoing_connections"])
        self.assertIsNone(self.meter.snapshot()["bytes_sent"])

    def test_real_sampling_finds_this_process(self):
        self.meter.sample()
        self.assertIn(network.SERVICE, self.meter.snapshot()["coverage"]["processes"])


class RouteTests(unittest.TestCase):
    def test_only_the_application_reads_the_shield(self):
        from agent_grants import SCOPES, create_grant
        from api.main import app
        from fastapi.testclient import TestClient
        client = TestClient(app)

        def get(token):
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            return client.get("/api/shield", headers=headers)

        response = get(config.get_api_token())
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["protections"]["redaction"])
        self.assertIn("redactions_total", data["today"])
        self.assertIsNone(data["network"]["bytes_sent"])
        self.assertEqual(get(create_grant("agent", sorted(SCOPES))["token"]).status_code, 403)
        self.assertEqual(get(config.get_ingest_token()).status_code, 401)
        self.assertEqual(get(None).status_code, 401)


class DensePageTests(unittest.TestCase):
    def test_a_full_page_with_gaps_is_read_again_without_comparing_every_word(self):
        """Each skipped line used to be compared with every word: seconds on a dense page."""
        from unittest.mock import patch
        import numpy as np
        import redaction
        from PIL import Image
        from windows_ocr import Word
        compared = []

        class Counted(Word):
            def __eq__(self, other):
                compared.append(1)
                return super().__eq__(other)
            __hash__ = Word.__hash__

        words = [Counted("word", 60 * (i % 25), 20 * (i // 25), 50, 14, i // 25) for i in range(1000)]
        gap = (1510, 100, 1700, 114)
        again = [Word("secret-looking-line", 0, 14, 190, 14, 0)]
        with patch.object(redaction, "_unread_text", side_effect=[[gap], []]):
            done, unread = redaction._complete(Image.new("RGB", (1800, 900)), np.zeros((900, 1800)), words,
                                               lambda crop: type("Read", (), {"words": again * 9})())
        self.assertEqual((unread, compared), ([], []))
        self.assertIn("secret-looking-line", [w.text for w in done])
        self.assertEqual(len(done), 975 + 9)   # the line it replaces, and no other


if __name__ == "__main__":
    unittest.main()
