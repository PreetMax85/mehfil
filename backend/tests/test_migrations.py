"""Integration tests for Mehfil pure SQL migrations, extensions, schema tables, indexes, and constraints."""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any

import psycopg
from psycopg import AsyncConnection
import pytest

from mehfil.db.migrate import (
    DEFAULT_MIGRATIONS_DIR,
    MigrationChecksumError,
    apply_migrations,
    get_applied_migrations,
)
from mehfil.db.repositories import check_db_health


async def test_migrations_applied_and_recorded(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    rows = await get_applied_migrations(db_conn)
    versions = [r["version"] for r in rows]
    assert versions == [
        "001_extensions.sql",
        "002_functions.sql",
        "003_core_tables.sql",
        "004_search_indexes_and_triggers.sql",
        "005_ingest_queue.sql",
        "006_normalized_hinglish_stored.sql",
        "007_queue_seq_and_drop_redundant_trgm.sql",
        "008_trending_drops.sql",
    ]
    for r in rows:
        assert len(r["checksum"]) == 64
        assert r["applied_at"] is not None


async def test_migrations_idempotent(test_dsn: str) -> None:
    summary = await apply_migrations(test_dsn)
    assert summary.applied == []
    assert len(summary.skipped) == 8
    assert summary.total_in_dir == 8


async def test_migration_checksum_drift_raises(test_dsn: str, tmp_path: Path) -> None:
    tampered_dir = tmp_path / "migrations_tampered"
    shutil.copytree(DEFAULT_MIGRATIONS_DIR, tampered_dir)
    target = tampered_dir / "001_extensions.sql"
    target.write_text(target.read_text(encoding="utf-8") + "\n-- tampered\n", encoding="utf-8")

    with pytest.raises(MigrationChecksumError) as exc_info:
        await apply_migrations(test_dsn, migrations_dir=tampered_dir)

    assert exc_info.value.version == "001_extensions.sql"
    assert exc_info.value.expected_checksum != exc_info.value.actual_checksum


async def test_extensions_and_health(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    health = await check_db_health(db_conn)
    assert health["db_ok"] is True
    assert health["pgvector_version"] is not None
    assert len(str(health["pgvector_version"])) >= 3
    assert health["pg_trgm_ok"] is True


async def test_all_tables_and_indexes_exist(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    async with db_conn.cursor() as cur:
        await cur.execute(
            """
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'public'
            """
        )
        tables = {r["tablename"] for r in await cur.fetchall()}

        await cur.execute(
            """
            SELECT indexname
            FROM pg_indexes
            WHERE schemaname = 'public'
            """
        )
        indexes = {r["indexname"] for r in await cur.fetchall()}

    expected_tables = {
        "items",
        "item_media",
        "item_transcripts",
        "tags",
        "item_tags",
        "collections",
        "collection_items",
        "ingest_jobs",
        "trending_drops",
        "domain_throttle",
        "schema_migrations",
    }
    assert expected_tables.issubset(tables)

    expected_indexes = {
        "idx_items_search_tsv",
        "idx_items_platform_metadata",
        "idx_items_normalized_hinglish_trgm",
        "idx_items_embedding_hnsw",
        "idx_items_content_sha256",
        "idx_items_canonical_url",
        "idx_items_primary_phash_nonnull",
        "idx_ingest_jobs_claim",
        "idx_ingest_jobs_active_dedup",
        "idx_ingest_jobs_one_running_external_domain",
        "idx_ingest_jobs_created_seq",
        "idx_trending_drops_status_score",
    }
    assert expected_indexes.issubset(indexes)
    assert "idx_items_hinglish_trgm" not in indexes


async def test_schema_check_constraints(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    # 1. Invalid media_category
    with pytest.raises(psycopg.errors.CheckViolation):
        async with db_conn.transaction():
            await db_conn.execute(
                """
                INSERT INTO items (title, media_category, source_channel)
                VALUES ('bad', 'not_a_category', 'seed')
                """
            )

    # 2. Invalid source_channel
    with pytest.raises(psycopg.errors.CheckViolation):
        async with db_conn.transaction():
            await db_conn.execute(
                """
                INSERT INTO items (title, media_category, source_channel)
                VALUES ('bad', 'meme', 'carrier_pigeon')
                """
            )

    # 3. Non-object JSONB platform_metadata (JSON array)
    with pytest.raises(psycopg.errors.CheckViolation):
        async with db_conn.transaction():
            await db_conn.execute(
                """
                INSERT INTO items (title, media_category, source_channel, platform_metadata)
                VALUES ('bad', 'meme', 'seed', '["not", "an", "object"]'::jsonb)
                """
            )

    # 4. Negative file_size_bytes on item_media
    async with db_conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO items (title, media_category, source_channel)
            VALUES ('valid parent', 'meme', 'seed')
            RETURNING id
            """
        )
        parent_id = (await cur.fetchone())["id"]  # type: ignore[index]

    with pytest.raises(psycopg.errors.CheckViolation):
        async with db_conn.transaction():
            await db_conn.execute(
                """
                INSERT INTO item_media (
                  item_id, role, storage_backend, storage_key, mime_type,
                  file_size_bytes, sha256_hash
                )
                VALUES (%s, 'original', 'local', 'k.png', 'image/png', -10, %s)
                """,
                (parent_id, "a" * 64),
            )

    # 5. Invalid ingest_jobs.status
    with pytest.raises(psycopg.errors.CheckViolation):
        async with db_conn.transaction():
            await db_conn.execute(
                """
                INSERT INTO ingest_jobs (job_type, source_channel, status)
                VALUES ('url_ingest', 'share_target', 'exploded')
                """
            )
