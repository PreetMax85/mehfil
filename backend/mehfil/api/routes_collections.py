"""Collections and tags endpoints (/api/v1/collections, /api/v1/tags)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request

from mehfil.api.schemas import CollectionAddItemRequest, CollectionCreateRequest
from mehfil.db.repositories import (
    ALLOWED_TAG_KINDS,
    add_item_to_collection,
    create_collection,
    get_item_by_id,
    list_collections,
    list_tags,
)

router = APIRouter(tags=["collections"])


@router.get("/collections")
async def get_collections_route(request: Request) -> dict[str, Any]:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        cols = await list_collections(conn)
    return {"collections": cols}


@router.post("/collections", status_code=201)
async def create_collection_route(
    request: Request,
    body: CollectionCreateRequest,
) -> dict[str, Any]:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        col = await create_collection(
            conn,
            name=body.name.strip(),
            slug=body.slug,
            description=body.description,
            is_offline_deck=body.is_offline_deck,
        )
    return col


@router.post("/collections/{collection_id}/items", status_code=201)
async def add_collection_item_route(
    request: Request,
    collection_id: UUID,
    body: CollectionAddItemRequest,
) -> dict[str, Any]:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT id FROM collections WHERE id = %s::uuid",
                (collection_id,),
            )
            if await cur.fetchone() is None:
                raise HTTPException(status_code=404, detail="Collection not found")
        if await get_item_by_id(conn, body.item_id) is None:
            raise HTTPException(status_code=404, detail="Item not found")
        row = await add_item_to_collection(
            conn,
            collection_id,
            body.item_id,
            position=body.position,
        )
    return row


@router.get("/tags")
async def get_tags_route(
    request: Request,
    kind: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    if kind is not None and kind not in ALLOWED_TAG_KINDS:
        raise HTTPException(status_code=422, detail=f"Invalid tag kind: {kind!r}")
    pool = request.app.state.pool
    async with pool.connection() as conn:
        tags = await list_tags(conn, kind=kind, limit=limit)
    return {"tags": tags}
