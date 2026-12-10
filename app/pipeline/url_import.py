"""Public video URL validation and bounded downloads."""
import asyncio
import ipaddress
import mimetypes
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from app.config import (
    ALLOWED_VIDEO_SUFFIXES,
    CHUNK_BYTES,
    MAX_URL_DOWNLOAD_BYTES,
    MAX_URL_DURATION_SECONDS,
    MAX_URL_COOKIE_BYTES,
    URL_COOKIE_DIR,
    TEMP_DIR,
)


class VideoURLValidationError(ValueError):
    pass


class VideoDownloadError(RuntimeError):
    pass


class DownloadLimitError(VideoDownloadError):
    pass


class CookieFileError(ValueError):
    pass


def store_browser_cookies(job_id: str, data: bytes) -> Path:
    """Persist an explicitly uploaded Netscape cookie jar with owner-only access."""
    if len(data) > MAX_URL_COOKIE_BYTES:
        raise CookieFileError("Cookie export exceeds the 1 MiB limit.")
    try:
        contents = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CookieFileError("Upload a browser-exported Netscape cookies.txt file.") from exc
    header = "\n".join(contents.splitlines()[:10]).lower()
    if "netscape http cookie file" not in header and "http cookie file" not in header:
        raise CookieFileError("Upload a browser-exported Netscape cookies.txt file.")

    URL_COOKIE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    URL_COOKIE_DIR.chmod(0o700)
    path = URL_COOKIE_DIR / f"{job_id}.cookies.txt"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


def remove_browser_cookies(job_id: str) -> None:
    (URL_COOKIE_DIR / f"{job_id}.cookies.txt").unlink(missing_ok=True)


def browser_cookies_path(job_id: str) -> Path:
    return URL_COOKIE_DIR / f"{job_id}.cookies.txt"


def validate_video_url(value: str) -> str:
    """Return a normalized HTTP(S) URL after rejecting non-public destinations."""
    if not value or len(value) > 4096 or value != value.strip() or any(ord(c) < 32 for c in value):
        raise VideoURLValidationError("Enter a valid public video URL.")
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise VideoURLValidationError("The URL is malformed.") from exc
    if parsed.scheme.lower() not in {"http", "https"}:
        raise VideoURLValidationError("Only HTTP and HTTPS video URLs are supported.")
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise VideoURLValidationError("The URL must contain a public hostname and no credentials.")
    allowed_ports = {None, 80} if parsed.scheme.lower() == "http" else {None, 443}
    if port not in allowed_ports:
        raise VideoURLValidationError("Only standard HTTP and HTTPS ports are allowed.")

    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test")):
        raise VideoURLValidationError("Local and private network addresses are not allowed.")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(info[4][0].split("%", 1)[0])
                for info in socket.getaddrinfo(host, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            }
        except (OSError, ValueError) as exc:
            raise VideoURLValidationError("The video host could not be resolved publicly.") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise VideoURLValidationError("Local and private network addresses are not allowed.")

    netloc = host
    if ":" in host:
        netloc = f"[{host}]"
    if port is not None:
        netloc += f":{port}"
    return urllib.parse.urlunsplit((parsed.scheme.lower(), netloc, parsed.path or "/", parsed.query, ""))


def canonical_source_key(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port
    if (parsed.scheme.lower() == "https" and port == 443) or (parsed.scheme.lower() == "http" and port == 80):
        port = None
    netloc = f"[{host}]" if ":" in host else host
    if port:
        netloc += f":{port}"
    return urllib.parse.urlunsplit((parsed.scheme.lower(), netloc, parsed.path or "/", parsed.query, ""))


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        try:
            safe_url = validate_video_url(new_url)
        except VideoURLValidationError as exc:
            raise VideoURLValidationError(f"Unsafe redirect blocked: {exc}") from exc
        return super().redirect_request(request, response, code, message, headers, safe_url)


def _extension_from_response(url: str, content_type: str) -> str:
    suffix = Path(urllib.parse.urlsplit(url).path).suffix.lower()
    if suffix in ALLOWED_VIDEO_SUFFIXES:
        return suffix
    guessed = mimetypes.guess_extension(content_type.split(";", 1)[0].strip().lower()) or ""
    if guessed in ALLOWED_VIDEO_SUFFIXES:
        return guessed
    raise VideoDownloadError("The URL did not return a supported video file.")


def _download_direct(
    url: str,
    job_id: str,
    on_progress: Callable[[int], None],
) -> tuple[Path, str]:
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    request = urllib.request.Request(url, headers={"User-Agent": "YouTubeAutomationStudio/1.0"})
    try:
        with opener.open(request, timeout=30) as response:
            final_url = validate_video_url(response.geturl())
            content_type = response.headers.get("Content-Type", "")
            suffix = _extension_from_response(final_url, content_type)
            length_header = response.headers.get("Content-Length")
            if length_header and int(length_header) > MAX_URL_DOWNLOAD_BYTES:
                raise DownloadLimitError("Video exceeds the 2 GiB URL download limit.")
            partial = TEMP_DIR / f"url-{job_id}.part"
            total = 0
            try:
                with partial.open("xb") as output:
                    while chunk := response.read(CHUNK_BYTES):
                        total += len(chunk)
                        if total > MAX_URL_DOWNLOAD_BYTES:
                            raise DownloadLimitError("Video exceeds the 2 GiB URL download limit.")
                        output.write(chunk)
                        if length_header:
                            on_progress(min(49, int(total * 50 / int(length_header))))
                if total == 0:
                    raise VideoDownloadError("The video URL returned an empty file.")
                if not length_header:
                    on_progress(49)
                final = TEMP_DIR / f"url-{job_id}{suffix}"
                partial.replace(final)
                return final, urllib.parse.unquote(Path(urllib.parse.urlsplit(final_url).path).name) or f"video{suffix}"
            except Exception:
                partial.unlink(missing_ok=True)
                raise
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        if isinstance(exc, VideoDownloadError):
            raise
        raise VideoDownloadError(f"Could not download video URL: {exc}") from exc


def _download_extractor(
    url: str,
    job_id: str,
    on_progress: Callable[[int], None],
    cookies_path: Path | None = None,
) -> tuple[Path, str]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise VideoDownloadError("URL imports require yt-dlp. Install the app requirements and restart.") from exc

    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    output_template = str(TEMP_DIR / f"url-{job_id}.%(ext)s")

    downloaded_by_file: dict[str, int] = {}
    expected_by_file: dict[str, int] = {}

    def progress_hook(event: dict) -> None:
        if event.get("status") == "downloading":
            downloaded = int(event.get("downloaded_bytes") or 0)
            key = str(event.get("filename") or "video")
            downloaded_by_file[key] = max(downloaded_by_file.get(key, 0), downloaded)
            total_downloaded = sum(downloaded_by_file.values())
            if total_downloaded > MAX_URL_DOWNLOAD_BYTES:
                raise DownloadLimitError("Video exceeds the 2 GiB URL download limit.")
            total = event.get("total_bytes") or event.get("total_bytes_estimate")
            if total:
                expected_by_file[key] = max(expected_by_file.get(key, 0), int(total))
                expected_total = sum(expected_by_file.values())
                on_progress(min(49, int(total_downloaded * 50 / max(1, expected_total))))

    options = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "outtmpl": output_template,
        "max_filesize": MAX_URL_DOWNLOAD_BYTES,
        "socket_timeout": 30,
        "retries": 2,
        "fragment_retries": 2,
        "progress_hooks": [progress_hook],
        "format": "bestvideo*+bestaudio/best",
        "merge_output_format": "mp4",
        "overwrites": False,
    }
    if cookies_path is not None:
        options["cookiefile"] = str(cookies_path)
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=False)
            if not isinstance(info, dict) or info.get("_type") in {"playlist", "multi_video"}:
                raise VideoDownloadError("Playlist URLs are not supported; submit a single video URL.")
            duration = info.get("duration")
            if duration is not None and float(duration) > MAX_URL_DURATION_SECONDS:
                raise DownloadLimitError("Video exceeds the 2-hour URL import duration limit.")
            processed_info = downloader.process_ie_result(info, download=True) or info
            filename = processed_info.get("_filename") or downloader.prepare_filename(processed_info)
            candidate = Path(filename)
            if not candidate.is_file():
                candidates = [p for p in TEMP_DIR.glob(f"url-{job_id}.*") if p.suffix.lower() in ALLOWED_VIDEO_SUFFIXES]
                if len(candidates) != 1:
                    raise VideoDownloadError("The downloader did not produce a supported video file.")
                candidate = candidates[0]
            if candidate.resolve().parent != TEMP_DIR.resolve() or candidate.suffix.lower() not in ALLOWED_VIDEO_SUFFIXES:
                raise VideoDownloadError("The downloader returned an unexpected file.")
            if candidate.stat().st_size > MAX_URL_DOWNLOAD_BYTES:
                raise DownloadLimitError("Video exceeds the 2 GiB URL download limit.")
            on_progress(49)
            return candidate, f"{processed_info.get('title') or candidate.stem}{candidate.suffix}"
    except VideoDownloadError:
        raise
    except Exception as exc:
        message = _safe_extractor_error(exc, cookies_supplied=cookies_path is not None)
        raise VideoDownloadError(message) from None


def _safe_extractor_error(exc: Exception, *, cookies_supplied: bool) -> str:
    """Translate extractor failures to safe UI text without echoing URLs or secrets."""
    detail = str(exc).casefold()
    verification = any(token in detail for token in (
        "sign in to confirm you're not a bot",
        "sign in to confirm you’re not a bot",
        "confirm you're not a bot",
        "confirm you’re not a bot",
        "bot verification",
        "captcha",
    ))
    authentication = any(token in detail for token in (
        "authentication required", "login required", "sign in to access",
        "cookies are required", "this video is private", "members-only",
        "members only", "confirm your age", "http error 401",
    ))
    if verification or authentication:
        if cookies_supplied:
            return (
                "YouTube still requires verification or sign-in. The supplied browser cookies may be "
                "expired or lack access. If you are authorized, export a fresh Netscape cookies file "
                "from that browser session. CAPTCHA and access controls are not bypassed."
            )
        return (
            "YouTube requires verification or sign-in for this video. If you are authorized to view it, "
            "attach a browser-exported Netscape cookies file. CAPTCHA and access controls are not bypassed."
        )
    return (
        "Could not download this video. The source may be unsupported, unavailable, or restricted. "
        "The app does not bypass DRM, authentication, paywalls, or platform restrictions."
    )


async def download_video_url(
    url: str,
    job_id: str,
    on_progress: Callable[[int], None],
    cookies_path: Path | None = None,
) -> tuple[Path, str]:
    """Download a direct file or yt-dlp source, optionally using user cookies for yt-dlp."""
    safe_url = validate_video_url(url)
    path_suffix = Path(urllib.parse.urlsplit(safe_url).path).suffix.lower()
    if path_suffix in ALLOWED_VIDEO_SUFFIXES:
        return await asyncio.to_thread(_download_direct, safe_url, job_id, on_progress)
    return await asyncio.to_thread(_download_extractor, safe_url, job_id, on_progress, cookies_path)
