import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type { ItemCard } from '../types/api';
import { getPocketDeck, resolveMediaUrl } from '../lib/api';
import {
  clearPocketDeck,
  flushPendingShares,
  getAllPendingShares,
  getAllPocketItems,
  getPocketCacheBytes,
  getPocketMediaBlob,
  putPocketItem,
  putPocketMediaBlob,
  removePocketItem,
  type PocketDeckItem,
} from '../lib/pocketDeckDb';
import { sanitizeFilename } from '../lib/share';
import { useToast } from '../components/ToastRegion';

export interface StorageEstimateInfo {
  usageBytes: number | null;
  quotaBytes: number | null;
}

interface OfflineContextValue {
  isOnline: boolean;
  markOffline: () => void;
  markOnline: () => void;
  pocketItems: PocketDeckItem[];
  cachedItemIds: Set<string>;
  cachingItemIds: Set<string>;
  pendingShareCount: number;
  cacheBytes: number;
  storageEstimate: StorageEstimateInfo;
  isSyncing: boolean;
  blobVersion: number;
  pinItemToPocket: (item: ItemCard) => Promise<boolean>;
  unpinItemFromPocket: (itemId: string) => Promise<void>;
  syncAllFavoritesOffline: () => Promise<{ synced: number; failed: number }>;
  clearOfflineCache: () => Promise<void>;
  flushOfflineShares: () => Promise<number>;
  refreshPocketState: () => Promise<void>;
}

const OfflineContext = createContext<OfflineContextValue | null>(null);

export function OfflineProvider({ children }: { children: ReactNode }) {
  const { showToast } = useToast();
  const [isOnline, setIsOnline] = useState<boolean>(() =>
    typeof navigator !== 'undefined' ? navigator.onLine : true
  );
  const [pocketItems, setPocketItems] = useState<PocketDeckItem[]>([]);
  const [cachingItemIds, setCachingItemIds] = useState<Set<string>>(() => new Set());
  const [pendingShareCount, setPendingShareCount] = useState<number>(0);
  const [cacheBytes, setCacheBytes] = useState<number>(0);
  const [storageEstimate, setStorageEstimate] = useState<StorageEstimateInfo>({
    usageBytes: null,
    quotaBytes: null,
  });
  const [isSyncing, setIsSyncing] = useState(false);
  const [blobVersion, setBlobVersion] = useState(0);

  const flushingRef = useRef(false);

  const refreshPocketState = useCallback(async () => {
    try {
      const [items, bytes, pending] = await Promise.all([
        getAllPocketItems(),
        getPocketCacheBytes(),
        getAllPendingShares(),
      ]);
      setPocketItems(items);
      setCacheBytes(bytes);
      setPendingShareCount(pending.length);

      if (typeof navigator !== 'undefined' && navigator.storage?.estimate) {
        try {
          const est = await navigator.storage.estimate();
          setStorageEstimate({
            usageBytes: typeof est.usage === 'number' ? est.usage : null,
            quotaBytes: typeof est.quota === 'number' ? est.quota : null,
          });
        } catch {
          // Storage estimate unavailable
        }
      }
    } catch {
      // IndexedDB unavailable
    }
  }, []);

  const cacheMediaForItem = useCallback(async (item: ItemCard): Promise<boolean> => {
    const mediaUrl = resolveMediaUrl(item);
    const pinnedItem: ItemCard = {
      ...item,
      is_favorite: item.is_favorite || true,
      is_pinned_offline: true,
    };

    if (!mediaUrl || item.media_category === 'shayari') {
      await putPocketItem(pinnedItem, { blobCached: true });
      return true;
    }

    await putPocketItem(pinnedItem, { blobCached: false });

    const existingBlob = await getPocketMediaBlob(item.id);
    if (existingBlob && existingBlob.media_id === item.media_id) {
      await putPocketItem(pinnedItem, { blobCached: true });
      return true;
    }

    const res = await fetch(mediaUrl);
    if (!res.ok) {
      return false;
    }
    const blob = await res.blob();
    const mimeType = blob.type || item.mime_type || 'application/octet-stream';

    let thumbBlob: Blob | null = null;
    if (item.thumbnail_url && item.thumbnail_url !== mediaUrl) {
      try {
        const thumbRes = await fetch(item.thumbnail_url);
        if (thumbRes.ok) {
          thumbBlob = await thumbRes.blob();
        }
      } catch {
        // Optional thumbnail caching failure shouldn't block main blob
      }
    }

    await putPocketMediaBlob({
      item_id: item.id,
      media_id: item.media_id,
      blob,
      thumb_blob: thumbBlob,
      mime_type: mimeType,
      filename: sanitizeFilename(item.title, mimeType),
      file_size_bytes: blob.size || item.file_size_bytes || 0,
      cached_at: new Date().toISOString(),
    });
    return true;
  }, []);

  const pinItemToPocket = useCallback(
    async (item: ItemCard): Promise<boolean> => {
      setCachingItemIds((prev) => {
        const next = new Set(prev);
        next.add(item.id);
        return next;
      });
      try {
        const ok = await cacheMediaForItem(item);
        setBlobVersion((v) => v + 1);
        await refreshPocketState();
        return ok;
      } catch {
        await refreshPocketState();
        return false;
      } finally {
        setCachingItemIds((prev) => {
          const next = new Set(prev);
          next.delete(item.id);
          return next;
        });
      }
    },
    [cacheMediaForItem, refreshPocketState]
  );

  const unpinItemFromPocket = useCallback(
    async (itemId: string) => {
      await removePocketItem(itemId);
      setBlobVersion((v) => v + 1);
      await refreshPocketState();
    },
    [refreshPocketState]
  );

  const syncAllFavoritesOffline = useCallback(async () => {
    setIsSyncing(true);
    let synced = 0;
    let failed = 0;
    try {
      const deck = await getPocketDeck();
      for (const item of deck.items) {
        try {
          const ok = await cacheMediaForItem(item);
          if (ok) synced++;
          else failed++;
        } catch {
          failed++;
        }
      }
      setBlobVersion((v) => v + 1);
      await refreshPocketState();
      if (synced > 0) {
        showToast(`Pocket Deck synced (${synced} item${synced === 1 ? '' : 's'} ready offline)`);
      } else if (deck.items.length === 0) {
        showToast('No favorites to sync yet — star items to pin them offline', 'info');
      }
    } catch {
      showToast('Could not reach Mehfil API to sync favorites', 'error');
    } finally {
      setIsSyncing(false);
    }
    return { synced, failed };
  }, [cacheMediaForItem, refreshPocketState, showToast]);

  const clearOfflineCache = useCallback(async () => {
    await clearPocketDeck();
    setBlobVersion((v) => v + 1);
    await refreshPocketState();
    showToast('Cleared Pocket Deck cache (pending shares preserved)', 'info');
  }, [refreshPocketState, showToast]);

  const flushOfflineShares = useCallback(async (): Promise<number> => {
    if (flushingRef.current) return 0;
    flushingRef.current = true;
    try {
      const result = await flushPendingShares();
      await refreshPocketState();
      if (result.flushed > 0) {
        showToast(
          `Synced ${result.flushed} offline share${result.flushed === 1 ? '' : 's'} to Mehfil`
        );
      }
      if (result.dropped > 0) {
        showToast(
          `Skipped ${result.dropped} invalid offline share${result.dropped === 1 ? '' : 's'}`,
          'error'
        );
      }
      return result.flushed;
    } finally {
      flushingRef.current = false;
    }
  }, [refreshPocketState, showToast]);

  useEffect(() => {
    void refreshPocketState();
    if (typeof navigator !== 'undefined' && navigator.onLine) {
      void flushOfflineShares();
    }
  }, [refreshPocketState, flushOfflineShares]);

  useEffect(() => {
    const handleOnline = () => {
      setIsOnline(true);
      void flushOfflineShares();
    };
    const handleOffline = () => {
      setIsOnline(false);
    };

    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, [flushOfflineShares]);

  const cachedItemIds = useMemo(() => {
    const set = new Set<string>();
    for (const item of pocketItems) {
      if (item.blob_cached || item.media_category === 'shayari') {
        set.add(item.id);
      }
    }
    return set;
  }, [pocketItems]);

  const markOffline = useCallback(() => setIsOnline(false), []);
  const markOnline = useCallback(() => setIsOnline(true), []);

  return (
    <OfflineContext.Provider
      value={{
        isOnline,
        markOffline,
        markOnline,
        pocketItems,
        cachedItemIds,
        cachingItemIds,
        pendingShareCount,
        cacheBytes,
        storageEstimate,
        isSyncing,
        blobVersion,
        pinItemToPocket,
        unpinItemFromPocket,
        syncAllFavoritesOffline,
        clearOfflineCache,
        flushOfflineShares,
        refreshPocketState,
      }}
    >
      {children}
    </OfflineContext.Provider>
  );
}

export function useOffline(): OfflineContextValue {
  const ctx = useContext(OfflineContext);
  if (!ctx) {
    throw new Error('useOffline must be used within an OfflineProvider');
  }
  return ctx;
}
