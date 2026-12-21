import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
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

type ReviewGroup = 'pending' | 'kept' | 'ignored' | 'missing' | 'small' | 'removed';
type ReviewAction = 'keep' | 'ignore' | 'reset';
type BatchAction = 'remove' | 'restore';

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
  can_remove: boolean;
  block_reason: string;
}

interface ReviewCounts {
  pending: number;
  kept: number;
  ignored: number;
  missing: number;
  small: number;
  removed: number;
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

type ConfirmState =
  | { kind: 'remove'; rows: ReviewItem[] }
  | { kind: 'purge_legacy' };

const PAGE_SIZE = 30;
const MAX_BATCH = 30;
const EMPTY_COUNTS: ReviewCounts = {
  pending: 0,
  kept: 0,
  ignored: 0,
  missing: 0,
  small: 0,
  removed: 0,
};
const GROUPS: Array<{ key: ReviewGroup; label: string; empty: string }> = [
  { key: 'pending', label: '待核对', empty: '暂无需要核对的文件，也可以按体积查看小文件。' },
  { key: 'missing', label: '原位置找不到', empty: '当前没有原位置找不到的片源。' },
  { key: 'small', label: '不超过 16 MiB', empty: '没有已知不超过 16 MiB 的片源文件。' },
  { key: 'kept', label: '已保留', empty: '还没有手动保留的片源记录。' },
  { key: 'ignored', label: '已忽略', empty: '还没有忽略提示的片源记录。' },
  { key: 'removed', label: '已移出', empty: '还没有手动移出片库的记录。' },
];
const VALID_GROUPS = new Set<ReviewGroup>(['pending', 'kept', 'ignored', 'missing', 'small', 'removed']);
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
            can_remove: it.can_remove === true,
            block_reason: clean(it.block_reason),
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
      removed: nonNegInt(rawCounts.removed),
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

function safeBatchError(err: unknown, action: BatchAction): string {
  const code = err instanceof TransportError ? err.status : 0;
  if (code === 401) return '登录状态已失效，整批未改动，请重新登录后查看';
  if (code === 403) return '当前账号暂无权限执行此操作，整批未改动';
  if (code === 404) return '部分记录已变动或暂不可操作，整批未改动，已刷新列表，请重新核对';
  if (code === 409) return '部分文件状态已发生变化，整批未改动，已刷新列表，请重新核对';
  if (code === 408 || code === 504) return '请求超时，状态暂未确认，请刷新列表核对后再试';
  return action === 'remove'
    ? '移出片库结果待确认，请刷新列表核对'
    : '恢复片源结果待确认，请刷新列表核对';
}

function canSelectForRemove(row: ReviewItem, canManage: boolean, activeGroup: ReviewGroup): boolean {
  if (!canManage || activeGroup === 'removed') return false;
  if (row.state === 'removed' || row.state === 'kept' || row.state === 'ignored' || row.missing) return false;
  return row.can_remove === true;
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
  const [batchBusy, setBatchBusy] = useState(false);
  const [purgingAds, setPurgingAds] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(() => new Set());
  const [confirmState, setConfirmState] = useState<ConfirmState | null>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const isMutating = purgingAds || batchBusy || busyId !== 0;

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
        setSelectedIds(new Set());
        setConfirmState(null);
        setQuery(next);
      }
    }, 280);
    return () => window.clearTimeout(t);
  }, [input, query]);

  useEffect(() => {
    if (!confirmState) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !isMutating) setConfirmState(null);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [confirmState, isMutating]);

  const fetchList = useCallback(
    async (targetGroup: ReviewGroup, targetQuery: string, targetOffset: number) => {
      if (!enabled) return;
      ctrlRef.current?.abort();
      const ctrl = new AbortController();
      ctrlRef.current = ctrl;
      const seq = ++seqRef.current;
      setLoading(true);
      setBusyId(0);
      setBatchBusy(false);
      setSelectedIds(new Set());
      setConfirmState(null);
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
      setBatchBusy(false);
      setPurgingAds(false);
      setSelectedIds(new Set());
      setConfirmState(null);
      setMoreOpen(false);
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
    if (!enabled || !data?.can_manage || isMutating || loading) return;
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
      setNotice(
        action === 'keep'
          ? '已保留这份文件，后续扫描不再重复提示，也不会被自动清理'
          : action === 'ignore'
            ? '已忽略该条提醒，文件与片源保持不动'
            : '已恢复核对状态',
      );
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

  const submitBatch = async (action: BatchAction, rows: ReviewItem[]) => {
    if (!enabled || !data?.can_manage || isMutating || loading) return;
    const seen = new Set<number>();
    const validRows = rows.filter((r) => {
      if (r.source_id <= 0 || seen.has(r.source_id)) return false;
      if (action === 'remove' && !canSelectForRemove(r, true, group)) return false;
      seen.add(r.source_id);
      return true;
    });
    if (validRows.length !== rows.length || validRows.length === 0 || validRows.length > MAX_BATCH) return;

    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    const seq = ++seqRef.current;
    setBatchBusy(true);
    setBusyId(validRows.length === 1 ? validRows[0].source_id : 0);
    setError('');
    setNotice('');
    try {
      const res = await transport.request<{ ok?: boolean; changed?: number }>('/api/v1/source-review/batch', {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action,
          items: validRows.map((r) => ({ source_id: r.source_id, stamp: r.stamp })),
        }),
        signal: ctrl.signal,
      });
      if (ctrl.signal.aborted || seq !== seqRef.current) return;
      setBatchBusy(false);
      setBusyId(0);
      setConfirmState(null);
      if (res?.ok !== true || typeof res.changed !== 'number' || !Number.isInteger(res.changed) || res.changed !== validRows.length) {
        setNotice('操作结果未能确认，已刷新列表，请重新核对');
        void fetchList(group, query, offset);
        return;
      }
      const changed = res.changed;
      if (action === 'remove') {
        setNotice(
          validRows.length === 1
            ? `已将「${validRows[0].filename}」移出片库（所有成员不可见，原文件未删），可在「已移出」恢复`
            : `已将 ${changed} 条片源移出片库（所有成员不可见，原文件未删），可在「已移出」恢复`,
        );
      } else {
        setNotice(
          validRows.length === 1
            ? `已恢复「${validRows[0].filename}」到片库（按原权限可见）`
            : `已恢复 ${changed} 条片源到片库（按原权限可见）`,
        );
      }
      void fetchList(group, query, offset);
    } catch (err) {
      if (ctrl.signal.aborted || seq !== seqRef.current) return;
      const code = err instanceof TransportError ? err.status : 0;
      setBatchBusy(false);
      setBusyId(0);
      setConfirmState(null);
      if (code === 409 || code === 404) {
        setNotice(safeBatchError(err, action));
        void fetchList(group, query, offset);
      } else {
        setError(safeBatchError(err, action));
      }
    }
  };

  const purgeKnownAds = useCallback(async () => {
    if (!enabled || !data?.can_manage || isMutating || loading) return;
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    const seq = ++seqRef.current;
    setPurgingAds(true);
    setError('');
    setNotice('');
    try {
      const res = await transport.request<{ ok?: boolean; purged_catalog_sources: number; purged_inbox: number }>(
        '/api/v1/triage/batch',
        { method: 'POST', body: JSON.stringify({ ids: [], action: 'purge_sidecars' }), signal: ctrl.signal },
      );
      if (ctrl.signal.aborted || seq !== seqRef.current) return;
      setPurgingAds(false);
      setConfirmState(null);
      setMoreOpen(false);
      setSelectedIds(new Set());
      if (!res?.ok || !Number.isInteger(res.purged_catalog_sources) || !Number.isInteger(res.purged_inbox)) {
        setNotice('暂时无法确认清理结果，请刷新片源列表核对。');
        return;
      }
      const removed = res.purged_catalog_sources;
      setNotice(removed || res.purged_inbox
        ? `已移除 ${removed} 条片源索引，忽略 ${res.purged_inbox} 条待处理记录。磁盘文件未动。`
        : '未发现可自动清理的已知广告或花絮记录。');
      if (offset) setOffset(0);
      else void fetchList(group, query, 0);
    } catch {
      if (ctrl.signal.aborted || seq !== seqRef.current) return;
      setPurgingAds(false);
      setConfirmState(null);
      setNotice('清理已知广告记录失败，请稍后重试。');
    }
  }, [enabled, data, isMutating, loading, fetchList, group, query, offset]);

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
    setSelectedIds(new Set());
    setConfirmState(null);
    setNotice('');
  };

  const changePage = (nextOffset: number) => {
    setSelectedIds(new Set());
    setConfirmState(null);
    setOffset(nextOffset);
  };

  const clearSearch = () => {
    setInput('');
    setQuery('');
    setOffset(0);
    setSelectedIds(new Set());
    setConfirmState(null);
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
  const counts = data?.counts ?? EMPTY_COUNTS;
  const canManage = Boolean(data?.can_manage);
  const currentGroupMeta = GROUPS.find((g) => g.key === group) ?? GROUPS[0];
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

  const removableRows = items.filter((row) => canSelectForRemove(row, canManage, group));
  const selectableCapRows = removableRows.slice(0, MAX_BATCH);
  const selectedRows = removableRows.filter((row) => selectedIds.has(row.source_id));
  const selectedCount = selectedRows.length;
  const allPageRemovableSelected =
    selectableCapRows.length > 0 && selectableCapRows.every((row) => selectedIds.has(row.source_id));
  const showBatchBar = canManage && group !== 'removed' && removableRows.length > 0;

  const toggleSelectRow = (sourceId: number) => {
    if (isMutating || loading) return;
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(sourceId)) {
        next.delete(sourceId);
      } else {
        if (next.size >= MAX_BATCH) {
          setNotice(`单次批量移出最多选择 ${MAX_BATCH} 条`);
          return prev;
        }
        next.add(sourceId);
      }
      return next;
    });
  };

  const toggleSelectAllPage = () => {
    if (isMutating || loading || selectableCapRows.length === 0) return;
    if (allPageRemovableSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(selectableCapRows.map((row) => row.source_id)));
      if (removableRows.length > MAX_BATCH) {
        setNotice(`已选本页前 ${MAX_BATCH} 条可移出项（单次上限 ${MAX_BATCH} 条）`);
      }
    }
  };

  return (
    <section className="space-y-3 min-w-0">
      <header className="flex flex-wrap items-start justify-between gap-2.5">
        <div className="min-w-0 basis-full md:flex-1 space-y-1">
          <h1 className="text-xl font-bold text-white">片源核对</h1>
          <p className="text-xs text-[var(--text-dim)] leading-relaxed">
            正常短片请保留。移出广告会影响所有成员，原文件不删，可在「已移出」恢复。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {canManage ? (
            <>
              <button
                type="button"
                aria-expanded={moreOpen}
                disabled={isMutating}
                onClick={() => setMoreOpen((v) => !v)}
                className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-dim)] hover:text-white`}
              >
                <span>更多操作</span>
                {moreOpen ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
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

      {canManage && moreOpen ? (
        <div className="rounded-2xl border border-[var(--stroke)] bg-[var(--bg-raised)] px-3.5 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
          <div className="min-w-0 space-y-0.5">
            <p className="text-xs font-medium text-[var(--text-primary)]">按规则清理整个片库</p>
            <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
              按既有规则扫描全部片库（不限于当前分组、搜索或勾选），移除已识别广告与花絮索引并清理待处理记录；影响全部成员，已保留记录与磁盘/网盘原文件不动。
            </p>
          </div>
          <button
            type="button"
            disabled={isMutating || loading}
            onClick={() => setConfirmState({ kind: 'purge_legacy' })}
            className={`${PILL} sm:shrink-0 border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-dim)] hover:text-white`}
          >
            <EyeOff className="w-3.5 h-3.5" /> {purgingAds ? '清理中…' : '全库清理已知广告'}
          </button>
        </div>
      ) : null}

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
                disabled={isMutating}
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
          <div className="relative flex-1 min-w-[160px]">
            <Search className="w-4 h-4 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="search"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  const next = input.trim();
                  setOffset(0);
                  setSelectedIds(new Set());
                  setConfirmState(null);
                  setQuery(next);
                }
              }}
              placeholder="搜文件名、片名、番号或片库…"
              maxLength={180} disabled={isMutating} aria-label="搜索待核对片源"
              className="[&::-webkit-search-cancel-button]:hidden w-full h-9 pl-9 pr-8 rounded-xl bg-[var(--bg-root)] border border-[var(--stroke)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
            />
            {input ? (
              <button
                type="button"
                disabled={isMutating} aria-label="清空搜索"
                onClick={clearSearch}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            ) : null}
          </div>
          <button
            type="button"
            disabled={isMutating || loading}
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
        ) : group === 'removed' ? (
          <p className="text-[11px] text-[var(--text-dim)]">
            已移出的片源对所有成员不可见，但磁盘或网盘原文件未删；如发现误移出，可点击「恢复片源」重新显示。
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
          <button type="button" aria-label="关闭提示" onClick={() => setNotice('')} className="text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      ) : null}

      {showBatchBar ? (
        <div className="rounded-2xl border border-[var(--stroke)] bg-[var(--bg-raised)] px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 min-w-0">
            {group === 'pending' && <label className="inline-flex items-center gap-2 text-xs text-[var(--text-primary)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={allPageRemovableSelected}
                disabled={isMutating || loading}
                onChange={toggleSelectAllPage}
                className="w-4 h-4 accent-[var(--ink)] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed shrink-0"
              />
              <span>全选本页可移出项</span>
            </label>}
            <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
              已选 {selectedCount} / {removableRows.length}（仅用于广告）
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {selectedCount > 0 ? (
              <button
                type="button"
                disabled={isMutating || loading}
                onClick={() => setSelectedIds(new Set())}
                className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-dim)] hover:text-white`}
              >
                清空选择
              </button>
            ) : null}
            <button
              type="button"
              disabled={selectedCount === 0 || isMutating || loading}
              onClick={() => setConfirmState({ kind: 'remove', rows: selectedRows })}
              className={`${PILL} border-[var(--stroke-hi)] bg-[var(--soft)] hover:bg-[rgba(var(--accent-rgb),0.26)] text-[var(--ink)] font-medium`}
            >
              <EyeOff className="w-3.5 h-3.5" /> {batchBusy && busyId === 0 ? '移出中…' : `移出片库 (${selectedCount})`}
            </button>
          </div>
        </div>
      ) : null}

      {loading && data === null ? (
        <div className="glass-card rounded-2xl p-6 text-center text-xs text-[var(--text-dim)]">正在读取片源核对记录…</div>
      ) : data !== null && items.length === 0 ? (
        <div className="glass-card edge-light rounded-2xl p-6 text-center space-y-2">
          <FileSearch className="w-6 h-6 mx-auto text-[var(--ink)]" />
          <p className="text-sm font-semibold text-white">{query ? '没有匹配的片源记录' : currentGroupMeta.empty}</p>
          {query ? (
            <button type="button" onClick={clearSearch} className={`${PILL} border-[var(--stroke)] bg-[var(--soft)] text-[var(--ink)]`}>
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
            const isRemoved = row.state === 'removed' || group === 'removed';
            const isArchived = row.state === 'kept' || row.state === 'ignored';
            const rowRemovable = canSelectForRemove(row, canManage, group);
            const isSelected = rowRemovable && selectedIds.has(row.source_id);
            return (
              <article
                key={row.source_id}
                className={`glass-card rounded-2xl px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 min-w-0 ${isSelected ? 'border-[var(--stroke-hi)]' : ''}`}
              >
                <div className="flex items-start gap-2.5 min-w-0 flex-1">
                  {showBatchBar ? (
                    <div className="pt-0.5 shrink-0">
                      <input
                        type="checkbox"
                        checked={isSelected}
                        disabled={!rowRemovable || isMutating || loading}
                        onChange={() => toggleSelectRow(row.source_id)}
                        aria-label={rowRemovable ? `选择移出 ${row.filename}` : `${row.filename} 暂不可移出`}
                        title={rowRemovable ? '勾选后可批量移出片库（仅用于广告）' : row.block_reason || '当前不可移出片库'}
                        className="w-4 h-4 accent-[var(--ink)] cursor-pointer disabled:opacity-35 disabled:cursor-not-allowed"
                      />
                    </div>
                  ) : null}

                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                      <span title={row.filename} className="text-xs sm:text-sm font-semibold text-white break-all line-clamp-1">
                        {row.filename}
                      </span>
                      {isRemoved ? (
                        <span className="px-1.5 py-0.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-[10px] text-[var(--text-dim)] shrink-0">
                          已移出
                        </span>
                      ) : row.missing ? (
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

                    {row.reason || (row.missing && !isRemoved) ? (
                      <p className="text-[11px] text-[var(--text-faint)] leading-snug break-words">
                        {row.reason ? `线索：${row.reason}` : '原位置找不到该文件，记录仍保留。'}
                      </p>
                    ) : null}

                    {row.block_reason ? (
                      <p className="text-[11px] text-[var(--gold)] leading-snug break-words">
                        {isRemoved ? row.block_reason : `暂不可移出：${row.block_reason}`}
                      </p>
                    ) : null}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 sm:shrink-0">
                  {isRemoved ? (
                    canManage ? (
                      <button
                        type="button"
                        disabled={isMutating || loading}
                        title="将该片源恢复到片库，按原权限重新可见"
                        onClick={() => void submitBatch('restore', [row])}
                        className={`${PILL} bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium hover:bg-[rgba(var(--accent-rgb),0.26)]`}
                      >
                        <RotateCcw className="w-3.5 h-3.5" /> {isBusy && batchBusy ? '恢复中…' : '恢复片源'}
                      </button>
                    ) : null
                  ) : (
                    <>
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
                            disabled={isMutating || loading}
                            title="恢复到待核对状态"
                            onClick={() => void submitAction(row, 'reset')}
                            className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.10] text-[var(--text-dim)] hover:text-white`}
                          >
                            <RotateCcw className="w-3.5 h-3.5" /> {isBusy && !batchBusy ? '处理中…' : '恢复核对'}
                          </button>
                        ) : row.missing ? (
                          <button
                            type="button"
                            disabled={isMutating || loading}
                            title="仅忽略失效提醒，保留片源和文件"
                            onClick={() => void submitAction(row, 'ignore')}
                            className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.10] text-[var(--text-dim)] hover:text-white`}
                          >
                            <EyeOff className="w-3.5 h-3.5" /> {isBusy && !batchBusy ? '处理中…' : '忽略提醒'}
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              disabled={isMutating || loading}
                              title="保留正常片源，以后不再提示且可防自动清理"
                              onClick={() => void submitAction(row, 'keep')}
                              className={`${PILL} bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium hover:bg-white/[0.12]`}
                            >
                              <Check className="w-3.5 h-3.5" /> {isBusy && !batchBusy ? '处理中…' : '保留正常'}
                            </button>
                            <button
                              type="button"
                              disabled={isMutating || loading || !row.can_remove}
                              title={
                                row.can_remove
                                  ? '仅用于广告：从片库移出，影响全部成员，不删磁盘或网盘文件，可从已移出恢复'
                                  : row.block_reason || '当前不可移出片库'
                              }
                              onClick={() => setConfirmState({ kind: 'remove', rows: [row] })}
                              className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:border-[var(--stroke-hi)] hover:bg-white/[0.10] text-[var(--gold)]`}
                            >
                              <EyeOff className="w-3.5 h-3.5" /> {isBusy && batchBusy ? '移出中…' : '移出片库'}
                            </button>
                          </>
                        )
                      ) : null}
                    </>
                  )}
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
            disabled={offset <= 0 || loading || isMutating}
            onClick={() => changePage(Math.max(0, offset - PAGE_SIZE))}
            className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-primary)]`}
          >
            <ChevronLeft className="w-3.5 h-3.5" /> 上一页
          </button>
          <span className="tabular-nums">第 {currentPage} / {totalPages} 页 · 共 {total} 条</span>
          <button
            type="button"
            disabled={offset + PAGE_SIZE >= total || loading || isMutating}
            onClick={() => changePage(offset + PAGE_SIZE)}
            className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-primary)]`}
          >
            下一页 <ChevronRight className="w-3.5 h-3.5" />
          </button>
        </div>
      ) : null}

      {confirmState ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[var(--bg-root)]/80 backdrop-blur-sm"
          onClick={() => {
            if (!isMutating) setConfirmState(null);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="source-review-confirm-title"
            className="w-full max-w-md max-h-[85vh] overflow-y-auto glass-card edge-light rounded-2xl p-4 sm:p-5 space-y-3"
            onClick={(e) => e.stopPropagation()}
          >
            {confirmState.kind === 'remove' ? (
              <>
                <div className="space-y-1">
                  <h2 id="source-review-confirm-title" className="text-sm font-bold text-white">
                    {confirmState.rows.length === 1
                      ? '确认将该广告文件移出片库？'
                      : `确认将所选 ${confirmState.rows.length} 个文件移出片库？`}
                  </h2>
                  <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                    仅用于广告或无用小片，请先核对以下对象后再确认。
                  </p>
                </div>

                <div className="rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)] px-3 py-2 space-y-1.5 max-h-40 overflow-y-auto">
                  {confirmState.rows.map((r) => {
                    const meta = [r.number, r.title, r.library].filter(Boolean).join(' · ');
                    return (
                      <div key={r.source_id} className="space-y-0.5">
                        <div className="text-xs text-[var(--text-primary)] break-all leading-snug">{r.filename}</div>
                        {meta ? (
                          <div className="text-[11px] text-[var(--text-faint)] break-all">{meta}</div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>

                <ul className="space-y-1 text-[11px] text-[var(--text-dim)] leading-relaxed">
                  <li>
                    仅移出以上 {confirmState.rows.length} 个片源，保留同一作品的其他版本。
                  </li>
                  <li className="text-[var(--gold)]">
                    所有成员都将无法从片库播放这些文件。
                  </li>
                  <li>
                    原文件不删。误操作可在「已移出」恢复。
                  </li>
                </ul>

                <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                  <button
                    type="button"
                    disabled={isMutating}
                    onClick={() => setConfirmState(null)}
                    className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-primary)]`}
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    disabled={isMutating}
                    onClick={() => void submitBatch('remove', confirmState.rows)}
                    className={`${PILL} border-[var(--stroke-hi)] bg-[var(--soft)] hover:bg-[rgba(var(--accent-rgb),0.26)] text-[var(--ink)] font-medium`}
                  >
                    {batchBusy
                      ? '移出中…'
                      : confirmState.rows.length === 1
                        ? '确认移出片库'
                        : `确认移出这 ${confirmState.rows.length} 条`}
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="space-y-1">
                  <h2 id="source-review-confirm-title" className="text-sm font-bold text-white">
                    确认执行全库清理已知广告？
                  </h2>
                  <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                    此操作不能从「已移出」恢复。
                  </p>
                </div>

                <ul className="space-y-1 text-[11px] text-[var(--text-dim)] leading-relaxed">
                  <li className="text-[var(--gold)]">
                    作用范围：扫描全部片库中已识别的广告和花絮索引，不限于当前分组、搜索结果或勾选。
                  </li>
                  <li>
                    成员影响：清理结果影响全部成员；已手动保留的记录会自动跳过。
                  </li>
                  <li>
                    文件安全：仅移除片库索引与待处理记录，不会删除磁盘或网盘中的原文件。
                  </li>
                </ul>

                <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                  <button
                    type="button"
                    disabled={isMutating}
                    onClick={() => setConfirmState(null)}
                    className={`${PILL} border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-primary)]`}
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    disabled={isMutating}
                    onClick={() => void purgeKnownAds()}
                    className={`${PILL} border-[var(--stroke-hi)] bg-[var(--soft)] hover:bg-[rgba(var(--accent-rgb),0.26)] text-[var(--ink)] font-medium`}
                  >
                    {purgingAds ? '清理中…' : '确认全库清理'}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      ) : null}
    </section>
  );
}
