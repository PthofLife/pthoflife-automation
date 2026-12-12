# Development Plan

Develop the documentary workflow as modules with independent persistence, provider adapters, and reviewable outputs. Keep the existing upload, transcription, clip suggestion, and Shorts rendering paths working throughout.

## Completed

### Stage 1 — Documentary foundation

- Added independent documentary project and idea tables using additive migrations.
- Added project runtime, stage, and status fields.
- Added repository functions and documentary API routes.

### Stage 2 — Psychology idea generation and review

- Added local idea generation with 35 curated ideas across seven psychology categories and target markets USA, UK, Canada, and Australia.
- Added optional configurable OpenAI-compatible idea provider. Local generation is default; no external API is called unless configured and requested.
- Added dashboard controls to generate, review, approve, and reject ideas.
- Added focused tests. They still need to be executed in an environment with pytest installed.

## Remaining stages

### Stage 3 — Topic research and validation ✓

- Define a research artifact model for claims, source URLs, publisher, retrieval date, and verification notes.
- Add source-provider interfaces and a manual research path.
- Require evidence review before a topic is treated as validated; clearly flag unsupported or disputed claims.

### Stage 4 — Documentary scriptwriting ✓

- Generate sectioned scripts from approved ideas and reviewed research.
- Track revisions, estimated runtime, narration, and claim-to-source references.
- Keep scripts editable and require human approval before production.

### Stage 5 — Scene plans and visual prompts

- Produce editable, timed scenes linked to script sections.
- Store narration, visual intent, prompt, and footage requirements per scene.
- Permit selective scene regeneration without replacing approved material.

### Stage 6 — Voiceover and footage sourcing

- Add replaceable adapters for speech synthesis and properly licensed footage search.
- Record asset provenance and licensing metadata.
- Keep manual uploads and local files available as fallbacks.
- Do not invoke paid services until the user explicitly enables and requests them.

### Stage 7 — Long-form assembly and subtitles

- Build documentary timelines using FFmpeg while preserving the established Shorts renderer.
- Add narration/music mixing, scene transitions, subtitle generation, and export progress.
- Validate duration and output settings for 8–15 minute videos.

### Stage 8 — Thumbnail and publishing preparation

- Generate thumbnail concepts/assets and prepare title, description, chapters, tags, and a checklist.
- Keep publishing preparation separate from uploading.
- Automatic YouTube publishing remains out of scope unless explicitly authorized in a later request.

## Delivery guidance

- Use additive SQLite migrations and avoid changing existing job or clip semantics.
- Add module-focused tests for validation, persistence, provider adapters, and failure cases.
- Keep API credentials in environment configuration; never return them in API payloads or logs.
- Prefer local or low-cost approaches and require explicit configuration before external API calls.
