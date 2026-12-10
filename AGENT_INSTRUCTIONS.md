# Agent Instructions

## Project boundaries

- Preserve the existing YouTube upload/import, transcription, clip suggestion, and Shorts rendering features.
- Build documentary production features under `app/documentary/` or other clearly separated modules.
- Use additive SQLite migrations. Do not repurpose existing `jobs`, `job_transcripts`, or `clip_suggestions` rows for documentary records.
- Keep each documentary stage independently reviewable and testable.
- Documentary runtime targets are 8–15 minutes. The idea-generation audience markets are USA, UK, Canada, and Australia.
- Automatic YouTube publishing is not implemented and must not be added without a new explicit user request.

## Providers and credentials

- Default to local, affordable behavior.
- Do not make paid or external provider calls unless the provider is explicitly configured and the user requests the operation.
- Read credentials from environment variables or a dedicated secret store. Never place keys in source control, database records, HTML, API responses, or logs.
- Keep provider integrations behind small interfaces so they can be replaced independently.
- Preserve a manual/local fallback when practical.

## Change and verification practices

- Inspect the current implementation before editing and identify reusable code.
- Avoid unrelated changes to the Shorts pipeline.
- Add focused tests for new functionality and migrations.
- Report what was tested and distinguish a test failure from a test runner or environment limitation.
- Update `PROJECT_STATUS.md`, `DEVELOPMENT_PLAN.md`, `CHANGELOG.md`, and `docs/architecture.md` when implementation changes materially affect them.
