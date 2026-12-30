"""Weekly Trending Drop staging inbox routes (list, refresh, keep, dismiss)."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request

from mehfil.ingestion.trending import (
    dismiss_trending_drop,
    keep_trending_drop,
    list_trending_drops,
    refresh_trending_drops,
)

router = APIRouter(tags=["trending"])


@router.get("/trending")
async def get_trending_drops_route(
    request: Request,
    status: Literal["pending", "kept", "dismissed", "all"] = Query(default="pending"),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, Any]:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        return await list_trending_drops(conn, status=status, limit=limit)


@router.post("/trending/refresh")
async def refresh_trending_drops_route(request: Request) -> dict[str, int]:
    pool = request.app.state.pool
    settings = request.app.state.settings
    async with pool.connection() as conn:
        return await refresh_trending_drops(conn, settings)


@router.post("/trending/{drop_id}/keep")
async def keep_trending_drop_route(request: Request, drop_id: UUID) -> dict[str, Any]:
    pool = request.app.state.pool
    settings = request.app.state.settings
    async with pool.connection() as conn:
        res = await keep_trending_drop(
            conn,
            drop_id,
            max_attempts=settings.worker_max_attempts,
        )
    if res is None:
        raise HTTPException(status_code=404, detail="Trending drop not found")
    return res


@router.post("/trending/{drop_id}/dismiss")
async def dismiss_trending_drop_route(request: Request, drop_id: UUID) -> dict[str, Any]:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        res = await dismiss_trending_drop(conn, drop_id)
    if res is None:
        raise HTTPException(status_code=404, detail="Trending drop not found")
    return res
