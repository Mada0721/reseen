"""Reviewable, evidence-backed durable memories."""
import time
from db import db

KINDS = {"project", "decision", "commitment", "question", "hypothesis", "episode"}
CERTAINTIES = {"observed", "inferred", "user_confirmed"}


def _evidence_signals(evidence, cutoff: int) -> list[str]:
    if not evidence:
        return ["missing_evidence"]
    signals = []
    if any(source["is_private"] for source in evidence):
        signals.append("private_evidence")
    if any(source["quote_changed"] for source in evidence):
        signals.append("quote_changed")
    if max(source["timestamp"] for source in evidence) < cutoff:
        signals.append("old_evidence")
    return signals


def _memory_sources(c, memory_id: int):
    rows = c.execute(
        "SELECT c.id,c.timestamp,c.app_name,c.window_title,c.source,c.is_private,e.quote,"
        "CASE WHEN e.quote!='' AND instr(coalesce(c.ocr_text,''),e.quote)=0 "
        "THEN 1 ELSE 0 END AS quote_changed "
        "FROM memory_evidence e JOIN captures c ON c.id=e.capture_id "
        "WHERE e.memory_id=? ORDER BY c.timestamp DESC", (memory_id,),
    ).fetchall()
    return [{key: row[key] for key in ("id", "timestamp", "app_name", "window_title",
                                  "source", "is_private", "quote")} for row in rows], rows


def _snapshot_evidence(c, memory_id: int, version: int, evidence) -> None:
    c.execute("UPDATE memory_revisions SET evidence_count=? WHERE memory_id=? AND version=?",
              (len(evidence), memory_id, version))
    c.executemany(
        "INSERT INTO memory_revision_evidence(memory_id,version,capture_id,quote) "
        "VALUES (?,?,?,?)",
        [(memory_id, version, row["capture_id"], row["quote"]) for row in evidence],
    )


def review_evidence(stale_after_days: int = 90, limit: int = 500,
                    now_ts: int | None = None) -> dict:
    """Find review signals without changing a memory's status or certainty."""
    if not 7 <= stale_after_days <= 3650:
        raise ValueError("Review age must be between 7 and 3650 days")
    limit = min(max(limit, 1), 500)
    now_ts = int(time.time()) if now_ts is None else now_ts
    cutoff = now_ts - stale_after_days * 86400
    with db.conn() as c:
        rows = c.execute(
            "SELECT m.id,m.kind,m.title,m.certainty,m.updated_at "
            "FROM memory_objects m WHERE m.status='active' "
            "ORDER BY m.updated_at DESC,m.id DESC LIMIT ?", (limit + 1,),
        ).fetchall()
        truncated = len(rows) > limit
        items = []
        for row in rows[:limit]:
            _, evidence = _memory_sources(c, row["id"])
            signals = _evidence_signals(evidence, cutoff)
            if signals:
                items.append({"memory_id": row["id"], "kind": row["kind"],
                              "title": row["title"], "certainty": row["certainty"],
                              "signals": signals,
                              "latest_evidence_ts": max((s["timestamp"] for s in evidence),
                                                        default=None),
                              "source_ids": [s["id"] for s in evidence]})
    return {"items": items, "stale_after_days": stale_after_days,
            "scanned": min(len(rows), limit), "truncated": truncated}


def _clean(kind: str, title: str, body: str, source_ids: list[int]):
    if kind not in KINDS:
        raise ValueError("Unsupported memory kind")
    title, body = title.strip(), body.strip()
    if not title or len(title) > 200 or not body or len(body) > 4000:
        raise ValueError("Title or body is empty or too long")
    ids = sorted(set(source_ids))
    if not ids or len(ids) > 20 or any(not isinstance(i, int) or i < 1 for i in ids):
        raise ValueError("Provide 1–20 valid source IDs")
    return title, body, ids


def propose_memory(kind: str, title: str, body: str, source_ids: list[int],
                   proposed_by: str = "agent",
                   source_quotes: dict[int, str] | None = None,
                   access_policy: dict | None = None) -> dict:
    title, body, ids = _clean(kind, title, body, source_ids)
    quotes = source_quotes or {}
    if any(type(key) is not int or key not in ids or not isinstance(value, str)
           or len(value) > 500 for key, value in quotes.items()):
        raise ValueError("Each quote must belong to a source and be at most 500 characters")
    with db.conn() as c:
        placeholders = ",".join("?" for _ in ids)
        found = c.execute(
            f"SELECT id,ocr_text,timestamp,source FROM captures "
            f"WHERE id IN ({placeholders}) AND +is_private = 0", ids
        ).fetchall()
        if len(found) != len(ids):
            raise ValueError("One or more sources are unavailable")
        if access_policy:
            from agent_grants import capture_allowed
            if any(not capture_allowed(dict(row), access_policy) for row in found):
                raise ValueError("One or more sources are outside the agent grant")
        source_text = {row["id"]: row["ocr_text"] or "" for row in found}
        quotes = {key: value.strip() for key, value in quotes.items()}
        if any(value and value not in source_text[key] for key, value in quotes.items()):
            raise ValueError("A quoted passage was not found in its source text")
        cursor = c.execute(
            "INSERT INTO memory_proposals(kind,title,body,proposed_by) VALUES (?,?,?,?)",
            (kind, title, body, proposed_by[:100]),
        )
        proposal_id = cursor.lastrowid
        c.executemany(
            "INSERT INTO memory_proposal_evidence(proposal_id,capture_id,quote) VALUES (?,?,?)",
            [(proposal_id, capture_id, quotes.get(capture_id, "")) for capture_id in ids],
        )
    return get_proposal(proposal_id)


def get_proposal(proposal_id: int) -> dict | None:
    with db.conn() as c:
        row = c.execute("SELECT * FROM memory_proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            return None
        sources = c.execute(
            "SELECT c.id, c.timestamp, c.app_name, c.window_title, c.source, e.quote "
            "FROM memory_proposal_evidence e JOIN captures c ON c.id=e.capture_id "
            "WHERE e.proposal_id=? ORDER BY c.timestamp DESC", (proposal_id,)
        ).fetchall()
    return {**dict(row), "sources": [dict(source) for source in sources]}


def list_proposals(state: str = "pending", limit: int = 100) -> list[dict]:
    if state not in ("pending", "accepted", "rejected"):
        raise ValueError("Invalid proposal state")
    with db.conn() as c:
        ids = [row[0] for row in c.execute(
            "SELECT id FROM memory_proposals WHERE state=? ORDER BY created_at DESC,id DESC LIMIT ?",
            (state, min(max(limit, 1), 200)),
        ).fetchall()]
    return [get_proposal(proposal_id) for proposal_id in ids]


def review_proposal(proposal_id: int, accept: bool) -> dict:
    """Accept or reject exactly once; acceptance creates a linked memory atomically."""
    with db.conn() as c:
        proposal = c.execute(
            "SELECT * FROM memory_proposals WHERE id=? AND state='pending'", (proposal_id,)
        ).fetchone()
        if not proposal:
            raise ValueError("Pending proposal not found")
        evidence = c.execute(
            "SELECT capture_id,quote FROM memory_proposal_evidence WHERE proposal_id=?", (proposal_id,)
        ).fetchall()
        if not evidence:
            raise ValueError("Proposal has no surviving evidence")
        if accept:
            current_sources = c.execute(
                "SELECT e.capture_id,e.quote,c.ocr_text,c.is_private "
                "FROM memory_proposal_evidence e JOIN captures c ON c.id=e.capture_id "
                "WHERE e.proposal_id=?", (proposal_id,),
            ).fetchall()
            if (len(current_sources) != len(evidence)
                    or any(source["is_private"] or
                           (source["quote"] and source["quote"] not in (source["ocr_text"] or ""))
                           for source in current_sources)):
                raise ValueError("Proposal evidence changed; review its sources before accepting")
            cursor = c.execute(
                "INSERT INTO memory_objects(kind,title,body,created_from_proposal) "
                "VALUES (?,?,?,?)",
                (proposal["kind"], proposal["title"], proposal["body"], proposal_id),
            )
            memory_id = cursor.lastrowid
            c.executemany(
                "INSERT INTO memory_evidence(memory_id,capture_id,quote) VALUES (?,?,?)",
                [(memory_id, row["capture_id"], row["quote"]) for row in evidence],
            )
            c.execute(
                "INSERT INTO memory_revisions(memory_id,version,title,body,status,certainty,reason) "
                "VALUES (?,1,?,?,'active','inferred','Approved proposal')",
                (memory_id, proposal["title"], proposal["body"]),
            )
            _snapshot_evidence(c, memory_id, 1, evidence)
        else:
            memory_id = None
        c.execute(
            "UPDATE memory_proposals SET state=?, reviewed_at=unixepoch() WHERE id=?",
            ("accepted" if accept else "rejected", proposal_id),
        )
    return {"proposal_id": proposal_id, "accepted": accept, "memory_id": memory_id}


def list_memories(kind: str | None = None, limit: int = 100,
                  include_retracted: bool = False, offset: int = 0,
                  query: str = "", source_id: int | None = None,
                  from_ts: int | None = None, to_ts: int | None = None) -> list[dict]:
    if kind and kind not in KINDS:
        raise ValueError("Invalid memory kind")
    query = " ".join(query.split())
    if len(query) > 200:
        raise ValueError("Memory query is too long")
    if source_id is not None and source_id < 1:
        raise ValueError("Source ID must be positive")
    if from_ts is not None and to_ts is not None and from_ts > to_ts:
        raise ValueError("Start time must not exceed end time")
    with db.conn() as c:
        sql = "SELECT m.*, COALESCE((SELECT MAX(version) FROM memory_revisions r "
        sql += "WHERE r.memory_id=m.id),1) AS version FROM memory_objects m WHERE 1=1"
        params = []
        if not include_retracted:
            sql += " AND m.status='active'"
        if kind:
            sql += " AND m.kind=?"
            params.append(kind)
        if query:
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql += " AND (m.title LIKE ? ESCAPE '\\' OR m.body LIKE ? ESCAPE '\\')"
            params.extend((f"%{escaped}%", f"%{escaped}%"))
        if source_id is not None or from_ts is not None or to_ts is not None:
            sql += (" AND EXISTS (SELECT 1 FROM memory_evidence e "
                    "JOIN captures c ON c.id=e.capture_id WHERE e.memory_id=m.id")
            if source_id is not None:
                sql += " AND c.id=?"
                params.append(source_id)
            if from_ts is not None:
                sql += " AND c.timestamp>=?"
                params.append(from_ts)
            if to_ts is not None:
                sql += " AND c.timestamp<=?"
                params.append(to_ts)
            sql += ")"
        sql += " ORDER BY m.updated_at DESC,m.id DESC LIMIT ? OFFSET ?"
        params.extend((min(max(limit, 1), 200), max(offset, 0)))
        rows = c.execute(sql, params).fetchall()
        memories = []
        cutoff = int(time.time()) - 90 * 86400
        for row in rows:
            sources, evidence = _memory_sources(c, row["id"])
            memories.append({**dict(row), "sources": sources,
                             "review_signals": _evidence_signals(evidence, cutoff)
                             if row["status"] == "active" else []})
    return memories


def list_memories_for_grant(grant: dict, kind: str | None = None,
                            limit: int = 100, query: str = "",
                            source_id: int | None = None,
                            from_ts: int | None = None,
                            to_ts: int | None = None) -> list[dict]:
    """Apply source access before the response limit, including older eligible rows."""
    from agent_grants import allowed_capture_ids, memory_allowed

    if kind and kind not in KINDS:
        raise ValueError("Invalid memory kind")
    if source_id is not None and source_id < 1:
        raise ValueError("Source ID must be positive")
    if from_ts is not None and to_ts is not None and from_ts > to_ts:
        raise ValueError("Start time must not exceed end time")
    wanted = min(max(limit, 1), 200)
    allowed_ids = allowed_capture_ids(grant)
    if allowed_ids == []:
        return []
    if allowed_ids is not None:
        allowed_ids = set(allowed_ids)
    result = []
    offset = 0
    while len(result) < wanted:
        page = list_memories(kind, 200, offset=offset, query=query,
                             source_id=source_id, from_ts=from_ts, to_ts=to_ts)
        if not page:
            break
        result.extend(memory for memory in page
                      if memory_allowed(memory, grant, allowed_ids=allowed_ids))
        offset += len(page)
        if len(page) < 200:
            break
    return result[:wanted]


def get_memory(memory_id: int) -> dict | None:
    with db.conn() as c:
        row = c.execute(
            "SELECT m.*, COALESCE((SELECT MAX(version) FROM memory_revisions r "
            "WHERE r.memory_id=m.id),1) AS version FROM memory_objects m WHERE m.id=?",
            (memory_id,),
        ).fetchone()
        if not row:
            return None
        sources, evidence = _memory_sources(c, memory_id)
        revisions = c.execute(
            "SELECT version,title,body,status,certainty,reason,changed_at,evidence_count "
            "FROM memory_revisions "
            "WHERE memory_id=? ORDER BY version DESC", (memory_id,),
        ).fetchall()
        revision_sources = c.execute(
            "SELECT e.version,c.id,c.timestamp,c.app_name,c.window_title,c.source,e.quote "
            "FROM memory_revision_evidence e JOIN captures c ON c.id=e.capture_id "
            "WHERE e.memory_id=? ORDER BY e.version DESC,c.timestamp DESC", (memory_id,),
        ).fetchall()
    revisions_out = []
    for revision in revisions:
        linked = [{key: source[key] for key in ("id", "timestamp", "app_name",
                                               "window_title", "source", "quote")}
                  for source in revision_sources if source["version"] == revision["version"]]
        revisions_out.append({**dict(revision), "evidence_sources": linked})
    return {**dict(row), "sources": sources,
            "review_signals": _evidence_signals(evidence, int(time.time()) - 90 * 86400)
            if row["status"] == "active" else [],
            "revisions": revisions_out}


def revise_memory(memory_id: int, expected_version: int, title: str, body: str,
                  status: str, reason: str, certainty: str = "inferred") -> dict:
    title, body, reason = title.strip(), body.strip(), reason.strip()
    if not title or len(title) > 200 or not body or len(body) > 4000:
        raise ValueError("Title or body is empty or too long")
    if status not in ("active", "retracted") or not reason or len(reason) > 500:
        raise ValueError("Invalid status or missing reason")
    if certainty not in CERTAINTIES:
        raise ValueError("Invalid certainty")
    with db.conn() as c:
        row = c.execute("SELECT * FROM memory_objects WHERE id=?", (memory_id,)).fetchone()
        if not row:
            raise ValueError("Memory not found")
        version = c.execute(
            "SELECT COALESCE(MAX(version),0) FROM memory_revisions WHERE memory_id=?",
            (memory_id,),
        ).fetchone()[0]
        # Older databases may have approved memories from before revision tracking.
        if version == 0:
            c.execute(
                "INSERT INTO memory_revisions(memory_id,version,title,body,status,certainty,reason,changed_at) "
                "VALUES (?,1,?,?,?,?, 'Original approved memory',?)",
                (memory_id, row["title"], row["body"], row["status"],
                 row["certainty"], row["created_at"]),
            )
            original_evidence = c.execute(
                "SELECT capture_id,quote FROM memory_evidence WHERE memory_id=?", (memory_id,)
            ).fetchall()
            _snapshot_evidence(c, memory_id, 1, original_evidence)
            version = 1
        if expected_version != version:
            raise ValueError("Memory changed since it was loaded; refresh before editing")
        c.execute(
            "UPDATE memory_objects SET title=?,body=?,status=?,certainty=?,updated_at=unixepoch() WHERE id=?",
            (title, body, status, certainty, memory_id),
        )
        c.execute(
            "INSERT INTO memory_revisions(memory_id,version,title,body,status,certainty,reason) "
            "VALUES (?,?,?,?,?,?,?)",
            (memory_id, version + 1, title, body, status, certainty, reason),
        )
        current_evidence = c.execute(
            "SELECT capture_id,quote FROM memory_evidence WHERE memory_id=?", (memory_id,)
        ).fetchall()
        _snapshot_evidence(c, memory_id, version + 1, current_evidence)
    return get_memory(memory_id)


def replace_memory_evidence(memory_id: int, expected_version: int,
                            source_ids: list[int], source_quotes: dict[int, str],
                            reason: str) -> dict:
    """Let a person repair current proof while retaining versioned, deletable provenance."""
    reason = reason.strip()
    if not reason or len(reason) > 500:
        raise ValueError("A reason is required and must be at most 500 characters")
    if (not source_ids or len(source_ids) > 20
            or any(type(source_id) is not int or source_id < 1 for source_id in source_ids)
            or len(set(source_ids)) != len(source_ids)):
        raise ValueError("Provide 1–20 distinct valid source IDs")
    if any(type(key) is not int or key not in source_ids or not isinstance(value, str)
           or len(value) > 500 for key, value in source_quotes.items()):
        raise ValueError("Each quote must belong to a source and be at most 500 characters")
    quotes = {key: value.strip() for key, value in source_quotes.items()}
    with db.conn() as c:
        row = c.execute("SELECT * FROM memory_objects WHERE id=?", (memory_id,)).fetchone()
        if not row:
            raise ValueError("Memory not found")
        if row["status"] != "active":
            raise ValueError("Only active memories can have their evidence repaired")
        version = c.execute(
            "SELECT COALESCE(MAX(version),0) FROM memory_revisions WHERE memory_id=?",
            (memory_id,),
        ).fetchone()[0]
        if version == 0:
            c.execute(
                "INSERT INTO memory_revisions(memory_id,version,title,body,status,certainty,reason,changed_at) "
                "VALUES (?,1,?,?,?,?, 'Original approved memory',?)",
                (memory_id, row["title"], row["body"], row["status"],
                 row["certainty"], row["created_at"]),
            )
            original = c.execute(
                "SELECT capture_id,quote FROM memory_evidence WHERE memory_id=?", (memory_id,)
            ).fetchall()
            _snapshot_evidence(c, memory_id, 1, original)
            version = 1
        if expected_version != version:
            raise ValueError("Memory changed since it was loaded; refresh before editing")
        placeholders = ",".join("?" for _ in source_ids)
        found = c.execute(
            f"SELECT id,ocr_text FROM captures WHERE id IN ({placeholders}) AND +is_private=0",
            source_ids,
        ).fetchall()
        if len(found) != len(source_ids):
            raise ValueError("One or more sources are unavailable")
        source_text = {source["id"]: source["ocr_text"] or "" for source in found}
        if any(quote and quote not in source_text[source_id]
               for source_id, quote in quotes.items()):
            raise ValueError("A quoted passage was not found in its source text")
        replacement = sorted((source_id, quotes.get(source_id, "")) for source_id in source_ids)
        previous = sorted((source["capture_id"], source["quote"]) for source in c.execute(
            "SELECT capture_id,quote FROM memory_evidence WHERE memory_id=?", (memory_id,)
        ))
        if replacement == previous:
            raise ValueError("Evidence is unchanged")
        c.execute("DELETE FROM memory_evidence WHERE memory_id=?", (memory_id,))
        c.executemany(
            "INSERT INTO memory_evidence(memory_id,capture_id,quote) VALUES (?,?,?)",
            [(memory_id, source_id, quote) for source_id, quote in replacement],
        )
        c.execute("UPDATE memory_objects SET updated_at=unixepoch() WHERE id=?", (memory_id,))
        c.execute(
            "INSERT INTO memory_revisions(memory_id,version,title,body,status,certainty,reason) "
            "VALUES (?,?,?,?,?,?,?)",
            (memory_id, version + 1, row["title"], row["body"],
             row["status"], row["certainty"], reason),
        )
        _snapshot_evidence(c, memory_id, version + 1,
                           [{"capture_id": source_id, "quote": quote}
                            for source_id, quote in replacement])
    return get_memory(memory_id)
