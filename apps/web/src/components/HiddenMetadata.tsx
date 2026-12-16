import React, { useEffect, useId, useRef, useState } from 'react';
import { RotateCcw, Search, X } from 'lucide-react';
import { GlassCapsule } from '@/components/ui/GlassKit';

const PAGE = 30;
const DEBOUNCE_MS = 220;

export interface HiddenMetadataPage {
  total: number;
  items: { id: number; canonical_key: string; title: string; number: string }[];
}

type HiddenItem = HiddenMetadataPage['items'][number];
interface Props {
  total: number;
  list: (q: string, offset: number, signal: AbortSignal) => Promise<HiddenMetadataPage>;
  restore: (id: number) => Promise<void>;
}

export function HiddenMetadata({ total, list, restore }: Props) {
  const titleId = useId();
  const descId = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const sessionRef = useRef(0);
  const busyRef = useRef<Set<number>>(new Set());
  const aliveRef = useRef(true);

  const [open, setOpen] = useState(false);
  const [input, setInput] = useState('');
  const [req, setReq] = useState({ q: '', offset: 0, n: 0 });
  const [view, setView] = useState<{ loading: boolean; loaded: boolean; error: string; page: HiddenMetadataPage }>({
    loading: false, loaded: false, error: '', page: { total: 0, items: [] },
  });
  const [restoreErr, setRestoreErr] = useState<{ item: HiddenItem; msg: string } | null>(null);
  const [busy, setBusy] = useState<Set<number>>(() => new Set());

  useEffect(() => {
    aliveRef.current = true;
    return () => { aliveRef.current = false; sessionRef.current += 1; };
  }, []);

  useEffect(() => {
    const el = open ? dialogRef.current : null;
    if (!el) return;
    const prev = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (!el.open) typeof el.showModal === 'function' ? el.showModal() : el.setAttribute('open', '');
    return () => {
      if (el.open) typeof el.close === 'function' ? el.close() : el.removeAttribute('open');
      if (prev?.isConnected) prev.focus();
    };
  }, [open]);

  useEffect(() => {
    if (!open || input.trim() === req.q) return;
    const timer = window.setTimeout(() => { setRestoreErr(null); setReq((r) => ({ q: input.trim(), offset: 0, n: r.n })); }, DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [open, input, req.q]);

  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    let cancelled = false;
    setView((v) => ({ ...v, loading: true, error: '' }));
    list(req.q, req.offset, ctrl.signal).then((res) => {
      if (cancelled || ctrl.signal.aborted) return;
      const items = Array.isArray(res?.items) ? res.items : [];
      const nextTotal = Math.max(0, Number(res?.total ?? 0) || 0);
      if (items.length === 0 && req.offset > 0 && nextTotal > 0) {
        const prev = Math.min(Math.max(0, req.offset - PAGE), Math.floor((nextTotal - 1) / PAGE) * PAGE);
        if (prev < req.offset) { setReq((r) => ({ ...r, offset: prev })); return; }
      }
      setView({ loading: false, loaded: true, error: '', page: { total: nextTotal, items } });
      dialogRef.current?.querySelector('[data-scroll]')?.scrollTo({ top: 0 });
    }).catch(() => {
      if (cancelled || ctrl.signal.aborted) return;
      setView((v) => ({ ...v, loading: false, error: '未能加载已隐藏名单，请重试。' }));
    });
    return () => { cancelled = true; ctrl.abort(); };
  }, [open, req, list]);

  const clearSearch = () => { setInput(''); setRestoreErr(null); setReq((r) => ({ q: '', offset: 0, n: r.n })); };
  const closeDialog = () => { sessionRef.current += 1; setOpen(false); setRestoreErr(null); };
  const openDialog = () => {
    sessionRef.current += 1;
    setInput(''); setRestoreErr(null); setReq({ q: '', offset: 0, n: 0 });
    setView({ loading: true, loaded: false, error: '', page: { total: Math.max(0, total), items: [] } });
    setBusy(new Set(busyRef.current)); setOpen(true);
  };

  const handleRestore = async (item: HiddenItem) => {
    if (busyRef.current.has(item.id)) return;
    const session = sessionRef.current;
    busyRef.current.add(item.id);
    setBusy(new Set(busyRef.current));
    setRestoreErr((prev) => (prev?.item.id === item.id ? null : prev));
    try {
      await restore(item.id);
      if (sessionRef.current !== session) return;
      const singleLast = view.page.items.length === 1 && view.page.items[0].id === item.id && req.offset > 0;
      setView((v) => {
        const items = v.page.items.filter((x) => x.id !== item.id);
        return items.length === v.page.items.length ? v : { ...v, page: { total: Math.max(0, v.page.total - 1), items } };
      });
      setReq((r) => (singleLast && r.q === req.q && r.offset === req.offset ? { ...r, offset: Math.max(0, r.offset - PAGE) } : { ...r, n: r.n + 1 }));
    } catch {
      if (sessionRef.current !== session) return;
      const label = (item.number || item.title || item.canonical_key || `#${item.id}`).trim();
      setRestoreErr({ item, msg: `未能恢复「${label}」，请重试。` });
    } finally {
      busyRef.current.delete(item.id);
      if (aliveRef.current) setBusy(new Set(busyRef.current));
    }
  };

  if (total <= 0 && !open) return null;
  const { page, loading, loaded, error } = view;
  const totalPages = Math.max(1, Math.ceil(page.total / PAGE));
  const curPage = Math.min(totalPages, Math.floor(req.offset / PAGE) + 1);
  const showPager = page.total > PAGE || (req.offset > 0 && page.total > 0);
  const pending = loading || input.trim() !== req.q;
  const retryList = () => setReq((r) => ({ ...r, n: r.n + 1 }));
  const banner = restoreErr
    ? { msg: restoreErr.msg, busy: busy.has(restoreErr.item.id), retry: () => void handleRestore(restoreErr.item) }
    : error && page.items.length > 0 ? { msg: error, busy: false, retry: retryList } : null;

  return (
    <>
      {total > 0 && (
        <GlassCapsule size="sm" dim aria-haspopup="dialog" aria-expanded={open} onClick={openDialog} className="shrink-0 whitespace-nowrap">
          <span>已隐藏 <span className="tabular-nums text-[var(--ink)]">{total}</span></span>
        </GlassCapsule>
      )}
      {open && (
        <dialog
          ref={dialogRef} aria-labelledby={titleId} aria-describedby={descId}
          onCancel={(e) => { e.preventDefault(); closeDialog(); }}
          onClose={() => { if (open) closeDialog(); }}
          onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); closeDialog(); } }}
          onClick={(e) => { if (e.target === dialogRef.current) closeDialog(); }}
          className="fixed inset-0 m-auto w-[min(32rem,calc(100vw-1.5rem))] max-w-none p-0 border-0 rounded-2xl bg-transparent overflow-visible outline-none text-[var(--text-primary)] backdrop:backdrop-blur-sm backdrop:backdrop-brightness-50"
        >
          <div className="glass-card edge-light rounded-2xl bg-[var(--bg-raised)] max-h-[min(40rem,calc(100dvh-2rem))] flex flex-col overflow-hidden min-w-0">
            <div className="shrink-0 space-y-3 border-b border-[var(--stroke)] p-4 sm:p-5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 id={titleId} className="text-base font-semibold tracking-tight text-[var(--text-primary)]">已隐藏资料</h2>
                    <span className="rounded-full bg-[var(--soft)] px-2 py-0.5 text-xs font-semibold text-[var(--ink)] tabular-nums">{Math.max(0, total)}</span>
                  </div>
                  <p id={descId} className="text-xs leading-relaxed text-[var(--text-dim)]">只对我隐藏。有片源会自动回到片库。恢复显示不改变订阅决定。</p>
                </div>
                <GlassCapsule size="sm" aria-label="关闭" onClick={closeDialog} className="shrink-0 min-h-9 min-w-9 !px-2"><X className="h-4 w-4" /></GlassCapsule>
              </div>
              <div className="relative min-w-0">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-dim)]" />
                <input
                  type="text" inputMode="search" autoComplete="off" maxLength={160} value={input} onChange={(e) => setInput(e.target.value)} placeholder="搜番号或片名…" aria-label="搜索已隐藏资料"
                  onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); setRestoreErr(null); const t = input.trim(); setReq((r) => ({ q: t, offset: 0, n: r.q === t && r.offset === 0 ? r.n + 1 : r.n })); } }}
                  className="w-full min-w-0 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)] py-2 pl-9 pr-9 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:border-[var(--ink)] focus:outline-none"
                />
                {input && <button type="button" aria-label="清空搜索" onClick={clearSearch} className="absolute right-1.5 top-1/2 inline-flex h-7 w-7 -translate-y-1/2 cursor-pointer items-center justify-center rounded-lg text-[var(--text-dim)] hover:text-[var(--ink)]"><X className="h-4 w-4" /></button>}
              </div>
              {banner && (
                <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[color:var(--danger,var(--ink))] bg-[var(--soft)] px-3 py-2 text-xs">
                  <span className="min-w-0 flex-1 break-words text-[color:var(--danger,var(--ink))]">{banner.msg}</span>
                  <GlassCapsule size="sm" disabled={banner.busy} onClick={banner.retry}>重试</GlassCapsule>
                </div>
              )}
            </div>
            <div data-scroll aria-busy={pending} className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4 sm:p-5">
              {pending && page.items.length === 0 ? (
                <div role="status" className="space-y-2">{[0, 1, 2, 3].map((i) => <div key={i} className="glass-shimmer h-14 rounded-xl" />)}</div>
              ) : page.items.length === 0 && (error || loaded) ? (
                <div role={error ? 'alert' : undefined} className="flex flex-col items-center gap-3 rounded-xl border border-[var(--stroke)] bg-[var(--card)] px-4 py-8 text-center">
                  <p className="text-sm text-[var(--text-dim)]">{error || (req.q ? '没有匹配的已隐藏资料' : '当前没有已隐藏资料')}</p>
                  {error ? <GlassCapsule size="sm" onClick={retryList}>重试</GlassCapsule> : req.q ? <GlassCapsule size="sm" onClick={clearSearch}>清空搜索</GlassCapsule> : null}
                </div>
              ) : (
                <ul className={`space-y-2 transition-opacity duration-150 ${pending ? 'opacity-60' : ''}`}>
                  {page.items.map((item) => {
                    const code = (item.number || item.canonical_key || '').trim(), title = (item.title || '').trim();
                    const main = title && title !== code ? title : code || `#${item.id}`, isBusy = busy.has(item.id);
                    return (
                      <li key={item.id} className="flex items-center justify-between gap-3 rounded-xl border border-[var(--stroke)] bg-[var(--card)] px-3.5 py-2.5">
                        <div className="min-w-0 flex-1 space-y-0.5">
                          {code && title && title !== code && <div className="truncate font-mono text-xs font-semibold text-[var(--ink)] tabular-nums">{code}</div>}
                          <div title={main} className="line-clamp-2 break-words text-sm leading-snug text-[var(--text-primary)]">{main}</div>
                        </div>
                        <GlassCapsule size="sm" disabled={isBusy || pending} aria-busy={isBusy} onClick={() => void handleRestore(item)} className="shrink-0 min-h-9 px-3 whitespace-nowrap disabled:opacity-50 disabled:cursor-not-allowed">
                          <RotateCcw className={`h-3.5 w-3.5 ${isBusy ? 'animate-spin motion-reduce:animate-none' : ''}`} />
                          <span>{isBusy ? '恢复中…' : '恢复显示'}</span>
                        </GlassCapsule>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
            {loaded && (page.total > 0 || showPager) && (
              <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--stroke)] px-4 py-3 text-xs text-[var(--text-dim)] sm:px-5">
                <span className="tabular-nums">{req.q ? `匹配 ${page.total} 条` : `共 ${page.total} 条`}{showPager ? ` · 第 ${curPage} / ${totalPages} 页` : ''}</span>
                {showPager && (
                  <div className="flex items-center gap-1.5">
                    <GlassCapsule size="sm" disabled={pending || req.offset <= 0} onClick={() => { setRestoreErr(null); setReq((r) => ({ ...r, offset: Math.max(0, r.offset - PAGE) })); }} className="disabled:opacity-40 disabled:cursor-not-allowed">上一页</GlassCapsule>
                    <GlassCapsule size="sm" disabled={pending || req.offset + PAGE >= page.total} onClick={() => { setRestoreErr(null); setReq((r) => ({ ...r, offset: r.offset + PAGE })); }} className="disabled:opacity-40 disabled:cursor-not-allowed">下一页</GlassCapsule>
                  </div>
                )}
              </div>
            )}
          </div>
        </dialog>
      )}
    </>
  );
}
