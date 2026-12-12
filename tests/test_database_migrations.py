"""Database migrations for the documentary tables.

The documentary schema had drifted: `documentary_scripts` in the deployed
database differed from the definition in app/database.py, and half-built project
fields had no columns at all. These tests pin the deployed shape and prove that
`initialize_database()` — the same code the application runs at startup — closes
the gap additively: no existing table is rebuilt and no existing row changes.
"""
import json
import re
import sqlite3
import uuid

import pytest

from app import database, jobs as jobs_module
from app.database import initialize_database
from app.documentary import repository
from app.documentary.scriptwriting import ScriptStatus

SHORTS_TABLES = ("jobs", "job_transcripts", "clip_suggestions", "app_settings")
LEGACY_TABLES = SHORTS_TABLES + (
    "documentary_projects", "documentary_ideas", "documentary_research", "documentary_scripts",
)
NOW = "2026-11-01T00:00:00+00:00"


def _columns(path, table):
    with sqlite3.connect(path) as db:
        return [row[1] for row in db.execute(f"PRAGMA table_info({table})")]


def _rows(path, table, columns):
    with sqlite3.connect(path) as db:
        selected = ", ".join(f'"{column}"' for column in columns)
        return db.execute(f"SELECT {selected} FROM {table} ORDER BY 1").fetchall()


def _snapshot(path, tables):
    """Every row of every table, keyed by the column list it was read with."""
    return {table: (_columns(path, table), _rows(path, table, _columns(path, table))) for table in tables}


def _unchanged_rows(path, before):
    """Re-read a snapshot's rows with its original columns, ignoring columns added since."""
    return {table: _rows(path, table, columns) for table, (columns, _) in before.items()}


def _table_names(path):
    with sqlite3.connect(path) as db:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _schema(path):
    """Logical schema: object DDL (whitespace-normalized), columns, foreign keys, and indexes."""
    result = {}
    with sqlite3.connect(path) as db:
        objects = db.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
            "ORDER BY type, name"
        ).fetchall()
        for kind, name, table, sql in objects:
            key = (kind, name)
            if kind == "table":
                info = [tuple(row)[1:] for row in db.execute(f"PRAGMA table_info({name})")]
                foreign_keys = [tuple(row)[2:] for row in db.execute(f"PRAGMA foreign_key_list({name})")]
                result[key] = (re.sub(r"\s+", " ", sql).strip().lower(), info, foreign_keys)
            else:
                definition = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0]
                columns = [row[2] for row in db.execute(f"PRAGMA index_info({name})")]
                result[key] = (re.sub(r"\s+", " ", definition).strip().lower(), columns, table)
    return result


def _check_integrity(path):
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def _seed_deployed_data(path):
    """Rows in the shapes the deployed schema holds, written with its own columns."""
    batch, idea_a, idea_b = (str(uuid.uuid4()) for _ in range(3))
    script_draft, script_approved, script_revision = (str(uuid.uuid4()) for _ in range(3))
    source_job, render_job = str(uuid.uuid4()), str(uuid.uuid4())
    for job_id, name, status in ((source_job, "interview.mp4", "completed"), (render_job, "clip.mp4", "failed")):
        jobs_module.create_job({
            "id": job_id, "original_filename": name, "stored_filename": f"{job_id}.mp4", "file_size": 1234,
            "status": status, "progress": 100 if status == "completed" else 0, "message": "message",
            "start_seconds": 0, "end_seconds": 10, "subtitle_text": "", "subtitle_font_size": 48,
            "subtitle_font_color": "#FFFFFF", "subtitle_outline_color": "#000000", "output_format": "vertical",
            "speaker_tracking": 1, "export_filename": f"{job_id}.mp4" if status == "completed" else None,
            "source_url": None, "source_key": None, "created_at": NOW, "updated_at": NOW,
        })
    jobs_module.set_setting("theme", "dark", NOW)
    jobs_module.update_transcript(
        source_job, status="completed", progress=100, language="en", model="base",
        full_text="transcript text", segments_json=json.dumps([{"start": 0, "end": 1, "text": "hello"}]), error=None,
    )
    jobs_module.save_clip_suggestions(source_job, [{
        "id": str(uuid.uuid4()), "start_seconds": 1.0, "end_seconds": 9.0, "title": "Clip",
        "transcript_text": "hello", "reason": "opening", "engagement_score": 8, "hook_score": 8,
        "context_score": 7, "completeness_score": 6, "engagement_potential_score": 7,
        "intent_match_score": 0, "intent_prompt": "",
    }])
    with sqlite3.connect(path) as db:
        db.executemany(
            "INSERT INTO documentary_projects (id, title, target_runtime_minutes, status, stage, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (batch, "Psychology idea batch · 2026-11-01", 10, "idea", "idea_generation", NOW, NOW),
                ("legacy-project", "Started before the repair", 12, "production", "production", NOW, NOW),
            ],
        )
        db.executemany(
            "INSERT INTO documentary_ideas (id, project_id, title, description, category, audience_appeal, "
            "suggested_hook, keywords_json, target_markets_json, status, provider, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (idea_a, batch, "Idea A", "Description A", "Cognitive Biases", "High", "Hook A",
                 json.dumps(["bias"]), json.dumps(["USA", "UK"]), "approved", "local", NOW, NOW),
                (idea_b, batch, "Idea B", "Description B", "Human Behaviour", "Medium", "Hook B",
                 json.dumps(["habit"]), json.dumps(["Canada"]), "saved", "local", NOW, NOW),
            ],
        )
        db.executemany(
            "INSERT INTO documentary_research (id, idea_id, claim, source_url, publisher, retrieval_date, "
            "verification_status, verification_notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("research-verified", idea_a, "Verified claim", "https://example.com/a", "Journal", "2026-10-02",
                 "verified", "Checked", NOW, NOW),
                ("research-pending", idea_a, "Pending claim", "https://example.com/b", None, "2026-10-03",
                 "pending", "", NOW, NOW),
            ],
        )
        db.executemany(
            "INSERT INTO documentary_scripts (id, idea_id, title, hook, introduction, main_sections_json, "
            "conclusion, estimated_runtime_minutes, word_count, target_markets_json, claims_sources_json, "
            "status, provider, provider_model, generated_at, approved_at, approved_by, revision_number, "
            "previous_script_id, notes, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                # Defaults, a null provider model, and 'reviewing' are all legal in the deployed table.
                (script_draft, idea_a, "Draft", "Hook", "Intro", "[]", "Outro", 10, 900, "[]", "[]",
                 "reviewing", "manual", None, NOW, None, None, 1, None, "", NOW, NOW),
                (script_approved, idea_a, "Approved", "Hook", "Intro", "[]", "Outro", 10, 1200, "[]", "[]",
                 "approved", "manual", "model-x", NOW, NOW, "editor", 2, None, "Approved notes", NOW, NOW),
                (script_revision, idea_a, "Revision", "Hook", "Intro", "[]", "Outro", 10, 1300, "[]", "[]",
                 "draft", "manual", "model-x", NOW, None, None, 3, script_approved, "", NOW, NOW),
            ],
        )
    return {
        "batch": batch, "idea_a": idea_a, "idea_b": idea_b,
        "script_draft": script_draft, "script_approved": script_approved, "script_revision": script_revision,
    }


def test_migration_preserves_every_deployed_row(legacy_database):
    ids = _seed_deployed_data(legacy_database)
    # The fixture really is the older shape: no scene tables, no project metadata columns.
    assert "documentary_scenes" not in _table_names(legacy_database)
    assert "idea_id" not in _columns(legacy_database, "documentary_projects")
    before = _snapshot(legacy_database, LEGACY_TABLES)

    initialize_database()

    after = _unchanged_rows(legacy_database, before)
    assert after == {table: rows for table, (_, rows) in before.items()}
    for table in LEGACY_TABLES:
        assert len(after[table]) == len(before[table][1]) > 0, table
    _check_integrity(legacy_database)

    # Existing projects receive the defaults of the new columns and nothing else changes.
    project = repository.get_project("legacy-project")
    assert (project["title"], project["stage"], project["status"]) == ("Started before the repair", "production", "production")
    assert (project["target_runtime_minutes"], project["description"]) == (12, "")
    assert (project["idea_id"], project["idea_title"], project["workflow_status"]) == (None, None, "active")
    assert (project["priority"], project["notes"], project["estimated_budget"]) == ("medium", "", None)
    assert project["target_markets"] == [] and project["name"] == "Started before the repair"

    # Legacy script rows keep their exact values, including a null provider model.
    scripts = {row["id"]: row for row in repository.get_scripts_for_idea(ids["idea_a"], include_archived=True)}
    draft, approved, revision = (scripts[ids[key]] for key in ("script_draft", "script_approved", "script_revision"))
    assert (draft["provider_model"], draft["status"], draft["notes"]) == (None, "reviewing", "")
    assert (approved["approved_by"], approved["revision_number"], approved["notes"]) == ("editor", 2, "Approved notes")
    assert (revision["revision_number"], revision["previous_script_id"]) == (3, ids["script_approved"])
    # The newest revision is listed first.
    assert [row["id"] for row in scripts.values()] == [ids["script_revision"], ids["script_approved"], ids["script_draft"]]
    research = {artifact.id: artifact for artifact in repository.get_research_for_idea(ids["idea_a"])}
    assert research["research-verified"].verification_status == "verified"
    assert research["research-pending"].publisher is None


def test_migrated_database_has_exactly_the_schema_of_a_fresh_one(legacy_database, tmp_path, monkeypatch):
    _seed_deployed_data(legacy_database)
    initialize_database()
    _check_integrity(legacy_database)

    fresh = tmp_path / "fresh.sqlite3"
    monkeypatch.setattr(database, "DATABASE_PATH", fresh)
    initialize_database()
    _check_integrity(fresh)

    migrated_schema, fresh_schema = _schema(legacy_database), _schema(fresh)
    assert migrated_schema == fresh_schema
    documentary_objects = [key for key in fresh_schema if "documentary" in key[1]]
    assert len(documentary_objects) == 18  # 6 tables and 12 indexes
    # The deployed scripts table was the reference: its definition did not move.
    scripts = migrated_schema[("table", "documentary_scripts")]
    assert "'reviewing'" in scripts[0] and "'pending_review'" not in scripts[0]
    assert ("provider_model", "TEXT", 0, None, 0) in scripts[1]  # nullable, as deployed
    assert ("idea_id", "TEXT", 1, None, 0) in scripts[1]
    # PRAGMA foreign_key_list reports the declared keys, most recent first.
    assert sorted((fk[1], fk[0]) for fk in scripts[2]) == [
        ("idea_id", "documentary_ideas"), ("previous_script_id", "documentary_scripts"),
    ]


def test_migration_is_idempotent(legacy_database):
    _seed_deployed_data(legacy_database)
    initialize_database()
    first_schema, first_rows = _schema(legacy_database), _snapshot(legacy_database, _table_names(legacy_database))
    for _ in range(2):
        initialize_database()
    assert _schema(legacy_database) == first_schema
    assert _snapshot(legacy_database, _table_names(legacy_database)) == first_rows
    _check_integrity(legacy_database)


def test_migration_from_the_idea_only_schema(idea_only_database):
    with sqlite3.connect(idea_only_database) as db:
        db.execute(
            "INSERT INTO documentary_projects (id, title, target_runtime_minutes, status, stage, created_at, updated_at) "
            "VALUES ('old-batch', 'Old batch', 10, 'idea', 'idea_generation', ?, ?)", (NOW, NOW),
        )
        db.execute(
            "INSERT INTO documentary_ideas (id, project_id, title, description, category, audience_appeal, "
            "suggested_hook, keywords_json, target_markets_json, status, provider, created_at, updated_at) "
            "VALUES ('old-idea', 'old-batch', 'T', 'D', 'Human Psychology', 'a', 'h', '[]', '[]', 'saved', 'local', ?, ?)",
            (NOW, NOW),
        )
    before = _snapshot(idea_only_database, ("jobs", "documentary_projects", "documentary_ideas"))

    initialize_database()

    assert _unchanged_rows(idea_only_database, before) == {table: rows for table, (_, rows) in before.items()}
    _check_integrity(idea_only_database)
    assert repository.get_project("old-batch")["ideas"][0]["id"] == "old-idea"
    assert repository.get_project("old-batch")["workflow_status"] == "active"


def test_repository_works_on_a_migrated_database(legacy_database):
    """The full research -> script -> scene flow runs on the deployed schema after migration."""
    from app.documentary.scene_planning import LocalSceneProvider, SceneGenerationRequest

    ids = _seed_deployed_data(legacy_database)
    initialize_database()
    idea_id = ids["idea_a"]
    shorts_before = _snapshot(legacy_database, SHORTS_TABLES)

    # A legacy draft with no provider model moves through the review flow.
    legacy_draft = repository.get_scripts_for_idea(idea_id)[-1]["id"]
    assert repository.get_script(legacy_draft)["status"] == "reviewing"
    approved = repository.update_script_status(legacy_draft, ScriptStatus.APPROVED, approved_by="editor")
    assert approved["status"] == "approved" and approved["provider_model"] is None

    started = repository.create_project({"name": "Started on the deployed schema", "description": "d", "idea_id": idea_id})
    assert started["target_markets"] == ["USA", "UK"] and started["stage"] == "production"

    provider = LocalSceneProvider()
    scenes = provider.generate_scenes(SceneGenerationRequest(script_id=legacy_draft, max_scenes=2))
    saved = [repository.add_scene(scene.model_dump()) for scene in scenes]
    assert len(repository.get_scenes_for_script(legacy_draft)) == 2
    repository.lock_scene(saved[0]["id"])
    with pytest.raises(repository.SceneLockedError):
        repository.update_scene(saved[0]["id"], {"title": "edited"})

    repository.update_project_status(started["id"], "paused")
    assert repository.get_project(started["id"])["workflow_status"] == "paused"
    _check_integrity(legacy_database)
    # Documentary work never touches the video and Shorts tables.
    assert _unchanged_rows(legacy_database, shorts_before) == {t: rows for t, (_, rows) in shorts_before.items()}


def test_fresh_database_rejects_values_the_deployed_schema_rejects(temporary_database):
    """Fresh and deployed databases enforce the same rules."""
    idea = repository.create_idea({
        "title": "T", "description": "D", "category": "Cognitive Biases", "audience_appeal": "a",
        "suggested_hook": "h", "keywords": [],
    })
    with pytest.raises(sqlite3.IntegrityError):
        with database.connect() as db:
            db.execute(
                "INSERT INTO documentary_scripts (id, idea_id, title, hook, introduction, main_sections_json, "
                "conclusion, estimated_runtime_minutes, word_count, target_markets_json, claims_sources_json, "
                "status, provider, generated_at, created_at, updated_at) "
                "VALUES ('s', ?, 't', 'h', 'i', '[]', 'c', 10, 10, '[]', '[]', 'pending_review', 'manual', ?, ?, ?)",
                (idea["id"], NOW, NOW, NOW),
            )
    with pytest.raises(sqlite3.IntegrityError):
        with database.connect() as db:
            db.execute("UPDATE documentary_projects SET status='paused' WHERE id=?", (idea["project_id"],))
    with pytest.raises(sqlite3.IntegrityError):
        with database.connect() as db:
            db.execute("UPDATE documentary_projects SET priority='urgent' WHERE id=?", (idea["project_id"],))
    _check_integrity(temporary_database)
