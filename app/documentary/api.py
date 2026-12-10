"""Documentary foundation and idea-generation routes."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import (
    DOCUMENTARY_IDEA_API_BASE_URL, DOCUMENTARY_IDEA_API_KEY,
    DOCUMENTARY_IDEA_MODEL, DOCUMENTARY_IDEA_PROVIDER,
)
from app.documentary.ideas import OpenAICompatibleIdeaProvider, generate_ideas
from app.documentary.repository import create_idea_batch, get_idea, get_project, list_projects, update_idea_status

router = APIRouter(prefix="/api/documentaries", tags=["documentaries"])


class GenerateIdeasRequest(BaseModel):
    count: int = Field(default=35, ge=30, le=70)


class ReviewIdeaRequest(BaseModel):
    status: str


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


@router.get("/projects/{project_id}")
def documentary_project(project_id: str):
    project = get_project(project_id)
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
