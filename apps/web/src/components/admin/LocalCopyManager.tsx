import { CopyHistory } from './CopyHistory';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  Download,
  FolderOpen,
  HardDrive,
  Loader2,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  Search,
  Users,
  X,
  XCircle,
} from 'lucide-react';
import { formatBytes } from '@/adapters/player';
import { transport, TransportError } from '@/adapters/transport';
import {
  cancelLocalCopy,
  clearFailedLocalCopies,
  controlLocalCopies,
  discardLocalCopy,
  forgetLocalCopy,
  fetchBatchCopyPreview,
  fetchLocalCopyList,
  pauseLocalCopy,
  retryLocalCopy,
  submitBatchLocalCopies,
  type BatchCopyItem,
  type BatchCopyPreview,
  type BatchCopySource,
  type LocalCopyBucket,
  type LocalCopyJob,
} from '@/api/localCopies';
import { transfersChanged } from '@/api/downloads';
import {
  canCancelLocalCopy,
  savePercent, saveProgressText,
  COPY_SOURCE_KIND_LABEL,
  formatCopyEta,
  formatCopyPace,
  formatLocalCopyDirection,
  formatLocalCopyError,
  formatSafeFileName,
  getLocalCopiesUserScope,
  getLocalCopyCheckingNote,
  getMountFallbackChoice,
  hasMountFallback,
  isActiveLocalCopyState,
  isCancelPendingLocalCopy,
  isPausingLocalCopy,
  LOCAL_COPY_STATE_LABEL,
  LocalCopyCancelConfirm,
  LocalCopyJobCard,
  LocalCopyPrecheckInfo,
  type LocalCopyPrecheckVerdict,
  MOUNT_FALLBACK_METHOD,
  sanitizeCopyMessage,
  usePageVisible,
} from '@/components/LocalCopies';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

const LIST_PAGE_SIZE = 100;
const DEFAULT_MAX_CHOICES = 1024;

const BUCKET_TABS: Array<{ key: LocalCopyBucket; label: string; countKey: 'all' | 'active' | 'attention' | 'ready' }> = [
  { key: 'recent', label: '全部任务', countKey: 'all' },
  { key: 'active', label: '进行中', countKey: 'active' },
  { key: 'attention', label: '中断/待处理', countKey: 'attention' },
  { key: 'ready', label: '已就绪', countKey: 'ready' },
];

type BatchItemClassification =
  | { kind: 'unambiguous_single'; sources: BatchCopySource[] }
  | { kind: 'unambiguous_parts'; sources: BatchCopySource[]; groupLabel: string }
  | { kind: 'has_local'; sources: [] }
  | { kind: 'multi_group_parts'; sources: [] }
  | { kind: 'multi_cut'; sources: [] }
  | { kind: 'none'; sources: [] };

interface SelectedBatchEntry {
  key: string;
  item_id: number;
  number: string;
  title: string;
  has_local: boolean;
  source_id: number;
  can_save: boolean;
  choice: string;
  mount_choice?: string;
  label: string;
  size_bytes: number;
  method?: string;
  target_library_key: string;
}

interface ResolvedBatchEntry extends SelectedBatchEntry {
  effective_choice: string;
  effective_method?: string;
  using_mount_fallback: boolean;
}

interface ControlReceiptState {
  action: 'pause' | 'retry';
  acceptedCount: number;
  rejected: Array<{ job_id: string; title: string; message: string }>;
}

interface BatchSubmitReceiptState {
  targetName: string;
  submitted: number;
  existing: number;
  rejected: Array<{ source_id: number; label: string; message: string }>;
}

function hasBatchMountFallbackForTarget(src: BatchCopySource, targetKey: string): boolean {
  if (!targetKey || !hasMountFallback(src)) return false;
  return Array.isArray(src.target_keys) && src.target_keys.includes(targetKey);
}

function isBatchSourceVisibleForTarget(src: BatchCopySource, targetKey: string): boolean {
  if (!targetKey) return false;
  if (!Array.isArray(src.target_keys) || !src.target_keys.includes(targetKey)) return false;
  const hasDefault = Boolean(src.can_save && typeof src.choice === 'string' && src.choice.trim());
  return hasDefault || hasMountFallback(src);
}

function isBatchSourceEligible(src: BatchCopySource, targetKey: string, useMountFallback = false): boolean {
  if (!targetKey) return false;
  if (!Array.isArray(src.target_keys) || !src.target_keys.includes(targetKey)) return false;
  if (useMountFallback && hasMountFallback(src)) return true;
  return Boolean(src.can_save && typeof src.choice === 'string' && src.choice.trim());
}

function resolveBatchEntry(entry: SelectedBatchEntry, useMountFallback: boolean): ResolvedBatchEntry | null {
  const mountChoice = typeof entry.mount_choice === 'string' && entry.mount_choice.trim() ? entry.mount_choice : '';
  if (useMountFallback && mountChoice) {
    return {
      ...entry,
      effective_choice: mountChoice,
      effective_method: MOUNT_FALLBACK_METHOD,
      using_mount_fallback: true,
    };
  }
  const defaultChoice = typeof entry.choice === 'string' && entry.choice.trim() ? entry.choice : '';
  if (!entry.can_save || !defaultChoice) return null;
  return {
    ...entry,
    effective_choice: defaultChoice,
    effective_method: entry.method,
    using_mount_fallback: false,
  };
}

function hasPartMetadata(src: BatchCopySource): boolean {
  return (
    (typeof src.part_number === 'number' && Number.isInteger(src.part_number) && src.part_number > 0) ||
    (typeof src.part_count === 'number' && Number.isInteger(src.part_count) && src.part_count > 1) ||
    typeof src.part_group === 'number'
  );
}

function classifyBatchItem(
  item: BatchCopyItem,
  targetKey: string,
  useMountFallback = false,
): BatchItemClassification {
  const eligible = (Array.isArray(item.sources) ? item.sources : []).filter((s) =>
    isBatchSourceEligible(s, targetKey, useMountFallback),
  );
  if (eligible.length === 0) return { kind: 'none', sources: [] };
  if (item.has_local) return { kind: 'has_local', sources: [] };

  const segmented = eligible.filter(hasPartMetadata);
  if (segmented.length === 0) {
    if (eligible.length === 1) {
      return { kind: 'unambiguous_single', sources: eligible };
    }
    return { kind: 'multi_cut', sources: [] };
  }

  // Do not mix segmented parts with unsegmented full cuts automatically.
  if (segmented.length !== eligible.length) {
    return { kind: 'multi_cut', sources: [] };
  }

  // Check whether all segmented sources belong to one single group and have distinct part numbers.
  const groupKeys = new Set<string>();
  const seenParts = new Set<number>();
  for (const src of segmented) {
    const partNum = typeof src.part_number === 'number' && Number.isInteger(src.part_number) && src.part_number > 0
      ? src.part_number
      : null;
    if (partNum === null) {
      return { kind: 'multi_cut', sources: [] };
    }
    const gKey = typeof src.part_group === 'number' ? `g:${src.part_group}` : 'g:none';
    groupKeys.add(gKey);
    if (seenParts.has(partNum)) {
      return { kind: 'multi_cut', sources: [] };
    }
    seenParts.add(partNum);
  }

  if (groupKeys.size > 1) {
    return { kind: 'multi_group_parts', sources: [] };
  }

  const ordered = [...segmented].sort((a, b) => (a.part_number ?? 0) - (b.part_number ?? 0));
  if (ordered.length < 2 || ordered.some((s, i) =>
    s.part_count !== ordered.length || s.part_number !== i + 1 || !s.part_group)) {
    return { kind: 'multi_cut', sources: [] };
  }
  const declaredCount = ordered[0]?.part_count;
  const groupLabel =
    typeof declaredCount === 'number' && declaredCount > 1
      ? `同组分段（${ordered.length}/${declaredCount} 段）`
      : `同组分段（${ordered.length} 段）`;
  return { kind: 'unambiguous_parts', sources: ordered, groupLabel };
}

function groupItemSources(sources: BatchCopySource[]): Array<{ groupId: number | null; list: BatchCopySource[] }> {
  const groups = new Map<string, { groupId: number | null; list: BatchCopySource[] }>();
  for (const src of sources) {
    const gid = typeof src.part_group === 'number' ? src.part_group : null;
    const key = gid === null ? 'ungrouped' : `group:${gid}`;
    const existing = groups.get(key);
    if (existing) {
      existing.list.push(src);
    } else {
      groups.set(key, { groupId: gid, list: [src] });
    }
  }
  return Array.from(groups.values());
}

function selectionKey(itemId: number, sourceId: number): string {
  return `${itemId}:${sourceId}`;
}

export const LocalCopyManager: React.FC<{ onGoSources: () => void }> = ({ onGoSources }) => {
  const qc = useQueryClient();
  const { authUser, capabilities, transportCfg } = useApp();
  const scope = getLocalCopiesUserScope(authUser, capabilities, transportCfg.serverBase);
  const prevScopeRef = useRef(scope);

  useEffect(() => {
    if (prevScopeRef.current !== scope) {
      prevScopeRef.current = scope;
      qc.removeQueries({ queryKey: ['local-copies'] });
    }
  }, [scope, qc]);

  return <AccountCopyQueue key={scope} onGoSources={onGoSources} />;
};

const AccountCopyQueue: React.FC<{ onGoSources: () => void }> = ({ onGoSources }) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, authUser, capabilities, transportCfg, captureSession, bossMode } = useApp();
  const pageVisible = usePageVisible();

  const isAdmin =
    authUser?.role === 'admin' &&
    (!capabilities || capabilities.role === 'admin');
  const userScope = getLocalCopiesUserScope(authUser, capabilities, transportCfg.serverBase);

  // Task list query controls
  const [bucket, setBucket] = useState<LocalCopyBucket>('recent');
  const [listSearchInput, setListSearchInput] = useState('');
  const [appliedListQuery, setAppliedListQuery] = useState('');
  const [listOffset, setListOffset] = useState(0);
  const [selectedJobIds, setSelectedJobIds] = useState<Set<string>>(() => new Set());
  const [pausingMap, setPausingMap] = useState<Record<string, boolean>>({});
  const [retryingMap, setRetryingMap] = useState<Record<string, boolean>>({});
  const [cancellingMap, setCancellingMap] = useState<Record<string, boolean>>({});
  const [discardingMap, setDiscardingMap] = useState<Record<string, boolean>>({});
  const [confirmCancelCurrent, setConfirmCancelCurrent] = useState(false);
  const [batchControlling, setBatchControlling] = useState<'pause' | 'retry' | null>(null);
  const [controlReceipt, setControlReceipt] = useState<ControlReceiptState | null>(null);

  // Batch save workspace state
  const [showHistory, setShowHistory] = useState(false);
  const [batchOpen, setBatchOpen] = useState(false);
  const [selectedTargetKey, setSelectedTargetKey] = useState('');
  const [batchQueryInput, setBatchQueryInput] = useState('');
  const [appliedBatchQuery, setAppliedBatchQuery] = useState('');
  const [selectedActor, setSelectedActor] = useState<{ id: number; name: string } | null>(null);
  const [batchPreview, setBatchPreview] = useState<BatchCopyPreview | null>(null);
  const [batchItems, setBatchItems] = useState<BatchCopyItem[]>([]);
  const [batchLoading, setBatchLoading] = useState(false);
  const [batchLoadingMore, setBatchLoadingMore] = useState(false);
  const [batchError, setBatchError] = useState('');
  const [batchNotice, setBatchNotice] = useState('');
  const [batchSelected, setBatchSelected] = useState<Record<string, SelectedBatchEntry>>({});
  const [batchUseMountFallback, setBatchUseMountFallback] = useState(false);
  const [batchConfirmOpen, setBatchConfirmOpen] = useState(false);
  const [batchSpaceVerdict, setBatchSpaceVerdict] = useState<LocalCopyPrecheckVerdict | null>(null);
  const [batchSubmitting, setBatchSubmitting] = useState(false);
  const [batchReceipt, setBatchReceipt] = useState<BatchSubmitReceiptState | null>(null);

  const pausingRef = useRef<Set<string>>(new Set());
  const retryingRef = useRef<Set<string>>(new Set());
  const cancellingRef = useRef<Set<string>>(new Set());
  const discardingRef = useRef<Set<string>>(new Set());
  const mountedRef = useRef(true);
  const bossModeRef = useRef(Boolean(bossMode));
  bossModeRef.current = Boolean(bossMode);
  const batchControlLockRef = useRef(false);
  const batchSubmitLockRef = useRef(false);
  const batchReqSeqRef = useRef(0);
  const batchAbortRef = useRef<AbortController | null>(null);
  const seenReadyRef = useRef<Set<string>>(new Set());
  const hadActiveRef = useRef(false);

  const abortBatchRequest = () => {
    batchReqSeqRef.current += 1;
    batchAbortRef.current?.abort();
    batchAbortRef.current = null;
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortBatchRequest();
    };
  }, []);

  // Debounce task list keyword search
  useEffect(() => {
    const trimmed = listSearchInput.trim();
    if (trimmed === appliedListQuery) return;
    const timer = window.setTimeout(() => {
      setAppliedListQuery(trimmed);
      setListOffset(0);
      setSelectedJobIds(new Set());
      setControlReceipt(null);
    }, 320);
    return () => window.clearTimeout(timer);
  }, [listSearchInput, appliedListQuery]);

  const listQuery = useQuery({
    queryKey: ['local-copies', 'manage', userScope, bucket, appliedListQuery, listOffset],
    queryFn: ({ signal }) =>
      fetchLocalCopyList({ bucket, q: appliedListQuery || undefined, offset: listOffset }, signal),
    enabled: isAdmin && !transport.isDemoMode(),
    // Filtering the queue should not clear the independent, unsubmitted choices.
    placeholderData: (previous) => previous ? { ...previous, jobs: [], has_more: false } : undefined,
    retry: false,
    refetchIntervalInBackground: false,
    refetchInterval: (q) => {
      if (!pageVisible) return false;
      const data = q.state.data;
      if (!data?.can_manage) return false;
      const activeByQueue = Boolean(data.queue?.current || (data.queue?.waiting ?? 0) > 0);
      const activeByCount = (data.counts?.active ?? 0) > 0;
      const hasCancelPending = Boolean(
        data.queue?.current?.cancel_pending || data.jobs?.some((j) => Boolean(j.cancel_pending)),
      );
      const activeByJobs = Boolean(
        data.jobs?.some((j) => isActiveLocalCopyState(j.state) || Boolean(j.pausing) || Boolean(j.cancel_pending)),
      );
      if (data.queue?.current?.pausing || hasCancelPending) return 900;
      if (activeByQueue || activeByCount || activeByJobs) return 2500;
      // A different client can resume this account's jobs while this tab stays open.
      return data.queue ? 12_000 : false;
    },
  });

  const listData = listQuery.data;
  const canManage = isAdmin && Boolean(listData?.can_manage);
  const targets = useMemo(() => {
    const raw = listData?.targets ?? [];
    return Array.isArray(raw) ? raw : [];
  }, [listData?.targets]);
  const jobs = useMemo(() => (Array.isArray(listData?.jobs) ? listData.jobs : []), [listData?.jobs]);
  const counts = listData?.counts;
  const queue = listData?.queue;
  const currentJob =
    queue?.current && queue.current.state !== 'ready' && queue.current.state !== 'cancelled'
      ? queue.current
      : null;
  const hasMoreList = Boolean(listData?.has_more);

  useEffect(() => {
    if (bossMode) {
      setBatchConfirmOpen(false);
      setBatchSpaceVerdict(null);
      setBatchUseMountFallback(false);
    }
  }, [bossMode]);

  useEffect(() => {
    if (!batchOpen) {
      setBatchUseMountFallback(false);
      setBatchConfirmOpen(false);
      setBatchSpaceVerdict(null);
      setBatchSelected((prev) => {
        let changed = false;
        const next: Record<string, SelectedBatchEntry> = {};
        for (const [k, entry] of Object.entries(prev)) {
          if (resolveBatchEntry(entry, false)) {
            next[k] = entry;
          } else {
            changed = true;
          }
        }
        return changed ? next : prev;
      });
    }
  }, [batchOpen]);

  useEffect(() => {
    if (!batchConfirmOpen) setBatchSpaceVerdict(null);
  }, [batchConfirmOpen, selectedTargetKey]);

  useEffect(() => {
    setConfirmCancelCurrent(false);
  }, [
    currentJob?.job_id,
    currentJob?.generation,
    currentJob?.can_cancel,
    currentJob?.cancel_pending,
    currentJob?.state,
    canManage,
    bossMode,
  ]);

  // Auto-select target ONLY when there is exactly one configured target; invalidate if current target disappears
  useEffect(() => {
    if (targets.length === 0) {
      if (selectedTargetKey) {
        abortBatchRequest();
        setSelectedTargetKey('');
        setBatchPreview(null);
        setBatchItems([]);
        setBatchSelected({});
        setBatchUseMountFallback(false);
        setBatchConfirmOpen(false);
      }
      return;
    }
    if (targets.length === 1 && !selectedTargetKey) {
      setSelectedTargetKey(targets[0].library_key);
      return;
    }
    if (selectedTargetKey && !targets.some((t) => t.library_key === selectedTargetKey)) {
      abortBatchRequest();
      setSelectedTargetKey(targets.length === 1 ? targets[0].library_key : '');
      setBatchPreview(null);
      setBatchItems([]);
      setBatchSelected({});
      setBatchUseMountFallback(false);
      setBatchConfirmOpen(false);
    }
  }, [targets, selectedTargetKey]);

  // Prune task selection when current page jobs change so stale or non-controllable jobs are never sent
  useEffect(() => {
    setSelectedJobIds((prev) => {
      if (prev.size === 0) return prev;
      const controllable = new Set<string>();
      for (const j of jobs) {
        if (j.state === 'cancelled' || j.cancel_pending) continue;
        if ((j.can_pause && !j.pausing) || j.can_retry) {
          controllable.add(j.job_id);
        }
      }
      let changed = false;
      const next = new Set<string>();
      for (const id of prev) {
        if (controllable.has(id)) {
          next.add(id);
        } else {
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [jobs]);

  // Step back one page if current page became empty (e.g. after discarding the last job on page 2)
  useEffect(() => {
    if (listOffset > 0 && !listQuery.isFetching && !listQuery.isError && jobs.length === 0) {
      setListOffset((cur) => Math.max(0, cur - LIST_PAGE_SIZE));
      setSelectedJobIds(new Set());
    }
  }, [listOffset, listQuery.isFetching, listQuery.isError, jobs.length]);

  // Invalidate film queries once when an active copy job finishes
  useEffect(() => {
    if (currentJob && isActiveLocalCopyState(currentJob.state)) {
      hadActiveRef.current = true;
    }
    const newlyReadyItemIds = new Set<number>();
    for (const job of jobs) {
      if (isActiveLocalCopyState(job.state)) {
        hadActiveRef.current = true;
      }
      if (job.state === 'ready' && !seenReadyRef.current.has(job.job_id)) {
        seenReadyRef.current.add(job.job_id);
        if (hadActiveRef.current && job.item_id > 0) {
          newlyReadyItemIds.add(job.item_id);
        }
      }
    }
    if (newlyReadyItemIds.size > 0) {
      for (const iid of newlyReadyItemIds) {
        void qc.invalidateQueries({ queryKey: ['item', iid] });
        void qc.invalidateQueries({ queryKey: ['streams', iid] });
      }
      void qc.invalidateQueries({ queryKey: ['v1-libs'] });
    }
  }, [jobs, currentJob, qc]);

  const pausableOnPage = useMemo(
    () => jobs.filter((j) => Boolean(j.can_pause && !j.pausing && !j.cancel_pending && j.state !== 'cancelled')),
    [jobs],
  );
  const retryableOnPage = useMemo(
    () => jobs.filter((j) => Boolean(j.can_retry && !j.cancel_pending && j.state !== 'cancelled')),
    [jobs],
  );
  const selectedPausableIds = useMemo(
    () => pausableOnPage.filter((j) => selectedJobIds.has(j.job_id)).map((j) => j.job_id),
    [pausableOnPage, selectedJobIds],
  );
  const selectedRetryableIds = useMemo(
    () => retryableOnPage.filter((j) => selectedJobIds.has(j.job_id)).map((j) => j.job_id),
    [retryableOnPage, selectedJobIds],
  );

  // Batch preview loader with strict request-sequence + abort guard
  const runBatchPreview = async (opts: {
    targetKey: string;
    q?: string;
    actorId?: number;
    offset?: number;
    append?: boolean;
    preserveReceipt?: boolean;
  }) => {
    const { targetKey, q, actorId, offset = 0, append = false, preserveReceipt = false } = opts;
    if (!canManage || !targetKey) return;
    const trimmedQ = typeof q === 'string' ? q.trim() : '';
    const hasActor = typeof actorId === 'number' && Number.isSafeInteger(actorId) && actorId > 0;
    if (!hasActor && !trimmedQ) {
      abortBatchRequest();
      setBatchPreview(null);
      setBatchItems([]);
      setBatchSelected({});
      setBatchUseMountFallback(false);
      setBatchConfirmOpen(false);
      setBatchError('');
      setBatchNotice('');
      if (!preserveReceipt) setBatchReceipt(null);
      return;
    }

    abortBatchRequest();
    const isSameSession = captureSession();
    const seq = batchReqSeqRef.current;
    const ctrl = new AbortController();
    batchAbortRef.current = ctrl;

    if (append) {
      setBatchLoadingMore(true);
    } else {
      setBatchLoading(true);
      setBatchSelected({});
      setBatchUseMountFallback(false);
      setBatchConfirmOpen(false);
      setBatchNotice('');
      if (!preserveReceipt) setBatchReceipt(null);
    }
    setBatchError('');

    try {
      const res = await fetchBatchCopyPreview(
        {
          targetLibraryKey: targetKey,
          actorId: hasActor ? actorId : undefined,
          q: hasActor ? undefined : trimmedQ,
          offset,
        },
        ctrl.signal,
      );
      if (!isSameSession() || seq !== batchReqSeqRef.current || ctrl.signal.aborted) return;
      const nextItems = Array.isArray(res?.items) ? res.items : [];
      setBatchPreview(res);
      if (append) {
        setBatchItems((prev) => {
          const seen = new Set(prev.map((it) => it.item_id));
          const merged = [...prev];
          for (const it of nextItems) {
            if (!seen.has(it.item_id)) {
              seen.add(it.item_id);
              merged.push(it);
            }
          }
          return merged;
        });
      } else {
        setBatchItems(nextItems);
      }
      if (res?.actor && hasActor) {
        setSelectedActor({ id: res.actor.id, name: res.actor.name });
      }
    } catch (e) {
      if (!isSameSession() || seq !== batchReqSeqRef.current || ctrl.signal.aborted) return;
      setBatchError(formatLocalCopyError(e, '加载批量保存候选失败，请稍后重试'));
      if (!append) {
        setBatchPreview(null);
        setBatchItems([]);
        setBatchSelected({});
        setBatchUseMountFallback(false);
        setBatchConfirmOpen(false);
      }
    } finally {
      if (seq === batchReqSeqRef.current) {
        setBatchLoading(false);
        setBatchLoadingMore(false);
        if (batchAbortRef.current === ctrl) batchAbortRef.current = null;
      }
    }
  };

  const handleSelectBatchTarget = (nextKey: string) => {
    if (nextKey === selectedTargetKey) return;
    abortBatchRequest();
    setSelectedTargetKey(nextKey);
    setBatchSelected({});
    setBatchUseMountFallback(false);
    setBatchConfirmOpen(false);
    setBatchReceipt(null);
    setBatchNotice('');
    setBatchError('');
    if (selectedActor) {
      void runBatchPreview({ targetKey: nextKey, actorId: selectedActor.id, offset: 0 });
    } else if (appliedBatchQuery) {
      void runBatchPreview({ targetKey: nextKey, q: appliedBatchQuery, offset: 0 });
    } else {
      setBatchPreview(null);
      setBatchItems([]);
    }
  };

  const handleBatchSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const q = batchQueryInput.trim();
    if (!selectedTargetKey) {
      setBatchError('请先选择一个保存目标，再搜索演员或作品');
      return;
    }
    if (!q) {
      abortBatchRequest();
      setAppliedBatchQuery('');
      setSelectedActor(null);
      setBatchPreview(null);
      setBatchItems([]);
      setBatchSelected({});
      setBatchUseMountFallback(false);
      setBatchConfirmOpen(false);
      setBatchError('');
      setBatchNotice('');
      setBatchReceipt(null);
      return;
    }
    setSelectedActor(null);
    setAppliedBatchQuery(q);
    void runBatchPreview({ targetKey: selectedTargetKey, q, offset: 0 });
  };

  const handleSelectActor = (actor: { id: number; name: string }) => {
    if (!selectedTargetKey) return;
    setSelectedActor(actor);
    setBatchSelected({});
    setBatchUseMountFallback(false);
    setBatchConfirmOpen(false);
    setBatchReceipt(null);
    setBatchNotice('');
    void runBatchPreview({ targetKey: selectedTargetKey, actorId: actor.id, offset: 0 });
  };

  const handleClearActorFilter = () => {
    setSelectedActor(null);
    setBatchSelected({});
    setBatchUseMountFallback(false);
    setBatchConfirmOpen(false);
    setBatchReceipt(null);
    setBatchNotice('');
    if (selectedTargetKey && appliedBatchQuery) {
      void runBatchPreview({ targetKey: selectedTargetKey, q: appliedBatchQuery, offset: 0 });
    } else {
      abortBatchRequest();
      setBatchPreview(null);
      setBatchItems([]);
    }
  };

  // Strict single-target selection list
  const maxChoices =
    typeof batchPreview?.max_choices === 'number' && batchPreview.max_choices > 0
      ? Math.floor(batchPreview.max_choices)
      : DEFAULT_MAX_CHOICES;

  const batchFallbackStats = useMemo(() => {
    let capableCount = 0;
    let fallbackOnlyCount = 0;
    for (const item of batchItems) {
      for (const src of Array.isArray(item.sources) ? item.sources : []) {
        if (!hasBatchMountFallbackForTarget(src, selectedTargetKey)) continue;
        capableCount += 1;
        if (!src.can_save || typeof src.choice !== 'string' || !src.choice.trim()) {
          fallbackOnlyCount += 1;
        }
      }
    }
    return { capableCount, fallbackOnlyCount };
  }, [batchItems, selectedTargetKey]);

  const hasBatchFallbackOption = useMemo(
    () =>
      batchFallbackStats.capableCount > 0 ||
      Object.values(batchSelected).some(
        (entry) => entry.target_library_key === selectedTargetKey && Boolean(entry.mount_choice),
      ),
    [batchFallbackStats.capableCount, batchSelected, selectedTargetKey],
  );

  useEffect(() => {
    if (!hasBatchFallbackOption && batchUseMountFallback) {
      setBatchUseMountFallback(false);
    }
  }, [hasBatchFallbackOption, batchUseMountFallback]);

  const activeSelectedEntries = useMemo(() => {
    const list: ResolvedBatchEntry[] = [];
    for (const entry of Object.values(batchSelected)) {
      if (entry.target_library_key !== selectedTargetKey) continue;
      const resolved = resolveBatchEntry(entry, batchUseMountFallback);
      if (resolved) list.push(resolved);
    }
    return list;
  }, [batchSelected, selectedTargetKey, batchUseMountFallback]);

  const selectedCount = activeSelectedEntries.length;
  const selectedFilmCount = useMemo(
    () => new Set(activeSelectedEntries.map((e) => e.item_id)).size,
    [activeSelectedEntries],
  );
  const selectedHasLocalFilmCount = useMemo(
    () => new Set(activeSelectedEntries.filter((e) => e.has_local).map((e) => e.item_id)).size,
    [activeSelectedEntries],
  );
  const selectedKnownBytes = useMemo(
    () => activeSelectedEntries.reduce((acc, e) => acc + (e.size_bytes > 0 ? e.size_bytes : 0), 0),
    [activeSelectedEntries],
  );
  const selectedUnknownSizeCount = useMemo(
    () => activeSelectedEntries.filter((e) => !(e.size_bytes > 0)).length,
    [activeSelectedEntries],
  );
  const selectedMethods = useMemo(
    () =>
      Array.from(
        new Set(activeSelectedEntries.map((e) => e.effective_method).filter((m): m is string => Boolean(m))),
      ),
    [activeSelectedEntries],
  );
  const selectedFallbackCapableCount = useMemo(
    () => activeSelectedEntries.filter((e) => Boolean(e.mount_choice)).length,
    [activeSelectedEntries],
  );
  const selectedUsingFallbackCount = useMemo(
    () => activeSelectedEntries.filter((e) => e.using_mount_fallback).length,
    [activeSelectedEntries],
  );
  const batchSelectionSig = useMemo(
    () =>
      activeSelectedEntries
        .map((e) => `${e.item_id}:${e.source_id}:${e.effective_choice}:${e.size_bytes}`)
        .sort()
        .join(','),
    [activeSelectedEntries],
  );
  const batchCheckKey = `${userScope}|${selectedTargetKey}|${batchUseMountFallback ? 'mount' : 'default'}|${batchSelectionSig}`;
  const canSubmitBatchSpace = Boolean(
    batchConfirmOpen &&
      selectedTargetKey &&
      selectedCount > 0 &&
      !bossMode &&
      (transport.isDemoMode() || (batchSpaceVerdict?.checkKey === batchCheckKey && batchSpaceVerdict.canSubmit)),
  );

  const itemClassifications = useMemo(() => {
    const map = new Map<number, BatchItemClassification>();
    for (const item of batchItems) {
      map.set(item.item_id, classifyBatchItem(item, selectedTargetKey, batchUseMountFallback));
    }
    return map;
  }, [batchItems, selectedTargetKey, batchUseMountFallback]);

  const unambiguousSummary = useMemo(() => {
    let itemCount = 0;
    let fileCount = 0;
    for (const item of batchItems) {
      const cls = itemClassifications.get(item.item_id);
      if (cls && (cls.kind === 'unambiguous_single' || cls.kind === 'unambiguous_parts')) {
        itemCount += 1;
        fileCount += cls.sources.length;
      }
    }
    return { itemCount, fileCount };
  }, [batchItems, itemClassifications]);

  const handleToggleBatchMountFallback = (next: boolean) => {
    if (batchSubmitting || next === batchUseMountFallback) return;
    setBatchUseMountFallback(next);
    setBatchSpaceVerdict(null);
    if (!next) {
      const kept: Record<string, SelectedBatchEntry> = {};
      let removedCount = 0;
      let remainingCount = 0;
      for (const [k, entry] of Object.entries(batchSelected)) {
        if (entry.target_library_key !== selectedTargetKey) continue;
        if (resolveBatchEntry(entry, false)) {
          kept[k] = entry;
          remainingCount += 1;
        } else {
          removedCount += 1;
        }
      }
      if (removedCount > 0) {
        setBatchSelected(kept);
        if (remainingCount === 0) {
          setBatchConfirmOpen(false);
        }
        setBatchNotice(`已恢复默认方式，已移除 ${removedCount} 份默认方式不可用的条目。`);
      } else {
        setBatchNotice('');
      }
    } else {
      setBatchNotice('');
    }
  };

  const handleToggleBatchSource = (item: BatchCopyItem, src: BatchCopySource) => {
    if (!selectedTargetKey || !isBatchSourceEligible(src, selectedTargetKey, batchUseMountFallback) || batchSubmitting) return;
    const key = selectionKey(item.item_id, src.source_id);
    setBatchConfirmOpen(false);
    setBatchNotice('');

    if (batchSelected[key]) {
      setBatchSelected((prev) => {
        if (!prev[key]) return prev;
        const next = { ...prev };
        delete next[key];
        return next;
      });
      return;
    }

    if (selectedCount >= maxChoices) {
      setBatchNotice(`单次最多选择 ${maxChoices} 份文件，请先取消部分已选项再添加。`);
      return;
    }

    const safeLabel = sanitizeCopyMessage(src.label, `版本 #${src.source_id}`);
    const mountChoice = getMountFallbackChoice(src);
    const entry: SelectedBatchEntry = {
      key,
      item_id: item.item_id,
      number: item.number || '',
      title: sanitizeCopyMessage(item.title, `影片 #${item.item_id}`),
      has_local: Boolean(item.has_local),
      source_id: src.source_id,
      can_save: Boolean(src.can_save),
      choice: src.choice,
      mount_choice: mountChoice || undefined,
      label: safeLabel,
      size_bytes: src.size_bytes > 0 ? src.size_bytes : 0,
      method: src.method,
      target_library_key: selectedTargetKey,
    };

    setBatchSelected((prev) => {
      if (prev[key]) return prev;
      const currentCount = Object.values(prev).filter(
        (e) => e.target_library_key === selectedTargetKey && Boolean(resolveBatchEntry(e, batchUseMountFallback)),
      ).length;
      if (currentCount >= maxChoices) return prev;
      return { ...prev, [key]: entry };
    });
  };

  const handleSelectAllUnambiguous = () => {
    if (!selectedTargetKey || batchSubmitting) return;
    setBatchConfirmOpen(false);
    const next: Record<string, SelectedBatchEntry> = {};
    for (const [k, entry] of Object.entries(batchSelected)) {
      if (entry.target_library_key === selectedTargetKey && resolveBatchEntry(entry, batchUseMountFallback)) {
        next[k] = entry;
      }
    }

    let currentCount = Object.keys(next).length;
    let addedFiles = 0;
    let capped = false;

    for (const item of batchItems) {
      const cls = itemClassifications.get(item.item_id);
      if (!cls || (cls.kind !== 'unambiguous_single' && cls.kind !== 'unambiguous_parts')) continue;
      const missingForItem = cls.sources.filter((src) => !next[selectionKey(item.item_id, src.source_id)]);
      if (missingForItem.length === 0) continue;
      // Keep same-group segmented parts atomic: do not add partial segments if quota cannot fit all
      if (currentCount + missingForItem.length > maxChoices) {
        capped = true;
        continue;
      }
      for (const src of missingForItem) {
        const key = selectionKey(item.item_id, src.source_id);
        const mountChoice = getMountFallbackChoice(src);
        next[key] = {
          key,
          item_id: item.item_id,
          number: item.number || '',
          title: sanitizeCopyMessage(item.title, `影片 #${item.item_id}`),
          has_local: Boolean(item.has_local),
          source_id: src.source_id,
          can_save: Boolean(src.can_save),
          choice: src.choice,
          mount_choice: mountChoice || undefined,
          label: sanitizeCopyMessage(src.label, `版本 #${src.source_id}`),
          size_bytes: src.size_bytes > 0 ? src.size_bytes : 0,
          method: src.method,
          target_library_key: selectedTargetKey,
        };
        currentCount += 1;
        addedFiles += 1;
      }
    }

    setBatchSelected(next);
    if (capped) {
      setBatchNotice(`已勾选单版本作品（已达单次最多 ${maxChoices} 份文件上限）。`);
    } else if (addedFiles > 0) {
      setBatchNotice(`已为你勾选 ${addedFiles} 份文件。`);
    } else {
      setBatchNotice('本页的单版本作品已选。');
    }
  };

  const handleBatchSubmit = async () => {
    if (!canManage || !selectedTargetKey || batchSubmitLockRef.current || !canSubmitBatchSpace || bossModeRef.current) return;
    const entries = activeSelectedEntries.slice(0, maxChoices);
    if (entries.length === 0) return;

    const targetObj = targets.find((t) => t.library_key === selectedTargetKey);
    const targetName = sanitizeCopyMessage(targetObj?.name, '已选本地库');
    const labelBySourceId = new Map<number, string>();
    for (const entry of entries) {
      const display = entry.number ? `${entry.number} · ${entry.label}` : `${entry.title} · ${entry.label}`;
      labelBySourceId.set(entry.source_id, display);
    }

    const isSameSession = captureSession();
    batchSubmitLockRef.current = true;
    setBatchSubmitting(true);
    setBatchError('');
    try {
      const res = await submitBatchLocalCopies(
        entries.map((entry) => ({
          item_id: entry.item_id,
          source_id: entry.source_id,
          target_library_key: selectedTargetKey,
          choice: entry.effective_choice,
        })),
      );
      if (!isSameSession()) return;
      const submitted = typeof res?.submitted === 'number' ? res.submitted : 0;
      const existing = typeof res?.existing === 'number' ? res.existing : 0;
      const rawRejected = Array.isArray(res?.rejected) ? res.rejected : [];
      const rejected = rawRejected.map((r) => ({
        source_id: r.source_id,
        label: labelBySourceId.get(r.source_id) ?? `版本 #${r.source_id}`,
        message: sanitizeCopyMessage(r.message, '未满足当前保存条件'),
      }));

      setBatchReceipt({
        targetName,
        submitted,
        existing,
        rejected,
      });
      setBatchSelected({});
      setBatchUseMountFallback(false);
      setBatchConfirmOpen(false);
      setBatchNotice('');

      if (submitted > 0 && rejected.length === 0) {
        pushToast(`已提交 ${submitted} 份进入后台保存队列`, 'accent');
      } else if (submitted > 0 && rejected.length > 0) {
        pushToast(`已提交 ${submitted} 份，另有 ${rejected.length} 份未受理`, 'info');
      } else if (existing > 0 && rejected.length === 0) {
        pushToast(`${existing} 份已有任务或已存在，未重复创建`, 'info');
      } else {
        pushToast('未能开始保存，请看下方原因', 'danger');
      }

      await qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] });
      if (selectedActor) {
        void runBatchPreview({
          targetKey: selectedTargetKey,
          actorId: selectedActor.id,
          offset: 0,
          preserveReceipt: true,
        });
      } else if (appliedBatchQuery) {
        void runBatchPreview({
          targetKey: selectedTargetKey,
          q: appliedBatchQuery,
          offset: 0,
          preserveReceipt: true,
        });
      }
    } catch (e) {
      if (!isSameSession()) return;
      setBatchError(formatLocalCopyError(e, '批量提交保存失败，请稍后重试'));
    } finally {
      batchSubmitLockRef.current = false;
      setBatchSubmitting(false);
    }
  };

  // Single-job handlers
  const handlePauseJob = async (job: LocalCopyJob) => {
    if (!canManage || !job.can_pause || job.pausing || job.cancel_pending || job.state === 'cancelled' || pausingRef.current.has(job.job_id)) return;
    const isSameSession = captureSession();
    pausingRef.current.add(job.job_id);
    setPausingMap((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      const updated = await pauseLocalCopy(job.job_id);
      if (!isSameSession()) return;
      pushToast(
        updated?.pausing
          ? '已请求暂停，停止后能否续传取决于片源支持'
          : updated?.state === 'paused'
            ? '任务已暂停（能否续传取决于片源支持）'
            : '已更新任务状态',
        'accent',
      );
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
    } catch (e) {
      if (!isSameSession()) return;
      pushToast(formatLocalCopyError(e, '暂停任务失败，请稍后重试'), 'danger');
    } finally {
      pausingRef.current.delete(job.job_id);
      setPausingMap((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
    }
  };

  const handleRetryJob = async (job: LocalCopyJob) => {
    if (!canManage || !job.can_retry || job.cancel_pending || job.state === 'cancelled' || retryingRef.current.has(job.job_id)) return;
    const isSameSession = captureSession();
    retryingRef.current.add(job.job_id);
    setRetryingMap((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      await retryLocalCopy(job.job_id);
      if (!isSameSession()) return;
      const hasResume = typeof job.resume_bytes === 'number' && job.resume_bytes > 0;
      pushToast(job.outcome === 'review' ? '正在核对原取回任务' : job.verify_only ? '正在重新核对本地文件' : hasResume ? '正在核对来源和已复制的部分' : '已重新加入本地保存队列', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
    } catch (e) {
      if (!isSameSession()) return;
      pushToast(formatLocalCopyError(e, '继续复制失败，请稍后重试'), 'danger');
    } finally {
      retryingRef.current.delete(job.job_id);
      setRetryingMap((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
    }
  };

  const handleCancelJob = async (job: LocalCopyJob): Promise<boolean> => {
    if (!canManage || bossModeRef.current || !canCancelLocalCopy(job) || cancellingRef.current.has(job.job_id)) {
      return false;
    }
    const isSameSession = captureSession();
    cancellingRef.current.add(job.job_id);
    setCancellingMap((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      const updated = await cancelLocalCopy(job);
      if (!mountedRef.current || !isSameSession() || bossModeRef.current) return false;
      setSelectedJobIds((prev) => {
        if (!prev.has(job.job_id)) return prev;
        const next = new Set(prev);
        next.delete(job.job_id);
        return next;
      });
      if (updated?.state === 'cancelled') {
        pushToast(
          sanitizeCopyMessage(updated.message, '已取消本地保存并清理暂存，云端原件不受影响'),
          'accent',
        );
      } else if (updated?.cancel_pending) {
        pushToast(
          sanitizeCopyMessage(updated.message, '已阻止入库，等待读取退出后清理暂存'),
          'info',
        );
      } else {
        pushToast(sanitizeCopyMessage(updated?.message, '已提交取消请求，正在同步状态'), 'info');
      }
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
      return true;
    } catch (e) {
      if (!mountedRef.current || !isSameSession() || bossModeRef.current) return false;
      pushToast(formatLocalCopyError(e, '取消保存失败，请刷新任务状态后重试'), 'danger');
      if (e instanceof TransportError && e.status === 409) {
        void qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] });
      }
      return false;
    } finally {
      cancellingRef.current.delete(job.job_id);
      if (mountedRef.current) {
        setCancellingMap((prev) => {
          const next = { ...prev };
          delete next[job.job_id];
          return next;
        });
      }
    }
  };

  const [clearingFailed, setClearingFailed] = useState(false);

  const handleClearAllFailed = async () => {
    if (!canManage || clearingFailed) return;
    const isSameSession = captureSession();
    setClearingFailed(true);
    try {
      const res = await clearFailedLocalCopies();
      if (!isSameSession()) return;
      transfersChanged();
      pushToast(
        res.cleared > 0
          ? `已清除 ${res.cleared} 条转存失败记录（原影片文件不受影响）`
          : '暂无可清除的失败记录',
        'accent',
      );
      await qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] });
    } catch (e) {
      if (!isSameSession()) return;
      pushToast(formatLocalCopyError(e, '清除失败记录未完成，请稍后重试'), 'danger');
    } finally {
      if (mountedRef.current) setClearingFailed(false);
    }
  };

  const handleDiscardJob = async (job: LocalCopyJob): Promise<boolean> => {
    if (!canManage || (!job.can_discard && !job.can_forget) || job.state === 'ready' || discardingRef.current.has(job.job_id)) {
      return false;
    }
    const isSameSession = captureSession();
    discardingRef.current.add(job.job_id);
    setDiscardingMap((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      if (job.can_forget) await forgetLocalCopy(job);
      else await discardLocalCopy(job.job_id);
      if (!isSameSession()) return false;
      setSelectedJobIds((prev) => {
        if (!prev.has(job.job_id)) return prev;
        const next = new Set(prev);
        next.delete(job.job_id);
        return next;
      });
      pushToast(job.can_forget ? '已移除记录，文件和观看进度保留' : '已清除暂存，原文件不受影响', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
      return true;
    } catch (e) {
      if (!isSameSession()) return false;
      pushToast(formatLocalCopyError(e, '清理暂存失败，请稍后重试'), 'danger');
      return false;
    } finally {
      discardingRef.current.delete(job.job_id);
      setDiscardingMap((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
    }
  };

  // Batch pause / retry strictly on checked jobs
  const handleBatchControl = async (action: 'pause' | 'retry') => {
    if (!canManage || batchControlLockRef.current) return;
    const targetIds = action === 'pause' ? selectedPausableIds : selectedRetryableIds;
    if (targetIds.length === 0) return;

    const jobTitleById = new Map<string, string>();
    for (const j of jobs) {
      const title = sanitizeCopyMessage(j.title, j.item_id > 0 ? `影片 #${j.item_id}` : '本地保存任务');
      const label = sanitizeCopyMessage(j.label, '');
      jobTitleById.set(j.job_id, label ? `${title} · ${label}` : title);
    }

    const isSameSession = captureSession();
    batchControlLockRef.current = true;
    setBatchControlling(action);
    setControlReceipt(null);
    try {
      const res = await controlLocalCopies(action, targetIds);
      if (!isSameSession()) return;
      const accepted = Array.isArray(res?.accepted) ? res.accepted : [];
      const rawRejected = Array.isArray(res?.rejected) ? res.rejected : [];
      const acceptedSet = new Set(accepted);
      setSelectedJobIds((prev) => {
        const next = new Set(prev);
        for (const id of acceptedSet) next.delete(id);
        return next;
      });
      setControlReceipt({
        action,
        acceptedCount: accepted.length,
        rejected: rawRejected.map((r) => ({
          job_id: r.job_id,
          title: jobTitleById.get(r.job_id) ?? '所选任务',
          message: sanitizeCopyMessage(r.message, '当前状态不可执行该操作'),
        })),
      });
      await qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] });
    } catch (e) {
      if (!isSameSession()) return;
      pushToast(
        formatLocalCopyError(e, action === 'pause' ? '批量暂停失败，请稍后重试' : '批量继续失败，请稍后重试'),
        'danger',
      );
    } finally {
      batchControlLockRef.current = false;
      setBatchControlling(null);
    }
  };

  const toggleJobSelected = (job: LocalCopyJob) => {
    setSelectedJobIds((prev) => {
      const next = new Set(prev);
      if (next.has(job.job_id)) next.delete(job.job_id);
      else next.add(job.job_id);
      return next;
    });
  };

  if (transport.isDemoMode()) {
    return (
      <EmptyGlassState
        title="演示模式暂不支持本地保存管理"
        desc="连接真实 AVera 服务并使用管理员账号登录后，可管理本地保存任务与批量保存。"
      />
    );
  }

  if (!isAdmin || (!listQuery.isLoading && !listQuery.isError && listData && !listData.can_manage)) {
    return (
      <EmptyGlassState
        title="本地保存管理仅限管理员访问"
        desc="当前账号无权管理本地保存任务或向本地库写入副本。"
      />
    );
  }

  const selectedTargetObj = targets.find((t) => t.library_key === selectedTargetKey) ?? null;
  const matchedFilms = typeof batchPreview?.matched === 'number' ? batchPreview.matched : 0;
  const savableFilms = typeof batchPreview?.total === 'number' ? batchPreview.total : 0;
  const skippedFilms = Math.max(0, matchedFilms - savableFilms);
  const currentPageNum = Math.floor(listOffset / LIST_PAGE_SIZE) + 1;
  const controllableOnPageCount = jobs.filter((j) =>
    Boolean(j.state !== 'cancelled' && !j.cancel_pending && ((j.can_pause && !j.pausing) || j.can_retry)),
  ).length;

  const currentCancelPending = isCancelPendingLocalCopy(currentJob);
  const currentPausing = isPausingLocalCopy(currentJob);
  const currentActive = Boolean(currentJob && isActiveLocalCopyState(currentJob.state));
  const currentJobPct = currentJob ? savePercent(currentJob) : null;
  const currentJobRate =
    (currentJob?.state === 'copying' || currentJob?.phase === 'transferring') && !currentPausing && !currentCancelPending
      ? formatCopyPace(currentJob)
      : '';
  const currentJobEta =
    (currentJob?.state === 'copying' || currentJob?.phase === 'transferring') && !currentPausing && !currentCancelPending
      ? formatCopyEta(currentJob.eta_seconds)
      : '';
  const currentJobStateLabel = currentJob
    ? currentCancelPending
      ? '正在取消'
      : currentPausing
        ? '正在暂停'
        : sanitizeCopyMessage(currentJob.status_text, LOCAL_COPY_STATE_LABEL[currentJob.state] ?? '处理中')
    : '';
  const currentJobTitle = currentJob
    ? sanitizeCopyMessage(currentJob.title, currentJob.item_id > 0 ? `影片 #${currentJob.item_id}` : '本地保存任务')
    : '';
  const currentJobLabel = currentJob ? sanitizeCopyMessage(currentJob.label, '') : '';
  const currentJobDirection = currentJob ? formatLocalCopyDirection(currentJob.method, currentJob.target_name) : '';
  const currentJobRawMessage = currentJob ? sanitizeCopyMessage(currentJob.message, '') : '';
  const currentCanPause = Boolean(
    canManage && currentJob && currentJob.can_pause && !currentPausing && !currentCancelPending,
  );
  const currentCanRetry = Boolean(
    canManage && currentJob && currentJob.can_retry && !currentCancelPending,
  );
  const currentCanCancel = Boolean(canManage && !bossMode && canCancelLocalCopy(currentJob));
  const currentBusy = Boolean(
    currentJob &&
      (pausingMap[currentJob.job_id] ||
        retryingMap[currentJob.job_id] ||
        cancellingMap[currentJob.job_id] ||
        discardingMap[currentJob.job_id]),
  );
  const currentCheckingNote =
    currentJob &&
    (currentJob.state === 'checking' || currentJob.state === 'indexing') &&
    !currentCancelPending &&
    !currentCanPause &&
    !currentCanCancel
      ? currentJobRawMessage || getLocalCopyCheckingNote(currentJob)
      : '';
  const queueNextTitles = Array.isArray(queue?.next_titles)
    ? queue.next_titles
        .slice(0, 3)
        .map((t) => sanitizeCopyMessage(t, ''))
        .filter(Boolean)
    : [];
  const queueWaiting = typeof queue?.waiting === 'number' && Number.isFinite(queue.waiting) ? Math.max(0, queue.waiting) : 0;
  const queuePaused = typeof queue?.paused === 'number' && Number.isFinite(queue.paused) ? Math.max(0, queue.paused) : 0;
  const queueFailed = typeof queue?.failed === 'number' && Number.isFinite(queue.failed) ? Math.max(0, queue.failed) + (queue.review || 0) : 0;

  const jumpToAttention = () => {
    if (bucket === 'attention' && !appliedListQuery && listOffset === 0) return;
    setBucket('attention');
    setListSearchInput('');
    setAppliedListQuery('');
    setListOffset(0);
    setSelectedJobIds(new Set());
    setControlReceipt(null);
  };

  return (
    <div className="space-y-4 text-xs">
      {/* 顶部紧凑队列总览与「批量保存」入口 */}
      <section className="glass-card p-4 sm:p-5 space-y-3 border-[var(--stroke-hi)]">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="min-w-0 basis-full sm:flex-1 space-y-0.5">
            <h2 className="text-base font-bold text-white">本地保存</h2>
            <p className="text-[11px] text-[var(--text-dim)]">
              网盘存到运行 AVera 的电脑或 NAS，保留网盘原件。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {canManage && listData?.batch_history_supported && !bossMode && <GlassCapsule size="sm" active={showHistory} onClick={() => setShowHistory(v => !v)}>
              {showHistory ? '收起批次' : '批次记录'}
            </GlassCapsule>}
            <PrimaryCta
              size="sm"
              disabled={!canManage || targets.length === 0}
              onClick={() => setBatchOpen((v) => !v)}
            >
              <Download className="w-3.5 h-3.5" />
              {batchOpen ? '收起批量保存' : '批量保存'}
            </PrimaryCta>
            <GlassCapsule
              size="sm"
              disabled={listQuery.isFetching}
              onClick={() => void listQuery.refetch()}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${listQuery.isFetching ? 'animate-spin' : ''}`} />
              刷新
            </GlassCapsule>
          </div>
        </div>

        {showHistory && canManage && listData?.batch_history_supported && !bossMode && <CopyHistory scope={userScope} />}
        {/* 紧凑队列总览：仅在有进行中/排队/暂停/异常任务时展示，全空闲时保持顶部轻盈 */}
        {canManage && queue && (currentJob || queueWaiting > 0 || queuePaused > 0 || queueFailed > 0) ? (
          <div className="rounded-2xl bg-black/30 border border-[var(--stroke)] p-3 space-y-2.5">
            {currentJob ? (
              <div className="space-y-2">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 basis-full md:flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                      <span
                        className={[
                          'inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold shrink-0',
                          currentJob.outcome ? 'bg-white/[0.08] text-[var(--gold)]' : currentJob.state === 'failed'
                            ? 'bg-white/[0.08] text-[var(--danger)]'
                            : currentCancelPending || currentPausing || currentJob.state === 'paused'
                              ? 'bg-white/[0.08] text-[var(--gold)]'
                              : 'bg-[var(--soft)] text-[var(--ink)]',
                        ].join(' ')}
                      >
                        {currentActive || currentPausing || currentCancelPending ? (
                          <Loader2 className="w-2.5 h-2.5 animate-spin" />
                        ) : null}
                        {currentJobStateLabel}
                      </span>
                      {currentJob.item_id > 0 ? (
                        <button
                          type="button"
                          onClick={() => navigate(`/item/${currentJob.item_id}?tab=files`)}
                          className="text-xs font-semibold text-white hover:text-[var(--ink)] break-words text-left cursor-pointer"
                        >
                          {currentJobTitle}
                        </button>
                      ) : (
                        <span className="text-xs font-semibold text-white break-words">{currentJobTitle}</span>
                      )}
                      {currentJobLabel ? (
                        <span className="text-[11px] text-[var(--text-dim)] break-words">· {currentJobLabel}</span>
                      ) : null}
                      {currentJobDirection ? (
                        <span className="text-[11px] text-[var(--text-dim)] break-words">· {currentJobDirection}</span>
                      ) : null}
                    </div>

                    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] tabular-nums">
                      {currentJob.bytes_total > 0 ? (
                        <span className="text-[var(--ink)] font-medium">
                          {saveProgressText(currentJob)}
                          {currentJobPct !== null ? ` (${currentJobPct}%)` : ''}
                          {currentJobPct === 100 && currentJob.state === 'copying' && !currentCancelPending
                            ? ' · 待校验入库'
                            : currentJob.state === 'checking' && currentJob.phase !== 'transferring'
                              ? ' · 校验后入库'
                              : ''}
                        </span>
                      ) : currentJob.bytes_done > 0 ? (
                        <span className="text-[var(--ink)] font-medium">
                          已存 {formatBytes(currentJob.bytes_done)}（大小未知）
                        </span>
                      ) : currentJob.state === 'copying' ? (
                        <span className="text-[var(--text-dim)]">大小未知</span>
                      ) : null}
                      {currentJobRate ? (
                        <span className="text-white/90">{currentJobRate}</span>
                      ) : null}
                      {currentJobEta ? (
                        <span className="text-[var(--text-dim)]">{currentJobEta}</span>
                      ) : null}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 max-w-full">
                    {currentCanPause ? (
                      <GlassCapsule
                        size="sm"
                        disabled={currentBusy}
                        onClick={() => void handlePauseJob(currentJob)}
                      >
                        {pausingMap[currentJob.job_id] ? (
                          <Loader2 className="w-3 h-3 animate-spin" />
                        ) : (
                          <PauseCircle className="w-3 h-3" />
                        )}
                        {pausingMap[currentJob.job_id] ? '暂停中…' : '暂停'}
                      </GlassCapsule>
                    ) : null}
                    {currentCanRetry ? (
                      <GlassCapsule
                        size="sm"
                        disabled={currentBusy}
                        onClick={() => void handleRetryJob(currentJob)}
                      >
                        {retryingMap[currentJob.job_id] ? (
                          <Loader2 className="w-3 h-3 animate-spin" />
                        ) : (
                          <PlayCircle className="w-3 h-3 text-[var(--ink)]" />
                        )}
                        {retryingMap[currentJob.job_id]
                          ? '提交中…'
                          : currentJob.verify_only
                            ? '重新核对'
                            : (currentJob.resume_bytes ?? 0) > 0
                              ? '继续复制'
                              : '重新复制'}
                      </GlassCapsule>
                    ) : null}
                    {currentCanCancel ? (
                      <GlassCapsule
                        size="sm"
                        active={confirmCancelCurrent}
                        disabled={currentBusy}
                        onClick={() => setConfirmCancelCurrent((v) => !v)}
                      >
                        {cancellingMap[currentJob.job_id] ? (
                          <Loader2 className="w-3 h-3 animate-spin" />
                        ) : (
                          <XCircle className="w-3 h-3" />
                        )}
                        {cancellingMap[currentJob.job_id] ? '取消中…' : '取消保存'}
                      </GlassCapsule>
                    ) : null}
                    {currentJob.item_id > 0 ? (
                      <GlassCapsule
                        size="sm"
                        onClick={() => navigate(`/item/${currentJob.item_id}?tab=files`)}
                      >
                        查看文件
                      </GlassCapsule>
                    ) : null}
                  </div>
                </div>

                {currentJobPct !== null ? (
                  <div className="h-1.5 rounded-full bg-white/[0.08] overflow-hidden">
                    <div
                      className={`h-full rounded-full bg-[var(--accent)] transition-[width] duration-300 ${currentJob.state === 'paused' || currentCancelPending ? 'opacity-55' : ''}`}
                      style={{ width: `${currentJobPct}%` }}
                    />
                  </div>
                ) : null}

                {currentCancelPending ? (
                  <div className="text-[11px] text-[var(--gold)] leading-relaxed break-words">
                    {currentJobRawMessage || '已阻止入库，等待读取退出后清理暂存'}
                  </div>
                ) : currentJob.state === 'failed' && currentJobRawMessage ? (
                  <div className="text-[11px] text-[var(--danger)] leading-relaxed break-words">
                    {currentJobRawMessage}
                  </div>
                ) : currentCheckingNote ? (
                  <div className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">
                    {currentCheckingNote}
                  </div>
                ) : currentJobRawMessage && currentJobRawMessage !== currentJobStateLabel ? (
                  <div className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">
                    {currentJobRawMessage}
                  </div>
                ) : null}

                {confirmCancelCurrent && currentCanCancel && !bossMode ? (
                  <LocalCopyCancelConfirm
                    job={currentJob}
                    cancelling={Boolean(cancellingMap[currentJob.job_id])}
                    onConfirm={() => handleCancelJob(currentJob)}
                    onClose={() => setConfirmCancelCurrent(false)}
                  />
                ) : null}

              </div>
            ) : null}

            <div
              className={[
                'flex flex-wrap items-center justify-between gap-2 text-[11px]',
                currentJob ? 'pt-2 border-t border-white/[0.06]' : '',
              ].join(' ')}
            >
              <div className="min-w-0 flex-1 flex flex-wrap items-center gap-x-2 gap-y-1">
                {!currentJob ? (
                  <span className="text-[var(--text-dim)]">暂无任务正在保存</span>
                ) : null}
                <span className="text-white/90 tabular-nums">
                  排队 {queueWaiting} 项
                  {queueNextTitles.length > 0 ? (
                    <span className="text-[var(--text-dim)] font-normal">
                      ：{queueNextTitles.join('、')}
                    </span>
                  ) : null}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 shrink-0 tabular-nums">
                <button
                  type="button"
                  disabled={queuePaused === 0}
                  onClick={jumpToAttention}
                  className={[
                    'px-2 py-0.5 rounded-full border border-[var(--stroke)] text-[11px]',
                    queuePaused > 0
                      ? 'bg-white/[0.08] text-[var(--gold)] cursor-pointer hover:border-[var(--stroke-hi)]'
                      : 'bg-white/[0.04] text-[var(--text-faint)] cursor-default',
                  ].join(' ')}
                >
                  暂停 {queuePaused}
                </button>
                <button
                  type="button"
                  disabled={queueFailed === 0}
                  onClick={jumpToAttention}
                  className={[
                    'px-2 py-0.5 rounded-full border border-[var(--stroke)] text-[11px]',
                    queueFailed > 0
                      ? 'bg-white/[0.08] text-[var(--danger)] font-semibold cursor-pointer hover:border-[var(--danger)]'
                      : 'bg-white/[0.04] text-[var(--text-faint)] cursor-default',
                  ].join(' ')}
                >
                  需核对 {queueFailed}
                </button>
                {canManage && queueFailed > 0 && !bossMode ? (
                  <button
                    type="button"
                    disabled={clearingFailed}
                    onClick={() => void handleClearAllFailed()}
                    className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full border border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.12)] text-[11px] font-medium text-rose-200 hover:bg-[rgba(239,68,68,0.2)] disabled:opacity-50 cursor-pointer"
                  >
                    {clearingFailed ? <Loader2 className="w-3 h-3 animate-spin" /> : null}
                    {clearingFailed ? '清除中…' : `一键清除失败记录 (${queueFailed})`}
                  </button>
                ) : null}
              </div>
            </div>
          </div>
        ) : null}

        {/* 未配置接收目录时明确引导，绝不自动授权，下方任务列表仍可查看 */}
        {canManage && !listQuery.isLoading && targets.length === 0 ? (
          <div className="p-3.5 rounded-2xl bg-[var(--soft)] border border-[var(--stroke-hi)] flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0 basis-60 grow space-y-1">
              <div className="flex items-center gap-1.5 font-semibold text-white">
                <AlertTriangle className="w-3.5 h-3.5 text-[var(--gold)] shrink-0" />
                还没选择本地保存位置
              </div>
              <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                在「片源」里选一个本地片库，开启「接收手动保存的副本」。已有任务仍可在下方管理。
              </p>
            </div>
            <GlassCapsule size="sm" active onClick={onGoSources}>
              <FolderOpen className="w-3.5 h-3.5" />
              去选本地片库
              <ArrowRight className="w-3 h-3" />
            </GlassCapsule>
          </div>
        ) : null}
      </section>

      {/* 批量保存工作区 */}
      {batchOpen && canManage && targets.length > 0 ? (
        <section className="glass-card p-4 sm:p-5 space-y-4 border-[var(--stroke-hi)]">
          <SectionHeader
            title="选择要保存的作品"
            badge={selectedTargetObj ? `存到 · ${selectedTargetObj.name}` : '待选目标'}
          />
          {targets.length > 1 && (
          <div className="space-y-2">
                      <div role="group" aria-label="批量保存目标本地库" className="flex flex-wrap gap-1.5">
              {targets.map((t) => {
                const active = selectedTargetKey === t.library_key;
                return (
                  <GlassCapsule
                    key={t.library_key}
                    size="sm"
                    active={active}
                    disabled={batchSubmitting}
                    onClick={() => handleSelectBatchTarget(t.library_key)}
                  >
                    <HardDrive className="w-3 h-3" />
                    {t.name}
                  </GlassCapsule>
                );
              })}
            </div>
            {!selectedTargetKey ? (
              <div className="text-[11px] text-[var(--gold)]">
                先选一个接收目录，再搜索作品。
              </div>
            ) : null}
          </div>

          )}
          <div className="space-y-2">
            <form onSubmit={handleBatchSearchSubmit} className="flex flex-wrap items-center gap-2">
              <div className="relative flex-1 min-w-[200px]">
                <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  aria-label="按演员、作品名或番号搜索批量保存候选"
                  value={batchQueryInput}
                  disabled={!selectedTargetKey || batchSubmitting}
                  onChange={(e) => setBatchQueryInput(e.target.value)}
                  placeholder={selectedTargetKey ? '输入演员名、作品名或番号…' : '请先选择上方保存目标…'}
                  className="w-full pl-8 pr-8 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-50"
                />
                {batchQueryInput ? (
                  <button
                    type="button"
                    aria-label="清空批量搜索词"
                    disabled={batchSubmitting}
                    onClick={() => {
                      setBatchQueryInput('');
                      setAppliedBatchQuery('');
                      if (!selectedActor) {
                        abortBatchRequest();
                        setBatchPreview(null);
                        setBatchItems([]);
                        setBatchSelected({});
                        setBatchUseMountFallback(false);
                        setBatchConfirmOpen(false);
                        setBatchError('');
                        setBatchNotice('');
                      }
                    }}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-faint)] hover:text-white cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                ) : null}
              </div>
              <GlassCapsule
                size="sm"
                type="submit"
                disabled={!selectedTargetKey || !batchQueryInput.trim() || batchLoading || batchSubmitting}
              >
                {batchLoading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
                {batchLoading ? '查找中…' : '查找作品'}
              </GlassCapsule>
            </form>
          </div>

          {/* 批量提交回执（按接口真实数量展示，不假装同步成功） */}
          {batchReceipt ? (
            <div
              role="status"
              aria-live="polite"
              className="p-3.5 rounded-2xl bg-[var(--soft)] border border-[var(--stroke-hi)] space-y-2"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1 min-w-0 flex-1">
                  <div className="font-semibold text-white flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                    存到 · {batchReceipt.targetName}
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[11px] tabular-nums">
                    <span className="px-2 py-0.5 rounded-full bg-white/[0.08] text-[var(--ink)] font-semibold">
                      新加入 {batchReceipt.submitted} 份
                    </span>
                    <span className="px-2 py-0.5 rounded-full bg-white/[0.08] text-[var(--text-dim)]">
                      已在列表 {batchReceipt.existing} 份
                    </span>
                    <span
                      className={[
                        'px-2 py-0.5 rounded-full bg-white/[0.08]',
                        batchReceipt.rejected.length > 0 ? 'text-[var(--danger)] font-semibold' : 'text-[var(--text-dim)]',
                      ].join(' ')}
                    >
                      未受理：{batchReceipt.rejected.length} 份
                    </span>
                  </div>
                  <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                    进度见下方的保存任务。
                  </p>
                </div>
                <button
                  type="button"
                  aria-label="关闭提交回执"
                  onClick={() => setBatchReceipt(null)}
                  className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
              {batchReceipt.rejected.length > 0 ? (
                <div className="pt-2 border-t border-[var(--stroke)] space-y-1 max-h-36 overflow-y-auto">
                  {batchReceipt.rejected.map((r, idx) => (
                    <div key={`${r.source_id}-${idx}`} className="text-[11px] text-[var(--danger)] break-words">
                      · {r.label}：{r.message}
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}

          {batchError ? (
            <div role="alert" className="p-3 rounded-xl bg-black/35 border border-[var(--danger)] text-[11px] text-[var(--danger)]">
              {batchError}
            </div>
          ) : null}

          {/* 演员复核区 */}
          {batchPreview && ((Array.isArray(batchPreview.actors) && batchPreview.actors.length > 0) || batchPreview.actor) ? (
            <div className="p-3 rounded-2xl bg-black/25 border border-[var(--stroke)] space-y-2">
              {batchPreview.actor ? (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
                    <Users className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                    演员 · {sanitizeCopyMessage(batchPreview.actor.name, '指定演员')}
                  </div>
                  {appliedBatchQuery ? (
                    <GlassCapsule size="sm" disabled={batchLoading || batchSubmitting} onClick={handleClearActorFilter}>
                      返回搜索结果
                    </GlassCapsule>
                  ) : null}
                </div>
              ) : null}
              {Array.isArray(batchPreview.actors) && batchPreview.actors.length > 0 ? (
                <div className="space-y-1.5">
                  <div className="text-[11px] text-[var(--text-dim)]">
                    选演员查看全部作品，切换时会清空当前勾选。
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {batchPreview.actors.map((actor) => {
                      const active = (selectedActor?.id ?? batchPreview.actor?.id) === actor.id;
                      const actorName = sanitizeCopyMessage(actor.name, `演员 #${actor.id}`);
                      return (
                        <GlassCapsule
                          key={actor.id}
                          size="sm"
                          active={active}
                          disabled={batchLoading || batchSubmitting}
                          onClick={() => handleSelectActor({ id: actor.id, name: actorName })}
                        >
                          <Users className="w-3 h-3" />
                          {actorName}
                          <span className="opacity-75 tabular-nums">({actor.works} 部)</span>
                        </GlassCapsule>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}

          {/* 本次选择范围 */}
          {batchPreview ? (
            <div className="space-y-3">
              <div className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2.5">
                <div className="flex flex-wrap items-center gap-2 text-[11px] tabular-nums">
                  <span className="text-white font-semibold">找到 {matchedFilms} 部</span>
                  <span className="text-[var(--ink)] font-semibold">可保存 {savableFilms} 部</span>
                  <span className="text-[var(--text-dim)]">
                    跳过：{skippedFilms} 部
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <GlassCapsule
                    size="sm"
                    disabled={unambiguousSummary.fileCount === 0 || batchSubmitting}
                    onClick={handleSelectAllUnambiguous}
                  >
                    <Check className="w-3 h-3 text-[var(--ink)]" />
                    勾选单版本作品（{unambiguousSummary.itemCount} 部 / {unambiguousSummary.fileCount} 份）
                  </GlassCapsule>
                  {selectedCount > 0 ? (
                    <GlassCapsule
                      size="sm"
                      disabled={batchSubmitting}
                      onClick={() => {
                        setBatchSelected({});
                        setBatchConfirmOpen(false);
                        setBatchNotice('');
                      }}
                    >
                      清空已选
                    </GlassCapsule>
                  ) : null}
                </div>
              </div>

              {hasBatchFallbackOption ? (
                <label
                  className={[
                    'flex items-start gap-2 rounded-xl border px-3 py-2 text-[11px] leading-relaxed transition-colors',
                    batchUseMountFallback
                      ? 'border-[var(--accent)] bg-[var(--soft)]'
                      : 'border-[var(--stroke)] bg-white/[0.04] hover:border-[var(--stroke-hi)]',
                    batchSubmitting ? 'opacity-60 cursor-not-allowed' : 'cursor-pointer',
                  ].join(' ')}
                >
                  <input
                    type="checkbox"
                    role="switch"
                    aria-checked={batchUseMountFallback}
                    checked={batchUseMountFallback}
                    disabled={batchSubmitting}
                    onChange={(e) => handleToggleBatchMountFallback(e.target.checked)}
                    className="mt-0.5 w-3.5 h-3.5 accent-[var(--accent)] shrink-0 cursor-pointer"
                  />
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-white">本次改用普通挂载复制</span>
                      <span className="px-1.5 py-0.5 rounded-full text-[10px] bg-white/[0.08] text-[var(--text-dim)] tabular-nums">
                        适用 {batchFallbackStats.capableCount} 份
                      </span>
                    </div>
                    <div className="text-[var(--text-dim)] break-words">
                      仅影响本批可切换的文件，速度可能较慢。下次仍用专用取回。
                      {!batchUseMountFallback && batchFallbackStats.fallbackOnlyCount > 0 ? (
                        <span className="text-[var(--gold)]">
                          {' '}另有 {batchFallbackStats.fallbackOnlyCount} 份默认方式暂不可用，开启后可选。
                        </span>
                      ) : null}
                    </div>
                  </div>
                </label>
              ) : null}

              <p className="text-[11px] text-[var(--text-faint)] leading-relaxed">
                同一版的分段会一起勾选。已有本地版、有多种剪辑或分段不齐的，请自己选。
              </p>

              {batchNotice ? (
                <div role="status" className="text-[11px] text-[var(--ink)] leading-relaxed">
                  {batchNotice}
                </div>
              ) : null}

              {/* 候选作品与真实版本列表 */}
              {batchItems.length === 0 ? (
                <div className="p-4 rounded-2xl bg-black/25 border border-[var(--stroke)] text-[11px] text-[var(--text-dim)]">
                  {matchedFilms > 0
                    ? `命中的 ${matchedFilms} 部作品均已在所选目标存好，或暂无可保存到该目标的候选版本。`
                    : '未找到可保存到当前目标的作品，请尝试更换演员名、作品名或番号。'}
                </div>
              ) : (
                <div className="space-y-2.5 max-h-[52vh] overflow-y-auto pr-0.5">
                  {batchItems.map((item) => {
                    const cls = itemClassifications.get(item.item_id) ?? { kind: 'none', sources: [] };
                    const displaySources = (Array.isArray(item.sources) ? item.sources : []).filter((s) =>
                      isBatchSourceVisibleForTarget(s, selectedTargetKey),
                    );
                    const grouped = groupItemSources(displaySources);
                    const hasMultipleGroups = grouped.filter((g) => g.groupId !== null).length > 1;
                    const safeItemTitle = sanitizeCopyMessage(item.title, `影片 #${item.item_id}`);

                    return (
                      <div
                        key={item.item_id}
                        className="p-3 rounded-2xl bg-black/25 border border-[var(--stroke)] space-y-2"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="min-w-0 flex-1 space-y-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              {item.number ? (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[var(--soft)] text-[var(--ink)] shrink-0 tabular-nums">
                                  {item.number}
                                </span>
                              ) : null}
                              <button
                                type="button"
                                onClick={() => navigate(`/item/${item.item_id}?tab=files`)}
                                className="text-xs font-semibold text-white hover:text-[var(--ink)] text-left break-words cursor-pointer"
                              >
                                {safeItemTitle}
                              </button>
                            </div>
                            <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                              {item.has_local ? (
                                <span className="px-2 py-0.5 rounded-full bg-white/[0.08] text-[var(--gold)] border border-[var(--stroke)]">
                                  已有其他本地版 · 请手动决定
                                </span>
                              ) : null}
                              {cls.kind === 'unambiguous_single' ? (
                                <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)]">
                                  唯一可存版本
                                </span>
                              ) : cls.kind === 'unambiguous_parts' ? (
                                <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)]">
                                  {cls.groupLabel}
                                </span>
                              ) : cls.kind === 'multi_group_parts' ? (
                                <span className="px-2 py-0.5 rounded-full bg-white/[0.08] text-[var(--gold)]">
                                  多组分段 · 不自动混合，请按组手动选择
                                </span>
                              ) : cls.kind === 'multi_cut' ? (
                                <span className="px-2 py-0.5 rounded-full bg-white/[0.08] text-[var(--gold)]">
                                  包含多个版本/剪辑 · 请手动勾选
                                </span>
                              ) : displaySources.length > 0 && !batchUseMountFallback ? (
                                <span className="px-2 py-0.5 rounded-full bg-white/[0.08] text-[var(--gold)]">
                                  默认方式暂不可用 · 开启普通挂载复制后可选
                                </span>
                              ) : null}
                            </div>
                          </div>
                          <GlassCapsule
                            size="sm"
                            onClick={() => navigate(`/item/${item.item_id}?tab=files`)}
                          >
                            查看文件
                          </GlassCapsule>
                        </div>

                        <div className="space-y-2">
                          {grouped.map((group, gIdx) => (
                            <div
                              key={`${item.item_id}-${group.groupId ?? 'u'}-${gIdx}`}
                              className={hasMultipleGroups ? 'p-2 rounded-xl bg-white/[0.03] border border-[var(--stroke)] space-y-1.5' : 'space-y-1.5'}
                            >
                              {hasMultipleGroups && group.groupId !== null ? (
                                <div className="text-[10px] font-semibold text-[var(--text-dim)]">
                                  第 {group.groupId} 组（{group.list.length} 份）
                                </div>
                              ) : null}
                              {group.list.map((src) => {
                                const key = selectionKey(item.item_id, src.source_id);
                                const eligible = isBatchSourceEligible(src, selectedTargetKey, batchUseMountFallback);
                                const usingFallback = batchUseMountFallback && hasMountFallback(src);
                                const checked = Boolean(
                                  eligible &&
                                    batchSelected[key] &&
                                    batchSelected[key].target_library_key === selectedTargetKey &&
                                    resolveBatchEntry(batchSelected[key], batchUseMountFallback),
                                );
                                const atLimit = !checked && selectedCount >= maxChoices;
                                const rowDisabled = !eligible || atLimit || batchSubmitting;
                                const safeLabel = sanitizeCopyMessage(src.label, `版本 #${src.source_id}`);
                                const safeLibraryName = sanitizeCopyMessage(src.library_name, '');
                                const safeSourceTitle = sanitizeCopyMessage(src.source_title, '');
                                const safeFilename = formatSafeFileName(src.filename);
                                const safeStatus = usingFallback ? '本次从挂载盘读取' : sanitizeCopyMessage(src.status_text, '');
                                const unavailableReason = !eligible
                                  ? sanitizeCopyMessage(src.reason, '默认方式当前不可用')
                                  : '';
                                const kindLabel = COPY_SOURCE_KIND_LABEL[src.kind] ?? '片源';
                                const partBadge =
                                  typeof src.part_number === 'number' && src.part_number > 0
                                    ? typeof src.part_count === 'number' && src.part_count > 1
                                      ? `第 ${src.part_number}/${src.part_count} 段`
                                      : `第 ${src.part_number} 段`
                                    : '';

                                return (
                                  <label
                                    key={src.source_id}
                                    className={[
                                      'flex items-start gap-2.5 p-2.5 rounded-xl border transition-colors',
                                      checked
                                        ? 'bg-[var(--soft)] border-[var(--accent)]'
                                        : 'bg-white/[0.04] border-[var(--stroke)] hover:border-[var(--stroke-hi)]',
                                      rowDisabled ? 'opacity-65 cursor-not-allowed' : 'cursor-pointer',
                                    ].join(' ')}
                                  >
                                    <input
                                      type="checkbox"
                                      checked={checked}
                                      disabled={rowDisabled}
                                      onChange={() => handleToggleBatchSource(item, src)}
                                      className="mt-0.5 w-3.5 h-3.5 accent-[var(--accent)] shrink-0 cursor-pointer"
                                    />
                                    <div className="min-w-0 flex-1 space-y-0.5">
                                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                                        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                                          <span className="font-medium text-white break-words">{safeLabel}</span>
                                          {partBadge ? (
                                            <span className="px-1.5 py-0.5 rounded-full text-[10px] bg-white/[0.08] text-[var(--ink)] shrink-0 tabular-nums">
                                              {partBadge}
                                            </span>
                                          ) : null}
                                          <span className="px-1.5 py-0.5 rounded-full text-[10px] bg-white/[0.06] border border-[var(--stroke)] text-[var(--text-dim)] shrink-0">
                                            {kindLabel}
                                          </span>
                                          {usingFallback ? (
                                            <span className="px-1.5 py-0.5 rounded-full text-[10px] bg-white/[0.08] text-[var(--gold)] shrink-0">
                                              {MOUNT_FALLBACK_METHOD}
                                            </span>
                                          ) : null}
                                        </div>
                                        <span className="text-[11px] text-[var(--ink)] tabular-nums shrink-0">
                                          {src.size_bytes > 0 ? formatBytes(src.size_bytes) : '大小未知'}
                                        </span>
                                      </div>
                                      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--text-dim)]">
                                        {src.definition ? <span>{src.definition}</span> : null}
                                        {safeLibraryName ? <span>{safeLibraryName}</span> : null}
                                        {safeSourceTitle && safeSourceTitle !== safeLabel ? (
                                          <span className="break-words">· {safeSourceTitle}</span>
                                        ) : null}
                                        {safeFilename && safeFilename !== safeLabel && safeFilename !== safeSourceTitle ? (
                                          <span className="break-all text-[var(--text-faint)]">· {safeFilename}</span>
                                        ) : null}
                                        {safeStatus ? (
                                          <span className="text-[var(--text-faint)]">· {safeStatus}</span>
                                        ) : null}
                                      </div>
                                      {unavailableReason ? (
                                        <div className="text-[11px] text-[var(--gold)] break-words">
                                          {unavailableReason} · 开启「本次改用普通挂载复制」后可选
                                        </div>
                                      ) : null}
                                    </div>
                                  </label>
                                );
                              })}
                            </div>
                          ))}
                        </div>
                      </div>
                    );
                  })}

                  {batchPreview.has_more ? (
                    <div className="pt-1 flex justify-center">
                      <GlassCapsule
                        size="sm"
                        disabled={batchLoadingMore || batchSubmitting}
                        onClick={() => {
                          if (!selectedTargetKey) return;
                          void runBatchPreview({
                            targetKey: selectedTargetKey,
                            actorId: selectedActor?.id,
                            q: selectedActor ? undefined : appliedBatchQuery,
                            offset: batchItems.length,
                            append: true,
                          });
                        }}
                      >
                        {batchLoadingMore ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
                        {batchLoadingMore ? '加载更多中…' : `加载更多候选作品（当前已显示 ${batchItems.length} 部）`}
                      </GlassCapsule>
                    </div>
                  ) : null}
                </div>
              )}

              {/* 合计份数/大小与一步明确确认 */}
              <div className="pt-3 border-t border-[var(--stroke)] space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2.5">
                  <div className="space-y-0.5 text-[11px]">
                    <div className="text-white font-semibold tabular-nums">
                      已勾选 {selectedFilmCount} 部作品 · {selectedCount} 份文件
                    </div>
                    <div className="text-[var(--text-dim)] tabular-nums">
                      合计大小：{formatBytes(selectedKnownBytes)}
                      {selectedUnknownSizeCount > 0 ? `（另有 ${selectedUnknownSizeCount} 份大小未知）` : ''}
                      {selectedTargetObj ? ` · 目标：${selectedTargetObj.name}` : ''}
                    </div>
                  </div>
                  {!batchConfirmOpen ? (
                    <PrimaryCta
                      size="sm"
                      disabled={selectedCount === 0 || !selectedTargetKey || batchSubmitting}
                      onClick={() => setBatchConfirmOpen(true)}
                    >
                      <HardDrive className="w-3.5 h-3.5" />
                      确认保存范围（{selectedCount} 份）
                    </PrimaryCta>
                  ) : null}
                </div>

                {batchConfirmOpen && selectedCount > 0 && selectedTargetObj ? (
                  <div
                    role="region"
                    aria-label="确认批量保存目标与范围"
                    className="p-3.5 rounded-2xl bg-black/40 border border-[var(--stroke-hi)] space-y-2.5"
                  >
                    <div className="text-xs font-bold text-white">确认保存到本地库</div>
                    <div className="space-y-1 text-[11px] text-[var(--text-dim)] leading-relaxed">
                      <div>
                        保存目标：<span className="text-[var(--ink)] font-semibold">{selectedTargetObj.name}</span>（存到 AVera 所在的电脑或 NAS）
                      </div>
                      <div className="tabular-nums">
                        保存范围：<span className="text-white font-semibold">{selectedCount} 份文件</span>，涉及 {selectedFilmCount} 部作品；合计已知大小 {formatBytes(selectedKnownBytes)}
                        {selectedUnknownSizeCount > 0 ? `（另有 ${selectedUnknownSizeCount} 份大小未知）` : ''}
                      </div>
                      {selectedHasLocalFilmCount > 0 ? (
                        <div className="text-[var(--gold)]">
                          提示：其中 {selectedHasLocalFilmCount} 部作品已有其他本地版，已按你的明确勾选纳入本次副本保存。
                        </div>
                      ) : null}
                      {selectedFallbackCapableCount > 0 ? (
                        <label
                          className={[
                            'flex items-start gap-2 rounded-lg border px-2.5 py-2 text-[11px] leading-relaxed transition-colors',
                            batchUseMountFallback
                              ? 'border-[var(--accent)] bg-[var(--soft)]'
                              : 'border-[var(--stroke)] bg-white/[0.04] hover:border-[var(--stroke-hi)]',
                            batchSubmitting ? 'opacity-60 cursor-not-allowed' : 'cursor-pointer',
                          ].join(' ')}
                        >
                          <input
                            type="checkbox"
                            role="switch"
                            aria-checked={batchUseMountFallback}
                            checked={batchUseMountFallback}
                            disabled={batchSubmitting}
                            onChange={(e) => handleToggleBatchMountFallback(e.target.checked)}
                            className="mt-0.5 w-3.5 h-3.5 accent-[var(--accent)] shrink-0 cursor-pointer"
                          />
                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="font-medium text-white">本次改用普通挂载复制</div>
                            <div className="text-[var(--text-dim)] break-words">
                              {batchUseMountFallback
                                ? selectedUsingFallbackCount < selectedCount
                                  ? `已对 ${selectedUsingFallbackCount} 份切换，其余 ${selectedCount - selectedUsingFallbackCount} 份保持默认。速度可能较慢，只影响这次。`
                                  : `已对当前 ${selectedUsingFallbackCount} 份切换，速度可能较慢，仅影响这次，关闭后恢复默认。`
                                : `仅对已选中支持备用的 ${selectedFallbackCapableCount} 份生效，速度可能较慢，只影响这次，关闭后恢复默认。`}
                            </div>
                          </div>
                        </label>
                      ) : null}
                      <LocalCopyPrecheckInfo
                        checkKey={batchCheckKey}
                        targetKey={selectedTargetKey}
                        requiredBytes={selectedKnownBytes}
                        unknownSizeCount={selectedUnknownSizeCount}
                        methods={selectedMethods}
                        disabled={batchSubmitting}
                        canSwitchTarget={targets.length > 1}
                        onSwitchTarget={() => setBatchConfirmOpen(false)}
                        onVerdictChange={setBatchSpaceVerdict}
                      />
                      <div className="text-[var(--text-faint)]">
                        确认后开始按顺序复制。原文件和收藏保持不变。
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center justify-end gap-2 pt-1 border-t border-white/[0.06]">
                      <GlassCapsule size="sm" disabled={batchSubmitting} onClick={() => setBatchConfirmOpen(false)}>
                        返回调整
                      </GlassCapsule>
                      <PrimaryCta
                        size="sm"
                        disabled={batchSubmitting || !canSubmitBatchSpace}
                        onClick={() => void handleBatchSubmit()}
                      >
                        {batchSubmitting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
                        {batchSubmitting ? '提交中…' : `开始保存（${selectedCount} 份）`}
                      </PrimaryCta>
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}
        </section>
      ) : null}

      {/* 任务管理列表 */}
      <section className="glass-card p-4 sm:p-5 space-y-4">
        <SectionHeader
          title="保存任务"
          badge={
            appliedListQuery
              ? `${jobs.length} 项`
              : counts
                ? `${counts[BUCKET_TABS.find((t) => t.key === bucket)?.countKey ?? 'all']} 项`
                : `${jobs.length} 项`
          }
        />

        {/* 状态筛选与关键词搜索 */}
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {BUCKET_TABS.map((t) => {
              const count = counts ? counts[t.countKey] : undefined;
              return (
                <GlassCapsule
                  key={t.key}
                  size="sm"
                  active={bucket === t.key}
                  onClick={() => {
                    if (bucket === t.key) return;
                    setBucket(t.key);
                    setListOffset(0);
                    setSelectedJobIds(new Set());
                    setControlReceipt(null);
                  }}
                >
                  {t.label}
                  {typeof count === 'number' ? (
                    <span className="opacity-80 tabular-nums">({count})</span>
                  ) : null}
                </GlassCapsule>
              );
            })}
          </div>

          <form
            className="flex flex-wrap items-center gap-1.5 w-full sm:w-auto sm:min-w-[260px]"
            onSubmit={(e) => {
              e.preventDefault();
              const nextQ = listSearchInput.trim();
              if (nextQ !== appliedListQuery) {
                setAppliedListQuery(nextQ);
                setListOffset(0);
                setSelectedJobIds(new Set());
                setControlReceipt(null);
              } else {
                void listQuery.refetch();
              }
            }}
          >
            <div className="relative flex-1 min-w-[160px]">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                aria-label="按关键词筛选本地保存任务"
                value={listSearchInput}
                onChange={(e) => setListSearchInput(e.target.value)}
                placeholder="筛选作品名、番号或目标…"
                className="w-full pl-8 pr-8 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
              {listSearchInput ? (
                <button
                  type="button"
                  aria-label="清空筛选词"
                  onClick={() => {
                    setListSearchInput('');
                    setAppliedListQuery('');
                    setListOffset(0);
                    setSelectedJobIds(new Set());
                    setControlReceipt(null);
                  }}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-faint)] hover:text-white cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              ) : null}
            </div>
            <GlassCapsule size="sm" type="submit" disabled={listQuery.isFetching}>
              筛选
            </GlassCapsule>
          </form>
        </div>

        {/* 勾选批量暂停 / 继续控制栏（仅作用于当前明确勾选项，绝不包含批量丢弃） */}
        {controllableOnPageCount > 0 || selectedJobIds.size > 0 ? (
          <div className="p-3 rounded-2xl bg-black/25 border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              {pausableOnPage.length > 0 ? (
                <GlassCapsule
                  size="sm"
                  disabled={Boolean(batchControlling)}
                  onClick={() => {
                    setSelectedJobIds(new Set(pausableOnPage.map((j) => j.job_id)));
                    setControlReceipt(null);
                  }}
                >
                  勾选本页可暂停 ({pausableOnPage.length})
                </GlassCapsule>
              ) : null}
              {retryableOnPage.length > 0 ? (
                <GlassCapsule
                  size="sm"
                  disabled={Boolean(batchControlling)}
                  onClick={() => {
                    setSelectedJobIds(new Set(retryableOnPage.map((j) => j.job_id)));
                    setControlReceipt(null);
                  }}
                >
                  勾选本页可继续 ({retryableOnPage.length})
                </GlassCapsule>
              ) : null}
              {selectedJobIds.size > 0 ? (
                <GlassCapsule
                  size="sm"
                  disabled={Boolean(batchControlling)}
                  onClick={() => setSelectedJobIds(new Set())}
                >
                  清空勾选 ({selectedJobIds.size})
                </GlassCapsule>
              ) : null}
            </div>

            {selectedJobIds.size > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5">
                <GlassCapsule
                  size="sm"
                  disabled={selectedPausableIds.length === 0 || Boolean(batchControlling)}
                  onClick={() => void handleBatchControl('pause')}
                >
                  {batchControlling === 'pause' ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <PauseCircle className="w-3 h-3" />
                  )}
                  批量暂停 ({selectedPausableIds.length})
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={selectedRetryableIds.length > 0}
                  disabled={selectedRetryableIds.length === 0 || Boolean(batchControlling)}
                  onClick={() => void handleBatchControl('retry')}
                >
                  {batchControlling === 'retry' ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <PlayCircle className="w-3 h-3" />
                  )}
                  批量继续 ({selectedRetryableIds.length})
                </GlassCapsule>
              </div>
            ) : (
              <span className="text-[11px] text-[var(--text-faint)]">
                可批量暂停和继续，取消保存与清理暂存需要逐项确认。
              </span>
            )}
          </div>
        ) : null}

        {/* 批量控制回执 */}
        {controlReceipt ? (
          <div
            role="status"
            aria-live="polite"
            className="p-3 rounded-2xl bg-[var(--soft)] border border-[var(--stroke-hi)] space-y-1.5"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="text-[11px] text-white">
                {controlReceipt.action === 'pause' ? '批量暂停' : '批量继续'} · 已受理{' '}
                <span className="text-[var(--ink)] font-semibold tabular-nums">{controlReceipt.acceptedCount}</span> 项
                {controlReceipt.rejected.length > 0 ? (
                  <>
                    ，未受理{' '}
                    <span className="text-[var(--danger)] font-semibold tabular-nums">
                      {controlReceipt.rejected.length}
                    </span>{' '}
                    项
                  </>
                ) : null}
              </div>
              <button
                type="button"
                aria-label="关闭批量操作回执"
                onClick={() => setControlReceipt(null)}
                className="p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
            {controlReceipt.rejected.length > 0 ? (
              <div className="space-y-0.5 text-[11px] text-[var(--danger)]">
                {controlReceipt.rejected.map((r) => (
                  <div key={r.job_id} className="break-words">
                    · {r.title}：{r.message}
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}

        {/* 列表正文 */}
        {listQuery.isLoading ? (
          <div className="py-8 flex items-center justify-center gap-2 text-[var(--text-dim)]">
            <Loader2 className="w-4 h-4 animate-spin" /> 正在加载本地保存任务…
          </div>
        ) : listQuery.isError ? (
          <div role="alert" className="p-4 rounded-2xl bg-black/35 border border-[var(--danger)] flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-[var(--danger)]">
              {formatLocalCopyError(listQuery.error, '读取本地保存任务失败，请稍后重试')}
            </span>
            <GlassCapsule size="sm" onClick={() => void listQuery.refetch()}>
              重试
            </GlassCapsule>
          </div>
        ) : jobs.length === 0 ? (
          <div className="p-6 rounded-2xl bg-black/20 border border-[var(--stroke)] text-center space-y-2">
            <div className="text-sm font-semibold text-white">
              {appliedListQuery
                ? '没有匹配的本地保存任务'
                : bucket === 'active'
                  ? '当前没有进行中的本地保存任务'
                  : bucket === 'attention'
                    ? '当前没有中断或失败的任务'
                    : bucket === 'ready'
                      ? '暂无已就绪的本地保存任务'
                      : '还没有本地保存记录'}
            </div>
            <p className="text-[11px] text-[var(--text-dim)]">
              {targets.length > 0
                ? '可点击上方「批量保存」按演员或作品筛选保存，或在任意影片的「文件」页选择单个版本另存。'
                : '请先在「片源」管理开启接收目录，开启后即可从作品文件页或此处批量保存。'}
            </p>
          </div>
        ) : (
          <div className="space-y-2.5">
            {jobs.map((job) => {
              const controllable = Boolean(
                job.state !== 'cancelled' && !job.cancel_pending && ((job.can_pause && !job.pausing) || job.can_retry),
              );
              if (currentJob && job.job_id === currentJob.job_id) {
                return (
                  <div
                    key={job.job_id}
                    className={[
                      'px-3.5 py-2.5 rounded-xl border text-[11px] flex flex-wrap items-center justify-between gap-2',
                      selectedJobIds.has(job.job_id)
                        ? 'border-[var(--accent)] bg-[var(--soft)]'
                        : 'border-[var(--stroke)] bg-white/[0.03]',
                    ].join(' ')}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      {controllable ? (
                        <input
                          type="checkbox"
                          aria-label={`选择当前任务 ${currentJobTitle}`}
                          checked={selectedJobIds.has(job.job_id)}
                          disabled={currentBusy}
                          onChange={() => toggleJobSelected(job)}
                          className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer shrink-0"
                        />
                      ) : null}
                      <span className={currentCancelPending ? 'text-[var(--gold)] font-medium' : 'text-[var(--ink)] font-medium'}>
                        {currentCancelPending ? '正在取消' : '当前处理中'}
                      </span>
                      <span className="text-[var(--text-dim)]">进度与快捷操作见上方队列总览</span>
                    </div>
                  </div>
                );
              }
              return (
                <LocalCopyJobCard
                  key={job.job_id}
                  job={job}
                  showTitle
                  canManage={canManage}
                  bossMode={Boolean(bossMode)}
                  selectable={controllable}
                  selected={selectedJobIds.has(job.job_id)}
                  onToggleSelect={toggleJobSelected}
                  pausingAction={Boolean(pausingMap[job.job_id])}
                  retrying={Boolean(retryingMap[job.job_id])}
                  cancelling={Boolean(cancellingMap[job.job_id])}
                  discarding={Boolean(discardingMap[job.job_id])}
                  onPause={(j) => void handlePauseJob(j)}
                  onRetry={(j) => void handleRetryJob(j)}
                  onCancel={(j) => handleCancelJob(j)}
                  onDiscard={(j) => handleDiscardJob(j)}
                  onOpenItem={(iid) => navigate(`/item/${iid}?tab=files`)}
                  onPlayReady={(j) => {
                    if (j.item_id > 0 && j.local_source_id != null) {
                      navigate(`/play/${j.item_id}?key=${encodeURIComponent(`f${j.local_source_id}`)}`);
                    }
                  }}
                />
              );
            })}
          </div>
        )}

        {/* 分页控制（切换分页时自动清空勾选，避免跨页串选） */}
        {listOffset > 0 || hasMoreList ? (
          <div className="pt-2 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-[11px]">
            <span className="text-[var(--text-dim)] tabular-nums">
              第 {currentPageNum} 页 · 本页 {jobs.length} 项
            </span>
            <div className="flex items-center gap-1.5">
              <GlassCapsule
                size="sm"
                disabled={listOffset === 0 || listQuery.isFetching}
                onClick={() => {
                  setListOffset((cur) => Math.max(0, cur - LIST_PAGE_SIZE));
                  setSelectedJobIds(new Set());
                  setControlReceipt(null);
                }}
              >
                上一页
              </GlassCapsule>
              <GlassCapsule
                size="sm"
                disabled={!hasMoreList || listQuery.isFetching}
                onClick={() => {
                  setListOffset((cur) => cur + LIST_PAGE_SIZE);
                  setSelectedJobIds(new Set());
                  setControlReceipt(null);
                }}
              >
                下一页
              </GlassCapsule>
            </div>
          </div>
        ) : null}
      </section>
    </div>
  );
};
