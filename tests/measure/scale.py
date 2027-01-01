"""Latency of the real search functions on synthetic memories. Never reads the person's memory.

    python tests/measure/scale.py text 10000 [folder kept for the next run]
    python tests/measure/scale.py visual 100000 [folder]

Words follow a Zipf law, one capture in a hundred is a file cut in 20 passages. Vectors are random:
this measures time, not quality. The models themselves are left out and reported by other scripts.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]
kind, count = sys.argv[1], int(sys.argv[2])
folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if len(sys.argv) < 4 else None
os.environ["RESEEN_DATA"] = folder.name if folder else sys.argv[3]
START = 1_700_000_000
rng = np.random.default_rng(5)


def vocabulary(size=20000):
    syllables = "ba ce di fo gu la me ni po ru sa te vi zo cha bre qui lon tar mel".split()
    words = {}
    while len(words) < size:
        words["".join(rng.choice(syllables, rng.integers(2, 5)))] = None
    return np.array(list(words))


def unit(rows):
    return rows / np.linalg.norm(rows, axis=1, keepdims=True)


def fill(db, encode_vector):
    words = vocabulary()
    odds = 1 / np.arange(1, len(words) + 1)
    odds /= odds.sum()
    for start in range(0, count, 5000):
        size = min(5000, count - start)
        picked = words[rng.choice(len(words), (size, 60), p=odds)]
        vectors = unit(rng.standard_normal((size, 384), dtype=np.float32))
        rows, parts, seen = [], [], []
        for i in range(size):
            key, text = start + i + 1, " ".join(picked[i])
            file = key % 100 == 0
            rows.append((key, START + key * 60, "file" if file else ("chrome", "code", "word")[key % 3], " ".join(picked[i][:4]),
                         "" if file else f"https://site{key % 500}.test/{key}", text, None if hasattr(db, "keep_vectors") else vectors[i].tobytes(),
                         "file" if file else "screen", "x.webp" if kind == "visual" else "", "{}", str(key)))
            if file and kind == "text":
                parts += [(key, n, " ".join(picked[i][n:n + 20]), v.tobytes())
                          for n, v in enumerate(unit(rng.standard_normal((20, 384), dtype=np.float32)))]
        if kind == "visual":
            looks = unit(rng.standard_normal((size, 768), dtype=np.float32) + 27 * LOOK).astype(np.float16)
            seen = [(row[0], MODEL, v.tobytes()) for row, v in zip(rows, looks)]
        with db.conn() as c:
            c.executemany("INSERT INTO captures(id,timestamp,app_name,window_title,url,ocr_text,embedding,source,image_path,"
                          "source_metadata,image_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
            if hasattr(db, "keep_vectors"):   # where this version writes them
                import embeddings
                from compact_vectors import pack
                c.executemany("INSERT INTO text_vectors VALUES (?,0,?,?)",
                              [(row[0], embeddings.VECTORS, pack(v)) for row, v in zip(rows, vectors)])
            c.executemany("INSERT INTO embedding_chunks(capture_id,chunk_idx,chunk_text,embedding) VALUES (?,?,?,?)", parts)
            c.executemany("INSERT INTO visual_embeddings VALUES (?,?,?)", seen)


def timed(name, action, times=15):
    spent, worked = [], time.process_time()
    for i in range(times):
        started = time.perf_counter()
        found = action(i)
        spent.append(1000 * (time.perf_counter() - started))
    print(f"  {name:34} median {np.median(spent):7.0f} ms  p95 {np.percentile(spent, 95):7.0f} ms  "
          f"work {1000 * (time.process_time() - worked) / times:5.0f} ms  ({len(found)} results)", flush=True)


def busy():
    import psutil
    return psutil.cpu_percent(2)


def memory():
    import psutil
    return psutil.Process().memory_info().rss / 2 ** 20


def text():
    import find
    import recall
    from db import db, encode_vector
    from datetime import datetime
    if not db.get_stats()["total_captures"]:
        started = time.perf_counter()
        fill(db, encode_vector)
        print(f"  filled in {time.perf_counter() - started:.0f} s")
    vectors = unit(np.random.default_rng(9).standard_normal((40, 384), dtype=np.float32))
    turn = iter(range(10 ** 6))
    find.embed_text = lambda _: vectors[next(turn) % 40].tolist()
    with db.conn() as c:
        rows = [row[0].split() for row in c.execute(
            f"SELECT ocr_text FROM captures WHERE id IN ({','.join(str(1 + i * (count // 40)) for i in range(40))})")]
        c.execute("CREATE VIRTUAL TABLE temp.w USING fts5vocab(main, captures_fts, row)")
        seen = dict(c.execute("SELECT term, doc FROM temp.w"))
    rows = [sorted(set(r), key=lambda w: (seen.get(w, 10 ** 9), w)) for r in rows]
    print(f"{count} captures, text, computer busy at {busy():.0f} %")
    started = time.perf_counter()
    if hasattr(db, "readers"):   # what the service does after it starts, behind the window
        db.readers = 4
        db.vectors.prepare(db.conn)
        db.passages.prepare(db.conn)
        print(f"  vectors read ahead in {1000 * (time.perf_counter() - started):.0f} ms, process {memory():.0f} MB")
        started = time.perf_counter()
    import half_words
    half_words.prepare(db.conn, db.path)
    print(f"  known words read ahead in {1000 * (time.perf_counter() - started):.0f} ms")
    started = time.perf_counter()
    find.by_words(" ".join(rows[-1][:2]))
    print(f"  first search {1000 * (time.perf_counter() - started):.0f} ms, process {memory():.0f} MB")
    common = sorted(seen, key=seen.get, reverse=True)
    timed("two rare words", lambda i: find.by_words(" ".join(rows[i][:2]))[0])
    timed("a rare and a common word", lambda i: find.by_words(f"{rows[i][0]} {rows[i][-1]}")[0])
    timed("one very common word", lambda i: find.by_words(common[i])[0])
    timed("two very common words", lambda i: find.by_words(f"{common[i]} {common[i + 1]}")[0])
    timed("a typing mistake", lambda i: find.by_words(f"{rows[i][0][:3]}x{rows[i][0][3:]} {rows[i][1]}")[0])
    timed("one wrong word of three", lambda i: find.by_words(" ".join([*rows[i][:2], rows[i + 9][0]]))[0])
    now = datetime.fromtimestamp(START + count * 60)
    timed("words and a period", lambda i: recall.search(f"{rows[i][0]} {rows[i][1]} last week", now)["understood"])
    timed("just after a page", lambda i: recall.search(
        f"the site with {rows[i][0]} just after the page {rows[i + 1][0]}", now)["understood"])
    print(f"  process {memory():.0f} MB")


def visual():
    import visual_search as v
    from PIL import Image
    from db import db, encode_vector
    if not db.get_stats()["total_captures"]:
        fill(db, encode_vector)
    picture = Path(os.environ["RESEEN_DATA"]) / "x.webp"
    Image.new("RGB", (640, 360), "white").save(picture)
    with db.conn() as c:
        c.execute("UPDATE captures SET image_path=? WHERE image_path='x.webp'", (str(picture),))

    class Fixed:
        encode_image = staticmethod(lambda _: LOOK)
        query_vector = staticmethod(lambda _: LOOK * .1)
    v.encoder, v.available = Fixed(), lambda: True
    query = Image.new("RGB", (64, 64), "red")
    print(f"{count} captures, visual, computer busy at {busy():.0f} %")
    started = time.perf_counter()
    v.similar(query)
    print(f"  first search {1000 * (time.perf_counter() - started):.0f} ms, process {memory():.0f} MB")
    timed("description", lambda i: v.search("x"))
    timed("picture", lambda i: v.similar(query))
    timed("picture and words", lambda i: v.similar(query, query="bace diba"))
    timed("picture and a period", lambda i: v.similar(query, start_ts=START, end_ts=START + count * 30))
    try:
        timed("picture, earliest", lambda i: v.similar(query, order="earliest"))
    except TypeError:
        print("  no order")


LOOK = unit(np.random.default_rng(3).standard_normal((1, 768), dtype=np.float32))[0]
MODEL = "siglip2-base-patch16-224-int8@"
if kind == "visual":
    import visual_search
    MODEL = visual_search.MODEL_ID
{"text": text, "visual": visual}[kind]()
