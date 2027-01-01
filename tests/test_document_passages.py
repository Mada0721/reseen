"""Real file extraction, scoped passage retrieval and document lifecycle."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "daemon")]

import _isolated
import embeddings
import find
from connectors.file_watcher import FileWatcherConnector
from db import db
from document_passages import MAX_PASSAGES, slices
from privacy import privacy_engine
from test_pdf import pdf


class DocumentPassages(unittest.TestCase):
    def setUp(self):
        self.assertTrue(Path(db.path).resolve().is_relative_to(ROOT / "tests"))
        db.purge_all()
        folder = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.watcher = FileWatcherConnector([str(self.folder)])
        for mock in (patch.object(embeddings, "embed_text", return_value=[1., 0.]),
                     patch.object(embeddings, "embed_batch", side_effect=lambda parts: [
                         [0., 1.] if "aqueduc" in s else [1., 0.] for s in parts]),
                     patch.object(find, "embed_text", return_value=[0., 1.])):
            mock.start()
            self.addCleanup(mock.stop)

    def index(self):
        path = self.folder / "rapport.pdf"
        path.write_bytes(pdf(["Budget du chantier", *["Une tres longue introduction " * 2] * 40],
                             [], ["Budget et rénovation de l'aqueduc romain"]))
        os.utime(path, (100, 100))
        self.watcher._scan(self.folder)
        return path

    def test_page_and_unicode_while_original_is_intact(self):
        self.index()
        row, = find.answer("budget renovation", mode="text")
        self.assertEqual(row["window_title"], "rapport.pdf · p. 3")
        self.assertIn("aqueduc", row["ocr_text"])
        self.assertNotIn("introduction", row["ocr_text"])
        original = db.get_capture(row["id"])
        self.assertIn("introduction", original["ocr_text"])
        self.assertGreaterEqual(original["timestamp"], time.time() - 60)

    def test_deep_semantic_hit_and_limits(self):
        self.index()
        row, = find.answer("ouvrage hydraulique", mode="semantic")
        self.assertEqual(row["window_title"], "rapport.pdf · p. 3")
        self.assertIn("aqueduc", row["ocr_text"])
        for limits in ({"allowed_ids": []}, {"allowed_ids": [row["id"] + 1]},
                       {"allowed_source_types": ["screen"]}, {"start_ts": row["timestamp"] + 1},
                       {"end_ts": row["timestamp"] - 1}, {"app_filter": "other"}):
            self.assertEqual(db.semantic_search([0., 1.], **limits), [])
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (row["id"],))
        self.assertEqual(db.semantic_search([0., 1.]), [])

    def test_same_prefix_different_paths_deleted_version_and_change(self):
        path = self.index()
        other = self.folder / "copy"
        other.mkdir()
        (other / path.name).write_bytes(path.read_bytes())
        self.watcher._scan(self.folder)
        first, second = find.answer("aqueduc", mode="text")
        db.delete_capture(first["id"])
        with db.conn() as c:
            self.assertFalse(c.execute("SELECT 1 FROM embedding_chunks WHERE capture_id=?", (first["id"],)).fetchone())
        FileWatcherConnector([str(self.folder)])._scan(self.folder)
        survivor, = find.answer("aqueduc", mode="text")
        self.assertEqual(survivor["id"], second["id"])
        path.write_bytes(pdf(["Budget du chantier", *["Une tres longue introduction " * 2] * 40],
                             [], ["modification tardive"]))
        os.utime(path, (100, 100))
        self.watcher._scan(self.folder)
        self.assertTrue(find.answer("tardive", mode="text"))

    def test_privacy_applies_before_splitting_and_pause_is_retryable(self):
        (self.folder / "secret.pdf").write_bytes(pdf(["public sentence"], ["password = unsafeSecret682"]))
        (self.folder / "notes.txt").write_text("aigrette", encoding="utf-8")
        with patch.object(privacy_engine, "_private_mode", True):
            self.watcher._scan(self.folder)
        self.assertEqual(db.get_stats()["total_captures"], 0)
        self.watcher._scan(self.folder)
        self.assertEqual(db.get_stats()["total_captures"], 1)
        self.assertTrue(find.answer("aigrette", mode="text"))

    def test_bounded_sampling_keeps_final_page(self):
        text = "\f".join(str(i) for i in range(5000))
        chunks = slices(text)
        self.assertEqual(len(chunks), MAX_PASSAGES)
        self.assertEqual(chunks[0], (0, "0"))
        self.assertEqual(chunks[-1], (len(text) - 4, "4999"))


if __name__ == "__main__":
    unittest.main()
