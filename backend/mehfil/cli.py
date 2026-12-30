"""Mehfil CLI entrypoint: migrate, seed-mock, import-export, run-worker, watch-scan."""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path
from typing import Any

from mehfil.ai.factory import create_ai_provider
from mehfil.ai.fixtures import CURATED_FIXTURES, generate_fixture_media
from mehfil.ai.mock import build_embedding_text
from mehfil.config import Settings, get_settings
from mehfil.db.migrate import apply_migrations
from mehfil.db.pool import open_pool_with_migrations
from mehfil.db.repositories import (
    add_item_media,
    create_item,
    update_item_enrichment,
)
from mehfil.ingestion.export_importers import import_export_entries, parse_export_payload
from mehfil.ingestion.media_processor import compute_image_phash_bits, compute_sha256, probe_media_bytes
from mehfil.ingestion.trending import refresh_trending_drops
from mehfil.ingestion.watch_inbox import scan_watch_inbox
from mehfil.storage.factory import create_blob_storage
from mehfil.worker.runner import WorkerRunner


async def seed_mock_fixtures(
    settings: Settings,
    *,
    dsn: str | None = None,
) -> dict[str, int]:
    """Idempotently seed >=32 curated multi-script fixtures with real media & 768-dim vectors."""
    target_dsn = dsn or settings.database_url
    pool, _ = await open_pool_with_migrations(target_dsn, min_size=1, max_size=4)
    storage = create_blob_storage(settings)
    ai_provider = create_ai_provider(settings)

    created = 0
    skipped = 0
    try:
        for fx in CURATED_FIXTURES:
            canonical_key = f"seed://{fx['slug']}"
            seed_text = build_embedding_text(fx)
            media_bundle = generate_fixture_media(fx)
            if media_bundle is not None:
                media_bytes, filename, mime_type = media_bundle
                sha256 = compute_sha256(media_bytes)
            else:
                media_bytes = None
                filename = ""
                mime_type = None
                sha256 = compute_sha256(seed_text.encode("utf-8"))

            phash_bits: str | None = None
            width: int | None = None
            height: int | None = None
            duration_ms: int | None = None
            if media_bytes is not None and mime_type is not None:
                if mime_type.startswith("image/"):
                    phash_bits, width, height = compute_image_phash_bits(media_bytes)
                else:
                    pm = await probe_media_bytes(media_bytes, mime_type, filename)
                    width, height, duration_ms = pm["width"], pm["height"], pm["duration_ms"]

            embedding = await ai_provider.embed_multimodal(
                text=seed_text,
                media_bytes=media_bytes,
                mime_type=mime_type,
            )

            async with pool.connection() as conn:
                item, deduped = await create_item(
                    conn,
                    title=fx["title"],
                    media_category=fx["media_category"],
                    source_channel=fx.get("source_channel", "seed"),
                    source_url=None,
                    canonical_url=canonical_key,
                    content_sha256=sha256,
                    primary_phash=phash_bits,
                    scene_description=fx.get("scene_description", ""),
                    meme_template=fx.get("meme_template", ""),
                    is_favorite=bool(fx.get("is_favorite", False)),
                    is_pinned_offline=bool(fx.get("is_favorite", False)),
                    platform_metadata={"seed_slug": fx["slug"]},
                    ai_status="pending",
                )
                item_id = item["id"]
                if deduped:
                    skipped += 1
                    continue

                if media_bytes is not None and mime_type is not None:
                    ext = Path(filename).suffix.lower() or ".bin"
                    blob_key = f"blobs/{sha256[:2]}/{sha256}{ext}"
                    if not await storage.exists(blob_key):
                        await storage.put_bytes(blob_key, media_bytes, content_type=mime_type)
                    role = "audio" if mime_type.startswith("audio/") else "playable"
                    await add_item_media(
                        conn,
                        item_id=item_id,
                        role=role,
                        storage_backend=storage.backend_name,
                        storage_key=blob_key,
                        mime_type=mime_type,
                        file_size_bytes=len(media_bytes),
                        sha256_hash=sha256,
                        phash=phash_bits,
                        width=width,
                        height=height,
                        duration_ms=duration_ms,
                    )

                await update_item_enrichment(
                    conn,
                    item_id,
                    title=fx["title"],
                    media_category=fx["media_category"],
                    scene_description=fx.get("scene_description", ""),
                    meme_template=fx.get("meme_template", ""),
                    ocr_text=fx.get("ocr_text", ""),
                    spoken_transcript=fx.get("spoken_transcript", ""),
                    romanized_hinglish=fx.get("romanized_hinglish", ""),
                    original_script=fx.get("original_script", ""),
                    detected_languages=list(fx.get("detected_languages") or []),
                    extractor_model=ai_provider.extractor_model,
                    mood_tags=list(fx.get("mood_tags") or []),
                    situation_triggers=list(fx.get("situation_triggers") or []),
                    embedding=embedding,
                    ai_status="enriched",
                    primary_phash=phash_bits,
                )
                created += 1
    finally:
        await pool.close()

    return {"created": created, "skipped": skipped, "total_fixtures": len(CURATED_FIXTURES)}


async def _cmd_migrate(args: argparse.Namespace) -> int:
    settings = get_settings()
    dsn = args.dsn or settings.database_url
    summary = await apply_migrations(dsn)
    print(
        f"Mehfil migrations complete: applied={len(summary.applied)} "
        f"({', '.join(summary.applied) or 'none'}), "
        f"skipped={len(summary.skipped)}, total={summary.total_in_dir}"
    )
    return 0


async def _cmd_seed_mock(args: argparse.Namespace) -> int:
    settings = get_settings()
    res = await seed_mock_fixtures(settings, dsn=args.dsn)
    print(
        f"Mehfil seed-mock complete: created={res['created']}, "
        f"skipped={res['skipped']}, total_fixtures={res['total_fixtures']}"
    )
    return 0


async def _cmd_import_export(args: argparse.Namespace) -> int:
    settings = get_settings()
    export_path = Path(args.file)
    if not export_path.is_file():
        print(f"Error: export file not found: {export_path}")
        return 1
    raw_bytes = export_path.read_bytes()
    parsed = parse_export_payload(raw_bytes, filename=export_path.name, source=args.source)
    pace = (
        settings.backlog_rate_limit_seconds
        if args.pace_seconds is None
        else max(0.0, float(args.pace_seconds))
    )
    pool, _ = await open_pool_with_migrations(args.dsn or settings.database_url, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn:
            summary = await import_export_entries(
                conn,
                parsed,
                pace_seconds=pace,
                max_attempts=settings.worker_max_attempts,
            )
    finally:
        await pool.close()
    print(
        f"Import complete ({summary['source_detected']}): parsed={summary['parsed_total']}, "
        f"enqueued={summary['enqueued']}, duplicates={summary['duplicates_skipped']}, "
        f"invalid={summary['invalid_skipped']}"
    )
    return 0


async def _cmd_watch_scan(args: argparse.Namespace) -> int:
    settings = get_settings()
    pool, _ = await open_pool_with_migrations(args.dsn or settings.database_url, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn:
            res = await scan_watch_inbox(conn, settings)
    finally:
        await pool.close()
    print(
        f"Watch inbox scan: scanned={res['scanned']}, enqueued={res['enqueued']}, "
        f"duplicates={res['duplicates_skipped']}, ignored={res['ignored']}"
    )
    return 0


async def _cmd_trending_refresh(args: argparse.Namespace) -> int:
    settings = get_settings()
    pool, _ = await open_pool_with_migrations(args.dsn or settings.database_url, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn:
            res = await refresh_trending_drops(conn, settings)
    finally:
        await pool.close()
    print(
        f"Trending refresh: fetched={res['fetched']}, added={res['added']}, "
        f"skipped={res['skipped']}, pending={res['pending_count']}"
    )
    return 0


async def _cmd_run_worker(args: argparse.Namespace) -> int:
    settings = get_settings()
    runner = WorkerRunner(settings=settings, concurrency=args.concurrency)
    await runner.run()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Mehfil backend CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_mig = sub.add_parser("migrate", help="Apply pure SQL migrations")
    p_mig.add_argument("--dsn", default=None)

    p_seed = sub.add_parser("seed-mock", help="Seed curated multi-script fixtures")
    p_seed.add_argument("--dsn", default=None)

    p_imp = sub.add_parser("import-export", help="Import Instagram JSON / Reddit CSV / ZIP export")
    p_imp.add_argument("file", help="Path to saved_posts.json, saved_posts.csv, or .zip export")
    p_imp.add_argument("--source", choices=["auto", "instagram", "reddit"], default="auto")
    p_imp.add_argument("--pace-seconds", type=float, default=None)
    p_imp.add_argument("--dsn", default=None)

    p_worker = sub.add_parser("run-worker", help="Start background SKIP LOCKED + LISTEN/NOTIFY worker")
    p_worker.add_argument("--concurrency", type=int, default=None)

    p_watch = sub.add_parser("watch-scan", help="Run a single watch_inbox scan")
    p_watch.add_argument("--dsn", default=None)

    p_trend = sub.add_parser("trending-refresh", help="Refresh Weekly Trending Drop staging inbox")
    p_trend.add_argument("--dsn", default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=get_settings().log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch: dict[str, Any] = {
        "migrate": _cmd_migrate,
        "seed-mock": _cmd_seed_mock,
        "import-export": _cmd_import_export,
        "run-worker": _cmd_run_worker,
        "watch-scan": _cmd_watch_scan,
        "trending-refresh": _cmd_trending_refresh,
    }
    return int(asyncio.run(dispatch[args.command](args)))


if __name__ == "__main__":
    raise SystemExit(main())
