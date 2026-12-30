import {
  createContext,
  useCallback,
  useContext,
  useRef,
  useState,
  type ReactNode,
} from 'react';

interface MediaPlaybackContextValue {
  activeId: string | null;
  registerPlayer: (id: string, pauseFn: () => void) => () => void;
  claimPlayback: (id: string) => void;
  releasePlayback: (id: string) => void;
}

const MediaPlaybackContext = createContext<MediaPlaybackContextValue | null>(null);

export function MediaPlaybackProvider({ children }: { children: ReactNode }) {
  const [activeId, setActiveId] = useState<string | null>(null);
  const activeIdRef = useRef<string | null>(null);
  const playersRef = useRef<Map<string, () => void>>(new Map());

  const registerPlayer = useCallback((id: string, pauseFn: () => void) => {
    playersRef.current.set(id, pauseFn);
    return () => {
      playersRef.current.delete(id);
      if (activeIdRef.current === id) {
        activeIdRef.current = null;
        setActiveId(null);
      }
    };
  }, []);

  const claimPlayback = useCallback((id: string) => {
    const prev = activeIdRef.current;
    if (prev && prev !== id) {
      const pausePrev = playersRef.current.get(prev);
      if (pausePrev) {
        try {
          pausePrev();
        } catch {
          // Ignore pause errors on detached media elements
        }
      }
    }
    activeIdRef.current = id;
    setActiveId(id);
  }, []);

  const releasePlayback = useCallback((id: string) => {
    if (activeIdRef.current === id) {
      activeIdRef.current = null;
      setActiveId(null);
    }
  }, []);

  return (
    <MediaPlaybackContext.Provider
      value={{ activeId, registerPlayer, claimPlayback, releasePlayback }}
    >
      {children}
    </MediaPlaybackContext.Provider>
  );
}

export function useMediaPlayback(): MediaPlaybackContextValue {
  const ctx = useContext(MediaPlaybackContext);
  if (!ctx) {
    return {
      activeId: null,
      registerPlayer: () => () => {},
      claimPlayback: () => {},
      releasePlayback: () => {},
    };
  }
  return ctx;
}
