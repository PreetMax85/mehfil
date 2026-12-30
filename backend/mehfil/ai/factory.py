"""Factory for constructing the configured AIProvider."""

from __future__ import annotations

from mehfil.ai.base import AIProvider
from mehfil.ai.gemini import GeminiAIProvider
from mehfil.ai.mock import MockAIProvider
from mehfil.config import Settings


def create_ai_provider(settings: Settings) -> AIProvider:
    """Return MockAIProvider (default) or GeminiAIProvider based on AI_PROVIDER."""
    if settings.ai_provider == "gemini":
        return GeminiAIProvider(settings)
    return MockAIProvider()
