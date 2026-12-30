"""Pure raw async SQL migration runner for Mehfil (zero ORM).

Uses a plain bootstrap psycopg3 AsyncConnection (without pgvector OID registration)
so ``001_extensions.sql`` can create the ``vector`` extension before the main
application pool opens. Protected by a PostgreSQL session advisory lock and
SHA-256 checksum drift detection.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import sys
from typing import Any

import psycopg
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from mehfil.config import get_settings

DEFAULT_MIGRATIONS_DIR: Path = Path(__file__).resolve().parents[2] / "migrations"

_MIGRATION_LOCK_KEY = "mehfil_schema_migrations"

_LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  version TEXT PRIMARY KEY,
  checksum CHAR(64) NOT NULL,
  applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


class MigrationChecksumError(RuntimeError):
    """Raised when an already-applied migration file's SHA-256 checksum changed."""

    def __init__(
        self,
        version: str,
        expected_checksum: str,
        actual_checksum: str,
    ) -> None:
        self.version = version
        self.expected_checksum = expected_checksum
        self.actual_checksum = actual_checksum
        super().__init__(
            f"Migration checksum mismatch for '{version}': "
            f"recorded={expected_checksum}, current={actual_checksum}"
        )


@dataclass(frozen=True)
class MigrationSummary:
    """Result summary returned by ``apply_migrations``."""

    applied: list[str]
    skipped: list[str]
    total_in_dir: int


def compute_checksum(sql_bytes: bytes) -> str:
    """Return 64-character lowercase SHA-256 hex digest of raw migration bytes."""
    return hashlib.sha256(sql_bytes).hexdigest()


def discover_migrations(migrations_dir: Path) -> list[tuple[str, Path]]:
    """Discover and numerically sort ``*.sql`` files in ``migrations_dir``."""
    if not migrations_dir.exists() or not migrations_dir.is_dir():
        raise FileNotFoundError(f"Migrations directory not found: {migrations_dir}")

    def _sort_key(path: Path) -> tuple[int, str]:
        match = re.match(r"^(\d+)", path.name)
        prefix = int(match.group(1)) if match else sys.maxsize
        return (prefix, path.name)

    sql_files = sorted(migrations_dir.glob("*.sql"), key=_sort_key)
    return [(p.name, p) for p in sql_files]


async def apply_migrations(
    dsn: str,
    migrations_dir: Path | None = None,
) -> MigrationSummary:
    """Apply all pending SQL migrations idempotently under an advisory lock."""
    target_dir = migrations_dir or DEFAULT_MIGRATIONS_DIR
    discovered = discover_migrations(target_dir)

    applied: list[str] = []
    skipped: list[str] = []

    async with await psycopg.AsyncConnection.connect(
        dsn,
        autocommit=False,
        row_factory=dict_row,
    ) as conn:
        await conn.execute(
            "SELECT pg_advisory_lock(hashtext(%s))",
            (_MIGRATION_LOCK_KEY,),
        )
        await conn.commit()

        try:
            async with conn.transaction():
                await conn.execute(_LEDGER_DDL)

            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT version, trim(checksum) AS checksum FROM schema_migrations"
                )
                rows = await cur.fetchall()
            existing: dict[str, str] = {r["version"]: r["checksum"] for r in rows}
            await conn.commit()

            for version, path in discovered:
                sql_bytes = path.read_bytes()
                checksum = compute_checksum(sql_bytes)

                if version in existing:
                    recorded = existing[version]
                    if recorded != checksum:
                        raise MigrationChecksumError(version, recorded, checksum)
                    skipped.append(version)
                    continue

                sql_text = sql_bytes.decode("utf-8")
                async with conn.transaction():
                    # Execute without bind parameters so psycopg3 uses the simple
                    # query protocol and executes multi-statement DDL scripts cleanly.
                    await conn.execute(sql_text)
                    await conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (version, checksum),
                    )
                applied.append(version)
        finally:
            try:
                await conn.rollback()
            except Exception:
                pass
            await conn.execute(
                "SELECT pg_advisory_unlock(hashtext(%s))",
                (_MIGRATION_LOCK_KEY,),
            )
            await conn.commit()

    return MigrationSummary(
        applied=applied,
        skipped=skipped,
        total_in_dir=len(discovered),
    )


async def get_applied_migrations(
    conn: AsyncConnection[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return all recorded migrations ordered by version ascending."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT version, trim(checksum) AS checksum, applied_at
            FROM schema_migrations
            ORDER BY version ASC
            """
        )
        return list(await cur.fetchall())


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply Mehfil PostgreSQL 17 SQL migrations."
    )
    parser.add_argument(
        "--dsn",
        default=None,
        help="PostgreSQL connection DSN (defaults to DATABASE_URL from settings).",
    )
    parser.add_argument(
        "--migrations-dir",
        type=Path,
        default=None,
        help=f"Directory containing numbered .sql files (default: {DEFAULT_MIGRATIONS_DIR}).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    dsn = args.dsn or get_settings().database_url
    summary = asyncio.run(apply_migrations(dsn, migrations_dir=args.migrations_dir))
    print(
        f"Mehfil migrations complete: applied={len(summary.applied)} "
        f"({', '.join(summary.applied) or 'none'}), "
        f"skipped={len(summary.skipped)}, total={summary.total_in_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
