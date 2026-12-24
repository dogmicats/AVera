import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Bell, BellOff, Check, ChevronDown, ChevronUp, Clapperboard, Lock, Play, RefreshCw, Search, X } from 'lucide-react';
import { TransportError, transport } from '@/adapters/transport';
import { useMemoryAccess } from '@/components/PersonalMemory';

interface DramaVersion {
  item_id: number; source_id: number; file_key: string; canonical_key: string;
  label: string; online: boolean; position: number; duration: number;
  finished: boolean; episode_label: string; where: string; unread: boolean;
}
interface DramaEpisode { season: number; number: number; label: string; missing: boolean; versions: DramaVersion[]; }
interface MyDramaItem {
  poster_url?: string; plot?: string; year?: string; genre?: string; alias?: string; basis?: string; listed?: number;
  status?: string; directory_key?: string;
  key: string; title: string; revision: string; following: boolean;
  unread: number; total: number; available: number; missing: string; note: string;
  resume: DramaVersion | null; next: DramaVersion | null; first: DramaVersion | null; episodes: DramaEpisode[];
}
export function SeriesHero({ drama, onPlay }: { drama: MyDramaItem; onPlay: (v: DramaVersion) => void }) {
  const [brokenSrc, setBrokenSrc] = useState('');
  const title = clean(drama.title) || drama.key, alias = clean(drama.alias), year = clean(drama.year);
  const genre = clean(drama.genre), basis = clean(drama.basis), plot = clean(drama.plot), note = clean(drama.note);
  const posterRaw = clean(drama.poster_url), posterSrc = posterRaw ? transport.resolveMediaUrl(posterRaw) : '';
  const showPoster = Boolean(posterSrc && brokenSrc !== posterSrc);
  const listed = num(drama.listed), total = num(drama.total);
  const missingText = drama.key.startsWith('catalog-') ? '未关联片库' : !total && !listed ? '暂无目录' : clean(drama.missing).replace(/^片库缺/, '') || (listed ? '已列出集数均已收录' : '未见中间缺集');
  const hasMissing = Boolean(drama.missing);
  const target = drama.resume ?? drama.next ?? drama.first, playTarget = canPlay(target) ? target : null;
  const targetEp = playTarget ? clean(playTarget.episode_label) : '';
  const playLabel = !playTarget ? '' : playTarget === drama.resume
    ? (playTarget.position > 0 && !playTarget.finished ? `继续看 ${targetEp ? `${targetEp} · ` : ''}${formatSec(playTarget.position)}` : `继续看${targetEp ? ` ${targetEp}` : ''}`)
    : playTarget === drama.next ? `看下一集${targetEp ? ` ${targetEp}` : ''}` : `开始播放${targetEp ? ` ${targetEp}` : ''}`;
  const watchEp = target ? clean(target.episode_label) : '', watchProg = target ? progText(target) : '';
  const watchDur = target && target.online && !target.finished && target.position > 0 && target.duration > 0 ? ` / ${formatSec(target.duration)}` : '';
  const watchText = !target ? '请选择分集' : drama.resume ? [watchEp, watchProg ? `${watchProg}${watchDur}` : ''].filter(Boolean).join(' · ') || '—'
    : drama.next ? [watchEp ? `下一集 ${watchEp}` : '下一集', watchProg].filter(Boolean).join(' · ') : [watchEp ? `起点 ${watchEp}` : '', watchProg].filter(Boolean).join(' · ') || '—';
  const stats = [
    { label: listed ? '目录已列出' : '目录', value: listed ? `${listed} 集` : drama.key.startsWith('catalog-') ? '未列出' : '仅看片库', tone: '' },
    { label: '已收', value:  `${total} 集 · ${drama.available} 集可播`, tone: '' },
    { label: '缺集', value: missingText, tone: hasMissing ? 'border-[var(--stroke-hi)] bg-[var(--card)] text-[var(--gold)]' : '' },
    { label: '观看位置', value: watchText, tone: drama.resume ? 'border-[var(--stroke-hi)] bg-[var(--soft)] text-[var(--ink)]' : '' },
  ];
  return (
    <section aria-label={title} className="relative overflow-hidden rounded-2xl border border-[var(--stroke)] bg-gradient-to-br from-[var(--soft)] to-[var(--card)] p-3 sm:p-5 lg:p-6 text-[var(--text-primary)] shadow-sm">
      <div className="grid grid-cols-[5rem_minmax(0,1fr)] sm:grid-cols-[8rem_minmax(0,1fr)] md:grid-cols-[9.5rem_minmax(0,1fr)] gap-x-3 gap-y-2.5 sm:gap-x-5 sm:gap-y-3.5 lg:gap-x-6 items-start">
        <div className="sm:row-span-3 relative aspect-[2/3] w-full rounded-xl overflow-hidden border border-[var(--stroke)] bg-[var(--card)] shadow-sm">
          {showPoster ? <img src={posterSrc} alt={title} loading="eager" decoding="async" onError={() => setBrokenSrc(posterSrc)} className="h-full w-full object-cover" /> : (
            <div className="flex h-full w-full flex-col justify-between p-2.5 sm:p-3.5 bg-gradient-to-br from-[var(--card)] to-[var(--soft)] text-[var(--text-primary)] select-none">
              <div className="flex items-center justify-between gap-1 text-[10px] sm:text-xs text-[var(--text-dim)]"><Clapperboard className="w-3.5 h-3.5 shrink-0 opacity-75" aria-hidden="true" />{year && <span className="truncate font-mono">{year}</span>}</div>
              <div className="space-y-1"><div className="h-0.5 w-6 rounded-full bg-[var(--ink)]" /><div className="text-xl sm:text-3xl text-[var(--ink)] font-bold leading-snug tracking-tight line-clamp-3 break-words">{title}</div>{genre && <div className="text-[10px] sm:text-[11px] text-[var(--text-dim)] truncate">{genre}</div>}</div>
            </div>
          )}
        </div>
        <div className="min-w-0 space-y-1.5 sm:space-y-2">
          <div><h1 className="text-base sm:text-2xl lg:text-3xl font-semibold tracking-tight leading-snug text-[var(--text-primary)] line-clamp-2 break-words">{title}</h1>{alias && <p className="mt-0.5 text-[11px] sm:text-xs text-[var(--text-dim)] truncate">{alias}</p>}</div>
          {(year || genre || basis || drama.unread > 0) && <div className="flex flex-wrap items-center gap-1.5 text-[11px] sm:text-xs text-[var(--text-dim)]">{year && <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)]">{year}</span>}{genre && <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)]">{genre}</span>}{drama.unread > 0 && <span className="px-2 py-0.5 rounded-full bg-primary/10 text-primary font-medium">{drama.unread} 未读</span>}{basis && <span className="truncate max-w-full">{basis}</span>}</div>}
          {plot && <p className="text-xs sm:text-sm text-[var(--text-dim)] leading-relaxed line-clamp-2 sm:line-clamp-3">{plot}</p>}
          {note && <p className="text-[11px] sm:text-xs text-[var(--text-dim)] line-clamp-1">{note}</p>}
        </div>
        <dl className="col-span-2 sm:col-span-1 grid grid-cols-2 lg:grid-cols-4 gap-1.5 sm:gap-2">{stats.map((s) => <div key={s.label} className={`min-w-0 rounded-xl border px-2.5 py-1.5 sm:px-3 sm:py-2 ${s.tone || 'border-[var(--stroke)] bg-[var(--card)] text-[var(--text-primary)]'}`}><dt className="text-[10px] sm:text-[11px] opacity-75">{s.label}</dt><dd className="mt-0.5 text-xs sm:text-sm font-semibold leading-snug line-clamp-2 break-words" title={s.value}>{s.value}</dd></div>)}</dl>
        {playTarget && <div className="col-span-2 sm:col-span-1"><button type="button" onClick={() => onPlay(playTarget)} className="min-h-9 sm:min-h-10 w-full sm:w-auto max-w-full px-4 sm:px-5 py-2 rounded-full bg-[var(--accent)] text-[var(--on-accent)] hover:opacity-90 text-xs sm:text-sm font-medium inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors shadow-sm"><Play className="w-3.5 h-3.5 sm:w-4 sm:h-4 fill-current shrink-0" aria-hidden="true" /><span className="truncate">{playLabel}</span></button></div>}
      </div>
    </section>
  );
}
interface ReturnMemory { scope: string; expanded: Record<string, boolean>; scrollY: number; query: string; onlyFollowing: boolean; }

let returnMemory: ReturnMemory | null = null;
const clean = (v: unknown) => (typeof v === 'string' ? v.replace(/[\u0000-\u001f\u007f]+/g, ' ').trim() : '');
const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : Number.isFinite(Number(v)) ? Number(v) : 0);
const canPlay = (v: DramaVersion | null | undefined): v is DramaVersion =>
  Boolean(v && v.online && Number.isInteger(v.item_id) && v.item_id > 0 && Number.isSafeInteger(v.source_id) && v.source_id > 0);
const progText = (v: DramaVersion) => (!v.online ? '离线' : v.finished ? '已看完' : v.position > 0 ? `看到 ${formatSec(v.position)}` : '');
const PILL = 'min-h-9 px-3 rounded-full border text-xs inline-flex items-center gap-1 cursor-pointer disabled:opacity-50';

function formatSec(sec: number): string {
  const s = Math.max(0, Math.floor(sec)), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
}
function normVersion(raw: unknown): DramaVersion | null {
  if (!raw || typeof raw !== 'object') return null;
  const v = raw as Partial<DramaVersion>, item_id = Math.trunc(num(v.item_id)), source_id = Math.trunc(num(v.source_id));
  if (item_id <= 0 || source_id <= 0 || v.file_key !== `f${source_id}`) return null;
  return {
    item_id, source_id, file_key: clean(v.file_key) || `f${source_id}`, canonical_key: clean(v.canonical_key),
    label: clean(v.label), online: v.online === true, position: Math.max(0, num(v.position)), duration: Math.max(0, num(v.duration)),
    finished: v.finished === true, episode_label: clean(v.episode_label), where: clean(v.where), unread: v.unread === true,
  };
}
function normItems(raw: unknown): MyDramaItem[] {
  const list = raw && typeof raw === 'object' ? (raw as { items?: unknown }).items : undefined;
  if (!Array.isArray(list)) return [];
  return list.filter((x): x is Partial<MyDramaItem> => Boolean(x && typeof x === 'object')).map((it, idx) => ({
    key: clean(it.key) || `drama-${idx}`, title: clean(it.title) || '未命名短剧', revision: clean(it.revision),
    following: it.following === true, unread: Math.max(0, Math.trunc(num(it.unread))),
    total: Math.max(0, Math.trunc(num(it.total))), available: Math.max(0, Math.trunc(num(it.available))),
    poster_url: clean(it.poster_url), plot: clean(it.plot), year: clean(it.year), genre: clean(it.genre),
    basis: clean(it.basis), listed: num(it.listed), status: clean(it.status), directory_key: clean(it.directory_key),
    missing: clean(it.missing), note: clean(it.note),
    resume: normVersion(it.resume), next: normVersion(it.next), first: normVersion(it.first),
    episodes: Array.isArray(it.episodes) ? it.episodes.filter(e => e && typeof e === 'object' && e.number > 0 && Number.isSafeInteger(e.number)).map(ep => {
      const season = Math.max(0, Math.trunc(num(ep.season))), number = Math.max(0, Math.trunc(num(ep.number)));
      return { season, number, missing: ep.missing === true, label: clean(ep.label) || (season > 0 ? `S${season} 第${number}集` : `第${number}集`), versions: Array.isArray(ep.versions) ? ep.versions.map(normVersion).filter((v): v is DramaVersion => v !== null) : [] };
    }) : [],
  }));
}
function playUrl(dramaKey: string, v: DramaVersion): string {
  const qs = new URLSearchParams({ key: `f${v.source_id}`, drama: dramaKey });
  if (v.position > 0 && !v.finished) qs.set('t', String(v.position));
  return `/play/${v.item_id}?${qs.toString()}`;
}
function groupSeasons(episodes: DramaEpisode[]) {
  const out: Array<{ season: number; list: DramaEpisode[] }> = [], idx = new Map<number, number>();
  for (const ep of episodes) {
    const pos = idx.get(ep.season);
    if (pos !== undefined) out[pos].list.push(ep);
    else { idx.set(ep.season, out.length); out.push({ season: ep.season, list: [ep] }); }
  }
  return out;
}
function safeError(err: unknown, fallback: string): string {
  const code = err instanceof TransportError ? err.status : 0;
  if (code === 401) return '登录状态已失效，请重新登录后查看';
  if (code === 403) return '当前账号暂不支持此操作';
  if (code === 404) return '我的短剧服务暂未就绪，请稍后刷新';
  return code === 408 || code === 504 ? '请求超时，请稍后刷新重试' : fallback;
}

export function MyDramas() {
  const { scope } = useMemoryAccess();
  const { series = '' } = useParams();
  return <ScopedMyDramas key={scope + series} series={series} />;
}

function ScopedMyDramas({ series }: { series: string }) {
  const { enabled, scope } = useMemoryAccess();
  const navigate = useNavigate();
  const mem = !series && enabled && returnMemory?.scope === scope ? returnMemory : null;
  const [items, setItems] = useState<MyDramaItem[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyKey, setBusyKey] = useState('');
  const [error, setError] = useState('');
  const [query, setQuery] = useState(() => mem?.query ?? '');
  const [onlyFollowing, setOnlyFollowing] = useState(() => mem?.onlyFollowing ?? false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>(() => mem?.expanded ?? {});
  const pendingYRef = useRef<number | null>(mem ? mem.scrollY : null);
  const snapRef = useRef({ expanded, query, onlyFollowing });
  snapRef.current = { expanded, query, onlyFollowing };
  const ctrlRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  const requestLibrary = useCallback(async (path: string, body?: Record<string, unknown>, key = '', fallback = '加载我的短剧失败，请刷新重试') => {
    if (!enabled) return;
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    const seq = ++seqRef.current;
    if (body) setBusyKey(key); else setLoading(true);
    setError('');
    try {
      const raw = await transport.request<unknown>(series.startsWith('catalog-') ? '/api/v1/short-dramas/catalog' : path, body
        ? { method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: ctrl.signal }
        : { method: 'GET', cache: 'no-store', signal: ctrl.signal });
      if (seq !== seqRef.current) return;
      if (series.startsWith('catalog-')) {
        const source = (raw as {items?: Array<{key:string;title:string;source_name:string;poster_url?:string;status?:string;
          library?: {note?:string};shelf?: {key?:string}; episodes?: Array<{number:number;season?:number}>}>}).items
          ?.find(it => it.key === series.slice(8));
        if (source?.shelf?.key) {
          navigate('/library/dramas/' + source.shelf.key, {replace:true});
          return;
        }
        const rows = source?.episodes ?? [];
        setItems(normItems({items: source ? [{key:series, title:source.title, status:source.status,
          poster_url:source.poster_url, basis:source.source_name, note:source.library?.note || '暂无已核对的片库分集',
          listed:rows.length, missing:rows.length ? '待核对' : '', episodes:rows.map(ep => ({number:ep.number,season:ep.season,missing:true}))}] : []}));
      } else setItems(normItems(raw));
    } catch (err) {
      if ((err as { name?: string })?.name !== 'AbortError' && seq === seqRef.current) setError(safeError(err, fallback));
    } finally {
      if (seq === seqRef.current) { setBusyKey(''); setLoading(false); }
    }
  }, [enabled, series, navigate]);

  useEffect(() => {
    if (!enabled) { returnMemory = null; ctrlRef.current?.abort(); setItems(null); setError(''); setExpanded({}); return; }
    if (returnMemory && returnMemory.scope !== scope) returnMemory = null;
    void requestLibrary('/api/v1/short-dramas/library');
    return () => { seqRef.current += 1; ctrlRef.current?.abort(); if (!series && enabled && scope) returnMemory = { scope, ...snapRef.current, scrollY: window.scrollY }; };
  }, [enabled, scope, requestLibrary]);
  useEffect(() => {
    if (items === null || pendingYRef.current === null) return;
    const y = pendingYRef.current; pendingYRef.current = null;
    const raf = window.requestAnimationFrame(() => window.scrollTo({ top: y }));
    return () => window.cancelAnimationFrame(raf);
  }, [items]);
  const openPlay = (dramaKey: string, v: DramaVersion) => {
    if (!canPlay(v)) return;
    if (!series) returnMemory = { scope, ...snapRef.current, scrollY: window.scrollY };
    navigate(playUrl(dramaKey, v));
  };
  const toggleOpen = (key: string) => setExpanded((prev) => ({ ...prev, [key]: !prev[key] }));
  const list = items ?? [];
  const followingCount = useMemo(() => list.filter((it) => it.following).length, [list]);
  const activeFollowing = onlyFollowing && followingCount > 0;
  const selected = list.find(item => item.key === series || (series.startsWith('item-') &&
    item.episodes.some(ep => ep.versions.some(v => String(v.item_id) === series.slice(5)))));
  useEffect(() => {
    if (series.startsWith('item-') && selected) navigate('/library/dramas/' + selected.key, { replace: true });
    else if (items && !selected && /^item-[1-9][0-9]*$/.test(series)) navigate('/item/' + series.slice(5), { replace: true });
  }, [items, series, selected, navigate]);
  const filtered = useMemo(() => {
    if (series) return selected ? [selected] : [];
    const q = query.trim().toLowerCase();
    return list.filter((it) => (!activeFollowing || it.following) && (!q || it.title.toLowerCase().includes(q) || it.note.toLowerCase().includes(q)
      || it.episodes.some((ep) => ep.label.toLowerCase().includes(q) || ep.versions.some((v) => v.where.toLowerCase().includes(q) || v.label.toLowerCase().includes(q)))));
  }, [list, activeFollowing, query, series, selected]);

  if (!enabled) {
    return (
      <section className="rounded-3xl glass-card edge-light p-6 text-center space-y-2">
        <div className="w-10 h-10 mx-auto rounded-2xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center text-[var(--ink)]"><Lock className="w-4 h-4" /></div>
        <h2 className="text-sm font-bold text-white">我的短剧已暂停显示</h2>
        <p className="text-xs text-[var(--text-dim)]">当前处于锁屏或未登录状态，已清除当前账号的短剧浏览状态。</p>
      </section>
    );
  }

  return (
    <section className="space-y-3 min-w-0">
      {series ? <>
        <div className="flex justify-between items-center text-xs text-[var(--text-dim)]">
          <button className={PILL} onClick={() => window.history.state?.idx ? navigate(-1) : navigate('/library/dramas')}>← 返回</button>
          <button className={PILL} onClick={() => navigate('/library/dramas')}>我的短剧</button>
        </div>
        {selected && <SeriesHero drama={selected} onPlay={v => openPlay(selected.key, v)} />}
      </> : <>
      <header className="flex flex-wrap gap-2 items-center justify-between">
        <div>
          <h1 className="text-xl font-bold">我的短剧</h1>
          <p className="text-xs text-[var(--text-dim)] mt-1">在看只提醒片库新到的集数，不会订阅外站或发起下载。</p>
        </div>
        <button type="button" className={PILL} onClick={() => navigate('/library')}>查看片库</button>
      </header>
      <div className="glass-card edge-light p-3.5 rounded-2xl flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[180px]">
          <Search className="w-4 h-4 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2" />
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索我的短剧、版本或位置…" aria-label="搜索我的短剧"
            className="w-full h-9 pl-9 pr-8 rounded-xl bg-[var(--bg-root)] border border-[var(--stroke)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]" />
          {query ? <button type="button" onClick={() => setQuery('')} aria-label="清空搜索" className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-dim)] hover:text-white cursor-pointer"><X className="w-3.5 h-3.5" /></button> : null}
        </div>
        {followingCount > 0 ? <button type="button" aria-pressed={activeFollowing} onClick={() => setOnlyFollowing((v) => !v)} className={`${PILL} ${activeFollowing ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold' : 'bg-white/[0.04] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white'}`}>仅看在看 ({followingCount})</button> : null}
        <button type="button" disabled={loading || Boolean(busyKey)} onClick={() => void requestLibrary('/api/v1/short-dramas/library')} className={`${PILL} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.10] text-[var(--text-primary)]`}><RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> 刷新</button>
      </div>
      </>}
      {error ? <div role="alert" className="rounded-2xl border border-[var(--stroke-hi)] bg-[var(--bg-raised)] px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--gold)]"><span>{error}</span><button type="button" onClick={() => void requestLibrary('/api/v1/short-dramas/library')} className="min-h-8 px-3 rounded-full border border-[var(--stroke)] bg-[var(--soft)] text-[var(--ink)] cursor-pointer">重新加载</button></div> : null}
      {loading && items === null ? <div className="glass-card p-6 rounded-2xl text-center text-xs text-[var(--text-dim)]">正在读取当前账号的短剧片库…</div>
      : series && items && !selected ? <p role="status">这部剧暂时无法匹配，请返回片库核对片源。</p>
      : items !== null && list.length === 0 ? (
        <div className="glass-card edge-light p-6 rounded-2xl text-center space-y-2.5">
          <Clapperboard className="w-6 h-6 mx-auto text-[var(--ink)]" />
          <p className="text-sm font-semibold text-white">片库里还没有我的短剧</p>
          <p className="text-xs text-[var(--text-dim)]">从片库导入本地或挂载短剧文件并完成扫描后，即可直接在这里续看与选集。</p>
          <div className="flex justify-center gap-2 pt-1">
            <button type="button" onClick={() => navigate('/library')} className={`${PILL} bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium`}>前往片库</button>
            <button type="button" onClick={() => void requestLibrary('/api/v1/short-dramas/library')} className={`${PILL} border-[var(--stroke)] bg-white/[0.05] text-[var(--text-primary)]`}>刷新</button>
          </div>
        </div>
      ) : items !== null && filtered.length === 0 ? (
        <div className="glass-card p-5 rounded-2xl text-center space-y-2 text-xs text-[var(--text-dim)]"><p>没有匹配的短剧</p><button type="button" onClick={() => { setQuery(''); setOnlyFollowing(false); }} className="min-h-8 px-3 rounded-full border border-[var(--stroke)] bg-[var(--soft)] text-[var(--ink)] cursor-pointer">清空筛选</button></div>
      ) : (
        <div className="space-y-3">
          {filtered.map((drama) => {
            const isOpen = Boolean(series || expanded[drama.key]);
            const primary = canPlay(drama.resume) ? { v: drama.resume, label: `继续看 ${drama.resume.episode_label}${drama.resume.position > 0 && !drama.resume.finished ? ` ${formatSec(drama.resume.position)}` : ''}`.trim() }
              : canPlay(drama.next) ? { v: drama.next, label: `下一集 ${drama.next.episode_label}`.trim() }
              : canPlay(drama.first) ? { v: drama.first, label: `从这集看 ${drama.first.episode_label}`.trim() } : null;
            const seasons = isOpen ? groupSeasons(drama.episodes) : [];
            return (
              <article key={drama.key} className="glass-card edge-light rounded-2xl p-3.5 sm:p-4 space-y-3 min-w-0">
                <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2.5 min-w-0">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {series ? <h2 className="font-bold">分季选集</h2> :
                        <button type="button" className="flex items-center gap-3 text-left hover:text-[var(--ink)] cursor-pointer" onClick={() => navigate('/library/dramas/' + drama.key)}>
                          {drama.poster_url && <img className="w-16 aspect-[2/3] rounded-lg object-cover" loading="lazy" alt="" src={transport.resolveMediaUrl(drama.poster_url)} onError={e => { e.currentTarget.hidden = true; }} />}
                          <span className="space-y-1"><strong className="block text-base break-words">{drama.title}</strong>
                            <span className="block text-xs text-[var(--ink)]">整剧详情 →</span></span>
                        </button>}
                      <span className="px-2 py-0.5 rounded-full bg-white/[0.06] text-[11px] text-[var(--text-dim)] tabular-nums">已收 {drama.total} 集{drama.available < drama.total ? ` · ${drama.total - drama.available} 集离线` : ''}</span>
                      {drama.unread > 0 ? <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[11px] font-semibold text-[var(--ink)] tabular-nums">新到 {drama.unread} 集</span> : null}
                    </div>
                    {drama.status && <p className="text-xs text-[var(--text-dim)]">{drama.status}</p>}
                    {!series && drama.missing ? <p className="text-[11px] text-[var(--gold)] break-words">{drama.missing}</p> : null}
                    {drama.note ? <p className="text-[11px] text-[var(--text-dim)] break-words">{drama.note}</p> : null}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    {series ? null : primary ? (
                      <>
                        <button type="button" onClick={() => openPlay(drama.key, primary.v)} className="min-h-9 px-3.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer hover:opacity-90"><Play className="w-3.5 h-3.5 fill-current shrink-0" /><span className="truncate max-w-44">{primary.label}</span></button>
                        <button type="button" onClick={() => navigate(`/shorts?mode=drama&drama=${encodeURIComponent(drama.key)}`)} className={`${PILL} bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium`} title="进入上下滑连刷模式顺序连播全集">连刷全集</button>
                      </>
                    )
                      : <button type="button" onClick={() => toggleOpen(drama.key)} className={`${PILL} bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium`}>{isOpen ? '在下方选集' : '展开选集'}</button>}
                    {!series.startsWith('catalog-') && <button type="button" disabled={Boolean(busyKey)} aria-pressed={drama.following} onClick={() => void requestLibrary('/api/v1/short-dramas/library/follow', { key: drama.key, enabled: !drama.following }, drama.key, '更新到库提醒失败，请稍后重试')} className={`${PILL} ${drama.following ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium' : 'bg-white/[0.04] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white'}`}>{drama.following ? <Bell className="w-3.5 h-3.5" /> : <BellOff className="w-3.5 h-3.5" />} {busyKey === drama.key ? '处理中…' : '在看 · 到库提醒'}</button>}
                    {drama.unread > 0 ? <button type="button" disabled={Boolean(busyKey)} onClick={() => void requestLibrary('/api/v1/short-dramas/library/seen', { key: drama.key, revision: drama.revision }, drama.key, '标记提醒状态失败，请稍后重试')} className={`${PILL} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.10] text-[var(--text-primary)]`}><Check className="w-3.5 h-3.5 text-[var(--ink)]" /> 清除新集提醒</button> : null}
                    {!series && <button type="button" aria-expanded={isOpen} onClick={() => toggleOpen(drama.key)} className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-dim)] hover:text-white`}>{isOpen ? <><ChevronUp className="w-3.5 h-3.5" /> 收起</> : <><ChevronDown className="w-3.5 h-3.5" /> 选集</>}</button>}
                  </div>
                </div>
                {isOpen ? (
                  <div className="pt-2.5 border-t border-[var(--stroke)] space-y-2.5">
                    {series && drama.total > 0 && <details className="text-xs text-[var(--text-dim)]">
                      <summary className="cursor-pointer py-2">核对分集与片源 · 查看单集详情</summary>
                      <div className="flex flex-wrap gap-2">{drama.episodes.flatMap(ep => ep.versions.map(v =>
                        <button type="button" key={v.source_id} className={PILL} onClick={() => navigate('/item/' + v.item_id)}>
                          {ep.label} · {v.where} · {v.label}
                        </button>))}</div>
                    </details>}
                    {seasons.length === 0 ? <p className="text-xs text-[var(--text-dim)]">暂无分集记录</p> : seasons.map((group) => (
                      <div key={group.season} className="space-y-1.5">
                        {(seasons.length > 1 || group.season > 0) ? <div className="text-[11px] font-medium text-[var(--text-dim)]">{group.season ? `第 ${group.season} 季` : '未标季'}</div> : null}
                        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-1.5">
                          {group.list.map((ep, epIdx) => {
                            const epKey = `${group.season}-${ep.number}-${epIdx}`;
                            if (ep.missing || ep.versions.length === 0) return <div key={epKey} className="min-h-10 px-2.5 py-1.5 rounded-xl border border-dashed border-[var(--stroke)] bg-white/[0.02] flex items-center justify-between gap-1 text-xs text-[var(--text-faint)]"><span className="truncate">{ep.label}</span><span className="text-[10px] text-[var(--gold)] shrink-0">{series.startsWith('catalog-') ? '未核对' : '缺集'}</span></div>;
                            if (ep.versions.length === 1) {
                              const v = ep.versions[0], ok = canPlay(v), prog = progText(v);
                              return <button key={epKey} type="button" disabled={!ok} onClick={() => openPlay(drama.key, v)} title={[ep.label, v.label, v.where, prog].filter(Boolean).join(' · ')} className={`min-h-10 px-2.5 py-1.5 rounded-xl border text-left text-xs flex flex-col justify-center gap-0.5 min-w-0 ${ok ? (v.unread ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-white cursor-pointer hover:bg-white/[0.12]' : 'bg-white/[0.06] border-[var(--stroke)] text-white/95 cursor-pointer hover:border-[var(--stroke-hi)]') : 'bg-white/[0.02] border-[var(--stroke)] text-[var(--text-dim)] opacity-60 cursor-not-allowed'}`}><span className="flex items-center gap-1 min-w-0">{ok ? <Play className="w-3 h-3 shrink-0 text-[var(--ink)] fill-current" /> : null}<span className="truncate font-medium">{ep.label}</span>{v.unread ? <span className="text-[10px] text-[var(--ink)] font-semibold shrink-0">新</span> : null}</span>{(v.label || prog) ? <span className={`text-[10px] truncate tabular-nums ${!ok ? 'text-[var(--gold)]' : 'text-[var(--text-dim)]'}`}>{[v.where, v.label, prog].filter(Boolean).join(' · ')}</span> : null}</button>;
                            }
                            return (
                              <div key={epKey} className="col-span-full rounded-xl border border-[var(--stroke)] bg-white/[0.03] p-2 space-y-1.5">
                                <div className="flex items-center gap-1.5 text-xs"><span className="font-semibold text-white">{ep.label}</span><span className="text-[10px] text-[var(--text-dim)]">{ep.versions.length} 个版本可选</span></div>
                                <div className="flex flex-wrap gap-1.5">
                                  {ep.versions.map((v, vIdx) => {
                                    const ok = canPlay(v), prog = progText(v);
                                    return <button key={`${v.item_id}-${v.source_id}-${vIdx}`} type="button" disabled={!ok} onClick={() => openPlay(drama.key, v)} title={[v.label || `版本 ${vIdx + 1}`, v.where, prog].filter(Boolean).join(' · ')} className={`min-h-9 px-2.5 py-1 rounded-lg border text-xs inline-flex items-center gap-1.5 max-w-full ${ok ? 'bg-white/[0.07] border-[var(--stroke-hi)] text-white cursor-pointer hover:bg-white/[0.14]' : 'bg-white/[0.02] border-[var(--stroke)] text-[var(--text-dim)] opacity-60 cursor-not-allowed'}`}>{ok ? <Play className="w-3 h-3 shrink-0 text-[var(--ink)] fill-current" /> : null}<span className="truncate">{v.label || `版本 ${vIdx + 1}`}</span>{v.where ? <span className="text-[10px] text-[var(--text-faint)] truncate max-w-28">{v.where}</span> : null}{prog ? <span className={`text-[10px] shrink-0 tabular-nums ${!ok ? 'text-[var(--gold)]' : 'text-[var(--text-dim)]'}`}>{prog}</span> : null}{v.unread ? <span className="text-[10px] text-[var(--ink)] font-semibold shrink-0">新</span> : null}</button>;
                                  })}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : null}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

/** Adjacent episode only. A gap, season change or choice between copies returns to the shelf. */
export function EpisodeStep({ series, item, source }: { series: string; item: number; source: number }) {
  const { enabled, scope } = useMemoryAccess();
  const navigate = useNavigate();
  const [match, setMatch] = useState<{key: string; next?: DramaVersion} | null>(null);
  const key = [scope, series, item, source].join('/');
  useEffect(() => {
    if (!enabled || !/^[a-f0-9]{24}$/.test(series) || !source) return;
    const ctrl = new AbortController();
    const read = () => {
      void transport.request('/api/v1/short-dramas/library', { signal: ctrl.signal, cache:'no-store' })
        .then(raw => {
          if (ctrl.signal.aborted) return;
          const shelf = normItems(raw).find(x => x.key === series);
          const current = shelf?.episodes.find(ep => ep.versions.some(v => v.item_id === item && v.source_id === source));
          if (!shelf || !current) return setMatch(null);
          const next = shelf.episodes.find(ep => ep.season === current.season && ep.number === current.number + 1);
          const choices = next?.versions.filter(canPlay) ?? [];
          setMatch({ key, next: choices.length === 1 ? choices[0] : undefined });
        }).catch(() => { if (!ctrl.signal.aborted) setMatch(null); });
    };
    read();
    window.addEventListener('focus', read);
    return () => { ctrl.abort(); window.removeEventListener('focus', read); };
  }, [enabled, series, item, source, key]);
  if (!enabled || match?.key !== key) return null;
  const next = match.next;
  return <button type="button" className={PILL + ' text-[var(--ink)] bg-[var(--soft)] border-[var(--stroke)]'}
    title={next ? `下一集 · ${next.episode_label}` : '返回我的短剧选集'}
    onClick={() => navigate(next ? playUrl(series, next) : '/library/dramas/' + series, { replace: true })}>
      {next ? '下一集' : '选集'}
    </button>;
}
