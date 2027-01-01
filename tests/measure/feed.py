"""Report aggregate results for frozen feed tasks in a disposable local memory."""
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]
profile = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-", ignore_cleanup_errors=True)
os.environ.update(RESEEN_DATA=profile.name, HF_HUB_OFFLINE="1")

from api.routes.ingest import IngestRequest, ingest
from db import db
import embeddings
import find


def main():
    fixture = ROOT / "browser-extension" / "tests" / "held-out.js"
    rows = json.loads(subprocess.check_output(["node", str(fixture)], timeout=30))
    assert len({row["url"] for row in rows}) == 100
    counts = defaultdict(Counter)
    request = SimpleNamespace(state=SimpleNamespace(auth_role="ingest"))
    with patch.object(embeddings, "embed_text", return_value=None), patch.object(embeddings, "embed_chunks", return_value=[]):
        for row in rows:
            row["indexed"] = any(ingest(IngestRequest(**doc), request)["ok"] for doc in row["documents"])
    for row in rows:
        hits, _ = find.by_words(row["clue"], "text", 5)
        urls = list(dict.fromkeys(hit["url"] for hit in hits))
        for group in ("all", row["variant"], row["kind"] + "-" + row["language"]):
            counts[group].update(tasks=1, delivered=int(bool(row["documents"])), indexed=int(row["indexed"]),
                                 first=int(row["url"] in urls[:1]), top5=int(row["url"] in urls[:5]))
    with db.conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0] == counts["all"]["indexed"]
    print(json.dumps(counts, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
