"""FastAPI application factory with lifespan, CORS, error envelope & /api/v1 routers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from mehfil.ai.factory import create_ai_provider
from mehfil.api import (
    routes_collections,
    routes_health,
    routes_ingest,
    routes_items,
    routes_jobs,
    routes_media,
    routes_search,
    routes_trending,
)
from mehfil.config import Settings, get_settings, reset_settings_cache
from mehfil.db.pool import open_pool_with_migrations
from mehfil.storage.factory import create_blob_storage

logger = logging.getLogger(__name__)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure the Mehfil FastAPI application."""
    if settings_override is None:
        reset_settings_cache()
        settings = get_settings()
    else:
        settings = settings_override

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool, mig_summary = await open_pool_with_migrations(
            settings.database_url,
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
            timeout=settings.db_pool_timeout,
        )
        storage = create_blob_storage(settings)
        ai_provider = create_ai_provider(settings)

        app.state.settings = settings
        app.state.pool = pool
        app.state.storage = storage
        app.state.ai_provider = ai_provider
        app.state.watch_inbox_last_scan_at = None

        logger.info(
            "Mehfil API started (migrations applied=%d, ai=%s, downloader=%s, storage=%s)",
            len(mig_summary.applied),
            ai_provider.provider_name,
            settings.downloader_mode,
            storage.backend_name,
        )
        try:
            yield
        finally:
            await pool.close()
            logger.info("Mehfil API pool closed.")

    app = FastAPI(
        title="Mehfil API",
        version="0.1.0",
        description="Private self-hosted entertainment vault with PostgreSQL 17 Hybrid RRF Search.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Content-Range", "Accept-Ranges", "ETag", "Content-Length"],
    )

    @app.exception_handler(ValueError)
    async def value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"detail": str(exc), "error_code": "BAD_REQUEST"},
        )

    api_prefix = "/api/v1"
    app.include_router(routes_health.router, prefix=api_prefix)
    app.include_router(routes_search.router, prefix=api_prefix)
    app.include_router(routes_items.router, prefix=api_prefix)
    app.include_router(routes_ingest.router, prefix=api_prefix)
    app.include_router(routes_jobs.router, prefix=api_prefix)
    app.include_router(routes_media.router, prefix=api_prefix)
    app.include_router(routes_collections.router, prefix=api_prefix)
    app.include_router(routes_trending.router, prefix=api_prefix)

    return app


app = create_app()
