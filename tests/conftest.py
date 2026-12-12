"""Shared fixtures for the test suite.

The environment has no HTTP client library, so tests call the ASGI application
directly. That exercises real routing, validation, and serialization without a
network or extra packages.
"""
import asyncio
import json
import sqlite3
from urllib.parse import urlencode

import pytest

from app import database
from app.database import initialize_database

# The documentary schema that was deployed before this repair (recovery snapshot
# of 2026-12-12, taken from sqlite_master). Re-indented only; the tokens are the
# ones the live database holds. `documentary_scripts` here is the shape created
# by the original hand-written migration script.
LEGACY_DOCUMENTARY_DDL = """
CREATE TABLE documentary_ideas (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES documentary_projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN (
    'Human Psychology', 'Human Behaviour', 'Social Psychology',
    'Personality Psychology', 'Emotional Intelligence',
    'Cognitive Biases', 'Relationship Psychology'
    )),
    audience_appeal TEXT NOT NULL,
    suggested_hook TEXT NOT NULL,
    keywords_json TEXT NOT NULL DEFAULT '[]',
    target_markets_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'saved'
    CHECK (status IN ('saved', 'reviewing', 'approved', 'rejected')),
    provider TEXT NOT NULL DEFAULT 'local',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    );

CREATE TABLE documentary_projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    target_runtime_minutes INTEGER NOT NULL DEFAULT 10
    CHECK (target_runtime_minutes BETWEEN 8 AND 15),
    status TEXT NOT NULL DEFAULT 'idea'
    CHECK (status IN ('idea', 'research', 'script', 'production', 'review', 'complete', 'archived')),
    stage TEXT NOT NULL DEFAULT 'idea_generation',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    );

CREATE TABLE documentary_research (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL REFERENCES documentary_ideas(id) ON DELETE CASCADE,
    claim TEXT NOT NULL,
    source_url TEXT NOT NULL,
    publisher TEXT,
    retrieval_date TEXT NOT NULL,
    verification_status TEXT NOT NULL DEFAULT 'pending'
    CHECK (verification_status IN ('pending', 'verified', 'disputed', 'unsupported')),
    verification_notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    );

CREATE TABLE documentary_scripts (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL REFERENCES documentary_ideas(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    hook TEXT NOT NULL,
    introduction TEXT NOT NULL,
    main_sections_json TEXT NOT NULL,
    conclusion TEXT NOT NULL,
    estimated_runtime_minutes INTEGER NOT NULL,
    word_count INTEGER NOT NULL,
    target_markets_json TEXT NOT NULL,
    claims_sources_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft', 'reviewing', 'approved', 'rejected', 'archived')),
    provider TEXT NOT NULL,
    provider_model TEXT,
    generated_at TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT,
    revision_number INTEGER NOT NULL DEFAULT 1,
    previous_script_id TEXT REFERENCES documentary_scripts(id),
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    );

CREATE INDEX idx_documentary_ideas_project
    ON documentary_ideas(project_id, created_at);

CREATE INDEX idx_documentary_ideas_status
    ON documentary_ideas(status, updated_at DESC);

CREATE INDEX idx_documentary_projects_updated
    ON documentary_projects(updated_at DESC);

CREATE INDEX idx_documentary_research_idea
    ON documentary_research(idea_id, created_at DESC);

CREATE INDEX idx_documentary_research_status
    ON documentary_research(verification_status, updated_at DESC);

CREATE INDEX idx_documentary_scripts_idea
    ON documentary_scripts(idea_id, revision_number DESC);

CREATE INDEX idx_documentary_scripts_revision
    ON documentary_scripts(previous_script_id);

CREATE INDEX idx_documentary_scripts_status
    ON documentary_scripts(status, generated_at DESC);
"""

LEGACY_OBJECTS = [('documentary_ideas', 'documentary_ideas'), ('documentary_projects', 'documentary_projects'), ('documentary_research', 'documentary_research'), ('documentary_scripts', 'documentary_scripts'), ('documentary_ideas', 'idx_documentary_ideas_project'), ('documentary_ideas', 'idx_documentary_ideas_status'), ('documentary_projects', 'idx_documentary_projects_updated'), ('documentary_research', 'idx_documentary_research_idea'), ('documentary_research', 'idx_documentary_research_status'), ('documentary_scripts', 'idx_documentary_scripts_idea'), ('documentary_scripts', 'idx_documentary_scripts_revision'), ('documentary_scripts', 'idx_documentary_scripts_status')]

DOCUMENTARY_TABLES = (
    "documentary_scene_assets", "documentary_scenes", "documentary_scripts",
    "documentary_research", "documentary_ideas", "documentary_projects",
)


class Response:
    def __init__(self, status, headers, body):
        self.status_code = status
        self.headers = headers
        self.body = body

    @property
    def json(self):
        return json.loads(self.body)

    @property
    def text(self):
        return self.body.decode()


class ASGIClient:
    """Minimal HTTP client that sends requests straight to the ASGI application."""

    def __init__(self, app):
        self.app = app

    def request(self, method, path, json_body=None, params=None, **extra):
        body = b"" if json_body is None else json.dumps(json_body).encode()
        query = urlencode({**(params or {}), **extra}).encode()
        headers = [(b"host", b"testserver"), (b"content-type", b"application/json"),
                   (b"content-length", str(len(body)).encode())]
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": method, "scheme": "http", "path": path,
            "raw_path": path.encode(), "query_string": query, "root_path": "",
            "headers": headers, "client": ("testclient", 50000), "server": ("testserver", 80),
        }
        return asyncio.run(self._send(scope, body))

    async def _send(self, scope, body):
        messages = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        await self.app(scope, receive, send)
        start = next(message for message in messages if message["type"] == "http.response.start")
        content = b"".join(message.get("body", b"") for message in messages
                           if message["type"] == "http.response.body")
        headers = {key.decode(): value.decode() for key, value in start["headers"]}
        return Response(start["status"], headers, content)

    def get(self, path, params=None, **extra):
        return self.request("GET", path, params=params, **extra)

    def post(self, path, json_body=None, params=None, **extra):
        return self.request("POST", path, json_body=json_body, params=params, **extra)

    def patch(self, path, json_body=None, params=None, **extra):
        return self.request("PATCH", path, json_body=json_body, params=params, **extra)

    def delete(self, path, params=None, **extra):
        return self.request("DELETE", path, params=params, **extra)


def _use_database(monkeypatch, path):
    monkeypatch.setattr(database, "DATA_DIR", path.parent)
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    return path


@pytest.fixture
def temporary_database(tmp_path, monkeypatch):
    """An empty database with the current schema."""
    _use_database(monkeypatch, tmp_path / "studio.sqlite3")
    initialize_database()
    return database.DATABASE_PATH


def _install_legacy_documentary_schema(path, tables):
    """Replace the current documentary tables with their deployed predecessors."""
    statements = []
    for statement in LEGACY_DOCUMENTARY_DDL.split("\n\n"):
        tokens = statement.split()
        if tokens[1] == "TABLE":
            belongs = tokens[2] in tables
        else:  # CREATE INDEX ... ON <table>(...)
            belongs = statement.split(" ON ", 1)[1].split()[0].split("(")[0] in tables
        if belongs:
            statements.append(statement)
    expected = sum(1 for name, _ in LEGACY_OBJECTS if name in tables)
    assert len(statements) == expected, "legacy fixture must recreate every deployed object"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys = OFF")
        for table in DOCUMENTARY_TABLES:
            db.execute(f"DROP TABLE IF EXISTS {table}")
        db.executescript("\n\n".join(statements))


@pytest.fixture
def legacy_database(tmp_path, monkeypatch):
    """A database carrying the documentary schema as deployed before this repair."""
    path = _use_database(monkeypatch, tmp_path / "studio.sqlite3")
    initialize_database()
    _install_legacy_documentary_schema(path, DOCUMENTARY_TABLES)
    return path


@pytest.fixture
def idea_only_database(tmp_path, monkeypatch):
    """A database from before research, scripts, and scenes existed (commit 6957941)."""
    path = _use_database(monkeypatch, tmp_path / "studio.sqlite3")
    initialize_database()
    _install_legacy_documentary_schema(path, ("documentary_projects", "documentary_ideas"))
    return path


@pytest.fixture
def client(temporary_database):
    from app.main import app

    return ASGIClient(app)
