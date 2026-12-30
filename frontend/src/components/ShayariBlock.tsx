import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronUp, Copy } from 'lucide-react';
import type { ItemCard } from '../types/api';
import { detectScript } from '../lib/scriptDetect';
import { composeShayariText, copyTextToClipboard } from '../lib/share';
import { useToast } from './ToastRegion';

type ScriptMode = 'both' | 'original' | 'hinglish';

interface ShayariBlockProps {
  item: Pick<ItemCard, 'id' | 'title' | 'original_script' | 'romanized_hinglish'>;
  onCopied?: () => void;
}

export function ShayariBlock({ item, onCopied }: ShayariBlockProps) {
  const { showToast } = useToast();
  const original = item.original_script?.trim() ?? '';
  const hinglish = item.romanized_hinglish?.trim() ?? '';
  const hasBoth = Boolean(original && hinglish && original !== hinglish);

  const [mode, setMode] = useState<ScriptMode>('both');
  const [expanded, setExpanded] = useState(false);
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle');
  const [statusMessage, setStatusMessage] = useState('');
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastStatusRef = useRef('');

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  const scriptMeta = detectScript(original);

  const showOriginal = Boolean(original && (mode === 'both' || mode === 'original' || !hasBoth));
  const showHinglish = Boolean(hinglish && (mode === 'both' || mode === 'hinglish' || !original));

  const originalLines = original.split('\n');
  const isLongOriginal = originalLines.length > 6;
  const renderedOriginal =
    isLongOriginal && !expanded ? originalLines.slice(0, 6).join('\n') : original;

  const hinglishLines = hinglish.split('\n');
  const isLongHinglish = hinglishLines.length > 6;
  const renderedHinglish =
    isLongHinglish && !expanded ? hinglishLines.slice(0, 6).join('\n') : hinglish;

  const getTextForCurrentMode = (): string => {
    if (mode === 'original' && original) return original;
    if (mode === 'hinglish' && hinglish) return hinglish;
    return composeShayariText(item);
  };

  const handleCopy = async () => {
    const textToCopy = getTextForCurrentMode();
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }

    const ok = await copyTextToClipboard(textToCopy);
    const baseMessage = ok ? 'Copied shayari!' : 'Copy failed';
    const announced =
      baseMessage === lastStatusRef.current ? `${baseMessage}\u00A0` : baseMessage;
    lastStatusRef.current = announced;

    setCopyState(ok ? 'copied' : 'failed');
    setStatusMessage(announced);
    showToast(baseMessage, ok ? 'success' : 'error');
    if (ok) onCopied?.();

    timerRef.current = setTimeout(() => {
      setCopyState('idle');
      setStatusMessage('');
      timerRef.current = null;
    }, 2000);
  };

  const originalClass =
    scriptMeta.script === 'urdu'
      ? 'shayari-urdu font-urdu text-lg text-[#F2ECE1] whitespace-pre-line'
      : scriptMeta.script === 'devanagari'
        ? 'shayari-devanagari font-devanagari text-base text-[#F2ECE1] whitespace-pre-line'
        : 'shayari-editorial text-[1.06rem] leading-[1.7] text-[#F2ECE1] whitespace-pre-line';

  return (
    <div className="rounded-xl border border-[#292520] border-s-2 border-s-[#E5A952]/80 bg-[#12100E] p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        {hasBoth ? (
          <div
            role="group"
            aria-label="Script display mode"
            className="inline-flex rounded-full border border-[#292520] bg-[#161412] p-0.5"
          >
            {(['both', 'original', 'hinglish'] as const).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={mode === option}
                onClick={() => setMode(option)}
                className={`min-h-[34px] rounded-full px-2.5 text-xs font-medium capitalize transition-colors ${
                  mode === option
                    ? 'bg-[#292520] text-[#E5A952]'
                    : 'text-[#A69D90] hover:text-[#F2ECE1]'
                }`}
              >
                {option === 'both' ? 'Both' : option === 'original' ? 'Original' : 'Hinglish'}
              </button>
            ))}
          </div>
        ) : (
          <span className="text-[11px] font-medium uppercase tracking-wider text-[#E5A952]/85">
            Shayari
          </span>
        )}

        <div className="relative inline-flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => void handleCopy()}
            data-copied={copyState === 'copied' ? '' : undefined}
            data-failed={copyState === 'failed' ? '' : undefined}
            aria-label={`Copy shayari ${item.title}`}
            className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-full px-3.5 text-xs font-semibold transition-all active:scale-[0.97] ${
              copyState === 'copied'
                ? 'bg-[#4ECDC4] text-[#0E0D0C]'
                : 'bg-[#E5A952] text-[#0E0D0C] hover:bg-[#D4943A]'
            }`}
          >
            {copyState === 'copied' ? (
              <Check className="h-4 w-4 shrink-0" aria-hidden="true" />
            ) : (
              <Copy className="h-4 w-4 shrink-0" aria-hidden="true" />
            )}
            <span>{copyState === 'copied' ? 'Copied' : 'Copy'}</span>
          </button>
          <span role="status" aria-live="polite" className="sr-only">
            {statusMessage}
          </span>
        </div>
      </div>

      <div className="space-y-3">
        {showOriginal && (
          <p
            data-testid="shayari-original-script"
            dir={scriptMeta.dir}
            lang={scriptMeta.lang}
            className={originalClass}
          >
            {renderedOriginal}
          </p>
        )}

        {showHinglish && (
          <p
            data-testid="shayari-hinglish"
            dir="ltr"
            lang="en"
            className={`shayari-editorial whitespace-pre-line leading-[1.7] ${
              showOriginal ? 'border-t border-[#292520]/80 pt-2.5 text-[0.97rem] italic text-[#CFC6B8]' : 'text-[1.06rem] text-[#F2ECE1]'
            }`}
          >
            {renderedHinglish}
          </p>
        )}

        {!showOriginal && !showHinglish && (
          <p className="shayari-editorial text-[1.06rem] leading-[1.7] text-[#F2ECE1]">{item.title}</p>
        )}
      </div>

      {(isLongOriginal || isLongHinglish) && (
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          className="mt-2 inline-flex min-h-[36px] items-center gap-1 text-xs font-medium text-[#E5A952] hover:underline"
        >
          {expanded ? (
            <>
              <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Show less</span>
            </>
          ) : (
            <>
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Read full couplet</span>
            </>
          )}
        </button>
      )}
    </div>
  );
}
