export type ScriptKind = 'urdu' | 'devanagari' | 'latin';

export interface ScriptMeta {
  script: ScriptKind;
  dir: 'rtl' | 'ltr';
  lang: 'ur' | 'hi' | 'en';
}

const URDU_ARABIC_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/;
const DEVANAGARI_RE = /[\u0900-\u097F]/;

/**
 * Detects whether text is primarily Urdu/Nastaliq (RTL), Devanagari Hindi (LTR), or Latin/Hinglish (LTR).
 */
export function detectScript(text: string): ScriptMeta {
  if (!text) {
    return { script: 'latin', dir: 'ltr', lang: 'en' };
  }
  if (URDU_ARABIC_RE.test(text)) {
    return { script: 'urdu', dir: 'rtl', lang: 'ur' };
  }
  if (DEVANAGARI_RE.test(text)) {
    return { script: 'devanagari', dir: 'ltr', lang: 'hi' };
  }
  return { script: 'latin', dir: 'ltr', lang: 'en' };
}

/**
 * Formats millisecond durations (from ItemCard.duration_ms) into compact `m:ss` strings.
 */
export function formatDurationMs(durationMs: number | null | undefined): string {
  if (durationMs == null || !Number.isFinite(durationMs) || durationMs < 0) {
    return '0:00';
  }
  const totalSeconds = Math.round(durationMs / 1000);
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}
