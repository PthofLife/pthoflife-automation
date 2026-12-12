"""Scene planning and visual prompt generation for documentary production."""

import json
import uuid
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any
from enum import Enum
from pydantic import BaseModel, ConfigDict, Field


class SceneType(str, Enum):
    """Types of documentary scenes."""
    INTRODUCTION = "introduction"
    NARRATION = "narration"
    VISUALIZATION = "visualization"
    EXPERT_INTERVIEW = "expert_interview"
    CASE_STUDY = "case_study"
    DATA_VISUALIZATION = "data_visualization"
    CONCLUSION = "conclusion"
    TRANSITION = "transition"


class MediaSource(str, Enum):
    """Sources for media assets."""
    AI_GENERATED = "ai_generated"
    STOCK_FOOTAGE = "stock_footage"
    USER_UPLOADED = "user_uploaded"
    SCREEN_RECORDING = "screen_recording"
    ANIMATION = "animation"
    CHART = "chart"


class SceneStatus(str, Enum):
    """Status of scene planning."""
    PLANNED = "planned"
    MEDIA_GENERATED = "media_generated"
    MEDIA_APPROVED = "media_approved"
    MEDIA_REJECTED = "media_rejected"
    READY_FOR_ASSEMBLY = "ready_for_assembly"
    IN_ASSEMBLY = "in_assembly"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class VisualPrompt(BaseModel):
    """Visual prompt for AI image/video generation."""
    description: str = Field(..., description="Detailed description of the visual scene")
    style: str = Field(default="cinematic documentary", description="Art style reference")
    mood: str = Field(default="professional, educational", description="Mood/atmosphere")
    color_palette: str = Field(default="natural, muted colors", description="Color scheme")
    composition: str = Field(default="rule of thirds, balanced", description="Composition guidelines")
    lighting: str = Field(default="soft, natural lighting", description="Lighting requirements")
    aspect_ratio: str = Field(default="16:9", description="Aspect ratio for the scene")


class StockFootageKeyword(BaseModel):
    """Keywords for stock footage search."""
    primary: str = Field(..., description="Primary search keyword")
    secondary: List[str] = Field(default_factory=list, description="Secondary keywords")
    concepts: List[str] = Field(default_factory=list, description="Related concepts")
    usage_context: str = Field(default="", description="How the footage will be used")


class SceneAsset(BaseModel):
    """Media asset for a scene."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    scene_id: str
    asset_type: MediaSource
    file_path: Optional[str] = None
    file_url: Optional[str] = None
    thumbnail_path: Optional[str] = None
    generation_prompt: Optional[str] = None
    stock_footage_keywords: Optional[List[StockFootageKeyword]] = None
    provider: Optional[str] = None
    provider_model: Optional[str] = None
    estimated_duration: float = Field(default=0, description="Duration in seconds")
    is_approved: bool = False
    approval_notes: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class DocumentaryScene(BaseModel):
    """A single scene in a documentary."""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    script_id: str = Field(..., description="ID of the parent script")
    title: str = Field(..., description="Scene title")
    description: str = Field(..., description="Detailed scene description")
    scene_type: SceneType = Field(default=SceneType.NARRATION)
    
    # Timing
    start_time: float = Field(default=0, description="Start time in script (seconds)")
    estimated_duration: float = Field(default=15, description="Estimated duration in seconds")
    
    # Narration
    narration_text: str = Field(..., description="Narration/voiceover text")
    narration_style: str = Field(default="calm, authoritative, educational")
    
    # Visual planning
    visual_intent: str = Field(..., description="Visual storytelling intent")
    visual_prompt: Optional[VisualPrompt] = None
    stock_footage_keywords: Optional[List[StockFootageKeyword]] = None
    
    # Assets
    assets: List[SceneAsset] = Field(default_factory=list)
    primary_asset_id: Optional[str] = None
    
    # Status
    status: SceneStatus = Field(default=SceneStatus.PLANNED)
    is_locked: bool = Field(default=False, description="If scene is finalized")
    
    # Faceless psychology optimization
    faceless_techniques: List[str] = Field(default_factory=lambda: [
        "hands demonstrating concepts",
        "object symbolism",
        "text overlays",
        "motion graphics",
        "subtle animations"
    ])
    
    # Metadata
    order_index: int = Field(default=0, description="Scene order in documentary")
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    model_config = ConfigDict(use_enum_values=True)


class SceneGenerationRequest(BaseModel):
    """Request for scene generation."""
    script_id: str
    target_total_duration: float = Field(default=600, gt=0, description="Target total duration in seconds (10 minutes)")
    max_scenes: int = Field(default=20, ge=1, description="Maximum number of scenes")
    include_visual_prompts: bool = Field(default=True)
    include_stock_keywords: bool = Field(default=True)
    style_preferences: Dict[str, Any] = Field(default_factory=dict)


class SceneProvider:
    """Base class for scene generation providers."""
    
    def generate_scenes(self, request: SceneGenerationRequest) -> List[DocumentaryScene]:
        """Generate scenes from a script."""
        raise NotImplementedError
    
    def generate_visual_prompt(self, scene: DocumentaryScene) -> VisualPrompt:
        """Generate visual prompt for a scene."""
        raise NotImplementedError
    
    def generate_stock_keywords(self, scene: DocumentaryScene) -> List[StockFootageKeyword]:
        """Generate stock footage keywords for a scene."""
        raise NotImplementedError


class LocalSceneProvider(SceneProvider):
    """Local scene generator without external API calls."""
    
    def __init__(self):
        self.scene_templates = {
            SceneType.INTRODUCTION: {
                "duration": 30,
                "narration_style": "engaging, curious, sets up the question",
                "visual_style": "intriguing, establishes context"
            },
            SceneType.NARRATION: {
                "duration": 20,
                "narration_style": "calm, authoritative, explanatory",
                "visual_style": "illustrative, metaphorical"
            },
            SceneType.VISUALIZATION: {
                "duration": 25,
                "narration_style": "descriptive, immersive",
                "visual_style": "cinematic, symbolic"
            },
            SceneType.CASE_STUDY: {
                "duration": 40,
                "narration_style": "storytelling, relatable",
                "visual_style": "documentary, authentic"
            },
            SceneType.DATA_VISUALIZATION: {
                "duration": 30,
                "narration_style": "precise, data-driven",
                "visual_style": "clean, informative"
            },
            SceneType.CONCLUSION: {
                "duration": 35,
                "narration_style": "reflective, conclusive",
                "visual_style": "resolved, forward-looking"
            },
            SceneType.TRANSITION: {
                "duration": 10,
                "narration_style": "transitional, connecting",
                "visual_style": "smooth, bridging"
            }
        }
    
    def generate_scenes(self, request: SceneGenerationRequest) -> List[DocumentaryScene]:
        """Generate template scenes for a script without external calls.

        The scenes follow the fixed type sequence below; they are not derived
        from the script text. Their count is capped by ``max_scenes`` and their
        durations are scaled so the sequence totals ``target_total_duration``.
        """
        scenes = []

        # Example scene generation logic
        scene_types = [
            SceneType.INTRODUCTION,
            SceneType.NARRATION,
            SceneType.VISUALIZATION,
            SceneType.CASE_STUDY,
            SceneType.DATA_VISUALIZATION,
            SceneType.CONCLUSION
        ][:max(1, request.max_scenes)]
        template_total = sum(self.scene_templates[scene_type]["duration"] for scene_type in scene_types)
        
        current_time = 0
        for i, scene_type in enumerate(scene_types):
            template = self.scene_templates[scene_type]
            duration = request.target_total_duration * template["duration"] / template_total
            
            scene = DocumentaryScene(
                script_id=request.script_id,
                title=f"{scene_type.value.title()} Scene {i+1}",
                description=f"Scene illustrating {scene_type.value} concepts",
                scene_type=scene_type,
                start_time=current_time,
                estimated_duration=duration,
                narration_text=f"Narration for {scene_type.value} section...",
                narration_style=template["narration_style"],
                visual_intent=f"Visualize {scene_type.value} concepts",
                order_index=i
            )
            
            if request.include_visual_prompts:
                scene.visual_prompt = self.generate_visual_prompt(scene)
            
            if request.include_stock_keywords:
                scene.stock_footage_keywords = self.generate_stock_keywords(scene)
            
            scenes.append(scene)
            current_time += duration
        
        return scenes
    
    def generate_visual_prompt(self, scene: DocumentaryScene) -> VisualPrompt:
        """Generate visual prompt for psychology/human behavior content."""
        prompts = {
            SceneType.INTRODUCTION: VisualPrompt(
                description="Opening shot establishing the psychological concept. Use symbolic imagery that represents human thought or behavior patterns.",
                style="cinematic documentary with subtle visual metaphors",
                mood="curious, thought-provoking",
                color_palette="warm, inviting colors with psychological depth",
                composition="establishing shot with room for text overlay",
                lighting="soft, directional light creating depth"
            ),
            SceneType.NARRATION: VisualPrompt(
                description="Visual representation of psychological principles. Show abstract concepts through relatable, everyday situations.",
                style="clean, modern documentary style",
                mood="educational, insightful",
                color_palette="natural tones with accent colors for emphasis",
                composition="rule of thirds with clear focal point",
                lighting="even, natural lighting"
            ),
            SceneType.VISUALIZATION: VisualPrompt(
                description="Metaphorical visualization of psychological processes. Use symbolic objects and subtle animations.",
                style="abstract, symbolic with documentary realism",
                mood="insightful, revealing",
                color_palette="contrasting colors to highlight relationships",
                composition="dynamic, layered composition",
                lighting="dramatic lighting to emphasize key elements"
            ),
            SceneType.CASE_STUDY: VisualPrompt(
                description="Documentary-style recreation of psychological case study. Focus on human elements without showing faces.",
                style="authentic documentary recreation",
                mood="relatable, human-centered",
                color_palette="natural, authentic colors",
                composition="observational, candid framing",
                lighting="available light, naturalistic"
            ),
            SceneType.DATA_VISUALIZATION: VisualPrompt(
                description="Clean data visualization of psychological research findings. Animated charts and statistics.",
                style="infographic, data-driven",
                mood="factual, evidence-based",
                color_palette="professional, accessible color scheme",
                composition="clear hierarchy of information",
                lighting="even, studio lighting"
            ),
            SceneType.CONCLUSION: VisualPrompt(
                description="Closing visual summarizing key psychological insights. Symbolic imagery representing resolution.",
                style="cinematic, conclusive",
                mood="resolved, forward-looking",
                color_palette="harmonious, resolved color scheme",
                composition="balanced, final composition",
                lighting="warm, concluding light"
            )
        }
        
        scene_type_str = scene.scene_type.value if hasattr(scene.scene_type, 'value') else scene.scene_type
        return prompts.get(scene.scene_type, VisualPrompt(
            description=f"Visual representation of {scene_type_str}",
            style="cinematic documentary",
            mood="professional, educational"
        ))
    
    def generate_stock_keywords(self, scene: DocumentaryScene) -> List[StockFootageKeyword]:
        """Generate stock footage keywords for psychology content."""
        keyword_sets = {
            SceneType.INTRODUCTION: [
                StockFootageKeyword(
                    primary="psychology concept",
                    secondary=["human behavior", "thought process", "mind"],
                    concepts=["cognition", "awareness", "understanding"],
                    usage_context="Introducing psychological concepts"
                )
            ],
            SceneType.NARRATION: [
                StockFootageKeyword(
                    primary="human interaction",
                    secondary=["social behavior", "communication", "relationships"],
                    concepts=["social psychology", "interpersonal dynamics"],
                    usage_context="Illustrating psychological principles"
                )
            ],
            SceneType.VISUALIZATION: [
                StockFootageKeyword(
                    primary="abstract concepts",
                    secondary=["metaphorical", "symbolic", "visual metaphor"],
                    concepts=["psychological processes", "mental models"],
                    usage_context="Visualizing abstract psychological ideas"
                )
            ],
            SceneType.CASE_STUDY: [
                StockFootageKeyword(
                    primary="documentary style",
                    secondary=["real life", "authentic", "human experience"],
                    concepts=["case study", "real-world example"],
                    usage_context="Documentary recreation of psychological cases"
                )
            ],
            SceneType.DATA_VISUALIZATION: [
                StockFootageKeyword(
                    primary="data visualization",
                    secondary=["charts", "graphs", "statistics"],
                    concepts=["research data", "psychological studies"],
                    usage_context="Presenting psychological research findings"
                )
            ]
        }
        
        scene_type_str = scene.scene_type.value if hasattr(scene.scene_type, 'value') else scene.scene_type
        return keyword_sets.get(scene.scene_type, [
            StockFootageKeyword(
                primary="psychology documentary",
                secondary=["educational", "informative"],
                concepts=[scene_type_str],
                usage_context=f"Scene for {scene_type_str}"
            )
        ])


def create_scene_provider(provider_type: str = "local") -> SceneProvider:
    """Factory function to create scene providers."""
    if provider_type == "local":
        return LocalSceneProvider()
    # Add other providers here as needed
    raise ValueError(f"Unknown scene provider type: {provider_type}")