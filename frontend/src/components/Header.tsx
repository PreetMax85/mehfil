import { Database, Plus, WifiOff, RefreshCw } from 'lucide-react';

interface HeaderProps {
  isOnline: boolean;
  isSyncing: boolean;
  pocketReadyCount: number;
  pendingShareCount: number;
  xrayEnabled: boolean;
  onToggleXray: () => void;
  onQuickCapture: () => void;
  onGoHome: () => void;
}

export function Header({
  isOnline,
  isSyncing,
  pocketReadyCount,
  pendingShareCount,
  xrayEnabled,
  onToggleXray,
  onQuickCapture,
  onGoHome,
}: HeaderProps) {
  return (
    <header className="sticky top-0 z-30 h-[52px] border-b border-[#2A2622] bg-[#0E0D0C]/95 backdrop-blur-md">
      <div className="mx-auto flex h-full max-w-5xl items-center justify-between gap-2 px-3 sm:px-4">
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={onGoHome}
            className="flex min-h-[44px] items-center gap-2 rounded-lg pr-1 text-left focus-visible:outline-2 focus-visible:outline-[#F59E0B]"
            aria-label="Mehfil Home"
          >
            <span
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[#F59E0B]/40 bg-[#181614] text-sm font-bold text-[#F59E0B]"
              aria-hidden="true"
            >
              M
            </span>
            <span className="truncate text-base font-bold tracking-tight text-[#F4EFE6]">
              Mehfil
            </span>
          </button>

          {!isOnline && (
            <span
              data-testid="offline-status-pill"
              className="inline-flex items-center gap-1.5 rounded-full border border-[#2DD4BF]/35 bg-[#132423] px-2.5 py-1 text-xs font-medium text-[#2DD4BF]"
            >
              <WifiOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate">
                Offline • Pocket Deck ({pocketReadyCount} ready)
              </span>
            </span>
          )}

          {isOnline && (isSyncing || pendingShareCount > 0) && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[#F59E0B]/30 bg-[#F59E0B]/10 px-2.5 py-1 text-xs font-medium text-[#F59E0B]">
              <RefreshCw
                className={`h-3 w-3 shrink-0 ${isSyncing ? 'animate-spin' : ''}`}
                aria-hidden="true"
              />
              <span>
                {isSyncing
                  ? 'Syncing…'
                  : `${pendingShareCount} queued`}
              </span>
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <button
            type="button"
            onClick={onToggleXray}
            aria-pressed={xrayEnabled}
            aria-label="Toggle DB X-Ray Inspector"
            className={`inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-1.5 rounded-full border px-3 text-xs font-semibold transition-colors ${
              xrayEnabled
                ? 'border-[#2DD4BF]/60 bg-[#2DD4BF]/15 text-[#2DD4BF]'
                : 'border-[#2A2622] bg-[#181614] text-[#A8A095] hover:border-[#3A3530] hover:text-[#F4EFE6]'
            }`}
          >
            <Database className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>X-Ray</span>
          </button>

          <button
            type="button"
            onClick={onQuickCapture}
            aria-label="Quick Capture"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full border border-[#F59E0B]/40 bg-[#F59E0B]/15 text-[#F59E0B] transition-colors hover:bg-[#F59E0B]/25"
          >
            <Plus className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>
      </div>
    </header>
  );
}
