# Project Status

**Project:** YouTube Automation Studio  
**Channel:** PthofLife  
**Niche:** Psychology and human behaviour  
**Audience markets:** USA, UK, Canada, Australia

## Current capabilities

### Existing video and Shorts workflow

- FastAPI dashboard for video upload and supported public URL import.
- Serialized worker queue with progress and error reporting.
- Chunked faster-whisper transcription with timestamped segments.
- Local clip suggestions, approval, and FFmpeg rendering.
- Optional subtitle burn-in, original-aspect output, and local face-aware vertical crop.
- SQLite persistence for jobs, transcripts, settings, and clip suggestions.

### Documentary foundation and psychology ideas

- Separate documentary project and idea tables, added through additive SQLite migrations.
- Documentary project records have an 8–15 minute target runtime (10 minutes by default).
- Generate 30–70 ideas per request; the dashboard generates 35 by default.
- Seven supported categories: Human Psychology, Human Behaviour, Social Psychology, Personality Psychology, Emotional Intelligence, Cognitive Biases, and Relationship Psychology.
- Each idea includes a title, description, category, audience appeal, suggested hook, keywords, and target markets.
- Ideas can be saved, marked for review, approved, or rejected.
- Local generation is the default and makes no external calls. An optional OpenAI-compatible provider is configurable through environment variables.

## Current capabilities (Updated)

### Documentary workflow progress

**Stage 1 — Foundation:** ✓ Completed  
**Stage 2 — Idea Generation:** ✓ Completed  
**Stage 3 — Research & Validation:** ✓ Completed  
**Stage 4 — Scriptwriting:** ✓ Completed  

#### Scriptwriting Features:
- Script generation from approved ideas with verified research
- Pydantic models for scripts, sections, and claims tracking
- OpenAI-compatible script provider interface
- Script revision support with version tracking
- Dashboard UI for script generation, viewing, and approval
- Status management: draft → pending_review → approved/rejected → archived
- Visual suggestions and target market analysis integrated
- Automated project stage progression

## Current limitations

- The documentary module currently covers project records, idea generation, research validation, and scriptwriting. It does not yet create scene plans, generate voiceovers, source footage, assemble long-form documentaries, create subtitles or thumbnails, or prepare YouTube metadata.
- Optional providers exist for idea generation and scriptwriting, but require explicit configuration.
- Publishing and YouTube channel integration are not implemented. Automatic publishing is explicitly out of scope.
- Configured providers have not been exercised against live services. No API keys are stored in the repository or returned by the app.

## Verification

The documentary code compiled and manual smoke checks covered local idea generation, persistence, review actions, migration preservation, and a mocked provider response. The pytest suite could not be run in the implementation environment because pytest was not installed and package installation could not reach PyPI. Run the project test suite after installing the test runner in a network-enabled environment.

## Data state at last implementation

The existing SQLite database retained its prior records after the documentary migration: 10 jobs, 8 transcripts, and 3 clip suggestions. Documentary tables were empty at the time of migration.
