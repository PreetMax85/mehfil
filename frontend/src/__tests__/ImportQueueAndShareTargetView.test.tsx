import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ImportQueueView } from '../components/ImportQueueView';
import { ShareTargetView } from '../components/ShareTargetView';
import { ToastProvider } from '../components/ToastRegion';
import { OfflineProvider } from '../context/OfflineContext';
import type { JobsResponse } from '../types/api';

const sampleJobsResponse: JobsResponse = {
  counts_by_status: {
    queued: 1,
    running: 0,
    completed: 2,
    failed: 1,
    dead_letter: 1,
    cancelled: 0,
  },
  watch_inbox: {
    dir: '/data/watch_inbox',
    pending_files: 3,
    processed_total: 19,
    last_scan_at: '2026-12-29T18:30:00Z',
  },
  jobs: [
    {
      id: 'job-q1',
      job_type: 'url_ingest',
      source_channel: 'instagram_export',
      status: 'queued',
      priority: 5,
      source_url: 'https://www.instagram.com/reel/ABC/',
      domain: 'instagram.com',
      dedup_key: null,
      payload: {},
      item_id: null,
      attempts: 0,
      max_attempts: 5,
      run_after: '2026-12-29T19:00:00Z',
      locked_at: null,
      locked_by: null,
      error_code: null,
      last_error: null,
      created_at: '2026-12-29T18:55:00Z',
      updated_at: '2026-12-29T18:55:00Z',
      completed_at: null,
    },
    {
      id: 'job-dl1',
      job_type: 'url_ingest',
      source_channel: 'reddit_export',
      status: 'dead_letter',
      priority: 5,
      source_url: 'https://reddit.com/r/memes/dead',
      domain: 'reddit.com',
      dedup_key: null,
      payload: {},
      item_id: null,
      attempts: 5,
      max_attempts: 5,
      run_after: '2026-12-29T19:00:00Z',
      locked_at: null,
      locked_by: null,
      error_code: 'HTTP_429',
      last_error: 'Rate limited by upstream domain',
      created_at: '2026-12-29T18:40:00Z',
      updated_at: '2026-12-29T18:50:00Z',
      completed_at: null,
    },
  ],
};

describe('ImportQueueView & ShareTargetView', () => {
  beforeEach(() => {
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: true });
  });

  it('supports Quick Capture (URL & Shayari zero-tag), Watch Inbox scan, Export Backlog import, and Job Retry/Cancel', async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/jobs?')) {
        return new Response(JSON.stringify(sampleJobsResponse), { status: 200 });
      }
      if (url === '/api/v1/ingest/url') {
        return new Response(
          JSON.stringify({ job_id: 'j-url', status: 'queued', deduplicated: false, existing_item_id: null }),
          { status: 202 }
        );
      }
      if (url === '/api/v1/ingest/text') {
        return new Response(JSON.stringify({ item: { id: 'sh-1' }, job_id: 'j-sh', deduplicated: false }), {
          status: 201,
        });
      }
      if (url === '/api/v1/watch-inbox/scan') {
        return new Response(
          JSON.stringify({ scanned: 4, enqueued: 3, duplicates_skipped: 1, ignored: 0 }),
          { status: 200 }
        );
      }
      if (url === '/api/v1/imports/export') {
        return new Response(
          JSON.stringify({
            source_detected: 'instagram',
            parsed_total: 25,
            enqueued: 22,
            duplicates_skipped: 2,
            invalid_skipped: 1,
            job_ids_sample: ['j1'],
          }),
          { status: 202 }
        );
      }
      if (url.endsWith('/retry')) {
        return new Response(JSON.stringify({ job_id: 'job-dl1', status: 'queued' }), { status: 200 });
      }
      if (url.endsWith('/cancel')) {
        return new Response(JSON.stringify({ job_id: 'job-q1', status: 'cancelled' }), { status: 200 });
      }
      return new Response('{}', { status: 200 });
    });

    render(
      <ToastProvider>
        <OfflineProvider>
          <ImportQueueView />
        </OfflineProvider>
      </ToastProvider>
    );

    // Wait for jobs & watch_inbox status to load
    await waitFor(() => {
      expect(screen.getByText('/data/watch_inbox')).toBeInTheDocument();
      expect(screen.getByTestId('job-row-job-dl1')).toBeInTheDocument();
    });

    // 1. Quick Capture URL (zero mandatory tags)
    await user.type(screen.getByLabelText('Media URL'), 'https://www.instagram.com/reel/NEW123/');
    await user.click(screen.getByRole('button', { name: /Queue URL/i }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/ingest/url',
        expect.objectContaining({ method: 'POST' })
      );
    });

    // 2. Quick Capture Shayari
    await user.click(screen.getByRole('tab', { name: /Shayari/i }));
    await user.type(screen.getByLabelText('Shayari text'), 'Dil ki khamoshi');
    await user.click(screen.getByRole('button', { name: /Save Shayari/i }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/ingest/text',
        expect.objectContaining({ method: 'POST' })
      );
    });

    // 3. Watch Inbox manual scan
    await user.click(screen.getByRole('button', { name: /Scan Now/i }));
    await waitFor(() => {
      expect(screen.getByText(/Scanned: 4 · Enqueued: 3/i)).toBeInTheDocument();
    });

    // 4. Official Export Backlog upload (Instagram JSON)
    await user.selectOptions(screen.getByLabelText(/Source:/i), 'instagram');
    const exportInput = screen.getByLabelText('Export backlog file');
    await user.upload(
      exportInput,
      new File(['{"saved_saved_media":[]}'], 'saved_posts.json', { type: 'application/json' })
    );
    await user.click(screen.getByRole('button', { name: /Import Backlog/i }));
    await waitFor(() => {
      expect(screen.getByTestId('export-import-summary')).toHaveTextContent(
        'Parsed: 25 | Enqueued: 22 | Duplicates Skipped: 2 | Invalid: 1'
      );
    });

    // 5. Retry dead_letter job & Cancel queued job
    await user.click(screen.getByRole('button', { name: /Retry/i }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/jobs/job-dl1/retry',
        expect.objectContaining({ method: 'POST' })
      );
    });

    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/jobs/job-q1/cancel',
        expect.objectContaining({ method: 'POST' })
      );
    });
  });

  it('renders ShareTargetView for queued, offline_queued, error, and GET query fallback', async () => {
    const { unmount: unmountQueued } = render(
      <ShareTargetView
        searchParams={new URLSearchParams('status=queued&channel=url')}
        onOpenVault={vi.fn()}
        onOpenQueue={vi.fn()}
      />
    );
    expect(screen.getByText('Queued in Mehfil')).toBeInTheDocument();
    unmountQueued();

    const { unmount } = render(
      <ShareTargetView
        searchParams={new URLSearchParams('status=offline_queued')}
        onOpenVault={vi.fn()}
        onOpenQueue={vi.fn()}
      />
    );
    expect(screen.getByText('Saved offline')).toBeInTheDocument();
    unmount();

    const { unmount: unmountErr } = render(
      <ShareTargetView
        searchParams={new URLSearchParams('status=error&reason=empty_payload')}
        onOpenVault={vi.fn()}
        onOpenQueue={vi.fn()}
      />
    );
    expect(screen.getByText('Could not capture share')).toBeInTheDocument();
    unmountErr();

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: 'queued',
          job_ids: ['j-get-1'],
          item_id: null,
          deduplicated: false,
          detected_channel: 'url',
        }),
        { status: 202 }
      )
    );

    render(
      <ShareTargetView
        searchParams={new URLSearchParams('text=Check+https://reddit.com/r/memes/xyz')}
        onOpenVault={vi.fn()}
        onOpenQueue={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/ingest/share',
        expect.objectContaining({ method: 'POST' })
      );
      expect(screen.getByText('Queued in Mehfil')).toBeInTheDocument();
    });
  });

  it('hides Cancel button for running jobs and shows it for failed jobs', async () => {
    const response: JobsResponse = {
      ...sampleJobsResponse,
      jobs: [
        { ...sampleJobsResponse.jobs[0], id: 'job-run-1', status: 'running' },
        { ...sampleJobsResponse.jobs[0], id: 'job-fail-1', status: 'failed' },
      ],
    };

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/trending?')) {
        return new Response(
          JSON.stringify({ drops: [], pending_count: 0, last_refreshed_at: null }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify(response), { status: 200 });
    });

    render(
      <ToastProvider>
        <OfflineProvider>
          <ImportQueueView />
        </OfflineProvider>
      </ToastProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('job-row-job-run-1')).toBeInTheDocument();
      expect(screen.getByTestId('job-row-job-fail-1')).toBeInTheDocument();
    });

    expect(screen.getByTestId('job-row-job-run-1')).not.toHaveTextContent('Cancel');
    expect(screen.getByTestId('job-row-job-fail-1')).toHaveTextContent('Cancel');
  });

  it('renders Weekly Trending Drop and supports Refresh, Keep, and Skip actions', async () => {
    const user = userEvent.setup();
    const drops = [
      {
        id: 'drop-1',
        source: 'reddit',
        source_label: 'r/indiamemes',
        external_id: 'ext-1',
        canonical_url: 'https://www.reddit.com/r/indiamemes/comments/1/test',
        title: 'Chai Meeting Meme',
        media_category: 'meme',
        preview_url: null,
        media_url: null,
        score: 1200,
        status: 'pending',
        ingest_job_id: null,
        fetched_at: '2026-12-30T00:00:00Z',
        reviewed_at: null,
      },
      {
        id: 'drop-2',
        source: 'giphy',
        source_label: 'Giphy Trending',
        external_id: 'ext-2',
        canonical_url: 'https://giphy.com/gifs/mehfil-2',
        title: 'Dramatic Zoom GIF',
        media_category: 'gif',
        preview_url: null,
        media_url: null,
        score: 900,
        status: 'pending',
        ingest_job_id: null,
        fetched_at: '2026-12-30T00:00:00Z',
        reviewed_at: null,
      },
    ];
    const onTrendingCountChange = vi.fn();
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/jobs?')) {
        return new Response(JSON.stringify(sampleJobsResponse), { status: 200 });
      }
      if (url.startsWith('/api/v1/trending?')) {
        return new Response(
          JSON.stringify({
            drops,
            pending_count: drops.length,
            last_refreshed_at: '2026-12-30T00:00:00Z',
          }),
          { status: 200 }
        );
      }
      if (url === '/api/v1/trending/refresh') {
        return new Response(
          JSON.stringify({ fetched: 2, added: 1, skipped: 1, pending_count: 2 }),
          { status: 200 }
        );
      }
      if (url === '/api/v1/trending/drop-1/keep') {
        return new Response(
          JSON.stringify({ drop_id: 'drop-1', status: 'kept', job_id: 'j-keep-1' }),
          { status: 200 }
        );
      }
      if (url === '/api/v1/trending/drop-2/dismiss') {
        return new Response(
          JSON.stringify({ drop_id: 'drop-2', status: 'dismissed' }),
          { status: 200 }
        );
      }
      return new Response('{}', { status: 200 });
    });

    render(
      <ToastProvider>
        <OfflineProvider>
          <ImportQueueView onTrendingCountChange={onTrendingCountChange} />
        </OfflineProvider>
      </ToastProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('trending-drop-drop-1')).toBeInTheDocument();
      expect(screen.getByTestId('trending-drop-drop-2')).toBeInTheDocument();
    });
    expect(onTrendingCountChange).toHaveBeenCalledWith(2);

    // Refresh Drop
    await user.click(screen.getByRole('button', { name: /Refresh Drop/i }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/trending/refresh',
        expect.objectContaining({ method: 'POST' })
      );
    });

    // Keep drop-1
    await user.click(screen.getByRole('button', { name: 'Keep Chai Meeting Meme' }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/trending/drop-1/keep',
        expect.objectContaining({ method: 'POST' })
      );
      expect(screen.queryByTestId('trending-drop-drop-1')).not.toBeInTheDocument();
    });

    // Skip drop-2
    await user.click(screen.getByRole('button', { name: 'Skip Dramatic Zoom GIF' }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/trending/drop-2/dismiss',
        expect.objectContaining({ method: 'POST' })
      );
      expect(screen.queryByTestId('trending-drop-drop-2')).not.toBeInTheDocument();
    });
  });
});
