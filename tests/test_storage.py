"""Storage limit, "forever" retention, and settings that really exist."""
import io
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "daemon"))
_IMPORT_DATA = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
os.environ["RESEEN_DATA"] = _IMPORT_DATA.name

import config as config_module
import db as db_module
import main
import picture_files
import storage
import vault
from vault import read_picture
from PIL import Image, ImageDraw
from api.routes import captures as capture_routes


class StorageLimit(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.captures = self.root / "captures"
        self.captures.mkdir()
        for target, name, value in ((db_module, "DB_PATH", self.root / "memory.db"),
                                    (db_module, "CAPTURES_DIR", self.captures)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.db = db_module.Database()
        for target, name, value in ((storage, "db", self.db), (storage, "DATA_DIR", self.captures),
                                    (main, "db", self.db)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add(self, name, timestamp, image=1000, thumbnail=100):
        paths = []
        for suffix, size in (("", image), ("_thumb", thumbnail)):
            path = self.captures / f"{name}{suffix}.webp"
            path.write_bytes(b"x" * size)
            paths.append(str(path))
        return self.db.insert_capture({"timestamp": timestamp, "ocr_text": f"texte {name}", "image_hash": name,
                                       "image_path": paths[0], "thumbnail_path": paths[1]})

    def limit(self, size):
        return patch.dict(storage.config._data, {"max_storage_gb": size / storage.GB})

    def files(self):
        return sorted(path.stem for path in self.captures.iterdir())

    def provisional(self, name, noisy=True):
        img = Image.new("RGB", (900, 500), "white")
        if noisy:
            img = Image.effect_noise(img.size, 60).convert("RGB")
        ImageDraw.Draw(img).rectangle((100, 100, 300, 200), fill="black")   # masked by the shield
        with patch.object(picture_files, "CAPTURES_DIR", self.captures):
            path = str(picture_files.save(img, name))
        return img, path, self.db.insert_capture({"timestamp": 1, "ocr_text": name, "image_hash": name,
                                                  "image_path": path, "thumbnail_path": ""})

    def test_a_picture_is_exact_then_replaced_by_a_smaller_one(self):
        img, path, capture = self.provisional("a")
        with Image.open(io.BytesIO(read_picture(path))) as first:
            self.assertEqual(first.convert("RGB").tobytes(), img.tobytes())
        size = os.path.getsize(path)
        packer = picture_files.Packer()
        with patch.object(picture_files, "db", self.db):
            self.assertEqual((packer.step(), packer.step()), (1, 0))
        self.assertEqual([p.name for p in self.captures.iterdir()], ["a.avif"])
        final = self.db.get_capture(capture)["image_path"]
        self.assertLess(os.path.getsize(final), size)
        with Image.open(io.BytesIO(read_picture(final))) as last:
            self.assertEqual(last.size, img.size)
            self.assertLess(max(last.convert("RGB").getpixel((200, 150))), 12)
        with patch.object(capture_routes, "db", self.db):
            self.assertEqual(capture_routes.get_capture_image(capture).media_type, "image/avif")

    def test_a_flat_picture_stays_without_loss(self):
        img, _, capture = self.provisional("flat", noisy=False)
        with patch.object(picture_files, "db", self.db):
            picture_files.Packer().step()
        final = self.db.get_capture(capture)["image_path"]
        self.assertTrue(final.endswith("flat.webp"))
        with Image.open(io.BytesIO(read_picture(final))) as last:
            self.assertEqual(last.convert("RGB").tobytes(), img.tobytes())

    def test_a_capture_deleted_meanwhile_leaves_no_file(self):
        _, path, capture = self.provisional("gone")
        content = Path(path).read_bytes()
        self.db.delete_capture(capture)
        Path(path).write_bytes(content)   # still open elsewhere when the capture was deleted
        with patch.object(picture_files, "db", self.db):
            self.assertFalse(picture_files.pack(path))
        self.assertEqual([p.name for p in self.captures.iterdir() if p.suffix == ".avif"], [])

    def test_a_damaged_picture_does_not_block_the_next_one(self):
        _, broken, first = self.provisional("broken")
        Path(broken).write_bytes(b"not a picture")
        _, _, second = self.provisional("fine")
        packer = picture_files.Packer()
        with patch.object(picture_files, "db", self.db), self.assertLogs("reseen.pictures", "WARNING"):
            packer.step()
            packer.step()
            self.assertEqual(packer.step(), 0)
        self.assertEqual(self.db.get_capture(first)["image_path"], broken)
        self.assertTrue(self.db.get_capture(second)["image_path"].endswith("fine.avif"))

    def traces(self, word):
        return sum(path.read_bytes().lower().count(word.encode())
                   for path in self.root.rglob("*") if path.is_file())

    def remember(self, word):
        capture = self.db.insert_capture({
            "timestamp": 5, "app_name": "chrome", "window_title": f"Titre {word}", "url": f"https://{word}.example",
            "ocr_text": f"texte {word} " * 20, "image_hash": word, "tags": [word]})
        self.db.insert_chunks(capture, [{"chunk_idx": 0, "chunk_text": f"partie {word}"}])
        # Simulate records left by older versions and verify cascade cleanup.
        with self.db.conn() as c:
            for kind, value in (("person", f"Nom {word}"), ("x", "commun")):
                c.execute("INSERT OR IGNORE INTO entities(type,value) VALUES (?,?)", (kind, value))
                c.execute("INSERT INTO capture_entities SELECT ?,id FROM entities WHERE value=?", (capture, value))
        return capture

    def without_encryption(self):
        """What is overwritten can only be seen in a readable file."""
        self.enterContext(patch.object(vault, "encrypt_database", return_value=False))
        self.enterContext(patch.object(vault, "connect", vault.sqlite3.connect))
        for path in self.root.glob("memory.db*"):
            path.unlink()
        self.db.__init__()

    def test_deleted_words_are_nowhere_in_the_files(self):
        self.without_encryption()
        gone, _ = self.remember("zorglub"), self.remember("gardemoi")
        self.assertGreater(self.traces("zorglub"), 0)
        self.db.delete_capture(gone)
        self.assertEqual(self.traces("zorglub"), 0)
        self.assertGreater(self.traces("gardemoi"), 0)
        with self.db.conn() as c:
            self.assertEqual({r[0] for r in c.execute("SELECT value FROM entities")}, {"Nom gardemoi", "commun"})
        self.db.insert_clipboard({"content": "copie presse", "timestamp": 5})
        self.db.delete_old_clipboard(1)
        self.assertEqual(self.traces("presse"), 0)
        self.db.delete_old_captures(1)
        self.assertEqual(self.traces("gardemoi"), 0)

    def test_deleting_everything_leaves_no_word(self):
        self.without_encryption()
        for number in range(12):
            self.remember(f"zorglub{number}")
        self.db.purge_all()
        self.assertEqual(self.traces("zorglub"), 0)
        with self.db.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM entities").fetchone()[0], 0)

    def test_what_earlier_versions_left_goes_at_the_first_start(self):
        self.without_encryption()
        with self.db.conn() as c:
            c.execute("DELETE FROM settings WHERE key='no_trace'")
            c.execute("INSERT INTO entities(type,value) VALUES('person','Ancien zorglub')")
        db_module.Database()
        self.assertEqual(self.traces("zorglub"), 0)

    def test_only_old_files_without_a_capture_are_removed(self):
        self.add("kept", 1)
        for name in ("lost.webp", "fresh.avif", "notes.txt"):
            (self.captures / name).write_bytes(b"x")
        for name in ("lost.webp", "notes.txt", "kept.webp"):
            os.utime(self.captures / name, (1, 1))
        self.assertEqual(self.db.remove_unused_files(), 1)
        self.assertEqual(sorted(p.name for p in self.captures.iterdir()),
                         ["fresh.avif", "kept.webp", "kept_thumb.webp", "notes.txt"])

    def test_quality_never_goes_below_readable(self):
        for asked, used in ((20, 45), (60, 60), (100, 95), ("x", 45), (None, 45)):
            with patch.dict(storage.config._data, {"image_quality": asked}):
                self.assertEqual(picture_files.quality(), used)

    def test_under_the_limit_nothing_is_touched(self):
        self.add("a", 1)
        with self.limit(1100):
            self.assertEqual(storage.enforce_limit(), 0)
        self.assertEqual(self.files(), ["a", "a_thumb"])

    def test_the_oldest_full_images_go_first_and_text_stays(self):
        # Inserted out of order: age decides, not the row number.
        newest, oldest, middle = self.add("c", 300), self.add("a", 100), self.add("b", 200)
        with self.limit(2500):
            self.assertEqual(storage.enforce_limit(), 1000)
            self.assertEqual(storage.enforce_limit(), 0)
        self.assertEqual(self.files(), ["a_thumb", "b", "b_thumb", "c", "c_thumb"])
        self.assertEqual(self.db.get_capture(oldest)["image_path"], "")
        self.assertTrue(self.db.get_capture(middle)["image_path"])
        self.assertEqual({row["id"] for row in self.db.search_fts("texte")}, {newest, oldest, middle})
        self.assertTrue(all(row["has_image"] for row in self.db.get_moments(0, 400)))

    def test_thumbnails_go_last_and_no_capture_is_ever_deleted(self):
        self.add("a", 100)
        self.add("b", 200)
        with self.limit(150):
            self.assertEqual(storage.enforce_limit(), 2100)
        self.assertEqual(self.files(), ["b_thumb"])
        self.assertEqual(self.db.get_stats()["total_captures"], 2)

    def test_more_files_than_one_deletion_batch(self):
        for index in range(1100):
            self.add(f"n{index}", index, 10, 0)
        with self.limit(100):
            self.assertGreaterEqual(storage.enforce_limit(), 10900)
        self.assertLessEqual(storage.used_bytes(), 100)

    def test_a_file_outside_the_capture_folder_is_never_removed(self):
        outside = self.root / "outside.webp"
        outside.write_bytes(b"x" * 1000)
        self.db.insert_capture({"timestamp": 1, "image_hash": "o", "image_path": str(outside)})
        self.assertEqual(self.db.drop_oldest_files("image_path", 500), 0)
        self.assertTrue(outside.is_file())

    def test_an_unusable_limit_removes_nothing(self):
        self.add("a", 1)
        for value in (0, -1, None, "abc", float("nan")):
            with patch.dict(storage.config._data, {"max_storage_gb": value}):
                self.assertEqual(storage.enforce_limit(), 0, value)

    def test_forever_keeps_everything(self):
        self.add("a", 100)
        with self.db.conn() as c:
            c.execute("INSERT INTO clipboard_entries(timestamp,content) VALUES (100,'x')")
        with patch.dict(main.config._data, {"retention_days": 0, "auto_purge": True}):
            main.run_maintenance()
        self.db.delete_old_captures(0)
        self.db.delete_old_clipboard(0)
        self.assertEqual(self.db.get_stats()["total_captures"], 1)
        with self.db.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM clipboard_entries").fetchone()[0], 1)
        with patch.dict(main.config._data, {"retention_days": 30, "auto_purge": True}):
            main.run_maintenance()
        self.assertEqual(self.db.get_stats()["total_captures"], 0)

    def test_every_setting_shown_exists(self):
        html = (ROOT / "ui" / "src" / "settings.html").read_text(encoding="utf-8")
        shown = set(re.findall(r'data-key="([a-z_]+)"', html))
        self.assertGreater(len(shown), 10)
        self.assertEqual(shown - set(config_module.DEFAULTS), set())


class DayTests(unittest.TestCase):
    def test_a_day_starts_at_midnight_on_this_computer(self):
        from datetime import datetime
        from sessions import day_start
        now = datetime(2026, 3, 29, 23, 30).timestamp()  # clocks change that day in Europe
        self.assertEqual(datetime.fromtimestamp(day_start(now)), datetime(2026, 3, 29))
        self.assertEqual(datetime.fromtimestamp(day_start(day_start(now) - 1)), datetime(2026, 3, 28))


if __name__ == "__main__":
    unittest.main()
