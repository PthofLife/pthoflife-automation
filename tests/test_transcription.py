import asyncio
import ctypes
import ctypes.util
import subprocess
import tempfile
import unittest
import types
from pathlib import Path
from unittest.mock import patch

from app import database, main, worker
from app.jobs import create_job, get_job, get_transcript
from app.pipeline import transcription


def make_speech_video(directory: Path) -> Path:
    flite_path = ctypes.util.find_library("flite")
    voice_path = ctypes.util.find_library("flite_cmu_us_slt")
    if not flite_path or not voice_path:
        raise unittest.SkipTest("Flite speech synthesizer is unavailable")
    flite = ctypes.CDLL(flite_path)
    voice_library = ctypes.CDLL(voice_path)
    flite.flite_init.argtypes = []
    flite.flite_init()
    voice_library.register_cmu_us_slt.argtypes = [ctypes.c_void_p]
    voice_library.register_cmu_us_slt.restype = ctypes.c_void_p
    voice = voice_library.register_cmu_us_slt(None)
    flite.flite_text_to_speech.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_char_p]
    flite.flite_text_to_speech.restype = ctypes.c_float
    speech = directory / "spoken.wav"
    flite.flite_text_to_speech(
        b"This short clip contains clear spoken words for transcription testing.",
        voice,
        str(speech).encode(),
    )
    video = directory / "speech-video.mp4"
    subprocess.run(
        [
            "/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24", "-i", str(speech),
            "-shortest", "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(video),
        ],
        check=True,
    )
    return video


class WhisperConfigurationTests(unittest.TestCase):
    def test_uses_cpu_int8_with_bounded_threads(self):
        calls = {}

        class FakeWhisperModel:
            def __init__(self, *args, **kwargs):
                calls["args"] = args
                calls["kwargs"] = kwargs

        old_model = transcription._model
        transcription._model = None
        try:
            with patch.dict("sys.modules", {"faster_whisper": types.SimpleNamespace(WhisperModel=FakeWhisperModel)}):
                transcription._get_model("base")
            self.assertEqual(calls["kwargs"]["device"], "cpu")
            self.assertEqual(calls["kwargs"]["compute_type"], "int8")
            self.assertEqual(calls["kwargs"]["cpu_threads"], 2)
            self.assertEqual(calls["kwargs"]["num_workers"], 1)
        finally:
            transcription._model = old_model


class SpeechTranscriptionPipelineTests(unittest.TestCase):
    def test_speech_video_creates_timestamped_transcript_in_sqlite(self):
        with tempfile.TemporaryDirectory(prefix="studio-transcript-test-") as directory:
            root = Path(directory)
            video = make_speech_video(root)
            database_path = root / "studio.sqlite3"
            upload_dir, export_dir, temp_dir = root / "uploads", root / "exports", root / "tmp"
            upload_dir.mkdir(); export_dir.mkdir(); temp_dir.mkdir()
            source = upload_dir / video.name
            source.write_bytes(video.read_bytes())
            duration = float(
                subprocess.check_output(
                    ["/usr/bin/ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(source)],
                    text=True,
                ).strip()
            )
            job_id = "66666666-6666-4666-8666-666666666666"
            job = {
                "id": job_id,
                "original_filename": "speech-video.mp4",
                "stored_filename": source.name,
                "file_size": source.stat().st_size,
                "status": "queued",
                "progress": 0,
                "message": "Waiting for processing",
                "created_at": "2026-01-01T00:00:00+00:00",
                "updated_at": "2026-01-01T00:00:00+00:00",
                "start_seconds": 0.0,
                "end_seconds": duration,
                "subtitle_text": "",
                "subtitle_font_size": 48,
                "subtitle_font_color": "#FFFFFF",
                "subtitle_outline_color": "#000000",
                "export_filename": None,
                "source_url": None,
                "source_key": None,
            }
            seen_audio = []

            def controlled_recognizer(audio_path, _model_size):
                # The input is a real WAV chunk extracted from the speech-bearing video.
                seen_audio.append(audio_path.stat().st_size)
                return ([{"start": 0.4, "end": 1.9, "text": "This short clip contains clear spoken words."}], "en")

            with (
                patch.object(database, "DATABASE_PATH", database_path),
                patch.object(worker, "UPLOAD_DIR", upload_dir),
                patch.object(worker, "EXPORT_DIR", export_dir),
                patch.object(worker, "TEMP_DIR", temp_dir),
                patch.object(transcription, "TEMP_DIR", temp_dir),
                patch.object(transcription, "_recognize_chunk", controlled_recognizer),
            ):
                database.initialize_database()
                create_job(job)
                asyncio.run(worker._process(job_id))
                transcript = get_transcript(job_id)
                completed_job = get_job(job_id)
                calls_before_skip = len(seen_audio)
                skipped = asyncio.run(worker._transcribe_job(completed_job, source, duration))
                self.assertFalse(skipped)
                self.assertEqual(len(seen_audio), calls_before_skip)
                with patch.object(main, "enqueue_transcription_retry", return_value=True):
                    retry = asyncio.run(main.retry_transcript(job_id))
                self.assertEqual(retry["status"], "pending")
                self.assertEqual(get_transcript(job_id)["status"], "pending")

            self.assertEqual(completed_job["status"], "completed")
            self.assertEqual(transcript["status"], "completed")
            self.assertEqual(transcript["language"], "en")
            self.assertEqual(transcript["full_text"], "This short clip contains clear spoken words.")
            self.assertEqual(len(transcript["segments"]), 1)
            self.assertEqual(transcript["segments"][0], {"start": 0.4, "end": 1.9, "text": "This short clip contains clear spoken words."})
            self.assertEqual(len(seen_audio), 1)
            self.assertGreater(seen_audio[0], 1000)
            exported = export_dir / completed_job["export_filename"]
            self.assertTrue(exported.is_file())

    def test_long_video_is_split_and_segment_offsets_advance(self):
        with tempfile.TemporaryDirectory(prefix="studio-long-transcript-") as directory:
            root = Path(directory)
            video = root / "long.mp4"
            subprocess.run(
                [
                    "/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=160x120:r=1",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000",
                    "-t", "61", "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video),
                ],
                check=True,
            )
            temp_dir = root / "tmp"
            temp_dir.mkdir()
            calls = []

            def controlled_recognizer(audio_path, _model_size):
                calls.append(audio_path.name)
                return ([{"start": 1.0, "end": 2.0, "text": f"chunk {len(calls)}"}], "en")

            with patch.object(transcription, "TEMP_DIR", temp_dir), patch.object(
                transcription, "_recognize_chunk", controlled_recognizer
            ):
                result = asyncio.run(
                    transcription.transcribe(
                        video,
                        duration_seconds=61,
                        chunk_seconds=60,
                    )
                )

            self.assertEqual(len(calls), 2)
            self.assertEqual([segment["text"] for segment in result["segments"]], ["chunk 1", "chunk 2"])
            self.assertAlmostEqual(result["segments"][0]["start"], 1.0, delta=0.02)
            self.assertGreater(result["segments"][1]["start"], 59.0)
            self.assertLess(result["segments"][1]["start"], 62.0)


if __name__ == "__main__":
    unittest.main()
