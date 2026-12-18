import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronUp, RefreshCw } from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp, getAccountSessionKey } from '@/state/appStore';

export type PreviewScopeMode = 'off' | 'light' | 'deep';
export type PreviewScopeAction = 'off' | 'light' | 'deep' | 'pause' | 'resume';

export interface PreviewScopeLimit {
  requests: number;
  bytes: number;
  per_file: number;
  per_read: number;
  interval: number;
  timeout: number;
  frames: number;
}

export interface PreviewScopeUsage {
  requests: number;
  bytes: number;
  completed: number;
  reserved?: number;
  active: boolean;
  until: number;
}

export interface PreviewScopeRow {
  library_key: string;
  name: string;
  service: string;
  revision: string;
  mode: PreviewScopeMode;
  paused: boolean;
  available: boolean;
  shared_libraries?: number;
  needs_confirmation?: boolean;
  reason: string;
  message: string;
  limits: {
    light: PreviewScopeLimit;
    deep: PreviewScopeLimit;
  } | null;
  usage: PreviewScopeUsage;
}

export interface PreviewScopeResponse {
  items: PreviewScopeRow[];
}

export interface PreviewScopeProps {
  libraryKey?: string;
}

type BusyMode = 'load' | 'submit' | null;

interface PendingConfirm {
  libraryKey: string;
  revision: string;
  action: 'light' | 'deep' | 'resume';
  targetMode: 'light' | 'deep';
}

const PREVIEW_LIMITS_ENDPOINT = '/api/v1/preview-limits';
const VALID_MODES = new Set<PreviewScopeMode>(['off', 'light', 'deep']);

const MODE_LABEL: Record<PreviewScopeMode, string> = {
  off: '保守',
  light: '轻量',
  deep: '深度',
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function isNonNegativeNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

function isValidLimit(value: unknown): value is PreviewScopeLimit {
  if (!isRecord(value)) return false;
  return (
    isNonNegativeNumber(value.requests) &&
    isNonNegativeNumber(value.bytes) &&
    isNonNegativeNumber(value.per_file) &&
    isNonNegativeNumber(value.per_read) &&
    isNonNegativeNumber(value.interval) &&
    isNonNegativeNumber(value.timeout) &&
    isNonNegativeNumber(value.frames)
  );
}

function isValidUsage(value: unknown): value is PreviewScopeUsage {
  if (!isRecord(value)) return false;
  return (
    isNonNegativeNumber(value.requests) &&
    isNonNegativeNumber(value.bytes) &&
    isNonNegativeNumber(value.completed) &&
    typeof value.active === 'boolean' &&
    isNonNegativeNumber(value.until)
  );
}

function isValidRow(value: unknown): value is PreviewScopeRow {
  if (!isRecord(value)) return false;
  if (typeof value.library_key !== 'string' || value.library_key.trim().length === 0) {
    return false;
  }
  if (
    typeof value.name !== 'string' ||
    typeof value.service !== 'string' ||
    typeof value.revision !== 'string' ||
    typeof value.mode !== 'string' ||
    !VALID_MODES.has(value.mode as PreviewScopeMode) ||
    typeof value.paused !== 'boolean' ||
    typeof value.available !== 'boolean' ||
    typeof value.reason !== 'string' ||
    typeof value.message !== 'string'
  ) {
    return false;
  }
  if (value.limits !== null) {
    if (
      !isRecord(value.limits) ||
      !isValidLimit(value.limits.light) ||
      !isValidLimit(value.limits.deep)
    ) {
      return false;
    }
  }
  return isValidUsage(value.usage);
}

function isValidResponse(value: unknown): value is PreviewScopeResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) return false;
  return value.items.every((item) => isValidRow(item));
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
  return status === 401 || status === 403 || status === 404 || status === 405 || status === 501;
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
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 字节';
  if (bytes < 1024) return `${Math.round(bytes).toLocaleString()} 字节`;
  const kib = bytes / 1024;
  if (kib < 1024) return `${formatTrimmedNumber(kib, 1)} 千字节`;
  const mib = kib / 1024;
  if (mib < 1024) return `${formatTrimmedNumber(mib, 1)} 兆字节`;
  const gib = mib / 1024;
  if (gib < 1024) return `${formatTrimmedNumber(gib, 2)} 吉字节`;
  return `${formatTrimmedNumber(gib / 1024, 2)} 太字节`;
}

function formatSeconds(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0 秒';
  if (seconds < 60) {
    const digits = seconds < 10 && !Number.isInteger(seconds) ? 1 : 0;
    return `${formatTrimmedNumber(seconds, digits)} 秒`;
  }
  if (seconds < 3600) {
    const mins = Math.floor(seconds / 60);
    const rem = Math.round(seconds % 60);
    return rem > 0 ? `${mins} 分 ${rem} 秒` : `${mins} 分钟`;
  }
  const hours = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  return mins > 0 ? `${hours} 小时 ${mins} 分钟` : `${hours} 小时`;
}

function formatUntilHint(untilSeconds: number): string {
  if (!Number.isFinite(untilSeconds) || untilSeconds <= 0) return '';
  const targetMs = untilSeconds * 1000;
  const date = new Date(targetMs);
  if (Number.isNaN(date.getTime())) return '';
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  const hhmm = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();
  const label = sameDay
    ? `今日 ${hhmm}`
    : date.getFullYear() === now.getFullYear()
      ? `${date.getMonth() + 1} 月 ${date.getDate()} 日 ${hhmm}`
      : `${date.getFullYear()} 年 ${date.getMonth() + 1} 月 ${date.getDate()} 日 ${hhmm}`;
  if (targetMs <= now.getTime()) {
    return `已到预计恢复时间（${label}），可刷新确认最新状态`;
  }
  return `预计 ${label} 后可恢复`;
}

function containsUnsafePathOrLink(text: string): boolean {
  return /https?:\/\/|file:\/\/|\\\\|[a-zA-Z]:\\|(?:^|\s)\/[a-zA-Z0-9._-]+(?:\/|$)/.test(text);
}

function sanitizeLabel(raw: string, fallback: string): string {
  const trimmed = raw.trim();
  if (!trimmed || containsUnsafePathOrLink(trimmed)) return fallback;
  return trimmed;
}

function sanitizeNoticeText(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed || containsUnsafePathOrLink(trimmed)) return '';
  if (/^[a-zA-Z0-9_.:/-]+$/.test(trimmed)) return '';
  return trimmed;
}

function resolveStatusNote(row: PreviewScopeRow): string {
  const serverMessage = sanitizeNoticeText(row.message);
  if (serverMessage) return serverMessage;
  const readableReason = sanitizeNoticeText(row.reason);
  if (readableReason) return readableReason;
  if (!row.available) {
    return '当前来源未配对或暂不支持受控分段读取，无法开启或调高档位，仍可随时停止。';
  }
  if (!row.limits) {
    return '尚未获取到该来源的完整限额配置，当前保持保守模式。';
  }
  return '';
}

function getRowRuntimeBadge(row: PreviewScopeRow): { label: string; toneClass: string } | null {
  if (row.paused) {
    return { label: '已暂停', toneClass: 'bg-[var(--card-hi)] text-[var(--gold)]' };
  }
  if (row.usage.active) {
    return { label: '读取中', toneClass: 'bg-[var(--card-hi)] text-[var(--accent)]' };
  }
  if (!row.available || !row.limits) {
    return {
      label: row.mode === 'off' ? '仅用已有图片' : '来源不可用',
      toneClass: 'bg-[var(--card-hi)] text-[var(--gold)]',
    };
  }
  if (row.mode !== 'off') {
    return { label: '已开启', toneClass: 'bg-[var(--card-hi)] text-[var(--text-primary)]' };
  }
  return null;
}

function getConfirmHeadline(pending: PendingConfirm, currentMode: PreviewScopeMode): string {
  if (pending.action === 'resume') {
    return `确认恢复「${MODE_LABEL[pending.targetMode]}」预览`;
  }
  if (pending.action === 'deep') {
    return currentMode === 'light'
      ? '确认升级为「深度」预览'
      : '确认开启「深度」预览';
  }
  return currentMode === 'deep'
    ? '确认切换为「轻量」预览'
    : '确认开启「轻量」预览';
}

function getSuccessToast(action: PreviewScopeAction): string {
  switch (action) {
    case 'off':
      return '已停止读取网盘视频';
    case 'pause':
      return '已暂停该片库的网盘预览';
    case 'resume':
      return '已恢复该片库的网盘预览';
    case 'light':
      return '已切换为轻量网盘预览';
    case 'deep':
      return '已切换为深度网盘预览';
  }
}

export const PreviewScope: React.FC<PreviewScopeProps> = ({ libraryKey }) => {
  const app = useApp();
  const { capabilities, pushToast } = app;
  const isAdmin = Boolean(app.connected && app.authUser && capabilities?.role === 'admin' && !app.bossMode);
  const isDemo = Boolean(transport.isDemoMode?.());
  const accountSignature = app.authUser ? getAccountSessionKey(app.authUser, app.transportCfg) : '';
  const targetKey = typeof libraryKey === 'string' ? libraryKey.trim() : '';
  const singleLibraryMode = targetKey.length > 0;

  const [items, setItems] = useState<PreviewScopeRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [selectedKey, setSelectedKey] = useState('');
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirm | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState<BusyMode>(null);
  const [busyAction, setBusyAction] = useState<PreviewScopeAction | null>(null);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [needsRefresh, setNeedsRefresh] = useState(false);

  const mountedRef = useRef(false);
  const requestSeqRef = useRef(0);
  const busyRef = useRef<BusyMode>(null);
  const accountSignatureRef = useRef(accountSignature);
  const lastTargetKeyRef = useRef(targetKey);
  const reviewRef = useRef<HTMLDivElement>(null);

  accountSignatureRef.current = accountSignature;

  useEffect(() => {
    if (pendingConfirm || actionError || needsRefresh) {
      reviewRef.current?.scrollIntoView({ block: 'nearest' });
    }
  }, [pendingConfirm, actionError, needsRefresh]);

  const setBusyState = useCallback((next: BusyMode, action: PreviewScopeAction | null = null) => {
    busyRef.current = next;
    setBusy(next);
    setBusyAction(next === 'submit' ? action : null);
  }, []);

  const clearPendingState = useCallback(() => {
    setPendingConfirm(null);
    setConfirmed(false);
    setActionError('');
  }, []);

  const clearAllState = useCallback(() => {
    setItems([]);
    setLoaded(false);
    setHidden(false);
    setExpanded(false);
    setSelectedKey('');
    setPendingConfirm(null);
    setConfirmed(false);
    setLoadError('');
    setActionError('');
    setNeedsRefresh(false);
    setBusyState(null);
  }, [setBusyState]);

  const hideUnavailable = useCallback(() => {
    setItems([]);
    setLoaded(false);
    setExpanded(false);
    setSelectedKey('');
    setPendingConfirm(null);
    setConfirmed(false);
    setLoadError('');
    setActionError('');
    setNeedsRefresh(false);
    setHidden(true);
    setBusyState(null);
  }, [setBusyState]);

  const applyItemsSnapshot = useCallback(
    (nextItems: PreviewScopeRow[]) => {
      setHidden(false);
      setItems(nextItems);
      setLoaded(true);
      setLoadError('');
      setActionError('');
      setNeedsRefresh(false);
      setPendingConfirm(null);
      setConfirmed(false);
      setSelectedKey((prev) => {
        if (nextItems.length === 0) return '';
        if (prev && nextItems.some((row) => row.library_key === prev)) return prev;
        return nextItems.length === 1 ? nextItems[0].library_key : '';
      });
    },
    [],
  );

  const fetchLimits = useCallback(async () => {
    if (!isAdmin || isDemo || !mountedRef.current) return;
    if (busyRef.current === 'load' || busyRef.current === 'submit') return;
    const seq = ++requestSeqRef.current;
    const reqAccount = accountSignatureRef.current;
    setBusyState('load');
    setLoadError('');
    try {
      const data = await transport.request<PreviewScopeResponse>(PREVIEW_LIMITS_ENDPOINT, {
        method: 'GET',
      });
      if (
        !mountedRef.current ||
        seq !== requestSeqRef.current ||
        reqAccount !== accountSignatureRef.current
      ) {
        return;
      }
      if (!isValidResponse(data)) {
        throw new Error('invalid_preview_limits');
      }
      applyItemsSnapshot(data.items);
    } catch (err) {
      if (
        !mountedRef.current ||
        seq !== requestSeqRef.current ||
        reqAccount !== accountSignatureRef.current
      ) {
        return;
      }
      const status = getErrorStatus(err);
      if (isHiddenStatus(status)) {
        hideUnavailable();
        return;
      }
      setLoadError(
        isTimeoutOrNetworkError(err)
          ? '连接中断，暂时查不到网盘预览状态，请重试查询。'
          : '暂时查不到网盘预览状态，请重试查询。',
      );
    } finally {
      if (
        mountedRef.current &&
        seq === requestSeqRef.current &&
        reqAccount === accountSignatureRef.current
      ) {
        setBusyState(null);
      }
    }
  }, [applyItemsSnapshot, hideUnavailable, isAdmin, isDemo, setBusyState]);

  useEffect(() => {
    mountedRef.current = true;
    requestSeqRef.current += 1;
    clearAllState();
    if (isAdmin && !isDemo) {
      void fetchLimits();
    }
    return () => {
      mountedRef.current = false;
      requestSeqRef.current += 1;
      busyRef.current = null;
    };
  }, [accountSignature, clearAllState, fetchLimits, isAdmin, isDemo]);

  useEffect(() => {
    if (lastTargetKeyRef.current === targetKey) return;
    lastTargetKeyRef.current = targetKey;
    clearPendingState();
    if (isAdmin && !isDemo && !hidden && busyRef.current === null) {
      void fetchLimits();
    }
  }, [clearPendingState, fetchLimits, hidden, isAdmin, isDemo, targetKey]);

  const submitAction = useCallback(
    async (row: PreviewScopeRow, action: PreviewScopeAction) => {
      if (!isAdmin || isDemo || !mountedRef.current) return;
      if (busyRef.current !== null || needsRefresh) return;
      const isStopAction = action === 'off' || action === 'pause';
      if (!isStopAction && (!row.available || !row.limits)) return;

      const seq = ++requestSeqRef.current;
      const reqAccount = accountSignatureRef.current;
      setBusyState('submit', action);
      setActionError('');
      try {
        const data = await transport.request<PreviewScopeResponse>(PREVIEW_LIMITS_ENDPOINT, {
          method: 'POST',
          body: JSON.stringify({
            library_key: row.library_key,
            revision: row.revision,
            action,
          }),
        });
        if (
          !mountedRef.current ||
          seq !== requestSeqRef.current ||
          reqAccount !== accountSignatureRef.current
        ) {
          return;
        }
        if (!isValidResponse(data)) {
          throw new Error('invalid_preview_limits_update');
        }
        window.dispatchEvent(new Event('avera-preview-invalidated'));
        try {
          const channel = new BroadcastChannel('avera-preview-invalidated');
          channel.postMessage('changed');
          channel.close();
        } catch { /* Other views can still check the local cache directly. */ }
        applyItemsSnapshot(data.items);
        pushToast(getSuccessToast(action), 'accent');
      } catch (err) {
        if (
          !mountedRef.current ||
          seq !== requestSeqRef.current ||
          reqAccount !== accountSignatureRef.current
        ) {
          return;
        }
        const status = getErrorStatus(err);
        if (isHiddenStatus(status)) {
          hideUnavailable();
          return;
        }
        setPendingConfirm(null);
        setConfirmed(false);
        if (status === 409) {
          setNeedsRefresh(true);
          setActionError('该片库状态已发生变化，本次调整未生效。请先刷新最新状态后再试。');
          return;
        }
        if (status === 429) {
          setNeedsRefresh(true);
          setActionError('操作过于频繁或来源正处于等待期，请先刷新最新状态后再试。');
          return;
        }
        if (isTimeoutOrNetworkError(err)) {
          setNeedsRefresh(true);
          setActionError('提交超时或连接中断，暂无法确认是否已生效。请先刷新最新状态，避免重复提交。');
          return;
        }
        if (status === 400 || status === 422) {
          setNeedsRefresh(true);
          setActionError('当前片库状态不支持执行此操作，请先刷新最新状态查看最新说明。');
          return;
        }
        setNeedsRefresh(true);
        setActionError('未能完成本次调整，请先刷新最新状态后再试。');
      } finally {
        if (
          mountedRef.current &&
          seq === requestSeqRef.current &&
          reqAccount === accountSignatureRef.current
        ) {
          setBusyState(null);
        }
      }
    },
    [applyItemsSnapshot, hideUnavailable, isAdmin, isDemo, needsRefresh, pushToast, setBusyState],
  );

  const handleToggleExpand = () => {
    if (busy === 'submit') return;
    if (expanded) {
      setExpanded(false);
      clearPendingState();
      return;
    }
    setExpanded(true);
    clearPendingState();
    if (busyRef.current === null) {
      void fetchLimits();
    }
  };

  const handleSelectLibrary = (key: string) => {
    if (busy === 'submit') return;
    setSelectedKey((prev) => (prev === key && items.length > 1 ? '' : key));
    clearPendingState();
    if (needsRefresh && busyRef.current === null) {
      void fetchLimits();
    }
  };

  const handleRequestAction = (row: PreviewScopeRow, action: PreviewScopeAction) => {
    if (busy !== null || needsRefresh) return;
    if (action === 'off' || action === 'pause') {
      clearPendingState();
      void submitAction(row, action);
      return;
    }
    if (!row.available || !row.limits) return;

    const isDowngradeWhileActive = !row.needs_confirmation && row.mode === 'deep' && !row.paused && action === 'light';
    if (isDowngradeWhileActive) {
      clearPendingState();
      void submitAction(row, action);
      return;
    }

    const targetMode: 'light' | 'deep' =
      action === 'resume' ? (row.mode === 'deep' ? 'deep' : 'light') : action;
    setActionError('');
    setConfirmed(false);
    setPendingConfirm({
      libraryKey: row.library_key,
      revision: row.revision,
      action,
      targetMode,
    });
  };

  const handleConfirmSubmit = (row: PreviewScopeRow) => {
    if (
      !pendingConfirm ||
      !confirmed ||
      busy !== null ||
      needsRefresh ||
      pendingConfirm.libraryKey !== row.library_key ||
      pendingConfirm.revision !== row.revision
    ) {
      return;
    }
    void submitAction(row, pendingConfirm.action);
  };

  if (!isAdmin || isDemo || hidden) return null;

  if (!loaded) {
    if (!loadError) return null;
    return (
      <section className="border-t border-[var(--stroke)] pt-3 min-w-0" aria-label="网盘预览">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 text-[var(--danger)] min-w-0 flex-1">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            <span className="min-w-0 break-words">{loadError}</span>
          </div>
          <GlassCapsule
            size="sm"
            disabled={busy !== null}
            className="shrink-0"
            onClick={() => void fetchLimits()}
          >
            <RefreshCw className={`w-3 h-3 ${busy === 'load' ? 'animate-spin' : ''}`} />
            重试查询
          </GlassCapsule>
        </div>
      </section>
    );
  }

  const renderTierCard = (
    tier: 'light' | 'deep',
    limit: PreviewScopeLimit,
    isCurrent: boolean,
    sharedAccountCap: boolean,
  ) => {
    const title = tier === 'light' ? '轻量档位' : '深度档位';
    const summary =
      tier === 'light'
        ? '浏览时只补一张缺少的预览图。'
        : '浏览时多取几个时点，已有的图直接沿用。';

    return (
      <div
        className={`rounded-xl p-3 border space-y-2 text-xs min-w-0 ${
          isCurrent
            ? 'bg-[var(--bg-raised)] border-[var(--stroke-hi)]'
            : 'bg-[var(--card)] border-[var(--stroke)]'
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-1.5 min-w-0">
          <span className="font-semibold text-[var(--text-primary)]">{title}</span>
          {isCurrent ? (
            <span className="px-2 py-0.5 rounded-full text-xs font-medium bg-[var(--card-hi)] text-[var(--accent)] shrink-0">
              当前档位
            </span>
          ) : null}
        </div>
        <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">{summary}</p>
        <div className="space-y-1 tabular-nums">
          <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
            <span className="text-[var(--text-dim)]">最多补图</span>
            <span className="text-[var(--text-primary)] font-medium">
              {limit.frames.toLocaleString()} 处
            </span>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
            <span className="text-[var(--text-dim)]">每片最多请求</span>
            <span className="text-[var(--text-primary)]">{limit.per_file} 次</span>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
            <span className="text-[var(--text-dim)]">单次读取上限</span>
            <span className="text-[var(--text-primary)]">{formatBytes(limit.per_read)}</span>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
            <span className="text-[var(--text-dim)]">请求间隔 / 最长用时</span>
            <span className="text-[var(--text-primary)]">
              {formatSeconds(limit.interval)} / {formatSeconds(limit.timeout)}
            </span>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
            <span className="text-[var(--text-dim)]">
              {sharedAccountCap ? '同账号 24 小时共享上限' : '同账号 24 小时上限'}
            </span>
            <span className="text-[var(--text-primary)]">
              {limit.requests.toLocaleString()} 次 · {formatBytes(limit.bytes)}
            </span>
          </div>
        </div>
      </div>
    );
  };

  const renderLibraryDetail = (row: PreviewScopeRow) => {
    const libraryName = sanitizeLabel(row.name, '当前片库');
    const serviceName = sanitizeLabel(row.service, '尚未连接预览工具');
    const sharedLibraryCount = row.shared_libraries ?? 1;
    const runtimeBadge = getRowRuntimeBadge(row);
    const statusNote = resolveStatusNote(row);
    const untilHint = formatUntilHint(row.usage.until);
    if (!row.limits && row.mode === 'off' && !actionError && !needsRefresh) {
      return <div className="rounded-xl bg-[var(--soft)] p-3 text-xs leading-relaxed space-y-1">
        <div className="text-[var(--text-primary)] font-semibold break-words">{libraryName} · 保守</div>
        <p className="text-[var(--text-dim)] break-words">{statusNote}</p>
      </div>;
    }
    const currentLimit =
      row.limits && row.mode !== 'off' ? row.limits[row.mode] : null;
    const sharedAccountCap = Boolean(
      row.limits &&
        row.limits.light.requests === row.limits.deep.requests &&
        row.limits.light.bytes === row.limits.deep.bytes,
    );

    const canEnableOrUpgrade = row.available && row.limits !== null && busy === null && !needsRefresh;
    const canStop = busy === null && !needsRefresh;
    const showPauseButton = !row.paused && row.mode !== 'off';
    const showOffButton = row.mode !== 'off';
    const showResumeButton = row.paused && row.mode !== 'off' && !row.needs_confirmation;

    const activePending =
      pendingConfirm &&
      pendingConfirm.libraryKey === row.library_key &&
      pendingConfirm.revision === row.revision &&
      row.available &&
      row.limits !== null
        ? pendingConfirm
        : null;
    const pendingLimit =
      activePending && row.limits ? row.limits[activePending.targetMode] : null;

    return (
      <div className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] p-3 space-y-3 text-xs min-w-0">
        <div className="flex flex-wrap items-start justify-between gap-2 min-w-0">
          <div className="space-y-1 min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5 min-w-0">
              <span className="text-sm font-semibold text-[var(--text-primary)] break-words">
                {libraryName}
              </span>
              <span className="px-2 py-0.5 rounded-full text-xs font-medium bg-[var(--card-hi)] text-[var(--text-primary)] shrink-0">
                {MODE_LABEL[row.mode]}
                {row.mode === 'off' ? '（默认）' : ''}
              </span>
              {runtimeBadge ? (
                <span
                  className={`px-2 py-0.5 rounded-full text-xs font-medium shrink-0 ${runtimeBadge.toneClass}`}
                >
                  {runtimeBadge.label}
                </span>
              ) : null}
            </div>
            <div className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
              网盘 · {serviceName}
              {sharedLibraryCount > 1
                ? `（共 ${sharedLibraryCount.toLocaleString()} 个片库共用额度）`
                : ''}
            </div>
          </div>
        </div>

        {statusNote ? (
          <p
            className={`text-xs leading-relaxed break-words ${
              row.paused || !row.available || !row.limits
                ? 'text-[var(--gold)]'
                : 'text-[var(--text-dim)]'
            }`}
          >
            {statusNote}
          </p>
        ) : null}

        {untilHint ? (
          <div className="px-2.5 py-2 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke)] text-xs text-[var(--gold)] leading-relaxed break-words tabular-nums">
            等待恢复：{untilHint}
          </div>
        ) : null}

        <div className="border-t border-[var(--stroke)] pt-2.5 space-y-1.5 tabular-nums">
          <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
            <span className="font-medium text-[var(--text-primary)]">
              近 24 小时用量
            </span>
            <span className="text-[var(--text-dim)]">
              {row.usage.active ? '当前有读取任务' : '当前空闲'}
            </span>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
            <span className="text-[var(--text-dim)]">请求次数</span>
            <span className="text-[var(--text-primary)]">
              {row.usage.requests.toLocaleString()} 次
              {currentLimit ? ` / 上限 ${currentLimit.requests.toLocaleString()} 次` : ''}
            </span>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
            <span className="text-[var(--text-dim)]">已读取</span>
            <span className="text-[var(--text-primary)]">
              {formatBytes(row.usage.bytes)}
              {currentLimit ? ` / 上限 ${formatBytes(currentLimit.bytes)}` : ''}
            </span>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
            <span className="text-[var(--text-dim)]">可用预览</span>
            <span className="text-[var(--text-primary)]">
              {row.usage.completed.toLocaleString()} 项
            </span>
          </div>
        </div>

        {row.limits ? (
          <details className="border-t border-[var(--stroke)] pt-2 space-y-2">
            <summary className="cursor-pointer text-[var(--ink)] py-1">查看每片及账号上限</summary>
            <div className="grid gap-2.5 sm:grid-cols-2">
              {renderTierCard('light', row.limits.light, row.mode === 'light', sharedAccountCap)}
              {renderTierCard('deep', row.limits.deep, row.mode === 'deep', sharedAccountCap)}
            </div>
            {sharedAccountCap && <p>同账号 24 小时内最多 {row.limits.light.requests} 次，共 {formatBytes(row.limits.light.bytes)}。</p>}
            {(row.usage.reserved ?? 0) > row.usage.bytes && <p>已预留 {formatBytes(row.usage.reserved ?? 0)}。中断也会占用额度。</p>}
          </details>
        ) : null}

        <div className="border-t border-[var(--stroke)] pt-2.5 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            {showResumeButton ? (
              <GlassCapsule
                size="sm"
                active={activePending?.action === 'resume'}
                disabled={!canEnableOrUpgrade}
                onClick={() => handleRequestAction(row, 'resume')}
              >
                恢复{MODE_LABEL[row.mode]}
              </GlassCapsule>
            ) : null}

            {row.mode === 'off' || row.needs_confirmation ? (
              <>
                <GlassCapsule
                  size="sm"
                  active={activePending?.action === 'light'}
                  disabled={!canEnableOrUpgrade}
                  onClick={() => handleRequestAction(row, 'light')}
                >
                  开启轻量
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={activePending?.action === 'deep'}
                  disabled={!canEnableOrUpgrade || (row.limits?.deep.frames ?? 0) < 2}
                  onClick={() => handleRequestAction(row, 'deep')}
                >
                  开启深度
                </GlassCapsule>
              </>
            ) : null}

            {row.mode === 'light' && !row.needs_confirmation ? (
              <GlassCapsule
                size="sm"
                active={activePending?.action === 'deep'}
                disabled={!canEnableOrUpgrade || (row.limits?.deep.frames ?? 0) < 2}
                onClick={() => handleRequestAction(row, 'deep')}
              >
                切换到深度
              </GlassCapsule>
            ) : null}

            {row.mode === 'deep' && !row.needs_confirmation ? (
              <GlassCapsule
                size="sm"
                active={activePending?.action === 'light'}
                disabled={!canEnableOrUpgrade}
                onClick={() => handleRequestAction(row, 'light')}
              >
                {busy === 'submit' && busyAction === 'light' && !activePending
                  ? '处理中…'
                  : '切为轻量'}
              </GlassCapsule>
            ) : null}

            {showPauseButton ? (
              <GlassCapsule
                size="sm"
                disabled={!canStop}
                onClick={() => handleRequestAction(row, 'pause')}
              >
                {busy === 'submit' && busyAction === 'pause' ? '处理中…' : '暂停'}
              </GlassCapsule>
            ) : null}

            {showOffButton ? (
              <GlassCapsule
                size="sm"
                disabled={!canStop}
                onClick={() => handleRequestAction(row, 'off')}
              >
                {busy === 'submit' && busyAction === 'off' ? '处理中…' : '关闭（切回保守）'}
              </GlassCapsule>
            ) : null}
          </div>

          {!row.available || !row.limits ? (
            <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
              之前开启的片库仍可暂停或关闭。
            </p>
          ) : null}
        </div>

        {actionError || needsRefresh ? (
          <div
            ref={reviewRef}
            role="alert"
            className="px-3 py-2.5 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] space-y-2 text-xs"
          >
            <div className="flex items-start gap-1.5 text-[var(--danger)]">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
              <span className="min-w-0 break-words leading-relaxed">
                {actionError || '状态可能已发生变化，请先刷新最新状态后再执行操作。'}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <GlassCapsule
                size="sm"
                disabled={busy !== null}
                onClick={() => void fetchLimits()}
              >
                <RefreshCw className={`w-3 h-3 ${busy === 'load' ? 'animate-spin' : ''}`} />
                刷新最新状态
              </GlassCapsule>
            </div>
          </div>
        ) : null}

        {activePending && pendingLimit ? (
          <div
            ref={reviewRef}
            role="status"
            className="rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-3 space-y-2.5 text-xs min-w-0"
          >
            <div className="font-semibold text-[var(--text-primary)]">
              {getConfirmHeadline(activePending, row.mode)}
            </div>

            <div className="space-y-1 text-xs tabular-nums">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <span className="text-[var(--text-dim)]">片库</span>
                <span className="text-[var(--text-primary)] break-words">{libraryName}</span>
              </div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <span className="text-[var(--text-dim)]">使用网盘</span>
                <span className="text-[var(--text-primary)] break-words">{serviceName}</span>
              </div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <span className="text-[var(--text-dim)]">近 24 小时已用</span>
                <span className="text-[var(--text-primary)]">
                  {row.usage.requests.toLocaleString()} 次 · {formatBytes(row.usage.bytes)}
                </span>
              </div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <span className="text-[var(--text-dim)]">每片预览</span>
                <span className="text-[var(--text-primary)]">
                  最多 {pendingLimit.frames.toLocaleString()} 处
                </span>
              </div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <span className="text-[var(--text-dim)]">每片请求 / 每次最多读取</span>
                <span className="text-[var(--text-primary)]">
                  {pendingLimit.per_file} 次 / {formatBytes(pendingLimit.per_read)}
                </span>
              </div>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <span className="text-[var(--text-dim)]">同账号 24 小时上限</span>
                <span className="text-[var(--text-primary)]">
                  {pendingLimit.requests.toLocaleString()} 次 · {formatBytes(pendingLimit.bytes)}
                </span>
              </div>
            </div>

            <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
              只为之后浏览「{libraryName}」时缺少预览的影片读取小段视频。不会录屏、扫描全库或保存整片。可以随时暂停或关闭。
            </p>

            <label className="flex items-start gap-2 text-xs text-[var(--text-primary)] leading-relaxed cursor-pointer select-none">
              <input
                type="checkbox"
                checked={confirmed}
                disabled={busy !== null}
                onChange={(e) => setConfirmed(e.target.checked)}
                className="mt-0.5 shrink-0 accent-[var(--accent)]"
              />
              <span className="min-w-0 break-words">
                允许在以上限额内读取这个片库的视频片段
              </span>
            </label>

            <div className="flex flex-wrap items-center gap-2">
              <PrimaryCta
                size="sm"
                disabled={!confirmed || busy !== null || needsRefresh}
                onClick={() => handleConfirmSubmit(row)}
              >
                {busy === 'submit' ? '提交中…' : '确认开启'}
              </PrimaryCta>
              <GlassCapsule
                size="sm"
                disabled={busy !== null}
                onClick={() => clearPendingState()}
              >
                取消
              </GlassCapsule>
            </div>
          </div>
        ) : null}
      </div>
    );
  };

  if (singleLibraryMode) {
    const matchedRow = items.find((row) => row.library_key === targetKey) ?? null;

    return (
      <section
        className="border-t border-[var(--stroke)] pt-3 space-y-2.5 min-w-0"
        aria-label="网盘预览"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0 flex-1 text-xs">
            <span className="font-medium text-[var(--text-primary)]">网盘预览</span>
            {matchedRow ? (
              <span className="text-[var(--text-dim)]">
                {MODE_LABEL[matchedRow.mode]}
                {matchedRow.paused ? ' · 已暂停' : ''}
              </span>
            ) : null}
          </div>
          <GlassCapsule
            size="sm"
            disabled={busy !== null}
            className="shrink-0"
            onClick={() => void fetchLimits()}
          >
            <RefreshCw className={`w-3 h-3 ${busy === 'load' ? 'animate-spin' : ''}`} />
            {busy === 'load' ? '刷新中…' : '刷新状态'}
          </GlassCapsule>
        </div>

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
              onClick={() => void fetchLimits()}
            >
              重试查询
            </GlassCapsule>
          </div>
        ) : null}

        {matchedRow ? (
          renderLibraryDetail(matchedRow)
        ) : (
          <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
            当前片库暂无可配置的网盘预览来源，默认保持保守模式，不会在后台读取远端视频。
          </p>
        )}
      </section>
    );
  }

  const enabledCount = items.filter((row) => row.mode !== 'off').length;
  const pausedCount = items.filter((row) => row.paused).length;
  const activeCount = items.filter((row) => row.usage.active).length;

  let summaryText = '暂无可配置的网盘片库';
  if (items.length > 0) {
    if (enabledCount === 0) {
      summaryText = `全部保守 · 共 ${items.length.toLocaleString()} 个片库`;
    } else {
      const parts = [`已开启 ${enabledCount.toLocaleString()} / ${items.length.toLocaleString()} 个片库`];
      if (pausedCount > 0) parts.push(`含 ${pausedCount.toLocaleString()} 个已暂停`);
      if (activeCount > 0) parts.push('读取中');
      summaryText = parts.join(' · ');
    }
  }

  const selectedRow =
    items.find((row) => row.library_key === selectedKey) ??
    (items.length === 1 ? items[0] : null);

  return (
    <section
      className="border-t border-[var(--stroke)] pt-3 space-y-2.5 min-w-0"
      aria-label="网盘预览"
    >
      <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1.5 min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 min-w-0 flex-1 text-xs">
          <span className="font-medium text-[var(--text-primary)] shrink-0">网盘预览</span>
          <span className="text-[var(--text-dim)] tabular-nums break-words">{summaryText}</span>
        </div>
        <GlassCapsule
          size="sm"
          active={expanded}
          aria-expanded={expanded}
          disabled={busy === 'submit'}
          className="shrink-0"
          onClick={handleToggleExpand}
        >
          {expanded ? '收起' : '展开'}
          {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
        </GlassCapsule>
      </div>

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
            onClick={() => void fetchLimits()}
          >
            重试查询
          </GlassCapsule>
        </div>
      ) : null}

      {expanded ? (
        <div className="space-y-2.5 min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-[var(--text-dim)] leading-relaxed min-w-0 flex-1 break-words">
              按片库单独开启。同一网盘账号共用额度。
            </span>
            <GlassCapsule
              size="sm"
              disabled={busy !== null}
              className="shrink-0"
              onClick={() => void fetchLimits()}
            >
              <RefreshCw className={`w-3 h-3 ${busy === 'load' ? 'animate-spin' : ''}`} />
              {busy === 'load' ? '刷新中…' : '刷新状态'}
            </GlassCapsule>
          </div>

          {items.length === 0 ? (
            <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
              还没有网盘片库。后台不会读取网盘视频。
            </p>
          ) : (
            <div className="space-y-2.5 min-w-0">
              {items.length > 1 ? (
                <div className="space-y-1.5 min-w-0" role="group" aria-label="选择需要配置的片库">
                  {items.map((row) => {
                    const isSelected = selectedRow?.library_key === row.library_key;
                    const rowName = sanitizeLabel(row.name, '未命名片库');
                    const rowService = sanitizeLabel(row.service, '尚未连接预览工具');
                    const badge = getRowRuntimeBadge(row);
                    return (
                      <button
                        key={row.library_key}
                        type="button"
                        aria-pressed={isSelected}
                        disabled={busy === 'submit'}
                        onClick={() => handleSelectLibrary(row.library_key)}
                        className={`w-full text-left px-3 py-2 rounded-xl border transition-colors min-w-0 disabled:opacity-60 ${
                          isSelected
                            ? 'bg-[var(--bg-raised)] border-[var(--stroke-hi)]'
                            : 'bg-[var(--card)] border-[var(--stroke)] hover:border-[var(--stroke-hi)]'
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 text-xs min-w-0">
                          <div className="min-w-0 flex-1">
                            <div className="font-medium text-[var(--text-primary)] break-words">
                              {rowName}
                            </div>
                            <div className="text-[var(--text-dim)] break-words">
                              {rowService}
                            </div>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                            <span className="px-2 py-0.5 rounded-full text-xs font-medium bg-[var(--card-hi)] text-[var(--text-primary)]">
                              {MODE_LABEL[row.mode]}
                            </span>
                            {badge ? (
                              <span
                                className={`px-2 py-0.5 rounded-full text-xs font-medium ${badge.toneClass}`}
                              >
                                {badge.label}
                              </span>
                            ) : null}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              ) : null}

              {selectedRow ? (
                renderLibraryDetail(selectedRow)
              ) : (
                <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                  选择片库查看用量和可用方式。
                </p>
              )}
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
};
