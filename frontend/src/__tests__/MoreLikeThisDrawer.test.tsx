import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { MoreLikeThisDrawer } from '../components/MoreLikeThisDrawer';
import { ToastProvider } from '../components/ToastRegion';
import { MediaPlaybackProvider } from '../context/MediaPlaybackContext';
import { makeItem } from './fixtures';

describe('MoreLikeThisDrawer (<dialog> Vault pgvector + Discover Giphy)', () => {
  it('opens native <dialog> via showModal(), loads /api/v1/items/{id}/similar, and supports Giphy Discover Save to Mehfil', async () => {
    const user = userEvent.setup();
    const showModalSpy = vi.spyOn(HTMLDialogElement.prototype, 'showModal');
    const source = makeItem({ id: 'src-1', title: 'Awkward Monkey Puppet' });
    const match = makeItem({ id: 'sim-1', title: 'Side Eye Reaction' });

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/v1/items/src-1/similar?limit=8') {
        return new Response(
          JSON.stringify({
            source_item_id: 'src-1',
            sql_latency_ms: 2.3,
            items: [{ item: match, similarity: 0.91 }],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url === '/api/v1/items/src-1/discover?limit=8') {
        return new Response(
          JSON.stringify({
            source: 'giphy',
            giphy_enabled: true,
            query_used: 'awkward monkey reaction',
            fallback_reason: null,
            external_items: [
              {
                giphy_id: 'gph-77',
                title: 'Nervous Look GIF',
                preview_url: 'https://media.giphy.com/media/gph-77/200.gif',
                mp4_url: 'https://media.giphy.com/media/gph-77/giphy.mp4',
                gif_url: 'https://media.giphy.com/media/gph-77/giphy.gif',
                source_url: 'https://giphy.com/gifs/gph-77',
              },
            ],
            internal_items: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url === '/api/v1/ingest/url') {
        return new Response(
          JSON.stringify({
            job_id: 'job-giphy-1',
            status: 'queued',
            deduplicated: false,
            existing_item_id: null,
          }),
          { status: 202, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response('{}', { status: 200 });
    });

    render(
      <ToastProvider>
        <MediaPlaybackProvider>
          <MoreLikeThisDrawer
            sourceItem={source}
            onClose={vi.fn()}
            cachedItemIds={new Set()}
            cachingItemIds={new Set()}
            blobVersion={0}
            onToggleFavorite={vi.fn()}
            onSelectSource={vi.fn()}
          />
        </MediaPlaybackProvider>
      </ToastProvider>
    );

    expect(showModalSpy).toHaveBeenCalled();
    expect(screen.getByTestId('more-like-this-dialog')).toHaveAttribute('closedby', 'any');

    await waitFor(() => {
      expect(screen.getByText('Side Eye Reaction')).toBeInTheDocument();
      expect(screen.getByText('91% match')).toBeInTheDocument();
    });

    // Switch to Discover (Giphy) tab
    await user.click(screen.getByRole('tab', { name: /Discover \(Giphy\)/i }));

    await waitFor(() => {
      expect(screen.getByText('Nervous Look GIF')).toBeInTheDocument();
    });

    // 1-tap Save to Mehfil queues via POST /api/v1/ingest/url
    await user.click(screen.getByRole('button', { name: /Save to Mehfil/i }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/ingest/url',
        expect.objectContaining({ method: 'POST' })
      );
      expect(screen.getByRole('button', { name: /Saved to Mehfil/i })).toBeInTheDocument();
    });
  });

  it('shows clean fallback note and internal pgvector matches when giphy_enabled is false', async () => {
    const user = userEvent.setup();
    const source = makeItem({ id: 'src-2', title: 'Rain Couplet' });
    const fallbackMatch = makeItem({ id: 'int-1', title: 'Monsoon Chai Mood' });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/similar')) {
        return new Response(
          JSON.stringify({ source_item_id: 'src-2', sql_latency_ms: 1.5, items: [] }),
          { status: 200 }
        );
      }
      if (url.includes('/discover')) {
        return new Response(
          JSON.stringify({
            source: 'internal_pgvector',
            giphy_enabled: false,
            query_used: 'rain couplet',
            fallback_reason: 'Giphy API key not configured — showing vault pgvector matches',
            external_items: [],
            internal_items: [{ item: fallbackMatch, similarity: 0.84 }],
          }),
          { status: 200 }
        );
      }
      return new Response('{}', { status: 200 });
    });

    render(
      <ToastProvider>
        <MediaPlaybackProvider>
          <MoreLikeThisDrawer
            sourceItem={source}
            onClose={vi.fn()}
            cachedItemIds={new Set()}
            cachingItemIds={new Set()}
            blobVersion={0}
            onToggleFavorite={vi.fn()}
            onSelectSource={vi.fn()}
          />
        </MediaPlaybackProvider>
      </ToastProvider>
    );

    await user.click(screen.getByRole('tab', { name: /Discover \(Giphy\)/i }));

    await waitFor(() => {
      expect(screen.getByTestId('giphy-fallback-note')).toHaveTextContent(
        'Giphy API key not configured'
      );
      expect(screen.getByText('Monsoon Chai Mood')).toBeInTheDocument();
      expect(screen.getByText('84% match')).toBeInTheDocument();
    });
  });

  it('shows offline notice without fetching when isOnline is false', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const source = makeItem({ id: 'src-off', title: 'Offline Source' });

    render(
      <ToastProvider>
        <MediaPlaybackProvider>
          <MoreLikeThisDrawer
            sourceItem={source}
            onClose={vi.fn()}
            cachedItemIds={new Set()}
            cachingItemIds={new Set()}
            blobVersion={0}
            isOnline={false}
            onToggleFavorite={vi.fn()}
            onSelectSource={vi.fn()}
          />
        </MediaPlaybackProvider>
      </ToastProvider>
    );

    expect(screen.getByTestId('similar-offline-notice')).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('shows empty state when Giphy is enabled but returns zero external and internal matches', async () => {
    const user = userEvent.setup();
    const source = makeItem({ id: 'src-empty', title: 'Unique Meme' });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/similar')) {
        return new Response(
          JSON.stringify({ source_item_id: 'src-empty', sql_latency_ms: 1.0, items: [] }),
          { status: 200 }
        );
      }
      if (url.includes('/discover')) {
        return new Response(
          JSON.stringify({
            source: 'giphy',
            giphy_enabled: true,
            query_used: 'unique meme',
            fallback_reason: null,
            external_items: [],
            internal_items: [],
          }),
          { status: 200 }
        );
      }
      return new Response('{}', { status: 200 });
    });

    render(
      <ToastProvider>
        <MediaPlaybackProvider>
          <MoreLikeThisDrawer
            sourceItem={source}
            onClose={vi.fn()}
            cachedItemIds={new Set()}
            cachingItemIds={new Set()}
            blobVersion={0}
            onToggleFavorite={vi.fn()}
            onSelectSource={vi.fn()}
          />
        </MediaPlaybackProvider>
      </ToastProvider>
    );

    await user.click(screen.getByRole('tab', { name: /Discover \(Giphy\)/i }));
    await waitFor(() => {
      expect(screen.getByText('No discovery matches found for this item yet.')).toBeInTheDocument();
    });
  });
});
