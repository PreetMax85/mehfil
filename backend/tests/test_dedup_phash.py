"""Integration tests for SHA-256 exact dedup, canonical URL dedup, 64-bit pHash bit_count, and JSONB GIN."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
import pytest

from mehfil.db.repositories import (
    bits_to_phash_hex,
    create_item,
    find_item_near_duplicates,
    find_items_by_platform_metadata,
    find_near_duplicates_by_phash,
    phash_hex_to_bits,
)


def _flip_lowest_bits(bits: str, count: int) -> str:
    """Return a 64-bit string differing from ``bits`` in exactly ``count`` bit positions."""
    chars = list(bits)
    for i in range(count):
        pos = len(chars) - 1 - i
        chars[pos] = "0" if chars[pos] == "1" else "1"
    return "".join(chars)


async def test_sha256_exact_deduplication(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    digest = hashlib.sha256(b"mehfil-meme-bytes-v1").hexdigest()

    first, dedup1 = await create_item(
        db_conn,
        title="Original Meme",
        media_category="meme",
        source_channel="watch_inbox",
        content_sha256=digest,
    )
    second, dedup2 = await create_item(
        db_conn,
        title="Duplicate Upload",
        media_category="meme",
        source_channel="direct_upload",
        content_sha256=digest,
    )

    assert dedup1 is False
    assert dedup2 is True
    assert second["id"] == first["id"]
    assert second["title"] == "Original Meme"

    async with db_conn.cursor() as cur:
        await cur.execute("SELECT COUNT(*) AS cnt FROM items WHERE content_sha256 = %s", (digest,))
        assert (await cur.fetchone())["cnt"] == 1  # type: ignore[index]


async def test_canonical_url_deduplication(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    url = "https://www.instagram.com/reel/C8MehfilDemo123/"

    first, dedup1 = await create_item(
        db_conn,
        title="Saved Reel",
        media_category="video_clip",
        source_channel="instagram_export",
        source_url=url + "?igsh=abc123",
        canonical_url=url,
    )
    second, dedup2 = await create_item(
        db_conn,
        title="Liked Reel",
        media_category="video_clip",
        source_channel="share_target",
        source_url=url + "?utm_source=ig_web",
        canonical_url=url,
    )

    assert dedup1 is False
    assert dedup2 is True
    assert second["id"] == first["id"]


async def test_concurrent_sha256_dedup_race(
    db_pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
    clean_db: None,
) -> None:
    digest = hashlib.sha256(b"concurrent-race-payload").hexdigest()
    barrier = asyncio.Barrier(5)

    async def _worker(idx: int) -> tuple[dict[str, Any], bool]:
        async with db_pool.connection() as conn:
            await barrier.wait()
            item, dedup = await create_item(
                conn,
                title=f"Worker {idx}",
                media_category="meme",
                source_channel="watch_inbox",
                content_sha256=digest,
            )
            await conn.commit()
            return item, dedup

    results = await asyncio.gather(*(_worker(i) for i in range(5)))
    dedup_flags = [d for _, d in results]
    ids = {item["id"] for item, _ in results}

    assert dedup_flags.count(False) == 1
    assert dedup_flags.count(True) == 4
    assert len(ids) == 1

    async with db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT COUNT(*) AS cnt FROM items WHERE content_sha256 = %s", (digest,))
            assert (await cur.fetchone())["cnt"] == 1  # type: ignore[index]


def test_phash_hex_unsigned_64bit_conversion() -> None:
    samples = [
        "ffffffffffffffff",
        "8000000000000000",
        "0000000000000000",
        "f3a1c2d4e506789b",
    ]
    for hex_val in samples:
        bits = phash_hex_to_bits(hex_val)
        assert len(bits) == 64
        assert set(bits).issubset({"0", "1"})
        assert bits_to_phash_hex(bits) == hex_val

    assert phash_hex_to_bits("0xF0F0F0F0F0F0F0F0") == ("11110000" * 8)

    for bad in ("zzzzzzzzzzzzzzzz", "1234", "ffffffffffffffff0", ""):
        with pytest.raises(ValueError):
            phash_hex_to_bits(bad)


async def test_phash_bit_count_hamming_near_duplicates(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    # Unsigned high-bit target (MSB=1, would overflow signed BIGINT if cast carelessly)
    target_bits = phash_hex_to_bits("f0f0f0f0f0f0f0f0")
    distances = [0, 3, 7, 32]
    created: dict[int, dict[str, Any]] = {}

    for dist in distances:
        item, _ = await create_item(
            db_conn,
            title=f"Meme dist={dist}",
            media_category="meme",
            source_channel="seed",
            primary_phash=_flip_lowest_bits(target_bits, dist),
        )
        created[dist] = item

    matches = await find_near_duplicates_by_phash(db_conn, target_bits, max_distance=8)
    assert [m["hamming_distance"] for m in matches] == [0, 3, 7]
    assert [m["item"]["id"] for m in matches] == [
        created[0]["id"],
        created[3]["id"],
        created[7]["id"],
    ]

    # find_item_near_duplicates excludes self
    self_matches = await find_item_near_duplicates(
        db_conn, created[0]["id"], max_distance=8
    )
    assert [m["hamming_distance"] for m in self_matches] == [3, 7]
    assert all(m["item"]["id"] != created[0]["id"] for m in self_matches)


async def test_jsonb_platform_metadata_containment_and_gin_plan(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    reddit_item, _ = await create_item(
        db_conn,
        title="Dank Chai Meme",
        media_category="meme",
        source_channel="reddit_export",
        platform_metadata={
            "platform": "reddit",
            "subreddit": "IndianDankMemes",
            "author": "chai_lover",
            "upvotes": 4200,
        },
    )
    await create_item(
        db_conn,
        title="Instagram Shayari Reel",
        media_category="video_clip",
        source_channel="instagram_export",
        platform_metadata={
            "platform": "instagram",
            "creator": "@mehfil.poets",
            "audio_track": "Lofi Rain",
        },
    )
    await db_conn.commit()

    hits = await find_items_by_platform_metadata(
        db_conn,
        {"platform": "reddit", "subreddit": "IndianDankMemes"},
    )
    assert len(hits) == 1
    assert hits[0]["id"] == reddit_item["id"]

    # Verify PostgreSQL 17 uses idx_items_platform_metadata (GIN jsonb_path_ops)
    async with db_conn.transaction():
        await db_conn.execute("SELECT set_config('enable_seqscan', 'off', true)")
        async with db_conn.cursor() as cur:
            await cur.execute(
                """
                EXPLAIN (ANALYZE, BUFFERS)
                SELECT id FROM items
                WHERE platform_metadata @> '{"platform": "reddit", "subreddit": "IndianDankMemes"}'::jsonb
                """
            )
            plan_lines = [r["QUERY PLAN"] for r in await cur.fetchall()]
    plan_text = "\n".join(plan_lines)
    assert "idx_items_platform_metadata" in plan_text
