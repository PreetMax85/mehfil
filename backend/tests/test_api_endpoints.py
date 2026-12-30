"""Integration tests for FastAPI /api/v1 endpoints against real PostgreSQL 17."""

from __future__ import annotations

import io
from pathlib import Path
import wave

import httpx

from mehfil.ai.fixtures import _make_seeded_png
from mehfil.api.app import create_app
from mehfil.config import Settings
from mehfil.ingestion.url_utils import canonicalize_url, extract_first_url


def _make_wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x10" * 2048)
    return buf.getvalue()


def test_url_utils_strips_tracking() -> None:
    dirty = "Look bro https://www.instagram.com/reel/Abc123/?igsh=xyz&utm_source=ig&keep=1! lol"
    extracted = extract_first_url(dirty)
    assert extracted is not None
    canon = canonicalize_url(extracted)
    assert canon == "https://www.instagram.com/reel/Abc123?keep=1"


async def test_api_endpoints_full_flow(test_dsn: str, clean_db, tmp_path: Path) -> None:
    settings = Settings(
        database_url=test_dsn,
        ai_provider="mock",
        downloader_mode="mock",
        storage_backend="local",
        local_storage_dir=str(tmp_path / "media"),
        watch_inbox_dir=str(tmp_path / "inbox"),
        giphy_api_key="",
        telegram_bot_token="",
    )
    app = create_app(settings_override=settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Health & stats
            h = await client.get("/api/v1/health")
            assert h.status_code == 200
            hb = h.json()
            assert hb["db_ok"] is True
            assert hb["pg_trgm_ok"] is True
            assert hb["giphy_enabled"] is False

            st = await client.get("/api/v1/stats")
            assert st.status_code == 200 and st.json()["total_items"] == 0

            # Upload WAV + HTTP 206 Range + 416
            wav_bytes = _make_wav()
            up = await client.post(
                "/api/v1/ingest/upload",
                files={"file": ("tune.wav", wav_bytes, "audio/wav")},
                data={"title": "LoFi Chai BGM", "media_category": "bgm_tune"},
            )
            assert up.status_code == 202
            item_id = up.json()["item_id"]

            detail = (await client.get(f"/api/v1/items/{item_id}")).json()
            media_url = detail["media_url"]
            assert media_url

            r_part = await client.get(media_url, headers={"Range": "bytes=0-63"})
            assert r_part.status_code == 206
            assert len(r_part.content) == 64
            assert r_part.headers["content-range"].startswith("bytes 0-63/")
            assert "immutable" in r_part.headers["cache-control"]

            r_416 = await client.get(media_url, headers={"Range": "bytes=9999999-"})
            assert r_416.status_code == 416

            # Exact dedup upload -> 200
            up_dup = await client.post(
                "/api/v1/ingest/upload",
                files={"file": ("tune_copy.wav", wav_bytes, "audio/wav")},
            )
            assert up_dup.status_code == 200 and up_dup.json()["deduplicated"] is True

            # Text shayari + search + favorite + pin + pocket-deck + share
            txt = await client.post(
                "/api/v1/ingest/text",
                json={"text": "इंतज़ार और प्यार की शायरी", "title": "Intezaar", "media_category": "shayari"},
            )
            assert txt.status_code == 201
            sh_id = txt.json()["item"]["id"]

            assert (await client.post(f"/api/v1/items/{sh_id}/favorite", json={"is_favorite": True})).status_code == 200
            assert (await client.post(f"/api/v1/items/{item_id}/pin-offline", json={"is_pinned_offline": True})).status_code == 200
            assert (await client.post(f"/api/v1/items/{sh_id}/shared")).json()["share_count"] == 1

            deck = (await client.get("/api/v1/pocket-deck")).json()
            assert deck["total"] == 2 and deck["total_media_bytes"] > 0

            # Enrich queued shayari so Hinglish gloss & 768-dim embedding are populated
            from mehfil.db.queue import claim_next_job
            from mehfil.worker.handlers import process_job

            for _ in range(5):
                async with app.state.pool.connection() as conn:
                    job = await claim_next_job(conn, "api-test-worker")
                if job is None:
                    break
                await process_job(app.state.pool, job, app.state.storage, app.state.ai_provider, settings)

            # Search returns hybrid_rrf with xray
            srch = await client.get("/api/v1/search", params={"q": "pyar shairi"})
            assert srch.status_code == 200
            sdata = srch.json()
            assert sdata["mode"] == "hybrid_rrf"
            assert any(r["item"]["id"] == sh_id for r in sdata["results"])

            # Upload meme PNG + traversal filename guard
            up_img = await client.post(
                "/api/v1/ingest/upload",
                files={"file": ("../../etc/evil.png", _make_seeded_png(5, size=64), "image/png")},
            )
            assert up_img.status_code == 202

            # Unsupported upload -> 415
            bad = await client.post(
                "/api/v1/ingest/upload",
                files={"file": ("bad.exe", b"MZ" + b"\x00" * 32, "application/x-msdownload")},
            )
            assert bad.status_code == 415

            # Collections & tags
            col = await client.post("/api/v1/collections", json={"name": "Hangout Pack"})
            assert col.status_code == 201
            col_id = col.json()["id"]
            assert (
                await client.post(f"/api/v1/collections/{col_id}/items", json={"item_id": sh_id})
            ).status_code == 201
            assert len((await client.get("/api/v1/collections")).json()["collections"]) == 1
            assert (await client.patch(f"/api/v1/items/{sh_id}", json={"tags": ["classic"]})).status_code == 200
            tags = (await client.get("/api/v1/tags")).json()["tags"]
            assert any(t["slug"] == "classic" for t in tags)

            # Delete -> 204
            assert (await client.delete(f"/api/v1/items/{item_id}")).status_code == 204
            assert (await client.get(f"/api/v1/items/{item_id}")).status_code == 404
