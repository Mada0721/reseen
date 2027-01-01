"""
Reseen — The memory in an open file, and its return
One line of JSON for each record, described in sdk/FORMAT.md so that another program can read it or
write it without this one. The file is not encrypted: the encrypted copy is in user_backup.py.
Pictures, keys, permissions, settings and copied text are never in it.
"""
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from config import DATA_DIR, config
from db import db
from memory_broker import _safe_url
from memory_objects import CERTAINTIES, KINDS
from redaction import contains_secret, redact_text

FORMAT, VERSION, SUFFIX = "reseen-memory", 1, ".jsonl"
LONGEST_LINE = 64 << 20         # bytes
BATCH = 200
# Where a file is on this computer, what remains to be done with it, and who was let in: of no use elsewhere.
OF_THIS_COMPUTER = {"file_path", "file_id", "file_born", "file_mtime_ns", "pages_to_read", "revoked", "agent_id"}
# Digests and numbers of public items look like secrets, and are what tells two items apart.
GONE = "-gone"                  # in import_origins: from this number to the one in local_id, deleted where they came from
IDENTIFIERS = {"file_sha256", "item_key", "video_id"}


class Damaged(ValueError):
    """Cut, changed, or not written as the format says."""


class Newer(ValueError):
    """Written by a later version of the format: nothing is read rather than something lost."""


class Changing(RuntimeError):
    """What was being written was deleted meanwhile."""


def _nothing(_done, _total):
    pass


def origin() -> str:
    """The random name of this memory. It says nothing of the person or the computer."""
    with db.conn() as c:
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('memory_origin',?)", (str(uuid.uuid4()),))
        return c.execute("SELECT value FROM settings WHERE key='memory_origin'").fetchone()[0]


# ── Writing ───────────────────────────────────────────────

def place(target, replace: bool = False) -> Path:
    target = Path(target)
    if not target.is_absolute() or target.suffix.lower() != SUFFIX or not target.parent.is_dir():
        raise ValueError("Choose a file ending in .jsonl in an existing folder")
    if target.resolve().is_relative_to(DATA_DIR.resolve()):
        raise ValueError("Choose a folder outside the memory")
    if target.exists() and not replace:
        raise FileExistsError(target.name)
    return target


def _address(value: str) -> str:
    return _safe_url(value) if contains_secret(value) else value


def _cleaned(value, key: str = ""):
    if isinstance(value, dict):
        return {name: _cleaned(item, name) for name, item in value.items() if name not in OF_THIS_COMPUTER}
    if isinstance(value, list):
        return [_cleaned(item) for item in value]
    if not isinstance(value, str) or key in IDENTIFIERS:
        return value
    return _address(value) if key == "url" else redact_text(value)


def _metadata(text) -> dict:
    try:
        found = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return _cleaned(found) if isinstance(found, dict) else {}


def _ranges(present, last: int):
    """The numbers from 1 to `last` that are missing, as (from, to)."""
    expected = 1
    for number in sorted(present):
        if number > expected:
            yield expected, number - 1
        expected = number + 1
    if last >= expected:
        yield expected, last


def _runs(numbers):
    start = end = None
    for number in sorted(numbers):
        if end is not None and number == end + 1:
            end = number
            continue
        if start is not None:
            yield start, end
        start = end = number
    if start is not None:
        yield start, end


def _chosen(c, project_id: int | None) -> tuple[list[int], list[int]]:
    """The captures and the approved memories to write. A memory follows only when all its proof does."""
    if project_id is None:
        captures = [row[0] for row in c.execute("SELECT id FROM captures WHERE is_private=0 ORDER BY id")]
    else:
        if not c.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
            raise ValueError("Project not found")
        captures = [row[0] for row in c.execute(
            "SELECT c.id FROM project_captures p JOIN captures c ON c.id=p.capture_id "
            "WHERE p.project_id=? AND c.is_private=0 ORDER BY c.id", (project_id,))]
    allowed, proofs = set(captures), {}
    for row in c.execute("SELECT memory_id,capture_id FROM memory_evidence"):
        proofs.setdefault(row[0], []).append(row[1])
    return captures, sorted(memory for memory, proof in proofs.items() if allowed.issuperset(proof))


def _imported(c, kind: str) -> dict[int, dict]:
    return {row["local_id"]: {"origin": row["origin"], "id": row["number"]} for row in c.execute(
        "SELECT origin,number,local_id FROM import_origins WHERE kind=? AND local_id IS NOT NULL", (kind,))}


def _records(c, captures: list[int], memories: list[int], project_id: int | None, written):
    """Everything between the first and the last line. `written` gives the line of an observation cleaned before, or None."""
    everything, allowed = project_id is None, set(captures)
    if everything:   # of a project alone, what else was deleted is nobody's business
        for kind, table in (("observation", "captures"), ("claim", "memory_objects")):
            present = {row[0] for row in c.execute(f"SELECT id FROM {table}")}
            last = (c.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone() or [0])[0]
            for first, end in _ranges(present, last):
                yield {"record": "deletion", "of": kind, "from": first, "to": end}
            gone = {}
            for row in c.execute("SELECT origin,number,local_id FROM import_origins WHERE kind=? ORDER BY origin", (kind,)):
                if row["local_id"] not in present:
                    gone.setdefault(row["origin"], []).append(row["number"])
            for source, numbers in gone.items():
                for first, end in _runs(numbers):
                    yield {"record": "deletion", "of": kind, "from": first, "to": end, "origin": source}
            for row in c.execute("SELECT origin,number,local_id FROM import_origins WHERE kind=? ORDER BY origin,number", (kind + GONE,)):
                yield {"record": "deletion", "of": kind, "from": row["number"], "to": row["local_id"], "origin": row["origin"]}

    known, texts = _imported(c, "observation"), {}
    quoted = {row[0] for row in c.execute("SELECT capture_id FROM memory_evidence UNION SELECT capture_id FROM memory_revision_evidence")}
    for i in range(0, len(captures), BATCH):
        part = captures[i:i + BATCH]
        for row in c.execute(
                "SELECT id,timestamp,created_at,source,app_name,window_title,url,ocr_text,vision_description,tags,source_metadata "
                f"FROM captures WHERE id IN ({','.join('?' * len(part))}) ORDER BY id", part).fetchall():
            line = written(row["id"])
            if line:
                if row["id"] in quoted:
                    texts[row["id"]] = json.loads(line)["text"]
                yield line
                continue
            text = redact_text(row["ocr_text"] or "")
            if row["id"] in quoted:
                texts[row["id"]] = text
            tags = json.loads(row["tags"] or "[]")
            yield {"record": "observation", "id": row["id"], "time": row["timestamp"], "recorded_at": row["created_at"],
                   "source": row["source"] or "screen", "app": row["app_name"] or "", "title": redact_text(row["window_title"] or ""),
                   "url": _address(row["url"] or ""), "text": text, "description": redact_text(row["vision_description"] or ""),
                   "tags": [redact_text(str(tag)) for tag in tags] if isinstance(tags, list) else [],
                   "metadata": _metadata(row["source_metadata"]),
                   **({"imported": known[row["id"]]} if row["id"] in known else {})}

    def quote(capture, words):   # a quote always reads in the text beside it
        words = redact_text(words or "")
        return words if words in texts.get(capture, "") else ""

    c.execute("BEGIN")      # a memory, its proof and its past at one moment
    known = _imported(c, "claim")
    for memory in memories:
        row = c.execute("SELECT m.*, coalesce((SELECT max(version) FROM memory_revisions r WHERE r.memory_id=m.id),1) AS version "
                        "FROM memory_objects m WHERE id=?", (memory,)).fetchone()
        if not row:      # went with its proof meanwhile: this file is made again
            continue
        yield {"record": "claim", "id": memory, "kind": row["kind"], "title": redact_text(row["title"]), "body": redact_text(row["body"]),
               "status": row["status"], "certainty": row["certainty"], "version": row["version"],
               "created_at": row["created_at"], "updated_at": row["updated_at"],
               **({"imported": known[memory]} if memory in known else {})}
        for proof in c.execute("SELECT capture_id,quote FROM memory_evidence WHERE memory_id=? ORDER BY capture_id", (memory,)).fetchall():
            yield {"record": "evidence", "claim": memory, "observation": proof["capture_id"],
                   "quote": quote(proof["capture_id"], proof["quote"])}
        for row in c.execute("SELECT * FROM memory_revisions WHERE memory_id=? ORDER BY version", (memory,)).fetchall():
            proof = c.execute("SELECT capture_id,quote FROM memory_revision_evidence WHERE memory_id=? AND version=? ORDER BY capture_id",
                              (memory, row["version"])).fetchall()
            # An earlier text may tell what its own proof showed: it stays behind with it.
            if not allowed.issuperset(item["capture_id"] for item in proof) or not everything and row["evidence_count"] != len(proof):
                continue
            yield {"record": "revision", "claim": memory, "version": row["version"], "title": redact_text(row["title"]),
                   "body": redact_text(row["body"]), "status": row["status"], "certainty": row["certainty"],
                   "reason": redact_text(row["reason"]), "changed_at": row["changed_at"], "evidence_count": row["evidence_count"],
                   "evidence": [{"observation": item["capture_id"], "quote": quote(item["capture_id"], item["quote"])} for item in proof]}

    known = _imported(c, "project")
    for row in c.execute("SELECT id,name,created_at FROM projects" + ("" if everything else " WHERE id=?") + " ORDER BY id",
                         () if everything else (project_id,)).fetchall():
        yield {"record": "project", "id": row["id"], "name": redact_text(row["name"]), "created_at": row["created_at"],
               "observations": [item[0] for item in c.execute(
                   "SELECT capture_id FROM project_captures WHERE project_id=? ORDER BY capture_id", (row["id"],)) if item[0] in allowed],
               **({"imported": known[row["id"]]} if row["id"] in known else {})}


def describe(project_id: int | None = None) -> dict:
    """What a file would hold, before it is written."""
    with db.conn() as c:
        captures, memories = _chosen(c, project_id)
    return {"observations": len(captures), "claims": len(memories)}


def write(target, project_id: int | None = None, replace: bool = False, progress=_nothing) -> dict:
    target, source = place(target, replace), origin()
    # Hiding the secrets of a large memory takes a long time. Nothing is locked meanwhile, and when something is
    # deleted or hidden before the end, the file is made again from the lines that are already clean.
    parts, before, lines = [], None, {}

    def written(number):
        if before is None or number not in lines:
            return None
        before.seek(lines[number][0])
        return before.read(lines[number][1])

    try:
        for _ in range(5):
            counts, digest, places = {}, hashlib.sha256(), {}
            parts.append(target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.part"))
            with db.conn() as c, open(parts[-1], "wb") as file:
                def line(record):
                    content = record if isinstance(record, bytes) else json.dumps(
                        record, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
                    digest.update(content)
                    file.write(content)
                    return len(content)
                captures, memories = _chosen(c, project_id)
                line({"record": "manifest", "format": FORMAT, "version": VERSION, "origin": source, "created_at": int(time.time()),
                      "scope": "everything" if project_id is None else "project", "encrypted": False, "pictures": False})
                for record in _records(c, captures, memories, project_id, written):
                    kind = "observation" if isinstance(record, bytes) else record["record"]
                    at = file.tell()
                    size = line(record)
                    counts[kind] = counts.get(kind, 0) + 1
                    if kind == "observation":
                        places[json.loads(record)["id"] if isinstance(record, bytes) else record["id"]] = at, size
                        progress(counts[kind], len(captures))
                line({"record": "end", "counts": counts, "sha256": digest.hexdigest()})
                file.flush()
                os.fsync(file.fileno())
            with db.conn() as c:        # deleted or hidden while it was written: it must not leave
                now = _chosen(c, project_id)
            if set(now[0]).issuperset(captures) and set(now[1]).issuperset(memories):
                os.replace(parts[-1], target)
                return {"path": str(target), "bytes": target.stat().st_size,
                        "observations": len(captures), "claims": len(memories)}
            if before:
                before.close()
            before, lines = open(parts[-1], "rb"), places
        raise Changing("The memory kept changing")
    finally:
        if before:
            before.close()
        for part in parts:
            part.unlink(missing_ok=True)


# ── Reading ───────────────────────────────────────────────

_NUMBER = lambda value: type(value) is int and 0 < value < 1 << 53
_TIME = lambda value: type(value) is int and abs(value) < 1 << 53
_COUNT = lambda value: value is None or type(value) is int and 0 <= value < 1 << 53
def _text(most, least=0):
    return lambda value: isinstance(value, str) and least <= len(value) <= most
_ORIGIN = _text(100, 1)
_IMPORTED = lambda value: isinstance(value, dict) and set(value) == {"origin", "id"} and _ORIGIN(value["origin"]) and _NUMBER(value["id"])
_STATUS = lambda value: value in ("active", "retracted")
_CERTAINTY = lambda value: value in CERTAINTIES
_NUMBERS = lambda value: isinstance(value, list) and all(map(_NUMBER, value)) and len(set(value)) == len(value)
_PROOF = lambda value: isinstance(value, list) and all(
    isinstance(item, dict) and set(item) == {"observation", "quote"} and _NUMBER(item["observation"]) and _text(500)(item["quote"]) for item in value)

FIELDS = {
    "manifest": {"format": _text(40), "version": _NUMBER, "origin": _ORIGIN, "created_at": _TIME,
                 "scope": lambda value: value in ("everything", "project"),
                 "encrypted": lambda value: value is False, "pictures": lambda value: value is False},
    "deletion": {"of": lambda value: value in ("observation", "claim"), "from": _NUMBER, "to": _NUMBER, "origin?": _ORIGIN},
    "observation": {"id": _NUMBER, "time": _TIME, "recorded_at": _COUNT, "source": _text(40, 1), "app": _text(1000), "title": _text(10000),
                    "url": _text(20000), "text": _text(LONGEST_LINE), "description": _text(LONGEST_LINE),
                    "tags": lambda value: isinstance(value, list) and all(map(_text(1000), value)),
                    "metadata": lambda value: isinstance(value, dict), "imported?": _IMPORTED},
    "claim": {"id": _NUMBER, "kind": lambda value: value in KINDS, "title": _text(400, 1), "body": _text(8000, 1), "status": _STATUS,
              "certainty": _CERTAINTY, "version": _NUMBER, "created_at": _TIME, "updated_at": _TIME, "imported?": _IMPORTED},
    "evidence": {"claim": _NUMBER, "observation": _NUMBER, "quote": _text(500)},
    "revision": {"claim": _NUMBER, "version": _NUMBER, "title": _text(400, 1), "body": _text(8000, 1), "status": _STATUS,
                 "certainty": _CERTAINTY, "reason": _text(1000), "changed_at": _TIME, "evidence_count": _COUNT, "evidence": _PROOF},
    "project": {"id": _NUMBER, "name": _text(200, 1), "created_at": _TIME, "observations": _NUMBERS, "imported?": _IMPORTED},
    "end": {"counts": lambda value: isinstance(value, dict), "sha256": _text(64, 64)},
}


def _lines(file):
    file.seek(0)
    while line := file.readline(LONGEST_LINE + 1):
        if not line.endswith(b"\n"):
            raise Damaged("The file is cut")
        yield line


def _parse(line: bytes) -> dict:
    try:
        record = json.loads(line.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise Damaged("A line is not JSON in UTF-8") from exc
    kind = record.get("record") if isinstance(record, dict) else None
    if not isinstance(kind, str) or kind not in FIELDS:
        raise Damaged("Unknown record")
    fields = {name.rstrip("?"): (check, name.endswith("?")) for name, check in FIELDS[kind].items()}
    given = set(record) - {"record"}
    if given - set(fields) or any(name not in given and not free for name, (_, free) in fields.items()):
        raise Damaged(f"Unknown or missing field in {kind}")
    for name in given:
        if not fields[name][0](record[name]):
            raise Damaged(f"Unexpected value for {name} in {kind}")
    return record


def _manifest(file) -> dict:
    line = next(_lines(file), b"")
    try:
        first = json.loads(line.decode("utf-8"))
    except ValueError as exc:
        raise Damaged("Not a memory") from exc
    if not isinstance(first, dict) or first.get("record") != "manifest" or first.get("format") != FORMAT:
        raise Damaged("Not a memory")
    if first.get("version") != VERSION:      # before its other fields, which this version may not know
        raise Newer("Written by another version of the format")
    return _parse(line)


def check(file) -> dict:
    """Reads the whole file before anything is changed. Returns its first line and how many records it has."""
    manifest = _manifest(file)
    digest, counts, total, ended = hashlib.sha256(), {}, 0, False
    seen = {"observation": set(), "claim": set(), "project": set()}
    proven, revisions, gone, claim = {}, set(), [], None
    for number, line in enumerate(_lines(file)):
        if ended:
            raise Damaged("Something follows the end")
        record = _parse(line)
        kind = record["record"]
        if kind == "end":
            if record["counts"] != counts or record["sha256"] != digest.hexdigest():
                raise Damaged("The file was changed or cut")
            ended = True
            continue
        digest.update(line)
        if number == 0:
            continue
        if kind == "manifest":
            raise Damaged("Two first lines")
        counts[kind] = counts.get(kind, 0) + 1
        total += 1
        if kind == "deletion":
            if record["from"] > record["to"]:
                raise Damaged("A deletion ends before it begins")
            gone.append(record)
        if kind in seen:
            if record["id"] in seen[kind]:
                raise Damaged(f"The same {kind} twice")
            seen[kind].add(record["id"])
        if kind == "claim":
            claim = record["id"]
        links = ([record["observation"]] if kind == "evidence" else [item["observation"] for item in record["evidence"]]
                 if kind == "revision" else record["observations"] if kind == "project" else [])
        if any(link not in seen["observation"] for link in links) or kind in ("evidence", "revision") and record["claim"] != claim:
            raise Damaged("A record names another one that does not come before it")
        if kind == "evidence":
            key = record["claim"], record["observation"]
            if key in proven:
                raise Damaged("The same evidence twice")
            proven[key] = True
        if kind == "revision":
            key = record["claim"], record["version"]
            if key in revisions:
                raise Damaged("The same revision twice")
            revisions.add(key)
    if not ended:
        raise Damaged("The file is cut")
    if {claim for claim, _ in proven} != seen["claim"]:
        raise Damaged("A claim without evidence")
    for record in gone:
        if "origin" not in record and any(record["from"] <= number <= record["to"] for number in seen[record["of"]]):
            raise Damaged("Deleted and present at once")
    return {"manifest": manifest, "records": total}


class _Return:
    """Decides for each record, then writes it unless this is only a look."""

    def __init__(self, c, manifest: dict, dry: bool):
        self.c, self.dry, self.source, self.mine = c, dry, manifest["origin"], origin()
        self.local: dict[int, int | None] = {}      # number in the file → number here (0 in a look), None when left out
        self.claims: dict[int, int | None] = {}
        self.new_claims: set[int] = set()
        self.counts = dict.fromkeys(("observations", "claims", "projects", "already_here", "deleted_here", "excluded",
                                     "too_old", "claims_left_out"), 0)
        self.last = {kind: (c.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone() or [0])[0]
                     for kind, table in (("observation", "captures"), ("claim", "memory_objects"), ("project", "projects"))}
        self.forgotten = {row[0][19:] for row in c.execute("SELECT key FROM settings WHERE key LIKE 'ignored-file:bytes:%'")}
        days = config.get("retention_days") if config.get("auto_purge") else 0
        self.oldest = int(time.time()) - days * 86400 if days and days > 0 else None

    def key(self, record) -> tuple[str, int]:
        first = record.get("imported")
        return (first["origin"], first["id"]) if first else (self.source, record["id"])

    def known(self, kind: str, table: str, record: dict, same) -> tuple[str, int]:
        """("here", its number), ("deleted", 0) or ("new", 0)."""
        source, number = self.key(record)
        if source == self.mine:
            row = self.c.execute(f"SELECT * FROM {table} WHERE id=?", (number,)).fetchone()
            if row and same(row):
                return "here", number
            if not row and number <= self.last[kind]:
                return "deleted", 0
        mapped = self.c.execute("SELECT local_id FROM import_origins WHERE origin=? AND kind=? AND number=?",
                                (source, kind, number)).fetchone()
        if not mapped:
            return "new", 0
        here = self.c.execute(f"SELECT id FROM {table} WHERE id=?", (mapped[0],)).fetchone()
        return ("here", here[0]) if here else ("deleted", 0)

    def remember(self, kind: str, record: dict, local: int):
        self.c.execute("INSERT OR REPLACE INTO import_origins(origin,kind,number,local_id) VALUES(?,?,?,?)",
                       (*self.key(record)[:1], kind, self.key(record)[1], local))

    def deletion(self, record):
        """An older file must not bring back what this one says is gone. What is here already stays."""
        source = record.get("origin", self.source)
        if self.dry or source == self.mine:
            return
        self.c.execute("INSERT INTO import_origins(origin,kind,number,local_id) VALUES(?,?,?,?) "
                       "ON CONFLICT DO UPDATE SET local_id=max(local_id,excluded.local_id)",
                       (source, record["of"] + GONE, record["from"], record["to"]))

    def said_gone(self, kind: str, record: dict) -> bool:
        source, number = self.key(record)
        return self.c.execute("SELECT 1 FROM import_origins WHERE origin=? AND kind=? AND number<=? AND local_id>=? LIMIT 1",
                              (source, kind + GONE, number, number)).fetchone() is not None

    def observation(self, record):
        from privacy import privacy_engine
        state, here = self.known("observation", "captures", record, lambda row: row["timestamp"] == record["time"])
        if state == "new" and (self.said_gone("observation", record) or str(record["metadata"].get("file_sha256")) in self.forgotten):
            state = "deleted"
        if state == "here":
            self.counts["already_here"] += 1
            visible = self.c.execute("SELECT 1 FROM captures WHERE id=? AND is_private=0", (here,)).fetchone()
            self.local[record["id"]] = here if visible else None
            return
        self.local[record["id"]] = None
        if state == "deleted":
            self.counts["deleted_here"] += 1
        elif self.oldest and record["time"] < self.oldest:
            self.counts["too_old"] += 1
        elif (privacy_engine.excludes_app(record["app"]) or privacy_engine.excludes_address(record["url"])
              or privacy_engine.text_hits_private_zone("\n".join((record["title"], record["url"], record["text"])))):
            self.counts["excluded"] += 1
        else:
            self.counts["observations"] += 1
            self.local[record["id"]] = 0 if self.dry else self.add(record)

    def add(self, record) -> int:
        source, number = self.key(record)
        text = redact_text(record["text"])
        capture = self.c.execute(
            "INSERT INTO captures(timestamp,created_at,app_name,window_title,url,image_path,thumbnail_path,image_hash,ocr_text,"
            "vision_description,tags,source,source_metadata) VALUES(?,?,?,?,?,'','',?,?,?,?,?,?)",
            (record["time"], record["recorded_at"], record["app"], redact_text(record["title"]), _address(record["url"]),
             f"import:{source}:{number}", text, redact_text(record["description"]), json.dumps([redact_text(tag) for tag in record["tags"]]), record["source"],
             json.dumps(_cleaned(record["metadata"])))).lastrowid
        self.remember("observation", record, capture)
        if record["source"] == "file":      # its pages; their meaning is computed later, while the computer rests
            from document_passages import slices
            self.c.executemany("INSERT INTO embedding_chunks(capture_id,chunk_idx,chunk_text) VALUES(?,?,?)",
                               [(capture, at, part) for at, part in slices(text)])
        return capture

    def claim(self, record, proof: list, revisions: list):
        state, here = self.known("claim", "memory_objects", record, lambda row: row["created_at"] == record["created_at"])
        if state == "new" and self.said_gone("claim", record):
            state = "deleted"
        if state == "here":
            self.counts["already_here"] += 1
        elif state == "deleted":
            self.counts["deleted_here"] += 1
        elif any(self.local.get(item["observation"]) is None for item in proof):
            self.counts["claims_left_out"] += 1       # a memory never comes without all its proof
        else:
            self.counts["claims"] += 1
            if not self.dry:
                self.add_claim(record, proof, revisions)

    def linked(self, proof) -> list[tuple[int, str]]:
        found = {}
        for item in proof:
            capture = self.local.get(item["observation"])
            if capture:
                text = self.c.execute("SELECT ocr_text FROM captures WHERE id=?", (capture,)).fetchone()[0] or ""
                quote = redact_text(item["quote"])
                found[capture] = quote if quote in text else ""
        return list(found.items())

    def add_claim(self, record, proof, revisions):
        memory = self.c.execute(
            "INSERT INTO memory_objects(kind,title,body,status,certainty,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (record["kind"], redact_text(record["title"]), redact_text(record["body"]), record["status"], record["certainty"],
             record["created_at"], record["updated_at"])).lastrowid
        self.remember("claim", record, memory)
        self.c.executemany("INSERT INTO memory_evidence(memory_id,capture_id,quote) VALUES(?,?,?)",
                           [(memory, *item) for item in self.linked(proof)])
        for revision in revisions:
            known = self.linked(revision["evidence"])
            if len(known) != len(revision["evidence"]):
                continue
            self.c.execute("INSERT INTO memory_revisions(memory_id,version,title,body,status,certainty,reason,evidence_count,changed_at) "
                           "VALUES(?,?,?,?,?,?,?,?,?)", (memory, revision["version"], redact_text(revision["title"]),
                                                         redact_text(revision["body"]), revision["status"], revision["certainty"],
                                                         redact_text(revision["reason"]), revision["evidence_count"], revision["changed_at"]))
            self.c.executemany("INSERT INTO memory_revision_evidence(memory_id,version,capture_id,quote) VALUES(?,?,?,?)",
                               [(memory, revision["version"], *item) for item in known])

    def project(self, record):
        """An access may already read a project of this name: what comes in never joins it."""
        captures = [self.local[number] for number in record["observations"] if self.local.get(number) is not None]
        source, number = self.key(record)
        if source == self.mine and number <= self.last["project"]:
            return
        mapped = self.c.execute("SELECT i.local_id, p.id FROM import_origins i LEFT JOIN projects p ON p.id=i.local_id "
                                "WHERE i.origin=? AND i.kind='project' AND i.number=?", (source, number)).fetchone()
        if mapped and mapped["id"] is None:   # deleted here
            return
        missing = [capture for capture in captures if not mapped or not capture or not self.c.execute(
            "SELECT 1 FROM project_captures WHERE project_id=? AND capture_id=?", (mapped[0], capture)).fetchone()]
        if not missing:
            return
        read = mapped and any(mapped[0] in json.loads(row[0]) for row in self.c.execute(
            "SELECT project_ids FROM agent_grants WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at>unixepoch())"))
        if not mapped or read:
            self.counts["projects"] += 1
        if self.dry:
            return
        if mapped and not read:
            project = mapped[0]
        else:
            name, count = redact_text(record["name"])[:90], 1
            while self.c.execute("SELECT 1 FROM projects WHERE name=?", (name if count == 1 else f"{name} ({count})",)).fetchone():
                count += 1
            project = self.c.execute("INSERT INTO projects(name,created_at) VALUES(?,?)",
                                     (name if count == 1 else f"{name} ({count})", record["created_at"])).lastrowid
            self.remember("project", record, project)
            missing = captures
        self.c.executemany("INSERT OR IGNORE INTO project_captures(project_id,capture_id) VALUES(?,?)",
                           [(project, capture) for capture in missing])


def bring_in(path, dry: bool = False, progress=_nothing) -> dict:
    """Adds what the file holds and this memory never had. With `dry`, only says what would happen.
    Interrupted, it can be started again: what is here already is not added twice."""
    with open(path, "rb") as file:
        found = check(file)
        with db.conn() as c:
            work = _Return(c, found["manifest"], dry)
            done, claim, proof, revisions = 0, None, [], []

            def settle():
                if claim:
                    work.claim(claim, proof, revisions)

            for line in _lines(file):
                record = _parse(line)
                kind = record["record"]
                if kind == "deletion":
                    work.deletion(record)
                elif kind == "observation":
                    work.observation(record)
                elif kind == "claim":
                    settle()
                    claim, proof, revisions = record, [], []
                elif kind in ("evidence", "revision"):
                    (proof if kind == "evidence" else revisions).append(record)
                elif kind in ("project", "end"):
                    settle()
                    claim = None
                    if kind == "project":
                        work.project(record)
                done += 1
                progress(done, found["records"])
                if not dry and not claim:   # the capture of the screen writes between two records
                    c.commit()
    return {**work.counts, "scope": found["manifest"]["scope"]}
