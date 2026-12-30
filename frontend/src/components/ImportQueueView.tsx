import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Archive,
  CheckCircle2,
  ClipboardPaste,
  Clock,
  FileUp,
  Flame,
  FolderSync,
  Link2,
  Loader2,
  Plus,
  Quote,
  RefreshCw,
  RotateCcw,
  UploadCloud,
  X,
  XCircle,
} from 'lucide-react';
import type {
  ExportImportResponse,
  ExportSourceOption,
  IngestJob,
  JobsResponse,
  JobStatus,
  TrendingDrop,
  WatchInboxScanResponse,
} from '../types/api';
import {
  cancelJob,
  dismissTrendingDrop,
  getJobs,
  getTrendingDrops,
  importExportBacklog,
  ingestText,
  ingestUpload,
  ingestUrl,
  keepTrendingDrop,
  refreshTrendingDrops,
  retryJob,
  scanWatchInbox,
} from '../lib/api';
import { useOffline } from '../context/OfflineContext';
import { useToast } from './ToastRegion';

type CaptureMode = 'url' | 'upload' | 'shayari';
type QueueFilter = 'all' | JobStatus;

const QUEUE_FILTERS: Array<{ key: QueueFilter; label: string }> = [
  { key: 'all', label: 'All' },
  { key: 'queued', label: 'Queued' },
  { key: 'running', label: 'Running' },
  { key: 'completed', label: 'Completed' },
  { key: 'failed', label: 'Failed' },
  { key: 'dead_letter', label: 'Dead Letter' },
  { key: 'cancelled', label: 'Cancelled' },
];

export interface ImportQueueViewProps {
  onTrendingCountChange?: (count: number) => void;
}

export function ImportQueueView({ onTrendingCountChange }: ImportQueueViewProps = {}) {
  const { isOnline, pendingShareCount, flushOfflineShares } = useOffline();
  const { showToast } = useToast();

  // Quick Capture state (zero mandatory tagging!)
  const [captureMode, setCaptureMode] = useState<CaptureMode>('url');
  const [urlInput, setUrlInput] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [shayariText, setShayariText] = useState('');
  const [shayariTitle, setShayariTitle] = useState('');
  const [captureSubmitting, setCaptureSubmitting] = useState(false);

  // Weekly Trending Drop state
  const [trendingDrops, setTrendingDrops] = useState<TrendingDrop[]>([]);
  const [trendingPendingCount, setTrendingPendingCount] = useState(0);
  const [trendingLoading, setTrendingLoading] = useState(false);
  const [trendingRefreshing, setTrendingRefreshing] = useState(false);
  const [mutatingDropId, setMutatingDropId] = useState<string | null>(null);

  // Watch Inbox & Export Backlog state
  const [scanningWatch, setScanningWatch] = useState(false);
  const [lastWatchScan, setLastWatchScan] = useState<WatchInboxScanResponse | null>(null);
  const [exportSource, setExportSource] = useState<ExportSourceOption>('auto');
  const [exportFile, setExportFile] = useState<File | null>(null);
  const [importingExport, setImportingExport] = useState(false);
  const [exportSummary, setExportSummary] = useState<ExportImportResponse | null>(null);

  // Live Queue state
  const [statusFilter, setStatusFilter] = useState<QueueFilter>('all');
  const [jobsData, setJobsData] = useState<JobsResponse | null>(null);
  const [jobsLoading, setJobsLoading] = useState(false);
  const [expandedErrorId, setExpandedErrorId] = useState<string | null>(null);
  const [mutatingJobId, setMutatingJobId] = useState<string | null>(null);

  const uploadInputRef = useRef<HTMLInputElement | null>(null);
  const exportInputRef = useRef<HTMLInputElement | null>(null);

  const loadTrending = useCallback(
    async (signal?: AbortSignal) => {
      if (!isOnline) return;
      setTrendingLoading(true);
      try {
        const res = await getTrendingDrops({ status: 'pending', limit: 12, signal });
        if (!signal?.aborted && Array.isArray(res?.drops)) {
          setTrendingDrops(res.drops);
          const count = typeof res.pending_count === 'number' ? res.pending_count : res.drops.length;
          setTrendingPendingCount(count);
          onTrendingCountChange?.(count);
        }
      } catch (err) {
        if (err instanceof Error && err.name === 'AbortError') return;
        // Gracefully ignore when offline or API returns error
      } finally {
        if (!signal?.aborted) setTrendingLoading(false);
      }
    },
    [isOnline, onTrendingCountChange]
  );

  const loadJobs = useCallback(
    async (silent = false, signal?: AbortSignal) => {
      if (!isOnline) return;
      if (!silent) setJobsLoading(true);
      try {
        const res = await getJobs({
          status: statusFilter === 'all' ? undefined : statusFilter,
          limit: 50,
          signal,
        });
        if (!signal?.aborted) {
          setJobsData(res);
        }
      } catch (err) {
        if (err instanceof Error && err.name === 'AbortError') return;
        // Offline or API error handled gracefully
      } finally {
        if (!silent && !signal?.aborted) setJobsLoading(false);
      }
    },
    [isOnline, statusFilter]
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadJobs(false, controller.signal);
    return () => controller.abort();
  }, [loadJobs]);

  useEffect(() => {
    const controller = new AbortController();
    void loadTrending(controller.signal);
    return () => controller.abort();
  }, [loadTrending]);

  // Auto-poll every 3s while active jobs exist (pauses when idle or offline)
  const activeCount =
    (jobsData?.counts_by_status?.queued ?? 0) + (jobsData?.counts_by_status?.running ?? 0);

  useEffect(() => {
    if (!isOnline || activeCount === 0) return;
    const id = setInterval(() => {
      void loadJobs(true);
    }, 3000);
    return () => clearInterval(id);
  }, [isOnline, activeCount, loadJobs]);

  const handlePasteClipboard = async () => {
    if (typeof navigator === 'undefined' || !navigator.clipboard?.readText) {
      showToast('Clipboard access unavailable — long-press to paste', 'info');
      return;
    }
    try {
      const raw = await navigator.clipboard.readText();
      const trimmed = raw.trim();
      if (!trimmed) {
        showToast('Clipboard is empty', 'info');
        return;
      }

      if (captureMode === 'url') {
        const urlMatch = trimmed.match(/https?:\/\/\S+/i);
        if (urlMatch) {
          const cleanedUrl = urlMatch[0].replace(/[),.;!?]+$/, '');
          setUrlInput(cleanedUrl);
          showToast('Pasted URL — ready to queue', 'success');
        } else {
          setCaptureMode('shayari');
          setShayariText(trimmed);
          showToast('Switched to Shayari & pasted', 'info');
        }
      } else if (captureMode === 'shayari') {
        if (/^https?:\/\/\S+$/i.test(trimmed)) {
          const cleanedUrl = trimmed.replace(/[),.;!?]+$/, '');
          setCaptureMode('url');
          setUrlInput(cleanedUrl);
          showToast('Switched to URL & pasted', 'info');
        } else {
          setShayariText(trimmed);
          showToast('Pasted shayari from clipboard', 'success');
        }
      }
    } catch {
      showToast('Clipboard access unavailable — long-press to paste', 'info');
    }
  };

  const handleQueueUrl = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = urlInput.trim();
    if (!trimmed) return;
    setCaptureSubmitting(true);
    try {
      const res = await ingestUrl({ url: trimmed });
      setUrlInput('');
      showToast(res.deduplicated ? 'Already in your vault' : 'Queued URL in Mehfil');
      void loadJobs(true);
    } catch {
      showToast('Could not queue URL', 'error');
    } finally {
      setCaptureSubmitting(false);
    }
  };

  const handleUploadFile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uploadFile) return;
    setCaptureSubmitting(true);
    try {
      const res = await ingestUpload(uploadFile);
      setUploadFile(null);
      if (uploadInputRef.current) uploadInputRef.current.value = '';
      showToast(res.deduplicated ? 'Exact duplicate already archived' : 'Uploaded to Mehfil');
      void loadJobs(true);
    } catch {
      showToast('Upload failed', 'error');
    } finally {
      setCaptureSubmitting(false);
    }
  };

  const handleSaveShayari = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = shayariText.trim();
    if (!trimmed) return;
    setCaptureSubmitting(true);
    try {
      await ingestText({
        text: trimmed,
        title: shayariTitle.trim() || undefined,
        media_category: 'shayari',
      });
      setShayariText('');
      setShayariTitle('');
      showToast('Saved shayari to Mehfil');
      void loadJobs(true);
    } catch {
      showToast('Could not save shayari', 'error');
    } finally {
      setCaptureSubmitting(false);
    }
  };

  const handleScanWatchInbox = async () => {
    setScanningWatch(true);
    try {
      const res = await scanWatchInbox();
      setLastWatchScan(res);
      showToast(`Watch scan complete: ${res.enqueued} queued (${res.duplicates_skipped} deduped)`);
      void loadJobs(true);
    } catch {
      showToast('Watch inbox scan failed', 'error');
    } finally {
      setScanningWatch(false);
    }
  };

  const handleExportUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!exportFile) return;
    setImportingExport(true);
    try {
      const res = await importExportBacklog(exportFile, exportSource);
      setExportSummary(res);
      setExportFile(null);
      if (exportInputRef.current) exportInputRef.current.value = '';
      showToast(`Imported ${res.enqueued} items from ${res.source_detected}`);
      void loadJobs(true);
    } catch {
      showToast('Export import failed', 'error');
    } finally {
      setImportingExport(false);
    }
  };

  const handleRetryJob = async (jobId: string) => {
    setMutatingJobId(jobId);
    try {
      await retryJob(jobId);
      showToast('Job re-queued');
      void loadJobs(true);
    } catch {
      showToast('Could not retry job', 'error');
    } finally {
      setMutatingJobId(null);
    }
  };

  const handleCancelJob = async (jobId: string) => {
    setMutatingJobId(jobId);
    try {
      await cancelJob(jobId);
      showToast('Job cancelled', 'info');
      void loadJobs(true);
    } catch {
      showToast('Could not cancel job', 'error');
    } finally {
      setMutatingJobId(null);
    }
  };

  const handleRefreshTrending = async () => {
    setTrendingRefreshing(true);
    try {
      const res = await refreshTrendingDrops();
      showToast(
        res.added > 0
          ? `Found ${res.added} new trending drop${res.added === 1 ? '' : 's'}`
          : 'Weekly drop is already up to date',
        res.added > 0 ? 'success' : 'info'
      );
      await loadTrending();
    } catch {
      showToast('Could not refresh trending drop', 'error');
    } finally {
      setTrendingRefreshing(false);
    }
  };

  const handleKeepDrop = async (dropId: string) => {
    setMutatingDropId(dropId);
    try {
      await keepTrendingDrop(dropId);
      setTrendingDrops((prev) => prev.filter((d) => d.id !== dropId));
      setTrendingPendingCount((prev) => {
        const next = Math.max(0, prev - 1);
        onTrendingCountChange?.(next);
        return next;
      });
      showToast('Queued for your Vault', 'success');
      void loadJobs(true);
    } catch {
      showToast('Could not queue trending drop', 'error');
    } finally {
      setMutatingDropId(null);
    }
  };

  const handleDismissDrop = async (dropId: string) => {
    setMutatingDropId(dropId);
    try {
      await dismissTrendingDrop(dropId);
      setTrendingDrops((prev) => prev.filter((d) => d.id !== dropId));
      setTrendingPendingCount((prev) => {
        const next = Math.max(0, prev - 1);
        onTrendingCountChange?.(next);
        return next;
      });
    } catch {
      showToast('Could not dismiss trending drop', 'error');
    } finally {
      setMutatingDropId(null);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-4 px-3 py-4 sm:px-4">
      {pendingShareCount > 0 && (
        <div
          data-testid="queue-pending-shares-banner"
          className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[#E5A952]/30 bg-[#E5A952]/10 px-4 py-2.5 text-xs text-[#E5A952]"
        >
          <span>
            {pendingShareCount} offline share{pendingShareCount === 1 ? '' : 's'} waiting to sync
          </span>
          {isOnline && (
            <button
              type="button"
              onClick={() => void flushOfflineShares()}
              className="inline-flex min-h-[36px] items-center gap-1 rounded-lg bg-[#E5A952] px-3 font-semibold text-[#0E0D0C]"
            >
              <UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Sync Now</span>
            </button>
          )}
        </div>
      )}

      {/* Card 1: Quick Capture (Zero Mandatory Tagging) */}
      <section
        aria-label="Quick Capture"
        className="rounded-2xl border border-[#292520] bg-[#161412] p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-bold text-[#F2ECE1]">Quick Capture</h2>
            <p className="text-xs text-[#A69D90]">
              Zero mandatory tagging — Gemini enriches mood, script, and embeddings automatically.
            </p>
          </div>
          <div
            role="tablist"
            aria-label="Capture type"
            className="inline-flex rounded-full border border-[#292520] bg-[#0E0D0C] p-1"
          >
            {(
              [
                { id: 'url', label: 'URL', icon: Link2 },
                { id: 'upload', label: 'File', icon: FileUp },
                { id: 'shayari', label: 'Shayari', icon: Quote },
              ] as const
            ).map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={captureMode === id}
                onClick={() => setCaptureMode(id)}
                className={`inline-flex min-h-[38px] items-center gap-1.5 rounded-full px-3 text-xs font-semibold transition-colors ${
                  captureMode === id
                    ? 'bg-[#E5A952] text-[#0E0D0C]'
                    : 'text-[#A69D90] hover:text-[#F2ECE1]'
                }`}
              >
                <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{label}</span>
              </button>
            ))}
          </div>
        </div>

        <div className="mt-3">
          {captureMode === 'url' && (
            <form onSubmit={(e) => void handleQueueUrl(e)} className="flex flex-col gap-2 sm:flex-row">
              <input
                type="url"
                required
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
                placeholder="Paste Reel, Reddit, YouTube, or image URL..."
                aria-label="Media URL"
                className="min-h-[48px] flex-1 rounded-xl border border-[#292520] bg-[#12100E] px-3.5 text-sm text-[#F2ECE1] placeholder:text-[#A69D90] focus:border-[#E5A952]/75 focus:outline-none"
              />
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => void handlePasteClipboard()}
                  aria-label="Paste from clipboard"
                  className="inline-flex min-h-[48px] shrink-0 items-center justify-center gap-1.5 rounded-xl border border-[#292520] bg-[#1F1C18] px-3.5 text-xs font-semibold text-[#F2ECE1] transition-all hover:border-[#E5A952]/45 active:scale-[0.97]"
                >
                  <ClipboardPaste className="h-4 w-4 text-[#E5A952]" aria-hidden="true" />
                  <span>Paste</span>
                </button>
                <button
                  type="submit"
                  disabled={captureSubmitting || !isOnline}
                  className="inline-flex min-h-[48px] flex-1 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-[#E5A952] px-5 text-sm font-semibold text-[#0E0D0C] transition-all hover:bg-[#D4943A] active:scale-[0.98] disabled:bg-[#292520] disabled:text-[#8E8579] sm:flex-none"
                >
                  {captureSubmitting ? (
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  ) : (
                    <Link2 className="h-4 w-4" aria-hidden="true" />
                  )}
                  <span>Queue URL</span>
                </button>
              </div>
            </form>
          )}

          {captureMode === 'upload' && (
            <form onSubmit={(e) => void handleUploadFile(e)} className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <input
                ref={uploadInputRef}
                type="file"
                accept="image/*,video/*,audio/*"
                aria-label="Upload media file"
                onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                className="min-h-[48px] flex-1 rounded-xl border border-dashed border-[#292520] bg-[#12100E] px-3 py-2.5 text-xs text-[#F2ECE1] file:mr-3 file:rounded-lg file:border-0 file:bg-[#1F1C18] file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-[#E5A952]"
              />
              <button
                type="submit"
                disabled={!uploadFile || captureSubmitting || !isOnline}
                className="inline-flex min-h-[48px] shrink-0 items-center justify-center gap-1.5 rounded-xl bg-[#E5A952] px-5 text-sm font-semibold text-[#0E0D0C] transition-all hover:bg-[#D4943A] active:scale-[0.98] disabled:bg-[#292520] disabled:text-[#8E8579]"
              >
                <FileUp className="h-4 w-4" aria-hidden="true" />
                <span>Upload</span>
              </button>
            </form>
          )}

          {captureMode === 'shayari' && (
            <form onSubmit={(e) => void handleSaveShayari(e)} className="space-y-2.5">
              <input
                type="text"
                value={shayariTitle}
                onChange={(e) => setShayariTitle(e.target.value)}
                placeholder="Optional title (auto-generated if left blank)"
                aria-label="Optional shayari title"
                className="min-h-[44px] w-full rounded-xl border border-[#292520] bg-[#12100E] px-3.5 text-sm text-[#F2ECE1] placeholder:text-[#A69D90] focus:border-[#E5A952]/75 focus:outline-none"
              />
              <textarea
                required
                rows={3}
                value={shayariText}
                onChange={(e) => setShayariText(e.target.value)}
                placeholder="Paste Hindi (Devanagari), Urdu (Nastaliq), or Hinglish shayari..."
                aria-label="Shayari text"
                className="w-full rounded-xl border border-[#292520] bg-[#12100E] p-3 text-sm text-[#F2ECE1] placeholder:text-[#A69D90] focus:border-[#E5A952]/75 focus:outline-none"
              />
              <div className="flex flex-col gap-2 sm:flex-row">
                <button
                  type="button"
                  onClick={() => void handlePasteClipboard()}
                  aria-label="Paste from clipboard"
                  className="inline-flex min-h-[48px] shrink-0 items-center justify-center gap-1.5 rounded-xl border border-[#292520] bg-[#1F1C18] px-4 text-xs font-semibold text-[#F2ECE1] transition-all hover:border-[#E5A952]/45 active:scale-[0.97]"
                >
                  <ClipboardPaste className="h-4 w-4 text-[#E5A952]" aria-hidden="true" />
                  <span>Paste</span>
                </button>
                <button
                  type="submit"
                  disabled={captureSubmitting || !isOnline}
                  className="inline-flex min-h-[48px] w-full items-center justify-center gap-1.5 rounded-xl bg-[#E5A952] px-5 text-sm font-semibold text-[#0E0D0C] transition-all hover:bg-[#D4943A] active:scale-[0.98] disabled:bg-[#292520] disabled:text-[#8E8579] sm:w-auto"
                >
                  <Quote className="h-4 w-4" aria-hidden="true" />
                  <span>Save Shayari</span>
                </button>
              </div>
            </form>
          )}
        </div>
      </section>

      {/* Card 1.5: Weekly Trending Drop (Staging Inbox — Keep / Skip) */}
      <section
        aria-label="Weekly Trending Drop"
        className="rounded-2xl border border-[#292520] bg-[#161412] p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-1.5 text-sm font-bold text-[#F2ECE1]">
              <Flame className="h-4 w-4 text-[#E5A952]" aria-hidden="true" />
              <span>Weekly Trending Drop</span>
              {trendingPendingCount > 0 && (
                <span className="rounded-full bg-[#E5A952]/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-[#E5A952]">
                  {trendingPendingCount}
                </span>
              )}
            </h2>
            <p className="mt-0.5 text-xs text-[#A69D90]">
              Curated weekly memes &amp; clips — nothing enters your Vault unless you tap Keep.
            </p>
          </div>
          <button
            type="button"
            disabled={!isOnline || trendingRefreshing}
            onClick={() => void handleRefreshTrending()}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl border border-[#E5A952]/40 bg-[#E5A952]/10 px-3 text-xs font-semibold text-[#E5A952] hover:bg-[#E5A952]/20 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${trendingRefreshing ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            <span>Refresh Drop</span>
          </button>
        </div>

        <div className="mt-3">
          {trendingLoading && trendingDrops.length === 0 ? (
            <p className="rounded-xl bg-[#12100E] p-3 text-center text-xs text-[#A69D90]">
              Checking weekly drops…
            </p>
          ) : trendingDrops.length === 0 ? (
            <p className="rounded-xl bg-[#12100E] p-3 text-center text-xs text-[#A69D90]">
              {isOnline
                ? 'No pending drops right now — tap Refresh Drop to fetch this week’s memes.'
                : 'Connect online to review weekly trending drops.'}
            </p>
          ) : (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {trendingDrops.slice(0, 6).map((drop) => {
                const safePreview =
                  drop.preview_url && drop.preview_url.startsWith('https://')
                    ? drop.preview_url
                    : null;
                const isBusy = mutatingDropId === drop.id;
                return (
                  <div
                    key={drop.id}
                    data-testid={`trending-drop-${drop.id}`}
                    className="flex items-center gap-3 rounded-xl border border-[#292520] bg-[#12100E] p-2.5"
                  >
                    {safePreview && (
                      <img
                        src={safePreview}
                        alt={drop.title}
                        loading="lazy"
                        decoding="async"
                        className="h-14 w-14 shrink-0 rounded-lg bg-[#1F1C18] object-cover"
                      />
                    )}
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="rounded bg-[#1F1C18] px-1.5 py-0.5 font-mono text-[10px] text-[#4ECDC4]">
                          {drop.source_label}
                        </span>
                        <span className="text-[10px] uppercase tracking-wider text-[#8E8579]">
                          {drop.media_category.replace('_', ' ')}
                        </span>
                      </div>
                      <p className="line-clamp-2 text-xs font-medium text-[#F2ECE1]">
                        {drop.title}
                      </p>
                    </div>
                    <div className="flex shrink-0 flex-col gap-1.5 sm:flex-row">
                      <button
                        type="button"
                        disabled={isBusy || !isOnline}
                        onClick={() => void handleKeepDrop(drop.id)}
                        aria-label={`Keep ${drop.title}`}
                        className="inline-flex min-h-[36px] items-center justify-center gap-1 rounded-lg bg-[#E5A952] px-2.5 text-xs font-semibold text-[#0E0D0C] hover:bg-[#D4943A] disabled:opacity-50"
                      >
                        <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Keep</span>
                      </button>
                      <button
                        type="button"
                        disabled={isBusy || !isOnline}
                        onClick={() => void handleDismissDrop(drop.id)}
                        aria-label={`Skip ${drop.title}`}
                        className="inline-flex min-h-[36px] items-center justify-center gap-1 rounded-lg border border-[#292520] bg-[#1F1C18] px-2.5 text-xs font-semibold text-[#A69D90] hover:text-[#E07A5F] disabled:opacity-50"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Skip</span>
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </section>

      {/* Card 2: Watch Inbox & Official Export Backlog Importer */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section
          aria-label="Watch Inbox"
          className="rounded-2xl border border-[#292520] bg-[#161412] p-4"
        >
          <div className="flex items-start justify-between gap-2">
            <div>
              <h2 className="flex items-center gap-1.5 text-sm font-bold text-[#F2ECE1]">
                <FolderSync className="h-4 w-4 text-[#4ECDC4]" aria-hidden="true" />
                <span>Watch Inbox (Syncthing)</span>
              </h2>
              <p className="mt-0.5 font-mono text-[11px] text-[#A69D90]">
                {jobsData?.watch_inbox?.dir || './watch_inbox'}
              </p>
            </div>
            <button
              type="button"
              disabled={scanningWatch || !isOnline}
              onClick={() => void handleScanWatchInbox()}
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-xl border border-[#4ECDC4]/40 bg-[#4ECDC4]/10 px-3 text-xs font-semibold text-[#4ECDC4] hover:bg-[#4ECDC4]/20 disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${scanningWatch ? 'animate-spin' : ''}`}
                aria-hidden="true"
              />
              <span>Scan Now</span>
            </button>
          </div>

          <div className="mt-3 grid grid-cols-3 gap-2 text-center">
            <div className="rounded-xl bg-[#12100E] p-2">
              <div className="font-mono text-sm font-bold text-[#F2ECE1]">
                {jobsData?.watch_inbox?.pending_files ?? 0}
              </div>
              <div className="text-[11px] text-[#A69D90]">Pending</div>
            </div>
            <div className="rounded-xl bg-[#12100E] p-2">
              <div className="font-mono text-sm font-bold text-[#4ECDC4]">
                {jobsData?.watch_inbox?.processed_total ?? 0}
              </div>
              <div className="text-[11px] text-[#A69D90]">Processed</div>
            </div>
            <div className="rounded-xl bg-[#12100E] p-2">
              <div className="truncate font-mono text-[11px] font-semibold text-[#F2ECE1]">
                {jobsData?.watch_inbox?.last_scan_at
                  ? new Date(jobsData.watch_inbox.last_scan_at).toLocaleTimeString([], {
                      hour: '2-digit',
                      minute: '2-digit',
                    })
                  : 'Never'}
              </div>
              <div className="text-[11px] text-[#A69D90]">Last Scan</div>
            </div>
          </div>

          {lastWatchScan && (
            <p className="mt-2.5 rounded-lg bg-[#101B1A] px-3 py-1.5 font-mono text-[11px] text-[#D1F5F2]">
              Scanned: {lastWatchScan.scanned} · Enqueued: {lastWatchScan.enqueued} · Deduped:{' '}
              {lastWatchScan.duplicates_skipped} · Ignored: {lastWatchScan.ignored}
            </p>
          )}
        </section>

        <section
          aria-label="Official Export Backlog Importer"
          className="rounded-2xl border border-[#292520] bg-[#161412] p-4"
        >
          <h2 className="flex items-center gap-1.5 text-sm font-bold text-[#F2ECE1]">
            <Archive className="h-4 w-4 text-[#E5A952]" aria-hidden="true" />
            <span>Instagram JSON & Reddit CSV Backlog</span>
          </h2>
          <p className="mt-0.5 text-xs text-[#A69D90]">
            Upload <code>saved_posts.json</code>, <code>liked_posts.json</code>,{' '}
            <code>saved_posts.csv</code>, or export <code>.zip</code>.
          </p>

          <form onSubmit={(e) => void handleExportUpload(e)} className="mt-3 space-y-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <label className="text-xs text-[#A69D90]" htmlFor="export-source-select">
                Source:
              </label>
              <select
                id="export-source-select"
                value={exportSource}
                onChange={(e) => setExportSource(e.target.value as ExportSourceOption)}
                className="min-h-[40px] rounded-lg border border-[#292520] bg-[#12100E] px-2.5 text-xs text-[#F2ECE1]"
              >
                <option value="auto">Auto-detect</option>
                <option value="instagram">Instagram JSON</option>
                <option value="reddit">Reddit CSV</option>
              </select>
            </div>

            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                ref={exportInputRef}
                type="file"
                accept=".json,.csv,.zip"
                aria-label="Export backlog file"
                onChange={(e) => setExportFile(e.target.files?.[0] ?? null)}
                className="min-h-[44px] flex-1 rounded-xl border border-dashed border-[#292520] bg-[#12100E] px-3 py-2 text-xs text-[#F2ECE1] file:mr-2 file:rounded-lg file:border-0 file:bg-[#1F1C18] file:px-2.5 file:py-1 file:text-xs file:font-semibold file:text-[#E5A952]"
              />
              <button
                type="submit"
                disabled={!exportFile || importingExport || !isOnline}
                className="inline-flex min-h-[44px] shrink-0 items-center justify-center gap-1.5 rounded-xl bg-[#E5A952] px-4 text-xs font-semibold text-[#0E0D0C] hover:bg-[#D4943A] disabled:bg-[#292520] disabled:text-[#8E8579]"
              >
                {importingExport ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Archive className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>Import Backlog</span>
              </button>
            </div>
          </form>

          {exportSummary && (
            <div
              data-testid="export-import-summary"
              className="mt-3 rounded-xl border border-[#4ECDC4]/30 bg-[#101B1A] p-2.5 font-mono text-[11px] text-[#D1F5F2]"
            >
              <div>Source: {exportSummary.source_detected}</div>
              <div>
                Parsed: {exportSummary.parsed_total} | Enqueued: {exportSummary.enqueued} |
                Duplicates Skipped: {exportSummary.duplicates_skipped} | Invalid:{' '}
                {exportSummary.invalid_skipped}
              </div>
            </div>
          )}
        </section>
      </div>

      {/* Card 3: Live Ingest Queue Status */}
      <section
        aria-label="Live Ingest Queue"
        className="rounded-2xl border border-[#292520] bg-[#161412] p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold text-[#F2ECE1]">Live Ingest Queue</h2>
          <button
            type="button"
            onClick={() => void loadJobs(false)}
            disabled={!isOnline || jobsLoading}
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl border border-[#292520] bg-[#1F1C18] px-3 text-xs font-semibold text-[#F2ECE1]"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${jobsLoading ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            <span>Refresh</span>
          </button>
        </div>

        <div
          role="group"
          aria-label="Queue status filters"
          className="no-scrollbar mt-3 flex items-center gap-1.5 overflow-x-auto pb-1 pr-6 [mask-image:linear-gradient(to_right,black_calc(100%-24px),transparent)]"
        >
          {QUEUE_FILTERS.map((f) => {
            const count =
              f.key === 'all'
                ? Object.values(jobsData?.counts_by_status ?? {}).reduce((a, b) => a + b, 0)
                : (jobsData?.counts_by_status?.[f.key] ?? 0);
            const active = statusFilter === f.key;
            return (
              <button
                key={f.key}
                type="button"
                aria-pressed={active}
                onClick={() => setStatusFilter(f.key)}
                className={`min-h-[38px] shrink-0 rounded-full border px-3 text-xs font-semibold transition-colors ${
                  active
                    ? 'border-[#E5A952] bg-[#E5A952] text-[#0E0D0C]'
                    : 'border-[#292520] bg-[#12100E] text-[#A69D90] hover:text-[#F2ECE1]'
                }`}
              >
                {f.label} ({count})
              </button>
            );
          })}
        </div>

        <div className="mt-3 space-y-2">
          {!jobsData || jobsData.jobs.length === 0 ? (
            <p className="rounded-xl bg-[#12100E] p-4 text-center text-xs text-[#A69D90]">
              {isOnline
                ? 'No ingest jobs in this filter.'
                : 'Queue status will refresh automatically when back online.'}
            </p>
          ) : (
            jobsData.jobs.map((job) => (
              <JobRow
                key={job.id}
                job={job}
                isMutating={mutatingJobId === job.id}
                errorExpanded={expandedErrorId === job.id}
                onToggleError={() =>
                  setExpandedErrorId((prev) => (prev === job.id ? null : job.id))
                }
                onRetry={() => void handleRetryJob(job.id)}
                onCancel={() => void handleCancelJob(job.id)}
              />
            ))
          )}
        </div>
      </section>
    </div>
  );
}

function JobRow({
  job,
  isMutating,
  errorExpanded,
  onToggleError,
  onRetry,
  onCancel,
}: {
  job: IngestJob;
  isMutating: boolean;
  errorExpanded: boolean;
  onToggleError: () => void;
  onRetry: () => void;
  onCancel: () => void;
}) {
  const canRetry =
    job.status === 'failed' || job.status === 'dead_letter' || job.status === 'cancelled';
  const canCancel = job.status === 'queued' || job.status === 'failed';

  const statusTone: Record<JobStatus, string> = {
    queued: 'bg-[#E5A952]/15 text-[#E5A952]',
    running: 'bg-[#4ECDC4]/15 text-[#4ECDC4]',
    completed: 'bg-emerald-500/15 text-emerald-300',
    failed: 'bg-[#E07A5F]/15 text-[#E07A5F]',
    dead_letter: 'bg-[#E07A5F]/25 text-[#F7C5B8]',
    cancelled: 'bg-[#292520] text-[#A69D90]',
  };

  return (
    <div
      data-testid={`job-row-${job.id}`}
      className="rounded-xl border border-[#292520] bg-[#12100E] p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${statusTone[job.status]}`}
            >
              {job.status === 'completed' ? (
                <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              ) : job.status === 'queued' || job.status === 'running' ? (
                <Clock className="h-3 w-3" aria-hidden="true" />
              ) : (
                <XCircle className="h-3 w-3" aria-hidden="true" />
              )}
              <span>{job.status}</span>
            </span>
            <span className="rounded bg-[#1F1C18] px-1.5 py-0.5 font-mono text-[10px] text-[#A69D90]">
              {job.source_channel}
            </span>
            <span className="font-mono text-[10px] text-[#A69D90]">
              {job.attempts}/{job.max_attempts} tries
            </span>
            {job.status === 'queued' &&
              job.run_after &&
              new Date(job.run_after).getTime() > Date.now() + 5000 && (
                <span className="rounded bg-[#E5A952]/10 px-1.5 py-0.5 font-mono text-[10px] text-[#E5A952]">
                  Scheduled{' '}
                  {new Date(job.run_after).toLocaleTimeString([], {
                    hour: '2-digit',
                    minute: '2-digit',
                  })}
                </span>
              )}
          </div>

          <p className="truncate text-xs text-[#F2ECE1]">
            {job.source_url || String(job.payload?.filename ?? job.job_type)}
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {canRetry && (
            <button
              type="button"
              disabled={isMutating}
              onClick={onRetry}
              className="inline-flex min-h-[40px] items-center gap-1 rounded-lg border border-[#E5A952]/40 bg-[#E5A952]/15 px-3 text-xs font-semibold text-[#E5A952] hover:bg-[#E5A952]/25"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Retry</span>
            </button>
          )}
          {canCancel && (
            <button
              type="button"
              disabled={isMutating}
              onClick={onCancel}
              className="inline-flex min-h-[40px] items-center gap-1 rounded-lg border border-[#292520] bg-[#1F1C18] px-3 text-xs font-semibold text-[#A69D90] hover:text-[#E07A5F]"
            >
              <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Cancel</span>
            </button>
          )}
        </div>
      </div>

      {job.last_error && (
        <div className="mt-2">
          <button
            type="button"
            onClick={onToggleError}
            className="text-left font-mono text-[11px] text-[#E07A5F] hover:underline"
          >
            {errorExpanded
              ? job.last_error
              : `${job.last_error.slice(0, 96)}${job.last_error.length > 96 ? '…' : ''}`}
          </button>
        </div>
      )}
    </div>
  );
}
