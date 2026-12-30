import { useRef } from 'react';
import { Search, X } from 'lucide-react';
import type { FilterChipKey } from '../types/api';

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
}

export function SearchBar({
  value,
  onChange,
  activeChip,
  onChipChange,
  placeholder = 'Search "pyaar", "2am rain", "awkward"...',
  isLoading = false,
}: SearchBarProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);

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

  return (
    <div className="sticky top-[52px] z-20 border-b border-[#2A2622]/80 bg-[#0E0D0C]/95 pb-2.5 pt-2.5 backdrop-blur-md">
      <div className="mx-auto max-w-5xl space-y-2.5 px-3 sm:px-4">
        <div className="relative flex items-center">
          <Search
            className={`pointer-events-none absolute left-3.5 h-4 w-4 ${
              isLoading ? 'animate-pulse text-[#F59E0B]' : 'text-[#A8A095]'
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
            className="min-h-[48px] w-full rounded-full border border-[#2A2622] bg-[#181614] py-2.5 pl-10 pr-12 text-sm text-[#F4EFE6] placeholder:text-[#A8A095] focus:border-[#F59E0B] focus:outline-none"
          />
          {value.length > 0 && (
            <button
              type="button"
              onClick={handleClear}
              aria-label="Clear search"
              className="absolute right-1 flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full text-[#A8A095] transition-colors hover:text-[#F4EFE6]"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>

        <div
          role="group"
          aria-label="Media category filters"
          className="no-scrollbar flex items-center gap-2 overflow-x-auto pb-0.5 pr-6 [mask-image:linear-gradient(to_right,black_calc(100%-24px),transparent)]"
        >
          {FILTER_CHIPS.map((chip) => {
            const isActive = activeChip === chip.key;
            return (
              <button
                key={chip.key}
                type="button"
                aria-pressed={isActive}
                onClick={() => onChipChange(chip.key)}
                className={`min-h-[40px] shrink-0 rounded-full border px-3.5 text-xs font-semibold transition-colors ${
                  isActive
                    ? 'border-[#F59E0B] bg-[#F59E0B] text-[#0E0D0C]'
                    : 'border-[#2A2622] bg-[#181614] text-[#F4EFE6] hover:border-[#3A3530] hover:bg-[#211E1B]'
                }`}
              >
                {chip.label}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
