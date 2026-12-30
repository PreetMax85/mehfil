"""Syncthing-safe watch_inbox auto-ingester with temp exclusion, debounce & SHA-256 dedup."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any

from psycopg import AsyncConnection

from mehfil.config import Settings
from mehfil.db.queue import PRIORITY_WATCH_INBOX, enqueue_job
from mehfil.db.repositories import get_item_by_sha256
from mehfil.ingestion.media_processor import (
    UnsupportedMediaTypeError,
    compute_file_sha256,
    validate_media_mime_and_ext,
)

_IGNORED_DIR_NAMES = frozenset({".stfolder", ".stversions", ".processed"})
_TEMP_SUFFIXES = (".tmp", ".part", ".crdownload", ".partial", ".download")
_STAT_SHA256_CACHE: dict[str, tuple[int, int, str]] = {}
_MAX_CACHE_ENTRIES = 20_000
_LAST_SCAN_AT: datetime | None = None


def reset_watch_inbox_cache() -> None:
    """Clear in-memory stat->sha256 cache (used in tests)."""
    _STAT_SHA256_CACHE.clear()


def is_syncthing_temp_or_hidden(path: Path) -> bool:
    """Return True for Syncthing staging/conflict files, dotfiles, and partial browser downloads."""
    name = path.name
    lower = name.lower()
    if name.startswith(".") or name.startswith("~syncthing~"):
        return True
    if ".syncthing." in lower or ".sync-conflict-" in lower:
        return True
    if lower.endswith(_TEMP_SUFFIXES):
        return True
    return False


def _iter_inbox_files(inbox_dir: Path) -> list[Path]:
    if not inbox_dir.exists() or not inbox_dir.is_dir():
        return []
    inbox_root = inbox_dir.resolve()
    files: list[Path] = []
    for entry in sorted(inbox_dir.rglob("*")):
        if entry.is_symlink():
            continue
        if not entry.is_file():
            continue
        rel_parts = entry.relative_to(inbox_dir).parts
        if any(p in _IGNORED_DIR_NAMES for p in rel_parts[:-1]):
            continue
        try:
            resolved = entry.resolve()
            if not resolved.is_relative_to(inbox_root):
                continue
        except OSError:
            continue
        files.append(entry)
    return files


def _cached_sha256(path: Path, st: Any) -> str:
    key = str(path.resolve())
    cached = _STAT_SHA256_CACHE.get(key)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    digest = compute_file_sha256(path)
    if len(_STAT_SHA256_CACHE) >= _MAX_CACHE_ENTRIES:
        _STAT_SHA256_CACHE.clear()
    _STAT_SHA256_CACHE[key] = (st.st_mtime_ns, st.st_size, digest)
    return digest


async def scan_watch_inbox(
    conn: AsyncConnection[dict[str, Any]],
    settings: Settings,
    *,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Scan WATCH_INBOX_DIR for stable, valid media files and enqueue watch_file jobs."""
    global _LAST_SCAN_AT
    inbox_dir = settings.watch_inbox_path
    inbox_dir.mkdir(parents=True, exist_ok=True)
    debounce_seconds = max(settings.watch_inbox_debounce_ms / 1000.0, 0.5)
    max_bytes = settings.max_upload_mb * 1024 * 1024
    current_ts = now_ts if now_ts is not None else time.time()

    scanned = 0
    enqueued = 0
    duplicates_skipped = 0
    ignored = 0

    candidates = await asyncio.to_thread(_iter_inbox_files, inbox_dir)
    for path in candidates:
        scanned += 1
        if is_syncthing_temp_or_hidden(path):
            ignored += 1
            continue

        try:
            st = path.stat()
        except OSError:
            ignored += 1
            continue

        if st.st_size <= 0 or st.st_size > max_bytes:
            ignored += 1
            continue

        # Wait until file mtime settles (protects active Syncthing / OS copies)
        if (current_ts - st.st_mtime) < debounce_seconds:
            ignored += 1
            continue

        try:
            mime_type = validate_media_mime_and_ext(None, path.name)
        except UnsupportedMediaTypeError:
            ignored += 1
            continue

        sha256 = await asyncio.to_thread(_cached_sha256, path, st)
        existing_item = await get_item_by_sha256(conn, sha256)
        if existing_item is not None:
            duplicates_skipped += 1
            continue

        _, deduped = await enqueue_job(
            conn,
            job_type="watch_file",
            source_channel="watch_inbox",
            priority=PRIORITY_WATCH_INBOX,
            domain="local",
            dedup_key=f"sha256:{sha256}",
            payload={
                "file_path": str(path.resolve()),
                "filename": path.name,
                "sha256": sha256,
                "mime_type": mime_type,
                "file_size_bytes": int(st.st_size),
                "title_was_auto": True,
                "category_was_auto": True,
            },
            max_attempts=settings.worker_max_attempts,
        )
        if deduped:
            duplicates_skipped += 1
        else:
            enqueued += 1

    _LAST_SCAN_AT = datetime.now(timezone.utc)
    return {
        "scanned": scanned,
        "enqueued": enqueued,
        "duplicates_skipped": duplicates_skipped,
        "ignored": ignored,
    }


async def get_watch_inbox_status(
    conn: AsyncConnection[dict[str, Any]],
    settings: Settings,
    *,
    last_scan_at: datetime | None = None,
) -> dict[str, Any]:
    """Return Watch Inbox telemetry matching GET /api/v1/jobs contract."""
    inbox_dir = settings.watch_inbox_path
    files = await asyncio.to_thread(_iter_inbox_files, inbox_dir)
    max_bytes = settings.max_upload_mb * 1024 * 1024

    candidate_hashes: list[str] = []
    unhashed_pending = 0
    for p in files:
        if is_syncthing_temp_or_hidden(p):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_size <= 0 or st.st_size > max_bytes:
            continue
        try:
            validate_media_mime_and_ext(None, p.name)
        except UnsupportedMediaTypeError:
            continue
        cached = _STAT_SHA256_CACHE.get(str(p.resolve()))
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            candidate_hashes.append(cached[2])
        else:
            unhashed_pending += 1

    known_hashes: set[str] = set()
    async with conn.cursor() as cur:
        if candidate_hashes:
            await cur.execute(
                "SELECT trim(content_sha256) AS sha FROM items WHERE content_sha256 = ANY(%s)",
                (candidate_hashes,),
            )
            for row in await cur.fetchall():
                known_hashes.add(row["sha"])
            dedup_keys = [f"sha256:{h}" for h in candidate_hashes]
            await cur.execute(
                """
                SELECT dedup_key FROM ingest_jobs
                WHERE dedup_key = ANY(%s)
                  AND status IN ('queued', 'running', 'completed')
                """,
                (dedup_keys,),
            )
            for row in await cur.fetchall():
                dk = row["dedup_key"]
                if dk and dk.startswith("sha256:"):
                    known_hashes.add(dk[len("sha256:"):])

        await cur.execute(
            """
            SELECT
              COUNT(*) FILTER (WHERE status = 'completed')::int AS cnt,
              MAX(created_at) AS latest_job_at
            FROM ingest_jobs
            WHERE source_channel = 'watch_inbox'
            """
        )
        row = await cur.fetchone()

    pending_files = unhashed_pending + sum(1 for h in candidate_hashes if h not in known_hashes)
    processed_total = int(row["cnt"]) if row else 0
    latest_job_at = row["latest_job_at"] if row else None
    effective_last_scan = last_scan_at or _LAST_SCAN_AT or latest_job_at
    return {
        "dir": str(inbox_dir),
        "pending_files": pending_files,
        "processed_total": processed_total,
        "last_scan_at": effective_last_scan.isoformat() if effective_last_scan else None,
    }
