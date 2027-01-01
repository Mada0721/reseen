"""Base class for all Reseen data source connectors."""
import time
import logging
import json
from abc import ABC, abstractmethod
from typing import Optional

log = logging.getLogger("reseen.connector")


class BaseConnector(ABC):
    name: str = "base"

    def __init__(self):
        self._running = False

    def start(self):
        self._running = True
        log.info(f"Connector [{self.name}] started")

    def stop(self):
        self._running = False
        log.info(f"Connector [{self.name}] stopped")

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this connector can run (deps available, config present)."""

    def ingest(self, content: str, metadata: dict, *, feed_picture=None) -> Optional[int]:
        """
        Ingest a document into Reseen.
        Calls the shared pipeline: embed → store.
        Returns capture_id or None.
        """
        # What tells a file apart is added after the rules: a digest looks like a secret to them.
        original = metadata.get("_original") or {}
        waiting = bool(original.get("pages_to_read"))   # a scan: found by its name until its pages are read
        if not content or not (content.strip() or waiting):
            return None
        from feed_identity import item_key
        from privacy import privacy_engine
        app_name = metadata.get("app_name", self.name)
        extra = {k: v for k, v in metadata.items()
                 if k not in ("timestamp", "app_name", "title", "url", "source_type", "tags", "_original")}
        # The number of a post is examined within its address; repeated alone, it looks like a card number.
        same = item_key({"url": metadata.get("url"), "source": "browser"})
        examined = {k: v for k, v in extra.items() if k != "item_key" or not same or v != ":".join(same)}
        other_text = json.dumps({"title": metadata.get("title", ""),
                                 "url": metadata.get("url", ""),
                                 "tags": metadata.get("tags", []),
                                 "metadata": examined}, ensure_ascii=False, default=str)

        def permitted():
            return (privacy_engine.should_capture(app_name, metadata.get("title", ""), metadata.get("url", ""))[0] and
                    (privacy_engine.should_store_text(content, app_name) or not content.strip()) and
                    privacy_engine.should_store_text(other_text, app_name))

        if not permitted():
            return None
        try:
            import hashlib, os
            from db import db
            from embeddings import embed_text, embed_chunks, embed_batch
            from importance import compute_importance

            ts        = metadata.get("timestamp", int(time.time()))
            app_name  = metadata.get("app_name", self.name)
            title     = metadata.get("title", "")
            url       = metadata.get("url", "")
            source    = metadata.get("source_type", self.name)
            tags      = metadata.get("tags", [])
            src_meta  = {**extra, **original}
            watched = source == self.name == "file" and bool(extra.get("file_path"))
            file_chunks = []
            if watched:
                # The same basename, second and first paragraph can belong to distinct files.
                path = os.path.normcase(os.path.abspath(extra["file_path"]))
                # Two scans may have no text at all: then their bytes tell them apart.
                salt = f"\0{original['file_sha256']}" if waiting else ""
                content_hash = hashlib.sha256(f"file\0{path}\0{content}{salt}".encode()).hexdigest()
                known = db.known_file(content_hash)
                if known is not None:
                    return known
                from document_passages import slices
                parts = slices(content)
                # Fill remaining vectors in vector_upkeep while idle. FTS covers all text immediately.
                vectors = embed_batch([part for _, part in parts[:16]])
                file_chunks = [(offset, part, vectors[i] if i < len(vectors) else None)
                               for i, (offset, part) in enumerate(parts)]
            else:
                content_hash = hashlib.sha256(
                    f"{source}:{url or title}:{ts}:{content[:200]}".encode()
                ).hexdigest()

            # Primary embedding (first chunk or full text)
            embedding = embed_text(content) if content.strip() else None

            draft = {"ocr_text": content, "image_path": "", "embedding": embedding, "tags": tags}
            importance = compute_importance(draft)

            # A pause or an exclusion may have come while the text was prepared.
            if not permitted() or (watched and getattr(self, "_thread", None) and not self._running):
                return None

            record = {
                "timestamp":          ts,
                "app_name":           app_name,
                "window_title":       title,
                "url":                url,
                "image_path":         "",
                "thumbnail_path":     "",
                "image_hash":         content_hash,
                "ocr_text":           content,
                "vision_description": "",
                "embedding":          embedding,
                "tags":               tags,
                "source":             source,
                "monitor_id":         0,
                "importance_score":   importance,
                "_file_chunks":       file_chunks,
            }
            if feed_picture and source == "browser":
                from feed_picture import store
                record["source_metadata"] = src_meta
                capture_id = store(db, record, feed_picture)
            else:
                record["source_metadata"] = json.dumps(src_meta)
                capture_id = db.ingest_document(record)

            if capture_id:
                # Store chunks for granular search
                chunks = [] if watched else embed_chunks(content)
                if chunks:
                    db.insert_chunks(capture_id, chunks)
                log.debug(f"[{self.name}] ingested doc #{capture_id} ({len(content)} chars)")

            return capture_id
        except Exception as e:
            log.error("[%s] ingest error: %s", self.name, type(e).__name__)
            return None
