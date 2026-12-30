"""Weekly Trending Drop collector & staging inbox DB helpers.

Fetches trending memes/GIFs/clips into ``trending_drops`` so the user can tap
Keep or Skip without polluting their personal Vault.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import html
import logging
from typing import Any
from uuid import UUID

import httpx
from psycopg import AsyncConnection

from mehfil.config import Settings
from mehfil.db.queue import PRIORITY_LIVE_SHARE, enqueue_job
from mehfil.ingestion.url_utils import assert_safe_public_url, canonicalize_url, extract_domain

logger = logging.getLogger(__name__)

_REDDIT_USER_AGENT = "MehfilPersonalVault/1.0 (self-hosted weekly drop)"
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
_VIDEO_EXTS = (".mp4", ".webm", ".mov")

MOCK_TRENDING_DROPS: tuple[dict[str, Any], ...] = (
    {
        "source": "mock",
        "source_label": "r/IndianMemeTemplates",
        "external_id": "mock-trend-chai-meeting",
        "canonical_url": "https://www.reddit.com/r/IndianMemeTemplates/comments/mehfil_mock_1/bhai_ye_kya_ho_raha_hai",
        "title": "Bhai ye meeting kab khatam hogi template",
        "media_category": "meme",
        "preview_url": None,
        "media_url": None,
        "score": 4820,
    },
    {
        "source": "mock",
        "source_label": "r/DesiVideoMemes",
        "external_id": "mock-trend-cricket-reaction",
        "canonical_url": "https://www.reddit.com/r/DesiVideoMemes/comments/mehfil_mock_2/last_over_panic_reaction",
        "title": "Last over panic reaction clip",
        "media_category": "video_clip",
        "preview_url": None,
        "media_url": None,
        "score": 3910,
    },
    {
        "source": "mock",
        "source_label": "r/indiamemes",
        "external_id": "mock-trend-weekend-plan",
        "canonical_url": "https://www.reddit.com/r/indiamemes/comments/mehfil_mock_3/group_chat_goa_plan",
        "title": "Group chat Goa plan cancelled again",
        "media_category": "meme",
        "preview_url": None,
        "media_url": None,
        "score": 3180,
    },
    {
        "source": "mock",
        "source_label": "Giphy Trending",
        "external_id": "mock-trend-dramatic-zoom",
        "canonical_url": "https://giphy.com/gifs/mehfil-mock-dramatic-zoom-4",
        "title": "Dramatic Bollywood zoom reaction GIF",
        "media_category": "gif",
        "preview_url": None,
        "media_url": None,
        "score": 2740,
    },
    {
        "source": "mock",
        "source_label": "r/bollywoodmemes",
        "external_id": "mock-trend-2am-lofi-bgm",
        "canonical_url": "https://www.reddit.com/r/bollywoodmemes/comments/mehfil_mock_5/trending_monsoon_bgm_loop",
        "title": "Trending monsoon lo-fi BGM reel audio",
        "media_category": "bgm_tune",
        "preview_url": None,
        "media_url": None,
        "score": 2190,
    },
)


def _clean_https_url(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    unescaped = html.unescape(raw.strip())
    if not unescaped.startswith("https://"):
        return None
    return unescaped


def _classify_reddit_post(data: dict[str, Any]) -> tuple[str, str | None] | None:
    """Return ``(media_category, media_url)`` for a media Reddit post, or ``None``."""
    post_url = str(data.get("url_overridden_by_dest") or data.get("url") or "").strip()
    lower = post_url.lower().split("?", 1)[0]
    post_hint = str(data.get("post_hint") or "").lower()

    if data.get("is_video") or "v.redd.it" in lower or post_hint == "hosted:video":
        fallback = None
        media = data.get("media")
        if isinstance(media, dict):
            rv = media.get("reddit_video")
            if isinstance(rv, dict):
                fallback = _clean_https_url(rv.get("fallback_url"))
        return "video_clip", fallback

    if lower.endswith(".gif") or lower.endswith(".gifv"):
        return "gif", _clean_https_url(post_url)

    if lower.endswith(_VIDEO_EXTS):
        return "video_clip", _clean_https_url(post_url)

    if lower.endswith(_IMAGE_EXTS) or post_hint == "image" or "i.redd.it" in lower:
        return "meme", _clean_https_url(post_url)

    if data.get("is_gallery"):
        return "meme", None

    return None


def _extract_reddit_preview(data: dict[str, Any]) -> str | None:
    preview = data.get("preview")
    if isinstance(preview, dict):
        images = preview.get("images")
        if isinstance(images, list) and images:
            first = images[0]
            if isinstance(first, dict):
                resolutions = first.get("resolutions")
                if isinstance(resolutions, list) and resolutions:
                    # Prefer a medium thumbnail to save mobile bandwidth
                    chosen = resolutions[min(2, len(resolutions) - 1)]
                    if isinstance(chosen, dict):
                        url = _clean_https_url(chosen.get("url"))
                        if url:
                            return url
                source = first.get("source")
                if isinstance(source, dict):
                    url = _clean_https_url(source.get("url"))
                    if url:
                        return url
    thumb = _clean_https_url(data.get("thumbnail"))
    return thumb


async def _fetch_reddit_top_week(
    subreddits: list[str],
    *,
    limit_per_sub: int = 4,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    if not subreddits:
        return candidates

    headers = {"User-Agent": _REDDIT_USER_AGENT}
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
        for sub in subreddits:
            endpoint = f"https://www.reddit.com/r/{sub}/top.json?t=week&limit={limit_per_sub}"
            try:
                await asyncio.to_thread(assert_safe_public_url, endpoint)
                resp = await client.get(endpoint)
                if resp.status_code != 200:
                    logger.warning("Reddit trending fetch for r/%s returned HTTP %d", sub, resp.status_code)
                    continue
                payload = resp.json()
            except Exception as exc:
                logger.warning("Reddit trending fetch failed for r/%s: %s", sub, exc)
                continue

            children = payload.get("data", {}).get("children", [])
            if not isinstance(children, list):
                continue

            for child in children:
                if not isinstance(child, dict):
                    continue
                data = child.get("data")
                if not isinstance(data, dict):
                    continue
                if data.get("stickied") or data.get("over_18") or data.get("is_self"):
                    continue

                classified = _classify_reddit_post(data)
                if classified is None:
                    continue
                media_category, media_url = classified

                permalink = str(data.get("permalink") or "").strip()
                raw_url = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else ""
                if not raw_url:
                    continue
                try:
                    canonical = canonicalize_url(raw_url)
                    await asyncio.to_thread(assert_safe_public_url, canonical)
                except ValueError:
                    continue

                candidates.append(
                    {
                        "source": "reddit",
                        "source_label": f"r/{sub}",
                        "external_id": str(data.get("id") or canonical),
                        "canonical_url": canonical,
                        "title": str(data.get("title") or "Trending Meme").strip()[:200],
                        "media_category": media_category,
                        "preview_url": _extract_reddit_preview(data),
                        "media_url": media_url,
                        "score": int(data.get("score") or 0),
                    }
                )
    return candidates


async def _fetch_giphy_trending(api_key: str, *, limit: int = 4) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    clean_key = api_key.strip()
    if not clean_key:
        return candidates

    endpoint = "https://api.giphy.com/v1/gifs/trending"
    params = {"api_key": clean_key, "limit": limit, "rating": "pg-13"}
    try:
        await asyncio.to_thread(assert_safe_public_url, endpoint)
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(endpoint, params=params)
        if resp.status_code != 200:
            logger.warning("Giphy trending fetch returned HTTP %d", resp.status_code)
            return candidates
        payload = resp.json()
    except Exception as exc:
        logger.warning("Giphy trending fetch failed: %s", exc)
        return candidates

    items = payload.get("data", [])
    if not isinstance(items, list):
        return candidates

    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            continue
        raw_url = str(entry.get("url") or "").strip()
        if not raw_url:
            continue
        try:
            canonical = canonicalize_url(raw_url)
            await asyncio.to_thread(assert_safe_public_url, canonical)
        except ValueError:
            continue

        images = entry.get("images") if isinstance(entry.get("images"), dict) else {}
        preview = None
        media_url = None
        if isinstance(images, dict):
            fixed = images.get("fixed_width_still") or images.get("downsized_still") or {}
            if isinstance(fixed, dict):
                preview = _clean_https_url(fixed.get("url"))
            orig = images.get("original") or {}
            if isinstance(orig, dict):
                media_url = _clean_https_url(orig.get("mp4") or orig.get("url"))

        candidates.append(
            {
                "source": "giphy",
                "source_label": "Giphy Trending",
                "external_id": str(entry.get("id") or canonical),
                "canonical_url": canonical,
                "title": str(entry.get("title") or "Trending GIF").strip()[:200],
                "media_category": "gif",
                "preview_url": preview,
                "media_url": media_url,
                # Keep deterministic ordering ahead of low-score noise
                "score": max(1, (limit - idx) * 500),
            }
        )
    return candidates


def _serialize_drop(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "source": row["source"],
        "source_label": row["source_label"],
        "external_id": row["external_id"],
        "canonical_url": row["canonical_url"],
        "title": row["title"],
        "media_category": row["media_category"],
        "preview_url": row["preview_url"],
        "media_url": row["media_url"],
        "score": int(row["score"] or 0),
        "status": row["status"],
        "ingest_job_id": str(row["ingest_job_id"]) if row.get("ingest_job_id") else None,
        "fetched_at": row["fetched_at"].isoformat() if row.get("fetched_at") else None,
        "reviewed_at": row["reviewed_at"].isoformat() if row.get("reviewed_at") else None,
    }


async def get_latest_trending_fetch_at(
    conn: AsyncConnection[dict[str, Any]],
) -> datetime | None:
    async with conn.cursor() as cur:
        await cur.execute("SELECT MAX(fetched_at) AS latest FROM trending_drops")
        row = await cur.fetchone()
    if not row:
        return None
    return row["latest"]


async def list_trending_drops(
    conn: AsyncConnection[dict[str, Any]],
    *,
    status: str = "pending",
    limit: int = 20,
) -> dict[str, Any]:
    clean_limit = max(1, min(50, int(limit)))
    async with conn.cursor() as cur:
        if status == "all":
            await cur.execute(
                """
                SELECT *
                FROM trending_drops
                ORDER BY score DESC, fetched_at DESC
                LIMIT %s
                """,
                (clean_limit,),
            )
        else:
            await cur.execute(
                """
                SELECT *
                FROM trending_drops
                WHERE status = %s
                ORDER BY score DESC, fetched_at DESC
                LIMIT %s
                """,
                (status, clean_limit),
            )
        rows = await cur.fetchall()

        await cur.execute(
            """
            SELECT
              COUNT(*) FILTER (WHERE status = 'pending') AS pending_count,
              MAX(fetched_at) AS last_refreshed_at
            FROM trending_drops
            """
        )
        meta = await cur.fetchone()

    return {
        "drops": [_serialize_drop(dict(r)) for r in rows],
        "pending_count": int(meta["pending_count"] or 0) if meta else 0,
        "last_refreshed_at": (
            meta["last_refreshed_at"].isoformat()
            if meta and meta.get("last_refreshed_at")
            else None
        ),
    }


async def refresh_trending_drops(
    conn: AsyncConnection[dict[str, Any]],
    settings: Settings,
) -> dict[str, int]:
    """Fetch trending candidates (mock or live) and stage unseen ones in ``trending_drops``."""
    if settings.downloader_mode == "mock":
        raw_candidates = [dict(entry) for entry in MOCK_TRENDING_DROPS]
    else:
        reddit_candidates = await _fetch_reddit_top_week(
            settings.trending_subreddits_list,
            limit_per_sub=4,
        )
        giphy_candidates: list[dict[str, Any]] = []
        if settings.giphy_enabled:
            giphy_candidates = await _fetch_giphy_trending(settings.giphy_api_key, limit=4)
        raw_candidates = reddit_candidates + giphy_candidates

    # Deduplicate in-memory by canonical_url, highest score first
    deduped_by_url: dict[str, dict[str, Any]] = {}
    for cand in raw_candidates:
        url = str(cand.get("canonical_url") or "").strip()
        if not url:
            continue
        prev = deduped_by_url.get(url)
        if prev is None or int(cand.get("score") or 0) > int(prev.get("score") or 0):
            deduped_by_url[url] = cand

    candidates = sorted(
        deduped_by_url.values(),
        key=lambda c: int(c.get("score") or 0),
        reverse=True,
    )[: settings.trending_max_per_refresh]

    fetched = len(candidates)
    added = 0
    skipped = 0

    if candidates:
        urls = [c["canonical_url"] for c in candidates]
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT canonical_url
                FROM items
                WHERE canonical_url = ANY(%s)
                """,
                (urls,),
            )
            existing_vault_urls = {r["canonical_url"] for r in await cur.fetchall()}

            for cand in candidates:
                if cand["canonical_url"] in existing_vault_urls:
                    skipped += 1
                    continue
                await cur.execute(
                    """
                    INSERT INTO trending_drops (
                      source, source_label, external_id, canonical_url, title,
                      media_category, preview_url, media_url, score
                    )
                    VALUES (
                      %(source)s, %(source_label)s, %(external_id)s, %(canonical_url)s, %(title)s,
                      %(media_category)s, %(preview_url)s, %(media_url)s, %(score)s
                    )
                    ON CONFLICT (canonical_url) DO NOTHING
                    RETURNING id
                    """,
                    cand,
                )
                inserted = await cur.fetchone()
                if inserted is not None:
                    added += 1
                else:
                    skipped += 1

        await conn.commit()

    async with conn.cursor() as cur:
        await cur.execute("SELECT COUNT(*) AS pending_count FROM trending_drops WHERE status = 'pending'")
        meta = await cur.fetchone()

    return {
        "fetched": fetched,
        "added": added,
        "skipped": skipped,
        "pending_count": int(meta["pending_count"] or 0) if meta else 0,
    }


async def keep_trending_drop(
    conn: AsyncConnection[dict[str, Any]],
    drop_id: UUID,
    *,
    max_attempts: int = 5,
) -> dict[str, Any] | None:
    """Enqueue a staged drop into ``ingest_jobs`` and mark it ``kept``."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT *
            FROM trending_drops
            WHERE id = %s
            FOR UPDATE
            """,
            (drop_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return None

        if row["status"] == "kept":
            return {
                "drop_id": str(row["id"]),
                "status": "kept",
                "job_id": str(row["ingest_job_id"]) if row.get("ingest_job_id") else None,
            }

        canonical_url = row["canonical_url"]
        job, _deduped = await enqueue_job(
            conn,
            job_type="url_ingest",
            source_channel="manual_url",
            priority=PRIORITY_LIVE_SHARE,
            source_url=canonical_url,
            domain=extract_domain(canonical_url),
            dedup_key=f"url:{canonical_url}",
            payload={
                "url": canonical_url,
                "title": row["title"],
                "user_note": f"Weekly drop ({row['source_label']})",
                "media_category": row["media_category"],
            },
            max_attempts=max_attempts,
        )

        await cur.execute(
            """
            UPDATE trending_drops
            SET status = 'kept',
                ingest_job_id = %s,
                reviewed_at = now()
            WHERE id = %s
            """,
            (job["id"], drop_id),
        )

    await conn.commit()
    return {
        "drop_id": str(drop_id),
        "status": "kept",
        "job_id": str(job["id"]),
    }


async def dismiss_trending_drop(
    conn: AsyncConnection[dict[str, Any]],
    drop_id: UUID,
) -> dict[str, Any] | None:
    """Mark a staged drop as ``dismissed`` so it leaves the pending inbox."""
    async with conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE trending_drops
            SET status = 'dismissed',
                reviewed_at = now()
            WHERE id = %s
            RETURNING id, status
            """,
            (drop_id,),
        )
        row = await cur.fetchone()
    if row is None:
        return None
    await conn.commit()
    return {"drop_id": str(row["id"]), "status": row["status"]}
