"""Tests for documentary scriptwriting and scene planning."""
import json
import uuid
from datetime import datetime

import pytest

from app import database
from app.documentary import repository
from app.documentary.research import ResearchArtifact
from app.documentary.scene_planning import (
    DocumentaryScene,
    SceneGenerationRequest,
    SceneType,
    StockFootageKeyword,
    VisualPrompt,
    LocalSceneProvider,
    create_scene_provider,
)
from app.documentary.scriptwriting import (
    ClaimSource,
    DocumentaryScript,
    ScriptGenerationRequest,
    ScriptSection,
    ScriptStatus,
    ManualScriptProvider,
    create_script_provider,
)
from app.database import initialize_database


@pytest.fixture
def temporary_database(tmp_path, monkeypatch):
    """Create a temporary database for testing."""
    monkeypatch.setattr(database, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "studio.sqlite3")
    initialize_database()
    return database.DATABASE_PATH


@pytest.fixture
def sample_research_artifacts():
    """Create sample research artifacts for testing."""
    return [
        {
            "id": str(uuid.uuid4()),
            "claim": "Cognitive biases affect decision making in 95% of cases",
            "source_url": "https://example.com/research1",
            "publisher": "Journal of Cognitive Psychology",
            "retrieval_date": "2026-12-01",
            "verification_status": "verified",
            "notes": "Well-established finding"
        },
        {
            "id": str(uuid.uuid4()),
            "claim": "Social conformity increases in group settings by 40%",
            "source_url": "https://example.com/research2",
            "publisher": "Social Psychology Quarterly",
            "retrieval_date": "2026-11-15",
            "verification_status": "verified",
            "notes": "Replicated study"
        }
    ]


@pytest.fixture
def sample_project_and_idea(temporary_database):
    """Create a sample project and idea for testing."""
    # Create a project
    with database.connect() as db:
        project_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documentary_projects (id, title, target_runtime_minutes, status, stage, created_at, updated_at) "
            "VALUES (?, ?, 10, 'idea', 'idea_generation', datetime('now'), datetime('now'))",
            (project_id, "Test Psychology Project",)
        )

        # Create an idea
        idea_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documentary_ideas (id, project_id, title, description, category, audience_appeal, "
            "suggested_hook, keywords_json, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            (
                idea_id,
                project_id,
                "The Hidden Biases That Control Your Decisions",
                "Exploring cognitive biases and their impact on everyday decisions",
                "Cognitive Biases",
                "High appeal for curious minds interested in psychology",
                "Did you know your brain is constantly tricking you?",
                json.dumps(["cognitive biases", "decision making", "psychology", "behavior"]),
                "approved",
            )
        )

        return {"project_id": project_id, "idea_id": idea_id}


def _script(idea_id, title="Test Documentary Script"):
    """A complete draft script that has not been stored yet."""
    return DocumentaryScript(
        idea_id=idea_id,
        title=title,
        hook="Engaging hook for the documentary",
        introduction="Introduction to the topic",
        main_sections=[
            ScriptSection(
                title="Section 1",
                content="Content for section 1",
                estimated_duration_minutes=3.0,
                key_points=["Point 1", "Point 2"],
                research_references=["research-1"],
                visual_suggestions=["Visual suggestion 1"],
            )
        ],
        conclusion="Conclusion of the documentary",
        estimated_runtime_minutes=10,
        word_count=1500,
        target_markets=["US", "UK"],
        claims_sources=[
            ClaimSource(
                claim="Test claim",
                research_artifact_id="research-1",
                research_claim="Research claim",
                source_url="https://example.com",
            )
        ],
        provider="manual",
        notes="Test script",
    )


def _draft_script(idea_id, title="Test Documentary Script"):
    """A persisted draft created through the repository's real write path."""
    return repository.add_script(_script(idea_id, title))


def test_manual_script_provider_generates_complete_script():
    """Test that manual script provider generates a complete script."""
    provider = ManualScriptProvider()

    idea_title = "The Hidden Biases That Control Your Decisions"
    idea_description = "Exploring cognitive biases and their impact on everyday decisions"
    research_artifacts = [
        {
            "id": "research-1",
            "claim": "Cognitive biases affect decision making in 95% of cases",
            "source_url": "https://example.com/research1",
            "verification_status": "verified",
            "notes": "Well-established finding"
        }
    ]

    request = ScriptGenerationRequest(
        target_duration_minutes=10,
        focus_areas=["cognitive_psychology"],
        target_audience="US/UK/Canada/Australia",
        style_tone="educational, engaging",
        include_visual_suggestions=True
    )

    script = provider.generate_script(
        idea_title=idea_title,
        idea_description=idea_description,
        research_artifacts=research_artifacts,
        request=request
    )

    # Basic validation
    assert isinstance(script, DocumentaryScript)
    assert script.title
    assert script.hook
    assert script.introduction
    assert script.conclusion
    assert len(script.main_sections) >= 1  # Should have at least one section
    assert script.estimated_runtime_minutes >= 8
    assert script.estimated_runtime_minutes <= 15
    assert script.word_count > 0
    assert script.target_markets == ["USA", "UK", "Canada", "Australia"]
    assert script.status == ScriptStatus.DRAFT
    assert script.provider == "manual"

    # Validate sections
    for section in script.main_sections:
        assert section.title
        assert section.content
        assert section.estimated_duration_minutes > 0
        assert isinstance(section.key_points, list)
        assert isinstance(section.research_references, list)
        if request.include_visual_suggestions:
            assert isinstance(section.visual_suggestions, list)


def test_manual_script_provider_persists_without_a_provider_model(temporary_database, sample_project_and_idea):
    """The manual provider sets no provider model; the row must still be storable."""
    idea_id = sample_project_and_idea["idea_id"]
    script = ManualScriptProvider().generate_script(
        "Title", "Description",
        [{"id": "r1", "claim": "A claim", "source_url": "https://example.com"}],
        ScriptGenerationRequest(),
    )
    script.idea_id = idea_id
    stored = repository.get_script(repository.add_script(script).id)
    assert stored["provider"] == "manual"
    assert stored["provider_model"] is None
    assert json.loads(stored["claims_sources_json"])[0]["research_artifact_id"] == "r1"


def test_script_creation_and_retrieval(temporary_database, sample_project_and_idea, sample_research_artifacts):
    """Test creating and retrieving a script."""
    idea_id = sample_project_and_idea["idea_id"]

    # Add research artifacts directly
    with database.connect() as db:
        for artifact in sample_research_artifacts:
            now = datetime.now().isoformat()
            db.execute(
                "INSERT INTO documentary_research (id, idea_id, claim, source_url, publisher, "
                "retrieval_date, verification_status, verification_notes, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    artifact["id"],
                    idea_id,
                    artifact["claim"],
                    artifact["source_url"],
                    artifact["publisher"],
                    artifact["retrieval_date"],
                    artifact["verification_status"],
                    artifact.get("notes", ""),
                    now,
                    now
                )
            )

    script = _draft_script(idea_id)
    script_id = script.id

    # Now test retrieval
    added_script = repository.get_script(script_id)
    assert added_script["id"] == script_id
    assert added_script["idea_id"] == idea_id
    assert added_script["status"] == "draft"
    assert added_script["revision_number"] == 1
    assert added_script["previous_script_id"] is None

    # Retrieve script by ID
    retrieved_script = repository.get_script(script_id)
    assert retrieved_script["id"] == script_id
    assert retrieved_script["title"] == "Test Documentary Script"
    assert json.loads(retrieved_script["main_sections_json"])[0]["title"] == "Section 1"
    assert json.loads(retrieved_script["claims_sources_json"])[0]["claim"] == "Test claim"
    assert json.loads(retrieved_script["target_markets_json"]) == ["US", "UK"]

    # Get scripts for idea
    idea_scripts = repository.get_scripts_for_idea(idea_id)
    assert len(idea_scripts) == 1
    assert idea_scripts[0]["id"] == script_id


def test_add_script_rejects_unknown_idea_and_foreign_revision(temporary_database, sample_project_and_idea):
    """A script always belongs to an existing idea, and a revision to the same idea."""
    idea_id = sample_project_and_idea["idea_id"]
    first = _draft_script(idea_id)

    with pytest.raises(ValueError, match="not found"):
        _draft_script(str(uuid.uuid4()))

    revision = DocumentaryScript(
        idea_id=idea_id, title="Revision", hook="h", introduction="i", main_sections=[], conclusion="c",
        estimated_runtime_minutes=10, word_count=100, target_markets=[], claims_sources=[], provider="manual",
    )
    revision.previous_script_id = str(uuid.uuid4())
    with pytest.raises(ValueError, match="same idea"):
        repository.add_script(revision)

    other_idea = repository.create_idea({
        "title": "Other", "description": "d", "category": "Cognitive Biases",
        "audience_appeal": "a", "suggested_hook": "h", "keywords": [],
    })
    revision.previous_script_id = first.id
    revision.idea_id = other_idea["id"]
    with pytest.raises(ValueError, match="same idea"):
        repository.add_script(revision)
    assert len(repository.get_scripts_for_idea(idea_id)) == 1


def test_scripts_are_numbered_as_revisions_newest_first(temporary_database, sample_project_and_idea):
    """Each stored script is the next revision of its idea; the latest is listed first."""
    idea_id = sample_project_and_idea["idea_id"]
    first = _draft_script(idea_id, "First")
    second = _draft_script(idea_id, "Second")
    second_again = repository.get_script(second.id)
    assert (first.revision_number, second_again["revision_number"]) == (1, 2)
    assert second_again["previous_script_id"] is None

    third = _script(idea_id, "Third")
    third.previous_script_id = first.id
    repository.add_script(third)
    stored = repository.get_script(third.id)
    assert (stored["revision_number"], stored["previous_script_id"]) == (3, first.id)

    assert [row["title"] for row in repository.get_scripts_for_idea(idea_id)] == ["Third", "Second", "First"]
    # The idea's project moves forward to scriptwriting and keeps its ideas
    project = repository.get_project(sample_project_and_idea["project_id"])
    assert (project["stage"], project["status"]) == ("scriptwriting", "script")
    assert len(project["ideas"]) == 1


def test_script_status_updates(temporary_database, sample_project_and_idea):
    """Test the review flow: draft -> reviewing -> approved -> archived.

    Only supplied fields change, and approval metadata survives unrelated edits.
    """
    idea_id = sample_project_and_idea["idea_id"]
    project_id = sample_project_and_idea["project_id"]
    script_id = _draft_script(idea_id).id

    row = repository.get_script(script_id)
    assert (row["status"], row["approved_at"], row["approved_by"]) == ("draft", None, None)
    assert repository.get_project(project_id)["stage"] == "scriptwriting"

    # Send to review
    assert repository.update_script_status(script_id, ScriptStatus.REVIEWING)["status"] == "reviewing"

    # Notes only: the status is not part of the request and must not be touched
    updated = repository.update_script_status(script_id, notes="Checked against sources")
    assert (updated["status"], updated["notes"]) == ("reviewing", "Checked against sources")

    # Approve
    updated = repository.update_script_status(script_id, ScriptStatus.APPROVED, approved_by="editor")
    assert (updated["status"], updated["approved_by"]) == ("approved", "editor")
    assert updated["approved_at"]
    assert updated["notes"] == "Checked against sources"
    assert repository.get_project(project_id)["stage"] == "production"

    # A later notes edit keeps the approval record
    updated = repository.update_script_status(script_id, notes="Final notes")
    assert (updated["status"], updated["approved_by"], updated["notes"]) == ("approved", "editor", "Final notes")
    assert updated["approved_at"]

    # Archiving keeps the approval record; archived scripts leave the default listing
    updated = repository.update_script_status(script_id, ScriptStatus.ARCHIVED)
    assert (updated["status"], updated["approved_by"], updated["approved_at"]) == ("archived", "editor", updated["approved_at"])
    assert updated["notes"] == "Final notes"
    assert repository.get_scripts_for_idea(idea_id) == []
    assert len(repository.get_scripts_for_idea(idea_id, include_archived=True)) == 1
    assert repository.archive_script(script_id) is True

    # Leaving approved for draft or rejected clears the approval record
    repository.update_script_status(script_id, ScriptStatus.APPROVED, approved_by="editor")
    updated = repository.update_script_status(script_id, ScriptStatus.REJECTED)
    assert (updated["status"], updated["approved_at"], updated["approved_by"]) == ("rejected", None, None)
    repository.update_script_status(script_id, ScriptStatus.APPROVED, approved_by="editor")
    updated = repository.update_script_status(script_id, ScriptStatus.DRAFT)
    assert (updated["status"], updated["approved_at"], updated["approved_by"]) == ("draft", None, None)

    # Invalid values and unknown scripts change nothing
    with pytest.raises(ValueError, match="Invalid script status"):
        repository.update_script_status(script_id, "published")
    assert repository.get_script(script_id)["status"] == "draft"
    assert repository.update_script_status(str(uuid.uuid4()), ScriptStatus.APPROVED) is None
    assert repository.archive_script(str(uuid.uuid4())) is False


def test_local_scene_provider_generates_scenes():
    """Test that local scene provider generates scenes."""
    provider = LocalSceneProvider()

    request = SceneGenerationRequest(
        script_id="test-script-1",
        target_total_duration=600,  # 10 minutes
        max_scenes=10,
        include_visual_prompts=True,
        include_stock_keywords=True,
        style_preferences={"cinematic": True}
    )

    scenes = provider.generate_scenes(request)

    # Basic validation
    assert isinstance(scenes, list)
    assert len(scenes) > 0

    for scene in scenes:
        assert isinstance(scene, DocumentaryScene)
        assert scene.script_id == "test-script-1"
        assert scene.title
        assert scene.description
        assert scene.scene_type in SceneType
        assert scene.start_time >= 0
        assert scene.estimated_duration > 0
        assert scene.narration_text
        assert scene.narration_style
        assert scene.visual_intent

        # Check visual prompts if included
        if request.include_visual_prompts:
            assert scene.visual_prompt
            assert isinstance(scene.visual_prompt, VisualPrompt)
            assert scene.visual_prompt.description

        # Check stock footage keywords if included
        if request.include_stock_keywords:
            assert scene.stock_footage_keywords
            assert isinstance(scene.stock_footage_keywords, list)
            for keyword in scene.stock_footage_keywords:
                assert isinstance(keyword, StockFootageKeyword)
                assert keyword.primary


def test_local_scene_provider_honors_scene_limit_and_total_duration():
    """`max_scenes` caps the scene count and the durations add up to the target."""
    provider = LocalSceneProvider()
    request = SceneGenerationRequest(script_id="s", target_total_duration=90, max_scenes=3)
    scenes = provider.generate_scenes(request)
    assert len(scenes) == 3
    assert [scene.scene_type for scene in scenes] == ["introduction", "narration", "visualization"]
    assert [scene.order_index for scene in scenes] == [0, 1, 2]
    assert round(sum(scene.estimated_duration for scene in scenes), 6) == 90
    assert [round(scene.start_time, 6) for scene in scenes] == [0, 36, 60]

    # Longer templates get proportionally more time: 30 / (30 + 20 + 25) of 90s
    assert round(scenes[0].estimated_duration, 6) == 36
    plain = provider.generate_scenes(SceneGenerationRequest(
        script_id="s", target_total_duration=600, max_scenes=1,
        include_visual_prompts=False, include_stock_keywords=False,
    ))
    assert len(plain) == 1 and plain[0].estimated_duration == 600
    assert plain[0].visual_prompt is None and plain[0].stock_footage_keywords is None


def test_scene_creation_and_retrieval(temporary_database, sample_project_and_idea):
    """Test creating, listing, editing, and locking scenes through the repository."""
    idea_id = sample_project_and_idea["idea_id"]
    script_id = _draft_script(idea_id).id
    repository.update_script_status(script_id, ScriptStatus.APPROVED, approved_by="editor")

    scenes = LocalSceneProvider().generate_scenes(
        SceneGenerationRequest(script_id=script_id, target_total_duration=90, max_scenes=3)
    )
    saved = [repository.add_scene(scene.model_dump()) for scene in scenes]
    assert [scene["id"] for scene in saved] == [scene.id for scene in scenes]

    listed = repository.get_scenes_for_script(script_id)
    assert [scene["id"] for scene in listed] == [scene.id for scene in scenes]
    first = listed[0]
    assert first["script_id"] == script_id
    assert (first["status"], first["scene_type"], first["is_locked"]) == ("planned", "introduction", 0)
    assert first["visual_prompt"]["description"]
    assert first["stock_footage_keywords"][0]["primary"]
    assert first["faceless_techniques"] and first["assets"] == []
    assert "visual_prompt_json" not in first and "assets_json" not in first
    assert repository.get_scene(first["id"])["title"] == scenes[0].title
    assert repository.get_scene(str(uuid.uuid4())) is None
    assert repository.get_scenes_for_script(str(uuid.uuid4())) == []

    # Optional fields always come back under the same keys, whether set or not
    bare = repository.add_scene(DocumentaryScene(
        script_id=script_id, title="Bare", description="d", narration_text="n", visual_intent="v",
    ).model_dump())
    assert sorted(bare) == sorted(first)
    # Absent list fields are stored as empty lists, like the column defaults
    assert bare["visual_prompt"] is None
    assert bare["stock_footage_keywords"] == [] and bare["assets"] == []
    assert bare["faceless_techniques"] == first["faceless_techniques"]

    # Editing
    updated = repository.update_scene(first["id"], {
        "title": "Cold open", "estimated_duration": 45.5, "is_locked": True,
        "stock_footage_keywords": ["archive film"], "visual_prompt": {"description": "New look"},
    })
    assert (updated["title"], updated["estimated_duration"], updated["is_locked"]) == ("Cold open", 45.5, 1)
    assert updated["stock_footage_keywords"] == ["archive film"]
    assert updated["visual_prompt"] == {"description": "New look"}
    assert updated["status"] == "planned"

    # Locked scenes refuse every other change until unlocked
    for changes in ({"title": "x"}, {"status": "completed"}, {"is_locked": False, "title": "x"}):
        with pytest.raises(repository.SceneLockedError):
            repository.update_scene(first["id"], changes)
    with pytest.raises(repository.SceneLockedError):
        repository.archive_scene(first["id"])
    with pytest.raises(repository.SceneLockedError):
        repository.add_scene_asset({"scene_id": first["id"], "asset_type": "chart"})
    assert repository.get_scene(first["id"])["title"] == "Cold open"
    assert repository.unlock_scene(first["id"])["is_locked"] == 0

    # Unknown fields and values are rejected before anything is written
    for changes in ({"no_such_field": 1}, {"updated_at": "2020-01-01"}, {"status": "filmed"},
                    {"scene_type": "montage"}, {}):
        with pytest.raises(ValueError):
            repository.update_scene(first["id"], changes)
    assert repository.get_scene(first["id"])["status"] == "planned"

    # Archiving hides a scene from the default listing
    assert repository.update_scene_status(first["id"], "archived")["status"] == "archived"
    remaining = {scene["id"] for scene in repository.get_scenes_for_script(script_id)}
    assert remaining == {scene["id"] for scene in saved[1:]} | {bare["id"]}
    assert len(repository.get_scenes_for_script(script_id, include_archived=True)) == len(saved) + 1
    assert repository.update_scene(str(uuid.uuid4()), {"title": "x"}) is None
    with pytest.raises(ValueError, match="not found"):
        repository.add_scene(scenes[0].model_dump() | {"script_id": str(uuid.uuid4())})


def test_scene_asset_management(temporary_database):
    """Test scene asset management."""
    # Create a script and scene first
    script_id = str(uuid.uuid4())
    scene_id = str(uuid.uuid4())

    # First create a project and idea for foreign key constraints
    project_id = str(uuid.uuid4())
    idea_id = str(uuid.uuid4())

    with database.connect() as db:
        # Create a project
        db.execute(
            "INSERT INTO documentary_projects (id, title, target_runtime_minutes, status, stage, created_at, updated_at) "
            "VALUES (?, ?, 10, 'idea', 'idea_generation', datetime('now'), datetime('now'))",
            (project_id, "Test Project",)
        )

        # Create an idea
        db.execute(
            "INSERT INTO documentary_ideas (id, project_id, title, description, category, audience_appeal, "
            "suggested_hook, keywords_json, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            (
                idea_id,
                project_id,
                "Test Idea",
                "Test description",
                "Cognitive Biases",
                "High appeal",
                "Test hook",
                json.dumps(["test", "psychology"]),
                "approved",
            )
        )

        # Create a script
        db.execute(
            "INSERT INTO documentary_scripts (id, idea_id, title, hook, introduction, "
            "main_sections_json, conclusion, estimated_runtime_minutes, word_count, "
            "target_markets_json, claims_sources_json, status, provider, provider_model, "
            "generated_at, created_at, updated_at, notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                script_id,
                idea_id,
                "Test Script",
                "Test Hook",
                "Test Introduction",
                json.dumps([]),  # empty sections
                "Test Conclusion",
                10.0,
                1000,
                json.dumps(["US"]),
                json.dumps([]),
                "draft",
                "manual",
                "none",
                datetime.now().isoformat(),
                datetime.now().isoformat(),
                datetime.now().isoformat(),
                ""
            )
        )

        # Add a test scene
        db.execute(
            "INSERT INTO documentary_scenes (id, script_id, title, description, scene_type, "
            "narration_text, visual_intent, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            (scene_id, script_id, "Test Scene", "Description", "introduction",
             "Narration text", "Visual intent", "planned")
        )

    # Create an asset
    asset_data = {
        "id": str(uuid.uuid4()),
        "scene_id": scene_id,
        "asset_type": "ai_generated",
        "file_path": "/tmp/test_video.mp4",
        "generation_prompt": "Generate a video about cognitive biases",
        "stock_footage_keywords": ["psychology", "decision making", "brain"],
        "provider": "openai",
        "provider_model": "sora",
        "estimated_duration": 15.0
    }

    # Add asset to database
    added_asset = repository.add_scene_asset(asset_data)
    assert added_asset["id"] == asset_data["id"]
    assert added_asset["scene_id"] == scene_id
    assert added_asset["asset_type"] == "ai_generated"

    # Retrieve asset by ID
    retrieved_asset = repository.get_scene_asset(asset_data["id"])
    assert retrieved_asset["id"] == asset_data["id"]
    assert retrieved_asset["file_path"] == "/tmp/test_video.mp4"

    # Get assets for scene
    scene_assets = repository.get_assets_for_scene(scene_id)
    assert len(scene_assets) == 1
    assert scene_assets[0]["id"] == asset_data["id"]

    # Update asset
    updates = {"is_approved": True, "approval_notes": "Looks great!"}
    updated_asset = repository.update_scene_asset(asset_data["id"], updates)
    assert updated_asset["is_approved"] == 1  # SQLite stores booleans as 0/1
    assert updated_asset["approval_notes"] == "Looks great!"


def test_scene_assets_belong_to_their_scene(temporary_database, sample_project_and_idea):
    """Assets cannot be moved between scenes, and a primary asset must belong to the scene."""
    idea_id = sample_project_and_idea["idea_id"]
    script_id = _draft_script(idea_id).id
    scene_a, scene_b = [repository.add_scene(DocumentaryScene(
        script_id=script_id, title=title, description="d", narration_text="n", visual_intent="v",
    ).model_dump()) for title in ("A", "B")]

    asset = repository.add_scene_asset({
        "scene_id": scene_a["id"], "asset_type": "stock_footage", "stock_footage_keywords": ["hands", "desk"],
    })
    assert repository.get_scene_asset(asset["id"])["stock_footage_keywords"] == ["hands", "desk"]
    bare = repository.add_scene_asset({"scene_id": scene_a["id"], "asset_type": "chart"})
    assert "stock_footage_keywords_json" not in bare and bare["stock_footage_keywords"] == []

    # Assets stay on their scene: identity and ownership fields are not editable
    for changes in ({"scene_id": scene_b["id"]}, {"id": "x"}, {"created_at": "2020-01-01"}, {}):
        with pytest.raises(ValueError):
            repository.update_scene_asset(asset["id"], changes)
    assert repository.get_scene_asset(asset["id"])["scene_id"] == scene_a["id"]
    with pytest.raises(ValueError, match="Invalid scene asset type"):
        repository.add_scene_asset({"scene_id": scene_a["id"], "asset_type": "hologram"})
    with pytest.raises(ValueError, match="not found"):
        repository.add_scene_asset({"scene_id": str(uuid.uuid4()), "asset_type": "chart"})

    # The primary asset must be one of the scene's own assets
    with pytest.raises(ValueError, match="does not belong"):
        repository.set_primary_asset(scene_b["id"], asset["id"])
    assert repository.set_primary_asset(scene_a["id"], asset["id"])["primary_asset_id"] == asset["id"]

    approved = repository.approve_scene_asset(bare["id"], "Clean chart")
    assert (approved["is_approved"], approved["approval_notes"]) == (1, "Clean chart")
    assert repository.update_scene_asset(bare["id"], {"is_approved": False})["is_approved"] == 0
    assert repository.update_scene_asset(str(uuid.uuid4()), {"file_path": "x"}) is None
    assert repository.get_scene_asset(str(uuid.uuid4())) is None
    assert [a["id"] for a in repository.get_assets_for_scene(scene_a["id"])] == [asset["id"], bare["id"]]


def test_create_script_provider_factory():
    """Test the script provider factory function."""
    # Test manual provider
    provider = create_script_provider("manual")
    assert isinstance(provider, ManualScriptProvider)
    assert provider.name == "manual"

    # Test default provider
    default_provider = create_script_provider()
    assert isinstance(default_provider, ManualScriptProvider)

    # Test invalid provider
    with pytest.raises(ValueError, match="Unknown script provider type"):
        create_script_provider("invalid_provider")


def test_create_scene_provider_factory():
    """Test the scene provider factory function."""
    # Test local provider
    provider = create_scene_provider("local")
    assert isinstance(provider, LocalSceneProvider)

    # Test invalid provider
    with pytest.raises(ValueError, match="Unknown scene provider type"):
        create_scene_provider("invalid_provider")
