"""Async psycopg3 connection pool with pgvector registration and dedicated LISTEN connections."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pgvector.psycopg import register_vector_async
import psycopg
from psycopg import AsyncConnection, pq
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from mehfil.db.migrate import MigrationSummary, apply_migrations


async def _configure_connection(conn: AsyncConnection[dict[str, Any]]) -> None:
    """Register pgvector codecs on each newly created pooled connection.

    Ensures the connection is left in IDLE state so psycopg_pool does not emit
    open-transaction warnings after querying pg_type for the ``vector`` OID.
    """
    await register_vector_async(conn)
    if conn.info.transaction_status != pq.TransactionStatus.IDLE:
        await conn.commit()


def create_pool(
    dsn: str,
    *,
    min_size: int = 2,
    max_size: int = 10,
    timeout: float = 30.0,
) -> AsyncConnectionPool[AsyncConnection[dict[str, Any]]]:
    """Create a closed AsyncConnectionPool configured with dict_row and pgvector."""
    return AsyncConnectionPool(
        conninfo=dsn,
        min_size=min_size,
        max_size=max_size,
        timeout=timeout,
        open=False,
        configure=_configure_connection,
        kwargs={"row_factory": dict_row},
    )


async def open_pool_with_migrations(
    dsn: str,
    *,
    min_size: int = 2,
    max_size: int = 10,
    timeout: float = 30.0,
    migrations_dir: Path | None = None,
) -> tuple[AsyncConnectionPool[AsyncConnection[dict[str, Any]]], MigrationSummary]:
    """Run SQL migrations FIRST (creating the vector extension), then open the pool."""
    summary = await apply_migrations(dsn, migrations_dir=migrations_dir)
    pool = create_pool(dsn, min_size=min_size, max_size=max_size, timeout=timeout)
    await pool.open(wait=True)
    return pool, summary


async def open_listen_connection(dsn: str) -> AsyncConnection[dict[str, Any]]:
    """Open a dedicated non-pooled autocommit=True connection for LISTEN/NOTIFY."""
    return await psycopg.AsyncConnection.connect(
        dsn,
        autocommit=True,
        row_factory=dict_row,
    )
