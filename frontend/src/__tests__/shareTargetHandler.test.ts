// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  extractFirstUrl,
  handleShareTargetPost,
  isShareTargetPostRequest,
} from '../lib/shareTargetHandler';
import {
  getAllPendingShares,
  POCKET_DECK_DB_NAME,
  resetPocketDeckDbForTests,
} from '../lib/pocketDeckDb';

async function deleteTestDb(): Promise<void> {
  await resetPocketDeckDbForTests();
  await new Promise<void>((resolve) => {
    const req = indexedDB.deleteDatabase(POCKET_DECK_DB_NAME);
    req.onsuccess = () => resolve();
    req.onerror = () => resolve();
    req.onblocked = () => resolve();
  });
}

describe('shareTargetHandler (SW POST /share-target)', () => {
  beforeEach(async () => {
    await deleteTestDb();
  });

  it('detects POST /share-target requests accurately', () => {
    expect(
      isShareTargetPostRequest(new Request('https://mehfil.ts.net/share-target', { method: 'POST' }))
    ).toBe(true);
    expect(
      isShareTargetPostRequest(new Request('https://mehfil.ts.net/share-target', { method: 'GET' }))
    ).toBe(false);
    expect(
      isShareTargetPostRequest(new Request('https://mehfil.ts.net/api/v1/ingest/share', { method: 'POST' }))
    ).toBe(false);
  });

  it('extracts Android URL-in-text quirk and forwards to POST /api/v1/ingest/share returning 303', async () => {
    expect(
      extractFirstUrl('', 'Check out this reel https://www.instagram.com/reel/XYZ123/! ', 'Reel')
    ).toBe('https://www.instagram.com/reel/XYZ123/');

    const form = new FormData();
    form.append('title', 'Funny Reel');
    form.append('text', 'Watch https://www.instagram.com/reel/XYZ123/.');

    const req = new Request('https://mehfil.ts.net/share-target', {
      method: 'POST',
      body: form,
    });

    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          status: 'queued',
          job_ids: ['job-abc'],
          item_id: null,
          deduplicated: false,
          detected_channel: 'url',
        }),
        { status: 202, headers: { 'Content-Type': 'application/json' } }
      )
    );

    const res = await handleShareTargetPost(req, { fetchFn });

    expect(res.status).toBe(303);
    expect(res.headers.get('Location')).toBe(
      'https://mehfil.ts.net/share-target?status=queued&channel=url&job_id=job-abc'
    );

    expect(fetchFn).toHaveBeenCalledTimes(1);
    const [targetUrl, init] = fetchFn.mock.calls[0];
    expect(targetUrl).toBe('https://mehfil.ts.net/api/v1/ingest/share');
    const forwarded = init?.body as FormData;
    expect(forwarded.get('url')).toBe('https://www.instagram.com/reel/XYZ123/');
  });

  it('forwards shared media files via multipart/form-data to /api/v1/ingest/share', async () => {
    const boundary = '----mehfilBoundary1';
    const body = [
      `--${boundary}`,
      'Content-Disposition: form-data; name="title"',
      '',
      'WhatsApp Meme',
      `--${boundary}`,
      'Content-Disposition: form-data; name="media"; filename="meme.png"',
      'Content-Type: image/png',
      '',
      'img-bytes',
      `--${boundary}--`,
      '',
    ].join('\r\n');

    const req = new Request('https://mehfil.ts.net/share-target', {
      method: 'POST',
      headers: { 'Content-Type': `multipart/form-data; boundary=${boundary}` },
      body,
    });

    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          status: 'queued',
          job_ids: ['job-file-1'],
          item_id: null,
          deduplicated: false,
          detected_channel: 'file',
        }),
        { status: 202 }
      )
    );

    const res = await handleShareTargetPost(req, { fetchFn });
    expect(res.status).toBe(303);
    expect(res.headers.get('Location')).toContain('status=queued');
    expect(res.headers.get('Location')).toContain('channel=file');
  });

  it('persists share to IndexedDB pending_shares when offline and returns 303 status=offline_queued', async () => {
    const boundary = '----mehfilBoundary2';
    const body = [
      `--${boundary}`,
      'Content-Disposition: form-data; name="title"',
      '',
      'Offline Couplet',
      `--${boundary}`,
      'Content-Disposition: form-data; name="text"',
      '',
      'Mohabbat aur intezaar',
      `--${boundary}`,
      'Content-Disposition: form-data; name="media"; filename="voice.mp3"',
      'Content-Type: audio/mpeg',
      '',
      'audio-bytes',
      `--${boundary}--`,
      '',
    ].join('\r\n');

    const req = new Request('https://mehfil.ts.net/share-target', {
      method: 'POST',
      headers: { 'Content-Type': `multipart/form-data; boundary=${boundary}` },
      body,
    });

    const fetchFn = vi.fn<typeof fetch>().mockRejectedValue(new TypeError('Offline'));
    const res = await handleShareTargetPost(req, { fetchFn });

    expect(res.status).toBe(303);
    expect(res.headers.get('Location')).toBe(
      'https://mehfil.ts.net/share-target?status=offline_queued'
    );

    const pending = await getAllPendingShares();
    expect(pending).toHaveLength(1);
    expect(pending[0].title).toBe('Offline Couplet');
    expect(pending[0].files).toHaveLength(1);
    expect(pending[0].files[0].name).toBe('voice.mp3');
  });

  it('returns 303 status=error on empty payload or 4xx without saving to pending_shares', async () => {
    const emptyReq = new Request('https://mehfil.ts.net/share-target', {
      method: 'POST',
      body: new FormData(),
    });
    const resEmpty = await handleShareTargetPost(emptyReq);
    expect(resEmpty.status).toBe(303);
    expect(resEmpty.headers.get('Location')).toContain('status=error');

    const badForm = new FormData();
    badForm.append('text', 'bad payload');
    const badReq = new Request('https://mehfil.ts.net/share-target', {
      method: 'POST',
      body: badForm,
    });
    const fetch400 = vi.fn<typeof fetch>().mockResolvedValue(new Response('Bad', { status: 400 }));
    const res400 = await handleShareTargetPost(badReq, { fetchFn: fetch400 });
    expect(res400.status).toBe(303);
    expect(res400.headers.get('Location')).toBe(
      'https://mehfil.ts.net/share-target?status=error&code=400'
    );
    expect(await getAllPendingShares()).toHaveLength(0);
  });
});
