"""Decoupled URL downloader supporting yt-dlp (cookies.txt) and deterministic mock mode."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
import logging
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib.parse import urljoin

import httpx

from mehfil.ai.fixtures import (
    _make_seeded_gif,
    _make_seeded_mp4,
    _make_seeded_png,
    _make_seeded_wav,
)
from mehfil.config import Settings
from mehfil.ingestion.media_processor import detect_media_category
from mehfil.ingestion.url_utils import (
    assert_safe_public_url,
    canonicalize_url,
    extract_domain,
)

logger = logging.getLogger(__name__)

_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)
_DIRECT_MEDIA_EXTS = (
    ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".mp4", ".webm", ".m4a", ".ogg", ".opus", ".wav", ".mp3",
)
_OG_IMAGE_RE = re.compile(
    r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']|'
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
    re.IGNORECASE,
)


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


async def _fetch_bytes_safe(
    client: httpx.AsyncClient,
    url: str,
    domain: str,
    *,
    max_bytes: int,
) -> tuple[bytes, str, str]:
    """Fetch a public URL with SSRF checks on initial/redirect URLs and strict byte cap."""
    current_url = url
    for _ in range(6):
        await asyncio.to_thread(assert_safe_public_url, current_url)
        async with client.stream(
            "GET",
            current_url,
            headers={"User-Agent": _BROWSER_USER_AGENT},
            follow_redirects=False,
        ) as resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    raise PermanentDownloadError(f"Redirect without Location from {current_url}")
                current_url = urljoin(current_url, loc)
                continue
            if resp.status_code == 429:
                retry_hdr = resp.headers.get("retry-after")
                retry_s = int(retry_hdr) if retry_hdr and retry_hdr.isdigit() else None
                raise RateLimitError(f"HTTP 429 from {domain}", retry_after_seconds=retry_s)
            if resp.status_code in (404, 410):
                raise PermanentDownloadError(f"Upstream resource gone ({resp.status_code}): {current_url}")
            resp.raise_for_status()
            content_len = resp.headers.get("content-length")
            if content_len and content_len.isdigit() and int(content_len) > max_bytes:
                raise PermanentDownloadError(
                    f"Remote media exceeds MAX_UPLOAD_MB ({max_bytes // (1024 * 1024)} MB): {current_url}"
                )
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes(chunk_size=65536):
                total += len(chunk)
                if total > max_bytes:
                    raise PermanentDownloadError(
                        f"Remote media exceeds MAX_UPLOAD_MB ({max_bytes // (1024 * 1024)} MB): {current_url}"
                    )
                chunks.append(chunk)
            content_type = (
                (resp.headers.get("content-type") or "application/octet-stream")
                .split(";", 1)[0]
                .strip()
                .lower()
            )
            return b"".join(chunks), content_type, current_url
    raise PermanentDownloadError(f"Too many redirects fetching {url}")


async def _direct_http_fetch(
    url: str,
    domain: str,
    title_hint: str,
    platform_hint: dict[str, Any] | None,
    *,
    max_bytes: int,
) -> DownloadedAsset:
    async with httpx.AsyncClient(timeout=20.0) as client:
        data, content_type, final_url = await _fetch_bytes_safe(
            client, url, domain, max_bytes=max_bytes
        )
    filename = Path(final_url.split("?", 1)[0]).name or "download.bin"
    cat = "gif" if "giphy" in domain else detect_media_category(content_type, filename)
    meta: dict[str, Any] = {
        "platform": domain,
        "canonical_url": url,
        "downloader_mode": "direct_http",
    }
    if platform_hint:
        meta.update(platform_hint)
    return DownloadedAsset(
        data=data,
        filename=filename,
        mime_type=content_type,
        media_category=cat,
        title=title_hint.strip() or filename,
        platform_metadata=meta,
    )


async def _try_image_post_fallback(
    canonical_url: str,
    domain: str,
    title_hint: str,
    platform_hint: dict[str, Any] | None,
    *,
    max_bytes: int,
) -> DownloadedAsset | None:
    """Fallback for Reddit/Instagram image posts where yt-dlp finds no video stream."""
    image_url: str | None = None
    extracted_title = title_hint.strip()

    async with httpx.AsyncClient(timeout=12.0) as client:
        if domain == "reddit.com" and "/comments/" in canonical_url:
            json_url = canonical_url.rstrip("/") + ".json"
            try:
                raw_json, ct, _ = await _fetch_bytes_safe(
                    client, json_url, domain, max_bytes=2 * 1024 * 1024
                )
                if "json" in ct:
                    import json as _json

                    parsed = _json.loads(raw_json.decode("utf-8", errors="ignore"))
                    post_data = parsed[0]["data"]["children"][0]["data"]
                    candidate = str(post_data.get("url_overridden_by_dest") or "")
                    if not extracted_title:
                        extracted_title = str(post_data.get("title") or "").strip()
                    if candidate.lower().split("?", 1)[0].endswith(
                        (".jpg", ".jpeg", ".png", ".webp", ".gif")
                    ):
                        image_url = candidate
            except Exception:
                pass

        if not image_url:
            try:
                raw_html, ct, _ = await _fetch_bytes_safe(
                    client, canonical_url, domain, max_bytes=2 * 1024 * 1024
                )
                if "html" in ct:
                    match = _OG_IMAGE_RE.search(raw_html.decode("utf-8", errors="ignore"))
                    if match:
                        import html as _html

                        image_url = _html.unescape(match.group(1) or match.group(2) or "").strip() or None
            except Exception:
                pass

    if not image_url or not image_url.startswith(("http://", "https://")):
        return None
    return await _direct_http_fetch(
        image_url, domain, extracted_title, platform_hint, max_bytes=max_bytes
    )


def _ytdlp_fetch_sync(
    url: str,
    domain: str,
    settings: Settings,
    title_hint: str,
    platform_hint: dict[str, Any] | None,
) -> DownloadedAsset:
    import yt_dlp

    assert_safe_public_url(url)
    max_bytes = settings.max_upload_mb * 1024 * 1024

    with tempfile.TemporaryDirectory(prefix="mehfil_dl_") as tmpdir:
        out_tmpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        opts: dict[str, Any] = {
            "outtmpl": out_tmpl,
            "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
            "merge_output_format": "mp4",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 20,
            "max_filesize": max_bytes,
        }
        cookies_path = Path(settings.ytdlp_cookies_path) if settings.ytdlp_cookies_path else None
        if cookies_path:
            if cookies_path.is_file():
                opts["cookiefile"] = str(cookies_path)
            else:
                logger.warning("YTDLP_COOKIES_PATH is set but file not found: %s", cookies_path)

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as exc:
            msg = str(exc).lower()
            if any(
                k in msg
                for k in (
                    "429",
                    "rate limit",
                    "too many requests",
                    "please wait a few minutes",
                    "checkpoint_required",
                )
            ):
                raise RateLimitError(str(exc)) from exc
            if any(
                k in msg
                for k in (
                    "not found",
                    "private",
                    "removed",
                    "deleted",
                    "404",
                    "410",
                    "no video formats",
                    "unsupported url",
                    "there is no video in this post",
                )
            ):
                raise PermanentDownloadError(str(exc)) from exc
            raise

        downloaded_files = [p for p in Path(tmpdir).iterdir() if p.is_file()]
        if not downloaded_files:
            raise PermanentDownloadError(f"yt-dlp produced no media file for {url}")
        target = max(downloaded_files, key=lambda p: p.stat().st_size)
        size = target.stat().st_size
        if size > max_bytes:
            raise PermanentDownloadError(
                f"Downloaded media exceeds MAX_UPLOAD_MB ({settings.max_upload_mb} MB): {target.name}"
            )
        data = target.read_bytes()
        ext = target.suffix.lower()
        mime_map = {
            ".mp4": "video/mp4",
            ".webm": "video/webm",
            ".mkv": "video/x-matroska",
            ".mp3": "audio/mpeg",
            ".m4a": "audio/mp4",
            ".ogg": "audio/ogg",
            ".opus": "audio/opus",
            ".gif": "image/gif",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }
        mime = mime_map.get(ext, "application/octet-stream")
        cat = "gif" if "giphy" in domain else detect_media_category(mime, target.name)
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
    max_bytes = settings.max_upload_mb * 1024 * 1024
    lower = canonical.split("?", 1)[0].lower()
    if lower.endswith(_DIRECT_MEDIA_EXTS):
        return await _direct_http_fetch(
            canonical, domain, title_hint, platform_hint, max_bytes=max_bytes
        )

    try:
        return await asyncio.to_thread(
            _ytdlp_fetch_sync, canonical, domain, settings, title_hint, platform_hint
        )
    except PermanentDownloadError as exc:
        msg = str(exc).lower()
        if any(k in msg for k in ("no video", "unsupported url")):
            fallback = await _try_image_post_fallback(
                canonical, domain, title_hint, platform_hint, max_bytes=max_bytes
            )
            if fallback is not None:
                return fallback
        raise
