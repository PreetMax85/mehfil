import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, CloudOff, Loader2 } from 'lucide-react';
import { ingestShare } from '../lib/api';
import { addPendingShare } from '../lib/pocketDeckDb';
import { extractFirstUrl } from '../lib/shareTargetHandler';

interface ShareTargetViewProps {
  searchParams: URLSearchParams;
  onOpenVault: () => void;
  onOpenQueue: () => void;
  onPendingShareAdded?: () => void;
}

type ShareViewStatus = 'processing' | 'queued' | 'offline_queued' | 'error';

export function ShareTargetView({
  searchParams,
  onOpenVault,
  onOpenQueue,
  onPendingShareAdded,
}: ShareTargetViewProps) {
  const initialStatusParam = searchParams.get('status');
  const sharedUrl = searchParams.get('url') ?? '';
  const sharedText = searchParams.get('text') ?? '';
  const sharedTitle = searchParams.get('title') ?? '';
  const deduplicated = searchParams.get('deduplicated') === '1';
  const reason = searchParams.get('reason') ?? searchParams.get('code');

  const hasDirectGetPayload =
    !initialStatusParam && Boolean(sharedUrl.trim() || sharedText.trim() || sharedTitle.trim());

  const [status, setStatus] = useState<ShareViewStatus>(() => {
    if (initialStatusParam === 'queued') return 'queued';
    if (initialStatusParam === 'offline_queued') return 'offline_queued';
    if (initialStatusParam === 'error') return 'error';
    if (hasDirectGetPayload) return 'processing';
    return 'error';
  });

  // Support GET /share-target?url=...&text=...&title=... fallback (desktop/manual testing)
  useEffect(() => {
    if (!hasDirectGetPayload) return;
    let cancelled = false;

    const effectiveUrl = extractFirstUrl(sharedUrl, sharedText, sharedTitle);
    const formData = new FormData();
    if (sharedTitle) formData.append('title', sharedTitle);
    if (sharedText) formData.append('text', sharedText);
    if (effectiveUrl) formData.append('url', effectiveUrl);

    void ingestShare(formData)
      .then(() => {
        if (!cancelled) setStatus('queued');
      })
      .catch(async () => {
        try {
          await addPendingShare({
            title: sharedTitle,
            text: sharedText,
            url: effectiveUrl,
            files: [],
            created_at: new Date().toISOString(),
          });
          onPendingShareAdded?.();
          if (!cancelled) setStatus('offline_queued');
        } catch {
          if (!cancelled) setStatus('error');
        }
      });

    return () => {
      cancelled = true;
    };
  }, [hasDirectGetPayload, sharedTitle, sharedText, sharedUrl]);

  return (
    <main className="mx-auto flex min-h-[75dvh] max-w-md flex-col items-center justify-center px-4 py-8">
      <div
        data-testid="share-target-card"
        className="card-surface w-full rounded-2xl border border-[#292520] bg-[#161412] p-6 text-center shadow-xl"
      >
        {status === 'processing' && (
          <>
            <Loader2
              className="mx-auto h-10 w-10 animate-spin text-[#E5A952]"
              aria-hidden="true"
            />
            <h1 className="mt-4 text-lg font-bold text-[#F2ECE1]">Saving to Mehfil…</h1>
            <p className="mt-1 text-xs text-[#A69D90]">
              Zero tagging required — queueing automatically.
            </p>
          </>
        )}

        {status === 'queued' && (
          <>
            <CheckCircle2 className="mx-auto h-10 w-10 text-[#E5A952]" aria-hidden="true" />
            <h1 className="mt-4 text-lg font-bold text-[#F2ECE1]">
              {deduplicated ? 'Already in Mehfil' : 'Queued in Mehfil'}
            </h1>
            <p className="mt-1 text-xs text-[#A69D90]">
              Captured with zero tagging. AI enrichment & embeddings are running in the background.
            </p>
          </>
        )}

        {status === 'offline_queued' && (
          <>
            <CloudOff className="mx-auto h-10 w-10 text-[#4ECDC4]" aria-hidden="true" />
            <h1 className="mt-4 text-lg font-bold text-[#F2ECE1]">Saved offline</h1>
            <p className="mt-1 text-xs text-[#A69D90]">
              Stored safely in Pocket Deck — will auto-queue to Mehfil as soon as you reconnect.
            </p>
          </>
        )}

        {status === 'error' && (
          <>
            <AlertTriangle className="mx-auto h-10 w-10 text-[#E07A5F]" aria-hidden="true" />
            <h1 className="mt-4 text-lg font-bold text-[#F2ECE1]">Could not capture share</h1>
            <p className="mt-1 text-xs text-[#A69D90]">
              {reason
                ? `Share payload rejected (${reason}). Try sharing a link, text, or media file.`
                : 'No shareable URL, text, or media file was detected.'}
            </p>
          </>
        )}

        <div className="mt-6 flex flex-col gap-2 sm:flex-row">
          <button
            type="button"
            onClick={onOpenVault}
            className="min-h-[48px] flex-1 rounded-xl bg-[#E5A952] px-4 text-sm font-semibold text-[#0E0D0C] transition-all hover:bg-[#D4943A] active:scale-[0.98]"
          >
            Open Vault
          </button>
          <button
            type="button"
            onClick={onOpenQueue}
            className="min-h-[48px] flex-1 rounded-xl border border-[#292520] bg-[#1F1C18] px-4 text-sm font-semibold text-[#F2ECE1] transition-all hover:border-[#3A342D] active:scale-[0.98]"
          >
            View Queue
          </button>
        </div>
      </div>
    </main>
  );
}
