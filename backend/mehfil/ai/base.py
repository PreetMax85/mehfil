"""Protocol for pluggable AI enrichment and 768-dim multimodal embedding providers."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from mehfil.ai.schemas import AIEnrichmentSchema


@runtime_checkable
class AIProvider(Protocol):
    """Common interface implemented by GeminiAIProvider and MockAIProvider."""

    provider_name: str
    extractor_model: str

    async def enrich_media(
        self,
        *,
        text_hint: str = "",
        title_hint: str = "",
        media_category_hint: str | None = None,
        media_bytes: bytes | None = None,
        mime_type: str | None = None,
        filename: str = "",
        source_url: str | None = None,
    ) -> AIEnrichmentSchema: ...

    async def embed_text(self, text: str) -> list[float]: ...

    async def embed_multimodal(
        self,
        *,
        text: str,
        media_bytes: bytes | None = None,
        mime_type: str | None = None,
    ) -> list[float]: ...
