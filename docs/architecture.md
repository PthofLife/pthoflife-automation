# Architecture

## System overview

YouTube Automation Studio is a local-first FastAPI application. The original workflow handles source videos and Shorts-style clips. Documentary projects and psychology ideas use a separate module and separate SQLite tables.

```text
Browser dashboard
  ├── Existing video/Shorts routes ──> app/jobs.py ──> jobs / transcripts / clip_suggestions
  │                                      └── worker.py ──> transcription + clip detection + FFmpeg
  └── Documentary routes ─────────────> app/documentary/api.py
                                         ├── ideas.py (local or configured provider)
                                         └── repository.py ──> documentary_projects / documentary_ideas
```

## Existing video workflow

- `app/main.py` defines the FastAPI application, existing upload/import and clip APIs, and dashboard route.
- `app/worker.py` processes video jobs through a serialized queue.
- `app/pipeline/url_import.py` validates and downloads supported sources.
- `app/pipeline/transcription.py` extracts chunked audio and transcribes with faster-whisper.
- `app/pipeline/clip_detection.py` finds candidate highlight ranges.
- `app/pipeline/rendering.py` renders exports using FFmpeg; `speaker_tracking.py` optionally assists vertical framing.
- `app/jobs.py` persists existing jobs, transcripts, and clip suggestions.

This path remains independent from documentary idea generation. The documentary module does not enqueue work on the video worker.

## Documentary foundation

- `app/documentary/api.py` exposes `/api/documentaries` routes.
- `app/documentary/ideas.py` defines categories, target markets, local idea seeds, the provider interface, and an optional OpenAI-compatible adapter.
- `app/documentary/repository.py` creates documentary projects, stores idea batches, loads them, and updates review status.
- `documentary_projects` records project title, target runtime, status, and current stage.
- `documentary_ideas` stores each idea’s required editorial fields, keywords, target markets, provider label, and review status.
- `app/database.py` creates these tables and indexes additively with `CREATE TABLE IF NOT EXISTS`; existing Shorts tables and records are not repurposed.

Each generated batch is represented as a documentary project in the idea-generation stage. Project runtime defaults to 10 minutes and is constrained to 8–15 minutes.

## Provider configuration and data flow

Local generation is selected by default and does not make network calls. To use the optional OpenAI-compatible adapter, configure:

- `DOCUMENTARY_IDEA_PROVIDER=openai_compatible`
- `DOCUMENTARY_IDEA_API_KEY`
- `DOCUMENTARY_IDEA_API_BASE_URL` (optional; defaults to the OpenAI API base URL)
- `DOCUMENTARY_IDEA_MODEL` (optional)

The key is read only by the server-side adapter. It is not stored in SQLite or returned to the browser. Provider calls happen only when a user requests idea generation while that provider is configured. The adapter validates response structure and idea categories before persistence.

## Current and future boundaries

The documentary workflow currently ends at idea review. Research, scriptwriting, scene planning, voiceover, footage, long-form FFmpeg assembly, subtitle generation, thumbnails, and publishing preparation are future modules. They should use distinct artifacts and replaceable provider interfaces. YouTube upload/publishing is not implemented and is outside the current scope.
