"""Background queue status, retry, and cancel routes (/api/v1/jobs)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request

from mehfil.api.schemas import JobActionResponse
from mehfil.db.queue import (
    ALLOWED_JOB_STATUSES,
    cancel_job,
    count_jobs_by_status,
    get_job,
    list_jobs,
    retry_job,
)
from mehfil.db.repositories import ALLOWED_SOURCE_CHANNELS
from mehfil.ingestion.watch_inbox import get_watch_inbox_status

router = APIRouter(tags=["jobs"])


@router.get("/jobs")
async def get_jobs_route(
    request: Request,
    status: str | None = Query(default=None),
    source_channel: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    if status is not None and status not in ALLOWED_JOB_STATUSES:
        raise HTTPException(status_code=422, detail=f"Invalid job status filter: {status!r}")
    if source_channel is not None and source_channel not in ALLOWED_SOURCE_CHANNELS:
        raise HTTPException(
            status_code=422, detail=f"Invalid source_channel filter: {source_channel!r}"
        )

    settings = request.app.state.settings
    pool = request.app.state.pool
    last_scan_at = getattr(request.app.state, "watch_inbox_last_scan_at", None)

    async with pool.connection() as conn:
        counts = await count_jobs_by_status(conn)
        jobs = await list_jobs(
            conn,
            status=status,
            source_channel=source_channel,
            limit=limit,
            offset=offset,
        )
        watch_info = await get_watch_inbox_status(conn, settings, last_scan_at=last_scan_at)

    return {
        "counts_by_status": counts,
        "jobs": jobs,
        "watch_inbox": watch_info,
    }


@router.post("/jobs/{job_id}/retry", response_model=JobActionResponse)
async def retry_job_route(request: Request, job_id: UUID) -> JobActionResponse:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        existing = await get_job(conn, job_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Job not found")
        updated = await retry_job(conn, job_id)
        if updated is None:
            current = await get_job(conn, job_id)
            actual_status = current["status"] if current is not None else existing["status"]
            raise HTTPException(
                status_code=409,
                detail=f"Job in status '{actual_status}' cannot be retried",
            )
    return JobActionResponse(job_id=job_id, status=str(updated["status"]))


@router.post("/jobs/{job_id}/cancel", response_model=JobActionResponse)
async def cancel_job_route(request: Request, job_id: UUID) -> JobActionResponse:
    pool = request.app.state.pool
    async with pool.connection() as conn:
        existing = await get_job(conn, job_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Job not found")
        updated = await cancel_job(conn, job_id)
        if updated is None:
            current = await get_job(conn, job_id)
            actual_status = current["status"] if current is not None else existing["status"]
            raise HTTPException(
                status_code=409,
                detail=f"Job in status '{actual_status}' cannot be cancelled",
            )
    return JobActionResponse(job_id=job_id, status=str(updated["status"]))
