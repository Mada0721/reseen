"""The memory is unreadable without its key, and turning encryption on loses nothing."""
import hashlib
import json
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "daemon"))
_IMPORT_DATA = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
os.environ["RESEEN_DATA"] = _IMPORT_DATA.name

import db as db_module
import picture_files
import vault
from fastapi.testclient import TestClient
from PIL import Image

WORD = "zanzibarique"


class Vault(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "reseen.db"
        self.captures = self.root / "captures"
        self.captures.mkdir()
        for target, values in ((vault, {"DB_PATH": self.path, "KEY_PATH": self.root / "memory.key",
                                        "RECOVERY_PATH": self.root / "recovery-key.txt", "_master": None}),
                               (db_module, {"DB_PATH": self.path, "CAPTURES_DIR": self.captures})):
            for name, value in values.items():
                patcher = patch.object(target, name, value)
                patcher.start()
                self.addCleanup(patcher.stop)

    def fill(self, database):
        for i in range(30):
            database.insert_capture({"timestamp": 1000 + i, "window_title": f"Page {i}", "image_hash": str(i),
                                     "ocr_text": f"{WORD} number {i}"})

    def readable(self):
        """An older memory: the same content, written without a key."""
        database = db_module.Database()
        self.fill(database)
        with closing(vault.connect(self.path, isolation_level=None)) as c:
            c.execute("ATTACH DATABASE ? AS plain KEY ''", (str(self.root / "old.db"),))
            c.execute("SELECT sqlcipher_export('plain')").fetchall()
            c.execute(f"PRAGMA plain.user_version={db_module.SUPPORTED_SCHEMA_VERSION}")
            c.execute("DETACH DATABASE plain")
        for name in ("reseen.db", "reseen.db-wal", "reseen.db-shm", "memory.key"):
            (self.root / name).unlink(missing_ok=True)
        (self.root / "old.db").rename(self.path)
        vault._master = None
        with closing(sqlite3.connect(self.path)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM captures").fetchone()[0], 30)

    def found(self, database):
        with database.conn() as c:
            return c.execute("SELECT count(*) FROM captures_fts WHERE captures_fts MATCH ?", (WORD,)).fetchone()[0]

    def nothing_readable(self):
        for path in self.root.rglob("*"):
            if path.is_file():
                content = path.read_bytes()
                self.assertNotIn(WORD.encode(), content, path.name)
                self.assertNotIn(b"SQLite format 3", content, path.name)

    def test_nothing_written_can_be_read_without_the_key(self):
        database = db_module.Database()
        self.fill(database)
        with database.conn() as c:   # the journal is still there
            c.execute("SELECT 1").fetchone()
            self.nothing_readable()
        with closing(sqlite3.connect(self.path)) as c, self.assertRaises(sqlite3.DatabaseError):
            c.execute("SELECT count(*) FROM captures").fetchone()
        self.assertEqual(self.found(database), 30)

    def test_a_rule_applies_and_leaves_at_once(self):
        database = db_module.Database()
        self.assertEqual(database.get_privacy_zones(), [])
        database.add_privacy_zone("keyword", "secret project")
        first = database.get_privacy_zones()
        self.assertEqual([zone["pattern"] for zone in first], ["secret project"])
        first[0]["pattern"] = "changed by a reader"
        self.assertEqual(database.get_privacy_zones()[0]["pattern"], "secret project")
        database.remove_privacy_zone(first[0]["id"])
        self.assertEqual(database.get_privacy_zones(), [])

    def test_an_older_memory_is_encrypted_once_and_keeps_everything(self):
        self.readable()
        database = db_module.Database()
        self.assertEqual(self.found(database), 30)
        self.assertEqual(sorted(p.name for p in self.root.glob("reseen.db*") if "-" not in p.name), ["reseen.db"])
        self.nothing_readable()
        self.assertFalse(vault.encrypt_database(self.path))
        self.assertEqual(self.found(db_module.Database()), 30)

    def test_an_interruption_at_any_step_loses_nothing(self):
        real_move, real_shred = vault._move, vault.shred

        def after(allowed):
            left = [allowed]

            def step(real):
                def run(*args):
                    if not left[0]:
                        raise KeyboardInterrupt
                    left[0] -= 1
                    return real(*args)
                return run
            return step
        for allowed in range(3):   # before each rename, then before the readable file is erased
            with self.subTest(allowed=allowed):
                for path in self.root.glob("reseen.db*"):
                    path.unlink()
                self.readable()
                step = after(allowed)
                with patch.object(vault, "_move", step(real_move)), patch.object(vault, "shred", step(real_shred)), \
                        self.assertRaises(KeyboardInterrupt):
                    db_module.Database()
                self.assertEqual(self.found(db_module.Database()), 30)
                self.nothing_readable()

    def test_a_different_copy_leaves_the_memory_as_it_was(self):
        self.readable()
        with patch.object(vault, "_content", side_effect=[([], [], 6), ([], [("captures", 1)], 6)]), \
                self.assertRaisesRegex(RuntimeError, "left as it was"):
            db_module.Database()
        with closing(sqlite3.connect(self.path)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM captures").fetchone()[0], 30)

    def test_a_lost_account_opens_the_memory_with_the_recovery_key_only(self):
        self.fill(db_module.Database())
        code = vault.recovery_code()
        vault._master = None
        with patch.object(vault, "_unwrap", side_effect=OSError), self.assertRaisesRegex(vault.Locked, "recovery key"):
            db_module.Database()
        (self.root / "memory.key").unlink()
        with self.assertRaisesRegex(vault.Locked, "missing"):
            db_module.Database()
        self.assertFalse((self.root / "memory.key").exists())
        wrong = code[:-1] + ("A" if code[-1] != "A" else "B")
        for text, reason in ((wrong, "typing mistake"),
                             ("AAAA", "typing mistake")):
            (self.root / "recovery-key.txt").write_text(text)
            with self.assertRaisesRegex(vault.Locked, reason):
                db_module.Database()
        (self.root / "recovery-key.txt").write_text(f"  {code.lower()}\n")
        self.assertEqual(self.found(db_module.Database()), 30)
        self.assertFalse((self.root / "recovery-key.txt").exists())
        vault._master = None
        self.assertEqual(self.found(db_module.Database()), 30)

    def test_no_test_can_open_the_memory_of_the_person_who_runs_it(self):
        for path in (ROOT / "tests").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            if '"daemon"' not in text or path.name in ("smoke_runtime.py", "test_vault.py"):
                continue
            self.assertRegex(text, r'environ\["RESEEN_DATA"\] =|setdefault\("RESEEN_DATA"|"RESEEN_DATA": '
                                   r'|import _isolated|from test_recall import', path.name)

    def test_pictures_are_sealed_and_older_ones_are_sealed_in_place(self):
        picture = Image.new("RGB", (40, 30), "red")
        with patch.object(picture_files, "CAPTURES_DIR", self.captures):
            path = picture_files.save(picture, "one")
        self.assertTrue(path.read_bytes().startswith(vault.SEALED))
        with Image.open(io.BytesIO(vault.read_picture(path))) as img:
            self.assertEqual(img.size, (40, 30))
        old = self.captures / "old.webp"
        picture.save(old)
        before = old.read_bytes()
        self.assertEqual(vault.read_picture(old), before)
        self.assertEqual(vault.encrypt_pictures(self.captures), 1)
        self.assertNotIn(b"WEBP", old.read_bytes())
        self.assertEqual(vault.read_picture(old), before)
        self.assertEqual(vault.encrypt_pictures(self.captures), 0)
        damaged = bytearray(old.read_bytes())
        damaged[-1] ^= 1
        old.write_bytes(damaged)
        with self.assertRaises(OSError):
            vault.read_picture(old)

    def test_a_password_closes_the_memory_even_to_this_account(self):
        def restart(password=""):
            vault._master = None
            vault.use_password(password)
            return vault.master()
        key = vault.master()
        with self.assertRaises(ValueError):
            vault.set_password("short")
        vault.set_password("caf\u00e9 du matin")
        self.assertTrue(vault.has_password())
        self.assertNotIn(key, vault._unwrap(vault.KEY_PATH.read_bytes()), "Windows alone gives nothing")
        for wrong in ("", "cafe du matin"):
            with self.assertRaises(vault.NeedsPassword):
                restart(wrong)
        first = restart("cafe\u0301 du matin")   # the same accent typed another way
        self.assertNotEqual(first, key)
        with self.assertRaises(vault.NeedsPassword):
            vault.set_password("another one", "wrong")
        vault.set_password("another one", "caf\u00e9 du matin")
        latest = restart("another one")
        self.assertEqual(len({key, first, latest}), 3)
        self.assertEqual(vault._older, [first, key])
        db_module.Database()
        self.assertTrue(vault.finish_renewal(self.captures))
        code = vault.recovery_code()
        vault.RECOVERY_PATH.write_text(code, encoding="utf-8")   # forgotten
        self.assertEqual(restart(), latest)
        self.assertFalse(vault.has_password())
        vault.set_password("one more time")
        vault.set_password("", "one more time")
        db_module.Database()
        self.assertNotEqual(restart(), latest)
        self.assertFalse(vault.has_password())

    def renewed(self):
        """A memory with pictures, then a password: what the next start finds."""
        # The real one is slow on purpose; test_a_password_closes_the_memory uses it.
        quick = patch.object(vault, "_stretch", lambda password, salt: hashlib.sha256(salt + password.encode()).digest())
        quick.start()
        self.addCleanup(quick.stop)
        vault._master = None
        for path in list(self.root.glob("*")):
            if path.is_file():
                path.unlink()
        self.fill(db_module.Database())
        pictures = {self.captures / f"{i}.webp": f"picture {i}".encode() for i in range(3)}
        for path, content in pictures.items():
            vault.write_picture(path, content)
        old = vault.master(), vault.KEY_PATH.read_bytes(), vault.recovery_code()
        vault.set_password("mot de passe")
        with self.assertRaises(vault.Renewing):
            vault.recovery_code()
        vault.write_picture(self.captures / "0.webp", b"picture 0")   # the process goes on with its key
        return old, pictures

    def start(self):
        # A new process knows nothing of what the one before had read.
        vault._master, vault._older, vault._waiting, vault._closer, vault._stored = None, [], False, None, b""
        vault._fits.clear()
        vault.use_password("mot de passe")
        return db_module.Database()

    def check(self, old, pictures):
        self.assertEqual(self.found(self.start()), 30)
        vault.finish_renewal(self.captures, pause=0)
        self.assertFalse(vault.renewing())
        self.assertEqual({path: vault.read_picture(path) for path in pictures}, pictures)
        self.assertEqual(sorted(p.name for p in self.root.glob("reseen.db*") if "-" not in p.name), ["reseen.db"])
        self.assertEqual(list(self.captures.glob("*.sealing")), [])
        # What someone kept from before the password opens nothing any more.
        key, copy, code = old
        self.assertFalse(vault._opens(self.path, key))
        self.assertNotEqual(vault.recovery_code(), code)
        self.assertEqual(self.found(self.start()), 30)          # and the next start needs one key only
        self.assertEqual(vault._older, [])
        kept = vault.KEY_PATH.read_bytes()
        vault.KEY_PATH.write_bytes(copy)
        vault._master = None
        self.assertEqual(vault.master(), key)
        for path in pictures:
            with self.assertRaises(OSError):
                vault.read_picture(path)
        vault.KEY_PATH.write_bytes(kept)

    def test_a_new_password_closes_everything_with_a_new_key(self):
        self.check(*self.renewed())

    def test_a_renewal_stopped_at_any_step_loses_nothing(self):
        real = {name: getattr(vault, name) for name in ("_copy", "_move", "shred", "seal", "_write")}
        for allowed in range(10):
            with self.subTest(allowed=allowed):
                old, pictures = self.renewed()
                left = [allowed]

                def step(name):
                    def run(*args):
                        if not left[0]:
                            raise KeyboardInterrupt
                        left[0] -= 1
                        return real[name](*args)
                    return run
                with patch.multiple(vault, **{name: step(name) for name in real}):
                    try:
                        self.start()
                        vault.finish_renewal(self.captures, pause=0)
                    except KeyboardInterrupt:
                        pass
                self.assertEqual(left, [0] if allowed < 8 else [allowed - 8], "every step was tried")
                # Whatever was reached, everything still opens before the work goes on.
                self.assertEqual(self.found(self.start()), 30)
                self.assertEqual({path: vault.read_picture(path) for path in pictures}, pictures)
                if not vault.renewing():
                    continue
                self.check(old, pictures)

    def test_without_room_for_a_copy_the_memory_keeps_working_with_its_older_key(self):
        old, _pictures = self.renewed()
        def full(source, _target):
            source.close()
            raise OSError(28, "no room")
        with patch.object(vault, "_copy", full):
            database = self.start()
            self.assertEqual(self.found(database), 30)
            self.assertFalse(vault.finish_renewal(self.captures, pause=0))
            database.insert_capture({"timestamp": 5000, "image_hash": "later", "ocr_text": WORD})
        self.assertTrue(vault.renewing())
        self.assertEqual(self.found(self.start()), 31)
        vault.finish_renewal(self.captures, pause=0)
        self.assertFalse(vault._opens(self.path, old[0]))

    def test_a_database_held_by_another_program_does_not_stop_the_start(self):
        real = vault._move
        for held in ("reseen.db", "reseen.db.renewed"):
            with self.subTest(held=held):
                old, _pictures = self.renewed()

                def move(source, target):
                    if source.name == held:
                        raise PermissionError(32, "in use")
                    real(source, target)
                with patch.object(vault, "_move", move):
                    self.assertEqual(self.found(self.start()), 30)
                    self.assertFalse(vault.finish_renewal(self.captures, pause=0))
                self.assertTrue(vault._opens(self.path, old[0]))
                self.assertEqual(self.found(self.start()), 30)
                self.assertFalse(vault._opens(self.path, old[0]))

    def test_a_password_changed_during_the_renewal_is_not_undone(self):
        _old, pictures = self.renewed()
        self.start()
        vault.set_password("encore un autre", "mot de passe")
        self.assertFalse(vault.finish_renewal(self.captures, pause=0))
        vault._master = None
        vault.use_password("encore un autre")
        self.assertEqual(self.found(db_module.Database()), 30)
        self.assertTrue(vault.finish_renewal(self.captures, pause=0))
        self.assertEqual({path: vault.read_picture(path) for path in pictures}, pictures)

    def test_the_interface_gets_the_picture_and_only_it_gets_the_recovery_key(self):
        from api.main import app
        from api.routes import captures as routes
        database = db_module.Database()
        path = self.captures / "p.webp"
        Image.new("RGB", (8, 8), "blue").save(path)
        plain = path.read_bytes()
        vault.encrypt_pictures(self.captures)
        capture = database.insert_capture({"timestamp": 1, "image_path": str(path), "image_hash": "p"})
        with patch.object(routes, "db", database):
            found = routes.get_capture_image(capture)
        self.assertEqual((found.body, found.media_type), (plain, "image/webp"))
        client = TestClient(app)
        with patch("api.main.get_api_token", return_value="app-key"):
            url = "/api/settings/privacy/recovery-key"
            self.assertEqual(client.get(url, headers={"Authorization": "Bearer app-key"}).json()["key"],
                             vault.recovery_code())
            self.assertEqual(client.get(url).status_code, 401)

    def test_a_password_is_asked_again_before_the_recovery_key_is_shown(self):
        from api.main import app
        vault.master()
        client, url = TestClient(app), "/api/settings/privacy/recovery-key"
        with patch("api.main.get_api_token", return_value="app-key"):
            headers = {"Authorization": "Bearer app-key"}
            code = vault.recovery_code()
            self.assertEqual(client.post(url, headers=headers, json={}).json(), {"key": code}, "no password yet")
            vault.set_password("mot de passe")
            for answer in (client.get(url, headers=headers), client.post(url, headers=headers, json={}),
                           client.post(url, headers=headers, json={"current": "mot de pass"})):
                self.assertEqual(answer.status_code, 403)
                self.assertNotIn(code[:7], answer.text)
            right = {"current": "mot de passe"}
            self.assertEqual(client.post(url, headers=headers, json=right).status_code, 409, "it is being replaced")
            vault._master = None
            vault.use_password("mot de passe")
            db_module.Database()
            self.assertTrue(vault.finish_renewal(self.captures, pause=0))
            self.assertEqual(client.post(url, headers=headers, json=right).json(), {"key": vault.recovery_code()})
            self.assertNotEqual(vault.recovery_code(), code)
            self.assertEqual(client.post(url, json={"current": "mot de passe"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
