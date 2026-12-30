"""Integration tests for zero-Redis PostgreSQL SKIP LOCKED queue, domain serialization, backoff, dead-letter, stale-lock reaper, and LISTEN/NOTIFY."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import time
from typing import Any

from psycopg import AsyncConnection, sql
from psycopg_pool import AsyncConnectionPool

from mehfil.db.pool import open_listen_connection
from mehfil.db.queue import (
    DEFAULT_NOTIFY_CHANNEL,
    PRIORITY_EXPORT_BACKLOG,
    PRIORITY_LIVE_SHARE,
    PRIORITY_WATCH_INBOX,
    cancel_job,
    claim_next_job,
    complete_job,
    count_jobs_by_status,
    enqueue_job,
    fail_job,
    get_job,
    list_jobs,
    rate_limit_job,
    reap_stale_locks,
    retry_job,
    wait_for_job_notification,
)


async def test_enqueue_priority_order_and_dedup_key(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    low, d1 = await enqueue_job(
        db_conn,
        job_type="file_ingest",
        source_channel="instagram_export",
        priority=PRIORITY_EXPORT_BACKLOG,
        domain="local",
        dedup_key="job-low",
    )
    mid, d2 = await enqueue_job(
        db_conn,
        job_type="watch_file",
        source_channel="watch_inbox",
        priority=PRIORITY_WATCH_INBOX,
        domain="local",
        dedup_key="job-mid",
    )
    high, d3 = await enqueue_job(
        db_conn,
        job_type="file_ingest",
        source_channel="share_target",
        priority=PRIORITY_LIVE_SHARE,
        domain="local",
        dedup_key="job-high",
    )
    assert (d1, d2, d3) == (False, False, False)

    # Duplicate dedup_key while active returns existing row
    dup, is_dup = await enqueue_job(
        db_conn,
        job_type="file_ingest",
        source_channel="share_target",
        priority=PRIORITY_LIVE_SHARE,
        domain="local",
        dedup_key="job-high",
    )
    assert is_dup is True
    assert dup["id"] == high["id"]

    # Priority ordering: 10 -> 50 -> 100
    c1 = await claim_next_job(db_conn, "worker-1")
    c2 = await claim_next_job(db_conn, "worker-1")
    c3 = await claim_next_job(db_conn, "worker-1")
    assert c1 is not None and c1["id"] == high["id"]
    assert c2 is not None and c2["id"] == mid["id"]
    assert c3 is not None and c3["id"] == low["id"]

    # Cancelling a queued job frees its dedup_key for re-enqueue
    cancellable, _ = await enqueue_job(
        db_conn,
        job_type="file_ingest",
        source_channel="direct_upload",
        domain="local",
        dedup_key="reusable-key",
    )
    cancelled = await cancel_job(db_conn, cancellable["id"])
    assert cancelled is not None and cancelled["status"] == "cancelled"

    reenqueued, is_dup2 = await enqueue_job(
        db_conn,
        job_type="file_ingest",
        source_channel="direct_upload",
        domain="local",
        dedup_key="reusable-key",
    )
    assert is_dup2 is False
    assert reenqueued["id"] != cancellable["id"]


async def test_concurrent_skip_locked_workers_zero_double_claims(
    db_pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
    clean_db: None,
) -> None:
    # Seed 12 'local' jobs committed to DB
    expected_ids = set()
    async with db_pool.connection() as conn:
        for i in range(12):
            job, _ = await enqueue_job(
                conn,
                job_type="watch_file",
                source_channel="watch_inbox",
                domain="local",
                payload={"idx": i},
            )
            expected_ids.add(job["id"])
        await conn.commit()

    barrier = asyncio.Barrier(6)

    async def _worker_loop(worker_num: int) -> list[Any]:
        claimed_ids: list[Any] = []
        async with db_pool.connection() as conn:
            await barrier.wait()
            while True:
                job = await claim_next_job(conn, f"worker-{worker_num}")
                await conn.commit()
                if job is None:
                    break
                claimed_ids.append(job["id"])
        return claimed_ids

    per_worker = await asyncio.gather(*(_worker_loop(i) for i in range(6)))
    all_claimed = [jid for batch in per_worker for jid in batch]

    assert len(all_claimed) == 12
    assert len(set(all_claimed)) == 12  # zero double claims
    assert set(all_claimed) == expected_ids


async def test_concurrent_external_domain_serialization(
    db_pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
    clean_db: None,
) -> None:
    """Two concurrent workers claiming 2 instagram.com + 1 reddit.com jobs must serialize
    instagram.com cleanly (at most 1 running per external domain, zero unique errors)."""
    async with db_pool.connection() as conn:
        ig1, _ = await enqueue_job(
            conn,
            job_type="url_ingest",
            source_channel="instagram_export",
            domain="instagram.com",
            priority=10,
            source_url="https://www.instagram.com/reel/A1/",
        )
        ig2, _ = await enqueue_job(
            conn,
            job_type="url_ingest",
            source_channel="instagram_export",
            domain="instagram.com",
            priority=10,
            source_url="https://www.instagram.com/reel/A2/",
        )
        rd1, _ = await enqueue_job(
            conn,
            job_type="url_ingest",
            source_channel="reddit_export",
            domain="reddit.com",
            priority=20,
            source_url="https://www.reddit.com/r/memes/comments/xyz/",
        )
        await conn.commit()

    barrier = asyncio.Barrier(2)

    async def _claim_once(worker_id: str) -> dict[str, Any] | None:
        async with db_pool.connection() as conn:
            await barrier.wait()
            job = await claim_next_job(conn, worker_id)
            await conn.commit()
            return job

    claimed = [j for j in await asyncio.gather(_claim_once("w1"), _claim_once("w2")) if j is not None]
    assert len(claimed) == 2

    domains_claimed = [j["domain"] for j in claimed]
    assert domains_claimed.count("instagram.com") == 1
    assert domains_claimed.count("reddit.com") == 1
    assert rd1["id"] in {j["id"] for j in claimed}

    # The second instagram.com job MUST remain queued and unclaimable while #1 runs
    async with db_pool.connection() as conn:
        third = await claim_next_job(conn, "w3")
        await conn.commit()
        assert third is None

        ig_ids = {ig1["id"], ig2["id"]}
        running_ig = next(j["id"] for j in claimed if j["domain"] == "instagram.com")
        queued_ig = next(jid for jid in ig_ids if jid != running_ig)
        q_row = await get_job(conn, queued_ig)
        assert q_row is not None and q_row["status"] == "queued"

        # Complete the running instagram job -> sets cooldown on domain_throttle
        done = await complete_job(conn, running_ig, update_domain_throttle=True, jitter_seconds=0.0)
        await conn.commit()
        assert done is not None and done["status"] == "completed"


async def test_exponential_backoff_rate_limit_and_dead_letter(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    # 1. Transient exponential backoff -> dead_letter after max_attempts
    job, _ = await enqueue_job(
        db_conn,
        job_type="url_ingest",
        source_channel="manual_url",
        domain="local",
        max_attempts=2,
    )
    c1 = await claim_next_job(db_conn, "w1")
    assert c1 is not None and c1["attempts"] == 1

    f1 = await fail_job(
        db_conn,
        job["id"],
        error_code="NETWORK_TIMEOUT",
        error_message="Timed out",
        base_backoff_seconds=15,
    )
    assert f1 is not None
    assert f1["status"] == "queued"
    assert f1["run_after"] > datetime.now(timezone.utc)
    transient_delay = (f1["run_after"] - datetime.now(timezone.utc)).total_seconds()
    assert 20 <= transient_delay <= 35  # 15 * 2^1 = 30s

    # Fast-forward run_after so attempt 2 can be claimed
    await db_conn.execute(
        "UPDATE ingest_jobs SET run_after = now() - interval '1 second' WHERE id = %s",
        (job["id"],),
    )
    c2 = await claim_next_job(db_conn, "w1")
    assert c2 is not None and c2["attempts"] == 2

    f2 = await fail_job(
        db_conn,
        job["id"],
        error_code="NETWORK_TIMEOUT",
        error_message="Still timed out",
    )
    assert f2 is not None and f2["status"] == "dead_letter"

    # Manual retry_job resets status='queued' & attempts=0
    retried = await retry_job(db_conn, job["id"])
    assert retried is not None
    assert retried["status"] == "queued"
    assert retried["attempts"] == 0
    assert retried["error_code"] is None

    # Permanent failure immediately moves to dead_letter
    c3 = await claim_next_job(db_conn, "w1")
    assert c3 is not None
    perm = await fail_job(
        db_conn,
        job["id"],
        error_code="UNSUPPORTED_URL",
        error_message="404 gone",
        permanent=True,
    )
    assert perm is not None and perm["status"] == "dead_letter"

    # 2. Rate-limit backoff: strictly longer than attempt-1 transient backoff & preserves attempts
    ig_job1, _ = await enqueue_job(
        db_conn,
        job_type="url_ingest",
        source_channel="instagram_export",
        domain="instagram.com",
        max_attempts=3,
    )
    ig_job2, _ = await enqueue_job(
        db_conn,
        job_type="url_ingest",
        source_channel="instagram_export",
        domain="instagram.com",
        max_attempts=3,
    )
    claimed_ig = await claim_next_job(db_conn, "w1")
    assert claimed_ig is not None and claimed_ig["id"] == ig_job1["id"]
    assert claimed_ig["attempts"] == 1

    rl = await rate_limit_job(db_conn, ig_job1["id"], error_message="HTTP 429 Too Many Requests")
    assert rl is not None
    assert rl["status"] == "queued"
    assert rl["attempts"] == 0  # transient rate limit did not burn max_attempts
    assert rl["error_code"] == "RATE_LIMITED"
    rl_delay = (rl["run_after"] - datetime.now(timezone.utc)).total_seconds()
    assert rl_delay > transient_delay  # 120s > 30s

    # Domain cooldown blocks ig_job2 as well
    blocked = await claim_next_job(db_conn, "w2")
    assert blocked is None

    counts = await count_jobs_by_status(db_conn)
    assert counts["dead_letter"] == 1
    assert counts["queued"] == 2
    assert len(await list_jobs(db_conn, status="queued")) == 2


async def test_stale_lock_reaper(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    requeue_job, _ = await enqueue_job(
        db_conn,
        job_type="file_ingest",
        source_channel="direct_upload",
        domain="local",
        max_attempts=3,
    )
    dead_job, _ = await enqueue_job(
        db_conn,
        job_type="file_ingest",
        source_channel="direct_upload",
        domain="local",
        max_attempts=1,
    )

    c1 = await claim_next_job(db_conn, "crashed-worker")
    c2 = await claim_next_job(db_conn, "crashed-worker")
    assert c1 is not None and c2 is not None

    # Simulate worker crash 20 minutes ago
    await db_conn.execute(
        "UPDATE ingest_jobs SET locked_at = now() - interval '20 minutes' WHERE id = ANY(%s::uuid[])",
        ([requeue_job["id"], dead_job["id"]],),
    )

    reaped = await reap_stale_locks(db_conn, stale_minutes=10)
    by_id = {r["id"]: r for r in reaped}

    assert set(by_id) == {requeue_job["id"], dead_job["id"]}
    assert by_id[requeue_job["id"]]["status"] == "queued"
    assert by_id[requeue_job["id"]]["locked_by"] is None
    assert by_id[dead_job["id"]]["status"] == "dead_letter"
    assert by_id[dead_job["id"]]["error_code"] == "STALE_LOCK_MAX_ATTEMPTS"


async def test_listen_notify_wakeup_latency(
    db_pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
    clean_db: None,
    test_dsn: str,
) -> None:
    listen_conn = await open_listen_connection(test_dsn)
    try:
        await listen_conn.execute(
            sql.SQL("LISTEN {}").format(sql.Identifier(DEFAULT_NOTIFY_CHANNEL))
        )

        async def _enqueue_after_short_delay() -> tuple[dict[str, Any], float]:
            await asyncio.sleep(0.05)
            async with db_pool.connection() as conn:
                t_send = time.perf_counter()
                job, _ = await enqueue_job(
                    conn,
                    job_type="text_ingest",
                    source_channel="share_target",
                    domain="local",
                    payload={"text": "Wah Taj"},
                )
                await conn.commit()
                return job, t_send

        wait_task = asyncio.create_task(
            wait_for_job_notification(listen_conn, timeout=5.0)
        )
        enqueue_task = asyncio.create_task(_enqueue_after_short_delay())

        payload = await wait_task
        t_recv = time.perf_counter()
        job, t_send = await enqueue_task

        latency_ms = (t_recv - t_send) * 1000.0
        assert payload == str(job["id"])
        assert latency_ms < 500.0, f"LISTEN/NOTIFY wakeup took {latency_ms:.1f}ms (>= 500ms)"
    finally:
        await listen_conn.close()
