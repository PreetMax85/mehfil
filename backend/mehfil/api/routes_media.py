"""Media binary streaming route with HTTP 206 Partial Content Range support."""

from __future__ import annotations

import re
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from mehfil.db.repositories import get_media_by_id

router = APIRouter(tags=["media"])

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_CACHE_CONTROL = "public, max-age=31536000, immutable"


def _parse_single_range(range_header: str, total_size: int) -> tuple[int, int] | None:
    """Parse RFC 9110 single byte-range header. Returns (start, end) inclusive or None if invalid/416."""
    match = _RANGE_RE.fullmatch(range_header.strip())
    if not match:
        return None
    start_s, end_s = match.groups()
    if not start_s and not end_s:
        return None
    if total_size <= 0:
        return None

    if start_s and end_s:
        start = int(start_s)
        end = min(int(end_s), total_size - 1)
    elif start_s:
        start = int(start_s)
        end = total_size - 1
    else:
        suffix = int(end_s)
        if suffix <= 0:
            return None
        start = max(0, total_size - suffix)
        end = total_size - 1

    if start < 0 or start >= total_size or end < start:
        return None
    return start, end


@router.get("/media/{media_id}")
async def stream_media(request: Request, media_id: UUID) -> Response:
    pool = request.app.state.pool
    storage = request.app.state.storage

    async with pool.connection() as conn:
        media_row = await get_media_by_id(conn, media_id)
    if media_row is None:
        raise HTTPException(status_code=404, detail="Media asset not found")

    storage_key = str(media_row["storage_key"])
    try:
        meta = await storage.stat(storage_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if meta is None:
        raise HTTPException(status_code=404, detail="Media blob missing in storage")

    total_size = int(meta.size_bytes)
    content_type = str(media_row.get("mime_type") or meta.content_type or "application/octet-stream")
    etag = meta.etag or f'"{media_row["sha256_hash"][:32]}"'

    base_headers = {
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "Cache-Control": _CACHE_CONTROL,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; media-src 'self'",
    }

    if_none_match = request.headers.get("if-none-match")
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=base_headers)

    range_header = request.headers.get("range")
    if range_header:
        parsed_range = _parse_single_range(range_header, total_size)
        if parsed_range is None:
            return Response(
                status_code=416,
                headers={
                    **base_headers,
                    "Content-Range": f"bytes */{total_size}",
                },
            )
        start, end = parsed_range
        content_length = (end - start) + 1
        headers = {
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{total_size}",
            "Content-Length": str(content_length),
        }
        return StreamingResponse(
            storage.open_range(storage_key, start, end),
            status_code=206,
            media_type=content_type,
            headers=headers,
        )

    headers = {
        **base_headers,
        "Content-Length": str(total_size),
    }
    if total_size == 0:
        return Response(content=b"", status_code=200, media_type=content_type, headers=headers)
    return StreamingResponse(
        storage.open_range(storage_key, 0, total_size - 1),
        status_code=200,
        media_type=content_type,
        headers=headers,
    )
