import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  ChevronLeft,
  ChevronRight,
  EyeOff,
  FileSearch,
  FolderOpen,
  Lock,
  RefreshCw,
  RotateCcw,
  Search,
  Settings2,
  X,
} from 'lucide-react';
import { TransportError, transport } from '@/adapters/transport';
import { useMemoryAccess } from '@/components/PersonalMemory';

type ReviewGroup = 'pending' | 'kept' | 'ignored' | 'missing' | 'small';
type ReviewAction = 'keep' | 'ignore' | 'reset';

interface ReviewItem {
  item_id: number;
  source_id: number;
  stamp: string;
  title: string;
  number: string;
  filename: string;
  library: string;
  reason: string;
  state: ReviewGroup;
  online: boolean;
  missing: boolean;
  size_bytes: number | null;
  duration: number | null;
  where: string;
}

interface ReviewCounts {
  pending: number;
  kept: number;
  ignored: number;
  missing: number;
  small: number;
}

interface ReviewPayload {
  items: ReviewItem[];
  total: number;
  offset: number;
  counts: ReviewCounts;
  can_manage: boolean;
}

interface ReturnMemory {
  scope: string;
  group: ReviewGroup;
  query: string;
  offset: number;
  scrollY: number;
}

const PAGE_SIZE = 30;
const GROUPS: Array<{ key: ReviewGroup; label: string; empty: string }> = [
  { key: 'pending', label: '待核对', empty: '暂无需要核对的文件，也可以按体积查看小文件。' },
  { key: 'missing', label: '原位置找不到', empty: '当前没有原位置找不到的片源。' },
  { key: 'small', label: '不超过 16 MiB', empty: '没有已知不超过 16 MiB 的片源文件。' },
  { key: 'kept', label: '已保留', empty: '还没有手动保留的片源记录。' },
  { key: 'ignored', label: '已忽略', empty: '还没有忽略提示的片源记录。' },
];
const VALID_GROUPS = new Set<ReviewGroup>(['pending', 'kept', 'ignored', 'missing', 'small']);
const PILL = 'min-h-8 px-3 rounded-full border text-xs inline-flex items-center gap-1 cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed transition-colors';

let returnMemory: ReturnMemory | null = null;

const clean = (v: unknown) => (typeof v === 'string' ? v.replace(/[\u0000-\u001f\u007f]+/g, ' ').trim() : '');
const posNum = (v: unknown): number | null => {
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) && n > 0 ? n : null;
};
const nonNegInt = (v: unknown) => {
  const n = Math.trunc(Number(v));
  return Number.isFinite(n) && n >= 0 ? n : 0;
};

function formatBytes(bytes: number | null): string {
  if (bytes === null) return '大小未知';
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(bytes >= 10 * 1024 ** 3 ? 1 : 2)} GiB`;
  if (bytes >= 1024 ** 2) {
    const mib = bytes / 1024 ** 2;
    return `${mib < 10 && !Number.isInteger(mib) ? Number(mib.toFixed(1)) : Math.round(mib)} MiB`;
  }
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KiB`;
  return `${Math.round(bytes)} B`;
}

function formatDuration(sec: number | null): string {
  if (sec === null) return '时长未知';
  const total = Math.round(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
}

function normGroup(raw: unknown, fallback: ReviewGroup): ReviewGroup {
  return typeof raw === 'string' && VALID_GROUPS.has(raw as ReviewGroup) ? (raw as ReviewGroup) : fallback;
}

function normalizePayload(raw: unknown, fallbackGroup: ReviewGroup): ReviewPayload {
  const obj = (raw && typeof raw === 'object' ? raw : {}) as Partial<ReviewPayload>;
  const rawCounts = (obj.counts && typeof obj.counts === 'object' ? obj.counts : {}) as Partial<ReviewCounts>;
  const items: ReviewItem[] = Array.isArray(obj.items)
    ? obj.items
        .filter(x => x && typeof x === 'object')
        .map((it) => {
          const source_id = Math.trunc(Number(it.source_id));
          if (!Number.isSafeInteger(source_id) || source_id <= 0) return null;
          const item_id = Math.trunc(Number(it.item_id));
          return {
            item_id: Number.isSafeInteger(item_id) && item_id > 0 ? item_id : 0,
            source_id,
            stamp: clean(it.stamp),
            title: clean(it.title),
            number: clean(it.number),
            filename: clean(it.filename) || '未命名文件',
            library: clean(it.library),
            reason: clean(it.reason),
            state: normGroup(it.state, fallbackGroup),
            online: it.online === true,
            missing: it.missing === true,
            size_bytes: posNum(it.size_bytes),
            duration: posNum(it.duration),
            where: clean(it.where),
          };
        })
        .filter((x): x is ReviewItem => x !== null)
    : [];

  return {
    items,
    total: nonNegInt(obj.total),
    offset: nonNegInt(obj.offset),
    counts: {
      pending: nonNegInt(rawCounts.pending),
      kept: nonNegInt(rawCounts.kept),
      ignored: nonNegInt(rawCounts.ignored),
      missing: nonNegInt(rawCounts.missing),
      small: nonNegInt(rawCounts.small),
    },
    can_manage: obj.can_manage === true,
  };
}

function safeError(err: unknown, fallback: string): string {
  const code = err instanceof TransportError ? err.status : 0;
  if (code === 401) return '登录状态已失效，请重新登录后查看';
  if (code === 403) return '当前账号暂无权限执行此操作';
  if (code === 404) return '该条记录已变动或服务暂未就绪，请刷新确认';
  if (code === 409) return '该文件状态已发生变化，已为您刷新最新列表';
  if (code === 408 || code === 504) return '请求超时，请稍后刷新重试';
  return fallback;
}

export function SourceReview() {
  const { scope } = useMemoryAccess();
  return <ScopedSourceReview key={scope} />;
}

function ScopedSourceReview() {
  const { enabled, scope } = useMemoryAccess();
  const navigate = useNavigate();
  const location = useLocation();
  const mem = enabled && returnMemory?.scope === scope ? returnMemory : null;

  const [group, setGroup] = useState<ReviewGroup>(() => mem?.group ?? 'pending');
  const [input, setInput] = useState(() => mem?.query ?? '');
  const [query, setQuery] = useState(() => mem?.query ?? '');
  const [offset, setOffset] = useState(() => mem?.offset ?? 0);
  const [data, setData] = useState<ReviewPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState(0);
  const [purgingAds, setPurgingAds] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const pendingYRef = useRef<number | null>(mem ? mem.scrollY : null);
  const snapRef = useRef({ group, query, offset });
  snapRef.current = { group, query, offset };
  const ctrlRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    const t = window.setTimeout(() => {
      const next = input.trim();
      if (next !== query) {
        setOffset(0);
        setQuery(next);
      }
    }, 280);
    return () => window.clearTimeout(t);
  }, [input, query]);

  const fetchList = useCallback(
    async (targetGroup: ReviewGroup, targetQuery: string, targetOffset: number) => {
      if (!enabled) return;
      ctrlRef.current?.abort();
      const ctrl = new AbortController();
      ctrlRef.current = ctrl;
      const seq = ++seqRef.current;
      setLoading(true);
      setBusyId(0);
      setError('');
      const qs = new URLSearchParams({ group: targetGroup, offset: String(targetOffset) });
      if (targetQuery) qs.set('q', targetQuery);
      try {
        const raw = await transport.request<unknown>(`/api/v1/source-review?${qs.toString()}`, {
          method: 'GET',
          cache: 'no-store',
          signal: ctrl.signal,
        });
        if (ctrl.signal.aborted || seq !== seqRef.current) return;
        const next = normalizePayload(raw, targetGroup);
        if (next.total > 0 && targetOffset >= next.total) {
          const prevOffset = Math.max(0, Math.floor((next.total - 1) / PAGE_SIZE) * PAGE_SIZE);
          if (prevOffset !== targetOffset) {
            setOffset(prevOffset);
            return;
          }
        }
        setData(next);
      } catch (err) {
        if (ctrl.signal.aborted || seq !== seqRef.current) return;
        setData(null);
        setError(safeError(err, '加载片源核对列表失败，请刷新重试'));
      } finally {
        if (!ctrl.signal.aborted && seq === seqRef.current) setLoading(false);
      }
    },
    [enabled],
  );

  useEffect(() => {
    if (!enabled) {
      returnMemory = null;
      ctrlRef.current?.abort();
      setData(null);
      setError('');
      setNotice('');
      setBusyId(0);
      return;
    }
    if (returnMemory && returnMemory.scope !== scope) returnMemory = null;
    void fetchList(group, query, offset);
    return () => {
      seqRef.current += 1;
      ctrlRef.current?.abort();
      if (enabled && scope) {
        returnMemory = { scope, ...snapRef.current, scrollY: window.scrollY };
      }
    };
  }, [enabled, scope, group, query, offset, fetchList]);

  useEffect(() => {
    if (data === null || pendingYRef.current === null) return;
    const y = pendingYRef.current;
    pendingYRef.current = null;
    const raf = window.requestAnimationFrame(() => window.scrollTo({ top: y }));
    return () => window.cancelAnimationFrame(raf);
  }, [data]);

  const submitAction = async (row: ReviewItem, action: ReviewAction) => {
    if (!enabled || !data?.can_manage || purgingAds || busyId !== 0 || loading) return;
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    const seq = ++seqRef.current;
    setBusyId(row.source_id);
    setError('');
    setNotice('');
    try {
      await transport.request<{ ok?: boolean }>(`/api/v1/source-review/${row.source_id}`, {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ stamp: row.stamp, action }),
        signal: ctrl.signal,
      });
      if (ctrl.signal.aborted || seq !== seqRef.current) return;
      setBusyId(0);
      setNotice(action === 'keep' ? '已保留这份文件，后续扫描不再重复提示' : action === 'ignore' ? '已忽略该条提醒，文件与片源保持不动' : '已恢复核对状态');
      void fetchList(group, query, offset);
    } catch (err) {
      if (ctrl.signal.aborted || seq !== seqRef.current) return;
      const code = err instanceof TransportError ? err.status : 0;
      setBusyId(0);
      if (code === 409 || code === 404) {
        setNotice(safeError(err, '该文件状态已变化，已为您刷新最新列表'));
        void fetchList(group, query, offset);
      } else {
        setError(safeError(err, '提交核对结果失败，请刷新后再试'));
      }
    }
  };

  const purgeKnownAds = useCallback(async () => {
    if (!enabled || !data?.can_manage || purgingAds || busyId !== 0 || loading) return;
    if (!window.confirm('清理所有片库中已识别的广告和花絮索引？这会影响所有用户，不限于当前筛选。已手动保留的记录和磁盘文件都不会删除。')) return;
    setPurgingAds(true);
    setNotice('');
    try {
      const res = await transport.request<{ ok?: boolean; purged_catalog_sources: number; purged_inbox: number }>(
        '/api/v1/triage/batch',
        { method: 'POST', body: JSON.stringify({ ids: [], action: 'purge_sidecars' }) },
      );
      if (!res?.ok || !Number.isInteger(res.purged_catalog_sources) || !Number.isInteger(res.purged_inbox)) {
        setNotice('暂时无法确认清理结果，请刷新片源列表核对。');
        return;
      }
      const removed = res.purged_catalog_sources;
      setNotice(removed || res.purged_inbox
        ? `已移除 ${removed} 条片源索引，忽略 ${res.purged_inbox} 条待处理记录。磁盘文件未动。`
        : '未发现可自动清理的已知广告或花絮记录。');
      if (offset) setOffset(0);
      else await fetchList(group, query, 0);
    } catch {
      setNotice('清理已知广告记录失败，请稍后重试。');
    } finally {
      setPurgingAds(false);
    }
  }, [enabled, data, purgingAds, busyId, loading, fetchList, group, query, offset]);

  const backToLibrary = () => {
    if (location.key !== 'default') navigate(-1);
    else navigate('/library');
  };

  const openDetailFiles = (itemId: number, sourceId: number) => {
    if (itemId <= 0) return;
    if (enabled && scope) returnMemory = { scope, ...snapRef.current, scrollY: window.scrollY };
    navigate(`/item/${itemId}?tab=files&arrival=${sourceId}&via=review`);
  };

  const switchGroup = (next: ReviewGroup) => {
    setGroup(next);
    setOffset(0);
    setNotice('');
  };

  if (!enabled) {
    return (
      <section className="rounded-3xl glass-card edge-light p-6 text-center space-y-2">
        <div className="w-10 h-10 mx-auto rounded-2xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center text-[var(--ink)]">
          <Lock className="w-4 h-4" />
        </div>
        <h2 className="text-sm font-bold text-white">片源核对已暂停显示</h2>
        <p className="text-xs text-[var(--text-dim)]">当前处于锁屏或未登录状态，已清除当前账号的核对列表与状态。</p>
      </section>
    );
  }

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const counts = data?.counts ?? { pending: 0, kept: 0, ignored: 0, missing: 0, small: 0 };
  const canManage = Boolean(data?.can_manage);
  const currentGroupMeta = GROUPS.find((g) => g.key === group) ?? GROUPS[0];
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

  return (
    <section className="space-y-3 min-w-0">
      <header className="flex flex-wrap items-start justify-between gap-2.5">
        <div className="min-w-0 space-y-1">
          <h1 className="text-xl font-bold text-white">片源核对</h1>
          <p className="text-xs text-[var(--text-dim)] leading-relaxed">
            小文件也可能是正常短片。保留或忽略只影响自己的提示，不删除文件。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          {canManage ? (
            <>
              <button
                type="button"
                disabled={purgingAds || busyId !== 0 || loading}
                onClick={() => void purgeKnownAds()}
                title="仅从片库索引中移除已知推广小广告与花絮记录，不删除磁盘上的任何文件，已手动保留的记录不受影响"
                className={`${PILL} border-[var(--stroke-hi)] bg-[var(--soft)] hover:bg-[rgba(var(--accent-rgb),0.26)] text-[var(--ink)]`}
              >
                <EyeOff className="w-3.5 h-3.5" /> {purgingAds ? '清理中…' : '清理已知广告'}
              </button>
              <button type="button" onClick={() => navigate('/admin?tab=sources')} className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-dim)] hover:text-white`}>
                <Settings2 className="w-3.5 h-3.5" /> 管理片源
              </button>
            </>
          ) : null}
          <button type="button" onClick={backToLibrary} className={`${PILL} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.10] text-[var(--text-primary)]`}>
            <ArrowLeft className="w-3.5 h-3.5" /> 返回片库
          </button>
        </div>
      </header>

      <div className="glass-card edge-light rounded-2xl p-3 space-y-2.5">
        <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="片源核对分组">
          {GROUPS.map((g) => {
            const active = group === g.key;
            return (
              <button
                key={g.key}
                type="button"
                role="tab"
                aria-selected={active}
                disabled={purgingAds || busyId !== 0}
                onClick={() => switchGroup(g.key)}
                className={`${PILL} ${active ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-semibold' : 'bg-white/[0.04] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white'}`}
              >
                <span>{g.label}</span>
                <span className="tabular-nums opacity-85">{counts[g.key]}</span>
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[180px]">
            <Search className="w-4 h-4 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="search"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  const next = input.trim();
                  setOffset(0);
                  setQuery(next);
                }
              }}
              placeholder="搜文件名、片名、番号或片库…"
              maxLength={180} disabled={purgingAds || busyId !== 0} aria-label="搜索待核对片源"
              className="[&::-webkit-search-cancel-button]:hidden w-full h-9 pl-9 pr-8 rounded-xl bg-[var(--bg-root)] border border-[var(--stroke)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
            />
            {input ? (
              <button
                type="button"
                disabled={purgingAds || busyId !== 0} aria-label="清空搜索"
                onClick={() => { setInput(''); setQuery(''); setOffset(0); }}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            ) : null}
          </div>
          <button
            type="button"
            disabled={purgingAds || loading || busyId !== 0}
            onClick={() => void fetchList(group, query, offset)}
            className={`${PILL} min-h-9 border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.10] text-[var(--text-primary)]`}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> 刷新
          </button>
        </div>

        {group === 'missing' ? (
          <p className="text-[11px] text-[var(--text-dim)] flex flex-wrap items-center gap-1.5">
            <AlertTriangle className="w-3.5 h-3.5 text-[var(--gold)] shrink-0" />
            <span>原位置找不到的记录会继续保留，不会自动清理；若因挪动目录或磁盘变动导致，请到管理片源检查路径与挂载状态。</span>
          </p>
        ) : group === 'small' ? (
          <p className="text-[11px] text-[var(--text-dim)]">
            此处列出所有已知体积不超过 16 MiB 的片源，便于与待核对线索对照查看，同样不以体积直接判定广告。
          </p>
        ) : null}
      </div>

      {error ? (
        <div role="alert" className="rounded-2xl border border-[var(--stroke-hi)] bg-[var(--bg-raised)] px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--gold)]">
          <span>{error}</span>
          <button type="button" onClick={() => void fetchList(group, query, offset)} className={`${PILL} border-[var(--stroke)] bg-[var(--soft)] text-[var(--ink)]`}>
            重试
          </button>
        </div>
      ) : null}

      {notice ? (
        <div role="status" aria-live="polite" className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-2 flex items-center justify-between gap-2 text-xs text-[var(--ink)]">
          <span>{notice}</span>
          <button type="button" aria-label="关闭提示" onClick={() => setNotice('')} className="text-[var(--text-dim)] hover:text-white cursor-pointer">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      ) : null}

      {loading && data === null ? (
        <div className="glass-card rounded-2xl p-6 text-center text-xs text-[var(--text-dim)]">正在读取片源核对记录…</div>
      ) : data !== null && items.length === 0 ? (
        <div className="glass-card edge-light rounded-2xl p-6 text-center space-y-2">
          <FileSearch className="w-6 h-6 mx-auto text-[var(--ink)]" />
          <p className="text-sm font-semibold text-white">{query ? '没有匹配的片源记录' : currentGroupMeta.empty}</p>
          {query ? (
            <button type="button" onClick={() => { setInput(''); setQuery(''); setOffset(0); }} className={`${PILL} border-[var(--stroke)] bg-[var(--soft)] text-[var(--ink)]`}>
              清空搜索
            </button>
          ) : null}
        </div>
      ) : (
        <div className="space-y-2">
          {items.map((row) => {
            const isBusy = busyId === row.source_id;
            const workLabel = [row.title.includes(row.number) ? '' : row.number, row.title].filter(Boolean).join(' · ') || '未归属条目';
            const locLabel = [row.library, row.where].filter(Boolean).join(' · ');
            const isArchived = row.state === 'kept' || row.state === 'ignored';
            return (
              <article key={row.source_id} className="glass-card rounded-2xl px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 min-w-0">
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                    <span title={row.filename} className="text-xs sm:text-sm font-semibold text-white break-all line-clamp-1">
                      {row.filename}
                    </span>
                    {row.missing ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-[var(--bg-root)] border border-[var(--stroke-hi)] text-[10px] font-medium text-[var(--gold)] shrink-0">
                        原位置找不到
                      </span>
                    ) : !row.online ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-[var(--bg-root)] border border-[var(--stroke)] text-[10px] text-[var(--gold)] shrink-0">
                        磁盘离线
                      </span>
                    ) : null}
                    {row.state === 'kept' ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-[var(--soft)] text-[10px] text-[var(--ink)] shrink-0">已保留</span>
                    ) : row.state === 'ignored' ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-white/[0.06] text-[10px] text-[var(--text-dim)] shrink-0">已忽略</span>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--text-dim)] min-w-0">
                    <span title={workLabel} className="truncate max-w-full sm:max-w-[20rem] text-[var(--text-primary)]/90">
                      {workLabel}
                    </span>
                    {locLabel ? (
                      <span title={locLabel} className="truncate max-w-full sm:max-w-[16rem] text-[var(--text-faint)]">
                        {locLabel}
                      </span>
                    ) : null}
                    <span className="tabular-nums shrink-0">
                      {formatBytes(row.size_bytes)} · {formatDuration(row.duration)}
                    </span>
                  </div>

                  {row.reason || row.missing ? (
                    <p className="text-[11px] text-[var(--text-faint)] leading-snug break-words">
                      {row.reason ? `线索：${row.reason}` : '原位置找不到该文件，记录仍保留。'}
                    </p>
                  ) : null}
                </div>

                <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                  {row.item_id > 0 ? (
                    <button
                      type="button"
                      onClick={() => openDetailFiles(row.item_id, row.source_id)}
                      className={`${PILL} border-[var(--stroke)] bg-white/[0.05] hover:bg-white/[0.11] text-[var(--text-primary)]`}
                    >
                      <FolderOpen className="w-3.5 h-3.5 text-[var(--ink)]" /> 查看文件
                    </button>
                  ) : null}
                  {row.missing && canManage ? (
                    <button
                      type="button"
                      onClick={() => navigate('/admin?tab=sources')}
                      className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-dim)] hover:text-white`}
                    >
                      检查片源
                    </button>
                  ) : null}
                  {canManage ? (
                    isArchived ? (
                      <button
                        type="button"
                        disabled={purgingAds || busyId !== 0}
                        title="恢复到待核对状态"
                        onClick={() => void submitAction(row, 'reset')}
                        className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.10] text-[var(--text-dim)] hover:text-white`}
                      >
                        <RotateCcw className="w-3.5 h-3.5" /> {isBusy ? '处理中…' : '恢复核对'}
                      </button>
                    ) : (
                      <>
                        {!row.missing ? (
                          <button
                            type="button"
                            disabled={purgingAds || busyId !== 0}
                            title="保留正常片源且以后不再提示"
                            onClick={() => void submitAction(row, 'keep')}
                            className={`${PILL} bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium hover:bg-white/[0.12]`}
                          >
                            <Check className="w-3.5 h-3.5" /> {isBusy ? '处理中…' : '保留正常'}
                          </button>
                        ) : null}
                        <button
                          type="button"
                          disabled={purgingAds || busyId !== 0}
                          title="仅忽略核对或失效提醒，保留片源和文件"
                          onClick={() => void submitAction(row, 'ignore')}
                          className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.10] text-[var(--text-dim)] hover:text-white`}
                        >
                          <EyeOff className="w-3.5 h-3.5" /> {row.missing ? '忽略提醒' : '忽略提示'}
                        </button>
                      </>
                    )
                  ) : null}
                </div>
              </article>
            );
          })}
        </div>
      )}

      {data !== null && total > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs text-[var(--text-dim)]">
          <button
            type="button"
            disabled={offset <= 0 || loading || busyId !== 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-primary)]`}
          >
            <ChevronLeft className="w-3.5 h-3.5" /> 上一页
          </button>
          <span className="tabular-nums">第 {currentPage} / {totalPages} 页 · 共 {total} 条</span>
          <button
            type="button"
            disabled={offset + PAGE_SIZE >= total || loading || busyId !== 0}
            onClick={() => setOffset(offset + PAGE_SIZE)}
            className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-primary)]`}
          >
            下一页 <ChevronRight className="w-3.5 h-3.5" />
          </button>
        </div>
      ) : null}
    </section>
  );
}
