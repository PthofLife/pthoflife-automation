"""
Test project creation functionality.

This module tests the project creation workflow including:
1. Creating projects with basic metadata
2. Associating projects with ideas
3. Project stage and status management
4. Project retrieval and listing
"""

import pytest
import sqlite3
import uuid

from app import database
from app.documentary import repository
from app.documentary.ideas import CATEGORIES, TARGET_MARKETS, generate_ideas


@pytest.fixture
def temporary_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "studio.sqlite3")
    from app.database import initialize_database
    initialize_database()
    return database.DATABASE_PATH


def _saved_idea(**overrides):
    idea_data = {**generate_ideas()[0], **overrides}
    return repository.create_idea(idea_data)


def test_create_project_with_basic_metadata(temporary_database):
    """Test creating a project with basic metadata."""
    # Generate a test idea
    ideas = generate_ideas()
    assert len(ideas) > 0

    # Use the first idea
    idea_data = ideas[0]

    # Save the idea to database
    saved_idea = repository.create_idea(idea_data)
    idea_id = saved_idea["id"]

    # Create project data
    project_data = {
        "name": "Test Documentary Project",
        "description": "A test documentary project",
        "idea_id": idea_id,
        "target_markets": ["US", "UK"],
        "estimated_budget": 5000.0,
        "priority": "medium",
        "notes": "Test project"
    }

    # Create project
    project = repository.create_project(project_data)

    # Verify project was created
    assert project["id"] is not None
    assert project["name"] == "Test Documentary Project"
    assert project["description"] == "A test documentary project"
    assert project["idea_id"] == idea_id
    assert project["stage"] == "idea_generation"
    assert project["status"] == "idea"

    # Retrieve project by ID
    retrieved_project = repository.get_project_by_id(project["id"])
    assert retrieved_project["id"] == project["id"]
    assert retrieved_project["name"] == project["name"]

    # Metadata is stored on the project and returned in a usable form
    assert project["title"] == project["name"]  # `name` is the stored title
    assert project["target_markets"] == ["US", "UK"]
    assert project["estimated_budget"] == 5000.0
    assert project["priority"] == "medium"
    assert project["notes"] == "Test project"
    assert project["target_runtime_minutes"] == 10
    assert project["workflow_status"] == "active"
    assert project["ideas"] == []  # the idea keeps its own batch project
    assert retrieved_project == project


def test_create_multiple_projects_for_idea(temporary_database):
    """Test creating multiple projects associated with the same idea."""
    # Generate a test idea
    ideas = generate_ideas()
    idea_data = ideas[0]

    # Save the idea to database
    saved_idea = repository.create_idea(idea_data)
    idea_id = saved_idea["id"]

    # Create first project
    project1_data = {
        "name": "Project 1",
        "description": "First project for the idea",
        "idea_id": idea_id,
        "target_markets": ["US"],
        "estimated_budget": 3000.0,
        "priority": "high"
    }

    project1 = repository.create_project(project1_data)

    # Create second project
    project2_data = {
        "name": "Project 2",
        "description": "Second project for the idea",
        "idea_id": idea_id,
        "target_markets": ["UK"],
        "estimated_budget": 4000.0,
        "priority": "medium"
    }

    project2 = repository.create_project(project2_data)

    # Get projects for idea
    idea_projects = repository.get_projects_for_idea(idea_id)

    assert len(idea_projects) == 2
    project_ids = {p["id"] for p in idea_projects}
    assert project1["id"] in project_ids
    assert project2["id"] in project_ids
    # Projects are only listed under the idea they were started from
    assert repository.get_projects_for_idea(str(uuid.uuid4())) == []


def test_project_stage_transitions(temporary_database):
    """Test updating project stages through the workflow."""
    # Generate a test idea
    ideas = generate_ideas()
    idea_data = ideas[0]

    # Save the idea to database
    saved_idea = repository.create_idea(idea_data)
    idea_id = saved_idea["id"]

    # Create project
    project_data = {
        "name": "Test Project",
        "description": "Test project for stage transitions",
        "idea_id": idea_id,
        "target_markets": ["US", "UK"]
    }

    project = repository.create_project(project_data)
    project_id = project["id"]

    # Verify initial stage
    assert project["stage"] == "idea_generation"
    assert project["status"] == "idea"

    # Update to research stage
    updated = repository.update_project_stage(project_id, "research")
    assert updated["stage"] == "research"
    assert updated["status"] == "research"

    # Update to scriptwriting stage
    updated = repository.update_project_stage(project_id, "scriptwriting")
    assert updated["stage"] == "scriptwriting"
    assert updated["status"] == "script"

    # Update to production stage
    updated = repository.update_project_stage(project_id, "production")
    assert updated["stage"] == "production"
    assert updated["status"] == "production"

    # Update to complete stage
    updated = repository.update_project_stage(project_id, "complete")
    assert updated["stage"] == "complete"
    assert updated["status"] == "complete"

    # The remaining stages follow the same stage -> status mapping
    for stage in ("review", "archived"):
        updated = repository.update_project_stage(project_id, stage)
        assert (updated["stage"], updated["status"]) == (stage, stage)

    # Unknown stages and unknown projects do not change anything
    with pytest.raises(ValueError):
        repository.update_project_stage(project_id, "filming")
    assert repository.update_project_stage(str(uuid.uuid4()), "research") is None
    assert repository.get_project(project_id)["stage"] == "archived"


def test_project_status_management(temporary_database):
    """Test updating the project working status independent of its stage.

    The `status` column is limited to stage labels by a CHECK constraint in the
    deployed table, so the working state (active, paused, blocked) is stored in
    `workflow_status` and never touches the stage.
    """
    # Generate a test idea
    ideas = generate_ideas()
    idea_data = ideas[0]

    # Save the idea to database
    saved_idea = repository.create_idea(idea_data)
    idea_id = saved_idea["id"]

    # Create project
    project_data = {
        "name": "Test Project",
        "description": "Test project for status management",
        "idea_id": idea_id,
        "target_markets": ["US"]
    }

    project = repository.create_project(project_data)
    project_id = project["id"]

    # Verify initial status
    assert project["status"] == "idea"
    assert project["stage"] == "idea_generation"
    assert project["workflow_status"] == "active"

    # The schema itself rejects a working state in the stage-labelled column
    with pytest.raises(sqlite3.IntegrityError):
        with database.connect() as db:
            db.execute("UPDATE documentary_projects SET status='active' WHERE id=?", (project_id,))

    # Update status to active
    updated = repository.update_project_status(project_id, "active")
    assert updated["workflow_status"] == "active"

    # Update status to paused
    updated = repository.update_project_status(project_id, "paused")
    assert updated["workflow_status"] == "paused"

    # Update status to blocked
    updated = repository.update_project_status(project_id, "blocked")
    assert updated["workflow_status"] == "blocked"

    # Update status back to active
    updated = repository.update_project_status(project_id, "active")
    assert updated["workflow_status"] == "active"

    # The working status is independent of the stage and its label
    assert updated["stage"] == "idea_generation"
    assert updated["status"] == "idea"

    with pytest.raises(ValueError):
        repository.update_project_status(project_id, "finished")
    assert repository.update_project_status(str(uuid.uuid4()), "paused") is None


def test_get_all_projects_and_filtering(temporary_database):
    """Test retrieving all projects with filtering options."""
    # Ideas must use one of the seven channel categories.
    categories = ["Human Psychology", "Cognitive Biases", "Social Psychology"]
    created_ids = []

    for i in range(3):
        # Generate a test idea
        ideas = generate_ideas()
        idea_data = ideas[0].copy()
        idea_data["category"] = categories[i % len(categories)]

        # Save the idea to database
        saved_idea = repository.create_idea(idea_data)
        idea_id = saved_idea["id"]

        # Create project
        project_data = {
            "name": f"Test Project {i+1}",
            "description": f"Test project {i+1}",
            "idea_id": idea_id,
            "target_markets": ["US"],
            "priority": "medium" if i % 2 == 0 else "high"
        }

        project = repository.create_project(project_data)
        created_ids.append(project["id"])

        # Update stages for some projects
        if i == 0:
            repository.update_project_stage(project["id"], "research")
        elif i == 1:
            repository.update_project_stage(project["id"], "production")

    # Get all projects started from an idea, newest first
    all_projects = repository.get_all_projects()
    assert [p["id"] for p in all_projects] == created_ids[::-1]
    assert len(all_projects) == 3

    # Test get_idea_projects (should return all projects for the last idea)
    last_idea_id = all_projects[-1]["idea_id"]
    idea_projects = repository.get_idea_projects(last_idea_id)
    assert len(idea_projects) == 1
    assert idea_projects[0]["id"] == all_projects[-1]["id"]


def test_create_idea_validates_category_and_uses_channel_markets(temporary_database):
    """Idea batches only accept the channel's categories and audience markets."""
    # Curated ideas carry no market list of their own; the four audience markets apply.
    idea_data = generate_ideas()[0]
    assert "target_markets" not in idea_data
    saved = repository.create_idea(idea_data)
    assert saved["category"] in CATEGORIES
    assert saved["target_markets"] == list(TARGET_MARKETS)
    assert saved["status"] == "saved"

    # Before this check the same request failed with an opaque IntegrityError.
    with pytest.raises(ValueError, match="Invalid category: science"):
        repository.create_idea({**idea_data, "category": "science"})
    assert repository.get_all_projects() == []


def test_create_project_defaults_and_validation(temporary_database):
    """Market defaults, metadata updates, and rejected input for started projects."""
    idea = _saved_idea(target_markets=["USA", "UK"])

    # Without explicit markets the project inherits the idea's markets
    project = repository.create_project({"name": "  Inherited  ", "description": "d", "idea_id": idea["id"]})
    assert project["name"] == "Inherited" and project["title"] == "Inherited"
    assert project["target_markets"] == ["USA", "UK"]
    assert project["idea_title"] == idea["title"]
    assert project["priority"] == "medium"
    assert project["estimated_budget"] is None
    assert project["notes"] == ""

    # Only supplied fields change; a later project may override anything
    updated = repository.update_project(project["id"], {
        "name": "Renamed", "target_markets": ["Canada"], "estimated_budget": 250.5,
        "priority": "critical", "notes": "Needs archive footage", "target_runtime_minutes": 12,
    })
    assert (updated["name"], updated["title"]) == ("Renamed", "Renamed")
    assert updated["target_markets"] == ["Canada"]
    assert updated["estimated_budget"] == 250.5
    assert updated["priority"] == "critical"
    assert updated["notes"] == "Needs archive footage"
    assert updated["description"] == "d"          # not supplied, so kept
    assert updated["stage"] == "idea_generation"  # metadata edits never move the stage
    assert updated["target_runtime_minutes"] == 12

    assert repository.update_project(project["id"], {"estimated_budget": None})["estimated_budget"] is None
    assert repository.update_project(str(uuid.uuid4()), {"notes": "x"}) is None
    with pytest.raises(ValueError):
        repository.update_project(project["id"], {})
    with pytest.raises(ValueError):
        repository.update_project(project["id"], {"stage": "production"})  # use update_project_stage
    with pytest.raises(ValueError):
        repository.update_project(project["id"], {"target_runtime_minutes": 30})

    explicit = repository.create_project({
        "name": "Explicit", "description": "d", "idea_id": idea["id"], "target_markets": ["US"],
        "target_runtime_minutes": 15, "estimated_budget": 0, "priority": "low", "notes": "n",
    })
    assert explicit["target_markets"] == ["US"]
    assert explicit["target_runtime_minutes"] == 15

    for invalid in (
        {"name": "   ", "description": "d", "idea_id": idea["id"]},
        {"name": "X", "description": "d"},  # no idea
        {"name": "X", "description": "d", "idea_id": str(uuid.uuid4())},
        {"name": "X", "description": "d", "idea_id": idea["id"], "priority": "urgent"},
        {"name": "X", "description": "d", "idea_id": idea["id"], "target_runtime_minutes": 20},
        {"name": "X", "description": "d", "idea_id": idea["id"], "target_markets": ["US", " "]},
    ):
        with pytest.raises(ValueError):
            repository.create_project(invalid)
    assert len(repository.get_all_projects()) == 2


def test_started_projects_follow_the_idea_workflow(temporary_database):
    """Research, scripts, and approval advance started projects; they never move backwards."""
    from app.documentary.research import ResearchArtifact
    from app.documentary.scriptwriting import ManualScriptProvider, ScriptGenerationRequest, ScriptStatus

    idea = _saved_idea()
    project = repository.create_project({"name": "P", "description": "d", "idea_id": idea["id"]})
    project_id = project["id"]

    repository.add_research_artifact(idea["id"], ResearchArtifact(
        claim="c", source_url="https://example.com/a", publisher="p", retrieval_date="2026-12-01",
        verification_status="verified",
    ))
    assert repository.get_project(project_id)["stage"] == "research"

    script = ManualScriptProvider().generate_script(
        idea["title"], idea["description"],
        [{"id": "r1", "claim": "c", "source_url": "https://example.com/a"}], ScriptGenerationRequest(),
    )
    script.idea_id = idea["id"]
    repository.add_script(script)
    assert repository.get_project(project_id)["stage"] == "scriptwriting"

    script_id = repository.get_scripts_for_idea(idea["id"])[0]["id"]
    repository.update_script_status(script_id, ScriptStatus.APPROVED)
    assert repository.get_project(project_id)["stage"] == "production"

    # More research for the same idea must not pull a production project back.
    repository.add_research_artifact(idea["id"], ResearchArtifact(
        claim="c2", source_url="https://example.com/b", publisher="p", retrieval_date="2026-12-02",
    ))
    assert repository.get_project(project_id)["stage"] == "production"

    # The idea's own batch project records the same progress.
    assert repository.get_project(idea["project_id"])["stage"] == "production"

    # An archived project is left alone by automatic progression.
    other = repository.create_project({"name": "Q", "description": "d", "idea_id": idea["id"]})
    repository.update_project_stage(other["id"], "archived")
    repository.update_script_status(script_id, ScriptStatus.DRAFT)
    repository.update_script_status(script_id, ScriptStatus.APPROVED)
    assert repository.get_project(other["id"])["stage"] == "archived"
