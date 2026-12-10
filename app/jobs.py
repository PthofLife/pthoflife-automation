import sqlite3
import json
import uuid
from typing import Any

from app.database import connect


def save_clip_suggestions(job_id: str, suggestions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    rows = []
    with connect() as db:
        # Keep prior approvals/rejections and their render links; refresh only open suggestions.
        db.execute("DELETE FROM clip_suggestions WHERE job_id = ? AND status = 'suggested'", (job_id,))
        for clip in suggestions:
            row = {**clip, "id": str(uuid.uuid4()), "job_id": job_id, "status": "suggested",
                   "render_job_id": None, "created_at": now, "updated_at": now}
            db.execute(
                """INSERT INTO clip_suggestions
                   (id, job_id, start_seconds, end_seconds, title, transcript_text, reason,
                    engagement_score, hook_score, context_score, completeness_score,
                    engagement_potential_score, intent_match_score, intent_prompt,
                    status, render_job_id, created_at, updated_at)
                   VALUES (:id, :job_id, :start_seconds, :end_seconds, :title, :transcript_text,
                    :reason, :engagement_score, :hook_score, :context_score, :completeness_score,
                    :engagement_potential_score, :intent_match_score, :intent_prompt,
                    :status, :render_job_id, :created_at, :updated_at)""", row,
            )
            rows.append(row)
    return rows


def list_clip_suggestions(job_id: str | None = None) -> list[dict[str, Any]]:
    with connect() as db:
        if job_id:
            rows = db.execute("SELECT * FROM clip_suggestions WHERE job_id = ? ORDER BY start_seconds", (job_id,)).fetchall()
        else:
            rows = db.execute("SELECT * FROM clip_suggestions ORDER BY created_at DESC, start_seconds").fetchall()
    return [dict(row) for row in rows]


def get_clip_suggestion(suggestion_id: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute("SELECT * FROM clip_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
    return dict(row) if row else None


def update_clip_suggestion(suggestion_id: str, **values: Any) -> None:
    from datetime import datetime, timezone
    allowed = {"start_seconds", "end_seconds", "title", "transcript_text", "status", "render_job_id"}
    fields = {k: v for k, v in values.items() if k in allowed}
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    with connect() as db:
        db.execute("UPDATE clip_suggestions SET " + ", ".join(f"{k} = ?" for k in fields) + " WHERE id = ?",
                   (*fields.values(), suggestion_id))


def list_clip_suggestions_for_render(render_job_id: str) -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute("SELECT * FROM clip_suggestions WHERE render_job_id = ?", (render_job_id,)).fetchall()
    return [dict(row) for row in rows]


def create_job(job: dict[str, Any]) -> None:
    job.setdefault("output_format", "vertical")
    job.setdefault("speaker_tracking", 1)
    with connect() as db:
        db.execute(
            """INSERT INTO jobs
               (id, original_filename, stored_filename, file_size, status, progress,
                message, created_at, updated_at, start_seconds, end_seconds,
                subtitle_text, subtitle_font_size, subtitle_font_color,
                subtitle_outline_color, export_filename, source_url, source_key, output_format)
               VALUES (:id, :original_filename, :stored_filename, :file_size, :status,
                       :progress, :message, :created_at, :updated_at, :start_seconds,
                       :end_seconds, :subtitle_text, :subtitle_font_size, :subtitle_font_color,
                       :subtitle_outline_color, :export_filename, :source_url, :source_key, :output_format)""",
            job,
        )


def list_jobs() -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()
    return [dict(row) for row in rows]


def list_queued_jobs() -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute("SELECT * FROM jobs WHERE status = 'queued' ORDER BY created_at").fetchall()
    return [dict(row) for row in rows]


def get_job_by_source_key(source_key: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute(
            "SELECT * FROM jobs WHERE source_key = ? AND status IN ('queued', 'processing', 'completed') "
            "ORDER BY created_at DESC LIMIT 1",
            (source_key,),
        ).fetchone()
    return dict(row) if row else None


def update_job(job_id: str, **values: Any) -> None:
    allowed = {
        "status", "progress", "message", "export_filename", "stored_filename",
        "file_size", "original_filename", "start_seconds", "end_seconds",
    }
    fields = {key: value for key, value in values.items() if key in allowed}
    if not fields:
        return
    from datetime import datetime, timezone
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    assignments = ", ".join(f"{key} = ?" for key in fields)
    with connect() as db:
        db.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", (*fields.values(), job_id))


def get_job(job_id: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def get_transcript(job_id: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute("SELECT * FROM job_transcripts WHERE job_id = ?", (job_id,)).fetchone()
    if not row:
        return None
    transcript = dict(row)
    transcript["segments"] = json.loads(transcript.pop("segments_json"))
    return transcript


def list_transcripts() -> dict[str, dict[str, Any]]:
    with connect() as db:
        rows = db.execute(
            "SELECT job_id, status, progress, language, error, updated_at FROM job_transcripts"
        ).fetchall()
    return {row["job_id"]: dict(row) for row in rows}


def update_transcript(job_id: str, **values: Any) -> None:
    from datetime import datetime, timezone

    allowed = {"status", "progress", "language", "model", "full_text", "segments_json", "error"}
    fields = {key: value for key, value in values.items() if key in allowed}
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    columns = ["job_id", *fields]
    params = [job_id, *fields.values()]
    updates = ", ".join(f"{key} = excluded.{key}" for key in fields)
    with connect() as db:
        db.execute(
            f"INSERT INTO job_transcripts ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)}) "
            f"ON CONFLICT(job_id) DO UPDATE SET {updates}",
            params,
        )


def list_pending_transcript_retries() -> list[str]:
    with connect() as db:
        rows = db.execute(
            "SELECT t.job_id FROM job_transcripts t JOIN jobs j ON j.id = t.job_id "
            "WHERE t.status = 'pending' AND j.status = 'completed'"
        ).fetchall()
    return [row["job_id"] for row in rows]


def recover_transcript_retries() -> None:
    from datetime import datetime, timezone

    with connect() as db:
        db.execute(
            "UPDATE job_transcripts SET status = 'pending', progress = 0, "
            "error = NULL, updated_at = ? WHERE status = 'processing' "
            "AND job_id IN (SELECT id FROM jobs WHERE status = 'completed')",
            (datetime.now(timezone.utc).isoformat(),),
        )


def delete_queued_job(job_id: str) -> dict[str, Any] | None:
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None or row["status"] != "queued":
            return None
        job = dict(row)
        db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    return job


def set_setting(key: str, value: str, updated_at: str) -> None:
    with connect() as db:
        db.execute(
            """INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,
               updated_at=excluded.updated_at""",
            (key, value, updated_at),
        )


def get_setting(key: str) -> str | None:
    with connect() as db:
        row = db.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None
