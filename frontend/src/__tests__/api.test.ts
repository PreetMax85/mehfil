import { describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  chipToSearchParams,
  discoverSimilarItems,
  getJobs,
  getPocketDeck,
  getSimilarItems,
  importExportBacklog,
  ingestText,
  ingestUrl,
  NetworkOfflineError,
  resolveMediaUrl,
  retryJob,
  cancelJob,
  scanWatchInbox,
  searchVault,
  toggleFavorite,
  togglePinOffline,
  recordItemShared,
} from '../lib/api';
import { makeItem, makeSearchResponse } from './fixtures';

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('API client (/api/v1 canonical contract)', () => {
  it('maps all 7 filter chips to exact PROJECT.md query parameters', () => {
    expect(chipToSearchParams('all')).toEqual({});
    expect(chipToSearchParams('memes')).toEqual({ categories: 'meme,image' });
    expect(chipToSearchParams('gifs')).toEqual({ categories: 'gif' });
    expect(chipToSearchParams('shayaris')).toEqual({ categories: 'shayari' });
    expect(chipToSearchParams('videos')).toEqual({ categories: 'video_clip' });
    expect(chipToSearchParams('tunes')).toEqual({ categories: 'bgm_tune,voice_clip' });
    expect(chipToSearchParams('favorites')).toEqual({ favorites_only: true });
  });

  it('calls GET /api/v1/search with canonical params and passes AbortSignal', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(mockJsonResponse(makeSearchResponse([makeItem()])));
    const controller = new AbortController();

    const res = await searchVault({
      q: 'pyaar',
      chip: 'tunes',
      limit: 12,
      offset: 4,
      signal: controller.signal,
    });

    expect(res.mode).toBe('hybrid_rrf');
    const [calledUrl, calledInit] = fetchSpy.mock.calls[0];
    expect(String(calledUrl)).toBe(
      '/api/v1/search?q=pyaar&categories=bgm_tune%2Cvoice_clip&limit=12&offset=4'
    );
    expect(calledInit?.signal).toBe(controller.signal);
  });

  it('throws NetworkOfflineError on fetch TypeError and rethrows AbortError untouched', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(new TypeError('Failed to fetch'));
    await expect(searchVault({ q: 'rain' })).rejects.toBeInstanceOf(NetworkOfflineError);

    const abortErr = new DOMException('Aborted', 'AbortError');
    vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(abortErr);
    await expect(searchVault({ q: 'rain' })).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('throws ApiError on HTTP 4xx/5xx responses', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      mockJsonResponse({ detail: 'Invalid export format', error_code: 'BAD_EXPORT' }, 422)
    );
    await expect(getPocketDeck()).rejects.toMatchObject({
      name: 'ApiError',
      status: 422,
      detail: 'Invalid export format',
      errorCode: 'BAD_EXPORT',
    } satisfies Partial<ApiError>);
  });

  it('hits canonical /api/v1 endpoints for items, discovery, imports, watch inbox, and jobs', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(async () => mockJsonResponse({ ok: true }));

    await getSimilarItems('item-42', 8);
    await discoverSimilarItems('item-42', 8);
    await toggleFavorite('item-42', true);
    await togglePinOffline('item-42', true);
    await recordItemShared('item-42');
    await getPocketDeck();
    await ingestUrl({ url: 'https://reddit.com/r/memes/123' });
    await ingestText({ text: 'Dil ki baat', media_category: 'shayari' });
    await importExportBacklog(new File(['{}'], 'saved_posts.json'), 'instagram');
    await getJobs({ status: 'dead_letter' });
    await retryJob('job-9');
    await cancelJob('job-10');
    await scanWatchInbox();

    const urls = fetchSpy.mock.calls.map(([u]) => String(u));
    expect(urls).toEqual([
      '/api/v1/items/item-42/similar?limit=8',
      '/api/v1/items/item-42/discover?limit=8',
      '/api/v1/items/item-42/favorite',
      '/api/v1/items/item-42/pin-offline',
      '/api/v1/items/item-42/shared',
      '/api/v1/pocket-deck',
      '/api/v1/ingest/url',
      '/api/v1/ingest/text',
      '/api/v1/imports/export',
      '/api/v1/jobs?status=dead_letter&limit=50&offset=0',
      '/api/v1/jobs/job-9/retry',
      '/api/v1/jobs/job-10/cancel',
      '/api/v1/watch-inbox/scan',
    ]);
  });

  it('resolves media URL preferring media_url and falling back to /api/v1/media/{media_id}', () => {
    expect(resolveMediaUrl({ media_url: '/api/v1/media/m1', media_id: 'm2' })).toBe(
      '/api/v1/media/m1'
    );
    expect(resolveMediaUrl({ media_url: null, media_id: 'm2' })).toBe('/api/v1/media/m2');
    expect(resolveMediaUrl({ media_url: null, media_id: null })).toBeNull();
  });
});
