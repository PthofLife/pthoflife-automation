import json

import pytest

from app import database
from app.documentary import repository
from app.documentary.ideas import (
    CATEGORIES, TARGET_MARKETS, OpenAICompatibleIdeaProvider, generate_ideas,
)
from app.database import initialize_database


@pytest.fixture
def temporary_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "studio.sqlite3")
    initialize_database()
    return database.DATABASE_PATH


def test_generates_at_least_30_complete_category_balanced_ideas():
    ideas = generate_ideas()
    assert len(ideas) == 35
    assert {idea["category"] for idea in ideas} == set(CATEGORIES)
    assert all(idea["title"] and idea["description"] for idea in ideas)
    assert all(idea["audience_appeal"] and idea["suggested_hook"] for idea in ideas)
    assert all(idea["keywords"] for idea in ideas)
    counts = {category: sum(idea["category"] == category for idea in ideas) for category in CATEGORIES}
    assert set(counts.values()) == {5}


@pytest.mark.parametrize("count", [0, 29, 71, True])
def test_rejects_idea_counts_outside_supported_range(count):
    with pytest.raises(ValueError):
        generate_ideas(count)


def test_openai_compatible_provider_is_mocked_and_checks_response(monkeypatch):
    import io

    idea = generate_ideas(30)[0]
    response_body = json.dumps({"choices": [{"message": {"content": json.dumps({"ideas": [idea] * 30})}}]}).encode()
    captured = {}

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["authorization"] = request.get_header("Authorization")
        return FakeResponse(response_body)

    monkeypatch.setattr("app.documentary.ideas.urllib.request.urlopen", fake_urlopen)
    provider = OpenAICompatibleIdeaProvider("private-test-key", "https://example.invalid/v1", "test-model")
    generated = generate_ideas(30, provider=provider)
    assert len(generated) == 30
    assert captured == {
        "url": "https://example.invalid/v1/chat/completions",
        "authorization": "Bearer private-test-key",
    }


def test_saves_ideas_with_markets_and_review_status(temporary_database):
    project = repository.create_idea_batch(generate_ideas())
    assert project["status"] == "idea"
    assert project["stage"] == "idea_generation"
    assert project["target_runtime_minutes"] == 10
    assert len(project["ideas"]) == 35
    assert all(idea["status"] == "saved" for idea in project["ideas"])
    assert all(idea["target_markets"] == list(TARGET_MARKETS) for idea in project["ideas"])
    saved = repository.update_idea_status(project["ideas"][0]["id"], "approved")
    assert saved["status"] == "approved"
    assert repository.get_idea(saved["id"])["status"] == "approved"


def test_documentary_migration_preserves_existing_jobs(tmp_path, monkeypatch):
    db_path = tmp_path / "legacy.sqlite3"
    import sqlite3
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, original_filename TEXT NOT NULL, stored_filename TEXT NOT NULL, file_size INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'queued', progress INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
        conn.execute("INSERT INTO jobs VALUES ('legacy-id','old.mp4','old.mp4',42,'completed',100,'done','then','then')")
    monkeypatch.setattr(database, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)
    initialize_database()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT id, original_filename, status FROM jobs").fetchone() == ("legacy-id", "old.mp4", "completed")
        assert conn.execute("SELECT COUNT(*) FROM documentary_projects").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM documentary_ideas").fetchone()[0] == 0


def test_documentary_route_handlers_generate_and_review(temporary_database, monkeypatch):
    from app.documentary import api

    monkeypatch.setattr(api, "DOCUMENTARY_IDEA_PROVIDER", "local")
    response = api.generate_and_save_ideas(api.GenerateIdeasRequest(count=30))
    project = response["project"]
    assert len(project["ideas"]) == 30
    idea_id = project["ideas"][0]["id"]
    assert api.review_idea(idea_id, api.ReviewIdeaRequest(status="reviewing"))["idea"]["status"] == "reviewing"
    assert api.review_idea(idea_id, api.ReviewIdeaRequest(status="approved"))["idea"]["status"] == "approved"
    with pytest.raises(Exception) as invalid:
        api.review_idea(idea_id, api.ReviewIdeaRequest(status="invalid"))
    assert getattr(invalid.value, "status_code", None) == 422
    assert api.documentary_projects()["projects"][0]["id"] == project["id"]
    with pytest.raises(Exception) as missing:
        api.documentary_project("not-found")
    assert getattr(missing.value, "status_code", None) == 404
    assert "api_key" not in json.dumps(project).lower()
