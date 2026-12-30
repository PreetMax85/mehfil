"""Integration tests for worker job handlers against real PostgreSQL 17."""

from __future__ import annotations

from pathlib import Path

from mehfil.ai import MockAIProvider
from mehfil.ai.fixtures import _make_seeded_png
from mehfil.config import Settings
from mehfil.db.queue import PRIORITY_LIVE_SHARE, claim_next_job, enqueue_job, get_job
from mehfil.db.repositories import get_item_by_id
from mehfil.storage import LocalDiskBlobStorage
from mehfil.worker.handlers import process_job


async def test_worker_processes_url_watch_and_permanent_failure(
    db_pool, tmp_path: Path
) -> None:
    storage = LocalDiskBlobStorage(tmp_path / "media")
    ai = MockAIProvider()
    settings = Settings(
        ai_provider="mock",
        downloader_mode="mock",
        storage_backend="local",
        local_storage_dir=str(tmp_path / "media"),
        watch_inbox_dir=str(tmp_path / "inbox"),
    )

    # 1. URL ingest
    async with db_pool.connection() as conn:
        job_url, _ = await enqueue_job(
            conn,
            job_type="url_ingest",
            source_channel="share_target",
            priority=PRIORITY_LIVE_SHARE,
            source_url="https://www.instagram.com/reel/WorkerTest01/",
            domain="instagram.com",
            dedup_key="url:https://www.instagram.com/reel/WorkerTest01",
            payload={
                "url": "https://www.instagram.com/reel/WorkerTest01",
                "title": "Worker Mock Reel",
            },
        )
        claimed = await claim_next_job(conn, "test-worker")
    assert claimed is not None and claimed["id"] == job_url["id"]

    item_id = await process_job(db_pool, claimed, storage, ai, settings)
    assert item_id is not None

    async with db_pool.connection() as conn:
        done_job = await get_job(conn, job_url["id"])
        item = await get_item_by_id(conn, item_id, include_detail=True)
    assert done_job is not None and done_job["status"] == "completed"
    assert item is not None and item["ai_status"] == "enriched"
    assert len(item["media"]) >= 1

    # 2. Watch file ingest
    inbox_dir = tmp_path / "inbox"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    watch_file = inbox_dir / "drop.png"
    watch_file.write_bytes(_make_seeded_png(7, size=64))
    async with db_pool.connection() as conn:
        job_wf, _ = await enqueue_job(
            conn,
            job_type="watch_file",
            source_channel="watch_inbox",
            domain="local",
            dedup_key="sha256:testwf1",
            payload={"file_path": str(watch_file), "filename": "drop.png", "mime_type": "image/png"},
        )
        claimed_wf = await claim_next_job(conn, "test-worker")
    assert claimed_wf is not None
    wf_item_id = await process_job(db_pool, claimed_wf, storage, ai, settings)
    assert wf_item_id is not None

    # 3. Permanent failure goes straight to dead_letter
    async with db_pool.connection() as conn:
        job_bad, _ = await enqueue_job(
            conn,
            job_type="watch_file",
            source_channel="watch_inbox",
            domain="local",
            payload={"file_path": str(tmp_path / "nonexistent.png"), "filename": "nonexistent.png"},
        )
        claimed_bad = await claim_next_job(conn, "test-worker")
    assert claimed_bad is not None
    assert await process_job(db_pool, claimed_bad, storage, ai, settings) is None
    async with db_pool.connection() as conn:
        dead = await get_job(conn, job_bad["id"])
    assert dead is not None and dead["status"] == "dead_letter"
