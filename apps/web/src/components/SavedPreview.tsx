import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import type { FileMeasurement } from '@/types/amane';

interface SavedFrame { at_ms: number; data_url: string }
interface SavedPreviewResponse { preview_ref?: string; version?: string; more?: boolean; state: 'empty' | 'pending' | 'ready'; items: SavedFrame[] }
interface ViewState { status: 'idle' | 'pending' | 'ready'; loading: boolean; items: SavedFrame[]; broken: Record<number, boolean>; zoomIdx: number | null }

const INIT: ViewState = { status: 'idle', loading: false, items: [], broken: {}, zoomIdx: null };
const ALLOWED_ORIGINS = new Set(['directory', 'emby', 'jellyfin']);
const JPEG_PREFIX = 'data:image/jpeg;base64,';
const MAX_DATA_URL_LEN = 350_000;
const BASE64_RE = /^[A-Za-z0-9+/]+={0,2}$/;

function formatTimeMs(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  const ss = String(s % 60).padStart(2, '0');
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function isValidJpegDataUrl(value: unknown): value is string {
  return typeof value === 'string' && value.startsWith(JPEG_PREFIX) && value.length > JPEG_PREFIX.length && value.length <= MAX_DATA_URL_LEN && BASE64_RE.test(value.slice(JPEG_PREFIX.length));
}

function parseResponse(raw: unknown): SavedPreviewResponse | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const obj = raw as Record<string, unknown>;
  if ((obj.state !== 'empty' && obj.state !== 'pending' && obj.state !== 'ready') || !Array.isArray(obj.items)) return null;
  const items: SavedFrame[] = [];
  for (const entry of obj.items) {
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) continue;
    const item = entry as Record<string, unknown>;
    if (typeof item.at_ms !== 'number' || !Number.isFinite(item.at_ms) || item.at_ms < 0) continue;
    if (!isValidJpegDataUrl(item.data_url)) continue;
    items.push({ at_ms: item.at_ms, data_url: item.data_url });
  }
  items.sort((a, b) => a.at_ms - b.at_ms);
  return { state: obj.state, items: items.slice(0, 5) };
}

export const SavedPreview: React.FC<{ fact: FileMeasurement }> = ({ fact }) => {
  const app = useApp();
  const { authUser, capabilities, connected, bossMode, transportCfg } = app;
  const scopeKey = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const sourceId = typeof fact.source_id === 'number' && Number.isSafeInteger(fact.source_id) && fact.source_id > 0 ? fact.source_id : 0;
  const origin = typeof fact.origin === 'string' ? fact.origin.trim().toLowerCase() : '';
  const [pageVisible, setPageVisible] = useState(() => (typeof document === 'undefined' ? true : document.visibilityState === 'visible'));

  const ref = fact.preview_ref ?? '';
  const canUse = Boolean(
    /^[a-f0-9]{64}$/.test(ref) &&
    capabilities?.role === 'admin' && scopeKey && connected && !transport.isDemoMode?.() && !bossMode &&
    pageVisible && fact.online === true && sourceId > 0 && ALLOWED_ORIGINS.has(origin),
  );
  const scopeSig = `${ref}:${sourceId}:${origin}:${fact.online ? 1 : 0}:${scopeKey}:${canUse ? 1 : 0}`;
  const [st, setSt] = useState<ViewState>(INIT);
  const seqRef = useRef(0);
  const stamp = useRef('');
  const watch = useRef(false);
  const phase = useRef<SavedPreviewResponse['state']>('empty');
  const refreshing = useRef(false);
  const mountedRef = useRef(true);
  const scopeRef = useRef(scopeSig);
  scopeRef.current = scopeSig;

  const isStale = (seq: number, sig: string) => !mountedRef.current || seqRef.current !== seq || scopeRef.current !== sig;
  const clearNow = useCallback(() => {
    seqRef.current += 1;
    stamp.current = '';
    watch.current = false;
    phase.current = 'empty';
    refreshing.current = false;
    setSt(INIT);
  }, []);

  useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; seqRef.current += 1; }; }, []);
  useEffect(() => {
    const onVis = () => { const vis = document.visibilityState === 'visible'; if (!vis) clearNow(); setPageVisible(vis); };
    const onHide = () => { clearNow(); setPageVisible(false); };
    const onShow = () => { if (document.visibilityState === 'visible') setPageVisible(true); };
    document.addEventListener('visibilitychange', onVis);
    window.addEventListener('pagehide', onHide);
    window.addEventListener('pageshow', onShow);
    return () => { document.removeEventListener('visibilitychange', onVis); window.removeEventListener('pagehide', onHide); window.removeEventListener('pageshow', onShow); };
  }, [clearNow]);
  useLayoutEffect(() => { clearNow(); }, [scopeSig, clearNow]);

  const fetchCache = useCallback(async (statusOnly = false) => {
    if (!canUse || sourceId <= 0 || refreshing.current) return;
    const seq = ++seqRef.current;
    const sig = scopeRef.current;
    const path = `/api/v1/preview-limits/sources/${sourceId}`;
    refreshing.current = true;
    if (!statusOnly) setSt((p) => ({ ...p, loading: true }));
    const matches = (r: SavedPreviewResponse) =>
      r?.preview_ref === ref && typeof r.version === 'string' && /^[a-f0-9]{64}$/.test(r.version);
    try {
      if (statusOnly) {
        // Only re-check the local cache. Never open the original from this view.
        const check = await transport.request<SavedPreviewResponse>(path + '/status', { method: 'GET' });
        if (isStale(seq, sig)) return;
        if (!matches(check)) { clearNow(); return; }
        if (check.version === stamp.current && check.state === phase.current) return;
        if (check.version !== stamp.current) setSt(INIT);
      }
      const res = await transport.request<SavedPreviewResponse>(path, { method: 'GET' });
      if (isStale(seq, sig)) return;
      if (!matches(res)) { clearNow(); return; }
      const parsed = parseResponse(res);
      if (!parsed) { clearNow(); return; }
      stamp.current = res.version!;
      watch.current = res.more === true;
      phase.current = parsed.state;
      if (parsed.state === 'pending') setSt({ ...INIT, status: 'pending' });
      else if (parsed.state === 'ready' && parsed.items.length)
        setSt({ ...INIT, status: 'ready', items: parsed.items });
      else setSt(INIT);
    } catch {
      if (!isStale(seq, sig)) clearNow();
    } finally {
      if (!isStale(seq, sig)) refreshing.current = false;
    }
  }, [canUse, ref, sourceId, clearNow]);

  useEffect(() => {
    if (!canUse) return;
    let live = true;
    let timer = 0;
    let quickChecks = 0;
    const poll = async (statusOnly = true) => {
      await fetchCache(statusOnly);
      if (!live || !stamp.current) return;
      const soon = watch.current && quickChecks++ < 4;
      if (!soon && phase.current === 'empty') return;
      timer = window.setTimeout(() => void poll(), soon ? 2500 : 15000);
    };
    // Revoke visible images across tabs, including a currently zoomed frame.
    // No account, source ID, path or image travels in the notification.
    let channel: BroadcastChannel | undefined;
    const invalidate = () => { window.clearTimeout(timer); clearNow(); };
    try {
      channel = new BroadcastChannel('avera-preview-invalidated');
      channel.onmessage = invalidate;
    } catch { /* status checks also work in clients without channels */ }
    window.addEventListener('avera-preview-invalidated', invalidate);
    void poll(false);
    return () => {
      live = false;
      channel?.close();
      window.removeEventListener('avera-preview-invalidated', invalidate);
      window.clearTimeout(timer);
    };
  }, [scopeSig, canUse, fetchCache, clearNow]);

  useEffect(() => {
    if (st.zoomIdx === null) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setSt((p) => (p.zoomIdx === null ? p : { ...p, zoomIdx: null })); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [st.zoomIdx]);

  if (!canUse || st.status === 'idle') return null;

  if (st.status === 'pending') {
    return (
      <div onClick={(e) => e.stopPropagation()} className="pt-1.5 mt-1 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-dim)]">
        <span className="min-w-0 break-words">正在准备预览，稍后刷新可查看。</span>
        <button type="button" disabled={st.loading} onClick={() => void fetchCache()} className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-medium text-[var(--ink)] bg-[var(--soft)] hover:bg-[var(--soft)] transition-colors cursor-pointer disabled:opacity-60 shrink-0">
          <RefreshCw className={`w-3 h-3 ${st.loading ? 'animate-spin' : ''}`} />{st.loading ? '刷新中…' : '刷新'}
        </button>
      </div>
    );
  }

  const visibleItems = st.items.map((item, idx) => ({ item, idx })).filter(({ idx }) => !st.broken[idx]);
  if (visibleItems.length === 0) return null;
  const zoomed = st.zoomIdx !== null && !st.broken[st.zoomIdx] ? st.items[st.zoomIdx] ?? null : null;

  return (
    <div onClick={(e) => e.stopPropagation()} className="pt-1.5 mt-1 border-t border-[var(--stroke)] space-y-1.5 min-w-0">
      <div className="flex items-center justify-between gap-2 min-w-0">
        <span className="text-[11px] font-medium text-[var(--text-primary)] truncate">文件预览</span>
        <button type="button" disabled={st.loading} onClick={() => void fetchCache()} aria-label="刷新文件预览" className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] text-[var(--text-dim)] hover:text-[var(--text-primary)] bg-[var(--soft)] hover:bg-[var(--card-hi)] border border-[var(--stroke)] transition-colors cursor-pointer disabled:opacity-60 shrink-0">
          <RefreshCw className={`w-3 h-3 ${st.loading ? 'animate-spin' : ''}`} />刷新
        </button>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5 max-w-xl">
        {visibleItems.map(({ item, idx }) => {
          const ts = formatTimeMs(item.at_ms);
          return (
            <button key={`${idx}-${item.at_ms}`} type="button" onClick={() => setSt((p) => ({ ...p, zoomIdx: idx }))} aria-label={`放大查看 ${ts} 的文件预览`} className="relative aspect-video rounded-lg overflow-hidden bg-[var(--card)] border border-[var(--stroke)] hover:border-[var(--ink)] transition-colors cursor-pointer text-left">
              <img src={item.data_url} alt={`文件画面 ${ts}`} decoding="async" draggable={false} onError={() => setSt((p) => ({ ...p, broken: { ...p.broken, [idx]: true }, zoomIdx: p.zoomIdx === idx ? null : p.zoomIdx }))} className="w-full h-full object-contain" />
              <span className="absolute bottom-1 right-1 px-1 py-0.5 rounded bg-[var(--bg-root)] text-[var(--text-primary)] text-[10px] font-semibold tabular-nums leading-none">{ts}</span>
            </button>
          );
        })}
      </div>
      {zoomed ? (
        <GalleryDialog title={'文件预览 · ' + formatTimeMs(zoomed.at_ms)}
          onClose={() => setSt((p) => ({ ...p, zoomIdx: null }))}>
          <img src={zoomed.data_url} alt={'文件画面 ' + formatTimeMs(zoomed.at_ms)} draggable={false}
            className="mx-auto max-h-[75vh] w-auto max-w-full object-contain" />
        </GalleryDialog>
      ) : null}
    </div>
  );
};
