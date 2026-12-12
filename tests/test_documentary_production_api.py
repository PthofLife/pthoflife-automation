"""Documentary API over ASGI: scripts, scenes, and the application endpoints.

Requests go through the real FastAPI router (path matching, body validation,
status codes, and JSON encoding) without a network.
"""
import uuid

import pytest

from app.documentary import api
from app.documentary.scriptwriting import ManualScriptProvider

BASE = "/api/documentaries"


def _approved_idea(client):
    project = client.post(f"{BASE}/ideas", {"count": 30}).json["project"]
    idea = project["ideas"][0]
    client.patch(f"{BASE}/ideas/{idea['id']}", {"status": "approved"})
    return project, idea


def _verified_research(client, idea, claim="A verified claim"):
    artifact = client.post(f"{BASE}/ideas/{idea['id']}/research/manual", {
        "claim": claim, "source_url": "https://example.org/study", "publisher": "Example Journal",
        "retrieval_date": "2026-12-01",
    })
    assert artifact.status_code == 201
    verified = client.patch(f"{BASE}/research/{artifact.json['artifact']['id']}", {"verification_status": "verified"})
    assert verified.status_code == 200
    return verified.json["artifact"]


def _approved_script(client, idea, **payload):
    """A script that is generated from one verified source and then approved."""
    _verified_research(client, idea)
    response = client.post(f"{BASE}/ideas/{idea['id']}/scripts", payload)
    assert response.status_code == 201, response.text
    script_id = response.json["script"]["id"]
    approved = client.patch(f"{BASE}/scripts/{script_id}", {"status": "approved", "approved_by": "editor"})
    assert approved.status_code == 200, approved.text
    return approved.json["script"]


def test_generate_script_requires_an_approved_idea_with_verified_research(client):
    project = client.post(f"{BASE}/ideas", {"count": 30}).json["project"]
    idea = project["ideas"][0]
    generate = f"{BASE}/ideas/{idea['id']}/scripts"

    assert client.post(generate, {}).status_code == 409  # idea not approved
    client.patch(f"{BASE}/ideas/{idea['id']}", {"status": "approved"})
    assert client.post(generate, {}).status_code == 409  # no verified research
    client.post(f"{BASE}/ideas/{idea['id']}/research/manual", {
        "claim": "Disputed claim", "source_url": "https://example.org/other", "retrieval_date": "2026-12-01",
    })
    assert client.post(generate, {}).status_code == 409  # research exists but is still pending
    assert client.post(f"{BASE}/ideas/{uuid.uuid4()}/scripts", {}).status_code == 404
    assert client.post(generate, {"target_duration_minutes": 30}).status_code == 422
    assert client.get(generate).status_code == 200 and client.get(generate).json == {"scripts": []}
    assert client.get(f"{BASE}/ideas/{uuid.uuid4()}/scripts").status_code == 404


def test_generate_and_review_scripts(client):
    project, idea = _approved_idea(client)
    research = _verified_research(client, idea)
    generate = f"{BASE}/ideas/{idea['id']}/scripts"

    created = client.post(generate, {"target_duration_minutes": 10})
    assert created.status_code == 201
    script = created.json["script"]
    # One response shape everywhere: JSON columns are decoded for clients
    assert script == client.get(f"{BASE}/scripts/{script['id']}").json["script"]
    assert script == client.get(generate).json["scripts"][0]
    assert isinstance(script["main_sections"], list) and script["main_sections"]
    assert script["main_sections"][0]["research_references"] == [research["id"]]
    assert [claim["research_artifact_id"] for claim in script["claims_sources"]] == [research["id"]]
    assert script["target_markets"] == ["USA", "UK", "Canada", "Australia"]
    assert not any(key.endswith("_json") for key in script)
    assert (script["status"], script["revision_number"], script["previous_script_id"]) == ("draft", 1, None)
    assert (script["approved_at"], script["approved_by"], script["provider"]) == (None, None, "manual")
    assert 8 <= script["estimated_runtime_minutes"] <= 15 and script["word_count"] > 0
    assert client.get(f"{BASE}/projects/{project['id']}").json["project"]["stage"] == "scriptwriting"

    # A revision points at an earlier script of the same idea
    assert client.post(generate, {"revision_of": str(uuid.uuid4())}).status_code == 422
    other = project["ideas"][1]
    client.patch(f"{BASE}/ideas/{other['id']}", {"status": "approved"})
    _verified_research(client, other, claim="Other claim")
    foreign = client.post(f"{BASE}/ideas/{other['id']}/scripts", {}).json["script"]
    assert client.post(generate, {"revision_of": foreign["id"]}).status_code == 422

    revision = client.post(generate, {"revision_of": script["id"]}).json["script"]
    assert (revision["revision_number"], revision["previous_script_id"]) == (2, script["id"])
    assert [item["revision_number"] for item in client.get(generate).json["scripts"]] == [2, 1]

    # Review: partial updates never wipe unrelated fields
    path = f"{BASE}/scripts/{script['id']}"
    notes_only = client.patch(path, {"notes": "Needs a stronger opening"})
    assert notes_only.status_code == 200
    assert (notes_only.json["script"]["status"], notes_only.json["script"]["notes"]) == ("draft", "Needs a stronger opening")

    reviewing = client.patch(path, {"status": "reviewing"})
    assert reviewing.json["script"]["status"] == "reviewing"
    assert reviewing.json["script"]["notes"] == "Needs a stronger opening"

    approved = client.patch(path, {"status": "approved", "approved_by": "editor"})
    assert approved.json["script"]["status"] == "approved"
    assert approved.json["script"]["approved_by"] == "editor" and approved.json["script"]["approved_at"]
    assert approved.json["script"]["notes"] == "Needs a stronger opening"
    assert client.get(f"{BASE}/projects/{project['id']}").json["project"]["stage"] == "production"

    again = client.patch(path, {"notes": "Final notes"})
    assert (again.json["script"]["approved_by"], again.json["script"]["status"]) == ("editor", "approved")

    archived = client.patch(path, {"status": "archived"})
    assert (archived.json["script"]["status"], archived.json["script"]["approved_by"]) == ("archived", "editor")
    assert archived.json["script"]["notes"] == "Final notes"
    assert [item["id"] for item in client.get(generate).json["scripts"]] == [revision["id"]]
    assert len(client.get(generate, include_archived="true").json["scripts"]) == 2

    rejected = client.patch(path, {"status": "rejected"})
    assert (rejected.json["script"]["status"], rejected.json["script"]["approved_at"]) == ("rejected", None)

    assert client.patch(path, {"status": "published"}).status_code == 422
    assert client.patch(path, {}).status_code == 422
    assert client.patch(path, {"approved_at": "2020-01-01T00:00:00Z"}).status_code == 422  # server-managed field
    assert client.patch(f"{BASE}/scripts/{uuid.uuid4()}", {"status": "draft"}).status_code == 404
    assert client.get(f"{BASE}/scripts/{uuid.uuid4()}").status_code == 404


def test_script_provider_failures_are_reported(client, monkeypatch):
    _, idea = _approved_idea(client)
    _verified_research(client, idea)
    generate = f"{BASE}/ideas/{idea['id']}/scripts"

    def broken():
        raise ValueError("not configured")

    monkeypatch.setattr(api, "create_script_provider", broken)
    assert client.post(generate, {}).status_code == 503

    class FailingProvider(ManualScriptProvider):
        def generate_script(self, **kwargs):
            raise RuntimeError("provider failed")

    monkeypatch.setattr(api, "create_script_provider", lambda: FailingProvider())
    response = client.post(generate, {})
    assert response.status_code == 502 and response.json["detail"] == "provider failed"
    assert client.get(generate).json == {"scripts": []}  # nothing was stored


def test_generate_scenes_for_an_approved_script(client):
    project, idea = _approved_idea(client)
    _verified_research(client, idea)
    response = client.post(f"{BASE}/ideas/{idea['id']}/scripts", {})
    script = response.json["script"]
    generate = f"{BASE}/scripts/{script['id']}/scenes"

    # Only approved scripts can be planned, and existing scenes are kept
    assert client.post(generate, {}).status_code == 409
    assert client.get(generate).json == {"scenes": [], "count": 0}
    client.patch(f"{BASE}/scripts/{script['id']}", {"status": "approved", "approved_by": "editor"})

    first = client.post(generate, {"target_total_duration": 300, "max_scenes": 4})
    assert first.status_code == 201, first.text
    scenes = first.json["scenes"]
    assert first.json["count"] == 4
    assert [scene["order_index"] for scene in scenes] == [0, 1, 2, 3]
    assert round(sum(scene["estimated_duration"] for scene in scenes), 6) == 300
    assert all(scene["script_id"] == script["id"] and scene["status"] == "planned" for scene in scenes)
    assert scenes[0]["visual_prompt"]["description"] and scenes[0]["stock_footage_keywords"]
    assert not any(key.endswith("_json") for key in scenes[0])
    assert client.get(generate).json["scenes"] == scenes

    second = client.post(generate, {"max_scenes": 2})
    assert second.status_code == 201 and second.json["count"] == 2
    assert client.get(generate).json["count"] == 6

    for invalid in ({"max_scenes": 0}, {"target_total_duration": 0}, {"target_total_duration": -5}, {"max_scenes": "ten"}):
        assert client.post(generate, invalid).status_code == 422
    assert client.post(f"{BASE}/scripts/{uuid.uuid4()}/scenes", {}).status_code == 404
    assert client.get(f"{BASE}/scripts/{uuid.uuid4()}/scenes").status_code == 404


def test_edit_and_lock_scenes(client):
    _, idea = _approved_idea(client)
    script = _approved_script(client, idea)
    scene = client.post(f"{BASE}/scripts/{script['id']}/scenes", {"max_scenes": 2}).json["scenes"][0]
    path = f"{BASE}/scenes/{scene['id']}"

    assert client.get(path).json["scene"] == scene
    updated = client.patch(path, {
        "title": "Cold open", "narration_text": "Narration text", "estimated_duration": 45, "start_time": 10,
    })
    assert updated.status_code == 200
    assert (updated.json["scene"]["title"], updated.json["scene"]["narration_text"]) == ("Cold open", "Narration text")
    assert (updated.json["scene"]["estimated_duration"], updated.json["scene"]["start_time"]) == (45.0, 10.0)
    assert updated.json["scene"]["status"] == "planned"  # not supplied, so kept

    assert client.patch(path, {"status": "ready_for_assembly"}).json["scene"]["status"] == "ready_for_assembly"
    assert client.patch(path, {"status": "filmed"}).status_code == 422
    assert client.patch(path, {"scene_type": "montage"}).status_code == 422
    assert client.patch(path, {"estimated_duration": 0}).status_code == 422
    assert client.patch(path, {}).status_code == 422
    assert client.patch(f"{BASE}/scenes/{uuid.uuid4()}", {"title": "x"}).status_code == 404

    # A locked scene refuses every other change, including new assets, until unlocked
    assert client.patch(path, {"is_locked": True}).json["scene"]["is_locked"] == 1
    locked = client.patch(path, {"title": "Edited"})
    assert locked.status_code == 409 and "Unlock" in locked.json["detail"]
    assert client.get(path).json["scene"]["title"] == "Cold open"
    assert client.patch(path, {"status": "archived"}).status_code == 409
    asset = client.post(f"{path}/assets", {"asset_type": "chart"})
    assert asset.status_code == 409
    assert client.patch(path, {"is_locked": False}).json["scene"]["is_locked"] == 0
    assert client.patch(path, {"title": "Edited"}).status_code == 200

    archived = client.patch(path, {"status": "archived"}).json["scene"]
    assert archived["status"] == "archived"
    listed = client.get(f"{BASE}/scripts/{script['id']}/scenes").json
    assert listed["count"] == 1 and scene["id"] not in {item["id"] for item in listed["scenes"]}
    assert client.get(f"{BASE}/scripts/{script['id']}/scenes", include_archived="true").json["count"] == 2


def test_scene_assets(client):
    _, idea = _approved_idea(client)
    script = _approved_script(client, idea)
    scenes = client.post(f"{BASE}/scripts/{script['id']}/scenes", {"max_scenes": 2}).json["scenes"]
    scene, other = scenes
    assets = f"{BASE}/scenes/{scene['id']}/assets"

    created = client.post(assets, {
        "asset_type": "stock_footage", "file_url": "https://example.org/clip.mp4",
        "stock_footage_keywords": ["hands", "desk"], "provider": "local", "estimated_duration": 12,
    })
    assert created.status_code == 201
    asset = created.json["asset"]
    assert (asset["scene_id"], asset["asset_type"], asset["is_approved"]) == (scene["id"], "stock_footage", 0)
    assert asset["stock_footage_keywords"] == ["hands", "desk"] and "stock_footage_keywords_json" not in asset
    assert client.get(f"{BASE}/assets/{asset['id']}").json["asset"] == asset
    assert client.get(assets).json == {"assets": [asset], "count": 1}

    bare = client.post(assets, {"asset_type": "chart"}).json["asset"]
    assert bare["stock_footage_keywords"] == []
    for invalid in ({"asset_type": "hologram"}, {}, {"asset_type": "chart", "estimated_duration": -1}):
        assert client.post(assets, invalid).status_code == 422
    assert client.post(f"{BASE}/scenes/{uuid.uuid4()}/assets", {"asset_type": "chart"}).status_code == 404
    assert client.get(f"{BASE}/scenes/{uuid.uuid4()}/assets").status_code == 404
    assert client.get(f"{BASE}/assets/{uuid.uuid4()}").status_code == 404

    path = f"{BASE}/assets/{asset['id']}"
    updated = client.patch(path, {"file_path": "/storage/clip.mp4", "approval_notes": "Sharp"})
    assert (updated.json["asset"]["file_path"], updated.json["asset"]["file_url"]) == ("/storage/clip.mp4", "https://example.org/clip.mp4")
    assert updated.json["asset"]["is_approved"] == 0
    assert client.patch(path, {"is_approved": False}).json["asset"]["is_approved"] == 0
    assert client.patch(path, {}).status_code == 422
    assert client.patch(path, {"scene_id": other["id"]}).status_code == 422
    assert client.patch(f"{BASE}/assets/{uuid.uuid4()}", {"file_path": "x"}).status_code == 404

    approved = client.post(f"{BASE}/assets/{asset['id']}/approve", params={"notes": "Looks right"})
    assert approved.status_code == 200
    assert (approved.json["asset"]["is_approved"], approved.json["asset"]["approval_notes"]) == (1, "Looks right")
    assert client.post(f"{BASE}/assets/{uuid.uuid4()}/approve").status_code == 404

    # The primary asset must belong to the scene
    foreign = client.post(f"{BASE}/scenes/{other['id']}/assets", {"asset_type": "chart"}).json["asset"]
    primary = f"{BASE}/scenes/{scene['id']}/primary-asset/"
    assert client.post(primary + foreign["id"]).status_code == 422
    assert client.get(f"{BASE}/scenes/{scene['id']}").json["scene"]["primary_asset_id"] is None
    assert client.post(primary + asset["id"]).json["scene"]["primary_asset_id"] == asset["id"]
    assert client.post(primary + str(uuid.uuid4())).status_code == 404
    assert client.post(f"{BASE}/scenes/{uuid.uuid4()}/primary-asset/{asset['id']}").status_code == 404


def test_application_endpoints(client):
    assert client.get("/health").json == {"status": "ok"}
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert dashboard.headers["content-type"].startswith("text/html")
    assert dashboard.text.startswith("<!doctype html>")
    _, idea = _approved_idea(client)
    _verified_research(client, idea)
    _approved_script(client, idea)
    started = client.post(f"{BASE}/projects", {
        "name": "Project", "description": "d", "idea_id": idea["id"], "priority": "high",
    })
    assert started.status_code == 201
    assert client.patch(f"{BASE}/projects/{started.json['project']['id']}/status", {"status": "paused"}).status_code == 200

    html = client.get("/").text
    assert idea["title"] in html and "Project" in html and "Paused" in html
    assert 'id="generate-scenes-btn-' in html
    # Existing video endpoints still answer alongside the documentary routes
    assert client.get("/api/jobs").json == {"jobs": []}
    assert client.get("/api/clips").json == {"suggestions": []}
    assert client.get(f"/api/jobs/{uuid.uuid4()}").status_code == 404
