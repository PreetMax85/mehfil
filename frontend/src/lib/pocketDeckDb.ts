import { openDB, type DBSchema, type IDBPDatabase } from 'idb';
import type { FilterChipKey, ItemCard } from '../types/api';
import { normalizeHinglish, scoreOfflineMatch } from './hinglishLocal';

export const POCKET_DECK_DB_NAME = 'mehfil_pocket_v1';
export const POCKET_DECK_DB_VERSION = 2;

export const LIGHTWEIGHT_OFFLINE_MAX_BYTES = 2 * 1024 * 1024;
export const OFFLINE_VAULT_BUDGET_BYTES = 150 * 1024 * 1024;

export interface PocketDeckItem extends ItemCard {
  pinned_at: string;
  blob_cached: boolean;
  normalized_blob: string;
}

export interface VaultCacheItem extends ItemCard {
  synced_at: string;
  blob_cached: boolean;
  normalized_blob: string;
}

export interface PocketMediaBlobRecord {
  item_id: string;
  media_id: string | null;
  blob: Blob | null;
  thumb_blob: Blob | null;
  mime_type: string;
  filename: string;
  file_size_bytes: number;
  thumb_size_bytes?: number;
  cached_at: string;
}

export interface PendingShareFile {
  name: string;
  type: string;
  blob: Blob;
}

export interface PendingShareRecord {
  local_id?: number;
  title: string;
  text: string;
  url: string;
  files: PendingShareFile[];
  created_at: string;
}

interface MehfilPocketDBSchema extends DBSchema {
  items: {
    key: string;
    value: PocketDeckItem;
    indexes: {
      by_category: string;
      by_pinned_at: string;
    };
  };
  vault_cache: {
    key: string;
    value: VaultCacheItem;
    indexes: {
      by_category: string;
      by_updated_at: string;
    };
  };
  media_blobs: {
    key: string;
    value: PocketMediaBlobRecord;
  };
  pending_shares: {
    key: number;
    value: PendingShareRecord;
  };
}

let dbPromise: Promise<IDBPDatabase<MehfilPocketDBSchema>> | null = null;

export function getPocketDeckDb(): Promise<IDBPDatabase<MehfilPocketDBSchema>> {
  if (!dbPromise) {
    dbPromise = openDB<MehfilPocketDBSchema>(POCKET_DECK_DB_NAME, POCKET_DECK_DB_VERSION, {
      upgrade(db) {
        if (!db.objectStoreNames.contains('items')) {
          const itemStore = db.createObjectStore('items', { keyPath: 'id' });
          itemStore.createIndex('by_category', 'media_category');
          itemStore.createIndex('by_pinned_at', 'pinned_at');
        }
        if (!db.objectStoreNames.contains('vault_cache')) {
          const vaultStore = db.createObjectStore('vault_cache', { keyPath: 'id' });
          vaultStore.createIndex('by_category', 'media_category');
          vaultStore.createIndex('by_updated_at', 'updated_at');
        }
        if (!db.objectStoreNames.contains('media_blobs')) {
          db.createObjectStore('media_blobs', { keyPath: 'item_id' });
        }
        if (!db.objectStoreNames.contains('pending_shares')) {
          db.createObjectStore('pending_shares', {
            keyPath: 'local_id',
            autoIncrement: true,
          });
        }
      },
    });
  }
  return dbPromise;
}

export async function resetPocketDeckDbForTests(): Promise<void> {
  if (dbPromise) {
    try {
      const db = await dbPromise;
      db.close();
    } catch {
      // Ignore close errors in tests
    }
    dbPromise = null;
  }
}

export function buildNormalizedItemBlob(item: ItemCard): string {
  const parts = [
    item.title,
    item.meme_template,
    item.romanized_hinglish,
    item.original_script,
    item.ocr_text,
    item.spoken_transcript,
    item.scene_description,
    item.user_note,
    ...(item.mood_tags ?? []),
    ...(item.situation_triggers ?? []),
  ].filter(Boolean);
  return normalizeHinglish(parts.join(' '));
}

export async function putPocketItem(
  item: ItemCard,
  options?: { blobCached?: boolean; pinnedAt?: string }
): Promise<PocketDeckItem> {
  const db = await getPocketDeckDb();
  const existing = await db.get('items', item.id);
  const record: PocketDeckItem = {
    ...item,
    pinned_at: options?.pinnedAt ?? existing?.pinned_at ?? new Date().toISOString(),
    blob_cached: options?.blobCached ?? existing?.blob_cached ?? item.media_category === 'shayari',
    normalized_blob: buildNormalizedItemBlob(item),
  };
  await db.put('items', record);
  return record;
}

export async function putPocketMediaBlob(record: PocketMediaBlobRecord): Promise<void> {
  const db = await getPocketDeckDb();
  const tx = db.transaction(['media_blobs', 'items', 'vault_cache'], 'readwrite');
  const toStore: PocketMediaBlobRecord = {
    ...record,
    thumb_size_bytes: record.thumb_size_bytes ?? (record.thumb_blob?.size || 0),
  };
  await tx.objectStore('media_blobs').put(toStore);
  const hasMainBlob = Boolean(record.blob);
  const item = await tx.objectStore('items').get(record.item_id);
  if (item) {
    item.blob_cached = hasMainBlob || item.media_category === 'shayari';
    await tx.objectStore('items').put(item);
  }
  const vaultItem = await tx.objectStore('vault_cache').get(record.item_id);
  if (vaultItem) {
    vaultItem.blob_cached = hasMainBlob || vaultItem.media_category === 'shayari';
    await tx.objectStore('vault_cache').put(vaultItem);
  }
  await tx.done;
}

export async function getPocketItem(itemId: string): Promise<PocketDeckItem | undefined> {
  const db = await getPocketDeckDb();
  return db.get('items', itemId);
}

export async function getPocketMediaBlob(
  itemId: string
): Promise<PocketMediaBlobRecord | undefined> {
  const db = await getPocketDeckDb();
  return db.get('media_blobs', itemId);
}

export async function getAllPocketItems(): Promise<PocketDeckItem[]> {
  const db = await getPocketDeckDb();
  const items = await db.getAll('items');
  return items.sort((a, b) => b.pinned_at.localeCompare(a.pinned_at));
}

export async function getAllVaultCacheItems(): Promise<VaultCacheItem[]> {
  const db = await getPocketDeckDb();
  const items = await db.getAll('vault_cache');
  return items.sort((a, b) =>
    (b.updated_at || b.created_at || b.synced_at).localeCompare(
      a.updated_at || a.created_at || a.synced_at
    )
  );
}

export async function replaceVaultCacheItems(
  items: ItemCard[],
  syncedAt = new Date().toISOString()
): Promise<VaultCacheItem[]> {
  const db = await getPocketDeckDb();
  const tx = db.transaction(['items', 'vault_cache', 'media_blobs'], 'readwrite');
  const vaultStore = tx.objectStore('vault_cache');
  const itemsStore = tx.objectStore('items');
  const blobsStore = tx.objectStore('media_blobs');

  const existingBlobs = await blobsStore.getAll();
  const blobByItemId = new Map(existingBlobs.map((b) => [b.item_id, b]));
  const pinnedIds = new Set(await itemsStore.getAllKeys());
  const nextVaultIds = new Set(items.map((it) => it.id));

  await vaultStore.clear();
  const records: VaultCacheItem[] = [];
  for (const item of items) {
    const existingBlob = blobByItemId.get(item.id);
    const hasMainBlob = Boolean(existingBlob?.blob && existingBlob.media_id === item.media_id);
    const record: VaultCacheItem = {
      ...item,
      synced_at: syncedAt,
      blob_cached: item.media_category === 'shayari' || hasMainBlob,
      normalized_blob: buildNormalizedItemBlob(item),
    };
    await vaultStore.put(record);
    records.push(record);
  }

  for (const blobRec of existingBlobs) {
    if (!pinnedIds.has(blobRec.item_id) && !nextVaultIds.has(blobRec.item_id)) {
      await blobsStore.delete(blobRec.item_id);
    }
  }

  await tx.done;
  return records;
}

export async function removePocketItem(itemId: string): Promise<void> {
  const db = await getPocketDeckDb();
  const tx = db.transaction(['items', 'vault_cache', 'media_blobs'], 'readwrite');
  await tx.objectStore('items').delete(itemId);
  const vaultItem = await tx.objectStore('vault_cache').get(itemId);
  if (!vaultItem) {
    await tx.objectStore('media_blobs').delete(itemId);
  } else {
    const existingBlob = await tx.objectStore('media_blobs').get(itemId);
    const blobSize = existingBlob?.blob?.size ?? existingBlob?.file_size_bytes ?? 0;
    const isHeavyMedia =
      blobSize > LIGHTWEIGHT_OFFLINE_MAX_BYTES ||
      (vaultItem.media_category === 'video_clip' ||
        vaultItem.media_category === 'bgm_tune' ||
        vaultItem.media_category === 'voice_clip');
    if (existingBlob && isHeavyMedia) {
      if (existingBlob.thumb_blob) {
        await tx.objectStore('media_blobs').put({
          ...existingBlob,
          blob: null,
          file_size_bytes: 0,
        });
      } else {
        await tx.objectStore('media_blobs').delete(itemId);
      }
      vaultItem.blob_cached = vaultItem.media_category === 'shayari';
      await tx.objectStore('vault_cache').put(vaultItem);
    }
  }
  await tx.done;
}

/**
 * Clears cached Pocket Deck items, synced vault metadata, and media blobs while
 * STRICTLY preserving `pending_shares`.
 */
export async function clearPocketDeck(): Promise<void> {
  const db = await getPocketDeckDb();
  const tx = db.transaction(['items', 'vault_cache', 'media_blobs'], 'readwrite');
  await tx.objectStore('items').clear();
  await tx.objectStore('vault_cache').clear();
  await tx.objectStore('media_blobs').clear();
  await tx.done;
}

export async function getPocketCacheBytes(): Promise<number> {
  const db = await getPocketDeckDb();
  const blobs = await db.getAll('media_blobs');
  return blobs.reduce((total, rec) => {
    const mainBytes = rec.blob ? rec.file_size_bytes || rec.blob.size || 0 : 0;
    const thumbBytes = rec.thumb_size_bytes || rec.thumb_blob?.size || 0;
    return total + mainBytes + thumbBytes;
  }, 0);
}

export function matchesFilterChip(item: ItemCard, chip: FilterChipKey): boolean {
  switch (chip) {
    case 'all':
      return true;
    case 'memes':
      return item.media_category === 'meme' || item.media_category === 'image';
    case 'gifs':
      return item.media_category === 'gif';
    case 'shayaris':
      return item.media_category === 'shayari';
    case 'videos':
      return item.media_category === 'video_clip';
    case 'tunes':
      return item.media_category === 'bgm_tune' || item.media_category === 'voice_clip';
    case 'favorites':
      return item.is_favorite || item.is_pinned_offline;
  }
}

export interface OfflineSearchResult {
  item: PocketDeckItem;
  score: number;
}

function scoreAndSortOfflineItems(
  all: PocketDeckItem[],
  query: string,
  chip: FilterChipKey
): OfflineSearchResult[] {
  const filtered = all.filter((item) => matchesFilterChip(item, chip));
  const trimmed = query.trim();

  if (!trimmed) {
    return filtered.map((item) => ({ item, score: 1 }));
  }

  const scored: OfflineSearchResult[] = [];
  for (const item of filtered) {
    const doc = item.normalized_blob || buildNormalizedItemBlob(item);
    const score = scoreOfflineMatch(trimmed, doc);
    if (score > 0) {
      scored.push({ item, score });
    }
  }

  scored.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    return b.item.pinned_at.localeCompare(a.item.pinned_at);
  });

  return scored;
}

export async function searchPocketDeckOffline(
  query: string,
  chip: FilterChipKey = 'all'
): Promise<OfflineSearchResult[]> {
  const all = await getAllPocketItems();
  return scoreAndSortOfflineItems(all, query, chip);
}

/**
 * Searches the deduplicated union of pinned Pocket Deck items (`items`) and
 * Laptop-Off synced Vault items (`vault_cache`), preferring the Pocket Deck entry
 * when an item exists in both stores.
 */
export async function searchOfflineVault(
  query: string,
  chip: FilterChipKey = 'all'
): Promise<OfflineSearchResult[]> {
  const [pinned, synced] = await Promise.all([getAllPocketItems(), getAllVaultCacheItems()]);
  const merged = new Map<string, PocketDeckItem>();
  for (const item of pinned) {
    merged.set(item.id, item);
  }
  for (const vItem of synced) {
    if (!merged.has(vItem.id)) {
      merged.set(vItem.id, {
        ...vItem,
        pinned_at: vItem.updated_at || vItem.created_at || vItem.synced_at,
      });
    }
  }
  const all = Array.from(merged.values()).sort((a, b) =>
    b.pinned_at.localeCompare(a.pinned_at)
  );
  return scoreAndSortOfflineItems(all, query, chip);
}

export async function addPendingShare(
  record: Omit<PendingShareRecord, 'local_id'>
): Promise<number> {
  const db = await getPocketDeckDb();
  return db.add('pending_shares', record);
}

export async function getAllPendingShares(): Promise<PendingShareRecord[]> {
  const db = await getPocketDeckDb();
  const all = await db.getAll('pending_shares');
  return all.sort((a, b) => (a.local_id ?? 0) - (b.local_id ?? 0));
}

export async function deletePendingShare(localId: number): Promise<void> {
  const db = await getPocketDeckDb();
  await db.delete('pending_shares', localId);
}

export interface FlushPendingSharesResult {
  flushed: number;
  dropped: number;
  remaining: number;
}

export async function flushPendingShares(deps?: {
  fetchFn?: typeof fetch;
  endpoint?: string;
}): Promise<FlushPendingSharesResult> {
  const fetchFn = deps?.fetchFn ?? globalThis.fetch.bind(globalThis);
  const endpoint = deps?.endpoint ?? '/api/v1/ingest/share';
  const pending = await getAllPendingShares();

  let flushed = 0;
  let dropped = 0;

  for (const entry of pending) {
    const formData = new FormData();
    if (entry.title) formData.append('title', entry.title);
    if (entry.text) formData.append('text', entry.text);
    if (entry.url) formData.append('url', entry.url);
    for (const fileRec of entry.files ?? []) {
      const file = new File([fileRec.blob], fileRec.name || 'shared-media', {
        type: fileRec.type || 'application/octet-stream',
      });
      formData.append('media', file);
    }

    try {
      const res = await fetchFn(endpoint, {
        method: 'POST',
        body: formData,
      });

      if (res.ok) {
        if (entry.local_id != null) await deletePendingShare(entry.local_id);
        flushed++;
      } else if (res.status >= 400 && res.status < 500) {
        // Permanent validation error: drop so queue doesn't wedge forever
        if (entry.local_id != null) await deletePendingShare(entry.local_id);
        dropped++;
      } else {
        // 5xx transient outage: stop early and retry on next reconnect
        break;
      }
    } catch {
      // Network failure: stop early and preserve remaining pending shares
      break;
    }
  }

  const remainingList = await getAllPendingShares();
  return { flushed, dropped, remaining: remainingList.length };
}
