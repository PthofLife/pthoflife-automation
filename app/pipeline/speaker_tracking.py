"""Optional CPU-only face tracking for dynamic vertical framing.

OpenCV is loaded lazily. Missing models/libraries or an unreliable face track
return None so callers can use the established center/blur composition.
"""
import asyncio
import logging
import math
from typing import Iterable

logger = logging.getLogger("youtube_automation.speaker_tracking")
SAMPLE_WIDTH = 640
SAMPLE_HEIGHT = 360
MAX_SAMPLES = 900


def track_from_detections(
    detections: Iterable[list[tuple[int, int, int, int]]], *,
    source_width: int,
    source_height: int,
    interval_seconds: float,
) -> list[dict[str, float]] | None:
    """Choose the largest consistent face and smooth its normalized center."""
    detections = list(detections)
    if not detections or source_width <= 0 or source_height <= 0:
        return None
    found: list[tuple[int, float, float, float]] = []
    previous: tuple[float, float] | None = None
    for frame_index, faces in enumerate(detections):
        if not faces:
            continue
        largest = max((max(1, w * h) for _, _, w, h in faces), default=1)
        def rank(face):
            x, y, w, h = face
            center = (x + w / 2, y + h / 2)
            area = max(1, w * h) / largest
            proximity = 0.0 if previous is None else max(
                0.0, 1.0 - math.dist(center, previous) / math.hypot(SAMPLE_WIDTH, SAMPLE_HEIGHT)
            )
            return (0.72 * area + 0.28 * proximity, area)
        x, y, width, height = max(faces, key=rank)
        center_x, center_y = x + width / 2, y + height / 2
        previous = (center_x, center_y)
        # Detector input is a padded 640x360 frame. Undo the same contain scale
        # used by FFmpeg before converting to normalized source coordinates.
        scale = min(SAMPLE_WIDTH / source_width, SAMPLE_HEIGHT / source_height)
        pad_x = (SAMPLE_WIDTH - source_width * scale) / 2
        pad_y = (SAMPLE_HEIGHT - source_height * scale) / 2
        nx = min(1.0, max(0.0, (center_x - pad_x) / (source_width * scale)))
        ny = min(1.0, max(0.0, (center_y - pad_y) / (source_height * scale)))
        found.append((frame_index, nx, ny, width * height))

    required = 1 if len(detections) == 1 else max(2, min(5, math.ceil(len(detections) * 0.2)))
    if len(found) < required or len(found) / len(detections) < 0.2:
        return None

    smoothed: list[dict[str, float]] = []
    last_x = last_y = None
    for frame_index, x, y, _area in found:
        if last_x is not None:
            # A low-pass filter limits camera jumps while following real motion.
            x = last_x + 0.35 * (x - last_x)
            y = last_y + 0.35 * (y - last_y)
        last_x, last_y = x, y
        smoothed.append({"time": round(frame_index * interval_seconds, 3), "x": x, "y": y})
    return smoothed


async def track_speaker(
    video_path: str,
    start_seconds: float,
    end_seconds: float,
    source_width: int,
    source_height: int,
) -> list[dict[str, float]] | None:
    """Sample low-resolution frames and return a stable main-face trajectory."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        logger.warning("OpenCV/NumPy unavailable; using safe vertical framing fallback")
        return None
    if not hasattr(cv2, "CascadeClassifier"):
        logger.error(
            "OpenCV %s does not expose cv2.CascadeClassifier; the face tracker requires "
            "opencv-python >=4.10,<5.0. Using safe vertical framing fallback",
            getattr(cv2, "__version__", "unknown"),
        )
        return None
    try:
        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        cascade = cv2.CascadeClassifier(cascade_path)
        if cascade.empty():
            logger.warning("OpenCV face cascade unavailable; using safe vertical framing fallback")
            return None
    except Exception:
        logger.exception("Could not initialize local face detector; using framing fallback")
        return None

    duration = end_seconds - start_seconds
    if duration <= 0:
        return None
    interval = max(1.0, duration / MAX_SAMPLES)
    fps = 1.0 / interval
    command = [
        "/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-threads", "1", "-ss", f"{start_seconds:.3f}", "-i", video_path,
        "-t", f"{duration:.3f}", "-an", "-vf",
        f"fps={fps:.6f},scale={SAMPLE_WIDTH}:{SAMPLE_HEIGHT}:force_original_aspect_ratio=decrease,pad={SAMPLE_WIDTH}:{SAMPLE_HEIGHT}:(ow-iw)/2:(oh-ih)/2,format=bgr24",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
    ]
    frame_bytes = SAMPLE_WIDTH * SAMPLE_HEIGHT * 3
    process = None
    detections: list[list[tuple[int, int, int, int]]] = []
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=frame_bytes * 2,
        )
        assert process.stdout is not None
        while True:
            try:
                raw = await process.stdout.readexactly(frame_bytes)
            except asyncio.IncompleteReadError as exc:
                if exc.partial:
                    logger.warning("Incomplete face-analysis frame; falling back to static framing")
                    raise RuntimeError("Incomplete face-analysis frame")
                break
            frame = np.frombuffer(raw, dtype=np.uint8).reshape((SAMPLE_HEIGHT, SAMPLE_WIDTH, 3))
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))
            detections.append([tuple(int(v) for v in face) for face in faces[:20]])
        _stdout, stderr = await process.communicate()
        if process.returncode:
            logger.warning("Face-analysis decode failed: %s", stderr.decode("utf-8", "replace")[-500:])
            return None
    except asyncio.CancelledError:
        if process and process.returncode is None:
            process.terminate()
            await process.wait()
        raise
    except Exception:
        logger.exception("Local face analysis failed; using safe vertical framing fallback")
        if process and process.returncode is None:
            process.terminate()
            await process.wait()
        return None

    track = track_from_detections(
        detections, source_width=source_width, source_height=source_height,
        interval_seconds=interval,
    )
    tracked_frames = sum(bool(frame_faces) for frame_faces in detections)
    logger.info("Detected faces in %d of %d sampled frames", tracked_frames, len(detections))
    if track is None:
        logger.warning("Face track did not meet reliability threshold; using safe vertical framing fallback")
    return track
