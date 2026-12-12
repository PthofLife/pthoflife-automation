"""Documentary routes: ideas, research, scripts, scenes, and projects."""
import json
import urllib.parse
from dataclasses import asdict
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.config import (
    DOCUMENTARY_IDEA_API_BASE_URL, DOCUMENTARY_IDEA_API_KEY,
    DOCUMENTARY_IDEA_MODEL, DOCUMENTARY_IDEA_PROVIDER,
)
from app.documentary.ideas import OpenAICompatibleIdeaProvider, generate_ideas
from app.documentary.models import ProjectCreateRequest, ProjectUpdateRequest, ProjectWorkflowStatus
from app.documentary.research import ResearchArtifact, create_research_provider
from app.documentary.repository import (
    SceneLockedError,
    add_research_artifact, add_scene, add_scene_asset, add_script,
    approve_scene_asset, create_idea_batch, create_project, delete_research_artifact,
    get_assets_for_scene, get_idea, get_project, get_research_for_idea,
    get_scene, get_scene_asset, get_scenes_for_script, get_script, get_scripts_for_idea,
    list_projects, set_primary_asset, update_idea_status, update_project, update_project_stage,
    update_project_status, update_research_artifact, update_scene, update_scene_asset,
    update_script_status,
)
from app.documentary.scene_planning import (
    MediaSource,
    SceneGenerationRequest as SceneProviderRequest,
    SceneStatus,
    SceneType,
    create_scene_provider,
)
from app.documentary.scriptwriting import ScriptGenerationRequest, ScriptStatus, create_script_provider

router = APIRouter(prefix="/api/documentaries", tags=["documentaries"])

VERIFICATION_STATUSES = ("pending", "verified", "disputed", "unsupported")


def _client_error(exc: ValueError) -> HTTPException:
    """Map a repository rejection to a client error."""
    return HTTPException(409 if isinstance(exc, SceneLockedError) else 422, str(exc))


def _absolute_http_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("must be an absolute http(s) URL")
    return value.strip()


def _iso_date(value: str) -> str:
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError("must use YYYY-MM-DD") from None
    return value


class GenerateIdeasRequest(BaseModel):
    count: int = Field(default=35, ge=30, le=70)


class ReviewIdeaRequest(BaseModel):
    status: str


class GenerateResearchRequest(BaseModel):
    count: int = Field(default=3, ge=1, le=10)


class AddResearchArtifactRequest(BaseModel):
    claim: str = Field(min_length=1, max_length=2000)
    source_url: str = Field(min_length=1, max_length=2000)
    publisher: Optional[str] = Field(default=None, max_length=500)
    retrieval_date: str

    @field_validator("claim")
    @classmethod
    def claim_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("claim cannot be blank")
        return value.strip()

    @field_validator("source_url")
    @classmethod
    def source_url_is_absolute(cls, value: str) -> str:
        return _absolute_http_url(value)

    @field_validator("retrieval_date")
    @classmethod
    def retrieval_date_is_iso(cls, value: str) -> str:
        return _iso_date(value)


class UpdateResearchArtifactRequest(BaseModel):
    verification_status: Optional[str] = None
    verification_notes: Optional[str] = Field(default=None, max_length=4000)
    claim: Optional[str] = None
    source_url: Optional[str] = None
    publisher: Optional[str] = None

    @field_validator("verification_status")
    @classmethod
    def status_is_known(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in VERIFICATION_STATUSES:
            raise ValueError(f"must be one of: {', '.join(VERIFICATION_STATUSES)}")
        return value

    @field_validator("claim")
    @classmethod
    def claim_not_blank(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.strip():
            raise ValueError("claim cannot be blank")
        return value.strip() if value is not None else value

    @field_validator("source_url")
    @classmethod
    def source_url_is_absolute(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else _absolute_http_url(value)


class UpdateProjectStageRequest(BaseModel):
    stage: str


class UpdateProjectStatusRequest(BaseModel):
    status: ProjectWorkflowStatus


class UpdateScriptRequest(BaseModel):
    status: Optional[ScriptStatus] = None
    approved_by: Optional[str] = Field(default=None, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=4000)


def _artifact_dict(artifact: ResearchArtifact) -> dict:
    return asdict(artifact)


def _script_dict(row: dict) -> dict:
    """Script row with its JSON columns decoded for API clients."""
    result = dict(row)
    for column, key in (
        ("main_sections_json", "main_sections"),
        ("claims_sources_json", "claims_sources"),
        ("target_markets_json", "target_markets"),
    ):
        result[key] = json.loads(result.pop(column) or "[]")
    return result


@router.post("/ideas", status_code=201)
def generate_and_save_ideas(payload: GenerateIdeasRequest = GenerateIdeasRequest()):
    # External provider adapters are intentionally not invoked by this stage.
    # Until explicitly implemented and enabled, local generation is the safe default.
    if DOCUMENTARY_IDEA_PROVIDER == "local":
        provider = None
    elif DOCUMENTARY_IDEA_PROVIDER == "openai_compatible":
        try:
            provider = OpenAICompatibleIdeaProvider(
                DOCUMENTARY_IDEA_API_KEY, DOCUMENTARY_IDEA_API_BASE_URL, DOCUMENTARY_IDEA_MODEL
            )
        except ValueError as exc:
            raise HTTPException(503, "Configure the selected documentary idea provider before using it.") from exc
    else:
        raise HTTPException(503, "The configured documentary idea provider is not supported.")
    try:
        ideas = generate_ideas(payload.count, provider=provider)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    provider_name = provider.name if provider else "local"
    return {"project": create_idea_batch(ideas, provider=provider_name)}


@router.get("/projects")
def documentary_projects():
    return {"projects": list_projects()}


@router.post("/projects", status_code=201)
def start_documentary_project(payload: ProjectCreateRequest):
    """Start an independent documentary project for an idea."""
    if not get_idea(payload.idea_id):
        raise HTTPException(404, "Documentary idea not found.")
    try:
        project = create_project(payload.model_dump(mode="json"))
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)
    return {"project": project}


@router.get("/projects/{project_id}")
def documentary_project(project_id: str):
    project = get_project(project_id)
    if not project:
        raise HTTPException(404, "Documentary project not found.")
    return {"project": project}


@router.patch("/projects/{project_id}")
def update_documentary_project(project_id: str, payload: ProjectUpdateRequest):
    """Update project metadata; omitted fields are kept."""
    changes = payload.model_dump(exclude_unset=True, mode="json")
    if not changes:
        raise HTTPException(422, "No fields to update.")
    try:
        project = update_project(project_id, changes)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)
    if not project:
        raise HTTPException(404, "Documentary project not found.")
    return {"project": project}


@router.patch("/projects/{project_id}/status")
def update_project_status_route(project_id: str, payload: UpdateProjectStatusRequest):
    """Set the working state (active, paused, or blocked) without changing the stage."""
    try:
        project = update_project_status(project_id, payload.status.value)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)
    if not project:
        raise HTTPException(404, "Documentary project not found.")
    return {"project": project}


@router.patch("/ideas/{idea_id}")
def review_idea(idea_id: str, payload: ReviewIdeaRequest):
    allowed = {"saved", "reviewing", "approved", "rejected"}
    if payload.status not in allowed:
        raise HTTPException(422, f"Status must be one of: {', '.join(sorted(allowed))}.")
    idea = update_idea_status(idea_id, payload.status)
    if not idea:
        raise HTTPException(404, "Documentary idea not found.")
    return {"idea": idea}


@router.post("/ideas/{idea_id}/research", status_code=201)
def generate_research(idea_id: str, payload: GenerateResearchRequest = GenerateResearchRequest()):
    """Generate research artifacts for an approved idea with the configured provider."""
    idea = get_idea(idea_id)
    if not idea:
        raise HTTPException(404, "Documentary idea not found.")

    if idea["status"] != "approved":
        raise HTTPException(409, "Only approved ideas can have research generated.")

    # Create research provider based on configuration
    try:
        provider = create_research_provider()
    except ValueError as exc:
        raise HTTPException(503, "Configure the selected research provider before using it.") from exc

    try:
        artifacts = provider.research_idea(idea, payload.count)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc

    return {
        "artifacts": [_artifact_dict(add_research_artifact(idea_id, artifact)) for artifact in artifacts],
        "provider": provider.name,
    }


@router.post("/ideas/{idea_id}/research/manual", status_code=201)
def add_manual_research(idea_id: str, payload: AddResearchArtifactRequest):
    """Manually add a research artifact."""
    if not get_idea(idea_id):
        raise HTTPException(404, "Documentary idea not found.")

    artifact = ResearchArtifact(
        claim=payload.claim,
        source_url=payload.source_url,
        publisher=payload.publisher,
        retrieval_date=payload.retrieval_date,
        verification_status="pending",
        verification_notes=""
    )

    try:
        saved = add_research_artifact(idea_id, artifact)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    return {"artifact": _artifact_dict(saved)}


@router.get("/ideas/{idea_id}/research")
def get_idea_research(idea_id: str):
    """Get all research artifacts for an idea."""
    if not get_idea(idea_id):
        raise HTTPException(404, "Documentary idea not found.")

    return {"artifacts": [_artifact_dict(artifact) for artifact in get_research_for_idea(idea_id)]}


@router.patch("/research/{artifact_id}")
def update_research(artifact_id: str, payload: UpdateResearchArtifactRequest):
    """Update a research artifact."""
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(422, "No fields to update.")

    try:
        updated = update_research_artifact(artifact_id, **updates)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    if not updated:
        raise HTTPException(404, "Research artifact not found.")

    return {"artifact": _artifact_dict(updated)}


@router.delete("/research/{artifact_id}")
def delete_research(artifact_id: str):
    """Delete a research artifact."""
    if not delete_research_artifact(artifact_id):
        raise HTTPException(404, "Research artifact not found.")
    return {"deleted": artifact_id}


@router.patch("/projects/{project_id}/stage")
def update_project_stage_route(project_id: str, payload: UpdateProjectStageRequest):
    """Move a project to a workflow stage."""
    try:
        project = update_project_stage(project_id, payload.stage)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    if not project:
        raise HTTPException(404, "Documentary project not found.")
    return {"project": project}


# Scriptwriting endpoints


@router.post("/ideas/{idea_id}/scripts", status_code=201)
def generate_script(idea_id: str, payload: ScriptGenerationRequest = ScriptGenerationRequest()):
    """Generate a documentary script from the verified research of an approved idea."""
    idea = get_idea(idea_id)
    if not idea:
        raise HTTPException(404, "Documentary idea not found.")

    if idea["status"] != "approved":
        raise HTTPException(409, "Only approved ideas can have scripts generated.")

    # Only reviewed evidence feeds the script; pending or disputed claims stay out.
    verified_research = [
        artifact for artifact in get_research_for_idea(idea_id)
        if artifact.verification_status == "verified"
    ]

    if not verified_research:
        raise HTTPException(409, "Need at least one verified research artifact to generate a script.")

    if payload.revision_of:
        previous = get_script(payload.revision_of)
        if previous is None or previous["idea_id"] != idea_id:
            raise HTTPException(422, "revision_of must reference a script of the same idea.")

    # Create script provider
    try:
        provider = create_script_provider()
    except ValueError as exc:
        raise HTTPException(503, "Configure the selected script provider before using it.") from exc

    # Generate script
    try:
        script = provider.generate_script(
            idea_title=idea["title"],
            idea_description=idea["description"],
            research_artifacts=[asdict(artifact) for artifact in verified_research],
            request=payload
        )
        script.idea_id = idea_id
        script.previous_script_id = payload.revision_of
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc

    # Save script
    try:
        saved_script = add_script(script)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    return {"script": _script_dict(get_script(saved_script.id))}


@router.get("/ideas/{idea_id}/scripts")
def get_idea_scripts(idea_id: str, include_archived: bool = False):
    """Get all scripts for an idea."""
    if not get_idea(idea_id):
        raise HTTPException(404, "Documentary idea not found.")

    return {"scripts": [_script_dict(script) for script in get_scripts_for_idea(idea_id, include_archived)]}


@router.get("/scripts/{script_id}")
def get_script_by_id(script_id: str):
    """Get a script by ID."""
    script = get_script(script_id)
    if not script:
        raise HTTPException(404, "Documentary script not found.")

    return {"script": _script_dict(script)}


@router.patch("/scripts/{script_id}")
def update_script(script_id: str, payload: UpdateScriptRequest):
    """Update a script's status, reviewer, or notes. Omitted fields are kept."""
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "No fields to update.")

    try:
        updated = update_script_status(script_id, **changes)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    if not updated:
        raise HTTPException(404, "Documentary script not found.")

    return {"script": _script_dict(updated)}


# Scene planning endpoints


class SceneGenerationRequest(BaseModel):
    """Request for scene generation."""
    target_total_duration: float = Field(default=600, gt=0, le=10800, description="Target total duration in seconds (10 minutes)")
    max_scenes: int = Field(default=20, ge=1, le=200, description="Maximum number of scenes")
    include_visual_prompts: bool = Field(default=True)
    include_stock_keywords: bool = Field(default=True)
    style_preferences: Optional[dict] = None


class UpdateSceneRequest(BaseModel):
    """Request for updating a scene. Omitted fields are kept."""
    title: Optional[str] = Field(default=None, min_length=1, max_length=300)
    description: Optional[str] = None
    scene_type: Optional[SceneType] = None
    start_time: Optional[float] = Field(default=None, ge=0)
    estimated_duration: Optional[float] = Field(default=None, gt=0)
    narration_text: Optional[str] = None
    visual_intent: Optional[str] = None
    status: Optional[SceneStatus] = None
    is_locked: Optional[bool] = None


class AddSceneAssetRequest(BaseModel):
    """Request for adding a scene asset."""
    asset_type: MediaSource
    file_path: Optional[str] = None
    file_url: Optional[str] = None
    thumbnail_path: Optional[str] = None
    generation_prompt: Optional[str] = None
    stock_footage_keywords: Optional[list] = None
    provider: Optional[str] = None
    provider_model: Optional[str] = None
    estimated_duration: float = Field(default=0, ge=0)


class UpdateSceneAssetRequest(BaseModel):
    """Request for updating a scene asset. Omitted fields are kept."""
    file_path: Optional[str] = None
    file_url: Optional[str] = None
    thumbnail_path: Optional[str] = None
    generation_prompt: Optional[str] = None
    is_approved: Optional[bool] = None
    approval_notes: Optional[str] = None


@router.post("/scripts/{script_id}/scenes", status_code=201)
def generate_scenes(script_id: str, payload: SceneGenerationRequest = SceneGenerationRequest()):
    """Generate scenes for an approved script. Existing scenes are kept."""
    script = get_script(script_id)
    if not script:
        raise HTTPException(404, "Documentary script not found.")

    if script["status"] != "approved":
        raise HTTPException(409, "Only approved scripts can have scenes generated.")

    # Create scene provider
    try:
        provider = create_scene_provider("local")
    except ValueError as exc:
        raise HTTPException(503, "Configure the selected scene provider before using it.") from exc

    # Generate scenes
    try:
        request = SceneProviderRequest(
            script_id=script_id,
            target_total_duration=payload.target_total_duration,
            max_scenes=payload.max_scenes,
            include_visual_prompts=payload.include_visual_prompts,
            include_stock_keywords=payload.include_stock_keywords,
            style_preferences=payload.style_preferences or {}
        )

        scenes = provider.generate_scenes(request)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc

    # Save scenes
    saved_scenes = [add_scene(scene.model_dump()) for scene in scenes]

    return {"scenes": saved_scenes, "count": len(saved_scenes)}


@router.get("/scripts/{script_id}/scenes")
def get_script_scenes(script_id: str, include_archived: bool = False):
    """Get all scenes for a script."""
    if not get_script(script_id):
        raise HTTPException(404, "Documentary script not found.")

    scenes = get_scenes_for_script(script_id, include_archived)

    return {"scenes": scenes, "count": len(scenes)}


@router.get("/scenes/{scene_id}")
def get_scene_by_id(scene_id: str):
    """Get a scene by ID."""
    scene = get_scene(scene_id)
    if not scene:
        raise HTTPException(404, "Documentary scene not found.")

    return {"scene": scene}


@router.patch("/scenes/{scene_id}")
def update_scene_route(scene_id: str, payload: UpdateSceneRequest):
    """Update a scene."""
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(422, "No fields to update.")

    try:
        updated = update_scene(scene_id, updates)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    if not updated:
        raise HTTPException(404, "Documentary scene not found.")

    return {"scene": updated}


@router.post("/scenes/{scene_id}/assets", status_code=201)
def add_asset_to_scene(scene_id: str, payload: AddSceneAssetRequest):
    """Add an asset to a scene."""
    if not get_scene(scene_id):
        raise HTTPException(404, "Documentary scene not found.")

    asset_data = {
        "scene_id": scene_id,
        "asset_type": payload.asset_type.value,
        "file_path": payload.file_path,
        "file_url": payload.file_url,
        "thumbnail_path": payload.thumbnail_path,
        "generation_prompt": payload.generation_prompt,
        "stock_footage_keywords": payload.stock_footage_keywords or [],
        "provider": payload.provider,
        "provider_model": payload.provider_model,
        "estimated_duration": payload.estimated_duration
    }

    try:
        asset = add_scene_asset(asset_data)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    return {"asset": asset}


@router.get("/scenes/{scene_id}/assets")
def get_scene_assets(scene_id: str):
    """Get all assets for a scene."""
    if not get_scene(scene_id):
        raise HTTPException(404, "Documentary scene not found.")

    assets = get_assets_for_scene(scene_id)

    return {"assets": assets, "count": len(assets)}


@router.get("/assets/{asset_id}")
def get_asset_by_id(asset_id: str):
    """Get a scene asset by ID."""
    asset = get_scene_asset(asset_id)
    if not asset:
        raise HTTPException(404, "Scene asset not found.")

    return {"asset": asset}


@router.patch("/assets/{asset_id}")
def update_scene_asset_route(asset_id: str, payload: UpdateSceneAssetRequest):
    """Update a scene asset."""
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(422, "No fields to update.")

    try:
        updated = update_scene_asset(asset_id, updates)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    if not updated:
        raise HTTPException(404, "Scene asset not found.")

    return {"asset": updated}


@router.post("/assets/{asset_id}/approve")
def approve_asset(asset_id: str, notes: str = ""):
    """Approve a scene asset."""
    try:
        approved = approve_scene_asset(asset_id, notes)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    if not approved:
        raise HTTPException(404, "Scene asset not found.")

    return {"asset": approved}


@router.post("/scenes/{scene_id}/primary-asset/{asset_id}")
def set_scene_primary_asset(scene_id: str, asset_id: str):
    """Set the primary asset for a scene."""
    if not get_scene(scene_id):
        raise HTTPException(404, "Documentary scene not found.")

    if not get_scene_asset(asset_id):
        raise HTTPException(404, "Scene asset not found.")

    try:
        updated = set_primary_asset(scene_id, asset_id)
    except (ValueError, SceneLockedError) as exc:
        raise _client_error(exc)

    if not updated:
        raise HTTPException(404, "Documentary scene not found.")

    return {"scene": updated}
