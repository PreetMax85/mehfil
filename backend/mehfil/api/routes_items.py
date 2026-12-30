"""Item CRUD, favorite, pin-offline, share telemetry, similar, discover, duplicates & pocket-deck routes."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response

from mehfil.ai.discover import discover_similar_by_query
from mehfil.api.routes_search import parse_categories_param
from mehfil.api.schemas import (
    DuplicatesResponse,
    FavoriteToggleRequest,
    FavoriteToggleResponse,
    ItemPatchRequest,
    ItemsListResponse,
    PinOfflineToggleRequest,
    PocketDeckResponse,
    SharedTelemetryResponse,
)
from mehfil.db.repositories import (
    delete_item,
    find_item_near_duplicates,
    get_item_by_id,
    get_pocket_deck,
    increment_share_count,
    list_items,
    slugify_tag,
    toggle_favorite,
    toggle_pin_offline,
    update_item,
)
from mehfil.db.search import find_similar_items

router = APIRouter(tags=["items"])


@router.get("/items", response_model=ItemsListResponse)
async def get_items(
    request: Request,
    category: str | None = Query(default=None),
    categories: str | None = Query(default=None),
    favorites_only: bool = Query(default=False),
    pinned_offline: bool = Query(default=False),
    tag: str | None = Query(default=None),
    collection_id: UUID | None = Query(default=None),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ItemsListResponse:
    cat_list = parse_categories_param(category, categories)
    pool = request.app.state.pool
    async with pool.connection() as conn:
        items, total = await list_items(
            conn,
            categories=cat_list,
            favorites_only=favorites_only,
            pinned_offline=pinned_offline,
            tag_slug=slugify_tag(tag) if tag and tag.strip() else None,
            collection_id=collection_id,
            limit=limit,
            offset=offset,
        )
    return ItemsListResponse(items=items, total=total)


@router.get("/pocket-deck", response_model=PocketDeckResponse)
async def get_pocket_deck_route(request: Request) -> PocketDeckResponse:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        deck = await get_pocket_deck(conn)
    return PocketDeckResponse(**deck)


@router.get("/discover/similar")
async def discover_similar_query_route(
    request: Request,
    q: str = Query(default="", max_length=300),
    limit: int = Query(default=8, ge=1, le=24),
) -> dict[str, Any]:
    settings = request.app.state.settings
    pool = request.app.state.pool
    ai_provider = request.app.state.ai_provider
    clean_q = q.replace("\x00", " ").strip()
    async with pool.connection() as conn:
        return await discover_similar_by_query(
            conn,
            query=clean_q,
            ai_provider=ai_provider,
            settings=settings,
            limit=limit,
        )


@router.get("/items/{item_id}")
async def get_item_detail(request: Request, item_id: UUID) -> dict[str, Any]:
    pool = request.app.state.pool
    settings = request.app.state.settings
    async with pool.connection() as conn:
        item = await get_item_by_id(
            conn,
            item_id,
            include_detail=True,
            phash_max_distance=settings.phash_default_max_distance,
        )
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return item


@router.patch("/items/{item_id}")
async def patch_item(
    request: Request,
    item_id: UUID,
    body: ItemPatchRequest,
) -> dict[str, Any]:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        updated = await update_item(
            conn,
            item_id,
            title=body.title,
            media_category=body.media_category,
            user_note=body.user_note,
            is_favorite=body.is_favorite,
            is_pinned_offline=body.is_pinned_offline,
            tags=body.tags,
        )
    if updated is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return updated


@router.delete("/items/{item_id}", status_code=204)
async def remove_item(request: Request, item_id: UUID) -> Response:
    pool = request.app.state.pool
    storage = request.app.state.storage
    async with pool.connection() as conn:
        media_rows = await delete_item(conn, item_id)
    if media_rows is None:
        raise HTTPException(status_code=404, detail="Item not found")

    # Best-effort blob cleanup (only if no other item_media row still references the key)
    async with pool.connection() as conn:
        for m in media_rows:
            key = m.get("storage_key")
            if not key:
                continue
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT COUNT(*)::int AS cnt FROM item_media WHERE storage_key = %s",
                    (key,),
                )
                ref = await cur.fetchone()
            if ref and int(ref["cnt"]) == 0:
                try:
                    await storage.delete(key)
                except Exception:
                    pass
    return Response(status_code=204)


@router.post("/items/{item_id}/favorite", response_model=FavoriteToggleResponse)
async def toggle_favorite_route(
    request: Request,
    item_id: UUID,
    body: FavoriteToggleRequest | None = Body(default=None),
) -> FavoriteToggleResponse:
    pool = request.app.state.pool
    desired = body.is_favorite if body is not None else None
    async with pool.connection() as conn:
        row = await toggle_favorite(conn, item_id, desired)
    if row is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return FavoriteToggleResponse(**row)


@router.post("/items/{item_id}/pin-offline", response_model=FavoriteToggleResponse)
async def toggle_pin_offline_route(
    request: Request,
    item_id: UUID,
    body: PinOfflineToggleRequest | None = Body(default=None),
) -> FavoriteToggleResponse:
    pool = request.app.state.pool
    desired = body.is_pinned_offline if body is not None else None
    async with pool.connection() as conn:
        row = await toggle_pin_offline(conn, item_id, desired)
    if row is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return FavoriteToggleResponse(**row)


@router.post("/items/{item_id}/shared", response_model=SharedTelemetryResponse)
async def mark_shared_route(request: Request, item_id: UUID) -> SharedTelemetryResponse:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        row = await increment_share_count(conn, item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return SharedTelemetryResponse(**row)


@router.get("/items/{item_id}/similar")
async def get_similar_route(
    request: Request,
    item_id: UUID,
    limit: int = Query(default=8, ge=1, le=24),
) -> dict[str, Any]:
    pool = request.app.state.pool
    settings = request.app.state.settings
    async with pool.connection() as conn:
        res = await find_similar_items(
            conn,
            item_id,
            limit=limit,
            hnsw_ef_search=settings.hnsw_ef_search,
        )
    if res is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return res.model_dump(mode="json")


@router.get("/items/{item_id}/discover")
async def discover_for_item_route(
    request: Request,
    item_id: UUID,
    limit: int = Query(default=8, ge=1, le=24),
) -> dict[str, Any]:
    pool = request.app.state.pool
    settings = request.app.state.settings
    ai_provider = request.app.state.ai_provider
    async with pool.connection() as conn:
        item = await get_item_by_id(conn, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Item not found")
        mood_hint = " ".join((item.get("mood_tags") or [])[:3])
        query_seed = f"{item.get('title') or ''} {mood_hint}".strip()
        return await discover_similar_by_query(
            conn,
            query=query_seed,
            ai_provider=ai_provider,
            settings=settings,
            limit=limit,
            exclude_item_id=item_id,
        )


@router.get("/items/{item_id}/duplicates", response_model=DuplicatesResponse)
async def get_duplicates_route(
    request: Request,
    item_id: UUID,
    max_distance: int = Query(default=8, ge=0, le=64),
) -> DuplicatesResponse:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        item = await get_item_by_id(conn, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Item not found")
        dups = await find_item_near_duplicates(conn, item_id, max_distance=max_distance)
    return DuplicatesResponse(
        item_id=item_id,
        threshold=max_distance,
        duplicates=dups,
    )
