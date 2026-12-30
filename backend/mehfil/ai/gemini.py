"""Google Gemini Flash structured extraction & gemini-embedding-2 (768-dim, NO task_type)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
from pathlib import Path
import tempfile
import time
from typing import Any

from google import genai
from google.genai import types
from PIL import Image

from mehfil.ai.schemas import AIEnrichmentSchema
from mehfil.config import Settings
from mehfil.ingestion.downloader import RateLimitError
from mehfil.ingestion.media_processor import safe_extension

logger = logging.getLogger(__name__)

# Stay safely under Gemini's 20 MB base64-encoded inline request payload limit
_MAX_INLINE_BYTES = 14 * 1024 * 1024

_FLASH_MEDIA_MIMES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/heic",
        "image/heif",
        "video/mp4",
        "video/webm",
        "video/quicktime",
        "audio/mpeg",
        "audio/wav",
        "audio/mp4",
        "audio/ogg",
        "audio/aac",
        "audio/flac",
    }
)
_EMBED_IMAGE_MIMES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/bmp",
        "image/heic",
        "image/heif",
        "image/avif",
    }
)
_EMBED_VIDEO_MIMES = frozenset({"video/mp4", "video/mpeg"})
_EMBED_AUDIO_MIMES = frozenset({"audio/mpeg", "audio/wav"})
_EMBED_ALL_MIMES = _EMBED_IMAGE_MIMES | _EMBED_VIDEO_MIMES | _EMBED_AUDIO_MIMES

_EXTRACTION_PROMPT = """\
You are indexing a personal entertainment vault called Mehfil containing memes,
GIFs, Instagram Reels, Reddit clips, Hindi/Urdu shayaris (Devanagari, Urdu Nastaliq,
and Roman Hinglish), voice clips, and background tunes.

Extract concise, searchable metadata matching the requested JSON schema:
- Preserve any Devanagari or Urdu Nastaliq script VERBATIM in `original_script`.
- Always provide phonetic `romanized_hinglish` when Hindi/Urdu is present.
- Capture on-screen meme text in `ocr_text` and spoken dialogue in `spoken_transcript`.
- Add 3-6 concise lowercase `mood_tags` and 2-5 `situation_triggers` (when to send this to friends).
- Never invent tags unrelated to the media or text.
"""


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        out = [0.0] * len(vec)
        if out:
            out[0] = 1.0
        return out
    return [v / norm for v in vec]


def _normalize_media_for_gemini(
    media_bytes: bytes,
    mime_type: str,
    allowed_mimes: frozenset[str],
) -> tuple[bytes, str] | None:
    """Convert GIFs to first-frame PNG and filter to supported Gemini MIME types."""
    base_mime = (mime_type or "").split(";", 1)[0].strip().lower()
    if base_mime == "image/gif":
        try:
            with Image.open(io.BytesIO(media_bytes)) as img:
                frame = img.convert("RGB")
                buf = io.BytesIO()
                frame.save(buf, format="PNG")
                media_bytes = buf.getvalue()
                base_mime = "image/png"
        except Exception as exc:
            logger.warning("Failed to convert GIF first frame to PNG for Gemini: %s", exc)
            return None

    if base_mime not in allowed_mimes:
        return None
    return media_bytes, base_mime


def _is_rate_limit_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if code == 429:
        return True
    msg = str(exc).upper()
    return "RESOURCE_EXHAUSTED" in msg or "429" in msg or "RATE LIMIT" in msg or "QUOTA" in msg


class GeminiAIProvider:
    """Real Google GenAI SDK adapter using Gemini Flash + gemini-embedding-2."""

    provider_name = "gemini"

    def __init__(self, settings: Settings) -> None:
        if not settings.gemini_api_key.strip():
            raise ValueError("GEMINI_API_KEY must be set when AI_PROVIDER=gemini.")
        self._client = genai.Client(
            api_key=settings.gemini_api_key.strip(),
            http_options=types.HttpOptions(timeout=60_000),
        )
        self.extractor_model = settings.gemini_flash_model
        self.embedding_model = settings.gemini_embedding_model
        self.embedding_dimensions = settings.embedding_dimensions

    def _upload_large_file_and_wait(
        self,
        media_bytes: bytes,
        mime_type: str,
        filename: str,
    ) -> Any:
        ext = safe_extension(filename, mime_type)
        with tempfile.NamedTemporaryFile(suffix=ext, delete=True) as tmp:
            tmp.write(media_bytes)
            tmp.flush()
            uploaded = self._client.files.upload(
                file=Path(tmp.name),
                config=types.UploadFileConfig(mime_type=mime_type),
            )
        # Wait briefly if Gemini needs to finish video/audio processing
        file_name = getattr(uploaded, "name", None)
        deadline = time.monotonic() + 30.0
        while file_name and time.monotonic() < deadline:
            state = getattr(uploaded, "state", None)
            state_name = getattr(state, "name", str(state or "")).upper()
            if state_name in ("", "ACTIVE"):
                break
            if state_name == "FAILED":
                raise RuntimeError(f"Gemini Files API processing failed for {filename or file_name}")
            time.sleep(1.5)
            uploaded = self._client.files.get(name=file_name)
        return uploaded

    async def enrich_media(
        self,
        *,
        text_hint: str = "",
        title_hint: str = "",
        media_category_hint: str | None = None,
        media_bytes: bytes | None = None,
        mime_type: str | None = None,
        filename: str = "",
        source_url: str | None = None,
    ) -> AIEnrichmentSchema:
        parts: list[Any] = [_EXTRACTION_PROMPT]
        hints: list[str] = []
        if title_hint:
            hints.append(f"Title hint: {title_hint}")
        if text_hint:
            hints.append(f"Text / caption: {text_hint}")
        if media_category_hint:
            hints.append(f"Suggested category: {media_category_hint}")
        if filename:
            hints.append(f"Filename: {filename}")
        if source_url:
            hints.append(f"Source URL: {source_url}")
        if hints:
            parts.append("\n".join(hints))

        norm_media = (
            _normalize_media_for_gemini(media_bytes, mime_type, _FLASH_MEDIA_MIMES)
            if media_bytes and mime_type
            else None
        )

        def _call() -> AIEnrichmentSchema:
            uploaded_file: Any = None
            req_parts = list(parts)
            try:
                if norm_media is not None:
                    nbytes, nmime = norm_media
                    if len(nbytes) <= _MAX_INLINE_BYTES:
                        req_parts.append(types.Part.from_bytes(data=nbytes, mime_type=nmime))
                    else:
                        try:
                            uploaded_file = self._upload_large_file_and_wait(nbytes, nmime, filename)
                            req_parts.append(uploaded_file)
                        except Exception as upload_exc:
                            logger.warning(
                                "Gemini Files API upload failed for %s (%s); enriching from text hints",
                                filename,
                                upload_exc,
                            )

                response = self._client.models.generate_content(
                    model=self.extractor_model,
                    contents=req_parts,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=AIEnrichmentSchema,
                    ),
                )
                raw_text = response.text or "{}"
                data = json.loads(raw_text)
                return AIEnrichmentSchema.model_validate(data)
            except Exception as exc:
                if _is_rate_limit_error(exc):
                    raise RateLimitError(f"Gemini rate limited during enrich_media: {exc}") from exc
                raise
            finally:
                file_name = getattr(uploaded_file, "name", None) if uploaded_file is not None else None
                if file_name:
                    try:
                        self._client.files.delete(name=file_name)
                    except Exception:
                        pass

        return await asyncio.to_thread(_call)

    async def embed_text(self, text: str) -> list[float]:
        return await self.embed_multimodal(text=text)

    async def embed_multimodal(
        self,
        *,
        text: str,
        media_bytes: bytes | None = None,
        mime_type: str | None = None,
    ) -> list[float]:
        contents: list[Any] = []
        if text.strip():
            contents.append(text.strip())
        if media_bytes and mime_type:
            norm_media = _normalize_media_for_gemini(media_bytes, mime_type, _EMBED_ALL_MIMES)
            if norm_media is not None and len(norm_media[0]) <= _MAX_INLINE_BYTES:
                contents.append(
                    types.Part.from_bytes(data=norm_media[0], mime_type=norm_media[1])
                )
        if not contents:
            contents.append("mehfil")

        def _call() -> list[float]:
            try:
                # Explicitly omit `task_type` per gemini-embedding-2 contract.
                response = self._client.models.embed_content(
                    model=self.embedding_model,
                    contents=contents,
                    config=types.EmbedContentConfig(
                        output_dimensionality=self.embedding_dimensions,
                    ),
                )
            except Exception as exc:
                if _is_rate_limit_error(exc):
                    raise RateLimitError(
                        f"Gemini rate limited during embed_content: {exc}"
                    ) from exc
                raise
            embeddings = response.embeddings or []
            if not embeddings or not embeddings[0].values:
                raise RuntimeError("Gemini embed_content returned empty embedding vector.")
            return _l2_normalize([float(x) for x in embeddings[0].values])

        return await asyncio.to_thread(_call)
