"""Capture & ingestion routes: /ingest/{share,url,upload,text}, /imports/export, /watch-inbox/scan."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile as StarletteUploadFile

from mehfil.api.schemas import (
    ExportImportResponse,
    ShareIngestResponse,
    TextIngestRequest,
    UrlIngestRequest,
    UrlIngestResponse,
    WatchInboxScanResponse,
)
from mehfil.db.queue import PRIORITY_LIVE_SHARE, enqueue_job
from mehfil.db.repositories import (
    ALLOWED_MEDIA_CATEGORIES,
    add_item_media,
    create_item,
    find_near_duplicates_by_phash,
    get_item_by_canonical_url,
    get_item_by_sha256,
    upsert_transcript,
)
from mehfil.ingestion.export_importers import import_export_entries, parse_export_payload
from mehfil.ingestion.media_processor import (
    UnsupportedMediaTypeError,
    compute_image_phash_bits,
    compute_sha256,
    detect_media_category,
    probe_media_bytes,
    safe_extension,
    validate_media_mime_and_ext,
)
from mehfil.ingestion.url_utils import canonicalize_url, extract_domain, extract_first_url
from mehfil.ingestion.watch_inbox import scan_watch_inbox

router = APIRouter(tags=["ingest"])


def _safe_filename(raw_name: str | None) -> str:
    # Strip directory traversal segments (both POSIX and Windows separators)
    cleaned = (raw_name or "upload.bin").replace("\\", "/").split("/")[-1].strip()
    cleaned = cleaned.replace("\x00", "")
    return cleaned or "upload.bin"


async def _read_upload_bounded(
    upload: UploadFile | StarletteUploadFile,
    max_bytes: int,
    *,
    label: str = "MAX_UPLOAD_MB",
) -> bytes:
    """Stream upload in 64 KB chunks and fail fast with HTTP 413 if over max_bytes."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds {label} ({max_bytes // (1024 * 1024)} MB).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _ingest_uploaded_bytes(
    request: Request,
    *,
    data: bytes,
    raw_filename: str,
    raw_mime: str | None,
    source_channel: str,
    title: str | None = None,
    user_note: str = "",
    media_category: str | None = None,
) -> tuple[dict[str, Any], int]:
    settings = request.app.state.settings
    pool = request.app.state.pool
    storage = request.app.state.storage

    filename = _safe_filename(raw_filename)
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds MAX_UPLOAD_MB ({settings.max_upload_mb} MB).",
        )

    try:
        mime_type = validate_media_mime_and_ext(raw_mime, filename)
    except UnsupportedMediaTypeError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc

    if media_category is not None and media_category not in ALLOWED_MEDIA_CATEGORIES:
        raise HTTPException(status_code=422, detail=f"Invalid media_category: {media_category!r}")

    sha256 = compute_sha256(data)
    async with pool.connection() as conn:
        existing = await get_item_by_sha256(conn, sha256)
        if existing is not None:
            return (
                {
                    "job_id": None,
                    "item_id": str(existing["id"]),
                    "status": "deduplicated",
                    "deduplicated": True,
                    "near_duplicate_item_id": None,
                },
                200,
            )

    ext = safe_extension(filename, mime_type)
    blob_key = f"blobs/{sha256[:2]}/{sha256}{ext}"
    if not await storage.exists(blob_key):
        await storage.put_bytes(blob_key, data, content_type=mime_type)

    phash_bits: str | None = None
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None

    if mime_type.startswith("image/"):
        phash_bits, width, height = await asyncio.to_thread(compute_image_phash_bits, data)
    else:
        meta = await probe_media_bytes(data, mime_type, filename)
        width, height, duration_ms = meta["width"], meta["height"], meta["duration_ms"]

    title_was_auto = not bool((title or "").strip())
    category_was_auto = not bool(media_category)
    eff_category = media_category or detect_media_category(mime_type, filename)
    eff_title = (title or "").strip() or Path(filename).stem.replace("_", " ").replace("-", " ").title() or "Uploaded Media"
    primary_role = "audio" if mime_type.startswith("audio/") else "playable"

    near_dup_id: str | None = None
    async with pool.connection() as conn:
        if phash_bits is not None:
            near_matches = await find_near_duplicates_by_phash(
                conn,
                phash_bits,
                max_distance=settings.phash_default_max_distance,
                limit=1,
            )
            if near_matches:
                near_dup_id = str(near_matches[0]["item"]["id"])

        item, deduped = await create_item(
            conn,
            title=eff_title,
            media_category=eff_category,
            source_channel=source_channel,
            content_sha256=sha256,
            primary_phash=phash_bits,
            user_note=user_note,
            platform_metadata={"original_filename": filename},
            ai_status="pending",
        )
        item_id: UUID = item["id"]
        if deduped:
            return (
                {
                    "job_id": None,
                    "item_id": str(item_id),
                    "status": "deduplicated",
                    "deduplicated": True,
                    "near_duplicate_item_id": near_dup_id,
                },
                200,
            )

        await add_item_media(
            conn,
            item_id=item_id,
            role=primary_role,
            storage_backend=storage.backend_name,
            storage_key=blob_key,
            mime_type=mime_type,
            file_size_bytes=len(data),
            sha256_hash=sha256,
            phash=phash_bits,
            width=width,
            height=height,
            duration_ms=duration_ms,
        )
        job, _ = await enqueue_job(
            conn,
            job_type="ai_enrich",
            source_channel=source_channel,
            priority=PRIORITY_LIVE_SHARE,
            domain="local",
            dedup_key=f"enrich:{item_id}",
            item_id=item_id,
            payload={
                "filename": filename,
                "title_hint": eff_title,
                "text_hint": user_note,
                "media_category_hint": eff_category,
                "title_was_auto": title_was_auto,
                "category_was_auto": category_was_auto,
            },
            max_attempts=settings.worker_max_attempts,
        )

    return (
        {
            "job_id": str(job["id"]),
            "item_id": str(item_id),
            "status": "queued",
            "deduplicated": False,
            "near_duplicate_item_id": near_dup_id,
        },
        202,
    )


async def _ingest_text_item(
    request: Request,
    *,
    text: str,
    title: str | None = None,
    media_category: str = "shayari",
    user_note: str = "",
    source_channel: str = "direct_upload",
) -> tuple[dict[str, Any], int]:
    settings = request.app.state.settings
    pool = request.app.state.pool
    clean_text = text.replace("\x00", "").strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text content cannot be empty.")

    sha256 = compute_sha256(clean_text.encode("utf-8"))
    eff_title = (title or "").strip() or clean_text.splitlines()[0][:80]

    async with pool.connection() as conn:
        existing = await get_item_by_sha256(conn, sha256)
        if existing is not None:
            return (
                {"item": existing, "job_id": None, "deduplicated": True},
                200,
            )

        item, deduped = await create_item(
            conn,
            title=eff_title,
            media_category=media_category,
            source_channel=source_channel,
            content_sha256=sha256,
            user_note=user_note,
            ai_status="pending",
        )
        if deduped:
            return (
                {"item": item, "job_id": None, "deduplicated": True},
                200,
            )

        item_id: UUID = item["id"]
        has_non_latin = any(ord(ch) > 127 for ch in clean_text)
        await upsert_transcript(
            conn,
            item_id,
            original_script=clean_text if has_non_latin else "",
            romanized_hinglish=clean_text,
        )
        # Re-hydrate so returned ItemCard reflects the stored transcript immediately
        from mehfil.db.repositories import get_item_by_id

        hydrated = await get_item_by_id(conn, item_id) or item
        job, _ = await enqueue_job(
            conn,
            job_type="ai_enrich",
            source_channel=source_channel,
            priority=PRIORITY_LIVE_SHARE,
            domain="local",
            dedup_key=f"enrich:{item_id}",
            item_id=item_id,
            payload={
                "text_hint": clean_text,
                "title_hint": eff_title,
                "media_category_hint": media_category,
            },
            max_attempts=settings.worker_max_attempts,
        )

    return ({"item": hydrated, "job_id": str(job["id"]), "deduplicated": False}, 201)


@router.post("/ingest/url", response_model=UrlIngestResponse, status_code=202)
async def ingest_url_route(request: Request, body: UrlIngestRequest) -> JSONResponse:
    settings = request.app.state.settings
    pool = request.app.state.pool

    try:
        canonical = canonicalize_url(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async with pool.connection() as conn:
        existing = await get_item_by_canonical_url(conn, canonical)
        if existing is not None:
            return JSONResponse(
                status_code=202,
                content={
                    "job_id": None,
                    "status": "deduplicated",
                    "deduplicated": True,
                    "existing_item_id": str(existing["id"]),
                },
            )

        payload: dict[str, Any] = {
            "url": canonical,
            "canonical_url": canonical,
            "user_note": body.user_note,
        }
        if body.collection_id is not None:
            payload["collection_id"] = str(body.collection_id)

        job, deduped = await enqueue_job(
            conn,
            job_type="url_ingest",
            source_channel="manual_url",
            priority=PRIORITY_LIVE_SHARE,
            source_url=canonical,
            domain=extract_domain(canonical),
            dedup_key=f"url:{canonical}",
            payload=payload,
            max_attempts=settings.worker_max_attempts,
        )
    return JSONResponse(
        status_code=202,
        content={
            "job_id": str(job["id"]),
            "status": "deduplicated" if deduped else "queued",
            "deduplicated": deduped,
            "existing_item_id": str(job["item_id"]) if job.get("item_id") else None,
        },
    )


@router.post("/ingest/upload")
async def ingest_upload_route(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    user_note: str = Form(default=""),
    media_category: str | None = Form(default=None),
) -> JSONResponse:
    settings = request.app.state.settings
    data = await _read_upload_bounded(file, settings.max_upload_mb * 1024 * 1024)
    body, status_code = await _ingest_uploaded_bytes(
        request,
        data=data,
        raw_filename=file.filename or "upload.bin",
        raw_mime=file.content_type,
        source_channel="direct_upload",
        title=title,
        user_note=user_note,
        media_category=media_category,
    )
    return JSONResponse(status_code=status_code, content=body)


@router.post("/ingest/text")
async def ingest_text_route(request: Request, body: TextIngestRequest) -> JSONResponse:
    resp_body, status_code = await _ingest_text_item(
        request,
        text=body.text,
        title=body.title,
        media_category=body.media_category,
        user_note=body.user_note,
        source_channel="direct_upload",
    )
    # Encode UUID/datetime via FastAPI encoder
    from fastapi.encoders import jsonable_encoder

    return JSONResponse(status_code=status_code, content=jsonable_encoder(resp_body))


@router.post("/ingest/share", response_model=ShareIngestResponse, status_code=202)
async def ingest_share_route(request: Request) -> JSONResponse:
    """Accept Android Web Share Target v2 multipart/form-data OR JSON payloads (zero mandatory tags)."""
    content_type = (request.headers.get("content-type") or "").lower()
    title = ""
    text = ""
    url_field = ""
    files: list[StarletteUploadFile] = []

    if "application/json" in content_type:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON body: {exc}") from exc
        title = str(body.get("title") or "").strip()
        text = str(body.get("text") or "").strip()
        url_field = str(body.get("url") or "").strip()
    else:
        form = await request.form()
        title = str(form.get("title") or "").strip()
        text = str(form.get("text") or "").strip()
        url_field = str(form.get("url") or "").strip()
        for key in ("media", "files", "file"):
            for val in form.getlist(key):
                if isinstance(val, StarletteUploadFile):
                    files.append(val)

    # 1. File channel (highest precedence when binary media is shared)
    if files:
        job_ids: list[str] = []
        last_item_id: str | None = None
        all_deduped = True
        settings = request.app.state.settings
        max_bytes = settings.max_upload_mb * 1024 * 1024
        for f in files:
            data = await _read_upload_bounded(f, max_bytes)
            res, _ = await _ingest_uploaded_bytes(
                request,
                data=data,
                raw_filename=f.filename or "shared_media.bin",
                raw_mime=f.content_type,
                source_channel="share_target",
                title=title or None,
                user_note=text,
            )
            if res.get("job_id"):
                job_ids.append(str(res["job_id"]))
            if res.get("item_id"):
                last_item_id = str(res["item_id"])
            if not res.get("deduplicated"):
                all_deduped = False
        return JSONResponse(
            status_code=202,
            content={
                "status": "deduplicated" if all_deduped else "queued",
                "job_ids": job_ids,
                "item_id": last_item_id,
                "deduplicated": all_deduped,
                "detected_channel": "file",
            },
        )

    # 2. URL channel (handles Android quirk where Instagram/Reddit stuffs URL inside `text`)
    candidate_url = extract_first_url(url_field) or extract_first_url(text)
    if candidate_url:
        try:
            canonical = canonicalize_url(candidate_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        settings = request.app.state.settings
        pool = request.app.state.pool
        async with pool.connection() as conn:
            existing = await get_item_by_canonical_url(conn, canonical)
            if existing is not None:
                return JSONResponse(
                    status_code=202,
                    content={
                        "status": "deduplicated",
                        "job_ids": [],
                        "item_id": str(existing["id"]),
                        "deduplicated": True,
                        "detected_channel": "url",
                    },
                )
            job, deduped = await enqueue_job(
                conn,
                job_type="url_ingest",
                source_channel="share_target",
                priority=PRIORITY_LIVE_SHARE,
                source_url=canonical,
                domain=extract_domain(canonical),
                dedup_key=f"url:{canonical}",
                payload={
                    "url": canonical,
                    "canonical_url": canonical,
                    "title": title,
                    "user_note": text if text and text != candidate_url else "",
                },
                max_attempts=settings.worker_max_attempts,
            )
        return JSONResponse(
            status_code=202,
            content={
                "status": "deduplicated" if deduped else "queued",
                "job_ids": [] if deduped else [str(job["id"])],
                "item_id": str(job["item_id"]) if job.get("item_id") else None,
                "deduplicated": deduped,
                "detected_channel": "url",
            },
        )

    # 3. Text / Shayari channel
    if text or title:
        combined_text = text or title
        res, _ = await _ingest_text_item(
            request,
            text=combined_text,
            title=title or None,
            media_category="shayari",
            source_channel="share_target",
        )
        deduped = bool(res["deduplicated"])
        job_id = res.get("job_id")
        return JSONResponse(
            status_code=202,
            content={
                "status": "deduplicated" if deduped else "created",
                "job_ids": [str(job_id)] if job_id else [],
                "item_id": str(res["item"]["id"]),
                "deduplicated": deduped,
                "detected_channel": "text",
            },
        )

    raise HTTPException(
        status_code=400,
        detail="Share payload contained no media file, URL, or text.",
    )


@router.post("/imports/export", response_model=ExportImportResponse, status_code=202)
async def import_export_route(
    request: Request,
    file: UploadFile = File(...),
    source: str = Form(default="auto"),
    pace_seconds: float | None = Form(default=None),
) -> ExportImportResponse:
    settings = request.app.state.settings
    pool = request.app.state.pool
    raw_bytes = await _read_upload_bounded(
        file, 50 * 1024 * 1024, label="MAX_EXPORT_MB"
    )
    parse_result = parse_export_payload(
        raw_bytes,
        filename=file.filename or "",
        source=source,
    )
    eff_pace = (
        settings.backlog_rate_limit_seconds
        if pace_seconds is None
        else max(0.0, float(pace_seconds))
    )
    async with pool.connection() as conn:
        summary = await import_export_entries(
            conn,
            parse_result,
            pace_seconds=eff_pace,
            max_attempts=settings.worker_max_attempts,
        )
    return ExportImportResponse(**summary)


@router.post("/watch-inbox/scan", response_model=WatchInboxScanResponse)
async def scan_watch_inbox_route(request: Request) -> WatchInboxScanResponse:
    settings = request.app.state.settings
    pool = request.app.state.pool
    async with pool.connection() as conn:
        result = await scan_watch_inbox(conn, settings)
    request.app.state.watch_inbox_last_scan_at = datetime.now(timezone.utc)
    return WatchInboxScanResponse(**result)
