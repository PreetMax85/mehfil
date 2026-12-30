"""Strict Pydantic v2 structured extraction schema for Mehfil AI enrichment."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MediaCategory = Literal[
    "meme",
    "shayari",
    "video_clip",
    "gif",
    "voice_clip",
    "bgm_tune",
    "image",
]


class AIEnrichmentSchema(BaseModel):
    """Structured metadata extracted by Gemini Flash or deterministic MockAIProvider."""

    title: str = Field(..., min_length=1, max_length=240)
    media_category: MediaCategory
    ocr_text: str = ""
    spoken_transcript: str = ""
    romanized_hinglish: str = ""
    original_script: str = ""
    scene_description: str = ""
    meme_template: str = ""
    mood_tags: list[str] = Field(default_factory=list)
    situation_triggers: list[str] = Field(default_factory=list)
    detected_languages: list[str] = Field(default_factory=list)
