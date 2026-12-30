import { openDB, type DBSchema, type IDBPDatabase } from 'idb';
import type { FilterChipKey, ItemCard } from '../types/api';
import { normalizeHinglish, scoreOfflineMatch } from './hinglishLocal';

export const POCKET_DECK_DB_NAME = 'mehfil_pocket_v1';
export const POCKET_DECK_DB_VERSION = 1;

export interface PocketDeckItem extends ItemCard {
  pinned_at: string;
  blob_cached: boolean;
  normalized_blob: string;
}

export interface PocketMediaBlobRecord {
  item_id: string;
  media_id: string | null;
  blob: Blob;
  thumb_blob: Blob | null;
  mime_type: string;
  filename: string;
  file_size_bytes: number;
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
  const tx = db.transaction(['media_blobs', 'items'], 'readwrite');
  await tx.objectStore('media_blobs').put(record);
  const item = await tx.objectStore('items').get(record.item_id);
  if (item) {
    item.blob_cached = true;
    await tx.objectStore('items').put(item);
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

export async function removePocketItem(itemId: string): Promise<void> {
  const db = await getPocketDeckDb();
  const tx = db.transaction(['items', 'media_blobs'], 'readwrite');
  await tx.objectStore('items').delete(itemId);
  await tx.objectStore('media_blobs').delete(itemId);
  await tx.done;
}

/**
 * Clears cached Pocket Deck items and media blobs while STRICTLY preserving `pending_shares`.
 */
export async function clearPocketDeck(): Promise<void> {
  const db = await getPocketDeckDb();
  const tx = db.transaction(['items', 'media_blobs'], 'readwrite');
  await tx.objectStore('items').clear();
  await tx.objectStore('media_blobs').clear();
  await tx.done;
}

export async function getPocketCacheBytes(): Promise<number> {
  const db = await getPocketDeckDb();
  const blobs = await db.getAll('media_blobs');
  return blobs.reduce((total, rec) => {
    const mainBytes = rec.file_size_bytes || rec.blob?.size || 0;
    const thumbBytes = rec.thumb_blob?.size || 0;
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

export async function searchPocketDeckOffline(
  query: string,
  chip: FilterChipKey = 'all'
): Promise<OfflineSearchResult[]> {
  const all = await getAllPocketItems();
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
