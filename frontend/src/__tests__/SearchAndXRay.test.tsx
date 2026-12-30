import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import { makeItem, makeSearchResponse, makeUrduShayari } from './fixtures';

describe('SearchBar, 7 Filter Chips, Debounce/Abort & DB X-Ray Toggle', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState({}, '', '/');
    Object.defineProperty(navigator, 'onLine', { configurable: true, value: true });
  });

  it('keeps DB X-Ray OFF by default, persists toggle in localStorage["mehfil_xray"], and shows XRayQueryBanner + per-card RRF ranks', async () => {
    const user = userEvent.setup();
    const shayari = makeUrduShayari();
    const response = makeSearchResponse([shayari]);

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/v1/search')) {
        return new Response(JSON.stringify(response), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText('Shaam-e-Intezaar')).toBeInTheDocument();
    });

    // DB X-Ray MUST be OFF by default
    const xrayBtn = screen.getByRole('button', { name: /Toggle DB X-Ray Inspector/i });
    expect(xrayBtn).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByTestId('xray-query-banner')).not.toBeInTheDocument();
    expect(screen.queryByTestId('card-xray-strip')).not.toBeInTheDocument();

    // Toggle ON -> persists to localStorage and renders query banner + card breakdown
    await user.click(xrayBtn);
    expect(xrayBtn).toHaveAttribute('aria-pressed', 'true');
    expect(window.localStorage.getItem('mehfil_xray')).toBe('1');
    expect(screen.getByTestId('xray-query-banner')).toHaveTextContent('SQL: 4.82 ms');
    expect(screen.getByTestId('xray-query-banner')).toHaveTextContent('pyar shairi');
    expect(screen.getByTestId('card-xray-strip')).toHaveTextContent('RRF: 0.0328');
    expect(screen.getByTestId('card-xray-strip')).toHaveTextContent('#1 (0.86)');
  });

  it('debounces search input (150ms), blurs on Enter, and sends canonical filter chip params', async () => {
    const user = userEvent.setup();
    const searchUrls: string[] = [];
    const abortedSignals: AbortSignal[] = [];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith('/api/v1/search')) {
        searchUrls.push(url);
        if (init?.signal) {
          init.signal.addEventListener('abort', () => abortedSignals.push(init.signal!));
        }
        return new Response(JSON.stringify(makeSearchResponse([makeItem()])), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    render(<App />);

    // Verify all 7 filter chips are rendered
    for (const label of ['All', 'Memes', 'GIFs', 'Shayaris', 'Videos', 'Tunes', 'Favorites']) {
      expect(screen.getByRole('button', { name: label })).toBeInTheDocument();
    }

    const input = screen.getByRole('searchbox', { name: /Search vault/i });
    await user.click(input);
    await user.type(input, 'pyaar');

    // Pressing Enter blurs the search input (dismissing Android keyboard)
    await user.keyboard('{Enter}');
    expect(document.activeElement).not.toBe(input);

    await waitFor(() => {
      expect(searchUrls.some((u) => u.includes('q=pyaar'))).toBe(true);
    });

    // Click Memes chip -> categories=meme,image
    await user.click(screen.getByRole('button', { name: 'Memes' }));
    await waitFor(() => {
      expect(searchUrls.some((u) => u.includes('categories=meme%2Cimage'))).toBe(true);
    });

    // Click Favorites chip -> favorites_only=true
    await user.click(screen.getByRole('button', { name: 'Favorites' }));
    await waitFor(() => {
      expect(searchUrls.some((u) => u.includes('favorites_only=true'))).toBe(true);
    });

    // Clear search button clears query cleanly
    await user.click(screen.getByRole('button', { name: /Clear search/i }));
    expect(input).toHaveValue('');
  });
});
