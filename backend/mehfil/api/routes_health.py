"""Health and vault statistics routes (/api/v1/health, /api/v1/stats)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from mehfil.api.schemas import HealthResponse, StatsResponse
from mehfil.db.repositories import check_db_health, get_vault_stats

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def get_health(request: Request) -> HealthResponse:
    settings = request.app.state.settings
    pool = request.app.state.pool
    async with pool.connection() as conn:
        db_info = await check_db_health(conn)
    return HealthResponse(
        status="ok" if db_info["db_ok"] else "degraded",
        db_ok=bool(db_info["db_ok"]),
        pgvector_version=db_info.get("pgvector_version"),
        pg_trgm_ok=bool(db_info.get("pg_trgm_ok")),
        ai_provider=settings.ai_provider,
        downloader_mode=settings.downloader_mode,
        storage_backend=settings.normalized_storage_backend,
        giphy_enabled=settings.giphy_enabled,
        telegram_enabled=settings.telegram_enabled,
    )


@router.get("/stats", response_model=StatsResponse)
async def get_stats(request: Request) -> StatsResponse:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        stats = await get_vault_stats(conn)
    return StatsResponse(**stats)
