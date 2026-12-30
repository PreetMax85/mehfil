"""Tier 2 — Boundary, Corner-Case & Error-Handling E2E Tests (@pytest.mark.tier2).

Probes malformed inputs, invalid UUIDs, empty/long/SQLi queries, zero-byte and
unsupported uploads, Syncthing temp file filtering, broken exports, Reddit
downvote exclusion, Meta Latin-1/UTF-8 mojibake decoding, dirty Android share
strings, stale-lock recovery + dead-letter retry + job cancellation, Giphy
query length clamping, HTTP Range 416/404, and path traversal defenses.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import uuid

import pytest

pytestmark = pytest.mark.tier2


# ---------------------------------------------------------------------------
# 1. Search Empty, Whitespace, Long, SQLi, Regex & Pagination Boundaries
# ---------------------------------------------------------------------------


def test_search_empty_whitespace_long_and_sqli_resilience(
    e2e: Any, validators: Any
) -> None:
    """Verify browse fallback, long queries, SQLi/special-char safety, and pagination."""
    created = e2e.post(
        "/api/v1/ingest/text",
        json={
            "title": "Resilience Seed Shayari",
            "text": "Pyaar aur dosti ki kahani mehfil mein",
            "media_category": "shayari",
        },
    )
    assert created.status_code == 201
    e2e.drain_worker()

    # Empty and whitespace-only queries -> browse mode
    for q in ("", "    \t\n  "):
        resp = e2e.get("/api/v1/search", params={"q": q})
        assert resp.status_code == 200, resp.text
        validators.assert_search_response(resp.json(), expected_mode="browse")

    # Very long query (>600 chars) -> clean 200 or 422, never 500
    long_resp = e2e.get("/api/v1/search", params={"q": "pyaar " * 120})
    assert long_resp.status_code in (200, 400, 422), long_resp.text
    if long_resp.status_code == 200:
        validators.assert_search_response(long_resp.json())

    # SQL injection, regex metacharacters, emoji ZWJ, and NUL byte payloads
    hostile_queries = [
        "'; DROP TABLE items; --",
        "%_)([\\*+?^$|",
        "🔥💔😭\u200d♂️",
        "null\x00byte_query",
    ]
    for payload in hostile_queries:
        resp = e2e.get("/api/v1/search", params={"q": payload})
        assert resp.status_code in (200, 400, 422), (
            f"Hostile query {payload!r} caused unexpected status {resp.status_code}: {resp.text}"
        )

    # Confirm items table is intact and still queryable
    count = e2e.db_fetchone("SELECT COUNT(*) FROM items")[0]
    assert count >= 1

    # Pagination boundaries
    p1 = e2e.get("/api/v1/search", params={"q": "", "limit": 1, "offset": 0})
    assert p1.status_code == 200
    assert len(p1.json()["results"]) <= 1

    p_far = e2e.get("/api/v1/search", params={"q": "", "limit": 10, "offset": 999999})
    assert p_far.status_code == 200
    assert p_far.json()["results"] == []


# ---------------------------------------------------------------------------
# 2. Invalid UUIDs & Non-Existent Valid UUIDs
# ---------------------------------------------------------------------------


def test_invalid_uuids_and_nonexistent_ids(e2e: Any) -> None:
    """Verify invalid UUIDs yield 400/422 and missing valid UUIDs yield 404."""
    invalid_checks = [
        ("GET", "/api/v1/items/not-a-uuid"),
        ("PATCH", "/api/v1/items/not-a-uuid"),
        ("DELETE", "/api/v1/items/not-a-uuid"),
        ("GET", "/api/v1/media/not-a-uuid"),
        ("POST", "/api/v1/jobs/not-a-uuid/retry"),
        ("POST", "/api/v1/jobs/not-a-uuid/cancel"),
    ]
    for method, path in invalid_checks:
        kwargs = {"json": {"title": "x"}} if method == "PATCH" else {}
        resp = e2e.request(method, path, **kwargs)
        assert resp.status_code in (400, 422), (
            f"{method} {path} returned {resp.status_code} instead of 400/422: {resp.text}"
        )

    missing_id = str(uuid.uuid4())
    missing_checks = [
        ("GET", f"/api/v1/items/{missing_id}"),
        ("PATCH", f"/api/v1/items/{missing_id}"),
        ("DELETE", f"/api/v1/items/{missing_id}"),
        ("POST", f"/api/v1/items/{missing_id}/favorite"),
        ("POST", f"/api/v1/items/{missing_id}/pin-offline"),
        ("POST", f"/api/v1/items/{missing_id}/shared"),
        ("GET", f"/api/v1/items/{missing_id}/similar"),
        ("GET", f"/api/v1/items/{missing_id}/duplicates"),
        ("GET", f"/api/v1/media/{missing_id}"),
        ("POST", f"/api/v1/jobs/{missing_id}/retry"),
        ("POST", f"/api/v1/jobs/{missing_id}/cancel"),
    ]
    for method, path in missing_checks:
        kwargs = {"json": {"title": "nope"}} if method == "PATCH" else {}
        resp = e2e.request(method, path, **kwargs)
        assert resp.status_code == 404, (
            f"{method} {path} returned {resp.status_code} instead of 404: {resp.text}"
        )


# ---------------------------------------------------------------------------
# 3. Zero-Byte & Unsupported MIME Direct Upload
# ---------------------------------------------------------------------------


def test_upload_zero_byte_and_unsupported_mime(e2e: Any) -> None:
    """Verify zero-byte and executable uploads are cleanly rejected without creating items."""
    r_empty = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert r_empty.status_code in (400, 422), r_empty.text

    r_exe = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("malware.exe", b"MZ\x90\x00" + b"\x00" * 64, "application/x-msdownload")},
    )
    assert r_exe.status_code in (400, 415, 422), r_exe.text

    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == 0
    assert e2e.db_fetchone("SELECT COUNT(*) FROM ingest_jobs")[0] == 0


# ---------------------------------------------------------------------------
# 4. Watch Inbox Filtering: Syncthing Temps, Zero-Byte & Unsupported Extensions
# ---------------------------------------------------------------------------


def test_watch_inbox_ignores_syncthing_tmp_zero_byte_and_unsupported(
    e2e: Any, media_factory: Any
) -> None:
    """Verify backdated Syncthing temp files, 0-byte files, and unsupported types are ignored."""
    valid_png = media_factory.make_meme_png("a")

    # Backdate ALL files by 20s so rejection proves pattern/content filtering, NOT mtime freshness
    e2e.drop_in_watch_inbox(".syncthing.meme.png.tmp", valid_png, age_seconds=20)
    e2e.drop_in_watch_inbox("~syncthing~video.mp4.tmp", valid_png, age_seconds=20)
    e2e.drop_in_watch_inbox("zero_bytes.png", b"", age_seconds=20)
    e2e.drop_in_watch_inbox("notes.exe", b"MZ\x90\x00payload", age_seconds=20)

    scan_resp = e2e.post("/api/v1/watch-inbox/scan")
    assert scan_resp.status_code == 200, scan_resp.text
    body = scan_resp.json()
    assert body["enqueued"] == 0, f"Expected 0 enqueued files, got {body}"
    assert body["ignored"] >= 4, f"Expected >=4 ignored files, got {body}"
    assert e2e.db_fetchone("SELECT COUNT(*) FROM ingest_jobs")[0] == 0


# ---------------------------------------------------------------------------
# 5. Malformed Exports, Reddit Downvote Exclusion & Meta Mojibake Decoding
# ---------------------------------------------------------------------------


def test_export_malformed_downvotes_and_meta_mojibake(
    e2e: Any, export_factory: Any
) -> None:
    """Verify malformed exports never 500, Reddit direction=down is excluded, and mojibake decodes."""
    # Malformed Instagram JSON
    r_bad_json = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.json", b"{broken json", "application/json")},
        data={"source": "instagram"},
    )
    assert r_bad_json.status_code in (202, 400, 422), r_bad_json.text
    if r_bad_json.status_code == 202:
        assert r_bad_json.json()["enqueued"] == 0

    # Header-only empty Reddit CSV
    r_empty_csv = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.csv", b"id,permalink\n", "text/csv")},
        data={"source": "reddit"},
    )
    assert r_empty_csv.status_code in (202, 400, 422), r_empty_csv.text
    if r_empty_csv.status_code == 202:
        assert r_empty_csv.json()["enqueued"] == 0
        assert r_empty_csv.json()["parsed_total"] == 0

    # Corrupt binary CSV
    r_bin_csv = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("upvoted_posts.csv", b"\x80\x81\x82\xff\xfe\x00\x01", "text/csv")},
        data={"source": "reddit"},
    )
    assert r_bin_csv.status_code in (202, 400, 422), r_bin_csv.text
    if r_bin_csv.status_code == 202:
        assert r_bin_csv.json()["enqueued"] == 0
    assert e2e.db_fetchone("SELECT COUNT(*) FROM ingest_jobs")[0] == 0

    # Reddit direction=down filtering
    rdt_csv = export_factory.make_reddit_upvoted_posts_csv(include_downvotes=True)
    r_rdt = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("upvoted_posts.csv", rdt_csv, "text/csv")},
        data={"source": "auto", "pace_seconds": "0"},
    )
    assert r_rdt.status_code == 202, r_rdt.text
    assert r_rdt.json()["enqueued"] == 2

    job_rows_text = json.dumps(
        e2e.db_fetchall("SELECT row_to_json(ingest_jobs)::text FROM ingest_jobs")
    )
    assert "up001" in job_rows_text and "up002" in job_rows_text
    assert "dn001" not in job_rows_text and "dn002" not in job_rows_text

    # Meta Latin-1/UTF-8 mojibake decoding
    raw_expected = "Dil ❤️ मोहब्बत"
    mojibake_title = export_factory.encode_meta_mojibake(raw_expected)
    assert "â" in mojibake_title and "à¤" in mojibake_title  # verify authentic mojibake input

    ig_bytes = export_factory.make_instagram_saved_posts_json(
        entries=[
            {
                "title": mojibake_title,
                "string_map_data": {
                    "Saved on": {
                        "href": "https://www.instagram.com/reel/MojibakeCheck01/",
                        "timestamp": 1735002222,
                    }
                },
            }
        ]
    )
    r_ig = e2e.post(
        "/api/v1/imports/export",
        files={"file": ("saved_posts.json", ig_bytes, "application/json")},
        data={"source": "instagram", "pace_seconds": "0"},
    )
    assert r_ig.status_code == 202, r_ig.text
    assert r_ig.json()["enqueued"] == 1

    # Inspect decoded payload in DB jobs AND after worker completes into items
    ig_job_dump = "\n".join(
        row[0]
        for row in e2e.db_fetchall(
            "SELECT row_to_json(ingest_jobs)::text FROM ingest_jobs"
        )
    )
    e2e.drain_worker()
    items_dump = "\n".join(
        row[0] for row in e2e.db_fetchall("SELECT row_to_json(items)::text FROM items")
    )
    combined_dump = ig_job_dump + "\n" + items_dump
    assert "❤️" in combined_dump and "मोहब्बत" in combined_dump, (
        f"Expected decoded Meta mojibake ('Dil ❤️ मोहब्बत') in DB records, got:\n{combined_dump}"
    )
    assert "à¤" not in combined_dump and "â\x9d" not in combined_dump


# ---------------------------------------------------------------------------
# 6. Dirty Android Share String Tracking-Parameter Stripping & Dedup
# ---------------------------------------------------------------------------


def test_dirty_android_share_string_tracking_strip(e2e: Any) -> None:
    """Verify URL extraction from noisy share text, tracking param stripping, and dedup."""
    dirty_1 = (
        "Check out this reel! "
        "https://www.instagram.com/reel/CxYzDirty123/?igsh=abc123&utm_source=ig_web_copy_link&fbclid=deadbeef "
        "lol"
    )
    r1 = e2e.post("/api/v1/ingest/share", data={"text": dirty_1})
    assert r1.status_code == 202, r1.text
    b1 = r1.json()
    assert b1["detected_channel"] == "url"
    assert b1["deduplicated"] is False

    e2e.drain_worker()
    items = e2e.get("/api/v1/items").json()["items"]
    assert len(items) == 1
    stored_url = items[0]["source_url"] or ""
    assert "CxYzDirty123" in stored_url
    for tracking_key in ("igsh=", "utm_source=", "fbclid="):
        assert tracking_key not in stored_url, (
            f"Tracking param {tracking_key!r} leaked into stored source_url: {stored_url!r}"
        )

    # Second share with DIFFERENT tracking params must deduplicate to the same item
    dirty_2 = (
        "Bro watch https://www.instagram.com/reel/CxYzDirty123/"
        "?igsh=ZZZZ999&utm_medium=share_sheet"
    )
    r2 = e2e.post("/api/v1/ingest/share", data={"text": dirty_2})
    assert r2.status_code in (200, 202), r2.text
    b2 = r2.json()
    assert b2["deduplicated"] is True, f"Expected dedup on cleaned URL, got {b2}"
    assert e2e.db_fetchone("SELECT COUNT(*) FROM items")[0] == 1


# ---------------------------------------------------------------------------
# 7. Stale-Lock Recovery, Dead-Letter Retry & Job Cancellation
# ---------------------------------------------------------------------------


def test_stale_lock_dead_letter_retry_and_cancel(e2e: Any) -> None:
    """Verify /cancel, dead_letter -> /retry recovery, and stale-lock worker reclamation."""
    cols = e2e.get_table_columns("ingest_jobs")

    # (A) Cancel a queued job before worker runs and confirm worker skips it
    r_cancel_src = e2e.post(
        "/api/v1/ingest/url",
        json={"url": "https://www.instagram.com/reel/CancelMeJob01/"},
    )
    assert r_cancel_src.status_code == 202
    cancel_job_id = r_cancel_src.json()["job_id"]

    cancel_resp = e2e.post(f"/api/v1/jobs/{cancel_job_id}/cancel")
    assert cancel_resp.status_code == 200, cancel_resp.text
    assert cancel_resp.json()["status"] == "cancelled"

    e2e.drain_worker()
    cancel_status = e2e.db_fetchone(
        "SELECT status::text FROM ingest_jobs WHERE id = %s", (cancel_job_id,)
    )[0]
    assert cancel_status == "cancelled"

    # (B) Dead-letter listing + /retry recovery
    r_dl_src = e2e.post(
        "/api/v1/ingest/url",
        json={"url": "https://www.instagram.com/reel/DeadLetterJob02/"},
    )
    assert r_dl_src.status_code == 202
    dl_job_id = r_dl_src.json()["job_id"]

    set_clauses = ["status = 'dead_letter'"]
    attempt_col = next((c for c in ("attempts", "attempt_count", "retry_count") if c in cols), None)
    max_col = next((c for c in ("max_attempts", "max_retries") if c in cols), None)
    err_col = next((c for c in ("last_error", "error_message", "error") if c in cols), None)
    if attempt_col and max_col:
        set_clauses.append(f'"{attempt_col}" = "{max_col}"')
    elif attempt_col:
        set_clauses.append(f'"{attempt_col}" = 5')
    if err_col:
        set_clauses.append(f"\"{err_col}\" = 'simulated dead_letter failure'")

    e2e.db_execute(
        f"UPDATE ingest_jobs SET {', '.join(set_clauses)} WHERE id = %s",
        (dl_job_id,),
    )

    dl_list = e2e.get("/api/v1/jobs", params={"status": "dead_letter"})
    assert dl_list.status_code == 200
    assert any(str(j["id"]) == str(dl_job_id) for j in dl_list.json()["jobs"])

    retry_resp = e2e.post(f"/api/v1/jobs/{dl_job_id}/retry")
    assert retry_resp.status_code == 200, retry_resp.text
    assert retry_resp.json()["status"] == "queued"

    e2e.drain_worker(job_ids=[dl_job_id])
    dl_final = e2e.db_fetchone(
        "SELECT status::text FROM ingest_jobs WHERE id = %s", (dl_job_id,)
    )[0]
    assert dl_final == "completed", f"Retried job did not complete (status={dl_final!r})"

    # (C) Stale lock recovery: mark a job 'running' with an expired lock timestamp
    r_stale_src = e2e.post(
        "/api/v1/ingest/url",
        json={"url": "https://www.instagram.com/reel/StaleLockJob03/"},
    )
    assert r_stale_src.status_code == 202
    stale_job_id = r_stale_src.json()["job_id"]

    stale_clauses = ["status = 'running'"]
    for ts_col in ("locked_until", "lease_expires_at", "lock_expires_at", "locked_at", "started_at", "claimed_at", "updated_at"):
        if ts_col in cols:
            stale_clauses.append(f"\"{ts_col}\" = NOW() - INTERVAL '30 minutes'")
    worker_col = next((c for c in ("locked_by", "worker_id", "claimed_by") if c in cols), None)
    if worker_col:
        stale_clauses.append(f"\"{worker_col}\" = 'crashed-worker-e2e'")

    e2e.db_execute(
        f"UPDATE ingest_jobs SET {', '.join(stale_clauses)} WHERE id = %s",
        (stale_job_id,),
    )

    e2e.drain_worker(job_ids=[stale_job_id], timeout=30.0)
    stale_final = e2e.db_fetchone(
        "SELECT status::text FROM ingest_jobs WHERE id = %s", (stale_job_id,)
    )[0]
    assert stale_final != "running", "Stale-locked job remained stuck in 'running'"
    assert stale_final == "completed", f"Expected reclaimed job to complete, got {stale_final!r}"


# ---------------------------------------------------------------------------
# 8. Discover Similar >50-Char Query Clamping & Empty Query Handling
# ---------------------------------------------------------------------------


def test_discover_long_query_and_missing_key_fallback(
    e2e: Any, validators: Any
) -> None:
    """Verify Giphy discover query is clamped to <=50 chars and missing key falls back cleanly."""
    long_q = "funny indian hangout cricket celebration reaction meme " * 3
    assert len(long_q) > 100

    resp = e2e.get("/api/v1/discover/similar", params={"q": long_q, "limit": 5})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    validators.assert_discover_response(body, expect_fallback=True)
    assert len(body["query_used"]) <= 50, (
        f"Giphy contract requires query_used <= 50 chars, got {len(body['query_used'])}: {body['query_used']!r}"
    )

    empty_resp = e2e.get("/api/v1/discover/similar", params={"q": ""})
    assert empty_resp.status_code in (200, 400, 422), empty_resp.text


# ---------------------------------------------------------------------------
# 9. HTTP Range 416 Out-of-Bounds, Malformed Range & 404
# ---------------------------------------------------------------------------


def test_media_range_416_and_404(e2e: Any, media_factory: Any) -> None:
    """Verify out-of-range HTTP Range yields 416, malformed Range never 500s, missing UUID 404s."""
    up = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("clip.wav", media_factory.make_wav_audio(), "audio/wav")},
        data={"title": "Range Boundary Clip", "media_category": "voice_clip"},
    )
    assert up.status_code == 202
    item = e2e.wait_for_item_enriched(up.json()["item_id"])
    media_url = item["media_url"]
    assert media_url

    r_416 = e2e.get(media_url, headers={"Range": "bytes=99999999-"})
    assert r_416.status_code == 416, r_416.text

    r_bad = e2e.get(media_url, headers={"Range": "bytes=abc-def"})
    assert r_bad.status_code in (200, 400, 416), r_bad.text

    r_404 = e2e.get(f"/api/v1/media/{uuid.uuid4()}")
    assert r_404.status_code == 404


# ---------------------------------------------------------------------------
# 10. Path Traversal Defenses on Media & Upload Endpoints
# ---------------------------------------------------------------------------


def test_path_traversal_blocked(e2e: Any, media_factory: Any) -> None:
    """Verify path traversal filenames cannot escape MEDIA_ROOT and media routes block traversal."""
    # Direct media route traversal probes
    for bad_path in (
        "/api/v1/media/../../etc/passwd",
        "/api/v1/media/..%2F..%2Fetc%2Fpasswd",
    ):
        resp = e2e.get(bad_path)
        assert resp.status_code in (400, 404, 422), (
            f"Traversal probe {bad_path} returned {resp.status_code}"
        )
        assert "root:x:" not in resp.text

    # Upload with traversal filename must either reject cleanly OR sanitize strictly inside MEDIA_ROOT
    png_bytes = media_factory.make_meme_png("a")
    r_up = e2e.post(
        "/api/v1/ingest/upload",
        files={"file": ("../../etc/passwd.png", png_bytes, "image/png")},
        data={"title": "Traversal Upload Attempt", "media_category": "meme"},
    )
    assert r_up.status_code in (202, 400, 422), r_up.text
    if r_up.status_code == 202:
        e2e.drain_worker()
        media_root_resolved = e2e.media_root.resolve()
        # Check every stored path in item_media stays inside media_root (never escapes parent)
        media_cols = e2e.get_table_columns("item_media")
        path_col = next(
            (c for c in ("storage_key", "object_key", "file_path", "path", "blob_key") if c in media_cols),
            None,
        )
        if path_col:
            rows = e2e.db_fetchall(f'SELECT "{path_col}" FROM item_media')
            for (stored_key,) in rows:
                assert stored_key and ".." not in str(stored_key), (
                    f"Unsafe storage key persisted: {stored_key!r}"
                )
                candidate = Path(stored_key)
                resolved = (
                    candidate.resolve()
                    if candidate.is_absolute()
                    else (media_root_resolved / candidate).resolve()
                )
                assert str(resolved).startswith(str(media_root_resolved)), (
                    f"Stored blob {resolved} escaped MEDIA_ROOT {media_root_resolved}"
                )

    # Share endpoint traversal filename check
    r_share = e2e.post(
        "/api/v1/ingest/share",
        files={"media": ("../../../tmp/escape_test.png", media_factory.make_meme_png("b"), "image/png")},
    )
    assert r_share.status_code in (202, 400, 422), r_share.text
    assert not Path("/tmp/escape_test.png").exists()
