"""Integration tests for normalize_hinglish, Urdu/Devanagari script handling, sync triggers, A/B/C tsvector weights, and pg_trgm word_similarity."""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection
import pytest

from mehfil.db.repositories import (
    create_item,
    set_item_tags,
    upsert_transcript,
)
from mehfil.db.search import hybrid_search


@pytest.mark.parametrize(
    ("variant_a", "variant_b"),
    [
        ("pyaar", "pyar"),
        ("shayari", "shairi"),
        ("shayari", "shayri"),
        ("shaayari", "shairi"),
        ("intezaar", "intezar"),
        ("intezaar", "intejaar"),
        ("khwaab", "khwab"),
        ("khwaab", "khvaab"),
        ("mohabbat", "muhabbat"),
        ("mohabbat", "mohabat"),
        ("zindagi", "jindagi"),
        ("ishq", "ishk"),
        ("ghazal", "gazal"),
        ("sukoon", "sukun"),
        ("waqt", "vakt"),
        ("wakt", "vakt"),
        ("deewana", "diwana"),
        ("khamoshee", "khamoshi"),
        ("baarish", "barish"),
        ("tanhaai", "tanhai"),
    ],
)
async def test_normalize_hinglish_phonetic_pairs(
    db_conn: AsyncConnection[dict[str, Any]],
    variant_a: str,
    variant_b: str,
) -> None:
    async with db_conn.cursor() as cur:
        await cur.execute(
            "SELECT normalize_hinglish(%s) AS a, normalize_hinglish(%s) AS b",
            (variant_a, variant_b),
        )
        row = await cur.fetchone()
    assert row is not None
    assert row["a"] == row["b"], f"{variant_a!r}->{row['a']!r} != {variant_b!r}->{row['b']!r}"


async def test_normalize_hinglish_urdu_arabic_devanagari_and_edge_cases(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    async with db_conn.cursor() as cur:
        # Arabic lookalikes (ك ي ه ة) + harakat diacritics -> canonical Urdu (ک ی ہ)
        await cur.execute(
            """
            SELECT
              normalize_hinglish('كلامِ شاعري هے۔') AS arabic_form,
              normalize_hinglish('کلام شاعری ہے') AS urdu_form,
              normalize_hinglish('مُحَبَّت') AS diacritic_urdu,
              normalize_hinglish('محبت') AS plain_urdu,
              normalize_hinglish('इंतज़ार और शायरी।') AS devanagari_norm,
              normalize_hinglish(NULL) AS null_out,
              normalize_hinglish('') AS empty_out,
              normalize_hinglish('   !!! ??? --- ...   ') AS punct_out
            """
        )
        row = await cur.fetchone()

    assert row is not None
    assert row["arabic_form"] == "کلام شاعری ہے"
    assert row["arabic_form"] == row["urdu_form"]
    assert row["diacritic_urdu"] == row["plain_urdu"] == "محبت"
    # Devanagari combining marks (ं, ़, ा, ी, ौ) MUST survive intact; danda (।) stripped
    assert row["devanagari_norm"] == "इंतज़ार और शायरी"
    assert row["null_out"] is None
    assert row["empty_out"] == ""
    assert row["punct_out"] == ""


@pytest.mark.parametrize(
    ("word_a", "word_b"),
    [
        ("hot", "hut"),
        ("not", "nut"),
        ("she", "se"),
        ("mother", "mutter"),
    ],
)
async def test_normalize_hinglish_english_non_collision(
    db_conn: AsyncConnection[dict[str, Any]],
    word_a: str,
    word_b: str,
) -> None:
    async with db_conn.cursor() as cur:
        await cur.execute(
            "SELECT normalize_hinglish(%s) AS a, normalize_hinglish(%s) AS b",
            (word_a, word_b),
        )
        row = await cur.fetchone()
    assert row is not None
    assert row["a"] != row["b"]


async def test_triggers_sync_transcript_tags_rename_and_cascade_delete(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    item, _ = await create_item(
        db_conn,
        title="Raat Ki Baat",
        media_category="shayari",
        source_channel="seed",
    )
    item_id = item["id"]

    await upsert_transcript(
        db_conn,
        item_id,
        romanized_hinglish="Intezaar mein guzar gayi shaam",
        original_script="इंतज़ार में गुज़र गई शाम",
    )
    tags = await set_item_tags(
        db_conn,
        item_id,
        [("Heartbreak", "mood"), ("Late Night", "situation")],
        source="ai",
    )

    async with db_conn.cursor() as cur:
        await cur.execute(
            """
            SELECT transcript_text, tags_text, hinglish_search_text, search_tsv::text AS tsv
            FROM items WHERE id = %s
            """,
            (item_id,),
        )
        row = await cur.fetchone()
    assert row is not None
    assert "Intezaar mein guzar gayi shaam" in row["transcript_text"]
    assert "Heartbreak" in row["tags_text"]
    assert "Late Night" in row["tags_text"]
    assert "Intezaar" in row["hinglish_search_text"]
    assert "heartbreak" in row["tsv"]

    # Rename tag -> trg_tags_rename_sync refreshes items.tags_text
    hb_tag_id = next(t["id"] for t in tags if t["name"] == "Heartbreak")
    await db_conn.execute(
        "UPDATE tags SET name = 'Melancholy' WHERE id = %s",
        (hb_tag_id,),
    )
    async with db_conn.cursor() as cur:
        await cur.execute("SELECT tags_text, search_tsv::text AS tsv FROM items WHERE id = %s", (item_id,))
        renamed = await cur.fetchone()
    assert renamed is not None
    assert "Melancholy" in renamed["tags_text"]
    assert "Heartbreak" not in renamed["tags_text"]
    assert "melancholi" in renamed["tsv"] or "melancholy" in renamed["tsv"]

    # Deleting tag cascades to item_tags and triggers refresh
    await db_conn.execute("DELETE FROM tags WHERE id = %s", (hb_tag_id,))
    async with db_conn.cursor() as cur:
        await cur.execute("SELECT tags_text FROM items WHERE id = %s", (item_id,))
        after_del = await cur.fetchone()
    assert after_del is not None
    assert "Melancholy" not in after_del["tags_text"]
    assert "Late Night" in after_del["tags_text"]

    # Cascade delete of parent item with child transcript + item_tags MUST succeed cleanly
    await db_conn.execute("DELETE FROM items WHERE id = %s", (item_id,))
    async with db_conn.cursor() as cur:
        await cur.execute("SELECT COUNT(*) AS cnt FROM items WHERE id = %s", (item_id,))
        assert (await cur.fetchone())["cnt"] == 0  # type: ignore[index]


async def test_tsvector_abc_field_weights(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    item_a, _ = await create_item(
        db_conn,
        title="Mehfil Gold Edition",
        media_category="shayari",
        source_channel="seed",
        scene_description="quiet room",
    )
    item_b, _ = await create_item(
        db_conn,
        title="Evening Couplet",
        media_category="shayari",
        source_channel="seed",
        scene_description="quiet room",
    )
    await upsert_transcript(
        db_conn,
        item_b["id"],
        romanized_hinglish="is mehfil mein sab khamosh hain",
    )
    item_c, _ = await create_item(
        db_conn,
        title="Acoustic Loop",
        media_category="bgm_tune",
        source_channel="seed",
        scene_description="warm ambient mehfil background track",
    )

    async with db_conn.cursor() as cur:
        await cur.execute(
            """
            SELECT id,
                   ts_rank_cd(search_tsv, websearch_to_tsquery('simple', 'mehfil')) AS rank
            FROM items
            WHERE search_tsv @@ websearch_to_tsquery('simple', 'mehfil')
            ORDER BY rank DESC
            """
        )
        ranked = await cur.fetchall()

    ranked_ids = [r["id"] for r in ranked]
    assert ranked_ids == [item_a["id"], item_b["id"], item_c["id"]]
    assert ranked[0]["rank"] > ranked[1]["rank"] > ranked[2]["rank"]


async def test_pg_trgm_word_similarity_short_query_long_shayari(
    db_conn: AsyncConnection[dict[str, Any]],
) -> None:
    long_couplet = (
        "Woh sham jab baarish ki boondein khidki par dastak deti hain, "
        "tab dil ke kisi kone mein tera pyaar aur tera intezaar phir se jaag uthta hai, "
        "aur har khamosh shayari mein sirf teri mohabbat ka zikr milta hai."
    )
    assert len(long_couplet) > 200

    item, _ = await create_item(
        db_conn,
        title="Baarish Aur Yaadein",
        media_category="shayari",
        source_channel="seed",
    )
    await upsert_transcript(db_conn, item["id"], romanized_hinglish=long_couplet)
    await db_conn.commit()

    for query in ("pyar", "intezar", "shairi", "muhabat"):
        resp = await hybrid_search(db_conn, query=query, query_embedding=None)
        assert resp.mode == "hybrid_rrf"
        assert len(resp.results) >= 1, f"Expected match for Hinglish query {query!r}"
        top = resp.results[0]
        assert top.item["id"] == item["id"]
        assert top.xray.trgm_rank == 1
        assert top.xray.trgm_score is not None
        assert top.xray.trgm_score >= 0.30
