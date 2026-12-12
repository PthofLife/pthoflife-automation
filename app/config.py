import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = BASE_DIR / "storage" / "uploads"
EXPORT_DIR = BASE_DIR / "storage" / "exports"
TEMP_DIR = BASE_DIR / "storage" / "tmp"
URL_COOKIE_DIR = DATA_DIR / "url_cookies"
DATABASE_PATH = DATA_DIR / "studio.sqlite3"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024 * 1024  # 20 GiB
MAX_URL_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
MAX_URL_DURATION_SECONDS = 2 * 60 * 60  # 2 hours
MAX_URL_COOKIE_BYTES = 1024 * 1024  # 1 MiB Netscape browser export
TRANSCRIPTION_CHUNK_SECONDS = 5 * 60
WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL_SIZE", "base")
CHUNK_BYTES = 1024 * 1024

# Documentary generation is local by default. Provider credentials are read
# only by an explicitly selected provider adapter and are never serialized.
DOCUMENTARY_IDEA_PROVIDER = os.getenv("DOCUMENTARY_IDEA_PROVIDER", "local").strip().lower()
DOCUMENTARY_IDEA_API_KEY = os.getenv("DOCUMENTARY_IDEA_API_KEY", "")
DOCUMENTARY_IDEA_API_BASE_URL = os.getenv("DOCUMENTARY_IDEA_API_BASE_URL", "https://api.openai.com/v1").rstrip("/")
DOCUMENTARY_IDEA_MODEL = os.getenv("DOCUMENTARY_IDEA_MODEL", "gpt-4o-mini")

# Research provider configuration (optional)
DOCUMENTARY_RESEARCH_PROVIDER = os.getenv("DOCUMENTARY_RESEARCH_PROVIDER", "manual").strip().lower()
DOCUMENTARY_RESEARCH_API_KEY = os.getenv("DOCUMENTARY_RESEARCH_API_KEY", "")
DOCUMENTARY_RESEARCH_API_BASE_URL = os.getenv("DOCUMENTARY_RESEARCH_API_BASE_URL", "https://api.openai.com/v1").rstrip("/")
DOCUMENTARY_RESEARCH_MODEL = os.getenv("DOCUMENTARY_RESEARCH_MODEL", "gpt-4o-mini")

ALLOWED_VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
