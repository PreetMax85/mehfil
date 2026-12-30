"""Hybrid RRF search endpoint (/api/v1/search)."""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request

from mehfil.db.repositories import ALLOWED_MEDIA_CATEGORIES, slugify_tag
from mehfil.db.search import SearchResponse, SortMode, hybrid_search

logger = logging.getLogger(__name__)
router = APIRouter(tags=["search"])


def parse_categories_param(category: str | None, categories: str | None) -> list[str] | None:
    raw: list[str] = []
    if category:
        raw.extend(p.strip() for p in category.split(",") if p.strip())
    if categories:
        raw.extend(p.strip() for p in categories.split(",") if p.strip())
    if not raw:
        return None
    deduped = list(dict.fromkeys(raw))
    invalid = [c for c in deduped if c not in ALLOWED_MEDIA_CATEGORIES]
    if invalid:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported media_category filter(s): {', '.join(invalid)}",
        )
    return deduped


@router.get("/search", response_model=SearchResponse)
async def search_vault(
    request: Request,
    q: str = Query(default="", max_length=500),
    category: str | None = Query(default=None),
    categories: str | None = Query(default=None),
    favorites_only: bool = Query(default=False),
    pinned_offline: bool = Query(default=False),
    tag: str | None = Query(default=None),
    collection_id: UUID | None = Query(default=None),
    sort: SortMode = Query(default="recent"),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    w_sem: float | None = Query(default=None, ge=0.0, le=20.0),
    w_fts: float | None = Query(default=None, ge=0.0, le=20.0),
    w_trg: float | None = Query(default=None, ge=0.0, le=20.0),
    rrf_k: float | None = Query(default=None, gt=0.0, le=500.0),
) -> SearchResponse:
    settings = request.app.state.settings
    pool = request.app.state.pool
    ai_provider = request.app.state.ai_provider

    # Strip NUL bytes defensively so PostgreSQL UTF-8 text parameters never 500
    clean_q = q.replace("\x00", " ").strip()
    cat_list = parse_categories_param(category, categories)

    q_vec = None
    if clean_q:
        try:
            q_vec = await asyncio.wait_for(ai_provider.embed_text(clean_q), timeout=5.0)
        except Exception as exc:
            logger.warning(
                "Query embedding failed (%s); falling back to FTS + Hinglish trigram",
                exc,
            )

    async with pool.connection() as conn:
        result = await hybrid_search(
            conn,
            query=clean_q,
            query_embedding=q_vec,
            categories=cat_list,
            favorites_only=favorites_only,
            pinned_offline=pinned_offline,
            tag_slug=slugify_tag(tag) if tag and tag.strip() else None,
            collection_id=collection_id,
            sort=sort,
            limit=limit,
            offset=offset,
            rrf_k=rrf_k if rrf_k is not None else settings.rrf_k,
            w_semantic=w_sem if w_sem is not None else settings.rrf_w_semantic,
            w_fts=w_fts if w_fts is not None else settings.rrf_w_fts,
            w_trgm=w_trg if w_trg is not None else settings.rrf_w_trgm,
            candidate_limit=settings.search_candidate_limit,
            word_similarity_threshold=settings.trgm_word_similarity_threshold,
            hnsw_ef_search=settings.hnsw_ef_search,
        )
    return result
