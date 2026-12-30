"""Raw async SQL repositories for Mehfil vault entities (zero ORM).

Covers items CRUD, SHA-256 & canonical-URL exact deduplication, 64-bit unsigned
pHash near-duplicate detection via PostgreSQL ``bit_count(phash # target)``,
JSONB ``platform_metadata`` containment queries, transcripts, tags, collections,
Pocket Deck, vault stats, and DB health checks.
"""

from __future__ import annotations

from collections.abc import Sequence
import hashlib
import re
from typing import Any
from uuid import UUID

from pgvector import Vector
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

ALLOWED_MEDIA_CATEGORIES = frozenset(
    {"meme", "shayari", "video_clip", "gif", "voice_clip", "bgm_tune", "image"}
)
ALLOWED_SOURCE_CHANNELS = frozenset(
    {
        "share_target",
        "direct_upload",
        "watch_inbox",
        "instagram_export",
        "reddit_export",
        "telegram",
        "manual_url",
        "seed",
    }
)
ALLOWED_MEDIA_ROLES = frozenset(
    {"original", "playable", "thumbnail", "keyframe", "audio"}
)
ALLOWED_TAG_KINDS = frozenset({"mood", "situation", "user", "platform"})
ALLOWED_TAG_SOURCES = frozenset({"ai", "user", "import"})
ALLOWED_AI_STATUSES = frozenset({"pending", "enriched", "failed"})

_HEX_16_RE = re.compile(r"^[0-9a-fA-F]{16}$")
_BITS_64_RE = re.compile(r"^[01]{64}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SLUG_SEP_RE = re.compile(r"[^a-z0-9]+")


# ---------------------------------------------------------------------------
# Normalization & validation helpers
# ---------------------------------------------------------------------------


def phash_hex_to_bits(hex_str: str) -> str:
    """Convert a 16-char unsigned 64-bit hex pHash into a 64-char '0'/'1' bitstring."""
    cleaned = hex_str.strip()
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    if not _HEX_16_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid 64-bit pHash hex string (expected 16 hex chars): {hex_str!r}"
        )
    return f"{int(cleaned, 16):064b}"


def bits_to_phash_hex(bits: str) -> str:
    """Convert a 64-char '0'/'1' bitstring into a 16-char lowercase hex pHash."""
    cleaned = validate_phash_bits(bits)
    return f"{int(cleaned, 2):016x}"


def validate_phash_bits(bits: str) -> str:
    """Validate and return a 64-character '0'/'1' bitstring for PostgreSQL BIT(64)."""
    cleaned = bits.strip()
    if not _BITS_64_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid 64-bit pHash bitstring (expected 64 chars of '0'/'1'): {bits!r}"
        )
    return cleaned


def slugify_tag(name: str) -> str:
    """Create a deterministic URL-safe tag/collection slug."""
    cleaned = _SLUG_SEP_RE.sub("-", name.strip().lower()).strip("-")
    if cleaned:
        return cleaned
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]


def to_pgvector(vec: Sequence[float] | None, *, dims: int = 768) -> Vector | None:
    """Convert a float sequence to pgvector.Vector, validating dimensionality."""
    if vec is None:
        return None
    if len(vec) != dims:
        raise ValueError(f"Expected {dims}-dim embedding vector, got {len(vec)}")
    return Vector([float(x) for x in vec])


def _normalize_storage_backend(backend: str) -> str:
    normalized = backend.strip().lower()
    if normalized == "r2":
        return "s3"
    if normalized not in ("local", "s3"):
        raise ValueError(f"Unsupported storage_backend: {backend!r}")
    return normalized


# ---------------------------------------------------------------------------
# Unified ItemCard SQL projection & hydration (Zero N+1)
# ---------------------------------------------------------------------------

ITEM_CARD_COLUMNS_SQL = """
  i.id,
  i.title,
  i.media_category,
  i.source_channel,
  i.source_url,
  i.is_favorite,
  i.is_pinned_offline,
  i.share_count,
  i.ai_status,
  i.scene_description,
  i.meme_template,
  i.user_note,
  i.platform_metadata,
  i.created_at,
  i.updated_at,
  COALESCE(tr.ocr_text, '') AS ocr_text,
  COALESCE(tr.spoken_transcript, '') AS spoken_transcript,
  COALESCE(tr.romanized_hinglish, '') AS romanized_hinglish,
  COALESCE(tr.original_script, '') AS original_script,
  COALESCE(tg.mood_tags, '{}'::text[]) AS mood_tags,
  COALESCE(tg.situation_triggers, '{}'::text[]) AS situation_triggers,
  pm.id AS media_id,
  pm.mime_type AS mime_type,
  COALESCE(pm.file_size_bytes, 0) AS file_size_bytes,
  pm.duration_ms AS duration_ms,
  pm.width AS width,
  pm.height AS height,
  tm.id AS thumbnail_media_id
"""

ITEM_CARD_LATERAL_JOINS_SQL = """
  LEFT JOIN item_transcripts tr ON tr.item_id = i.id
  LEFT JOIN LATERAL (
    SELECT
      COALESCE(
        array_agg(t.name ORDER BY t.name) FILTER (WHERE t.kind IN ('mood', 'user')),
        '{}'::text[]
      ) AS mood_tags,
      COALESCE(
        array_agg(t.name ORDER BY t.name) FILTER (WHERE t.kind = 'situation'),
        '{}'::text[]
      ) AS situation_triggers
    FROM item_tags it
    JOIN tags t ON t.id = it.tag_id
    WHERE it.item_id = i.id
  ) tg ON TRUE
  LEFT JOIN LATERAL (
    SELECT
      m.id,
      m.mime_type,
      m.file_size_bytes,
      m.duration_ms,
      m.width,
      m.height
    FROM item_media m
    WHERE m.item_id = i.id
      AND m.role IN ('playable', 'original', 'audio')
    ORDER BY
      CASE m.role
        WHEN 'playable' THEN 1
        WHEN 'original' THEN 2
        WHEN 'audio' THEN 3
        ELSE 9
      END,
      m.created_at ASC
    LIMIT 1
  ) pm ON TRUE
  LEFT JOIN LATERAL (
    SELECT m.id
    FROM item_media m
    WHERE m.item_id = i.id
      AND m.role IN ('thumbnail', 'keyframe')
    ORDER BY
      CASE m.role
        WHEN 'thumbnail' THEN 1
        WHEN 'keyframe' THEN 2
        ELSE 9
      END,
      m.frame_index ASC NULLS LAST,
      m.created_at ASC
    LIMIT 1
  ) tm ON TRUE
"""


def row_to_item_card(row: dict[str, Any]) -> dict[str, Any]:
    """Map a SQL row produced with ITEM_CARD_COLUMNS_SQL to the canonical ItemCard dict."""
    media_id: UUID | None = row.get("media_id")
    thumb_id: UUID | None = row.get("thumbnail_media_id")
    mime_type: str | None = row.get("mime_type")

    if thumb_id is not None:
        thumbnail_url: str | None = f"/api/v1/media/{thumb_id}"
    elif media_id is not None and (mime_type or "").startswith("image/"):
        thumbnail_url = f"/api/v1/media/{media_id}"
    else:
        thumbnail_url = None

    return {
        "id": row["id"],
        "title": row["title"] or "",
        "media_category": row["media_category"],
        "source_channel": row["source_channel"],
        "source_url": row["source_url"],
        "is_favorite": bool(row["is_favorite"]),
        "is_pinned_offline": bool(row["is_pinned_offline"]),
        "share_count": int(row["share_count"]),
        "ai_status": row["ai_status"],
        "ocr_text": row.get("ocr_text") or "",
        "spoken_transcript": row.get("spoken_transcript") or "",
        "romanized_hinglish": row.get("romanized_hinglish") or "",
        "original_script": row.get("original_script") or "",
        "scene_description": row.get("scene_description") or "",
        "meme_template": row.get("meme_template") or "",
        "user_note": row.get("user_note") or "",
        "mood_tags": list(row.get("mood_tags") or []),
        "situation_triggers": list(row.get("situation_triggers") or []),
        "platform_metadata": dict(row.get("platform_metadata") or {}),
        "media_id": media_id,
        "media_url": f"/api/v1/media/{media_id}" if media_id is not None else None,
        "thumbnail_url": thumbnail_url,
        "mime_type": mime_type,
        "file_size_bytes": int(row.get("file_size_bytes") or 0),
        "duration_ms": row.get("duration_ms"),
        "width": row.get("width"),
        "height": row.get("height"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


async def hydrate_item_cards(
    conn: AsyncConnection[dict[str, Any]],
    item_ids: Sequence[UUID],
) -> dict[UUID, dict[str, Any]]:
    """Bulk-hydrate canonical ItemCard dicts for a list of item UUIDs in one SQL query."""
    if not item_ids:
        return {}
    unique_ids = list(dict.fromkeys(item_ids))
    async with conn.cursor() as cur:
        await cur.execute(
            f"""
            SELECT {ITEM_CARD_COLUMNS_SQL}
            FROM items i
            {ITEM_CARD_LATERAL_JOINS_SQL}
            WHERE i.id = ANY(%(ids)s::uuid[])
            """,
            {"ids": unique_ids},
        )
        rows = await cur.fetchall()
    return {row["id"]: row_to_item_card(row) for row in rows}


# ---------------------------------------------------------------------------
# Items CRUD & Exact Deduplication
# ---------------------------------------------------------------------------


async def create_item(
    conn: AsyncConnection[dict[str, Any]],
    *,
    title: str = "",
    media_category: str = "image",
    source_channel: str = "direct_upload",
    source_url: str | None = None,
    canonical_url: str | None = None,
    content_sha256: str | None = None,
    primary_phash: str | None = None,
    scene_description: str = "",
    meme_template: str = "",
    user_note: str = "",
    is_favorite: bool = False,
    is_pinned_offline: bool = False,
    platform_metadata: dict[str, Any] | None = None,
    ai_status: str = "pending",
    embedding: Sequence[float] | None = None,
) -> tuple[dict[str, Any], bool]:
    """Insert an item with race-safe SHA-256 and canonical URL deduplication.

    Returns ``(item_card, deduplicated)``.
    """
    if media_category not in ALLOWED_MEDIA_CATEGORIES:
        raise ValueError(f"Invalid media_category: {media_category!r}")
    if source_channel not in ALLOWED_SOURCE_CHANNELS:
        raise ValueError(f"Invalid source_channel: {source_channel!r}")
    if ai_status not in ALLOWED_AI_STATUSES:
        raise ValueError(f"Invalid ai_status: {ai_status!r}")

    sha256_clean: str | None = None
    if content_sha256 is not None:
        sha256_clean = content_sha256.strip().lower()
        if not _SHA256_RE.fullmatch(sha256_clean):
            raise ValueError(f"Invalid content_sha256: {content_sha256!r}")

    phash_bits = validate_phash_bits(primary_phash) if primary_phash is not None else None
    vec = to_pgvector(embedding)
    meta = Jsonb(platform_metadata if platform_metadata is not None else {})

    async with conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO items (
              title, media_category, source_channel, source_url, canonical_url,
              content_sha256, primary_phash, scene_description, meme_template,
              user_note, is_favorite, is_pinned_offline, platform_metadata,
              ai_status, embedding
            )
            VALUES (
              %(title)s, %(media_category)s, %(source_channel)s, %(source_url)s, %(canonical_url)s,
              %(content_sha256)s, %(primary_phash)s::bit(64), %(scene_description)s, %(meme_template)s,
              %(user_note)s, %(is_favorite)s, %(is_pinned_offline)s, %(platform_metadata)s,
              %(ai_status)s, %(embedding)s
            )
            ON CONFLICT DO NOTHING
            RETURNING id
            """,
            {
                "title": title,
                "media_category": media_category,
                "source_channel": source_channel,
                "source_url": source_url,
                "canonical_url": canonical_url,
                "content_sha256": sha256_clean,
                "primary_phash": phash_bits,
                "scene_description": scene_description,
                "meme_template": meme_template,
                "user_note": user_note,
                "is_favorite": is_favorite,
                "is_pinned_offline": is_pinned_offline,
                "platform_metadata": meta,
                "ai_status": ai_status,
                "embedding": vec,
            },
        )
        inserted = await cur.fetchone()

    if inserted is not None:
        cards = await hydrate_item_cards(conn, [inserted["id"]])
        return cards[inserted["id"]], False

    if sha256_clean is not None:
        existing = await get_item_by_sha256(conn, sha256_clean)
        if existing is not None:
            return existing, True

    if canonical_url is not None:
        existing = await get_item_by_canonical_url(conn, canonical_url)
        if existing is not None:
            return existing, True

    raise RuntimeError(
        "Item insert hit unique conflict but existing row could not be located."
    )


async def get_item_by_id(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    *,
    include_detail: bool = False,
    phash_max_distance: int = 8,
) -> dict[str, Any] | None:
    """Fetch a single ItemCard or full ItemDetail (with media, tags, near_duplicates)."""
    extra_cols = (
        ", i.content_sha256, i.canonical_url, i.primary_phash::text AS primary_phash"
        if include_detail
        else ""
    )
    async with conn.cursor() as cur:
        await cur.execute(
            f"""
            SELECT {ITEM_CARD_COLUMNS_SQL}{extra_cols}
            FROM items i
            {ITEM_CARD_LATERAL_JOINS_SQL}
            WHERE i.id = %(item_id)s::uuid
            """,
            {"item_id": item_id},
        )
        row = await cur.fetchone()

    if row is None:
        return None

    card = row_to_item_card(row)
    if not include_detail:
        return card

    media_rows = await list_item_media(conn, item_id)
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT
              t.id,
              t.name,
              t.slug,
              t.kind,
              it.source,
              it.confidence
            FROM item_tags it
            JOIN tags t ON t.id = it.tag_id
            WHERE it.item_id = %(item_id)s::uuid
            ORDER BY t.kind ASC, t.name ASC
            """,
            {"item_id": item_id},
        )
        tag_rows = [dict(r) for r in await cur.fetchall()]

    near_duplicates = await find_item_near_duplicates(
        conn, item_id, max_distance=phash_max_distance
    )

    sha_raw = row.get("content_sha256")
    phash_raw = row.get("primary_phash")
    card.update(
        {
            "content_sha256": sha_raw.strip() if isinstance(sha_raw, str) else None,
            "canonical_url": row.get("canonical_url"),
            "primary_phash": phash_raw.strip() if isinstance(phash_raw, str) else None,
            "media": media_rows,
            "tags": tag_rows,
            "near_duplicates": near_duplicates,
        }
    )
    return card


async def get_item_by_sha256(
    conn: AsyncConnection[dict[str, Any]],
    sha256_hash: str,
) -> dict[str, Any] | None:
    """Look up an item by its exact content SHA-256 hash."""
    cleaned = sha256_hash.strip().lower()
    async with conn.cursor() as cur:
        await cur.execute(
            f"""
            SELECT {ITEM_CARD_COLUMNS_SQL}
            FROM items i
            {ITEM_CARD_LATERAL_JOINS_SQL}
            WHERE i.content_sha256 = %(sha256)s
            LIMIT 1
            """,
            {"sha256": cleaned},
        )
        row = await cur.fetchone()
    return row_to_item_card(row) if row is not None else None


async def get_item_by_canonical_url(
    conn: AsyncConnection[dict[str, Any]],
    canonical_url: str,
) -> dict[str, Any] | None:
    """Look up an item by its canonical source URL."""
    async with conn.cursor() as cur:
        await cur.execute(
            f"""
            SELECT {ITEM_CARD_COLUMNS_SQL}
            FROM items i
            {ITEM_CARD_LATERAL_JOINS_SQL}
            WHERE i.canonical_url = %(canonical_url)s
            LIMIT 1
            """,
            {"canonical_url": canonical_url},
        )
        row = await cur.fetchone()
    return row_to_item_card(row) if row is not None else None


async def list_items(
    conn: AsyncConnection[dict[str, Any]],
    *,
    categories: list[str] | None = None,
    favorites_only: bool = False,
    pinned_offline: bool = False,
    tag_slug: str | None = None,
    collection_id: UUID | None = None,
    limit: int = 24,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """List items ordered newest-first with exact total count and canonical filters."""
    clean_cats = [c for c in (categories or []) if c] or None
    params = {
        "categories": clean_cats,
        "favorites_only": bool(favorites_only),
        "pinned_offline": bool(pinned_offline),
        "tag_slug": tag_slug,
        "collection_id": collection_id,
        "limit": limit,
        "offset": offset,
    }
    where_sql = """
      WHERE (%(categories)s::text[] IS NULL OR i.media_category = ANY(%(categories)s::text[]))
        AND (NOT %(favorites_only)s::boolean OR i.is_favorite = TRUE)
        AND (NOT %(pinned_offline)s::boolean OR i.is_pinned_offline = TRUE)
        AND (%(tag_slug)s::text IS NULL OR EXISTS (
              SELECT 1 FROM item_tags it
              JOIN tags t ON t.id = it.tag_id
              WHERE it.item_id = i.id AND t.slug = %(tag_slug)s::text
            ))
        AND (%(collection_id)s::uuid IS NULL OR EXISTS (
              SELECT 1 FROM collection_items ci
              WHERE ci.item_id = i.id AND ci.collection_id = %(collection_id)s::uuid
            ))
    """
    async with conn.cursor() as cur:
        await cur.execute(f"SELECT COUNT(*) AS total FROM items i {where_sql}", params)
        total_row = await cur.fetchone()
        total = int(total_row["total"]) if total_row else 0

        await cur.execute(
            f"""
            WITH page AS (
              SELECT i.id
              FROM items i
              {where_sql}
              ORDER BY i.created_at DESC, i.id ASC
              LIMIT %(limit)s OFFSET %(offset)s
            )
            SELECT {ITEM_CARD_COLUMNS_SQL}
            FROM page p
            JOIN items i ON i.id = p.id
            {ITEM_CARD_LATERAL_JOINS_SQL}
            ORDER BY i.created_at DESC, i.id ASC
            """,
            params,
        )
        rows = await cur.fetchall()
    return [row_to_item_card(r) for r in rows], total


async def update_item(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    *,
    title: str | None = None,
    media_category: str | None = None,
    scene_description: str | None = None,
    meme_template: str | None = None,
    user_note: str | None = None,
    is_favorite: bool | None = None,
    is_pinned_offline: bool | None = None,
    primary_phash: str | None = None,
    platform_metadata_merge: dict[str, Any] | None = None,
    ai_status: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any] | None:
    """Partially update an item and optionally replace its user tags inside one transaction."""
    if media_category is not None and media_category not in ALLOWED_MEDIA_CATEGORIES:
        raise ValueError(f"Invalid media_category: {media_category!r}")
    if ai_status is not None and ai_status not in ALLOWED_AI_STATUSES:
        raise ValueError(f"Invalid ai_status: {ai_status!r}")
    phash_bits = validate_phash_bits(primary_phash) if primary_phash is not None else None

    set_clauses: list[str] = []
    params: dict[str, Any] = {"item_id": item_id}

    if title is not None:
        set_clauses.append("title = %(title)s")
        params["title"] = title
    if media_category is not None:
        set_clauses.append("media_category = %(media_category)s")
        params["media_category"] = media_category
    if scene_description is not None:
        set_clauses.append("scene_description = %(scene_description)s")
        params["scene_description"] = scene_description
    if meme_template is not None:
        set_clauses.append("meme_template = %(meme_template)s")
        params["meme_template"] = meme_template
    if user_note is not None:
        set_clauses.append("user_note = %(user_note)s")
        params["user_note"] = user_note
    if is_favorite is not None:
        set_clauses.append("is_favorite = %(is_favorite)s")
        params["is_favorite"] = is_favorite
    if is_pinned_offline is not None:
        set_clauses.append("is_pinned_offline = %(is_pinned_offline)s")
        params["is_pinned_offline"] = is_pinned_offline
    if phash_bits is not None:
        set_clauses.append("primary_phash = %(primary_phash)s::bit(64)")
        params["primary_phash"] = phash_bits
    if platform_metadata_merge is not None:
        set_clauses.append("platform_metadata = platform_metadata || %(meta)s::jsonb")
        params["meta"] = Jsonb(platform_metadata_merge)
    if ai_status is not None:
        set_clauses.append("ai_status = %(ai_status)s")
        params["ai_status"] = ai_status

    async with conn.transaction():
        async with conn.cursor() as cur:
            if set_clauses:
                await cur.execute(
                    f"""
                    UPDATE items
                    SET {", ".join(set_clauses)}
                    WHERE id = %(item_id)s::uuid
                    RETURNING id
                    """,
                    params,
                )
            else:
                await cur.execute(
                    "SELECT id FROM items WHERE id = %(item_id)s::uuid",
                    {"item_id": item_id},
                )
            exists = await cur.fetchone()
            if exists is None:
                return None

        if tags is not None:
            await set_item_tags(
                conn,
                item_id,
                [(t, "user") for t in tags],
                source="user",
                replace_sources=("user",),
            )

        return await get_item_by_id(conn, item_id, include_detail=True)


async def delete_item(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
) -> list[dict[str, Any]] | None:
    """Delete an item and return its former media storage keys for blob cleanup.

    Returns ``None`` if the item did not exist.
    """
    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT id FROM items WHERE id = %(item_id)s::uuid",
                {"item_id": item_id},
            )
            if await cur.fetchone() is None:
                return None

            await cur.execute(
                """
                SELECT id, storage_backend, storage_key
                FROM item_media
                WHERE item_id = %(item_id)s::uuid
                """,
                {"item_id": item_id},
            )
            media_rows = [dict(r) for r in await cur.fetchall()]

            await cur.execute(
                "DELETE FROM items WHERE id = %(item_id)s::uuid RETURNING id",
                {"item_id": item_id},
            )
            await cur.fetchone()
    return media_rows


async def toggle_favorite(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    is_favorite: bool | None = None,
) -> dict[str, Any] | None:
    """Set or toggle ``items.is_favorite``."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE items
            SET is_favorite = COALESCE(%(is_favorite)s::boolean, NOT is_favorite)
            WHERE id = %(item_id)s::uuid
            RETURNING id, is_favorite, is_pinned_offline
            """,
            {"item_id": item_id, "is_favorite": is_favorite},
        )
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def toggle_pin_offline(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    is_pinned_offline: bool | None = None,
) -> dict[str, Any] | None:
    """Set or toggle ``items.is_pinned_offline``."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE items
            SET is_pinned_offline = COALESCE(%(is_pinned_offline)s::boolean, NOT is_pinned_offline)
            WHERE id = %(item_id)s::uuid
            RETURNING id, is_favorite, is_pinned_offline
            """,
            {"item_id": item_id, "is_pinned_offline": is_pinned_offline},
        )
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def increment_share_count(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
) -> dict[str, Any] | None:
    """Atomically increment ``items.share_count`` by 1."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE items
            SET share_count = share_count + 1
            WHERE id = %(item_id)s::uuid
            RETURNING id, share_count
            """,
            {"item_id": item_id},
        )
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def update_item_enrichment(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    *,
    title: str | None = None,
    media_category: str | None = None,
    scene_description: str = "",
    meme_template: str = "",
    ocr_text: str = "",
    spoken_transcript: str = "",
    romanized_hinglish: str = "",
    original_script: str = "",
    detected_languages: list[str] | None = None,
    extractor_model: str = "",
    mood_tags: Sequence[str] = (),
    situation_triggers: Sequence[str] = (),
    embedding: Sequence[float] | None = None,
    ai_status: str = "enriched",
    primary_phash: str | None = None,
    platform_metadata_merge: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Persist structured AI enrichment, transcript, tags, and embedding atomically."""
    if media_category is not None and media_category not in ALLOWED_MEDIA_CATEGORIES:
        raise ValueError(f"Invalid media_category: {media_category!r}")
    if ai_status not in ALLOWED_AI_STATUSES:
        raise ValueError(f"Invalid ai_status: {ai_status!r}")

    vec = to_pgvector(embedding)
    phash_bits = validate_phash_bits(primary_phash) if primary_phash is not None else None

    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE items
                SET title = CASE
                      WHEN %(title)s::text IS NOT NULL AND %(title)s::text <> '' THEN %(title)s::text
                      ELSE title
                    END,
                    media_category = COALESCE(%(media_category)s::text, media_category),
                    scene_description = %(scene_description)s,
                    meme_template = %(meme_template)s,
                    embedding = COALESCE(%(embedding)s::vector(768), embedding),
                    ai_status = %(ai_status)s,
                    primary_phash = COALESCE(%(primary_phash)s::bit(64), primary_phash),
                    platform_metadata = CASE
                      WHEN %(meta)s::jsonb IS NOT NULL THEN platform_metadata || %(meta)s::jsonb
                      ELSE platform_metadata
                    END
                WHERE id = %(item_id)s::uuid
                RETURNING id
                """,
                {
                    "item_id": item_id,
                    "title": title,
                    "media_category": media_category,
                    "scene_description": scene_description,
                    "meme_template": meme_template,
                    "embedding": vec,
                    "ai_status": ai_status,
                    "primary_phash": phash_bits,
                    "meta": (
                        Jsonb(platform_metadata_merge)
                        if platform_metadata_merge is not None
                        else None
                    ),
                },
            )
            if await cur.fetchone() is None:
                return None

        await upsert_transcript(
            conn,
            item_id,
            ocr_text=ocr_text,
            spoken_transcript=spoken_transcript,
            romanized_hinglish=romanized_hinglish,
            original_script=original_script,
            detected_languages=detected_languages,
            extractor_model=extractor_model,
        )

        ai_tags: list[tuple[str, str]] = [(t, "mood") for t in mood_tags] + [
            (t, "situation") for t in situation_triggers
        ]
        await set_item_tags(
            conn,
            item_id,
            ai_tags,
            source="ai",
            replace_sources=("ai",),
        )

        return await get_item_by_id(conn, item_id, include_detail=False)


# ---------------------------------------------------------------------------
# Media & 64-Bit pHash Near-Duplicate Detection
# ---------------------------------------------------------------------------


async def add_item_media(
    conn: AsyncConnection[dict[str, Any]],
    *,
    item_id: UUID,
    role: str,
    storage_backend: str = "local",
    storage_key: str,
    mime_type: str,
    file_size_bytes: int,
    sha256_hash: str,
    phash: str | None = None,
    width: int | None = None,
    height: int | None = None,
    duration_ms: int | None = None,
    frame_index: int | None = None,
) -> dict[str, Any]:
    """Attach a media blob row to an item and backfill items.primary_phash if unset."""
    if role not in ALLOWED_MEDIA_ROLES:
        raise ValueError(f"Invalid media role: {role!r}")
    backend_norm = _normalize_storage_backend(storage_backend)
    sha256_clean = sha256_hash.strip().lower()
    if not _SHA256_RE.fullmatch(sha256_clean):
        raise ValueError(f"Invalid sha256_hash: {sha256_hash!r}")
    phash_bits = validate_phash_bits(phash) if phash is not None else None

    async with conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO item_media (
              item_id, role, storage_backend, storage_key, mime_type,
              file_size_bytes, sha256_hash, phash, width, height,
              duration_ms, frame_index
            )
            VALUES (
              %(item_id)s::uuid, %(role)s, %(storage_backend)s, %(storage_key)s, %(mime_type)s,
              %(file_size_bytes)s, %(sha256_hash)s, %(phash)s::bit(64), %(width)s, %(height)s,
              %(duration_ms)s, %(frame_index)s
            )
            RETURNING
              id, item_id, role, storage_backend, storage_key, mime_type,
              file_size_bytes, trim(sha256_hash) AS sha256_hash,
              phash::text AS phash, width, height, duration_ms, frame_index, created_at
            """,
            {
                "item_id": item_id,
                "role": role,
                "storage_backend": backend_norm,
                "storage_key": storage_key,
                "mime_type": mime_type,
                "file_size_bytes": file_size_bytes,
                "sha256_hash": sha256_clean,
                "phash": phash_bits,
                "width": width,
                "height": height,
                "duration_ms": duration_ms,
                "frame_index": frame_index,
            },
        )
        media_row = dict(await cur.fetchone())  # type: ignore[arg-type]

        if phash_bits is not None and role in (
            "original",
            "playable",
            "thumbnail",
            "keyframe",
        ):
            await cur.execute(
                """
                UPDATE items
                SET primary_phash = %(phash)s::bit(64)
                WHERE id = %(item_id)s::uuid
                  AND primary_phash IS NULL
                """,
                {"phash": phash_bits, "item_id": item_id},
            )

    media_row["url"] = f"/api/v1/media/{media_row['id']}"
    return media_row


async def get_media_by_id(
    conn: AsyncConnection[dict[str, Any]],
    media_id: UUID,
) -> dict[str, Any] | None:
    """Fetch a single item_media row by UUID."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT
              id, item_id, role, storage_backend, storage_key, mime_type,
              file_size_bytes, trim(sha256_hash) AS sha256_hash,
              phash::text AS phash, width, height, duration_ms, frame_index, created_at
            FROM item_media
            WHERE id = %(media_id)s::uuid
            """,
            {"media_id": media_id},
        )
        row = await cur.fetchone()
    if row is None:
        return None
    out = dict(row)
    out["url"] = f"/api/v1/media/{out['id']}"
    return out


async def get_media_by_sha256(
    conn: AsyncConnection[dict[str, Any]],
    sha256_hash: str,
) -> dict[str, Any] | None:
    """Fetch the first item_media row matching a SHA-256 hash."""
    cleaned = sha256_hash.strip().lower()
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT
              id, item_id, role, storage_backend, storage_key, mime_type,
              file_size_bytes, trim(sha256_hash) AS sha256_hash,
              phash::text AS phash, width, height, duration_ms, frame_index, created_at
            FROM item_media
            WHERE sha256_hash = %(sha256)s
            ORDER BY created_at ASC
            LIMIT 1
            """,
            {"sha256": cleaned},
        )
        row = await cur.fetchone()
    if row is None:
        return None
    out = dict(row)
    out["url"] = f"/api/v1/media/{out['id']}"
    return out


async def list_item_media(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
) -> list[dict[str, Any]]:
    """List all item_media rows for a given item."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT
              id, item_id, role, storage_backend, storage_key, mime_type,
              file_size_bytes, trim(sha256_hash) AS sha256_hash,
              phash::text AS phash, width, height, duration_ms, frame_index, created_at
            FROM item_media
            WHERE item_id = %(item_id)s::uuid
            ORDER BY
              CASE role
                WHEN 'playable' THEN 1
                WHEN 'original' THEN 2
                WHEN 'thumbnail' THEN 3
                WHEN 'keyframe' THEN 4
                WHEN 'audio' THEN 5
                ELSE 9
              END,
              frame_index ASC NULLS LAST,
              created_at ASC
            """,
            {"item_id": item_id},
        )
        rows = await cur.fetchall()
    result: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["url"] = f"/api/v1/media/{d['id']}"
        result.append(d)
    return result


async def find_near_duplicates_by_phash(
    conn: AsyncConnection[dict[str, Any]],
    phash_bits: str,
    *,
    max_distance: int = 8,
    exclude_item_id: UUID | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Find near-duplicate items within Hamming distance ``max_distance`` via PG17 bit_count()."""
    bits = validate_phash_bits(phash_bits)
    if not (0 <= max_distance <= 64):
        raise ValueError(f"max_distance must be between 0 and 64, got {max_distance}")

    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT
              i.id,
              bit_count(i.primary_phash # %(target_phash)s::bit(64))::int AS hamming_distance
            FROM items i
            WHERE i.primary_phash IS NOT NULL
              AND (%(exclude_item_id)s::uuid IS NULL OR i.id <> %(exclude_item_id)s::uuid)
              AND bit_count(i.primary_phash # %(target_phash)s::bit(64)) <= %(max_distance)s
            ORDER BY hamming_distance ASC, i.created_at DESC, i.id ASC
            LIMIT %(limit)s
            """,
            {
                "target_phash": bits,
                "exclude_item_id": exclude_item_id,
                "max_distance": max_distance,
                "limit": limit,
            },
        )
        matches = await cur.fetchall()

    if not matches:
        return []

    cards = await hydrate_item_cards(conn, [m["id"] for m in matches])
    return [
        {
            "item": cards[m["id"]],
            "hamming_distance": int(m["hamming_distance"]),
        }
        for m in matches
        if m["id"] in cards
    ]


async def find_item_near_duplicates(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    *,
    max_distance: int = 8,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Find near-duplicate items for an existing item's primary_phash (excluding self)."""
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT primary_phash::text AS primary_phash FROM items WHERE id = %(item_id)s::uuid",
            {"item_id": item_id},
        )
        row = await cur.fetchone()
    if row is None or not row["primary_phash"]:
        return []
    return await find_near_duplicates_by_phash(
        conn,
        row["primary_phash"],
        max_distance=max_distance,
        exclude_item_id=item_id,
        limit=limit,
    )


# ---------------------------------------------------------------------------
# Transcripts, Tags, Collections, Pocket Deck, Stats, Health, JSONB Metadata
# ---------------------------------------------------------------------------


async def upsert_transcript(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    *,
    ocr_text: str = "",
    spoken_transcript: str = "",
    romanized_hinglish: str = "",
    original_script: str = "",
    detected_languages: list[str] | None = None,
    extractor_model: str = "",
) -> dict[str, Any]:
    """Insert or update item_transcripts (DB trigger syncs items.transcript_text & search_tsv)."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO item_transcripts (
              item_id, ocr_text, spoken_transcript, romanized_hinglish,
              original_script, detected_languages, extractor_model
            )
            VALUES (
              %(item_id)s::uuid, %(ocr_text)s, %(spoken_transcript)s, %(romanized_hinglish)s,
              %(original_script)s, %(detected_languages)s::text[], %(extractor_model)s
            )
            ON CONFLICT (item_id) DO UPDATE
            SET ocr_text = EXCLUDED.ocr_text,
                spoken_transcript = EXCLUDED.spoken_transcript,
                romanized_hinglish = EXCLUDED.romanized_hinglish,
                original_script = EXCLUDED.original_script,
                detected_languages = EXCLUDED.detected_languages,
                extractor_model = EXCLUDED.extractor_model
            RETURNING *
            """,
            {
                "item_id": item_id,
                "ocr_text": ocr_text,
                "spoken_transcript": spoken_transcript,
                "romanized_hinglish": romanized_hinglish,
                "original_script": original_script,
                "detected_languages": list(detected_languages or []),
                "extractor_model": extractor_model,
            },
        )
        return dict(await cur.fetchone())  # type: ignore[arg-type]


async def set_item_tags(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    tags: Sequence[tuple[str, str]],
    *,
    source: str = "ai",
    replace_sources: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Attach tags ``(name, kind)`` to an item, optionally replacing specified sources."""
    if source not in ALLOWED_TAG_SOURCES:
        raise ValueError(f"Invalid tag source: {source!r}")

    deduped: dict[str, tuple[str, str]] = {}
    for raw_name, kind in tags:
        name = raw_name.strip()
        if not name:
            continue
        if kind not in ALLOWED_TAG_KINDS:
            raise ValueError(f"Invalid tag kind: {kind!r}")
        slug = slugify_tag(name)
        deduped.setdefault(slug, (name, kind))

    async with conn.cursor() as cur:
        if replace_sources is not None:
            replace_list = list(replace_sources)
            for rs in replace_list:
                if rs not in ALLOWED_TAG_SOURCES:
                    raise ValueError(f"Invalid replace_sources entry: {rs!r}")
            if replace_list:
                await cur.execute(
                    """
                    DELETE FROM item_tags
                    WHERE item_id = %(item_id)s::uuid
                      AND source = ANY(%(replace_sources)s::text[])
                    """,
                    {"item_id": item_id, "replace_sources": replace_list},
                )

        for slug, (name, kind) in deduped.items():
            await cur.execute(
                """
                INSERT INTO tags (name, slug, kind)
                VALUES (%(name)s, %(slug)s, %(kind)s)
                ON CONFLICT (slug) DO UPDATE
                SET slug = EXCLUDED.slug
                RETURNING id
                """,
                {"name": name, "slug": slug, "kind": kind},
            )
            tag_row = await cur.fetchone()
            tag_id = tag_row["id"]  # type: ignore[index]

            await cur.execute(
                """
                INSERT INTO item_tags (item_id, tag_id, source)
                VALUES (%(item_id)s::uuid, %(tag_id)s::uuid, %(source)s)
                ON CONFLICT (item_id, tag_id) DO UPDATE
                SET source = EXCLUDED.source
                """,
                {"item_id": item_id, "tag_id": tag_id, "source": source},
            )

        await cur.execute(
            """
            SELECT t.id, t.name, t.slug, t.kind, it.source, it.confidence
            FROM item_tags it
            JOIN tags t ON t.id = it.tag_id
            WHERE it.item_id = %(item_id)s::uuid
            ORDER BY t.kind ASC, t.name ASC
            """,
            {"item_id": item_id},
        )
        return [dict(r) for r in await cur.fetchall()]


async def list_tags(
    conn: AsyncConnection[dict[str, Any]],
    *,
    kind: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List tags with item counts ordered by popularity."""
    if kind is not None and kind not in ALLOWED_TAG_KINDS:
        raise ValueError(f"Invalid tag kind: {kind!r}")
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT
              t.id,
              t.name,
              t.slug,
              t.kind,
              COUNT(it.item_id)::int AS item_count
            FROM tags t
            LEFT JOIN item_tags it ON it.tag_id = t.id
            WHERE (%(kind)s::text IS NULL OR t.kind = %(kind)s::text)
            GROUP BY t.id, t.name, t.slug, t.kind
            ORDER BY item_count DESC, t.name ASC
            LIMIT %(limit)s
            """,
            {"kind": kind, "limit": limit},
        )
        return [dict(r) for r in await cur.fetchall()]


async def create_collection(
    conn: AsyncConnection[dict[str, Any]],
    *,
    name: str,
    slug: str | None = None,
    description: str = "",
    is_offline_deck: bool = False,
) -> dict[str, Any]:
    """Create or idempotently upsert a collection by slug."""
    col_slug = slugify_tag(slug) if slug else slugify_tag(name)
    async with conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO collections (name, slug, description, is_offline_deck)
            VALUES (%(name)s, %(slug)s, %(description)s, %(is_offline_deck)s)
            ON CONFLICT (slug) DO UPDATE
            SET name = EXCLUDED.name,
                description = EXCLUDED.description,
                is_offline_deck = EXCLUDED.is_offline_deck,
                updated_at = now()
            RETURNING *
            """,
            {
                "name": name,
                "slug": col_slug,
                "description": description,
                "is_offline_deck": is_offline_deck,
            },
        )
        return dict(await cur.fetchone())  # type: ignore[arg-type]


async def list_collections(
    conn: AsyncConnection[dict[str, Any]],
) -> list[dict[str, Any]]:
    """List all collections with their item counts."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT
              c.id,
              c.name,
              c.slug,
              c.description,
              c.is_offline_deck,
              c.created_at,
              c.updated_at,
              COUNT(ci.item_id)::int AS item_count
            FROM collections c
            LEFT JOIN collection_items ci ON ci.collection_id = c.id
            GROUP BY c.id
            ORDER BY c.is_offline_deck DESC, c.created_at DESC, c.name ASC
            """
        )
        return [dict(r) for r in await cur.fetchall()]


async def add_item_to_collection(
    conn: AsyncConnection[dict[str, Any]],
    collection_id: UUID,
    item_id: UUID,
    *,
    position: int = 0,
) -> dict[str, Any]:
    """Add an item to a collection (idempotent upsert on position)."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO collection_items (collection_id, item_id, position)
            VALUES (%(collection_id)s::uuid, %(item_id)s::uuid, %(position)s)
            ON CONFLICT (collection_id, item_id) DO UPDATE
            SET position = EXCLUDED.position
            RETURNING *
            """,
            {
                "collection_id": collection_id,
                "item_id": item_id,
                "position": position,
            },
        )
        return dict(await cur.fetchone())  # type: ignore[arg-type]


async def remove_item_from_collection(
    conn: AsyncConnection[dict[str, Any]],
    collection_id: UUID,
    item_id: UUID,
) -> bool:
    """Remove an item from a collection, returning True if a row was deleted."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            DELETE FROM collection_items
            WHERE collection_id = %(collection_id)s::uuid
              AND item_id = %(item_id)s::uuid
            RETURNING item_id
            """,
            {"collection_id": collection_id, "item_id": item_id},
        )
        return (await cur.fetchone()) is not None


async def get_pocket_deck(
    conn: AsyncConnection[dict[str, Any]],
) -> dict[str, Any]:
    """Return offline-ready Pocket Deck items (favorite OR pinned offline)."""
    async with conn.cursor() as cur:
        await cur.execute(
            f"""
            SELECT {ITEM_CARD_COLUMNS_SQL}
            FROM items i
            {ITEM_CARD_LATERAL_JOINS_SQL}
            WHERE i.is_favorite = TRUE OR i.is_pinned_offline = TRUE
            ORDER BY i.is_pinned_offline DESC, i.updated_at DESC, i.id ASC
            """
        )
        rows = await cur.fetchall()
    cards = [row_to_item_card(r) for r in rows]
    return {
        "items": cards,
        "total": len(cards),
        "total_media_bytes": sum(int(c["file_size_bytes"] or 0) for c in cards),
    }


async def get_vault_stats(
    conn: AsyncConnection[dict[str, Any]],
) -> dict[str, Any]:
    """Return vault item counts by category, favorites/offline counts, and pending jobs."""
    by_category: dict[str, int] = {
        "meme": 0,
        "shayari": 0,
        "video_clip": 0,
        "gif": 0,
        "voice_clip": 0,
        "bgm_tune": 0,
        "image": 0,
    }
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT
              media_category,
              COUNT(*)::int AS cnt,
              COUNT(*) FILTER (WHERE is_favorite)::int AS fav_cnt,
              COUNT(*) FILTER (WHERE is_pinned_offline)::int AS pin_cnt
            FROM items
            GROUP BY media_category
            """
        )
        cat_rows = await cur.fetchall()

        await cur.execute(
            """
            SELECT COUNT(*)::int AS pending_cnt
            FROM ingest_jobs
            WHERE status IN ('queued', 'running')
            """
        )
        queue_row = await cur.fetchone()

    total_items = 0
    favorites_count = 0
    pinned_offline_count = 0
    for r in cat_rows:
        cat = r["media_category"]
        cnt = int(r["cnt"])
        if cat in by_category:
            by_category[cat] = cnt
        total_items += cnt
        favorites_count += int(r["fav_cnt"])
        pinned_offline_count += int(r["pin_cnt"])

    return {
        "total_items": total_items,
        "by_category": by_category,
        "favorites_count": favorites_count,
        "pinned_offline_count": pinned_offline_count,
        "queue_pending_count": int(queue_row["pending_cnt"]) if queue_row else 0,
    }


async def check_db_health(
    conn: AsyncConnection[dict[str, Any]],
) -> dict[str, Any]:
    """Verify PostgreSQL connectivity and required vector/pg_trgm extensions."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT extname, extversion
            FROM pg_extension
            WHERE extname IN ('vector', 'pg_trgm')
            """
        )
        rows = await cur.fetchall()
    ext_map = {r["extname"]: r["extversion"] for r in rows}
    return {
        "db_ok": True,
        "pgvector_version": ext_map.get("vector"),
        "pg_trgm_ok": "pg_trgm" in ext_map,
    }


async def find_items_by_platform_metadata(
    conn: AsyncConnection[dict[str, Any]],
    contains_filter: dict[str, Any],
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Query items via JSONB containment (@>) leveraging GIN jsonb_path_ops."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT i.id
            FROM items i
            WHERE i.platform_metadata @> %(filter)s::jsonb
            ORDER BY i.created_at DESC, i.id ASC
            LIMIT %(limit)s OFFSET %(offset)s
            """,
            {
                "filter": Jsonb(contains_filter),
                "limit": limit,
                "offset": offset,
            },
        )
        rows = await cur.fetchall()
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    cards = await hydrate_item_cards(conn, ids)
    return [cards[uid] for uid in ids if uid in cards]
