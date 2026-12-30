import type { FilterChipKey, VaultSortMode } from '../types/api';

export const MOOD_SPACES_STORAGE_KEY = 'mehfil_mood_spaces';
export const MAX_MOOD_SPACES = 12;

export interface MoodSpace {
  id: string;
  label: string;
  query: string;
  chip: FilterChipKey;
  sort: VaultSortMode;
}

const CHIP_LABELS: Record<FilterChipKey, string> = {
  all: 'All',
  memes: 'Memes',
  gifs: 'GIFs',
  shayaris: 'Shayaris',
  videos: 'Videos',
  tunes: 'Tunes',
  favorites: 'Favorites',
};

export function buildMoodSpaceLabel(
  query: string,
  chip: FilterChipKey,
  sort: VaultSortMode
): string {
  const parts: string[] = [];
  const trimmed = query.trim();
  if (trimmed) {
    parts.push(trimmed.length > 22 ? `${trimmed.slice(0, 21)}…` : trimmed);
  }
  if (chip !== 'all') {
    parts.push(CHIP_LABELS[chip]);
  }
  if (sort === 'most_shared') {
    parts.push('Top Shared');
  } else if (sort === 'random') {
    parts.push('Shuffle');
  }
  return parts.length > 0 ? parts.join(' · ') : 'All Vault';
}

export function isSameMoodSpace(
  a: Pick<MoodSpace, 'query' | 'chip' | 'sort'>,
  b: Pick<MoodSpace, 'query' | 'chip' | 'sort'>
): boolean {
  return (
    a.query.trim().toLowerCase() === b.query.trim().toLowerCase() &&
    a.chip === b.chip &&
    a.sort === b.sort
  );
}

export function loadMoodSpaces(): MoodSpace[] {
  try {
    const raw = window.localStorage.getItem(MOOD_SPACES_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (entry): entry is MoodSpace =>
          Boolean(entry) &&
          typeof entry === 'object' &&
          typeof (entry as MoodSpace).id === 'string' &&
          typeof (entry as MoodSpace).label === 'string' &&
          typeof (entry as MoodSpace).query === 'string' &&
          typeof (entry as MoodSpace).chip === 'string' &&
          typeof (entry as MoodSpace).sort === 'string'
      )
      .slice(0, MAX_MOOD_SPACES);
  } catch {
    return [];
  }
}

export function saveMoodSpaces(spaces: MoodSpace[]): void {
  try {
    window.localStorage.setItem(MOOD_SPACES_STORAGE_KEY, JSON.stringify(spaces));
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

export function addMoodSpace(
  existing: MoodSpace[],
  draft: { query: string; chip: FilterChipKey; sort: VaultSortMode; label?: string }
): { spaces: MoodSpace[]; added: MoodSpace | null } {
  const cleanQuery = draft.query.trim();
  const normalizedDraft = {
    query: cleanQuery,
    chip: draft.chip,
    sort: draft.sort,
  };

  if (!cleanQuery && draft.chip === 'all' && draft.sort === 'recent') {
    return { spaces: existing, added: null };
  }

  if (existing.some((space) => isSameMoodSpace(space, normalizedDraft))) {
    return { spaces: existing, added: null };
  }

  const label = draft.label?.trim() || buildMoodSpaceLabel(cleanQuery, draft.chip, draft.sort);
  const added: MoodSpace = {
    id: `space-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    label,
    query: cleanQuery,
    chip: draft.chip,
    sort: draft.sort,
  };

  const next = [added, ...existing].slice(0, MAX_MOOD_SPACES);
  saveMoodSpaces(next);
  return { spaces: next, added };
}

export function removeMoodSpace(existing: MoodSpace[], id: string): MoodSpace[] {
  const next = existing.filter((space) => space.id !== id);
  saveMoodSpaces(next);
  return next;
}
