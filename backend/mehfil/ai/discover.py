"""Optional Giphy Discover Similar adapter with q<=50 clamping & pgvector fallback."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

import httpx
from psycopg import AsyncConnection

from mehfil.ai.base import AIProvider
from mehfil.config import Settings
from mehfil.db.search import find_similar_items, hybrid_search

logger = logging.getLogger(__name__)

GIPHY_SEARCH_URL = "https://api.giphy.com/v1/gifs/search"


def clamp_giphy_query(raw: str, max_len: int = 50) -> str:
    """Normalize whitespace and clamp query string to <= max_len chars on word boundary."""
    cleaned = " ".join((raw or "").split())
    if len(cleaned) <= max_len:
        return cleaned
    truncated = cleaned[:max_len].rstrip()
    if " " in truncated:
        word_cut = truncated.rsplit(" ", 1)[0].rstrip()
        if word_cut:
            return word_cut
    return truncated


async def _fetch_giphy(
    api_key: str,
    query: str,
    limit: int,
) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.get(
            GIPHY_SEARCH_URL,
            params={
                "api_key": api_key,
                "q": query,
                "limit": max(1, min(limit, 25)),
                "rating": "pg-13",
            },
        )
        resp.raise_for_status()
        payload = resp.json()

    items: list[dict[str, Any]] = []
    for entry in payload.get("data", []):
        images = entry.get("images") or {}
        fixed = images.get("fixed_width") or {}
        orig = images.get("original") or {}
        preview_url = (
            fixed.get("url")
            or orig.get("url")
            or ""
        )
        mp4_url = fixed.get("mp4") or orig.get("mp4")
        gif_url = orig.get("url") or fixed.get("url")
        if not preview_url:
            continue
        items.append(
            {
                "giphy_id": str(entry.get("id") or ""),
                "title": str(entry.get("title") or "GIF"),
                "preview_url": str(preview_url),
                "mp4_url": str(mp4_url) if mp4_url else None,
                "gif_url": str(gif_url) if gif_url else None,
                "source_url": str(entry.get("url") or gif_url or preview_url),
            }
        )
    return items


async def discover_similar_by_query(
    conn: AsyncConnection[dict[str, Any]],
    *,
    query: str,
    ai_provider: AIProvider,
    settings: Settings,
    limit: int = 8,
    exclude_item_id: UUID | None = None,
) -> dict[str, Any]:
    """Query Giphy when configured, cleanly falling back to internal pgvector matches."""
    query_used = clamp_giphy_query(query, max_len=50)
    internal_items: list[dict[str, Any]] = []

    if exclude_item_id is not None:
        sim = await find_similar_items(
            conn,
            exclude_item_id,
            limit=limit,
            hnsw_ef_search=settings.hnsw_ef_search,
        )
        if sim is not None:
            internal_items = [
                {"item": row.item, "similarity": row.similarity}
                for row in sim.items
            ]
    elif query_used:
        q_vec = await ai_provider.embed_text(query_used)
        res = await hybrid_search(
            conn,
            query=query_used,
            query_embedding=q_vec,
            limit=limit,
            rrf_k=settings.rrf_k,
            w_semantic=settings.rrf_w_semantic,
            w_fts=settings.rrf_w_fts,
            w_trgm=settings.rrf_w_trgm,
            word_similarity_threshold=settings.trgm_word_similarity_threshold,
            hnsw_ef_search=settings.hnsw_ef_search,
        )
        internal_items = [
            {
                "item": row.item,
                "similarity": float(
                    row.xray.semantic_score
                    if row.xray.semantic_score is not None
                    else min(1.0, row.xray.rrf_score * 20.0)
                ),
            }
            for row in res.results
        ]

    if not settings.giphy_enabled:
        return {
            "source": "internal_pgvector",
            "giphy_enabled": False,
            "query_used": query_used,
            "fallback_reason": "GIPHY_API_KEY not configured — showing vault pgvector matches",
            "external_items": [],
            "internal_items": internal_items,
        }

    if not query_used:
        return {
            "source": "internal_pgvector",
            "giphy_enabled": True,
            "query_used": "",
            "fallback_reason": "Empty discovery query — showing vault pgvector matches",
            "external_items": [],
            "internal_items": internal_items,
        }

    try:
        external_items = await _fetch_giphy(settings.giphy_api_key.strip(), query_used, limit)
    except Exception as exc:
        logger.warning("Giphy API request failed, falling back to pgvector: %s", exc)
        return {
            "source": "internal_pgvector",
            "giphy_enabled": True,
            "query_used": query_used,
            "fallback_reason": f"Giphy unavailable ({type(exc).__name__}) — showing vault pgvector matches",
            "external_items": [],
            "internal_items": internal_items,
        }

    return {
        "source": "giphy",
        "giphy_enabled": True,
        "query_used": query_used,
        "fallback_reason": None,
        "external_items": external_items,
        "internal_items": internal_items,
    }
