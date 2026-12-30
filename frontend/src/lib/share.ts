import type { ItemCard } from '../types/api';
import { recordItemShared, resolveMediaUrl } from './api';
import { getPocketMediaBlob } from './pocketDeckDb';

// Guard near Chromium Android's 50 MB Web Share API files cap
export const MAX_WEB_SHARE_FILE_BYTES = 48 * 1024 * 1024;

export interface ShareOutcome {
  status: 'shared' | 'copied' | 'downloaded' | 'cancelled' | 'error';
  message?: string;
}

export function composeShayariText(item: Pick<ItemCard, 'original_script' | 'romanized_hinglish' | 'title'>): string {
  const original = item.original_script?.trim();
  const hinglish = item.romanized_hinglish?.trim();
  if (original && hinglish && original !== hinglish) {
    return `${original}\n\n${hinglish}`;
  }
  return original || hinglish || item.title;
}

function extensionFromMime(mimeType: string): string {
  const normalized = mimeType.toLowerCase().split(';')[0].trim();
  const map: Record<string, string> = {
    'image/jpeg': 'jpg',
    'image/png': 'png',
    'image/webp': 'webp',
    'image/gif': 'gif',
    'video/mp4': 'mp4',
    'video/webm': 'webm',
    'video/quicktime': 'mov',
    'audio/mpeg': 'mp3',
    'audio/mp4': 'm4a',
    'audio/ogg': 'ogg',
    'audio/wav': 'wav',
    'audio/opus': 'opus',
    'text/plain': 'txt',
  };
  return map[normalized] ?? 'bin';
}

export function sanitizeFilename(title: string, mimeType: string): string {
  const ext = extensionFromMime(mimeType);
  const slug = (title || 'mehfil-media')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48);
  return `${slug || 'mehfil-media'}.${ext}`;
}

function legacyCopyToClipboard(text: string): boolean {
  const previousFocus =
    document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const field = document.createElement('textarea');
  field.value = text;
  field.setAttribute('readonly', '');
  field.style.cssText = 'position:fixed;inset-block-start:0;opacity:0;pointer-events:none';
  document.body.append(field);
  field.select();
  try {
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    field.remove();
    previousFocus?.focus({ preventScroll: true });
  }
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to legacyCopyToClipboard on non-HTTPS LAN dev or permission denial
  }
  return legacyCopyToClipboard(text);
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.style.display = 'none';
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 1000);
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === 'AbortError') ||
    (err instanceof Error && err.name === 'AbortError')
  );
}

export async function shareItem(
  item: ItemCard,
  deps?: {
    fetchFn?: typeof fetch;
    recordShared?: (itemId: string) => Promise<unknown>;
  }
): Promise<ShareOutcome> {
  const fetchFn = deps?.fetchFn ?? globalThis.fetch.bind(globalThis);
  const recordShared = deps?.recordShared ?? recordItemShared;
  const mediaUrl = resolveMediaUrl(item);

  // 1. Text-only Shayari path
  if (item.media_category === 'shayari' && !mediaUrl) {
    const shareText = composeShayariText(item);
    if (typeof navigator.share === 'function') {
      try {
        await navigator.share({
          title: item.title,
          text: shareText,
        });
        void recordShared(item.id);
        return { status: 'shared', message: 'Shared shayari' };
      } catch (err) {
        if (isAbortError(err)) {
          return { status: 'cancelled' };
        }
      }
    }

    const copied = await copyTextToClipboard(shareText);
    if (copied) {
      void recordShared(item.id);
      return {
        status: 'copied',
        message: 'Copied shayari (native share unavailable on this browser)',
      };
    }
    return { status: 'error', message: 'Could not copy or share shayari' };
  }

  // 2. Media file path (Meme, GIF, Video, Audio, Image)
  let blob: Blob | null = null;
  let mimeType = item.mime_type || 'application/octet-stream';
  let filename = sanitizeFilename(item.title, mimeType);

  // Step A (0ms Fast Path): Pocket Deck IndexedDB blob cache
  try {
    const cached = await getPocketMediaBlob(item.id);
    if (cached?.blob) {
      blob = cached.blob;
      mimeType = cached.mime_type || cached.blob.type || mimeType;
      filename = cached.filename || sanitizeFilename(item.title, mimeType);
    }
  } catch {
    // Proceed to network fetch if IDB is unavailable
  }

  // Step B (Network Path)
  if (!blob) {
    if (!mediaUrl) {
      const fallbackText = composeShayariText(item);
      const copied = await copyTextToClipboard(fallbackText);
      return copied
        ? { status: 'copied', message: 'Copied item text' }
        : { status: 'error', message: 'No media available to share' };
    }

    try {
      const res = await fetchFn(mediaUrl);
      if (!res.ok) {
        return { status: 'error', message: `Could not load media (${res.status})` };
      }
      blob = await res.blob();
      mimeType = blob.type || item.mime_type || mimeType;
      filename = sanitizeFilename(item.title, mimeType);
    } catch {
      return {
        status: 'error',
        message: 'Media unavailable offline — pin to Pocket Deck to share without internet',
      };
    }
  }

  // Step C: Build File object
  const file = new File([blob], filename, { type: mimeType });

  // Step D: Guard against Chromium Android 50 MB Web Share API cap
  if (Math.max(file.size, blob.size) > MAX_WEB_SHARE_FILE_BYTES) {
    triggerBlobDownload(blob, filename);
    void recordShared(item.id);
    return {
      status: 'downloaded',
      message: 'File exceeds 48 MB Android Share limit — downloaded instead',
    };
  }

  // Step E: Feature detect navigator.share + navigator.canShare({ files })
  // CRITICAL: Do NOT pass `url` alongside `files` (Android WhatsApp/IG DM can drop the file)
  if (typeof navigator.share === 'function' && navigator.canShare?.({ files: [file] })) {
    try {
      await navigator.share({
        files: [file],
        title: item.title,
      });
      void recordShared(item.id);
      return { status: 'shared', message: 'Shared media' };
    } catch (err) {
      if (isAbortError(err)) {
        return { status: 'cancelled' };
      }
      // Fall through to clean desktop download fallback
    }
  }

  // Step F: Graceful desktop / non-HTTPS fallback
  triggerBlobDownload(blob, filename);
  void recordShared(item.id);
  return {
    status: 'downloaded',
    message: 'Downloaded file — native Android share requires HTTPS on mobile',
  };
}
