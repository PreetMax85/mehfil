"""Pydantic v2 request and response DTOs matching PROJECT.md /api/v1 contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

MediaCategory = Literal[
    "meme", "shayari", "video_clip", "gif", "voice_clip", "bgm_tune", "image"
]


class HealthResponse(BaseModel):
    status: str
    db_ok: bool
    pgvector_version: str | None = None
    pg_trgm_ok: bool
    ai_provider: str
    downloader_mode: str
    storage_backend: str
    giphy_enabled: bool
    telegram_enabled: bool


class StatsResponse(BaseModel):
    total_items: int
    by_category: dict[str, int]
    favorites_count: int
    pinned_offline_count: int
    queue_pending_count: int


class ItemCardDTO(BaseModel):
    id: UUID
    title: str
    media_category: str
    source_channel: str
    source_url: str | None = None
    is_favorite: bool
    is_pinned_offline: bool
    share_count: int
    ai_status: str
    ocr_text: str = ""
    spoken_transcript: str = ""
    romanized_hinglish: str = ""
    original_script: str = ""
    scene_description: str = ""
    meme_template: str = ""
    user_note: str = ""
    mood_tags: list[str] = Field(default_factory=list)
    situation_triggers: list[str] = Field(default_factory=list)
    platform_metadata: dict[str, Any] = Field(default_factory=dict)
    media_id: UUID | None = None
    media_url: str | None = None
    thumbnail_url: str | None = None
    mime_type: str | None = None
    file_size_bytes: int = 0
    duration_ms: int | None = None
    width: int | None = None
    height: int | None = None
    created_at: datetime
    updated_at: datetime


class ItemMediaDTO(BaseModel):
    id: UUID
    role: str
    mime_type: str
    file_size_bytes: int
    url: str
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None


class TagDTO(BaseModel):
    id: UUID
    name: str
    slug: str
    kind: str
    item_count: int | None = None


class NearDuplicateEntryDTO(BaseModel):
    item: ItemCardDTO
    hamming_distance: int


class ItemDetailDTO(ItemCardDTO):
    media: list[ItemMediaDTO] = Field(default_factory=list)
    tags: list[TagDTO] = Field(default_factory=list)
    near_duplicates: list[NearDuplicateEntryDTO] = Field(default_factory=list)


class ItemsListResponse(BaseModel):
    items: list[ItemCardDTO]
    total: int


class ItemPatchRequest(BaseModel):
    title: str | None = None
    media_category: MediaCategory | None = None
    user_note: str | None = None
    is_favorite: bool | None = None
    is_pinned_offline: bool | None = None
    tags: list[str] | None = None


class FavoriteToggleRequest(BaseModel):
    is_favorite: bool | None = None


class PinOfflineToggleRequest(BaseModel):
    is_pinned_offline: bool | None = None


class FavoriteToggleResponse(BaseModel):
    id: UUID
    is_favorite: bool
    is_pinned_offline: bool


class SharedTelemetryResponse(BaseModel):
    id: UUID
    share_count: int


class DuplicatesResponse(BaseModel):
    item_id: UUID
    threshold: int
    duplicates: list[NearDuplicateEntryDTO]


class PocketDeckResponse(BaseModel):
    items: list[ItemCardDTO]
    total: int
    total_media_bytes: int


class UrlIngestRequest(BaseModel):
    url: str = Field(..., min_length=4, max_length=4096)
    user_note: str = ""
    collection_id: UUID | None = None


class UrlIngestResponse(BaseModel):
    job_id: UUID | None = None
    status: str
    deduplicated: bool
    existing_item_id: UUID | None = None


class UploadIngestResponse(BaseModel):
    job_id: UUID | None = None
    item_id: UUID | None = None
    status: str
    deduplicated: bool
    near_duplicate_item_id: UUID | None = None


class TextIngestRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=20000)
    title: str | None = None
    media_category: MediaCategory = "shayari"
    user_note: str = ""


class TextIngestResponse(BaseModel):
    item: ItemCardDTO
    job_id: UUID | None = None
    deduplicated: bool


class ShareIngestResponse(BaseModel):
    status: Literal["queued", "deduplicated", "created"]
    job_ids: list[UUID] = Field(default_factory=list)
    item_id: UUID | None = None
    deduplicated: bool
    detected_channel: Literal["file", "url", "text"]


class ExportImportResponse(BaseModel):
    source_detected: str
    parsed_total: int
    enqueued: int
    duplicates_skipped: int
    invalid_skipped: int
    job_ids_sample: list[UUID]


class WatchInboxScanResponse(BaseModel):
    scanned: int
    enqueued: int
    duplicates_skipped: int
    ignored: int


class JobActionResponse(BaseModel):
    job_id: UUID
    status: str


class CollectionCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    slug: str | None = None
    description: str = ""
    is_offline_deck: bool = False


class CollectionAddItemRequest(BaseModel):
    item_id: UUID
    position: int = 0
