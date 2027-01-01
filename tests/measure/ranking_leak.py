"""Can an agent with a limited key learn something about captures it may not see?

Two memories hold exactly the same permitted captures. The rest differs: in one of them, other
captures also hold a word. Everything an agent receives is compared. Any difference is a leak.
Prints what differs, and how well the hidden number of captures can be guessed from the answers.
    python tests/measure/ranking_leak.py
"""
import contextlib
import json
import random
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon"), str(ROOT / "tests")]
import _isolated  # noqa: F401

import agent_data
import agent_grants
import db as db_module
import find
import memory_broker
import recall

NOW = int(time.time())
WORDS = [f"word{n}" for n in range(300)]


def memory(folder: Path, hidden: int, others: int = 2000):
    """20 permitted captures, then others that differ only by how many hold "divorce"."""
    random.seed(7)
    with patch.object(db_module, "DB_PATH", folder / f"{hidden}.db"), patch.object(db_module, "CAPTURES_DIR", folder):
        db = db_module.Database()
    allowed = []
    with db.conn() as c:
        def add(text, at):
            return c.execute("INSERT INTO captures(timestamp,app_name,window_title,url,ocr_text,source) VALUES(?,?,?,?,?,?)",
                             (NOW - 90 * 86400 + at, "Editor", f"Page {at}", "", text, "screen")).lastrowid
        for n in range(20):
            text = random.choices(WORDS, k=80)
            text += ["divorce"] * (n % 3 == 0) * (1 + n % 4) + ["garden"] * (n % 2 == 0) * (1 + n % 3)
            allowed.append(add(" ".join(text), n))
        for n in range(others):
            text = random.choices(WORDS, k=80)
            if n < hidden:
                text[0] = "divorce"
            add(" ".join(text), 100 + n)
    return db, allowed


def asked(db, allowed, query):
    grant = {"scopes": ["context.read"], "source_ids": allowed}
    with contextlib.ExitStack() as patches:
        patches.enter_context(patch.object(find, "embed_text", return_value=None))
        for module in (agent_data, agent_grants, find, memory_broker, recall):
            patches.enter_context(patch.object(module, "db", db))
        pack = memory_broker.build_context_pack(query, limit=12, allowed_source_ids=agent_grants.allowed_capture_ids(grant))
    return [(m["id"], m["score"]) for m in pack["memories"]]


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        queries = ("divorce", "divorce garden", "divorce garden word1 word2 word3", "divorec garden")
        answers = {}
        for hidden in (0, 1, 3, 10, 100, 1000):
            db, allowed = memory(Path(folder), hidden)
            answers[hidden] = {query: asked(db, allowed, query) for query in queries}
        for query in queries:
            base = answers[0][query]
            print(json.dumps({"query": query, "results": len(base), "hidden captures": {
                hidden: {"same order": [i for i, _ in found[query]] == [i for i, _ in base],
                         "largest change of score": round(max((abs(dict(found[query]).get(i, 0) - s) for i, s in base), default=0), 3)}
                for hidden, found in answers.items() if hidden}}))


if __name__ == "__main__":
    main()
