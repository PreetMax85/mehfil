import { useRef } from 'react';
import { Dices, Pin, Search, Sparkles, TrendingUp, X } from 'lucide-react';
import type { FilterChipKey, VaultSortMode } from '../types/api';
import type { MoodSpace } from '../lib/moodSpaces';

export interface FilterChipOption {
  key: FilterChipKey;
  label: string;
}

export const FILTER_CHIPS: FilterChipOption[] = [
  { key: 'all', label: 'All' },
  { key: 'memes', label: 'Memes' },
  { key: 'gifs', label: 'GIFs' },
  { key: 'shayaris', label: 'Shayaris' },
  { key: 'videos', label: 'Videos' },
  { key: 'tunes', label: 'Tunes' },
  { key: 'favorites', label: 'Favorites' },
];

interface SearchBarProps {
  value: string;
  onChange: (value: string) => void;
  activeChip: FilterChipKey;
  onChipChange: (chip: FilterChipKey) => void;
  placeholder?: string;
  isLoading?: boolean;
  inputRef?: React.RefObject<HTMLInputElement | null>;
  sortMode?: VaultSortMode;
  onSortChange?: (sort: VaultSortMode) => void;
  onSurprise?: () => void;
  isSurpriseActive?: boolean;
  canPinSpace?: boolean;
  isCurrentSpacePinned?: boolean;
  onPinSpace?: () => void;
  moodSpaces?: MoodSpace[];
  activeSpaceId?: string | null;
  onSelectSpace?: (space: MoodSpace) => void;
  onRemoveSpace?: (id: string) => void;
  hideFavoritesChip?: boolean;
}

export function SearchBar({
  value,
  onChange,
  activeChip,
  onChipChange,
  placeholder = 'Search "pyaar", "2am rain", "awkward"...',
  isLoading = false,
  inputRef: externalInputRef,
  sortMode = 'recent',
  onSortChange,
  onSurprise,
  isSurpriseActive = false,
  canPinSpace = false,
  isCurrentSpacePinned = false,
  onPinSpace,
  moodSpaces = [],
  activeSpaceId = null,
  onSelectSpace,
  onRemoveSpace,
  hideFavoritesChip = false,
}: SearchBarProps) {
  const internalRef = useRef<HTMLInputElement | null>(null);
  const inputRef = externalInputRef ?? internalRef;

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      // Dismiss Android virtual keyboard immediately so results fill the screen
      inputRef.current?.blur();
    }
  };

  const handleClear = () => {
    onChange('');
    inputRef.current?.focus();
  };

  const showUtilityRow = Boolean(onSortChange || onSurprise);
  const visibleChips = hideFavoritesChip
    ? FILTER_CHIPS.filter((c) => c.key !== 'favorites')
    : FILTER_CHIPS;
  const hasQuery = value.trim().length > 0;

  return (
    <>
      <div className="sticky top-[54px] z-20 border-b border-[#292520]/85 bg-[#0E0D0C]/92 pb-2.5 pt-2.5 backdrop-blur-md">
        <div className="mx-auto max-w-5xl px-3 sm:px-4">
          <div className="relative flex items-center">
            <Search
              className={`pointer-events-none absolute left-3.5 h-4 w-4 ${
                isLoading ? 'animate-pulse text-[#E5A952]' : 'text-[#A69D90]'
              }`}
              aria-hidden="true"
            />
            <input
              ref={inputRef}
              type="search"
              inputMode="search"
              enterKeyHint="search"
              value={value}
              onChange={(e) => onChange(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder={placeholder}
              aria-label="Search vault"
              className="min-h-[48px] w-full rounded-full border border-[#292520] bg-[#161412] py-2.5 pl-10 pr-12 text-sm text-[#F2ECE1] placeholder:text-[#A69D90] transition-colors focus:border-[#E5A952]/75 focus:outline-none"
            />
            {value.length > 0 && (
              <button
                type="button"
                onClick={handleClear}
                aria-label="Clear search"
                className="absolute right-1 flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full text-[#A69D90] transition-colors hover:text-[#F2ECE1]"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="border-b border-[#292520]/70 bg-[#0E0D0C]/70 pb-2.5 pt-2">
        <div className="mx-auto max-w-5xl space-y-2.5 px-3 sm:px-4">
        <div
          role="group"
          aria-label="Media category filters"
          className="no-scrollbar flex items-center gap-2 overflow-x-auto pb-0.5 pr-6 [mask-image:linear-gradient(to_right,black_calc(100%-24px),transparent)]"
        >
          {visibleChips.map((chip) => {
            const isActive = activeChip === chip.key;
            return (
              <button
                key={chip.key}
                type="button"
                aria-pressed={isActive}
                onClick={() => onChipChange(chip.key)}
                className={`min-h-[40px] shrink-0 rounded-full border px-3.5 text-xs font-semibold transition-all active:scale-[0.97] ${
                  isActive
                    ? 'border-[#E5A952] bg-[#E5A952] text-[#0E0D0C]'
                    : 'border-[#292520] bg-[#161412] text-[#F2ECE1] hover:border-[#3A342D] hover:bg-[#1F1C18]'
                }`}
              >
                {chip.label}
              </button>
            );
          })}
        </div>

        {showUtilityRow && (
          <div className="no-scrollbar flex items-center gap-2 overflow-x-auto pb-0.5">
            {onSortChange && (
              <div
                role="group"
                aria-label="Sort vault"
                className="inline-flex shrink-0 items-center rounded-full border border-[#292520] bg-[#161412] p-0.5"
              >
                <button
                  type="button"
                  aria-pressed={sortMode === 'recent'}
                  onClick={() => onSortChange('recent')}
                  className={`min-h-[34px] rounded-full px-3 text-xs font-medium transition-colors ${
                    sortMode === 'recent'
                      ? 'bg-[#292520] text-[#F2ECE1]'
                      : 'text-[#A69D90] hover:text-[#F2ECE1]'
                  }`}
                >
                  {hasQuery ? 'Relevant' : 'Recent'}
                </button>
                <button
                  type="button"
                  aria-pressed={sortMode === 'most_shared'}
                  onClick={() => onSortChange('most_shared')}
                  className={`inline-flex min-h-[34px] items-center gap-1 rounded-full px-3 text-xs font-medium transition-colors ${
                    sortMode === 'most_shared'
                      ? 'bg-[#292520] text-[#E5A952]'
                      : 'text-[#A69D90] hover:text-[#F2ECE1]'
                  }`}
                >
                  <TrendingUp className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Top Shared</span>
                </button>
              </div>
            )}

            {onSurprise && (
              <button
                type="button"
                aria-pressed={isSurpriseActive}
                onClick={onSurprise}
                className={`inline-flex min-h-[38px] shrink-0 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-all active:scale-[0.97] ${
                  isSurpriseActive
                    ? 'border-[#E5A952]/65 bg-[#E5A952]/14 text-[#E5A952]'
                    : 'border-[#292520] bg-[#161412] text-[#A69D90] hover:border-[#3A342D] hover:text-[#F2ECE1]'
                }`}
              >
                <Dices className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Surprise</span>
              </button>
            )}

            {onPinSpace && canPinSpace && !isCurrentSpacePinned && (
              <button
                type="button"
                onClick={onPinSpace}
                className="inline-flex min-h-[38px] shrink-0 items-center gap-1.5 rounded-full border border-dashed border-[#E5A952]/45 bg-[#E5A952]/8 px-3 text-xs font-medium text-[#E5A952] transition-all hover:bg-[#E5A952]/16 active:scale-[0.97]"
              >
                <Pin className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Pin Space</span>
              </button>
            )}
          </div>
        )}

        {moodSpaces.length > 0 && onSelectSpace && (
          <div
            role="group"
            aria-label="Pinned mood spaces"
            className="no-scrollbar flex items-center gap-1.5 overflow-x-auto pb-0.5 pr-6 [mask-image:linear-gradient(to_right,black_calc(100%-24px),transparent)]"
          >
            {moodSpaces.map((space) => {
              const active = activeSpaceId === space.id;
              return (
                <div
                  key={space.id}
                  className={`inline-flex shrink-0 items-center rounded-full border pl-2.5 pr-1 transition-colors ${
                    active
                      ? 'border-[#E5A952]/55 bg-[#E5A952]/14 text-[#F2ECE1]'
                      : 'border-[#292520] bg-[#141210] text-[#CFC6B8]'
                  }`}
                >
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => onSelectSpace(space)}
                    className="inline-flex min-h-[34px] items-center gap-1.5 pr-1 text-xs font-medium"
                  >
                    <Sparkles className="h-3 w-3 text-[#E5A952]" aria-hidden="true" />
                    <span>{space.label}</span>
                  </button>
                  {onRemoveSpace && (
                    <button
                      type="button"
                      onClick={() => onRemoveSpace(space.id)}
                      aria-label={`Remove mood space ${space.label}`}
                      className="flex h-[28px] w-[28px] items-center justify-center rounded-full text-[#A69D90] hover:bg-[#292520] hover:text-[#F2ECE1]"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
        </div>
      </div>
    </>
  );
}
