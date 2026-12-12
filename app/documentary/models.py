"""Request models for documentary project management.

A project row carries three independent fields:

- ``stage`` is the workflow position (``ProjectStage``).
- ``status`` is the stage label. Its allowed values are fixed by a CHECK
  constraint in the deployed table, so it cannot hold working states.
- ``workflow_status`` holds the working state (``ProjectWorkflowStatus``).
"""

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProjectStage(str, Enum):
    """Workflow stages of a documentary project."""
    IDEA_GENERATION = "idea_generation"
    RESEARCH = "research"
    SCRIPTWRITING = "scriptwriting"
    PRODUCTION = "production"
    REVIEW = "review"
    COMPLETE = "complete"
    ARCHIVED = "archived"


class ProjectStatus(str, Enum):
    """Stage labels allowed in the project `status` column."""
    IDEA = "idea"
    RESEARCH = "research"
    SCRIPT = "script"
    PRODUCTION = "production"
    REVIEW = "review"
    COMPLETE = "complete"
    ARCHIVED = "archived"


class ProjectWorkflowStatus(str, Enum):
    """Working state of a project, independent of its stage."""
    ACTIVE = "active"
    PAUSED = "paused"
    BLOCKED = "blocked"


class ProjectPriority(str, Enum):
    """Priority levels for projects."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


def _clean_markets(markets: Optional[List[str]]) -> Optional[List[str]]:
    if markets is None:
        return None
    cleaned = [market.strip() for market in markets]
    if any(not market for market in cleaned):
        raise ValueError("Target markets cannot be empty strings")
    return cleaned


class ProjectCreateRequest(BaseModel):
    """Request model for starting a documentary project from an idea."""
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=1000)
    idea_id: str = Field(min_length=1)
    target_markets: Optional[List[str]] = None
    target_runtime_minutes: int = Field(default=10, ge=8, le=15)
    estimated_budget: Optional[float] = Field(None, ge=0)
    priority: ProjectPriority = ProjectPriority.MEDIUM
    notes: Optional[str] = Field(default=None, max_length=4000)

    @field_validator("name")
    @classmethod
    def name_not_empty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Project name cannot be empty")
        return value

    @field_validator("description")
    @classmethod
    def description_not_empty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Project description cannot be empty")
        return value

    @field_validator("target_markets")
    @classmethod
    def markets_not_empty(cls, value):
        return _clean_markets(value)


class ProjectUpdateRequest(BaseModel):
    """Request model for updating project metadata. Omitted fields are kept."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, min_length=1, max_length=1000)
    target_markets: Optional[List[str]] = None
    target_runtime_minutes: Optional[int] = Field(default=None, ge=8, le=15)
    estimated_budget: Optional[float] = Field(default=None, ge=0)
    priority: Optional[ProjectPriority] = None
    notes: Optional[str] = Field(default=None, max_length=4000)

    @field_validator("name")
    @classmethod
    def name_not_empty_if_provided(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("Project name cannot be empty")
        return value

    @field_validator("description")
    @classmethod
    def description_not_empty_if_provided(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("Project description cannot be empty")
        return value

    @field_validator("target_markets")
    @classmethod
    def markets_not_empty(cls, value):
        return _clean_markets(value)


class ProjectResponse(BaseModel):
    """Shape of a documentary project returned by the API."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    title: str
    description: str
    idea_id: Optional[str] = None
    stage: ProjectStage
    status: ProjectStatus
    workflow_status: ProjectWorkflowStatus
    target_markets: List[str]
    estimated_budget: Optional[float] = None
    priority: ProjectPriority
    notes: str
    created_at: str
    updated_at: str


class DocumentaryIdea(BaseModel):
    """Editorial summary of a documentary idea."""
    model_config = ConfigDict(from_attributes=True)

    title: str
    description: str
    category: str
    target_markets: List[str]
    search_terms: List[str]
    estimated_runtime_minutes: float
