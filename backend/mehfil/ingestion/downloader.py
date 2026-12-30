"""Decoupled URL downloader supporting yt-dlp (cookies.txt) and deterministic mock mode."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import tempfile
from typing import Any

import httpx

from mehfil.ai.fixtures import (
    _make_seeded_gif,
    _make_seeded_mp4,
    _make_seeded_png,
    _make_seeded_wav,
)
from mehfil.config import Settings
from mehfil.ingestion.media_processor import detect_media_category
from mehfil.ingestion.url_utils import canonicalize_url, extract_domain


class RateLimitError(RuntimeError):
    """Raised when upstream domain returns HTTP 429 or anti-bot rate limit."""

    def __init__(self, message: str, retry_after_seconds: int | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class PermanentDownloadError(RuntimeError):
    """Raised for deleted/private/unsupported URLs that should go straight to dead_letter."""


@dataclass(frozen=True)
class DownloadedAsset:
    """Binary media asset and extracted source metadata from URL download."""

    data: bytes
    filename: str
    mime_type: str
    media_category: str
    title: str
    platform_metadata: dict[str, Any] = field(default_factory=dict)


def _mock_download(
    canonical_url: str,
    *,
    title_hint: str = "",
    platform_hint: dict[str, Any] | None = None,
) -> DownloadedAsset:
    domain = extract_domain(canonical_url)
    digest = hashlib.sha256(canonical_url.encode("utf-8")).digest()
    seed = int.from_bytes(digest[:2], "big") % 10000 + 1
    lower_url = canonical_url.lower()

    if "giphy" in domain or "/gifs/" in lower_url or lower_url.endswith(".gif"):
        data = _make_seeded_gif(seed)
        ext, mime, cat = ".gif", "image/gif", "gif"
    elif (
        "/reel/" in lower_url
        or "youtube.com" in domain
        or "youtu.be" in domain
        or lower_url.endswith((".mp4", ".webm"))
    ):
        data = _make_seeded_mp4(seed, payload_bytes=4096 + (seed % 512))
        ext, mime, cat = ".mp4", "video/mp4", "video_clip"
    elif any(k in lower_url for k in (".wav", ".mp3", ".m4a", "/audio/", "/bgm")):
        data = _make_seeded_wav(seed, duration_s=0.3)
        ext, mime, cat = ".wav", "audio/wav", "bgm_tune"
    else:
        data = _make_seeded_png(seed, size=64)
        ext, mime, cat = ".png", "image/png", "meme"

    slug_tail = canonical_url.rstrip("/").rsplit("/", 1)[-1][:36] or f"item_{seed}"
    filename = f"{domain.split('.')[0]}_{slug_tail}{ext}".replace("?", "_").replace("&", "_")
    title = title_hint.strip() if title_hint.strip() else f"{domain.split('.')[0].title()} {cat.replace('_', ' ').title()} {slug_tail}"

    meta: dict[str, Any] = {
        "platform": domain,
        "canonical_url": canonical_url,
        "downloader_mode": "mock",
    }
    if platform_hint:
        meta.update(platform_hint)

    return DownloadedAsset(
        data=data,
        filename=filename,
        mime_type=mime,
        media_category=cat,
        title=title,
        platform_metadata=meta,
    )


async def _direct_http_fetch(
    url: str,
    domain: str,
    title_hint: str,
    platform_hint: dict[str, Any] | None,
) -> DownloadedAsset:
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        resp = await client.get(url)
        if resp.status_code == 429:
            retry_hdr = resp.headers.get("retry-after")
            retry_s = int(retry_hdr) if retry_hdr and retry_hdr.isdigit() else None
            raise RateLimitError(f"HTTP 429 from {domain}", retry_after_seconds=retry_s)
        if resp.status_code in (404, 410):
            raise PermanentDownloadError(f"Upstream resource gone ({resp.status_code}): {url}")
        resp.raise_for_status()
        content_type = (resp.headers.get("content-type") or "application/octet-stream").split(";", 1)[0].strip()
        filename = Path(url.split("?", 1)[0]).name or "download.bin"
        cat = detect_media_category(content_type, filename)
        meta: dict[str, Any] = {"platform": domain, "canonical_url": url, "downloader_mode": "direct_http"}
        if platform_hint:
            meta.update(platform_hint)
        return DownloadedAsset(
            data=resp.content,
            filename=filename,
            mime_type=content_type,
            media_category=cat,
            title=title_hint.strip() or filename,
            platform_metadata=meta,
        )


def _ytdlp_fetch_sync(
    url: str,
    domain: str,
    settings: Settings,
    title_hint: str,
    platform_hint: dict[str, Any] | None,
) -> DownloadedAsset:
    import yt_dlp

    with tempfile.TemporaryDirectory(prefix="mehfil_dl_") as tmpdir:
        out_tmpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        opts: dict[str, Any] = {
            "outtmpl": out_tmpl,
            "format": "mp4/best[ext=mp4]/best",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 20,
            "max_filesize": settings.max_upload_mb * 1024 * 1024,
        }
        cookies_path = Path(settings.ytdlp_cookies_path) if settings.ytdlp_cookies_path else None
        if cookies_path and cookies_path.is_file():
            opts["cookiefile"] = str(cookies_path)

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as exc:
            msg = str(exc).lower()
            if "429" in msg or "rate limit" in msg or "too many requests" in msg:
                raise RateLimitError(str(exc)) from exc
            if any(k in msg for k in ("not found", "private", "removed", "deleted", "404", "410")):
                raise PermanentDownloadError(str(exc)) from exc
            raise

        downloaded_files = [p for p in Path(tmpdir).iterdir() if p.is_file()]
        if not downloaded_files:
            raise PermanentDownloadError(f"yt-dlp produced no media file for {url}")
        target = max(downloaded_files, key=lambda p: p.stat().st_size)
        data = target.read_bytes()
        ext = target.suffix.lower()
        mime_map = {
            ".mp4": "video/mp4",
            ".webm": "video/webm",
            ".mkv": "video/x-matroska",
            ".mp3": "audio/mpeg",
            ".m4a": "audio/mp4",
            ".gif": "image/gif",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }
        mime = mime_map.get(ext, "application/octet-stream")
        cat = detect_media_category(mime, target.name)
        extracted_title = str((info or {}).get("title") or "").strip()
        meta: dict[str, Any] = {
            "platform": domain,
            "canonical_url": url,
            "downloader_mode": "ytdlp",
            "uploader": (info or {}).get("uploader"),
            "extractor": (info or {}).get("extractor"),
            "external_id": (info or {}).get("id"),
        }
        if platform_hint:
            meta.update(platform_hint)
        return DownloadedAsset(
            data=data,
            filename=target.name,
            mime_type=mime,
            media_category=cat,
            title=title_hint.strip() or extracted_title or target.stem,
            platform_metadata=meta,
        )


async def download_url(
    url: str,
    settings: Settings,
    *,
    title_hint: str = "",
    platform_hint: dict[str, Any] | None = None,
) -> DownloadedAsset:
    """Download media from a URL using mock assets or real yt-dlp/HTTP."""
    canonical = canonicalize_url(url)
    if settings.downloader_mode == "mock":
        return _mock_download(canonical, title_hint=title_hint, platform_hint=platform_hint)

    domain = extract_domain(canonical)
    lower = canonical.split("?", 1)[0].lower()
    if lower.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".wav", ".mp3")):
        return await _direct_http_fetch(canonical, domain, title_hint, platform_hint)

    return await asyncio.to_thread(
        _ytdlp_fetch_sync, canonical, domain, settings, title_hint, platform_hint
    )
