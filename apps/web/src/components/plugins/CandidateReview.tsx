import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle, ArrowLeft, ChevronLeft, ChevronRight, Clock,
  ExternalLink, Loader2, Lock, RefreshCw, RotateCcw, Search, Undo2, X,
} from 'lucide-react';

export interface CandidateReviewProps {
  run: (action: string, payload: Record<string, unknown>) => Promise<Record<string, unknown>>;
  onClose: () => void; onOpenDownloads?: (links?: boolean) => void;
  label: string; mode: 'shadow' | 'selection'; forwardWanted: boolean;
}
type SelectionFilter = 'all' | 'review' | 'want' | 'later' | 'ignore';
type ShadowFilter = 'all' | 'queue' | 'review' | 'history' | 'ignored';
type Resource = {ref:string; label:string; protocol:string};
type WriteOp = 'want' | 'later' | 'ignore' | 'undo' | 'restore';
interface CandidateItem {
  k: string; rev: number; state: string; title: string;
  links: Resource[]; actors: string[]; date: string; kind: string; locked: boolean; canUndo: boolean;
}

const SHADOW_LIMIT = 40;
const SELECTION_TABS: Array<[SelectionFilter, string]> = [['all', '全部'], ['review', '待选'], ['want', '想要'], ['later', '稍后'], ['ignore', '不要']];
const SHADOW_TABS: Array<[ShadowFilter, string]> = [['all', '全部'], ['queue', '队列'], ['review', '待选'], ['history', '记录'], ['ignored', '忽略']];
const STATE_META: Record<string, [string, 'gold' | 'danger' | 'ink' | 'dim']> = {
  review: ['待选', 'gold'], want: ['想要', 'ink'], later: ['稍后', 'dim'], ignore: ['不要', 'dim'],
  ignored: ['忽略', 'dim'], queued: ['排队中', 'gold'], missing: ['待补齐', 'danger'], paused: ['已暂停', 'gold'],
  sending: ['提交中', 'gold'], sent: ['已送出', 'gold'], verify: ['核验中', 'gold'], done: ['已完成', 'ink'],
};
const TONE_STYLE = {
  gold: { color: 'var(--gold)', borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)', backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)' },
  danger: { color: 'var(--danger)', borderColor: 'color-mix(in srgb, var(--danger) 42%, transparent)', backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)' },
  ink: { color: 'var(--ink)', borderColor: 'var(--stroke)', backgroundColor: 'var(--soft)' },
  dim: { color: 'var(--text-dim)', borderColor: 'var(--stroke)', backgroundColor: 'var(--card)' },
};
const UNSAFE_TEXT_RE = /\b(?:https?|ftp|file):\/\/|\bmagnet:\?|[a-z]:\\[^\s]+|\/(?:usr|var|etc|app|opt|home|mnt|media|data|users|volumes)\/[^\s]+/i;

function cleanText(raw: unknown, fallback = ''): string {
  if (typeof raw !== 'string') return fallback;
  const s = raw.replace(/[\r\n\t]+/g, ' ').trim();
  return !s || UNSAFE_TEXT_RE.test(s) ? fallback : s;
}

function parseItems(raw: unknown): CandidateItem[] {
  if (!Array.isArray(raw)) return [];
  const list: CandidateItem[] = [];
  for (const row of raw) {
    if (!row || typeof row !== 'object') continue;
    const r = row as Record<string, unknown>;
    const k = cleanText(r.k);
    if (!k) continue;
    const actors = Array.isArray(r.actors) ? r.actors.map((a) => cleanText(a)).filter(Boolean) : cleanText(r.actors) ? [cleanText(r.actors)] : [];
    // Never render raw remote poster URLs; layout stays clean and ready for future local thumbnails.
    list.push({
      k, rev: typeof r.rev === 'number' && Number.isInteger(r.rev) ? r.rev : 0,
      state: typeof r.state === 'string' && r.state.trim() ? r.state.trim() : 'review',
      title: cleanText(r.title, k), actors, date: cleanText(r.date), kind: cleanText(r.kind),
      links: Array.isArray(r.links) ? r.links.filter(v => v && /^[a-f0-9]{32}$/.test(v.ref) && cleanText(v.label)) : [],
      locked: r.locked === true, canUndo: r.canUndo === true,
    });
  }
  return list;
}

export function CandidateReview({ run, onClose, onOpenDownloads, label, mode, forwardWanted }: CandidateReviewProps) {
  const isShadow = mode === 'shadow';
  const [items, setItems] = useState<CandidateItem[]>([]);
  const [saved, setSaved] = useState<Set<string>>(() => new Set());
  const [saving, setSaving] = useState('');
  const [shadowTotal, setShadowTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [notice, setNotice] = useState<{ tone: 'gold' | 'danger' | 'ink'; text: string } | null>(null);
  const [selFilter, setSelFilter] = useState<SelectionFilter>('all');
  const [shadowFilter, setShadowFilter] = useState<ShadowFilter>('all');
  const [searchInput, setSearchInput] = useState('');
  const [appliedQuery, setAppliedQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [busyOp, setBusyOp] = useState<{ k: string; op: WriteOp } | null>(null);

  const mountedRef = useRef(true);
  const loadSeqRef = useRef(0);
  const writeLockRef = useRef(false);
  const topRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; loadSeqRef.current += 1; };
  }, []);

  const loadList = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    setLoading(true); setLoadError('');
    try {
      const res = await run('browse', isShadow ? { state: shadowFilter, q: appliedQuery, offset, limit: SHADOW_LIMIT } : {});
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      const parsed = parseItems(res?.items);
      setItems(parsed);
      if (isShadow) setShadowTotal(typeof res?.total === 'number' && Number.isFinite(res.total) && res.total >= 0 ? Math.floor(res.total) : parsed.length);
    } catch {
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      setLoadError('读取候选清单失败，请点击刷新重试。');
    } finally {
      if (mountedRef.current && seq === loadSeqRef.current) setLoading(false);
    }
  }, [isShadow, shadowFilter, appliedQuery, offset, run]);

  useEffect(() => { void loadList(); }, [loadList]);

  const handleWrite = async (item: CandidateItem, action: 'decide' | 'manage', op: WriteOp) => {
    if (isShadow || item.locked || writeLockRef.current) return;
    const seqAtStart = loadSeqRef.current;
    writeLockRef.current = true; setBusyOp({ k: item.k, op }); setNotice(null);
    try {
      const res = await run(action, { k: item.k, rev: item.rev, op });
      if (!mountedRef.current || seqAtStart !== loadSeqRef.current) return;
      const nextState = typeof res?.state === 'string' && res.state.trim() ? res.state.trim() : '';
      const nextRev = typeof res?.rev === 'number' && Number.isInteger(res.rev) ? res.rev : null;
      if (res?.k !== item.k || !['review','later','ignore','want'].includes(nextState) || nextRev === null || nextRev <= item.rev || res.submitted !== false) {
        setNotice({ tone: 'danger', text: '返回状态不完整，请先刷新清单核对，未自动重试。' });
        return;
      }
      setItems((prev) => prev.map((row) => (row.k === item.k ? { ...row, state: nextState, rev: nextRev, canUndo: res.canUndo === true } : row)));
      const text = nextState === 'want'
        ? (forwardWanted ? '已标为想要，将按已授权规则另行核验，不会立即发送。' : '已记录为想要（仅记录，不发送任务）。')
        : op === 'undo' ? '已撤销上一步决定。' : op === 'restore' ? '已恢复为待选。'
          : nextState === 'ignore' ? '已标为不要，不会发送。' : '已移到稍后，暂不发送。';
      setNotice({ tone: 'ink', text });
    } catch {
      if (!mountedRef.current || seqAtStart !== loadSeqRef.current) return;
      setNotice({ tone: 'danger', text: '未能确认操作结果，请先刷新清单核对，未自动重试。' });
    } finally {
      writeLockRef.current = false;
      if (mountedRef.current) setBusyOp(null);
    }
  };

  const save = async (item: CandidateItem, ref: string) => {
    if (writeLockRef.current || item.locked || isShadow) return;
    writeLockRef.current = true;
    setSaving(ref);
    try {
      const result = await run('save', {k:item.k, rev:item.rev, ref});
      if (typeof result?.created !== 'boolean' || typeof result.id !== 'string' || !result.id) throw new Error();
      if (mountedRef.current) setSaved(prev => new Set([...prev, ref]));
    } catch {
      if (mountedRef.current) setNotice({tone:'danger', text:'未能确认收藏结果，请在下载中心核对。'});
    } finally {
      writeLockRef.current = false;
      if (mountedRef.current) setSaving('');
    }
  };

  const selectionCounts = useMemo(() => {
    const c: Record<SelectionFilter, number> = { all: items.length, review: 0, want: 0, later: 0, ignore: 0 };
    for (const it of items) {
      if (it.state === 'review' || it.state === 'want' || it.state === 'later' || it.state === 'ignore') c[it.state] += 1;
    }
    return c;
  }, [items]);

  const visibleItems = useMemo(() => {
    if (isShadow) return items;
    const q = searchInput.trim().toLowerCase();
    return items.filter((it) => {
      if (selFilter !== 'all' && it.state !== selFilter) return false;
      if (!q) return true;
      return it.title.toLowerCase().includes(q) || it.k.toLowerCase().includes(q) || it.actors.some((a) => a.toLowerCase().includes(q));
    });
  }, [isShadow, items, selFilter, searchInput]);

  const totalPages = Math.max(1, Math.ceil(shadowTotal / SHADOW_LIMIT));
  const currentPage = Math.min(totalPages, Math.floor(offset / SHADOW_LIMIT) + 1);
  const rangeStart = shadowTotal === 0 ? 0 : offset + 1;
  const rangeEnd = Math.min(shadowTotal, offset + items.length);
  const goShadowPage = (next: number) => { setOffset(next); topRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }); };

  return (
    <div ref={topRef} className="mx-auto w-full max-w-5xl space-y-3.5 px-3 py-4 sm:px-6 sm:py-6 text-[var(--text-primary)]">
      <header className="flex flex-wrap items-center justify-between gap-2.5 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <button type="button" onClick={onClose} className="inline-flex min-h-[36px] shrink-0 items-center gap-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)]"><ArrowLeft className="h-4 w-4" /><span>返回</span></button>
          <div className="min-w-0">
            <h1 className="truncate text-base font-semibold text-[var(--ink)] sm:text-lg">{label}</h1>
            <p className="text-[11px] text-[var(--text-dim)]">{isShadow ? '只读记录视图' : `候选清单 · 共 ${items.length} 项`}</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {onOpenDownloads && (isShadow || forwardWanted) && <button type="button" onClick={() => onOpenDownloads()} className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium" style={TONE_STYLE.gold}><ExternalLink className="h-3.5 w-3.5" /><span>下载中心</span></button>}
          <button type="button" disabled={loading || busyOp !== null} onClick={() => void loadList()} className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50"><RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /><span>刷新</span></button>
        </div>
      </header>

      <div role="note" className="rounded-xl border px-3.5 py-2.5 text-xs leading-relaxed" style={isShadow ? TONE_STYLE.dim : TONE_STYLE.gold}>
        {isShadow ? '这里只显示已有记录，原来的队列照常运行。'
          : forwardWanted ? '选择「想要」后按已授权的规则另行核对。已排队的任务请到下载中心管理。「稍后」和「不要」不会发送。'
            : '当前仅记录筛选结果，不会发送任何下载任务。'}
      </div>

      <section className="space-y-3 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4">
        <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap gap-1.5">
            {(isShadow ? SHADOW_TABS : SELECTION_TABS).map(([key, text]) => {
              const active = isShadow ? shadowFilter === key : selFilter === key;
              return (
                <button key={key} type="button" disabled={loading && isShadow} onClick={() => { if (isShadow) { setShadowFilter(key as ShadowFilter); setOffset(0); } else { setSelFilter(key as SelectionFilter); } }} className="inline-flex min-h-[34px] items-center gap-1 rounded-xl border px-3 py-1 text-xs font-medium disabled:opacity-50" style={active ? TONE_STYLE.gold : TONE_STYLE.dim}>
                  <span>{text}</span>{!isShadow && <span className="tabular-nums opacity-80">({selectionCounts[key as SelectionFilter]})</span>}
                </button>
              );
            })}
          </div>
          <form onSubmit={(e) => { e.preventDefault(); if (isShadow) { setAppliedQuery(searchInput.trim()); setOffset(0); } }} className="flex w-full items-center gap-1.5 sm:w-auto sm:min-w-[240px]">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-dim)]" />
              <input type="text" aria-label="搜索片名、编号或演员" value={searchInput} onChange={(e) => setSearchInput(e.target.value)} placeholder="搜片名、编号或演员" className="min-h-[34px] w-full rounded-xl border border-[var(--stroke)] bg-[var(--soft)] pl-8 pr-7 text-xs text-[var(--text-primary)]" />
              {searchInput && <button type="button" aria-label="清空搜索" onClick={() => { setSearchInput(''); if (isShadow) { setAppliedQuery(''); setOffset(0); } }} className="absolute right-2 top-1/2 -translate-y-1/2 text-[var(--text-dim)]"><X className="h-3.5 w-3.5" /></button>}
            </div>
            {isShadow && <button type="submit" disabled={loading} className="min-h-[34px] shrink-0 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 text-xs text-[var(--text-primary)] disabled:opacity-50">查找</button>}
          </form>
        </div>

        {notice && <div role="status" className="flex items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs" style={TONE_STYLE[notice.tone]}><span className="break-words">{notice.text}</span><button type="button" aria-label="关闭提示" onClick={() => setNotice(null)} className="shrink-0 opacity-80"><X className="h-3.5 w-3.5" /></button></div>}
        {loadError && <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2.5 text-xs" style={TONE_STYLE.danger}><span className="inline-flex items-center gap-1.5"><AlertTriangle className="h-4 w-4 shrink-0" />{loadError}</span><button type="button" onClick={() => void loadList()} className="underline">重试</button></div>}

        {loading && items.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-10 text-xs text-[var(--text-dim)]"><Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" /><span>正在读取候选清单…</span></div>
        ) : visibleItems.length === 0 ? (
          <div className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-8 text-center text-xs text-[var(--text-dim)]">暂无符合条件的记录。</div>
        ) : (
          <div className="space-y-2">
            {visibleItems.map((item) => {
              const [stateLabel, tone] = Object.prototype.hasOwnProperty.call(STATE_META, item.state) ? STATE_META[item.state] : ['状态待确认', 'dim'] as const;
              const disabledRow = busyOp !== null || loading || item.locked || Boolean(saving) || Boolean(loadError);
              const spinning = (op: WriteOp) => busyOp?.k === item.k && busyOp.op === op;
              return (
                <article key={item.k} className="flex flex-col gap-2.5 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3 sm:flex-row sm:items-center sm:justify-between">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded-md border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 font-mono text-[11px] font-medium text-[var(--gold)]">{item.k}</span>
                      <span className="rounded-full border px-2 py-0.5 text-[11px] font-medium" style={TONE_STYLE[tone]}>{stateLabel}</span>
                      {item.kind && <span className="rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-[11px] text-[var(--text-dim)]">{item.kind}</span>}
                      {!isShadow && item.locked && <span className="inline-flex items-center gap-1 rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-[11px] text-[var(--text-dim)]"><Lock className="h-3 w-3" />已锁定</span>}
                    </div>
                    <h2 className="text-sm font-medium text-[var(--ink)] break-words">{item.title}</h2>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--text-dim)]">
                      {item.actors.length > 0 && <span className="break-words">{item.actors.join('、')}</span>}
                      {item.date && <span className="inline-flex items-center gap-1 tabular-nums"><Clock className="h-3 w-3" />{item.date}</span>}
                    </div>
                  </div>
                  {!isShadow && !item.locked && item.links.length > 0 && <div className="flex flex-col gap-1.5 sm:max-w-[16rem]">
                    {item.links.map(link => saved.has(link.ref)
                      ? <button type="button" key={link.ref} className="min-h-9 text-xs text-[var(--ink)] underline"
                          onClick={() => onOpenDownloads?.(true)}>链接已保存，尚未下载 · 查看收藏</button>
                      : <button type="button" key={link.ref} disabled={disabledRow}
                          onClick={() => void save(item, link.ref)} className="min-h-9 text-left border border-[var(--stroke)] px-3 py-1.5 rounded-xl text-xs">
                          <span className="block break-all text-[var(--text-dim)]">{link.protocol} · {link.label}</span>
                          {saving === link.ref ? '保存中…' : '保存链接到下载中心'}
                        </button>)}
                  </div>}
                  {!isShadow && !item.locked && (
                    <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                      {(item.state === 'review' || item.state === 'later') && (
                        <>
                          <button type="button" disabled={disabledRow} onClick={() => void handleWrite(item, 'decide', 'want')} className="inline-flex min-h-[34px] items-center gap-1 rounded-lg border px-3 py-1 text-xs font-medium disabled:opacity-45" style={TONE_STYLE.gold}>{spinning('want') && <Loader2 className="h-3 w-3 animate-spin" />}<span>想要</span></button>
                          {item.state === 'review' && <button type="button" disabled={disabledRow} onClick={() => void handleWrite(item, 'decide', 'later')} className="inline-flex min-h-[34px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1 text-xs text-[var(--text-primary)] disabled:opacity-45">{spinning('later') && <Loader2 className="h-3 w-3 animate-spin" />}<span>稍后</span></button>}
                          <button type="button" disabled={disabledRow} onClick={() => void handleWrite(item, 'decide', 'ignore')} className="inline-flex min-h-[34px] items-center gap-1 rounded-lg border px-3 py-1 text-xs disabled:opacity-45" style={TONE_STYLE.danger}>{spinning('ignore') && <Loader2 className="h-3 w-3 animate-spin" />}<span>不要</span></button>
                        </>
                      )}
                      {item.canUndo && <button type="button" disabled={disabledRow} onClick={() => void handleWrite(item, 'manage', 'undo')} className="inline-flex min-h-[34px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-45">{spinning('undo') ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Undo2 className="h-3.5 w-3.5" />}<span>撤销</span></button>}
                      {item.state !== 'review' && <button type="button" disabled={disabledRow} onClick={() => void handleWrite(item, 'manage', 'restore')} className="inline-flex min-h-[34px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-45">{spinning('restore') ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="h-3.5 w-3.5" />}<span>恢复待选</span></button>}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}

        {isShadow && (
          <div className="flex flex-col gap-2 border-t border-[var(--stroke)] pt-3 text-xs sm:flex-row sm:items-center sm:justify-between">
            <span className="text-[var(--text-dim)] tabular-nums">{shadowTotal > 0 ? `第 ${rangeStart}–${rangeEnd} 项 / 共 ${shadowTotal} 项（第 ${currentPage}/${totalPages} 页）` : '共 0 项'}</span>
            <div className="flex items-center gap-2">
              <button type="button" disabled={loading || offset <= 0} onClick={() => goShadowPage(Math.max(0, offset - SHADOW_LIMIT))} className="inline-flex min-h-[34px] flex-1 items-center justify-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 text-xs text-[var(--text-primary)] disabled:opacity-45 sm:flex-initial"><ChevronLeft className="h-3.5 w-3.5" /><span>上一页</span></button>
              <button type="button" disabled={loading || offset + SHADOW_LIMIT >= shadowTotal} onClick={() => goShadowPage(offset + SHADOW_LIMIT)} className="inline-flex min-h-[34px] flex-1 items-center justify-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 text-xs text-[var(--text-primary)] disabled:opacity-45 sm:flex-initial"><span>下一页</span><ChevronRight className="h-3.5 w-3.5" /></button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
