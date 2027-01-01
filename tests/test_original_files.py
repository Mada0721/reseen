"""From a result back to the right file: renamed, moved, copied, replaced or swapped; and scans, read later."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "daemon")]

import _isolated
import embeddings
import find
import idle
import original_files
from config import config
from connectors import page_reader
from connectors.file_watcher import FileWatcherConnector
from connectors.page_reader import PageReader
from db import db
from ocr import OCRResult, ocr_engine
from original_files import apply_rights, details, locate
from privacy import privacy_engine
from test_pdf import pdf
from windows_ocr import make_word


def scan(path, *pages):
    """A PDF made of pictures only, as a scanner makes it. The shade of each page stands for its text."""
    from PIL import Image
    sheets = [Image.new("L", (850, 1100), shade) for shade in pages]
    sheets[0].save(path, "PDF", save_all=True, append_images=sheets[1:], resolution=100)


def reads(texts):
    """A reader that knows each page by its shade."""
    def extract(image):
        shade = image.convert("L").getpixel((image.width // 2, image.height // 2))
        text = texts[min(texts, key=lambda known: abs(known - shade))]
        words = [make_word(word, (10 + 90 * at, 40 * line, 90 + 90 * at, 40 * line + 20), line, image.size)
                 for line, words in enumerate(text.splitlines()) for at, word in enumerate(words.split())]
        return OCRResult(text, words, "windows")
    return patch.object(ocr_engine, "extract", side_effect=extract)


class Files(unittest.TestCase):
    def setUp(self):
        self.assertTrue(Path(db.path).resolve().is_relative_to(ROOT / "tests"))
        db.purge_all()
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-files-", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.folder, self.outside = Path(temp.name).resolve() / "papers", Path(temp.name).resolve() / "outside"
        self.folder.mkdir(), self.outside.mkdir()
        self.follow(self.folder)
        self.addCleanup(self.follow)
        self.embedded = []
        def vectors(parts):
            self.embedded += parts
            return [[1.] * embeddings.DIMENSIONS for _ in parts]
        for mock in (patch.object(embeddings, "embed_text", side_effect=lambda text: vectors([text])[0]),
                     patch.object(embeddings, "embed_batch", side_effect=vectors),
                     patch.object(find, "embed_text", return_value=None),
                     patch.object(idle, "at_rest", return_value=True)):
            mock.start()
            self.addCleanup(mock.stop)
        self.watcher = FileWatcherConnector([str(self.folder)])

    @staticmethod
    def follow(*folders):
        config.set("connector_file_watch_dirs", [str(folder) for folder in folders])

    def look(self, restarted=False):
        if restarted:
            self.watcher = FileWatcherConnector([str(self.folder)])
        self.watcher._scan(self.folder)

    def write(self, name, *words, folder=None):
        path = (folder or self.folder) / name
        path.write_bytes(pdf(["First page"], *[[word] for word in words]))
        return path

    def result(self, word):
        found, = find.answer(word, mode="text")
        return found

    def original(self, word):
        return locate(db.get_capture(self.result(word)["id"]))

    def count(self):
        with db.conn() as c:
            return c.execute("SELECT count(*) FROM captures WHERE is_private=0").fetchone()[0]


class BackToTheFile(Files):
    def test_the_file_and_its_page(self):
        path = self.write("report.pdf", "marigold")
        self.look()
        self.assertEqual(self.result("marigold")["page"], 2)
        found = self.original("marigold")
        self.assertEqual((found["state"], found["path"], found["opens"]), ("same", str(path), True))

    def test_renamed_moved_and_edited(self):
        path = self.write("report.pdf", "marigold")
        self.look()
        self.embedded.clear()
        first = self.result("marigold")["id"]
        (self.folder / "2026").mkdir()
        for look_first, name in ((False, "renamed.pdf"), (True, "2026/moved.pdf"), (True, "again.pdf")):
            path = path.rename(self.folder / name)
            with self.subTest(name=name):
                if look_first:
                    self.look(restarted=name == "again.pdf")
                self.assertEqual(self.original("marigold")["path"], str(path))
                self.assertEqual(self.result("marigold")["window_title"], f"{path.name} · p. 2")
        self.assertEqual((self.count(), self.result("marigold")["id"], self.embedded), (1, first, []))
        self.assertEqual(self.result("report")["id"], first)      # its former name still finds it
        path.write_bytes(pdf(["First page"], ["quokkaberry"]))
        self.assertEqual(self.original("marigold")["state"], "changed")
        self.look()
        self.assertEqual(self.original("quokkaberry")["state"], "same")

    def test_another_file_at_the_old_place_is_never_taken_for_it(self):
        path = self.write("report.pdf", "marigold")
        self.look()
        path.rename(self.outside / "report.pdf")
        self.write("report.pdf", "zephyrine")
        found = self.original("marigold")
        self.assertEqual((found["state"], found.get("path"), found["others"]), ("other", None, []))
        self.look()
        found = self.original("marigold")
        self.assertEqual([other["id"] for other in found["others"]], [self.result("zephyrine")["id"]])
        (self.folder / "report.pdf").unlink()
        self.assertEqual(self.original("marigold")["state"], "missing")

    def test_two_files_that_exchange_their_names(self):
        one, two = self.write("one.pdf", "marigold"), self.write("two.pdf", "zephyrine")
        self.look()
        one.rename(self.folder / "x"), two.rename(one), (self.folder / "x").rename(two)
        for looked in (False, True):
            with self.subTest(looked=looked):
                self.assertEqual(self.original("marigold")["path"], str(two))
                self.assertEqual(self.original("zephyrine")["path"], str(one))
                self.look()
        self.assertEqual(self.count(), 2)

    def test_saved_again_by_a_program_that_writes_a_new_file(self):
        path = self.write("report.pdf", "marigold")
        self.look()
        shutil.copyfile(path, self.outside / "new")
        os.replace(self.outside / "new", path)
        self.assertEqual(self.original("marigold")["state"], "same")
        self.look()
        self.assertEqual((self.count(), self.original("marigold")["state"]), (1, "same"))
        path = path.rename(self.folder / "after.pdf")   # its new number is known
        self.assertEqual(self.original("marigold")["path"], str(path))

    def test_a_copy_is_another_file(self):
        path = self.write("report.pdf", "marigold")
        self.look()
        shutil.copyfile(path, self.folder / "copy.pdf")
        self.look()
        self.assertEqual(self.count(), 2)
        self.assertEqual({locate(db.get_capture(row["id"]))["path"] for row in find.answer("marigold", mode="text")},
                         {str(path), str(self.folder / "copy.pdf")})

    def test_only_what_cannot_run_is_opened(self):
        for name in ("notes.txt", "page.html", "tool.py", "table.csv"):
            (self.folder / name).write_text("marigold " + name, encoding="utf-8")
        self.look()
        opens = {}
        for row in find.answer("marigold", mode="text"):
            found = locate(db.get_capture(row["id"]))
            opens[Path(found["path"]).name] = found["opens"]
        self.assertEqual(opens, {"notes.txt": True, "page.html": False, "tool.py": False, "table.csv": False})
        for path in ("\\\\server\\share\\a.pdf", "\\\\?\\C:\\a.pdf", str(self.folder / "a.txt:b.exe"), "C:a.pdf", "a.pdf", "/a.pdf"):
            self.assertFalse(original_files.on_this_computer(path), path)
        self.assertFalse(original_files.followed(str(self.folder / ".." / "outside" / "a.pdf")))
        self.assertFalse(original_files.followed(str(self.folder) + "-other\\a.pdf"))


class NothingForbidden(Files):
    def test_a_folder_no_longer_followed(self):
        self.write("report.pdf", "marigold")
        self.look()
        capture = db.get_capture(self.result("marigold")["id"])
        self.follow(self.outside)
        self.assertEqual(locate(capture), {"state": ""})     # at once, even before the results leave
        self.assertEqual(apply_rights(), 1)
        self.assertEqual(find.answer("marigold", mode="text"), [])
        self.assertEqual(locate(db.get_capture(capture["id"])), {"state": ""})
        self.follow(self.folder)
        apply_rights()
        self.assertEqual(self.original("marigold")["state"], "same")

    def test_the_running_service_notices_it(self):
        self.write("report.pdf", "marigold")
        self.look()
        self.watcher.follow_settings = True
        self.assertFalse(self.watcher._folders_changed())
        self.follow()
        self.assertTrue(self.watcher._folders_changed())
        self.assertEqual((find.answer("marigold", mode="text"), self.watcher.watch_dirs), ([], []))

    def test_a_deleted_result_does_not_come_back_under_another_name(self):
        path = self.write("report.pdf", "marigold")
        self.look()
        db.delete_capture(self.result("marigold")["id"])
        path = path.rename(self.folder / "other.pdf")
        for restarted in (False, True):
            self.look(restarted)
            self.assertEqual(find.answer("marigold", mode="text"), [])

    def test_an_expired_result_does_not_come_back_under_another_name(self):
        path = self.write("report.pdf", "marigold")
        self.look()
        with db.conn() as c:
            c.execute("UPDATE captures SET timestamp=1000")
        db.delete_old_captures(30)
        path.rename(self.folder / "other.pdf")
        self.look(restarted=True)
        self.assertEqual(self.count(), 0)

    def test_a_file_moved_out_or_to_an_excluded_name_is_not_followed(self):
        path = self.write("report.pdf", "marigold")
        self.look()
        moved = path.rename(self.outside / "report.pdf")
        self.assertEqual(self.original("marigold"), {"state": "missing", "others": []})
        db.add_privacy_zone("keyword", "calabashed")
        self.addCleanup(lambda: [db.remove_privacy_zone(zone["id"]) for zone in db.get_privacy_zones()])
        moved.rename(self.folder / "calabashed.pdf")
        self.look()
        self.assertEqual(self.original("marigold")["state"], "missing")
        self.assertEqual(find.answer("calabashed", mode="text"), [])


class Scans(Files):
    TEXTS = {250: "A quiet page", 200: "The marigold contract", 150: "Le devis du menuisier zephyrine", 100: "password: Tr0ub4dor&3x\nthe quokkaberry clause"}

    def read(self, limit=50):
        while limit and self.watcher.reader.step():
            limit -= 1

    def test_a_scan_is_found_by_its_name_then_by_each_page(self):
        scan(self.folder / "lease.pdf", 250, 200, 150)
        with reads(self.TEXTS) as extract:
            self.look()
            self.assertEqual(details(db.get_capture(self.result("lease")["id"]))["pages_to_read"], [1, 2, 3])
            self.assertEqual(extract.call_count, 0)
            self.read(2)
            self.assertEqual(self.result("marigold")["page"], 2)          # before the end of the document
            self.assertEqual(find.answer("zephyrine", mode="text"), [])
            self.look(restarted=True)                                       # what was read stays read
            self.read()
            self.assertEqual(extract.call_count, 3)
            row = self.result("zephyrine")
            self.assertEqual((row["page"], row["window_title"]), (3, "lease.pdf · p. 3"))
            self.assertEqual(details(db.get_capture(row["id"]))["pages_to_read"], [])
            (self.folder / "lease.pdf").rename(self.folder / "signed.pdf")
            self.look(restarted=True)
            self.read()
            self.assertEqual((extract.call_count, self.count()), (3, 1))
            self.assertEqual(self.original("zephyrine")["path"], str(self.folder / "signed.pdf"))

    def test_a_secret_is_masked_and_an_excluded_word_takes_the_document_away(self):
        scan(self.folder / "lease.pdf", 200, 100)
        with reads(self.TEXTS):
            self.look()
            self.read()
        text = db.get_capture(self.result("marigold")["id"])["ocr_text"]
        self.assertNotIn("Tr0ub4dor", text)
        self.assertIn("quokkaberry", text)
        db.add_privacy_zone("keyword", "menuisier")
        self.addCleanup(lambda: [db.remove_privacy_zone(zone["id"]) for zone in db.get_privacy_zones()])
        scan(self.folder / "quote.pdf", 200, 150)
        with reads(self.TEXTS):
            self.look()
            self.read()
            self.look(restarted=True)
            self.read()
        self.assertEqual(find.answer("quote", mode="text"), [])

    def test_pages_beyond_the_limit_or_unreadable_are_said_unread(self):
        scan(self.folder / "book.pdf", 250, 200, 150)
        with reads(self.TEXTS), patch("connectors.file_watcher.MAX_PAGES", 2), \
                patch.object(page_reader, "render", side_effect=[ValueError(), page_reader.render(self.folder / "book.pdf", 2)]):
            self.look()
            self.read()
        known = details(db.get_capture(self.result("marigold")["id"]))
        self.assertEqual((known["pages_to_read"], known["pages_left_out"]), ([], 2))

    def test_the_text_of_the_other_pages_and_their_vectors_stay(self):
        from PIL import Image
        import pypdfium2
        self.write("mixed.pdf", "marigold " + "a long enough page " * 3)
        scan(self.outside / "sheet.pdf", 150)
        document = pypdfium2.PdfDocument(str(self.folder / "mixed.pdf"))
        document.import_pages(pypdfium2.PdfDocument(str(self.outside / "sheet.pdf")), index=0)
        document.save(str(self.folder / "both.pdf"))
        document.close()
        (self.folder / "mixed.pdf").unlink()
        with reads(self.TEXTS):
            self.look()
            self.assertEqual(self.result("marigold")["page"], 3)
            self.embedded.clear()
            self.read()
        self.assertEqual((self.result("marigold")["page"], self.result("zephyrine")["page"], self.embedded), (3, 1, []))
        with db.conn() as c:
            ready = {row[0][:6]: row[1] for row in c.execute("SELECT chunk_text, length(vector) FROM embedding_chunks e "
                                                            "LEFT JOIN text_vectors v ON v.capture_id=e.capture_id AND v.part=e.id")}
        self.assertIsNone(ready.pop("Le dev"))      # computed later, when the computer rests
        self.assertTrue(all(ready.values()), ready)

    def test_a_document_read_by_an_earlier_version_is_completed_and_not_doubled(self):
        scan(self.folder / "lease.pdf", 200, 150)
        path = str(self.folder / "lease.pdf")
        old = {"file_path": path, "file_mtime": int(os.stat(path).st_mtime), "app_name": "FileSystem", "title": "lease.pdf", "source_type": "file"}
        first = self.watcher.ingest("A stamp\f", old)
        known = locate(db.get_capture(first))
        self.assertEqual((known["state"], known["opens"]), ("same", False))      # its identity was never checked
        with patch.object(self.watcher, "_read_pdf", return_value=("A stamp\f", [2])), reads(self.TEXTS):
            self.look()
            self.read()
        self.assertEqual((self.count(), self.result("zephyrine")["id"], self.original("stamp")["opens"]), (1, first, True))

    def test_a_picture_is_kept_for_its_text_and_read_once(self):
        from PIL import Image
        for name, shade in (("poster.png", 150), ("cat.jpg", 40)):
            Image.new("L", (600, 400), shade).save(self.folder / name)
        with reads({150: self.TEXTS[150], 40: ""}) as extract:
            for _ in range(2):
                self.look(restarted=True)
                self.read()
            self.assertEqual((extract.call_count, self.count()), (2, 1))
        self.assertEqual(self.original("zephyrine")["opens"], True)

    def test_it_waits_for_rest_and_stops_when_asked(self):
        reader = PageReader(None)
        for busy in (patch.object(idle, "at_rest", return_value=False), patch.object(privacy_engine, "_private_mode", True)):
            with busy:
                self.assertFalse(reader._may_read())
        self.assertTrue(reader._may_read())
        reader.stop()
        self.assertFalse(reader._may_read())

    def test_private_mode_during_the_reading_keeps_nothing_and_loses_no_page(self):
        scan(self.folder / "lease.pdf", 200, 150)
        with reads(self.TEXTS):
            self.look()
            with patch.object(privacy_engine, "_private_mode", True):
                self.read(1)
            self.assertEqual(find.answer("marigold", mode="text"), [])
            self.read()
        self.assertTrue(self.result("marigold"))


if __name__ == "__main__":
    unittest.main()
