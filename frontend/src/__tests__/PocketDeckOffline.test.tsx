import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import {
  addPendingShare,
  getAllPendingShares,
  getPocketMediaBlob,
  POCKET_DECK_DB_NAME,
  resetPocketDeckDbForTests,
} from '../lib/pocketDeckDb';
import { makeItem, makeSearchResponse } from './fixtures';

async function deleteTestDb(): Promise<void> {
  await resetPocketDeckDbForTests();
  await new Promise<void>((resolve) => {
    const req = indexedDB.deleteDatabase(POCKET_DECK_DB_NAME);
    req.onsuccess = () => resolve();
    req.onerror = () => resolve();
    req.onblocked = () => resolve();
  });
}

describe('Offline Pocket Deck End-to-End Lifecycle', () => {
  beforeEach(async () => {
    await deleteTestDb();
    window.localStorage.clear();
    window.history.replaceState({}, '', '/');
    Object.defineProperty(navigator, 'onLine', { configurable: true, writable: true, value: true });
  });

  it('pins favorite caching blob to IDB, switches to offline Hinglish search + ObjectURL playback, and flushes pending_shares on online event', async () => {
    const user = userEvent.setup();
    const meme = makeItem({
      id: 'fav-meme-1',
      title: 'Pyaar Meme Classic',
      media_category: 'meme',
      romanized_hinglish: 'pyaar aur intezaar meme',
      media_url: '/api/v1/media/med-fav-1',
      thumbnail_url: '/api/v1/media/med-fav-1',
    });

    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:offline-fav-meme');

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/search')) {
        return new Response(JSON.stringify(makeSearchResponse([meme])), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url === '/api/v1/items/fav-meme-1/favorite') {
        return new Response(
          JSON.stringify({ id: 'fav-meme-1', is_favorite: true, is_pinned_offline: true }),
          { status: 200 }
        );
      }
      if (url === '/api/v1/media/med-fav-1') {
        return new Response('cached-image-bytes', {
          status: 200,
          headers: { 'Content-Type': 'image/png' },
        });
      }
      if (url === '/api/v1/ingest/share') {
        return new Response(
          JSON.stringify({
            status: 'queued',
            job_ids: ['j-flushed-1'],
            item_id: null,
            deduplicated: false,
            detected_channel: 'url',
          }),
          { status: 202 }
        );
      }
      return new Response('{}', { status: 200 });
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText('Pyaar Meme Classic')).toBeInTheDocument();
    });

    // 1. Pin favorite -> caches blob to IndexedDB
    await user.click(screen.getByRole('button', { name: /Pin Pyaar Meme Classic to Pocket Deck/i }));

    await waitFor(async () => {
      const blobRec = await getPocketMediaBlob('fav-meme-1');
      expect(blobRec).toBeDefined();
      expect(blobRec?.mime_type).toBe('image/png');
    });

    // 2. Go offline & queue an offline share in pending_shares
    await addPendingShare({
      title: 'Offline Shared Reel',
      text: 'https://www.instagram.com/reel/OFFLINE/',
      url: 'https://www.instagram.com/reel/OFFLINE/',
      files: [],
      created_at: new Date().toISOString(),
    });

    act(() => {
      Object.defineProperty(navigator, 'onLine', { configurable: true, value: false });
      window.dispatchEvent(new Event('offline'));
    });

    await waitFor(() => {
      expect(screen.getByTestId('offline-status-pill')).toHaveTextContent(
        /Offline • Pocket Deck \(1 ready\)/i
      );
    });

    // 3. Switch to Pocket Deck tab & search offline with Hinglish variant "pyar intzaar"
    await user.click(screen.getByRole('button', { name: 'Pocket Deck' }));
    const searchInput = screen.getByRole('searchbox', { name: /Search vault/i });
    await user.type(searchInput, 'pyar intzaar');

    await waitFor(() => {
      const img = screen.getByRole('img', { name: 'Pyaar Meme Classic' });
      expect(img).toHaveAttribute('src', 'blob:offline-fav-meme');
    });

    // 4. Reconnect -> window 'online' event automatically flushes pending_shares to /api/v1/ingest/share
    act(() => {
      Object.defineProperty(navigator, 'onLine', { configurable: true, value: true });
      window.dispatchEvent(new Event('online'));
    });

    await waitFor(async () => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/ingest/share',
        expect.objectContaining({ method: 'POST' })
      );
      expect(await getAllPendingShares()).toHaveLength(0);
    });
  });

  it('does not bind a video blob as a thumbnail ObjectURL when thumb_blob is null', async () => {
    const { putPocketItem, putPocketMediaBlob } = await import('../lib/pocketDeckDb');
    const videoItem = makeItem({
      id: 'vid-nothumb-1',
      title: 'Clip Without Thumb',
      media_category: 'video_clip',
      mime_type: 'video/mp4',
      media_url: '/api/v1/media/med-vid-1',
      thumbnail_url: null,
    });
    await putPocketItem(videoItem, { blobCached: true });
    await putPocketMediaBlob({
      item_id: videoItem.id,
      media_id: 'med-vid-1',
      blob: new Blob(['fake-mp4'], { type: 'video/mp4' }),
      thumb_blob: null,
      mime_type: 'video/mp4',
      filename: 'clip.mp4',
      file_size_bytes: 8,
      cached_at: new Date().toISOString(),
    });

    const createUrlSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:should-not-use-for-thumb');
    const { usePocketObjectUrl } = await import('../lib/usePocketObjectUrl');
    function Probe() {
      const thumb = usePocketObjectUrl('vid-nothumb-1', null, 'thumb', 0);
      return <span data-testid="thumb-url">{thumb ?? 'none'}</span>;
    }
    render(<Probe />);
    await waitFor(() => {
      expect(screen.getByTestId('thumb-url')).toHaveTextContent('none');
    });
    expect(createUrlSpy).not.toHaveBeenCalled();
  });
});
