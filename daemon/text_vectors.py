"""
Reseen — Vectors of the captures, in memory
Read once, then only what changed is read again: a new capture costs one row, not all of them.
When, where and in which application each capture was made is kept beside its vector, so that
the limits of a search apply before its best results are chosen.

Every vector is kept with the name of the model that made it, and only those of the current
model are read: two models never meet, and while one replaces the other the words still answer.
"""
import threading

import numpy as np

import embeddings
from compact_vectors import CompactVectors, pack, size_of

SPARE = 1024          # rows kept free for the captures to come
MOST_CHANGES = 5000   # beyond it, reading everything again is quicker
PART = 5000           # rows read at once
# The vectors written before their model was: in captures.embedding and embedding_chunks.embedding.
FIRST_MODEL = "all-MiniLM-L6-v2@1110a24"
COLUMNS = "c.timestamp, lower(coalesce(nullif(c.source,''),'screen')), lower(coalesce(c.app_name,''))"
# What the triggers of Database.conn() watch.
WATCHED = "embedding, is_private, timestamp, source, app_name"


class TextVectors:
    # Everything but the vector comes from an index: the pages themselves are not read.
    ROWS = (f"SELECT c.id, 0, {COLUMNS} FROM captures c INDEXED BY idx_cap_context WHERE c.is_private=0")
    PACKED = "SELECT capture_id, vector FROM text_vectors WHERE part=0 AND model=? AND length(vector)=?"
    EARLIER = "SELECT id, embedding FROM captures WHERE length(embedding)=? AND id"
    KEY = 0                 # which column of a row names its vector

    def __init__(self):
        self._lock = threading.Lock()
        self._marks = threading.Lock()
        self._changed = set()
        self._size = 0          # dimensions of each vector; 0 when nothing is in memory
        self._model = None
        self._count = 0
        self._names = {}
        self._loaded = False
        self._loading = None

    def changed(self, ids: set):
        """Captures added, changed, hidden or deleted. Called once the change is committed."""
        with self._marks:
            if self._size:
                self._changed |= ids
                if len(self._changed) > MOST_CHANGES:
                    self._size = 0

    def forget(self):
        with self._lock, self._marks:
            self._size = self._count = 0
            self._changed.clear()
            self._matrix = None

    def _reserve(self, count: int, dimensions: int):
        """Room for `count` rows and some more, keeping those already there."""
        kept, room = self._count, count + SPARE
        if not kept:
            self._matrix = CompactVectors(dimensions, room)
        else:
            self._matrix.reserve(room, kept)
        for name, kind in (("_ids", np.int64), ("_times", np.int64), ("_sources", np.int32), ("_apps", np.int32), ("_parts", np.int64)):
            grown = np.zeros(room, dtype=kind)
            if kept:
                grown[:kept] = getattr(self, name)[:kept]
            setattr(self, name, grown)

    def _append(self, rows, dimensions: int):
        """rows: (capture, part, time, source, application, packed vector)."""
        if not rows:
            return
        begin, end = self._count, self._count + len(rows)
        if end > len(self._ids):
            self._reserve(end, dimensions)
        ids, parts, times, sources, apps, blobs = zip(*rows)
        self._matrix.write(begin, blobs)
        self._ids[begin:end], self._times[begin:end], self._parts[begin:end] = ids, times, parts
        self._sources[begin:end] = [self._names.setdefault(name, len(self._names)) for name in sources]
        self._apps[begin:end] = [self._names.setdefault(name, len(self._names)) for name in apps]
        self._count = end

    def _read(self, c, model: str, dimensions: int, changed=None):
        """The rows of these captures, or of all of them."""
        c.row_factory = None
        rows, packed, ids = self.ROWS, self.PACKED, tuple(changed or ())
        if changed is not None:
            some = f" IN ({','.join('?' * len(ids))})"
            rows = rows.replace("INDEXED BY idx_cap_context", "") + " AND c.id" + some
            packed += " AND capture_id" + some
        known = {row[self.KEY]: row for row in c.execute(rows, ids)}
        found = c.execute(packed, (model, size_of(dimensions), *ids))
        while part := found.fetchmany(PART):
            self._append([(*known.pop(key), vector) for key, vector in part if key in known], dimensions)
        if model != FIRST_MODEL:
            return
        # Written by an earlier version and not packed yet.
        left = list(known)
        for begin in range(0, len(left), 900):
            part = left[begin:begin + 900]
            self._append([(*known[key], pack(np.frombuffer(blob, np.float32))) for key, blob in c.execute(
                f"{self.EARLIER} IN ({','.join('?' * len(part))})", (4 * dimensions, *part))], dimensions)

    def _refresh(self, connect, size: int):
        """size: dimensions of the question."""
        model = embeddings.VECTORS
        with self._marks:
            changed, self._changed = self._changed, set()
            whole = (self._size, self._model) != (size, model)
            self._size, self._model = size, model
            self._loaded &= not whole
        try:
            if whole:
                self._count, self._names = 0, {}
                with connect() as c:
                    most = c.execute("SELECT count(*) FROM text_vectors").fetchone()[0]
                    self._reserve(most, size)
                    self._read(c, model, size)
            elif changed:
                with connect() as c:
                    # The last rows take the place of those that go.
                    for at in np.flatnonzero(np.isin(self._ids[:self._count], list(changed)))[::-1]:
                        last = self._count - 1
                        for column in (self._ids, self._times, self._sources, self._apps, self._parts):
                            column[at] = column[last]
                            column[last] = 0
                        self._matrix.move(last, at)
                        self._count = last
                    self._read(c, model, size, changed)
        except BaseException:
            with self._marks:
                self._size = 0   # half read: start again at the next search
            raise
        self._loaded = True

    def prepare(self, connect, size: int = embeddings.DIMENSIONS):
        """Before the first question."""
        with self._lock:
            self._refresh(connect, size)

    def ready(self, connect, size: int, patience: float) -> bool:
        """Whether every vector is in memory, or will be within `patience` seconds."""
        with self._marks:
            if self._loaded and (self._size, self._model) == (size, embeddings.VECTORS):
                return True
            if not self._loading or not self._loading.is_alive():
                self._loading = threading.Thread(target=self.prepare, args=(connect, size), daemon=True, name="ReseenVectors")
                self._loading.start()
            loading = self._loading
        loading.join(patience)
        return not loading.is_alive()

    def rank(self, connect, query, app_filter=None, start_ts=None, end_ts=None, allowed_ids=None,
             allowed_source_types=None, least=None, most=None) -> list[tuple[int, float, int]]:
        """(id, likeness, part) of every capture within these limits, the closest first: those at least
        `least` alike, and only about the `most` first ones when given, which spares sorting them all."""
        query = np.asarray(query, dtype=np.float32)
        norm = np.linalg.norm(query)
        if not norm:
            return []
        with self._lock:
            self._refresh(connect, len(query))
            count = self._count
            ids, times = self._ids[:count], self._times[:count]
            keep = np.ones(count, dtype=bool)
            if start_ts:
                keep &= times >= start_ts
            if end_ts:
                keep &= times <= end_ts
            if allowed_ids is not None:
                keep &= np.isin(ids, np.asarray(allowed_ids, dtype=np.int64))
            if allowed_source_types:
                wanted = {source.lower() for source in allowed_source_types}
                keep &= np.isin(self._sources[:count], [code for name, code in self._names.items() if name in wanted])
            if app_filter:
                keep &= np.isin(self._apps[:count],
                                [code for name, code in self._names.items() if app_filter.lower() in name])
            chosen, scores = self._matrix.nearest(np.flatnonzero(keep), query / norm, least, most)
            best = np.lexsort((-ids[chosen], -scores))
            return list(zip(ids[chosen][best].tolist(), scores[best].tolist(), self._parts[chosen][best].tolist()))


class PassageVectors(TextVectors):
    """The passages of the files, a capture having as many rows as it has passages."""
    ROWS = (f"SELECT c.id, e.id, {COLUMNS} FROM captures c INDEXED BY idx_file_captures "
            "CROSS JOIN embedding_chunks e ON e.capture_id=c.id WHERE c.source='file' AND c.is_private=0")
    PACKED = "SELECT part, vector FROM text_vectors WHERE part>0 AND model=? AND length(vector)=?"
    EARLIER = "SELECT id, embedding FROM embedding_chunks WHERE length(embedding)=? AND id"
    KEY = 1
