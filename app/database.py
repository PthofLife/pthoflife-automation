import sqlite3
from contextlib import contextmanager

from app.config import DATA_DIR, DATABASE_PATH


def initialize_database() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                original_filename TEXT NOT NULL,
                stored_filename TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
                progress INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
                message TEXT NOT NULL DEFAULT 'Waiting for processing',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON jobs(created_at DESC);
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(jobs)")}
        additions = {
            "start_seconds": "REAL NOT NULL DEFAULT 0",
            "end_seconds": "REAL NOT NULL DEFAULT 0",
            "subtitle_text": "TEXT NOT NULL DEFAULT ''",
            "subtitle_font_size": "INTEGER NOT NULL DEFAULT 48",
            "subtitle_font_color": "TEXT NOT NULL DEFAULT '#FFFFFF'",
            "subtitle_outline_color": "TEXT NOT NULL DEFAULT '#000000'",
            "export_filename": "TEXT",
            "source_url": "TEXT",
            "source_key": "TEXT",
            "output_format": "TEXT NOT NULL DEFAULT 'vertical' CHECK (output_format IN ('vertical', 'original'))",
            "speaker_tracking": "INTEGER NOT NULL DEFAULT 1 CHECK (speaker_tracking IN (0, 1))",
        }
        for name, definition in additions.items():
            if name not in columns:
                connection.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_source_key_active "
            "ON jobs(source_key) WHERE source_key IS NOT NULL "
            "AND status IN ('queued', 'processing', 'completed')"
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS job_transcripts (
                job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
                progress INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
                language TEXT,
                model TEXT,
                full_text TEXT,
                segments_json TEXT NOT NULL DEFAULT '[]',
                error TEXT,
                updated_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS clip_suggestions (
                id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                start_seconds REAL NOT NULL,
                end_seconds REAL NOT NULL,
                title TEXT NOT NULL,
                transcript_text TEXT NOT NULL,
                reason TEXT NOT NULL,
                engagement_score INTEGER NOT NULL CHECK (engagement_score BETWEEN 1 AND 10),
                hook_score INTEGER NOT NULL DEFAULT 0 CHECK (hook_score BETWEEN 0 AND 10),
                context_score INTEGER NOT NULL DEFAULT 0 CHECK (context_score BETWEEN 0 AND 10),
                completeness_score INTEGER NOT NULL DEFAULT 0 CHECK (completeness_score BETWEEN 0 AND 10),
                engagement_potential_score INTEGER NOT NULL DEFAULT 0 CHECK (engagement_potential_score BETWEEN 0 AND 10),
                intent_match_score INTEGER NOT NULL DEFAULT 0 CHECK (intent_match_score BETWEEN 0 AND 10),
                intent_prompt TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'suggested'
                    CHECK (status IN ('suggested', 'approved', 'rejected', 'rendering', 'completed', 'failed')),
                render_job_id TEXT REFERENCES jobs(id),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (end_seconds > start_seconds)
            )"""
        )
        suggestion_columns = {row["name"] for row in connection.execute("PRAGMA table_info(clip_suggestions)")}
        suggestion_additions = {
            "hook_score": "INTEGER NOT NULL DEFAULT 0 CHECK (hook_score BETWEEN 0 AND 10)",
            "context_score": "INTEGER NOT NULL DEFAULT 0 CHECK (context_score BETWEEN 0 AND 10)",
            "completeness_score": "INTEGER NOT NULL DEFAULT 0 CHECK (completeness_score BETWEEN 0 AND 10)",
            "engagement_potential_score": "INTEGER NOT NULL DEFAULT 0 CHECK (engagement_potential_score BETWEEN 0 AND 10)",
            "intent_match_score": "INTEGER NOT NULL DEFAULT 0 CHECK (intent_match_score BETWEEN 0 AND 10)",
            "intent_prompt": "TEXT NOT NULL DEFAULT ''",
        }
        for name, definition in suggestion_additions.items():
            if name not in suggestion_columns:
                connection.execute(f"ALTER TABLE clip_suggestions ADD COLUMN {name} {definition}")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_clip_suggestions_job ON clip_suggestions(job_id, created_at)"
        )
        # Documentary production is an independent workflow; these additive
        # tables do not alter the existing video/Shorts jobs or transcripts.
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS documentary_projects (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                target_runtime_minutes INTEGER NOT NULL DEFAULT 10
                    CHECK (target_runtime_minutes BETWEEN 8 AND 15),
                status TEXT NOT NULL DEFAULT 'idea'
                    CHECK (status IN ('idea', 'research', 'script', 'production', 'review', 'complete', 'archived')),
                stage TEXT NOT NULL DEFAULT 'idea_generation',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_documentary_projects_updated
                ON documentary_projects(updated_at DESC);
            CREATE TABLE IF NOT EXISTS documentary_ideas (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES documentary_projects(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                category TEXT NOT NULL CHECK (category IN (
                    'Human Psychology', 'Human Behaviour', 'Social Psychology',
                    'Personality Psychology', 'Emotional Intelligence',
                    'Cognitive Biases', 'Relationship Psychology'
                )),
                audience_appeal TEXT NOT NULL,
                suggested_hook TEXT NOT NULL,
                keywords_json TEXT NOT NULL DEFAULT '[]',
                target_markets_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'saved'
                    CHECK (status IN ('saved', 'reviewing', 'approved', 'rejected')),
                provider TEXT NOT NULL DEFAULT 'local',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_documentary_ideas_project
                ON documentary_ideas(project_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_documentary_ideas_status
                ON documentary_ideas(status, updated_at DESC);
            """
        )


@contextmanager
def connect():
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
