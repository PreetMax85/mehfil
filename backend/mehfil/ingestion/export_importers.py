"""Official export backlog importers for Instagram JSON, Reddit CSV, and ZIP bundles.

Includes Meta's infamous Latin-1-as-UTF-8 mojibake repair and Reddit ``direction=down`` filtering.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
from typing import Any
import zipfile

from psycopg import AsyncConnection

from mehfil.db.queue import PRIORITY_EXPORT_BACKLOG, enqueue_job
from mehfil.db.repositories import get_item_by_canonical_url
from mehfil.ingestion.url_utils import canonicalize_url, extract_domain

_INSTAGRAM_MOJIBAKE_MARKERS = ("â", "à¤", "à¥", "Ã", "Ø", "Ù", "ðŸ")


def fix_meta_mojibake(text: str) -> str:
    """Repair Meta JSON Latin-1-decoded UTF-8 strings (e.g. 'Dil â\x9d¤ï¸\x8f à¤®...' -> 'Dil ❤️ म...')."""
    if not text:
        return ""
    # Fast path: only attempt latin-1 round-trip when all chars fit in 0x00..0xFF
    try:
        raw = text.encode("latin-1")
    except UnicodeEncodeError:
        return text
    try:
        decoded = raw.decode("utf-8")
        # Only return decoded if it actually changed something (valid multi-byte UTF-8)
        return decoded
    except UnicodeDecodeError:
        return text


@dataclass(frozen=True)
class ExportEntry:
    url: str
    source_channel: str  # "instagram_export" | "reddit_export"
    title: str = ""
    platform_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExportParseResult:
    source_detected: str
    entries: list[ExportEntry]
    invalid_skipped: int = 0


def _extract_ig_href_and_ts(item: dict[str, Any]) -> tuple[str | None, int | None, str]:
    # saved_posts.json format: string_map_data["Saved on"]["href"]
    smd = item.get("string_map_data")
    if isinstance(smd, dict):
        for key, val in smd.items():
            if isinstance(val, dict) and val.get("href"):
                ts_val = val.get("timestamp")
                return str(val["href"]), int(ts_val) if isinstance(ts_val, int) else None, key
    # liked_posts.json format: string_list_data[0]["href"]
    sld = item.get("string_list_data")
    if isinstance(sld, list):
        for elem in sld:
            if isinstance(elem, dict) and elem.get("href"):
                ts_val = elem.get("timestamp")
                return (
                    str(elem["href"]),
                    int(ts_val) if isinstance(ts_val, int) else None,
                    str(elem.get("value") or "liked"),
                )
    return None, None, ""


def parse_instagram_json(raw_bytes: bytes, *, filename: str = "") -> ExportParseResult:
    """Parse Instagram saved_posts.json or liked_posts.json with mojibake repair."""
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ExportParseResult(source_detected="instagram_json", entries=[], invalid_skipped=1)

    records: list[Any] = []
    export_kind = "instagram_export"
    if isinstance(data, dict):
        if isinstance(data.get("saved_saved_media"), list):
            records = data["saved_saved_media"]
            export_kind = "saved_posts"
        elif isinstance(data.get("likes_media_likes"), list):
            records = data["likes_media_likes"]
            export_kind = "liked_posts"
        else:
            # Fallback: find first list value of dicts
            for k, v in data.items():
                if isinstance(v, list):
                    records = v
                    export_kind = k
                    break
    elif isinstance(data, list):
        records = data
    else:
        return ExportParseResult(source_detected="instagram_json", entries=[], invalid_skipped=1)

    entries: list[ExportEntry] = []
    invalid_skipped = 0
    for rec in records:
        if not isinstance(rec, dict):
            invalid_skipped += 1
            continue
        href, ts_val, rel_label = _extract_ig_href_and_ts(rec)
        if not href:
            invalid_skipped += 1
            continue
        try:
            canon = canonicalize_url(href)
        except ValueError:
            invalid_skipped += 1
            continue

        raw_title = str(rec.get("title") or "").strip()
        title = fix_meta_mojibake(raw_title) if raw_title else ""
        meta: dict[str, Any] = {
            "platform": "instagram.com",
            "export_type": export_kind,
            "export_file": filename or "instagram.json",
        }
        if title:
            meta["export_title"] = title
        if ts_val is not None:
            meta["exported_timestamp"] = ts_val
        if rel_label:
            meta["relation"] = fix_meta_mojibake(rel_label)

        entries.append(
            ExportEntry(
                url=canon,
                source_channel="instagram_export",
                title=title,
                platform_metadata=meta,
            )
        )

    return ExportParseResult(
        source_detected="instagram_json",
        entries=entries,
        invalid_skipped=invalid_skipped,
    )


def parse_reddit_csv(raw_bytes: bytes, *, filename: str = "") -> ExportParseResult:
    """Parse Reddit saved_posts.csv / upvoted_posts.csv, excluding direction=down."""
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return ExportParseResult(source_detected="reddit_csv", entries=[], invalid_skipped=1)

    if "\x00" in text:
        return ExportParseResult(source_detected="reddit_csv", entries=[], invalid_skipped=1)

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return ExportParseResult(source_detected="reddit_csv", entries=[], invalid_skipped=0)

    normalized_fields = {f.strip().lower() for f in reader.fieldnames if f}
    if not ({"permalink", "url"} & normalized_fields):
        return ExportParseResult(source_detected="reddit_csv", entries=[], invalid_skipped=1)

    entries: list[ExportEntry] = []
    invalid_skipped = 0
    for row in reader:
        lower_row = {
            (k.strip().lower() if k else ""): (v.strip() if isinstance(v, str) else "")
            for k, v in row.items()
        }
        direction = lower_row.get("direction", "").lower()
        if direction == "down":
            # Explicitly exclude downvoted items
            continue

        raw_link = lower_row.get("permalink") or lower_row.get("url") or ""
        if not raw_link:
            invalid_skipped += 1
            continue
        if raw_link.startswith("/"):
            raw_link = f"https://www.reddit.com{raw_link}"

        try:
            canon = canonicalize_url(raw_link)
        except ValueError:
            invalid_skipped += 1
            continue

        reddit_id = lower_row.get("id") or ""
        meta: dict[str, Any] = {
            "platform": "reddit.com",
            "export_type": Path(filename).stem if filename else "reddit_csv",
            "export_file": filename or "reddit.csv",
        }
        if reddit_id:
            meta["reddit_id"] = reddit_id
        if direction:
            meta["direction"] = direction

        title = lower_row.get("title") or (f"Reddit Post {reddit_id}" if reddit_id else "")
        entries.append(
            ExportEntry(
                url=canon,
                source_channel="reddit_export",
                title=title,
                platform_metadata=meta,
            )
        )

    return ExportParseResult(
        source_detected="reddit_csv",
        entries=entries,
        invalid_skipped=invalid_skipped,
    )


DEFAULT_MAX_UNCOMPRESSED_EXPORT_BYTES = 50 * 1024 * 1024


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    remaining_bytes: int,
) -> bytes | None:
    if remaining_bytes <= 0 or info.file_size > remaining_bytes:
        return None
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > remaining_bytes:
                return None
            chunks.append(chunk)
    return b"".join(chunks)


def parse_export_payload(
    raw_bytes: bytes,
    filename: str = "",
    source: str = "auto",
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_EXPORT_BYTES,
) -> ExportParseResult:
    """Auto-detect and parse Instagram JSON, Reddit CSV, or ZIP bundle exports."""
    fname = (filename or "").lower()
    src = (source or "auto").strip().lower()

    if fname.endswith(".zip") or raw_bytes[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                combined_entries: list[ExportEntry] = []
                total_invalid = 0
                sources_seen: set[str] = set()
                bytes_used = 0
                for info in zf.infolist():
                    if info.is_dir() or "__MACOSX/" in info.filename:
                        continue
                    inner_name = Path(info.filename).name.lower()
                    if not inner_name.endswith((".json", ".csv")):
                        continue
                    # Respect explicit source filter or skip irrelevant files inside large exports
                    if src == "instagram" and not inner_name.endswith(".json"):
                        continue
                    if src == "reddit" and not inner_name.endswith(".csv"):
                        continue
                    remaining = max_uncompressed_bytes - bytes_used
                    inner_bytes = _read_zip_member_bounded(zf, info, remaining)
                    if inner_bytes is None:
                        total_invalid += 1
                        continue
                    bytes_used += len(inner_bytes)
                    sub = parse_export_payload(
                        inner_bytes,
                        filename=inner_name,
                        source=src,
                        max_uncompressed_bytes=max(0, max_uncompressed_bytes - bytes_used),
                    )
                    if sub.entries:
                        sources_seen.add(sub.source_detected)
                    combined_entries.extend(sub.entries)
                    total_invalid += sub.invalid_skipped
                detected = (
                    next(iter(sources_seen))
                    if len(sources_seen) == 1
                    else ("mixed_zip" if sources_seen else "zip_empty")
                )
                return ExportParseResult(
                    source_detected=detected,
                    entries=combined_entries,
                    invalid_skipped=total_invalid,
                )
        except zipfile.BadZipFile:
            return ExportParseResult(source_detected="invalid_zip", entries=[], invalid_skipped=1)

    if src == "instagram" or (
        src == "auto"
        and (fname.endswith(".json") or raw_bytes.lstrip().startswith((b"{", b"[")))
    ):
        return parse_instagram_json(raw_bytes, filename=filename)

    if src == "reddit" or (src == "auto" and fname.endswith(".csv")):
        return parse_reddit_csv(raw_bytes, filename=filename)

    # Last fallback heuristic: try JSON then CSV
    if raw_bytes.lstrip().startswith((b"{", b"[")):
        return parse_instagram_json(raw_bytes, filename=filename)
    return parse_reddit_csv(raw_bytes, filename=filename)


async def import_export_entries(
    conn: AsyncConnection[dict[str, Any]],
    parse_result: ExportParseResult,
    *,
    pace_seconds: float = 15.0,
    max_attempts: int = 5,
) -> dict[str, Any]:
    """Deduplicate and enqueue parsed export entries with gentle staggered pacing."""
    seen_urls: set[str] = set()
    enqueued = 0
    duplicates_skipped = 0
    job_ids: list[str] = []
    base_time = datetime.now(timezone.utc)
    eff_pace = max(0.0, float(pace_seconds))

    for entry in parse_result.entries:
        if entry.url in seen_urls:
            duplicates_skipped += 1
            continue
        seen_urls.add(entry.url)

        existing_item = await get_item_by_canonical_url(conn, entry.url)
        if existing_item is not None:
            duplicates_skipped += 1
            continue

        run_after: datetime | None = None
        if eff_pace > 0.0:
            run_after = base_time + timedelta(seconds=(enqueued + 1) * eff_pace)

        job, deduped = await enqueue_job(
            conn,
            job_type="url_ingest",
            source_channel=entry.source_channel,
            priority=PRIORITY_EXPORT_BACKLOG,
            source_url=entry.url,
            domain=extract_domain(entry.url),
            dedup_key=f"url:{entry.url}",
            payload={
                "url": entry.url,
                "canonical_url": entry.url,
                "title": entry.title,
                "platform_metadata": entry.platform_metadata,
            },
            max_attempts=max_attempts,
            run_after=run_after,
        )
        if deduped:
            duplicates_skipped += 1
        else:
            enqueued += 1
            job_ids.append(str(job["id"]))

    return {
        "source_detected": parse_result.source_detected,
        "parsed_total": len(parse_result.entries) + parse_result.invalid_skipped,
        "enqueued": enqueued,
        "duplicates_skipped": duplicates_skipped,
        "invalid_skipped": parse_result.invalid_skipped,
        "job_ids_sample": job_ids[:20],
    }
