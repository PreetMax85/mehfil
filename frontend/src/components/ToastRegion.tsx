import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { AlertCircle, CheckCircle2, Info } from 'lucide-react';

export type ToastTone = 'success' | 'info' | 'error';

export interface ToastItem {
  id: number;
  message: string;
  tone: ToastTone;
}

interface ToastContextValue {
  showToast: (message: string, tone?: ToastTone) => void;
  activeToast: ToastItem | null;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [activeToast, setActiveToast] = useState<ToastItem | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const idRef = useRef(0);
  const lastMessageRef = useRef('');

  const showToast = useCallback((rawMessage: string, tone: ToastTone = 'success') => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }

    // VoiceOver skips identical consecutive status announcements; append NBSP on repeat
    let message = rawMessage;
    if (message === lastMessageRef.current) {
      message = `${message}\u00A0`;
    }
    lastMessageRef.current = message;

    const id = ++idRef.current;
    setActiveToast({ id, message, tone });

    timerRef.current = setTimeout(() => {
      setActiveToast((current) => (current?.id === id ? null : current));
      timerRef.current = null;
    }, 2800);
  }, []);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  return (
    <ToastContext.Provider value={{ showToast, activeToast }}>
      {children}
      <ToastRegion />
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    return {
      showToast: () => {},
      activeToast: null,
    };
  }
  return ctx;
}

export function ToastRegion() {
  const ctx = useContext(ToastContext);
  const toast = ctx?.activeToast ?? null;

  return (
    <div
      className="pointer-events-none fixed inset-x-0 bottom-20 z-50 flex justify-center px-4 sm:bottom-6"
      aria-live="polite"
      aria-atomic="true"
    >
      <div
        role="status"
        className={`flex max-w-md items-center gap-2 rounded-full border px-4 py-2.5 text-sm font-medium shadow-xl transition-opacity duration-150 ${
          toast
            ? 'opacity-100'
            : 'opacity-0'
        } ${
          toast?.tone === 'error'
            ? 'border-[#F87171]/40 bg-[#2A1919] text-[#FCA5A5]'
            : toast?.tone === 'info'
              ? 'border-[#2DD4BF]/35 bg-[#152423] text-[#CCFBF1]'
              : 'border-[#F59E0B]/40 bg-[#211E1B] text-[#F4EFE6]'
        }`}
      >
        {toast && (
          <>
            {toast.tone === 'error' ? (
              <AlertCircle className="h-4 w-4 shrink-0 text-[#F87171]" aria-hidden="true" />
            ) : toast.tone === 'info' ? (
              <Info className="h-4 w-4 shrink-0 text-[#2DD4BF]" aria-hidden="true" />
            ) : (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-[#F59E0B]" aria-hidden="true" />
            )}
            <span>{toast.message}</span>
          </>
        )}
      </div>
    </div>
  );
}
