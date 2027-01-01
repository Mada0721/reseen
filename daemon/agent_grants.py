"""Revocable, operation-scoped local API credentials for external agents."""
import hashlib
import hmac
import json
import secrets
import threading
import time
from contextlib import contextmanager

from db import db

SCOPES = {"context.read", "memory.read", "memory.propose", "capture.write"}
LONGEST = 366 * 86400      # seconds


class Ended(ValueError):
    """The access was revoked or expired while its request was prepared."""


_writing = threading.RLock()


@contextmanager
def writing(grant: dict | None):
    """What an agent writes and a revocation never overlap: once "revoked" is said, nothing more enters."""
    with _writing:
        if grant and not is_active(grant["id"]):
            raise Ended("This access has ended")
        yield


def is_active(grant_id: int) -> bool:
    with db.conn() as c:
        return c.execute("SELECT 1 FROM agent_grants WHERE id=? AND revoked_at IS NULL "
                         "AND (expires_at IS NULL OR expires_at>?)", (grant_id, int(time.time()))).fetchone() is not None


def limits(scopes: list[str], not_before: int | None = None,
           source_types: list[str] | None = None,
           source_ids: list[int] | None = None,
           project_ids: list[int] | None = None,
           expires_at: int | None = None) -> dict:
    """The access that these choices give, checked: the same for its preview and for its key."""
    if not scopes or len(set(scopes)) != len(scopes) or any(s not in SCOPES for s in scopes):
        raise ValueError("Select valid, distinct scopes")
    if not_before is not None and (type(not_before) is not int or not_before < 0):
        raise ValueError("Invalid earliest timestamp")
    if expires_at is not None and (type(expires_at) is not int or expires_at <= time.time()):
        raise ValueError("Expiry must be in the future")
    source_types = source_types or []
    if (len(source_types) > 20 or any(not isinstance(s, str) or not s.strip()
         or len(s) > 40 for s in source_types)):
        raise ValueError("Invalid source types")
    source_types = [s.strip().lower() for s in source_types]
    if len(set(source_types)) != len(source_types):
        raise ValueError("Duplicate source types")
    if "capture.write" in scopes and source_types and "agent_note" not in source_types:
        raise ValueError("Writing requires agent_note among permitted source types")
    source_ids = source_ids or []
    if (len(source_ids) > 100 or any(type(i) is not int or i < 1 for i in source_ids)
            or len(set(source_ids)) != len(source_ids)):
        raise ValueError("Select distinct, valid capture IDs")
    project_ids = project_ids or []
    if (len(project_ids) > 20 or any(type(i) is not int or i < 1 for i in project_ids)
            or len(set(project_ids)) != len(project_ids)):
        raise ValueError("Select distinct, valid project IDs")
    if "capture.write" in scopes and (source_ids or project_ids):
        raise ValueError("Writing requires a separate key without capture or project restrictions")
    if project_ids:
        with db.conn() as c:
            placeholders = ",".join("?" for _ in project_ids)
            count = c.execute(f"SELECT COUNT(*) FROM projects WHERE id IN ({placeholders})",
                              project_ids).fetchone()[0]
        if count != len(project_ids):
            raise ValueError("One or more projects are unavailable")
    if source_ids:
        with db.conn() as c:
            placeholders = ",".join("?" for _ in source_ids)
            rows = c.execute(
                f"SELECT id,timestamp,source,is_private FROM captures WHERE id IN ({placeholders})",
                source_ids,
            ).fetchall()
        if len(rows) != len(source_ids) or any(
            not capture_allowed(dict(row), {"not_before": not_before,
                                            "source_types": source_types}) for row in rows
        ):
            raise ValueError("One or more captures are unavailable under this grant")
    return {"scopes": scopes, "not_before": not_before, "source_types": source_types,
            "source_ids": source_ids, "project_ids": project_ids, "expires_at": expires_at}


def create_grant(name: str, scopes: list[str], not_before: int | None = None,
                 source_types: list[str] | None = None,
                 source_ids: list[int] | None = None,
                 project_ids: list[int] | None = None,
                 expires_at: int | None = None) -> dict:
    name = name.strip()
    if not name or len(name) > 100:
        raise ValueError("Agent name must contain 1–100 characters")
    policy = limits(scopes, not_before, source_types, source_ids, project_ids, expires_at)
    token = "oma_" + secrets.token_urlsafe(48)
    digest = hashlib.sha256(token.encode()).hexdigest()
    with db.conn() as c:
        cursor = c.execute(
            "INSERT INTO agent_grants(name,token_hash,scopes,not_before,source_types,source_ids,project_ids,expires_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (name, digest, json.dumps(scopes), not_before, json.dumps(policy["source_types"]),
             json.dumps(policy["source_ids"]), json.dumps(policy["project_ids"]), expires_at),
        )
        grant_id = cursor.lastrowid
    return {"id": grant_id, "name": name, **policy, "token": token}


def find_grant(token: str) -> dict | None:
    if not token.startswith("oma_") or len(token) > 100:
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    with db.conn() as c:
        row = c.execute(
            "SELECT id,name,token_hash,scopes,not_before,source_types,source_ids,project_ids,created_at,expires_at FROM agent_grants "
            "WHERE token_hash=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",
            (digest, int(time.time())),
        ).fetchone()
    if not row or not hmac.compare_digest(row["token_hash"], digest):
        return None
    return {"id": row["id"], "name": row["name"],
            "scopes": json.loads(row["scopes"]), "not_before": row["not_before"],
            "source_types": json.loads(row["source_types"]),
            "source_ids": json.loads(row["source_ids"]),
            "project_ids": json.loads(row["project_ids"]),
            "created_at": row["created_at"], "expires_at": row["expires_at"]}


def required_scope(method: str, path: str) -> str | None:
    if method == "POST" and path == "/api/insights/context-pack":
        return "context.read"
    if method == "POST" and path in ("/api/agent-data/answer", "/api/agent-data/search"):
        return "context.read"
    if method == "POST" and path == "/api/agent-data/note":
        return "capture.write"
    if method == "GET" and path in ("/api/agent-data/recent", "/api/agent-data/today"):
        return "context.read"
    if method == "GET" and (path == "/api/memory" or
                            (path.startswith("/api/memory/") and
                             path.removeprefix("/api/memory/").isdigit())):
        return "memory.read"
    if method == "POST" and path in ("/api/memory/proposals", "/api/memory/change-proposals"):
        return "memory.propose"
    return None


def list_grants() -> list[dict]:
    with db.conn() as c:
        rows = c.execute(
            "SELECT id,name,scopes,not_before,source_types,source_ids,project_ids,created_at,revoked_at,expires_at FROM agent_grants "
            "ORDER BY id DESC"
        ).fetchall()
    return [{**dict(row), "scopes": json.loads(row["scopes"]),
             "source_types": json.loads(row["source_types"]),
             "source_ids": json.loads(row["source_ids"]),
             "project_ids": json.loads(row["project_ids"]),
             "expired": row["expires_at"] is not None and row["expires_at"] <= time.time()}
            for row in rows]


def allowed_capture_ids(grant: dict) -> list[int] | None:
    """None means unrestricted; an empty list means a scoped grant has no matches."""
    source_ids = grant.get("source_ids") or []
    project_ids = grant.get("project_ids") or []
    if not source_ids and not project_ids:
        return None
    allowed = set(source_ids) if source_ids else None
    if project_ids:
        placeholders = ",".join("?" for _ in project_ids)
        with db.conn() as c:
            project_captures = {row[0] for row in c.execute(
                f"SELECT DISTINCT pc.capture_id FROM project_captures pc "
                f"JOIN captures c ON c.id=pc.capture_id WHERE pc.project_id IN ({placeholders}) "
                "AND c.is_private=0", project_ids)}
        allowed = project_captures if allowed is None else allowed & project_captures
    return sorted(allowed)


def capture_allowed(capture: dict, grant: dict) -> bool:
    earliest = grant.get("not_before")
    sources = grant.get("source_types") or []
    ids = allowed_capture_ids(grant)
    return (not capture.get("is_private")
            and (ids is None or capture.get("id") in ids)
            and (earliest is None or (capture.get("timestamp") or 0) >= earliest)
            and (not sources or (capture.get("source") or "screen").lower() in sources))


_UNSET = object()


def memory_allowed(memory: dict, grant: dict, allowed_ids=_UNSET) -> bool:
    evidence = memory.get("sources") or []
    if not evidence:
        return False
    ids = allowed_capture_ids(grant) if allowed_ids is _UNSET else allowed_ids
    earliest = grant.get("not_before")
    source_types = grant.get("source_types") or []
    return all(not source.get("is_private")
               and (ids is None or source.get("id") in ids)
               and (earliest is None or (source.get("timestamp") or 0) >= earliest)
               and (not source_types or (source.get("source") or "screen").lower() in source_types)
               for source in evidence)


def revoke_grant(grant_id: int, temporary_only: bool = False) -> bool:
    """temporary_only reaches nothing but an access to chosen captures that ends by itself."""
    with _writing, db.conn() as c:
        cursor = c.execute(
            "UPDATE agent_grants SET revoked_at=unixepoch() WHERE id=? AND revoked_at IS NULL"
            + (" AND expires_at IS NOT NULL AND source_ids<>'[]'" if temporary_only else ""), (grant_id,),
        )
    return cursor.rowcount == 1


def log_access(agent_id: int, method: str, path: str, allowed: bool,
               status_code: int | None = None, captures=(), memories=()) -> None:
    """`captures` and `memories`: the numbers of what was given."""
    with db.conn() as c:
        access_id = c.execute(
            "INSERT INTO agent_access_log(agent_id,method,path,allowed,status_code) "
            "VALUES (?,?,?,?,?)",
            (agent_id, method[:10], path[:300], int(allowed), status_code),
        ).lastrowid
        # Deleted just now, an item is still one that was given.
        for column, table, numbers in (("capture_id", "captures", captures), ("memory_id", "memory_objects", memories)):
            c.executemany(f"INSERT INTO agent_access_items(access_id,{column}) VALUES (?,(SELECT id FROM {table} WHERE id=?))",
                          [(access_id, number) for number in sorted(set(numbers))])


_refusals: dict[tuple, float] = {}


def log_refusal(agent_id: int | None, method: str, path: str, status_code: int) -> None:
    """One line a minute for the same refusal: a program that insists must not fill the disk.
    `path` must be one of ours, never the words of the caller."""
    now = time.monotonic()
    key = agent_id, method, path, status_code
    if now - _refusals.get(key, float("-inf")) < 60:
        return
    for old in [k for k, at in _refusals.items() if now - at >= 60]:
        del _refusals[old]
    _refusals[key] = now
    log_access(agent_id, method, path, False, status_code)


ACTIONS = {"context-pack": "search", "search": "search", "recent": "recent", "today": "today",
           "answer": "question", "proposals": "proposal", "change-proposals": "correction", "note": "note",
           "memory": "memories", "mcp": "connection", "tools": "connection", "v1": "connection"}


def _action(path: str) -> str:
    if path.startswith("/v1/tools/"):
        return "connection"
    last = path.rstrip("/").rsplit("/", 1)[-1]
    return "memories" if last.isdigit() and path.startswith("/api/memory/") else ACTIONS.get(last, "other")


def list_access(limit: int = 100) -> list[dict]:
    """Who, when, what for, and which items. An item deleted or hidden since has no name any more."""
    with db.conn() as c:
        rows = c.execute(
            "SELECT l.id,l.agent_id,g.name AS agent_name,l.method,l.path,l.allowed,"
            "l.status_code,l.occurred_at FROM agent_access_log l "
            "LEFT JOIN agent_grants g ON g.id=l.agent_id "
            "ORDER BY l.id DESC LIMIT ?", (min(max(limit, 1), 500),),
        ).fetchall()
        items = {row["id"]: [] for row in rows}
        for item in c.execute(
                "SELECT i.access_id,i.capture_id,i.memory_id,c.window_title,c.app_name,c.timestamp,m.title "
                "FROM agent_access_items i LEFT JOIN captures c ON c.id=i.capture_id AND c.is_private=0 "
                "LEFT JOIN memory_objects m ON m.id=i.memory_id WHERE i.access_id>=? AND i.access_id<=? ORDER BY i.rowid",
                (min(items, default=0), max(items, default=0))):
            if item["title"] is not None:
                items[item["access_id"]].append({"kind": "memory", "id": item["memory_id"], "title": item["title"]})
            elif item["timestamp"] is not None:
                items[item["access_id"]].append({"kind": "capture", "id": item["capture_id"],
                                                 "title": item["window_title"] or item["app_name"] or ""})
            else:
                items[item["access_id"]].append(None)
    return [{**dict(row), "action": _action(row["path"]), "given": len(items[row["id"]]),
             "items": [item for item in items[row["id"]] if item]} for row in rows]
