import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronUp, RefreshCw } from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp, getAccountSessionKey } from '@/state/appStore';

export type PortraitStorageStatus = 'ready' | 'full' | 'disk_low' | 'blocked';

export interface PortraitStorageSnapshot {
  revision: string;
  images: number;
  used_bytes: number;
  limit_bytes: number;
  protected_bytes: number;
  protected_count: number;
  available_bytes: number;
  disk_free_bytes: number;
  reserve_bytes: number;
  temporary_bytes: number;
  analysis_bytes: number;
  status: PortraitStorageStatus;
  message: string;
  removed: number;
  missing: number;
  outdated?: number;
  damaged?: number;
  deleted?: number;
}

export interface PortraitStoragePreview extends PortraitStorageSnapshot {
  limit_mib: number;
  affected_count: number;
  affected_bytes: number;
  permitted: boolean;
  impact: string;
}

export interface PortraitStorageProps {
  refreshSignal?: number;
}

type BusyMode = 'load' | 'preview' | 'apply' | null;

const STORAGE_ENDPOINT = '/api/user/warmup/portrait-storage';
const BYTES_PER_MIB = 1024 * 1024;
const MIN_LIMIT_MIB = 1;
const MAX_LIMIT_MIB = 1048576;

const VALID_STATUSES = new Set<PortraitStorageStatus>(['ready', 'full', 'disk_low', 'blocked']);

const STATUS_META: Record<
  PortraitStorageStatus,
  { badge: string; toneClass: string; nextStep: string }
> = {
  ready: {
    badge: '',
    toneClass: '',
    nextStep: '',
  },
  full: {
    badge: '空间已满',
    toneClass: 'bg-[var(--card-hi)] text-[var(--gold)]',
    nextStep: '想保留更多自动肖像，可以调高上限。',
  },
  disk_low: {
    badge: '磁盘余量不足',
    toneClass: 'bg-[var(--card-hi)] text-[var(--gold)]',
    nextStep: '腾出磁盘空间后点“刷新占用”。',
  },
  blocked: {
    badge: '保护项已占满',
    toneClass: 'bg-[var(--card-hi)] text-[var(--danger)]',
    nextStep: '手选和受保护的肖像会一直保留。',
  },
};

function isNonNegativeNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function isValidSnapshot(data: unknown): data is PortraitStorageSnapshot {
  if (!data || typeof data !== 'object') return false;
  const d = data as Record<string, unknown>;
  return (
    typeof d.revision === 'string' &&
    d.revision.trim().length > 0 &&
    isNonNegativeNumber(d.images) &&
    isNonNegativeNumber(d.used_bytes) &&
    isNonNegativeNumber(d.limit_bytes) &&
    isNonNegativeNumber(d.protected_bytes) &&
    isNonNegativeNumber(d.protected_count) &&
    isFiniteNumber(d.available_bytes) &&
    isNonNegativeNumber(d.disk_free_bytes) &&
    isNonNegativeNumber(d.reserve_bytes) &&
    isNonNegativeNumber(d.temporary_bytes) &&
    isNonNegativeNumber(d.analysis_bytes) &&
    typeof d.status === 'string' &&
    VALID_STATUSES.has(d.status as PortraitStorageStatus) &&
    typeof d.message === 'string' &&
    isNonNegativeNumber(d.removed) &&
    isNonNegativeNumber(d.missing)
  );
}

function isValidPreview(data: unknown): data is PortraitStoragePreview {
  if (!isValidSnapshot(data)) return false;
  const d = data as unknown as Record<string, unknown>;
  return (
    typeof d.limit_mib === 'number' &&
    Number.isSafeInteger(d.limit_mib) &&
    d.limit_mib >= MIN_LIMIT_MIB &&
    d.limit_mib <= MAX_LIMIT_MIB &&
    isNonNegativeNumber(d.affected_count) &&
    isNonNegativeNumber(d.affected_bytes) &&
    typeof d.permitted === 'boolean' &&
    typeof d.impact === 'string'
  );
}

function getErrorStatus(error: unknown): number {
  if (error instanceof TransportError) return error.status;
  if (error && typeof error === 'object' && 'status' in error) {
    const status = (error as { status?: unknown }).status;
    if (typeof status === 'number' && Number.isFinite(status)) return status;
  }
  return 0;
}

function isHiddenStatus(status: number): boolean {
  return status === 401 || status === 403 || status === 404;
}

function isTimeoutOrNetworkError(error: unknown): boolean {
  const status = getErrorStatus(error);
  if (status === 408 || status === 502 || status === 503 || status === 504) return true;
  const message = error instanceof Error ? error.message : '';
  return /timeout|timed out|abort|network|fetch|超时|网络|连接/i.test(message);
}

function formatTrimmedNumber(value: number, digits: number): string {
  return Number(value.toFixed(digits)).toLocaleString();
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 MiB';
  if (bytes < 1024) return '不足 1 KiB';
  if (bytes < BYTES_PER_MIB) return `${Math.round(bytes / 1024).toLocaleString()} KiB`;
  const mib = bytes / BYTES_PER_MIB;
  if (mib < 1024) return `${formatTrimmedNumber(mib, 1)} MiB`;
  const gib = mib / 1024;
  if (gib < 1024) return `${formatTrimmedNumber(gib, 2)} GiB`;
  return `${formatTrimmedNumber(gib / 1024, 2)} TiB`;
}

function bytesToDefaultMib(bytes: number): number {
  const rounded = Math.round(bytes / BYTES_PER_MIB);
  if (!Number.isFinite(rounded) || rounded < MIN_LIMIT_MIB) return MIN_LIMIT_MIB;
  if (rounded > MAX_LIMIT_MIB) return MAX_LIMIT_MIB;
  return rounded;
}

function parseLimitMib(raw: string): number | null {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const value = Number(trimmed);
  if (!Number.isSafeInteger(value) || value < MIN_LIMIT_MIB || value > MAX_LIMIT_MIB) {
    return null;
  }
  return value;
}

export const PortraitStorage: React.FC<PortraitStorageProps> = ({ refreshSignal }) => {
  const app = useApp();
  const { capabilities, pushToast } = app;
  const isAdmin = capabilities?.role === 'admin';
  const isDemo = Boolean(transport.isDemoMode?.());
  const accountSignature = app.authUser ? getAccountSessionKey(app.authUser, app.transportCfg) : '';

  const [storage, setStorage] = useState<PortraitStorageSnapshot | null>(null);
  const [preview, setPreview] = useState<PortraitStoragePreview | null>(null);
  const [limitInput, setLimitInput] = useState('');
  const [expanded, setExpanded] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [busy, setBusy] = useState<BusyMode>(null);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [needsRefresh, setNeedsRefresh] = useState(false);

  const review = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (expanded && (preview || actionError)) {
      review.current?.scrollIntoView({ block: 'nearest' });
    }
  }, [preview, actionError, expanded]);
  const mountedRef = useRef(false);
  const requestSeqRef = useRef(0);
  const busyRef = useRef<BusyMode>(null);
  const lastRefreshSignalRef = useRef(refreshSignal ?? 0);

  const setBusyState = useCallback((next: BusyMode) => {
    busyRef.current = next;
    setBusy(next);
  }, []);

  const clearAllState = useCallback(() => {
    setStorage(null);
    setPreview(null);
    setLimitInput('');
    setExpanded(false);
    setConfirmed(false);
    setHidden(false);
    setLoadError('');
    setActionError('');
    setNeedsRefresh(false);
    setBusyState(null);
  }, [setBusyState]);

  const hideUnavailable = useCallback(() => {
    setStorage(null);
    setPreview(null);
    setLimitInput('');
    setExpanded(false);
    setConfirmed(false);
    setLoadError('');
    setActionError('');
    setNeedsRefresh(false);
    setHidden(true);
    setBusyState(null);
  }, [setBusyState]);

  const fetchStorage = useCallback(async () => {
    if (!isAdmin || isDemo || !mountedRef.current) return;
    if (busyRef.current === 'load' || busyRef.current === 'apply') return;
    const seq = ++requestSeqRef.current;
    setBusyState('load');
    setLoadError('');
    try {
      const next = await transport.request<PortraitStorageSnapshot>(STORAGE_ENDPOINT, {
        method: 'GET',
      });
      if (!mountedRef.current || seq !== requestSeqRef.current) return;
      if (!isValidSnapshot(next)) {
        throw new Error('invalid_snapshot');
      }
      setHidden(false);
      setStorage(next);
      setLimitInput(String(bytesToDefaultMib(next.limit_bytes)));
      setPreview(null);
      setConfirmed(false);
      setNeedsRefresh(false);
      setActionError('');
      setLoadError('');
    } catch (err) {
      if (!mountedRef.current || seq !== requestSeqRef.current) return;
      const status = getErrorStatus(err);
      if (isHiddenStatus(status)) {
        hideUnavailable();
        return;
      }
      setLoadError(
        isTimeoutOrNetworkError(err)
          ? '连接中断，暂时查不到肖像空间占用，请重试查询。'
          : '暂时查不到肖像空间占用，请重试查询。',
      );
    } finally {
      if (mountedRef.current && seq === requestSeqRef.current) {
        setBusyState(null);
      }
    }
  }, [hideUnavailable, isAdmin, isDemo, setBusyState]);

  useEffect(() => {
    mountedRef.current = true;
    requestSeqRef.current += 1;
    clearAllState();
    if (isAdmin && !isDemo) {
      void fetchStorage();
    }
    return () => {
      mountedRef.current = false;
      requestSeqRef.current += 1;
      busyRef.current = null;
    };
  }, [accountSignature, clearAllState, fetchStorage, isAdmin, isDemo]);

  useEffect(() => {
    const nextSignal = refreshSignal ?? 0;
    if (nextSignal === lastRefreshSignalRef.current) return;
    lastRefreshSignalRef.current = nextSignal;
    if (!isAdmin || isDemo || hidden) return;
    void fetchStorage();
  }, [fetchStorage, hidden, isAdmin, isDemo, refreshSignal]);

  const parsedLimitMib = parseLimitMib(limitInput);
  const hasInputValue = limitInput.trim().length > 0;
  const inputInvalid = hasInputValue && parsedLimitMib === null;

  const handleLimitChange = (value: string) => {
    setLimitInput(value);
    setPreview(null);
    setConfirmed(false);
    if (!needsRefresh) setActionError('');
  };

  const handlePreview = async () => {
    if (!isAdmin || isDemo || !storage || parsedLimitMib === null || needsRefresh) return;
    if (busyRef.current !== null) return;
    const seq = ++requestSeqRef.current;
    const targetMib = parsedLimitMib;
    setBusyState('preview');
    setPreview(null);
    setConfirmed(false);
    setActionError('');
    try {
      const next = await transport.request<PortraitStoragePreview>(STORAGE_ENDPOINT, {
        method: 'POST',
        body: JSON.stringify({
          action: 'preview',
          revision: storage.revision,
          limit_mib: targetMib,
        }),
      });
      if (!mountedRef.current || seq !== requestSeqRef.current) return;
      if (!isValidPreview(next) || next.limit_mib !== targetMib) {
        throw new Error('invalid_preview');
      }
      setPreview(next);
      setConfirmed(false);
    } catch (err) {
      if (!mountedRef.current || seq !== requestSeqRef.current) return;
      const status = getErrorStatus(err);
      if (isHiddenStatus(status)) {
        hideUnavailable();
        return;
      }
      if (status === 409) {
        setPreview(null);
        setConfirmed(false);
        setNeedsRefresh(true);
        setActionError('空间状态已更新，请先刷新最新占用，再重新查看调整影响。');
        return;
      }
      if (isTimeoutOrNetworkError(err)) {
        setActionError('查询调整影响超时或连接中断，请先刷新查询后再试。');
        return;
      }
      setActionError('暂时无法评估本次调整影响，请先刷新查询后再试。');
    } finally {
      if (mountedRef.current && seq === requestSeqRef.current) {
        setBusyState(null);
      }
    }
  };

  const handleApply = async () => {
    if (
      !isAdmin ||
      isDemo ||
      !storage ||
      !preview ||
      !preview.permitted ||
      (!confirmed && preview.affected_count > 0) ||
      needsRefresh ||
      parsedLimitMib !== preview.limit_mib
    ) {
      return;
    }
    if (busyRef.current !== null) return;
    const seq = ++requestSeqRef.current;
    const reviewRevision = preview.revision;
    const targetMib = preview.limit_mib;
    setBusyState('apply');
    setActionError('');
    try {
      const next = await transport.request<PortraitStorageSnapshot>(STORAGE_ENDPOINT, {
        method: 'POST',
        body: JSON.stringify({
          action: 'apply',
          revision: reviewRevision,
          limit_mib: targetMib,
        }),
      });
      if (!mountedRef.current || seq !== requestSeqRef.current) return;
      if (!isValidSnapshot(next)) {
        throw new Error('invalid_apply');
      }
      setStorage(next);
      setLimitInput(String(bytesToDefaultMib(next.limit_bytes)));
      setPreview(null);
      setConfirmed(false);
      setNeedsRefresh(false);
      setLoadError('');
      setActionError('');
      pushToast('肖像空间上限已更新', 'accent');
    } catch (err) {
      if (!mountedRef.current || seq !== requestSeqRef.current) return;
      const status = getErrorStatus(err);
      if (isHiddenStatus(status)) {
        hideUnavailable();
        return;
      }
      setPreview(null);
      setConfirmed(false);
      if (status === 409) {
        setNeedsRefresh(true);
        setActionError('空间状态已发生变化，本次保存未生效。请先刷新最新占用，再重新查看影响。');
        return;
      }
      if (isTimeoutOrNetworkError(err)) {
        setNeedsRefresh(true);
        setActionError('保存超时或连接中断，暂无法确认是否已生效。请先刷新查询最新状态，避免重复提交。');
        return;
      }
      setActionError('未能保存空间上限，请先刷新查询最新状态后再试。');
    } finally {
      if (mountedRef.current && seq === requestSeqRef.current) {
        setBusyState(null);
      }
    }
  };

  if (!isAdmin || isDemo || hidden) return null;

  if (!storage) {
    if (!loadError) return null;
    return (
      <div className="border-t border-[var(--stroke)] pt-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 text-[var(--danger)] min-w-0 flex-1">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            <span className="min-w-0 break-words">{loadError}</span>
          </div>
          <GlassCapsule
            size="sm"
            disabled={busy !== null}
            className="shrink-0"
            onClick={() => void fetchStorage()}
          >
            <RefreshCw className={`w-3 h-3 ${busy === 'load' ? 'animate-spin' : ''}`} />
            重试查询
          </GlassCapsule>
        </div>
      </div>
    );
  }

  const overview = preview ?? storage;
  const statusMeta = STATUS_META[overview.status];
  const serverMessage = overview.message.trim();
  const canPreview =
    busy === null &&
    !needsRefresh &&
    parsedLimitMib !== null;
  const canApply =
    busy === null &&
    !needsRefresh &&
    preview !== null &&
    preview.permitted &&
    (confirmed || preview.affected_count === 0) &&
    parsedLimitMib === preview.limit_mib;

  return (
    <div className="border-t border-[var(--stroke)] pt-3 space-y-2.5 min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1.5 min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0 flex-1 text-xs">
          {statusMeta.badge ? (
            <span className={`px-2 py-0.5 rounded-full text-xs font-medium shrink-0 ${statusMeta.toneClass}`}>
              {statusMeta.badge}
            </span>
          ) : null}
          <span className="text-[var(--text-primary)] tabular-nums break-words">
            肖像成品 {formatBytes(overview.used_bytes)} / {formatBytes(overview.limit_bytes)}
          </span>
          <span className="text-[var(--text-dim)] tabular-nums">
            共 {overview.images.toLocaleString()} 份
          </span>
        </div>
        <GlassCapsule
          size="sm"
          active={expanded}
          aria-expanded={expanded}
          className="shrink-0"
          onClick={() => setExpanded((v) => !v)}
        >
          高级选项
          {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
        </GlassCapsule>
      </div>

      {!expanded && overview.status !== 'ready' ? (
        <div
          className={`text-xs leading-relaxed break-words ${
            overview.status === 'blocked' ? 'text-[var(--danger)]' : 'text-[var(--gold)]'
          }`}
        >
          {serverMessage || statusMeta.nextStep}
        </div>
      ) : null}

      {loadError ? (
        <div className="px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke-hi)] flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 text-[var(--danger)] min-w-0 flex-1">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            <span className="min-w-0 break-words">{loadError}</span>
          </div>
          <GlassCapsule
            size="sm"
            disabled={busy !== null}
            className="shrink-0"
            onClick={() => void fetchStorage()}
          >
            重试查询
          </GlassCapsule>
        </div>
      ) : null}

      {expanded ? (
        <GalleryDialog
          title="肖像空间与保留"
          onClose={() => {
            setExpanded(false);
            setPreview(null);
            setConfirmed(false);
            setLimitInput(String(bytesToDefaultMib(storage.limit_bytes)));
          }}
          tools={
            <GlassCapsule
              size="sm"
              disabled={busy !== null}
              onClick={() => void fetchStorage()}
            >
              <RefreshCw className={`w-3 h-3 ${busy === 'load' ? 'animate-spin' : ''}`} />
              {busy === 'load' ? '刷新中…' : '刷新占用'}
            </GlassCapsule>
          }
        >
          <div className="space-y-4 text-[var(--text-primary)]">
            <div className="space-y-2">
              <div className="flex flex-wrap justify-between gap-1 text-sm font-semibold tabular-nums">
                <span>{overview.images.toLocaleString()} 份动态肖像</span>
                <span>{formatBytes(overview.used_bytes)} / {formatBytes(overview.limit_bytes)}</span>
              </div>
              <div className="flex h-2 rounded-full bg-[var(--stroke)] overflow-hidden" aria-hidden="true">
                <div className="bg-[var(--ink)]" style={{ width: `${Math.min(100, overview.protected_bytes / overview.limit_bytes * 100)}%` }} />
                <div className="bg-[var(--accent)]" style={{ width: `${Math.max(0, Math.min(overview.used_bytes, overview.limit_bytes) - overview.protected_bytes) / overview.limit_bytes * 100}%` }} />
              </div>
              {overview.status !== 'ready' && (
                <p className="text-xs text-[var(--gold)] leading-relaxed">{serverMessage || statusMeta.nextStep}</p>
              )}
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="min-w-0 space-y-3">
          <div className="space-y-1.5 text-xs">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 tabular-nums">
              <span className="text-[var(--text-dim)]">剩余可用</span>
              <span className="text-[var(--text-primary)]">{formatBytes(overview.available_bytes)}</span>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 tabular-nums">
              <span className="text-[var(--text-dim)]">受保护（含手选）</span>
              <span className="text-[var(--text-primary)]">
                {overview.protected_count.toLocaleString()} 份 · {formatBytes(overview.protected_bytes)}
              </span>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 tabular-nums">
              <span className="text-[var(--text-dim)]">磁盘剩余 / 安全预留</span>
              <span className="text-[var(--text-primary)]">
                {formatBytes(overview.disk_free_bytes)} / {formatBytes(overview.reserve_bytes)}
              </span>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 tabular-nums">
              <span className="text-[var(--text-dim)]">空间不足时已回收</span>
              <span className="text-[var(--text-primary)]">{overview.removed.toLocaleString()} 份</span>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 tabular-nums">
              <span className="text-[var(--text-dim)]">生成过，暂未找到</span>
              <span className="text-[var(--text-primary)]">{overview.missing.toLocaleString()} 份</span>
            </div>
            {([['已主动移除', overview.deleted], ['旧版本成品', overview.outdated], ['文件不完整', overview.damaged]] as const)
              .map(([label, count]) => count ? (
                <div key={label} className="flex flex-wrap justify-between gap-1 tabular-nums">
                  <span className="text-[var(--text-dim)]">{label}</span>
                  <span className="text-[var(--text-primary)]">{count.toLocaleString()} 份</span>
                </div>
              ) : null)}
          </div>

          <div className="border-t border-[var(--stroke)] pt-2.5 space-y-1.5 text-xs">
            <div className="text-xs font-medium text-[var(--text-dim)]">其他占用（另计）</div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 tabular-nums">
              <span className="text-[var(--text-dim)]">临时文件</span>
              <span className="text-[var(--text-primary)]">{formatBytes(overview.temporary_bytes)}</span>
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 tabular-nums">
              <span className="text-[var(--text-dim)]">共享画面分析</span>
              <span className="text-[var(--text-primary)]">{formatBytes(overview.analysis_bytes)}</span>
            </div>
          </div>

              </div>
              <div className="min-w-0 border-t border-[var(--stroke)] pt-3 space-y-2.5 sm:pt-0 sm:pl-4 sm:border-l sm:border-t-0">
            <div className="space-y-1">
              <label
                htmlFor="portrait-storage-limit-input"
                className="block text-xs font-medium text-[var(--text-primary)]"
              >
                调整成品空间上限
              </label>
              <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                只计算动态肖像成品。原头像和影片不受影响。
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2 min-w-0">
              <div className="flex items-center gap-1.5 min-w-0 flex-1">
                <input
                  id="portrait-storage-limit-input"
                  type="text"
                  inputMode="numeric"
                  value={limitInput}
                  disabled={busy === 'preview' || busy === 'apply'}
                  onChange={(e) => handleLimitChange(e.target.value)}
                  placeholder="例如 200"
                  aria-label="成品空间上限（MiB）"
                  className="w-24 min-w-0 flex-1 px-2.5 py-1.5 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke)] text-xs text-[var(--text-primary)] tabular-nums focus:outline-none focus:border-[var(--stroke-hi)] disabled:opacity-60"
                />
                <span className="text-xs text-[var(--text-dim)] shrink-0">MiB</span>
              </div>
              <GlassCapsule
                size="sm"
                disabled={!canPreview}
                className="shrink-0"
                onClick={() => void handlePreview()}
              >
                {busy === 'preview' ? '评估中…' : '查看影响'}
              </GlassCapsule>
            </div>

            {inputInvalid ? (
              <div className="text-xs text-[var(--danger)]">
                请输入 1 到 1,048,576 之间的整数。
              </div>
            ) : (
              <div className="text-xs text-[var(--text-dim)] tabular-nums">
                可填 1 至 1,048,576 MiB
              </div>
            )}

            {actionError ? (
              <div ref={review} role="alert" className="px-3 py-2 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] space-y-2 text-xs">
                <div className="flex items-start gap-1.5 text-[var(--danger)]">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                  <span className="min-w-0 break-words leading-relaxed">{actionError}</span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <GlassCapsule
                    size="sm"
                    disabled={busy !== null}
                    onClick={() => void fetchStorage()}
                  >
                    <RefreshCw className={`w-3 h-3 ${busy === 'load' ? 'animate-spin' : ''}`} />
                    刷新查询最新状态
                  </GlassCapsule>
                </div>
              </div>
            ) : null}

            {preview ? (
              <div ref={review} role="status" className="rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-3 space-y-2.5 text-xs min-w-0">
                <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 tabular-nums">
                  <span className="font-semibold text-[var(--text-primary)]">调整影响预览</span>
                  <span className="text-xs text-[var(--text-dim)]">
                    目标上限 {preview.limit_mib.toLocaleString()} MiB
                  </span>
                </div>

                {preview.impact.trim() ? (
                  <p className="text-xs text-[var(--text-primary)] leading-relaxed break-words">
                    {preview.impact.trim()}
                  </p>
                ) : null}

                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-xs tabular-nums">
                  <span className="text-[var(--text-dim)]">后续可能回收的普通成品</span>
                  <span className="text-[var(--text-primary)]">
                    {preview.affected_count.toLocaleString()} 份 · {formatBytes(preview.affected_bytes)}
                  </span>
                </div>

                <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                  只有以后保存新肖像、空间不足时才会回收。手选和受保护的肖像会保留。
                </p>

                {preview.permitted ? (
                  <div className="space-y-2.5 pt-0.5">
                    {preview.affected_count > 0 ? <label className="flex items-start gap-2 text-xs text-[var(--text-primary)] leading-relaxed cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={confirmed}
                        disabled={busy !== null}
                        onChange={(e) => setConfirmed(e.target.checked)}
                        className="mt-0.5 shrink-0 accent-[var(--accent)]"
                      />
                      <span>
                        我了解以后可能回收这些自动肖像
                      </span>
                    </label> : null}
                    <div className="flex flex-wrap items-center gap-2">
                      <PrimaryCta
                        size="sm"
                        disabled={!canApply}
                        onClick={() => void handleApply()}
                      >
                        {busy === 'apply' ? '保存中…' : '确认保存'}
                      </PrimaryCta>
                      <GlassCapsule
                        size="sm"
                        disabled={busy !== null}
                        onClick={() => {
                          setPreview(null);
                          setConfirmed(false);
                        }}
                      >
                        取消
                      </GlassCapsule>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2">
                    <div className="text-xs text-[var(--gold)] leading-relaxed">
                      当前数值暂不允许保存，请参考上方说明调整后再试。
                    </div>
                    <GlassCapsule
                      size="sm"
                      disabled={busy !== null}
                      onClick={() => {
                        setPreview(null);
                        setConfirmed(false);
                      }}
                    >
                      关闭预览
                    </GlassCapsule>
                  </div>
                )}
              </div>
            ) : null}
              </div>
            </div>
          </div>
        </GalleryDialog>
      ) : null}
    </div>
  );
};
