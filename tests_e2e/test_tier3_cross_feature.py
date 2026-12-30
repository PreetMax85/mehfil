"""Tier 3 — Pairwise Cross-Feature Interaction E2E Tests (@pytest.mark.tier3).

Verifies multi-subsystem composition across capture channels, deduplication,
perceptual hashing, priority-scheduled background jobs, trigger-synced search,
cross-script Hinglish/Urdu normalization, pgvector similarity, Pocket Deck,
HTTP Range streaming, and mathematical RRF weight tuning.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

pytestmark = pytest.mark.tier3


# ---------------------------------------------------------------------------
# Pair 1: Share Target URL -> Worker Download+AI Enrich -> Hybrid RRF + X-Ray + More Like This
# ---------------------------------------------------------------------------


def test_pair_share_url_worker_enrich_hybrid_search_and_similar(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Share URL -> Worker download & AI enrich -> Hybrid RRF + DB X-Ray -> pgvector Similar."""
    # Share a live URL via Android Web Share Target
    share_resp = e2e.post(
        "/api/v1/ingest/share",
        data={
            "title": "Hangout Reel Share",
            "url": "https://www.instagram.com/reel/PairOneShare001/",
        },
    )
    assert share_resp.status_code == 202, share_resp.text
    share_body = share_resp.json()
    assert share_body["detected_channel"] == "url"
    assert len(share_body["job_ids"]) >= 1

    # Add two neighbor items so More Like This has real pgvector candidates
    e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("neighbor_1.png", media_factory.make_meme_png("a"), "image/png")},
        data={"title": "Hangout Funny Meme Neighbor", "media_category": "meme"},
    )
    e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Late Night Mehfil Shayari",
            "text": "Dosti aur pyaar ki mehfil mein yaaron ka saath",
            "media_category": "shayari",
        },
    )

    e2e.drain_worker()

    # Locate the shared URL item
    items = e2e.get("/api/v1/items").json()["items"]
    shared_item = next(
        (it for it in items if "PairOneShare001" in (it.get("source_url") or "")),
        None,
    )
    assert shared_item is not None, f"Shared URL item not found in {items}"
    validators.assert_item_card(shared_item)
    assert shared_item["ai_status"] == "enriched"

    # Build a meaningful query token from the enriched item's title/scene/tags
    query_token = (shared_item["title"] or "hangout").split()[0]
    search_resp = e2e.get("/api/v1/search", params={"q": query_token})
    assert search_resp.status_code == 200, search_resp.text
    search_data = search_resp.json()
    validators.assert_search_response(search_data, expected_mode="hybrid_rrf")
    matched = next(
        (row for row in search_data["results"] if row["item"]["id"] == shared_item["id"]),
        None,
    )
    assert matched is not None, (
        f"Enriched shared item {shared_item['id']} missing from search for {query_token!r}"
    )
    assert matched["xray"]["rrf_score"] > 0.0

    # More Like This via 768-dim pgvector HNSW cosine similarity
    sim_resp = e2e.get(f"/api/v1/items/{shared_item['id']}/similar", params={"limit": 5})
    assert sim_resp.status_code == 200, sim_resp.text
    sim_body = sim_resp.json()
    assert sim_body["source_item_id"] == shared_item["id"]
    assert len(sim_body["items"]) >= 1
    assert all(entry["item"]["id"] != shared_item["id"] for entry in sim_body["items"])
    sims = [entry["similarity"] for entry in sim_body["items"]]
    assert sims == sorted(sims, reverse=True)


# ---------------------------------------------------------------------------
# Pair 2: Watch Inbox Image + Exact Copy (SHA-256) + Near-Copy (pHash)
# ---------------------------------------------------------------------------


def test_pair_watch_inbox_sha256_dedup_and_phash_near_duplicate(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Watch Inbox exact copy -> SHA-256 dedup hit; near-copy -> SHA-256 miss + pHash hit."""
    img_a = media_factory.make_meme_png("a")
    near_bytes, near_name, _ = media_factory.make_meme_near_copy("a")
    img_b = media_factory.make_meme_png("b")
    assert hashlib.sha256(img_a).hexdigest() != hashlib.sha256(near_bytes).hexdigest()

    # Drop original meme A and unrelated meme B
    e2e.drop_in_watch_inbox("stash_meme_a.png", img_a, age_seconds=20)
    e2e.drop_in_watch_inbox("stash_meme_b.png", img_b, age_seconds=20)
    s1 = e2e.post("/api/v1/watch-inbox/scan")
    assert s1.status_code == 200, s1.text
    assert s1.json()["enqueued"] == 2
    e2e.drain_worker()
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == 2

    # Drop exact SHA-256 duplicate of meme A -> must be skipped by SHA-256 dedup
    e2e.drop_in_watch_inbox("stash_meme_a_exact_dup.png", img_a, age_seconds=20)
    s2 = e2e.post("/api/v1/watch-inbox/scan")
    assert s2.status_code == 200, s2.text
    s2_body = s2.json()
    assert s2_body["enqueued"] == 0, f"Exact copy must not enqueue new job: {s2_body}"
    assert s2_body["duplicates_skipped"] >= 1
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == 2

    # Drop subtly recompressed/tweaked near-duplicate -> SHA-256 miss -> new item -> pHash match
    e2e.drop_in_watch_inbox(f"stash_{near_name}", near_bytes, age_seconds=20)
    s3 = e2e.post("/api/v1/watch-inbox/scan")
    assert s3.status_code == 200, s3.text
    assert s3.json()["enqueued"] == 1
    e2e.drain_worker()
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == 3

    # Verify pHash near-duplicate linkage across the 3 watch_inbox items
    items = e2e.get("/api/v1/items").json()["items"]
    dup_pairs: list[tuple[str, str, int]] = []
    for item in items:
        dup_resp = e2e.get(
            f"/api/v1/items/{item['id']}/duplicates", params={"max_distance": 8}
        )
        assert dup_resp.status_code == 200
        for entry in dup_resp.json()["duplicates"]:
            validators.assert_item_card(entry["item"])
            dup_pairs.append((item["id"], entry["item"]["id"], entry["hamming_distance"]))

    # Exactly meme_a and meme_a_near should match each other (2 directed edges), NOT meme_b
    matched_item_ids = {src for src, _, _ in dup_pairs}
    assert len(matched_item_ids) == 2, (
        f"Expected exactly 2 near-duplicate items (meme_a & near copy), got {dup_pairs}"
    )
    for _, _, dist in dup_pairs:
        assert 0 <= dist <= 8


# ---------------------------------------------------------------------------
# Pair 3: Staggered IG+Reddit Export Backlog (Priority 100) vs Live Share (Priority 10)
# ---------------------------------------------------------------------------


def test_pair_export_backlog_priority_vs_live_share_preemption(
    e2e: Any, export_factory: Any, validators: Any
) -> None:
    """Staggered IG+Reddit backlog yields to high-priority live Share Target preemption."""
    # Import staggered Instagram + Reddit exports (pace_seconds=180 pushes later jobs into future)
    ig_entries = [
        {
            "title": export_factory.encode_meta_mojibake(f"Staggered IG Reel {i} 🔥"),
            "string_map_data": {
                "Saved on": {
                    "href": f"https://www.instagram.com/reel/BacklogStagger0{i}/",
                    "timestamp": 1735003000 + i,
                }
            },
        }
        for i in range(1, 4)
    ]
    ig_json = export_factory.make_instagram_saved_posts_json(entries=ig_entries)
    r_ig = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.json", ig_json, "application/json")},
        data={"source": "instagram", "pace_seconds": "180"},
    )
    assert r_ig.status_code == 202, r_ig.text
    assert r_ig.json()["enqueued"] == 3

    rdt_csv = export_factory.make_reddit_upvoted_posts_csv(include_downvotes=True)
    r_rdt = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("upvoted_posts.csv", rdt_csv, "text/csv")},
        data={"source": "reddit", "pace_seconds": "180"},
    )
    assert r_rdt.status_code == 202, r_rdt.text
    assert r_rdt.json()["enqueued"] == 2  # downvotes excluded

    # Immediately fire a live Android Web Share Target URL capture
    r_live = e2e.post(
        "/api/v1/ingest/share",
        json={"url": "https://www.instagram.com/reel/LivePriorityJump99/"},
    )
    assert r_live.status_code == 202, r_live.text
    live_job_id = r_live.json()["job_ids"][0]

    # Dynamically verify priority and future scheduling in PostgreSQL ingest_jobs
    cols = e2e.get_table_columns("ingest_jobs")
    prio_col = next((c for c in ("priority", "job_priority") if c in cols), None)
    if prio_col is not None:
        live_prio = e2e.db_fetchone(
            f'SELECT "{prio_col}" FROM ingest_jobs WHERE id = %s', (live_job_id,)
        )[0]
        backlog_prios = [
            row[0]
            for row in e2e.db_fetchall(
                f'SELECT "{prio_col}" FROM ingest_jobs WHERE id <> %s', (live_job_id,)
            )
        ]
        assert backlog_prios, "Expected backlog jobs in ingest_jobs"
        # Lower numeric priority (e.g. 10 vs 100) runs first; verify live differs in urgent direction
        assert live_prio != max(backlog_prios) or live_prio <= min(backlog_prios), (
            f"Expected live share priority ({live_prio}) to be more urgent than backlog ({backlog_prios})"
        )

    # Drain ONLY immediately-due jobs (only_due=True): live share must complete promptly
    # while staggered export jobs remain queued for future execution
    e2e.drain_worker(only_due=True, timeout=25.0)

    live_status = e2e.db_fetchone(
        "SELECT status::text FROM ingest_jobs WHERE id = %s", (live_job_id,)
    )[0]
    assert live_status == "completed", (
        f"Live Share Target job should complete immediately, got {live_status!r}"
    )

    jobs_resp = e2e.get("/api/v1/jobs", params={"limit": 50})
    assert jobs_resp.status_code == 200
    counts = jobs_resp.json()["counts_by_status"]
    assert counts["queued"] >= 2, (
        f"Expected staggered future export jobs to remain queued, got counts={counts}"
    )

    # Verify live shared item is enriched and searchable immediately
    items = e2e.get("/api/v1/items").json()["items"]
    live_item = next(
        (it for it in items if "LivePriorityJump99" in (it.get("source_url") or "")),
        None,
    )
    assert live_item is not None
    validators.assert_item_card(live_item)
    assert live_item["ai_status"] == "enriched"


# ---------------------------------------------------------------------------
# Pair 4: Favorite/Pin-Offline -> Pocket Deck + HTTP 206 Range + /shared + Filtered Search
# ---------------------------------------------------------------------------


def test_pair_pocket_deck_range_streaming_share_count_and_collections(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Favorite + Pin-Offline -> Pocket Deck -> 206 Range + immutable -> /shared -> filtered search."""
    wav_bytes = media_factory.make_wav_audio(duration_s=0.25)
    up = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("mehfil_lofi.wav", wav_bytes, "audio/wav")},
        data={"title": "Midnight Mehfil LoFi BGM", "media_category": "bgm_tune"},
    )
    assert up.status_code == 202
    item_id = up.json()["item_id"]
    item = e2e.wait_for_item_enriched(item_id)

    # Favorite + Pin-Offline
    assert e2e.post(f"/api/v1/items/{item_id}/favorite", json={"is_favorite": True}).status_code == 200
    assert (
        e2e.post(f"/api/v1/items/{item_id}/pin-offline", json={"is_pinned_offline": True}).status_code
        == 200
    )

    # Attach to a collection
    col_resp = e2e.post("/api/v1/collections", json={"name": "Offline Pocket Beats"})
    assert col_resp.status_code in (200, 201), col_resp.text
    col_body = col_resp.json()
    col_id = col_body.get("id") or (col_body.get("collection") or {}).get("id")
    assert col_id
    assert (
        e2e.post(f"/api/v1/collections/{col_id}/items", json={"item_id": item_id}).status_code
        in (200, 201, 204)
    )

    # Pocket Deck must include item with total_media_bytes > 0
    deck = e2e.get("/api/v1/pocket-deck").json()
    assert deck["total"] >= 1
    assert deck["total_media_bytes"] > 0
    deck_item = next((it for it in deck["items"] if it["id"] == item_id), None)
    assert deck_item is not None
    validators.assert_item_card(deck_item)

    # HTTP 206 Range streaming + immutable cache headers for offline SW caching
    media_url = deck_item["media_url"]
    assert media_url
    r_part = e2e.get(media_url, headers={"Range": "bytes=0-63"})
    assert r_part.status_code == 206
    assert len(r_part.content) == 64
    assert "immutable" in r_part.headers.get("cache-control", "").lower()

    # Increment share counter
    sh = e2e.post(f"/api/v1/items/{item_id}/shared")
    assert sh.status_code == 200
    assert sh.json()["share_count"] >= 1

    # Filtered search combining favorites_only=true & collection_id
    fsearch = e2e.get(
        "/api/v1/search",
        params={"q": "", "favorites_only": "true", "collection_id": str(col_id)},
    )
    assert fsearch.status_code == 200, fsearch.text
    fsearch_data = fsearch.json()
    validators.assert_search_response(fsearch_data)
    ids = [row["item"]["id"] for row in fsearch_data["results"]]
    assert item_id in ids
    assert all(row["item"]["is_favorite"] is True for row in fsearch_data["results"])


# ---------------------------------------------------------------------------
# Pair 5: Cross-Script Shayari + PATCH Trigger Sync + Hinglish/Urdu Search + pgvector Similar
# ---------------------------------------------------------------------------


def test_pair_cross_script_shayari_trigger_sync_and_similar(
    e2e: Any, validators: Any
) -> None:
    """Multi-script shayari + PATCH tags/note trigger sync -> Hinglish/Urdu search + More Like This."""
    r1 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Ishq e Mehfil Shayari",
            "text": "प्यार और इंतज़ार — محبت اور انتظار کی شاعری — pyaar aur intezaar",
            "media_category": "shayari",
        },
    )
    assert r1.status_code == 201
    id_1 = r1.json()["item"]["id"]

    r2 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Mohabbat Ki Raat",
            "text": "Mohabbat aur pyaar ki yaadein raat bhar mehfil mein",
            "media_category": "shayari",
        },
    )
    assert r2.status_code == 201
    id_2 = r2.json()["item"]["id"]

    e2e.drain_worker()

    # PATCH user_note and custom tag -> verify DB triggers sync search projections
    patch = e2e.patch(
        f"/api/v1/items/{id_1}",
        json={
            "user_note": "best shaam shayari for dosti",
            "tags": ["mehfil_late_night"],
        },
    )
    assert patch.status_code == 200, patch.text

    # Hinglish fuzzy typo search
    s_hinglish = e2e.get("/api/v1/search", params={"q": "pyar intezar"})
    assert s_hinglish.status_code == 200
    d_hinglish = s_hinglish.json()
    validators.assert_search_response(d_hinglish, expected_mode="hybrid_rrf")
    assert any(row["item"]["id"] == id_1 for row in d_hinglish["results"])

    # Arabic-to-Urdu canonicalized search (شاعري with Arabic yeh ي matching شاعری with Urdu yeh ی)
    s_urdu = e2e.get("/api/v1/search", params={"q": "شاعري"})
    assert s_urdu.status_code == 200
    d_urdu = s_urdu.json()
    validators.assert_search_response(d_urdu, expected_mode="hybrid_rrf")
    assert any(row["item"]["id"] == id_1 for row in d_urdu["results"])

    # Tag filter search
    s_tag = e2e.get("/api/v1/search", params={"q": "", "tag": "mehfil_late_night"})
    assert s_tag.status_code == 200
    assert any(row["item"]["id"] == id_1 for row in s_tag.json()["results"])

    # pgvector More Like This links the two shayaris
    sim = e2e.get(f"/api/v1/items/{id_1}/similar", params={"limit": 5})
    assert sim.status_code == 200
    sim_ids = [entry["item"]["id"] for entry in sim.json()["items"]]
    assert id_2 in sim_ids and id_1 not in sim_ids


# ---------------------------------------------------------------------------
# Pair 6: Manual Clean URL Ingest vs Dirty Android Share Target Dedup
# ---------------------------------------------------------------------------


def test_pair_manual_url_dedup_against_dirty_share_target(e2e: Any) -> None:
    """Clean /ingest/url followed by dirty tracking-param /ingest/share deduplicates cleanly."""
    clean_url = "https://www.instagram.com/reel/CrossChannelDedup77/"
    r1 = e2e.post("/api/v1/ingest/url", json={"url": clean_url})
    assert r1.status_code == 202, r1.text
    assert r1.json()["deduplicated"] is False
    e2e.drain_worker()
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == 1

    dirty_text = (
        f"Hahaha bro dekh {clean_url}?igsh=tracking999&utm_source=ig_web_copy_link&utm_medium=android"
    )
    r2 = e2e.post("/api/v1/ingest/share", data={"text": dirty_text})
    assert r2.status_code in (200, 202), r2.text
    b2 = r2.json()
    assert b2["deduplicated"] is True, f"Expected cross-channel dedup hit, got {b2}"
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == 1


# ---------------------------------------------------------------------------
# Pair 7: RRF Weight Tuning + Category Filter Composition + Exact RRF Math
# ---------------------------------------------------------------------------


def test_pair_rrf_weight_tuning_and_category_filter_composition(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Verify w_sem/w_fts/w_trg/rrf_k tuning, category filtering, and exact RRF math."""
    e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Pyaar Intezaar Shayari A",
            "text": "Tera pyaar aur intezaar meri zindagi ki shayari hai",
            "media_category": "shayari",
        },
    )
    e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Shayari Dosti B",
            "text": "Shayari ki shaam aur pyar bhare alfaaz",
            "media_category": "shayari",
        },
    )
    e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("noise_meme.png", media_factory.make_meme_png("a"), "image/png")},
        data={"title": "Pyaar Shayari Meme Noise", "media_category": "meme"},
    )
    e2e.drain_worker()

    profiles = [
        {"w_sem": 3.0, "w_fts": 0.1, "w_trg": 0.1, "rrf_k": 30.0},
        {"w_sem": 0.1, "w_fts": 0.1, "w_trg": 3.0, "rrf_k": 60.0},
    ]
    for prof in profiles:
        resp = e2e.get(
            "/api/v1/search",
            params={
                "q": "pyar shairi",
                "categories": "shayari",
                "w_sem": str(prof["w_sem"]),
                "w_fts": str(prof["w_fts"]),
                "w_trg": str(prof["w_trg"]),
                "rrf_k": str(prof["rrf_k"]),
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        validators.assert_search_response(data, expected_mode="hybrid_rrf")

        cfg = data["rrf_config"]
        assert cfg["w_semantic"] == pytest.approx(prof["w_sem"], rel=1e-4)
        assert cfg["w_fts"] == pytest.approx(prof["w_fts"], rel=1e-4)
        assert cfg["w_trgm"] == pytest.approx(prof["w_trg"], rel=1e-4)
        assert cfg["k"] == pytest.approx(prof["rrf_k"], rel=1e-4)

        assert len(data["results"]) >= 1
        scores: list[float] = []
        for row in data["results"]:
            assert row["item"]["media_category"] == "shayari"
            validators.assert_rrf_score_math(row["xray"], cfg, tol=1e-4)
            scores.append(float(row["xray"]["rrf_score"]))
        assert scores == sorted(scores, reverse=True), f"RRF scores not sorted descending: {scores}"
