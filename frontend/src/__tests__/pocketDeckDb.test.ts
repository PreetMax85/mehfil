import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  addPendingShare,
  clearPocketDeck,
  flushPendingShares,
  getAllPendingShares,
  getAllPocketItems,
  getPocketMediaBlob,
  POCKET_DECK_DB_NAME,
  putPocketItem,
  putPocketMediaBlob,
  removePocketItem,
  resetPocketDeckDbForTests,
  searchPocketDeckOffline,
} from '../lib/pocketDeckDb';
import { makeHindiShayari, makeItem, makeUrduShayari } from './fixtures';

async function deleteTestDb(): Promise<void> {
  await resetPocketDeckDbForTests();
  await new Promise<void>((resolve) => {
    const req = indexedDB.deleteDatabase(POCKET_DECK_DB_NAME);
    req.onsuccess = () => resolve();
    req.onerror = () => resolve();
    req.onblocked = () => resolve();
  });
}

describe('pocketDeckDb (mehfil_pocket_v1 IndexedDB)', () => {
  beforeEach(async () => {
    await deleteTestDb();
  });

  it('stores items and media blobs, and runs offline Hinglish + category chip search', async () => {
    const meme = makeItem({ id: 'm1', title: 'Awkward Monkey', media_category: 'meme', is_favorite: true });
    const shayari = makeHindiShayari({ id: 's1', is_favorite: true });
    const urdu = makeUrduShayari({ id: 's2', is_favorite: true });
    const tune = makeItem({
      id: 't1',
      title: '2am Rain Lo-Fi',
      media_category: 'bgm_tune',
      is_favorite: true,
    });

    await putPocketItem(meme);
    await putPocketMediaBlob({
      item_id: meme.id,
      media_id: meme.media_id,
      blob: new Blob(['fake-png-bytes'], { type: 'image/png' }),
      thumb_blob: null,
      mime_type: 'image/png',
      filename: 'awkward-monkey.png',
      file_size_bytes: 14,
      cached_at: new Date().toISOString(),
    });
    await putPocketItem(shayari);
    await putPocketItem(urdu);
    await putPocketItem(tune);

    expect((await getPocketMediaBlob('m1'))?.filename).toBe('awkward-monkey.png');

    // Hinglish variant search offline ("pyar" matches "Pyaar", "intzaar" matches "intezaar")
    const hits = await searchPocketDeckOffline('pyar intzaar', 'shayaris');
    expect(hits.map((h) => h.item.id)).toContain('s1');

    // Tunes chip includes bgm_tune
    const tuneHits = await searchPocketDeckOffline('', 'tunes');
    expect(tuneHits.map((h) => h.item.id)).toEqual(['t1']);

    // Removing an item deletes both metadata and media blob
    await removePocketItem('m1');
    expect(await getPocketMediaBlob('m1')).toBeUndefined();
    expect((await getAllPocketItems()).map((i) => i.id)).not.toContain('m1');
  });

  it('clearPocketDeck clears cached items & blobs while preserving pending_shares', async () => {
    await putPocketItem(makeItem({ id: 'm-clear', is_favorite: true }));
    await putPocketMediaBlob({
      item_id: 'm-clear',
      media_id: 'med-1',
      blob: new Blob(['abc'], { type: 'image/png' }),
      thumb_blob: null,
      mime_type: 'image/png',
      filename: 'clear.png',
      file_size_bytes: 3,
      cached_at: new Date().toISOString(),
    });
    await addPendingShare({
      title: 'Offline Reel',
      text: 'https://instagram.com/reel/abc',
      url: 'https://instagram.com/reel/abc',
      files: [],
      created_at: new Date().toISOString(),
    });

    await clearPocketDeck();

    expect(await getAllPocketItems()).toHaveLength(0);
    expect(await getPocketMediaBlob('m-clear')).toBeUndefined();
    const pending = await getAllPendingShares();
    expect(pending).toHaveLength(1);
    expect(pending[0].title).toBe('Offline Reel');
  });

  it('flushPendingShares posts queued shares in FIFO order and preserves on 5xx/offline', async () => {
    await addPendingShare({
      title: 'First Share',
      text: 'https://reddit.com/r/memes/1',
      url: 'https://reddit.com/r/memes/1',
      files: [
        {
          name: 'clip.mp4',
          type: 'video/mp4',
          blob: new Blob(['mp4data'], { type: 'video/mp4' }),
        },
      ],
      created_at: '2026-12-29T10:00:00Z',
    });
    await addPendingShare({
      title: 'Second Share',
      text: 'https://reddit.com/r/memes/2',
      url: 'https://reddit.com/r/memes/2',
      files: [],
      created_at: '2026-12-29T10:01:00Z',
    });

    // First call succeeds, second hits 503 -> stops early keeping Second Share
    const fetchFn = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ status: 'queued' }), { status: 202 }))
      .mockResolvedValueOnce(new Response('Unavailable', { status: 503 }));

    const result1 = await flushPendingShares({ fetchFn });
    expect(result1).toEqual({ flushed: 1, dropped: 0, remaining: 1 });
    expect(fetchFn).toHaveBeenCalledTimes(2);
    expect(fetchFn.mock.calls[0][0]).toBe('/api/v1/ingest/share');

    // Second reconnect succeeds
    const fetchFn2 = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ status: 'queued' }), { status: 202 }));
    const result2 = await flushPendingShares({ fetchFn: fetchFn2 });
    expect(result2).toEqual({ flushed: 1, dropped: 0, remaining: 0 });
  });
});
