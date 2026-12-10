"""Chunked CPU/int8 Whisper transcription for video jobs."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import queue
import shutil
import threading
import uuid
import wave
from pathlib import Path
from typing import Callable

from app.config import TEMP_DIR, TRANSCRIPTION_CHUNK_SECONDS, WHISPER_MODEL_SIZE

_model = None
_model_lock = threading.Lock()


def _get_model(model_size: str = WHISPER_MODEL_SIZE):
    global _model
    with _model_lock:
        if _model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise RuntimeError(
                    "Transcription requires faster-whisper. Install the application requirements and restart."
                ) from exc
            try:
                _model = WhisperModel(
                    model_size,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=2,
                    num_workers=1,
                )
            except Exception as exc:
                raise RuntimeError(
                    f"Could not load Whisper model '{model_size}': {exc}. "
                    "Check model download/network access and available memory."
                ) from exc
    return _model


def _recognize_chunk(audio_path: Path, model_size: str = WHISPER_MODEL_SIZE) -> tuple[list[dict], str | None]:
    model = _get_model(model_size)
    # Pass decoded samples directly so faster-whisper does not route the WAV
    # through PyAV. Recent PyAV releases changed ``av.open``'s arguments, while
    # faster-whisper versions that still pass ``metadata_errors`` then fail.
    with wave.open(str(audio_path), "rb") as audio_file:
        if audio_file.getnchannels() != 1 or audio_file.getsampwidth() != 2 or audio_file.getframerate() != 16000:
            raise RuntimeError("Transcription audio chunk must be mono 16 kHz signed 16-bit PCM")
        samples = audio_file.readframes(audio_file.getnframes())
    import numpy as np
    audio = np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0
    segments, info = model.transcribe(
        audio,
        beam_size=5,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    result = []
    for segment in segments:
        text = segment.text.strip()
        if text:
            result.append({"start": float(segment.start), "end": float(segment.end), "text": text})
    return result, getattr(info, "language", None)


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as audio:
        if audio.getframerate() <= 0:
            raise RuntimeError("Could not read an extracted audio chunk")
        return audio.getnframes() / audio.getframerate()


def _recognize_chunks(
    chunks: list[Path],
    duration_seconds: float,
    model_size: str,
    on_progress: Callable[[int], None] | None,
) -> tuple[list[dict], list[str]]:
    all_segments: list[dict] = []
    languages: list[str] = []
    offset = 0.0
    for chunk_path in chunks:
        chunk_duration = _wav_duration(chunk_path)
        chunk_segments, language = _recognize_chunk(chunk_path, model_size)
        if language and language not in languages:
            languages.append(language)
        for segment in chunk_segments:
            start = max(0.0, offset + segment["start"])
            end = max(start, offset + segment["end"])
            all_segments.append({"start": round(start, 3), "end": round(end, 3), "text": segment["text"]})
            if on_progress:
                progress = 10 + int(min(1.0, end / duration_seconds) * 90)
                on_progress(min(99, progress))
        offset += chunk_duration
        if on_progress:
            progress = 10 + int(min(1.0, offset / duration_seconds) * 90)
            on_progress(min(99, progress))
    return all_segments, languages


async def transcribe(
    video_path: str | Path,
    *,
    duration_seconds: float,
    on_progress: Callable[[int], None] | None = None,
    model_size: str = WHISPER_MODEL_SIZE,
    chunk_seconds: int = TRANSCRIPTION_CHUNK_SECONDS,
) -> dict:
    """Transcribe one video without placing its full audio track in memory."""
    source = Path(video_path).resolve()
    if not source.is_file():
        raise RuntimeError("Video source is missing; transcription cannot start")
    if duration_seconds <= 0 or chunk_seconds < 30:
        raise ValueError("Video duration and transcription chunk size must be positive")
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    work_dir = TEMP_DIR / f"transcription-{uuid.uuid4().hex}"
    work_dir.mkdir()
    defer_cleanup = False
    try:
        command = [
            "/usr/bin/ffmpeg", "-hide_banner", "-nostdin", "-y", "-threads", "2",
            "-i", str(source), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le", "-f", "segment", "-segment_time", str(chunk_seconds),
            "-reset_timestamps", "1", "-progress", "pipe:1", "-nostats",
            str(work_dir / "audio-%05d.wav"),
        ]
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stderr_task = asyncio.create_task(process.stderr.read())
        latest = -1
        try:
            while line := await process.stdout.readline():
                key, _, value = line.decode("utf-8", "replace").strip().partition("=")
                if key == "out_time_us":
                    try:
                        progress = min(10, int(int(value) / 1_000_000 / duration_seconds * 10))
                    except ValueError:
                        continue
                    if progress > latest:
                        latest = progress
                        if on_progress:
                            on_progress(progress)
            return_code = await process.wait()
            stderr = (await stderr_task).decode("utf-8", "replace")
            stderr_task = None
        except BaseException:
            if process.returncode is None:
                process.terminate()
                await process.wait()
            if stderr_task is not None:
                stderr_task.cancel()
                await asyncio.gather(stderr_task, return_exceptions=True)
            raise
        if return_code:
            if "matches no streams" in stderr or "does not contain any stream" in stderr:
                raise RuntimeError("This video has no audio track to transcribe")
            raise RuntimeError(f"Could not extract audio for transcription: {stderr[-1800:]}")

        chunks = sorted(work_dir.glob("audio-*.wav"))
        if not chunks:
            raise RuntimeError("No audio chunks were produced for transcription")
        if on_progress:
            on_progress(10)

        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper-int8")
        loop = asyncio.get_running_loop()

        progress_events: queue.SimpleQueue[int] = queue.SimpleQueue()
        inference_future = None
        try:
            inference_future = executor.submit(
                _recognize_chunks, chunks, duration_seconds, model_size, progress_events.put
            )
            future = asyncio.wrap_future(inference_future, loop=loop)
            while not future.done():
                while not progress_events.empty():
                    progress = progress_events.get()
                    if on_progress:
                        on_progress(progress)
                await asyncio.sleep(0.1)
            all_segments, languages = future.result()
            while not progress_events.empty():
                progress = progress_events.get()
                if on_progress:
                    on_progress(progress)
        except BaseException:
            if inference_future is not None and not inference_future.done():
                defer_cleanup = True
                inference_future.add_done_callback(
                    lambda _future: shutil.rmtree(work_dir, ignore_errors=True)
                )
            executor.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            executor.shutdown(wait=True)

        full_text = " ".join(segment["text"] for segment in all_segments).strip()
        if on_progress:
            on_progress(100)
        return {
            "text": full_text,
            "segments": all_segments,
            "language": languages[0] if languages else None,
            "model": model_size,
        }
    finally:
        if not defer_cleanup:
            shutil.rmtree(work_dir, ignore_errors=True)


def segments_json(result: dict) -> str:
    return json.dumps(result.get("segments", []), ensure_ascii=False, separators=(",", ":"))
