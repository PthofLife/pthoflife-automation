"""Persistence for documentary projects, ideas, research, scripts, and scenes.

Every write below runs on a single connection. SQLite allows one writer per
database, so a helper that opens a second connection to write while the first
one holds a write lock blocks until the busy timeout expires.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Optional

from app.database import connect
from app.documentary.ideas import CATEGORIES, TARGET_MARKETS
from app.documentary.research import ResearchArtifact, validate_verification_status
from app.documentary.scene_planning import MediaSource, SceneStatus, SceneType
from app.documentary.scriptwriting import DocumentaryScript, ScriptStatus


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Workflow stages, each paired with the label stored in the legacy `status`
# column. Stages advance in list order; `archived` sits outside the order and
# is never applied by automatic progression.
STAGE_STATUSES = {
    "idea_generation": "idea",
    "research": "research",
    "scriptwriting": "script",
    "production": "production",
    "review": "review",
    "complete": "complete",
    "archived": "archived",
}
STAGE_ORDER = tuple(stage for stage in STAGE_STATUSES if stage != "archived")
# Working states live in their own column: the `status` CHECK constraint cannot
# be widened in place, and it only permits the stage labels above.
WORKFLOW_STATUSES = ("active", "paused", "blocked")
PRIORITIES = ("low", "medium", "high", "critical")

PROJECT_METADATA_FIELDS = frozenset(
    {"name", "description", "target_markets", "target_runtime_minutes", "estimated_budget", "priority", "notes"}
)
SCENE_FIELDS = frozenset(
    {"title", "description", "scene_type", "start_time", "estimated_duration", "narration_text",
     "narration_style", "visual_intent", "status", "is_locked", "order_index", "primary_asset_id"}
)
SCENE_JSON_FIELDS = frozenset({"visual_prompt", "stock_footage_keywords", "assets", "faceless_techniques"})
# These JSON columns hold lists; an absent value is stored as an empty list, as
# in the column defaults, so readers always see a list. `visual_prompt` may be null.
SCENE_LIST_FIELDS = frozenset({"stock_footage_keywords", "assets", "faceless_techniques"})
ASSET_FIELDS = frozenset(
    {"file_path", "file_url", "thumbnail_path", "generation_prompt", "provider", "provider_model",
     "estimated_duration", "is_approved", "approval_notes"}
)


class SceneLockedError(RuntimeError):
    """Raised when a change other than unlocking would modify a locked scene."""


def _load_json(text: Optional[str]):
    return json.loads(text) if text else None


def _project(row) -> dict:
    """Public project shape: parsed target markets, plus `name` for the stored title."""
    result = dict(row)
    result["target_markets"] = _load_json(result.pop("target_markets_json")) or []
    result["name"] = result["title"]
    return result


def _target_runtime(value) -> int:
    """Validate the 8-15 minute documentary runtime and return it as an integer."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value not in range(8, 16):
        raise ValueError("Target runtime must be between 8 and 15 minutes.")
    return int(value)


def _project_row(db: sqlite3.Connection, project_id: str) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM documentary_projects WHERE id=?", (project_id,)).fetchone()


# `idea_id` marks a project that was started from an approved idea. Projects
# created to hold idea batches have no `idea_id` and are listed by list_projects.
_STARTED_PROJECTS_SQL = """
    SELECT p.*, i.title AS idea_title
    FROM documentary_projects p
    LEFT JOIN documentary_ideas i ON i.id = p.idea_id
    WHERE p.idea_id IS NOT NULL {clause}
    ORDER BY p.created_at DESC
"""


def create_project(data: dict) -> dict:
    """Start a documentary project for an idea.

    `name` is stored in the project `title` column. `target_markets` defaults
    to the markets of the linked idea.
    """
    name = str(data.get("name") or data.get("title") or "").strip()
    if not name:
        raise ValueError("A project name is required.")
    priority = data.get("priority") or "medium"
    if priority not in PRIORITIES:
        raise ValueError(f"Invalid priority: {priority}")
    runtime = _target_runtime(data.get("target_runtime_minutes", 10))
    markets = data.get("target_markets")
    if markets is not None and (
        not isinstance(markets, (list, tuple))
        or any(not isinstance(market, str) or not market.strip() for market in markets)
    ):
        raise ValueError("Target markets must be a list of non-empty strings.")
    idea_id = data.get("idea_id")
    if not idea_id:
        raise ValueError("An idea is required to start a documentary project.")
    now = _now()
    project_id = str(uuid.uuid4())

    with connect() as db:
        idea = db.execute(
            "SELECT target_markets_json FROM documentary_ideas WHERE id=?", (idea_id,)
        ).fetchone()
        if idea is None:
            raise ValueError(f"Idea {idea_id} not found")
        if markets is None:
            markets = _load_json(idea["target_markets_json"]) or list(TARGET_MARKETS)
        db.execute(
            """INSERT INTO documentary_projects
               (id, title, target_runtime_minutes, status, stage, created_at, updated_at,
                description, idea_id, target_markets_json, estimated_budget, priority, notes,
                workflow_status)
               VALUES (?, ?, ?, 'idea', 'idea_generation', ?, ?,
                       ?, ?, ?, ?, ?, ?, 'active')""",
            (
                project_id, name, int(runtime), now, now,
                str(data.get("description") or ""), idea_id,
                json.dumps(list(markets), ensure_ascii=False), data.get("estimated_budget"),
                priority, str(data.get("notes") or ""),
            )
        )
        # The idea may already be far along; a project started from it begins at
        # that point rather than back at idea generation.
        holder = db.execute(
            "SELECT p.stage FROM documentary_projects p JOIN documentary_ideas i ON i.project_id = p.id "
            "WHERE i.id=?", (idea_id,)
        ).fetchone()
        if holder and holder["stage"] in STAGE_ORDER:
            _advance_stage(db, project_id, holder["stage"], now)
    return get_project(project_id)


def get_project_by_id(project_id: str) -> dict | None:
    """Get a project by ID (alias for get_project)."""
    return get_project(project_id)


def get_projects_for_idea(idea_id: str) -> list[dict]:
    """List the documentary projects started from an idea, newest first."""
    with connect() as db:
        rows = db.execute(_STARTED_PROJECTS_SQL.format(clause="AND p.idea_id=?"), (idea_id,)).fetchall()
    return [_project(row) for row in rows]


def get_idea_projects(idea_id: str) -> list[dict]:
    """Get projects for an idea (alias for get_projects_for_idea)."""
    return get_projects_for_idea(idea_id)


def get_all_projects() -> list[dict]:
    """List every project started from an idea, newest first."""
    with connect() as db:
        rows = db.execute(_STARTED_PROJECTS_SQL.format(clause="")).fetchall()
    return [_project(row) for row in rows]


def update_project(project_id: str, changes: dict) -> dict | None:
    """Update project metadata. Only the supplied fields change."""
    columns, values = [], []
    for key, value in changes.items():
        if key not in PROJECT_METADATA_FIELDS:
            raise ValueError(f"Cannot update project field: {key}")
        if key == "name":
            value = str(value or "").strip()
            if not value:
                raise ValueError("Project name cannot be empty")
            columns.append("title")
        elif key == "target_markets":
            if not isinstance(value, (list, tuple)) or any(
                not isinstance(market, str) or not market.strip() for market in value
            ):
                raise ValueError("Target markets must be a list of non-empty strings.")
            columns.append("target_markets_json")
            value = json.dumps(list(value), ensure_ascii=False)
        else:
            if key == "priority" and value not in PRIORITIES:
                raise ValueError(f"Invalid priority: {value}")
            if key == "target_runtime_minutes":
                value = _target_runtime(value)
            columns.append(key)
        values.append(value)
    if not columns:
        raise ValueError("No fields to update")

    set_clause = ", ".join(f"{column}=?" for column in columns)
    with connect() as db:
        cursor = db.execute(
            f"UPDATE documentary_projects SET {set_clause}, updated_at=? WHERE id=?",
            (*values, _now(), project_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_project(project_id)


def update_project_status(project_id: str, status: str) -> dict | None:
    """Set the working state (active, paused, or blocked). The stage is unchanged."""
    if status not in WORKFLOW_STATUSES:
        raise ValueError(f"Invalid project status: {status}")
    with connect() as db:
        cursor = db.execute(
            "UPDATE documentary_projects SET workflow_status=?, updated_at=? WHERE id=?",
            (status, _now(), project_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_project(project_id)


def update_project_stage(project_id: str, stage: str) -> dict | None:
    """Move a project to a workflow stage and set `status` to its label."""
    if stage not in STAGE_STATUSES:
        raise ValueError(f"Invalid stage: {stage}")
    with connect() as db:
        cursor = db.execute(
            "UPDATE documentary_projects SET stage=?, status=?, updated_at=? WHERE id=?",
            (stage, STAGE_STATUSES[stage], _now(), project_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_project(project_id)


def _advance_stage(db: sqlite3.Connection, project_id: str, stage: str, now: str) -> None:
    """Move a project forward to `stage`; later and archived projects are left alone."""
    row = db.execute("SELECT stage FROM documentary_projects WHERE id=?", (project_id,)).fetchone()
    if row is None or row["stage"] == "archived":
        return
    current = STAGE_ORDER.index(row["stage"]) if row["stage"] in STAGE_ORDER else -1
    if current < STAGE_ORDER.index(stage):
        db.execute(
            "UPDATE documentary_projects SET stage=?, status=?, updated_at=? WHERE id=?",
            (stage, STAGE_STATUSES[stage], now, project_id),
        )


def _advance_for_idea(db: sqlite3.Connection, idea_id: str, stage: str, now: str) -> None:
    """Advance the idea's own project and every project started from it."""
    holder = db.execute("SELECT project_id FROM documentary_ideas WHERE id=?", (idea_id,)).fetchone()
    project_ids = [holder["project_id"]] if holder else []
    project_ids += [row["id"] for row in db.execute(
        "SELECT id FROM documentary_projects WHERE idea_id=?", (idea_id,)
    ).fetchall()]
    for project_id in project_ids:
        _advance_stage(db, project_id, stage, now)


def _touch(db: sqlite3.Connection, idea_id: str, now: str) -> None:
    """Bump the idea and its own project after a research, script, or scene change."""
    row = db.execute("SELECT project_id FROM documentary_ideas WHERE id=?", (idea_id,)).fetchone()
    if row is None:
        return
    db.execute("UPDATE documentary_ideas SET updated_at=? WHERE id=?", (now, idea_id))
    db.execute("UPDATE documentary_projects SET updated_at=? WHERE id=?", (now, row["project_id"]))


def create_idea(data: dict) -> dict:
    """Create a single idea in a project of its own."""
    category = data.get("category", "")
    if category not in CATEGORIES:
        raise ValueError(f"Invalid category: {category}")
    now = _now()
    idea_id = str(uuid.uuid4())
    project_id = str(uuid.uuid4())

    # Create a project for this idea
    with connect() as db:
        # Create project first
        db.execute(
            "INSERT INTO documentary_projects (id, title, target_runtime_minutes, status, stage, created_at, updated_at) "
            "VALUES (?, ?, ?, 'idea', 'idea_generation', ?, ?)",
            (project_id, f"Project for idea {idea_id[:8]}", 10, now, now)
        )

        # Create idea
        db.execute(
            """INSERT INTO documentary_ideas
               (id, project_id, title, description, category, audience_appeal,
                suggested_hook, keywords_json, target_markets_json, status,
                provider, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'saved', ?, ?, ?)""",
            (
                idea_id,
                project_id,
                data.get("title", ""),
                data.get("description", ""),
                category,
                data.get("audience_appeal", 7),
                data.get("suggested_hook", ""),
                json.dumps(data.get("keywords", []), ensure_ascii=False),
                json.dumps(data.get("target_markets", list(TARGET_MARKETS)), ensure_ascii=False),
                "manual",
                now,
                now
            )
        )

    return get_idea(idea_id)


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
        project = _project_row(db, project_id)
        if not project:
            return None
        ideas = db.execute(
            "SELECT * FROM documentary_ideas WHERE project_id=? ORDER BY created_at, id", (project_id,)
        ).fetchall()
        linked = None
        if project["idea_id"]:
            linked = db.execute(
                "SELECT title FROM documentary_ideas WHERE id=?", (project["idea_id"],)
            ).fetchone()
    result = _project(project)
    result["ideas"] = [_idea(row) for row in ideas]
    result["idea_title"] = linked["title"] if linked else None
    return result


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


def _research_from_row(row) -> ResearchArtifact:
    """Convert a database row to a ResearchArtifact."""
    return ResearchArtifact(
        id=row["id"],
        idea_id=row["idea_id"],
        claim=row["claim"],
        source_url=row["source_url"],
        publisher=row["publisher"],
        retrieval_date=row["retrieval_date"],
        verification_status=row["verification_status"],
        verification_notes=row["verification_notes"] or "",
        created_at=row["created_at"],
        updated_at=row["updated_at"]
    )


def add_research_artifact(idea_id: str, artifact: ResearchArtifact) -> ResearchArtifact:
    """Add a research artifact for an idea and move its projects on to research."""
    now = _now()
    artifact_id = str(uuid.uuid4())

    with connect() as db:
        # Verify the idea exists
        idea = db.execute("SELECT id FROM documentary_ideas WHERE id=?", (idea_id,)).fetchone()
        if not idea:
            raise ValueError(f"Idea {idea_id} not found")

        db.execute(
            """INSERT INTO documentary_research
               (id, idea_id, claim, source_url, publisher, retrieval_date,
                verification_status, verification_notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (artifact_id, idea_id, artifact.claim, artifact.source_url,
             artifact.publisher, artifact.retrieval_date,
             artifact.verification_status, artifact.verification_notes,
             now, now)
        )
        _touch(db, idea_id, now)
        _advance_for_idea(db, idea_id, "research", now)

    return ResearchArtifact(
        id=artifact_id,
        idea_id=idea_id,
        claim=artifact.claim,
        source_url=artifact.source_url,
        publisher=artifact.publisher,
        retrieval_date=artifact.retrieval_date,
        verification_status=artifact.verification_status,
        verification_notes=artifact.verification_notes,
        created_at=now,
        updated_at=now
    )


def get_research_for_idea(idea_id: str) -> list[ResearchArtifact]:
    """Get all research artifacts for an idea."""
    with connect() as db:
        rows = db.execute(
            "SELECT * FROM documentary_research WHERE idea_id=? ORDER BY created_at DESC",
            (idea_id,)
        ).fetchall()

    return [_research_from_row(row) for row in rows]


def update_research_artifact(artifact_id: str, **updates) -> ResearchArtifact | None:
    """Update a research artifact."""
    allowed_updates = {"verification_status", "verification_notes", "claim", "source_url", "publisher"}

    # Validate verification status if provided
    if "verification_status" in updates:
        if not validate_verification_status(updates["verification_status"]):
            raise ValueError(f"Invalid verification status: {updates['verification_status']}")

    # Only update allowed fields
    update_fields = {k: v for k, v in updates.items() if k in allowed_updates}
    if not update_fields:
        raise ValueError("No valid fields to update")

    now = _now()
    with connect() as db:
        # Get the artifact to check it exists and get idea_id
        row = db.execute("SELECT idea_id FROM documentary_research WHERE id=?", (artifact_id,)).fetchone()
        if not row:
            return None

        idea_id = row["idea_id"]

        # Build update query
        set_clause = ", ".join(f"{field}=?" for field in update_fields.keys())
        params = list(updates[field] for field in update_fields.keys())
        params.extend([now, artifact_id])

        db.execute(
            f"UPDATE documentary_research SET {set_clause}, updated_at=? WHERE id=?",
            params
        )

        # Update idea and project timestamps
        project_id = db.execute(
            "SELECT project_id FROM documentary_ideas WHERE id=?", (idea_id,)
        ).fetchone()["project_id"]
        db.execute("UPDATE documentary_ideas SET updated_at=? WHERE id=?", (now, idea_id))
        db.execute("UPDATE documentary_projects SET updated_at=? WHERE id=?", (now, project_id))

    return get_research_artifact(artifact_id)


def get_research_artifact(artifact_id: str) -> ResearchArtifact | None:
    """Get a research artifact by ID."""
    with connect() as db:
        row = db.execute("SELECT * FROM documentary_research WHERE id=?", (artifact_id,)).fetchone()

    return _research_from_row(row) if row else None


def delete_research_artifact(artifact_id: str) -> bool:
    """Delete a research artifact."""
    now = _now()
    with connect() as db:
        # Get idea_id before deleting
        row = db.execute(
            "SELECT idea_id FROM documentary_research WHERE id=?", (artifact_id,)
        ).fetchone()
        if not row:
            return False

        idea_id = row["idea_id"]

        # Delete the artifact
        db.execute("DELETE FROM documentary_research WHERE id=?", (artifact_id,))

        # Update idea and project timestamps
        project_id = db.execute(
            "SELECT project_id FROM documentary_ideas WHERE id=?", (idea_id,)
        ).fetchone()["project_id"]
        db.execute("UPDATE documentary_ideas SET updated_at=? WHERE id=?", (now, idea_id))
        db.execute("UPDATE documentary_projects SET updated_at=? WHERE id=?", (now, project_id))

    return True
# Scriptwriting functions
def _script_from_row(row: sqlite3.Row) -> dict:
    """Convert a database row to a script dictionary."""
    return dict(row)


def _script_status(value) -> ScriptStatus:
    """Accept a ScriptStatus member or one of its values."""
    if isinstance(value, ScriptStatus):
        return value
    try:
        return ScriptStatus(value)
    except ValueError:
        raise ValueError(f"Invalid script status: {value}") from None


def add_script(script: DocumentaryScript) -> DocumentaryScript:
    """Store a script as the next revision for its idea."""
    now = _now()
    data = script.to_dict()
    with connect() as db:
        idea = db.execute(
            "SELECT project_id FROM documentary_ideas WHERE id=?", (script.idea_id,)
        ).fetchone()
        if idea is None:
            raise ValueError(f"Idea {script.idea_id} not found")
        if script.previous_script_id:
            previous = db.execute(
                "SELECT idea_id FROM documentary_scripts WHERE id=?", (script.previous_script_id,)
            ).fetchone()
            if previous is None or previous["idea_id"] != script.idea_id:
                raise ValueError("A revision must reference an earlier script for the same idea.")
        latest = db.execute(
            "SELECT MAX(revision_number) FROM documentary_scripts WHERE idea_id=?", (script.idea_id,)
        ).fetchone()[0]
        revision_number = (latest or 0) + 1
        db.execute(
            """INSERT INTO documentary_scripts
               (id, idea_id, title, hook, introduction, main_sections_json, conclusion,
                estimated_runtime_minutes, word_count, target_markets_json, claims_sources_json,
                status, provider, provider_model, generated_at, approved_at, approved_by,
                revision_number, previous_script_id, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                script.id, script.idea_id, script.title, script.hook, script.introduction,
                data["main_sections_json"], script.conclusion,
                script.estimated_runtime_minutes, script.word_count,
                data["target_markets_json"], data["claims_sources_json"],
                script.status.value, script.provider, script.provider_model,
                data["generated_at"], data.get("approved_at"),
                script.approved_by, revision_number, script.previous_script_id,
                script.notes, now, now
            )
        )
        _touch(db, script.idea_id, now)
        _advance_for_idea(db, script.idea_id, "scriptwriting", now)
    script.revision_number = revision_number
    return script


def get_scripts_for_idea(idea_id: str, include_archived: bool = False) -> list[dict]:
    """Get all scripts for an idea, newest revision first."""
    with connect() as db:
        if include_archived:
            rows = db.execute(
                "SELECT * FROM documentary_scripts WHERE idea_id=? ORDER BY revision_number DESC, created_at DESC",
                (idea_id,)
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT * FROM documentary_scripts
                   WHERE idea_id=? AND status != 'archived'
                   ORDER BY revision_number DESC, created_at DESC""",
                (idea_id,)
            ).fetchall()

    return [_script_from_row(row) for row in rows]


def get_script(script_id: str) -> dict | None:
    """Get a script by ID."""
    with connect() as db:
        row = db.execute(
            "SELECT * FROM documentary_scripts WHERE id=?", (script_id,)
        ).fetchone()

    return _script_from_row(row) if row else None


def update_script_status(
    script_id: str,
    status: Optional[ScriptStatus] = None,
    approved_by: Optional[str] = None,
    notes: Optional[str] = None,
) -> dict | None:
    """Update a script's review state. Only the supplied fields change.

    Approving records the time and reviewer. Moving an approved script back to
    draft, reviewing, or rejected clears that record; archiving keeps it.
    """
    new_status = _script_status(status) if status is not None else None
    now = _now()
    with connect() as db:
        row = db.execute("SELECT * FROM documentary_scripts WHERE id=?", (script_id,)).fetchone()
        if row is None:
            return None

        changes = {}
        clear_approval = False
        if new_status is not None:
            changes["status"] = new_status.value
            if new_status is ScriptStatus.APPROVED:
                changes["approved_at"] = now
            elif new_status is not ScriptStatus.ARCHIVED and row["approved_at"]:
                clear_approval = True
        if approved_by is not None:
            changes["approved_by"] = approved_by
        if notes is not None:
            changes["notes"] = notes
        if clear_approval:
            changes["approved_at"] = None
            changes["approved_by"] = None

        if changes:
            set_clause = ", ".join(f"{column}=?" for column in changes)
            db.execute(
                f"UPDATE documentary_scripts SET {set_clause}, updated_at=? WHERE id=?",
                (*changes.values(), now, script_id),
            )
            _touch(db, row["idea_id"], now)
            if new_status is ScriptStatus.APPROVED:
                _advance_for_idea(db, row["idea_id"], "production", now)

    return get_script(script_id)


def archive_script(script_id: str) -> bool:
    """Archive a script."""
    return update_script_status(script_id, ScriptStatus.ARCHIVED) is not None


# Scene planning functions
DEFAULT_NARRATION_STYLE = "calm, authoritative, educational"
DEFAULT_FACELESS_TECHNIQUES = [
    "hands demonstrating concepts",
    "object symbolism",
    "text overlays",
    "motion graphics",
    "subtle animations",
]


def _scene_from_row(row: sqlite3.Row) -> dict:
    """Convert a database row to a scene dictionary with parsed JSON fields."""
    result = dict(row)
    for field in ("visual_prompt", "stock_footage_keywords", "assets", "faceless_techniques"):
        result[field] = _load_json(result.pop(f"{field}_json"))
    return result


def _scene_asset_from_row(row: sqlite3.Row) -> dict:
    """Convert a database row to a scene asset dictionary."""
    result = dict(row)
    result["stock_footage_keywords"] = _load_json(result.pop("stock_footage_keywords_json"))
    return result


def _scene_type(value) -> str:
    try:
        return SceneType(value).value
    except ValueError:
        raise ValueError(f"Invalid scene type: {value}") from None


def _asset_type(value) -> str:
    try:
        return MediaSource(value).value
    except ValueError:
        raise ValueError(f"Invalid scene asset type: {value}") from None


def _json_value(field: str, value) -> Optional[str]:
    """Encode a JSON column value; list fields never store null."""
    if field != "visual_prompt":
        value = value or []
    return None if value is None else json.dumps(value, ensure_ascii=False)


def _scene_status(value) -> str:
    try:
        return SceneStatus(value).value
    except ValueError:
        raise ValueError(f"Invalid scene status: {value}") from None


def _touch_scene(db: sqlite3.Connection, script_id: str, now: str) -> None:
    """Bump a scene's script and the idea and project behind it."""
    db.execute("UPDATE documentary_scripts SET updated_at=? WHERE id=?", (now, script_id))
    script = db.execute("SELECT idea_id FROM documentary_scripts WHERE id=?", (script_id,)).fetchone()
    if script:
        _touch(db, script["idea_id"], now)


def add_scene(scene: dict) -> dict:
    """Add a new scene to the database."""
    now = _now()
    scene_id = scene.get("id") or str(uuid.uuid4())

    with connect() as db:
        script = db.execute(
            "SELECT idea_id FROM documentary_scripts WHERE id=?", (scene["script_id"],)
        ).fetchone()
        if script is None:
            raise ValueError(f"Script {scene['script_id']} not found")
        db.execute(
            """INSERT INTO documentary_scenes
               (id, script_id, title, description, scene_type, start_time, estimated_duration,
                narration_text, narration_style, visual_intent, visual_prompt_json,
                stock_footage_keywords_json, assets_json, primary_asset_id, status,
                is_locked, faceless_techniques_json, order_index, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                scene_id, scene["script_id"], scene["title"], scene["description"],
                _scene_type(scene["scene_type"]), scene.get("start_time", 0),
                scene.get("estimated_duration", 15),
                scene["narration_text"], scene.get("narration_style", DEFAULT_NARRATION_STYLE),
                scene["visual_intent"],
                _json_value("visual_prompt", scene.get("visual_prompt")),
                _json_value("stock_footage_keywords", scene.get("stock_footage_keywords")),
                _json_value("assets", scene.get("assets")),
                scene.get("primary_asset_id"), _scene_status(scene.get("status", "planned")),
                1 if scene.get("is_locked", False) else 0,
                _json_value("faceless_techniques",
                            scene.get("faceless_techniques") or DEFAULT_FACELESS_TECHNIQUES),
                scene.get("order_index", 0), now, now
            )
        )
        _touch_scene(db, scene["script_id"], now)

    return get_scene(scene_id)


def get_scenes_for_script(script_id: str, include_archived: bool = False) -> list[dict]:
    """Get all scenes for a script in order."""
    with connect() as db:
        if include_archived:
            rows = db.execute(
                "SELECT * FROM documentary_scenes WHERE script_id=? ORDER BY order_index, start_time",
                (script_id,)
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT * FROM documentary_scenes
                   WHERE script_id=? AND status != 'archived'
                   ORDER BY order_index, start_time""",
                (script_id,)
            ).fetchall()

    return [_scene_from_row(row) for row in rows]


def get_scene(scene_id: str) -> dict | None:
    """Get a scene by ID."""
    with connect() as db:
        row = db.execute(
            "SELECT * FROM documentary_scenes WHERE id=?", (scene_id,)
        ).fetchone()

    return _scene_from_row(row) if row else None


def update_scene(scene_id: str, updates: dict) -> dict | None:
    """Update a scene. A locked scene accepts only a change to `is_locked`."""
    columns, values = [], []
    for key, value in updates.items():
        if key in SCENE_JSON_FIELDS:
            column, value = f"{key}_json", _json_value(key, value)
        elif key == "is_locked":
            column, value = key, 1 if value else 0
        elif key == "scene_type":
            column, value = key, _scene_type(value)
        elif key == "status":
            column, value = key, _scene_status(value)
        elif key in SCENE_FIELDS:
            column = key
        else:
            raise ValueError(f"Cannot update scene field: {key}")
        columns.append(f"{column}=?")
        values.append(value)
    if not columns:
        raise ValueError("No fields to update")

    now = _now()
    with connect() as db:
        row = db.execute(
            "SELECT script_id, is_locked FROM documentary_scenes WHERE id=?", (scene_id,)
        ).fetchone()
        if row is None:
            return None
        if row["is_locked"] and set(updates) - {"is_locked"}:
            raise SceneLockedError("Unlock the scene before modifying it.")
        db.execute(
            f"UPDATE documentary_scenes SET {', '.join(columns)}, updated_at=? WHERE id=?",
            (*values, now, scene_id),
        )
        _touch_scene(db, row["script_id"], now)

    return get_scene(scene_id)


def update_scene_status(scene_id: str, status: str) -> dict | None:
    """Update a scene's status."""
    return update_scene(scene_id, {"status": status})


def add_scene_asset(asset: dict) -> dict:
    """Add a new scene asset."""
    now = _now()
    asset_id = asset.get("id") or str(uuid.uuid4())

    with connect() as db:
        scene = db.execute(
            "SELECT is_locked FROM documentary_scenes WHERE id=?", (asset["scene_id"],)
        ).fetchone()
        if scene is None:
            raise ValueError(f"Scene {asset['scene_id']} not found")
        if scene["is_locked"]:
            raise SceneLockedError("Unlock the scene before modifying its assets.")
        db.execute(
            """INSERT INTO documentary_scene_assets
               (id, scene_id, asset_type, file_path, file_url, thumbnail_path,
                generation_prompt, stock_footage_keywords_json, provider, provider_model,
                estimated_duration, is_approved, approval_notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                asset_id, asset["scene_id"], _asset_type(asset["asset_type"]),
                asset.get("file_path"), asset.get("file_url"), asset.get("thumbnail_path"),
                asset.get("generation_prompt"),
                _json_value("stock_footage_keywords", asset.get("stock_footage_keywords")),
                asset.get("provider"), asset.get("provider_model"),
                asset.get("estimated_duration", 0),
                1 if asset.get("is_approved", False) else 0,
                asset.get("approval_notes"), now, now
            )
        )

        # Update scene timestamp
        db.execute("UPDATE documentary_scenes SET updated_at=? WHERE id=?", (now, asset["scene_id"]))

    return get_scene_asset(asset_id)


def get_scene_asset(asset_id: str) -> dict | None:
    """Get a scene asset by ID."""
    with connect() as db:
        row = db.execute(
            "SELECT * FROM documentary_scene_assets WHERE id=?", (asset_id,)
        ).fetchone()

    return _scene_asset_from_row(row) if row else None


def get_assets_for_scene(scene_id: str) -> list[dict]:
    """Get all assets for a scene."""
    with connect() as db:
        rows = db.execute(
            "SELECT * FROM documentary_scene_assets WHERE scene_id=? ORDER BY created_at",
            (scene_id,)
        ).fetchall()

    return [_scene_asset_from_row(row) for row in rows]


def update_scene_asset(asset_id: str, updates: dict) -> dict | None:
    """Update a scene asset with the fields in ASSET_FIELDS."""
    columns, values = [], []
    for key, value in updates.items():
        if key == "stock_footage_keywords":
            column, value = "stock_footage_keywords_json", _json_value(key, value)
        elif key == "is_approved":
            column, value = key, 1 if value else 0
        elif key in ASSET_FIELDS:
            column = key
        else:
            raise ValueError(f"Cannot update asset field: {key}")
        columns.append(f"{column}=?")
        values.append(value)
    if not columns:
        raise ValueError("No fields to update")

    now = _now()
    with connect() as db:
        row = db.execute(
            """SELECT a.scene_id, s.is_locked FROM documentary_scene_assets a
               JOIN documentary_scenes s ON s.id = a.scene_id WHERE a.id=?""",
            (asset_id,),
        ).fetchone()
        if row is None:
            return None
        if row["is_locked"]:
            raise SceneLockedError("Unlock the scene before modifying its assets.")
        db.execute(
            f"UPDATE documentary_scene_assets SET {', '.join(columns)}, updated_at=? WHERE id=?",
            (*values, now, asset_id),
        )
        db.execute("UPDATE documentary_scenes SET updated_at=? WHERE id=?", (now, row["scene_id"]))

    return get_scene_asset(asset_id)


def approve_scene_asset(asset_id: str, notes: str = "") -> dict | None:
    """Approve a scene asset."""
    return update_scene_asset(asset_id, {"is_approved": True, "approval_notes": notes})


def set_primary_asset(scene_id: str, asset_id: str) -> dict | None:
    """Set the primary asset for a scene; the asset must belong to it."""
    with connect() as db:
        asset = db.execute(
            "SELECT scene_id FROM documentary_scene_assets WHERE id=?", (asset_id,)
        ).fetchone()
    if asset is None or asset["scene_id"] != scene_id:
        raise ValueError("Asset does not belong to this scene.")
    return update_scene(scene_id, {"primary_asset_id": asset_id})


def archive_scene(scene_id: str) -> dict | None:
    """Archive a scene."""
    return update_scene_status(scene_id, "archived")


def lock_scene(scene_id: str) -> dict | None:
    """Lock a scene to prevent modifications."""
    return update_scene(scene_id, {"is_locked": True})


def unlock_scene(scene_id: str) -> dict | None:
    """Unlock a scene to allow modifications."""
    return update_scene(scene_id, {"is_locked": False})
