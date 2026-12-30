"""Integration tests for Instagram JSON (Meta mojibake fix), Reddit CSV & ZIP importers."""

from __future__ import annotations

import io
import json
import zipfile

from mehfil.ingestion.export_importers import (
    fix_meta_mojibake,
    import_export_entries,
    parse_export_payload,
)


def _mojibake(text: str) -> str:
    return text.encode("utf-8").decode("latin-1")


def test_fix_meta_mojibake_repairs_emoji_and_devanagari() -> None:
    original = "Dil ❤️ मोहब्बत Shayari"
    garbled = _mojibake(original)
    assert "â" in garbled and "à¤" in garbled
    assert fix_meta_mojibake(garbled) == original
    assert fix_meta_mojibake("Plain ASCII Title") == "Plain ASCII Title"
    assert fix_meta_mojibake(original) == original


async def test_import_instagram_and_reddit_exports_and_zip(db_conn) -> None:
    ig_saved = json.dumps(
        {
            "saved_saved_media": [
                {
                    "title": _mojibake("Dil ❤️ मोहब्बत"),
                    "string_map_data": {
                        "Saved on": {
                            "href": "https://www.instagram.com/reel/ExportTest01/?igsh=abc",
                            "timestamp": 1735000000,
                        }
                    },
                },
                {
                    "title": "Duplicate",
                    "string_map_data": {
                        "Saved on": {
                            "href": "https://www.instagram.com/reel/ExportTest01/?utm_source=ig",
                            "timestamp": 1735000001,
                        }
                    },
                },
                {
                    "title": "Broken missing href",
                    "string_map_data": {"Saved on": {"timestamp": 1735000002}},
                },
            ]
        },
        ensure_ascii=True,
    ).encode("utf-8")

    rdt_csv = (
        "id,permalink,direction\n"
        "up1,/r/memes/comments/up1/chai_meme/,up\n"
        "dn1,/r/memes/comments/dn1/downvoted_bad/,down\n"
    ).encode("utf-8")

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("saved_posts.json", ig_saved)
        zf.writestr("upvoted_posts.csv", rdt_csv)

    parsed = parse_export_payload(zip_buf.getvalue(), filename="bundle.zip", source="auto")
    assert parsed.source_detected == "mixed_zip"
    assert parsed.invalid_skipped == 1
    assert len(parsed.entries) == 3  # 2 IG (before dedup) + 1 Reddit (down excluded)

    summary = await import_export_entries(db_conn, parsed, pace_seconds=60.0)
    assert summary["enqueued"] == 2
    assert summary["duplicates_skipped"] == 1
    assert summary["invalid_skipped"] == 1

    async with db_conn.cursor() as cur:
        await cur.execute("SELECT source_url, payload->>'title' AS title, run_after > now() AS future FROM ingest_jobs")
        rows = await cur.fetchall()
    assert len(rows) == 2
    assert all(r["future"] is True for r in rows)
    titles = " ".join(r["title"] or "" for r in rows)
    assert "❤️" in titles and "मोहब्बत" in titles
    urls = " ".join(r["source_url"] or "" for r in rows)
    assert "dn1" not in urls
