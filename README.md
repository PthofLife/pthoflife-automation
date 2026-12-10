# YouTube Automation Studio

A local-first FastAPI dashboard for uploading videos, extracting vertical clips with FFmpeg, and tracking jobs in SQLite.

Project documentation: [current status](PROJECT_STATUS.md), [development plan](DEVELOPMENT_PLAN.md), [agent instructions](AGENT_INSTRUCTIONS.md), [changelog](CHANGELOG.md), and [architecture](docs/architecture.md).

## Requirements

- Python 3.10+
- FFmpeg 6.1.1 or newer at `/usr/bin/ffmpeg`, with `libx264`, AAC, `ffprobe`, and the `subtitles` filter available

## Install

From this directory, create an isolated environment and install the app dependencies:

```bash
cd /root/quip-data/youtube-automation
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Start

```bash
cd /root/quip-data/youtube-automation
source .venv/bin/activate
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. The server binds to loopback only. Do not change the bind address to `0.0.0.0` or expose this port publicly until authentication, HTTPS, upload limits, and deployment security are configured. For remote use, access it through an authenticated SSH tunnel or a secured reverse proxy.

The app creates `data/studio.sqlite3`, `storage/uploads/`, and `storage/exports/` on first startup. SQLite stores jobs, transcripts and timestamped transcript segments; source uploads remain intact, and completed clips are saved as MP4 exports. URL imports use yt-dlp for supported sources, with a 2 GiB download cap and a two-hour duration cap. Direct video links are streamed to disk with redirect validation and never use browser cookies. If a user is authorized to access a source that requires sign-in, the dashboard accepts a browser-exported Netscape cookies file; it is stored in a private directory with owner-only permissions and deleted after the download attempt. Cookies are never returned by the API or written to application logs. The app does not solve CAPTCHAs or bypass DRM, paywalls, authentication requirements, or platform restrictions.

## Current job lifecycle

New file uploads and URL imports are recorded with status `queued` and submitted to one serialized worker. Each video is transcribed before clip rendering with faster-whisper's multilingual `base` model on CPU using int8 quantization and two CPU threads. Audio is extracted to five-minute WAV chunks so long videos are not loaded into memory at once. The dashboard shows transcript text, detected language, timestamped segments, transcription progress and errors; completed transcripts are skipped unless a retry is requested. The dashboard also accepts clip start/end seconds and optional burned-in subtitles with configurable font size and colors. Upload inputs must use MP4, MOV, MKV, WebM, or AVI suffixes; URL imports accept direct supported file URLs and public yt-dlp sources. Private/local destinations and non-HTTP(S) URLs are rejected. The worker validates source duration with `ffprobe`. Exports use 1080×1920 H.264 video and AAC audio. FFmpeg is limited to two threads, and download/processing progress, errors, and download links appear in the dashboard.

Each Uvicorn process runs one video worker. Run a single application process to keep the queue single-slot across the app.

## Documentary idea foundation

The dashboard includes a separate **PthofLife documentary ideas** section. Generate at least 30 (35 by default) locally curated psychology ideas across Human Psychology, Human Behaviour, Social Psychology, Personality Psychology, Emotional Intelligence, Cognitive Biases, and Relationship Psychology. Ideas target viewers in the USA, UK, Canada, and Australia and can be marked for review, approved, or rejected. Each batch starts an independent documentary project with an 8–15 minute target runtime (10 minutes by default). This does not change the Shorts workflow.

The default provider is local and makes no external API calls. An optional OpenAI-compatible chat-completions provider can be selected with `DOCUMENTARY_IDEA_PROVIDER=openai_compatible`, `DOCUMENTARY_IDEA_API_KEY`, `DOCUMENTARY_IDEA_API_BASE_URL` (defaults to `https://api.openai.com/v1`), and `DOCUMENTARY_IDEA_MODEL` (defaults to `gpt-4o-mini`). The external provider is called only when a user submits an idea-generation request while it is configured. API keys are read from the environment and are never included in API responses. Provider usage may incur charges.

Documentary JSON endpoints: `POST /api/documentaries/ideas`, `GET /api/documentaries/projects`, `GET /api/documentaries/projects/{project_id}`, and `PATCH /api/documentaries/ideas/{idea_id}`. These use separate `documentary_projects` and `documentary_ideas` SQLite tables created through additive migrations.

Vertical jobs can optionally track the most prominent visible face using local OpenCV Haar detection. Analysis samples at most 900 low-resolution frames, one at a time, and smooths the crop path before rendering. When OpenCV is unavailable or the face track is too sparse, the renderer keeps the safe centered crop or blurred-background composition. This is visual face tracking rather than audio/video speaker diarization; it does not identify who is speaking from voice or lip synchronization. `opencv-python` 4.x is listed in requirements; the tracker uses only its headless image-processing APIs. Original-aspect exports bypass speaker tracking.
