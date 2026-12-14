// Shared "手动入库" presentation for the existing detail and organizer entry points.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  ChevronDown,
  HardDrive,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  X,
} from 'lucide-react';
import { formatBytes } from '@/adapters/player';
import { transport, TransportError } from '@/adapters/transport';
import {
  fetchLocalCopies,
  listCopyCandidates,
  requestLocalCopy,
  retryLocalCopy,
  type Copies,
  type CopySource,
  type LocalCopyJob,
} from '@/api/localCopies';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';
import type { AuthUser, ServerCapabilities } from '@/types/amane';

const ACTIVE_STATES = new Set<LocalCopyJob['state']>(['queued', 'copying', 'checking', 'indexing']);

export const COPY_SOURCE_KIND_LABEL: Record<CopySource['kind'], string> = {
  local: '本地库',
  mounted: '挂载盘',
  link: 'STRM 链接',
  provider: '远端提供方',
};

export const LOCAL_COPY_STATE_LABEL: Record<LocalCopyJob['state'], string> = {
  queued: '排队中',
  copying: '复制中',
  checking: '校验中',
  indexing: '入库中',
  ready: '已就绪',
  failed: '失败',
  paused: '已暂停',
};

const UNSAFE_URL_RE = /\b(?:https?|rtsp|rtmp|ftp|ftps|smb|file|wss?):\/\/|\bmagnet:\?/i;
const UNSAFE_SECRET_RE =
  /(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth(?:orization)?|bearer\s+\S+|secret|password|passwd|cookie|session[_-]?id|x-avera-csrf|sk-[a-z0-9]{8,}|token=[a-z0-9._-]+)/i;
const UNSAFE_RAW_ERROR_RE =
  /(?:traceback\b|stack\s*trace|exception:|errno\b|eacces|enoent|enospc|etimedout|econnrefused|econnreset|sqlite|http\s*[45]\d\d|status\s*code\s*[45]\d\d|typeerror|valueerror|runtimeerror|referenceerror|syntaxerror|json\.parse|unexpected\s+token|failed\s+to\s+fetch|networkerror|aborterror|[a-z]:\\[^\s]+|\/(?:usr|var|etc|app|opt|root|home|mnt|volume\d*)\/[^\s]+)/i;

export function isActiveLocalCopyState(state: LocalCopyJob['state']): boolean {
  return ACTIVE_STATES.has(state);
}

export function sanitizeCopyMessage(raw: unknown, fallback = ''): string {
  if (typeof raw !== 'string') return fallback;
  const cleaned = raw.replace(/[\r\n\t]+/g, ' ').replace(/\s{2,}/g, ' ').trim();
  if (!cleaned) return fallback;
  if (UNSAFE_URL_RE.test(cleaned) || UNSAFE_SECRET_RE.test(cleaned) || UNSAFE_RAW_ERROR_RE.test(cleaned)) {
    return fallback;
  }
  return cleaned.length > 140 ? `${cleaned.slice(0, 139)}…` : cleaned;
}

export function formatLocalCopyError(err: unknown, fallback = '操作未能完成，请稍后重试'): string {
  if (err instanceof TransportError) {
    if (err.status === 401 || err.status === 403) {
      return '当前账号无权执行手动入库，请使用管理员账号重试';
    }
    if (err.status === 409) {
      return sanitizeCopyMessage(err.message, '入库条件已变化，请刷新后重试');
    }
    if (err.status === 404) {
      return '当前片源或目标本地库不可用，请刷新后重试';
    }
    return sanitizeCopyMessage(err.message, fallback);
  }
  if (err instanceof Error) {
    return sanitizeCopyMessage(err.message, fallback);
  }
  return fallback;
}

export function getLocalCopiesUserScope(
  authUser: AuthUser | null | undefined,
  capabilities: ServerCapabilities | null | undefined,
): string {
  const uid = authUser?.local_scope ?? authUser?.id ?? authUser?.user_id ?? authUser?.username ?? 'guest';
  const role = authUser?.role ?? capabilities?.role ?? 'unknown';
  return `${String(uid)}:${String(role)}`;
}

export function getAllowedCopyTargets(
  source: CopySource | undefined,
  targets: Copies['targets'] | undefined,
): Copies['targets'] {
  if (!source || !source.can_save) return [];
  const allTargets = Array.isArray(targets) ? targets : [];
  if (allTargets.length === 0) return [];
  if (Array.isArray(source.target_keys) && source.target_keys.length > 0) {
    const allowed = new Set(source.target_keys);
    return allTargets.filter((t) => allowed.has(t.library_key));
  }
  return [];
}

export function usePageVisible(): boolean {
  const [visible, setVisible] = useState<boolean>(() =>
    typeof document === 'undefined' ? true : document.visibilityState !== 'hidden',
  );
  useEffect(() => {
    if (typeof document === 'undefined') return;
    const onChange = () => setVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', onChange);
    return () => document.removeEventListener('visibilitychange', onChange);
  }, []);
  return visible;
}

export function pickJobForSource(jobs: LocalCopyJob[], sourceId: number): LocalCopyJob | undefined {
  let matched: LocalCopyJob | undefined;
  for (const job of jobs) {
    if (job.source_id !== sourceId) continue;
    if (!matched) {
      matched = job;
    } else if (isActiveLocalCopyState(job.state) && !isActiveLocalCopyState(matched.state)) {
      matched = job;
    }
  }
  return matched;
}

export const LocalCopySourceLine: React.FC<{
  source: CopySource;
  className?: string;
}> = ({ source, className = '' }) => {
  const kindLabel = COPY_SOURCE_KIND_LABEL[source.kind] ?? '片源';
  const statusText = sanitizeCopyMessage(source.status_text, '');
  const reason = sanitizeCopyMessage(source.reason, '');
  const extraNote = !source.can_save && !source.needs_target && reason && reason !== statusText ? reason : '';

  return (
    <div className={`flex flex-wrap items-center gap-1.5 text-[11px] leading-snug ${className}`}>
      <span
        className={[
          'px-2 py-0.5 rounded-full text-[10px] font-medium border shrink-0',
          source.kind === 'local'
            ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.4)] text-[var(--ink)]'
            : 'bg-white/[0.06] border-[var(--stroke)] text-[var(--text-dim)]',
        ].join(' ')}
      >
        {kindLabel}
      </span>
      {statusText ? (
        <span className="text-[var(--text-dim)] truncate min-w-0" title={statusText}>
          {statusText}
        </span>
      ) : null}
      {extraNote ? (
        <span className="text-[var(--text-faint)] truncate min-w-0" title={extraNote}>
          {statusText ? `· ${extraNote}` : extraNote}
        </span>
      ) : null}
    </div>
  );
};

export const LocalCopyConfirmPanel: React.FC<{
  source: CopySource;
  fallbackLabel?: string;
  fallbackSize?: number;
  targets: Copies['targets'];
  submitting: boolean;
  errorText?: string;
  onConfirm: (targetKey: string) => void;
  onCancel: () => void;
}> = ({ source, fallbackLabel, fallbackSize = 0, targets, submitting, errorText, onConfirm, onCancel }) => {
  const [selectedTarget, setSelectedTarget] = useState<string>(() => targets[0]?.library_key ?? '');

  useEffect(() => {
    if (targets.length === 0) {
      setSelectedTarget('');
      return;
    }
    if (!targets.some((t) => t.library_key === selectedTarget)) {
      setSelectedTarget(targets[0].library_key);
    }
  }, [targets, selectedTarget]);

  const versionLabel = source.label || fallbackLabel || `版本 #${source.source_id}`;
  const displaySize = source.size_bytes > 0 ? source.size_bytes : fallbackSize;

  return (
    <div className="mt-2 p-3 rounded-xl bg-black/35 border border-[var(--stroke-hi)] space-y-2.5 text-xs">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 space-y-0.5">
          <div className="font-semibold text-white">确认存到本地库</div>
          <div className="text-[11px] text-[var(--text-dim)] break-words">
            版本：<span className="text-white/90">{versionLabel}</span>
            {displaySize > 0 ? (
              <span className="text-[var(--ink)] tabular-nums"> · {formatBytes(displaySize)}</span>
            ) : null}
          </div>
        </div>
        <button
          type="button"
          aria-label="关闭确认面板"
          disabled={submitting}
          onClick={onCancel}
          className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer disabled:opacity-50"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="space-y-1.5">
        <div className="text-[11px] text-[var(--text-dim)]">保存目标（运行服务的电脑 / NAS 本地库）</div>
        {targets.length === 1 ? (
          <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.4)] text-[11px] text-[var(--ink)] font-medium">
            <HardDrive className="w-3 h-3 shrink-0" />
            <span>{targets[0].name}</span>
          </div>
        ) : targets.length > 1 ? (
          <div role="group" aria-label="选择目标本地库" className="flex flex-wrap gap-1.5">
            {targets.map((t) => {
              const active = selectedTarget === t.library_key;
              return (
                <GlassCapsule
                  key={t.library_key}
                  size="sm"
                  active={active}
                  disabled={submitting}
                  onClick={() => setSelectedTarget(t.library_key)}
                >
                  <HardDrive className="w-3 h-3" />
                  {t.name}
                </GlassCapsule>
              );
            })}
          </div>
        ) : (
          <div className="text-[11px] text-[var(--gold)]">暂无可用的本地库目标目录。</div>
        )}
      </div>

      <p className="text-[11px] text-[var(--text-faint)] leading-relaxed">
        此版本将另存到 AVera 所在的电脑或 NAS。原文件和收藏状态都会保留。
      </p>

      {errorText ? (
        <p role="alert" className="text-[11px] text-[var(--danger)]">
          {errorText}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-1.5 pt-1 border-t border-white/[0.06]">
        <GlassCapsule size="sm" disabled={submitting} onClick={onCancel}>
          取消
        </GlassCapsule>
        <PrimaryCta
          size="sm"
          disabled={submitting || !selectedTarget}
          onClick={() => {
            if (!submitting && selectedTarget) onConfirm(selectedTarget);
          }}
        >
          {submitting ? <Loader2 className="w-3 h-3 animate-spin" /> : <HardDrive className="w-3 h-3" />}
          {submitting ? '提交中…' : '确认存到本地库'}
        </PrimaryCta>
      </div>
    </div>
  );
};

export const LocalCopyJobCard: React.FC<{
  job: LocalCopyJob;
  showTitle?: boolean;
  canManage: boolean;
  retrying?: boolean;
  onRetry?: (job: LocalCopyJob) => void;
  onPlayReady?: (job: LocalCopyJob) => void;
  onOpenItem?: (itemId: number) => void;
  compact?: boolean;
}> = ({
  job,
  showTitle = false,
  canManage,
  retrying = false,
  onRetry,
  onPlayReady,
  onOpenItem,
  compact = false,
}) => {
  const active = isActiveLocalCopyState(job.state);
  const stateLabel = LOCAL_COPY_STATE_LABEL[job.state] ?? '处理中';
  const statusText = sanitizeCopyMessage(job.status_text, stateLabel);
  const failureNote =
    job.state === 'failed'
      ? sanitizeCopyMessage(job.message, '保存未完成，请检查源片连接和目标目录空间后重试')
      : sanitizeCopyMessage(job.message, '');
  const hasProgress = job.bytes_total > 0;
  const pct = hasProgress ? Math.max(0, Math.min(100, Math.round((job.bytes_done / job.bytes_total) * 100))) : null;

  return (
    <div
      className={[
        'rounded-xl border text-xs space-y-1.5',
        compact ? 'px-3 py-2 bg-black/30 border-[var(--stroke)]' : 'p-3 bg-white/[0.04] border-[var(--stroke)]',
      ].join(' ')}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 flex-1 space-y-0.5">
          {showTitle ? (
            <div className="flex flex-wrap items-center gap-1.5 min-w-0">
              {onOpenItem && job.item_id > 0 ? (
                <button
                  type="button"
                  onClick={() => onOpenItem(job.item_id)}
                  className="text-xs font-semibold text-white hover:text-[var(--ink)] truncate text-left cursor-pointer"
                >
                  {job.title || `影片 #${job.item_id}`}
                </button>
              ) : (
                <span className="text-xs font-semibold text-white truncate">
                  {job.title || `影片 #${job.item_id}`}
                </span>
              )}
              {job.label ? (
                <span className="text-[11px] text-[var(--text-dim)] truncate">· {job.label}</span>
              ) : null}
            </div>
          ) : null}
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-dim)]">
            <span
              className={[
                'inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold',
                job.state === 'ready'
                  ? 'bg-[var(--soft)] text-[var(--ink)]'
                  : job.state === 'failed'
                    ? 'bg-white/[0.08] text-[var(--danger)]'
                    : active
                      ? 'bg-[var(--soft)] text-[var(--ink)]'
                      : 'bg-white/[0.08] text-[var(--text-dim)]',
              ].join(' ')}
            >
              {active ? <Loader2 className="w-2.5 h-2.5 animate-spin" /> : null}
              {job.state === 'ready' ? <CheckCircle2 className="w-2.5 h-2.5" /> : null}
              {stateLabel}
            </span>
            {job.target_name ? <span>目标：{job.target_name}</span> : null}
            {statusText && statusText !== stateLabel ? <span className="truncate">· {statusText}</span> : null}
            {hasProgress && (active || job.state === 'paused') ? (
              <span className="tabular-nums text-[var(--ink)]">
                · {formatBytes(job.bytes_done)} / {formatBytes(job.bytes_total)}
                {pct !== null ? ` (${pct}%)` : ''}
              </span>
            ) : null}
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {job.state === 'failed' && canManage && job.can_retry && onRetry ? (
            <GlassCapsule size="sm" disabled={retrying} onClick={() => onRetry(job)}>
              <RotateCcw className={`w-3 h-3 ${retrying ? 'animate-spin' : ''}`} />
              {retrying ? '重试中…' : '重试'}
            </GlassCapsule>
          ) : null}
          {job.state === 'ready' && job.local_source_id != null && onPlayReady ? (
            <GlassCapsule size="sm" active onClick={() => onPlayReady(job)}>
              <Play className="w-3 h-3 fill-current" /> 播放本地版
            </GlassCapsule>
          ) : null}
        </div>
      </div>

      {hasProgress && active ? (
        <div className="h-1.5 rounded-full bg-white/[0.08] overflow-hidden">
          <div
            className="h-full rounded-full bg-[var(--accent)] transition-[width] duration-300"
            style={{ width: `${pct ?? 0}%` }}
          />
        </div>
      ) : null}

      {job.state === 'failed' && failureNote ? (
        <div className="text-[11px] text-[var(--danger)] leading-relaxed">{failureNote}</div>
      ) : job.state !== 'ready' && failureNote && failureNote !== statusText ? (
        <div className="text-[11px] text-[var(--text-faint)] leading-relaxed">{failureNote}</div>
      ) : null}
    </div>
  );
};

export const LocalCopyTabStrip: React.FC<{
  jobs: LocalCopyJob[];
  onOpenFilesTab: () => void;
}> = ({ jobs, onOpenFilesTab }) => {
  if (!jobs || jobs.length === 0) return null;
  const primary =
    jobs.find((j) => isActiveLocalCopyState(j.state)) ??
    jobs.find((j) => j.state === 'failed') ??
    jobs.find((j) => j.state === 'ready') ??
    jobs[0];
  if (!primary) return null;

  const active = isActiveLocalCopyState(primary.state);
  const pct =
    primary.bytes_total > 0
      ? Math.max(0, Math.min(100, Math.round((primary.bytes_done / primary.bytes_total) * 100)))
      : null;
  const label = sanitizeCopyMessage(primary.status_text, LOCAL_COPY_STATE_LABEL[primary.state] ?? '处理中');

  return (
    <GlassCapsule size="sm" active={active} onClick={onOpenFilesTab} title="查看当前影片的手动入库进度">
      {active ? (
        <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--ink)]" />
      ) : primary.state === 'ready' ? (
        <CheckCircle2 className="w-3.5 h-3.5 text-[var(--ink)]" />
      ) : (
        <HardDrive className="w-3.5 h-3.5 text-[var(--gold)]" />
      )}
      <span className="truncate max-w-[14rem]">
        手动入库：{label}
        {active && pct !== null ? ` ${pct}%` : ''}
      </span>
    </GlassCapsule>
  );
};

export const OrganizerLocalCopiesPanel: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, authUser, capabilities } = useApp();
  const isAdmin = !authUser || authUser.role === 'admin';
  const userScope = getLocalCopiesUserScope(authUser, capabilities);
  const pageVisible = usePageVisible();

  const [open, setOpen] = useState(false);
  const [searchInput, setSearchInput] = useState('');
  const [candidates, setCandidates] = useState<Array<{ item_id: number; title: string; number: string }>>([]);
  const [searching, setSearching] = useState(false);
  const [searchDone, setSearchDone] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [selectedCandidate, setSelectedCandidate] = useState<{ item_id: number; title: string; number: string } | null>(
    null,
  );
  const [confirmSourceId, setConfirmSourceId] = useState<number | null>(null);
  const [submitError, setSubmitError] = useState('');
  const [submittingKey, setSubmittingKey] = useState<string | null>(null);
  const [retryingMap, setRetryingMap] = useState<Record<string, boolean>>({});

  const searchSeqRef = useRef(0);
  const submittingRef = useRef<Set<string>>(new Set());
  const retryingRef = useRef<Set<string>>(new Set());
  const prevScopeRef = useRef(userScope);
  const seenReadyRef = useRef<Set<string>>(new Set());
  const hadActiveRef = useRef(false);

  // Account or permission switch: drop previous user's cached local-copies and reset panel UI
  useEffect(() => {
    if (prevScopeRef.current !== userScope) {
      prevScopeRef.current = userScope;
      qc.removeQueries({ queryKey: ['local-copies'] });
      setOpen(false);
      setSearchInput('');
      setCandidates([]);
      setSearchDone(false);
      setSearchError('');
      setSelectedCandidate(null);
      setConfirmSourceId(null);
      setSubmitError('');
      seenReadyRef.current.clear();
      hadActiveRef.current = false;
    }
  }, [userScope, qc]);

  const manageQuery = useQuery({
    queryKey: ['local-copies', 'manage', userScope],
    queryFn: () => fetchLocalCopies(),
    enabled: isAdmin && !transport.isDemoMode(),
    retry: false,
    refetchInterval: (q) =>
      open && pageVisible && Boolean(q.state.data?.jobs?.some((j) => isActiveLocalCopyState(j.state)))
        ? 3500
        : false,
  });

  const manageData = manageQuery.data;
  const canManage = isAdmin && Boolean(manageData?.can_manage);

  useEffect(() => {
    if (!canManage) {
      setConfirmSourceId(null);
      setSubmitError('');
    }
  }, [canManage]);

  useEffect(() => {
    if (open && isAdmin && !transport.isDemoMode()) {
      void manageQuery.refetch();
    }
  }, [open, isAdmin]);

  const itemCopiesQuery = useQuery({
    queryKey: ['local-copies', 'item', selectedCandidate?.item_id ?? 0, userScope],
    queryFn: () => fetchLocalCopies(selectedCandidate!.item_id),
    enabled: open && canManage && Boolean(selectedCandidate && selectedCandidate.item_id > 0),
    retry: false,
    refetchInterval: (q) =>
      open && pageVisible && Boolean(q.state.data?.jobs?.some((j) => isActiveLocalCopyState(j.state)))
        ? 3500
        : false,
  });

  // Invalidate film queries once when a copy job transitions to ready
  useEffect(() => {
    const jobs = manageData?.jobs ?? [];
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
  }, [manageData?.jobs, qc]);

  const runSearch = async (rawQuery: string) => {
    const q = rawQuery.trim();
    const seq = ++searchSeqRef.current;
    if (!q) {
      setCandidates([]);
      setSearchDone(false);
      setSearchError('');
      setSearching(false);
      return;
    }
    setSearching(true);
    setSearchError('');
    try {
      const res = await listCopyCandidates(q);
      if (seq !== searchSeqRef.current) return;
      setCandidates(Array.isArray(res?.items) ? res.items : []);
      setSearchDone(true);
    } catch (e) {
      if (seq !== searchSeqRef.current) return;
      setCandidates([]);
      setSearchDone(true);
      setSearchError(formatLocalCopyError(e, '查找作品失败，请稍后重试'));
    } finally {
      if (seq === searchSeqRef.current) setSearching(false);
    }
  };

  useEffect(() => {
    if (!open || !canManage) return;
    const q = searchInput.trim();
    if (!q) {
      searchSeqRef.current += 1;
      setCandidates([]);
      setSearchDone(false);
      setSearchError('');
      setSearching(false);
      return;
    }
    const timer = window.setTimeout(() => {
      void runSearch(q);
    }, 320);
    return () => window.clearTimeout(timer);
  }, [searchInput, open, canManage]);

  const targets = manageData?.targets ?? [];
  const recentJobs = manageData?.jobs ?? [];
  const activeCount = useMemo(
    () => recentJobs.filter((j) => isActiveLocalCopyState(j.state)).length,
    [recentJobs],
  );

  // Only render in admin organizer when user can manage AND there is at least one target or history
  if (!canManage || transport.isDemoMode()) return null;
  if (targets.length === 0 && recentJobs.length === 0) return null;

  const selectedSources = itemCopiesQuery.data?.sources ?? [];
  const selectedTargets = itemCopiesQuery.data?.targets?.length ? itemCopiesQuery.data.targets : targets;
  const selectedItemJobs = itemCopiesQuery.data?.jobs ?? [];

  const handleConfirmCopy = async (itemId: number, src: CopySource, targetKey: string) => {
    const key = `${itemId}:${src.source_id}`;
    if (submittingRef.current.has(key)) return;
    const existingActive = [...selectedItemJobs, ...recentJobs].some(
      (j) => j.item_id === itemId && j.source_id === src.source_id && isActiveLocalCopyState(j.state),
    );
    if (existingActive) {
      setSubmitError('该版本已有进行中的入库任务，请勿重复提交');
      return;
    }
    submittingRef.current.add(key);
    setSubmittingKey(key);
    setSubmitError('');
    try {
      await requestLocalCopy(itemId, src, targetKey);
      setConfirmSourceId(null);
      pushToast('已加入手动入库队列', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] }),
        qc.invalidateQueries({ queryKey: ['local-copies', 'item', itemId, userScope] }),
      ]);
    } catch (e) {
      setSubmitError(formatLocalCopyError(e, '提交手动入库失败，请稍后重试'));
    } finally {
      submittingRef.current.delete(key);
      setSubmittingKey((cur) => (cur === key ? null : cur));
    }
  };

  const handleRetryJob = async (job: LocalCopyJob) => {
    if (!canManage || !job.can_retry || retryingRef.current.has(job.job_id)) return;
    retryingRef.current.add(job.job_id);
    setRetryingMap((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      await retryLocalCopy(job.job_id);
      pushToast('已重新提交该项入库任务', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage', userScope] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
    } catch (e) {
      pushToast(formatLocalCopyError(e, '重试失败，请稍后重试'), 'danger');
    } finally {
      retryingRef.current.delete(job.job_id);
      setRetryingMap((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
    }
  };

  const foldBadge =
    activeCount > 0
      ? `${activeCount} 项进行中`
      : targets.length > 0
        ? `${targets.length} 个本地目标`
        : `${recentJobs.length} 条记录`;

  return (
    <div className="glass-card overflow-hidden">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="w-full px-5 py-4 flex items-center justify-between gap-3 text-left hover:bg-white/[0.03] transition-colors cursor-pointer"
      >
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold text-white">手动入库</span>
            <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/[0.08] text-[var(--text-dim)] tabular-nums">
              {foldBadge}
            </span>
          </div>
          <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
            按作品选择指定版本另存副本到本地库，不处理原文件，也不自动更名或删除
          </div>
        </div>
        <ChevronDown
          className={`w-4 h-4 text-[var(--text-dim)] shrink-0 transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {open ? (
        <div className="px-5 pb-5 pt-3 border-t border-[var(--stroke)] space-y-5 text-xs">
          {/* A. 查找作品并选择版本保存 */}
          {targets.length > 0 ? (
            <div className="space-y-3">
              <SectionHeader
                title="选择作品与版本"
                badge={`${targets.length} 个可用目标`}
                subtitle="仅将你明确确认的版本复制到运行服务的本地库目录"
              />

              <form
                className="flex flex-wrap items-center gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void runSearch(searchInput);
                }}
              >
                <div className="relative flex-1 min-w-[200px]">
                  <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    aria-label="查找要手动入库的作品"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    placeholder="输入番号或标题查找作品…"
                    className="w-full pl-8 pr-8 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                  />
                  {searchInput ? (
                    <button
                      type="button"
                      aria-label="清空搜索"
                      onClick={() => setSearchInput('')}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-faint)] hover:text-white cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  ) : null}
                </div>
                <GlassCapsule size="sm" type="submit" disabled={searching || !searchInput.trim()}>
                  {searching ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
                  查找
                </GlassCapsule>
              </form>

              {searchError ? (
                <div role="alert" className="text-[11px] text-[var(--danger)]">
                  {searchError}
                </div>
              ) : null}

              {candidates.length > 0 ? (
                <div className="space-y-1.5 max-h-48 overflow-y-auto pr-0.5">
                  {candidates.map((cand) => {
                    const active = selectedCandidate?.item_id === cand.item_id;
                    return (
                      <button
                        key={cand.item_id}
                        type="button"
                        onClick={() => {
                          setSelectedCandidate(cand);
                          setConfirmSourceId(null);
                          setSubmitError('');
                        }}
                        className={[
                          'w-full px-3 py-2 rounded-xl border flex items-center justify-between gap-2 text-left transition-colors cursor-pointer',
                          active
                            ? 'bg-[var(--soft)] border-[var(--accent)] text-white'
                            : 'bg-white/[0.04] border-[var(--stroke)] text-white/90 hover:border-[var(--stroke-hi)]',
                        ].join(' ')}
                      >
                        <div className="min-w-0 flex items-center gap-2">
                          {cand.number ? (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-white/[0.08] text-[var(--ink)] shrink-0 tabular-nums">
                              {cand.number}
                            </span>
                          ) : null}
                          <span className="truncate font-medium">{cand.title}</span>
                        </div>
                        <span className="text-[10px] text-[var(--text-dim)] shrink-0">
                          {active ? '已选中' : '选版本'}
                        </span>
                      </button>
                    );
                  })}
                </div>
              ) : searchDone && !searching && !searchError ? (
                <div className="text-[11px] text-[var(--text-faint)]">未找到匹配作品，可尝试更换番号或关键词。</div>
              ) : null}

              {selectedCandidate ? (
                <div className="p-3.5 rounded-2xl bg-black/30 border border-[var(--stroke-hi)] space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0 flex items-center gap-2">
                      {selectedCandidate.number ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[var(--soft)] text-[var(--ink)] shrink-0 tabular-nums">
                          {selectedCandidate.number}
                        </span>
                      ) : null}
                      <span className="text-xs font-semibold text-white truncate">{selectedCandidate.title}</span>
                    </div>
                    <button
                      type="button"
                      aria-label="收起已选作品"
                      onClick={() => {
                        setSelectedCandidate(null);
                        setConfirmSourceId(null);
                        setSubmitError('');
                      }}
                      className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  {itemCopiesQuery.isLoading ? (
                    <div className="py-2 text-[11px] text-[var(--text-faint)] flex items-center gap-1.5">
                      <Loader2 className="w-3.5 h-3.5 animate-spin" /> 读取可用版本中…
                    </div>
                  ) : itemCopiesQuery.isError ? (
                    <div className="text-[11px] text-[var(--danger)]">
                      {formatLocalCopyError(itemCopiesQuery.error, '读取该作品版本失败，请稍后重试')}
                    </div>
                  ) : selectedSources.length === 0 ? (
                    <div className="text-[11px] text-[var(--text-faint)]">该作品暂无可查看的版本。</div>
                  ) : (
                    <div className="space-y-2">
                      {selectedSources.map((src) => {
                        const allowed = getAllowedCopyTargets(src, selectedTargets);
                        const job = pickJobForSource(selectedItemJobs, src.source_id);
                        const hasActiveJob = Boolean(job && isActiveLocalCopyState(job.state));
                        const isConfirming = confirmSourceId === src.source_id;
                        const subKey = `${selectedCandidate.item_id}:${src.source_id}`;
                        const canStartCopy = src.can_save && allowed.length > 0 && !hasActiveJob;

                        return (
                          <div
                            key={src.source_id}
                            className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] space-y-2"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="min-w-0 flex-1 space-y-1">
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="font-medium text-white truncate">{src.label}</span>
                                  {src.library_name ? (
                                    <span className="text-[11px] text-[var(--text-dim)]">· {src.library_name}</span>
                                  ) : null}
                                  {src.size_bytes > 0 ? (
                                    <span className="text-[11px] text-[var(--ink)] tabular-nums">
                                      {formatBytes(src.size_bytes)}
                                    </span>
                                  ) : null}
                                </div>
                                <LocalCopySourceLine source={src} />
                              </div>

                              {canStartCopy ? (
                                <GlassCapsule
                                  size="sm"
                                  active={isConfirming}
                                  onClick={() => {
                                    setSubmitError('');
                                    setConfirmSourceId((cur) => (cur === src.source_id ? null : src.source_id));
                                  }}
                                >
                                  <HardDrive className="w-3 h-3 text-[var(--ink)]" />
                                  {isConfirming ? '收起' : '存到本地库'}
                                </GlassCapsule>
                              ) : null}
                            </div>

                            {isConfirming && canStartCopy ? (
                              <LocalCopyConfirmPanel
                                source={src}
                                targets={allowed}
                                submitting={submittingKey === subKey}
                                errorText={submitError}
                                onConfirm={(targetKey) => void handleConfirmCopy(selectedCandidate.item_id, src, targetKey)}
                                onCancel={() => {
                                  setConfirmSourceId(null);
                                  setSubmitError('');
                                }}
                              />
                            ) : null}

                            {job ? (
                              <LocalCopyJobCard
                                job={job}
                                compact
                                canManage={canManage}
                                retrying={Boolean(retryingMap[job.job_id])}
                                onRetry={(j) => void handleRetryJob(j)}
                                onPlayReady={(j) => {
                                  if (j.local_source_id != null) {
                                    navigate(`/play/${selectedCandidate.item_id}?key=${encodeURIComponent(`f${j.local_source_id}`)}`);
                                  }
                                }}
                              />
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              ) : null}
            </div>
          ) : (
            <div className="text-[11px] text-[var(--text-dim)]">
              当前没有开启「接收手动保存的副本」的本地库目录，以下仅展示历史手动入库记录。
            </div>
          )}

          {/* B. 最近任务队列 */}
          <div className="space-y-2.5 pt-3 border-t border-[var(--stroke)]">
            <SectionHeader
              title="最近任务"
              badge={recentJobs.length > 0 ? `${recentJobs.length} 项` : '暂无'}
              action={
                <GlassCapsule size="sm" disabled={manageQuery.isFetching} onClick={() => void manageQuery.refetch()}>
                  <RefreshCw className={`w-3.5 h-3.5 ${manageQuery.isFetching ? 'animate-spin' : ''}`} /> 刷新
                </GlassCapsule>
              }
            />
            {recentJobs.length === 0 ? (
              <div className="text-[11px] text-[var(--text-faint)]">
                暂无手动入库任务，可在上方搜索作品并选择版本保存。
              </div>
            ) : (
              <div className="space-y-2">
                {recentJobs.map((job) => (
                  <LocalCopyJobCard
                    key={job.job_id}
                    job={job}
                    showTitle
                    canManage={canManage}
                    retrying={Boolean(retryingMap[job.job_id])}
                    onRetry={(j) => void handleRetryJob(j)}
                    onOpenItem={(iid) => navigate(`/item/${iid}?tab=files`)}
                    onPlayReady={(j) => {
                      if (j.item_id > 0 && j.local_source_id != null) {
                        navigate(`/play/${j.item_id}?key=${encodeURIComponent(`f${j.local_source_id}`)}`);
                      }
                    }}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
};
