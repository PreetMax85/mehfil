"""Tests for MockAIProvider, curated fixtures (>=30), and Giphy query clamping/fallback."""

from __future__ import annotations

import math

from mehfil.ai import (
    AIEnrichmentSchema,
    CURATED_FIXTURES,
    MockAIProvider,
    build_embedding_text,
    clamp_giphy_query,
    discover_similar_by_query,
)
from mehfil.config import Settings


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def test_curated_fixtures_count_and_schema() -> None:
    assert len(CURATED_FIXTURES) >= 30
    categories = {f["media_category"] for f in CURATED_FIXTURES}
    assert {"meme", "shayari", "video_clip", "gif", "voice_clip", "bgm_tune"}.issubset(categories)

    for fx in CURATED_FIXTURES:
        parsed = AIEnrichmentSchema(
            title=fx["title"],
            media_category=fx["media_category"],
            ocr_text=fx.get("ocr_text", ""),
            spoken_transcript=fx.get("spoken_transcript", ""),
            romanized_hinglish=fx.get("romanized_hinglish", ""),
            original_script=fx.get("original_script", ""),
            scene_description=fx.get("scene_description", ""),
            meme_template=fx.get("meme_template", ""),
            mood_tags=list(fx.get("mood_tags", [])),
            situation_triggers=list(fx.get("situation_triggers", [])),
            detected_languages=list(fx.get("detected_languages", [])),
        )
        assert parsed.title


async def test_mock_embedder_unit_norm_and_cross_script_similarity() -> None:
    provider = MockAIProvider()
    v_dev = await provider.embed_text("इंतज़ार और मोहब्बत की शायरी")
    v_hing = await provider.embed_text("pyar intezar shairi")
    v_urdu = await provider.embed_text("محبت اور انتظار کی شاعری")
    v_k8s = await provider.embed_text("production kubernetes outage monday morning coffee")

    for v in (v_dev, v_hing, v_urdu, v_k8s):
        assert len(v) == 768
        assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-5)

    sim_hing = _cosine(v_dev, v_hing)
    sim_urdu = _cosine(v_dev, v_urdu)
    sim_unrel = _cosine(v_dev, v_k8s)
    assert sim_hing > sim_unrel + 0.3
    assert sim_urdu > sim_unrel + 0.3


async def test_mock_enrich_preserves_devanagari_and_urdu() -> None:
    provider = MockAIProvider()
    res_hi = await provider.enrich_media(
        text_hint="इंतज़ार की घड़ियाँ भी हसीन होती हैं",
        title_hint="Haseen Intezaar",
        media_category_hint="shayari",
    )
    assert "इंतज़ार" in res_hi.original_script
    assert "intezaar" in res_hi.romanized_hinglish.lower()
    assert "hi" in res_hi.detected_languages

    res_ur = await provider.enrich_media(
        text_hint="محبت اور انتظار کی شاعری",
        media_category_hint="shayari",
    )
    assert "انتظار" in res_ur.original_script
    assert "ur" in res_ur.detected_languages


def test_clamp_giphy_query() -> None:
    long_q = "funny indian hangout cricket celebration reaction meme " * 3
    clamped = clamp_giphy_query(long_q, max_len=50)
    assert len(clamped) <= 50
    assert clamped
    assert not clamped.endswith(" ")


async def test_discover_fallback_when_giphy_key_missing(db_conn) -> None:
    settings = Settings(giphy_api_key="", ai_provider="mock")
    provider = MockAIProvider()
    res = await discover_similar_by_query(
        db_conn,
        query="funny indian cricket celebration meme " * 3,
        ai_provider=provider,
        settings=settings,
        limit=5,
    )
    assert res["source"] == "internal_pgvector"
    assert res["giphy_enabled"] is False
    assert res["external_items"] == []
    assert len(res["query_used"]) <= 50
    assert build_embedding_text({"title": "test", "mood_tags": ["funny"]}) == "test funny"
