import asyncio
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.pipeline import rendering, speaker_tracking


def probe(path: Path) -> dict:
    return json.loads(subprocess.check_output([
        "/usr/bin/ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,codec_name,width,height", "-show_entries", "format=duration",
        "-of", "json", str(path),
    ]))


class RenderingFormatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="studio-render-formats-")
        self.root = Path(self.temp.name)
        self.source = self.root / "landscape.mp4"
        self.temp_dir = self.root / "tmp"
        self.temp_dir.mkdir()
        subprocess.run([
            "/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
            "-t", "1.5", "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-shortest", str(self.source),
        ], check=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_clip_ranges_are_bounded_for_short_boundary_and_normal_sources(self):
        cases = (
            (5.055, 0.0, (0.0, 5.055)),
            (15.0, 0.0, (0.0, 15.0)),
            (30.0, 0.0, (0.0, 30.0)),
            (120.0, 2.0, (2.0, 100.0)),
        )
        for duration, start_input, expected in cases:
            with self.subTest(duration=duration):
                start, end = rendering.normalize_clip_range(start_input, 100.0, duration)
                self.assertEqual((start, end), expected)
                self.assertGreaterEqual(start, 0)
                self.assertLessEqual(end, duration)
                self.assertGreater(end, start)
        self.assertEqual(rendering.normalize_clip_range(0.25, 1.25, 1.5), (0.25, 1.25))

    def test_render_clamps_requested_end_and_outputs_entire_short_source(self):
        output = self.root / "short-full.mp4"
        with patch.object(rendering, "TEMP_DIR", self.temp_dir):
            asyncio.run(rendering.render_clip(self.source, 0, 10, output, speaker_tracking=False))
        info = probe(output)
        self.assertLessEqual(float(info["format"]["duration"]), 1.5)
        self.assertGreater(float(info["format"]["duration"]), 1.4)

    def test_filter_selection_uses_center_crop_or_blurred_padding(self):
        crop, width, height = rendering._video_filter(1080, 1920, "vertical")
        self.assertIn("crop=1080:1920", crop)
        self.assertNotIn("boxblur", crop)
        self.assertEqual((width, height), (1080, 1920))

        padded, width, height = rendering._video_filter(1920, 1080, "vertical")
        self.assertIn("boxblur", padded)
        self.assertIn("overlay=(W-w)/2:(H-h)/2", padded)
        self.assertIn("force_original_aspect_ratio=decrease", padded)
        self.assertEqual((width, height), (1080, 1920))

        original, width, height = rendering._video_filter(1920, 1080, "original")
        self.assertEqual((width, height), (1920, 1080))
        self.assertEqual(original, "scale=1920:1080")

    def test_face_track_prioritizes_prominent_face_and_smooths_motion(self):
        track = speaker_tracking.track_from_detections(
            [
                [(20, 80, 80, 80), (260, 80, 30, 30)],
                [(55, 80, 80, 80), (280, 80, 30, 30)],
                [(90, 80, 80, 80)],
            ],
            source_width=640, source_height=360, interval_seconds=1,
        )
        self.assertEqual(len(track), 3)
        self.assertLess(track[0]["x"], 0.2)
        self.assertGreater(track[-1]["x"], track[0]["x"])
        raw_second_x = (55 + 40) / 640
        self.assertLess(track[1]["x"] - track[0]["x"], raw_second_x - track[0]["x"])
        dynamic_filter = rendering._tracking_crop_filter(1920, 1080, track)
        self.assertIn("crop=606:1080", dynamic_filter)
        self.assertIn("3-2*", dynamic_filter)

    def test_missing_opencv_returns_safe_fallback(self):
        with patch.dict("sys.modules", {"cv2": None}):
            track = asyncio.run(speaker_tracking.track_speaker(str(self.source), 0, 1.5, 320, 180))
        self.assertIsNone(track)

    def test_opencv_5_without_cascade_api_returns_safe_fallback(self):
        with patch.dict("sys.modules", {"cv2": SimpleNamespace(__version__="5.1.0")}):
            track = asyncio.run(speaker_tracking.track_speaker(str(self.source), 0, 1.5, 320, 180))
        self.assertIsNone(track)

    def test_ass_caption_timing_safe_areas_and_animation(self):
        ass = rendering._caption_ass(
            [{"start": 0.4, "end": 1.0, "text": "A short highlighted phrase."}],
            0.25, 1.25, font_size=48, font_color="#FFFFFF", outline_color="#000000",
            manual_text="Custom text", canvas_width=1080, canvas_height=1920,
        )
        self.assertIn("PlayResX: 1080", ass)
        self.assertIn("PlayResY: 1920", ass)
        self.assertIn(",2,76,76,259,1", ass)  # centered lower caption in mobile safe area
        self.assertIn(",8,76,76,173,1", ass)  # custom text in upper safe area
        events = [line for line in ass.splitlines() if line.startswith("Dialogue:")]
        self.assertIn("0:00:00.15,0:00:00.75", events[0])
        self.assertGreaterEqual(events[0].count(r"\kf"), 4)
        self.assertIn(r"\fad(100,80)", events[0])
        self.assertIn(r"\t(0,160,\fscx100\fscy100)", events[0])
        self.assertIn("Custom text", events[-1])

    def test_vertical_and_original_renders_preserve_source_and_audio(self):
        original_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        vertical = self.root / "vertical.mp4"
        transcript_segments = [{"start": 0.1, "end": 1.2, "text": "A moving caption for testing."}]
        with patch.object(rendering, "TEMP_DIR", self.temp_dir):
            asyncio.run(rendering.render_clip(
                self.source, 0, 1.5, vertical, caption_segments=transcript_segments,
                subtitle_text="Custom subtitle", output_format="vertical",
            ))
            output_info = probe(vertical)
            video = next(s for s in output_info["streams"] if s["codec_type"] == "video")
            audio = next(s for s in output_info["streams"] if s["codec_type"] == "audio")
            self.assertEqual((video["width"], video["height"]), (1080, 1920))
            self.assertEqual(audio["codec_name"], "aac")
            self.assertFalse(list(self.temp_dir.glob("*.ass")))

            original = self.root / "original.mp4"
            asyncio.run(rendering.render_clip(
                self.source, 0, 1.5, original, output_format="original",
            ))
            original_info = probe(original)
            original_video = next(s for s in original_info["streams"] if s["codec_type"] == "video")
            original_audio = next(s for s in original_info["streams"] if s["codec_type"] == "audio")
            self.assertEqual((original_video["width"], original_video["height"]), (320, 180))
            self.assertEqual(original_audio["codec_name"], "aac")
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), original_hash)

    def test_tracking_render_uses_dynamic_crop_and_caption_pipeline(self):
        output = self.root / "tracked.mp4"
        trajectory = [
            {"time": 0.0, "x": 0.25, "y": 0.5},
            {"time": 1.0, "x": 0.75, "y": 0.5},
        ]
        with patch.object(rendering, "TEMP_DIR", self.temp_dir), patch.object(
            rendering, "track_speaker", new=AsyncMock(return_value=trajectory)
        ):
            asyncio.run(rendering.render_clip(
                self.source, 0, 1.5, output, speaker_tracking=True,
                caption_segments=[{"start": 0.1, "end": 1.3, "text": "Speaker follows action."}],
                subtitle_text="Custom subtitle remains",
            ))
        info = probe(output)
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
        self.assertEqual((video["width"], video["height"]), (1080, 1920))
        self.assertEqual(audio["codec_name"], "aac")
        self.assertFalse(list(self.temp_dir.glob("*.ass")))

    def test_tracking_unavailable_renders_with_safe_blurred_fallback(self):
        output = self.root / "fallback.mp4"
        with patch.object(rendering, "TEMP_DIR", self.temp_dir), patch.object(
            rendering, "track_speaker", new=AsyncMock(return_value=None)
        ) as tracker:
            asyncio.run(rendering.render_clip(
                self.source, 0, 1.5, output, speaker_tracking=True,
            ))
        tracker.assert_awaited_once()
        info = probe(output)
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual((video["width"], video["height"]), (1080, 1920))


if __name__ == "__main__":
    unittest.main()
