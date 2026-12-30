"""Media processing: SHA-256, 64-bit pHash, MIME validation, ffprobe/ffmpeg helpers."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import mimetypes
from pathlib import Path
import shutil
import subprocess
from typing import Any
import wave

import imagehash
from PIL import Image

from mehfil.db.repositories import phash_hex_to_bits

ALLOWED_EXTENSIONS = frozenset(
    {
        ".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp",
        ".mp4", ".webm", ".mov", ".mkv", ".m4v",
        ".mp3", ".wav", ".m4a", ".ogg", ".opus", ".aac", ".flac",
    }
)

BLOCKED_EXTENSIONS = frozenset(
    {
        ".exe", ".dll", ".bat", ".cmd", ".sh", ".ps1", ".js", ".mjs",
        ".php", ".py", ".rb", ".pl", ".jar", ".msi", ".apk", ".so", ".elf",
        ".svg", ".svgz", ".html", ".htm", ".xhtml",
    }
)

EXT_TO_MIME: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".m4v": "video/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
}


class UnsupportedMediaTypeError(ValueError):
    """Raised when an uploaded or discovered file has a disallowed MIME type or extension."""


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def safe_extension(filename: str, mime_type: str | None = None) -> str:
    """Return a safe lowercase extension matching filename or MIME type."""
    ext = Path(filename or "").suffix.lower()
    if ext in ALLOWED_EXTENSIONS:
        return ext
    if mime_type:
        base_mime = mime_type.split(";", 1)[0].strip().lower()
        for k, v in EXT_TO_MIME.items():
            if v == base_mime:
                return k
        guessed = mimetypes.guess_extension(base_mime)
        if guessed and guessed.lower() in ALLOWED_EXTENSIONS:
            return guessed.lower()
    return ".bin"


def validate_media_mime_and_ext(mime_type: str | None, filename: str) -> str:
    """Validate uploaded/watched file type and return canonical MIME type."""
    ext = Path(filename or "").suffix.lower()
    if ext in BLOCKED_EXTENSIONS:
        raise UnsupportedMediaTypeError(f"Blocked file extension: {ext!r}")

    base_mime = (mime_type or "").split(";", 1)[0].strip().lower()
    if base_mime in (
        "application/x-msdownload",
        "application/x-dosexec",
        "application/x-executable",
        "application/x-sh",
        "application/javascript",
        "text/javascript",
        "text/x-python",
        "image/svg+xml",
        "text/html",
        "application/xhtml+xml",
    ):
        raise UnsupportedMediaTypeError(f"Unsupported MIME type: {base_mime!r}")

    if base_mime.startswith(("image/", "video/", "audio/")):
        return base_mime

    if ext in ALLOWED_EXTENSIONS:
        return EXT_TO_MIME.get(ext, "application/octet-stream")

    raise UnsupportedMediaTypeError(
        f"Unsupported media file (mime={mime_type!r}, filename={filename!r})"
    )


def detect_media_category(mime_type: str, filename: str = "") -> str:
    mt = (mime_type or "").split(";", 1)[0].strip().lower()
    ext = Path(filename or "").suffix.lower()
    if mt == "image/gif" or ext == ".gif":
        return "gif"
    if mt.startswith("image/") or ext in (".jpg", ".jpeg", ".png", ".webp", ".avif", ".bmp"):
        return "meme"
    if mt.startswith("video/") or ext in (".mp4", ".webm", ".mov", ".mkv", ".m4v"):
        return "video_clip"
    if mt.startswith("audio/") or ext in (".mp3", ".wav", ".m4a", ".ogg", ".opus", ".aac", ".flac"):
        if "voice" in filename.lower():
            return "voice_clip"
        return "bgm_tune"
    return "image"


def compute_image_phash_bits(
    data: bytes,
) -> tuple[str | None, int | None, int | None]:
    """Compute 64-bit DCT pHash bitstring and (width, height) via Pillow + imagehash."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            # Use first frame for animated GIFs / WebPs
            frame = img.convert("RGB")
            ph = str(imagehash.phash(frame))
            return phash_hex_to_bits(ph), int(width), int(height)
    except Exception:
        return None, None, None


def _probe_wav_duration_ms(data: bytes) -> int | None:
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0:
                return int(round((frames / float(rate)) * 1000.0))
    except Exception:
        pass
    return None


async def probe_media_bytes(
    data: bytes,
    mime_type: str,
    filename: str = "",
) -> dict[str, Any]:
    """Extract duration_ms, width, height from audio/video/image bytes safely."""
    meta: dict[str, Any] = {"width": None, "height": None, "duration_ms": None}
    mt = (mime_type or "").lower()
    if mt.startswith("image/"):
        _, w, h = await asyncio.to_thread(compute_image_phash_bits, data)
        meta["width"] = w
        meta["height"] = h
        return meta

    if mt in ("audio/wav", "audio/x-wav") or filename.lower().endswith(".wav"):
        meta["duration_ms"] = _probe_wav_duration_ms(data)
        return meta

    return meta


async def probe_media_file(path: Path) -> dict[str, Any]:
    """Run ffprobe to inspect video/audio duration and dimensions (non-fatal fallback)."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin or not path.is_file():
        return {"width": None, "height": None, "duration_ms": None}

    def _run() -> dict[str, Any]:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v", "quiet",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0 or not proc.stdout:
            return {"width": None, "height": None, "duration_ms": None}
        info = json.loads(proc.stdout)
        width: int | None = None
        height: int | None = None
        duration_ms: int | None = None
        for stream in info.get("streams") or []:
            if stream.get("codec_type") == "video" and width is None:
                width = int(stream["width"]) if stream.get("width") else None
                height = int(stream["height"]) if stream.get("height") else None
            if duration_ms is None and stream.get("duration"):
                try:
                    duration_ms = int(round(float(stream["duration"]) * 1000.0))
                except (TypeError, ValueError):
                    pass
        if duration_ms is None and (info.get("format") or {}).get("duration"):
            try:
                duration_ms = int(round(float(info["format"]["duration"]) * 1000.0))
            except (TypeError, ValueError):
                pass
        return {"width": width, "height": height, "duration_ms": duration_ms}

    try:
        return await asyncio.to_thread(_run)
    except Exception:
        return {"width": None, "height": None, "duration_ms": None}


async def extract_video_thumbnail(video_path: Path, out_path: Path) -> bool:
    """Extract a single JPEG thumbnail frame using ffmpeg (returns False on non-video/error)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or not video_path.is_file():
        return False

    def _run() -> bool:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-v", "error",
                "-ss", "00:00:00.2",
                "-i", str(video_path),
                "-frames:v", "1",
                "-q:v", "4",
                str(out_path),
            ],
            capture_output=True,
            timeout=15,
        )
        return proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0

    try:
        return await asyncio.to_thread(_run)
    except Exception:
        return False


async def faststart_mp4(in_path: Path, out_path: Path) -> bool:
    """Remux MP4 with moov atom moved to front for instant mobile HTTP 206 streaming."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or not in_path.is_file():
        return False

    def _run() -> bool:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-v", "error",
                "-i", str(in_path),
                "-c", "copy",
                "-movflags", "+faststart",
                str(out_path),
            ],
            capture_output=True,
            timeout=20,
        )
        return proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0

    try:
        return await asyncio.to_thread(_run)
    except Exception:
        return False
