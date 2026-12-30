"""Targeted unit/integration tests for security hardening, live-mode guards, and queue ordering."""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock
import zipfile

import httpx
from PIL import Image
import pytest

from mehfil.ai.gemini import (
    GeminiAIProvider,
    _FLASH_MEDIA_MIMES,
    _MAX_INLINE_BYTES,
    _normalize_media_for_gemini,
)
from mehfil.ai.schemas import AIEnrichmentSchema
from mehfil.api.app import create_app
from mehfil.config import Settings
from mehfil.db.queue import enqueue_job, list_jobs
from mehfil.ingestion.downloader import RateLimitError
from mehfil.ingestion.export_importers import parse_export_payload
from mehfil.ingestion.media_processor import UnsupportedMediaTypeError, validate_media_mime_and_ext
from mehfil.ingestion.telegram_bot import TelegramBotAdapter
from mehfil.ingestion.url_utils import assert_safe_public_url
from mehfil.ingestion.watch_inbox import (
    is_syncthing_temp_or_hidden,
    reset_watch_inbox_cache,
    scan_watch_inbox,
)


def test_svg_and_html_uploads_blocked() -> None:
    for mime, name in [
        ("image/svg+xml", "xss.svg"),
        ("image/png", "disguised.svg"),
        ("text/html", "evil.html"),
        ("application/xhtml+xml", "evil.xhtml"),
    ]:
        with pytest.raises(UnsupportedMediaTypeError):
            validate_media_mime_and_ext(mime, name)


def test_ssrf_guard_blocks_private_loopback_and_tailscale() -> None:
    for bad_url in [
        "http://127.0.0.1:8000/api/v1/health",
        "http://localhost:8080/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/secret",
        "http://192.168.1.10/router",
        "http://100.64.0.1/tailscale",
        "http://100.100.100.100/",
        "http://db.internal:5432/",
        "file:///etc/passwd",
    ]:
        with pytest.raises(ValueError):
            assert_safe_public_url(bad_url)


def test_zip_bomb_guard_enforces_uncompressed_cap() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("saved_posts.json", b"{" + b" " * 2048 + b'"saved_saved_media":[]}')
    res = parse_export_payload(buf.getvalue(), filename="export.zip", max_uncompressed_bytes=512)
    assert res.entries == []
    assert res.invalid_skipped == 1


def test_syncthing_sync_conflict_ignored() -> None:
    assert is_syncthing_temp_or_hidden(Path("meme.sync-conflict-20261230-120000-ABC.png")) is True


def test_gemini_gif_converted_to_png() -> None:
    img = Image.new("RGB", (8, 8), color=(229, 169, 82))
    gif_buf = io.BytesIO()
    img.save(gif_buf, format="GIF")
    out = _normalize_media_for_gemini(gif_buf.getvalue(), "image/gif", _FLASH_MEDIA_MIMES)
    assert out is not None
    data, mime = out
    assert mime == "image/png"
    assert data.startswith(b"\x89PNG")


async def test_gemini_maps_429_to_rate_limit_and_skips_oversized_embed() -> None:
    settings = Settings(ai_provider="gemini", gemini_api_key="fake-key")
    provider = GeminiAIProvider(settings)

    # Mock 429 error on generate_content -> RateLimitError
    err_429 = RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
    provider._client = MagicMock()
    provider._client.models.generate_content.side_effect = err_429

    with pytest.raises(RateLimitError):
        await provider.enrich_media(text_hint="test meme")

    # Oversized media part is omitted from embed_content without crashing
    fake_emb = MagicMock()
    fake_emb.values = [1.0] + [0.0] * 767
    embed_resp = MagicMock()
    embed_resp.embeddings = [fake_emb]
    provider._client.models.embed_content.return_value = embed_resp

    vec = await provider.embed_multimodal(
        text="cool reel",
        media_bytes=b"0" * (_MAX_INLINE_BYTES + 10),
        mime_type="video/mp4",
    )
    assert len(vec) == 768
    call_contents = provider._client.models.embed_content.call_args.kwargs["contents"]
    assert call_contents == ["cool reel"]


async def test_telegram_bot_fails_closed_when_allowlist_empty(db_pool, clean_db) -> None:
    settings = Settings(telegram_bot_token="123:abc", telegram_allowed_user_ids="")
    bot = TelegramBotAdapter(settings, db_pool)
    assert bot.enabled is True
    assert bot.allowed_ids == set()
    # Should return cleanly without inserting anything
    await bot._handle_message({"from": {"id": 999}, "text": "hello world"})
    async with db_pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT COUNT(*)::int AS cnt FROM items")
            assert (await cur.fetchone())["cnt"] == 0  # type: ignore[index]


async def test_list_jobs_deterministic_same_transaction_order(db_conn) -> None:
    created_ids: list[str] = []
    async with db_conn.transaction():
        for i in range(6):
            job, _ = await enqueue_job(
                db_conn,
                job_type="url_ingest",
                source_channel="instagram_export",
                source_url=f"https://www.instagram.com/reel/SeqTest{i}/",
                domain="instagram.com",
                dedup_key=f"url:seqtest:{i}",
            )
            created_ids.append(str(job["id"]))

    jobs = await list_jobs(db_conn, limit=10)
    fetched_ids = [str(j["id"]) for j in jobs[:6]]
    assert fetched_ids == list(reversed(created_ids))


async def test_media_security_headers_and_search_embed_fallback(
    test_dsn: str, clean_db, tmp_path: Path
) -> None:
    settings = Settings(
        database_url=test_dsn,
        ai_provider="mock",
        downloader_mode="mock",
        storage_backend="local",
        local_storage_dir=str(tmp_path / "media"),
        watch_inbox_dir=str(tmp_path / "inbox"),
    )
    app = create_app(settings_override=settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # SVG upload rejected with 415
            r_svg = await client.post(
                "/api/v1/ingest/upload",
                files={"file": ("xss.svg", b"<svg onload=alert(1)></svg>", "image/svg+xml")},
            )
            assert r_svg.status_code == 415

            # Valid image upload returns nosniff + sandbox CSP headers on stream
            img = Image.new("RGB", (16, 16), color=(100, 150, 200))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            r_up = await client.post(
                "/api/v1/ingest/upload",
                files={"file": ("safe.png", buf.getvalue(), "image/png")},
                data={"title": "Pyar Meme Test"},
            )
            assert r_up.status_code == 202
            detail = (await client.get(f"/api/v1/items/{r_up.json()['item_id']}")).json()
            r_media = await client.get(detail["media_url"])
            assert r_media.status_code == 200
            assert r_media.headers.get("x-content-type-options") == "nosniff"
            assert "default-src 'none'" in (r_media.headers.get("content-security-policy") or "")

            # /api/v1/search falls back gracefully to FTS/trigram when embed_text raises
            orig_embed = app.state.ai_provider.embed_text

            async def _boom(_text: str) -> list[float]:
                raise RuntimeError("Gemini outage")

            app.state.ai_provider.embed_text = _boom
            try:
                r_search = await client.get("/api/v1/search", params={"q": "pyar"})
                assert r_search.status_code == 200
                body = r_search.json()
                assert body["mode"] == "hybrid_rrf"
                assert any("Pyar" in r["item"]["title"] for r in body["results"])
            finally:
                app.state.ai_provider.embed_text = orig_embed


async def test_watch_inbox_rejects_symlink_escape(db_conn, tmp_path: Path) -> None:
    reset_watch_inbox_cache()
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    link = inbox / "evil_link.png"
    link.symlink_to(outside)

    settings = Settings(watch_inbox_dir=str(inbox), watch_inbox_debounce_ms=500)
    res = await scan_watch_inbox(db_conn, settings)
    assert res["enqueued"] == 0
    assert res["scanned"] == 0
