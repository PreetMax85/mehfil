import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import { ImportQueueView } from '../components/ImportQueueView';
import { ToastProvider } from '../components/ToastRegion';
import { OfflineProvider } from '../context/OfflineContext';
import { MOOD_SPACES_STORAGE_KEY } from '../lib/moodSpaces';
import { makeItem, makeSearchResponse } from './fixtures';

describe('Vault v1.1 Zero-Bloat Power Features', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState({}, '', '/');
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: true });
    vi.restoreAllMocks();
  });

  it('supports Top Shared and Surprise shuffle sort modes against /api/v1/search', async () => {
    const user = userEvent.setup();
    const searchUrls: string[] = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/search')) {
        searchUrls.push(url);
        return new Response(JSON.stringify(makeSearchResponse([makeItem({ share_count: 7 })])), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    render(<App />);

    await waitFor(() => {
      expect(searchUrls.length).toBeGreaterThanOrEqual(1);
    });

    // Inline share count badge shown on MediaCard when share_count > 0
    expect(screen.getByText('Share · 7')).toBeInTheDocument();

    // Top Shared toggle sends sort=most_shared
    await user.click(screen.getByRole('button', { name: 'Top Shared' }));
    await waitFor(() => {
      expect(searchUrls.some((u) => u.includes('sort=most_shared'))).toBe(true);
    });

    // Surprise button sends sort=random and re-rolls on repeat tap
    const randomBefore = searchUrls.filter((u) => u.includes('sort=random')).length;
    const surpriseBtn = screen.getByRole('button', { name: 'Surprise' });
    await user.click(surpriseBtn);
    await waitFor(() => {
      expect(searchUrls.filter((u) => u.includes('sort=random')).length).toBe(randomBefore + 1);
    });

    await user.click(surpriseBtn);
    await waitFor(() => {
      expect(searchUrls.filter((u) => u.includes('sort=random')).length).toBe(randomBefore + 2);
    });
  });

  it('pins, restores, persists, and removes Smart Mood Spaces in localStorage', async () => {
    const user = userEvent.setup();
    const searchUrls: string[] = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/search')) {
        searchUrls.push(url);
        return new Response(JSON.stringify(makeSearchResponse([makeItem()])), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    render(<App />);

    // Default state has no Pin Space button or saved spaces strip
    expect(screen.queryByRole('button', { name: 'Pin Space' })).not.toBeInTheDocument();

    const searchInput = screen.getByRole('searchbox', { name: /Search vault/i });
    await user.type(searchInput, '2am rain');
    await user.click(screen.getByRole('button', { name: 'Shayaris' }));

    const pinBtn = await screen.findByRole('button', { name: 'Pin Space' });
    await user.click(pinBtn);

    const savedChip = await screen.findByRole('button', { name: '2am rain · Shayaris' });
    expect(savedChip).toBeInTheDocument();
    expect(window.localStorage.getItem(MOOD_SPACES_STORAGE_KEY)).toContain('2am rain');

    // Clear filters, then restore via the pinned Mood Space chip
    await user.click(screen.getByRole('button', { name: /Clear search/i }));
    await user.click(screen.getByRole('button', { name: 'All' }));
    expect(searchInput).toHaveValue('');

    await user.click(savedChip);
    expect(searchInput).toHaveValue('2am rain');
    await waitFor(() => {
      expect(
        searchUrls.some(
          (u) => u.includes('q=2am+rain') && u.includes('categories=shayari')
        )
      ).toBe(true);
    });

    // Remove mood space
    await user.click(screen.getByRole('button', { name: 'Remove mood space 2am rain · Shayaris' }));
    expect(screen.queryByRole('button', { name: '2am rain · Shayaris' })).not.toBeInTheDocument();
  });

  it('focuses the vault search input when tapping the already-active Vault bottom tab', async () => {
    const user = userEvent.setup();

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/search')) {
        return new Response(JSON.stringify(makeSearchResponse([makeItem()])), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    render(<App />);

    const searchInput = screen.getByRole('searchbox', { name: /Search vault/i });
    expect(document.activeElement).not.toBe(searchInput);

    const vaultTab = screen.getByRole('button', { name: 'Vault' });
    await user.click(vaultTab);

    await waitFor(() => {
      expect(document.activeElement).toBe(searchInput);
    });
  });

  it('supports one-tap Paste from clipboard extracting URLs and auto-switching to Shayari for text', async () => {
    const user = userEvent.setup();

    const readTextMock = vi
      .fn<() => Promise<string>>()
      .mockResolvedValueOnce('Check this out https://instagram.com/reel/XYZ/?utm=1')
      .mockResolvedValueOnce('ख़ामोश रातों में बस तेरी ही यादें होती हैं');

    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { readText: readTextMock },
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => {
      return new Response(
        JSON.stringify({
          counts_by_status: {
            queued: 0,
            running: 0,
            completed: 0,
            failed: 0,
            dead_letter: 0,
            cancelled: 0,
          },
          watch_inbox: { dir: './watch_inbox', pending_files: 0, processed_total: 0, last_scan_at: null },
          jobs: [],
        }),
        { status: 200 }
      );
    });

    render(
      <ToastProvider>
        <OfflineProvider>
          <ImportQueueView />
        </OfflineProvider>
      </ToastProvider>
    );

    const pasteBtn = screen.getByRole('button', { name: /Paste from clipboard/i });

    // First paste extracts the clean URL from dirty share text
    await user.click(pasteBtn);
    await waitFor(() => {
      expect(screen.getByRole('textbox', { name: 'Media URL' })).toHaveValue(
        'https://instagram.com/reel/XYZ/?utm=1'
      );
    });

    // Second paste with non-URL Devanagari couplet auto-switches to Shayari tab & fills textarea
    await user.click(pasteBtn);
    await waitFor(() => {
      expect(screen.getByRole('textbox', { name: 'Shayari text' })).toHaveValue(
        'ख़ामोश रातों में बस तेरी ही यादें होती हैं'
      );
    });
  });

  it('shows Relevant sort label during search, toggles off active Mood Space, and loads page 2 via Load more', async () => {
    const user = userEvent.setup();
    const first = makeItem({ id: 'pg-1', title: 'Page One Item' });
    const second = makeItem({ id: 'pg-2', title: 'Page Two Item' });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/search')) {
        if (url.includes('offset=1')) {
          return new Response(
            JSON.stringify({ ...makeSearchResponse([second]), total: 2 }),
            { status: 200, headers: { 'Content-Type': 'application/json' } }
          );
        }
        return new Response(
          JSON.stringify({ ...makeSearchResponse([first]), total: 2 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText('Page One Item')).toBeInTheDocument();
    });

    // Load more appends second page item
    const loadMoreBtn = screen.getByRole('button', { name: /Load more \(1 remaining\)/i });
    await user.click(loadMoreBtn);
    await waitFor(() => {
      expect(screen.getByText('Page Two Item')).toBeInTheDocument();
    });

    // Sort label switches from Recent to Relevant while searching
    expect(screen.getByRole('button', { name: 'Recent' })).toBeInTheDocument();
    const searchInput = screen.getByRole('searchbox', { name: /Search vault/i });
    await user.type(searchInput, 'chai');
    expect(screen.getByRole('button', { name: 'Relevant' })).toBeInTheDocument();

    // Pin and toggle off active Mood Space
    await user.click(await screen.findByRole('button', { name: 'Pin Space' }));
    const chip = await screen.findByRole('button', { name: 'chai' });
    await user.click(chip);
    expect(searchInput).toHaveValue('');
  });
});
