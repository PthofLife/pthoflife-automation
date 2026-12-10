"""Single-worker FIFO queue for video rendering."""
import asyncio
import json
import logging
import re
import shutil
from pathlib import Path

from app.config import (
    ALLOWED_VIDEO_SUFFIXES,
    EXPORT_DIR,
    MAX_URL_DOWNLOAD_BYTES,
    MAX_URL_DURATION_SECONDS,
    TEMP_DIR,
    UPLOAD_DIR,
)
from app.jobs import (
    get_job,
    get_transcript,
    save_clip_suggestions,
    list_clip_suggestions_for_render,
    list_pending_transcript_retries,
    list_queued_jobs,
    recover_transcript_retries,
    update_job,
    update_transcript,
)
from app.pipeline.clip_detection import detect_clips
from app.pipeline.rendering import normalize_clip_range, render_clip
from app.pipeline.transcription import WHISPER_MODEL_SIZE, segments_json, transcribe
from app.pipeline.url_import import (
    browser_cookies_path,
    download_video_url,
    remove_browser_cookies,
)

logger = logging.getLogger("youtube_automation.worker")
VIDEO_PROCESSING_SLOT = asyncio.Semaphore(1)
_queue: asyncio.Queue[tuple[str, bool]] = asyncio.Queue()
_worker_task: asyncio.Task | None = None
_queued_ids: set[str] = set()


def enqueue_job(job_id: str) -> None:
    if job_id not in _queued_ids:
        _queued_ids.add(job_id)
        _queue.put_nowait((job_id, False))


def enqueue_transcription_retry(job_id: str) -> bool:
    if job_id in _queued_ids:
        return False
    _queued_ids.add(job_id)
    _queue.put_nowait((job_id, True))
    return True


async def _duration(path: Path) -> float:
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(path), stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode:
        raise RuntimeError(stderr.decode("utf-8", "replace")[-2000:] or "Could not inspect video")
    try:
        return float(json.loads(stdout)["format"]["duration"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Could not read source video duration") from exc


async def _transcribe_job(job: dict, source: Path, duration: float, *, retry_only: bool = False) -> bool:
    existing = get_transcript(job["id"])
    if not retry_only and existing and existing["status"] == "completed":
        return False

    update_transcript(
        job["id"], status="processing", progress=0, error=None,
        model=WHISPER_MODEL_SIZE,
    )
    url_source = bool(job.get("source_url"))
    progress_start, progress_span = (20, 45) if url_source else (0, 65)
    last_percent = -1

    def report(progress: int) -> None:
        nonlocal last_percent
        progress = max(0, min(100, int(progress)))
        if progress == last_percent:
            return
        last_percent = progress
        update_transcript(job["id"], status="processing", progress=progress)
        if not retry_only:
            overall = progress_start + int(progress * progress_span / 100)
            update_job(job["id"], progress=overall, message=f"Transcribing audio · {progress}%")

    try:
        result = await transcribe(
            source,
            duration_seconds=duration,
            on_progress=report,
            model_size=WHISPER_MODEL_SIZE,
        )
    except Exception as exc:
        update_transcript(job["id"], status="failed", error=str(exc)[-3000:])
        raise
    update_transcript(
        job["id"], status="completed", progress=100,
        language=result.get("language"), model=result.get("model", "base"),
        full_text=result["text"], segments_json=segments_json(result), error=None,
    )
    if not retry_only:
        update_job(
            job["id"],
            progress=progress_start + progress_span,
            message="Transcription complete · Preparing clip",
        )
    return True


async def _retry_transcription(job_id: str) -> None:
    job = get_job(job_id)
    if not job or job["status"] != "completed":
        raise RuntimeError("Only completed video jobs can retry transcription")
    source = (UPLOAD_DIR / job["stored_filename"]).resolve()
    if source.parent != UPLOAD_DIR.resolve() or not source.is_file():
        raise RuntimeError("Source video is missing or unsafe; transcription cannot retry")
    duration = await _duration(source)
    await _transcribe_job(job, source, duration, retry_only=True)


async def _process(job_id: str) -> None:
    job = get_job(job_id)
    if not job or job["status"] != "queued":
        return
    if not re.fullmatch(r"[0-9a-f-]{36}", job_id):
        raise RuntimeError("Invalid job identifier")
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    output_name = f"{job_id}.mp4"
    output_path = EXPORT_DIR / output_name
    start, end = float(job["start_seconds"]), float(job["end_seconds"])

    existing_download = (UPLOAD_DIR / job["stored_filename"]).resolve()
    has_saved_url_source = (
        bool(job.get("source_url"))
        and existing_download.parent == UPLOAD_DIR.resolve()
        and existing_download.is_file()
    )
    if job.get("source_url") and not has_saved_url_source:
        update_job(job_id, status="processing", progress=0, message="Validating public video URL")
        last_reported = -1
        def report_download(progress: int) -> None:
            nonlocal last_reported
            if progress > last_reported:
                last_reported = progress
                update_job(
                    job_id,
                    progress=int(progress * 20 / 49),
                    message=f"Downloading source video · {progress * 2}%",
                )
        downloaded_path: Path | None = None
        try:
            cookie_path = browser_cookies_path(job_id)
            downloaded_path, downloaded_name = await download_video_url(
                job["source_url"], job_id, report_download,
                cookie_path if cookie_path.is_file() else None,
            )
            if downloaded_path.stat().st_size > MAX_URL_DOWNLOAD_BYTES:
                raise RuntimeError("Video exceeds the 2 GiB URL download limit.")
            suffix = downloaded_path.suffix.lower()
            if suffix not in ALLOWED_VIDEO_SUFFIXES:
                raise RuntimeError("Downloaded source uses an unsupported video format.")
            stored_name = f"{job_id}{suffix}"
            destination = UPLOAD_DIR / stored_name
            if destination.resolve().parent != UPLOAD_DIR.resolve():
                raise RuntimeError("Downloaded source path is unsafe")
            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            shutil.move(str(downloaded_path), destination)
            original_stem = Path(downloaded_name).stem
            original_name = re.sub(r"[^\w.() -]", "_", original_stem).strip(" .")[:175] or "video"
            update_job(
                job_id,
                stored_filename=stored_name,
                original_filename=f"{original_name}{suffix}",
                file_size=destination.stat().st_size,
                progress=20,
                message="Download complete · Preparing clip",
            )
            job["stored_filename"] = stored_name
        except Exception:
            if downloaded_path:
                downloaded_path.unlink(missing_ok=True)
            raise
        finally:
            remove_browser_cookies(job_id)

    source = (UPLOAD_DIR / job["stored_filename"]).resolve()
    if source.parent != UPLOAD_DIR.resolve() or not source.is_file():
        raise RuntimeError("Uploaded source file is missing or unsafe")
    duration = await _duration(source)
    if job.get("source_url") and duration > MAX_URL_DURATION_SECONDS:
        raise ValueError("Video exceeds the 2-hour URL import duration limit.")
    start, end = normalize_clip_range(start, end, duration)
    update_job(job_id, start_seconds=start, end_seconds=end)

    update_job(job_id, status="processing", progress=20 if job.get("source_url") else 0, message="Preparing transcription")
    await _transcribe_job(job, source, duration)
    update_job(job_id, status="processing", progress=65, message="Transcription complete · Preparing clip")
    transcript = get_transcript(job_id)
    # URL imports enter the existing local highlight workflow as soon as their
    # real Whisper transcript is ready. The dashboard still lets users rerun
    # selection with a custom prompt and preferred duration.
    if job.get("source_url") and transcript and transcript.get("status") == "completed":
        try:
            suggestions = await detect_clips(
                transcript, duration, min_duration=30, max_duration=60
            )
            if suggestions:
                save_clip_suggestions(job_id, suggestions)
        except Exception:
            logger.exception("Automatic highlight selection failed for URL job %s", job_id)
    def report(progress: int) -> None:
        overall = 65 + int(progress * 0.34)
        update_job(job_id, progress=overall, message=f"Rendering vertical clip · {progress}%")
    try:
        await render_clip(
            source, start, end, output_path,
            subtitle_text=job["subtitle_text"],
            caption_segments=transcript["segments"] if transcript else [],
            font_size=job["subtitle_font_size"],
            font_color=job["subtitle_font_color"],
            outline_color=job["subtitle_outline_color"],
            output_format=job.get("output_format", "vertical"),
            speaker_tracking=bool(job.get("speaker_tracking", 1)),
            on_progress=report,
        )
        update_job(job_id, status="completed", progress=100, message="Export ready", export_filename=output_name)
        for suggestion in list_clip_suggestions_for_render(job_id):
            from app.jobs import update_clip_suggestion
            update_clip_suggestion(suggestion["id"], status="completed")
    except Exception:
        output_path.unlink(missing_ok=True)
        raise


async def _run() -> None:
    while True:
        job_id, retry_transcription = await _queue.get()
        try:
            async with VIDEO_PROCESSING_SLOT:
                if retry_transcription:
                    await _retry_transcription(job_id)
                else:
                    await _process(job_id)
        except Exception as exc:
            logger.exception("%s job %s failed", "Transcription retry" if retry_transcription else "Video", job_id)
            if retry_transcription:
                update_transcript(job_id, status="failed", error=str(exc)[-3000:])
            else:
                for temporary in TEMP_DIR.glob(f"url-{job_id}.*"):
                    temporary.unlink(missing_ok=True)
                update_job(job_id, status="failed", message=str(exc)[-3000:], progress=0)
                for suggestion in list_clip_suggestions_for_render(job_id):
                    from app.jobs import update_clip_suggestion
                    update_clip_suggestion(suggestion["id"], status="failed")
        finally:
            remove_browser_cookies(job_id)
            _queued_ids.discard(job_id)
            _queue.task_done()


def start_worker() -> None:
    global _worker_task
    if _worker_task is None or _worker_task.done():
        for job in list_queued_jobs():
            enqueue_job(job["id"])
        recover_transcript_retries()
        for job_id in list_pending_transcript_retries():
            enqueue_transcription_retry(job_id)
        _worker_task = asyncio.create_task(_run())


async def stop_worker() -> None:
    global _worker_task
    if _worker_task is not None:
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        _worker_task = None
