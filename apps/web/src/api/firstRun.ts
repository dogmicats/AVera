import { useEffect, useMemo } from 'react';
import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { transport, TransportError } from '@/adapters/transport';
import { useApp } from '@/state/appStore';

/* =========================================================================
 * Experience Capabilities (`GET /api/v1/experience/capabilities`)
 * & Viewport / Active Focus Priority Boost (`POST /api/v1/experience/focus`)
 * ========================================================================= */

export interface ExperienceCapabilities {
  translate: boolean;
  story: boolean;
  plot_split: boolean;
  search: boolean;
  cached_story_styles: string[];
  can_configure: boolean;
  backfill: boolean;
}

export const EMPTY_EXPERIENCE_CAPABILITIES: ExperienceCapabilities = {
  translate: false,
  story: false,
  plot_split: false,
  search: false,
  cached_story_styles: [],
  can_configure: false,
  backfill: false,
};

export const EXPERIENCE_CAPABILITIES_QUERY_KEY = 'experience-capabilities';
const CAPABILITIES_REFRESH_EVENT = 'avera:experience-capabilities-refresh';

function normalizeItemId(raw?: number | null): number | null {
  if (typeof raw !== 'number' && typeof raw !== 'string') return null;
  const n = Number(raw);
  return Number.isInteger(n) && n > 0 ? n : null;
}

function getAuthScopeKey(authUser: unknown, connected?: boolean): string {
  const serverBase = String(transport.getConfig()?.serverBase || '');
  const connFlag = connected === false ? '0' : '1';
  if (!authUser || typeof authUser !== 'object') {
    return `${serverBase}|${connFlag}|anon`;
  }
  const u = authUser as Record<string, unknown>;
  const parts = [
    serverBase,
    connFlag,
    u.id ?? u.user_id ?? '',
    u.username ?? '',
    u.role ?? '',
    u.can_use_ai ?? '',
    u.can_edit_meta ?? '',
  ];
  return parts.map(String).join('|');
}

export async function fetchExperienceCapabilities(itemId?: number): Promise<ExperienceCapabilities> {
  if (transport.isDemoMode()) {
    return { ...EMPTY_EXPERIENCE_CAPABILITIES };
  }
  const normalizedId = normalizeItemId(itemId);
  const qs = normalizedId ? `?item_id=${encodeURIComponent(String(normalizedId))}` : '';
  const raw = await transport.request<Partial<ExperienceCapabilities>>(
    `/api/v1/experience/capabilities${qs}`,
    {
      cache: 'no-store',
      timeoutMs: 8000,
    },
  );
  return {
    translate: Boolean(raw?.translate),
    story: Boolean(raw?.story),
    plot_split: Boolean(raw?.plot_split),
    search: Boolean(raw?.search),
    cached_story_styles: Array.isArray(raw?.cached_story_styles)
      ? raw.cached_story_styles.filter((s): s is string => typeof s === 'string' && s.trim().length > 0)
      : [],
    can_configure: Boolean(raw?.can_configure),
    backfill: Boolean(raw?.backfill),
  };
}

export function invalidateExperienceCapabilities(qc?: QueryClient): void {
  if (qc) {
    void qc.invalidateQueries({ queryKey: [EXPERIENCE_CAPABILITIES_QUERY_KEY] });
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(CAPABILITIES_REFRESH_EVENT));
  }
}

// Watch QueryClient for AI/LLM/User settings changes so capabilities refresh automatically after config updates
const subscribedClients = new WeakSet<QueryClient>();
const SETTINGS_INVALIDATE_RE = /(llm|ai[-_]|capabilit|admin[-_]?user|auth[-_]?setting|translate|chapter|vision)/i;
const SETTINGS_CONFIG_SUCCESS_RE = /(llm[-_]?config|llm[-_]?profile|admin[-_]?user|auth[-_]?setting|^capabilities$)/i;

function ensureSettingsRefreshBridge(qc: QueryClient): void {
  if (subscribedClients.has(qc)) return;
  subscribedClients.add(qc);

  let timer: number | null = null;
  let lastUsageSig = '';

  const scheduleInvalidate = () => {
    if (typeof window === 'undefined') {
      void qc.invalidateQueries({ queryKey: [EXPERIENCE_CAPABILITIES_QUERY_KEY] });
      return;
    }
    if (timer !== null) window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      timer = null;
      void qc.invalidateQueries({ queryKey: [EXPERIENCE_CAPABILITIES_QUERY_KEY] });
    }, 150);
  };

  qc.getQueryCache().subscribe((event) => {
    if (!event || event.type !== 'updated') return;
    const keyHead = String(event.query.queryKey[0] ?? '');
    if (!keyHead || keyHead === EXPERIENCE_CAPABILITIES_QUERY_KEY) return;

    if (event.action.type === 'invalidate' && SETTINGS_INVALIDATE_RE.test(keyHead)) {
      scheduleInvalidate();
      return;
    }

    if (event.action.type === 'success') {
      if (SETTINGS_CONFIG_SUCCESS_RE.test(keyHead) && event.query.state.dataUpdateCount > 1) {
        scheduleInvalidate();
        return;
      }
      if (/llm[-_]?usage/i.test(keyHead)) {
        const d = event.query.state.data as { paused?: unknown; circuit_tripped?: unknown } | undefined;
        if (d && typeof d === 'object') {
          const sig = `${Boolean(d.paused)}:${Boolean(d.circuit_tripped)}`;
          if (lastUsageSig && lastUsageSig !== sig) {
            scheduleInvalidate();
          }
          lastUsageSig = sig;
        }
      }
    }
  });
}

let lastTrackedAuthScope = '';

export function useExperienceCapabilities(
  itemId?: number,
  options?: { enabled?: boolean; refetchOnMount?: boolean | 'always' },
) {
  const qc = useQueryClient();
  const { authUser, connected } = useApp();
  const normalizedId = normalizeItemId(itemId);
  const userScope = useMemo(() => getAuthScopeKey(authUser, connected), [authUser, connected]);
  const isConnected = connected !== false;
  const enabled = !transport.isDemoMode() && isConnected && (options?.enabled ?? true);

  useEffect(() => {
    ensureSettingsRefreshBridge(qc);
  }, [qc]);

  // Evict stale capabilities from a previous user immediately on account switch
  useEffect(() => {
    if (lastTrackedAuthScope && lastTrackedAuthScope !== userScope) {
      backoffUntil = 0;
      qc.removeQueries({
        queryKey: [EXPERIENCE_CAPABILITIES_QUERY_KEY],
        predicate: (q) => q.queryKey[1] !== userScope,
      });
    }
    lastTrackedAuthScope = userScope;
  }, [qc, userScope]);

  const query = useQuery({
    queryKey: [EXPERIENCE_CAPABILITIES_QUERY_KEY, userScope, normalizedId ?? 0],
    queryFn: () => fetchExperienceCapabilities(normalizedId ?? undefined),
    enabled,
    staleTime: 30_000,
    gcTime: 5 * 60_000,
    refetchOnMount: options?.refetchOnMount ?? true,
    refetchOnWindowFocus: false,
    refetchOnReconnect: true,
    retry: false,
  });

  useEffect(() => {
    if (!enabled || typeof window === 'undefined') return;
    const onRefresh = () => {
      void query.refetch();
    };
    window.addEventListener(CAPABILITIES_REFRESH_EVENT, onRefresh);
    return () => window.removeEventListener(CAPABILITIES_REFRESH_EVENT, onRefresh);
  }, [enabled, query.refetch]);

  return {
    ...query,
    data: query.data ?? EMPTY_EXPERIENCE_CAPABILITIES,
    hasLoaded: transport.isDemoMode() ? true : query.isFetched && !query.isLoading,
  };
}

/* =========================================================================
 * Focus Priority Boost Manager (`POST /api/v1/experience/focus`)
 * - Shared IntersectionObserver across all PosterCard instances
 * - Unified debounce to batch stably visible IDs (max 48)
 * - Explicit active_id focus from DetailPage / PlayerPage
 * - 18s lease refresh (30s backend TTL), clear on hide / unmount, silent on failure
 * ========================================================================= */

export interface ExperienceFocusPayload {
  view_id: string;
  sequence?: number;
  visible_ids: number[];
  nearby_ids?: number[];
  playing?: boolean;
  active_id: number | null;
}

const FOCUS_ENDPOINT = '/api/v1/experience/focus';
const MAX_VISIBLE_IDS = 48;
const VISIBLE_DEBOUNCE_MS = 450;
const ACTIVE_DEBOUNCE_MS = 120;
const LEASE_REFRESH_MS = 18_000;
const MISSING_ENDPOINT_BACKOFF_MS = 5 * 60_000;

function createSessionViewId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(6);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(36).padStart(2, '0')).join('').slice(0, 10);
  }
  return Math.random().toString(36).slice(2, 12);
}

const sessionViewId = createSessionViewId();
const elementToItemId = new WeakMap<Element, number>();
const visibleElements = new Map<Element, number>();
const activeFocusTokens = new Map<symbol, { id: number; playing: boolean }>();
const nearbyElements = new Map<Element, number>();
let nearbyObserver: IntersectionObserver | null = null;

let sharedObserver: IntersectionObserver | null = null;
let lifecycleBound = false;
let debounceTimer: number | null = null;
let debounceUrgent = false;
let leaseTimer: number | null = null;
let focusSequence = 0;
let lastSentSig = '';
let lastSentAt = 0;
let lastSentNonEmpty = false;
let backoffUntil = 0;

function getCurrentFocus() {
  let latest: { id: number | null; playing: boolean } = { id: null, playing: false };
  for (const focus of activeFocusTokens.values()) latest = focus;
  return latest;
}

function collectVisibleIds(): number[] {
  const seen = new Set<number>();
  const out: number[] = [];
  for (const id of visibleElements.values()) {
    if (!seen.has(id)) {
      seen.add(id);
      out.push(id);
      if (out.length >= MAX_VISIBLE_IDS) break;
    }
  }
  return out;
}

function buildFocusSignature(visibleIds: number[], activeId: number | null): string {
  const sorted = visibleIds.length > 1 ? [...visibleIds].sort((a, b) => a - b).join(',') : visibleIds.join(',');
  return `${activeId ?? ''}|${sorted}`;
}

function stopLeaseTimer(): void {
  if (leaseTimer !== null && typeof window !== 'undefined') {
    window.clearTimeout(leaseTimer);
  }
  leaseTimer = null;
}

function clearDebounceTimer(): void {
  if (debounceTimer !== null && typeof window !== 'undefined') {
    window.clearTimeout(debounceTimer);
  }
  debounceTimer = null;
  debounceUrgent = false;
}

async function postFocusPayload(payload: ExperienceFocusPayload, keepalive = false): Promise<void> {
  if (transport.isDemoMode()) return;
  if (Date.now() < backoffUntil) return;
  const bodyPayload: ExperienceFocusPayload = {
    ...payload,
    sequence: ++focusSequence,
  };
  try {
    await transport.request(FOCUS_ENDPOINT, {
      method: 'POST',
      body: JSON.stringify(bodyPayload),
      timeoutMs: 5000,
      ...(keepalive ? { keepalive: true } : {}),
    });
  } catch (err) {
    if (err instanceof TransportError && (err.status === 404 || err.status === 405)) {
      backoffUntil = Date.now() + MISSING_ENDPOINT_BACKOFF_MS;
    }
    // Silent failure by design
  }
}

function scheduleLeaseTimer(): void {
  stopLeaseTimer();
  if (typeof window === 'undefined') return;
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
  if (visibleElements.size === 0 && activeFocusTokens.size === 0) return;

  leaseTimer = window.setTimeout(() => {
    leaseTimer = null;
    flushFocus(true);
  }, LEASE_REFRESH_MS);
}

function sendClearFocus(keepalive = false): void {
  clearDebounceTimer();
  stopLeaseTimer();
  if (!lastSentNonEmpty) return;
  lastSentNonEmpty = false;
  lastSentSig = '';
  lastSentAt = Date.now();
  void postFocusPayload(
    {
      view_id: sessionViewId,
      visible_ids: [],
      active_id: null,
    },
    keepalive,
  );
}

function flushFocus(isLeaseRefresh = false): void {
  clearDebounceTimer();
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
    sendClearFocus(false);
    return;
  }

  const visibleIds = collectVisibleIds();
  const { id: activeId, playing } = getCurrentFocus();
  const nearbyIds = visibleIds.length
    ? Array.from(new Set(nearbyElements.values())).filter(id => !visibleIds.includes(id)).slice(0, 24)
    : [];
  const hasFocus = visibleIds.length > 0 || activeId !== null;

  if (!hasFocus) {
    sendClearFocus(false);
    return;
  }

  const sig = [buildFocusSignature(visibleIds, activeId), playing, nearbyIds.join(',')].join('|');
  const now = Date.now();
  if (!isLeaseRefresh && sig === lastSentSig && now - lastSentAt < LEASE_REFRESH_MS) {
    scheduleLeaseTimer();
    return;
  }

  lastSentSig = sig;
  lastSentAt = now;
  lastSentNonEmpty = true;

  void postFocusPayload({
    view_id: sessionViewId,
    visible_ids: visibleIds,
    nearby_ids: nearbyIds,
    playing,
    active_id: activeId,
  });

  scheduleLeaseTimer();
}

function scheduleFocusSync(delayMs: number): void {
  if (typeof window === 'undefined') return;
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
    sendClearFocus(false);
    return;
  }
  const urgent = delayMs <= ACTIVE_DEBOUNCE_MS;
  if (debounceTimer !== null && debounceUrgent && !urgent) {
    return;
  }
  clearDebounceTimer();
  debounceUrgent = urgent;
  debounceTimer = window.setTimeout(() => {
    debounceTimer = null;
    debounceUrgent = false;
    flushFocus(false);
  }, delayMs);
}

function ensureLifecycleListeners(): void {
  if (lifecycleBound || typeof window === 'undefined' || typeof document === 'undefined') return;
  lifecycleBound = true;

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') {
      sendClearFocus(true);
    } else if (visibleElements.size > 0 || activeFocusTokens.size > 0) {
      scheduleFocusSync(ACTIVE_DEBOUNCE_MS);
    }
  });

  window.addEventListener('pagehide', () => {
    sendClearFocus(true);
  });
}

function getSharedObserver(): IntersectionObserver | null {
  if (typeof window === 'undefined' || typeof IntersectionObserver === 'undefined') return null;
  if (sharedObserver) return sharedObserver;

  ensureLifecycleListeners();
  const track = (items: Map<Element, number>, margin: string) => new IntersectionObserver(
    entries => {
      let changed = false;
      for (const entry of entries) {
        const itemId = elementToItemId.get(entry.target);
        if (!itemId) continue;
        if (entry.isIntersecting && entry.intersectionRatio > 0) {
          if (items.get(entry.target) !== itemId) {
            items.set(entry.target, itemId);
            changed = true;
          }
        } else if (items.delete(entry.target)) {
          changed = true;
        }
      }
      if (changed) scheduleFocusSync(VISIBLE_DEBOUNCE_MS);
    },
    { rootMargin: margin, threshold: [0, 0.2] },
  );
  sharedObserver = track(visibleElements, '0px');
  nearbyObserver = track(nearbyElements, '360px 0px');

  return sharedObserver;
}

export function observePosterCardFocus(el: Element, rawItemId: number): () => void {
  const itemId = normalizeItemId(rawItemId);
  const observer = getSharedObserver();
  if (!itemId || !observer) return () => {};

  elementToItemId.set(el, itemId);
  observer.observe(el);
  nearbyObserver?.observe(el);

  return () => {
    observer.unobserve(el);
    nearbyObserver?.unobserve(el);
    const removedNearby = nearbyElements.delete(el);
    elementToItemId.delete(el);
    if (visibleElements.delete(el) || removedNearby) {
      scheduleFocusSync(VISIBLE_DEBOUNCE_MS);
    }
  };
}

export function useExperienceFocus(rawActiveId: number | null, playing = false): void {
  const activeId = normalizeItemId(rawActiveId);
  useEffect(() => {
    if (!activeId) return;
    ensureLifecycleListeners();
    const token = Symbol('focus');
    activeFocusTokens.set(token, { id: activeId, playing });
    scheduleFocusSync(ACTIVE_DEBOUNCE_MS);
    return () => {
      activeFocusTokens.delete(token);
      scheduleFocusSync(ACTIVE_DEBOUNCE_MS);
    };
  }, [activeId, playing]);
}
