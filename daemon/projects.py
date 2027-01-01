"""Explicit local project spaces for selectively sharing captures with agents."""

from db import db
from vault import sqlite3


def create_project(name: str) -> dict:
    name = name.strip()
    if not name or len(name) > 100:
        raise ValueError("Project name must contain 1–100 characters")
    try:
        with db.conn() as c:
            project_id = c.execute("INSERT INTO projects(name) VALUES (?)", (name,)).lastrowid
    except sqlite3.IntegrityError as exc:
        raise ValueError("A project with this name already exists") from exc
    return {"id": project_id, "name": name, "captures": []}


def list_projects() -> list[dict]:
    with db.conn() as c:
        projects = [dict(row) for row in c.execute(
            "SELECT id,name,created_at FROM projects ORDER BY name COLLATE NOCASE"
        )]
        for project in projects:
            project["captures"] = [dict(row) for row in c.execute(
                "SELECT c.id,c.window_title,c.app_name,c.source,c.timestamp "
                "FROM project_captures pc JOIN captures c ON c.id=pc.capture_id "
                "WHERE pc.project_id=? AND c.is_private=0 ORDER BY pc.added_at DESC,c.id DESC",
                (project["id"],),
            )]
    return projects


def add_captures(project_id: int, capture_ids: list[int]) -> dict:
    if (not capture_ids or len(capture_ids) > 100 or
            any(type(i) is not int or i < 1 for i in capture_ids) or
            len(set(capture_ids)) != len(capture_ids)):
        raise ValueError("Select 1–100 distinct capture IDs")
    with db.conn() as c:
        if not c.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
            raise ValueError("Project not found")
        placeholders = ",".join("?" for _ in capture_ids)
        count = c.execute(
            f"SELECT COUNT(*) FROM captures WHERE id IN ({placeholders}) AND +is_private=0",
            capture_ids,
        ).fetchone()[0]
        if count != len(capture_ids):
            raise ValueError("One or more captures are unavailable")
        c.executemany("INSERT OR IGNORE INTO project_captures(project_id,capture_id) VALUES (?,?)",
                      [(project_id, capture_id) for capture_id in capture_ids])
    return {"project_id": project_id, "capture_ids": capture_ids}


def remove_capture(project_id: int, capture_id: int) -> bool:
    with db.conn() as c:
        result = c.execute("DELETE FROM project_captures WHERE project_id=? AND capture_id=?",
                           (project_id, capture_id))
    return result.rowcount == 1


def delete_project(project_id: int) -> bool:
    with db.conn() as c:
        result = c.execute("DELETE FROM projects WHERE id=?", (project_id,))
    return result.rowcount == 1
