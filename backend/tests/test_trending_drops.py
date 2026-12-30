"""Integration tests for Weekly Trending Drop staging inbox (refresh, dedup, keep, dismiss)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from mehfil.api.app import create_app
from mehfil.config import Settings
from mehfil.db.repositories import create_item
from mehfil.ingestion.trending import MOCK_TRENDING_DROPS


def _make_settings(test_dsn: str) -> Settings:
    return Settings(
        database_url=test_dsn,
        ai_provider="mock",
        downloader_mode="mock",
        storage_backend="local",
        trending_enabled=True,
    )


async def test_trending_refresh_dedup_keep_and_dismiss(
    db_pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
    clean_db: None,
    test_dsn: str,
) -> None:
    # Seed one vault item matching the first mock drop to verify Vault-URL dedup
    existing_url = MOCK_TRENDING_DROPS[0]["canonical_url"]
    async with db_pool.connection() as conn:
        await create_item(
            conn,
            title="Already Saved Meme",
            media_category="meme",
            source_channel="manual_url",
            source_url=existing_url,
            canonical_url=existing_url,
        )
        await conn.commit()

    app = create_app(settings_override=_make_settings(test_dsn))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Refresh populates unseen mock drops and skips existing Vault URL
            r1 = await client.post("/api/v1/trending/refresh")
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["fetched"] == len(MOCK_TRENDING_DROPS)
            assert d1["added"] == len(MOCK_TRENDING_DROPS) - 1
            assert d1["skipped"] == 1
            assert d1["pending_count"] == len(MOCK_TRENDING_DROPS) - 1

            # 2. Second refresh is idempotent
            r2 = await client.post("/api/v1/trending/refresh")
            assert r2.status_code == 200
            d2 = r2.json()
            assert d2["added"] == 0
            assert d2["skipped"] == len(MOCK_TRENDING_DROPS)

            # 3. List pending drops
            listed = await client.get("/api/v1/trending?status=pending&limit=20")
            assert listed.status_code == 200
            body = listed.json()
            assert body["pending_count"] == len(MOCK_TRENDING_DROPS) - 1
            assert body["last_refreshed_at"] is not None
            drops = body["drops"]
            assert all(d["canonical_url"] != existing_url for d in drops)

            # 4. Keep first drop -> marks kept and enqueues url_ingest job
            keep_id = drops[0]["id"]
            rk = await client.post(f"/api/v1/trending/{keep_id}/keep")
            assert rk.status_code == 200
            kd = rk.json()
            assert kd["drop_id"] == keep_id
            assert kd["status"] == "kept"
            assert kd["job_id"] is not None

            # Verify job exists in ingest_jobs
            async with db_pool.connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT job_type, source_channel, source_url, status FROM ingest_jobs WHERE id = %s",
                        (kd["job_id"],),
                    )
                    job = await cur.fetchone()
            assert job is not None
            assert job["job_type"] == "url_ingest"
            assert job["source_channel"] == "manual_url"
            assert job["source_url"] == drops[0]["canonical_url"]
            assert job["status"] == "queued"

            # Re-keeping is idempotent
            rk2 = await client.post(f"/api/v1/trending/{keep_id}/keep")
            assert rk2.status_code == 200
            assert rk2.json()["job_id"] == kd["job_id"]

            # 5. Dismiss second drop -> leaves pending inbox
            dismiss_id = drops[1]["id"]
            rd = await client.post(f"/api/v1/trending/{dismiss_id}/dismiss")
            assert rd.status_code == 200
            assert rd.json() == {"drop_id": dismiss_id, "status": "dismissed"}

            pending_after = (await client.get("/api/v1/trending?status=pending")).json()
            assert pending_after["pending_count"] == len(MOCK_TRENDING_DROPS) - 3
            remaining_ids = {d["id"] for d in pending_after["drops"]}
            assert keep_id not in remaining_ids
            assert dismiss_id not in remaining_ids

            # 6. Unknown drop ID -> 404
            missing_id = str(uuid4())
            assert (await client.post(f"/api/v1/trending/{missing_id}/keep")).status_code == 404
            assert (await client.post(f"/api/v1/trending/{missing_id}/dismiss")).status_code == 404
