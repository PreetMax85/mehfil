"""Opaque-box E2E test infrastructure and fixtures for Mehfil (Tiers 1–4).

Architectural invariants:
1. Top-level imports are STRICTLY limited to ``pytest`` and Python 3.12 stdlib so
   ``python3 -m py_compile tests_e2e/*.py`` and ``pytest --collect-only tests_e2e``
   pass cleanly in any environment (including isolated pipx pytest).
2. All third-party and backend runtime imports (``httpx``, ``psycopg``, ``PIL``,
   ``asgi_lifespan``, ``mehfil.api.app``) are deferred inside fixture/helper bodies.
3. All ASGI lifespan management, ``httpx.AsyncClient`` requests, and async probes
   execute on a single session-scoped ``asyncio.Runner()`` loop to avoid
   ``psycopg_pool.AsyncConnectionPool`` cross-event-loop crashes and avoid requiring
   ``pytest-asyncio``.
4. Supports both in-process ASGI mode (default, with real worker subprocess via
   ``python -m mehfil.cli run-worker``) and live-server mode via ``E2E_BASE_URL``.
"""

from __future__ import annotations

import asyncio
import contextlib
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from typing import Any
from urllib.parse import parse_qs, urlparse, urlunparse
import wave
import zipfile
import zlib

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
DEFAULT_TEST_DATABASE_URL = "postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test"

# Locked enum and DTO contracts from PROJECT.md § Interface Contracts
VALID_MEDIA_CATEGORIES = frozenset(
    {"meme", "shayari", "video_clip", "gif", "voice_clip", "bgm_tune", "image"}
)
VALID_SOURCE_CHANNELS = frozenset(
    {
        "share_target",
        "direct_upload",
        "watch_inbox",
        "instagram_export",
        "reddit_export",
        "telegram",
        "manual_url",
        "seed",
    }
)
VALID_JOB_STATUSES = frozenset(
    {"queued", "running", "completed", "failed", "dead_letter", "cancelled"}
)
TERMINAL_JOB_STATUSES = frozenset({"completed", "failed", "dead_letter", "cancelled"})
VALID_MEDIA_ROLES = frozenset({"original", "playable", "thumbnail", "keyframe", "audio"})
VALID_AI_STATUSES = frozenset({"pending", "enriched", "failed"})

ITEM_CARD_REQUIRED_KEYS = frozenset(
    {
        "id",
        "title",
        "media_category",
        "source_channel",
        "source_url",
        "is_favorite",
        "is_pinned_offline",
        "share_count",
        "ai_status",
        "ocr_text",
        "spoken_transcript",
        "romanized_hinglish",
        "original_script",
        "scene_description",
        "meme_template",
        "user_note",
        "mood_tags",
        "situation_triggers",
        "platform_metadata",
        "media_id",
        "media_url",
        "thumbnail_url",
        "mime_type",
        "file_size_bytes",
        "duration_ms",
        "width",
        "height",
        "created_at",
        "updated_at",
    }
)

REQUIRED_DB_TABLES = frozenset(
    {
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
)


def pytest_configure(config: pytest.Config) -> None:
    """Register the 4-tier E2E markers so strict marker runs emit zero warnings."""
    config.addinivalue_line(
        "markers", "tier1: Tier 1 isolated happy-path feature E2E tests"
    )
    config.addinivalue_line(
        "markers", "tier2: Tier 2 boundary, edge-case, and error-handling E2E tests"
    )
    config.addinivalue_line(
        "markers", "tier3: Tier 3 pairwise cross-feature interaction E2E tests"
    )
    config.addinivalue_line(
        "markers", "tier4: Tier 4 full multi-feature end-to-end user scenario tests"
    )


# ---------------------------------------------------------------------------
# Pure-Python Deterministic Synthetic Media & Export Factories
# ---------------------------------------------------------------------------


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _encode_rgb_png(width: int, height: int, rows: list[bytes]) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + row for row in rows)
    compressed = zlib.compress(raw, level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def _clamp_byte(val: float) -> int:
    iv = int(round(val))
    return 0 if iv < 0 else (255 if iv > 255 else iv)


class MediaFactory:
    """Pure-Python deterministic synthetic media generator for opaque-box E2E tests."""

    @staticmethod
    def make_meme_png(variant: str = "a", size: int = 64) -> bytes:
        """Generate a 64x64 multi-frequency asymmetric meme RGB PNG.

        Engineered so 2D-DCT pHash (32x32 grayscale -> 2D DCT-II -> top-left 8x8 ->
        median threshold, matching ``imagehash.phash``) yields:
        - ``a`` vs ``a_near``: distinct SHA-256, Hamming distance ~0 (<= 8).
        - ``a`` vs ``b``: distinct SHA-256, Hamming distance ~32-40 (>> 8).
        - ``a`` vs ``c``: distinct SHA-256, Hamming distance ~28-40 (>> 8).
        """
        if variant not in ("a", "a_near", "b", "c"):
            raise ValueError(f"Unsupported meme PNG variant: {variant!r}")

        rows: list[bytes] = []
        s = float(size)
        for y in range(size):
            yn = y / s
            row = bytearray(size * 3)
            for x in range(size):
                xn = x / s
                if variant in ("a", "a_near"):
                    # Multi-frequency asymmetric meme layout:
                    # strong low/mid DCT energy + asymmetric high-contrast panels
                    wave_val = (
                        118.0
                        + 46.0 * math.sin(2.0 * math.pi * (1.35 * xn + 0.45 * yn))
                        + 34.0 * math.cos(2.0 * math.pi * (0.65 * xn - 1.85 * yn))
                        + 26.0 * math.sin(2.0 * math.pi * (2.60 * xn + 2.15 * yn))
                        + 18.0 * math.cos(2.0 * math.pi * (3.20 * xn - 1.10 * yn))
                    )
                    # Asymmetric meme caption / reaction boxes
                    if 0.08 <= xn <= 0.46 and 0.10 <= yn <= 0.44:
                        wave_val += 52.0
                    elif 0.54 <= xn <= 0.90 and 0.56 <= yn <= 0.88:
                        wave_val -= 58.0
                    if 0.12 <= xn <= 0.84 and 0.72 <= yn <= 0.82:
                        wave_val += 35.0
                    r = _clamp_byte(wave_val + 14.0 * math.sin(math.pi * xn))
                    g = _clamp_byte(wave_val - 6.0 * math.cos(math.pi * yn))
                    b = _clamp_byte(wave_val + 10.0 * math.sin(math.pi * (xn - yn)))
                    if variant == "a_near":
                        # Subtle +1 R channel nudge + single corner pixel tweak:
                        # guarantees distinct SHA-256 while preserving DCT pHash.
                        r = min(255, r + 1)
                        if x == size - 1 and y == size - 1:
                            r = (r + 17) % 256
                            g = (g + 23) % 256
                elif variant == "b":
                    # Orthogonal phase-inverted scene with opposite quadrants
                    wave_val = (
                        124.0
                        - 48.0 * math.cos(2.0 * math.pi * (0.55 * xn + 1.95 * yn))
                        + 38.0 * math.sin(2.0 * math.pi * (2.15 * xn - 0.85 * yn))
                        - 28.0 * math.cos(2.0 * math.pi * (1.75 * xn - 2.75 * yn))
                        + 20.0 * math.sin(2.0 * math.pi * (0.95 * xn + 3.45 * yn))
                    )
                    if 0.52 <= xn <= 0.92 and 0.08 <= yn <= 0.42:
                        wave_val -= 62.0
                    elif 0.08 <= xn <= 0.45 and 0.55 <= yn <= 0.92:
                        wave_val += 56.0
                    if 0.42 <= xn <= 0.58 and 0.12 <= yn <= 0.88:
                        wave_val += 40.0
                    r = _clamp_byte(wave_val - 12.0 * math.cos(math.pi * yn))
                    g = _clamp_byte(wave_val + 14.0 * math.sin(math.pi * xn))
                    b = _clamp_byte(wave_val - 8.0 * math.sin(math.pi * (xn + yn)))
                else:
                    # Variant "c": third distinct checkerboard-sinusoid scene
                    wave_val = (
                        126.0
                        + 44.0 * math.cos(2.0 * math.pi * (2.40 * xn + 0.30 * yn))
                        - 40.0 * math.sin(2.0 * math.pi * (0.40 * xn + 2.50 * yn))
                        + 30.0 * math.sin(2.0 * math.pi * (1.10 * xn - 1.40 * yn))
                    )
                    if ((int(xn * 4) + int(yn * 4)) % 2) == 0:
                        wave_val += 42.0
                    else:
                        wave_val -= 42.0
                    r = _clamp_byte(wave_val + 8.0)
                    g = _clamp_byte(wave_val - 8.0)
                    b = _clamp_byte(wave_val + 16.0 * math.cos(math.pi * xn))

                idx = x * 3
                row[idx] = r
                row[idx + 1] = g
                row[idx + 2] = b
            rows.append(bytes(row))
        return _encode_rgb_png(size, size, rows)

    @classmethod
    def make_meme_jpeg(
        cls, variant: str = "a", size: int = 64, quality: int = 85
    ) -> bytes:
        """Re-encode ``make_meme_png(variant)`` as JPEG via lazy Pillow import.

        Falls back cleanly to ``make_meme_png("a_near", size=size)`` if Pillow
        is unavailable in the current interpreter.
        """
        png_bytes = cls.make_meme_png(variant=variant, size=size)
        try:
            from PIL import Image
        except ImportError:
            return cls.make_meme_png(variant="a_near", size=size)

        img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()

    @classmethod
    def make_meme_near_copy(
        cls, variant: str = "a", size: int = 64
    ) -> tuple[bytes, str, str]:
        """Return ``(bytes, filename, mime_type)`` for a near-duplicate meme copy.

        Uses JPEG recompression when Pillow is installed, otherwise falls back to
        the subtly tweaked ``a_near`` PNG variant.
        """
        try:
            from PIL import Image  # noqa: F401
        except ImportError:
            return (
                cls.make_meme_png(variant="a_near", size=size),
                "meme_near_copy.png",
                "image/png",
            )
        return (
            cls.make_meme_jpeg(variant=variant, size=size, quality=85),
            "meme_near_copy.jpg",
            "image/jpeg",
        )

    @staticmethod
    def _lzw_encode_gif_min2(indices: list[int]) -> bytes:
        """Encode color indices (0..3) using valid 3-bit GIF LZW (min code size = 2).

        Emits Clear(4) before every 3 symbols so code width stays cleanly at 3 bits
        and decoders (Pillow, ffmpeg, browsers) decode all frames deterministically.
        """
        codes: list[int] = [4]  # Clear code
        since_clear = 0
        for idx in indices:
            codes.append(idx & 0x03)
            since_clear += 1
            if since_clear >= 3:
                codes.append(4)  # Reset table before 4-bit boundary
                since_clear = 0
        codes.append(5)  # EOI code

        bit_buf = 0
        bit_count = 0
        out = bytearray()
        for code in codes:
            bit_buf |= (code & 0x07) << bit_count
            bit_count += 3
            while bit_count >= 8:
                out.append(bit_buf & 0xFF)
                bit_buf >>= 8
                bit_count -= 8
        if bit_count > 0:
            out.append(bit_buf & 0xFF)

        # Pack into GIF sub-blocks (max 255 bytes each) + 0x00 terminator
        blocks = bytearray([2])  # LZW minimum code size = 2
        pos = 0
        while pos < len(out):
            chunk = out[pos : pos + 255]
            blocks.append(len(chunk))
            blocks.extend(chunk)
            pos += len(chunk)
        blocks.append(0)
        return bytes(blocks)

    @classmethod
    def make_animated_gif(cls, width: int = 8, height: int = 8) -> bytes:
        """Generate a valid 2-frame looping GIF89a (``NETSCAPE2.0``) in pure Python."""
        header = b"GIF89a"
        # Logical Screen Descriptor: 4-color GCT (packed=0x91 -> GCT=1, cr=1, size=1 => 4 colors)
        lsd = struct.pack("<HHBBB", width, height, 0x91, 0, 0)
        gct = bytes(
            [
                20, 20, 28,     # 0: warm obsidian
                245, 158, 11,   # 1: amber
                236, 72, 153,   # 2: rose
                248, 250, 252,  # 3: off-white
            ]
        )
        # NETSCAPE2.0 looping application extension (infinite loop)
        netscape_ext = (
            b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
        )

        frame1_pixels = [((x + y) % 4) for y in range(height) for x in range(width)]
        frame2_pixels = [((x + y + 2) % 4) for y in range(height) for x in range(width)]

        def _make_frame(pixels: list[int], delay_cs: int = 12) -> bytes:
            gce = struct.pack("<BBBBHB", 0x21, 0xF9, 4, 0x00, delay_cs, 0) + b"\x00"
            img_desc = struct.pack("<BHHHHB", 0x2C, 0, 0, width, height, 0x00)
            lzw_data = cls._lzw_encode_gif_min2(pixels)
            return gce + img_desc + lzw_data

        return (
            header
            + lsd
            + gct
            + netscape_ext
            + _make_frame(frame1_pixels)
            + _make_frame(frame2_pixels)
            + b"\x3b"
        )

    @staticmethod
    def make_wav_audio(
        duration_s: float = 0.25, freq_hz: float = 440.0, sample_rate: int = 16000
    ) -> bytes:
        """Generate a valid 16kHz 16-bit mono PCM WAV sine wave (~8 KB)."""
        n_frames = max(1600, int(duration_s * sample_rate))
        samples = bytearray()
        two_pi_f = 2.0 * math.pi * freq_hz / float(sample_rate)
        for i in range(n_frames):
            val = int(12000.0 * math.sin(two_pi_f * i))
            samples.extend(struct.pack("<h", val))

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(bytes(samples))
        return buf.getvalue()

    @staticmethod
    def make_mp3_audio(frames: int = 12) -> bytes:
        """Generate a valid ID3v2.3 + MPEG-1 Layer III 128kbps 44.1kHz stereo MP3 (~5 KB)."""
        # ID3v2.3 header (10 bytes) + 10 bytes padding
        id3_header = b"ID3\x03\x00\x00\x00\x00\x00\x0a" + (b"\x00" * 10)
        # MPEG-1 Layer III, no CRC, 128kbps, 44.1kHz, stereo => 417 bytes per frame
        frame_header = b"\xff\xfb\x90\x00"
        payload_chunks = []
        for idx in range(frames):
            # Deterministic non-zero frame body (413 bytes)
            body = bytes(((idx * 31 + j * 7) & 0x7F) for j in range(413))
            payload_chunks.append(frame_header + body)
        return id3_header + b"".join(payload_chunks)

    @staticmethod
    def make_mp4_video(payload_bytes: int = 4096) -> bytes:
        """Generate a minimal valid ISO BMFF MP4 container (>4.2 KB) for Range tests."""
        def _box(box_type: bytes, payload: bytes) -> bytes:
            return struct.pack(">I", 8 + len(payload)) + box_type + payload

        ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2mp41")
        # Minimal version-0 mvhd box (100 bytes payload)
        mvhd_payload = (
            struct.pack(">IIIIII", 0, 0, 0, 1000, 1000, 0x00010000)
            + struct.pack(">H", 0x0100)
            + (b"\x00" * 10)
            + struct.pack(
                ">9I",
                0x00010000, 0, 0,
                0, 0x00010000, 0,
                0, 0, 0x40000000,
            )
            + (b"\x00" * 24)
            + struct.pack(">I", 2)
        )
        moov = _box(b"moov", _box(b"mvhd", mvhd_payload))
        mdat_body = bytes(((i * 13 + 5) & 0xFF) for i in range(payload_bytes))
        mdat = _box(b"mdat", mdat_body)
        return ftyp + moov + mdat


class ExportFactory:
    """Authentic Instagram JSON, Reddit CSV, and ZIP export payload builders."""

    @staticmethod
    def encode_meta_mojibake(text: str) -> str:
        """Encode UTF-8 text using Meta's notorious Latin-1-as-UTF-8 export mojibake."""
        return text.encode("utf-8").decode("latin-1")

    @classmethod
    def make_instagram_saved_posts_json(
        cls,
        entries: list[dict[str, Any]] | None = None,
        *,
        include_mojibake: bool = True,
        include_duplicate: bool = False,
        include_invalid: bool = False,
    ) -> bytes:
        """Build an Instagram Data Download ``saved_posts.json`` payload."""
        if entries is None:
            title_1 = (
                cls.encode_meta_mojibake("Dil ❤️ मोहब्बत Shayari")
                if include_mojibake
                else "Dil Shayari"
            )
            title_2 = (
                cls.encode_meta_mojibake("Late Night Mehfil 🔥")
                if include_mojibake
                else "Late Night Mehfil"
            )
            entries = [
                {
                    "title": title_1,
                    "string_map_data": {
                        "Saved on": {
                            "href": "https://www.instagram.com/reel/IgSavedAlpha01/",
                            "timestamp": 1735000100,
                        }
                    },
                },
                {
                    "title": title_2,
                    "string_map_data": {
                        "Saved on": {
                            "href": "https://www.instagram.com/p/IgSavedBeta02/",
                            "timestamp": 1735000200,
                        }
                    },
                },
            ]
            if include_duplicate:
                entries.append(
                    {
                        "title": title_1,
                        "string_map_data": {
                            "Saved on": {
                                "href": "https://www.instagram.com/reel/IgSavedAlpha01/?igsh=dup123",
                                "timestamp": 1735000300,
                            }
                        },
                    }
                )
            if include_invalid:
                entries.append(
                    {
                        "title": "Broken entry with missing href",
                        "string_map_data": {"Saved on": {"timestamp": 1735000400}},
                    }
                )
        payload = {"saved_saved_media": entries}
        return json.dumps(payload, ensure_ascii=True).encode("utf-8")

    @classmethod
    def make_instagram_liked_posts_json(
        cls, entries: list[dict[str, Any]] | None = None
    ) -> bytes:
        """Build an Instagram Data Download ``liked_posts.json`` payload."""
        if entries is None:
            entries = [
                {
                    "title": cls.encode_meta_mojibake("Dostana Meme 😂"),
                    "string_list_data": [
                        {
                            "href": "https://www.instagram.com/reel/IgLikedGamma03/",
                            "value": cls.encode_meta_mojibake("👍"),
                            "timestamp": 1735000500,
                        }
                    ],
                },
                {
                    "title": "Chai Break Reel",
                    "string_list_data": [
                        {
                            "href": "https://www.instagram.com/p/IgLikedDelta04/",
                            "value": "liked",
                            "timestamp": 1735000600,
                        }
                    ],
                },
            ]
        payload = {"likes_media_likes": entries}
        return json.dumps(payload, ensure_ascii=True).encode("utf-8")

    @staticmethod
    def make_reddit_saved_posts_csv(
        rows: list[tuple[str, str]] | None = None,
    ) -> bytes:
        """Build a Reddit Data Export ``saved_posts.csv`` payload."""
        if rows is None:
            rows = [
                ("rdt001", "https://www.reddit.com/r/memes/comments/rdt001/chai_meme/"),
                ("rdt002", "https://www.reddit.com/r/IndianDankMemes/comments/rdt002/hangout_gif/"),
            ]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "permalink"])
        for row in rows:
            writer.writerow(list(row))
        return buf.getvalue().encode("utf-8")

    @staticmethod
    def make_reddit_upvoted_posts_csv(
        rows: list[tuple[str, str, str]] | None = None,
        *,
        include_downvotes: bool = True,
    ) -> bytes:
        """Build a Reddit Data Export ``upvoted_posts.csv`` with ``direction`` column."""
        if rows is None:
            rows = [
                ("up001", "https://www.reddit.com/r/memes/comments/up001/pyaar_meme/", "up"),
                ("up002", "https://www.reddit.com/r/gifs/comments/up002/reaction_gif/", "up"),
            ]
            if include_downvotes:
                rows.extend(
                    [
                        ("dn001", "https://www.reddit.com/r/memes/comments/dn001/downvoted_spam/", "down"),
                        ("dn002", "https://www.reddit.com/r/memes/comments/dn002/downvoted_bad/", "down"),
                    ]
                )
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "permalink", "direction"])
        for row in rows:
            writer.writerow(list(row))
        return buf.getvalue().encode("utf-8")

    @staticmethod
    def make_export_zip(files: dict[str, bytes]) -> bytes:
        """Build an in-memory ZIP archive mapping archive paths to raw bytes."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname, content in files.items():
                zf.writestr(arcname, content)
        return buf.getvalue()


# ---------------------------------------------------------------------------
# Non-Brittle Contract Validators
# ---------------------------------------------------------------------------


class ContractValidators:
    """Reusable opaque-box response contract assertions matching PROJECT.md."""

    @staticmethod
    def _is_int(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    @staticmethod
    def _is_num(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    @classmethod
    def assert_health_response(cls, payload: dict[str, Any]) -> None:
        for key in (
            "status",
            "db_ok",
            "pgvector_version",
            "pg_trgm_ok",
            "ai_provider",
            "downloader_mode",
            "storage_backend",
            "giphy_enabled",
            "telegram_enabled",
        ):
            assert key in payload, f"HealthResponse missing key: {key!r}"
        assert payload["status"] in ("ok", "healthy")
        assert isinstance(payload["db_ok"], bool) and payload["db_ok"] is True
        assert isinstance(payload["pg_trgm_ok"], bool) and payload["pg_trgm_ok"] is True
        assert isinstance(payload["giphy_enabled"], bool)
        assert isinstance(payload["telegram_enabled"], bool)
        assert isinstance(payload["ai_provider"], str) and payload["ai_provider"]
        assert isinstance(payload["downloader_mode"], str) and payload["downloader_mode"]
        assert isinstance(payload["storage_backend"], str) and payload["storage_backend"]

    @classmethod
    def assert_item_card(cls, card: dict[str, Any]) -> None:
        assert isinstance(card, dict), f"ItemCard must be dict, got {type(card)}"
        missing = ITEM_CARD_REQUIRED_KEYS - set(card.keys())
        assert not missing, f"ItemCard missing contracted keys: {sorted(missing)}"
        assert isinstance(card["id"], str) and card["id"]
        assert isinstance(card["title"], str)
        assert card["media_category"] in VALID_MEDIA_CATEGORIES, (
            f"Invalid media_category: {card['media_category']!r}"
        )
        assert card["source_channel"] in VALID_SOURCE_CHANNELS, (
            f"Invalid source_channel: {card['source_channel']!r}"
        )
        assert card["ai_status"] in VALID_AI_STATUSES, (
            f"Invalid ai_status: {card['ai_status']!r}"
        )
        assert isinstance(card["is_favorite"], bool)
        assert isinstance(card["is_pinned_offline"], bool)
        assert cls._is_int(card["share_count"]) and card["share_count"] >= 0
        assert isinstance(card["mood_tags"], list) and all(
            isinstance(t, str) for t in card["mood_tags"]
        )
        assert isinstance(card["situation_triggers"], list) and all(
            isinstance(t, str) for t in card["situation_triggers"]
        )
        assert isinstance(card["platform_metadata"], dict)
        assert cls._is_int(card["file_size_bytes"]) and card["file_size_bytes"] >= 0

    @classmethod
    def assert_item_detail(cls, detail: dict[str, Any]) -> None:
        cls.assert_item_card(detail)
        assert isinstance(detail.get("media"), list), "ItemDetail requires media[]"
        assert isinstance(detail.get("tags"), list), "ItemDetail requires tags[]"
        assert isinstance(
            detail.get("near_duplicates"), list
        ), "ItemDetail requires near_duplicates[]"

    @classmethod
    def assert_search_response(
        cls, payload: dict[str, Any], expected_mode: str | None = None
    ) -> None:
        for key in (
            "query",
            "normalized_query",
            "mode",
            "sql_latency_ms",
            "rrf_config",
            "total",
            "results",
        ):
            assert key in payload, f"SearchResponse missing key: {key!r}"
        assert payload["mode"] in ("hybrid_rrf", "browse")
        if expected_mode is not None:
            assert payload["mode"] == expected_mode
        assert cls._is_num(payload["sql_latency_ms"])
        assert payload["sql_latency_ms"] >= 0.0
        rrf_cfg = payload["rrf_config"]
        for k in ("k", "w_semantic", "w_fts", "w_trgm"):
            assert k in rrf_cfg, f"rrf_config missing key: {k!r}"
            assert cls._is_num(rrf_cfg[k])
        assert cls._is_int(payload["total"]) and payload["total"] >= 0
        assert isinstance(payload["results"], list)
        assert payload["total"] >= len(payload["results"]), (
            f"total ({payload['total']}) must be >= len(results) ({len(payload['results'])})"
        )

        for row in payload["results"]:
            assert "item" in row and "xray" in row
            cls.assert_item_card(row["item"])
            xray = row["xray"]
            for xk in (
                "rrf_score",
                "semantic_rank",
                "semantic_score",
                "fts_rank",
                "fts_score",
                "trgm_rank",
                "trgm_score",
            ):
                assert xk in xray, f"xray missing key: {xk!r}"
            if payload["mode"] == "hybrid_rrf":
                assert cls._is_num(xray["rrf_score"])
                assert xray["rrf_score"] > 0.0
                ranks = [
                    r
                    for r in (
                        xray["semantic_rank"],
                        xray["fts_rank"],
                        xray["trgm_rank"],
                    )
                    if r is not None
                ]
                assert any(cls._is_int(r) and r >= 1 for r in ranks), (
                    f"hybrid_rrf row must have >=1 positive signal rank: {xray}"
                )

    @staticmethod
    def assert_rrf_score_math(
        xray: dict[str, Any], rrf_config: dict[str, Any], tol: float = 1e-4
    ) -> None:
        k = float(rrf_config["k"])
        expected = 0.0
        for weight_key, rank_key in (
            ("w_semantic", "semantic_rank"),
            ("w_fts", "fts_rank"),
            ("w_trgm", "trgm_rank"),
        ):
            rank = xray.get(rank_key)
            if rank is not None and rank >= 1:
                expected += float(rrf_config[weight_key]) / (k + float(rank))
        actual = float(xray["rrf_score"])
        assert abs(actual - expected) <= tol, (
            f"RRF score mismatch: actual={actual:.6f}, expected={expected:.6f}, "
            f"xray={xray}, rrf_config={rrf_config}"
        )

    @staticmethod
    def assert_discover_response(
        payload: dict[str, Any], *, expect_fallback: bool = True
    ) -> None:
        for key in (
            "source",
            "giphy_enabled",
            "query_used",
            "fallback_reason",
            "external_items",
            "internal_items",
        ):
            assert key in payload, f"Discover response missing key: {key!r}"
        assert payload["source"] in ("giphy", "internal_pgvector")
        assert isinstance(payload["giphy_enabled"], bool)
        assert isinstance(payload["query_used"], str)
        assert isinstance(payload["external_items"], list)
        assert isinstance(payload["internal_items"], list)
        if expect_fallback:
            assert payload["source"] == "internal_pgvector"
            assert payload["giphy_enabled"] is False
            assert payload["external_items"] == []

    @staticmethod
    def extract_list(payload: Any, candidate_keys: tuple[str, ...]) -> list[Any]:
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for key in candidate_keys:
                if isinstance(payload.get(key), list):
                    return payload[key]
        raise AssertionError(
            f"Expected list or wrapper dict with one of {candidate_keys}, got {payload!r}"
        )


# ---------------------------------------------------------------------------
# PostgreSQL 17 Pre-Flight, Safety Guard, Migrations & Isolation Helpers
# ---------------------------------------------------------------------------


def _get_test_database_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)


def _parse_db_name(db_url: str) -> str:
    parsed = urlparse(db_url)
    qs = parse_qs(parsed.query)
    if "dbname" in qs and qs["dbname"]:
        return qs["dbname"][-1].strip()
    try:
        import psycopg.conninfo

        info = psycopg.conninfo.conninfo_to_dict(db_url)
        if info.get("dbname"):
            return str(info["dbname"]).strip()
    except Exception:
        pass
    return parsed.path.lstrip("/")


def _assert_safe_test_db_name(db_name: str, context: str = "") -> None:
    allow_non_test = os.environ.get("E2E_ALLOW_NON_TEST_DB", "").strip() == "1"
    if allow_non_test:
        return
    if (
        not re.fullmatch(r"[A-Za-z0-9_]+", db_name)
        or len(db_name) <= len("_test")
        or not db_name.endswith("_test")
    ):
        pytest.fail(
            f"Refusing destructive E2E DB operation against non-test database "
            f"{db_name!r}{f' ({context})' if context else ''}. Use a <prefix>_test database "
            f"or set E2E_ALLOW_NON_TEST_DB=1 explicitly."
        )


def _assert_safe_test_db(db_url: str) -> None:
    db_name = _parse_db_name(db_url)
    _assert_safe_test_db_name(db_name, context=f"TEST_DATABASE_URL={db_url!r}")


def _replace_url_db(db_url: str, new_db: str) -> str:
    parsed = urlparse(db_url)
    if "dbname=" in parsed.query:
        from urllib.parse import urlencode

        qs = parse_qs(parsed.query, keep_blank_values=True)
        qs["dbname"] = [new_db]
        return urlunparse(parsed._replace(query=urlencode(qs, doseq=True)))
    return urlunparse(parsed._replace(path=f"/{new_db}"))


def _import_psycopg() -> Any:
    try:
        import psycopg
    except ImportError as exc:
        pytest.fail(
            "psycopg is required to execute live E2E tests against PostgreSQL 17. "
            "Run pytest via the backend virtualenv (e.g. `backend/.venv/bin/pytest tests_e2e`). "
            f"Import error: {exc}"
        )
    return psycopg


def _import_httpx() -> Any:
    try:
        import httpx
    except ImportError as exc:
        pytest.fail(
            "httpx is required to execute live E2E tests. "
            "Run pytest via the backend virtualenv (e.g. `backend/.venv/bin/pytest tests_e2e`). "
            f"Import error: {exc}"
        )
    return httpx


def _ensure_test_database_ready(db_url: str) -> None:
    psycopg = _import_psycopg()
    db_name = _parse_db_name(db_url)
    if not re.fullmatch(r"[A-Za-z0-9_]+", db_name):
        pytest.fail(f"Invalid PostgreSQL database identifier in TEST_DATABASE_URL: {db_name!r}")

    try:
        with psycopg.connect(db_url, autocommit=True, connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return
    except Exception as first_exc:
        sqlstate = getattr(first_exc, "sqlstate", None)
        is_missing_db = sqlstate == "3D000" or "does not exist" in str(first_exc).lower()
        if not is_missing_db:
            pytest.fail(
                f"PostgreSQL 17 is unreachable at TEST_DATABASE_URL={db_url!r}: {first_exc}\n"
                "Start pgvector/pgvector:pg17 on 127.0.0.1:5432 before running live E2E tests."
            )

    # PG17 is reachable, but target test DB does not exist yet — create it safely.
    last_err: Exception | None = None
    for maint_db in ("postgres", "mehfil"):
        maint_url = _replace_url_db(db_url, maint_db)
        try:
            with psycopg.connect(maint_url, autocommit=True, connect_timeout=5) as conn:
                with conn.cursor() as cur:
                    cur.execute(f'CREATE DATABASE "{db_name}"')
            return
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "42P04":  # duplicate_database race
                return
            last_err = exc
    pytest.fail(
        f"Failed to auto-create test database {db_name!r} on PostgreSQL 17: {last_err}"
    )


def _run_migrations(db_url: str, base_env: dict[str, str]) -> None:
    """Apply pure SQL migrations via documented CLI entrypoint with safe fallbacks."""
    env = {
        **base_env,
        "DATABASE_URL": db_url,
        "TEST_DATABASE_URL": db_url,
        "PYTHONPATH": str(BACKEND_DIR),
    }

    for module_cmd in (
        [sys.executable, "-m", "mehfil.cli", "migrate"],
        [sys.executable, "-m", "mehfil.db.migrate"],
    ):
        proc = subprocess.run(
            module_cmd,
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode == 0:
            return
        # If the module itself exists and failed during SQL execution, fail loudly
        combined = f"{proc.stdout}\n{proc.stderr}"
        if "No module named" not in combined and "No such command" not in combined:
            pytest.fail(
                f"Migration command {' '.join(module_cmd)} failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )

    # Fallback: execute sorted backend/migrations/[0-9][0-9][0-9]_*.sql directly
    migrations_dir = BACKEND_DIR / "migrations"
    sql_files = sorted(migrations_dir.glob("[0-9][0-9][0-9]_*.sql"))
    if not sql_files:
        pytest.fail(
            f"No migration CLI entrypoint or SQL files found under {migrations_dir}"
        )

    psycopg = _import_psycopg()
    with psycopg.connect(db_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute("SELECT version FROM schema_migrations")
            applied = {row[0] for row in cur.fetchall()}
            for sql_file in sql_files:
                if sql_file.name in applied or sql_file.stem in applied:
                    continue
                cur.execute(sql_file.read_text(encoding="utf-8"))
                cur.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING",
                    (sql_file.name,),
                )
        conn.commit()


def _truncate_user_tables(db_url: str) -> None:
    _assert_safe_test_db(db_url)
    psycopg = _import_psycopg()
    last_exc: Exception | None = None
    for attempt in range(5):
        try:
            with psycopg.connect(db_url, autocommit=True) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT current_database()")
                    row = cur.fetchone()
                    actual_db = str(row[0]) if row else ""
                    _assert_safe_test_db_name(actual_db, context="SELECT current_database()")
                    cur.execute(
                        """
                        SELECT tablename
                        FROM pg_tables
                        WHERE schemaname = 'public'
                          AND tablename <> 'schema_migrations'
                        ORDER BY tablename
                        """
                    )
                    tables = [row[0] for row in cur.fetchall()]
                    if tables:
                        quoted = ", ".join(f'"{t}"' for t in tables)
                        cur.execute(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE")
            return
        except Exception as exc:
            sqlstate = getattr(exc, "sqlstate", None)
            if sqlstate in ("40P01", "55P03") and attempt < 4:
                last_exc = exc
                time.sleep(0.15 * (attempt + 1))
                continue
            raise
    if last_exc is not None:
        raise last_exc


# ---------------------------------------------------------------------------
# Opaque-Box E2E Harness (Single-Loop ASGI + Live-Server + Worker Subprocess)
# ---------------------------------------------------------------------------


class MehfilE2EHarness:
    """Unified opaque-box driver for HTTP API, PostgreSQL 17, Watch Inbox, and Worker."""

    def __init__(
        self,
        *,
        db_url: str,
        media_root: Path,
        watch_inbox_dir: Path,
        env_overrides: dict[str, str],
        base_url: str | None,
    ) -> None:
        self.db_url = db_url
        self.media_root = media_root
        self.watch_inbox_dir = watch_inbox_dir
        self.env_overrides = dict(env_overrides)
        self.base_url = base_url.rstrip("/") if base_url else None
        self.is_live_server = bool(self.base_url)

        self._runner = asyncio.Runner()
        self._stack: contextlib.AsyncExitStack | None = None
        self._client: Any = None
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        try:
            self._runner.run(self._async_start())
            self._started = True
        except BaseException:
            try:
                self._runner.close()
            except Exception:
                pass
            raise

    def close(self) -> None:
        if not self._started:
            return
        try:
            self._runner.run(self._async_close())
        finally:
            self._runner.close()
            self._started = False

    async def _async_start(self) -> None:
        httpx = _import_httpx()
        stack = contextlib.AsyncExitStack()
        self._stack = stack
        try:
            if self.is_live_server:
                self._client = await stack.enter_async_context(
                    httpx.AsyncClient(
                        base_url=self.base_url,
                        timeout=30.0,
                        follow_redirects=False,
                    )
                )
                return

            # In-process ASGI mode against real FastAPI app & real PG17 pool
            backend_str = str(BACKEND_DIR)
            if backend_str not in sys.path:
                sys.path.insert(0, backend_str)

            for key, value in self.env_overrides.items():
                os.environ[key] = value

            try:
                import importlib

                app_mod = importlib.import_module("mehfil.api.app")
            except Exception as exc:
                pytest.fail(
                    f"Failed to import documented FastAPI entrypoint `mehfil.api.app`: {exc}"
                )

            create_app = getattr(app_mod, "create_app", None)
            app = create_app() if callable(create_app) else getattr(app_mod, "app", None)
            if app is None:
                pytest.fail("`mehfil.api.app` exposes neither `create_app()` nor `app`.")

            # Enter FastAPI lifespan cleanly (prefer asgi_lifespan if installed)
            try:
                from asgi_lifespan import LifespanManager

                await stack.enter_async_context(LifespanManager(app, startup_timeout=30.0))
            except ImportError:
                await stack.enter_async_context(app.router.lifespan_context(app))

            transport = httpx.ASGITransport(app=app)
            self._client = await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=transport,
                    base_url="http://testserver",
                    timeout=30.0,
                    follow_redirects=False,
                )
            )
        except BaseException:
            self._stack = None
            self._client = None
            await stack.aclose()
            raise

    async def _async_close(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
            self._stack = None
            self._client = None

    # ---- HTTP helpers (executed on single session event loop) ----

    def run_async(self, coro: Any) -> Any:
        return self._runner.run(coro)

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        assert self._client is not None, "Harness HTTP client is not started"
        return self._runner.run(self._client.request(method, path, **kwargs))

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> Any:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> Any:
        return self.request("DELETE", path, **kwargs)

    # ---- Direct PostgreSQL 17 verification helpers ----

    def db_connect(self, *, autocommit: bool = False) -> Any:
        psycopg = _import_psycopg()
        return psycopg.connect(self.db_url, autocommit=autocommit)

    def db_fetchall(
        self, sql: str, params: Any = None
    ) -> list[tuple[Any, ...]]:
        with self.db_connect(autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return list(cur.fetchall())

    def db_fetchone(
        self, sql: str, params: Any = None
    ) -> tuple[Any, ...] | None:
        with self.db_connect(autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchone()

    def db_execute(
        self, sql: str, params: Any = None, *, autocommit: bool = True
    ) -> int:
        with self.db_connect(autocommit=autocommit) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rowcount = cur.rowcount
            if not autocommit:
                conn.commit()
            return rowcount

    def get_table_columns(self, table_name: str) -> dict[str, dict[str, Any]]:
        """Discover column names/types dynamically via ``information_schema.columns``."""
        rows = self.db_fetchall(
            """
            SELECT column_name, data_type, udt_name, is_nullable, is_generated
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            ORDER BY ordinal_position
            """,
            (table_name,),
        )
        return {
            row[0]: {
                "data_type": row[1],
                "udt_name": row[2],
                "is_nullable": row[3],
                "is_generated": row[4],
            }
            for row in rows
        }

    def discover_notify_channels(self) -> list[str]:
        """Discover PostgreSQL LISTEN/NOTIFY channel names from ``pg_proc``."""
        rows = self.db_fetchall(
            """
            SELECT p.prosrc
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
              AND (p.prosrc ILIKE '%pg_notify%' OR p.prosrc ILIKE '%NOTIFY %')
            """
        )
        channels: set[str] = set()
        for (src,) in rows:
            if not src:
                continue
            for match in re.finditer(r"pg_notify\s*\(\s*'([^']+)'", src, re.IGNORECASE):
                channels.add(match.group(1))
            for match in re.finditer(r"\bNOTIFY\s+([a-zA-Z0-9_]+)", src, re.IGNORECASE):
                channels.add(match.group(1))
        return sorted(channels)

    # ---- Filesystem Watch Inbox helpers ----

    def clear_watch_inbox(self) -> None:
        self.watch_inbox_dir.mkdir(parents=True, exist_ok=True)
        for child in self.watch_inbox_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)

    def drop_in_watch_inbox(
        self, filename: str, data: bytes, *, age_seconds: int = 20
    ) -> Path:
        """Write a file to ``WATCH_INBOX_DIR`` and backdate mtime for Syncthing debounce."""
        self.watch_inbox_dir.mkdir(parents=True, exist_ok=True)
        target = self.watch_inbox_dir / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        ts = time.time() - age_seconds
        os.utime(target, (ts, ts))
        return target

    # ---- Opaque-Box CLI & Worker Subprocess helpers ----

    def _subprocess_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(self.env_overrides)
        env["PYTHONPATH"] = str(BACKEND_DIR)
        return env

    def _pending_jobs_in_db(
        self, job_ids: list[str] | None, *, only_due: bool
    ) -> list[tuple[str, str]]:
        """Query remaining active jobs (respecting future scheduled jobs if ``only_due``)."""
        cols = self.get_table_columns("ingest_jobs")
        schedule_col = next(
            (
                c
                for c in (
                    "run_after",
                    "next_run_at",
                    "run_at",
                    "scheduled_at",
                    "available_at",
                    "execute_at",
                    "not_before",
                )
                if c in cols
            ),
            None,
        )

        due_clause = ""
        if only_due and schedule_col is not None:
            due_clause = (
                f' AND (status::text = \'running\' OR "{schedule_col}" IS NULL '
                f'OR "{schedule_col}" <= NOW())'
            )

        if job_ids is not None:
            if not job_ids:
                return []
            rows = self.db_fetchall(
                f"""
                SELECT id::text, status::text
                FROM ingest_jobs
                WHERE id::text = ANY(%s)
                  AND status::text IN ('queued', 'running'){due_clause}
                """,
                (list(job_ids),),
            )
            return [(r[0], r[1]) for r in rows]

        rows = self.db_fetchall(
            f"""
            SELECT id::text, status::text
            FROM ingest_jobs
            WHERE status::text IN ('queued', 'running'){due_clause}
            """
        )
        return [(r[0], r[1]) for r in rows]

    @staticmethod
    def _read_temp_log(fh: Any) -> str:
        try:
            fh.flush()
            fh.seek(0)
            return str(fh.read())
        except Exception as exc:
            return f"<failed to read temp log: {exc}>"

    def drain_worker(
        self,
        job_ids: list[str] | None = None,
        *,
        only_due: bool = True,
        timeout: float = 25.0,
        num_workers: int = 1,
    ) -> list[dict[str, Any]]:
        """Drain background ingest jobs via real ``python -m mehfil.cli run-worker``.

        In live-server mode (``E2E_BASE_URL`` set), polls ``GET /api/v1/jobs``
        against the already-running worker container/process.
        """
        pending = self._pending_jobs_in_db(job_ids, only_due=only_due)
        if not pending:
            resp = self.get("/api/v1/jobs", params={"limit": 200})
            return resp.json().get("jobs", []) if resp.status_code == 200 else []

        procs: list[tuple[subprocess.Popen[str], Any, Any]] = []
        deadline = time.monotonic() + timeout
        try:
            if not self.is_live_server:
                cmd = [sys.executable, "-m", "mehfil.cli", "run-worker"]
                env = self._subprocess_env()
                for _ in range(max(1, num_workers)):
                    out_fh = tempfile.TemporaryFile(mode="w+")
                    err_fh = tempfile.TemporaryFile(mode="w+")
                    try:
                        proc = subprocess.Popen(
                            cmd,
                            cwd=str(REPO_ROOT),
                            env=env,
                            stdout=out_fh,
                            stderr=err_fh,
                            text=True,
                        )
                    except BaseException:
                        out_fh.close()
                        err_fh.close()
                        raise
                    procs.append((proc, out_fh, err_fh))

            while time.monotonic() < deadline:
                # Fail fast if any worker subprocess crashed non-zero
                for idx, (proc, out_fh, err_fh) in enumerate(procs):
                    rc = proc.poll()
                    if rc is not None and rc != 0:
                        out = self._read_temp_log(out_fh)
                        err = self._read_temp_log(err_fh)
                        pytest.fail(
                            f"Worker subprocess #{idx} exited prematurely with rc={rc}.\n"
                            f"STDOUT:\n{out}\nSTDERR:\n{err}"
                        )

                pending = self._pending_jobs_in_db(job_ids, only_due=only_due)
                if not pending:
                    resp = self.get("/api/v1/jobs", params={"limit": 200})
                    assert resp.status_code == 200, (
                        f"GET /api/v1/jobs failed: {resp.status_code} {resp.text}"
                    )
                    return resp.json().get("jobs", [])

                if procs and all(p.poll() is not None for p, _, _ in procs):
                    diag_parts = [f"Still pending jobs: {pending!r}"]
                    for idx, (proc, out_fh, err_fh) in enumerate(procs):
                        diag_parts.append(
                            f"Worker #{idx} rc={proc.returncode}\n"
                            f"STDOUT:\n{self._read_temp_log(out_fh)}\n"
                            f"STDERR:\n{self._read_temp_log(err_fh)}"
                        )
                    pytest.fail(
                        "All worker subprocesses exited while jobs remained pending.\n"
                        + "\n---\n".join(diag_parts)
                    )

                time.sleep(0.15)

            # Timed out — collect worker diagnostics for clear failure message
            diag_parts = [f"Still pending jobs: {pending!r}"]
            for idx, (proc, out_fh, err_fh) in enumerate(procs):
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                diag_parts.append(
                    f"Worker #{idx} rc={proc.returncode}\n"
                    f"STDOUT:\n{self._read_temp_log(out_fh)}\n"
                    f"STDERR:\n{self._read_temp_log(err_fh)}"
                )
            pytest.fail(
                f"Timed out after {timeout:.1f}s draining worker jobs.\n"
                + "\n---\n".join(diag_parts)
            )
        finally:
            for proc, out_fh, err_fh in procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                out_fh.close()
                err_fh.close()

    def wait_for_jobs(
        self,
        job_ids: list[str] | None = None,
        *,
        only_due: bool = True,
        timeout: float = 25.0,
        num_workers: int = 1,
    ) -> list[dict[str, Any]]:
        """Alias for ``drain_worker`` for semantic clarity in tests."""
        return self.drain_worker(
            job_ids=job_ids, only_due=only_due, timeout=timeout, num_workers=num_workers
        )

    def wait_for_item_enriched(
        self, item_id: str, *, timeout: float = 25.0
    ) -> dict[str, Any]:
        """Drain any pending jobs and verify item transitions to ``ai_status == 'enriched'``."""
        self.drain_worker(timeout=timeout)
        deadline = time.monotonic() + min(5.0, timeout)
        last_body: Any = None
        while time.monotonic() < deadline:
            resp = self.get(f"/api/v1/items/{item_id}")
            assert resp.status_code == 200, (
                f"GET /api/v1/items/{item_id} returned {resp.status_code}: {resp.text}"
            )
            body = resp.json()
            last_body = body
            if body.get("ai_status") == "enriched":
                return body
            if body.get("ai_status") == "failed":
                pytest.fail(f"Item {item_id} enrichment failed: {body}")
            time.sleep(0.15)
        pytest.fail(
            f"Item {item_id} did not reach ai_status='enriched' in time. Last state: {last_body}"
        )

    def seed_mock(self, *, timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
        """Invoke documented ``python -m mehfil.cli seed-mock`` against the test DB."""
        proc = subprocess.run(
            [sys.executable, "-m", "mehfil.cli", "seed-mock"],
            cwd=str(REPO_ROOT),
            env=self._subprocess_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        assert proc.returncode == 0, (
            f"seed-mock CLI failed (rc={proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
        return proc

    def get_job_by_id(self, job_id: str) -> dict[str, Any] | None:
        resp = self.get("/api/v1/jobs", params={"limit": 200})
        assert resp.status_code == 200
        for job in resp.json().get("jobs", []):
            if str(job.get("id")) == str(job_id):
                return job
        return None


# ---------------------------------------------------------------------------
# Pytest Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def media_factory() -> type[MediaFactory]:
    return MediaFactory


@pytest.fixture(scope="session")
def export_factory() -> type[ExportFactory]:
    return ExportFactory


@pytest.fixture(scope="session")
def validators() -> type[ContractValidators]:
    return ContractValidators


@pytest.fixture(scope="session")
def e2e_dirs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    is_live = bool(os.environ.get("E2E_BASE_URL"))
    media_env = os.environ.get("MEDIA_ROOT") or os.environ.get("LOCAL_STORAGE_DIR")
    inbox_env = os.environ.get("WATCH_INBOX_DIR")

    if is_live and media_env:
        media_root = Path(media_env).resolve()
        media_root.mkdir(parents=True, exist_ok=True)
    else:
        media_root = tmp_path_factory.mktemp("mehfil_media_root")

    if is_live and inbox_env:
        watch_inbox_dir = Path(inbox_env).resolve()
        watch_inbox_dir.mkdir(parents=True, exist_ok=True)
    else:
        watch_inbox_dir = tmp_path_factory.mktemp("mehfil_watch_inbox")

    return {"media_root": media_root, "watch_inbox_dir": watch_inbox_dir}


@pytest.fixture(scope="session")
def watch_inbox_dir(e2e_dirs: dict[str, Path]) -> Path:
    return e2e_dirs["watch_inbox_dir"]


@pytest.fixture(scope="session")
def e2e_harness(e2e_dirs: dict[str, Path]) -> Any:
    """Session-scoped opaque-box harness connected to real PostgreSQL 17."""
    db_url = _get_test_database_url()
    _assert_safe_test_db(db_url)
    _ensure_test_database_ready(db_url)

    media_root = e2e_dirs["media_root"]
    inbox_dir = e2e_dirs["watch_inbox_dir"]
    env_overrides = {
        "DATABASE_URL": db_url,
        "TEST_DATABASE_URL": db_url,
        "AI_PROVIDER": "mock",
        "DOWNLOADER_MODE": "mock",
        "STORAGE_BACKEND": "local",
        "MEDIA_ROOT": str(media_root),
        "LOCAL_STORAGE_DIR": str(media_root),
        "STORAGE_DIR": str(media_root),
        "WATCH_INBOX_DIR": str(inbox_dir),
        "GIPHY_API_KEY": "",
        "TELEGRAM_BOT_TOKEN": "",
    }
    _run_migrations(db_url, dict(os.environ, **env_overrides))

    harness = MehfilE2EHarness(
        db_url=db_url,
        media_root=media_root,
        watch_inbox_dir=inbox_dir,
        env_overrides=env_overrides,
        base_url=os.environ.get("E2E_BASE_URL"),
    )
    harness.start()
    try:
        yield harness
    finally:
        harness.close()


@pytest.fixture(scope="function")
def clean_state(e2e_harness: MehfilE2EHarness) -> None:
    """Reset all user tables (preserving ``schema_migrations``) and empty watch inbox."""
    _truncate_user_tables(e2e_harness.db_url)
    e2e_harness.clear_watch_inbox()


@pytest.fixture(scope="function")
def e2e(e2e_harness: MehfilE2EHarness, clean_state: None) -> MehfilE2EHarness:
    """Function-scoped clean E2E harness ready for an isolated test."""
    return e2e_harness
