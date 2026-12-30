"""Mehfil AI enrichment, 768-dim multimodal embeddings, fixtures & Giphy discovery."""

from mehfil.ai.base import AIProvider
from mehfil.ai.discover import clamp_giphy_query, discover_similar_by_query
from mehfil.ai.factory import create_ai_provider
from mehfil.ai.fixtures import CURATED_FIXTURES, generate_fixture_media
from mehfil.ai.mock import MockAIProvider, build_embedding_text, normalize_hinglish_py
from mehfil.ai.schemas import AIEnrichmentSchema

__all__ = [
    "AIEnrichmentSchema",
    "AIProvider",
    "CURATED_FIXTURES",
    "MockAIProvider",
    "build_embedding_text",
    "clamp_giphy_query",
    "create_ai_provider",
    "discover_similar_by_query",
    "generate_fixture_media",
    "normalize_hinglish_py",
]
