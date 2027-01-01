"""Keep authoritative source fields separate from optional connector metadata."""
import time

RESERVED = {"source_type", "app_name", "title", "url", "tags", "timestamp"}
EXTENSION_SOURCES = {"browser", "youtube"}


def source_allowed_for_role(role: str, source_type: str) -> bool:
    return role == "app" or (role == "ingest" and source_type in EXTENSION_SOURCES)


def build_ingest_metadata(source_type: str, app_name: str, title: str, url: str,
                          tags: list, timestamp: int | None, extras: dict) -> dict:
    metadata = {key: value for key, value in extras.items() if key not in RESERVED}
    metadata.update({
        "source_type": source_type,
        "app_name": app_name,
        "title": title,
        "url": url,
        "tags": tags,
        "timestamp": timestamp if timestamp is not None else int(time.time()),
    })
    return metadata
