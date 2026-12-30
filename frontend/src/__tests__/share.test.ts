import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MAX_WEB_SHARE_FILE_BYTES, shareItem } from '../lib/share';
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

describe('shareItem (1-tap Android Web Share API & fallbacks)', () => {
  beforeEach(async () => {
    await deleteTestDb();
    Object.defineProperty(navigator, 'share', {
      configurable: true,
      writable: true,
      value: undefined,
    });
    Object.defineProperty(navigator, 'canShare', {
      configurable: true,
      writable: true,
      value: undefined,
    });
  });

  it('uses Pocket Deck IDB blob 0ms fast path (zero network fetch) and omits url alongside files', async () => {
    const meme = makeItem({ id: 'fast-meme', title: 'Fast Meme', mime_type: 'image/png' });
    await putPocketItem(meme);
    await putPocketMediaBlob({
      item_id: meme.id,
      media_id: meme.media_id,
      blob: new Blob(['png-bytes'], { type: 'image/png' }),
      thumb_blob: null,
      mime_type: 'image/png',
      filename: 'fast-meme.png',
      file_size_bytes: 9,
      cached_at: new Date().toISOString(),
    });

    const shareSpy = vi.fn().mockResolvedValue(undefined);
    const canShareSpy = vi.fn().mockReturnValue(true);
    Object.defineProperty(navigator, 'share', { configurable: true, value: shareSpy });
    Object.defineProperty(navigator, 'canShare', { configurable: true, value: canShareSpy });

    const fetchFn = vi.fn<typeof fetch>();
    const recordShared = vi.fn().mockResolvedValue({ id: meme.id, share_count: 3 });

    const outcome = await shareItem(meme, { fetchFn, recordShared });

    expect(outcome.status).toBe('shared');
    expect(fetchFn).not.toHaveBeenCalled();
    expect(canShareSpy).toHaveBeenCalledTimes(1);
    expect(shareSpy).toHaveBeenCalledTimes(1);

    const payload = shareSpy.mock.calls[0][0] as ShareData;
    expect(payload.files).toHaveLength(1);
    expect(payload.files?.[0]).toBeInstanceOf(File);
    expect(payload.url).toBeUndefined();
    expect(recordShared).toHaveBeenCalledWith('fast-meme');
  });

  it('silently ignores AbortError when user dismisses Android Share Sheet', async () => {
    const meme = makeItem({ id: 'abort-meme' });
    const shareSpy = vi.fn().mockRejectedValue(new DOMException('Cancelled', 'AbortError'));
    Object.defineProperty(navigator, 'share', { configurable: true, value: shareSpy });
    Object.defineProperty(navigator, 'canShare', { configurable: true, value: () => true });

    const fetchFn = vi
      .fn<typeof fetch>()
      .mockResolvedValue(
        new Response('abc', { status: 200, headers: { 'Content-Type': 'image/png' } })
      );
    const recordShared = vi.fn();

    const outcome = await shareItem(meme, { fetchFn, recordShared });
    expect(outcome.status).toBe('cancelled');
    expect(recordShared).not.toHaveBeenCalled();
  });

  it('falls back to download when media exceeds 48 MB Android Web Share cap', async () => {
    const bigVideo = makeItem({
      id: 'big-video',
      media_category: 'video_clip',
      mime_type: 'video/mp4',
    });
    const fakeBigBlob = await new Response('tiny', {
      headers: { 'Content-Type': 'video/mp4' },
    }).blob();
    Object.defineProperty(fakeBigBlob, 'size', { value: MAX_WEB_SHARE_FILE_BYTES + 1024 });

    const shareSpy = vi.fn();
    Object.defineProperty(navigator, 'share', { configurable: true, value: shareSpy });
    Object.defineProperty(navigator, 'canShare', { configurable: true, value: () => true });
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:big-video-download');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});

    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue({
      ok: true,
      status: 200,
      blob: async () => fakeBigBlob,
    } as unknown as Response);

    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const recordShared = vi.fn().mockResolvedValue(null);

    const outcome = await shareItem(bigVideo, { fetchFn, recordShared });
    expect(outcome.status).toBe('downloaded');
    expect(shareSpy).not.toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(recordShared).toHaveBeenCalledWith('big-video');
  });

  it('falls back to clipboard copy for text-only shayaris on desktop without navigator.share', async () => {
    const shayari = makeUrduShayari();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });

    const recordShared = vi.fn().mockResolvedValue(null);
    const outcome = await shareItem(shayari, { recordShared });

    expect(outcome.status).toBe('copied');
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('محبت اور انتظار'));
    expect(recordShared).toHaveBeenCalledWith(shayari.id);
  });

  it('falls back to file download on desktop browsers without navigator.share', async () => {
    const meme = makeItem({ id: 'desktop-meme' });
    const fetchFn = vi
      .fn<typeof fetch>()
      .mockResolvedValue(
        new Response('xyz', { status: 200, headers: { 'Content-Type': 'image/png' } })
      );
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const recordShared = vi.fn().mockResolvedValue(null);

    const outcome = await shareItem(meme, { fetchFn, recordShared });
    expect(outcome.status).toBe('downloaded');
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(recordShared).toHaveBeenCalledWith('desktop-meme');
  });
});
