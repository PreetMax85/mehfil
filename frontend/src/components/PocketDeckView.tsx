import { useEffect, useState } from 'react';
import { CloudDownload, HardDrive, RefreshCw, ShieldCheck, Trash2, UploadCloud } from 'lucide-react';
import type { FilterChipKey, ItemCard } from '../types/api';
import { searchPocketDeckOffline, type PocketDeckItem } from '../lib/pocketDeckDb';
import { formatBytes } from '../lib/scriptDetect';
import { useOffline } from '../context/OfflineContext';
import { MediaCard } from './MediaCard';
import { SearchBar } from './SearchBar';

interface PocketDeckViewProps {
  onToggleFavorite: (item: ItemCard) => void;
  onOpenSimilar: (item: ItemCard) => void;
}

export function PocketDeckView({ onToggleFavorite, onOpenSimilar }: PocketDeckViewProps) {
  const {
    isOnline,
    pocketItems,
    cachedItemIds,
    cachingItemIds,
    pendingShareCount,
    cacheBytes,
    storageEstimate,
    isSyncing,
    blobVersion,
    syncAllFavoritesOffline,
    clearOfflineCache,
    flushOfflineShares,
  } = useOffline();

  const [query, setQuery] = useState('');
  const [chip, setChip] = useState<FilterChipKey>('all');
  const [filteredItems, setFilteredItems] = useState<PocketDeckItem[]>(pocketItems);

  useEffect(() => {
    let active = true;
    void searchPocketDeckOffline(query, chip).then((results) => {
      if (active) {
        setFilteredItems(results.map((r) => r.item));
      }
    });
    return () => {
      active = false;
    };
  }, [query, chip, pocketItems]);

  const readyCount = pocketItems.filter(
    (it) => it.blob_cached || it.media_category === 'shayari'
  ).length;

  return (
    <div className="space-y-4">
      <SearchBar
        value={query}
        onChange={setQuery}
        activeChip={chip}
        onChipChange={setChip}
        placeholder='Search offline ("pyaar", "rain")...'
      />

      <div className="mx-auto max-w-5xl space-y-4 px-3 sm:px-4">
        {/* Pocket Deck Status & Storage Meter */}
        <section
          aria-label="Offline Pocket Deck status"
          className="card-surface rounded-2xl border border-[#292520] bg-[#161412] p-4"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <h2 className="flex items-center gap-2 text-base font-bold text-[#F2ECE1]">
                <ShieldCheck className="h-5 w-5 text-[#4ECDC4]" aria-hidden="true" />
                <span>Offline Pocket Deck</span>
              </h2>
              <p className="text-xs text-[#A69D90]">
                {readyCount} of {pocketItems.length} pinned item
                {pocketItems.length === 1 ? '' : 's'} ready for 0ms offline playback & WhatsApp
                Share.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={!isOnline || isSyncing}
                onClick={() => void syncAllFavoritesOffline()}
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl bg-[#E5A952] px-3.5 text-xs font-semibold text-[#0E0D0C] transition-all hover:bg-[#D4943A] active:scale-[0.98] disabled:bg-[#292520] disabled:text-[#8E8579]"
              >
                {isSyncing ? (
                  <RefreshCw className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <CloudDownload className="h-4 w-4" aria-hidden="true" />
                )}
                <span>Sync All Favorites Offline</span>
              </button>

              <button
                type="button"
                disabled={pocketItems.length === 0}
                onClick={() => void clearOfflineCache()}
                className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-[#292520] bg-[#1F1C18] px-3 text-xs font-semibold text-[#A69D90] transition-colors hover:text-[#E07A5F] disabled:border-[#24211E] disabled:text-[#787066]"
              >
                <Trash2 className="h-4 w-4" aria-hidden="true" />
                <span>Clear Cache</span>
              </button>
            </div>
          </div>

          {/* Storage Usage Bar */}
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[#12100E] px-3 py-2 text-xs text-[#A69D90]">
            <span className="inline-flex items-center gap-1.5">
              <HardDrive className="h-3.5 w-3.5 text-[#4ECDC4]" aria-hidden="true" />
              <span className="tabular-nums">Pocket Cache: {formatBytes(cacheBytes)}</span>
            </span>
            {storageEstimate.usageBytes != null && storageEstimate.quotaBytes != null && (
              <span className="font-mono text-[11px] tabular-nums">
                Browser Storage: {formatBytes(storageEstimate.usageBytes)} /{' '}
                {formatBytes(storageEstimate.quotaBytes)}
              </span>
            )}
          </div>

          {pendingShareCount > 0 && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#E5A952]/30 bg-[#E5A952]/10 px-3 py-2 text-xs text-[#E5A952]">
              <span>
                {pendingShareCount} offline share{pendingShareCount === 1 ? '' : 's'} waiting to
                upload
              </span>
              {isOnline && (
                <button
                  type="button"
                  onClick={() => void flushOfflineShares()}
                  className="inline-flex min-h-[36px] items-center gap-1 rounded-lg bg-[#E5A952] px-2.5 font-semibold text-[#0E0D0C]"
                >
                  <UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Sync Now</span>
                </button>
              )}
            </div>
          )}
        </section>

        {/* Cached Cards */}
        {filteredItems.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-[#292520] bg-[#161412]/60 p-8 text-center">
            <p className="text-sm font-medium text-[#F2ECE1]">
              {pocketItems.length === 0
                ? 'Your Pocket Deck is empty'
                : 'No cached favorites match that search'}
            </p>
            <p className="mt-1 text-xs text-[#A69D90]">
              {pocketItems.length === 0
                ? 'Star any meme, shayari, GIF, or clip to cache its media locally for instant offline access.'
                : 'Try a different Hinglish keyword or tap All to view every offline item.'}
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 lg:grid-cols-3">
            {filteredItems.map((item) => (
              <MediaCard
                key={item.id}
                item={item}
                isCachedOffline={cachedItemIds.has(item.id)}
                isCachingOffline={cachingItemIds.has(item.id)}
                blobVersion={blobVersion}
                onToggleFavorite={onToggleFavorite}
                onOpenSimilar={onOpenSimilar}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
