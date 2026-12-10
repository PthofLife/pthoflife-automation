import logging
import json
import math
import mimetypes
import os
import re
import sqlite3
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from app.config import (
    ALLOWED_VIDEO_SUFFIXES, CHUNK_BYTES, EXPORT_DIR, MAX_UPLOAD_BYTES,
    MAX_URL_COOKIE_BYTES, UPLOAD_DIR,
)
from app.documentary.api import router as documentary_router
from app.documentary.repository import list_projects as list_documentary_projects
from app.database import initialize_database
from app.jobs import (
    create_job,
    delete_queued_job,
    get_job,
    get_job_by_source_key,
    get_transcript,
    get_clip_suggestion,
    list_clip_suggestions,
    list_jobs,
    list_transcripts,
    update_job,
    update_transcript,
    save_clip_suggestions,
    update_clip_suggestion,
)
from app.pipeline.clip_detection import detect_clips
from app.pipeline.url_import import (
    CookieFileError,
    VideoURLValidationError,
    remove_browser_cookies,
    store_browser_cookies,
    canonical_source_key,
    validate_video_url,
)
from app.worker import enqueue_job, enqueue_transcription_retry, start_worker, stop_worker

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("youtube_automation")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

app = FastAPI(title="YouTube Automation Studio", version="0.1.0")
app.include_router(documentary_router)


@app.on_event("startup")
def startup() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    initialize_database()
    # Jobs left in progress by a prior server shutdown are safe to retry.
    for job in list_jobs():
        if job["status"] == "processing":
            update_job(job["id"], status="queued", progress=0, message="Resuming after restart")
    start_worker()


@app.on_event("shutdown")
async def shutdown() -> None:
    await stop_worker()


def safe_original_name(filename: str | None) -> str:
    name = Path((filename or "video").replace("\\", "/")).name
    name = re.sub(r"[^\w.() -]", "_", name).strip(" .")
    return name[:180] or "video"


def public_job(job: dict) -> dict:
    """Keep stored source links (which may contain signed query strings) private."""
    return {key: value for key, value in job.items() if key not in {"source_url", "source_key"}}


def normalize_output_format(value) -> str:
    # Direct handler calls (used by internal code and legacy tests) receive
    # FastAPI's Form marker as the default argument instead of parsed form data.
    if not isinstance(value, str):
        value = getattr(value, "default", "vertical")
    return value


def normalize_speaker_tracking(value) -> bool:
    if not isinstance(value, bool):
        value = getattr(value, "default", True)
    return bool(value)


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    jobs = list_jobs()
    counts = {status: sum(job["status"] == status for job in jobs)
              for status in ("queued", "processing", "completed", "failed")}
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={"jobs": jobs, "counts": counts, "transcripts": list_transcripts(),
                 "clip_suggestions": list_clip_suggestions(),
                 "documentary_projects": list_documentary_projects()},
    )


@app.post("/api/jobs", status_code=201)
async def upload_video(
    file: UploadFile = File(...),
    start_seconds: float = Form(...),
    end_seconds: float = Form(...),
    subtitle_text: str = Form(default=""),
    subtitle_font_size: int = Form(default=48),
    subtitle_font_color: str = Form(default="#FFFFFF"),
    subtitle_outline_color: str = Form(default="#000000"),
    output_format: str = Form(default="vertical"),
    speaker_tracking: bool = Form(default=True),
):
    output_format = normalize_output_format(output_format)
    speaker_tracking = normalize_speaker_tracking(speaker_tracking)
    original_name = safe_original_name(file.filename)
    suffix = Path(original_name).suffix.lower()
    if suffix not in ALLOWED_VIDEO_SUFFIXES:
        raise HTTPException(415, "Unsupported video format. Use MP4, MOV, MKV, WebM, or AVI.")
    if not (math.isfinite(start_seconds) and math.isfinite(end_seconds) and start_seconds >= 0 and end_seconds > start_seconds):
        raise HTTPException(422, "End timestamp must be greater than a non-negative start timestamp.")
    if subtitle_font_size < 12 or subtitle_font_size > 120:
        raise HTTPException(422, "Subtitle font size must be between 12 and 120.")
    if output_format not in {"vertical", "original"}:
        raise HTTPException(422, "Output format must be vertical or original.")
    if len(subtitle_text) > 5000:
        raise HTTPException(422, "Subtitle text must be 5,000 characters or fewer.")
    if any(not re.fullmatch(r"#[0-9a-fA-F]{6}", color) for color in (subtitle_font_color, subtitle_outline_color)):
        raise HTTPException(422, "Subtitle colors must use #RRGGBB format.")

    job_id = str(uuid.uuid4())
    stored_name = f"{job_id}{suffix}"
    destination = UPLOAD_DIR / stored_name
    total = 0
    try:
        with destination.open("xb") as output:
            while chunk := await file.read(CHUNK_BYTES):
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Video exceeds the 20 GiB upload limit.")
                output.write(chunk)
        if total == 0:
            raise HTTPException(400, "The uploaded file is empty.")
        now = datetime.now(timezone.utc).isoformat()
        job = {
            "id": job_id,
            "original_filename": original_name,
            "stored_filename": stored_name,
            "file_size": total,
            "status": "queued",
            "progress": 0,
            "message": "Waiting for processing",
            "start_seconds": start_seconds,
            "end_seconds": end_seconds,
            "subtitle_text": subtitle_text,
            "subtitle_font_size": subtitle_font_size,
            "subtitle_font_color": subtitle_font_color,
            "subtitle_outline_color": subtitle_outline_color,
            "output_format": output_format,
            "speaker_tracking": int(speaker_tracking),
            "export_filename": None,
            "source_url": None,
            "source_key": None,
            "created_at": now,
            "updated_at": now,
        }
        create_job(job)
        enqueue_job(job_id)
        logger.info("Created queued video job %s (%s bytes)", job_id, total)
        return {"job": job}
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    except Exception:
        destination.unlink(missing_ok=True)
        logger.exception("Could not save uploaded video")
        raise HTTPException(500, "Could not save the uploaded video.")
    finally:
        await file.close()


@app.post("/api/jobs/from-url", status_code=201)
async def import_video_url(
    url: str = Form(...),
    start_seconds: float = Form(...),
    end_seconds: float = Form(...),
    subtitle_text: str = Form(default=""),
    subtitle_font_size: int = Form(default=48),
    subtitle_font_color: str = Form(default="#FFFFFF"),
    subtitle_outline_color: str = Form(default="#000000"),
    output_format: str = Form(default="vertical"),
    speaker_tracking: bool = Form(default=True),
    cookies_file: UploadFile | None = File(default=None),
):
    output_format = normalize_output_format(output_format)
    speaker_tracking = normalize_speaker_tracking(speaker_tracking)
    try:
        safe_url = validate_video_url(url)
    except VideoURLValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not (math.isfinite(start_seconds) and math.isfinite(end_seconds) and start_seconds >= 0 and end_seconds > start_seconds):
        raise HTTPException(422, "End timestamp must be greater than a non-negative start timestamp.")
    if subtitle_font_size < 12 or subtitle_font_size > 120:
        raise HTTPException(422, "Subtitle font size must be between 12 and 120.")
    if output_format not in {"vertical", "original"}:
        raise HTTPException(422, "Output format must be vertical or original.")
    if len(subtitle_text) > 5000:
        raise HTTPException(422, "Subtitle text must be 5,000 characters or fewer.")
    if any(not re.fullmatch(r"#[0-9a-fA-F]{6}", color) for color in (subtitle_font_color, subtitle_outline_color)):
        raise HTTPException(422, "Subtitle colors must use #RRGGBB format.")

    source_key = canonical_source_key(safe_url)
    duplicate = get_job_by_source_key(source_key)
    if duplicate:
        if cookies_file is not None and hasattr(cookies_file, "close"):
            await cookies_file.close()
        return JSONResponse({"job": public_job(duplicate), "duplicate": True}, status_code=200)

    job_id = str(uuid.uuid4())
    cookie_path = None
    # Direct files never use browser cookies. This keeps their download path
    # independent of YouTube authentication and avoids retaining an unused jar.
    is_direct_file = Path(urllib.parse.urlsplit(safe_url).path).suffix.lower() in ALLOWED_VIDEO_SUFFIXES
    if cookies_file is not None and hasattr(cookies_file, "read"):
        try:
            if not is_direct_file and cookies_file.filename:
                cookie_data = await cookies_file.read(MAX_URL_COOKIE_BYTES + 1)
                if len(cookie_data) > MAX_URL_COOKIE_BYTES:
                    raise HTTPException(413, "Browser cookies file exceeds the 1 MiB limit.")
                if cookie_data:
                    cookie_path = store_browser_cookies(job_id, cookie_data)
        except CookieFileError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            await cookies_file.close()

    now = datetime.now(timezone.utc).isoformat()
    job = {
        "id": job_id,
        "original_filename": urllib.parse.urlsplit(safe_url).hostname or "Video URL",
        "stored_filename": f"{job_id}.pending",
        "file_size": 0,
        "status": "queued",
        "progress": 0,
        "message": "Waiting to download video",
        "start_seconds": start_seconds,
        "end_seconds": end_seconds,
        "subtitle_text": subtitle_text,
        "subtitle_font_size": subtitle_font_size,
        "subtitle_font_color": subtitle_font_color,
        "subtitle_outline_color": subtitle_outline_color,
        "output_format": output_format,
        "speaker_tracking": int(speaker_tracking),
        "export_filename": None,
        "source_url": safe_url,
        "source_key": source_key,
        "created_at": now,
        "updated_at": now,
    }
    try:
        create_job(job)
    except sqlite3.IntegrityError:
        if cookie_path:
            cookie_path.unlink(missing_ok=True)
        duplicate = get_job_by_source_key(source_key)
        if duplicate:
            return JSONResponse({"job": public_job(duplicate), "duplicate": True}, status_code=200)
        raise
    except Exception:
        if cookie_path:
            cookie_path.unlink(missing_ok=True)
        raise
    enqueue_job(job_id)
    logger.info("Queued public video URL job %s", job_id)
    return {"job": public_job(job), "duplicate": False}


@app.get("/api/jobs")
async def jobs_api():
    return {"jobs": [public_job(job) for job in list_jobs()]}


@app.get("/api/jobs/{job_id}")
async def job_api(job_id: str):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return {"job": public_job(job)}


@app.get("/api/jobs/{job_id}/transcript")
async def transcript_api(job_id: str):
    if get_job(job_id) is None:
        raise HTTPException(404, "Job not found")
    transcript = get_transcript(job_id)
    if transcript is None:
        raise HTTPException(404, "Transcript is not available yet")
    return {"transcript": transcript}


@app.get("/api/jobs/{job_id}/source")
async def preview_source(job_id: str):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Video not found")
    path = (UPLOAD_DIR / job["stored_filename"]).resolve()
    if path.parent != UPLOAD_DIR.resolve() or not path.is_file():
        raise HTTPException(404, "Source video is not available")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


@app.post("/api/jobs/{job_id}/clips/suggest")
async def suggest_clips(job_id: str, payload: dict | None = Body(default=None)):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    transcript = get_transcript(job_id)
    if transcript is None or transcript["status"] != "completed":
        raise HTTPException(409, "A completed Whisper transcript is required")
    source = (UPLOAD_DIR / job["stored_filename"]).resolve()
    if source.parent != UPLOAD_DIR.resolve() or not source.is_file():
        raise HTTPException(404, "Source video is not available")
    from app.worker import _duration
    duration = await _duration(source)
    if not isinstance(payload, dict):
        payload = {}
    prompt = payload.get("prompt", "")
    if not isinstance(prompt, str) or len(prompt) > 500:
        raise HTTPException(422, "Clip preferences must be text of 500 characters or fewer")
    min_duration = payload.get("min_duration", 30)
    max_duration = payload.get("max_duration", 60)
    valid_durations = all(
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        for value in (min_duration, max_duration)
    )
    if not valid_durations or min_duration < 10 or max_duration > 60 or max_duration < min_duration:
        raise HTTPException(422, "Choose a valid clip duration range between 10 and 60 seconds")
    clips = await detect_clips(
        transcript, duration, prompt=prompt,
        min_duration=float(min_duration), max_duration=float(max_duration),
    )
    saved = save_clip_suggestions(job_id, clips)
    return {"suggestions": saved}


@app.get("/api/clips")
async def clips_api():
    return {"suggestions": list_clip_suggestions()}


@app.put("/api/clips/{suggestion_id}")
async def edit_clip(suggestion_id: str, payload: dict = Body(...)):
    suggestion = get_clip_suggestion(suggestion_id)
    if suggestion is None:
        raise HTTPException(404, "Clip suggestion not found")
    if suggestion["status"] != "suggested":
        raise HTTPException(409, "Only suggested clips can be edited")
    start, end = payload.get("start_seconds"), payload.get("end_seconds")
    if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or not (math.isfinite(start) and math.isfinite(end)) or start < 0 or end <= start:
        raise HTTPException(422, "Provide valid start_seconds and end_seconds")
    job = get_job(suggestion["job_id"])
    from app.worker import _duration
    source = (UPLOAD_DIR / job["stored_filename"]).resolve()
    duration = await _duration(source)
    if end > duration:
        raise HTTPException(422, f"End timestamp exceeds the {duration:.2f}s source duration")
    transcript = get_transcript(job["id"])
    selected = [s["text"].strip() for s in transcript["segments"]
                if float(s["end"]) > start and float(s["start"]) < end]
    update_clip_suggestion(suggestion_id, start_seconds=round(float(start), 3),
                           end_seconds=round(float(end), 3), transcript_text=" ".join(selected))
    return {"suggestion": get_clip_suggestion(suggestion_id)}


@app.post("/api/clips/{suggestion_id}/reject")
async def reject_clip(suggestion_id: str):
    suggestion = get_clip_suggestion(suggestion_id)
    if suggestion is None:
        raise HTTPException(404, "Clip suggestion not found")
    if suggestion["status"] != "suggested":
        raise HTTPException(409, "Clip is no longer awaiting review")
    update_clip_suggestion(suggestion_id, status="rejected")
    return {"suggestion": get_clip_suggestion(suggestion_id)}


@app.post("/api/clips/{suggestion_id}/approve", status_code=202)
async def approve_clip(suggestion_id: str):
    suggestion = get_clip_suggestion(suggestion_id)
    if suggestion is None:
        raise HTTPException(404, "Clip suggestion not found")
    if suggestion["status"] != "suggested":
        raise HTTPException(409, "Clip is no longer awaiting review")
    source_job = get_job(suggestion["job_id"])
    source_path = (UPLOAD_DIR / source_job["stored_filename"]).resolve()
    if source_path.parent != UPLOAD_DIR.resolve() or not source_path.is_file():
        raise HTTPException(404, "Source video is not available")
    now = datetime.now(timezone.utc).isoformat()
    clip_job_id = str(uuid.uuid4())
    suffix = source_path.suffix.lower()
    clip_job = {"id": clip_job_id, "original_filename": f"{Path(source_job['original_filename']).stem} - {suggestion['title'][:70]}{suffix}",
                "stored_filename": source_job["stored_filename"], "file_size": source_job["file_size"],
                "status": "queued", "progress": 0, "message": "Approved highlight queued for rendering",
                "start_seconds": suggestion["start_seconds"], "end_seconds": suggestion["end_seconds"],
                "subtitle_text": "", "subtitle_font_size": source_job["subtitle_font_size"],
                "subtitle_font_color": source_job["subtitle_font_color"],
                "subtitle_outline_color": source_job["subtitle_outline_color"], "export_filename": None,
                "output_format": source_job.get("output_format", "vertical"),
                "speaker_tracking": source_job.get("speaker_tracking", 1),
                "source_url": None, "source_key": None, "created_at": now, "updated_at": now}
    create_job(clip_job)
    transcript = get_transcript(source_job["id"])
    clip_segments = [segment for segment in transcript["segments"]
                     if float(segment["end"]) > suggestion["start_seconds"]
                     and float(segment["start"]) < suggestion["end_seconds"]]
    update_transcript(clip_job_id, status="completed", progress=100, language=transcript["language"],
                      model=transcript["model"], full_text=suggestion["transcript_text"],
                      segments_json=json.dumps(clip_segments, ensure_ascii=False, separators=(",", ":")), error=None)
    update_clip_suggestion(suggestion_id, status="rendering", render_job_id=clip_job_id)
    enqueue_job(clip_job_id)
    return {"job": clip_job, "suggestion": get_clip_suggestion(suggestion_id)}


@app.post("/api/jobs/{job_id}/transcript/retry", status_code=202)
async def retry_transcript(job_id: str):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    if job["status"] not in {"completed", "failed"}:
        raise HTTPException(409, "Transcription can be retried after video processing finishes")
    transcript = get_transcript(job_id)
    if transcript is None:
        raise HTTPException(404, "No transcription exists to retry")
    if transcript["status"] in {"pending", "processing"}:
        raise HTTPException(409, "Transcription is already queued or processing")
    update_transcript(job_id, status="pending", progress=0, error=None)
    if job["status"] == "completed":
        if not enqueue_transcription_retry(job_id):
            raise HTTPException(409, "Transcription retry is already queued")
    else:
        update_job(job_id, status="queued", progress=0, message="Retrying transcription and video processing")
        enqueue_job(job_id)
    return {"job_id": job_id, "status": "pending"}


@app.get("/api/jobs/{job_id}/export")
async def download_export(job_id: str):
    job = get_job(job_id)
    if job is None or job["status"] != "completed" or job["export_filename"] != f"{job_id}.mp4":
        raise HTTPException(404, "Export not found")
    path = (EXPORT_DIR / job["export_filename"]).resolve()
    if path.parent != EXPORT_DIR.resolve() or not path.is_file():
        raise HTTPException(404, "Export not found")
    return FileResponse(path, media_type="video/mp4", filename=f"{Path(job['original_filename']).stem}-vertical.mp4")


@app.delete("/api/jobs/{job_id}")
async def remove_job(job_id: str):
    job = delete_queued_job(job_id)
    if job is None:
        raise HTTPException(409, "Only queued jobs can be deleted")
    (UPLOAD_DIR / job["stored_filename"]).unlink(missing_ok=True)
    remove_browser_cookies(job_id)
    return JSONResponse({"deleted": job_id})


@app.get("/health")
async def health():
    return {"status": "ok"}
