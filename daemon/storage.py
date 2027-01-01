"""
Reseen — Storage limit
Keeps the data folder under the size chosen in Settings.

Only pictures are given up, oldest first: full-size images, then thumbnails. The text,
the links and the memories built on them are kept, so an old moment can still be found.
"""
import logging
import math
import os
import time

from config import DATA_DIR, config
from db import db

log = logging.getLogger("reseen.storage")

GB = 1024 ** 3
# Free a little more than needed, so that the next capture does not start it all again.
TARGET = 0.95


def used_bytes(folder=None) -> int:
    """Size of everything Reseen stores, optional models included."""
    total, folders = 0, [folder or DATA_DIR]
    while folders:
        try:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            folders.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue  # removed meanwhile
        except OSError:
            continue
    return total


_measured = (0.0, 0)


def recent_bytes() -> int:
    """`used_bytes`, at most a minute old: it looks at every file."""
    global _measured
    if not _measured[0] or time.monotonic() - _measured[0] > 60:
        _measured = (time.monotonic(), used_bytes())
    return _measured[1]


def limit_bytes() -> int:
    """0 when no usable limit is set."""
    try:
        value = float(config.get("max_storage_gb", 10))
    except (TypeError, ValueError):
        return 0
    return int(value * GB) if math.isfinite(value) and value > 0 else 0


def enforce_limit() -> int:
    """Give up the oldest pictures while over the limit. Returns the bytes freed."""
    limit = limit_bytes()
    used = used_bytes() if limit else 0
    if not limit or used <= limit:
        return 0
    freed = 0
    for column in ("image_path", "thumbnail_path"):
        missing = used - freed - int(limit * TARGET)
        if missing > 0:
            freed += db.drop_oldest_files(column, missing)
    log.info("Storage limit: %.1f MB of old pictures removed", freed / 1024 ** 2)
    if used - freed > limit:
        log.warning("Storage is still over its limit: what remains is text, models or files in use")
    return freed
