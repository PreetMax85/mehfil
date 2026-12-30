import type { ItemCard, SearchResponse, XRayBreakdown } from '../types/api';

export function makeItem(overrides: Partial<ItemCard> = {}): ItemCard {
  return {
    id: 'item-1',
    title: 'Hera Pheri Reaction Meme',
    media_category: 'meme',
    source_channel: 'seed',
    source_url: null,
    is_favorite: false,
    is_pinned_offline: false,
    share_count: 2,
    ai_status: 'enriched',
    ocr_text: 'Paisa hi paisa hoga',
    spoken_transcript: '',
    romanized_hinglish: 'paisa hi paisa hoga',
    original_script: '',
    scene_description: 'Babu Rao excited reaction',
    meme_template: 'Hera Pheri',
    user_note: '',
    mood_tags: ['comedy', 'hype', 'desimeme'],
    situation_triggers: ['salary day', 'splitting bill'],
    platform_metadata: {},
    media_id: 'media-1',
    media_url: '/api/v1/media/media-1',
    thumbnail_url: '/api/v1/media/thumb-1',
    mime_type: 'image/png',
    file_size_bytes: 120_000,
    duration_ms: null,
    width: 640,
    height: 480,
    created_at: '2026-12-29T10:00:00Z',
    updated_at: '2026-12-29T10:00:00Z',
    ...overrides,
  };
}

export function makeUrduShayari(overrides: Partial<ItemCard> = {}): ItemCard {
  return makeItem({
    id: 'shayari-ur-1',
    title: 'Shaam-e-Intezaar',
    media_category: 'shayari',
    ocr_text: '',
    romanized_hinglish: 'Mohabbat aur intezaar ki shaam\nKhamoshi mein tera naam',
    original_script: 'محبت اور انتظار کی شام\nخاموشی میں تیرا نام',
    scene_description: 'Late night Urdu ghazal couplet',
    meme_template: '',
    mood_tags: ['heartbreak', 'late_night'],
    situation_triggers: ['2am rain'],
    media_id: null,
    media_url: null,
    thumbnail_url: null,
    mime_type: 'text/plain',
    file_size_bytes: 0,
    ...overrides,
  });
}

export function makeHindiShayari(overrides: Partial<ItemCard> = {}): ItemCard {
  return makeItem({
    id: 'shayari-hi-1',
    title: 'Baarish Aur Pyaar',
    media_category: 'shayari',
    ocr_text: '',
    romanized_hinglish: 'Pyaar aur baarish ka intezaar',
    original_script: 'प्यार और बारिश का इंतज़ार\nख़ामोशी में बस तेरा नाम',
    scene_description: 'Monsoon Hindi couplet',
    meme_template: '',
    mood_tags: ['romantic', 'rain'],
    situation_triggers: ['monsoon drive'],
    media_id: null,
    media_url: null,
    thumbnail_url: null,
    mime_type: 'text/plain',
    file_size_bytes: 0,
    ...overrides,
  });
}

export function makeXRay(overrides: Partial<XRayBreakdown> = {}): XRayBreakdown {
  return {
    rrf_score: 0.0328,
    semantic_rank: 1,
    semantic_score: 0.86,
    fts_rank: 2,
    fts_score: 0.41,
    trgm_rank: 1,
    trgm_score: 0.74,
    ...overrides,
  };
}

export function makeSearchResponse(
  items: ItemCard[],
  overrides: Partial<SearchResponse> = {}
): SearchResponse {
  return {
    query: 'pyaar shairi',
    normalized_query: 'pyar shairi',
    mode: 'hybrid_rrf',
    sql_latency_ms: 4.82,
    rrf_config: { k: 60, w_semantic: 0.5, w_fts: 0.25, w_trgm: 0.25 },
    total: items.length,
    results: items.map((item, idx) => ({
      item,
      xray: makeXRay({ semantic_rank: idx + 1 }),
    })),
    ...overrides,
  };
}
