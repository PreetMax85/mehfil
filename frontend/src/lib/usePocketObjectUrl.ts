import { useEffect, useState } from 'react';
import { getPocketMediaBlob } from './pocketDeckDb';

/**
 * Resolves a media or thumbnail URL preferring the IndexedDB Pocket Deck Blob via
 * `URL.createObjectURL(blob)` with strict revocation cleanup on unmount or dependency change.
 * Never revokes non-`blob:` HTTP URLs.
 */
export function usePocketObjectUrl(
  itemId: string | null | undefined,
  fallbackUrl: string | null | undefined,
  variant: 'media' | 'thumb' = 'media',
  blobVersion = 0
): string | null {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!itemId) {
      setObjectUrl(null);
      return;
    }

    let cancelled = false;
    let createdUrl: string | null = null;

    void getPocketMediaBlob(itemId)
      .then((record) => {
        if (cancelled || !record) {
          if (!cancelled) setObjectUrl(null);
          return;
        }
        const targetBlob =
          variant === 'thumb'
            ? record.thumb_blob ?? (record.mime_type?.startsWith('image/') ? record.blob : null)
            : record.blob;
        if (!targetBlob) {
          setObjectUrl(null);
          return;
        }
        createdUrl = URL.createObjectURL(targetBlob);
        setObjectUrl(createdUrl);
      })
      .catch(() => {
        if (!cancelled) setObjectUrl(null);
      });

    return () => {
      cancelled = true;
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
        createdUrl = null;
      }
    };
  }, [itemId, variant, blobVersion]);

  return objectUrl ?? fallbackUrl ?? null;
}
