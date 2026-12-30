"""Integration tests for single-query Hybrid RRF search, More Like This pgvector, EXPLAIN index plans, and ItemCard CRUD."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import uuid4

from psycopg import AsyncConnection
import pytest

from mehfil.db.repositories import (
    add_item_media,
    add_item_to_collection,
    create_collection,
    create_item,
    delete_item,
    get_item_by_id,
    get_pocket_deck,
    get_vault_stats,
    increment_share_count,
    phash_hex_to_bits,
    set_item_tags,
    toggle_favorite,
    toggle_pin_offline,
    update_item,
    update_item_enrichment,
    upsert_transcript,
)
from mehfil.db.search import (
    explain_hybrid_search,
    find_similar_items,
    hybrid_search,
)
from tests.conftest import make_unit_vector


async def test_hybrid_rrf_three_signal_fusion_and_math(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    q_vec = make_unit_vector({0: 1.0})

    # 1. Hits ALL THREE signals (semantic + FTS + Hinglish trgm)
    item_all3, _ = await create_item(
        db_conn,
        title="Pyar Ki Shayari",
        media_category="shayari",
        source_channel="seed",
        embedding=make_unit_vector({0: 0.99, 1: 0.14}),
    )
    await upsert_transcript(
        db_conn,
        item_all3["id"],
        romanized_hinglish="dil mein pyaar aur shayari ka rang",
    )

    # 2. Semantic-only vibe hit (close vector, completely different words)
    item_sem, _ = await create_item(
        db_conn,
        title="Monsoon Piano Nocturne",
        media_category="bgm_tune",
        source_channel="seed",
        embedding=make_unit_vector({0: 0.90, 2: 0.43}),
    )

    # 3. Hinglish-trgm-only hit (spelling variant "pyaar"/"shaayari", no embedding, no exact FTS token "pyar")
    item_trgm, _ = await create_item(
        db_conn,
        title="Shaayari Notebook",
        media_category="shayari",
        source_channel="seed",
        embedding=None,
    )
    await upsert_transcript(
        db_conn,
        item_trgm["id"],
        romanized_hinglish="sirf pyaar bhari baatein",
    )

    # 4. FTS exact hit on "pyar" (no embedding, exact token match)
    item_fts, _ = await create_item(
        db_conn,
        title="Pyar Reaction GIF",
        media_category="gif",
        source_channel="seed",
        embedding=None,
    )
    await db_conn.commit()

    resp = await hybrid_search(
        db_conn,
        query="pyar",
        query_embedding=q_vec,
        rrf_k=60.0,
        w_semantic=1.0,
        w_fts=1.0,
        w_trgm=1.0,
    )
    assert resp.mode == "hybrid_rrf"
    assert resp.normalized_query == "pyar"
    assert resp.sql_latency_ms >= 0.0
    assert resp.total == 4

    # Verify exact RRF math for every returned row within 1e-9
    for row in resp.results:
        expected_rrf = 0.0
        if row.xray.semantic_rank is not None:
            expected_rrf += 1.0 / (60.0 + row.xray.semantic_rank)
        if row.xray.fts_rank is not None:
            expected_rrf += 1.0 / (60.0 + row.xray.fts_rank)
        if row.xray.trgm_rank is not None:
            expected_rrf += 1.0 / (60.0 + row.xray.trgm_rank)
        assert row.xray.rrf_score == pytest.approx(expected_rrf, abs=1e-9)

    # item_all3 hits all 3 signals (semantic + FTS + trgm) and must rank #1
    top_row = resp.results[0]
    assert top_row.item["id"] == item_all3["id"]
    assert top_row.xray.semantic_rank == 1
    assert top_row.xray.fts_rank is not None
    assert top_row.xray.trgm_rank is not None

    # Verify per-signal roles on the other 3 candidates
    by_id = {r.item["id"]: r for r in resp.results}
    assert by_id[item_fts["id"]].xray.fts_rank is not None
    assert by_id[item_fts["id"]].xray.semantic_rank is None
    assert by_id[item_sem["id"]].xray.semantic_rank == 2
    assert by_id[item_sem["id"]].xray.fts_rank is None
    assert by_id[item_sem["id"]].xray.trgm_rank is None
    assert by_id[item_trgm["id"]].xray.trgm_rank is not None
    assert by_id[item_trgm["id"]].xray.fts_rank is None
    assert by_id[item_trgm["id"]].xray.semantic_rank is None


async def test_hybrid_rrf_weight_sensitivity(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    q_vec = make_unit_vector({5: 1.0})

    # Semantic-only item (matches vector, does NOT match Hinglish text)
    item_sem, _ = await create_item(
        db_conn,
        title="Midnight Rain Lo-Fi",
        media_category="bgm_tune",
        source_channel="seed",
        embedding=make_unit_vector({5: 0.99, 6: 0.14}),
    )
    # Trigram-only item (matches Hinglish variant, no embedding)
    item_trgm, _ = await create_item(
        db_conn,
        title="Intezaar Ka Safar",
        media_category="shayari",
        source_channel="seed",
        embedding=None,
    )
    await db_conn.commit()

    sem_heavy = await hybrid_search(
        db_conn,
        query="intezar",
        query_embedding=q_vec,
        w_semantic=3.0,
        w_fts=1.0,
        w_trgm=0.2,
    )
    assert sem_heavy.results[0].item["id"] == item_sem["id"]

    trgm_heavy = await hybrid_search(
        db_conn,
        query="intezar",
        query_embedding=q_vec,
        w_semantic=0.2,
        w_fts=1.0,
        w_trgm=3.0,
    )
    assert trgm_heavy.results[0].item["id"] == item_trgm["id"]


async def test_hybrid_search_graceful_degradation(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    item1, _ = await create_item(
        db_conn,
        title="Chai Pe Charcha Meme",
        media_category="meme",
        source_channel="seed",
    )
    item2, _ = await create_item(
        db_conn,
        title="Sukoon Bhari Raat",
        media_category="shayari",
        source_channel="seed",
    )
    await db_conn.commit()

    # (a) Missing query_embedding gracefully degrades to FTS + pg_trgm
    no_vec = await hybrid_search(db_conn, query="sukun", query_embedding=None)
    assert no_vec.mode == "hybrid_rrf"
    assert len(no_vec.results) == 1
    assert no_vec.results[0].item["id"] == item2["id"]
    assert no_vec.results[0].xray.semantic_rank is None
    assert no_vec.results[0].xray.trgm_rank == 1

    # (b) Empty query & no embedding switches to chronological browse mode
    browse = await hybrid_search(db_conn, query="   ", query_embedding=None)
    assert browse.mode == "browse"
    assert browse.normalized_query == ""
    assert browse.total == 2
    assert {r.item["id"] for r in browse.results} == {item1["id"], item2["id"]}
    assert all(r.xray.rrf_score == 0.0 for r in browse.results)


async def test_hybrid_search_filters(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    vec = make_unit_vector({12: 1.0})

    shayari, _ = await create_item(
        db_conn,
        title="Mehfil Shayari One",
        media_category="shayari",
        source_channel="seed",
        is_favorite=True,
        is_pinned_offline=True,
        embedding=vec,
    )
    bgm, _ = await create_item(
        db_conn,
        title="Mehfil BGM Loop",
        media_category="bgm_tune",
        source_channel="seed",
        embedding=vec,
    )
    voice, _ = await create_item(
        db_conn,
        title="Mehfil Voice Note",
        media_category="voice_clip",
        source_channel="seed",
        embedding=vec,
    )
    await set_item_tags(db_conn, shayari["id"], [("Nostalgia", "mood")], source="ai")
    col = await create_collection(db_conn, name="Road Trip", description="Offline vibes")
    await add_item_to_collection(db_conn, col["id"], bgm["id"])
    await db_conn.commit()

    # Single category
    r_shayari = await hybrid_search(
        db_conn, query="mehfil", query_embedding=vec, categories=["shayari"]
    )
    assert [r.item["id"] for r in r_shayari.results] == [shayari["id"]]

    # Multi-category (Tunes chip = bgm_tune + voice_clip)
    r_tunes = await hybrid_search(
        db_conn, query="mehfil", query_embedding=vec, categories=["bgm_tune", "voice_clip"]
    )
    assert {r.item["id"] for r in r_tunes.results} == {bgm["id"], voice["id"]}

    # Favorites & pinned_offline
    r_fav = await hybrid_search(
        db_conn, query="mehfil", query_embedding=vec, favorites_only=True
    )
    assert [r.item["id"] for r in r_fav.results] == [shayari["id"]]

    r_pin = await hybrid_search(
        db_conn, query="mehfil", query_embedding=vec, pinned_offline=True
    )
    assert [r.item["id"] for r in r_pin.results] == [shayari["id"]]

    # Tag slug filter
    r_tag = await hybrid_search(
        db_conn, query="mehfil", query_embedding=vec, tag_slug="nostalgia"
    )
    assert [r.item["id"] for r in r_tag.results] == [shayari["id"]]

    # Collection filter
    r_col = await hybrid_search(
        db_conn, query="mehfil", query_embedding=vec, collection_id=col["id"]
    )
    assert [r.item["id"] for r in r_col.results] == [bgm["id"]]


async def test_find_similar_items_pgvector(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    anchor, _ = await create_item(
        db_conn,
        title="Anchor Shayari",
        media_category="shayari",
        source_channel="seed",
        embedding=make_unit_vector({0: 1.0}),
    )
    close, _ = await create_item(
        db_conn,
        title="Close Neighbor",
        media_category="shayari",
        source_channel="seed",
        embedding=make_unit_vector({0: 0.95, 1: 0.31}),
    )
    medium, _ = await create_item(
        db_conn,
        title="Medium Neighbor",
        media_category="meme",
        source_channel="seed",
        embedding=make_unit_vector({0: 0.60, 1: 0.80}),
    )
    far, _ = await create_item(
        db_conn,
        title="Orthogonal Item",
        media_category="gif",
        source_channel="seed",
        embedding=make_unit_vector({50: 1.0}),
    )
    no_emb, _ = await create_item(
        db_conn,
        title="Pending Embedding",
        media_category="image",
        source_channel="seed",
        embedding=None,
    )
    await db_conn.commit()

    sim = await find_similar_items(db_conn, anchor["id"], limit=3)
    assert sim is not None
    assert sim.source_item_id == anchor["id"]
    assert sim.sql_latency_ms >= 0.0
    assert [row.item["id"] for row in sim.items] == [close["id"], medium["id"], far["id"]]
    assert sim.items[0].similarity > sim.items[1].similarity > sim.items[2].similarity
    assert all(row.item["id"] != anchor["id"] for row in sim.items)

    # Nonexistent UUID -> None
    assert await find_similar_items(db_conn, uuid4()) is None

    # Item with NULL embedding -> empty list
    empty_sim = await find_similar_items(db_conn, no_emb["id"])
    assert empty_sim is not None
    assert empty_sim.items == []


async def test_explain_hybrid_search_uses_hnsw_fts_trgm_indexes(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    for idx in range(15):
        it, _ = await create_item(
            db_conn,
            title=f"Mehfil Shayari {idx} Pyaar",
            media_category="shayari",
            source_channel="seed",
            embedding=make_unit_vector({idx % 10: 0.8, 100 + idx: 0.6}),
        )
        await upsert_transcript(
            db_conn,
            it["id"],
            romanized_hinglish=f"intezaar aur shayari number {idx}",
        )
    await db_conn.commit()

    plan_lines = await explain_hybrid_search(
        db_conn,
        query="pyar shayari",
        query_embedding=make_unit_vector({0: 1.0}),
        disable_seqscan=True,
    )
    plan_text = "\n".join(plan_lines)
    assert "idx_items_embedding_hnsw" in plan_text, plan_text
    assert "idx_items_search_tsv" in plan_text, plan_text
    assert "idx_items_normalized_hinglish_trgm" in plan_text, plan_text


async def test_item_card_hydration_pocket_deck_stats_and_crud(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    item, _ = await create_item(
        db_conn,
        title="Draft Video",
        media_category="video_clip",
        source_channel="direct_upload",
    )
    item_id = item["id"]

    # Attach original + playable + thumbnail media; verify primary_phash backfill
    phash_bits = phash_hex_to_bits("a1b2c3d4e5f60718")
    orig_media = await add_item_media(
        db_conn,
        item_id=item_id,
        role="original",
        storage_backend="local",
        storage_key="orig/video.mp4",
        mime_type="video/mp4",
        file_size_bytes=204800,
        sha256_hash=hashlib.sha256(b"orig-vid").hexdigest(),
        phash=phash_bits,
        width=720,
        height=1280,
        duration_ms=12500,
    )
    playable_media = await add_item_media(
        db_conn,
        item_id=item_id,
        role="playable",
        storage_backend="r2",  # normalized to 's3'
        storage_key="play/video.mp4",
        mime_type="video/mp4",
        file_size_bytes=102400,
        sha256_hash=hashlib.sha256(b"play-vid").hexdigest(),
        width=720,
        height=1280,
        duration_ms=12500,
    )
    thumb_media = await add_item_media(
        db_conn,
        item_id=item_id,
        role="thumbnail",
        storage_backend="local",
        storage_key="thumb/video.jpg",
        mime_type="image/jpeg",
        file_size_bytes=12000,
        sha256_hash=hashlib.sha256(b"thumb-jpg").hexdigest(),
        width=360,
        height=640,
    )
    assert playable_media["storage_backend"] == "s3"

    enriched = await update_item_enrichment(
        db_conn,
        item_id,
        title="Late Night Chai Reel",
        scene_description="Steaming kulhad chai on rainy balcony",
        ocr_text="Barish aur chai",
        romanized_hinglish="baarish aur garma garam chai",
        mood_tags=["cozy", "nostalgic"],
        situation_triggers=["rainy evening"],
        embedding=make_unit_vector({3: 1.0}),
        extractor_model="mock-gemini-flash",
    )
    assert enriched is not None
    assert enriched["title"] == "Late Night Chai Reel"
    assert enriched["ai_status"] == "enriched"
    assert enriched["media_id"] == playable_media["id"]
    assert enriched["media_url"] == f"/api/v1/media/{playable_media['id']}"
    assert enriched["thumbnail_url"] == f"/api/v1/media/{thumb_media['id']}"
    assert enriched["mood_tags"] == ["cozy", "nostalgic"]
    assert enriched["situation_triggers"] == ["rainy evening"]

    # Update user tags & user_note -> user tags also surface in ItemCard.mood_tags
    updated = await update_item(
        db_conn,
        item_id,
        user_note="Send to college group",
        tags=["group-chat"],
    )
    assert updated is not None
    assert updated["user_note"] == "Send to college group"
    assert "group-chat" in updated["mood_tags"]
    assert len(updated["tags"]) == 4

    # Favorite, pin offline, share count
    fav = await toggle_favorite(db_conn, item_id)
    assert fav is not None and fav["is_favorite"] is True
    pin = await toggle_pin_offline(db_conn, item_id, True)
    assert pin is not None and pin["is_pinned_offline"] is True
    sh1 = await increment_share_count(db_conn, item_id)
    sh2 = await increment_share_count(db_conn, item_id)
    assert sh1 is not None and sh2 is not None and sh2["share_count"] == 2

    # Pocket Deck & Stats
    deck = await get_pocket_deck(db_conn)
    assert deck["total"] == 1
    assert deck["total_media_bytes"] == 102400

    stats = await get_vault_stats(db_conn)
    assert stats["total_items"] == 1
    assert stats["by_category"]["video_clip"] == 1
    assert stats["favorites_count"] == 1
    assert stats["pinned_offline_count"] == 1

    # ItemDetail check
    detail = await get_item_by_id(db_conn, item_id, include_detail=True)
    assert detail is not None
    assert detail["primary_phash"] == phash_bits
    assert len(detail["media"]) == 3
    assert {m["id"] for m in detail["media"]} == {
        orig_media["id"],
        playable_media["id"],
        thumb_media["id"],
    }

    # Delete returns all former media keys for blob cleanup
    deleted_media = await delete_item(db_conn, item_id)
    assert deleted_media is not None
    assert {m["storage_key"] for m in deleted_media} == {
        "orig/video.mp4",
        "play/video.mp4",
        "thumb/video.jpg",
    }
    assert await get_item_by_id(db_conn, item_id) is None
    assert await delete_item(db_conn, item_id) is None


async def test_hybrid_search_sort_most_shared_and_random(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    low, _ = await create_item(
        db_conn,
        title="Rarely Shared Shayari",
        media_category="shayari",
        source_channel="seed",
    )
    high, _ = await create_item(
        db_conn,
        title="Most Shared Meme",
        media_category="meme",
        source_channel="seed",
    )
    mid, _ = await create_item(
        db_conn,
        title="Mid Shared Shayari",
        media_category="shayari",
        source_channel="seed",
    )
    await db_conn.execute(
        "UPDATE items SET share_count = 1 WHERE id = %s", (low["id"],)
    )
    await db_conn.execute(
        "UPDATE items SET share_count = 12 WHERE id = %s", (high["id"],)
    )
    await db_conn.execute(
        "UPDATE items SET share_count = 5 WHERE id = %s", (mid["id"],)
    )
    await db_conn.commit()

    most_shared = await hybrid_search(db_conn, sort="most_shared")
    assert [r.item["id"] for r in most_shared.results] == [
        high["id"],
        mid["id"],
        low["id"],
    ]

    random_shayari = await hybrid_search(
        db_conn, categories=["shayari"], sort="random"
    )
    assert random_shayari.total == 2
    assert {r.item["id"] for r in random_shayari.results} == {low["id"], mid["id"]}
    assert all(r.item["media_category"] == "shayari" for r in random_shayari.results)

