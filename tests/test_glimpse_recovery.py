"""Replay synthetic recommendations through the extension, ingestion and local text search."""
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from test_recall import ROOT, WithMemory, db_module, find, recall
from api.routes import captures
from api.routes.ingest import IngestRequest, ingest
import embeddings


class Recovery(WithMemory):
    def test_unopened_feed_items(self):
        fixture = ROOT / "browser-extension" / "tests" / "recovery-fixture.js"
        result = subprocess.run(["node", str(fixture)], capture_output=True, check=True,
                                encoding="utf-8", timeout=30)
        rows = json.loads(result.stdout)
        self.assertEqual(len({row["url"] for row in rows}), 100)
        self.assertEqual(sum(row["offline"] for row in rows), 20)
        request = SimpleNamespace(state=SimpleNamespace(auth_role="ingest"))
        with patch.object(db_module, "db", self.db), patch.object(embeddings, "embed_text", return_value=None), \
                patch.object(embeddings, "embed_chunks", return_value=[]):
            for row in rows:
                self.assertEqual(row["attempts"], 1 + row["offline"], row["url"])
                self.assertEqual(len(row["documents"]), 1, row["url"])
                document = IngestRequest(**row["documents"][0])
                self.assertEqual(document.url, row["url"])
                self.assertTrue(ingest(document, request)["ok"], row["url"])
            # A worker with no session cache replays the last save after losing the reply.
            ingest(document, request)
        with self.db.conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0], 100)
        selected = []
        for row in rows:
            hits, _ = find.by_words(row["clue"], "text", 5)
            self.assertIn(row["url"], [hit["url"] for hit in hits[:5]], row["clue"])
            match = next(hit for hit in hits[:5] if hit["url"] == row["url"])
            with patch.object(captures, "db", self.db):
                selected.append(captures.get_capture(match["id"]))
            metadata = json.loads(selected[-1]["source_metadata"])
            self.assertEqual(metadata["exposure"], row["kind"])
            self.assertTrue(metadata["item_key"].startswith("x:" if row["kind"] == "post" else "youtube:"))
            self.assertEqual(metadata["text_bounds_css"]["left"], 10)
            self.assertFalse(recall.seen(row["url"], now=1767200000)["seen"])

        # Stop just before the OS would navigate. No web request, no expected URLs sent to the UI.
        renderer = ROOT / "ui" / "tests" / "reopen.js"
        result = subprocess.run(["node", str(renderer)], input=json.dumps(selected), capture_output=True,
                                encoding="utf-8", check=True, timeout=30)
        self.assertEqual(json.loads(result.stdout), [row["url"] for row in rows])
        self.db.delete_capture(selected[-1]["id"])
        hits, _ = find.by_words(rows[-1]["clue"], "text", 5)
        self.assertNotIn(rows[-1]["url"], [hit["url"] for hit in hits])
