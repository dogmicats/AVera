import { CopyTiming } from './CopyTiming';
// Shared "手动入库" presentation for the existing detail and organizer entry points.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  HardDrive,
  Loader2,
  PauseCircle,
  Play,
  PlayCircle,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import { formatBytes } from '@/adapters/player';
import { transport, TransportError } from '@/adapters/transport';
import {
  cancelLocalCopy,
  checkLocalCopySpace,
  discardLocalCopy,
  forgetLocalCopy,
  fetchLocalCopies,
  listCopyCandidates,
  pauseLocalCopy,
  requestLocalCopy,
  retryLocalCopy,
  unlockLocalCopy,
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
  cancelled: '已取消',
  missing: '副本不可用',
};

const UNSAFE_URL_RE = /\b(?:https?|rtsp|rtmp|ftp|ftps|smb|file|wss?):\/\/|\bmagnet:\?/i;
const UNSAFE_SECRET_RE =
  /(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth(?:orization)?|bearer\s+\S+|secret|password|passwd|cookie|session[_-]?id|x-avera-csrf|sk-[a-z0-9]{8,}|token=[a-z0-9._-]+)/i;
const UNSAFE_RAW_ERROR_RE =
  /(?:traceback\b|stack\s*trace|exception:|errno\b|eacces|enoent|enospc|etimedout|econnrefused|econnreset|oserror|ioerror|permissionerror|filenotfounderror|sqlite|sqlstate|database\s+is\s+locked|http\s*[45]\d\d|status\s*code\s*[45]\d\d|typeerror|valueerror|runtimeerror|referenceerror|syntaxerror|json\.parse|unexpected\s+token|failed\s+to\s+fetch|networkerror|aborterror|[a-z]:\\[^\s]+|\\\\[^\s]+|\/(?:usr|var|etc|app|opt|root|home|mnt|media|data|storage|srv|tmp|users|volumes|volume\d*)\/[^\s]+)/i;

export function isActiveLocalCopyState(state: LocalCopyJob['state']): boolean {
  return ACTIVE_STATES.has(state);
}

export function isCancelPendingLocalCopy(job: LocalCopyJob | null | undefined): boolean {
  return Boolean(job?.cancel_pending) && job?.state !== 'cancelled' && job?.state !== 'ready';
}

export function isPausingLocalCopy(job: LocalCopyJob | null | undefined): boolean {
  return Boolean(job?.pausing) && !isCancelPendingLocalCopy(job) && job?.state !== 'cancelled' && job?.state !== 'ready';
}

export function canCancelLocalCopy(job: LocalCopyJob | null | undefined): boolean {
  if (!job || !job.can_cancel) return false;
  if (typeof job.generation !== 'number' || !Number.isFinite(job.generation) || job.generation <= 0) {
    return false;
  }
  if (job.state === 'ready' || job.state === 'cancelled' || job.cancel_pending) return false;
  return true;
}

export function formatLocalCopyDirection(method?: string, targetName?: string): string {
  const safeMethod = sanitizeCopyMessage(method, '');
  const safeTarget = sanitizeCopyMessage(targetName, '');
  if (safeMethod && safeTarget) return `${safeMethod} → ${safeTarget}`;
  if (safeTarget) return `目标：${safeTarget}`;
  if (safeMethod) return `方式：${safeMethod}`;
  return '';
}

export function getLocalCopyCheckingNote(job: LocalCopyJob): string {
  if (job.state === 'checking') {
    return '已完成复制，正在核验文件完整性，暂不可取消';
  }
  if (job.state === 'indexing') {
    return '核验通过，正在写入本地库，暂不可取消';
  }
  return '';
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

export function formatSafeFileName(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.replace(/[\r\n\t]+/g, ' ').trim();
  if (!trimmed || UNSAFE_URL_RE.test(trimmed) || UNSAFE_SECRET_RE.test(trimmed)) return '';
  const parts = trimmed.split(/[\\/]+/).filter(Boolean);
  const base = parts.length > 0 ? parts[parts.length - 1] : '';
  return sanitizeCopyMessage(base, '');
}

export function formatCopyUpdatedAt(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (!trimmed) return '';
  const dt = new Date(trimmed);
  if (Number.isNaN(dt.getTime())) return '';
  const now = new Date();
  const mm = String(dt.getMonth() + 1).padStart(2, '0');
  const dd = String(dt.getDate()).padStart(2, '0');
  const hh = String(dt.getHours()).padStart(2, '0');
  const mi = String(dt.getMinutes()).padStart(2, '0');
  if (dt.getFullYear() !== now.getFullYear()) {
    return `${dt.getFullYear()}-${mm}-${dd} ${hh}:${mi}`;
  }
  return `${mm}-${dd} ${hh}:${mi}`;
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

export function savePercent(job: LocalCopyJob) {
  if (job.outcome || job.state === 'indexing' || ['waiting_review','verifying','probe'].includes(job.phase || '')) return null;
  if (job.phase === 'checking') return computeCopyPercent(job.checked_bytes || 0, job.bytes_total);
  if (job.state === 'checking' && job.phase !== 'transferring') return null;
  const pct = computeCopyPercent(job.bytes_done, job.bytes_total);
  return pct !== null && isActiveLocalCopyState(job.state) ? Math.min(99, pct) : pct;
}

export function saveProgressText(job: LocalCopyJob) {
  if (job.phase === 'checking') return '已核对 ' + (formatBytes(job.checked_bytes || 0) || '0 B');
  if (job.phase === 'transferring') return '已写入 ' + (formatBytes(job.bytes_done) || '0 B');
  if (job.phase === 'waiting_review') return '上次取回 ' + (formatBytes(job.bytes_done) || '0 B');
  if (job.state === 'indexing' || job.state === 'checking' || job.phase === 'verifying')
    return '文件大小 ' + formatBytes(job.bytes_total);
  return (formatBytes(job.bytes_done) || '0 B') + ' / ' + formatBytes(job.bytes_total);
}

export function computeCopyPercent(bytesDone: number, bytesTotal: number): number | null {
  if (!Number.isFinite(bytesTotal) || bytesTotal <= 0) return null;
  const done = Number.isFinite(bytesDone) && bytesDone > 0 ? bytesDone : 0;
  if (done >= bytesTotal) return 100;
  return Math.max(0, Math.min(99, Math.floor((done / bytesTotal) * 100)));
}

export function formatCopyRate(rateBps?: number | null): string {
  if (typeof rateBps !== 'number' || !Number.isFinite(rateBps) || rateBps <= 0) return '';
  return `${formatBytes(rateBps)}/s`;
}

export function formatCopyPace(job: Pick<LocalCopyJob, 'rate_bps' | 'rate_kind' | 'phase'>): string {
  if (job.phase === 'waiting_review' || job.phase === 'verifying') return '';
  if (job.rate_kind === 'stale') return '等待更新';
  if (job.rate_kind === 'unchanged') return '进度暂未变化';
  if (job.rate_kind === 'waiting') return '正在估算速度';
  const text = formatCopyRate(job.rate_bps);
  return text && job.rate_kind === 'estimate' ? '估算均速 ' + text : text;
}

export function formatCopyEta(etaSeconds?: number | null): string {
  if (typeof etaSeconds !== 'number' || !Number.isFinite(etaSeconds) || etaSeconds <= 0) return '';
  const sec = Math.ceil(etaSeconds);
  if (sec < 60) return `约剩 ${sec} 秒`;
  const totalMin = Math.floor(sec / 60);
  const remSec = sec % 60;
  if (totalMin < 60) {
    return remSec > 0 && totalMin < 10 ? `约剩 ${totalMin} 分 ${remSec} 秒` : `约剩 ${totalMin} 分`;
  }
  const hours = Math.floor(totalMin / 60);
  const remMin = totalMin % 60;
  return remMin > 0 ? `约剩 ${hours} 小时 ${remMin} 分` : `约剩 ${hours} 小时`;
}

export function getLocalCopiesUserScope(
  authUser: AuthUser | null | undefined,
  capabilities: ServerCapabilities | null | undefined,
  serverBase = transport.getConfig().serverBase,
): string {
  const uid = authUser?.local_scope ?? authUser?.id ?? authUser?.user_id ?? authUser?.username ?? 'guest';
  const role = authUser?.role ?? capabilities?.role ?? 'unknown';
  const srv = serverBase.trim();
  return srv ? `${String(uid)}:${String(role)}@${srv}` : `${String(uid)}:${String(role)}`;
}

export const MOUNT_FALLBACK_METHOD = '普通挂载复制';

export function getMountFallbackChoice(source: CopySource | null | undefined): string {
  if (!source || typeof source.mount_choice !== 'string') return '';
  return source.mount_choice.trim() ? source.mount_choice : '';
}

export function hasMountFallback(source: CopySource | null | undefined): boolean {
  return Boolean(getMountFallbackChoice(source));
}

export function canStartLocalCopy(source: CopySource | null | undefined): boolean {
  return Boolean(source && (source.can_save || hasMountFallback(source)));
}

export function getAllowedCopyTargets(
  source: CopySource | undefined,
  targets: Copies['targets'] | undefined,
): Copies['targets'] {
  if (!source || !canStartLocalCopy(source)) return [];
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
    } else if (matched.state === 'cancelled' && job.state !== 'cancelled') {
      matched = job;
    }
  }
  return matched;
}

export const LocalCopySourceLine: React.FC<{
  source: CopySource;
  className?: string;
}> = ({ source, className = '' }) => {
  const kindLabel = source.kind === 'local' ? '本地库' : source.kind === 'mounted' ? '云端挂载' : (COPY_SOURCE_KIND_LABEL[source.kind] ?? '片源');
  const reason = sanitizeCopyMessage(source.reason, '');
  const extraNote = !source.can_save && !source.needs_target && reason ? reason : '';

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
      {extraNote ? (
        <span className="text-[var(--text-faint)] truncate min-w-0" title={extraNote}>
          {extraNote}
        </span>
      ) : null}
    </div>
  );
};

export interface LocalCopyPrecheckVerdict {
  checkKey: string;
  canSubmit: boolean;
}

type SpaceCheckState = 'known' | 'unknown' | 'conflict' | 'unauthorized' | 'offline';

export const LocalCopyPrecheckInfo: React.FC<{
  checkKey: string;
  targetKey: string;
  requiredBytes: number;
  unknownSizeCount: number;
  methods: string[];
  disabled?: boolean;
  canSwitchTarget?: boolean;
  onSwitchTarget?: () => void;
  onVerdictChange: (verdict: LocalCopyPrecheckVerdict) => void;
}> = ({ checkKey, targetKey, requiredBytes, unknownSizeCount, methods, disabled = false, canSwitchTarget = false, onSwitchTarget, onVerdictChange }) => {
  const { authUser, capabilities, transportCfg, captureSession, bossMode } = useApp();
  const scope = getLocalCopiesUserScope(authUser, capabilities, transportCfg.serverBase);
  const scopeTarget = JSON.stringify([scope, targetKey, checkKey]);
  const [result, setResult] = useState<{ scopeTarget: string; state: SpaceCheckState; availableBytes: number | null } | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const seqRef = useRef(0);
  const bossRef = useRef(Boolean(bossMode));
  bossRef.current = Boolean(bossMode);
  const onVerdictRef = useRef(onVerdictChange);
  onVerdictRef.current = onVerdictChange;

  useEffect(() => {
    if (!targetKey || bossMode || transport.isDemoMode()) {
      seqRef.current += 1;
      setResult(null);
      return;
    }
    const isSameSession = captureSession();
    const seq = ++seqRef.current;
    const ctrl = new AbortController();
    setResult(null);
    // Coalesce a same-turn unmount or target change before touching the disk.
    void Promise.resolve().then(() => {
      if (!ctrl.signal.aborted && isSameSession() && !bossRef.current) return checkLocalCopySpace(targetKey, ctrl.signal);
    })
      .then((res) => {
        if (seq !== seqRef.current || ctrl.signal.aborted || !isSameSession() || bossRef.current) return;
        const avail = res?.available_bytes;
        if (typeof avail === 'number' && Number.isFinite(avail) && avail >= 0) {
          setResult({ scopeTarget, state: 'known', availableBytes: avail });
        } else {
          setResult({ scopeTarget, state: avail === null ? 'unknown' : 'offline', availableBytes: null });
        }
      })
      .catch((err: unknown) => {
        if (seq !== seqRef.current || ctrl.signal.aborted || !isSameSession() || bossRef.current) return;
        let nextState: SpaceCheckState = 'offline';
        if (err instanceof TransportError) {
          if (err.status === 409) nextState = 'conflict';
          else if (err.status === 401 || err.status === 403) nextState = 'unauthorized';
          else if (err.status === 404 || err.status === 405 || err.status === 501) nextState = 'unknown';
        }
        setResult({ scopeTarget, state: nextState, availableBytes: null });
      });
    return () => { seqRef.current += 1; ctrl.abort(); };
  }, [targetKey, scope, scopeTarget, bossMode, refreshTick, captureSession]);

  const matched = !bossMode && result !== null && result.scopeTarget === scopeTarget;
  const effectiveState: 'idle' | 'loading' | SpaceCheckState = !targetKey || bossMode || transport.isDemoMode()
    ? 'idle'
    : matched
      ? result.state
      : 'loading';
  const availableBytes = matched ? result.availableBytes : null;
  const insufficient = effectiveState === 'known' && availableBytes !== null && requiredBytes > 0 && availableBytes < requiredBytes;
  const blockedError = effectiveState === 'conflict' || effectiveState === 'unauthorized' || effectiveState === 'offline';
  const canSubmit = Boolean(
    targetKey &&
      !bossMode &&
      (transport.isDemoMode() || (matched && ((effectiveState === 'known' && !insufficient) || effectiveState === 'unknown'))),
  );

  useEffect(() => {
    onVerdictRef.current({ checkKey, canSubmit });
  }, [checkKey, canSubmit]);

  if (bossMode) return null;

  // 正常空间充足时极简一行展示，不堆砌免责声明与底层传输术语；仅空间不足/异常时高亮提醒并给刷新按钮。
  const needsAttention = insufficient || blockedError || effectiveState === 'unknown' || unknownSizeCount > 0;

  return (
    <div className="space-y-1.5 text-[11px] leading-relaxed">
      {targetKey && !transport.isDemoMode() ? (
        effectiveState === 'loading' ? (
          <div className="inline-flex items-center gap-1.5 text-[var(--text-dim)]">
            <Loader2 className="w-3 h-3 animate-spin" />
            <span>正在核查目标空间…</span>
          </div>
        ) : !needsAttention && effectiveState === 'known' && availableBytes !== null ? (
          <div className="flex items-center gap-1.5 text-[var(--text-dim)] tabular-nums">
            <span>目标剩余空间</span>
            <span className="text-[var(--ink)] font-medium">{formatBytes(availableBytes)}</span>
          </div>
        ) : (
          <div
            role={insufficient || blockedError ? 'alert' : undefined}
            className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 ${
              insufficient || effectiveState === 'unauthorized' || effectiveState === 'offline'
                ? 'border-[var(--danger)] bg-black/35 text-[var(--danger)]'
                : effectiveState === 'conflict'
                  ? 'border-[var(--gold)] bg-black/35 text-[var(--gold)]'
                  : 'border-[var(--stroke)] bg-white/[0.03] text-[var(--text-dim)]'
            }`}
          >
            <div className="min-w-0 flex-1 space-y-0.5 tabular-nums">
              {insufficient && availableBytes !== null ? (
                <>
                  <div className="font-semibold">
                    目标空间不足：需要 {formatBytes(requiredBytes)}，当前剩余 {formatBytes(availableBytes)}
                  </div>
                  <div className="text-[var(--text-dim)]">
                    请{canSwitchTarget ? '更换保存目标或' : ''}清理空间后刷新。
                  </div>
                </>
              ) : effectiveState === 'known' && availableBytes !== null ? (
                <>
                  <div>
                    目标剩余空间：<span className="text-[var(--ink)] font-medium">{formatBytes(availableBytes)}</span>
                  </div>
                  {unknownSizeCount > 0 ? <div className="text-[var(--gold)]">该片大小未知，开始前会再次核实空间。</div> : null}
                </>
              ) : effectiveState === 'conflict' ? (
                <span>目标目录已变化，请刷新或重新选择本地库。</span>
              ) : effectiveState === 'unauthorized' ? (
                <span>需要管理员登录才能核查目标空间。</span>
              ) : effectiveState === 'offline' ? (
                <span>暂时无法连接服务端核查空间，请稍后刷新。</span>
              ) : (
                <span>目标空间暂未获取，开始前会自动核实。</span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-1.5 shrink-0">
              {(insufficient || effectiveState === 'conflict') && canSwitchTarget && onSwitchTarget ? (
                <GlassCapsule size="sm" disabled={disabled} onClick={onSwitchTarget}>更换目标</GlassCapsule>
              ) : null}
              <GlassCapsule
                size="sm"
                disabled={disabled}
                onClick={() => {
                  setResult(null);
                  onVerdictRef.current({ checkKey, canSubmit: false });
                  setRefreshTick((n) => n + 1);
                }}
              >
                <RefreshCw className="w-3 h-3" />刷新空间
              </GlassCapsule>
            </div>
          </div>
        )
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
  onConfirm: (targetKey: string, choice?: string) => void;
  onCancel: () => void;
}> = ({ source, fallbackLabel, fallbackSize = 0, targets, submitting, errorText, onConfirm, onCancel }) => {
  const { authUser, capabilities, transportCfg, bossMode } = useApp();
  const userScope = getLocalCopiesUserScope(authUser, capabilities, transportCfg.serverBase);
  const [selectedTarget, setSelectedTarget] = useState<string>(() => targets[0]?.library_key ?? '');
  const [spaceVerdict, setSpaceVerdict] = useState<LocalCopyPrecheckVerdict | null>(null);
  const [useMountFallback, setUseMountFallback] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const mountChoice = getMountFallbackChoice(source);
  const hasFallback = Boolean(mountChoice);

  useEffect(() => {
    setUseMountFallback(false);
    setSpaceVerdict(null);
  }, [userScope, source.source_id, mountChoice]);

  useEffect(() => {
    if (!hasFallback || bossMode) {
      setUseMountFallback(false);
    }
  }, [hasFallback, bossMode]);

  useEffect(() => {
    if (targets.length === 0) {
      setSelectedTarget('');
      return;
    }
    if (!targets.some((t) => t.library_key === selectedTarget)) {
      setSelectedTarget(targets[0].library_key);
    }
  }, [targets, selectedTarget]);

  const fallbackActive = hasFallback && useMountFallback && !bossMode;
  const defaultCanSave = Boolean(source.can_save);
  const canUseCurrentMethod = fallbackActive || defaultCanSave;
  const effectiveChoice = fallbackActive ? mountChoice : defaultCanSave ? source.choice : '';
  const defaultReason = sanitizeCopyMessage(source.reason, '');
  const versionLabel = source.label || fallbackLabel || `版本 #${source.source_id}`;
  const displaySize = source.size_bytes > 0 ? source.size_bytes : source.kind === 'link' ? 0 : fallbackSize;
  const methodList = useMemo(() => {
    if (fallbackActive) return [MOUNT_FALLBACK_METHOD];
    return source.method ? [source.method] : [];
  }, [fallbackActive, source.method]);
  const checkKey = `${userScope}|${selectedTarget}|${source.source_id}:${fallbackActive ? 'mount' : 'default'}:${effectiveChoice}:${displaySize}`;
  const canSubmitSpace = Boolean(
    selectedTarget &&
      canUseCurrentMethod &&
      !bossMode &&
      (transport.isDemoMode() || (spaceVerdict?.checkKey === checkKey && spaceVerdict.canSubmit)),
  );

  const handleCancel = () => {
    setUseMountFallback(false);
    setSpaceVerdict(null);
    onCancel();
  };

  return (
    <div className="mt-2 p-3.5 rounded-xl bg-black/40 border border-[var(--stroke-hi)] space-y-3 text-xs">
      <div className="flex items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="font-semibold text-white">保存到本地库</span>
          {displaySize > 0 ? (
            <span className="text-[11px] text-[var(--ink)] tabular-nums">{formatBytes(displaySize)}</span>
          ) : null}
        </div>
        <button
          type="button"
          aria-label="关闭保存面板"
          disabled={submitting}
          onClick={handleCancel}
          className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer disabled:opacity-50"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="text-[11px] text-[var(--text-dim)] shrink-0">目标库</span>
          {targets.length === 1 ? (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.4)] text-[11px] text-[var(--ink)] font-medium">
              <HardDrive className="w-3 h-3 shrink-0" />
              <span>{targets[0].name}</span>
            </span>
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
                    onClick={() => {
                      if (!active) { setSpaceVerdict(null); setSelectedTarget(t.library_key); }
                    }}
                  >
                    <HardDrive className="w-3 h-3" />
                    {t.name}
                  </GlassCapsule>
                );
              })}
            </div>
          ) : (
            <span className="text-[11px] text-[var(--gold)]">暂无可用本地库</span>
          )}
        </div>
        <LocalCopyPrecheckInfo
          checkKey={checkKey}
          targetKey={selectedTarget}
          requiredBytes={displaySize > 0 ? displaySize : 0}
          unknownSizeCount={displaySize > 0 ? 0 : 1}
          methods={methodList}
          disabled={submitting}
          canSwitchTarget={targets.length > 1}
          onVerdictChange={setSpaceVerdict}
        />
      </div>

      {!defaultCanSave ? (
        <div
          role="alert"
          className="rounded-lg border border-[var(--gold)] bg-black/35 px-2.5 py-1.5 text-[11px] text-[var(--gold)] leading-relaxed break-words"
        >
          {defaultReason || '默认通道当前不可用'}
          {hasFallback && !fallbackActive
            ? '，可在下方切换为普通复制。'
            : !hasFallback
              ? '，暂无法保存。'
              : ''}
        </div>
      ) : null}

      {hasFallback ? (
        <div>
          <button
            type="button"
            onClick={() => setAdvancedOpen((v) => !v)}
            className="inline-flex items-center gap-1 text-[11px] text-[var(--text-faint)] hover:text-white cursor-pointer transition-colors"
          >
            <ChevronDown className={`w-3 h-3 transition-transform ${advancedOpen || !defaultCanSave || fallbackActive ? 'rotate-180' : ''}`} />
            <span>高级选项{fallbackActive ? '（已切普通复制）' : ''}</span>
          </button>
          {advancedOpen || !defaultCanSave || fallbackActive ? (
            <label
              className={[
                'mt-2 flex items-start gap-2 rounded-lg border px-2.5 py-2 text-[11px] leading-relaxed transition-colors',
                fallbackActive
                  ? 'border-[var(--accent)] bg-[var(--soft)]'
                  : 'border-[var(--stroke)] bg-white/[0.04] hover:border-[var(--stroke-hi)]',
                submitting ? 'opacity-60 cursor-not-allowed' : 'cursor-pointer',
              ].join(' ')}
            >
              <input
                type="checkbox"
                role="switch"
                aria-checked={fallbackActive}
                checked={fallbackActive}
                disabled={submitting}
                onChange={(e) => {
                  setSpaceVerdict(null);
                  setUseMountFallback(e.target.checked);
                }}
                className="mt-0.5 w-3.5 h-3.5 accent-[var(--accent)] shrink-0 cursor-pointer"
              />
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="font-medium text-white">本次改用普通挂载复制</div>
                <div className="text-[var(--text-dim)] break-words">
                  默认走高速通道；勾选后仅本次改为直接从挂载盘复制，速度可能较慢。
                </div>
              </div>
            </label>
          ) : null}
        </div>
      ) : null}

      {errorText ? (
        <p role="alert" className="text-[11px] text-[var(--danger)]">
          {errorText}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-white/[0.06]">
        <span className="text-[11px] text-[var(--text-faint)]">云端原件与收藏状态均保留</span>
        <div className="flex items-center gap-1.5">
          <GlassCapsule size="sm" disabled={submitting} onClick={handleCancel}>
            取消
          </GlassCapsule>
          <PrimaryCta
            size="sm"
            disabled={submitting || !canSubmitSpace}
            onClick={() => {
              if (!submitting && selectedTarget && canSubmitSpace) {
                if (fallbackActive) {
                  onConfirm(selectedTarget, mountChoice);
                } else {
                  onConfirm(selectedTarget);
                }
              }
            }}
          >
            {submitting ? <Loader2 className="w-3 h-3 animate-spin" /> : <HardDrive className="w-3 h-3" />}
            {submitting ? '提交中…' : '开始保存'}
          </PrimaryCta>
        </div>
      </div>
    </div>
  );
};

export const LocalCopyCancelConfirm: React.FC<{
  job: LocalCopyJob;
  cancelling?: boolean;
  onConfirm: () => Promise<boolean> | void;
  onClose: () => void;
}> = ({ job, cancelling = false, onConfirm, onClose }) => (
  <div
    role="region"
    aria-label="确认取消本地保存"
    className="p-3 rounded-xl bg-black/40 border border-[var(--danger)] space-y-2"
  >
    <div className="text-xs font-semibold text-white">确认取消本次本地保存？</div>
    <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
      将清理这次尚未完成的暂存。云端原件和已保存的本地副本都会保留。
    </p>
    {job.remote_active ? (
      <p className="text-[11px] text-[var(--gold)] leading-relaxed">
        外部取回可能继续。不会删除远端文件或重复提交。
      </p>
    ) : null}
    <div className="flex flex-wrap items-center justify-end gap-1.5">
      <GlassCapsule size="sm" disabled={cancelling} onClick={onClose}>
        暂不取消
      </GlassCapsule>
      <button
        type="button"
        disabled={cancelling}
        onClick={async () => {
          if (cancelling) return;
          const ok = await onConfirm();
          if (ok !== false) onClose();
        }}
        className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold border border-[var(--danger)] bg-black/35 text-[var(--danger)] hover:bg-white/[0.08] transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {cancelling ? <Loader2 className="w-3 h-3 animate-spin" /> : <XCircle className="w-3 h-3" />}
        {cancelling ? '取消中…' : '确认取消保存'}
      </button>
    </div>
  </div>
);

const SelfManagedLocalCopyCancelConfirm: React.FC<{
  job: LocalCopyJob;
  onBusyChange: (busy: boolean) => void;
  onClose: () => void;
}> = ({ job, onBusyChange, onClose }) => {
  const qc = useQueryClient();
  const { pushToast, captureSession, bossMode } = useApp();
  const [cancelling, setCancelling] = useState(false);
  const lockRef = useRef(false);
  const mountedRef = useRef(true);
  const bossModeRef = useRef(Boolean(bossMode));
  bossModeRef.current = Boolean(bossMode);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      onBusyChange(false);
    };
  }, [onBusyChange]);

  useEffect(() => {
    if (bossMode) onClose();
  }, [bossMode, onClose]);

  const handleConfirm = async (): Promise<boolean> => {
    if (lockRef.current || bossModeRef.current || !canCancelLocalCopy(job)) return false;
    const isSameSession = captureSession();
    lockRef.current = true;
    setCancelling(true);
    onBusyChange(true);
    try {
      const updated = await cancelLocalCopy(job);
      if (!mountedRef.current || !isSameSession() || bossModeRef.current) return false;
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
      await qc.invalidateQueries({ queryKey: ['local-copies'] });
      return true;
    } catch (e) {
      if (!mountedRef.current || !isSameSession() || bossModeRef.current) return false;
      pushToast(formatLocalCopyError(e, '取消保存失败，请刷新任务状态后重试'), 'danger');
      if (e instanceof TransportError && e.status === 409) {
        void qc.invalidateQueries({ queryKey: ['local-copies'] });
      }
      return false;
    } finally {
      lockRef.current = false;
      if (mountedRef.current) {
        setCancelling(false);
        onBusyChange(false);
      }
    }
  };

  return (
    <LocalCopyCancelConfirm
      job={job}
      cancelling={cancelling}
      onConfirm={handleConfirm}
      onClose={onClose}
    />
  );
};

const SelfManagedLocalCopyUnlockConfirm: React.FC<{
  job: LocalCopyJob;
  onBusyChange: (busy: boolean) => void;
  onClose: () => void;
}> = ({ job, onBusyChange, onClose }) => {
  const { pushToast, captureSession, bossMode } = useApp();
  const qc = useQueryClient();
  const [unlocking, setUnlocking] = useState(false);
  const lockRef = useRef(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      onBusyChange(false);
    };
  }, [onBusyChange]);

  useEffect(() => {
    if (bossMode) onClose();
  }, [bossMode, onClose]);

  const handleConfirm = async () => {
    if (lockRef.current || !job.can_unlock || !job.generation) return;
    const isSameSession = captureSession();
    lockRef.current = true;
    setUnlocking(true);
    onBusyChange(true);
    try {
      await unlockLocalCopy(job);
      if (!mountedRef.current || !isSameSession()) return;
      pushToast('已解锁旧记录，现在可以重新发起保存到本地', 'accent');
      await qc.invalidateQueries({ queryKey: ['local-copies'] });
      onClose();
    } catch (e) {
      if (!mountedRef.current || !isSameSession()) return;
      pushToast(formatLocalCopyError(e, '解锁失败，请刷新任务状态后重试'), 'danger');
      if (e instanceof TransportError && e.status === 409) {
        void qc.invalidateQueries({ queryKey: ['local-copies'] });
      }
    } finally {
      lockRef.current = false;
      if (mountedRef.current) {
        setUnlocking(false);
        onBusyChange(false);
      }
    }
  };

  return (
    <div
      role="region"
      aria-label="确认解锁并允许重新取回"
      className="p-3 rounded-xl bg-black/40 border border-[var(--gold)]/60 space-y-2"
    >
      <div className="text-xs font-semibold text-white">确认解锁这条旧取回记录？</div>
      <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
        确认迅雷里已无该片在途任务后再解锁。解锁会保留原记录并解除占用锁，之后可重新发起保存到本地。
      </p>
      <div className="flex flex-wrap items-center justify-end gap-1.5">
        <GlassCapsule size="sm" disabled={unlocking} onClick={onClose}>
          先不解锁
        </GlassCapsule>
        <button
          type="button"
          disabled={unlocking}
          onClick={() => void handleConfirm()}
          className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold border border-[var(--gold)] bg-[var(--gold)]/15 text-[var(--gold)] hover:bg-[var(--gold)]/25 transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {unlocking ? <Loader2 className="w-3 h-3 animate-spin" /> : <RotateCcw className="w-3 h-3" />}
          {unlocking ? '解锁中…' : '确认解锁重下'}
        </button>
      </div>
    </div>
  );
};

export const LocalCopyJobCard: React.FC<{
  job: LocalCopyJob;
  showTitle?: boolean;
  canManage: boolean;
  pausingAction?: boolean;
  retrying?: boolean;
  cancelling?: boolean;
  discarding?: boolean;
  bossMode?: boolean;
  onPause?: (job: LocalCopyJob) => void;
  onRetry?: (job: LocalCopyJob) => void;
  onCancel?: (job: LocalCopyJob) => Promise<boolean> | void;
  onDiscard?: (job: LocalCopyJob) => Promise<boolean> | void;
  onPlayReady?: (job: LocalCopyJob) => void;
  onOpenItem?: (itemId: number) => void;
  onDismiss?: () => void;
  selectable?: boolean;
  selected?: boolean;
  onToggleSelect?: (job: LocalCopyJob) => void;
  compact?: boolean;
}> = ({
  job,
  showTitle = false,
  canManage,
  pausingAction = false,
  retrying = false,
  cancelling = false,
  discarding = false,
  bossMode = false,
  onPause,
  onRetry,
  onCancel,
  onDiscard,
  onPlayReady,
  onOpenItem,
  onDismiss,
  selectable = false,
  selected = false,
  onToggleSelect,
  compact = false,
}) => {
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [confirmUnlock, setConfirmUnlock] = useState(false);
  const [internalCancelling, setInternalCancelling] = useState(false);
  const [internalUnlocking, setInternalUnlocking] = useState(false);

  useEffect(() => {
    setConfirmDiscard(false);
  }, [job.job_id, job.can_discard, job.state, canManage, bossMode]);

  useEffect(() => {
    setConfirmCancel(false);
  }, [job.job_id, job.generation, job.can_cancel, job.cancel_pending, job.state, canManage, bossMode]);

  useEffect(() => {
    setConfirmUnlock(false);
  }, [job.job_id, job.generation, job.can_unlock, job.state, canManage, bossMode]);

  const active = isActiveLocalCopyState(job.state);
  const isCancelPending = isCancelPendingLocalCopy(job);
  const isPausing = isPausingLocalCopy(job);
  const isCancelled = job.state === 'cancelled';
  const stateLabel = isCancelPending
    ? '正在取消'
    : isPausing
      ? '正在暂停'
      : job.outcome ? job.status_text : (LOCAL_COPY_STATE_LABEL[job.state] ?? '处理中');
  const statusText = sanitizeCopyMessage(job.status_text, stateLabel);
  const safeTitle = sanitizeCopyMessage(job.title, job.item_id > 0 ? `影片 #${job.item_id}` : '本地保存任务');
  const safeLabel = sanitizeCopyMessage(job.label, '');
  const directionText = formatLocalCopyDirection(job.method, job.target_name);
  const updatedAtText = formatCopyUpdatedAt(job.updated_at);
  const resumeBytes =
    typeof job.resume_bytes === 'number' && Number.isFinite(job.resume_bytes) && job.resume_bytes > 0
      ? job.resume_bytes
      : 0;
  const rawMessage = sanitizeCopyMessage(job.message, '');
  const failureNote =
    job.state === 'failed'
      ? sanitizeCopyMessage(job.message, '保存未完成，请检查源片连接和目标目录空间后重试')
      : rawMessage;
  const hasProgress = job.bytes_total > 0;
  const pct = savePercent(job);
  const rateText = (job.state === 'copying' || job.phase === 'transferring') && !isPausing && !isCancelPending ? formatCopyPace(job) : '';
  const etaText = (job.state === 'copying' || job.phase === 'transferring') && !isPausing && !isCancelPending ? formatCopyEta(job.eta_seconds) : '';
  const canPauseNow = canManage && !isCancelled && !isCancelPending && Boolean(job.can_pause) && !isPausing && Boolean(onPause);
  const canRetryNow = canManage && !isCancelled && !isCancelPending && Boolean(job.can_retry) && Boolean(onRetry);
  const canCancelNow = canManage && !bossMode && canCancelLocalCopy(job);
  const canUnlockNow =
    canManage && !bossMode && Boolean(job.can_unlock) && typeof job.generation === 'number' && job.generation > 0;
  const supportsNewCancel = canCancelNow || isCancelPending || isCancelled;
  const canDiscardNow =
    canManage && !bossMode && !supportsNewCancel && Boolean(job.can_discard || job.can_forget) && job.state !== 'ready' && Boolean(onDiscard);
  const isCancellingNow = cancelling || internalCancelling;
  const anyBusy = pausingAction || retrying || discarding || isCancellingNow || internalUnlocking;
  const retryButtonLabel = retrying ? '提交中…' : job.outcome === 'review' ? '核对原任务' : job.verify_only ? '重新核对' : resumeBytes > 0 ? '继续复制' : job.state === 'paused' ? '开始复制' : '重新复制';
  const showCheckingNote =
    (job.state === 'checking' || job.state === 'indexing') &&
    !isCancelPending &&
    !canPauseNow &&
    !canRetryNow &&
    !canCancelNow &&
    !canDiscardNow;
  const checkingNote = showCheckingNote ? (rawMessage || getLocalCopyCheckingNote(job)) : '';

  // 详情页紧凑模式下，已取消的历史记录只用极简一行提示，可一键关闭，避免审计术语占满版面。
  if (compact && isCancelled && !canUnlockNow) {
    return (
      <div className="flex items-center justify-between gap-2 rounded-lg bg-white/[0.02] border border-white/[0.06] px-2.5 py-1.5 text-[11px] text-[var(--text-faint)]">
        <span className="truncate">
          上次保存已取消{job.target_name ? ` · ${job.target_name}` : ''}{updatedAtText ? ` · ${updatedAtText}` : ''}
        </span>
        {onDismiss ? (
          <button
            type="button"
            aria-label="关闭这条记录"
            onClick={onDismiss}
            className="p-0.5 text-[var(--text-faint)] hover:text-white cursor-pointer shrink-0"
          >
            <X className="w-3 h-3" />
          </button>
        ) : null}
      </div>
    );
  }

  return (
    <div
      className={[
        'rounded-xl border text-xs space-y-2',
        compact ? 'px-3 py-2.5 bg-black/30 border-[var(--stroke)]' : 'p-3.5 bg-white/[0.04] border-[var(--stroke)]',
        selected ? 'border-[var(--accent)] bg-[var(--soft)]' : '',
      ].join(' ')}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-start gap-2.5 min-w-0 flex-[1_1_16rem]">
          {selectable && onToggleSelect ? (
            <label className="pt-0.5 shrink-0 cursor-pointer">
              <input
                type="checkbox"
                aria-label={`选择任务 ${safeTitle}`}
                checked={selected}
                disabled={anyBusy}
                onChange={() => onToggleSelect(job)}
                className="w-3.5 h-3.5 accent-[var(--accent)] cursor-pointer"
              />
            </label>
          ) : null}
          <div className="min-w-0 flex-1 space-y-1">
            {showTitle ? (
              <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                {onOpenItem && job.item_id > 0 ? (
                  <button
                    type="button"
                    onClick={() => onOpenItem(job.item_id)}
                    className="text-xs font-semibold text-white hover:text-[var(--ink)] break-words text-left cursor-pointer"
                  >
                    {safeTitle}
                  </button>
                ) : (
                  <span className="text-xs font-semibold text-white break-words">{safeTitle}</span>
                )}
                {safeLabel ? (
                  <span className="text-[11px] text-[var(--text-dim)] break-words">· {safeLabel}</span>
                ) : null}
              </div>
            ) : null}
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-dim)]">
              <span
                className={[
                  'inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold shrink-0',
                  job.state === 'ready'
                    ? 'bg-[var(--soft)] text-[var(--ink)]'
                    : isCancelled
                      ? 'bg-white/[0.06] text-[var(--text-dim)]'
                      : job.outcome ? 'bg-white/[0.08] text-[var(--gold)]' : job.state === 'failed'
                        ? 'bg-white/[0.08] text-[var(--danger)]'
                        : isCancelPending || isPausing || job.state === 'paused'
                          ? 'bg-white/[0.08] text-[var(--gold)]'
                          : active
                            ? 'bg-[var(--soft)] text-[var(--ink)]'
                            : 'bg-white/[0.08] text-[var(--text-dim)]',
                ].join(' ')}
              >
                {active || isPausing || isCancelPending ? <Loader2 className="w-2.5 h-2.5 animate-spin" /> : null}
                {job.state === 'ready' ? <CheckCircle2 className="w-2.5 h-2.5" /> : null}
                {stateLabel}
              </span>
              {directionText ? <span className="break-words">{directionText}</span> : null}
              {statusText && statusText !== stateLabel && (!isCancelPending || !statusText.includes('暂停')) ? (
                <span className="break-words">· {statusText}</span>
              ) : null}
              {hasProgress && (active || job.state === 'paused') && !isCancelled ? (
                <span className="tabular-nums text-[var(--ink)]">
                  · {saveProgressText(job)}
                  {pct !== null ? ` (${pct}%)` : ''}
                  {pct === 100 && job.state === 'copying' && !isCancelPending ? ' · 待校验入库' : ''}
                </span>
              ) : !hasProgress && job.bytes_done > 0 && (active || job.state === 'paused') && !isCancelled ? (
                <span className="tabular-nums text-[var(--ink)]">
                  · 已存 {formatBytes(job.bytes_done)}（大小未知）
                </span>
              ) : null}
              {rateText ? <span className="tabular-nums text-[var(--ink)]">· {rateText}</span> : null}
              {etaText ? <span className="tabular-nums text-[var(--text-dim)]">· {etaText}</span> : null}
              {updatedAtText ? (
                <span className="text-[10px] text-[var(--text-faint)] tabular-nums">· {updatedAtText}</span>
              ) : null}
            </div>
            <CopyTiming timing={job.timing} />
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
          {canPauseNow ? (
            <GlassCapsule size="sm" disabled={anyBusy} onClick={() => onPause?.(job)}>
              {pausingAction ? <Loader2 className="w-3 h-3 animate-spin" /> : <PauseCircle className="w-3 h-3" />}
              {pausingAction ? '暂停中…' : '暂停'}
            </GlassCapsule>
          ) : null}
          {canRetryNow ? (
            <GlassCapsule size="sm" disabled={anyBusy} onClick={() => onRetry?.(job)}>
              {retrying ? (
                <Loader2 className="w-3 h-3 animate-spin" />
              ) : resumeBytes > 0 ? (
                <PlayCircle className="w-3 h-3 text-[var(--ink)]" />
              ) : (
                <RotateCcw className="w-3 h-3" />
              )}
              {retryButtonLabel}
            </GlassCapsule>
          ) : null}
          {canCancelNow ? (
            <GlassCapsule
              size="sm"
              active={confirmCancel}
              disabled={anyBusy}
              onClick={() => {
                setConfirmDiscard(false);
                setConfirmCancel((v) => !v);
              }}
            >
              {isCancellingNow ? <Loader2 className="w-3 h-3 animate-spin" /> : <XCircle className="w-3 h-3" />}
              {isCancellingNow ? '取消中…' : '取消保存'}
            </GlassCapsule>
          ) : null}
          {canUnlockNow ? (
            <GlassCapsule
              size="sm"
              active={confirmUnlock}
              disabled={anyBusy}
              onClick={() => {
                setConfirmCancel(false);
                setConfirmDiscard(false);
                setConfirmUnlock((v) => !v);
              }}
            >
              {internalUnlocking ? <Loader2 className="w-3 h-3 animate-spin" /> : <RotateCcw className="w-3 h-3 text-[var(--gold)]" />}
              {internalUnlocking ? '解锁中…' : '解锁重下'}
            </GlassCapsule>
          ) : null}
          {canDiscardNow ? (
            <GlassCapsule
              size="sm"
              active={confirmDiscard}
              disabled={anyBusy}
              onClick={() => {
                setConfirmCancel(false);
                setConfirmDiscard((v) => !v);
              }}
            >
              <Trash2 className="w-3 h-3" />
              {job.can_forget ? '仅移除任务记录' : '清理暂存'}
            </GlassCapsule>
          ) : null}
          {showTitle && !compact && onOpenItem && job.item_id > 0 && job.state !== 'missing' ? (
            <GlassCapsule size="sm" onClick={() => onOpenItem(job.item_id)}>
              查看文件
            </GlassCapsule>
          ) : null}
          {job.state === 'ready' && job.local_source_id != null && onPlayReady ? (
            <GlassCapsule size="sm" active onClick={() => onPlayReady(job)}>
              <Play className="w-3 h-3 fill-current" /> 播放本地版
            </GlassCapsule>
          ) : null}
        </div>
      </div>

      {pct !== null && hasProgress && (active || job.state === 'paused') && !isCancelled ? (
        <div className="h-1.5 rounded-full bg-white/[0.08] overflow-hidden">
          <div
            className={`h-full rounded-full bg-[var(--accent)] transition-[width] duration-300 ${job.state === 'paused' || isCancelPending ? 'opacity-55' : ''}`}
            style={{ width: `${pct ?? 0}%` }}
          />
        </div>
      ) : null}

      {resumeBytes > 0 && !isCancelled && job.state !== 'ready' && (
        <div className="text-xs text-[var(--ink)]">
          已保留暂存 {formatBytes(resumeBytes)}（能否续传取决于片源支持）
        </div>
      )}

      {isCancelPending ? (
        <div className="text-[11px] text-[var(--gold)] leading-relaxed break-words">
          {rawMessage || '已阻止入库，等待读取退出后清理暂存'}
        </div>
      ) : isCancelled ? (
        rawMessage && rawMessage !== statusText ? (
          <div className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">{rawMessage}</div>
        ) : null
      ) : job.state === 'failed' && failureNote ? (
        <div className={job.outcome ? 'text-xs text-[var(--gold)] break-words' : 'text-xs text-[var(--danger)] break-words'}>{failureNote}</div>
      ) : checkingNote ? (
        <div className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">{checkingNote}</div>
      ) : job.state !== 'ready' && failureNote && failureNote !== statusText ? (
        <div className="text-[11px] text-[var(--text-faint)] leading-relaxed break-words">{failureNote}</div>
      ) : null}

      {confirmCancel && canCancelNow ? (
        onCancel ? (
          <LocalCopyCancelConfirm
            job={job}
            cancelling={cancelling}
            onConfirm={() => onCancel(job)}
            onClose={() => setConfirmCancel(false)}
          />
        ) : (
          <SelfManagedLocalCopyCancelConfirm
            job={job}
            onBusyChange={setInternalCancelling}
            onClose={() => setConfirmCancel(false)}
          />
        )
      ) : null}

      {confirmUnlock && canUnlockNow ? (
        <SelfManagedLocalCopyUnlockConfirm
          job={job}
          onBusyChange={setInternalUnlocking}
          onClose={() => setConfirmUnlock(false)}
        />
      ) : null}

      {confirmDiscard && canDiscardNow ? (
        <div
          role="region"
          aria-label={job.can_forget ? '确认移除任务记录' : '确认永久清除暂存'}
          className="p-3 rounded-xl bg-black/40 border border-[var(--danger)] space-y-2"
        >
          <div className="text-xs font-semibold text-white">{job.can_forget ? '从保存任务中移除这条记录？' : '确认永久清除此未完成任务与暂存文件？'}</div>
          <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
            {job.can_forget ? '保留云端和本地文件、片库资料及观看进度。不会重新下载。' : '只删除这条未完成记录和已复制的部分，无法恢复。原文件和收藏保持不变。'}
          </p>
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            <GlassCapsule size="sm" disabled={discarding} onClick={() => setConfirmDiscard(false)}>
              取消
            </GlassCapsule>
            <button
              type="button"
              disabled={discarding}
              onClick={async () => {
                if (!onDiscard || discarding) return;
                const ok = await onDiscard(job);
                if (ok !== false) setConfirmDiscard(false);
              }}
              className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold border border-[var(--danger)] bg-black/35 text-[var(--danger)] hover:bg-white/[0.08] transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {discarding ? <Loader2 className="w-3 h-3 animate-spin" /> : <Trash2 className="w-3 h-3" />}
              {discarding ? '处理中…' : job.can_forget ? '确认移除记录' : '确认永久清除'}
            </button>
          </div>
        </div>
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
    jobs.find((j) => j.state === 'paused') ??
    jobs.find((j) => j.state === 'ready') ??
    jobs[0];
  if (!primary) return null;

  const active = isActiveLocalCopyState(primary.state);
  const cancelPending = isCancelPendingLocalCopy(primary);
  const pausing = isPausingLocalCopy(primary);
  const cancelled = primary.state === 'cancelled';
  const pct = savePercent(primary);
  const fallbackLabel = cancelPending
    ? '正在取消'
    : pausing
      ? '正在暂停'
      : (LOCAL_COPY_STATE_LABEL[primary.state] ?? '处理中');
  const label = cancelPending ? '正在取消' : sanitizeCopyMessage(primary.status_text, fallbackLabel);

  return (
    <GlassCapsule size="sm" active={active && !cancelPending} onClick={onOpenFilesTab} title="查看当前影片的手动入库进度">
      {active || cancelPending ? (
        <Loader2 className={`w-3.5 h-3.5 animate-spin ${cancelPending ? 'text-[var(--gold)]' : 'text-[var(--ink)]'}`} />
      ) : primary.state === 'ready' ? (
        <CheckCircle2 className="w-3.5 h-3.5 text-[var(--ink)]" />
      ) : (
        <HardDrive className={`w-3.5 h-3.5 ${cancelled ? 'text-[var(--text-dim)]' : 'text-[var(--gold)]'}`} />
      )}
      <span className="truncate max-w-[14rem]">
        手动入库：{label}
        {active && !cancelPending && !pausing && pct !== null ? ` ${pct}%` : ''}
      </span>
    </GlassCapsule>
  );
};

export const OrganizerLocalCopiesPanel: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, authUser, capabilities, transportCfg, captureSession, bossMode } = useApp();
  const isAdmin = !authUser || authUser.role === 'admin';
  const userScope = getLocalCopiesUserScope(authUser, capabilities, transportCfg.serverBase);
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
  const [pausingMap, setPausingMap] = useState<Record<string, boolean>>({});
  const [retryingMap, setRetryingMap] = useState<Record<string, boolean>>({});
  const [cancellingMap, setCancellingMap] = useState<Record<string, boolean>>({});
  const [discardingMap, setDiscardingMap] = useState<Record<string, boolean>>({});

  const searchSeqRef = useRef(0);
  const submittingRef = useRef<Set<string>>(new Set());
  const pausingRef = useRef<Set<string>>(new Set());
  const retryingRef = useRef<Set<string>>(new Set());
  const cancellingRef = useRef<Set<string>>(new Set());
  const discardingRef = useRef<Set<string>>(new Set());
  const prevScopeRef = useRef(userScope);
  const seenReadyRef = useRef<Set<string>>(new Set());
  const hadActiveRef = useRef(false);
  const bossModeRef = useRef(Boolean(bossMode));
  bossModeRef.current = Boolean(bossMode);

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
    refetchIntervalInBackground: false,
    refetchInterval: (q) =>
      open &&
      pageVisible &&
      Boolean(
        q.state.data?.jobs?.some(
          (j) => isActiveLocalCopyState(j.state) || Boolean(j.pausing) || Boolean(j.cancel_pending),
        ),
      )
        ? 3500
        : false,
  });

  const manageData = manageQuery.data;
  const canManage = isAdmin && Boolean(manageData?.can_manage);

  useEffect(() => {
    if (!canManage || bossMode) {
      setConfirmSourceId(null);
      setSubmitError('');
    }
  }, [canManage, bossMode]);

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
    refetchIntervalInBackground: false,
    refetchInterval: (q) =>
      open &&
      pageVisible &&
      Boolean(
        q.state.data?.jobs?.some(
          (j) => isActiveLocalCopyState(j.state) || Boolean(j.pausing) || Boolean(j.cancel_pending),
        ),
      )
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

  const handleConfirmCopy = async (itemId: number, src: CopySource, targetKey: string, choice?: string) => {
    const key = `${itemId}:${src.source_id}`;
    if (submittingRef.current.has(key)) return;
    const overrideChoice = typeof choice === 'string' && choice.trim() ? choice : undefined;
    if (!overrideChoice && !src.can_save) {
      setSubmitError('默认方式当前不可用，请先开启普通挂载复制后重试');
      return;
    }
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
      await requestLocalCopy(itemId, src, targetKey, overrideChoice);
      setConfirmSourceId(null);
      pushToast('已加入手动入库队列', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
        qc.invalidateQueries({ queryKey: ['local-copies', 'item', itemId, userScope] }),
      ]);
    } catch (e) {
      setSubmitError(formatLocalCopyError(e, '提交手动入库失败，请稍后重试'));
    } finally {
      submittingRef.current.delete(key);
      setSubmittingKey((cur) => (cur === key ? null : cur));
    }
  };

  const handlePauseJob = async (job: LocalCopyJob) => {
    if (!canManage || !job.can_pause || job.pausing || job.cancel_pending || job.state === 'cancelled' || pausingRef.current.has(job.job_id)) return;
    pausingRef.current.add(job.job_id);
    setPausingMap((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      const updated = await pauseLocalCopy(job.job_id);
      pushToast(
        updated?.pausing
          ? '已请求暂停，停止后能否续传取决于片源支持'
          : updated?.state === 'paused'
            ? '任务已暂停（能否续传取决于片源支持）'
            : '已更新任务状态',
        'accent',
      );
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
    } catch (e) {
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
    retryingRef.current.add(job.job_id);
    setRetryingMap((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      await retryLocalCopy(job.job_id);
      const hasResume = typeof job.resume_bytes === 'number' && job.resume_bytes > 0;
      pushToast(job.outcome === 'review' ? '正在核对原取回任务' : job.verify_only ? '正在重新核对本地文件' : hasResume ? '正在核对来源和已复制的部分' : '已重新加入本地保存队列', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
    } catch (e) {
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
      if (!isSameSession() || bossModeRef.current) return false;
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
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
      return true;
    } catch (e) {
      if (!isSameSession() || bossModeRef.current) return false;
      pushToast(formatLocalCopyError(e, '取消保存失败，请刷新任务状态后重试'), 'danger');
      if (e instanceof TransportError && e.status === 409) {
        void qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] });
        if (job.item_id > 0) {
          void qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] });
        }
      }
      return false;
    } finally {
      cancellingRef.current.delete(job.job_id);
      setCancellingMap((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
    }
  };

  const handleDiscardJob = async (job: LocalCopyJob): Promise<boolean> => {
    if (!canManage || (!job.can_discard && !job.can_forget) || job.state === 'ready' || discardingRef.current.has(job.job_id)) {
      return false;
    }
    discardingRef.current.add(job.job_id);
    setDiscardingMap((prev) => ({ ...prev, [job.job_id]: true }));
    try {
      if (job.can_forget) await forgetLocalCopy(job);
      else await discardLocalCopy(job.job_id);
      pushToast(job.can_forget ? '已移除记录，文件和观看进度保留' : '已清除暂存，原文件不受影响', 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['local-copies', 'manage'] }),
        job.item_id > 0
          ? qc.invalidateQueries({ queryKey: ['local-copies', 'item', job.item_id, userScope] })
          : Promise.resolve(),
      ]);
      return true;
    } catch (e) {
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
        onClick={() =>
          setOpen((v) => {
            if (v) {
              setConfirmSourceId(null);
              setSubmitError('');
            }
            return !v;
          })
        }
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
                subtitle="仅将你明确确认的版本另存到 AVera 所在的电脑或 NAS"
                action={
                  <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=copies')}>
                    本地保存管理 <ArrowRight className="w-3 h-3" />
                  </GlassCapsule>
                }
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
                        const canStartCopy = canStartLocalCopy(src) && allowed.length > 0 && !hasActiveJob;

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
                                onConfirm={(targetKey, choice) =>
                                  void handleConfirmCopy(selectedCandidate.item_id, src, targetKey, choice)
                                }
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
                                bossMode={Boolean(bossMode)}
                                pausingAction={Boolean(pausingMap[job.job_id])}
                                retrying={Boolean(retryingMap[job.job_id])}
                                cancelling={Boolean(cancellingMap[job.job_id])}
                                discarding={Boolean(discardingMap[job.job_id])}
                                onPause={(j) => void handlePauseJob(j)}
                                onRetry={(j) => void handleRetryJob(j)}
                                onCancel={(j) => handleCancelJob(j)}
                                onDiscard={(j) => handleDiscardJob(j)}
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
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-dim)]">
              <span>当前没有开启「接收手动保存的副本」的本地库目录，以下仅展示历史手动入库记录。</span>
              <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=copies')}>
                本地保存管理 <ArrowRight className="w-3 h-3" />
              </GlassCapsule>
            </div>
          )}

          {/* B. 最近任务队列 */}
          <div className="space-y-2.5 pt-3 border-t border-[var(--stroke)]">
            <SectionHeader
              title="最近任务"
              badge={recentJobs.length > 0 ? `${recentJobs.length} 项` : '暂无'}
              action={
                <div className="flex flex-wrap items-center gap-1.5">
                  <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=copies')}>
                    批量与全部任务 <ArrowRight className="w-3 h-3" />
                  </GlassCapsule>
                  <GlassCapsule size="sm" disabled={manageQuery.isFetching} onClick={() => void manageQuery.refetch()}>
                    <RefreshCw className={`w-3.5 h-3.5 ${manageQuery.isFetching ? 'animate-spin' : ''}`} /> 刷新
                  </GlassCapsule>
                </div>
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
                    bossMode={Boolean(bossMode)}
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
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
};
