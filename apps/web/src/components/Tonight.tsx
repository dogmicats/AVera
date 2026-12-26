import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Clock, Film, Info, Layers, Play, RefreshCw, Trash2, Users, X } from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchWatchLater, toggleWatchLater } from '@/api/client';
import { transport } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';
import { MarkBadges } from '@/components/media/MarkBadges';
import { LocalPreview } from '@/components/LocalPreview';
import type { MediaItem } from '@/types/amane';

type TonightMediaItem = MediaItem & { preview_source_id?: number };

const STORAGE_PREFIX = 'avera_tonight_ids:v1:';
const STORAGE_LEGACY_PREFIX = 'avera_tonight_ids:';
const TONIGHT_RESET_HOUR = 6;
const MAX_TONIGHT_IDS = 24;

function getTonightNightKey(now = new Date()): string {
  const shifted = new Date(now.getTime() - TONIGHT_RESET_HOUR * 3600_000);
  const y = shifted.getFullYear();
  const m = String(shifted.getMonth() + 1).padStart(2, '0');
  const d = String(shifted.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

type HeroSkipAction =
  | { type: 'id'; id: number }
  | { type: 'tag'; prev: string | null; next: string | null };

interface HeroSkipState {
  ids: number[];
  tag: string | null;
  history: HeroSkipAction[];
}

const EMPTY_HERO_SKIP: HeroSkipState = { ids: [], tag: null, history: [] };

interface TonightContextValue {
  available: boolean;
  suppressed: boolean;
  ids: number[];
  count: number;
  drawerOpen: boolean;
  has: (id: number) => boolean;
  toggle: (id: number) => boolean;
  add: (id: number) => boolean;
  remove: (id: number) => void;
  pruneMissing: (requestedIds: number[], visibleIds: Set<number>) => void;
  clear: () => void;
  clearOnLogout: () => void;
  openDrawer: () => void;
  closeDrawer: () => void;
  // In-memory temporary hero skips (never persisted, never modifies heroPool or preferences)
  skipHeroIds: number[];
  skipHeroTag: string | null;
  hasHeroSkips: boolean;
  skipHeroItem: (id: number) => void;
  toggleSkipHeroTag: (tag: string | null) => void;
  undoHeroSkip: () => void;
  clearHeroSkips: () => void;
}

const NOOP_CONTEXT: TonightContextValue = {
  available: false,
  suppressed: true,
  ids: [],
  count: 0,
  drawerOpen: false,
  has: () => false,
  toggle: () => false,
  add: () => false,
  remove: () => {},
  pruneMissing: () => {},
  clear: () => {},
  clearOnLogout: () => {},
  openDrawer: () => {},
  closeDrawer: () => {},
  skipHeroIds: [],
  skipHeroTag: null,
  hasHeroSkips: false,
  skipHeroItem: () => {},
  toggleSkipHeroTag: () => {},
  undoHeroSkip: () => {},
  clearHeroSkips: () => {},
};

const TonightContext = createContext<TonightContextValue>(NOOP_CONTEXT);

export function useTonight(): TonightContextValue {
  return useContext(TonightContext);
}

function sanitizeIds(raw: unknown): number[] {
  if (!Array.isArray(raw)) return [];
  const out: number[] = [];
  const seen = new Set<number>();
  for (const val of raw) {
    if (typeof val !== 'number' || !Number.isInteger(val) || val <= 0 || seen.has(val)) continue;
    seen.add(val);
    out.push(val);
    if (out.length >= MAX_TONIGHT_IDS) break;
  }
  return out;
}

function readIdsFromStorage(key: string): number[] {
  const currentNight = getTonightNightKey();
  try {
    const raw = window.localStorage.getItem(key);
    if (raw) {
      const parsed = JSON.parse(raw) as { night?: unknown; ids?: unknown } | unknown[];
      if (parsed && !Array.isArray(parsed) && typeof parsed === 'object') {
        if (parsed.night === currentNight) {
          return sanitizeIds(parsed.ids);
        }
        window.localStorage.removeItem(key);
        return [];
      }
      // Legacy bare-array fallback in localStorage
      const migrated = sanitizeIds(parsed);
      writeIdsToStorage(key, migrated);
      return migrated;
    }
  } catch {
    // ignore storage errors
  }
  try {
    const legacySessionRaw = window.sessionStorage.getItem(key);
    if (legacySessionRaw) {
      const migrated = sanitizeIds(JSON.parse(legacySessionRaw));
      window.sessionStorage.removeItem(key);
      if (migrated.length > 0) {
        writeIdsToStorage(key, migrated);
      }
      return migrated;
    }
  } catch {
    // ignore
  }
  return [];
}

function writeIdsToStorage(key: string, ids: number[]): void {
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // ignore
  }
  try {
    const clean = sanitizeIds(ids);
    if (clean.length === 0) {
      window.localStorage.removeItem(key);
    } else {
      window.localStorage.setItem(
        key,
        JSON.stringify({ night: getTonightNightKey(), ids: clean }),
      );
    }
  } catch {
    // ignore storage quota/privacy restrictions
  }
}

function purgeTonightStorage(keepKey?: string): void {
  const sweep = (store: Storage) => {
    try {
      const toDelete: string[] = [];
      for (let i = 0; i < store.length; i += 1) {
        const k = store.key(i);
        if (k && k.startsWith(STORAGE_LEGACY_PREFIX) && k !== keepKey) {
          toDelete.push(k);
        }
      }
      for (const k of toDelete) {
        store.removeItem(k);
      }
    } catch {
      // ignore
    }
  };
  sweep(window.localStorage);
  sweep(window.sessionStorage);
}

function isImmersiveOrPlayerPath(pathname: string): boolean {
  return (
    pathname === '/play' ||
    pathname.startsWith('/play/') ||
    pathname === '/story' ||
    pathname.startsWith('/story/') ||
    pathname === '/shorts' ||
    pathname.startsWith('/shorts/')
  );
}

function formatRuntimeMinutes(runtime?: number): string {
  if (typeof runtime !== 'number' || !Number.isFinite(runtime) || runtime <= 0) return '';
  return runtime < 60 ? `${Math.floor(runtime)} 秒` : `${Math.round(runtime / 60)} 分钟`;
}

// One visible destination. Only an explicit "留到以后" writes to the account.
function acknowledgeSelection(id: number) {
  const target = document.querySelector<HTMLElement>('[data-tonight-target]');
  if (!target || window.matchMedia('(prefers-reduced-motion: reduce)').matches || !target.animate) return;
  const from = document.querySelector<HTMLElement>(`[data-item-id="${id}"]:hover, [data-item-id="${id}"]:focus-within`);
  const to = target.getBoundingClientRect();
  const pulse = () => target.animate([{ transform: 'scale(1)' }, { transform: 'scale(1.1)' }, { transform: 'scale(1)' }], { duration: 250 });
  if (!from) { pulse(); return; }
  const rect = from.getBoundingClientRect();
  const image = from.querySelector<HTMLImageElement>('img');
  const ghost = document.createElement('div');
  ghost.className = 'fixed z-50 pointer-events-none w-10 h-14 rounded-lg border border-[var(--ink)] bg-[var(--accent)] overflow-hidden shadow-xl';
  ghost.setAttribute('aria-hidden', 'true');
  if (image?.complete && image.naturalWidth) {
    const clone = image.cloneNode(false) as HTMLImageElement;
    clone.className = 'size-full object-cover';
    clone.alt = '';
    ghost.appendChild(clone);
  }
  const left = rect.left + rect.width / 2 - 20;
  const top = rect.top + Math.min(rect.height / 2, 115) - 28;
  ghost.style.left = `${left}px`;
  ghost.style.top = `${top}px`;
  document.body.appendChild(ghost);
  const dx = to.left + to.width / 2 - left - 20;
  const dy = to.top + to.height / 2 - top - 28;
  const trip = ghost.animate([
    { transform: 'scale(1.5)', opacity: 0.8 },
    { transform: `translate(${dx * 0.46}px,${dy * 0.54 - 36}px) scale(1)`, opacity: 1 },
    { transform: `translate(${dx}px,${dy}px) scale(0.3)`, opacity: 0.35 },
  ], { duration: 425, easing: 'cubic-bezier(.3,0,.45,1)' });
  const cleanup = () => ghost.remove();
  trip.onfinish = () => { cleanup(); pulse(); };
  trip.oncancel = cleanup;
  window.setTimeout(cleanup, 700);
}

export const TonightProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const location = useLocation();
  const app = useApp();
  const { authUser, connected, bossMode, quickLookItem, transportCfg, pushToast } = app;
  const isDemo = transport.isDemoMode();
  const realScopeKey = authUser ? STORAGE_PREFIX + getAccountSessionKey(authUser, transportCfg) : null;
  const activeStorageKey = connected && !isDemo ? realScopeKey : null;
  const available = Boolean(activeStorageKey);
  const hasBlockingOverlay = Boolean(
    bossMode || quickLookItem || location.state?.searchSession || app.shortcutsOpen || app.connectModalOpen ||
    app.tagModalItem || app.lightbox,
  );

  const suppressed = !available || hasBlockingOverlay || isImmersiveOrPlayerPath(location.pathname);

  const [ids, setIds] = useState<number[]>([]);
  const [drawerOpen, setDrawerOpen] = useState(false);

  // In-memory hero temporary skips (atomic state for StrictMode safety)
  const [heroSkip, setHeroSkip] = useState<HeroSkipState>(EMPTY_HERO_SKIP);

  // Tracks the last resolved authenticated (server + user) scope in this mounted session.
  // Remains null during initial startup hydration so an empty authUser before boot completes never clears storage.
  const lastAuthScopeRef = useRef<string | null>(null);
  const nightKeyRef = useRef<string>(getTonightNightKey());
  const idsRef = useRef<number[]>(ids);
  idsRef.current = ids;

  const resetHeroSkips = useCallback(() => {
    setHeroSkip(EMPTY_HERO_SKIP);
  }, []);

  const clearOnLogout = useCallback(() => {
    lastAuthScopeRef.current = null;
    purgeTonightStorage();
    setIds([]);
    setDrawerOpen(false);
    resetHeroSkips();
  }, [resetHeroSkips]);

  React.useLayoutEffect(() => {
    if (isDemo) {
      if (lastAuthScopeRef.current !== null) {
        lastAuthScopeRef.current = null;
        purgeTonightStorage();
        resetHeroSkips();
      }
      setIds([]);
      setDrawerOpen(false);
      return;
    }

    // Authenticated user resolved
    if (realScopeKey) {
      const prev = lastAuthScopeRef.current;
      if (prev === null) {
        // First time resolving after mount/refresh: restore this user's tonight IDs and drop any other account's stale keys
        purgeTonightStorage(realScopeKey);
        nightKeyRef.current = getTonightNightKey();
        setIds(readIdsFromStorage(realScopeKey));
        lastAuthScopeRef.current = realScopeKey;
      } else if (prev !== realScopeKey) {
        // Account or server switch: immediately clear old & new storage and memory
        purgeTonightStorage();
        nightKeyRef.current = getTonightNightKey();
        setIds([]);
        setDrawerOpen(false);
        resetHeroSkips();
        lastAuthScopeRef.current = realScopeKey;
      }
      return;
    }

    // No authUser currently:
    // If we previously had an authenticated user in this live session, treat transition to null authUser as logout/session end.
    if (lastAuthScopeRef.current !== null || (app.connectModalOpen && !app.connecting && !app.connectionError)) {
      lastAuthScopeRef.current = null;
      purgeTonightStorage();
      setIds([]);
      setDrawerOpen(false);
      resetHeroSkips();
      return;
    }

  }, [isDemo, realScopeKey, resetHeroSkips, app.connectModalOpen, app.connecting, app.connectionError]);

  // 每早 06:00 自动翻篇清空；深夜跨 00:00 绝不清空
  useEffect(() => {
    if (!activeStorageKey) return;
    const checkRollover = () => {
      const curNight = getTonightNightKey();
      if (nightKeyRef.current !== curNight) {
        nightKeyRef.current = curNight;
        if (idsRef.current.length > 0) {
          idsRef.current = [];
          setIds([]);
          setDrawerOpen(false);
        }
        writeIdsToStorage(activeStorageKey, []);
      }
    };
    checkRollover();
    const timer = window.setInterval(checkRollover, 60_000);
    const onVis = () => {
      if (document.visibilityState === 'visible') checkRollover();
    };
    document.addEventListener('visibilitychange', onVis);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVis);
    };
  }, [activeStorageKey]);

  // Automatically close drawer when suppressed (boss mode, overlays, player/immersive route, disconnected)
  useEffect(() => {
    if (suppressed && drawerOpen) {
      setDrawerOpen(false);
    }
  }, [suppressed, drawerOpen]);

  // Escape closes drawer only when open and active; never steals keys when closed
  useEffect(() => {
    if (!drawerOpen || suppressed) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (document.body.dataset.recordingShortcut === '1') return;
      if (e.key === 'Escape') {
        e.preventDefault();
        setDrawerOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [drawerOpen, suppressed]);

  const idSet = useMemo(() => new Set(ids), [ids]);

  const has = useCallback((id: number) => idSet.has(id), [idSet]);

  const add = useCallback(
    (id: number): boolean => {
      if (!available || !activeStorageKey || !Number.isInteger(id) || id <= 0) return false;
      const cur = idsRef.current;
      if (cur.includes(id)) return true;
      if (cur.length >= MAX_TONIGHT_IDS) {
        pushToast(`今晚候选最多 ${MAX_TONIGHT_IDS} 部，请先移出几部再加入`, 'info');
        return false;
      }
      const next = [...cur, id];
      idsRef.current = next;
      acknowledgeSelection(id);
      pushToast(`已加入今晚候选 · ${next.length} 部`, 'accent');
      setIds(next);
      writeIdsToStorage(activeStorageKey, next);
      return true;
    },
    [activeStorageKey, available, pushToast],
  );

  const remove = useCallback(
    (id: number) => {
      const cur = idsRef.current;
      if (!cur.includes(id)) return;
      const next = cur.filter((x) => x !== id);
      idsRef.current = next;
      setIds(next);
      if (activeStorageKey) writeIdsToStorage(activeStorageKey, next);
    },
    [activeStorageKey],
  );

  const pruneMissing = useCallback(
    (requestedIds: number[], visibleIds: Set<number>) => {
      const requestedSet = new Set(requestedIds);
      const cur = idsRef.current;
      const next = cur.filter((id) => !requestedSet.has(id) || visibleIds.has(id));
      if (next.length === cur.length) return;
      setIds(next);
      if (activeStorageKey) writeIdsToStorage(activeStorageKey, next);
    },
    [activeStorageKey],
  );

  const toggle = useCallback(
    (id: number): boolean => {
      if (!available || !activeStorageKey || !Number.isInteger(id) || id <= 0) return false;
      if (idsRef.current.includes(id)) {
        const next = idsRef.current.filter((x) => x !== id);
        idsRef.current = next;
        setIds(next);
        writeIdsToStorage(activeStorageKey, next);
        pushToast('已移出今晚候选', 'info');
        return false;
      }
      return add(id);
    },
    [activeStorageKey, add, available, pushToast],
  );

  const clear = useCallback(() => {
    const prev = [...idsRef.current];
    if (prev.length === 0) return;
    idsRef.current = [];
    setIds([]);
    if (activeStorageKey) writeIdsToStorage(activeStorageKey, []);
    pushToast(`已清空 ${prev.length} 部今晚候选`, 'info', {
      label: '撤销',
      run: () => {
        idsRef.current = prev;
        setIds(prev);
        if (activeStorageKey) writeIdsToStorage(activeStorageKey, prev);
      },
    });
  }, [activeStorageKey, pushToast]);

  const openDrawer = useCallback(() => {
    if (suppressed) return;
    setDrawerOpen(true);
  }, [suppressed]);

  const closeDrawer = useCallback(() => {
    setDrawerOpen(false);
  }, []);

  const skipHeroItem = useCallback((id: number) => {
    if (!Number.isInteger(id) || id <= 0) return;
    setHeroSkip((prev) => {
      if (prev.ids.includes(id)) return prev;
      return {
        ...prev,
        ids: [...prev.ids, id],
        history: [...prev.history, { type: 'id', id }],
      };
    });
  }, []);

  const toggleSkipHeroTag = useCallback((tag: string | null) => {
    const clean = tag ? tag.trim() : null;
    setHeroSkip((prev) => {
      const next = clean && prev.tag === clean ? null : clean;
      if (prev.tag === next) return prev;
      return {
        ...prev,
        tag: next,
        history: [...prev.history, { type: 'tag', prev: prev.tag, next }],
      };
    });
  }, []);

  const undoHeroSkip = useCallback(() => {
    setHeroSkip((prev) => {
      if (prev.history.length === 0) return EMPTY_HERO_SKIP;
      const last = prev.history[prev.history.length - 1];
      const nextHistory = prev.history.slice(0, -1);
      if (last.type === 'id') {
        return { ...prev, ids: prev.ids.filter((x) => x !== last.id), history: nextHistory };
      }
      return { ...prev, tag: last.prev, history: nextHistory };
    });
  }, []);

  const value = useMemo<TonightContextValue>(
    () => ({
      available,
      suppressed,
      ids,
      count: ids.length,
      drawerOpen,
      has,
      toggle,
      add,
      remove,
      pruneMissing,
      clear,
      clearOnLogout,
      openDrawer,
      closeDrawer,
      skipHeroIds: heroSkip.ids,
      skipHeroTag: heroSkip.tag,
      hasHeroSkips: heroSkip.ids.length > 0 || Boolean(heroSkip.tag),
      skipHeroItem,
      toggleSkipHeroTag,
      undoHeroSkip,
      clearHeroSkips: resetHeroSkips,
    }),
    [
      available,
      suppressed,
      ids,
      drawerOpen,
      has,
      toggle,
      add,
      remove,
      pruneMissing,
      clear,
      clearOnLogout,
      openDrawer,
      closeDrawer,
      heroSkip,
      skipHeroItem,
      toggleSkipHeroTag,
      undoHeroSkip,
      resetHeroSkips,
    ],
  );

  return <TonightContext.Provider value={value}>{children}</TonightContext.Provider>;
};

export const TonightEntry: React.FC = () => {
  const { count, openDrawer, available, suppressed, drawerOpen } = useTonight();
  if (!available || suppressed) return null;
  return (
    <button type="button" data-tonight-target="" title="今晚候选" aria-haspopup="dialog" aria-expanded={drawerOpen}
      aria-label={`打开今晚候选，当前 ${count} 部`} onClick={openDrawer}
      className="h-9 inline-flex items-center justify-center gap-1.5 px-2.5 max-[420px]:px-2 max-[420px]:relative sm:px-3 rounded-full glass-capsule cursor-pointer text-xs font-semibold shrink-0">
      <Layers className="size-4 text-[var(--ink)]" />
      <span className="hidden sm:inline">今晚候选</span><span className="sm:hidden max-[420px]:sr-only">今晚</span>
      {count > 0 && <span role="status" className="px-1.5 max-[420px]:absolute max-[420px]:-top-1 max-[420px]:-right-0.5 max-[420px]:px-1 max-[420px]:text-[10px] rounded-full tabular-nums bg-[var(--accent)] text-[var(--on-accent)]">{count}</span>}
    </button>
  );
};

export const TonightDock: React.FC = () => {
  const navigate = useNavigate();
  const { available, suppressed, ids, count, drawerOpen, closeDrawer, remove, pruneMissing, clear } =
    useTonight();

  const qc = useQueryClient();
  const { pushToast } = useApp();
  const [dockTab, setDockTab] = useState<'tonight' | 'watch_later'>('tonight');
  const [saving, setSaving] = useState<number | null>(null);
  const watchLaterQuery = useQuery({
    queryKey: ['watch-later'],
    queryFn: fetchWatchLater,
    enabled: drawerOpen && !suppressed && dockTab === 'watch_later',
  });
  const [itemsById, setItemsById] = useState<Record<number, TonightMediaItem>>({});
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [brokenPosters, setBrokenPosters] = useState<Record<number, boolean>>({});
  const [retryTick, setRetryTick] = useState(0);
  const fetchSeqRef = useRef(0);
  const fetchedSessionIdsRef = useRef<Set<number> | null>(null);
  const idsRef = useRef<number[]>(ids);
  idsRef.current = ids;

  // Clear ephemeral in-memory details when drawer closes or becomes suppressed
  useEffect(() => {
    if (!drawerOpen || suppressed) {
      fetchSeqRef.current += 1;
      fetchedSessionIdsRef.current = null;
      setLoading(false);
      setErrorMsg('');
      setItemsById({});
      setBrokenPosters({});
    }
  }, [drawerOpen, suppressed]);

  // Fetch visible metadata ONLY when the drawer is opened (or retried), never in demo mode, never while closed
  useEffect(() => {
    if (!drawerOpen || suppressed || !available || transport.isDemoMode()) return;
    const reqIds = idsRef.current;
    if (reqIds.length === 0) {
      setItemsById({});
      setLoading(false);
      setErrorMsg('');
      return;
    }

    // If this open session already fetched all currently remaining IDs (e.g. after removing an item), skip refetch
    if (
      fetchedSessionIdsRef.current &&
      reqIds.every((id) => fetchedSessionIdsRef.current!.has(id))
    ) {
      return;
    }

    const seq = fetchSeqRef.current + 1;
    fetchSeqRef.current = seq;
    setLoading(true);
    setErrorMsg('');

    void transport
      .request<{ items: TonightMediaItem[] }>('/api/v1/discovery/tonight', {
        method: 'POST',
        body: JSON.stringify({ ids: reqIds }),
      })
      .then((res) => {
        if (fetchSeqRef.current !== seq) return;
        const map: Record<number, TonightMediaItem> = {};
        const visibleSet = new Set<number>();
        if (!Array.isArray(res?.items)) throw new Error('候选资料未加载');
        const list = res.items;
        for (const item of list) {
          if (item && typeof item.id === 'number') {
            map[item.id] = item;
            visibleSet.add(item.id);
          }
        }
        fetchedSessionIdsRef.current = visibleSet;
        setItemsById(map);
        setLoading(false);
        pruneMissing(reqIds, visibleSet);
      })
      .catch(() => {
        if (fetchSeqRef.current !== seq) return;
        setErrorMsg('暂时取不到这些片，已为你留好选择。检查连接后重试。');
        setLoading(false);
      });
  }, [available, drawerOpen, ids, pruneMissing, retryTick, suppressed]);

  const orderedItems = useMemo(() => {
    const out: TonightMediaItem[] = [];
    for (const id of ids) {
      const hit = itemsById[id];
      if (hit) out.push(hit);
    }
    return out;
  }, [ids, itemsById]);

  if (suppressed || !available) return null;

  return (
    <>
      {/* 今晚候选并排比对抽屉 */}
      {drawerOpen ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="今晚候选"
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-end md:items-center justify-center md:p-6"
          onClick={closeDrawer}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full md:max-w-5xl max-h-[86vh] md:max-h-[84vh] rounded-t-3xl md:rounded-3xl glass-bar edge-light flex flex-col overflow-hidden shadow-2xl"
          >
            {/* 头部：今晚临时比选 / 稍后再看（持久）双标签统一收口 */}
            <div className="px-4 sm:px-6 py-4 border-b border-[var(--stroke)] flex flex-wrap items-center justify-between gap-3 shrink-0">
              <div className="flex items-center gap-3 min-w-0">
                <div className="inline-flex items-center p-1 rounded-full bg-white/[0.05] border border-[var(--stroke)]">
                  <button
                    type="button"
                    onClick={() => setDockTab('tonight')}
                    className={[
                      'inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold transition-colors cursor-pointer',
                      dockTab === 'tonight'
                        ? 'bg-[rgba(var(--accent-rgb),0.26)] text-[var(--ink)]'
                        : 'text-[var(--text-dim)] hover:text-white',
                    ].join(' ')}
                  >
                    <Layers className="w-3.5 h-3.5" />
                    今晚比选
                    <span className="tabular-nums opacity-85">{loading ? count : orderedItems.length}/{MAX_TONIGHT_IDS}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setDockTab('watch_later')}
                    className={[
                      'inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold transition-colors cursor-pointer',
                      dockTab === 'watch_later'
                        ? 'bg-[rgba(var(--accent-rgb),0.26)] text-[var(--ink)]'
                        : 'text-[var(--text-dim)] hover:text-white',
                    ].join(' ')}
                  >
                    <Clock className="w-3.5 h-3.5" />
                    稍后再看
                  </button>
                </div>
                <span className="hidden sm:inline text-[11px] text-[var(--text-faint)] truncate">
                  {dockTab === 'tonight' ? '每早 06:00 自动翻篇 · 深夜跨零点不清空' : '跨设备持久保存的待看队列'}
                </span>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                {dockTab === 'tonight' && count > 0 ? (
                  <GlassCapsule size="sm" onClick={clear}>
                    <Trash2 className="w-3.5 h-3.5" /> 清空
                  </GlassCapsule>
                ) : null}
                {dockTab === 'watch_later' ? (
                  <GlassCapsule
                    size="sm"
                    onClick={() => {
                      closeDrawer();
                      navigate('/mine?tab=footprint&sub=watch_later');
                    }}
                  >
                    去完整页 →
                  </GlassCapsule>
                ) : null}
                <button
                  type="button"
                  aria-label="关闭今晚候选"
                  onClick={closeDrawer}
                  className="p-1.5 rounded-full text-[var(--text-dim)] hover:text-white hover:bg-white/10 transition-colors cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            {/* 内容区 */}
            <div className="flex-1 overflow-y-auto p-4 sm:p-6">
              {dockTab === 'watch_later' ? (
                watchLaterQuery.isLoading ? (
                  <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3 sm:gap-4">
                    {Array.from({ length: 4 }).map((_, idx) => (
                      <div key={idx} className="glass-card p-2.5 space-y-2.5">
                        <SkeletonBlock className="w-full aspect-[116/164] rounded-xl" />
                        <SkeletonBlock className="h-3.5 w-3/4 rounded" />
                      </div>
                    ))}
                  </div>
                ) : (watchLaterQuery.data ?? []).length === 0 ? (
                  <EmptyGlassState
                    icon={<Clock className="w-6 h-6" />}
                    title="稍后再看还是空的"
                    desc="在今晚比选或影片详情点击「移入稍后再看」，这里会为你跨设备持久保存。"
                  />
                ) : (
                  <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3 sm:gap-4">
                    {(watchLaterQuery.data ?? []).map((item) => {
                      const posterUrl = item.poster ? transport.resolveMediaUrl(item.poster) : '';
                      const showPoster = Boolean(posterUrl && !brokenPosters[item.id]);
                      return (
                        <article key={item.id} className="glass-card overflow-hidden flex flex-col border border-[var(--stroke)]">
                          <button
                            type="button"
                            onClick={() => {
                              closeDrawer();
                              navigate(`/item/${item.id}`);
                            }}
                            className="relative aspect-[116/164] bg-[var(--card)] overflow-hidden text-left cursor-pointer"
                          >
                            {showPoster ? (
                              <img
                                src={posterUrl}
                                alt={item.title || item.number}
                                loading="lazy"
                                onError={() => setBrokenPosters((prev) => ({ ...prev, [item.id]: true }))}
                                className="w-full h-full object-cover object-top"
                              />
                            ) : (
                              <div className="w-full h-full flex flex-col items-center justify-center gap-2 px-3 text-center text-[var(--text-dim)] bg-white/[0.03]">
                                <Film className="w-7 h-7 opacity-60" strokeWidth={1.4} />
                                <span className="text-[11px] truncate max-w-full">{item.number || '暂无封面'}</span>
                              </div>
                            )}
                          </button>
                          <div className="p-2.5 flex-1 flex flex-col gap-1.5 min-w-0">
                            <div className="text-[11px] font-bold text-[var(--ink)] truncate tabular-nums">{item.number}</div>
                            <div className="text-xs font-semibold text-white line-clamp-2 leading-snug">{item.title || item.number}</div>
                            <div className="mt-auto pt-2 flex items-center gap-1.5">
                              {item.source_count === 0 || item.is_online === false ?
                                <GlassCapsule size="sm" onClick={() => { closeDrawer(); navigate(`/item/${item.id}?tab=files`); }}>
                                  {item.source_count === 0 ? '仅有资料' : '查看离线文件'}
                                </GlassCapsule> :
                              <PrimaryCta
                                size="sm"
                                className="flex-1 justify-center !px-2"
                                onClick={() => {
                                  closeDrawer();
                                  navigate(`/play/${item.id}`);
                                }}
                              >
                                <Play className="w-3 h-3 fill-current" /> 播放
                              </PrimaryCta>}
                              <GlassCapsule
                                size="sm"
                                title="移出稍后再看"
                                onClick={async () => {
                                  try {
                                    await toggleWatchLater(item.id, false);
                                    for (const key of ['watch-later', 'item', 'browse']) void qc.invalidateQueries({ queryKey: [key] });
                                    pushToast('已移出稍后再看', 'info');
                                  } catch {
                                    pushToast('操作失败，请稍后重试', 'danger');
                                  }
                                }}
                              >
                                <X className="w-3 h-3" />
                              </GlassCapsule>
                            </div>
                          </div>
                        </article>
                      );
                    })}
                  </div>
                )
              ) : loading && orderedItems.length === 0 ? (
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3 sm:gap-4">
                  {Array.from({ length: Math.min(Math.max(count, 2), 4) }).map((_, idx) => (
                    <div key={idx} className="glass-card p-2.5 space-y-2.5">
                      <SkeletonBlock className="w-full aspect-[116/164] rounded-xl" />
                      <SkeletonBlock className="h-3.5 w-3/4 rounded" />
                      <SkeletonBlock className="h-3 w-1/2 rounded" />
                    </div>
                  ))}
                </div>
              ) : errorMsg ? (
                <EmptyGlassState
                  title="今晚候选暂时加载失败"
                  desc={errorMsg}
                  action={
                    <PrimaryCta
                      size="sm"
                      onClick={() => {
                        fetchedSessionIdsRef.current = null;
                        setRetryTick((v) => v + 1);
                      }}
                    >
                      <RefreshCw className="w-3.5 h-3.5" /> 重试
                    </PrimaryCta>
                  }
                />
              ) : orderedItems.length === 0 ? (
                <EmptyGlassState
                  icon={<Layers className="w-6 h-6" />}
                  title="暂无可查看的今晚候选"
                  desc="从海报加号、首页或划卡加入，选好后可以在这里并排比较。想持久保留，点「移入稍后再看」。"
                  action={
                    count > 0 ? (
                      <GlassCapsule size="sm" onClick={clear}>
                        清空候选记录
                      </GlassCapsule>
                    ) : undefined
                  }
                />
              ) : (
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3 sm:gap-4">
                  {orderedItems.map((item) => {
                    const posterUrl = item.poster ? transport.resolveMediaUrl(item.poster) : '';
                    const showPoster = Boolean(posterUrl && !brokenPosters[item.id]);
                    const runtimeLabel = formatRuntimeMinutes(item.runtime);
                    const actors = Array.isArray(item.actors) ? item.actors.filter(Boolean) : [];
                    const tags = Array.isArray(item.tags) ? item.tags.filter(Boolean) : [];
                    const sid =
                      typeof item.preview_source_id === 'number' &&
                      Number.isInteger(item.preview_source_id) &&
                      item.preview_source_id > 0
                        ? item.preview_source_id
                        : 0;

                    return (
                      <article
                        key={item.id}
                        className="tonight-choice glass-card overflow-hidden flex flex-col border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.45)] transition-colors"
                      >
                        {/* 封面与快捷移除 */}
                        <div className="relative aspect-[116/164] bg-[var(--card)] overflow-hidden">
                          <button
                            type="button"
                            onClick={() => {
                              closeDrawer();
                              navigate(`/item/${item.id}`);
                            }}
                            className="block w-full h-full text-left cursor-pointer"
                          >
                            {showPoster ? (
                              <img
                                src={posterUrl}
                                alt={item.title || item.number}
                                loading="lazy"
                                onError={() => setBrokenPosters((prev) => ({ ...prev, [item.id]: true }))}
                                className="w-full h-full object-cover object-top"
                              />
                            ) : (
                              <div className="w-full h-full flex flex-col items-center justify-center gap-2 px-3 text-center text-[var(--text-dim)] bg-white/[0.03]">
                                <Film className="w-7 h-7 opacity-60" strokeWidth={1.4} />
                                <span className="text-[11px] tracking-wide truncate max-w-full">
                                  {item.number || '暂无封面'}
                                </span>
                              </div>
                            )}
                          </button>

                          {Array.isArray(item.marks) && item.marks.length > 0 ? (
                            <div className="absolute top-2 left-2 z-10 pointer-events-none">
                              <MarkBadges marks={item.marks} size="xs" max={3} />
                            </div>
                          ) : null}

                          <button
                            type="button"
                            title="移出今晚候选"
                            aria-label={`移出 ${item.number || item.title}`}
                            onClick={() => remove(item.id)}
                            className="absolute top-2 right-2 z-20 w-7 h-7 rounded-full bg-black/65 hover:bg-[var(--danger)]/80 border border-white/20 text-white flex items-center justify-center cursor-pointer transition-colors"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>

                        {/* 比对信息：番号、时长、片名、主演、标签 */}
                        <div className="p-2.5 sm:p-3 flex-1 flex flex-col gap-2 min-w-0">
                          <div className="flex items-center justify-between gap-1.5 text-[11px]">
                            <span className="font-bold text-[var(--ink)] tabular-nums truncate">
                              {item.number}
                            </span>
                            {runtimeLabel ? (
                              <span className="inline-flex items-center gap-1 text-[var(--text-dim)] tabular-nums shrink-0">
                                <Clock className="w-3 h-3" />
                                {runtimeLabel}
                              </span>
                            ) : null}
                          </div>

                          <button
                            type="button"
                            onClick={() => {
                              closeDrawer();
                              navigate(`/item/${item.id}`);
                            }}
                            title={item.title || item.number}
                            className="text-left text-xs font-semibold text-[var(--text-primary)] hover:text-[var(--ink)] line-clamp-2 leading-snug cursor-pointer transition-colors"
                          >
                            {item.title || item.number}
                          </button>

                          <div className="flex items-center gap-1 text-[11px] text-[var(--text-dim)] min-w-0">
                            <Users className="w-3 h-3 shrink-0 text-[var(--text-faint)]" />
                            <span className="truncate">
                              {actors.length > 0 ? actors.slice(0, 3).join(' · ') : '暂无主演'}
                            </span>
                          </div>

                          {tags.length > 0 ? (
                            <div className="flex flex-wrap gap-1">
                              {tags.slice(0, 3).map((tag) => (
                                <span
                                  key={tag}
                                  className="px-1.5 py-0.5 rounded-md text-[10px] bg-white/[0.05] text-[var(--text-dim)] truncate max-w-full"
                                >
                                  {tag}
                                </span>
                              ))}
                              {tags.length > 3 ? (
                                <span className="px-1 py-0.5 text-[10px] text-[var(--text-faint)] tabular-nums">
                                  +{tags.length - 3}
                                </span>
                              ) : null}
                            </div>
                          ) : null}

                          <div className="mt-auto pt-2 border-t border-[var(--stroke)] space-y-2">
                            <button type="button" disabled={saving !== null}
                              onClick={async () => {
                                if (saving !== null) return;
                                const seq = fetchSeqRef.current;
                                setSaving(item.id);
                                try {
                                  await toggleWatchLater(item.id, !item.watch_later);
                                  if (seq !== fetchSeqRef.current) return;
                                  setItemsById((prev) => ({ ...prev, [item.id]: { ...item, watch_later: !item.watch_later } }));
                                  for (const key of ['watch-later', 'item', 'browse']) void qc.invalidateQueries({ queryKey: [key] });
                                  pushToast(item.watch_later ? '已移出稍后再看，仍在今晚比选' : '已移入「稍后再看」', 'accent');
                                } catch {
                                  if (seq === fetchSeqRef.current) pushToast('未能保存，请稍后再试，今晚选择仍在', 'danger');
                                } finally { setSaving(null); }
                              }} className="text-xs text-[var(--ink)] cursor-pointer hover:underline">
                              {saving === item.id ? '保存中…' : item.watch_later ? '已在稍后再看 · 移出' : '移入稍后再看'}
                            </button>
                            {item.source_count === 0 || item.is_online === false ? (
                              <GlassCapsule size="sm" className="w-full justify-center !px-1" onClick={() => {
                                closeDrawer(); navigate(`/item/${item.id}?tab=files`);
                              }}>{item.source_count === 0 ? '仅有资料 · 找片源' : '暂时离线 · 查看文件'}</GlassCapsule>
                            ) : (
                            <div className="flex items-center gap-1.5">
                              <PrimaryCta
                                size="sm"
                                onClick={() => {
                                  closeDrawer();
                                  navigate(`/play/${item.id}`);
                                }}
                                className="flex-1 justify-center !px-2"
                              >
                                <Play className="w-3 h-3 fill-current" /> 播放
                              </PrimaryCta>
                              <GlassCapsule
                                size="sm"
                                onClick={() => {
                                  closeDrawer();
                                  navigate(`/item/${item.id}`);
                                }}
                                className="flex-1 justify-center !px-2"
                              >
                                <Info className="w-3 h-3" /> 详情
                              </GlassCapsule>
                            </div>)}
                          </div>
                        </div>
                        {sid > 0 ? (
                          <div className="col-span-full px-2.5 pb-2.5 sm:px-3 sm:pb-3">
                            <LocalPreview itemId={item.id} sourceId={sid} onPlay={closeDrawer} />
                          </div>
                        ) : null}
                      </article>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
};
