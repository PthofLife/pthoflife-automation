# Changelog

## Unreleased

### Added

- Documentary project and idea persistence using additive SQLite tables.
- Local psychology idea generation for seven channel categories, with USA, UK, Canada, and Australia audience targeting.
- Optional configurable OpenAI-compatible idea generation provider; local generation remains the default.
- Documentary ideas dashboard actions for review, approval, and rejection.
- Documentary API routes for idea generation and project/idea review.
- Focused tests for generation, persistence, migration preservation, review handling, routes, and the mocked provider adapter.
- Project status, development plan, agent instructions, and architecture documentation.

### Preserved

- Existing video upload/import, transcription, clip suggestions, and Shorts rendering features.

### Not included

- Research automation, documentary scriptwriting, voiceover, footage sourcing, long-form assembly, subtitles, thumbnails, and YouTube publishing.
- Live external-provider verification. The pytest suite was not run because pytest was unavailable and package installation could not access PyPI.
