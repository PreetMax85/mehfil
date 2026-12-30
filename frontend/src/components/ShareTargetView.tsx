import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, CloudOff, Loader2 } from 'lucide-react';
import { ingestShare } from '../lib/api';
import { addPendingShare } from '../lib/pocketDeckDb';
import { extractFirstUrl } from '../lib/shareTargetHandler';

interface ShareTargetViewProps {
  searchParams: URLSearchParams;
  onOpenVault: () => void;
  onOpenQueue: () => void;
}

type ShareViewStatus = 'processing' | 'queued' | 'offline_queued' | 'error';

export function ShareTargetView({
  searchParams,
  onOpenVault,
  onOpenQueue,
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
        className="w-full rounded-2xl border border-[#2A2622] bg-[#181614] p-6 text-center shadow-xl"
      >
        {status === 'processing' && (
          <>
            <Loader2
              className="mx-auto h-10 w-10 animate-spin text-[#F59E0B]"
              aria-hidden="true"
            />
            <h1 className="mt-4 text-lg font-bold text-[#F4EFE6]">Saving to Mehfil…</h1>
            <p className="mt-1 text-xs text-[#A8A095]">
              Zero tagging required — queueing automatically.
            </p>
          </>
        )}

        {status === 'queued' && (
          <>
            <CheckCircle2 className="mx-auto h-10 w-10 text-[#F59E0B]" aria-hidden="true" />
            <h1 className="mt-4 text-lg font-bold text-[#F4EFE6]">
              {deduplicated ? 'Already in Mehfil' : 'Queued in Mehfil'}
            </h1>
            <p className="mt-1 text-xs text-[#A8A095]">
              Captured with zero tagging. AI enrichment & embeddings are running in the background.
            </p>
          </>
        )}

        {status === 'offline_queued' && (
          <>
            <CloudOff className="mx-auto h-10 w-10 text-[#2DD4BF]" aria-hidden="true" />
            <h1 className="mt-4 text-lg font-bold text-[#F4EFE6]">Saved offline</h1>
            <p className="mt-1 text-xs text-[#A8A095]">
              Stored safely in Pocket Deck — will auto-queue to Mehfil as soon as you reconnect.
            </p>
          </>
        )}

        {status === 'error' && (
          <>
            <AlertTriangle className="mx-auto h-10 w-10 text-[#F87171]" aria-hidden="true" />
            <h1 className="mt-4 text-lg font-bold text-[#F4EFE6]">Could not capture share</h1>
            <p className="mt-1 text-xs text-[#A8A095]">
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
            className="min-h-[48px] flex-1 rounded-xl bg-[#F59E0B] px-4 text-sm font-semibold text-[#0E0D0C] hover:bg-[#D97706]"
          >
            Open Vault
          </button>
          <button
            type="button"
            onClick={onOpenQueue}
            className="min-h-[48px] flex-1 rounded-xl border border-[#2A2622] bg-[#211E1B] px-4 text-sm font-semibold text-[#F4EFE6] hover:border-[#3A3530]"
          >
            View Queue
          </button>
        </div>
      </div>
    </main>
  );
}
