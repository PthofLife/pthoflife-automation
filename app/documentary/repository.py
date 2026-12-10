"""Persistence for documentary projects and psychology ideas."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from app.database import connect


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_idea_batch(ideas: list[dict], provider: str = "local") -> dict:
    now = _now()
    project_id = str(uuid.uuid4())
    project_title = f"Psychology idea batch · {now[:10]}"
    with connect() as db:
        db.execute(
            "INSERT INTO documentary_projects (id,title,target_runtime_minutes,status,stage,created_at,updated_at) "
            "VALUES (?, ?, 10, 'idea', 'idea_generation', ?, ?)",
            (project_id, project_title, now, now),
        )
        for idea in ideas:
            db.execute(
                """INSERT INTO documentary_ideas
                   (id, project_id, title, description, category, audience_appeal,
                    suggested_hook, keywords_json, target_markets_json, status,
                    provider, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'saved', ?, ?, ?)""",
                (str(uuid.uuid4()), project_id, idea["title"], idea["description"],
                 idea["category"], idea["audience_appeal"], idea["suggested_hook"],
                 json.dumps(idea["keywords"], ensure_ascii=False),
                 json.dumps(["USA", "UK", "Canada", "Australia"]), provider, now, now),
            )
    return get_project(project_id)


def _idea(row) -> dict:
    result = dict(row)
    result["keywords"] = json.loads(result.pop("keywords_json"))
    result["target_markets"] = json.loads(result.pop("target_markets_json"))
    return result


def list_projects() -> list[dict]:
    with connect() as db:
        projects = db.execute("SELECT * FROM documentary_projects ORDER BY updated_at DESC").fetchall()
    return [get_project(project["id"]) for project in projects]


def get_project(project_id: str) -> dict | None:
    with connect() as db:
        project = db.execute("SELECT * FROM documentary_projects WHERE id=?", (project_id,)).fetchone()
        if not project:
            return None
        ideas = db.execute(
            "SELECT * FROM documentary_ideas WHERE project_id=? ORDER BY created_at, id", (project_id,)
        ).fetchall()
    return {**dict(project), "ideas": [_idea(row) for row in ideas]}


def get_idea(idea_id: str) -> dict | None:
    with connect() as db:
        row = db.execute("SELECT * FROM documentary_ideas WHERE id=?", (idea_id,)).fetchone()
    return _idea(row) if row else None


def update_idea_status(idea_id: str, status: str) -> dict | None:
    now = _now()
    with connect() as db:
        row = db.execute("SELECT project_id FROM documentary_ideas WHERE id=?", (idea_id,)).fetchone()
        if not row:
            return None
        db.execute("UPDATE documentary_ideas SET status=?, updated_at=? WHERE id=?", (status, now, idea_id))
        db.execute("UPDATE documentary_projects SET updated_at=? WHERE id=?", (now, row["project_id"]))
    return get_idea(idea_id)
