"""Optional Telegram long-polling bot adapter (active only when TELEGRAM_BOT_TOKEN is set)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

import httpx
from psycopg_pool import AsyncConnectionPool

from mehfil.config import Settings
from mehfil.db.queue import PRIORITY_TELEGRAM, enqueue_job
from mehfil.db.repositories import create_item, upsert_transcript
from mehfil.ingestion.url_utils import canonicalize_url, extract_domain, extract_first_url

logger = logging.getLogger(__name__)


class TelegramBotAdapter:
    """Forwards messages/URLs from an optional private Telegram bot into ingest_jobs."""

    def __init__(self, settings: Settings, pool: AsyncConnectionPool[Any]) -> None:
        self.settings = settings
        self.pool = pool
        self.token = settings.telegram_bot_token.strip()
        self.allowed_ids = settings.telegram_allowed_ids
        self._offset = 0

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def _handle_message(self, message: dict[str, Any]) -> None:
        sender = message.get("from") or {}
        sender_id = sender.get("id")
        if not self.allowed_ids or sender_id not in self.allowed_ids:
            logger.warning(
                "Ignoring Telegram message (fail-closed allowlist; sender_id=%s, configured_ids=%d)",
                sender_id,
                len(self.allowed_ids),
            )
            return

        text = str(message.get("text") or message.get("caption") or "").strip()
        if not text:
            return

        extracted = extract_first_url(text)
        async with self.pool.connection() as conn:
            if extracted:
                canon = canonicalize_url(extracted)
                await enqueue_job(
                    conn,
                    job_type="url_ingest",
                    source_channel="telegram",
                    priority=PRIORITY_TELEGRAM,
                    source_url=canon,
                    domain=extract_domain(canon),
                    dedup_key=f"url:{canon}",
                    payload={"url": canon, "canonical_url": canon, "user_note": text},
                    max_attempts=self.settings.worker_max_attempts,
                )
            else:
                sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
                item, deduped = await create_item(
                    conn,
                    title=text.splitlines()[0][:80],
                    media_category="shayari",
                    source_channel="telegram",
                    content_sha256=sha256,
                    ai_status="pending",
                )
                if not deduped:
                    await upsert_transcript(
                        conn,
                        item["id"],
                        original_script=text,
                        romanized_hinglish=text,
                    )
                    await enqueue_job(
                        conn,
                        job_type="ai_enrich",
                        source_channel="telegram",
                        priority=PRIORITY_TELEGRAM,
                        domain="local",
                        dedup_key=f"enrich:{item['id']}",
                        item_id=item["id"],
                        payload={"text_hint": text},
                        max_attempts=self.settings.worker_max_attempts,
                    )

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        if not self.enabled:
            return
        api_base = f"https://api.telegram.org/bot{self.token}"
        async with httpx.AsyncClient(timeout=35.0) as client:
            while not stop_event.is_set():
                try:
                    resp = await client.get(
                        f"{api_base}/getUpdates",
                        params={"offset": self._offset, "timeout": 20},
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    for upd in data.get("result") or []:
                        self._offset = max(self._offset, int(upd.get("update_id", 0)) + 1)
                        msg = upd.get("message") or upd.get("edited_message")
                        if isinstance(msg, dict):
                            await self._handle_message(msg)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.warning("Telegram polling error: %s", exc)
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=5.0)
                    except TimeoutError:
                        pass
