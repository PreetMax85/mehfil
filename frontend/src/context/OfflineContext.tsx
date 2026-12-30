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
import { getPocketDeck, listItems, resolveMediaUrl } from '../lib/api';
import {
  clearPocketDeck,
  flushPendingShares,
  getAllPendingShares,
  getAllPocketItems,
  getAllVaultCacheItems,
  getPocketCacheBytes,
  getPocketMediaBlob,
  LIGHTWEIGHT_OFFLINE_MAX_BYTES,
  OFFLINE_VAULT_BUDGET_BYTES,
  putPocketItem,
  putPocketMediaBlob,
  removePocketItem,
  replaceVaultCacheItems,
  type PocketDeckItem,
  type VaultCacheItem,
} from '../lib/pocketDeckDb';
import { sanitizeFilename } from '../lib/share';
import { useToast } from '../components/ToastRegion';

const LAST_VAULT_SYNC_KEY = 'mehfil_last_vault_sync_at';
const MAX_VAULT_OFFLINE_ITEMS = 500;

function readLastVaultSyncAt(): string | null {
  try {
    return window.localStorage.getItem(LAST_VAULT_SYNC_KEY);
  } catch {
    return null;
  }
}

export interface StorageEstimateInfo {
  usageBytes: number | null;
  quotaBytes: number | null;
}

interface OfflineContextValue {
  isOnline: boolean;
  markOffline: () => void;
  markOnline: () => void;
  pocketItems: PocketDeckItem[];
  vaultCacheItems: VaultCacheItem[];
  vaultCacheCount: number;
  vaultReadyShareCount: number;
  cachedItemIds: Set<string>;
  cachingItemIds: Set<string>;
  pendingShareCount: number;
  cacheBytes: number;
  storageEstimate: StorageEstimateInfo;
  isSyncing: boolean;
  isSyncingVault: boolean;
  lastVaultSyncAt: string | null;
  blobVersion: number;
  pinItemToPocket: (item: ItemCard) => Promise<boolean>;
  unpinItemFromPocket: (itemId: string) => Promise<void>;
  syncAllFavoritesOffline: () => Promise<{ synced: number; failed: number }>;
  syncVaultForOffline: () => Promise<{ indexed: number; mediaCached: number }>;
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
  const [vaultCacheItems, setVaultCacheItems] = useState<VaultCacheItem[]>([]);
  const [cachingItemIds, setCachingItemIds] = useState<Set<string>>(() => new Set());
  const [pendingShareCount, setPendingShareCount] = useState<number>(0);
  const [cacheBytes, setCacheBytes] = useState<number>(0);
  const [storageEstimate, setStorageEstimate] = useState<StorageEstimateInfo>({
    usageBytes: null,
    quotaBytes: null,
  });
  const [isSyncing, setIsSyncing] = useState(false);
  const [isSyncingVault, setIsSyncingVault] = useState(false);
  const [lastVaultSyncAt, setLastVaultSyncAt] = useState<string | null>(readLastVaultSyncAt);
  const [blobVersion, setBlobVersion] = useState(0);

  const flushingRef = useRef(false);

  const refreshPocketState = useCallback(async () => {
    try {
      const [items, syncedItems, bytes, pending] = await Promise.all([
        getAllPocketItems(),
        getAllVaultCacheItems(),
        getPocketCacheBytes(),
        getAllPendingShares(),
      ]);
      setPocketItems(items);
      setVaultCacheItems(syncedItems);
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
        showToast(
          failed > 0
            ? `Synced ${synced} item${synced === 1 ? '' : 's'} (${failed} failed to cache)`
            : `Pocket Deck synced (${synced} item${synced === 1 ? '' : 's'} ready offline)`,
          failed > 0 ? 'info' : 'success'
        );
      } else if (failed > 0) {
        showToast(
          `Could not cache ${failed} favorite${failed === 1 ? '' : 's'} offline`,
          'error'
        );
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

  const syncVaultForOffline = useCallback(async () => {
    setIsSyncingVault(true);
    let indexed = 0;
    let mediaCached = 0;
    try {
      const collected: ItemCard[] = [];
      let offset = 0;
      const pageSize = 100;
      while (collected.length < MAX_VAULT_OFFLINE_ITEMS) {
        const page = await listItems({ limit: pageSize, offset });
        if (!page.items || page.items.length === 0) break;
        collected.push(...page.items);
        offset += page.items.length;
        if (collected.length >= page.total || page.items.length < pageSize) break;
      }

      const capped = collected.slice(0, MAX_VAULT_OFFLINE_ITEMS);
      const syncTimestamp = new Date().toISOString();
      await replaceVaultCacheItems(capped, syncTimestamp);
      indexed = capped.length;

      let runningBytes = await getPocketCacheBytes();
      for (const item of capped) {
        if (item.media_category === 'shayari') {
          mediaCached++;
          continue;
        }
        if (runningBytes >= OFFLINE_VAULT_BUDGET_BYTES) {
          continue;
        }

        const isLightweightImage =
          item.media_category === 'meme' ||
          item.media_category === 'image' ||
          item.media_category === 'gif';
        const mediaUrl = resolveMediaUrl(item);
        const existingBlob = await getPocketMediaBlob(item.id);

        if (isLightweightImage && mediaUrl) {
          const declaredSize = item.file_size_bytes || 0;
          if (declaredSize > LIGHTWEIGHT_OFFLINE_MAX_BYTES) {
            continue;
          }
          if (existingBlob?.blob && existingBlob.media_id === item.media_id) {
            mediaCached++;
            continue;
          }
          try {
            const res = await fetch(mediaUrl);
            if (!res.ok) continue;
            const blob = await res.blob();
            if (blob.size > LIGHTWEIGHT_OFFLINE_MAX_BYTES) continue;
            if (runningBytes + blob.size > OFFLINE_VAULT_BUDGET_BYTES) continue;
            const mimeType = blob.type || item.mime_type || 'application/octet-stream';
            await putPocketMediaBlob({
              item_id: item.id,
              media_id: item.media_id,
              blob,
              thumb_blob: null,
              mime_type: mimeType,
              filename: sanitizeFilename(item.title, mimeType),
              file_size_bytes: blob.size,
              cached_at: syncTimestamp,
            });
            runningBytes += blob.size;
            mediaCached++;
          } catch {
            // Skip individual image fetch failure without aborting full sync
          }
        } else if (item.media_category === 'video_clip' && item.thumbnail_url) {
          // Only cache lightweight video thumbnail (keep full video for starred Pocket Deck)
          if (existingBlob?.thumb_blob && existingBlob.media_id === item.media_id) {
            continue;
          }
          if (existingBlob?.blob && existingBlob.media_id === item.media_id) {
            continue;
          }
          try {
            const thumbRes = await fetch(item.thumbnail_url);
            if (!thumbRes.ok) continue;
            const thumbBlob = await thumbRes.blob();
            if (thumbBlob.size > LIGHTWEIGHT_OFFLINE_MAX_BYTES) continue;
            if (runningBytes + thumbBlob.size > OFFLINE_VAULT_BUDGET_BYTES) continue;
            await putPocketMediaBlob({
              item_id: item.id,
              media_id: item.media_id,
              blob: null,
              thumb_blob: thumbBlob,
              mime_type: item.mime_type || 'video/mp4',
              filename: sanitizeFilename(item.title, item.mime_type || 'video/mp4'),
              file_size_bytes: 0,
              cached_at: syncTimestamp,
            });
            runningBytes += thumbBlob.size;
          } catch {
            // Optional thumbnail caching failure
          }
        }
      }

      setLastVaultSyncAt(syncTimestamp);
      try {
        window.localStorage.setItem(LAST_VAULT_SYNC_KEY, syncTimestamp);
      } catch {
        // Ignore storage quota errors
      }
      setBlobVersion((v) => v + 1);
      await refreshPocketState();
      showToast(
        `Offline Vault synced (${indexed} searchable, ${mediaCached} ready to share)`,
        'success'
      );
    } catch {
      showToast('Could not reach Mehfil API to sync vault offline', 'error');
    } finally {
      setIsSyncingVault(false);
    }
    return { indexed, mediaCached };
  }, [refreshPocketState, showToast]);

  const clearOfflineCache = useCallback(async () => {
    await clearPocketDeck();
    setLastVaultSyncAt(null);
    try {
      window.localStorage.removeItem(LAST_VAULT_SYNC_KEY);
    } catch {
      // Ignore storage errors
    }
    setBlobVersion((v) => v + 1);
    await refreshPocketState();
    showToast('Cleared offline cache (pending shares preserved)', 'info');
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
    for (const item of vaultCacheItems) {
      if (item.blob_cached || item.media_category === 'shayari') {
        set.add(item.id);
      }
    }
    return set;
  }, [pocketItems, vaultCacheItems]);

  const vaultCacheCount = useMemo(() => {
    const ids = new Set<string>();
    for (const item of pocketItems) ids.add(item.id);
    for (const item of vaultCacheItems) ids.add(item.id);
    return ids.size;
  }, [pocketItems, vaultCacheItems]);

  const vaultReadyShareCount = cachedItemIds.size;

  const markOffline = useCallback(() => setIsOnline(false), []);
  const markOnline = useCallback(() => setIsOnline(true), []);

  return (
    <OfflineContext.Provider
      value={{
        isOnline,
        markOffline,
        markOnline,
        pocketItems,
        vaultCacheItems,
        vaultCacheCount,
        vaultReadyShareCount,
        cachedItemIds,
        cachingItemIds,
        pendingShareCount,
        cacheBytes,
        storageEstimate,
        isSyncing,
        isSyncingVault,
        lastVaultSyncAt,
        blobVersion,
        pinItemToPocket,
        unpinItemFromPocket,
        syncAllFavoritesOffline,
        syncVaultForOffline,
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
