"""Version-pinned suggestions to correct or retract approved memories."""
from db import db
from memory_objects import get_memory, _snapshot_evidence


def propose_change(memory_id: int, expected_version: int, action: str,
                   title: str, body: str, reason: str, proposed_by: str,
                   access_policy: dict | None = None) -> dict:
    if action not in ("correct", "retract"):
        raise ValueError("Invalid change action")
    title, body, reason = title.strip(), body.strip(), reason.strip()
    if (not title or len(title) > 200 or not body or len(body) > 4000
            or not reason or len(reason) > 500):
        raise ValueError("Title, body or reason is empty or too long")
    memory = get_memory(memory_id)
    if not memory or memory["status"] != "active":
        raise ValueError("Active memory not found")
    if access_policy:
        from agent_grants import memory_allowed
        if not memory_allowed(memory, access_policy):
            raise ValueError("Memory is outside the agent grant")
    if expected_version != memory["version"]:
        raise ValueError("Memory changed; refresh before proposing")
    if action == "retract" and (title != memory["title"] or body != memory["body"]):
        raise ValueError("Retraction must keep the original text")
    with db.conn() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT status FROM memory_objects WHERE id=?", (memory_id,)).fetchone()
        version = c.execute("SELECT COALESCE(MAX(version),0) FROM memory_revisions WHERE memory_id=?",
                            (memory_id,)).fetchone()[0]
        if not row or row["status"] != "active" or max(version, 1) != expected_version:
            raise ValueError("Memory changed; refresh before proposing")
        cursor = c.execute(
            "INSERT INTO memory_change_proposals"
            "(memory_id,base_version,action,title,body,reason,proposed_by) "
            "VALUES (?,?,?,?,?,?,?)",
            (memory_id, expected_version, action, title, body, reason, proposed_by[:100]),
        )
        proposal_id = cursor.lastrowid
    # Agent response must not expose revision history, which may predate its grant.
    return {"id": proposal_id, "memory_id": memory_id, "base_version": expected_version,
            "action": action, "state": "pending"}


def get_change(proposal_id: int) -> dict | None:
    with db.conn() as c:
        row = c.execute("SELECT * FROM memory_change_proposals WHERE id=?",
                        (proposal_id,)).fetchone()
    if not row:
        return None
    return {**dict(row), "memory": get_memory(row["memory_id"])}


def list_changes(state: str = "pending", limit: int = 100) -> list[dict]:
    if state not in ("pending", "accepted", "rejected"):
        raise ValueError("Invalid proposal state")
    with db.conn() as c:
        ids = [row[0] for row in c.execute(
            "SELECT id FROM memory_change_proposals WHERE state=? "
            "ORDER BY created_at DESC,id DESC LIMIT ?",
            (state, min(max(limit, 1), 200)),
        )]
    return [get_change(proposal_id) for proposal_id in ids]


def review_change(proposal_id: int, accept: bool) -> dict:
    with db.conn() as c:
        c.execute("BEGIN IMMEDIATE")
        proposal = c.execute("SELECT * FROM memory_change_proposals "
                             "WHERE id=? AND state='pending'", (proposal_id,)).fetchone()
        if not proposal:
            raise ValueError("Pending change proposal not found")
        if accept:
            memory_id = proposal["memory_id"]
            memory = c.execute("SELECT * FROM memory_objects WHERE id=?", (memory_id,)).fetchone()
            version = c.execute("SELECT COALESCE(MAX(version),0) FROM memory_revisions "
                                "WHERE memory_id=?", (memory_id,)).fetchone()[0]
            if not memory or memory["status"] != "active" or max(version, 1) != proposal["base_version"]:
                raise ValueError("Memory changed since proposal; review again")
            evidence = c.execute(
                "SELECT e.capture_id,e.quote,c.is_private,c.ocr_text FROM memory_evidence e "
                "JOIN captures c ON c.id=e.capture_id WHERE e.memory_id=?", (memory_id,),
            ).fetchall()
            if (not evidence or any(source["is_private"] or
                    (source["quote"] and source["quote"] not in (source["ocr_text"] or ""))
                    for source in evidence)):
                raise ValueError("Memory evidence changed; review its sources")
            status = "retracted" if proposal["action"] == "retract" else "active"
            c.execute("UPDATE memory_objects SET title=?,body=?,status=?,updated_at=unixepoch() "
                      "WHERE id=?", (proposal["title"], proposal["body"], status, memory_id))
            c.execute("INSERT INTO memory_revisions"
                      "(memory_id,version,title,body,status,certainty,reason) "
                      "VALUES (?,?,?,?,?,?,?)",
                      (memory_id, version + 1, proposal["title"], proposal["body"],
                       status, memory["certainty"], proposal["reason"]))
            _snapshot_evidence(c, memory_id, version + 1, evidence)
        c.execute("UPDATE memory_change_proposals SET state=?,reviewed_at=unixepoch() "
                  "WHERE id=?", ("accepted" if accept else "rejected", proposal_id))
    return {"proposal_id": proposal_id, "accepted": accept,
            "memory_id": proposal["memory_id"]}
