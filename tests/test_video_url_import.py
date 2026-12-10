import asyncio
import json
import subprocess
import sys
import tempfile
import types
import unittest
from fastapi import HTTPException
from pathlib import Path
from unittest.mock import patch

from app import database
from app.jobs import create_job, get_job, list_clip_suggestions
from app.pipeline import url_import
from app import worker
from app import main


class VideoURLValidationTests(unittest.TestCase):
    @patch("app.pipeline.url_import.socket.getaddrinfo")
    def test_valid_public_youtube_url_is_normalized(self, getaddrinfo):
        getaddrinfo.return_value = [(None, None, None, None, ("142.250.72.14", 443))]
        self.assertEqual(
            url_import.validate_video_url("HTTPS://WWW.YouTube.com/watch?v=abc#time"),
            "https://www.youtube.com/watch?v=abc",
        )

    def test_rejects_invalid_protocol_localhost_and_private_addresses(self):
        for value in (
            "file:///etc/passwd",
            "http://localhost/video.mp4",
            "http://127.0.0.1/video.mp4",
            "http://192.168.1.10/video.mp4",
            "http://user:pass@example.com/video.mp4",
            "http://example.com:8080/video.mp4",
            "not a URL",
        ):
            with self.subTest(value=value), self.assertRaises(url_import.VideoURLValidationError):
                url_import.validate_video_url(value)

    @patch("app.pipeline.url_import.socket.getaddrinfo")
    def test_rejects_hostnames_that_resolve_to_private_addresses(self, getaddrinfo):
        getaddrinfo.return_value = [(None, None, None, None, ("10.0.0.7", 443))]
        with self.assertRaises(url_import.VideoURLValidationError):
            url_import.validate_video_url("https://media.example/video")

    def test_download_failure_is_reported_without_authentication(self):
        class BrokenYoutubeDL:
            last_options = None

            def __init__(self, options):
                self.options = options
                type(self).last_options = options

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, _url, download=False):
                raise RuntimeError("HTTP Error 403: video unavailable")

        fake_module = types.SimpleNamespace(YoutubeDL=BrokenYoutubeDL)
        with patch.dict(sys.modules, {"yt_dlp": fake_module}):
            with self.assertRaisesRegex(url_import.VideoDownloadError, "Could not download this video"):
                url_import._download_extractor("https://video.example/watch/123", "job", lambda _p: None)
        self.assertNotIn("cookiefile", BrokenYoutubeDL.last_options)
        self.assertNotIn("cookiesfrombrowser", BrokenYoutubeDL.last_options)

    def test_bot_verification_error_explains_authorized_cookie_option(self):
        class BotCheckYoutubeDL:
            def __init__(self, _options): pass
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def extract_info(self, _url, download=False):
                raise RuntimeError("Sign in to confirm you're not a bot")

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(url_import, "TEMP_DIR", Path(directory)), \
             patch.dict(sys.modules, {"yt_dlp": types.SimpleNamespace(YoutubeDL=BotCheckYoutubeDL)}):
            with self.assertRaises(url_import.VideoDownloadError) as error:
                url_import._download_extractor("https://youtube.example/watch?v=1", "job", lambda _p: None)
        self.assertIn("requires verification or sign-in", str(error.exception))
        self.assertIn("attach a browser-exported Netscape cookies file", str(error.exception))
        self.assertIn("CAPTCHA", str(error.exception))

    def test_authentication_error_without_cookies_is_clear(self):
        error = url_import._safe_extractor_error(RuntimeError("Login required"), cookies_supplied=False)
        self.assertIn("If you are authorized to view it", error)
        self.assertNotIn("Login required", error)

    def test_error_reporting_does_not_echo_signed_url_or_cookie_data(self):
        secret = "SESSION_COOKIE_SUPER_SECRET"
        error = url_import._safe_extractor_error(
            RuntimeError(f"Sign in to confirm you're not a bot https://youtube.example/watch?token={secret} {secret}"),
            cookies_supplied=True,
        )
        self.assertNotIn(secret, error)
        self.assertNotIn("token=", error)
        self.assertIn("cookies may be expired", error)

    def test_cookie_file_is_restricted_and_successful_extractor_uses_it(self):
        contents = b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\ttest-value\n"

        class SuccessfulYoutubeDL:
            last_options = None
            def __init__(self, options):
                self.options = options
                type(self).last_options = options
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def extract_info(self, _url, download=False): return {"duration": 5, "title": "sample"}
            def process_ie_result(self, info, download=True):
                destination = Path(self.options["outtmpl"].replace("%(ext)s", "mp4"))
                destination.write_bytes(b"downloaded video")
                return {**info, "_filename": str(destination)}

        with tempfile.TemporaryDirectory(prefix="studio-cookie-test-") as directory:
            root = Path(directory)
            with patch.object(url_import, "URL_COOKIE_DIR", root / "private"), patch.object(url_import, "TEMP_DIR", root / "tmp"):
                cookie_path = url_import.store_browser_cookies("abc123", contents)
                with patch.dict(sys.modules, {"yt_dlp": types.SimpleNamespace(YoutubeDL=SuccessfulYoutubeDL)}):
                    path, name = url_import._download_extractor(
                        "https://youtube.example/watch?v=1", "abc123", lambda _p: None, cookie_path
                    )
                self.assertEqual(path.read_bytes(), b"downloaded video")
                self.assertEqual(name, "sample.mp4")
                self.assertEqual(SuccessfulYoutubeDL.last_options["cookiefile"], str(cookie_path))
                self.assertEqual(cookie_path.read_bytes(), contents)
                self.assertEqual(cookie_path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(cookie_path.parent.stat().st_mode & 0o777, 0o700)
                url_import.remove_browser_cookies("abc123")
                self.assertFalse(cookie_path.exists())

    def test_direct_file_path_ignores_optional_cookie_file(self):
        cookie_path = Path("/not-used/cookies.txt")
        async def immediate_to_thread(function, *args):
            return function(*args)
        with patch.object(url_import, "validate_video_url", return_value="https://media.example/video.mp4"), \
             patch.object(url_import, "_download_direct", return_value=(Path("video.mp4"), "video.mp4")) as direct, \
             patch.object(url_import.asyncio, "to_thread", side_effect=immediate_to_thread):
            asyncio.run(url_import.download_video_url(
                "https://media.example/video.mp4", "job", lambda _p: None, cookie_path
            ))
        direct.assert_called_once()


class URLImportEndpointTests(unittest.TestCase):
    def test_authorized_cookie_upload_is_private_and_never_returned(self):
        class MemoryCookieUpload:
            filename = "session-export.txt"
            def __init__(self):
                self.data = b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tprivate-cookie-value\n"
                self.closed = False
            async def read(self, _size): return self.data
            async def close(self): self.closed = True

        with tempfile.TemporaryDirectory(prefix="studio-url-cookie-api-") as directory:
            root = Path(directory)
            cookie_upload = MemoryCookieUpload()
            safe_url = "https://www.youtube.com/watch?v=authorized"
            with (
                patch.object(database, "DATABASE_PATH", root / "studio.sqlite3"),
                patch.object(url_import, "URL_COOKIE_DIR", root / "private-cookies"),
                patch.object(main, "validate_video_url", return_value=safe_url),
                patch.object(main, "enqueue_job"),
            ):
                database.initialize_database()
                response = asyncio.run(main.import_video_url(
                    safe_url, 0, 20, "", 48, "#FFFFFF", "#000000",
                    "vertical", True, cookie_upload,
                ))
                job = response["job"]
                cookie_path = root / "private-cookies" / f"{job['id']}.cookies.txt"
                serialized = json.dumps(response)
                self.assertTrue(cookie_upload.closed)
                self.assertTrue(cookie_path.is_file())
                self.assertEqual(cookie_path.stat().st_mode & 0o777, 0o600)
                self.assertNotIn("private-cookie-value", serialized)
                self.assertNotIn("session-export.txt", serialized)
                self.assertNotIn("source_url", job)
                self.assertNotIn("source_key", job)

    def test_duplicate_url_reuses_existing_job(self):
        with tempfile.TemporaryDirectory(prefix="studio-url-db-") as directory:
            with patch.object(database, "DATABASE_PATH", Path(directory) / "studio.sqlite3"):
                database.initialize_database()
                safe_url = "https://www.youtube.com/watch?v=public-video"
                with patch.object(main, "validate_video_url", return_value=safe_url), patch.object(main, "enqueue_job") as enqueue:
                    args = (safe_url, 0, 20, "", 48, "#FFFFFF", "#000000")
                    first = asyncio.run(main.import_video_url(*args))
                    second = asyncio.run(main.import_video_url(*args))
                self.assertFalse(first["duplicate"])
                self.assertEqual(second.status_code, 200)
                duplicate_job = json.loads(second.body)["job"]
                self.assertEqual(duplicate_job["id"], first["job"]["id"])
                self.assertNotIn("source_url", duplicate_job)
                self.assertEqual(enqueue.call_count, 1)

    def test_endpoint_rejects_invalid_url(self):
        with patch.object(main, "validate_video_url", side_effect=url_import.VideoURLValidationError("Bad URL")):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(main.import_video_url("http://127.0.0.1/video.mp4", 0, 10))
        self.assertEqual(error.exception.status_code, 422)

    def test_existing_file_upload_still_creates_queued_job(self):
        class MemoryUpload:
            filename = "existing.mp4"

            def __init__(self):
                self.data = b"existing upload bytes"

            async def read(self, _size):
                data, self.data = self.data, b""
                return data

            async def close(self):
                return None

        with tempfile.TemporaryDirectory(prefix="studio-upload-test-") as directory:
            root = Path(directory)
            (root / "uploads").mkdir()
            with (
                patch.object(database, "DATABASE_PATH", root / "studio.sqlite3"),
                patch.object(main, "UPLOAD_DIR", root / "uploads"),
                patch.object(main, "enqueue_job"),
            ):
                database.initialize_database()
                response = asyncio.run(
                    main.upload_video(MemoryUpload(), 0, 3, "", 48, "#FFFFFF", "#000000")
                )
                row = get_job(response["job"]["id"])
                self.assertEqual(row["status"], "queued")
                self.assertIsNone(row["source_url"])
                self.assertTrue((root / "uploads" / row["stored_filename"]).is_file())


class SuccessfulURLProcessingTests(unittest.TestCase):
    def test_downloaded_video_enters_existing_ffmpeg_pipeline(self):
        with tempfile.TemporaryDirectory(prefix="studio-url-test-") as directory:
            root = Path(directory)
            database_path = root / "studio.sqlite3"
            upload_dir, export_dir, temp_dir = root / "uploads", root / "exports", root / "tmp"
            upload_dir.mkdir(); export_dir.mkdir(); temp_dir.mkdir()
            synthetic = root / "synthetic.mp4"
            subprocess.run(
                [
                    "/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
                    "-t", "4", "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(synthetic),
                ],
                check=True,
            )
            job_id = "55555555-5555-4555-8555-555555555555"
            job = {
                "id": job_id,
                "original_filename": "media.example",
                "stored_filename": f"{job_id}.pending",
                "file_size": 0,
                "status": "queued",
                "progress": 0,
                "message": "Waiting to download video",
                "created_at": "2026-01-01T00:00:00+00:00",
                "updated_at": "2026-01-01T00:00:00+00:00",
                "start_seconds": 0.5,
                "end_seconds": 3.5,
                "subtitle_text": "URL test",
                "subtitle_font_size": 36,
                "subtitle_font_color": "#FFFFFF",
                "subtitle_outline_color": "#000000",
                "export_filename": None,
                "source_url": "https://media.example/synthetic.mp4",
                "source_key": "https://media.example/synthetic.mp4",
            }

            async def fake_download(_url, _job_id, on_progress, _cookies_path=None):
                on_progress(25)
                return synthetic, "synthetic.mp4"

            async def fake_transcribe(_source, *, duration_seconds, on_progress, model_size):
                on_progress(100)
                segment = {"start": 0.5, "end": 3.5, "text": "A complete example story."}
                return {"text": segment["text"], "segments": [segment], "language": "en", "model": model_size}

            with (
                patch.object(database, "DATABASE_PATH", database_path),
                patch.object(worker, "UPLOAD_DIR", upload_dir),
                patch.object(worker, "EXPORT_DIR", export_dir),
                patch.object(worker, "TEMP_DIR", temp_dir),
                patch("app.pipeline.rendering.TEMP_DIR", temp_dir),
                patch.object(worker, "download_video_url", fake_download),
                patch.object(worker, "transcribe", fake_transcribe),
            ):
                database.initialize_database()
                create_job(job)
                asyncio.run(worker._process(job_id))
                completed = get_job(job_id)
                self.assertEqual(completed["status"], "completed")
                self.assertEqual(completed["progress"], 100)
                suggestions = list_clip_suggestions(job_id)
                self.assertEqual(len(suggestions), 1)
                self.assertEqual(suggestions[0]["transcript_text"], "A complete example story.")
                self.assertEqual(suggestions[0]["status"], "suggested")
                exported = export_dir / completed["export_filename"]
                self.assertTrue(exported.is_file())
                self.assertTrue((upload_dir / completed["stored_filename"]).is_file())
                metadata = json.loads(
                    subprocess.check_output(
                        [
                            "/usr/bin/ffprobe", "-v", "error", "-show_entries",
                            "stream=codec_type,codec_name,width,height", "-show_entries",
                            "format=duration", "-of", "json", str(exported),
                        ]
                    )
                )
                self.assertTrue(
                    any(stream.get("codec_name") == "h264" and stream.get("width") == 1080 and stream.get("height") == 1920 for stream in metadata["streams"])
                )
                self.assertTrue(
                    any(stream.get("codec_type") == "audio" and stream.get("codec_name") == "aac" for stream in metadata["streams"])
                )


if __name__ == "__main__":
    unittest.main()
