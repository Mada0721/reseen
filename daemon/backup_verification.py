"""Verify a live SQLite snapshot and round-trip restore without retaining a backup."""
import hashlib
import json
import tempfile
from contextlib import closing
from pathlib import Path

from config import DB_PATH
from vault import connect, sqlite3


def _fingerprint(connection: sqlite3.Connection) -> dict:
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise RuntimeError("SQLite integrity check failed: " + integrity[:200])
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise RuntimeError("SQLite foreign key check failed")
    schema = connection.execute(
        "SELECT type,name,coalesce(sql,'') FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
    ).fetchall()
    tables = {row[1] for row in schema if row[0] == "table"}
    if "captures" not in tables:
        raise RuntimeError("Snapshot has no captures table")
    counts = {name: connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
              for name in ("captures", "memory_objects", "agent_grants") if name in tables}
    return {
        "schema_version": connection.execute("PRAGMA user_version").fetchone()[0],
        "schema_hash": hashlib.sha256(json.dumps(schema).encode("utf-8")).hexdigest(),
        "counts": counts,
    }


def verify_backup_roundtrip(source_path: Path = DB_PATH,
                            scratch_dir: Path | None = None) -> dict:
    """Copy a live database, restore it into a second temp file, and compare checks."""
    source_path = Path(source_path).resolve()
    if not source_path.is_file():
        raise FileNotFoundError("Reseen database is unavailable")
    with tempfile.TemporaryDirectory(dir=scratch_dir) as folder:
        snapshot = Path(folder) / "snapshot.db"
        restored = Path(folder) / "restored.db"
        with closing(connect(source_path.as_uri() + "?mode=ro", uri=True)) as source, \
             closing(connect(snapshot)) as target:
            source.backup(target)
        with closing(connect(snapshot)) as original:
            expected = _fingerprint(original)
            with closing(connect(restored)) as target:
                original.backup(target)
        with closing(connect(restored)) as recovered:
            actual = _fingerprint(recovered)
        if actual != expected:
            raise RuntimeError("Restored snapshot does not match the backup")
    return {"verified": True, "schema_version": actual["schema_version"],
            "counts": actual["counts"]}


if __name__ == "__main__":
    print(json.dumps(verify_backup_roundtrip(), ensure_ascii=False))
