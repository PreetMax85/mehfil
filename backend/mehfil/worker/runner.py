"""Async worker runner with dedicated LISTEN/NOTIFY wakeup, SKIP LOCKED pool & stale reaper."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import os
import signal
import socket
from typing import Any

from mehfil.ai.factory import create_ai_provider
from mehfil.config import Settings, get_settings
from mehfil.db.pool import open_pool_with_migrations
from mehfil.db.queue import claim_next_job, listen_for_jobs, reap_stale_locks
from mehfil.ingestion.telegram_bot import TelegramBotAdapter
from mehfil.ingestion.trending import get_latest_trending_fetch_at, refresh_trending_drops
from mehfil.ingestion.watch_inbox import scan_watch_inbox
from mehfil.storage.factory import create_blob_storage
from mehfil.worker.handlers import process_job

logger = logging.getLogger(__name__)


class WorkerRunner:
    """Runs concurrent SKIP LOCKED job consumers woken by PostgreSQL LISTEN/NOTIFY."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        concurrency: int | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.concurrency = max(1, concurrency or self.settings.worker_concurrency)
        self.worker_prefix = f"{socket.gethostname()}-{os.getpid()}"
        self.stop_event = asyncio.Event()
        self.wakeup_event = asyncio.Event()

    def request_stop(self) -> None:
        self.stop_event.set()
        self.wakeup_event.set()

    async def _listen_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                async for _payload in listen_for_jobs(
                    self.settings.database_url,
                    channel=self.settings.queue_notify_channel,
                    timeout=self.settings.worker_poll_fallback_seconds,
                    stop_event=self.stop_event,
                ):
                    self.wakeup_event.set()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("LISTEN connection dropped (%s); reconnecting...", exc)
                try:
                    await asyncio.wait_for(self.stop_event.wait(), timeout=2.0)
                except TimeoutError:
                    pass

    async def _reaper_loop(self, pool: Any) -> None:
        while not self.stop_event.is_set():
            try:
                async with pool.connection() as conn:
                    reaped = await reap_stale_locks(
                        conn,
                        stale_minutes=self.settings.worker_stale_lock_minutes,
                    )
                if reaped:
                    logger.info("Reaped %d stale worker lock(s)", len(reaped))
                    self.wakeup_event.set()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Stale-lock reaper error: %s", exc)
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=30.0)
            except TimeoutError:
                pass

    async def _watch_inbox_loop(self, pool: Any) -> None:
        # Sleep first so explicit API scans / test drops are not raced on cold worker spawn
        while not self.stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self.stop_event.wait(),
                    timeout=self.settings.watch_inbox_poll_seconds,
                )
                break
            except TimeoutError:
                pass
            try:
                async with pool.connection() as conn:
                    res = await scan_watch_inbox(conn, self.settings)
                if res["enqueued"] > 0:
                    logger.info("Watch inbox queued %d new file(s)", res["enqueued"])
                    self.wakeup_event.set()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Watch inbox poll error: %s", exc)

    async def _trending_loop(self, pool: Any) -> None:
        # Wait briefly on startup so restarts never hammer Reddit
        try:
            await asyncio.wait_for(self.stop_event.wait(), timeout=60.0)
            return
        except TimeoutError:
            pass

        poll_interval_seconds = self.settings.trending_poll_hours * 3600.0
        while not self.stop_event.is_set():
            try:
                async with pool.connection() as conn:
                    latest = await get_latest_trending_fetch_at(conn)
                    now = datetime.now(timezone.utc)
                    is_stale = latest is None or (now - latest).total_seconds() >= poll_interval_seconds
                    if is_stale:
                        res = await refresh_trending_drops(conn, self.settings)
                        logger.info(
                            "Weekly trending refresh complete (fetched=%d, added=%d, skipped=%d)",
                            res["fetched"],
                            res["added"],
                            res["skipped"],
                        )
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Weekly trending refresh error: %s", exc)
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=21600.0)
            except TimeoutError:
                pass

    async def _consumer_loop(
        self,
        slot: int,
        pool: Any,
        storage: Any,
        ai_provider: Any,
    ) -> None:
        worker_id = f"{self.worker_prefix}-w{slot}"
        while not self.stop_event.is_set():
            try:
                async with pool.connection() as conn:
                    job = await claim_next_job(conn, worker_id)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Worker %s claim error: %s", worker_id, exc)
                await asyncio.sleep(0.5)
                continue

            if job is None:
                self.wakeup_event.clear()
                try:
                    await asyncio.wait_for(
                        self.wakeup_event.wait(),
                        timeout=min(1.0, self.settings.worker_poll_fallback_seconds),
                    )
                except TimeoutError:
                    pass
                continue

            await process_job(pool, job, storage, ai_provider, self.settings)
            # Wake sibling consumers in case more jobs remain ready
            self.wakeup_event.set()

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.request_stop)
            except NotImplementedError:
                pass

        pool, _summary = await open_pool_with_migrations(
            self.settings.database_url,
            min_size=max(2, self.concurrency),
            max_size=max(4, self.concurrency + 4),
            timeout=self.settings.db_pool_timeout,
        )
        storage = create_blob_storage(self.settings)
        ai_provider = create_ai_provider(self.settings)
        telegram = TelegramBotAdapter(self.settings, pool)

        logger.info(
            "Mehfil worker started (concurrency=%d, ai=%s, downloader=%s, storage=%s, telegram=%s)",
            self.concurrency,
            ai_provider.provider_name,
            self.settings.downloader_mode,
            storage.backend_name,
            telegram.enabled,
        )

        # Immediately reclaim any stale locks before starting consumers
        try:
            async with pool.connection() as conn:
                reaped = await reap_stale_locks(
                    conn,
                    stale_minutes=self.settings.worker_stale_lock_minutes,
                )
            if reaped:
                logger.info("Startup reaped %d stale worker lock(s)", len(reaped))
        except Exception as exc:
            logger.warning("Startup stale-lock reap error: %s", exc)

        aux_tasks: list[asyncio.Task[Any]] = [
            asyncio.create_task(self._listen_loop(), name="mehfil-listen"),
            asyncio.create_task(self._reaper_loop(pool), name="mehfil-reaper"),
            asyncio.create_task(self._watch_inbox_loop(pool), name="mehfil-watch-inbox"),
        ]
        if self.settings.trending_enabled and self.settings.downloader_mode != "mock":
            aux_tasks.append(
                asyncio.create_task(self._trending_loop(pool), name="mehfil-trending")
            )
        if telegram.enabled:
            aux_tasks.append(
                asyncio.create_task(
                    telegram.run_forever(self.stop_event),
                    name="mehfil-telegram",
                )
            )
        consumer_tasks: list[asyncio.Task[Any]] = [
            asyncio.create_task(
                self._consumer_loop(slot, pool, storage, ai_provider),
                name=f"mehfil-consumer-{slot}",
            )
            for slot in range(self.concurrency)
        ]

        try:
            await self.stop_event.wait()
        finally:
            self.request_stop()
            for task in aux_tasks:
                task.cancel()
            # Give in-flight job handlers a brief grace window to finish cleanly
            _done, pending = await asyncio.wait(consumer_tasks, timeout=5.0)
            for task in pending:
                task.cancel()
            await asyncio.gather(*aux_tasks, *consumer_tasks, return_exceptions=True)
            await pool.close()
            logger.info("Mehfil worker stopped cleanly.")
