"""Tier 4 — End-to-End Realistic User Scenario Tests (@pytest.mark.tier4).

Exercises the 5 complete, multi-feature user workflows specified in
``TEST_INFRA.md`` against real PostgreSQL 17, FastAPI, worker subprocesses,
Watch Inbox filesystem boundaries, built PWA artifacts, and Docker Compose.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import time
from typing import Any

import pytest

pytestmark = pytest.mark.tier4


# ---------------------------------------------------------------------------
# Scenario 1 — "5-Second Hangout Retrieval"
# ---------------------------------------------------------------------------


def test_scenario_1_five_second_hangout_retrieval(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Multi-step search -> chip filter -> 206 playback -> similar -> share -> X-Ray in <5.0s."""
    # Setup: populate vault across memes, GIFs, shayaris, videos, and BGM tunes
    r_meme = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("hangout_meme.png", media_factory.make_meme_png("a"), "image/png")},
        data={"title": "Hangout Inside Joke Meme", "media_category": "meme"},
    )
    assert r_meme.status_code == 202

    r_gif = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("hangout_gif.gif", media_factory.make_animated_gif(), "image/gif")},
        data={"title": "Mic Drop Reaction GIF", "media_category": "gif"},
    )
    assert r_gif.status_code == 202

    r_shayari_1 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Pyaar Shayari Classic",
            "text": "Tera pyaar aur meri shayari is mehfil ki jaan hai",
            "media_category": "shayari",
        },
    )
    assert r_shayari_1.status_code == 201
    shayari_1_id = r_shayari_1.json()["item"]["id"]

    r_shayari_2 = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Mohabbat Shayari Encore",
            "text": "Mohabbat aur pyaar ki shayari shaam ko aur haseen bana deti hai",
            "media_category": "shayari",
        },
    )
    assert r_shayari_2.status_code == 201

    r_video = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("hangout_video.mp4", media_factory.make_mp4_video(), "video/mp4")},
        data={"title": "Weekend Trip Video Clip", "media_category": "video_clip"},
    )
    assert r_video.status_code == 202
    video_id = r_video.json()["item_id"]

    r_tune = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("hangout_bgm.wav", media_factory.make_wav_audio(), "audio/wav")},
        data={"title": "Acoustic Mehfil BGM Tune", "media_category": "bgm_tune"},
    )
    assert r_tune.status_code == 202

    e2e.drain_worker()
    video_detail = e2e.get(f"/api/v1/items/{video_id}").json()
    media_url = video_detail["media_url"]
    assert media_url

    # Timed 5-second hangout flow
    t_start = time.monotonic()

    # 1. Hinglish typo search
    s_resp = e2e.get("/api/v1/search", params={"q": "pyar shairi"})
    assert s_resp.status_code == 200, s_resp.text
    s_data = s_resp.json()
    validators.assert_search_response(s_data, expected_mode="hybrid_rrf")
    assert len(s_data["results"]) >= 1
    assert s_data["sql_latency_ms"] < 500.0
    assert any(r["item"]["id"] == shayari_1_id for r in s_data["results"])

    # 2. Tap filter chips: Memes, GIFs, Tunes
    for params, expected_cats in (
        ({"categories": "meme,image"}, {"meme", "image"}),
        ({"categories": "gif"}, {"gif"}),
        ({"categories": "bgm_tune,voice_clip"}, {"bgm_tune", "voice_clip"}),
    ):
        c_resp = e2e.get("/api/v1/search", params=params)
        assert c_resp.status_code == 200
        c_rows = c_resp.json()["results"]
        assert len(c_rows) >= 1
        assert all(row["item"]["media_category"] in expected_cats for row in c_rows)

    # 3. Inline HTTP 206 Range playback
    play_resp = e2e.get(media_url, headers={"Range": "bytes=0-511"})
    assert play_resp.status_code == 206
    assert len(play_resp.content) == 512

    # 4. Open "More Like This" via pgvector
    sim_resp = e2e.get(f"/api/v1/items/{shayari_1_id}/similar", params={"limit": 5})
    assert sim_resp.status_code == 200
    sim_items = sim_resp.json()["items"]
    assert len(sim_items) >= 1
    assert all(entry["item"]["id"] != shayari_1_id for entry in sim_items)

    # 5. 1-tap Share counter increment
    share_resp = e2e.post(f"/api/v1/items/{shayari_1_id}/shared")
    assert share_resp.status_code == 200
    assert share_resp.json()["share_count"] == 1

    # 6. Verify DB X-Ray fields on search response
    assert isinstance(s_data["normalized_query"], str) and s_data["normalized_query"]
    assert s_data["rrf_config"]["k"] > 0
    assert s_data["results"][0]["xray"]["rrf_score"] > 0.0

    elapsed = time.monotonic() - t_start
    assert elapsed < 5.0, (
        f"5-second hangout flow exceeded latency budget: {elapsed:.3f}s (limit: 5.0s)"
    )


# ---------------------------------------------------------------------------
# Scenario 2 — "Syncthing Android Meme Stash Sync & Dedup"
# ---------------------------------------------------------------------------


def test_scenario_2_syncthing_android_meme_stash_sync_and_dedup(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Syncthing temp/corrupt filtering -> exact SHA-256 dedup -> pHash near-dup linkage."""
    meme_1 = media_factory.make_meme_png("a")
    meme_2 = media_factory.make_meme_png("b")
    meme_1_near, near_filename, _ = media_factory.make_meme_near_copy("a")

    # Step 1: Active Syncthing sync containing temp files, zero-byte corrupt file, & 2 valid memes
    e2e.drop_in_watch_inbox(".syncthing.fresh.png.tmp", meme_1, age_seconds=20)
    e2e.drop_in_watch_inbox("~syncthing~pending.mp4.tmp", media_factory.make_mp4_video(), age_seconds=20)
    e2e.drop_in_watch_inbox("broken.png", b"", age_seconds=20)
    e2e.drop_in_watch_inbox("hangout_meme_1.png", meme_1, age_seconds=20)
    e2e.drop_in_watch_inbox("hangout_meme_2.png", meme_2, age_seconds=20)

    # Step 2: Scan & drain worker
    scan_1 = e2e.post("/api/v1/watch-inbox/scan")
    assert scan_1.status_code == 200, scan_1.text
    s1 = scan_1.json()
    assert s1["enqueued"] == 2, f"Expected exactly 2 valid memes enqueued, got {s1}"
    assert s1["ignored"] >= 3, f"Expected >=3 temp/zero-byte files ignored, got {s1}"
    e2e.drain_worker()
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == 2

    # Step 3: Exact Android gallery copy + WhatsApp-recompressed near-duplicate arrive
    e2e.drop_in_watch_inbox("hangout_meme_1_dup.png", meme_1, age_seconds=20)
    e2e.drop_in_watch_inbox(f"hangout_meme_1_whatsapp_{near_filename}", meme_1_near, age_seconds=20)

    # Step 4: Rescan -> exact copy skipped via SHA-256, near-duplicate ingested
    scan_2 = e2e.post("/api/v1/watch-inbox/scan")
    assert scan_2.status_code == 200, scan_2.text
    s2 = scan_2.json()
    assert s2["duplicates_skipped"] >= 1, f"Expected exact copy skipped: {s2}"
    assert s2["enqueued"] == 1, f"Expected only near-duplicate enqueued: {s2}"
    e2e.drain_worker()

    # Step 5: Verify pHash near-duplicate linkage flags meme_1 <-> whatsapp copy, NOT meme_2
    items = e2e.get("/api/v1/items").json()["items"]
    assert len(items) == 3
    near_matches: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        validators.assert_item_card(item)
        d_resp = e2e.get(f"/api/v1/items/{item['id']}/duplicates", params={"max_distance": 8})
        assert d_resp.status_code == 200
        near_matches[item["id"]] = d_resp.json()["duplicates"]

    items_with_dups = [iid for iid, dups in near_matches.items() if len(dups) >= 1]
    items_without_dups = [iid for iid, dups in near_matches.items() if len(dups) == 0]
    assert len(items_with_dups) == 2, (
        f"Expected meme_1 and whatsapp near-copy to link exclusively, got {near_matches}"
    )
    assert len(items_without_dups) == 1, (
        f"Expected unrelated meme_2 to have 0 near-duplicates, got {near_matches}"
    )
    for iid in items_with_dups:
        for entry in near_matches[iid]:
            assert 0 <= entry["hamming_distance"] <= 8

    # Step 6: Telemetry on /jobs and exact item count on /stats
    jobs_body = e2e.get("/api/v1/jobs").json()
    assert "watch_inbox" in jobs_body
    wi = jobs_body["watch_inbox"]
    assert "dir" in wi and "processed_total" in wi

    stats = e2e.get("/api/v1/stats").json()
    assert stats["total_items"] == 3


# ---------------------------------------------------------------------------
# Scenario 3 — "Instagram + Reddit Backlog Migration with Live Share Interruption"
# ---------------------------------------------------------------------------


def test_scenario_3_backlog_migration_with_live_share_interruption(
    e2e: Any, media_factory: Any, export_factory: Any, validators: Any
) -> None:
    """Staggered IG+Reddit backlog + live Android shares + cancel + dead_letter retry."""
    # Step 1: Import Instagram JSON (Meta mojibake + 1 internal duplicate URL) & Reddit CSV (up + down)
    ig_bytes = export_factory.make_instagram_saved_posts_json(
        include_mojibake=True, include_duplicate=True
    )
    r_ig = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.json", ig_bytes, "application/json")},
        data={"source": "auto", "pace_seconds": "90"},
    )
    assert r_ig.status_code == 202, r_ig.text
    ig_body = r_ig.json()
    assert "instagram" in ig_body["source_detected"].lower()
    assert ig_body["enqueued"] == 2
    assert ig_body["duplicates_skipped"] >= 1

    rdt_bytes = export_factory.make_reddit_upvoted_posts_csv(include_downvotes=True)
    r_rdt = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("upvoted_posts.csv", rdt_bytes, "text/csv")},
        data={"source": "auto", "pace_seconds": "90"},
    )
    assert r_rdt.status_code == 202, r_rdt.text
    rdt_body = r_rdt.json()
    assert "reddit" in rdt_body["source_detected"].lower()
    assert rdt_body["enqueued"] == 2

    # Step 2: Interrupt immediately with 2 live Android Web Share Target captures (zero tags)
    r_live_url = e2e.post(
        "/api/v1/ingest/share",
        data={
            "text": (
                "Watch this right now! "
                "https://www.instagram.com/reel/LiveInterrupt01/?igsh=xyz789&utm_source=ig_share"
            )
        },
    )
    r_live_file = e2e.post(
        "/api/v1/ingest/share",
        files={"media": ("live_photo.png", media_factory.make_meme_png("c"), "image/png")},
    )

    # Step 3: Both live shares accepted immediately with 202
    assert r_live_url.status_code == 202, r_live_url.text
    assert r_live_file.status_code == 202, r_live_file.text
    live_job_ids = r_live_url.json()["job_ids"] + r_live_file.json()["job_ids"]
    assert len(live_job_ids) >= 2

    # Step 4: Inspect /jobs, cancel 1 queued backlog job, and simulate+retry 1 dead_letter job
    jobs_resp = e2e.get("/api/v1/jobs", params={"limit": 100})
    assert jobs_resp.status_code == 200
    all_jobs = jobs_resp.json()["jobs"]
    backlog_jobs = [j for j in all_jobs if str(j["id"]) not in set(live_job_ids)]
    assert len(backlog_jobs) == 4, f"Expected 4 backlog jobs (2 IG + 2 Reddit), got {len(backlog_jobs)}"

    cancel_candidates = [
        j for j in backlog_jobs if "IgSavedAlpha01" not in (j.get("source_url") or "")
    ]
    cancel_id = str(cancel_candidates[-1]["id"])
    retry_target_id = next(str(j["id"]) for j in backlog_jobs if str(j["id"]) != cancel_id)

    c_resp = e2e.post(f"/api/v1/jobs/{cancel_id}/cancel")
    assert c_resp.status_code == 200 and c_resp.json()["status"] == "cancelled"

    e2e.db_execute(
        "UPDATE ingest_jobs SET status = 'dead_letter' WHERE id = %s",
        (retry_target_id,),
    )
    ret_resp = e2e.post(f"/api/v1/jobs/{retry_target_id}/retry")
    assert ret_resp.status_code == 200 and ret_resp.json()["status"] == "queued"

    # First drain immediately-due jobs -> live shares complete promptly ahead of staggered backlog
    e2e.drain_worker(job_ids=live_job_ids, timeout=25.0)
    for lid in live_job_ids:
        st = e2e.db_fetchone("SELECT status::text FROM ingest_jobs WHERE id = %s", (lid,))[0]
        assert st == "completed", f"Live share job {lid} did not complete: {st}"

    # Advance remaining non-cancelled backlog schedule timestamps to NOW() so worker drains them
    cols = e2e.get_table_columns("ingest_jobs")
    sched_col = next(
        (c for c in ("run_after", "next_run_at", "run_at", "scheduled_at", "available_at", "execute_at") if c in cols),
        None,
    )
    if sched_col:
        e2e.db_execute(
            f'UPDATE ingest_jobs SET "{sched_col}" = NOW() WHERE status = \'queued\''
        )
    e2e.drain_worker(only_due=False, timeout=30.0)

    # Step 5: Verify end-state invariants across all channels
    assert (
        e2e.db_fetchone("SELECT status::text FROM ingest_jobs WHERE id = %s", (cancel_id,))[0]
        == "cancelled"
    )
    assert (
        e2e.db_fetchone("SELECT status::text FROM ingest_jobs WHERE id = %s", (retry_target_id,))[0]
        == "completed"
    )

    items = e2e.get("/api/v1/items", params={"limit": 50}).json()["items"]
    for item in items:
        validators.assert_item_card(item)
        assert item["ai_status"] == "enriched"

    # Live-shared URL cleaned tracking params and exists
    live_url_item = next(
        (it for it in items if "LiveInterrupt01" in (it.get("source_url") or "")), None
    )
    assert live_url_item is not None
    assert "igsh=" not in (live_url_item["source_url"] or "")
    assert "utm_source=" not in (live_url_item["source_url"] or "")

    # Duplicate IG URL produced only 1 item
    alpha_items = [it for it in items if "IgSavedAlpha01" in (it.get("source_url") or "")]
    assert len(alpha_items) == 1

    # Downvoted Reddit URLs were never imported
    all_urls = " ".join(it.get("source_url") or "" for it in items)
    assert "dn001" not in all_urls and "dn002" not in all_urls

    # Meta mojibake decoded cleanly to UTF-8 (check across jobs + items)
    db_dump = "\n".join(
        row[0]
        for row in e2e.db_fetchall(
            """
            SELECT row_to_json(ingest_jobs)::text FROM ingest_jobs
            UNION ALL
            SELECT row_to_json(items)::text FROM items
            """
        )
    )
    assert "❤️" in db_dump and "मोहब्बत" in db_dump
    assert "à¤" not in db_dump


# ---------------------------------------------------------------------------
# Scenario 4 — "Multilingual Shayari & BGM Mood Discovery + Offline Pocket Deck Prep"
# ---------------------------------------------------------------------------


def test_scenario_4_multilingual_shayari_bgm_discovery_and_pocket_deck(
    e2e: Any, media_factory: Any, validators: Any
) -> None:
    """Devanagari/Nastaliq/Hinglish shayaris + BGM -> collection -> search -> discover -> Pocket Deck."""
    # Step 1: Ingest 3 multi-script shayaris + 1 BGM tune
    sh_dev = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Devanagari Shayari",
            "text": "इंतज़ार और मोहब्बत की शायरी दिल को सुकून देती है",
            "media_category": "shayari",
        },
    )
    assert sh_dev.status_code == 201
    id_dev = sh_dev.json()["item"]["id"]

    sh_urdu = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Nastaliq Urdu Shayari",
            "text": "محبت اور انتظار کی شاعری دل کے قریب ہے",
            "media_category": "shayari",
        },
    )
    assert sh_urdu.status_code == 201
    id_urdu = sh_urdu.json()["item"]["id"]

    sh_hinglish = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Roman Hinglish Shayari",
            "text": "pyaar aur intezaar ki shayari mehfil mein sunayi gayi",
            "media_category": "shayari",
        },
    )
    assert sh_hinglish.status_code == 201
    id_hinglish = sh_hinglish.json()["item"]["id"]

    bgm = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("mehfil_night_bgm.wav", media_factory.make_wav_audio(), "audio/wav")},
        data={"title": "Mehfil Night Sitar LoFi BGM", "media_category": "bgm_tune"},
    )
    assert bgm.status_code == 202
    id_bgm = bgm.json()["item_id"]

    e2e.drain_worker()

    # Step 2: Create collection "Mehfil Night" and attach items
    col_resp = e2e.post("/api/v1/collections", json={"name": "Mehfil Night"})
    assert col_resp.status_code in (200, 201), col_resp.text
    col_body = col_resp.json()
    col_id = col_body.get("id") or (col_body.get("collection") or {}).get("id")
    assert col_id
    for iid in (id_dev, id_urdu, id_hinglish, id_bgm):
        r_add = e2e.post(f"/api/v1/collections/{col_id}/items", json={"item_id": iid})
        assert r_add.status_code in (200, 201, 204)

    # Step 3: Hinglish typo search + categories=shayari + Arabic-to-Urdu search
    s_resp = e2e.get(
        "/api/v1/search",
        params={"q": "pyar intezar shairi", "categories": "shayari"},
    )
    assert s_resp.status_code == 200, s_resp.text
    s_data = s_resp.json()
    validators.assert_search_response(s_data, expected_mode="hybrid_rrf")
    assert len(s_data["results"]) >= 1
    assert all(row["item"]["media_category"] == "shayari" for row in s_data["results"])
    assert any(row["item"]["id"] == id_hinglish for row in s_data["results"])

    s_urdu_canon = e2e.get(
        "/api/v1/search", params={"q": "شاعري", "categories": "shayari"}
    )
    assert s_urdu_canon.status_code == 200
    assert any(row["item"]["id"] == id_urdu for row in s_urdu_canon.json()["results"])

    # Step 4: Mood discovery via internal pgvector More Like This & Giphy fallback
    sim_resp = e2e.get(f"/api/v1/items/{id_hinglish}/similar", params={"limit": 5})
    assert sim_resp.status_code == 200
    assert len(sim_resp.json()["items"]) >= 1

    disc_resp = e2e.get(f"/api/v1/items/{id_hinglish}/discover", params={"limit": 5})
    assert disc_resp.status_code == 200
    validators.assert_discover_response(disc_resp.json(), expect_fallback=True)

    # Step 5: Prepare Offline Pocket Deck (favorite 1 shayari + pin BGM offline)
    assert (
        e2e.post(f"/api/v1/items/{id_hinglish}/favorite", json={"is_favorite": True}).status_code
        == 200
    )
    assert (
        e2e.post(f"/api/v1/items/{id_bgm}/pin-offline", json={"is_pinned_offline": True}).status_code
        == 200
    )

    # Step 6: Fetch Pocket Deck and verify BGM offline media readiness (206 Range + immutable)
    deck = e2e.get("/api/v1/pocket-deck").json()
    assert deck["total"] == 2
    assert deck["total_media_bytes"] > 0
    deck_map = {it["id"]: it for it in deck["items"]}
    assert set(deck_map.keys()) == {id_hinglish, id_bgm}

    bgm_media_url = deck_map[id_bgm]["media_url"]
    assert bgm_media_url
    r_part = e2e.get(bgm_media_url, headers={"Range": "bytes=0-127"})
    assert r_part.status_code == 206 and len(r_part.content) == 128

    r_full = e2e.get(bgm_media_url)
    assert r_full.status_code == 200
    assert "immutable" in r_full.headers.get("cache-control", "").lower()
    assert r_part.content == r_full.content[:128]


# ---------------------------------------------------------------------------
# Scenario 5 — "Full Stack Packaging & PWA Artifact Readiness"
# ---------------------------------------------------------------------------


def test_scenario_5_full_stack_packaging_and_pwa_readiness(
    e2e: Any, repo_root: Path
) -> None:
    """Validate Docker Compose, docs, nginx proxy, built PWA manifest+SW, and live API health."""
    # Step 1: Docker Compose full schema validation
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
    assert set(services.keys()) == {"db", "api", "worker", "frontend"}
    assert services["db"].get("image") == "pgvector/pgvector:pg17"

    # Step 2: Deployment & documentation files
    assert (repo_root / ".env.example").is_file()
    readme_text = (repo_root / "README.md").read_text(encoding="utf-8").lower()
    for term in ("wsl", "syncthing", "tailscale"):
        assert term in readme_text

    nginx_text = (repo_root / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "/api/" in nginx_text and "api:8000" in nginx_text

    assert (repo_root / "docs" / "DATABASE_INTERNALS.md").is_file()
    gi_text = (repo_root / ".gitignore").read_text(encoding="utf-8")
    assert ".agents" in gi_text and ".env" in gi_text

    # Step 3: Built PWA production artifacts
    dist_dir = repo_root / "frontend" / "dist"
    index_html = (dist_dir / "index.html").read_text(encoding="utf-8")
    assert "<script" in index_html.lower()

    manifest = json.loads((dist_dir / "manifest.webmanifest").read_text(encoding="utf-8"))
    st = manifest["share_target"]
    assert st["action"] == "/share-target"
    assert st["method"].upper() == "POST"
    assert st["enctype"] == "multipart/form-data"
    assert manifest.get("display") in ("standalone", "minimal-ui", "fullscreen")
    assert len(manifest.get("icons", [])) >= 1

    sw_js = (dist_dir / "sw.js").read_text(encoding="utf-8")
    assert "self.__WB_MANIFEST" not in sw_js
    assert "/share-target" in sw_js
    assert "/api/v1/ingest/share" in sw_js
    assert "303" in sw_js

    # Step 4: Live backend /api/v1/health & /api/v1/stats end-to-end
    health = e2e.get("/api/v1/health").json()
    assert health["status"] in ("ok", "healthy")
    assert health["db_ok"] is True
    assert health["pg_trgm_ok"] is True
    assert health["pgvector_version"]
    assert health["ai_provider"] == "mock"
    assert health["downloader_mode"] == "mock"
    assert health["storage_backend"] == "local"

    stats = e2e.get("/api/v1/stats").json()
    assert isinstance(stats["total_items"], int)
    assert isinstance(stats["by_category"], dict)
    assert sum(stats["by_category"].values()) == stats["total_items"]
