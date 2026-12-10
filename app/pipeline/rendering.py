"""Bounded-memory FFmpeg clip extraction and vertical rendering."""
import asyncio
import json
import math
import re
from pathlib import Path
from typing import Callable

from app.config import TEMP_DIR
from app.pipeline.speaker_tracking import track_speaker

FFMPEG = "/usr/bin/ffmpeg"


def normalize_clip_range(start_seconds: float, end_seconds: float, source_duration: float) -> tuple[float, float]:
    """Keep render timestamps within the source while preserving valid trims."""
    if not all(math.isfinite(value) for value in (start_seconds, end_seconds, source_duration)):
        raise ValueError("Clip timestamps and source duration must be finite")
    if source_duration <= 0 or start_seconds < 0 or end_seconds <= start_seconds:
        raise ValueError("End timestamp must be greater than a non-negative start timestamp")
    start_seconds = min(start_seconds, source_duration)
    end_seconds = min(end_seconds, source_duration)

    # FFmpeg receives millisecond precision. Round down so formatted timestamps
    # can never move past the probed end of the source.
    start_seconds = math.floor(start_seconds * 1000) / 1000
    end_seconds = math.floor(end_seconds * 1000) / 1000
    if end_seconds <= start_seconds:
        raise ValueError("Clip range is empty after limiting it to the source duration")
    return start_seconds, end_seconds


def _video_filter(source_width: int, source_height: int, output_format: str) -> tuple[str, int, int]:
    if source_width < 2 or source_height < 2:
        raise ValueError("Source video dimensions must be at least 2x2")
    if output_format == "original":
        width, height = source_width - source_width % 2, source_height - source_height % 2
        return f"scale={width}:{height}", width, height
    if output_format != "vertical":
        raise ValueError("Output format must be 'vertical' or 'original'")
    width, height = 1080, 1920
    source_ratio, target_ratio = source_width / source_height, width / height
    if abs(source_ratio / target_ratio - 1) <= 0.08:
        return "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920", width, height
    graph = (
        "split[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:10,eq=brightness=-0.18[blur];"
        "[fg]scale=1080:1920:force_original_aspect_ratio=decrease[main];"
        "[blur][main]overlay=(W-w)/2:(H-h)/2,format=yuv420p"
    )
    return graph, width, height


def _tracking_crop_filter(
    source_width: int, source_height: int, points: list[dict[str, float]],
) -> str:
    """Build a smooth per-frame 9:16 crop around normalized face centers."""
    target_ratio = 9 / 16
    if source_width / source_height > target_ratio:
        crop_height = source_height - source_height % 2
        crop_width = int(crop_height * target_ratio) // 2 * 2
        x_values = [min(source_width - crop_width, max(0.0, p["x"] * source_width - crop_width / 2))
                    for p in points]
        y_values = [0.0] * len(points)
    else:
        crop_width = source_width - source_width % 2
        crop_height = min(source_height - source_height % 2, int(crop_width / target_ratio) // 2 * 2)
        x_values = [0.0] * len(points)
        y_values = [min(source_height - crop_height, max(0.0, p["y"] * source_height - crop_height * 0.34))
                    for p in points]

    def expression(values: list[float]) -> str:
        if len(values) == 1:
            return f"{values[0]:.2f}"
        result = f"{values[-1]:.2f}"
        for index in range(len(values) - 2, -1, -1):
            left, right = points[index], points[index + 1]
            delta = max(0.001, right["time"] - left["time"])
            progress = f"((t-{left['time']:.3f})/{delta:.3f})"
            eased = f"({progress}*{progress}*(3-2*{progress}))"
            interpolated = f"({values[index]:.2f}+({values[index + 1] - values[index]:.2f})*{eased})"
            result = f"if(lt(t\\,{right['time']:.3f})\\,{interpolated}\\,{result})"
        return f"if(lt(t\\,{points[0]['time']:.3f})\\,{values[0]:.2f}\\,{result})"

    return (
        f"crop={crop_width}:{crop_height}:x='{expression(x_values)}':y='{expression(y_values)}',"
        "scale=1080:1920"
    )


def _ass_color(value: str) -> str:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("Subtitle colors must use #RRGGBB format")
    red, green, blue = value[1:3], value[3:5], value[5:7]
    return f"&H00{blue}{green}{red}".upper()


def _escape_filter_path(path: Path) -> str:
    return str(path.resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _ass_text(value: str) -> str:
    """Escape transcript text so it cannot be interpreted as ASS markup."""
    return value.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _ass_timestamp(seconds: float) -> str:
    total = max(0, round(seconds * 100))
    hours, remainder = divmod(total, 360000)
    minutes, remainder = divmod(remainder, 6000)
    whole_seconds, centiseconds = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{whole_seconds:02d}.{centiseconds:02d}"


def _caption_ass(
    segments: list[dict], start_seconds: float, end_seconds: float, *,
    font_size: int, font_color: str, outline_color: str, karaoke: bool = True,
    manual_text: str = "", canvas_width: int = 1080, canvas_height: int = 1920,
) -> str:
    """Build bounded, animated karaoke captions from Whisper timestamped segments."""
    events = []
    for segment in segments:
        try:
            absolute_start = float(segment["start"])
            absolute_end = float(segment["end"])
        except (KeyError, TypeError, ValueError):
            continue
        text = re.sub(r"\s+", " ", str(segment.get("text", ""))).strip()
        clipped_start, clipped_end = max(start_seconds, absolute_start), min(end_seconds, absolute_end)
        if not text or clipped_end <= clipped_start:
            continue
        if karaoke:
            words = text.split()
            duration = clipped_end - clipped_start
            weights = [max(1, len(re.sub(r"\W", "", word))) for word in words]
            total_weight = sum(weights) or 1
            karaoke_words = []
            elapsed_weight = 0
            elapsed_cs = 0
            total_cs = max(1, round(duration * 100))
            for index, (word, weight) in enumerate(zip(words, weights)):
                elapsed_weight += weight
                next_cs = total_cs if index == len(words) - 1 else round(total_cs * elapsed_weight / total_weight)
                word_cs = max(1, next_cs - elapsed_cs)
                elapsed_cs += word_cs
                karaoke_words.append(f"{{\\kf{word_cs}}}{_ass_text(word)}")
            line = " ".join(karaoke_words)
        else:
            line = _ass_text(text)
        # Fade and scale transform create a small pop on each caption phrase;
        # karaoke fill highlights each word as its estimated speech time passes.
        line = "{\\fad(100,80)\\fscx88\\fscy88\\t(0,160,\\fscx100\\fscy100)}" + line
        events.append(
            f"Dialogue: 0,{_ass_timestamp(clipped_start - start_seconds)},"
            f"{_ass_timestamp(clipped_end - start_seconds)},Default,,0,0,0,,{line}"
        )
    if manual_text.strip() and karaoke:
        text = _ass_text(re.sub(r"\s+", " ", manual_text).strip())
        line = "{\\fad(100,80)\\fscx88\\fscy88\\t(0,160,\\fscx100\\fscy100)}" + text
        events.append(
            f"Dialogue: 0,0:00:00.00,{_ass_timestamp(end_seconds - start_seconds)},"
            f"Custom,,0,0,0,,{line}"
        )
    scaled_font_size = max(12, round(font_size * canvas_height / 1920))
    side_margin = max(24, round(canvas_width * .07))
    lower_safe_margin = max(60, round(canvas_height * .135))
    upper_safe_margin = max(40, round(canvas_height * .09))
    return "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {canvas_width}", f"PlayResY: {canvas_height}",
        "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding",
        f"Style: Default,Arial,{scaled_font_size},{_ass_color(font_color)},&H0000D7FF,{_ass_color(outline_color)},&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,{side_margin},{side_margin},{lower_safe_margin},1",
        f"Style: Custom,Arial,{max(12, scaled_font_size - 8)},{_ass_color(font_color)},&H0000D7FF,{_ass_color(outline_color)},&H80000000,-1,0,0,0,100,100,0,0,1,3,1,8,{side_margin},{side_margin},{upper_safe_margin},1",
        "", "[Events]", "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text",
        *events,
    ])


async def render_clip(
    video_path: str | Path,
    start_seconds: float,
    end_seconds: float,
    output_path: str | Path,
    *,
    subtitle_text: str = "",
    caption_segments: list[dict] | None = None,
    font_size: int = 48,
    font_color: str = "#FFFFFF",
    outline_color: str = "#000000",
    output_format: str = "vertical",
    speaker_tracking: bool = False,
    on_progress: Callable[[int], None] | None = None,
) -> str:
    source, output = Path(video_path).resolve(), Path(output_path).resolve()
    if start_seconds < 0 or end_seconds <= start_seconds:
        raise ValueError("End timestamp must be greater than a non-negative start timestamp")
    if not source.is_file() or source.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".avi"}:
        raise ValueError("Unsupported or missing source video")
    if not 12 <= font_size <= 120:
        raise ValueError("Subtitle font size must be between 12 and 120")
    if output_format not in {"vertical", "original"}:
        raise ValueError("Output format must be 'vertical' or 'original'")
    output.parent.mkdir(parents=True, exist_ok=True)
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    subtitle_path: Path | None = None
    probe = await asyncio.create_subprocess_exec(
        "/usr/bin/ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height:format=duration", "-of", "json", str(source),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    probe_stdout, probe_stderr = await probe.communicate()
    if probe.returncode:
        raise RuntimeError(probe_stderr.decode("utf-8", "replace")[-2000:] or "Could not inspect source video")
    try:
        probe_data = json.loads(probe_stdout)
        video_stream = probe_data["streams"][0]
        source_width, source_height = int(video_stream["width"]), int(video_stream["height"])
        source_duration = float(probe_data["format"]["duration"])
    except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Could not read source video dimensions and duration") from exc
    start_seconds, end_seconds = normalize_clip_range(start_seconds, end_seconds, source_duration)

    # Near-vertical material is center-cropped. Wider sources retain the full
    # picture over a blurred cover background to avoid cutting off action.
    video_filter, canvas_width, canvas_height = _video_filter(
        source_width, source_height, output_format
    )
    if speaker_tracking and output_format == "vertical":
        face_track = await track_speaker(
            str(source), start_seconds, end_seconds, source_width, source_height
        )
        if face_track:
            video_filter = _tracking_crop_filter(source_width, source_height, face_track)
    if caption_segments:
        subtitle_path = TEMP_DIR / f"{output.stem}.ass"
        subtitle_path.write_text(
            _caption_ass(caption_segments, start_seconds, end_seconds,
                         font_size=font_size, font_color=font_color,
                         outline_color=outline_color, manual_text=subtitle_text,
                         canvas_width=canvas_width, canvas_height=canvas_height),
            encoding="utf-8",
        )
    elif subtitle_text.strip():
        # Legacy manually entered subtitles remain supported when no timed
        # Whisper segments are available; they receive the same entrance motion.
        safe_text = subtitle_text.strip().replace("\r", "").replace("\n", " ")
        safe_text = safe_text.replace("-->", "→")
        subtitle_path = TEMP_DIR / f"{output.stem}.ass"
        subtitle_path.write_text(_caption_ass(
            [{"start": start_seconds, "end": end_seconds, "text": safe_text}],
            start_seconds, end_seconds, font_size=font_size,
            font_color=font_color, outline_color=outline_color, karaoke=False,
            canvas_width=canvas_width, canvas_height=canvas_height,
        ), encoding="utf-8")
    if subtitle_path:
        video_filter += f",subtitles='{_escape_filter_path(subtitle_path)}'"

    duration = end_seconds - start_seconds
    temporary_output = output.with_name(f".{output.stem}.partial.mp4")
    command = [
        FFMPEG, "-hide_banner", "-nostdin", "-y", "-threads", "2",
        "-ss", f"{start_seconds:.3f}", "-i", str(source), "-t", f"{duration:.3f}",
        "-vf", video_filter, "-map", "0:v:0", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", "veryfast", "-threads", "2", "-crf", "23",
        "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart",
        "-progress", "pipe:1", "-nostats", str(temporary_output),
    ]
    process: asyncio.subprocess.Process | None = None
    stderr_task: asyncio.Task | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stderr_task = asyncio.create_task(process.stderr.read())
        latest = 0
        while line := await process.stdout.readline():
            key, _, value = line.decode("utf-8", "replace").strip().partition("=")
            if key == "out_time_us":
                try:
                    progress = min(99, int((int(value) / 1_000_000) / duration * 100))
                except ValueError:
                    continue
                if progress > latest:
                    latest = progress
                    if on_progress:
                        on_progress(progress)
        return_code = await process.wait()
        stderr = (await stderr_task).decode("utf-8", "replace")
        stderr_task = None
        if return_code != 0:
            raise RuntimeError(stderr[-3000:] or f"FFmpeg exited with status {return_code}")
        if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not produce an export")
        temporary_output.replace(output)
        if on_progress:
            on_progress(100)
        return str(output)
    except BaseException:
        if process is not None and process.returncode is None:
            process.terminate()
            await process.wait()
        if stderr_task is not None:
            stderr_task.cancel()
            await asyncio.gather(stderr_task, return_exceptions=True)
        temporary_output.unlink(missing_ok=True)
        raise
    finally:
        if subtitle_path:
            subtitle_path.unlink(missing_ok=True)
