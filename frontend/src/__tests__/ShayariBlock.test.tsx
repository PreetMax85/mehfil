import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ShayariBlock } from '../components/ShayariBlock';
import { ToastProvider } from '../components/ToastRegion';
import { makeHindiShayari, makeUrduShayari } from './fixtures';

describe('ShayariBlock (Devanagari, Urdu Nastaliq RTL & 1-tap Copy)', () => {
  it('renders Urdu Nastaliq with dir="rtl", lang="ur", font-urdu, and no italic or ellipsis truncation', () => {
    const urdu = makeUrduShayari();
    render(
      <ToastProvider>
        <ShayariBlock item={urdu} />
      </ToastProvider>
    );

    const el = screen.getByTestId('shayari-original-script');
    expect(el).toHaveAttribute('dir', 'rtl');
    expect(el).toHaveAttribute('lang', 'ur');
    expect(el.className).toContain('font-urdu');
    expect(el.className).toContain('shayari-urdu');
    expect(el.className).not.toContain('italic');
    expect(el.className).not.toContain('truncate');
    expect(screen.getByTestId('shayari-hinglish')).toBeInTheDocument();
  });

  it('renders Devanagari Hindi with dir="ltr" and lang="hi"', () => {
    const hindi = makeHindiShayari();
    render(
      <ToastProvider>
        <ShayariBlock item={hindi} />
      </ToastProvider>
    );

    const el = screen.getByTestId('shayari-original-script');
    expect(el).toHaveAttribute('dir', 'ltr');
    expect(el).toHaveAttribute('lang', 'hi');
    expect(el.className).toContain('font-devanagari');
  });

  it('switches cleanly between Both, Original, and Hinglish script display modes', async () => {
    const user = userEvent.setup();
    render(
      <ToastProvider>
        <ShayariBlock item={makeUrduShayari()} />
      </ToastProvider>
    );

    expect(screen.getByTestId('shayari-original-script')).toBeInTheDocument();
    expect(screen.getByTestId('shayari-hinglish')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Original' }));
    expect(screen.getByTestId('shayari-original-script')).toBeInTheDocument();
    expect(screen.queryByTestId('shayari-hinglish')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Hinglish' }));
    expect(screen.queryByTestId('shayari-original-script')).not.toBeInTheDocument();
    expect(screen.getByTestId('shayari-hinglish')).toBeInTheDocument();
  });

  it('copies shayari with 1 tap via navigator.clipboard.writeText and announces role="status" toast', async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });

    const urdu = makeUrduShayari();
    render(
      <ToastProvider>
        <ShayariBlock item={urdu} />
      </ToastProvider>
    );

    const copyBtn = screen.getByRole('button', { name: /Copy shayari/i });
    await user.click(copyBtn);

    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('محبت اور انتظار'));
    // Button must remain enabled on repeat clicks
    expect(copyBtn).not.toBeDisabled();
    expect(copyBtn).toHaveAttribute('data-copied', '');

    await waitFor(() => {
      const statuses = screen.getAllByRole('status');
      expect(statuses.some((node) => /Copied shayari!/i.test(node.textContent || ''))).toBe(true);
    });
  });

  it('falls back to document.execCommand("copy") when navigator.clipboard rejects', async () => {
    const user = userEvent.setup();
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockRejectedValue(new Error('Denied')) },
    });
    const execSpy = vi.fn().mockReturnValue(true);
    document.execCommand = execSpy;

    render(
      <ToastProvider>
        <ShayariBlock item={makeHindiShayari()} />
      </ToastProvider>
    );

    await user.click(screen.getByRole('button', { name: /Copy shayari/i }));
    expect(execSpy).toHaveBeenCalledWith('copy');
  });
});
