"""Shared pytest fixtures for real PostgreSQL 17 integration tests (mehfil_test)."""

from __future__ import annotations

from collections.abc import AsyncIterator
import math
import os
from typing import Any

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
import pytest
import pytest_asyncio

from mehfil.config import get_settings
from mehfil.db.pool import open_pool_with_migrations

TEST_DSN: str = os.environ.get("TEST_DATABASE_URL", get_settings().test_database_url)


def make_unit_vector(weights: dict[int, float], dims: int = 768) -> list[float]:
    """Build a deterministic L2-normalized vector for exact cosine similarity tests."""
    vec = [0.0] * dims
    for idx, val in weights.items():
        if not (0 <= idx < dims):
            raise ValueError(f"Vector index {idx} out of bounds for dims={dims}")
        vec[idx] = float(val)
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        raise ValueError("Cannot L2-normalize a zero vector")
    return [x / norm for x in vec]


@pytest_asyncio.fixture(scope="session")
async def db_pool() -> AsyncIterator[AsyncConnectionPool[AsyncConnection[dict[str, Any]]]]:
    """Session-scoped psycopg3 AsyncConnectionPool opened after applying SQL migrations."""
    pool, _summary = await open_pool_with_migrations(
        TEST_DSN,
        min_size=2,
        max_size=12,
        timeout=30.0,
    )
    try:
        yield pool
    finally:
        await pool.close()


@pytest_asyncio.fixture(scope="function")
async def clean_db(
    db_pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
) -> AsyncIterator[None]:
    """Truncate vault tables and reset domain_throttle before each test."""
    async with db_pool.connection() as conn:
        await conn.execute(
            """
            TRUNCATE TABLE
              collection_items,
              collections,
              item_tags,
              tags,
              item_transcripts,
              item_media,
              trending_drops,
              ingest_jobs,
              items
            RESTART IDENTITY CASCADE
            """
        )
        await conn.execute(
            """
            DELETE FROM domain_throttle
            WHERE domain NOT IN ('instagram.com', 'reddit.com', 'youtube.com', 'local')
            """
        )
        await conn.execute(
            """
            UPDATE domain_throttle
            SET next_allowed_at = now() - interval '1 second',
                consecutive_rate_limits = 0
            """
        )
        await conn.commit()
    yield


@pytest_asyncio.fixture(scope="function")
async def db_conn(
    db_pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
    clean_db: None,
) -> AsyncIterator[AsyncConnection[dict[str, Any]]]:
    """Function-scoped checked-out pooled AsyncConnection against a clean DB."""
    async with db_pool.connection() as conn:
        yield conn
        await conn.rollback()


@pytest.fixture(scope="session")
def test_dsn() -> str:
    """Expose TEST_DSN to tests needing dedicated connections (e.g. LISTEN/NOTIFY)."""
    return TEST_DSN
