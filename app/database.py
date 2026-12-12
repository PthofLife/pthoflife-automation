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
            CREATE TABLE IF NOT EXISTS documentary_research (
                id TEXT PRIMARY KEY,
                idea_id TEXT NOT NULL REFERENCES documentary_ideas(id) ON DELETE CASCADE,
                claim TEXT NOT NULL,
                source_url TEXT NOT NULL,
                publisher TEXT,
                retrieval_date TEXT NOT NULL,
                verification_status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (verification_status IN ('pending', 'verified', 'disputed', 'unsupported')),
                verification_notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_documentary_research_idea
                ON documentary_research(idea_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_documentary_research_status
                ON documentary_research(verification_status, updated_at DESC);

            -- Documentary scripts. This definition matches the table already
            -- deployed by migrate_scriptwriting.py. SQLite cannot alter CHECK,
            -- NOT NULL, or default clauses in place, so this text is the single
            -- canonical shape: keep it in sync rather than editing it.
            CREATE TABLE IF NOT EXISTS documentary_scripts (
                id TEXT PRIMARY KEY,
                idea_id TEXT NOT NULL REFERENCES documentary_ideas(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                hook TEXT NOT NULL,
                introduction TEXT NOT NULL,
                main_sections_json TEXT NOT NULL,
                conclusion TEXT NOT NULL,
                estimated_runtime_minutes INTEGER NOT NULL,
                word_count INTEGER NOT NULL,
                target_markets_json TEXT NOT NULL,
                claims_sources_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'reviewing', 'approved', 'rejected', 'archived')),
                provider TEXT NOT NULL,
                provider_model TEXT,
                generated_at TEXT NOT NULL,
                approved_at TEXT,
                approved_by TEXT,
                revision_number INTEGER NOT NULL DEFAULT 1,
                previous_script_id TEXT REFERENCES documentary_scripts(id),
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_documentary_scripts_idea
                ON documentary_scripts(idea_id, revision_number DESC);
            CREATE INDEX IF NOT EXISTS idx_documentary_scripts_revision
                ON documentary_scripts(previous_script_id);
            CREATE INDEX IF NOT EXISTS idx_documentary_scripts_status
                ON documentary_scripts(status, generated_at DESC);

            -- Documentary scenes table
            CREATE TABLE IF NOT EXISTS documentary_scenes (
                id TEXT PRIMARY KEY,
                script_id TEXT NOT NULL REFERENCES documentary_scripts(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                scene_type TEXT NOT NULL CHECK (scene_type IN ('introduction', 'narration', 'visualization', 'expert_interview', 'case_study', 'data_visualization', 'conclusion', 'transition')),
                start_time REAL NOT NULL DEFAULT 0,
                estimated_duration REAL NOT NULL DEFAULT 15,
                narration_text TEXT NOT NULL,
                narration_style TEXT NOT NULL DEFAULT 'calm, authoritative, educational',
                visual_intent TEXT NOT NULL,
                visual_prompt_json TEXT,
                stock_footage_keywords_json TEXT DEFAULT '[]',
                assets_json TEXT DEFAULT '[]',
                primary_asset_id TEXT,
                status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'media_generated', 'media_approved', 'media_rejected', 'ready_for_assembly', 'in_assembly', 'completed', 'archived')),
                is_locked INTEGER NOT NULL DEFAULT 0 CHECK (is_locked IN (0, 1)),
                faceless_techniques_json TEXT DEFAULT '["hands demonstrating concepts","object symbolism","text overlays","motion graphics","subtle animations"]',
                order_index INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (primary_asset_id) REFERENCES documentary_scene_assets(id) ON DELETE SET NULL
            );
            CREATE INDEX IF NOT EXISTS idx_documentary_scenes_script
                ON documentary_scenes(script_id, order_index);
            CREATE INDEX IF NOT EXISTS idx_documentary_scenes_status
                ON documentary_scenes(status, order_index);

            -- Documentary scene assets table
            CREATE TABLE IF NOT EXISTS documentary_scene_assets (
                id TEXT PRIMARY KEY,
                scene_id TEXT NOT NULL REFERENCES documentary_scenes(id) ON DELETE CASCADE,
                asset_type TEXT NOT NULL CHECK (asset_type IN ('ai_generated', 'stock_footage', 'user_uploaded', 'screen_recording', 'animation', 'chart')),
                file_path TEXT,
                file_url TEXT,
                thumbnail_path TEXT,
                generation_prompt TEXT,
                stock_footage_keywords_json TEXT DEFAULT '[]',
                provider TEXT,
                provider_model TEXT,
                estimated_duration REAL NOT NULL DEFAULT 0,
                is_approved INTEGER NOT NULL DEFAULT 0 CHECK (is_approved IN (0, 1)),
                approval_notes TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_documentary_scene_assets_scene
                ON documentary_scene_assets(scene_id, asset_type);
            CREATE INDEX IF NOT EXISTS idx_documentary_scene_assets_approved
                ON documentary_scene_assets(is_approved, created_at DESC);
            """
        )
        # Documentary projects started from an approved idea. The base table
        # predates these fields, so they are added in place and every existing
        # project row keeps its data and receives the defaults.
        project_columns = {row["name"] for row in connection.execute("PRAGMA table_info(documentary_projects)")}
        project_additions = {
            "description": "TEXT NOT NULL DEFAULT ''",
            "idea_id": "TEXT REFERENCES documentary_ideas(id) ON DELETE SET NULL",
            "target_markets_json": "TEXT NOT NULL DEFAULT '[]'",
            "estimated_budget": "REAL",
            "priority": "TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'critical'))",
            "notes": "TEXT NOT NULL DEFAULT ''",
            "workflow_status": "TEXT NOT NULL DEFAULT 'active' "
                "CHECK (workflow_status IN ('active', 'paused', 'blocked'))",
        }
        for name, definition in project_additions.items():
            if name not in project_columns:
                connection.execute(f"ALTER TABLE documentary_projects ADD COLUMN {name} {definition}")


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
