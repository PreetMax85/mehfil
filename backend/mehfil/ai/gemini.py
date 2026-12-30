"""Google Gemini Flash structured extraction & gemini-embedding-2 (768-dim, NO task_type)."""

from __future__ import annotations

import asyncio
import json
import math
from typing import Any

from google import genai
from google.genai import types

from mehfil.ai.schemas import AIEnrichmentSchema
from mehfil.config import Settings

_EXTRACTION_PROMPT = """\
You are indexing a personal entertainment vault called Mehfil containing memes,
GIFs, Instagram Reels, Reddit clips, Hindi/Urdu shayaris (Devanagari, Urdu Nastaliq,
and Roman Hinglish), voice clips, and background tunes.

Extract concise, searchable metadata matching the requested JSON schema:
- Preserve any Devanagari or Urdu Nastaliq script VERBATIM in `original_script`.
- Always provide phonetic `romanized_hinglish` when Hindi/Urdu is present.
- Capture on-screen meme text in `ocr_text` and spoken dialogue in `spoken_transcript`.
- Add 3-6 concise lowercase `mood_tags` and 2-5 `situation_triggers` (when to send this to friends).
- Never invent tags unrelated to the media or text.
"""


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        out = [0.0] * len(vec)
        if out:
            out[0] = 1.0
        return out
    return [v / norm for v in vec]


class GeminiAIProvider:
    """Real Google GenAI SDK adapter using Gemini Flash + gemini-embedding-2."""

    provider_name = "gemini"

    def __init__(self, settings: Settings) -> None:
        if not settings.gemini_api_key.strip():
            raise ValueError("GEMINI_API_KEY must be set when AI_PROVIDER=gemini.")
        self._client = genai.Client(api_key=settings.gemini_api_key.strip())
        self.extractor_model = settings.gemini_flash_model
        self.embedding_model = settings.gemini_embedding_model
        self.embedding_dimensions = settings.embedding_dimensions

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
    ) -> AIEnrichmentSchema:
        parts: list[Any] = [_EXTRACTION_PROMPT]
        hints: list[str] = []
        if title_hint:
            hints.append(f"Title hint: {title_hint}")
        if text_hint:
            hints.append(f"Text / caption: {text_hint}")
        if media_category_hint:
            hints.append(f"Suggested category: {media_category_hint}")
        if filename:
            hints.append(f"Filename: {filename}")
        if source_url:
            hints.append(f"Source URL: {source_url}")
        if hints:
            parts.append("\n".join(hints))

        if media_bytes and mime_type:
            parts.append(types.Part.from_bytes(data=media_bytes, mime_type=mime_type))

        def _call() -> AIEnrichmentSchema:
            response = self._client.models.generate_content(
                model=self.extractor_model,
                contents=parts,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=AIEnrichmentSchema,
                ),
            )
            raw_text = response.text or "{}"
            data = json.loads(raw_text)
            return AIEnrichmentSchema.model_validate(data)

        return await asyncio.to_thread(_call)

    async def embed_text(self, text: str) -> list[float]:
        return await self.embed_multimodal(text=text)

    async def embed_multimodal(
        self,
        *,
        text: str,
        media_bytes: bytes | None = None,
        mime_type: str | None = None,
    ) -> list[float]:
        contents: list[Any] = []
        if text.strip():
            contents.append(text.strip())
        if media_bytes and mime_type:
            contents.append(types.Part.from_bytes(data=media_bytes, mime_type=mime_type))
        if not contents:
            contents.append("mehfil")

        def _call() -> list[float]:
            # Explicitly omit `task_type` per gemini-embedding-2 contract.
            response = self._client.models.embed_content(
                model=self.embedding_model,
                contents=contents,
                config=types.EmbedContentConfig(
                    output_dimensionality=self.embedding_dimensions,
                ),
            )
            embeddings = response.embeddings or []
            if not embeddings or not embeddings[0].values:
                raise RuntimeError("Gemini embed_content returned empty embedding vector.")
            return _l2_normalize([float(x) for x in embeddings[0].values])

        return await asyncio.to_thread(_call)
