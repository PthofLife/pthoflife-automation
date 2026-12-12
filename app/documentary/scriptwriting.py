"""Scriptwriting module for documentary scripts."""
import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Protocol

from pydantic import BaseModel, Field, field_validator


class ScriptSection(BaseModel):
    """A single section of a documentary script."""
    title: str
    content: str
    estimated_duration_minutes: float
    key_points: List[str]
    research_references: List[str] = Field(default_factory=list)
    visual_suggestions: List[str] = Field(default_factory=list)


class ClaimSource(BaseModel):
    """A claim with its research source reference."""
    claim: str
    research_artifact_id: str
    research_claim: str
    source_url: str


class ScriptStatus(str, Enum):
    """Status of a script."""
    DRAFT = "draft"
    REVIEWING = "reviewing"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class DocumentaryScript(BaseModel):
    """Complete documentary script."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    idea_id: str
    title: str
    hook: str
    introduction: str
    main_sections: List[ScriptSection]
    conclusion: str
    estimated_runtime_minutes: int
    word_count: int
    target_markets: List[str]
    claims_sources: List[ClaimSource]
    status: ScriptStatus = ScriptStatus.DRAFT
    provider: str
    provider_model: Optional[str] = None
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    approved_at: Optional[datetime] = None
    approved_by: Optional[str] = None
    revision_number: int = 1
    previous_script_id: Optional[str] = None
    notes: Optional[str] = None
    
    @field_validator('main_sections', mode='before')
    @classmethod
    def parse_main_sections(cls, v):
        """Parse main sections from JSON string if needed."""
        if isinstance(v, str):
            try:
                sections_data = json.loads(v)
                return [ScriptSection(**section) for section in sections_data]
            except (json.JSONDecodeError, TypeError):
                return v
        return v

    @field_validator('claims_sources', mode='before')
    @classmethod
    def parse_claims_sources(cls, v):
        """Parse claims sources from JSON string if needed."""
        if isinstance(v, str):
            try:
                claims_data = json.loads(v)
                return [ClaimSource(**claim) for claim in claims_data]
            except (json.JSONDecodeError, TypeError):
                return v
        return v

    @field_validator('target_markets', mode='before')
    @classmethod
    def parse_target_markets(cls, v):
        """Parse target markets from JSON string if needed."""
        if isinstance(v, str):
            try:
                return json.loads(v)
            except json.JSONDecodeError:
                return v
        return v

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for database storage."""
        data = self.model_dump()
        data['main_sections_json'] = json.dumps([
            section.model_dump() for section in self.main_sections
        ])
        data['claims_sources_json'] = json.dumps([
            claim.model_dump() for claim in self.claims_sources
        ])
        data['target_markets_json'] = json.dumps(self.target_markets)
        data['generated_at'] = self.generated_at.isoformat()
        if self.approved_at:
            data['approved_at'] = self.approved_at.isoformat()
        return data
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'DocumentaryScript':
        """Create from database dictionary."""
        # Convert JSON strings to Python objects
        if 'main_sections_json' in data:
            data['main_sections'] = json.loads(data['main_sections_json'])
            del data['main_sections_json']
        
        if 'claims_sources_json' in data:
            data['claims_sources'] = json.loads(data['claims_sources_json'])
            del data['claims_sources_json']
        
        if 'target_markets_json' in data:
            data['target_markets'] = json.loads(data['target_markets_json'])
            del data['target_markets_json']
        
        # Parse datetime strings
        if data.get('generated_at'):
            data['generated_at'] = datetime.fromisoformat(data['generated_at'])
        
        if data.get('approved_at'):
            data['approved_at'] = datetime.fromisoformat(data['approved_at'])
        
        return cls(**data)


class ScriptGenerationRequest(BaseModel):
    """Request for script generation."""
    target_duration_minutes: int = Field(default=10, ge=8, le=15, description="Target duration (8-15 minutes)")
    focus_areas: Optional[List[str]] = None
    target_audience: Optional[str] = None
    style_tone: Optional[str] = None
    include_visual_suggestions: bool = True
    revision_of: Optional[str] = None


class ScriptProvider(Protocol):
    """Protocol for script generation providers."""
    
    def generate_script(
        self,
        idea_title: str,
        idea_description: str,
        research_artifacts: List[Dict[str, Any]],
        request: ScriptGenerationRequest
    ) -> DocumentaryScript:
        """Generate a documentary script."""
        ...


class ManualScriptProvider:
    """Manual script provider for development/testing."""
    
    def __init__(self):
        self.name = "manual"
    
    def generate_script(
        self,
        idea_title: str,
        idea_description: str,
        research_artifacts: List[Dict[str, Any]],
        request: ScriptGenerationRequest
    ) -> DocumentaryScript:
        """Generate a simple manual script for testing."""
        
        # Create sample sections based on research
        main_sections = []
        claims_sources = []
        
        for i, artifact in enumerate(research_artifacts[:3]):
            section = ScriptSection(
                title=f"Key Finding {i + 1}: {artifact.get('claim', 'Research Finding').split(':')[0][:30]}...",
                content=f"This section explores {artifact.get('claim', 'an important finding')}. "
                       f"The research suggests that this has significant implications for our understanding "
                       f"of human behavior.",
                estimated_duration_minutes=request.target_duration_minutes / 3,
                key_points=[
                    f"Research shows: {artifact.get('claim', 'important finding')}",
                    "This affects daily decision making",
                    "Understanding this can improve outcomes"
                ],
                research_references=[artifact['id']],
                visual_suggestions=[
                    "Animated graphics showing the concept",
                    "Expert interview clips",
                    "Real-world application examples"
                ]
            )
            main_sections.append(section)
            
            # Create claim source reference
            claims_sources.append(ClaimSource(
                claim=artifact.get('claim', 'Research finding'),
                research_artifact_id=artifact['id'],
                research_claim=artifact.get('claim', 'Research claim'),
                source_url=artifact.get('source_url', 'https://example.com')
            ))
        
        # Calculate word count (rough estimate)
        word_count = len(idea_title.split()) + len(idea_description.split())
        for section in main_sections:
            word_count += len(section.content.split())
        
        return DocumentaryScript(
            idea_id="",  # Will be set by caller
            title=f"Documentary: {idea_title}",
            hook=f"What if everything you thought about {idea_title.split()[0]} was wrong?",
            introduction=f"Welcome to our exploration of {idea_title}. In this documentary, "
                        f"we'll uncover the latest research and insights into this fascinating topic.",
            main_sections=main_sections,
            conclusion="Understanding these concepts can help us make better decisions "
                      "and improve our lives. The research continues to evolve, "
                      "offering new insights into human behavior.",
            estimated_runtime_minutes=request.target_duration_minutes,
            word_count=word_count,
            target_markets=["USA", "UK", "Canada", "Australia"],
            claims_sources=claims_sources,
            provider=self.name,
            provider_model=None,
            status=ScriptStatus.DRAFT
        )


def create_script_provider(provider_type: str = "manual") -> ScriptProvider:
    """Create and return a script provider based on configuration."""
    if provider_type == "manual":
        return ManualScriptProvider()
    # Add other providers here as needed
    raise ValueError(f"Unknown script provider type: {provider_type}")