"""Research artifact model and provider interfaces for documentary evidence validation.

The manual provider is always available; optional external providers require explicit
configuration and are called only when requested.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol


@dataclass
class ResearchArtifact:
    """A single evidence source linked to a documentary idea claim."""
    claim: str
    source_url: str
    publisher: str | None
    retrieval_date: str  # ISO format date string
    verification_status: str = "pending"
    verification_notes: str = ""
    id: str | None = None
    idea_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ResearchProvider(Protocol):
    name: str
    
    def research_idea(self, idea: dict, count: int = 3) -> list[ResearchArtifact]: ...


class ManualResearchProvider:
    """Manual research entry - users add sources themselves."""
    name = "manual"
    
    def research_idea(self, idea: dict, count: int = 3) -> list[ResearchArtifact]:
        # For manual provider, return an empty list - users will add sources via UI
        return []


class OpenAICompatibleResearchProvider:
    """Optional AI-assisted research provider."""
    name = "openai_compatible"
    
    def __init__(self, api_key: str, base_url: str, model: str):
        if not api_key:
            raise ValueError("An API key must be configured for the selected research provider.")
        self.api_key, self.base_url, self.model = api_key, base_url.rstrip("/"), model
    
    def research_idea(self, idea: dict, count: int = 3) -> list[ResearchArtifact]:
        """Generate research artifacts for a given idea."""
        prompt = (
            f"Find {count} credible, verifiable research sources for this psychology documentary idea:\n"
            f"Title: {idea['title']}\n"
            f"Description: {idea['description']}\n"
            f"Category: {idea['category']}\n\n"
            "Return a JSON object with a 'sources' array. Each source must contain:\n"
            "- 'claim': A specific factual claim from the idea that needs evidence\n"
            "- 'source_url': A publicly accessible URL to a reputable source\n"
            "- 'publisher': Name of the publisher/journal/organization\n"
            "- 'retrieval_date': Current date in YYYY-MM-DD format\n"
            "Focus on academic journals, credible news outlets, and reputable psychology sources. "
            "Do not include personal blogs or unverified claims."
        )
        
        request_data = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }).encode()
        
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=request_data, method="POST",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = json.loads(response.read())
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise RuntimeError("The configured research provider request failed.") from exc
        
        try:
            content = json.loads(payload["choices"][0]["message"]["content"])
            sources = content.get("sources") if isinstance(content, dict) else content
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("The configured research provider returned invalid JSON.") from exc
        
        if not isinstance(sources, list) or len(sources) != count:
            raise RuntimeError(f"The configured research provider must return exactly {count} sources.")
        
        artifacts = []
        for source in sources:
            if not isinstance(source, dict):
                raise RuntimeError("The configured research provider returned invalid source format.")
            
            required = ("claim", "source_url", "publisher", "retrieval_date")
            if any(not isinstance(source.get(field), str) or not source[field].strip() for field in required):
                raise RuntimeError("The configured research provider returned incomplete source fields.")
            
            artifacts.append(ResearchArtifact(
                claim=source["claim"],
                source_url=source["source_url"],
                publisher=source["publisher"],
                retrieval_date=source["retrieval_date"],
                verification_status="pending",
                verification_notes=""
            ))
        
        return artifacts


def create_research_provider() -> ResearchProvider | None:
    """Factory function to create the configured research provider."""
    from app.config import (
        DOCUMENTARY_RESEARCH_PROVIDER, DOCUMENTARY_RESEARCH_API_KEY,
        DOCUMENTARY_RESEARCH_API_BASE_URL, DOCUMENTARY_RESEARCH_MODEL
    )
    
    if DOCUMENTARY_RESEARCH_PROVIDER == "manual":
        return ManualResearchProvider()
    elif DOCUMENTARY_RESEARCH_PROVIDER == "openai_compatible":
        if not DOCUMENTARY_RESEARCH_API_KEY:
            raise ValueError("API key required for OpenAI-compatible research provider.")
        return OpenAICompatibleResearchProvider(
            DOCUMENTARY_RESEARCH_API_KEY,
            DOCUMENTARY_RESEARCH_API_BASE_URL,
            DOCUMENTARY_RESEARCH_MODEL
        )
    else:
        raise ValueError(f"Unsupported research provider: {DOCUMENTARY_RESEARCH_PROVIDER}")


def validate_verification_status(status: str) -> bool:
    """Validate that a verification status is valid."""
    return status in {"pending", "verified", "disputed", "unsupported"}