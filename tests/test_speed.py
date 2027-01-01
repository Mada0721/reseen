"""What makes the search quick must never change what it finds, nor show what is private."""
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import _isolated  # noqa: F401
sys.path.insert(0, str(ROOT / "daemon"))

import numpy as np

import compact_vectors
import db as db_module
import embeddings
import find
import vector_upkeep
from compact_vectors import CompactVectors, pack
from db import db, encode_vector

SIDE = embeddings.DIMENSIONS


def towards(*axes):
    vector = np.zeros(SIDE, np.float32)
    for weight, axis in enumerate(reversed(axes), 1):
        vector[axis] = weight
    return (vector / np.linalg.norm(vector)).tolist()


class SmallVectors(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(4)
        subjects = rng.standard_normal((60, SIDE))   # pages gather around subjects, as real ones do
        self.exact = (subjects[rng.integers(0, 60, 9000)] + rng.standard_normal((9000, SIDE))).astype(np.float32)
        self.exact /= np.linalg.norm(self.exact, axis=1, keepdims=True)
        self.table = CompactVectors(SIDE, len(self.exact))
        self.table.write(0, [pack(row * 3) for row in self.exact])   # any length: only the direction counts

    def test_a_byte_for_each_dimension_says_the_same(self):
        rows = np.arange(len(self.exact))
        for query in self.exact[:20]:
            chosen, scores = self.table.nearest(rows, query)
            self.assertLess(np.abs(scores - self.exact @ query).max(), .004)

    def test_the_first_look_loses_none_of_the_best(self):
        rows = np.arange(0, len(self.exact), 2)
        with patch.multiple(compact_vectors, EXACT=1000, AT_LEAST=800):
            for query in self.exact[:20]:
                chosen, _ = self.table.nearest(rows, query, most=100)
                self.assertEqual(len(chosen), 100)
                self.assertFalse(np.any(chosen % 2), "only among the rows that are allowed")
                best = rows[np.argsort(-(self.exact[rows] @ query))[:20]]
                self.assertTrue(set(best.tolist()) <= set(chosen.tolist()))

    def test_an_empty_vector_is_like_nothing(self):
        table = CompactVectors(SIDE, 2)
        table.write(0, [pack(np.zeros(SIDE)), pack(self.exact[0])])
        self.assertEqual(table.nearest(np.arange(2), self.exact[0], least=.3)[0].tolist(), [1])


class Memory(unittest.TestCase):
    def setUp(self):
        db.__init__()
        db.purge_all()
        self.count = 0

    def add(self, title, vector=None, text="garden", source="screen", **more):
        self.count += 1
        return db.insert_capture({"timestamp": int(time.time()) - self.count, "app_name": "word", "window_title": title,
                                  "image_hash": f"{self.id()}{self.count}", "ocr_text": text, "embedding": vector, "source": source, **more})

    def near(self, vector, **limits):
        return [row["id"] for row in db.semantic_search(vector, **limits)]


class Models(Memory):
    """P11.4: vectors of two models never meet."""

    def test_another_model_of_the_same_size_is_never_compared_and_words_go_on(self):
        page, hidden = self.add("One", towards(0)), self.add("Two", towards(0))
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (hidden,))
        self.assertEqual(self.near(towards(0)), [page])
        seen = []

        def other_model(texts):
            # In the middle of the change, what is not ready yet is still found by its words.
            seen.append(self.near(towards(5)))
            with patch.object(find, "embed_text", return_value=towards(5)):
                self.assertEqual([row["id"] for row in find.by_words("garden")[0]], [page])
            return [towards(5)] * len(texts)

        with patch.object(embeddings, "VECTORS", "another@2"), patch.object(embeddings, "embed_batch", side_effect=other_model):
            self.assertEqual(self.near(towards(0)), [])
            self.assertEqual(vector_upkeep.run(db, 0), 2)
            self.assertEqual(vector_upkeep.run(db, 0), 0)
            self.assertEqual(self.near(towards(5)), [page])
        self.assertEqual(seen, [[]])
        self.assertEqual(self.near(towards(5)), [], "the first model must not read the vectors of the second")

    def test_the_vectors_of_earlier_versions_are_found_then_made_small(self):
        page, file = self.add("One"), self.add("File", source="file", _file_chunks=[(0, "garden", None)])
        with db.conn() as c:
            c.execute("UPDATE captures SET embedding=? WHERE id=?", (encode_vector(towards(1)), page))
            c.execute("UPDATE embedding_chunks SET embedding=?", (encode_vector(towards(2)),))
        db.forget_vectors()
        with patch.object(embeddings, "embed_batch", return_value=[None]):
            before = self.near(towards(1)), self.near(towards(2))
            self.assertEqual((before[0][0], before[1][0]), (page, file))
            vector_upkeep.run(db, 0)
            with db.conn() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM text_vectors").fetchone()[0], 2)
            db.forget_vectors()
            self.assertEqual((self.near(towards(1)), self.near(towards(2))), before)
        with patch.object(embeddings, "VECTORS", "another@2"):
            self.assertEqual(self.near(towards(1)), [])

    def test_a_vector_leaves_with_its_page_and_with_its_part(self):
        page = self.add("One", towards(0))
        db.insert_chunks(page, [{"chunk_idx": 0, "chunk_text": "first", "embedding": towards(0)}])
        db.insert_chunks(page, [{"chunk_idx": 0, "chunk_text": "second", "embedding": towards(1)}])
        self.assertEqual([row["chunk_text"] for row in db.search_chunks(towards(0))], ["second"])

        def kept():
            with db.conn() as c:
                return c.execute("SELECT count(*) FROM text_vectors").fetchone()[0]
        self.assertEqual(kept(), 2)
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (page,))
        self.assertEqual(db.search_chunks(towards(1)), [])
        db.delete_capture(page)
        self.assertEqual(kept(), 0)


class Quick(Memory):
    def test_words_answer_while_the_vectors_are_being_read(self):
        page = self.add("One", towards(0))
        far = self.add("Other", towards(0), text="nothing")
        db.forget_vectors()
        go, real = threading.Event(), db.vectors._read
        with patch.object(db.vectors, "_read", side_effect=lambda *a: go.wait(20) and real(*a)), \
                patch.object(find, "embed_text", return_value=towards(0)), patch.object(find, "PATIENCE", .05):
            self.assertEqual([row["id"] for row in find.by_words("garden")[0]], [page])
            go.set()
            db.vectors._loading.join(20)
            self.assertEqual([row["id"] for row in find.by_words("garden")[0]], [page, far])

    def test_a_word_found_everywhere_keeps_the_page_named_after_it_and_the_latest(self):
        named = self.add("Garden", text="menu " * 50)
        secret = self.add("Garden", text="secret")
        many = [self.add(f"Page {i}", text="garden " * (1 + i % 5)) for i in range(60)]
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (secret,))
        with patch.multiple(db_module, LATEST=20, MANY=10):
            found = [row["id"] for row in db.search_fts('"garden"', 1, pages=True)]
            self.assertEqual(found, [named])
            found = [row["id"] for row in db.search_fts('"garden"', 100, pages=True)]
            self.assertEqual(set(found), {named, *many}, "asking for all of them still finds all of them")
            self.assertEqual([row["id"] for row in db.search_fts('"garden"', 5, allowed_ids=[many[0]])], [many[0]])
            self.assertEqual(db.search_fts('"garden"', 5, allowed_source_types=["email"]), [])

    def test_a_connection_kept_for_the_next_question_sees_what_changed(self):
        self.addCleanup(lambda: (setattr(db, "readers", 0), db._close_readers()))
        db.readers = 2
        page = self.add("One")
        ask = lambda: [row["id"] for row in db.search_fts('"garden"')]
        self.assertEqual(ask(), [page])
        first = db._readers[0][1]
        other = self.add("Two")
        self.assertEqual(set(ask()), {page, other})
        self.assertIs(db._readers[0][1], first)
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (other,))
        self.assertEqual(ask(), [page])
        db.delete_capture(page)
        self.assertEqual(db._readers, [], "nothing erased stays in the memory of a connection")
        self.assertEqual(ask(), [])
        with self.assertRaises(ZeroDivisionError), db.reading():
            1 / 0
        self.assertEqual(len(db._readers), 0)

    def test_unused_connections_are_closed(self):
        self.addCleanup(lambda: (setattr(db, "readers", 0), db._close_readers()))
        db.readers = 1
        with patch.object(db_module, "READING_S", .1):
            db.search_fts('"garden"')
            end = time.monotonic() + 10
            while db._readers and time.monotonic() < end:
                time.sleep(.05)
        self.assertEqual(db._readers, [])

    def test_the_counts_leave_the_private_pages_out(self):
        for i in range(3):
            self.add(f"Page {i}")
        secret = self.add("Diary", app_name="diary")
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (secret,))
        stats = db.get_stats()
        self.assertEqual((stats["total_captures"], stats["top_apps"]), (4, [{"app_name": "word", "cnt": 3}]))

    def test_the_first_part_of_a_page_costs_nothing_more(self):
        words = " ".join(f"garden{i}" for i in range(900))
        page = self.add("One", towards(0), text=words)
        hidden = self.add("Two", towards(0), text="other " + words)
        from embeddings import split_chunks
        for key, text in ((page, words), (hidden, "other " + words)):
            db.insert_chunks(key, [{"chunk_idx": i, "chunk_text": part} for i, part in enumerate(split_chunks(text))])
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (hidden,))
        read = []
        with patch.object(embeddings, "embed_batch", side_effect=lambda texts: read.extend(texts) or [towards(3)] * len(texts)):
            vector_upkeep.run(db, 0)
        self.assertEqual(len(read), 4)   # the two others of each page
        self.assertFalse([text for text in read if text.startswith(("garden0 ", "other "))])
        found = db.search_chunks(towards(0))
        self.assertEqual(found[0]["capture_id"], page)
        self.assertTrue(found[0]["chunk_text"].startswith("garden0 "))
        self.assertEqual({row["capture_id"] for row in found}, {page})

    def test_nothing_is_read_again_while_nothing_is_new(self):
        self.add("One", towards(0))
        with patch.object(embeddings, "embed_batch", side_effect=lambda texts: [towards(0)] * len(texts)) as model:
            vector_upkeep.run(db, 0)
            with patch.object(vector_upkeep, "_pack", side_effect=lambda db, kind, keys, *_: self.assertEqual(keys, []) or keys):
                vector_upkeep.run(db, 0)
            model.assert_not_called()
            self.add("Two")
            self.assertEqual(vector_upkeep.run(db, 0), 1)


if __name__ == "__main__":
    unittest.main()
