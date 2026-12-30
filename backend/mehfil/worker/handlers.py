"""Background worker job execution pipeline for Mehfil ingest_jobs."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import shutil
import tempfile
from typing import Any
from uuid import UUID

from psycopg_pool import AsyncConnectionPool
from pydantic import ValidationError

from mehfil.ai.base import AIProvider
from mehfil.ai.mock import build_embedding_text
from mehfil.config import Settings
from mehfil.db.queue import complete_job, fail_job, rate_limit_job
from mehfil.db.repositories import (
    ALLOWED_MEDIA_CATEGORIES,
    add_item_media,
    create_item,
    get_item_by_canonical_url,
    get_item_by_id,
    get_item_by_sha256,
    update_item,
    update_item_enrichment,
)
from mehfil.ingestion.downloader import (
    PermanentDownloadError,
    RateLimitError,
    download_url,
)
from mehfil.ingestion.media_processor import (
    UnsupportedMediaTypeError,
    compute_image_phash_bits,
    compute_sha256,
    detect_media_category,
    extract_video_thumbnail,
    faststart_mp4,
    probe_media_bytes,
    probe_media_file,
    safe_extension,
    validate_media_mime_and_ext,
)
from mehfil.ingestion.url_utils import canonicalize_url
from mehfil.storage.base import BlobStorage

logger = logging.getLogger(__name__)


def _content_blob_key(sha256: str, filename: str, mime_type: str) -> str:
    ext = safe_extension(filename, mime_type)
    return f"blobs/{sha256[:2]}/{sha256}{ext}"


async def _enrich_and_persist_item(
    pool: AsyncConnectionPool[Any],
    *,
    item_id: UUID,
    ai_provider: AIProvider,
    storage: BlobStorage,
    text_hint: str = "",
    title_hint: str = "",
    media_category_hint: str | None = None,
    media_bytes: bytes | None = None,
    mime_type: str | None = None,
    filename: str = "",
    source_url: str | None = None,
    primary_phash: str | None = None,
    platform_metadata_merge: dict[str, Any] | None = None,
    title_was_auto: bool = False,
    category_was_auto: bool = False,
    duration_ms: int | None = None,
) -> dict[str, Any] | None:
    """Run AI enrichment + 768-dim embedding and persist atomically."""
    async with pool.connection() as conn:
        existing = await get_item_by_id(conn, item_id, include_detail=True)
        if existing is None:
            return None

    eff_title_hint = title_hint or str(existing.get("title") or "")
    eff_cat_hint = media_category_hint or str(existing.get("media_category") or "")
    existing_text_parts = [
        text_hint,
        str(existing.get("original_script") or ""),
        str(existing.get("romanized_hinglish") or ""),
        str(existing.get("ocr_text") or ""),
        str(existing.get("spoken_transcript") or ""),
        str(existing.get("user_note") or ""),
    ]
    eff_text_hint = " ".join(dict.fromkeys(p.strip() for p in existing_text_parts if p and p.strip()))
    eff_source_url = source_url or existing.get("source_url")

    # Fetch stored media bytes if caller didn't pass them (e.g., ai_enrich after direct upload)
    eff_bytes = media_bytes
    eff_mime = mime_type or existing.get("mime_type")
    eff_duration_ms = duration_ms if duration_ms is not None else existing.get("duration_ms")
    thumb_storage_key: str | None = None
    if existing.get("media"):
        for m in existing["media"]:
            if m.get("role") in ("thumbnail", "keyframe") and not thumb_storage_key:
                thumb_storage_key = m.get("storage_key")
        if eff_bytes is None:
            first_media = existing["media"][0]
            try:
                eff_bytes = await storage.get_bytes(first_media["storage_key"])
                eff_mime = eff_mime or first_media.get("mime_type")
                if eff_duration_ms is None:
                    eff_duration_ms = first_media.get("duration_ms")
            except Exception:
                eff_bytes = None

    # Compute missing pHash if image/gif bytes are available
    eff_phash = primary_phash
    if eff_phash is None and not existing.get("primary_phash") and eff_bytes and (eff_mime or "").startswith("image/"):
        eff_phash, _, _ = await asyncio.to_thread(compute_image_phash_bits, eff_bytes)

    enrichment = await ai_provider.enrich_media(
        text_hint=eff_text_hint,
        title_hint=eff_title_hint,
        media_category_hint=eff_cat_hint or None,
        media_bytes=eff_bytes,
        mime_type=eff_mime,
        filename=filename,
        source_url=eff_source_url,
    )

    # Preserve explicit user-supplied original script / title / category,
    # while allowing Gemini to refine auto-derived filename title/category.
    final_original = str(existing.get("original_script") or "").strip() or enrichment.original_script
    if title_was_auto and enrichment.title.strip():
        final_title = enrichment.title.strip()
    else:
        final_title = str(existing.get("title") or "").strip() or enrichment.title
    if category_was_auto and enrichment.media_category in ALLOWED_MEDIA_CATEGORIES:
        final_cat = enrichment.media_category
    else:
        final_cat = media_category_hint or existing.get("media_category") or enrichment.media_category

    embed_payload = {
        "title": final_title,
        "media_category": final_cat,
        "original_script": final_original,
        "romanized_hinglish": enrichment.romanized_hinglish,
        "ocr_text": enrichment.ocr_text,
        "spoken_transcript": enrichment.spoken_transcript,
        "scene_description": enrichment.scene_description,
        "meme_template": enrichment.meme_template,
        "user_note": existing.get("user_note") or "",
        "mood_tags": enrichment.mood_tags,
        "situation_triggers": enrichment.situation_triggers,
    }

    # Respect gemini-embedding-2 duration caps (video <= 80s w/ audio, audio <= 180s)
    embed_bytes = eff_bytes
    embed_mime = eff_mime
    is_long_video = bool(
        (embed_mime or "").startswith("video/")
        and eff_duration_ms is not None
        and eff_duration_ms > 80_000
    )
    is_long_audio = bool(
        (embed_mime or "").startswith("audio/")
        and eff_duration_ms is not None
        and eff_duration_ms > 180_000
    )
    if is_long_video or is_long_audio:
        embed_bytes = None
        embed_mime = None
        if is_long_video and thumb_storage_key:
            try:
                embed_bytes = await storage.get_bytes(thumb_storage_key)
                embed_mime = "image/jpeg"
            except Exception:
                embed_bytes = None

    embedding = await ai_provider.embed_multimodal(
        text=build_embedding_text(embed_payload),
        media_bytes=embed_bytes,
        mime_type=embed_mime,
    )

    async with pool.connection() as conn:
        return await update_item_enrichment(
            conn,
            item_id,
            title=final_title,
            media_category=final_cat,
            scene_description=enrichment.scene_description,
            meme_template=enrichment.meme_template,
            ocr_text=enrichment.ocr_text or str(existing.get("ocr_text") or ""),
            spoken_transcript=enrichment.spoken_transcript or str(existing.get("spoken_transcript") or ""),
            romanized_hinglish=enrichment.romanized_hinglish or str(existing.get("romanized_hinglish") or ""),
            original_script=final_original,
            detected_languages=enrichment.detected_languages,
            extractor_model=ai_provider.extractor_model,
            mood_tags=enrichment.mood_tags,
            situation_triggers=enrichment.situation_triggers,
            embedding=embedding,
            ai_status="enriched",
            primary_phash=eff_phash,
            platform_metadata_merge=platform_metadata_merge,
        )


async def _store_media_and_derivatives(
    pool: AsyncConnectionPool[Any],
    *,
    item_id: UUID,
    data: bytes,
    filename: str,
    mime_type: str,
    sha256: str,
    storage: BlobStorage,
    phash_bits: str | None = None,
) -> tuple[str | None, int | None, int | None, int | None]:
    """Store primary blob (plus optional video faststart/thumbnail) and attach item_media."""
    blob_key = _content_blob_key(sha256, filename, mime_type)
    stored_data = data
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    thumb_bytes: bytes | None = None

    if mime_type.startswith("image/"):
        computed_phash, width, height = await asyncio.to_thread(compute_image_phash_bits, data)
        if phash_bits is None:
            phash_bits = computed_phash
    else:
        meta = await probe_media_bytes(data, mime_type, filename)
        width, height, duration_ms = meta["width"], meta["height"], meta["duration_ms"]

    if mime_type.startswith("video/"):
        with tempfile.TemporaryDirectory(prefix="mehfil_vid_") as tmpdir:
            src_path = Path(tmpdir) / f"in{safe_extension(filename, mime_type)}"
            src_path.write_bytes(data)
            probed = await probe_media_file(src_path)
            if probed["width"] is not None:
                width = probed["width"]
            if probed["height"] is not None:
                height = probed["height"]
            if probed["duration_ms"] is not None:
                duration_ms = probed["duration_ms"]

            fast_path = Path(tmpdir) / "fast.mp4"
            if await faststart_mp4(src_path, fast_path):
                stored_data = fast_path.read_bytes()

            thumb_path = Path(tmpdir) / "thumb.jpg"
            if await extract_video_thumbnail(src_path, thumb_path):
                thumb_bytes = thumb_path.read_bytes()

    if not await storage.exists(blob_key):
        await storage.put_bytes(blob_key, stored_data, content_type=mime_type)

    primary_role = "audio" if mime_type.startswith("audio/") else "playable"
    async with pool.connection() as conn:
        await add_item_media(
            conn,
            item_id=item_id,
            role=primary_role,
            storage_backend=storage.backend_name,
            storage_key=blob_key,
            mime_type=mime_type,
            file_size_bytes=len(stored_data),
            sha256_hash=compute_sha256(stored_data),
            phash=phash_bits,
            width=width,
            height=height,
            duration_ms=duration_ms,
        )

        if thumb_bytes:
            thumb_sha = compute_sha256(thumb_bytes)
            thumb_key = f"thumbs/{thumb_sha[:2]}/{thumb_sha}.jpg"
            if not await storage.exists(thumb_key):
                await storage.put_bytes(thumb_key, thumb_bytes, content_type="image/jpeg")
            thumb_phash, tw, th = await asyncio.to_thread(compute_image_phash_bits, thumb_bytes)
            await add_item_media(
                conn,
                item_id=item_id,
                role="thumbnail",
                storage_backend=storage.backend_name,
                storage_key=thumb_key,
                mime_type="image/jpeg",
                file_size_bytes=len(thumb_bytes),
                sha256_hash=thumb_sha,
                phash=thumb_phash,
                width=tw,
                height=th,
            )

    return phash_bits, width, height, duration_ms


async def _handle_url_ingest(
    pool: AsyncConnectionPool[Any],
    job: dict[str, Any],
    storage: BlobStorage,
    ai_provider: AIProvider,
    settings: Settings,
) -> UUID:
    payload = job.get("payload") or {}
    raw_url = str(job.get("source_url") or payload.get("url") or "").strip()
    if not raw_url:
        raise PermanentDownloadError("url_ingest job missing source_url")
    canonical = canonicalize_url(raw_url)
    title_hint = str(payload.get("title") or "").strip()
    user_note = str(payload.get("user_note") or "").strip()
    platform_hint = payload.get("platform_metadata")
    if not isinstance(platform_hint, dict):
        platform_hint = {}

    async with pool.connection() as conn:
        existing = await get_item_by_canonical_url(conn, canonical)
    if existing is not None:
        return existing["id"]

    asset = await download_url(
        canonical,
        settings,
        title_hint=title_hint,
        platform_hint=platform_hint,
    )
    sha256 = compute_sha256(asset.data)

    async with pool.connection() as conn:
        item, deduped = await create_item(
            conn,
            title=title_hint or asset.title,
            media_category=asset.media_category,
            source_channel=job["source_channel"],
            source_url=canonical,
            canonical_url=canonical,
            content_sha256=sha256,
            user_note=user_note,
            platform_metadata=asset.platform_metadata,
            ai_status="pending",
        )
    item_id: UUID = item["id"]

    if not deduped:
        phash_bits, _, _, duration_ms = await _store_media_and_derivatives(
            pool,
            item_id=item_id,
            data=asset.data,
            filename=asset.filename,
            mime_type=asset.mime_type,
            sha256=sha256,
            storage=storage,
        )
        await _enrich_and_persist_item(
            pool,
            item_id=item_id,
            ai_provider=ai_provider,
            storage=storage,
            title_hint=title_hint or asset.title,
            text_hint=title_hint or user_note,
            media_category_hint=asset.media_category,
            media_bytes=asset.data,
            mime_type=asset.mime_type,
            filename=asset.filename,
            source_url=canonical,
            primary_phash=phash_bits,
            platform_metadata_merge=asset.platform_metadata,
            duration_ms=duration_ms,
        )

    return item_id


async def _handle_file_or_watch(
    pool: AsyncConnectionPool[Any],
    job: dict[str, Any],
    storage: BlobStorage,
    ai_provider: AIProvider,
    settings: Settings,
) -> UUID:
    payload = job.get("payload") or {}
    file_path_raw = payload.get("file_path")
    filename = str(payload.get("filename") or "").strip()
    storage_key_hint = payload.get("storage_key")
    mime_hint = payload.get("mime_type")
    max_bytes = settings.max_upload_mb * 1024 * 1024

    if file_path_raw:
        src_path = Path(str(file_path_raw))
        if src_path.is_symlink():
            raise PermanentDownloadError(f"Symlink watch file rejected: {src_path}")
        if not src_path.is_file():
            raise PermanentDownloadError(f"Watched file missing: {src_path}")
        if job["job_type"] == "watch_file":
            inbox_root = settings.watch_inbox_path.resolve()
            if not src_path.resolve().is_relative_to(inbox_root):
                raise PermanentDownloadError(f"Watch file escapes WATCH_INBOX_DIR: {src_path}")
        if src_path.stat().st_size > max_bytes:
            raise PermanentDownloadError(
                f"Watched file exceeds MAX_UPLOAD_MB ({settings.max_upload_mb} MB): {src_path.name}"
            )
        data = await asyncio.to_thread(src_path.read_bytes)
        filename = filename or src_path.name
    elif storage_key_hint:
        data = await storage.get_bytes(str(storage_key_hint))
        filename = filename or Path(str(storage_key_hint)).name
    else:
        raise PermanentDownloadError("file_ingest/watch_file job missing file_path and storage_key")

    if not data:
        raise PermanentDownloadError(f"Zero-byte media file rejected: {filename}")

    try:
        mime_type = validate_media_mime_and_ext(mime_hint, filename)
    except UnsupportedMediaTypeError as exc:
        raise PermanentDownloadError(str(exc)) from exc

    sha256 = compute_sha256(data)
    async with pool.connection() as conn:
        existing = await get_item_by_sha256(conn, sha256)
    if existing is not None:
        return existing["id"]

    category = str(payload.get("media_category") or "") or detect_media_category(mime_type, filename)
    title_hint = str(payload.get("title") or "").strip()
    user_note = str(payload.get("user_note") or "").strip()
    title_was_auto = bool(payload.get("title_was_auto", job["job_type"] == "watch_file" and not title_hint))
    category_was_auto = bool(
        payload.get("category_was_auto", job["job_type"] == "watch_file" and not payload.get("media_category"))
    )

    async with pool.connection() as conn:
        item, deduped = await create_item(
            conn,
            title=title_hint or Path(filename).stem.replace("_", " ").replace("-", " ").title(),
            media_category=category,
            source_channel=job["source_channel"],
            content_sha256=sha256,
            user_note=user_note,
            platform_metadata={"original_filename": filename},
            ai_status="pending",
        )
    item_id: UUID = item["id"]

    if not deduped:
        phash_bits, _, _, duration_ms = await _store_media_and_derivatives(
            pool,
            item_id=item_id,
            data=data,
            filename=filename,
            mime_type=mime_type,
            sha256=sha256,
            storage=storage,
        )
        await _enrich_and_persist_item(
            pool,
            item_id=item_id,
            ai_provider=ai_provider,
            storage=storage,
            title_hint=title_hint,
            text_hint=user_note,
            media_category_hint=category,
            media_bytes=data,
            mime_type=mime_type,
            filename=filename,
            primary_phash=phash_bits,
            title_was_auto=title_was_auto,
            category_was_auto=category_was_auto,
            duration_ms=duration_ms,
        )

    if job["job_type"] == "watch_file" and settings.watch_inbox_move_processed and file_path_raw:
        src_path = Path(str(file_path_raw))
        if src_path.is_file() and not src_path.is_symlink():
            processed_dir = settings.watch_inbox_path / ".processed"
            processed_dir.mkdir(parents=True, exist_ok=True)
            dest = processed_dir / src_path.name
            if dest.exists():
                dest = processed_dir / f"{src_path.stem}_{sha256[:8]}{src_path.suffix}"
            shutil.move(str(src_path), str(dest))

    return item_id


async def process_job(
    pool: AsyncConnectionPool[Any],
    job: dict[str, Any],
    storage: BlobStorage,
    ai_provider: AIProvider,
    settings: Settings,
) -> UUID | None:
    """Execute one claimed ingest_jobs row and finalize status in PostgreSQL."""
    job_id: UUID = job["id"]
    job_type = str(job["job_type"])
    payload = job.get("payload") or {}
    item_id: UUID | None = job.get("item_id")

    try:
        if job_type == "url_ingest":
            item_id = await _handle_url_ingest(pool, job, storage, ai_provider, settings)
        elif job_type in ("watch_file", "file_ingest"):
            item_id = await _handle_file_or_watch(pool, job, storage, ai_provider, settings)
        elif job_type in ("ai_enrich", "text_ingest", "reembed"):
            if item_id is None:
                raise PermanentDownloadError(f"{job_type} job missing item_id")
            enriched = await _enrich_and_persist_item(
                pool,
                item_id=item_id,
                ai_provider=ai_provider,
                storage=storage,
                text_hint=str(payload.get("text_hint") or ""),
                title_hint=str(payload.get("title_hint") or ""),
                media_category_hint=payload.get("media_category_hint"),
                filename=str(payload.get("filename") or ""),
                title_was_auto=bool(payload.get("title_was_auto", False)),
                category_was_auto=bool(payload.get("category_was_auto", False)),
            )
            if enriched is None:
                raise PermanentDownloadError(f"Item {item_id} no longer exists")
        else:
            raise PermanentDownloadError(f"Unsupported job_type: {job_type!r}")

        async with pool.connection() as conn:
            await complete_job(
                conn,
                job_id,
                item_id=item_id,
                update_domain_throttle=(settings.downloader_mode != "mock"),
            )
        return item_id

    except RateLimitError as exc:
        logger.warning("Job %s rate-limited: %s", job_id, exc)
        async with pool.connection() as conn:
            await rate_limit_job(
                conn,
                job_id,
                retry_after_seconds=exc.retry_after_seconds,
                error_message=str(exc),
            )
        return None

    except ValidationError as exc:
        # Pydantic ValidationError subclasses ValueError; treat malformed AI JSON as retryable
        logger.warning("Job %s failed schema validation (will retry): %s", job_id, exc)
        async with pool.connection() as conn:
            updated = await fail_job(
                conn,
                job_id,
                error_code=type(exc).__name__,
                error_message=str(exc),
                permanent=False,
            )
            if item_id is not None and updated and updated["status"] == "dead_letter":
                await update_item(conn, item_id, ai_status="failed")
        return None

    except (PermanentDownloadError, ValueError) as exc:
        logger.error("Job %s permanently failed: %s", job_id, exc)
        async with pool.connection() as conn:
            updated = await fail_job(
                conn,
                job_id,
                error_code=type(exc).__name__,
                error_message=str(exc),
                permanent=True,
            )
            if item_id is not None and updated and updated["status"] == "dead_letter":
                await update_item(conn, item_id, ai_status="failed")
        return None

    except Exception as exc:
        logger.exception("Job %s failed transiently: %s", job_id, exc)
        async with pool.connection() as conn:
            updated = await fail_job(
                conn,
                job_id,
                error_code=type(exc).__name__,
                error_message=str(exc),
                permanent=False,
            )
            if item_id is not None and updated and updated["status"] == "dead_letter":
                await update_item(conn, item_id, ai_status="failed")
        return None
