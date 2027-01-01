import { useEffect } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  browseParams, fetchActorDetail, fetchActors, fetchBrowse,
  type BrowseQueryParams,
} from '@/api/client';

let interactiveBusyCount = 0;
let searchOverlayBusy = false;
let lastConnectionHint = -Infinity;

// An idle HTTP/1 connection may already have closed on the server. Hint on
// intent only. Do not send a probe, prefetch private data, or poll to keep it open.
function hintConnection(el: Element) {
  if (!/^https?:$/.test(window.location.protocol) || !el.closest('a,button,input,textarea,[role="button"]')) return;
  const now = performance.now();
  if (now - lastConnectionHint < 5000 || !available()) return;
  lastConnectionHint = now;
  const link = document.createElement('link');
  link.rel = 'preconnect';
  link.href = window.location.origin;
  document.head.appendChild(link);
  window.setTimeout(() => link.remove(), 1500);
}

export function setSearchOverlayBusy(busy: boolean) {
  searchOverlayBusy = busy;
}

export function setInteractiveBusy(delta: 1 | -1) {
  interactiveBusyCount = Math.max(0, interactiveBusyCount + delta);
}

export function isInteractiveBusy() {
  return searchOverlayBusy || interactiveBusyCount > 0;
}

// Only the lightweight, permission-filtered first response. Never preflight a
// file, stream, preview or gallery, and never queue an entire row on hover.
export function browsePageKey(params: BrowseQueryParams, tagScope = '') {
  const query = browseParams(params);
  query.sort();
  return ['browse', query.toString(), tagScope] as const;
}

export const defaultActors = {
  q: '', gender: 'female', contentType: 'jav', favorite: false, sort: 'count', order: 'desc',
} as const;

function available() {
  if (isInteractiveBusy()) return false;
  const network = (navigator as Navigator & { connection?: { saveData?: boolean; effectiveType?: string } }).connection;
  return document.visibilityState === 'visible' && navigator.onLine && !network?.saveData
    && !network?.effectiveType?.includes('2g');
}

function warmShelf(qc: ReturnType<typeof useQueryClient>, route: string) {
  if (route === '/actors') {
    return qc.prefetchInfiniteQuery({
      queryKey: ['actors', defaultActors], initialPageParam: 0, getNextPageParam: () => undefined, retry: false,
      queryFn: ({ signal }) => fetchActors({ ...defaultActors, limit: 60, offset: 0 }, { signal }),
    });
  }
  if (route === '/library') {
    const params: BrowseQueryParams = {
      criteria: { stock: 'owned' },
      seriesCollapse: true,
      sort: 'recent',
      order: 'desc',
    };
    try {
      const sort = localStorage.getItem('avera_lib_sort');
      if (sort === 'random') return;
      if (sort) params.sort = sort;
      if (localStorage.getItem('avera_lib_order') === 'asc') params.order = 'asc';
    } catch { /* use the initial layout */ }
    return qc.prefetchInfiniteQuery({
      queryKey: browsePageKey(params), initialPageParam: 0, getNextPageParam: () => undefined, retry: false,
      queryFn: ({ signal }) => fetchBrowse({ ...params, limit: 48, offset: 0 }, { signal }),
    });
  }
}

export function useNavigationWarmup(scope: string, route: string) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!scope) return;
    let timer: number | undefined;
    let target: HTMLElement | null = null;
    let active = false;
    const cancel = () => {
      window.clearTimeout(timer);
      target = null;
    };
    const plan = (e: Event) => {
      if (!(e.target instanceof Element)) return;
      hintConnection(e.target);
      const el = e.target.closest<HTMLElement>('[data-actor-id],nav a[href]');
      if (el === target && e.type === 'pointerover') return;
      cancel();
      if (!el || !available()) return;
      target = el;
      const id = Number(el.dataset.actorId || 0);
      const next = el.getAttribute('href')?.split('#').at(-1) ?? '';
      const begin = async () => {
        if (active || !available() || !el.isConnected) return;
        active = true;
        try {
          if (id > 0 && el.dataset.actorId) {
            await qc.prefetchQuery({ queryKey: ['actor', id], queryFn: ({ signal }) => fetchActorDetail(id, { signal }), retry: false });
          } else if (next && next !== route) {
            await warmShelf(qc, next);
          }
        } finally {
          active = false;
        }
      };
      if (e.type === 'pointerdown') void begin();
      else timer = window.setTimeout(begin, id ? 165 : 75);
    };
    const events = ['pointerover', 'focusin', 'pointerdown'];
    events.forEach((event) => document.addEventListener(event, plan, true));
    window.addEventListener('blur', cancel);
    return () => {
      cancel();
      events.forEach((event) => document.removeEventListener(event, plan, true));
      window.removeEventListener('blur', cancel);
    };
  }, [qc, scope, route]);
}

// Yield to first paint and any ongoing requests on a new or slow installation.
export function useHomeWarmup(ready: boolean, scope: string) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!ready || !scope) return;
    let stopped = false;
    const timer = window.setTimeout(async () => {
      for (const route of ['/library', '/actors']) {
        if (stopped || !available() || qc.isFetching()) return;
        await warmShelf(qc, route);
      }
    }, 2200);
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [qc, ready, scope]);
}
