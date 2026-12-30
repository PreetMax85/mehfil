"""Zero-Redis PostgreSQL transactional background job queue.

Implements:
- Idempotent job enqueue via partial unique index on ``dedup_key``
- Race-free ``FOR UPDATE SKIP LOCKED`` atomic claiming:
  - ``candidate_local`` locks only ``ingest_jobs`` for full N-worker concurrency
  - ``candidate_external`` joins & locks ``domain_throttle`` alongside ``ingest_jobs``
    so external domains (instagram.com, reddit.com, etc.) serialize strictly without
    READ COMMITTED race conditions
- Exponential transient backoff vs longer per-domain rate-limit backoff
- Dead-lettering, stale-lock recovery, manual retry/cancel
- Dedicated non-pooled ``autocommit=True`` ``LISTEN/NOTIFY`` wakeup
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
import re
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection, sql
from psycopg.types.json import Jsonb

from mehfil.db.pool import open_listen_connection
from mehfil.db.repositories import ALLOWED_SOURCE_CHANNELS

ALLOWED_JOB_TYPES = frozenset(
    {"url_ingest", "file_ingest", "watch_file", "text_ingest", "ai_enrich", "reembed"}
)
ALLOWED_JOB_STATUSES = frozenset(
    {"queued", "running", "completed", "failed", "dead_letter", "cancelled"}
)

PRIORITY_LIVE_SHARE = 10
PRIORITY_TELEGRAM = 20
PRIORITY_WATCH_INBOX = 50
PRIORITY_EXPORT_BACKLOG = 100
DEFAULT_NOTIFY_CHANNEL = "mehfil_ingest_jobs"

_CHANNEL_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_MAX_ERROR_LEN = 4000


async def enqueue_job(
    conn: AsyncConnection[dict[str, Any]],
    *,
    job_type: str,
    source_channel: str,
    payload: dict[str, Any] | None = None,
    priority: int = PRIORITY_WATCH_INBOX,
    source_url: str | None = None,
    domain: str = "local",
    dedup_key: str | None = None,
    item_id: UUID | None = None,
    max_attempts: int = 5,
    run_after: datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    """Enqueue a background job idempotently via ``dedup_key``.

    Returns ``(job_row, deduplicated)``.
    """
    if job_type not in ALLOWED_JOB_TYPES:
        raise ValueError(f"Invalid job_type: {job_type!r}")
    if source_channel not in ALLOWED_SOURCE_CHANNELS:
        raise ValueError(f"Invalid source_channel: {source_channel!r}")

    clean_domain = (domain or "local").strip().lower() or "local"

    async with conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO ingest_jobs (
              job_type, source_channel, priority, source_url, domain,
              dedup_key, payload, item_id, max_attempts, run_after
            )
            VALUES (
              %(job_type)s, %(source_channel)s, %(priority)s, %(source_url)s, %(domain)s,
              %(dedup_key)s, %(payload)s::jsonb, %(item_id)s::uuid, %(max_attempts)s,
              COALESCE(%(run_after)s::timestamptz, now())
            )
            ON CONFLICT (dedup_key)
              WHERE dedup_key IS NOT NULL AND status IN ('queued', 'running', 'completed')
              DO NOTHING
            RETURNING *
            """,
            {
                "job_type": job_type,
                "source_channel": source_channel,
                "priority": int(priority),
                "source_url": source_url,
                "domain": clean_domain,
                "dedup_key": dedup_key,
                "payload": Jsonb(payload if payload is not None else {}),
                "item_id": item_id,
                "max_attempts": int(max_attempts),
                "run_after": run_after,
            },
        )
        inserted = await cur.fetchone()
        if inserted is not None:
            return dict(inserted), False

        if dedup_key is not None:
            await cur.execute(
                """
                SELECT *
                FROM ingest_jobs
                WHERE dedup_key = %(dedup_key)s
                  AND status IN ('queued', 'running', 'completed')
                ORDER BY created_at DESC
                LIMIT 1
                """,
                {"dedup_key": dedup_key},
            )
            existing = await cur.fetchone()
            if existing is not None:
                return dict(existing), True

    raise RuntimeError(
        "ingest_jobs insert hit dedup conflict but existing row could not be located."
    )


async def claim_next_job(
    conn: AsyncConnection[dict[str, Any]],
    worker_id: str,
) -> dict[str, Any] | None:
    """Atomically claim the highest-priority eligible job using FOR UPDATE SKIP LOCKED.

    Splits ``'local'`` jobs (unlimited worker concurrency, locks only ``j``) from
    external domains (``JOIN domain_throttle dt ... FOR UPDATE OF j, dt SKIP LOCKED``)
    so concurrent workers never race on same-domain serialization.
    """
    async with conn.cursor() as cur:
        await cur.execute(
            """
            WITH candidate_local AS (
              SELECT j.id, j.priority, j.run_after, j.created_at
              FROM ingest_jobs j
              WHERE j.status = 'queued'
                AND j.domain = 'local'
                AND j.run_after <= now()
              ORDER BY j.priority ASC, j.run_after ASC, j.created_at ASC
              LIMIT 1
              FOR UPDATE OF j SKIP LOCKED
            ),
            candidate_external AS (
              SELECT j.id, j.priority, j.run_after, j.created_at
              FROM ingest_jobs j
              JOIN domain_throttle dt ON dt.domain = j.domain
              WHERE j.status = 'queued'
                AND j.domain <> 'local'
                AND j.run_after <= now()
                AND dt.next_allowed_at <= now()
                AND NOT EXISTS (
                  SELECT 1 FROM ingest_jobs r
                  WHERE r.domain = j.domain
                    AND r.status = 'running'
                )
                AND NOT EXISTS (
                  SELECT 1 FROM candidate_local cl
                  WHERE (cl.priority, cl.run_after, cl.created_at)
                     <= (j.priority, j.run_after, j.created_at)
                )
              ORDER BY j.priority ASC, j.run_after ASC, j.created_at ASC
              LIMIT 1
              FOR UPDATE OF j, dt SKIP LOCKED
            ),
            picked AS (
              SELECT id
              FROM (
                SELECT * FROM candidate_local
                UNION ALL
                SELECT * FROM candidate_external
              ) candidates
              ORDER BY priority ASC, run_after ASC, created_at ASC
              LIMIT 1
            )
            UPDATE ingest_jobs j
            SET status = 'running',
                locked_at = now(),
                locked_by = %(worker_id)s,
                attempts = j.attempts + 1,
                updated_at = now()
            FROM picked
            WHERE j.id = picked.id
            RETURNING j.*
            """,
            {"worker_id": worker_id},
        )
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def complete_job(
    conn: AsyncConnection[dict[str, Any]],
    job_id: UUID,
    *,
    item_id: UUID | None = None,
    update_domain_throttle: bool = True,
    jitter_seconds: float = 1.0,
) -> dict[str, Any] | None:
    """Mark a job completed and update per-domain politeness cooldown for external domains."""
    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE ingest_jobs
                SET status = 'completed',
                    item_id = COALESCE(%(item_id)s::uuid, item_id),
                    locked_at = NULL,
                    locked_by = NULL,
                    error_code = NULL,
                    last_error = NULL,
                    completed_at = now(),
                    updated_at = now()
                WHERE id = %(job_id)s::uuid
                RETURNING *
                """,
                {"job_id": job_id, "item_id": item_id},
            )
            row = await cur.fetchone()
            if row is None:
                return None

            if update_domain_throttle and row["domain"] != "local":
                await cur.execute(
                    """
                    INSERT INTO domain_throttle (domain, consecutive_rate_limits, next_allowed_at)
                    VALUES (
                      %(domain)s,
                      0,
                      now() + make_interval(secs => 3.0 + (random() * %(jitter)s::double precision))
                    )
                    ON CONFLICT (domain) DO UPDATE
                    SET consecutive_rate_limits = 0,
                        next_allowed_at = now() + make_interval(
                          secs => domain_throttle.min_interval_seconds
                                  + (random() * %(jitter)s::double precision)
                        )
                    """,
                    {
                        "domain": row["domain"],
                        "jitter": max(0.0, float(jitter_seconds)),
                    },
                )
    return dict(row)


async def fail_job(
    conn: AsyncConnection[dict[str, Any]],
    job_id: UUID,
    *,
    error_code: str,
    error_message: str,
    permanent: bool = False,
    base_backoff_seconds: int = 15,
    max_backoff_seconds: int = 3600,
) -> dict[str, Any] | None:
    """Re-queue a failed job with exponential backoff, or move to ``dead_letter``."""
    truncated_err = (error_message or "")[:_MAX_ERROR_LEN]
    truncated_code = (error_code or "ERROR")[:128]

    async with conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE ingest_jobs
            SET status = CASE
                  WHEN %(permanent)s::boolean OR attempts >= max_attempts THEN 'dead_letter'
                  ELSE 'queued'
                END,
                run_after = CASE
                  WHEN %(permanent)s::boolean OR attempts >= max_attempts THEN run_after
                  ELSE now() + make_interval(
                    secs => LEAST(
                      %(max_backoff)s::int,
                      (%(base_backoff)s::int * power(2, LEAST(attempts, 10)))::int
                    )
                  )
                END,
                locked_at = NULL,
                locked_by = NULL,
                error_code = %(error_code)s,
                last_error = %(last_error)s,
                updated_at = now()
            WHERE id = %(job_id)s::uuid
            RETURNING *
            """,
            {
                "job_id": job_id,
                "permanent": bool(permanent),
                "base_backoff": int(base_backoff_seconds),
                "max_backoff": int(max_backoff_seconds),
                "error_code": truncated_code,
                "last_error": truncated_err,
            },
        )
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def rate_limit_job(
    conn: AsyncConnection[dict[str, Any]],
    job_id: UUID,
    *,
    retry_after_seconds: int | None = None,
    error_message: str = "Rate limited by upstream domain",
) -> dict[str, Any] | None:
    """Apply per-domain exponential rate-limit cooldown and re-queue without burning attempts."""
    truncated_err = (error_message or "Rate limited by upstream domain")[:_MAX_ERROR_LEN]

    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT domain FROM ingest_jobs WHERE id = %(job_id)s::uuid",
                {"job_id": job_id},
            )
            job_row = await cur.fetchone()
            if job_row is None:
                return None

            domain = job_row["domain"]
            await cur.execute(
                """
                INSERT INTO domain_throttle (domain, consecutive_rate_limits, next_allowed_at)
                VALUES (
                  %(domain)s,
                  1,
                  now() + make_interval(secs => COALESCE(%(retry_after)s::int, 120))
                )
                ON CONFLICT (domain) DO UPDATE
                SET consecutive_rate_limits = domain_throttle.consecutive_rate_limits + 1,
                    next_allowed_at = now() + make_interval(
                      secs => COALESCE(
                        %(retry_after)s::int,
                        LEAST(
                          1800,
                          (60 * power(2, LEAST(domain_throttle.consecutive_rate_limits + 1, 6)))::int
                        )
                      )
                    )
                RETURNING next_allowed_at
                """,
                {
                    "domain": domain,
                    "retry_after": retry_after_seconds,
                },
            )
            throttle_row = await cur.fetchone()
            next_allowed_at = throttle_row["next_allowed_at"]  # type: ignore[index]

            await cur.execute(
                """
                UPDATE ingest_jobs
                SET status = 'queued',
                    attempts = GREATEST(attempts - 1, 0),
                    run_after = %(next_allowed_at)s,
                    locked_at = NULL,
                    locked_by = NULL,
                    error_code = 'RATE_LIMITED',
                    last_error = %(last_error)s,
                    updated_at = now()
                WHERE id = %(job_id)s::uuid
                RETURNING *
                """,
                {
                    "job_id": job_id,
                    "next_allowed_at": next_allowed_at,
                    "last_error": truncated_err,
                },
            )
            updated = await cur.fetchone()
    return dict(updated) if updated is not None else None


async def reap_stale_locks(
    conn: AsyncConnection[dict[str, Any]],
    *,
    stale_minutes: int = 10,
) -> list[dict[str, Any]]:
    """Recover jobs stuck in ``running`` beyond ``stale_minutes`` (re-queue or dead-letter)."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE ingest_jobs
            SET status = CASE
                  WHEN attempts >= max_attempts THEN 'dead_letter'
                  ELSE 'queued'
                END,
                run_after = now(),
                locked_at = NULL,
                locked_by = NULL,
                error_code = CASE
                  WHEN attempts >= max_attempts THEN 'STALE_LOCK_MAX_ATTEMPTS'
                  ELSE 'STALE_LOCK_REAPED'
                END,
                last_error = COALESCE(last_error, 'Reaped stale worker lock'),
                updated_at = now()
            WHERE status = 'running'
              AND locked_at < now() - make_interval(mins => %(stale_minutes)s::int)
            RETURNING *
            """,
            {"stale_minutes": int(stale_minutes)},
        )
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def retry_job(
    conn: AsyncConnection[dict[str, Any]],
    job_id: UUID,
) -> dict[str, Any] | None:
    """Manually re-queue a failed, dead_letter, or cancelled job with reset attempts."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE ingest_jobs
            SET status = 'queued',
                attempts = 0,
                run_after = now(),
                locked_at = NULL,
                locked_by = NULL,
                error_code = NULL,
                last_error = NULL,
                updated_at = now()
            WHERE id = %(job_id)s::uuid
              AND status IN ('failed', 'dead_letter', 'cancelled')
            RETURNING *
            """,
            {"job_id": job_id},
        )
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def cancel_job(
    conn: AsyncConnection[dict[str, Any]],
    job_id: UUID,
) -> dict[str, Any] | None:
    """Cancel a queued or failed job."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE ingest_jobs
            SET status = 'cancelled',
                locked_at = NULL,
                locked_by = NULL,
                updated_at = now()
            WHERE id = %(job_id)s::uuid
              AND status IN ('queued', 'failed')
            RETURNING *
            """,
            {"job_id": job_id},
        )
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def get_job(
    conn: AsyncConnection[dict[str, Any]],
    job_id: UUID,
) -> dict[str, Any] | None:
    """Fetch a single ingest job by UUID."""
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT * FROM ingest_jobs WHERE id = %(job_id)s::uuid",
            {"job_id": job_id},
        )
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def list_jobs(
    conn: AsyncConnection[dict[str, Any]],
    *,
    status: str | None = None,
    source_channel: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """List ingest jobs ordered newest-first with optional status and channel filters."""
    if status is not None and status not in ALLOWED_JOB_STATUSES:
        raise ValueError(f"Invalid job status: {status!r}")
    if source_channel is not None and source_channel not in ALLOWED_SOURCE_CHANNELS:
        raise ValueError(f"Invalid source_channel: {source_channel!r}")

    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT *
            FROM ingest_jobs
            WHERE (%(status)s::text IS NULL OR status = %(status)s::text)
              AND (%(source_channel)s::text IS NULL OR source_channel = %(source_channel)s::text)
            ORDER BY created_at DESC, seq DESC
            LIMIT %(limit)s OFFSET %(offset)s
            """,
            {
                "status": status,
                "source_channel": source_channel,
                "limit": limit,
                "offset": offset,
            },
        )
        return [dict(r) for r in await cur.fetchall()]


async def count_jobs_by_status(
    conn: AsyncConnection[dict[str, Any]],
) -> dict[str, int]:
    """Return job counts for all 6 canonical ingest_jobs statuses."""
    counts: dict[str, int] = {
        "queued": 0,
        "running": 0,
        "completed": 0,
        "failed": 0,
        "dead_letter": 0,
        "cancelled": 0,
    }
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT status, COUNT(*)::int AS cnt
            FROM ingest_jobs
            GROUP BY status
            """
        )
        for row in await cur.fetchall():
            st = row["status"]
            if st in counts:
                counts[st] = int(row["cnt"])
    return counts


async def wait_for_job_notification(
    conn: AsyncConnection[Any],
    *,
    timeout: float = 5.0,
) -> str | None:
    """Wait for the next PostgreSQL NOTIFY payload on an already-LISTENing connection."""
    async for notify in conn.notifies(timeout=timeout, stop_after=1):
        return notify.payload
    return None


async def listen_for_jobs(
    dsn: str,
    *,
    channel: str = DEFAULT_NOTIFY_CHANNEL,
    timeout: float = 5.0,
    stop_event: asyncio.Event | None = None,
) -> AsyncIterator[str | None]:
    """Yield notification payloads (or ``None`` on poll timeout) from a dedicated LISTEN conn."""
    if not _CHANNEL_RE.fullmatch(channel):
        raise ValueError(f"Invalid LISTEN channel identifier: {channel!r}")

    conn = await open_listen_connection(dsn)
    try:
        await conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(channel)))
        while stop_event is None or not stop_event.is_set():
            payload = await wait_for_job_notification(conn, timeout=timeout)
            if stop_event is not None and stop_event.is_set():
                break
            yield payload
    finally:
        await conn.close()
