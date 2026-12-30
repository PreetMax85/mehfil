"""Tier 1 — Isolated Happy-Path Feature E2E Tests (@pytest.mark.tier1).

Covers every feature in ``PROJECT.md § Feature Inventory`` through documented
external boundaries: real PostgreSQL 17 SQL catalog/functions/indexes/queue,
FastAPI ``/api/v1`` REST endpoints, real worker subprocess (``AI_PROVIDER=mock``,
``DOWNLOADER_MODE=mock``), Watch Inbox filesystem boundary, export formats,
built PWA artifacts, and Docker Compose packaging.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any

import pytest

pytestmark = pytest.mark.tier1

VALID_CATEGORIES = {
    "meme",
    "shayari",
    "video_clip",
    "gif",
    "voice_clip",
    "bgm_tune",
    "image",
}


# ---------------------------------------------------------------------------
# 1. Health & Stats
# ---------------------------------------------------------------------------


def test_health_and_stats(e2e: Any) -> None:
    """Verify /api/v1/health and /api/v1/stats contracts on live PG17 + mock stack."""
    health_resp = e2e.get("/api/v1/health")
    assert health_resp.status_code == 200, health_resp.text
    health = health_resp.json()
    assert health["status"] in ("ok", "healthy")
    assert health["db_ok"] is True
    assert health["pg_trgm_ok"] is True
    assert isinstance(health["pgvector_version"], str) and health["pgvector_version"]
    assert health["ai_provider"] == "mock"
    assert health["downloader_mode"] == "mock"
    assert health["storage_backend"] == "local"
    assert health["giphy_enabled"] is False
    assert health["telegram_enabled"] is False

    stats_resp = e2e.get("/api/v1/stats")
    assert stats_resp.status_code == 200, stats_resp.text
    stats = stats_resp.json()
    assert isinstance(stats["total_items"], int) and stats["total_items"] == 0
    assert isinstance(stats["by_category"], dict)
    assert set(stats["by_category"].keys()).issubset(VALID_CATEGORIES)
    assert sum(stats["by_category"].values()) == stats["total_items"]
    assert stats["favorites_count"] == 0
    assert stats["pinned_offline_count"] == 0
    assert isinstance(stats["queue_pending_count"], int) and stats["queue_pending_count"] >= 0


# ---------------------------------------------------------------------------
# 2. Pure SQL Migrations, Schema, Extensions & Indexes
# ---------------------------------------------------------------------------


def test_sql_migrations_schema_extensions_and_indexes(
    e2e: Any, repo_root: Path
) -> None:
    """Verify migrations 001..005, 10 tables, pgvector/pg_trgm, columns, and indexes."""
    migrations_dir = repo_root / "backend" / "migrations"
    sql_files = sorted(migrations_dir.glob("[0-9][0-9][0-9]_*.sql"))
    prefixes = [f.name[:3] for f in sql_files]
    for expected in ("001", "002", "003", "004", "005"):
        assert expected in prefixes, f"Missing migration {expected}_*.sql in {migrations_dir}"

    mig_rows = e2e.db_fetchall("SELECT * FROM schema_migrations")
    assert len(mig_rows) >= 5, f"Expected >=5 applied migrations in schema_migrations, got {mig_rows}"

    # Verify all 10 required tables exist
    table_rows = e2e.db_fetchall(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
    )
    existing_tables = {r[0] for r in table_rows}
    required_tables = {
        "items",
        "item_media",
        "item_transcripts",
        "tags",
        "item_tags",
        "collections",
        "collection_items",
        "ingest_jobs",
        "domain_throttle",
        "schema_migrations",
    }
    missing_tables = required_tables - existing_tables
    assert not missing_tables, f"Missing required tables: {sorted(missing_tables)}"

    # Verify required PostgreSQL extensions
    ext_rows = e2e.db_fetchall("SELECT extname FROM pg_extension")
    extensions = {r[0] for r in ext_rows}
    assert "vector" in extensions, f"pgvector extension missing: {extensions}"
    assert "pg_trgm" in extensions, f"pg_trgm extension missing: {extensions}"

    # Verify critical contracted columns & types
    item_cols = e2e.get_table_columns("items")
    assert item_cols["search_tsv"]["is_generated"] == "ALWAYS", (
        f"items.search_tsv must be GENERATED ALWAYS AS (...) STORED: {item_cols['search_tsv']}"
    )
    assert item_cols["search_tsv"]["udt_name"] == "tsvector"
    assert item_cols["platform_metadata"]["udt_name"] == "jsonb"
    assert item_cols["primary_phash"]["udt_name"] == "bit"
    assert item_cols["embedding"]["udt_name"] == "vector"

    # Verify exact type modifiers: bit(64) and vector(768)
    type_rows = e2e.db_fetchall(
        """
        SELECT a.attname, format_type(a.atttypid, a.atttypmod)
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname = 'items'
          AND a.attname IN ('primary_phash', 'embedding')
          AND a.attnum > 0
        """
    )
    col_types = dict(type_rows)
    assert col_types.get("primary_phash") == "bit(64)", col_types
    assert col_types.get("embedding") == "vector(768)", col_types

    # Verify required indexes in pg_indexes
    idx_rows = e2e.db_fetchall(
        "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
    )
    all_defs = [(tbl, name, idxdef.lower()) for tbl, name, idxdef in idx_rows]

    assert any(
        tbl == "items" and "using hnsw" in idef and "vector_cosine_ops" in idef
        for tbl, _, idef in all_defs
    ), f"Missing HNSW vector_cosine_ops index on items: {idx_rows}"

    assert any(
        tbl == "items"
        and "using gin" in idef
        and "platform_metadata" in idef
        and "jsonb_path_ops" in idef
        for tbl, _, idef in all_defs
    ), f"Missing GIN jsonb_path_ops index on items.platform_metadata: {idx_rows}"

    assert any(
        tbl == "items" and "using gin" in idef and "search_tsv" in idef
        for tbl, _, idef in all_defs
    ), f"Missing GIN index on items.search_tsv: {idx_rows}"

    assert any(
        "using gin" in idef
        and "gin_trgm_ops" in idef
        and ("normalize_hinglish" in idef or "normalized_hinglish" in idef)
        for _, _, idef in all_defs
    ), f"Missing GIN gin_trgm_ops index referencing normalize_hinglish/normalized_hinglish: {idx_rows}"

    assert any(
        "create unique index" in idef and "sha256" in idef
        for _, _, idef in all_defs
    ), f"Missing unique SHA-256 deduplication index: {idx_rows}"


# ---------------------------------------------------------------------------
# 3. SHA-256 Exact Deduplication (Upload + Text)
# ---------------------------------------------------------------------------


def test_sha256_exact_deduplication_upload_and_text(
    e2e: Any, media_factory: Any
) -> None:
    """Verify exact SHA-256 deduplication for both binary uploads and text shayaris."""
    png_bytes = media_factory.make_meme_png("a")

    r1 = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("chai_meme_1.png", png_bytes, "image/png")},
        data={"title": "Chai Meme Original", "media_category": "meme"},
    )
    assert r1.status_code == 202, r1.text
    b1 = r1.json()
    assert b1["deduplicated"] is False
    item_id_1 = b1["item_id"]
    assert item_id_1
    e2e.drain_worker(job_ids=[b1["job_id"]] if b1.get("job_id") else None)

    count_after_first = e2e.db_fetchone("SELECT COUNT(*) FROM items")[0]

    # Re-upload identical bytes under a different filename
    r2 = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("chai_meme_renamed.png", png_bytes, "image/png")},
        data={"title": "Chai Meme Duplicate", "media_category": "meme"},
    )
    assert r2.status_code in (200, 202), r2.text
    b2 = r2.json()
    assert b2["deduplicated"] is True
    assert b2["item_id"] == item_id_1
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == count_after_first

    # Text shayari exact dedup
    shayari_text = "Woh shaam kuch ajeeb thi, yeh shaam bhi ajeeb hai"
    t1 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "text": shayari_text,
            "title": "Ajeeb Shaam",
            "media_category": "shayari",
        },
    )
    assert t1.status_code == 201, t1.text
    tb1 = t1.json()
    assert tb1["deduplicated"] is False
    text_item_id = tb1["item"]["id"]
    e2e.drain_worker(job_ids=[tb1["job_id"]] if tb1.get("job_id") else None)

    count_after_text = e2e.db_fetchone("SELECT COUNT(*) FROM items")[0]

    t2 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "text": shayari_text,
            "title": "Ajeeb Shaam Copy",
            "media_category": "shayari",
        },
    )
    assert t2.status_code in (200, 201), t2.text
    tb2 = t2.json()
    assert tb2["deduplicated"] is True
    assert tb2["item"]["id"] == text_item_id
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == count_after_text


# ---------------------------------------------------------------------------
# 4. 64-bit pHash Near-Duplicate Detection via PostgreSQL bit_count
# ---------------------------------------------------------------------------


def test_phash_near_duplicate_detection_via_bit_count(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Verify BIT(64) pHash population, SQL bit_count Hamming distances, and /duplicates."""
    png_a = media_factory.make_meme_png("a")
    png_a_near = media_factory.make_meme_png("a_near")
    png_b = media_factory.make_meme_png("b")
    assert hashlib.sha256(png_a).hexdigest() != hashlib.sha256(png_a_near).hexdigest()
    assert hashlib.sha256(png_a).hexdigest() != hashlib.sha256(png_b).hexdigest()

    def _upload(name: str, data: bytes, title: str) -> str:
        resp = e2e.post(
            "/api/v1/ingest/upload",
            files={"file": (name, data, "image/png")},
            data={"title": title, "media_category": "meme"},
        )
        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["deduplicated"] is False
        return body["item_id"]

    id_a = _upload("meme_a.png", png_a, "Meme Alpha")
    id_a_near = _upload("meme_a_near.png", png_a_near, "Meme Alpha Tweaked")
    id_b = _upload("meme_b.png", png_b, "Meme Beta Unrelated")
    e2e.drain_worker()

    # Verify primary_phash populated in PostgreSQL 17 and bit_count Hamming distances
    row = e2e.db_fetchone(
        """
        SELECT
            a.primary_phash IS NOT NULL,
            n.primary_phash IS NOT NULL,
            b.primary_phash IS NOT NULL,
            bit_count(a.primary_phash # n.primary_phash) AS near_dist,
            bit_count(a.primary_phash # b.primary_phash) AS far_dist
        FROM items a, items n, items b
        WHERE a.id = %s AND n.id = %s AND b.id = %s
        """,
        (id_a, id_a_near, id_b),
    )
    assert row is not None
    assert row[0] and row[1] and row[2], f"Expected non-null primary_phash on all items: {row}"
    near_dist, far_dist = int(row[3]), int(row[4])
    assert 0 <= near_dist <= 8, f"Expected near-dup Hamming distance <= 8, got {near_dist}"
    assert far_dist > 8, f"Expected unrelated meme Hamming distance > 8, got {far_dist}"

    # Verify REST API /duplicates endpoint
    dup_resp = e2e.get(f"/api/v1/items/{id_a}/duplicates", params={"max_distance": 8})
    assert dup_resp.status_code == 200, dup_resp.text
    dup_body = dup_resp.json()
    assert dup_body["item_id"] == id_a
    assert dup_body["threshold"] == 8
    dup_map = {entry["item"]["id"]: entry for entry in dup_body["duplicates"]}
    assert id_a_near in dup_map, f"Expected near duplicate {id_a_near} in {dup_body}"
    assert id_b not in dup_map, f"Unrelated meme {id_b} must NOT be in duplicates"
    validators.assert_item_card(dup_map[id_a_near]["item"])
    assert 0 <= dup_map[id_a_near]["hamming_distance"] <= 8


# ---------------------------------------------------------------------------
# 5. JSONB Platform Metadata Persistence & GIN Containment Query
# ---------------------------------------------------------------------------


def test_jsonb_platform_metadata_persistence_and_gin(
    e2e: Any, export_factory: Any, validators: Any
) -> None:
    """Verify JSONB platform_metadata persists cleanly and supports @> containment."""
    ig_json = export_factory.make_instagram_saved_posts_json(
        entries=[
            {
                "title": "JSONB Metadata Verification Reel",
                "string_map_data": {
                    "Saved on": {
                        "href": "https://www.instagram.com/reel/JsonbMetaCheck01/",
                        "timestamp": 1735001111,
                    }
                },
            }
        ]
    )
    imp = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.json", ig_json, "application/json")},
        data={"source": "auto", "pace_seconds": "0"},
    )
    assert imp.status_code == 202, imp.text
    e2e.drain_worker()

    items_resp = e2e.get("/api/v1/items")
    assert items_resp.status_code == 200
    items = items_resp.json()["items"]
    assert len(items) >= 1
    item = items[0]
    validators.assert_item_card(item)
    assert isinstance(item["platform_metadata"], dict)

    # Verify JSONB storage and containment operator @> in PostgreSQL 17
    db_row = e2e.db_fetchone(
        "SELECT id::text, platform_metadata FROM items WHERE id = %s",
        (item["id"],),
    )
    assert db_row is not None
    stored_meta = db_row[1]
    assert isinstance(stored_meta, dict)
    assert stored_meta == item["platform_metadata"]

    # Execute JSONB containment probe (@> matches GIN jsonb_path_ops operator class)
    probe_json = json.dumps(stored_meta)
    matched = e2e.db_fetchone(
        "SELECT id::text FROM items WHERE id = %s AND platform_metadata @> %s::jsonb",
        (item["id"], probe_json),
    )
    assert matched is not None and matched[0] == item["id"]


# ---------------------------------------------------------------------------
# 6. Generated STORED tsvector & Trigger Sync on PATCH Tags
# ---------------------------------------------------------------------------


def test_generated_stored_tsvector_and_trigger_sync(
    e2e: Any, validators: Any
) -> None:
    """Verify STORED search_tsv generation and trigger sync when tags are PATCHed."""
    create = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Monsoon Chai Reflections",
            "text": "Barish aur garam chai ke saath purani yaadein taaza ho jaati hain",
            "media_category": "shayari",
            "user_note": "evening balcony vibe",
        },
    )
    assert create.status_code == 201, create.text
    item_id = create.json()["item"]["id"]
    e2e.wait_for_item_enriched(item_id)

    # Verify search_tsv is populated and matches both English stemmed & simple tokens
    tsv_check = e2e.db_fetchone(
        """
        SELECT
            search_tsv IS NOT NULL AND search_tsv <> ''::tsvector,
            search_tsv @@ plainto_tsquery('english', 'reflection'),
            search_tsv @@ plainto_tsquery('simple', 'barish')
        FROM items
        WHERE id = %s
        """,
        (item_id,),
    )
    assert tsv_check is not None
    assert tsv_check[0] is True, "items.search_tsv must be non-empty"
    assert tsv_check[1] is True, "English stemmed token 'reflection' should match 'Reflections'"
    assert tsv_check[2] is True, "Simple token 'barish' should match search_tsv"

    # PATCH a unique tag and verify PostgreSQL trigger automatically syncs search_tsv
    unique_tag = "mehfil_trigger_tag_xyz"
    patch_resp = e2e.patch(
        f"/api/v1/items/{item_id}",
        json={"tags": [unique_tag]},
    )
    assert patch_resp.status_code == 200, patch_resp.text

    search_resp = e2e.get("/api/v1/search", params={"q": unique_tag})
    assert search_resp.status_code == 200, search_resp.text
    search_data = search_resp.json()
    validators.assert_search_response(search_data, expected_mode="hybrid_rrf")
    hits = {row["item"]["id"]: row for row in search_data["results"]}
    assert item_id in hits, f"Expected PATCHed tag {unique_tag!r} to sync into search_tsv"
    assert (hits[item_id]["xray"]["fts_rank"] or 0) >= 1


# ---------------------------------------------------------------------------
# 7. IMMUTABLE normalize_hinglish + pg_trgm Fuzzy Search
# ---------------------------------------------------------------------------


def test_hinglish_normalization_and_fuzzy_search(
    e2e: Any, validators: Any
) -> None:
    """Verify pg_proc attributes, Hinglish/Urdu normalization rules, and fuzzy retrieval."""
    proc_row = e2e.db_fetchone(
        """
        SELECT provolatile, proisstrict, proparallel
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public' AND p.proname = 'normalize_hinglish'
        LIMIT 1
        """
    )
    assert proc_row is not None, "SQL function normalize_hinglish(text) not found"
    assert proc_row[0] == "i", f"normalize_hinglish must be IMMUTABLE (got {proc_row[0]!r})"
    assert proc_row[1] is True, "normalize_hinglish must be STRICT"
    assert proc_row[2] == "s", f"normalize_hinglish must be PARALLEL SAFE (got {proc_row[2]!r})"

    # Verify canonical equivalences directly in PostgreSQL 17
    pairs = [
        ("pyaar", "pyar"),
        ("shayari", "shairi"),
        ("intezaar", "intezar"),
        ("كتاب", "کتاب"),      # Arabic kaf (ك) -> Urdu kaf (ک)
        ("شاعري", "شاعری"),    # Arabic yeh (ي) -> Urdu yeh (ی)
        ("مھفل ه", "مھفل ہ"),  # Arabic heh (ه) -> Urdu goal heh (ہ)
    ]
    for left, right in pairs:
        norm_row = e2e.db_fetchone(
            "SELECT normalize_hinglish(%s), normalize_hinglish(%s)", (left, right)
        )
        assert norm_row is not None
        assert norm_row[0] == norm_row[1], (
            f"normalize_hinglish({left!r})={norm_row[0]!r} != "
            f"normalize_hinglish({right!r})={norm_row[1]!r}"
        )

    # End-to-end Hinglish typo search
    create = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Pyaar Shayari Intezaar",
            "text": "Tera pyaar aur tera intezaar hi meri shayari ki jaan hai",
            "media_category": "shayari",
        },
    )
    assert create.status_code == 201, create.text
    item_id = create.json()["item"]["id"]
    e2e.wait_for_item_enriched(item_id)

    search_resp = e2e.get("/api/v1/search", params={"q": "pyar shairi intezar"})
    assert search_resp.status_code == 200, search_resp.text
    data = search_resp.json()
    validators.assert_search_response(data, expected_mode="hybrid_rrf")
    assert isinstance(data["normalized_query"], str) and data["normalized_query"]
    result_ids = [r["item"]["id"] for r in data["results"]]
    assert item_id in result_ids, f"Hinglish variant query failed to retrieve {item_id}: {data}"


# ---------------------------------------------------------------------------
# 8. Single Hybrid SQL RRF Search, DB X-Ray & All 7 Filter Chips
# ---------------------------------------------------------------------------


def test_hybrid_rrf_search_xray_and_filter_chips(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Verify Hybrid RRF X-Ray metadata and all 7 PWA media filter chip contracts."""
    # Populate items across every filter chip bucket
    up_meme = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("chip_meme.png", media_factory.make_meme_png("a"), "image/png")},
        data={"title": "Office Friday Meme", "media_category": "meme"},
    )
    assert up_meme.status_code == 202
    meme_id = up_meme.json()["item_id"]

    up_gif = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("chip_gif.gif", media_factory.make_animated_gif(), "image/gif")},
        data={"title": "Clapping Reaction GIF", "media_category": "gif"},
    )
    assert up_gif.status_code == 202
    gif_id = up_gif.json()["item_id"]

    up_shayari = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Mehfil Shayari Classic",
            "text": "Dil ki mehfil mein shayari ka rang hi kuch aur hai",
            "media_category": "shayari",
        },
    )
    assert up_shayari.status_code == 201
    shayari_id = up_shayari.json()["item"]["id"]

    up_video = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("chip_clip.mp4", media_factory.make_mp4_video(), "video/mp4")},
        data={"title": "Funny Cricket Clip", "media_category": "video_clip"},
    )
    assert up_video.status_code == 202
    video_id = up_video.json()["item_id"]

    up_tune = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("chip_bgm.wav", media_factory.make_wav_audio(), "audio/wav")},
        data={"title": "LoFi Chai BGM Tune", "media_category": "bgm_tune"},
    )
    assert up_tune.status_code == 202
    tune_id = up_tune.json()["item_id"]

    e2e.drain_worker()

    # Favorite the shayari so Favorites chip has a known hit
    fav_resp = e2e.post(f"/api/v1/items/{shayari_id}/favorite", json={"is_favorite": True})
    assert fav_resp.status_code == 200 and fav_resp.json()["is_favorite"] is True

    # Hybrid RRF search + X-Ray contract
    res = e2e.get("/api/v1/search", params={"q": "shayari"})
    assert res.status_code == 200, res.text
    payload = res.json()
    validators.assert_search_response(payload, expected_mode="hybrid_rrf")
    assert any(r["item"]["id"] == shayari_id for r in payload["results"])

    # Verify all 7 filter chips
    chip_checks: list[tuple[dict[str, str], set[str] | None, bool, str]] = [
        ({}, None, False, meme_id),                                     # All
        ({"categories": "meme,image"}, {"meme", "image"}, False, meme_id),  # Memes
        ({"categories": "gif"}, {"gif"}, False, gif_id),                # GIFs
        ({"categories": "shayari"}, {"shayari"}, False, shayari_id),    # Shayaris
        ({"categories": "video_clip"}, {"video_clip"}, False, video_id),# Videos
        ({"categories": "bgm_tune,voice_clip"}, {"bgm_tune", "voice_clip"}, False, tune_id),  # Tunes
        ({"favorites_only": "true"}, None, True, shayari_id),           # Favorites
    ]
    for params, allowed_cats, must_be_fav, expected_id in chip_checks:
        chip_resp = e2e.get("/api/v1/search", params=params)
        assert chip_resp.status_code == 200, f"Chip {params} failed: {chip_resp.text}"
        chip_data = chip_resp.json()
        validators.assert_search_response(chip_data)
        returned_ids = [r["item"]["id"] for r in chip_data["results"]]
        assert expected_id in returned_ids, (
            f"Expected {expected_id} in filter chip {params}, got {returned_ids}"
        )
        for row in chip_data["results"]:
            if allowed_cats is not None:
                assert row["item"]["media_category"] in allowed_cats
            if must_be_fav:
                assert row["item"]["is_favorite"] is True


# ---------------------------------------------------------------------------
# 9. More Like This (768-dim pgvector Cosine Similarity)
# ---------------------------------------------------------------------------


def test_more_like_this_pgvector_similarity(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Verify pgvector More Like This excludes self, sorts descending, and ranks semantically."""
    s1 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Ishq aur Intezaar Shayari 1",
            "text": "Mohabbat pyaar ishq aur intezaar ki dard bhari shayari raat mein",
            "media_category": "shayari",
        },
    ).json()["item"]["id"]

    s2 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Mohabbat aur Pyaar Shayari 2",
            "text": "Pyaar mohabbat aur intezaar ki khoobsurat shayari dil se",
            "media_category": "shayari",
        },
    ).json()["item"]["id"]

    m1 = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("cat_meme.png", media_factory.make_meme_png("b"), "image/png")},
        data={
            "title": "Sarcastic Monday Programming Office Meme",
            "media_category": "meme",
            "user_note": "debugging kubernetes prod crash coffee",
        },
    ).json()["item_id"]

    e2e.drain_worker()

    resp = e2e.get(f"/api/v1/items/{s1}/similar", params={"limit": 5})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source_item_id"] == s1
    assert isinstance(body["sql_latency_ms"], (int, float)) and body["sql_latency_ms"] >= 0
    items = body["items"]
    assert len(items) >= 2
    returned_ids = [entry["item"]["id"] for entry in items]
    assert s1 not in returned_ids, "More Like This must exclude the source item itself"
    assert s2 in returned_ids

    sims = [entry["similarity"] for entry in items]
    for entry in items:
        validators.assert_item_card(entry["item"])
        assert -1.01 <= float(entry["similarity"]) <= 1.01
    assert sims == sorted(sims, reverse=True), f"Similar items not sorted descending: {sims}"

    if m1 in returned_ids:
        assert returned_ids.index(s2) < returned_ids.index(m1), (
            f"Related shayari ({s2}) should rank above unrelated meme ({m1}): {returned_ids}"
        )


# ---------------------------------------------------------------------------
# 10. Discover Similar (Giphy Fallback to internal_pgvector)
# ---------------------------------------------------------------------------


def test_discover_similar_giphy_fallback(
    e2e: Any, validators: Any
) -> None:
    """Verify Discover Similar silently falls back to internal_pgvector without GIPHY_API_KEY."""
    s1 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Funny Cat Reaction Shayari",
            "text": "Hasna muskurana aur dosti ki mehfil mein masti",
            "media_category": "shayari",
        },
    ).json()["item"]["id"]
    s2 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Dosti Mehfil Masti",
            "text": "Yaaron ke saath dosti aur masti ki shaam",
            "media_category": "shayari",
        },
    ).json()["item"]["id"]
    e2e.drain_worker()

    r_item = e2e.get(f"/api/v1/items/{s1}/discover", params={"limit": 5})
    assert r_item.status_code == 200, r_item.text
    d_item = r_item.json()
    validators.assert_discover_response(d_item, expect_fallback=True)
    assert any(entry["item"]["id"] == s2 for entry in d_item["internal_items"])

    r_query = e2e.get(
        "/api/v1/discover/similar", params={"q": "dosti mehfil masti", "limit": 5}
    )
    assert r_query.status_code == 200, r_query.text
    d_query = r_query.json()
    validators.assert_discover_response(d_query, expect_fallback=True)


# ---------------------------------------------------------------------------
# 11. PostgreSQL FOR UPDATE SKIP LOCKED Concurrency & LISTEN/NOTIFY Wakeup
# ---------------------------------------------------------------------------


def test_skip_locked_concurrent_job_claiming_and_listen_notify(e2e: Any) -> None:
    """Verify concurrent FOR UPDATE SKIP LOCKED claiming and live LISTEN/NOTIFY wakeup."""
    # Enqueue 6 distinct URL jobs (do not drain yet so all 6 remain 'queued')
    for i in range(6):
        resp = e2e.post(
            "/api/v1/ingest/url",
            json={"url": f"https://www.instagram.com/reel/SkipLockTest0{i}/"},
        )
        assert resp.status_code == 202, resp.text

    # 3 concurrent PostgreSQL transactions claiming 1 row each with SKIP LOCKED
    barrier = threading.Barrier(3)
    claimed: list[str] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def _claim_worker() -> None:
        try:
            with e2e.db_connect(autocommit=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT id::text
                        FROM ingest_jobs
                        WHERE status = 'queued'
                        ORDER BY created_at ASC, id ASC
                        LIMIT 1
                        FOR UPDATE SKIP LOCKED
                        """
                    )
                    row = cur.fetchone()
                    barrier.wait(timeout=10.0)
                    if row is not None:
                        with lock:
                            claimed.append(row[0])
                conn.rollback()
        except BaseException as exc:  # pragma: no cover - surfaced below
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=_claim_worker) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)

    assert not errors, f"Concurrent SKIP LOCKED workers hit errors: {errors}"
    assert len(claimed) == 3, f"Expected 3 claimed jobs, got {claimed}"
    assert len(set(claimed)) == 3, f"SKIP LOCKED returned duplicate job IDs: {claimed}"

    # Verify live PostgreSQL LISTEN/NOTIFY on enqueue
    discovered = e2e.discover_notify_channels()
    candidate_channels = sorted(
        set(discovered)
        | {
            "ingest_jobs",
            "ingest_queue",
            "mehfil_ingest",
            "mehfil_ingest_jobs",
            "mehfil_jobs",
            "mehfil_queue",
            "new_ingest_job",
            "job_enqueued",
        }
    )

    received: list[tuple[str, str]] = []
    ready_evt = threading.Event()
    listen_err: list[BaseException] = []

    def _listener() -> None:
        try:
            with e2e.db_connect(autocommit=True) as conn:
                with conn.cursor() as cur:
                    for ch in candidate_channels:
                        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ch):
                            cur.execute(f'LISTEN "{ch}"')
                ready_evt.set()
                for notify in conn.notifies(timeout=4.0, stop_after=1):
                    received.append((notify.channel, notify.payload))
        except BaseException as exc:  # pragma: no cover
            listen_err.append(exc)
            ready_evt.set()

    lt = threading.Thread(target=_listener)
    lt.start()
    assert ready_evt.wait(timeout=5.0), "Listener thread failed to initialize"

    enqueue_resp = e2e.post(
        "/api/v1/ingest/url",
        json={"url": "https://www.instagram.com/reel/ListenNotifyCheck99/"},
    )
    assert enqueue_resp.status_code == 202, enqueue_resp.text
    lt.join(timeout=6.0)

    assert not listen_err, f"LISTEN connection error: {listen_err}"
    assert len(received) >= 1, (
        f"Expected PostgreSQL NOTIFY upon job enqueue on channels {candidate_channels}, "
        "but received none."
    )


# ---------------------------------------------------------------------------
# 12. Direct Upload, Full Item CRUD, Favorites, Pin-Offline, Share, Collections, Tags
# ---------------------------------------------------------------------------


def test_direct_upload_and_item_crud(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Verify full item lifecycle: upload -> GET -> PATCH -> favorite/pin/shared -> collection -> DELETE."""
    up = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("crud_meme.png", media_factory.make_meme_png("a"), "image/png")},
        data={
            "title": "Hangout Starter Meme",
            "user_note": "send on Friday",
            "media_category": "meme",
        },
    )
    assert up.status_code == 202, up.text
    item_id = up.json()["item_id"]
    e2e.wait_for_item_enriched(item_id)

    # List items
    list_resp = e2e.get("/api/v1/items")
    assert list_resp.status_code == 200
    list_body = list_resp.json()
    assert list_body["total"] >= 1
    assert any(it["id"] == item_id for it in list_body["items"])

    # Item detail
    det_resp = e2e.get(f"/api/v1/items/{item_id}")
    assert det_resp.status_code == 200
    validators.assert_item_detail(det_resp.json())

    # PATCH metadata & tags
    patch_resp = e2e.patch(
        f"/api/v1/items/{item_id}",
        json={
            "title": "Hangout Legend Meme",
            "user_note": "top tier group chat drop",
            "tags": ["classic", "friends"],
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    patched = patch_resp.json()
    assert patched["title"] == "Hangout Legend Meme"
    assert patched["user_note"] == "top tier group chat drop"

    # Favorite explicit + toggle
    f1 = e2e.post(f"/api/v1/items/{item_id}/favorite", json={"is_favorite": True})
    assert f1.status_code == 200 and f1.json()["is_favorite"] is True
    f2 = e2e.post(f"/api/v1/items/{item_id}/favorite")
    assert f2.status_code == 200 and f2.json()["is_favorite"] is False
    f3 = e2e.post(f"/api/v1/items/{item_id}/favorite")
    assert f3.status_code == 200 and f3.json()["is_favorite"] is True

    # Pin-offline toggle
    p1 = e2e.post(f"/api/v1/items/{item_id}/pin-offline")
    assert p1.status_code == 200 and p1.json()["is_pinned_offline"] is True
    p2 = e2e.post(f"/api/v1/items/{item_id}/pin-offline")
    assert p2.status_code == 200 and p2.json()["is_pinned_offline"] is False

    # Share counter
    sh1 = e2e.post(f"/api/v1/items/{item_id}/shared")
    assert sh1.status_code == 200
    count_1 = sh1.json()["share_count"]
    sh2 = e2e.post(f"/api/v1/items/{item_id}/shared")
    assert sh2.status_code == 200
    assert sh2.json()["share_count"] == count_1 + 1

    # Collections & Tags
    col_resp = e2e.post("/api/v1/collections", json={"name": "Friday Squad"})
    assert col_resp.status_code in (200, 201), col_resp.text
    col_body = col_resp.json()
    col_id = col_body.get("id") or (col_body.get("collection") or {}).get("id")
    assert col_id, f"POST /api/v1/collections did not return collection id: {col_body}"

    attach_resp = e2e.post(
        f"/api/v1/collections/{col_id}/items", json={"item_id": item_id}
    )
    assert attach_resp.status_code in (200, 201, 204), attach_resp.text

    cols_list = validators.extract_list(
        e2e.get("/api/v1/collections").json(), ("collections", "items")
    )
    assert any(str(c.get("id")) == str(col_id) for c in cols_list)

    tags_list = validators.extract_list(
        e2e.get("/api/v1/tags").json(), ("tags", "items")
    )
    tag_strings = {
        str(t.get("slug") or t.get("name") or t).lower()
        if isinstance(t, dict)
        else str(t).lower()
        for t in tags_list
    }
    assert "classic" in tag_strings and "friends" in tag_strings

    # DELETE -> 204, subsequent GET -> 404
    del_resp = e2e.delete(f"/api/v1/items/{item_id}")
    assert del_resp.status_code == 204
    assert e2e.get(f"/api/v1/items/{item_id}").status_code == 404


# ---------------------------------------------------------------------------
# 13. Text Shayari Ingest (Devanagari + Hinglish UTF-8 Preservation)
# ---------------------------------------------------------------------------


def test_text_shayari_ingest(e2e: Any, validators: Any) -> None:
    """Verify text shayari creation, enrichment, and UTF-8 multi-script preservation."""
    shayari_text = "इंतज़ार की घड़ियाँ भी हसीन होती हैं — intezaar aur pyaar"
    resp = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Haseen Intezaar",
            "text": shayari_text,
            "media_category": "shayari",
            "user_note": "for late night mehfil",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["deduplicated"] is False
    validators.assert_item_card(body["item"])
    assert body["item"]["media_category"] == "shayari"

    enriched = e2e.wait_for_item_enriched(body["item"]["id"])
    validators.assert_item_detail(enriched)
    assert enriched["ai_status"] == "enriched"
    combined_text = " ".join(
        str(enriched.get(k) or "")
        for k in ("title", "original_script", "romanized_hinglish", "ocr_text", "spoken_transcript", "user_note")
    )
    assert "इंतज़ार" in combined_text, (
        f"Expected Devanagari 'इंतज़ार' preserved verbatim, got: {combined_text!r}"
    )


# ---------------------------------------------------------------------------
# 14. Web Share Target Capture Channels (URL, Text, File — Zero Mandatory Tagging)
# ---------------------------------------------------------------------------


def test_web_share_target_capture_channels(
    e2e: Any, media_factory: Any
) -> None:
    """Verify POST /api/v1/ingest/share across URL, text, and file channels with zero tags."""
    # URL channel via JSON
    r_url = e2e.post(
        "/api/v1/ingest/share",
        json={"url": "https://www.reddit.com/r/memes/comments/abc123/test_share/"},
    )
    assert r_url.status_code == 202, r_url.text
    b_url = r_url.json()
    assert b_url["detected_channel"] == "url"
    assert isinstance(b_url["job_ids"], list) and len(b_url["job_ids"]) >= 1

    # Text channel via multipart/form-data
    r_text = e2e.post(
        "/api/v1/ingest/share",
        data={"title": "Shaam", "text": "Woh shaam kuch ajeeb thi, dil ko choo gayi"},
    )
    assert r_text.status_code in (201, 202), r_text.text
    b_text = r_text.json()
    assert b_text["detected_channel"] == "text"

    # File channel via multipart/form-data with ZERO title/tags
    r_file = e2e.post(
        "/api/v1/ingest/share",
        files={"media": ("shared_meme.png", media_factory.make_meme_png("c"), "image/png")},
    )
    assert r_file.status_code == 202, r_file.text
    b_file = r_file.json()
    assert b_file["detected_channel"] == "file"
    assert isinstance(b_file["job_ids"], list) and len(b_file["job_ids"]) >= 1

    e2e.drain_worker()
    items = e2e.get("/api/v1/items").json()["items"]
    assert len(items) >= 3


# ---------------------------------------------------------------------------
# 15. URL Ingest + Mock Downloader/AI Worker Pipeline
# ---------------------------------------------------------------------------


def test_url_ingest_and_mock_worker_pipeline(
    e2e: Any, validators: Any
) -> None:
    """Verify URL ingest -> real worker subprocess -> enriched item + playable media."""
    resp = e2e.post(
        "/api/v1/ingest/url",
        json={
            "url": "https://www.instagram.com/reel/MockReel001/",
            "user_note": "hangout reel",
        },
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["deduplicated"] is False
    job_id = body["job_id"]
    assert job_id

    e2e.drain_worker(job_ids=[job_id])

    items = e2e.get("/api/v1/items").json()["items"]
    assert len(items) == 1
    item = items[0]
    validators.assert_item_card(item)
    assert item["ai_status"] == "enriched"
    assert item["media_id"] is not None
    assert item["media_url"] and item["media_url"].startswith("/api/v1/media/")

    media_resp = e2e.get(item["media_url"])
    assert media_resp.status_code == 200
    assert len(media_resp.content) > 0


# ---------------------------------------------------------------------------
# 16. Watch Inbox Auto-Ingester
# ---------------------------------------------------------------------------


def test_watch_inbox_scan_auto_ingest(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Verify watch_inbox scan ingests backdated valid files and skips on rescan."""
    e2e.drop_in_watch_inbox(
        "syncthing_meme_01.png", media_factory.make_meme_png("a"), age_seconds=20
    )

    scan_1 = e2e.post("/api/v1/watch-inbox/scan")
    assert scan_1.status_code == 200, scan_1.text
    s1 = scan_1.json()
    assert s1["scanned"] >= 1
    assert s1["enqueued"] >= 1

    e2e.drain_worker()

    items = e2e.get("/api/v1/items").json()["items"]
    assert len(items) == 1
    validators.assert_item_card(items[0])
    assert items[0]["source_channel"] == "watch_inbox"
    assert items[0]["ai_status"] == "enriched"

    # Immediate rescan must not re-enqueue the already-processed file
    scan_2 = e2e.post("/api/v1/watch-inbox/scan")
    assert scan_2.status_code == 200, scan_2.text
    assert scan_2.json()["enqueued"] == 0


# ---------------------------------------------------------------------------
# 17. Instagram JSON & Reddit CSV Official Export Backlog Importer
# ---------------------------------------------------------------------------


def test_instagram_json_and_reddit_csv_export_import(
    e2e: Any, export_factory: Any
) -> None:
    """Verify IG saved/liked JSON, Reddit saved/upvoted CSV, and URL dedup on re-import."""
    ig_saved = export_factory.make_instagram_saved_posts_json(include_mojibake=True)
    r_ig1 = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.json", ig_saved, "application/json")},
        data={"source": "auto", "pace_seconds": "0"},
    )
    assert r_ig1.status_code == 202, r_ig1.text
    b_ig1 = r_ig1.json()
    assert "instagram" in b_ig1["source_detected"].lower()
    assert b_ig1["parsed_total"] >= 2
    assert b_ig1["enqueued"] >= 2
    assert len(b_ig1["job_ids_sample"]) >= 1

    ig_liked = export_factory.make_instagram_liked_posts_json()
    r_ig2 = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("liked_posts.json", ig_liked, "application/json")},
        data={"source": "auto", "pace_seconds": "0"},
    )
    assert r_ig2.status_code == 202, r_ig2.text
    assert "instagram" in r_ig2.json()["source_detected"].lower()
    assert r_ig2.json()["enqueued"] >= 2

    # Re-upload saved_posts.json -> duplicates skipped, zero newly enqueued
    r_ig_dup = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.json", ig_saved, "application/json")},
        data={"source": "auto", "pace_seconds": "0"},
    )
    assert r_ig_dup.status_code == 202, r_ig_dup.text
    assert r_ig_dup.json()["duplicates_skipped"] >= 2
    assert r_ig_dup.json()["enqueued"] == 0

    # Reddit saved_posts.csv + upvoted_posts.csv
    rdt_saved = export_factory.make_reddit_saved_posts_csv()
    r_rd1 = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.csv", rdt_saved, "text/csv")},
        data={"source": "auto", "pace_seconds": "0"},
    )
    assert r_rd1.status_code == 202, r_rd1.text
    assert "reddit" in r_rd1.json()["source_detected"].lower()
    assert r_rd1.json()["parsed_total"] >= 2
    assert r_rd1.json()["enqueued"] >= 2

    rdt_upvoted = export_factory.make_reddit_upvoted_posts_csv(include_downvotes=False)
    r_rd2 = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("upvoted_posts.csv", rdt_upvoted, "text/csv")},
        data={"source": "auto", "pace_seconds": "0"},
    )
    assert r_rd2.status_code == 202, r_rd2.text
    assert "reddit" in r_rd2.json()["source_detected"].lower()
    assert r_rd2.json()["enqueued"] >= 2


# ---------------------------------------------------------------------------
# 18. HTTP 206 Partial Content Media Range Streaming
# ---------------------------------------------------------------------------


def test_http_206_range_streaming(e2e: Any, media_factory: Any) -> None:
    """Verify full GET (200 + immutable ETag) and partial Range GET (206 byte slice)."""
    wav_bytes = media_factory.make_wav_audio(duration_s=0.25)
    assert len(wav_bytes) >= 2048

    up = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("range_test.wav", wav_bytes, "audio/wav")},
        data={"title": "Range Streaming Audio", "media_category": "bgm_tune"},
    )
    assert up.status_code == 202, up.text
    item_id = up.json()["item_id"]
    item = e2e.wait_for_item_enriched(item_id)
    media_url = item["media_url"]
    assert media_url and media_url.startswith("/api/v1/media/")

    full_resp = e2e.get(media_url)
    assert full_resp.status_code == 200
    assert full_resp.headers.get("accept-ranges", "").lower() == "bytes"
    assert full_resp.headers.get("etag")
    cache_ctrl = full_resp.headers.get("cache-control", "").lower()
    assert "max-age=31536000" in cache_ctrl and "immutable" in cache_ctrl
    assert full_resp.headers.get("content-type")
    full_bytes = full_resp.content
    assert len(full_bytes) >= 2048

    part_resp = e2e.get(media_url, headers={"Range": "bytes=0-63"})
    assert part_resp.status_code == 206, part_resp.text
    assert len(part_resp.content) == 64
    assert part_resp.headers.get("content-range", "").startswith("bytes 0-63/")
    assert part_resp.content == full_bytes[:64]

    mid_resp = e2e.get(media_url, headers={"Range": "bytes=100-199"})
    assert mid_resp.status_code == 206
    assert len(mid_resp.content) == 100
    assert mid_resp.content == full_bytes[100:200]


# ---------------------------------------------------------------------------
# 19. Offline Pocket Deck Endpoint
# ---------------------------------------------------------------------------


def test_offline_pocket_deck_endpoint(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Verify /api/v1/pocket-deck returns favorites OR pinned-offline items only."""
    fav_id = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("fav_meme.png", media_factory.make_meme_png("a"), "image/png")},
        data={"title": "Favorite Meme", "media_category": "meme"},
    ).json()["item_id"]

    pin_id = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("pin_bgm.wav", media_factory.make_wav_audio(), "audio/wav")},
        data={"title": "Pinned BGM", "media_category": "bgm_tune"},
    ).json()["item_id"]

    plain_id = e2e.post(
        "/api/v1/ingest/text",
        json={"title": "Unpinned Plain Item", "text": "Not saved for offline"},
    ).json()["item"]["id"]

    e2e.drain_worker()

    assert e2e.post(f"/api/v1/items/{fav_id}/favorite", json={"is_favorite": True}).status_code == 200
    assert (
        e2e.post(f"/api/v1/items/{pin_id}/pin-offline", json={"is_pinned_offline": True}).status_code
        == 200
    )

    deck_resp = e2e.get("/api/v1/pocket-deck")
    assert deck_resp.status_code == 200, deck_resp.text
    deck = deck_resp.json()
    assert deck["total"] == 2
    assert isinstance(deck["total_media_bytes"], int) and deck["total_media_bytes"] > 0
    deck_ids = {it["id"] for it in deck["items"]}
    assert deck_ids == {fav_id, pin_id}
    assert plain_id not in deck_ids
    for card in deck["items"]:
        validators.assert_item_card(card)


# ---------------------------------------------------------------------------
# 20. Built PWA Manifest & Service Worker Artifacts
# ---------------------------------------------------------------------------


def test_pwa_manifest_and_service_worker_artifacts(repo_root: Path) -> None:
    """Verify compiled frontend/dist PWA manifest (Share Target v2) and sw.js."""
    dist_dir = repo_root / "frontend" / "dist"
    index_html = dist_dir / "index.html"
    manifest_path = dist_dir / "manifest.webmanifest"
    sw_path = dist_dir / "sw.js"

    assert index_html.is_file(), f"Missing built PWA entry: {index_html}"
    assert manifest_path.is_file(), f"Missing built PWA manifest: {manifest_path}"
    assert sw_path.is_file(), f"Missing compiled Service Worker: {sw_path}"

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest.get("name") or manifest.get("short_name")
    assert manifest.get("display") in ("standalone", "minimal-ui", "fullscreen")
    assert manifest.get("start_url")
    assert isinstance(manifest.get("icons"), list) and len(manifest["icons"]) >= 1

    st = manifest.get("share_target")
    assert isinstance(st, dict), f"manifest.webmanifest missing share_target: {manifest}"
    assert st.get("action") == "/share-target"
    assert str(st.get("method", "")).upper() == "POST"
    assert st.get("enctype") == "multipart/form-data"
    params = st.get("params", {})
    assert params.get("title") == "title"
    assert params.get("text") == "text"
    assert params.get("url") == "url"
    files_spec = params.get("files", [])
    assert isinstance(files_spec, list) and len(files_spec) >= 1
    media_entry = next((f for f in files_spec if f.get("name") == "media"), None)
    assert media_entry is not None, f"share_target.params.files missing 'media': {files_spec}"
    accept_set = set(media_entry.get("accept", []))
    for mime_glob in ("image/*", "video/*", "audio/*"):
        assert mime_glob in accept_set, f"Missing {mime_glob} in share_target accept: {accept_set}"

    sw_code = sw_path.read_text(encoding="utf-8")
    assert len(sw_code) > 200
    assert "/share-target" in sw_code
    assert "/api/v1/ingest/share" in sw_code
    assert "self.__WB_MANIFEST" not in sw_code, (
        "Unreplaced self.__WB_MANIFEST token found in compiled frontend/dist/sw.js"
    )


# ---------------------------------------------------------------------------
# 21. Docker Compose Packaging, Docs & Repo Hygiene
# ---------------------------------------------------------------------------


def test_packaging_and_repo_hygiene(repo_root: Path) -> None:
    """Verify docker compose config, .env.example, nginx.conf, README, DB internals doc & .gitignore."""
    compose_file = repo_root / "docker-compose.yml"
    assert compose_file.is_file(), f"Missing {compose_file}"

    proc = subprocess.run(
        ["docker", "compose", "config", "--format", "json"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"docker compose config failed:\n{proc.stderr}"
    cfg = json.loads(proc.stdout)
    services = cfg.get("services", {})
    assert set(services.keys()) == {"db", "api", "worker", "frontend"}, (
        f"Expected 4 services {{db, api, worker, frontend}}, got {set(services.keys())}"
    )
    assert services["db"].get("image") == "pgvector/pgvector:pg17"

    # .env.example
    env_example = repo_root / ".env.example"
    assert env_example.is_file()
    env_text = env_example.read_text(encoding="utf-8")
    for var in (
        "AI_PROVIDER",
        "DOWNLOADER_MODE",
        "STORAGE_BACKEND",
        "GIPHY_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "WATCH_INBOX_DIR",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB",
    ):
        assert var in env_text, f".env.example missing documented variable {var}"

    # frontend/nginx.conf reverse proxy
    nginx_conf = repo_root / "frontend" / "nginx.conf"
    assert nginx_conf.is_file()
    nginx_text = nginx_conf.read_text(encoding="utf-8")
    assert "/api/" in nginx_text and "api:8000" in nginx_text

    # README.md covering WSL2, Syncthing, Tailscale HTTPS
    readme = repo_root / "README.md"
    assert readme.is_file()
    readme_lower = readme.read_text(encoding="utf-8").lower()
    for topic in ("wsl", "syncthing", "tailscale"):
        assert topic in readme_lower, f"README.md missing documentation for {topic}"

    # docs/DATABASE_INTERNALS.md
    db_doc = repo_root / "docs" / "DATABASE_INTERNALS.md"
    assert db_doc.is_file()
    db_doc_text = db_doc.read_text(encoding="utf-8")
    assert len(db_doc_text) >= 1500
    for keyword in ("pgvector", "pg_trgm", "normalize_hinglish", "SKIP LOCKED", "bit_count"):
        assert keyword.lower() in db_doc_text.lower(), (
            f"docs/DATABASE_INTERNALS.md missing {keyword!r}"
        )
    for mig in ("001", "002", "003", "004", "005"):
        assert mig in db_doc_text, f"docs/DATABASE_INTERNALS.md missing migration {mig} reference"

    # .gitignore
    gitignore = repo_root / ".gitignore"
    assert gitignore.is_file()
    gi_lines = [line.strip() for line in gitignore.read_text(encoding="utf-8").splitlines()]
    for pattern in (".agents", ".env", ".venv", "node_modules", "dist", "data", "watch_inbox"):
        assert any(pattern in line and not line.startswith("#") for line in gi_lines), (
            f".gitignore missing exclusion for {pattern!r}"
        )
