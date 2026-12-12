"""Documentary API over ASGI: ideas, projects, and research.

Requests go through the real FastAPI router (path matching, body validation,
status codes, and JSON encoding) without a network.
"""
import uuid

import pytest

from app.documentary import api
from app.documentary.research import ResearchArtifact

BASE = "/api/documentaries"


def _error(response):
    return response.json["detail"]


def _approved_idea(client):
    project = client.post(f"{BASE}/ideas", {"count": 30})
    assert project.status_code == 201
    idea = project.json["project"]["ideas"][0]
    assert client.patch(f"{BASE}/ideas/{idea['id']}", {"status": "approved"}).status_code == 200
    return project.json["project"], idea


def _start_project(client, idea, **overrides):
    body = {"name": "Hidden biases", "description": "A documentary", "idea_id": idea["id"], **overrides}
    response = client.post(f"{BASE}/projects", body)
    assert response.status_code == 201, response.text
    return response.json["project"]


def test_idea_endpoints(client):
    response = client.post(f"{BASE}/ideas")  # no body: the documented default of 35 ideas
    assert response.status_code == 201
    assert len(response.json["project"]["ideas"]) == 35
    assert "api_key" not in response.text.lower()

    assert client.post(f"{BASE}/ideas", {"count": 20}).status_code == 422
    assert client.post(f"{BASE}/ideas", {"count": "many"}).status_code == 422

    idea_id = response.json["project"]["ideas"][0]["id"]
    assert client.patch(f"{BASE}/ideas/{idea_id}", {"status": "reviewing"}).json["idea"]["status"] == "reviewing"
    assert client.patch(f"{BASE}/ideas/{idea_id}", {"status": "archived"}).status_code == 422
    assert client.patch(f"{BASE}/ideas/{uuid.uuid4()}", {"status": "approved"}).status_code == 404

    listed = client.get(f"{BASE}/projects").json["projects"]
    assert [project["id"] for project in listed] == [response.json["project"]["id"]]
    assert client.get(f"{BASE}/projects/{uuid.uuid4()}").status_code == 404
    assert client.get(f"{BASE}/no-such-route").status_code == 404


def test_start_project_for_an_idea(client):
    batch, idea = _approved_idea(client)
    missing = {"name": "N", "description": "d", "idea_id": str(uuid.uuid4())}
    assert client.post(f"{BASE}/projects", missing).status_code == 404

    for invalid in (
        {}, {"description": "d", "idea_id": idea["id"]}, {"name": "   ", "description": "d", "idea_id": idea["id"]},
        {"name": "N", "description": " ", "idea_id": idea["id"]}, {"name": "N", "description": "d", "idea_id": ""},
        {"name": "N", "description": "d", "idea_id": idea["id"], "target_runtime_minutes": 20},
        {"name": "N", "description": "d", "idea_id": idea["id"], "target_runtime_minutes": 7},
        {"name": "N", "description": "d", "idea_id": idea["id"], "priority": "urgent"},
        {"name": "N", "description": "d", "idea_id": idea["id"], "estimated_budget": -1},
        {"name": "N", "description": "d", "idea_id": idea["id"], "target_markets": ["US", " "]},
        {"name": "N", "description": "d", "idea_id": idea["id"], "target_markets": "US"},
    ):
        assert client.post(f"{BASE}/projects", invalid).status_code == 422, invalid

    started = _start_project(
        client, idea, name="  Hidden biases  ", target_runtime_minutes=12, estimated_budget=1500.5,
        priority="high", notes="First cut",
    )
    # `name` is stored as the project title; markets default to the idea's markets
    assert started["name"] == started["title"] == "Hidden biases"
    assert started["description"] == "A documentary"
    assert started["idea_id"] == idea["id"] and started["idea_title"] == idea["title"]
    assert started["target_markets"] == ["USA", "UK", "Canada", "Australia"]
    assert (started["target_runtime_minutes"], started["estimated_budget"]) == (12, 1500.5)
    assert (started["priority"], started["notes"], started["ideas"]) == ("high", "First cut", [])
    assert (started["stage"], started["status"], started["workflow_status"]) == ("idea_generation", "idea", "active")
    assert client.get(f"{BASE}/projects/{started['id']}").json["project"] == started

    explicit = _start_project(client, idea, name="Second", target_markets=["US", "UK"])
    assert explicit["target_markets"] == ["US", "UK"]

    # Batch projects and started projects are all listed and retrievable
    listed = {project["id"] for project in client.get(f"{BASE}/projects").json["projects"]}
    assert listed == {batch["id"], started["id"], explicit["id"]}


def test_update_project_metadata_stage_and_working_status(client):
    _, idea = _approved_idea(client)
    started = _start_project(client, idea)
    path = f"{BASE}/projects/{started['id']}"

    # Metadata: only supplied fields change
    response = client.patch(path, {"name": "Renamed", "priority": "low", "target_runtime_minutes": 15})
    assert response.status_code == 200
    updated = response.json["project"]
    assert (updated["name"], updated["title"], updated["priority"]) == ("Renamed", "Renamed", "low")
    assert updated["target_runtime_minutes"] == 15
    assert updated["description"] == "A documentary" and updated["stage"] == "idea_generation"
    assert client.patch(path, {"estimated_budget": 200}).json["project"]["estimated_budget"] == 200
    assert client.patch(path, {"estimated_budget": None}).json["project"]["estimated_budget"] is None
    assert client.patch(path, {"notes": ""}).json["project"]["notes"] == ""
    assert client.patch(path, {}).status_code == 422
    assert client.patch(path, {"name": " "}).status_code == 422
    assert client.patch(path, {"target_runtime_minutes": 99}).status_code == 422
    assert client.patch(path, {"priority": "someday"}).status_code == 422
    assert client.patch(path, {"stage": "complete"}).status_code == 422  # not a metadata field

    # Stage and its label
    stage = client.patch(f"{path}/stage", {"stage": "scriptwriting"})
    assert stage.status_code == 200
    assert (stage.json["project"]["stage"], stage.json["project"]["status"]) == ("scriptwriting", "script")
    assert client.patch(f"{path}/stage", {"stage": "filming"}).status_code == 422
    assert client.patch(f"{path}/stage", {}).status_code == 422

    # Working status is independent of the stage
    status = client.patch(f"{path}/status", {"status": "blocked"})
    assert status.status_code == 200
    assert (status.json["project"]["workflow_status"], status.json["project"]["stage"]) == ("blocked", "scriptwriting")
    assert client.patch(f"{path}/status", {"status": "paused"}).json["project"]["workflow_status"] == "paused"
    assert client.patch(f"{path}/status", {"status": "finished"}).status_code == 422
    assert client.patch(f"{path}/status", {}).status_code == 422

    unknown = f"{BASE}/projects/{uuid.uuid4()}"
    assert client.patch(unknown, {"notes": "x"}).status_code == 404
    assert client.patch(f"{unknown}/stage", {"stage": "review"}).status_code == 404
    assert client.patch(f"{unknown}/status", {"status": "paused"}).status_code == 404


def test_manual_research_endpoints(client):
    _, idea = _approved_idea(client)
    manual = f"{BASE}/ideas/{idea['id']}/research/manual"
    valid = {
        "claim": "A specific claim", "source_url": "https://example.org/study",
        "publisher": "Example Journal", "retrieval_date": "2026-12-01",
    }
    assert client.post(f"{BASE}/ideas/{uuid.uuid4()}/research/manual", valid).status_code == 404

    for override, field in (
        ({"source_url": "example.org/study"}, "source_url"), ({"source_url": "javascript:alert(1)"}, "source_url"),
        ({"source_url": "ftp://example.org/x"}, "source_url"), ({"source_url": ""}, "source_url"),
        ({"retrieval_date": "01/12/2026"}, "retrieval_date"), ({"retrieval_date": "yesterday"}, "retrieval_date"),
        ({"claim": "   "}, "claim"),
    ):
        response = client.post(manual, {**valid, **override})
        assert response.status_code == 422, override
        assert [item["loc"][-1] for item in _error(response)] == [field]

    created = client.post(manual, valid)
    assert created.status_code == 201
    artifact = created.json["artifact"]
    assert (artifact["verification_status"], artifact["verification_notes"]) == ("pending", "")
    assert artifact["id"] and artifact["idea_id"] == idea["id"] and artifact["created_at"]

    listed = client.get(f"{BASE}/ideas/{idea['id']}/research").json["artifacts"]
    assert listed == [artifact]
    assert client.get(f"{BASE}/ideas/{uuid.uuid4()}/research").status_code == 404

    # Review: verification and notes can be recorded without touching the claim
    path = f"{BASE}/research/{artifact['id']}"
    verified = client.patch(path, {"verification_status": "verified", "verification_notes": "Read in full"})
    assert verified.status_code == 200
    assert (verified.json["artifact"]["verification_status"], verified.json["artifact"]["verification_notes"]) == ("verified", "Read in full")
    assert verified.json["artifact"]["claim"] == valid["claim"]
    assert client.patch(path, {"verification_status": "probably"}).status_code == 422
    assert client.patch(path, {"source_url": "not a url"}).status_code == 422
    assert client.patch(path, {"claim": " "}).status_code == 422
    assert client.patch(path, {}).status_code == 422
    assert client.patch(f"{BASE}/research/{uuid.uuid4()}", {"verification_notes": "x"}).status_code == 404

    assert client.delete(path).json == {"deleted": artifact["id"]}
    assert client.get(f"{BASE}/ideas/{idea['id']}/research").json["artifacts"] == []
    assert client.delete(path).status_code == 404


class FakeResearchProvider:
    name = "fake"

    def __init__(self, artifacts=(), error=None):
        self.artifacts, self.error, self.requests = list(artifacts), error, []

    def research_idea(self, idea, count=3):
        self.requests.append((idea["id"], count))
        if self.error:
            raise self.error
        return self.artifacts[:count]


def test_generate_research_with_the_manual_provider_adds_nothing(client, monkeypatch):
    monkeypatch.setattr("app.config.DOCUMENTARY_RESEARCH_PROVIDER", "manual")
    _, idea = _approved_idea(client)
    response = client.post(f"{BASE}/ideas/{idea['id']}/research", {"count": 3})
    assert response.status_code == 201
    assert response.json == {"artifacts": [], "provider": "manual"}
    assert client.get(f"{BASE}/ideas/{idea['id']}/research").json["artifacts"] == []


def test_generate_research_with_a_configured_provider(client, monkeypatch):
    artifacts = [
        ResearchArtifact(claim=f"Claim {n}", source_url="https://example.org/src", publisher="Journal",
                         retrieval_date="2026-12-01")
        for n in (1, 2, 3)
    ]
    provider = FakeResearchProvider(artifacts)
    monkeypatch.setattr(api, "create_research_provider", lambda: provider)

    project = client.post(f"{BASE}/ideas", {"count": 30}).json["project"]
    idea = project["ideas"][1]
    # Only approved ideas are researched, and the count is bounded
    assert client.post(f"{BASE}/ideas/{idea['id']}/research", {"count": 2}).status_code == 409
    assert client.post(f"{BASE}/ideas/{uuid.uuid4()}/research", {"count": 2}).status_code == 404
    assert client.post(f"{BASE}/ideas/{idea['id']}/research", {"count": 0}).status_code == 422
    assert client.post(f"{BASE}/ideas/{idea['id']}/research", {"count": 11}).status_code == 422
    client.patch(f"{BASE}/ideas/{idea['id']}", {"status": "approved"})

    response = client.post(f"{BASE}/ideas/{idea['id']}/research", {"count": 2})
    assert response.status_code == 201
    assert response.json["provider"] == "fake"
    assert [artifact["claim"] for artifact in response.json["artifacts"]] == ["Claim 1", "Claim 2"]
    assert all(artifact["verification_status"] == "pending" for artifact in response.json["artifacts"])
    assert provider.requests == [(idea["id"], 2)]
    # Generated sources are stored as pending and move the idea's project on to research
    assert len(client.get(f"{BASE}/ideas/{idea['id']}/research").json["artifacts"]) == 2
    assert client.get(f"{BASE}/projects/{project['id']}").json["project"]["stage"] == "research"

    monkeypatch.setattr(api, "create_research_provider", lambda: FakeResearchProvider(error=RuntimeError("provider down")))
    failed = client.post(f"{BASE}/ideas/{idea['id']}/research", {"count": 1})
    assert failed.status_code == 502 and failed.json["detail"] == "provider down"
    assert len(client.get(f"{BASE}/ideas/{idea['id']}/research").json["artifacts"]) == 2

    def unconfigured():
        raise ValueError("API key required")

    monkeypatch.setattr(api, "create_research_provider", unconfigured)
    assert client.post(f"{BASE}/ideas/{idea['id']}/research", {"count": 1}).status_code == 503
