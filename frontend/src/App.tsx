import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Bookmark, Flame, Inbox, Loader2, X } from 'lucide-react';
import type {
  FilterChipKey,
  ItemCard,
  SearchResponse,
  SearchResultRow,
  VaultSortMode,
} from './types/api';
import {
  deleteItem,
  getTrendingDrops,
  NetworkOfflineError,
  searchVault,
  toggleFavorite,
  togglePinOffline,
} from './lib/api';
import {
  addMoodSpace,
  isSameMoodSpace,
  loadMoodSpaces,
  removeMoodSpace,
  type MoodSpace,
} from './lib/moodSpaces';
import { searchOfflineVault } from './lib/pocketDeckDb';
import { scrollToTopAndFocus } from './lib/scrollFocus';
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
    vaultCacheCount,
    vaultReadyShareCount,
    cachedItemIds,
    cachingItemIds,
    pendingShareCount,
    isSyncing,
    blobVersion,
    pinItemToPocket,
    unpinItemFromPocket,
    refreshPocketState,
  } = useOffline();

  const [isShareTargetRoute, setIsShareTargetRoute] = useState<boolean>(
    () => window.location.pathname === '/share-target'
  );
  const [shareSearchParams] = useState<URLSearchParams>(
    () => new URLSearchParams(window.location.search)
  );

  const [activeTab, setActiveTab] = useState<ActiveTab>('vault');
  const [xrayEnabled, setXrayEnabled] = useState<boolean>(readInitialXray);
  const [pendingTrendingCount, setPendingTrendingCount] = useState<number>(0);
  const [trendingBannerDismissed, setTrendingBannerDismissed] = useState(false);

  // Vault Search state
  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [activeChip, setActiveChip] = useState<FilterChipKey>('all');
  const [sortMode, setSortMode] = useState<VaultSortMode>('recent');
  const [shuffleNonce, setShuffleNonce] = useState(0);
  const [moodSpaces, setMoodSpaces] = useState<MoodSpace[]>(loadMoodSpaces);
  const [searchResponse, setSearchResponse] = useState<SearchResponse | null>(null);
  const [rows, setRows] = useState<SearchResultRow[]>([]);
  const [totalResults, setTotalResults] = useState<number>(0);
  const [isSearching, setIsSearching] = useState(false);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [usingOfflineFallback, setUsingOfflineFallback] = useState(false);

  const vaultSearchInputRef = useRef<HTMLInputElement | null>(null);

  // More Like This drawer
  const [similarSource, setSimilarSource] = useState<ItemCard | null>(null);

  // 150ms search debounce
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQuery(query);
    }, 150);
    return () => clearTimeout(timer);
  }, [query]);

  // Silently check pending Weekly Trending Drop count when online on Vault tab
  useEffect(() => {
    if (isShareTargetRoute || activeTab !== 'vault' || !isOnline) return;
    const controller = new AbortController();
    void getTrendingDrops({ status: 'pending', limit: 1, signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted && typeof res?.pending_count === 'number') {
          setPendingTrendingCount(res.pending_count);
        }
      })
      .catch(() => {
        // Non-critical indicator — never disrupt Vault
      });
    return () => controller.abort();
  }, [isShareTargetRoute, activeTab, isOnline]);

  // Execute live /api/v1/search with AbortController, falling back cleanly to IndexedDB offline vault
  useEffect(() => {
    if (isShareTargetRoute || activeTab !== 'vault') return;

    const controller = new AbortController();
    let cancelled = false;

    const runOfflineSearch = async () => {
      try {
        const localResults = await searchOfflineVault(debouncedQuery, activeChip);
        if (cancelled) return;
        const ordered = [...localResults];
        if (sortMode === 'most_shared') {
          ordered.sort((a, b) => (b.item.share_count ?? 0) - (a.item.share_count ?? 0));
        } else if (sortMode === 'random') {
          for (let i = ordered.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [ordered[i], ordered[j]] = [ordered[j], ordered[i]];
          }
        }
        setUsingOfflineFallback(true);
        setSearchResponse(null);
        setTotalResults(ordered.length);
        setRows(
          ordered.map((entry) => ({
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
          setTotalResults(0);
          setRows([]);
        }
      } finally {
        if (!cancelled) {
          setIsSearching(false);
        }
      }
    };

    setIsSearching(true);
    setIsLoadingMore(false);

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
      sort: sortMode,
      limit: 24,
      offset: 0,
      signal: controller.signal,
    })
      .then((res) => {
        if (cancelled) return;
        markOnline();
        setUsingOfflineFallback(false);
        setSearchResponse(res);
        setTotalResults(res.total);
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
  }, [
    debouncedQuery,
    activeChip,
    sortMode,
    shuffleNonce,
    isOnline,
    activeTab,
    isShareTargetRoute,
    markOffline,
    markOnline,
  ]);

  const handleLoadMore = useCallback(async () => {
    if (isLoadingMore || usingOfflineFallback || !isOnline || sortMode === 'random') return;
    setIsLoadingMore(true);
    try {
      const res = await searchVault({
        q: debouncedQuery,
        chip: activeChip,
        sort: sortMode,
        limit: 24,
        offset: rows.length,
      });
      setSearchResponse(res);
      setTotalResults(res.total);
      setRows((prev) => {
        const seen = new Set(prev.map((r) => r.item.id));
        const extra = res.results.filter((r) => !seen.has(r.item.id));
        return [...prev, ...extra];
      });
    } catch {
      showToast('Could not load more items', 'error');
    } finally {
      setIsLoadingMore(false);
    }
  }, [isLoadingMore, usingOfflineFallback, isOnline, sortMode, debouncedQuery, activeChip, rows.length, showToast]);

  const activeSpace = useMemo(
    () =>
      moodSpaces.find((space) =>
        isSameMoodSpace(space, { query, chip: activeChip, sort: sortMode })
      ) ?? null,
    [moodSpaces, query, activeChip, sortMode]
  );

  const canPinSpace = Boolean(query.trim() || activeChip !== 'all' || sortMode !== 'recent');

  const handleSortChange = useCallback((nextSort: VaultSortMode) => {
    setSortMode(nextSort);
  }, []);

  const handleSurprise = useCallback(() => {
    setSortMode('random');
    setShuffleNonce((n) => n + 1);
  }, []);

  const handlePinSpace = useCallback(() => {
    const { spaces, added } = addMoodSpace(moodSpaces, {
      query,
      chip: activeChip,
      sort: sortMode,
    });
    if (added) {
      setMoodSpaces(spaces);
      showToast(`Pinned space "${added.label}"`, 'success');
    }
  }, [moodSpaces, query, activeChip, sortMode, showToast]);

  const handleSelectSpace = useCallback(
    (space: MoodSpace) => {
      if (activeSpace?.id === space.id) {
        setQuery('');
        setDebouncedQuery('');
        setActiveChip('all');
        setSortMode('recent');
        return;
      }
      setQuery(space.query);
      setDebouncedQuery(space.query);
      setActiveChip(space.chip);
      setSortMode(space.sort);
      if (space.sort === 'random') {
        setShuffleNonce((n) => n + 1);
      }
    },
    [activeSpace]
  );

  const handleRemoveSpace = useCallback(
    (id: string) => {
      setMoodSpaces((prev) => removeMoodSpace(prev, id));
      showToast('Removed space', 'info');
    },
    [showToast]
  );

  const handleItemShared = useCallback((itemId: string) => {
    setRows((prev) =>
      prev.map((row) =>
        row.item.id === itemId
          ? {
              ...row,
              item: {
                ...row.item,
                share_count: (row.item.share_count ?? 0) + 1,
              },
            }
          : row
      )
    );
  }, []);

  const handleDeleteItem = useCallback(
    async (item: ItemCard) => {
      if (!isOnline) {
        showToast('Connect online to delete items from your vault', 'error');
        return;
      }
      try {
        await deleteItem(item.id);
        setRows((prev) => prev.filter((row) => row.item.id !== item.id));
        setTotalResults((prev) => Math.max(0, prev - 1));
        setSimilarSource((prev) => (prev && prev.id === item.id ? null : prev));
        if (cachedItemIds.has(item.id)) {
          await unpinItemFromPocket(item.id);
        }
        showToast('Deleted from Mehfil', 'info');
      } catch {
        showToast('Could not delete item', 'error');
      }
    },
    [isOnline, cachedItemIds, unpinItemFromPocket, showToast]
  );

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
            await Promise.all([
              toggleFavorite(item.id, true),
              togglePinOffline(item.id, true),
            ]);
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
  const remainingCount = Math.max(0, totalResults - rows.length);
  const canLoadMore =
    !usingOfflineFallback && isOnline && sortMode !== 'random' && remainingCount > 0;

  return (
    <div className="min-h-dvh text-[#F2ECE1]">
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
          onPendingShareAdded={() => void refreshPocketState()}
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
                  inputRef={vaultSearchInputRef}
                  sortMode={sortMode}
                  onSortChange={handleSortChange}
                  onSurprise={handleSurprise}
                  isSurpriseActive={sortMode === 'random'}
                  canPinSpace={canPinSpace}
                  isCurrentSpacePinned={Boolean(activeSpace)}
                  onPinSpace={handlePinSpace}
                  moodSpaces={moodSpaces}
                  activeSpaceId={activeSpace?.id ?? null}
                  onSelectSpace={handleSelectSpace}
                  onRemoveSpace={handleRemoveSpace}
                />

                <div className="mx-auto max-w-5xl space-y-3.5 px-3 pt-3 sm:px-4">
                  {xrayEnabled && searchResponse && (
                    <XRayQueryBanner response={searchResponse} />
                  )}

                  {usingOfflineFallback && (
                    <div className="rounded-xl border border-[#4ECDC4]/30 bg-[#101B1A] px-3.5 py-2 text-xs text-[#D1F5F2]">
                      {vaultCacheCount > pocketItems.length
                        ? `Host offline — searching ${vaultCacheCount} synced vault items (${vaultReadyShareCount} ready to share).`
                        : 'Showing cached Pocket Deck items (offline Hinglish search active).'}
                    </div>
                  )}

                  {!usingOfflineFallback &&
                    isOnline &&
                    pendingTrendingCount > 0 &&
                    !trendingBannerDismissed && (
                      <div
                        data-testid="vault-trending-banner"
                        className="flex items-center justify-between gap-2 rounded-xl border border-[#E5A952]/30 bg-[#E5A952]/10 px-3.5 py-2 text-xs text-[#F2ECE1]"
                      >
                        <button
                          type="button"
                          onClick={() => setActiveTab('import')}
                          className="flex min-w-0 flex-1 items-center gap-2 text-left hover:text-[#E5A952]"
                        >
                          <Flame className="h-3.5 w-3.5 shrink-0 text-[#E5A952]" aria-hidden="true" />
                          <span className="truncate">
                            {pendingTrendingCount} weekly trending drop
                            {pendingTrendingCount === 1 ? '' : 's'} ready
                          </span>
                          <span className="shrink-0 font-semibold text-[#E5A952]">Review →</span>
                        </button>
                        <button
                          type="button"
                          aria-label="Dismiss weekly trending drop notice"
                          onClick={() => setTrendingBannerDismissed(true)}
                          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[#A69D90] hover:bg-[#1F1C18] hover:text-[#F2ECE1]"
                        >
                          <X className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    )}

                  {isSearching && rows.length === 0 ? (
                    <div className="flex items-center justify-center gap-2 py-16 text-sm text-[#A69D90]">
                      <Loader2 className="h-5 w-5 animate-spin text-[#E5A952]" aria-hidden="true" />
                      <span>Searching Mehfil…</span>
                    </div>
                  ) : rows.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-[#292520] bg-[#161412]/60 p-8 text-center">
                      <p className="text-sm font-medium text-[#F2ECE1]">No matching items found</p>
                      <p className="mt-1 text-xs text-[#A69D90]">
                        Try another Hinglish mood, switch filter chips, or capture something new
                        with +.
                      </p>
                    </div>
                  ) : (
                    <>
                      <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 lg:grid-cols-3">
                        {rows.map(({ item, xray }) => (
                          <MediaCard
                            key={item.id}
                            item={item}
                            xray={xray}
                            xrayEnabled={xrayEnabled}
                            isCachedOffline={cachedItemIds.has(item.id)}
                            isCachingOffline={cachingItemIds.has(item.id)}
                            isOnline={isOnline}
                            blobVersion={blobVersion}
                            onToggleFavorite={(it) => void handleToggleFavorite(it)}
                            onOpenSimilar={setSimilarSource}
                            onShared={handleItemShared}
                            onDelete={(it) => void handleDeleteItem(it)}
                          />
                        ))}
                      </div>

                      {canLoadMore && (
                        <div className="flex justify-center pt-2">
                          <button
                            type="button"
                            disabled={isLoadingMore}
                            onClick={() => void handleLoadMore()}
                            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-full border border-[#292520] bg-[#161412] px-6 text-xs font-semibold text-[#F2ECE1] transition-colors hover:border-[#E5A952]/55 hover:text-[#E5A952] disabled:opacity-60"
                          >
                            {isLoadingMore && (
                              <Loader2 className="h-3.5 w-3.5 animate-spin text-[#E5A952]" aria-hidden="true" />
                            )}
                            <span>
                              {isLoadingMore
                                ? 'Loading more…'
                                : `Load more (${remainingCount} remaining)`}
                            </span>
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </div>
              </div>
            )}

            {activeTab === 'pocket' && (
              <PocketDeckView
                onToggleFavorite={(it) => void handleToggleFavorite(it)}
                onOpenSimilar={setSimilarSource}
                onShared={handleItemShared}
                onDelete={(it) => void handleDeleteItem(it)}
              />
            )}

            {activeTab === 'import' && (
              <ImportQueueView onTrendingCountChange={setPendingTrendingCount} />
            )}
          </main>

          <MoreLikeThisDrawer
            sourceItem={similarSource}
            onClose={() => setSimilarSource(null)}
            cachedItemIds={cachedItemIds}
            cachingItemIds={cachingItemIds}
            blobVersion={blobVersion}
            isOnline={isOnline}
            onToggleFavorite={(it) => void handleToggleFavorite(it)}
            onSelectSource={setSimilarSource}
            onShared={handleItemShared}
            onDelete={(it) => void handleDeleteItem(it)}
          />

          {/* Compact 3-Tab Mobile Bottom Nav */}
          <nav
            aria-label="Primary navigation"
            className="bottom-nav-safe fixed inset-x-0 bottom-0 z-30 border-t border-[#292520] bg-[#161412]/94 backdrop-blur-md"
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
                    title={id === 'vault' && active ? 'Tap again to search' : undefined}
                    onClick={() => {
                      if (id === 'vault' && activeTab === 'vault') {
                        void scrollToTopAndFocus(vaultSearchInputRef.current);
                      } else {
                        setActiveTab(id);
                      }
                    }}
                    className={`flex min-h-[54px] flex-col items-center justify-center gap-0.5 text-[11px] font-semibold transition-all active:scale-[0.96] ${
                      active ? 'text-[#E5A952]' : 'text-[#A69D90] hover:text-[#F2ECE1]'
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
