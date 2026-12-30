import { useEffect, useId, useRef, useState } from 'react';
import { ArrowLeft, BookmarkPlus, Check, ExternalLink, Loader2, Sparkles, WifiOff, X } from 'lucide-react';
import type {
  DiscoverSimilarResponse,
  ExternalGiphyItem,
  ItemCard,
  SimilarItemEntry,
} from '../types/api';
import { discoverSimilarItems, getSimilarItems, ingestUrl } from '../lib/api';
import { MediaCard } from './MediaCard';
import { useToast } from './ToastRegion';

type DrawerTab = 'vault' | 'discover';

interface MoreLikeThisDrawerProps {
  sourceItem: ItemCard | null;
  onClose: () => void;
  cachedItemIds: Set<string>;
  cachingItemIds: Set<string>;
  blobVersion: number;
  isOnline?: boolean;
  onToggleFavorite: (item: ItemCard) => void;
  onSelectSource: (item: ItemCard) => void;
  onShared?: (itemId: string) => void;
  onDelete?: (item: ItemCard) => void;
}

export function MoreLikeThisDrawer({
  sourceItem,
  onClose,
  cachedItemIds,
  cachingItemIds,
  blobVersion,
  isOnline = true,
  onToggleFavorite,
  onSelectSource,
  onShared,
  onDelete,
}: MoreLikeThisDrawerProps) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const { showToast } = useToast();

  const [tab, setTab] = useState<DrawerTab>('vault');
  const [historyStack, setHistoryStack] = useState<ItemCard[]>([]);
  const [vaultLoading, setVaultLoading] = useState(false);
  const [vaultLatencyMs, setVaultLatencyMs] = useState<number | null>(null);
  const [vaultItems, setVaultItems] = useState<SimilarItemEntry[]>([]);
  const [vaultError, setVaultError] = useState<string | null>(null);

  const [discoverLoading, setDiscoverLoading] = useState(false);
  const [discoverData, setDiscoverData] = useState<DiscoverSimilarResponse | null>(null);
  const [discoverError, setDiscoverError] = useState<string | null>(null);
  const [savingGiphyIds, setSavingGiphyIds] = useState<Set<string>>(() => new Set());
  const [savedGiphyIds, setSavedGiphyIds] = useState<Set<string>>(() => new Set());

  // Open/close native <dialog> via showModal() / close()
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (sourceItem) {
      setTab('vault');
      setDiscoverData(null);
      setDiscoverError(null);
      setSavedGiphyIds(new Set());
      if (!dialog.open) {
        dialog.showModal();
      }
    } else {
      setHistoryStack([]);
      if (dialog.open) {
        dialog.close();
      }
    }
  }, [sourceItem]);

  // Fallback light-dismiss for browsers without native `closedby="any"` (Modern Web Guidance)
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const handleNativeClose = () => {
      onClose();
    };
    dialog.addEventListener('close', handleNativeClose);

    const hasNativeClosedBy =
      typeof HTMLDialogElement !== 'undefined' && 'closedBy' in HTMLDialogElement.prototype;

    const handleBackdropClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const insideContent =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!insideContent) {
        dialog.close();
      }
    };

    if (!hasNativeClosedBy) {
      dialog.addEventListener('click', handleBackdropClick);
    }

    return () => {
      dialog.removeEventListener('close', handleNativeClose);
      if (!hasNativeClosedBy) {
        dialog.removeEventListener('click', handleBackdropClick);
      }
    };
  }, [onClose]);

  // Fetch Vault pgvector similar items
  useEffect(() => {
    if (!sourceItem) return;
    if (!isOnline) {
      setVaultLoading(false);
      setVaultItems([]);
      setVaultError(null);
      return;
    }
    const controller = new AbortController();
    setVaultLoading(true);
    setVaultError(null);

    void getSimilarItems(sourceItem.id, 8, controller.signal)
      .then((res) => {
        setVaultItems(res.items);
        setVaultLatencyMs(res.sql_latency_ms);
      })
      .catch((err) => {
        if (err instanceof Error && err.name === 'AbortError') return;
        setVaultItems([]);
        setVaultError('Could not load similar items right now.');
      })
      .finally(() => {
        if (!controller.signal.aborted) setVaultLoading(false);
      });

    return () => controller.abort();
  }, [sourceItem, isOnline]);

  // Fetch Discover (Giphy + internal pgvector fallback) when Discover tab selected
  useEffect(() => {
    if (!sourceItem || tab !== 'discover' || !isOnline) return;
    if (discoverData) return;

    const controller = new AbortController();
    setDiscoverLoading(true);
    setDiscoverError(null);

    void discoverSimilarItems(sourceItem.id, 8, controller.signal)
      .then((res) => {
        setDiscoverData(res);
      })
      .catch((err) => {
        if (err instanceof Error && err.name === 'AbortError') return;
        setDiscoverError('Could not load discovery results.');
      })
      .finally(() => {
        if (!controller.signal.aborted) setDiscoverLoading(false);
      });

    return () => controller.abort();
  }, [sourceItem, tab, discoverData, isOnline]);

  const handleDrillSimilar = (nextItem: ItemCard) => {
    if (sourceItem) {
      setHistoryStack((prev) => [...prev, sourceItem]);
    }
    onSelectSource(nextItem);
  };

  const handleGoBack = () => {
    if (historyStack.length === 0) return;
    const prevItem = historyStack[historyStack.length - 1];
    setHistoryStack((prev) => prev.slice(0, -1));
    onSelectSource(prevItem);
  };

  const handleSaveExternalGiphy = async (ext: ExternalGiphyItem) => {
    const targetUrl = ext.mp4_url || ext.gif_url || ext.source_url;
    if (!targetUrl) return;
    setSavingGiphyIds((prev) => new Set(prev).add(ext.giphy_id));
    try {
      await ingestUrl({ url: targetUrl, user_note: ext.title });
      setSavedGiphyIds((prev) => new Set(prev).add(ext.giphy_id));
      showToast('Queued GIF in Mehfil!');
    } catch {
      showToast('Failed to queue GIF', 'error');
    } finally {
      setSavingGiphyIds((prev) => {
        const next = new Set(prev);
        next.delete(ext.giphy_id);
        return next;
      });
    }
  };

  const handleToggleFavoriteLocal = (target: ItemCard) => {
    const nextFav = !(target.is_favorite || target.is_pinned_offline);
    setVaultItems((prev) =>
      prev.map((entry) =>
        entry.item.id === target.id
          ? {
              ...entry,
              item: {
                ...entry.item,
                is_favorite: nextFav,
                is_pinned_offline: nextFav,
              },
            }
          : entry
      )
    );
    setDiscoverData((prev) =>
      prev
        ? {
            ...prev,
            internal_items: prev.internal_items.map((entry) =>
              entry.item.id === target.id
                ? {
                    ...entry,
                    item: {
                      ...entry.item,
                      is_favorite: nextFav,
                      is_pinned_offline: nextFav,
                    },
                  }
                : entry
            ),
          }
        : prev
    );
    onToggleFavorite(target);
  };

  const handleDeleteLocal = (target: ItemCard) => {
    setVaultItems((prev) => prev.filter((entry) => entry.item.id !== target.id));
    setDiscoverData((prev) =>
      prev
        ? {
            ...prev,
            internal_items: prev.internal_items.filter((entry) => entry.item.id !== target.id),
          }
        : prev
    );
    onDelete?.(target);
  };

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: 'any' } as Record<string, string>)}
      aria-labelledby={titleId}
      data-testid="more-like-this-dialog"
      className="fixed inset-x-0 bottom-0 m-0 mt-auto max-h-[84dvh] w-full max-w-2xl rounded-t-2xl border border-[#292520] bg-[#161412] p-0 text-[#F2ECE1] shadow-2xl sm:inset-0 sm:m-auto sm:rounded-2xl"
    >
      {sourceItem && (
        <div className="flex max-h-[84dvh] flex-col">
          {/* Drawer Header */}
          <div className="flex items-center justify-between gap-3 border-b border-[#292520] px-4 py-3">
            <div className="flex min-w-0 items-center gap-2">
              {historyStack.length > 0 && (
                <button
                  type="button"
                  onClick={handleGoBack}
                  aria-label="Back to previous item"
                  className="flex min-h-[40px] min-w-[40px] shrink-0 items-center justify-center rounded-full border border-[#292520] bg-[#1F1C18] text-[#E5A952] hover:bg-[#292520]"
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
              <div className="min-w-0">
                <h2
                  id={titleId}
                  className="flex items-center gap-1.5 text-base font-bold text-[#F2ECE1]"
                >
                  <Sparkles className="h-4 w-4 shrink-0 text-[#E5A952]" aria-hidden="true" />
                  <span>More Like This</span>
                </h2>
                <p className="truncate text-xs text-[#A69D90]">Based on: {sourceItem.title}</p>
              </div>
            </div>

            <button
              type="button"
              onClick={() => dialogRef.current?.close()}
              aria-label="Close More Like This drawer"
              className="flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-full border border-[#292520] bg-[#1F1C18] text-[#A69D90] hover:text-[#F2ECE1]"
            >
              <X className="h-5 w-5" aria-hidden="true" />
            </button>
          </div>

          {/* Segmented Tabs */}
          <div className="flex items-center justify-between gap-2 border-b border-[#292520]/70 px-4 py-2.5">
            <div
              role="tablist"
              aria-label="Similarity source"
              className="inline-flex rounded-full border border-[#292520] bg-[#0E0D0C] p-1"
            >
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'vault'}
                onClick={() => setTab('vault')}
                className={`min-h-[38px] rounded-full px-3.5 text-xs font-semibold transition-colors ${
                  tab === 'vault'
                    ? 'bg-[#E5A952] text-[#0E0D0C]'
                    : 'text-[#A69D90] hover:text-[#F2ECE1]'
                }`}
              >
                In Your Vault
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'discover'}
                onClick={() => setTab('discover')}
                className={`min-h-[38px] rounded-full px-3.5 text-xs font-semibold transition-colors ${
                  tab === 'discover'
                    ? 'bg-[#E5A952] text-[#0E0D0C]'
                    : 'text-[#A69D90] hover:text-[#F2ECE1]'
                }`}
              >
                Discover (Giphy)
              </button>
            </div>

            {isOnline && tab === 'vault' && vaultLatencyMs != null && (
              <span className="font-mono text-[11px] text-[#4ECDC4]">
                pgvector {vaultLatencyMs.toFixed(1)} ms
              </span>
            )}
          </div>

          {/* Scrollable Results */}
          <div className="flex-1 overflow-y-auto p-4">
            {!isOnline && (
              <div
                data-testid="similar-offline-notice"
                className="flex items-center gap-2.5 rounded-xl border border-[#4ECDC4]/30 bg-[#101B1A] p-4 text-xs text-[#D1F5F2]"
              >
                <WifiOff className="h-4 w-4 shrink-0 text-[#4ECDC4]" aria-hidden="true" />
                <span>
                  More Like This requires an online connection to query pgvector or Giphy.
                </span>
              </div>
            )}

            {isOnline && tab === 'vault' && (
              <div className="space-y-3">
                {vaultLoading && (
                  <div className="flex items-center justify-center gap-2 py-10 text-sm text-[#A69D90]">
                    <Loader2 className="h-4 w-4 animate-spin text-[#E5A952]" aria-hidden="true" />
                    <span>Finding closest pgvector matches…</span>
                  </div>
                )}

                {!vaultLoading && vaultError && (
                  <p className="rounded-xl border border-[#292520] bg-[#1F1C18] p-4 text-sm text-[#A69D90]">
                    {vaultError}
                  </p>
                )}

                {!vaultLoading && !vaultError && vaultItems.length === 0 && (
                  <p className="rounded-xl border border-[#292520] bg-[#1F1C18] p-4 text-sm text-[#A69D90]">
                    No similar items in your vault yet.
                  </p>
                )}

                {!vaultLoading && vaultItems.length > 0 && (
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {vaultItems.map(({ item, similarity }) => (
                      <div key={item.id} className="space-y-1.5">
                        <div className="flex items-center justify-between px-1">
                          <span className="rounded-full bg-[#4ECDC4]/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-[#4ECDC4]">
                            {Math.round(similarity * 100)}% match
                          </span>
                        </div>
                        <MediaCard
                          item={item}
                          compact
                          isCachedOffline={cachedItemIds.has(item.id)}
                          isCachingOffline={cachingItemIds.has(item.id)}
                          blobVersion={blobVersion}
                          onToggleFavorite={handleToggleFavoriteLocal}
                          onOpenSimilar={handleDrillSimilar}
                          onShared={onShared}
                          onDelete={onDelete ? handleDeleteLocal : undefined}
                        />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {isOnline && tab === 'discover' && (
              <div className="space-y-3">
                {discoverLoading && (
                  <div className="flex items-center justify-center gap-2 py-10 text-sm text-[#A69D90]">
                    <Loader2 className="h-4 w-4 animate-spin text-[#E5A952]" aria-hidden="true" />
                    <span>Searching discovery matches…</span>
                  </div>
                )}

                {!discoverLoading && discoverError && (
                  <p className="rounded-xl border border-[#292520] bg-[#1F1C18] p-4 text-sm text-[#A69D90]">
                    {discoverError}
                  </p>
                )}

                {!discoverLoading && discoverData && (
                  <>
                    {!discoverData.giphy_enabled && (
                      <div
                        data-testid="giphy-fallback-note"
                        className="rounded-xl border border-[#4ECDC4]/30 bg-[#101B1A] px-3.5 py-2.5 text-xs text-[#D1F5F2]"
                      >
                        {discoverData.fallback_reason ||
                          'Giphy API key not configured — showing vault pgvector matches'}
                      </div>
                    )}

                    {discoverData.giphy_enabled && discoverData.external_items.length > 0 && (
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        {discoverData.external_items.map((ext) => {
                          const isSaving = savingGiphyIds.has(ext.giphy_id);
                          const isSaved = savedGiphyIds.has(ext.giphy_id);
                          return (
                            <div
                              key={ext.giphy_id}
                              className="overflow-hidden rounded-xl border border-[#292520] bg-[#12100E]"
                            >
                              <img
                                src={ext.preview_url}
                                alt={ext.title}
                                loading="lazy"
                                className="h-44 w-full bg-[#0E0D0C] object-contain"
                              />
                              <div className="space-y-2 p-2.5">
                                <p className="truncate text-xs font-semibold text-[#F2ECE1]">
                                  {ext.title}
                                </p>
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    disabled={isSaving || isSaved}
                                    onClick={() => void handleSaveExternalGiphy(ext)}
                                    className="inline-flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-lg bg-[#E5A952] px-3 text-xs font-semibold text-[#0E0D0C] hover:bg-[#D4943A] disabled:opacity-70"
                                  >
                                    {isSaving ? (
                                      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                                    ) : isSaved ? (
                                      <Check className="h-3.5 w-3.5" aria-hidden="true" />
                                    ) : (
                                      <BookmarkPlus className="h-3.5 w-3.5" aria-hidden="true" />
                                    )}
                                    <span>{isSaved ? 'Saved to Mehfil' : 'Save to Mehfil'}</span>
                                  </button>
                                  <a
                                    href={ext.source_url}
                                    target="_blank"
                                    rel="noreferrer"
                                    aria-label={`Open ${ext.title} on Giphy`}
                                    className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg border border-[#292520] bg-[#1F1C18] text-[#A69D90] hover:text-[#F2ECE1]"
                                  >
                                    <ExternalLink className="h-4 w-4" aria-hidden="true" />
                                  </a>
                                </div>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {(!discoverData.giphy_enabled || discoverData.external_items.length === 0) &&
                      discoverData.internal_items.length > 0 && (
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          {discoverData.internal_items.map(({ item, similarity }) => (
                            <div key={item.id} className="space-y-1.5">
                              <span className="inline-block rounded-full bg-[#4ECDC4]/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-[#4ECDC4]">
                                {Math.round(similarity * 100)}% match
                              </span>
                              <MediaCard
                                item={item}
                                compact
                                isCachedOffline={cachedItemIds.has(item.id)}
                                isCachingOffline={cachingItemIds.has(item.id)}
                                blobVersion={blobVersion}
                                onToggleFavorite={handleToggleFavoriteLocal}
                                onOpenSimilar={handleDrillSimilar}
                                onShared={onShared}
                                onDelete={onDelete ? handleDeleteLocal : undefined}
                              />
                            </div>
                          ))}
                        </div>
                      )}

                    {discoverData.giphy_enabled &&
                      discoverData.external_items.length === 0 &&
                      discoverData.internal_items.length === 0 && (
                        <p className="rounded-xl border border-[#292520] bg-[#1F1C18] p-4 text-sm text-[#A69D90]">
                          No discovery matches found for this item yet.
                        </p>
                      )}
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </dialog>
  );
}
