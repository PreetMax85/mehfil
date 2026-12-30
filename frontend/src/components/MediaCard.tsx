import { useEffect, useId, useRef, useState } from 'react';
import {
  CheckCircle2,
  Loader2,
  Music,
  Pause,
  Play,
  Share2,
  Sparkles,
  Star,
  Trash2,
  Volume2,
  VolumeX,
} from 'lucide-react';
import type { ItemCard, XRayBreakdown } from '../types/api';
import { resolveMediaUrl } from '../lib/api';
import { formatDurationMs } from '../lib/scriptDetect';
import { shareItem } from '../lib/share';
import { usePocketObjectUrl } from '../lib/usePocketObjectUrl';
import { useMediaPlayback } from '../context/MediaPlaybackContext';
import { useToast } from './ToastRegion';
import { ShayariBlock } from './ShayariBlock';

interface MediaCardProps {
  item: ItemCard;
  xray?: XRayBreakdown;
  xrayEnabled?: boolean;
  isCachedOffline?: boolean;
  isCachingOffline?: boolean;
  isOnline?: boolean;
  blobVersion?: number;
  onToggleFavorite: (item: ItemCard) => void;
  onOpenSimilar: (item: ItemCard) => void;
  onShared?: (itemId: string) => void;
  onDelete?: (item: ItemCard) => void;
  compact?: boolean;
}

export function MediaCard({
  item,
  xray,
  xrayEnabled = false,
  isCachedOffline = false,
  isCachingOffline = false,
  isOnline = true,
  blobVersion = 0,
  onToggleFavorite,
  onOpenSimilar,
  onShared,
  onDelete,
  compact = false,
}: MediaCardProps) {
  const { showToast } = useToast();
  const { registerPlayer, claimPlayback, releasePlayback } = useMediaPlayback();
  const instanceId = useId();
  const playerKey = `${item.id}:${instanceId}`;

  const rawMediaUrl = resolveMediaUrl(item);
  const resolvedMediaUrl = usePocketObjectUrl(item.id, rawMediaUrl, 'media', blobVersion);
  const resolvedThumbUrl = usePocketObjectUrl(
    item.id,
    item.thumbnail_url ?? rawMediaUrl,
    'thumb',
    blobVersion
  );

  const [isSharing, setIsSharing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const deleteTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (deleteTimerRef.current) clearTimeout(deleteTimerRef.current);
    };
  }, []);

  // Video state
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [videoPlaying, setVideoPlaying] = useState(false);
  const [videoMuted, setVideoMuted] = useState(false);

  // GIF viewport observer
  const gifVideoRef = useRef<HTMLVideoElement | null>(null);

  // Audio state
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [audioPlaying, setAudioPlaying] = useState(false);
  const [audioCurrentSec, setAudioCurrentSec] = useState(0);
  const [audioDurationSec, setAudioDurationSec] = useState(
    item.duration_ms ? item.duration_ms / 1000 : 0
  );

  // Register video player with single-active coordinator
  useEffect(() => {
    if (item.media_category !== 'video_clip') return;
    return registerPlayer(playerKey, () => {
      videoRef.current?.pause();
      setVideoPlaying(false);
    });
  }, [playerKey, item.media_category, registerPlayer]);

  // Register audio player with single-active coordinator
  useEffect(() => {
    if (item.media_category !== 'bgm_tune' && item.media_category !== 'voice_clip') return;
    return registerPlayer(playerKey, () => {
      audioRef.current?.pause();
      setAudioPlaying(false);
    });
  }, [playerKey, item.media_category, registerPlayer]);

  // IntersectionObserver for GIF video cards (threshold 0.4)
  useEffect(() => {
    if (item.media_category !== 'gif') return;
    const videoEl = gifVideoRef.current;
    if (!videoEl || typeof IntersectionObserver === 'undefined') return;

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting && entry.intersectionRatio >= 0.4) {
            void videoEl.play().catch(() => {});
          } else {
            videoEl.pause();
          }
        }
      },
      { threshold: 0.4 }
    );

    observer.observe(videoEl);
    return () => observer.disconnect();
  }, [item.media_category, resolvedMediaUrl]);

  const isAudioCard = item.media_category === 'bgm_tune' || item.media_category === 'voice_clip';
  const unavailableOffline =
    !isOnline && !isCachedOffline && (item.media_category === 'video_clip' || isAudioCard);

  const handleStartVideo = () => {
    if (unavailableOffline) {
      showToast('Host offline — star this clip when online to cache it', 'info');
      return;
    }
    claimPlayback(playerKey);
    setVideoPlaying(true);
    setTimeout(() => {
      const el = videoRef.current;
      if (el) {
        el.muted = videoMuted;
        void el.play().catch(() => {});
      }
    }, 0);
  };

  const handleToggleAudio = () => {
    if (unavailableOffline) {
      showToast('Host offline — star this clip when online to cache it', 'info');
      return;
    }
    const el = audioRef.current;
    if (!el) return;
    if (audioPlaying) {
      el.pause();
      setAudioPlaying(false);
      releasePlayback(playerKey);
    } else {
      claimPlayback(playerKey);
      setAudioPlaying(true);
      void el.play().catch(() => {
        setAudioPlaying(false);
      });
    }
  };

  const handleDeleteClick = () => {
    if (!onDelete) return;
    if (!confirmDelete) {
      setConfirmDelete(true);
      if (deleteTimerRef.current) clearTimeout(deleteTimerRef.current);
      deleteTimerRef.current = setTimeout(() => {
        setConfirmDelete(false);
        deleteTimerRef.current = null;
      }, 3000);
      return;
    }
    if (deleteTimerRef.current) {
      clearTimeout(deleteTimerRef.current);
      deleteTimerRef.current = null;
    }
    setConfirmDelete(false);
    onDelete(item);
  };

  const handleAudioSeek = (e: React.ChangeEvent<HTMLInputElement>) => {
    const nextSec = Number(e.target.value);
    setAudioCurrentSec(nextSec);
    if (audioRef.current) {
      audioRef.current.currentTime = nextSec;
    }
  };

  const handleShare = async () => {
    if (isSharing) return;
    setIsSharing(true);
    try {
      const outcome = await shareItem(item);
      if (outcome.status === 'cancelled') return;
      if (outcome.status !== 'error') {
        onShared?.(item.id);
      }
      if (outcome.message) {
        showToast(outcome.message, outcome.status === 'error' ? 'error' : 'success');
      }
    } finally {
      setIsSharing(false);
    }
  };

  // Anti-clutter: max 2 mood tags visible per card
  const visibleMoodTags = (item.mood_tags ?? []).slice(0, 2);
  const isGifVideo =
    item.media_category === 'gif' &&
    Boolean(item.mime_type?.startsWith('video/') || resolvedMediaUrl?.endsWith('.mp4'));
  const isPinned = item.is_favorite || item.is_pinned_offline;

  return (
    <article
      data-testid={`media-card-${item.id}`}
      className="card-surface flex flex-col overflow-hidden rounded-2xl border border-[#292520] bg-[#161412] transition-colors hover:border-[#3A342D]"
    >
      {/* Media Viewport */}
      <div className="p-2.5 pb-0">
        {item.media_category === 'shayari' && <ShayariBlock item={item} />}

        {(item.media_category === 'meme' || item.media_category === 'image') && (
          <div className="relative overflow-hidden rounded-xl bg-[#110F0D]">
            {resolvedMediaUrl ? (
              <img
                src={resolvedMediaUrl}
                alt={item.title}
                loading="lazy"
                decoding="async"
                className={`w-full object-contain ${compact ? 'max-h-[260px]' : 'max-h-[420px]'}`}
              />
            ) : (
              <div className="flex h-44 items-center justify-center text-xs text-[#A69D90]">
                Preview unavailable
              </div>
            )}
          </div>
        )}

        {item.media_category === 'gif' && (
          <div className="relative overflow-hidden rounded-xl bg-[#12100E]">
            <span className="pointer-events-none absolute left-2.5 top-2.5 z-10 rounded-md bg-[#0E0D0C]/80 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-[#E5A952] backdrop-blur-sm">
              GIF
            </span>
            {isGifVideo && resolvedMediaUrl ? (
              <video
                ref={gifVideoRef}
                src={resolvedMediaUrl}
                poster={resolvedThumbUrl ?? undefined}
                autoPlay
                loop
                muted
                playsInline
                preload="metadata"
                aria-label={item.title}
                className={`w-full object-contain ${compact ? 'max-h-[260px]' : 'max-h-[420px]'}`}
              />
            ) : resolvedMediaUrl ? (
              <img
                src={resolvedMediaUrl}
                alt={item.title}
                loading="lazy"
                decoding="async"
                className={`w-full object-contain ${compact ? 'max-h-[260px]' : 'max-h-[420px]'}`}
              />
            ) : (
              <div className="flex h-44 items-center justify-center text-xs text-[#A69D90]">
                GIF unavailable
              </div>
            )}
          </div>
        )}

        {item.media_category === 'video_clip' && (
          <div className="relative overflow-hidden rounded-xl bg-[#12100E]">
            {videoPlaying && resolvedMediaUrl ? (
              <div className="relative">
                <video
                  ref={videoRef}
                  src={resolvedMediaUrl}
                  poster={resolvedThumbUrl ?? undefined}
                  playsInline
                  controls
                  muted={videoMuted}
                  onPlay={() => claimPlayback(playerKey)}
                  onPause={() => releasePlayback(playerKey)}
                  onEnded={() => {
                    setVideoPlaying(false);
                    releasePlayback(playerKey);
                  }}
                  aria-label={item.title}
                  className={`w-full bg-black object-contain ${compact ? 'max-h-[260px]' : 'max-h-[420px]'}`}
                />
                <button
                  type="button"
                  onClick={() => {
                    const nextMuted = !videoMuted;
                    setVideoMuted(nextMuted);
                    if (videoRef.current) videoRef.current.muted = nextMuted;
                  }}
                  aria-label={videoMuted ? 'Unmute video' : 'Mute video'}
                  className="absolute right-2.5 top-2.5 flex min-h-[38px] min-w-[38px] items-center justify-center rounded-full bg-[#0E0D0C]/75 text-[#F2ECE1] backdrop-blur-sm"
                >
                  {videoMuted ? (
                    <VolumeX className="h-4 w-4" aria-hidden="true" />
                  ) : (
                    <Volume2 className="h-4 w-4" aria-hidden="true" />
                  )}
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={handleStartVideo}
                aria-label={
                  unavailableOffline
                    ? `${item.title} (host offline)`
                    : `Play video ${item.title}`
                }
                className="group relative block w-full overflow-hidden text-left"
              >
                {resolvedThumbUrl ? (
                  <img
                    src={resolvedThumbUrl}
                    alt={item.title}
                    loading="lazy"
                    decoding="async"
                    className={`w-full object-cover ${compact ? 'h-48' : 'max-h-[360px] min-h-[200px]'} ${unavailableOffline ? 'opacity-65' : ''}`}
                  />
                ) : (
                  <div className="flex h-48 w-full items-center justify-center bg-[#12100E] text-xs text-[#A69D90]">
                    {unavailableOffline ? 'Host offline · Star to cache' : 'Tap to play clip'}
                  </div>
                )}
                {unavailableOffline ? (
                  <span className="absolute inset-x-0 bottom-2.5 flex justify-center px-2">
                    <span className="rounded-full bg-[#0E0D0C]/85 px-2.5 py-1 text-[11px] font-medium text-[#E5A952] backdrop-blur-sm">
                      Host offline · Star to cache
                    </span>
                  </span>
                ) : (
                  <span className="absolute inset-0 flex items-center justify-center bg-black/30 transition-colors group-hover:bg-black/20">
                    <span className="flex h-14 w-14 items-center justify-center rounded-full bg-[#E5A952] text-[#0E0D0C] shadow-lg">
                      <Play className="ml-0.5 h-6 w-6 fill-current" aria-hidden="true" />
                    </span>
                  </span>
                )}
                {item.duration_ms != null && !unavailableOffline && (
                  <span className="absolute bottom-2.5 right-2.5 rounded-md bg-[#0E0D0C]/85 px-2 py-0.5 font-mono text-xs font-medium text-[#F2ECE1]">
                    {formatDurationMs(item.duration_ms)}
                  </span>
                )}
              </button>
            )}
          </div>
        )}

        {isAudioCard && (
          <div className="rounded-xl border border-[#292520] bg-[#12100E] p-3">
            <audio
              ref={audioRef}
              src={unavailableOffline ? undefined : (resolvedMediaUrl ?? undefined)}
              preload="metadata"
              onLoadedMetadata={(e) => {
                const dur = e.currentTarget.duration;
                if (Number.isFinite(dur) && dur > 0) setAudioDurationSec(dur);
              }}
              onTimeUpdate={(e) => setAudioCurrentSec(e.currentTarget.currentTime)}
              onEnded={() => {
                setAudioPlaying(false);
                setAudioCurrentSec(0);
                releasePlayback(playerKey);
              }}
            />
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={handleToggleAudio}
                aria-label={
                  unavailableOffline
                    ? `${item.title} (host offline)`
                    : audioPlaying
                      ? `Pause ${item.title}`
                      : `Play ${item.title}`
                }
                className={`flex min-h-[48px] min-w-[48px] shrink-0 items-center justify-center rounded-full transition-colors ${
                  unavailableOffline
                    ? 'bg-[#292520] text-[#8E8579]'
                    : 'bg-[#E5A952] text-[#0E0D0C] hover:bg-[#D4943A]'
                }`}
              >
                {audioPlaying ? (
                  <Pause className="h-5 w-5 fill-current" aria-hidden="true" />
                ) : (
                  <Play className="ml-0.5 h-5 w-5 fill-current" aria-hidden="true" />
                )}
              </button>

              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1 rounded-full bg-[#1F1C18] px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-[#E5A952]">
                    <Music className="h-3 w-3" aria-hidden="true" />
                    {item.media_category === 'voice_clip' ? 'Voice' : 'Tune'}
                  </span>
                  {unavailableOffline ? (
                    <span className="text-[11px] font-medium text-[#E5A952]">
                      Host offline · Star to cache
                    </span>
                  ) : (
                    <span className="font-mono text-[11px] text-[#A69D90]">
                      {formatDurationMs(audioCurrentSec * 1000)} /{' '}
                      {formatDurationMs(
                        audioDurationSec > 0 ? audioDurationSec * 1000 : item.duration_ms
                      )}
                    </span>
                  )}
                </div>
                <input
                  type="range"
                  min={0}
                  max={audioDurationSec > 0 ? audioDurationSec : 1}
                  step={0.1}
                  disabled={unavailableOffline}
                  value={Math.min(audioCurrentSec, audioDurationSec || 1)}
                  onChange={handleAudioSeek}
                  aria-label={`Seek ${item.title}`}
                  className="h-1.5 w-full cursor-pointer accent-[#E5A952] disabled:opacity-40"
                />
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Compact Metadata (full-width title + subtle 2-tap delete + max 2 mood chips) */}
      <div className="flex flex-col gap-1.5 px-3 pt-2.5">
        <div className="flex items-start justify-between gap-2">
          <h3 className="min-w-0 flex-1 line-clamp-2 text-sm font-semibold leading-snug text-[#F2ECE1]">
            {item.title}
          </h3>
          {onDelete && (
            <button
              type="button"
              onClick={handleDeleteClick}
              aria-label={confirmDelete ? `Confirm delete ${item.title}` : `Delete ${item.title}`}
              className={`inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold transition-colors ${
                confirmDelete
                  ? 'border border-[#E07A5F]/55 bg-[#E07A5F]/15 text-[#E07A5F]'
                  : 'text-[#8E8579] hover:bg-[#1F1C18] hover:text-[#E07A5F]'
              }`}
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              {confirmDelete && <span>Delete?</span>}
            </button>
          )}
        </div>
        {visibleMoodTags.length > 0 && (
          <div className="flex flex-wrap items-center gap-1" data-testid="card-mood-tags">
            {visibleMoodTags.map((tag) => (
              <span
                key={tag}
                className="rounded-full bg-[#1F1C18] px-2 py-0.5 text-[11px] text-[#A69D90]"
              >
                {tag}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Thumb Action Row (<= 3 primary controls, >=48px targets) */}
      <div className="mt-2.5 flex items-center gap-2 border-t border-[#292520]/80 px-2.5 py-2">
        <button
          type="button"
          onClick={() => void handleShare()}
          disabled={isSharing}
          aria-label={`Share ${item.title}`}
          className={`inline-flex min-h-[48px] flex-1 items-center justify-center gap-1.5 rounded-xl border px-3 text-sm font-semibold transition-all active:scale-[0.98] ${
            item.media_category === 'shayari'
              ? 'border-[#292520] bg-[#1F1C18] text-[#F2ECE1] hover:border-[#E5A952]/45'
              : 'border-[#E5A952]/35 bg-[#E5A952]/14 text-[#F3DFBE] hover:bg-[#E5A952]/22'
          }`}
        >
          {isSharing ? (
            <Loader2 className="h-4 w-4 animate-spin text-[#E5A952]" aria-hidden="true" />
          ) : (
            <Share2 className="h-4 w-4 text-[#E5A952]" aria-hidden="true" />
          )}
          <span className="tabular-nums">
            {item.share_count > 0 ? `Share · ${item.share_count}` : 'Share'}
          </span>
        </button>

        <button
          type="button"
          onClick={() => onOpenSimilar(item)}
          aria-label={`More like ${item.title}`}
          className="inline-flex min-h-[48px] items-center justify-center gap-1.5 rounded-xl border border-[#292520] bg-[#1F1C18] px-3 text-xs font-semibold text-[#F2ECE1] transition-all hover:border-[#3A342D] active:scale-[0.98]"
        >
          <Sparkles className="h-4 w-4 text-[#E5A952]" aria-hidden="true" />
          <span>Similar</span>
        </button>

        <button
          type="button"
          onClick={() => onToggleFavorite(item)}
          aria-pressed={isPinned}
          aria-label={isPinned ? `Unpin ${item.title} from favorites` : `Pin ${item.title} to Pocket Deck`}
          className={`relative inline-flex min-h-[48px] min-w-[48px] items-center justify-center rounded-xl border px-2.5 transition-all active:scale-[0.96] ${
            isPinned
              ? 'border-[#E5A952]/48 bg-[#E5A952]/14 text-[#E5A952]'
              : 'border-[#292520] bg-[#1F1C18] text-[#A69D90] hover:text-[#F2ECE1]'
          }`}
        >
          {isCachingOffline ? (
            <Loader2 className="h-4 w-4 animate-spin text-[#4ECDC4]" aria-hidden="true" />
          ) : (
            <Star className={`h-4 w-4 ${isPinned ? 'fill-current' : ''}`} aria-hidden="true" />
          )}
          {isCachedOffline && !isCachingOffline && (
            <CheckCircle2
              data-testid={`offline-ready-${item.id}`}
              aria-label="Offline Ready"
              className="absolute right-1 top-1 h-3 w-3 text-[#4ECDC4]"
            />
          )}
        </button>
      </div>

      {/* Per-card DB X-Ray Strip (OFF by default) */}
      {xrayEnabled && xray && <CardXRayStrip xray={xray} />}
    </article>
  );
}

function CardXRayStrip({ xray }: { xray: XRayBreakdown }) {
  const semPct = xray.semantic_score != null ? Math.min(100, Math.max(8, Math.round(xray.semantic_score * 100))) : 0;
  const ftsPct = xray.fts_score != null ? Math.min(100, Math.max(8, Math.round(xray.fts_score * 100))) : 0;
  const trgmPct = xray.trgm_score != null ? Math.min(100, Math.max(8, Math.round(xray.trgm_score * 100))) : 0;

  return (
    <div
      data-testid="card-xray-strip"
      className="border-t border-[#4ECDC4]/25 bg-[#0F1918] px-3 py-2 font-mono text-[11px] tabular-nums text-[#A69D90]"
    >
      <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
        <span className="font-semibold text-[#4ECDC4]">
          RRF: {xray.rrf_score.toFixed(4)}
        </span>
        <span>
          Sem:{' '}
          <strong className="text-[#F2ECE1]">
            {xray.semantic_rank != null
              ? `#${xray.semantic_rank} (${(xray.semantic_score ?? 0).toFixed(2)})`
              : '—'}
          </strong>
        </span>
        <span>
          FTS:{' '}
          <strong className="text-[#F2ECE1]">
            {xray.fts_rank != null
              ? `#${xray.fts_rank} (${(xray.fts_score ?? 0).toFixed(2)})`
              : '—'}
          </strong>
        </span>
        <span>
          Trgm:{' '}
          <strong className="text-[#F2ECE1]">
            {xray.trgm_rank != null
              ? `#${xray.trgm_rank} (${(xray.trgm_score ?? 0).toFixed(2)})`
              : '—'}
          </strong>
        </span>
      </div>

      <div className="mt-1.5 grid grid-cols-3 gap-1.5" aria-hidden="true">
        <div className="h-1 overflow-hidden rounded-full bg-[#1F1C18]">
          <div className="h-full bg-[#4ECDC4]" style={{ width: `${semPct}%` }} />
        </div>
        <div className="h-1 overflow-hidden rounded-full bg-[#1F1C18]">
          <div className="h-full bg-[#E5A952]" style={{ width: `${ftsPct}%` }} />
        </div>
        <div className="h-1 overflow-hidden rounded-full bg-[#1F1C18]">
          <div className="h-full bg-[#E07A5F]" style={{ width: `${trgmPct}%` }} />
        </div>
      </div>
    </div>
  );
}
