"""
Reseen — Vectors of older memories
Vectors made by another model cannot be compared with those of the current one. They are
computed again in the background; meanwhile, search ignores them and the words answer. Those of
the parts of a page are always computed here, once the person has stopped using the computer.
"""
import logging
import time

import numpy as np

import embeddings
from compact_vectors import size_of
from text_vectors import FIRST_MODEL

log = logging.getLogger("reseen.vectors")

BATCH = 16
PACKED = 500   # vectors of an earlier version made small at once
SIZE = embeddings.DIMENSIONS * 4  # bytes


def _document(row) -> str:
    return (f"App: {row['app_name']}\nWindow: {row['window_title']}\nURL: {row['url'] or ''}\n"
            f"{(row['text'] or '')[:1600]}")


# Name, which rows have a vector of the current model, what is read of the others, how it is written
# for the model. A text that is empty never gets one.
_KINDS = (
    ("captures", "SELECT capture_id FROM text_vectors WHERE part=0 AND model=? AND length(vector)=? AND capture_id>?",
     "SELECT id AS key, id AS capture_id, 0 AS part, app_name, window_title, url, substr(ocr_text,1,1600) AS text FROM captures",
     _document),
    ("embedding_chunks", "SELECT part FROM text_vectors WHERE part>0 AND model=? AND length(vector)=? AND part>?",
     "SELECT id AS key, capture_id, id AS part, chunk_text AS text FROM embedding_chunks",
     lambda row: row["text"] or ""),
)


def _among(c, query, keys):
    return c.execute(f"{query} WHERE id IN ({','.join('?' * len(keys))})", keys).fetchall()


def _pack(db, kind, keys, rest, wanted) -> list:
    """Vectors an earlier version kept beside the text are only made small. Returns the other rows."""
    if embeddings.VECTORS != FIRST_MODEL:
        return keys
    left = []
    for begin in range(0, len(keys), PACKED):
        part = keys[begin:begin + PACKED]
        if not wanted():
            return left + keys[begin:]
        started = time.monotonic()
        owner = ("id", "0") if kind == "captures" else ("capture_id", "id")
        with db.conn() as c:
            rows = [tuple(row) for row in _among(c, f"SELECT id, {owner[0]}, {owner[1]}, "
                                                    f"CASE WHEN length(embedding)={SIZE} THEN embedding END FROM {kind}", part)]
            db.keep_vectors(c, [(row[1], row[2], np.frombuffer(row[3], np.float32)) for row in rows if row[3]])
        left += [row[0] for row in rows if not row[3]]
        time.sleep(rest * (time.monotonic() - started))
    return left


def _begin_like_their_page(db, keys) -> set:
    """The first part of a page says what the vector of the whole page already says: the model reads no
    further than about its first thousand letters. It is copied, not computed. Returns the parts done."""
    with db.conn() as c:
        rows = c.execute("SELECT e.id, e.capture_id, e.chunk_text, substr(c.ocr_text,1,8000) AS page, v.vector FROM embedding_chunks e "
                         "JOIN captures c ON c.id=e.capture_id JOIN text_vectors v ON v.capture_id=e.capture_id AND v.part=0 "
                         f"WHERE e.chunk_idx=0 AND c.source='screen' AND v.model=? AND e.id IN ({','.join('?' * len(keys))})",
                         (embeddings.VECTORS, *keys)).fetchall()
        same = [row for row in rows if len(row["chunk_text"]) > 200 and " ".join(row["page"].split())[:2000] == row["chunk_text"][:2000]]
        c.executemany("INSERT OR REPLACE INTO text_vectors(capture_id,part,model,vector) VALUES(?,?,?,?)",
                      [(row["capture_id"], row["id"], embeddings.VECTORS, row["vector"]) for row in same])
    return {row["id"] for row in same}


def run(db, rest: float = 0.05, wanted=lambda: True) -> int:
    """Returns how many vectors were computed. Safe to interrupt and to run again.
    rest: seconds of pause for each second of work."""
    done = 0
    for kind, present, read, document in _KINDS:
        mark = (kind, embeddings.VECTORS)
        with db.conn() as c:
            last = c.execute(f"SELECT max(id) FROM {kind}").fetchone()[0] or 0
            # Nothing is read again for nothing. Once something is deleted, a new row may take its number.
            forgotten, (before, first), keys = db.forgotten, db.prepared.get(mark, (0, 0)), []
            if (forgotten, last) != (before, first):
                first = first if forgotten == before and first < last else 0
                # Compared here: a join would read every page for its number alone.
                known = {row[0] for row in c.execute(present, (embeddings.VECTORS, size_of(embeddings.DIMENSIONS), first))}
                keys = sorted(row[0] for row in c.execute(f"SELECT id FROM {kind} WHERE +id>?", (first,)) if row[0] <= last and row[0] not in known)
        keys = _pack(db, kind, keys, rest, wanted)
        for begin in range(0, len(keys), BATCH):
            if not wanted():
                return done
            started, batch = time.monotonic(), keys[begin:begin + BATCH]
            if kind == "embedding_chunks":
                copied = _begin_like_their_page(db, batch)
                batch = [key for key in batch if key not in copied]
            with db.conn() as c:
                rows = [row for row in _among(c, read, batch) if (row["text"] or "").strip()]
            vectors = embeddings.embed_batch([document(row) for row in rows]) if rows else []
            if rows and not any(vectors):
                break  # no model: text search still works
            with db.conn() as c:
                known = {row[0] for row in _among(c, f"SELECT id FROM {kind}", [row["key"] for row in rows])}   # not deleted meanwhile
                kept = [(row["capture_id"], row["part"], v) for v, row in zip(vectors, rows) if v and row["key"] in known]
                db.keep_vectors(c, kept)
            changed = {row[0] for row in kept}
            db.vectors.changed(changed)
            db.passages.changed(changed)
            done += len(kept)
            time.sleep(rest * (time.monotonic() - started))
        else:
            db.prepared[mark] = forgotten, last
    if done:
        log.info("Vectors computed again for the current model: %d", done)
    return done
