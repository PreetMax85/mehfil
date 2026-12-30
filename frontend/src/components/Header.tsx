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
    <header className="sticky top-0 z-30 h-[54px] border-b border-[#292520] bg-[#0E0D0C]/92 backdrop-blur-md">
      <div className="mx-auto flex h-full max-w-5xl items-center justify-between gap-2 px-3 sm:px-4">
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={onGoHome}
            className="flex min-h-[44px] items-center gap-2.5 rounded-lg pr-1 text-left transition-transform active:scale-[0.98] focus-visible:outline-2 focus-visible:outline-[#E5A952]"
            aria-label="Mehfil Home"
          >
            <span
              className="font-editorial flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[#E5A952]/35 bg-[#161412] text-base font-medium text-[#E5A952]"
              aria-hidden="true"
            >
              M
            </span>
            <span className="font-editorial truncate text-[1.35rem] font-medium leading-none tracking-[-0.01em] text-[#F2ECE1]">
              Mehfil
            </span>
          </button>

          {!isOnline && (
            <span
              data-testid="offline-status-pill"
              className="inline-flex items-center gap-1.5 rounded-full border border-[#4ECDC4]/35 bg-[#112221] px-2.5 py-1 text-xs font-medium text-[#4ECDC4]"
            >
              <WifiOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate">
                Offline • Pocket Deck ({pocketReadyCount} ready)
              </span>
            </span>
          )}

          {isOnline && (isSyncing || pendingShareCount > 0) && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[#E5A952]/30 bg-[#E5A952]/10 px-2.5 py-1 text-xs font-medium text-[#E5A952]">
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
            className={`inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-1.5 rounded-full border px-3 text-xs font-semibold transition-all active:scale-[0.98] ${
              xrayEnabled
                ? 'border-[#4ECDC4]/55 bg-[#4ECDC4]/14 text-[#4ECDC4]'
                : 'border-[#292520] bg-[#161412] text-[#A69D90] hover:border-[#3A342D] hover:text-[#F2ECE1]'
            }`}
          >
            <Database className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>X-Ray</span>
          </button>

          <button
            type="button"
            onClick={onQuickCapture}
            aria-label="Quick Capture"
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full border border-[#E5A952]/38 bg-[#E5A952]/12 text-[#E5A952] transition-all hover:bg-[#E5A952]/20 active:scale-[0.96]"
          >
            <Plus className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>
      </div>
    </header>
  );
}
