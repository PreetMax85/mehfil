import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MediaCard } from '../components/MediaCard';
import { ToastProvider } from '../components/ToastRegion';
import { MediaPlaybackProvider } from '../context/MediaPlaybackContext';
import {
  POCKET_DECK_DB_NAME,
  putPocketItem,
  putPocketMediaBlob,
  resetPocketDeckDbForTests,
} from '../lib/pocketDeckDb';
import { makeItem, makeUrduShayari } from './fixtures';

async function deleteTestDb(): Promise<void> {
  await resetPocketDeckDbForTests();
  await new Promise<void>((resolve) => {
    const req = indexedDB.deleteDatabase(POCKET_DECK_DB_NAME);
    req.onsuccess = () => resolve();
    req.onerror = () => resolve();
    req.onblocked = () => resolve();
  });
}

describe('MediaCard variants, single-active playback, anti-clutter & ObjectURL cleanup', () => {
  beforeEach(async () => {
    await deleteTestDb();
  });

  it('caps visible mood tags at <= 2 and formats duration_ms into m:ss for video clips', () => {
    const video = makeItem({
      id: 'vid-1',
      title: 'Late Night Rain Reel',
      media_category: 'video_clip',
      mime_type: 'video/mp4',
      duration_ms: 14_000,
      mood_tags: ['rain', 'chill', 'late_night', 'nostalgic'],
    });

    render(
      <ToastProvider>
        <MediaPlaybackProvider>
          <MediaCard item={video} onToggleFavorite={vi.fn()} onOpenSimilar={vi.fn()} />
        </MediaPlaybackProvider>
      </ToastProvider>
    );

    expect(screen.getByText('0:14')).toBeInTheDocument();
    const moodContainer = screen.getByTestId('card-mood-tags');
    expect(moodContainer.children).toHaveLength(2);
  });

  it('coordinates single-active playback: playing Audio Card B pauses Audio Card A', async () => {
    const user = userEvent.setup();
    const pauseSpy = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);

    const tuneA = makeItem({
      id: 'tune-a',
      title: 'Rain Lo-Fi A',
      media_category: 'bgm_tune',
      mime_type: 'audio/mpeg',
      duration_ms: 42_000,
    });
    const tuneB = makeItem({
      id: 'tune-b',
      title: 'Shehnai Drama B',
      media_category: 'voice_clip',
      mime_type: 'audio/mpeg',
      duration_ms: 18_000,
    });

    render(
      <ToastProvider>
        <MediaPlaybackProvider>
          <MediaCard item={tuneA} onToggleFavorite={vi.fn()} onOpenSimilar={vi.fn()} />
          <MediaCard item={tuneB} onToggleFavorite={vi.fn()} onOpenSimilar={vi.fn()} />
        </MediaPlaybackProvider>
      </ToastProvider>
    );

    await user.click(screen.getByRole('button', { name: 'Play Rain Lo-Fi A' }));
    expect(screen.getByRole('button', { name: 'Pause Rain Lo-Fi A' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Play Shehnai Drama B' }));
    expect(pauseSpy).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Play Rain Lo-Fi A' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pause Shehnai Drama B' })).toBeInTheDocument();
  });

  it('controls GIF video playback via IntersectionObserver (threshold 0.4)', () => {
    let observerCb: IntersectionObserverCallback | null = null;
    const observeSpy = vi.fn();
    const disconnectSpy = vi.fn();

    class TestIO implements IntersectionObserver {
      readonly root = null;
      readonly rootMargin = '';
      readonly thresholds = [0.4];
      constructor(cb: IntersectionObserverCallback) {
        observerCb = cb;
      }
      observe = observeSpy;
      unobserve = vi.fn();
      disconnect = disconnectSpy;
      takeRecords = () => [];
    }

    const prevIO = globalThis.IntersectionObserver;
    globalThis.IntersectionObserver = TestIO;
    const playSpy = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
    const pauseSpy = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});

    try {
      const gif = makeItem({
        id: 'gif-1',
        title: 'Awkward Blink GIF',
        media_category: 'gif',
        mime_type: 'video/mp4',
        media_url: '/api/v1/media/gif-1',
      });

      const { unmount } = render(
        <ToastProvider>
          <MediaPlaybackProvider>
            <MediaCard item={gif} onToggleFavorite={vi.fn()} onOpenSimilar={vi.fn()} />
          </MediaPlaybackProvider>
        </ToastProvider>
      );

      expect(observeSpy).toHaveBeenCalledTimes(1);
      expect(observerCb).not.toBeNull();

      // Enter viewport >= 0.4 -> play
      observerCb!(
        [{ isIntersecting: true, intersectionRatio: 0.6 } as IntersectionObserverEntry],
        {} as IntersectionObserver
      );
      expect(playSpy).toHaveBeenCalled();

      // Leave viewport -> pause
      observerCb!(
        [{ isIntersecting: false, intersectionRatio: 0 } as IntersectionObserverEntry],
        {} as IntersectionObserver
      );
      expect(pauseSpy).toHaveBeenCalled();

      unmount();
      expect(disconnectSpy).toHaveBeenCalledTimes(1);
    } finally {
      globalThis.IntersectionObserver = prevIO;
    }
  });

  it('uses IndexedDB ObjectURL for cached Pocket Deck media and revokes it on unmount', async () => {
    const meme = makeItem({ id: 'objurl-meme', title: 'Cached Meme' });
    await putPocketItem(meme);
    await putPocketMediaBlob({
      item_id: meme.id,
      media_id: meme.media_id,
      blob: new Blob(['png-bytes'], { type: 'image/png' }),
      thumb_blob: null,
      mime_type: 'image/png',
      filename: 'cached-meme.png',
      file_size_bytes: 9,
      cached_at: new Date().toISOString(),
    });

    const createSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mehfil-cached-1');
    const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});

    const { unmount } = render(
      <ToastProvider>
        <MediaPlaybackProvider>
          <MediaCard
            item={meme}
            isCachedOffline
            onToggleFavorite={vi.fn()}
            onOpenSimilar={vi.fn()}
          />
        </MediaPlaybackProvider>
      </ToastProvider>
    );

    await waitFor(() => {
      const img = screen.getByRole('img', { name: 'Cached Meme' });
      expect(img).toHaveAttribute('src', 'blob:mehfil-cached-1');
    });
    expect(createSpy).toHaveBeenCalled();
    expect(screen.getByTestId('offline-ready-objurl-meme')).toBeInTheDocument();

    unmount();
    expect(revokeSpy).toHaveBeenCalledWith('blob:mehfil-cached-1');
  });

  it('renders Shayari variant inside MediaCard cleanly', () => {
    render(
      <ToastProvider>
        <MediaPlaybackProvider>
          <MediaCard item={makeUrduShayari()} onToggleFavorite={vi.fn()} onOpenSimilar={vi.fn()} />
        </MediaPlaybackProvider>
      </ToastProvider>
    );
    expect(screen.getByTestId('shayari-original-script')).toHaveAttribute('dir', 'rtl');
  });
});
