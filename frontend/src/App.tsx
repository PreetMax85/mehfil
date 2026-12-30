import { useCallback, useEffect, useState } from 'react';
import { Bookmark, Flame, Inbox, Loader2 } from 'lucide-react';
import type { FilterChipKey, ItemCard, SearchResponse, SearchResultRow } from './types/api';
import { NetworkOfflineError, searchVault, toggleFavorite, togglePinOffline } from './lib/api';
import { searchPocketDeckOffline } from './lib/pocketDeckDb';
import { MediaPlaybackProvider } from './context/MediaPlaybackContext';
import { OfflineProvider, useOffline } from './context/OfflineContext';
import { Header } from './components/Header';
import { MediaCard } from './components/MediaCard';
import { MoreLikeThisDrawer } from './components/MoreLikeThisDrawer';
import { PocketDeckView } from './components/PocketDeckView';
import { ImportQueueView } from './components/ImportQueueView';
import { SearchBar } from './components/SearchBar';
import { ShareTargetView } from './components/ShareTargetView';
import { ToastProvider, useToast } from './components/ToastRegion';
import { XRayQueryBanner } from './components/XRayQueryBanner';

export type ActiveTab = 'vault' | 'pocket' | 'import';

const XRAY_STORAGE_KEY = 'mehfil_xray';

function readInitialXray(): boolean {
  try {
    return window.localStorage.getItem(XRAY_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

function MehfilShell() {
  const { showToast } = useToast();
  const {
    isOnline,
    markOffline,
    markOnline,
    pocketItems,
    cachedItemIds,
    cachingItemIds,
    pendingShareCount,
    isSyncing,
    blobVersion,
    pinItemToPocket,
    unpinItemFromPocket,
  } = useOffline();

  const [isShareTargetRoute, setIsShareTargetRoute] = useState<boolean>(
    () => window.location.pathname === '/share-target'
  );
  const [shareSearchParams] = useState<URLSearchParams>(
    () => new URLSearchParams(window.location.search)
  );

  const [activeTab, setActiveTab] = useState<ActiveTab>('vault');
  const [xrayEnabled, setXrayEnabled] = useState<boolean>(readInitialXray);

  // Vault Search state
  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [activeChip, setActiveChip] = useState<FilterChipKey>('all');
  const [searchResponse, setSearchResponse] = useState<SearchResponse | null>(null);
  const [rows, setRows] = useState<SearchResultRow[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [usingOfflineFallback, setUsingOfflineFallback] = useState(false);

  // More Like This drawer
  const [similarSource, setSimilarSource] = useState<ItemCard | null>(null);

  // 150ms search debounce
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQuery(query);
    }, 150);
    return () => clearTimeout(timer);
  }, [query]);

  // Execute live /api/v1/search with AbortController, falling back cleanly to IndexedDB Pocket Deck offline
  useEffect(() => {
    if (isShareTargetRoute || activeTab !== 'vault') return;

    const controller = new AbortController();
    let cancelled = false;

    const runOfflineSearch = async () => {
      try {
        const localResults = await searchPocketDeckOffline(debouncedQuery, activeChip);
        if (cancelled) return;
        setUsingOfflineFallback(true);
        setSearchResponse(null);
        setRows(
          localResults.map((entry) => ({
            item: entry.item,
            xray: {
              rrf_score: entry.score,
              semantic_rank: null,
              semantic_score: null,
              fts_rank: null,
              fts_score: null,
              trgm_rank: 1,
              trgm_score: entry.score,
            },
          }))
        );
      } catch {
        if (!cancelled) {
          setUsingOfflineFallback(true);
          setSearchResponse(null);
          setRows([]);
        }
      } finally {
        if (!cancelled) {
          setIsSearching(false);
        }
      }
    };

    setIsSearching(true);

    if (!isOnline) {
      void runOfflineSearch();
      return () => {
        cancelled = true;
        controller.abort();
      };
    }

    void searchVault({
      q: debouncedQuery,
      chip: activeChip,
      limit: 24,
      offset: 0,
      signal: controller.signal,
    })
      .then((res) => {
        if (cancelled) return;
        markOnline();
        setUsingOfflineFallback(false);
        setSearchResponse(res);
        setRows(res.results);
        setIsSearching(false);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof Error && err.name === 'AbortError') return;
        if (err instanceof NetworkOfflineError) {
          markOffline();
        }
        void runOfflineSearch();
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [debouncedQuery, activeChip, isOnline, activeTab, isShareTargetRoute, markOffline, markOnline]);

  const handleToggleXray = useCallback(() => {
    setXrayEnabled((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(XRAY_STORAGE_KEY, next ? '1' : '0');
      } catch {
        // Ignore storage quota errors
      }
      return next;
    });
  }, []);

  const handleToggleFavorite = useCallback(
    async (item: ItemCard) => {
      const nextFav = !(item.is_favorite || item.is_pinned_offline);

      // Optimistic row update
      setRows((prev) =>
        prev.map((row) =>
          row.item.id === item.id
            ? {
                ...row,
                item: {
                  ...row.item,
                  is_favorite: nextFav,
                  is_pinned_offline: nextFav,
                },
              }
            : row
        )
      );

      setSimilarSource((prev) =>
        prev && prev.id === item.id
          ? { ...prev, is_favorite: nextFav, is_pinned_offline: nextFav }
          : prev
      );

      if (isOnline) {
        try {
          if (nextFav) {
            await toggleFavorite(item.id, true);
          } else {
            if (item.is_favorite) {
              await toggleFavorite(item.id, false);
            }
            if (item.is_pinned_offline) {
              await togglePinOffline(item.id, false);
            }
          }
        } catch {
          showToast('Saved locally — backend sync pending', 'info');
        }
      }

      if (nextFav) {
        const cached = await pinItemToPocket({
          ...item,
          is_favorite: true,
          is_pinned_offline: true,
        });
        showToast(
          cached ? 'Pinned & cached offline in Pocket Deck' : 'Pinned to favorites',
          'success'
        );
      } else {
        await unpinItemFromPocket(item.id);
        showToast('Removed from Pocket Deck', 'info');
      }
    },
    [isOnline, pinItemToPocket, unpinItemFromPocket, showToast]
  );

  const navigateFromShareTarget = (tab: ActiveTab) => {
    setIsShareTargetRoute(false);
    setActiveTab(tab);
    try {
      window.history.replaceState({}, '', '/');
    } catch {
      // Ignore in non-standard history environments
    }
  };

  const pocketReadyCount = pocketItems.filter(
    (it) => it.blob_cached || it.media_category === 'shayari'
  ).length;

  return (
    <div className="min-h-dvh bg-[#0E0D0C] text-[#F4EFE6]">
      <Header
        isOnline={isOnline}
        isSyncing={isSyncing}
        pocketReadyCount={pocketReadyCount}
        pendingShareCount={pendingShareCount}
        xrayEnabled={xrayEnabled}
        onToggleXray={handleToggleXray}
        onQuickCapture={() => {
          if (isShareTargetRoute) navigateFromShareTarget('import');
          else setActiveTab('import');
        }}
        onGoHome={() => {
          if (isShareTargetRoute) navigateFromShareTarget('vault');
          else setActiveTab('vault');
        }}
      />

      {isShareTargetRoute ? (
        <ShareTargetView
          searchParams={shareSearchParams}
          onOpenVault={() => navigateFromShareTarget('vault')}
          onOpenQueue={() => navigateFromShareTarget('import')}
        />
      ) : (
        <>
          <main className="pb-safe-nav">
            {activeTab === 'vault' && (
              <div>
                <SearchBar
                  value={query}
                  onChange={setQuery}
                  activeChip={activeChip}
                  onChipChange={setActiveChip}
                  isLoading={isSearching}
                />

                <div className="mx-auto max-w-5xl space-y-3.5 px-3 pt-3 sm:px-4">
                  {xrayEnabled && searchResponse && (
                    <XRayQueryBanner response={searchResponse} />
                  )}

                  {usingOfflineFallback && (
                    <div className="rounded-xl border border-[#2DD4BF]/30 bg-[#101C1B] px-3.5 py-2 text-xs text-[#CCFBF1]">
                      Showing cached Pocket Deck items (offline Hinglish search active).
                    </div>
                  )}

                  {isSearching && rows.length === 0 ? (
                    <div className="flex items-center justify-center gap-2 py-16 text-sm text-[#A8A095]">
                      <Loader2 className="h-5 w-5 animate-spin text-[#F59E0B]" aria-hidden="true" />
                      <span>Searching Mehfil…</span>
                    </div>
                  ) : rows.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-[#2A2622] bg-[#181614]/60 p-8 text-center">
                      <p className="text-sm font-medium text-[#F4EFE6]">No matching items found</p>
                      <p className="mt-1 text-xs text-[#A8A095]">
                        Try another Hinglish mood, switch filter chips, or capture something new
                        with +.
                      </p>
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 lg:grid-cols-3">
                      {rows.map(({ item, xray }) => (
                        <MediaCard
                          key={item.id}
                          item={item}
                          xray={xray}
                          xrayEnabled={xrayEnabled}
                          isCachedOffline={cachedItemIds.has(item.id)}
                          isCachingOffline={cachingItemIds.has(item.id)}
                          blobVersion={blobVersion}
                          onToggleFavorite={(it) => void handleToggleFavorite(it)}
                          onOpenSimilar={setSimilarSource}
                        />
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            {activeTab === 'pocket' && (
              <PocketDeckView
                onToggleFavorite={(it) => void handleToggleFavorite(it)}
                onOpenSimilar={setSimilarSource}
              />
            )}

            {activeTab === 'import' && <ImportQueueView />}
          </main>

          <MoreLikeThisDrawer
            sourceItem={similarSource}
            onClose={() => setSimilarSource(null)}
            cachedItemIds={cachedItemIds}
            cachingItemIds={cachingItemIds}
            blobVersion={blobVersion}
            onToggleFavorite={(it) => void handleToggleFavorite(it)}
            onSelectSource={setSimilarSource}
          />

          {/* Compact 3-Tab Mobile Bottom Nav */}
          <nav
            aria-label="Primary navigation"
            className="bottom-nav-safe fixed inset-x-0 bottom-0 z-30 border-t border-[#2A2622] bg-[#181614]/95 backdrop-blur-md"
          >
            <div className="mx-auto grid max-w-lg grid-cols-3">
              {(
                [
                  { id: 'vault', label: 'Vault', icon: Flame },
                  { id: 'pocket', label: 'Pocket Deck', icon: Bookmark },
                  { id: 'import', label: 'Import & Queue', icon: Inbox },
                ] as const
              ).map(({ id, label, icon: Icon }) => {
                const active = activeTab === id;
                return (
                  <button
                    key={id}
                    type="button"
                    aria-current={active ? 'page' : undefined}
                    onClick={() => setActiveTab(id)}
                    className={`flex min-h-[54px] flex-col items-center justify-center gap-0.5 text-[11px] font-semibold transition-colors ${
                      active ? 'text-[#F59E0B]' : 'text-[#A8A095] hover:text-[#F4EFE6]'
                    }`}
                  >
                    <Icon className="h-5 w-5" aria-hidden="true" />
                    <span>{label}</span>
                  </button>
                );
              })}
            </div>
          </nav>
        </>
      )}
    </div>
  );
}

export function App() {
  return (
    <ToastProvider>
      <OfflineProvider>
        <MediaPlaybackProvider>
          <MehfilShell />
        </MediaPlaybackProvider>
      </OfflineProvider>
    </ToastProvider>
  );
}

export default App;
