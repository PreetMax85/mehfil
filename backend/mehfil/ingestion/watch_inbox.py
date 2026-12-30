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


def is_syncthing_temp_or_hidden(path: Path) -> bool:
    """Return True for Syncthing staging files, dotfiles, and partial browser downloads."""
    name = path.name
    lower = name.lower()
    if name.startswith(".") or name.startswith("~syncthing~"):
        return True
    if ".syncthing." in lower:
        return True
    if lower.endswith(_TEMP_SUFFIXES):
        return True
    return False


def _iter_inbox_files(inbox_dir: Path) -> list[Path]:
    if not inbox_dir.exists() or not inbox_dir.is_dir():
        return []
    files: list[Path] = []
    for entry in sorted(inbox_dir.rglob("*")):
        if not entry.is_file():
            continue
        rel_parts = entry.relative_to(inbox_dir).parts
        if any(p in _IGNORED_DIR_NAMES for p in rel_parts[:-1]):
            continue
        files.append(entry)
    return files


async def scan_watch_inbox(
    conn: AsyncConnection[dict[str, Any]],
    settings: Settings,
    *,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Scan WATCH_INBOX_DIR for stable, valid media files and enqueue watch_file jobs."""
    inbox_dir = settings.watch_inbox_path
    inbox_dir.mkdir(parents=True, exist_ok=True)
    debounce_seconds = max(settings.watch_inbox_debounce_ms / 1000.0, 0.5)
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

        if st.st_size <= 0:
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

        sha256 = await asyncio.to_thread(compute_file_sha256, path)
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
            },
            max_attempts=settings.worker_max_attempts,
        )
        if deduped:
            duplicates_skipped += 1
        else:
            enqueued += 1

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
    pending_files = sum(1 for p in files if not is_syncthing_temp_or_hidden(p))
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT COUNT(*)::int AS cnt
            FROM ingest_jobs
            WHERE source_channel = 'watch_inbox'
              AND status = 'completed'
            """
        )
        row = await cur.fetchone()
    processed_total = int(row["cnt"]) if row else 0
    return {
        "dir": str(inbox_dir),
        "pending_files": pending_files,
        "processed_total": processed_total,
        "last_scan_at": last_scan_at.isoformat() if last_scan_at else None,
    }
