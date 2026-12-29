import React, { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, Check, CheckCircle2, Loader2, Pencil, RefreshCw, Sparkles, Trash2, X } from 'lucide-react';
import { transport } from '@/adapters/transport';
import type { SourceSyncHealth } from '@/api/averaV1';
import {
  describeSourceHealth,
  formatHealthClock,
  getFeedIssuePriority,
  normalizeSourceHealth,
  sanitizeHealthText,
} from '@/components/FeedSyncStatus';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';

export interface PoolIntakeFeedSync {
  kind: 'plugin_job' | 'actor_radar' | 'passive';
  job_id?: string;
  plugin_id?: string;
  sub_id?: number;
  actor_name?: string;
  last_sync_at?: string;
  last_ok_at?: string;
  last_summary?: string;
  last_error?: string;
  last_status?: string;
  schedule_mode?: 'immediate' | 'night_only' | 'manual' | '';
  sla_minutes?: number;
  state?: string;
  enabled?: boolean;
  can_sync?: boolean;
  can_configure?: boolean;
  health?: SourceSyncHealth;
}

export interface PoolIntakeFeed {
  key: string;
  label: string;
  total: number;
  review: number;
  channel: string;
  last_seen?: string;
  history_count?: number;
  sync?: PoolIntakeFeedSync;
}

export type PoolIntakeResolutionKind = 'single' | 'multi' | 'none';
export type PoolIntakeKindFilter = 'all' | PoolIntakeResolutionKind;

export interface PoolIntakeItem {
  ref: string;
  revision: string;
  title: string;
  source: string;
  message: string;
  seen_at: string;
  suggested: string;
  can_confirm: boolean;
  candidates?: string[];
  resolution_kind?: PoolIntakeResolutionKind;
  can_dismiss?: boolean;
}

export interface PoolIntakeSummary {
  total: number;
  single_count: number;
  multi_count: number;
  none_count: number;
}

export interface PoolIntakeResponse {
  feeds: PoolIntakeFeed[];
  items: PoolIntakeItem[];
  total: number;
  has_more: boolean;
  summary?: PoolIntakeSummary;
}

export interface WorkSourcesProps {
  open: boolean;
  enabled: boolean;
  authKey: string;
  serverBase: string;
  selectedChannel: string;
  showFeeds?: boolean;
  showClues?: boolean;
  conflictCount?: number;
  issuesCount?: number;
  onSelectFeed: (feedKey: string, label: string) => void;
  onOpenConflicts?: () => void;
  onFeedsLoaded?: (feeds: PoolIntakeFeed[]) => void;
  onConfirmed?: (canonicalKey: string, added: boolean) => void;
  onMutated?: () => void;
  pushToast: (msg: string, tone?: 'accent' | 'info' | 'danger') => void;
}

const INTAKE_LIMIT = 20;
const RAW_URI_RE = /(?:magnet:|ed2k:|https?:\/\/|ftp:\/\/|thunder:\/\/|urn:btih:|xt=urn:btih:)\S*/gi;
const FEED_KEY_RE = /@feed\.[^\s]+/gi;

function sanitizeText(raw: unknown): string {
  return String(raw ?? '')
    .replace(RAW_URI_RE, '')
    .replace(FEED_KEY_RE, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function formatSeenAt(iso?: string | null): string {
  const clean = typeof iso === 'string' ? iso.trim() : '';
  if (!clean) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(clean)) return clean;
  if (!/^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}/.test(clean)) return '';
  const ms = Date.parse(clean);
  if (Number.isNaN(ms)) return '';
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function readErrorStatus(err: unknown): number {
  if (!err || typeof err !== 'object') return 0;
  const rec = err as { status?: unknown; statusCode?: unknown; response?: { status?: unknown } };
  const s = Number(rec.status ?? rec.statusCode ?? rec.response?.status ?? 0);
  return Number.isFinite(s) ? s : 0;
}

function isNotFoundError(err: unknown): boolean {
  const status = readErrorStatus(err);
  if (status === 404 || status === 405 || status === 501) return true;
  if (err instanceof Error && /\b(404|not found)\b/i.test(err.message)) return true;
  return false;
}

function formatConfirmError(err: unknown): { message: string; stale: boolean } {
  const status = readErrorStatus(err);
  const rawMsg = err instanceof Error ? sanitizeText(err.message) : '';
  const stale = status === 409 || status === 412 || /revision|冲突|变化|过期/i.test(rawMsg);
  if (stale) {
    return { message: '该线索已有变化，已刷新最新状态，请核对后再确认。', stale: true };
  }
  if (rawMsg && /[\u4e00-\u9fff]/.test(rawMsg)) {
    return { message: rawMsg, stale: false };
  }
  return { message: '未能确认作品编号，请核对输入格式与账号权限后再试。', stale: false };
}

export const WorkSources: React.FC<WorkSourcesProps> = ({
  open,
  enabled,
  authKey,
  serverBase,
  selectedChannel,
  showFeeds = true,
  showClues = true,
  conflictCount = 0,
  issuesCount = 0,
  onSelectFeed,
  onOpenConflicts,
  onFeedsLoaded,
  onConfirmed,
  onMutated,
  pushToast,
}) => {
  const qc = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [kindFilter, setKindFilter] = useState<PoolIntakeKindFilter>('all');
  const [manualRefs, setManualRefs] = useState<Record<string, boolean>>({});
  const [draftNumbers, setDraftNumbers] = useState<Record<string, string>>({});
  const [itemErrors, setItemErrors] = useState<Record<string, string>>({});
  const [submittingRef, setSubmittingRef] = useState<string | null>(null);
  const [batchBusy, setBatchBusy] = useState<'confirm_single' | 'dismiss_none' | 'dismiss_all' | null>(null);
  const [confirmDismissAll, setConfirmDismissAll] = useState(false);
  const [dismissPreview, setDismissPreview] = useState<Array<{ id: string; revision: string }>>([]);

  const authKeyRef = useRef(authKey);
  authKeyRef.current = authKey;
  const prevAuthKeyRef = useRef(authKey);
  const confirmReqIdRef = useRef(0);
  const confirmBusyRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const onFeedsLoadedRef = useRef(onFeedsLoaded);
  onFeedsLoadedRef.current = onFeedsLoaded;

  const canFetch = open && enabled;

  const {
    data,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['v1-pool-intake', authKey, serverBase, offset, kindFilter],
    queryFn: ({ signal }) => {
      const sp = new URLSearchParams({
        offset: String(offset),
        limit: String(INTAKE_LIMIT),
      });
      if (kindFilter !== 'all') sp.set('kind', kindFilter);
      return transport.request<PoolIntakeResponse>(`/api/v1/pool/intake?${sp.toString()}`, { signal });
    },
    enabled: canFetch,
    retry: false,
    staleTime: 15_000,
    gcTime: 0,
  });

  // 账号切换或隐私遮罩开启时彻底清空草稿、中断提交并移除旧账号缓存。
  useEffect(() => {
    const prevKey = prevAuthKeyRef.current;
    prevAuthKeyRef.current = authKey;
    confirmReqIdRef.current += 1;
    confirmBusyRef.current = false;
    abortRef.current?.abort();
    abortRef.current = null;
    setOffset(0);
    setKindFilter('all');
    setManualRefs({});
    setDraftNumbers({});
    setItemErrors({});
    setSubmittingRef(null);
    setBatchBusy(null);
    setConfirmDismissAll(false);
    setDismissPreview([]);
    if (prevKey !== authKey) {
      qc.removeQueries({ queryKey: ['v1-pool-intake', prevKey] });
    }
  }, [authKey, qc]);

  useEffect(() => {
    if (!enabled) {
      confirmReqIdRef.current += 1;
      confirmBusyRef.current = false;
      abortRef.current?.abort();
      abortRef.current = null;
      setSubmittingRef(null);
      setBatchBusy(null);
      setConfirmDismissAll(false);
      setDismissPreview([]);
    }
  }, [enabled]);

  useEffect(() => () => {
    confirmReqIdRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  useEffect(() => {
    if (!enabled || !data?.feeds?.length) return;
    onFeedsLoadedRef.current?.(data.feeds);
  }, [enabled, data?.feeds]);

  useEffect(() => {
    if (data && offset > 0 && data.items.length === 0 && data.total > 0) {
      setOffset(Math.max(0, offset - INTAKE_LIMIT));
    }
  }, [data, offset]);

  // A refresh, filter change or page change replaces the visible preview.
  useEffect(() => {
    setConfirmDismissAll(false);
    setDismissPreview([]);
  }, [data, offset, kindFilter]);

  if (!enabled) return null;
  if (isError && isNotFoundError(error)) {
    if (!conflictCount) return null;
    return (
      <div className="border-t border-[var(--stroke)] pt-2.5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--gold)]/30 bg-[var(--gold)]/10 px-2.5 py-2 text-[var(--gold)]">
          <span className="inline-flex items-center gap-1.5">
            <AlertCircle className="size-3.5 shrink-0" />
            有 {conflictCount} 条旧决定冲突待核对
          </span>
          {onOpenConflicts && (
            <GlassCapsule size="sm" onClick={onOpenConflicts}>查看待核对</GlassCapsule>
          )}
        </div>
      </div>
    );
  }

  const feeds = Array.isArray(data?.feeds) ? data.feeds : [];
  const items = Array.isArray(data?.items) ? data.items : [];
  const totalClues = typeof data?.total === 'number' ? data.total : 0;
  const hasMore = Boolean(data?.has_more);
  const selectedIsFeed = selectedChannel.startsWith('@feed.');
  const summaryTotal = data?.summary?.total ?? (kindFilter === 'all' ? totalClues : Math.max(totalClues, issuesCount));
  const singleCount = data?.summary?.single_count ?? 0;
  const multiCount = data?.summary?.multi_count ?? 0;
  const noneCount = data?.summary?.none_count ?? 0;
  const visibleSingle = items.filter(item => item.resolution_kind === 'single');
  const visibleNone = items.filter(item => item.resolution_kind === 'none');
  const anyBusy = submittingRef !== null || batchBusy !== null;

  const invalidateAfterMutation = async (reqAuthKey: string) => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['v1-pool-intake', reqAuthKey] }),
      qc.invalidateQueries({ queryKey: ['v1-pool-summary'] }),
      qc.invalidateQueries({ queryKey: ['v1-pool-items'] }),
      qc.invalidateQueries({ queryKey: ['v1-pool-channels'] }),
      qc.invalidateQueries({ queryKey: ['radar', 'feed'] }),
    ]);
    onMutated?.();
  };

  const openManualInput = (item: PoolIntakeItem) => {
    const firstCand = sanitizeText(item.candidates?.[0] || item.suggested);
    setManualRefs(prev => ({ ...prev, [item.ref]: true }));
    setDraftNumbers(prev => (Object.hasOwn(prev, item.ref) ? prev : { ...prev, [item.ref]: firstCand }));
    setItemErrors(prev => {
      if (!prev[item.ref]) return prev;
      const next = { ...prev };
      delete next[item.ref];
      return next;
    });
  };

  const closeManualInput = (ref: string) => {
    if (submittingRef === ref) return;
    setManualRefs(prev => ({ ...prev, [ref]: false }));
    setItemErrors(prev => {
      if (!prev[ref]) return prev;
      const next = { ...prev };
      delete next[ref];
      return next;
    });
  };

  const submitConfirmNumber = async (item: PoolIntakeItem, rawNumber: string) => {
    if (confirmBusyRef.current || !enabled || !item.can_confirm) return;
    const trimmed = rawNumber.trim();
    const number = sanitizeText(trimmed);
    if (!number || RAW_URI_RE.test(trimmed) || FEED_KEY_RE.test(trimmed) || number.length > 64) {
      RAW_URI_RE.lastIndex = 0;
      FEED_KEY_RE.lastIndex = 0;
      setItemErrors(prev => ({ ...prev, [item.ref]: '请填写有效作品编号，不要粘贴网址或链接。' }));
      return;
    }
    RAW_URI_RE.lastIndex = 0;
    FEED_KEY_RE.lastIndex = 0;

    const reqAuthKey = authKeyRef.current;
    const reqId = ++confirmReqIdRef.current;
    const controller = new AbortController();
    abortRef.current?.abort();
    abortRef.current = controller;
    confirmBusyRef.current = true;
    setSubmittingRef(item.ref);
    setItemErrors(prev => {
      if (!prev[item.ref]) return prev;
      const next = { ...prev };
      delete next[item.ref];
      return next;
    });

    try {
      const res = await transport.request<{ canonical_key: string; added: boolean }>(
        '/api/v1/pool/intake/confirm',
        {
          method: 'POST',
          body: JSON.stringify({
            ref: item.ref,
            revision: item.revision,
            number,
            confirm: true,
          }),
          signal: controller.signal,
        },
      );
      if (confirmReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const canonicalKey = sanitizeText(res?.canonical_key) || number;
      const added = Boolean(res?.added);
      setManualRefs(prev => {
        const next = { ...prev };
        delete next[item.ref];
        return next;
      });
      setDraftNumbers(prev => {
        const next = { ...prev };
        delete next[item.ref];
        return next;
      });
      pushToast(
        added ? `已采纳 ${canonicalKey} 并加入待挑片单` : `已关联已有作品 ${canonicalKey}`,
        'accent',
      );
      await invalidateAfterMutation(reqAuthKey);
      onConfirmed?.(canonicalKey, added);
    } catch (err) {
      if (confirmReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const parsed = formatConfirmError(err);
      setItemErrors(prev => ({ ...prev, [item.ref]: parsed.message }));
      pushToast(parsed.message, 'danger');
      if (parsed.stale) {
        void refetch();
      }
    } finally {
      if (confirmReqIdRef.current === reqId) {
        confirmBusyRef.current = false;
        setSubmittingRef(null);
        if (abortRef.current === controller) abortRef.current = null;
      }
    }
  };

  const submitDismiss = async (item: PoolIntakeItem) => {
    if (confirmBusyRef.current || !enabled || item.can_dismiss === false) return;
    const reqAuthKey = authKeyRef.current;
    const reqId = ++confirmReqIdRef.current;
    const controller = new AbortController();
    abortRef.current?.abort();
    abortRef.current = controller;
    confirmBusyRef.current = true;
    setSubmittingRef(item.ref);
    setItemErrors(prev => {
      if (!prev[item.ref]) return prev;
      const next = { ...prev };
      delete next[item.ref];
      return next;
    });
    try {
      await transport.request<{ ok: boolean; dismissed?: boolean }>(
        '/api/v1/pool/intake/dismiss',
        {
          method: 'POST',
          body: JSON.stringify({ ref: item.ref, revision: item.revision }),
          signal: controller.signal,
        },
      );
      if (confirmReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      setManualRefs(prev => {
        const next = { ...prev };
        delete next[item.ref];
        return next;
      });
      pushToast('已忽略该条线索', 'info');
      await invalidateAfterMutation(reqAuthKey);
    } catch (err) {
      if (confirmReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const parsed = formatConfirmError(err);
      setItemErrors(prev => ({ ...prev, [item.ref]: parsed.message }));
      pushToast(parsed.message, 'danger');
      if (parsed.stale) void refetch();
    } finally {
      if (confirmReqIdRef.current === reqId) {
        confirmBusyRef.current = false;
        setSubmittingRef(null);
        if (abortRef.current === controller) abortRef.current = null;
      }
    }
  };

  const runBatchAction = async (action: 'confirm_single' | 'dismiss_none' | 'dismiss_all') => {
    if (confirmBusyRef.current || !enabled) return;
    const targets = action === 'dismiss_all' ? dismissPreview :
      (action === 'confirm_single' ? visibleSingle : visibleNone).map(item => ({ id: item.ref, revision: item.revision }));
    if (!targets.length) return;
    const reqAuthKey = authKeyRef.current;
    const reqId = ++confirmReqIdRef.current;
    const controller = new AbortController();
    abortRef.current?.abort();
    abortRef.current = controller;
    confirmBusyRef.current = true;
    setBatchBusy(action);
    setConfirmDismissAll(false);
    try {
      const res = await transport.request<{
        ok?: boolean;
        confirmed?: number;
        resolved?: number;
        dismissed?: number;
        skipped?: number;
        remaining?: number;
        message?: string;
      }>('/api/v1/pool/intake/batch', {
        method: 'POST',
        body: JSON.stringify({ action, targets }),
        signal: controller.signal,
      });
      if (confirmReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const cnt = Number(action === 'confirm_single' ? res?.confirmed ?? res?.resolved ?? 0 : res?.dismissed ?? 0);
      pushToast(`已${action === 'confirm_single' ? '采纳' : '忽略'} ${cnt} 条，跳过 ${Number(res?.skipped ?? 0)} 条，剩余 ${Number(res?.remaining ?? 0)} 条待核对`, cnt > 0 && action === 'confirm_single' ? 'accent' : 'info');
      setOffset(0);
      await invalidateAfterMutation(reqAuthKey);
    } catch (err) {
      if (confirmReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const parsed = formatConfirmError(err);
      pushToast(parsed.message, 'danger');
    } finally {
      if (confirmReqIdRef.current === reqId) {
        confirmBusyRef.current = false;
        setBatchBusy(null);
        if (abortRef.current === controller) abortRef.current = null;
      }
    }
  };

  const showConflictRow = showClues && (conflictCount > 0 || (issuesCount > 0 && !isLoading && totalClues === 0));
  const hasVisibleFeeds = showFeeds && feeds.length > 0;
  if (!hasVisibleFeeds && !showClues && !showConflictRow) return null;

  return (
    <div className={showFeeds && showClues ? 'space-y-2.5 border-t border-[var(--stroke)] pt-2.5 text-xs' : 'space-y-2.5 text-xs'}>
      {/* 细分订阅来源快捷筛选（仅本人可见，不暴露匿名 key，不参与派发策略，不跨源相加总数） */}
      {hasVisibleFeeds && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-dim)]">
            <span>按我的订阅来源筛选</span>
            {selectedIsFeed && (
              <button
                type="button"
                className="cursor-pointer text-[var(--ink)] hover:underline"
                onClick={() => onSelectFeed('', '')}
              >
                切回全部来源
              </button>
            )}
          </div>
          <div role="group" aria-label="我的订阅来源筛选" className="flex flex-wrap items-center gap-1.5">
            {feeds.map((feed) => {
              const label = sanitizeText(feed.label) || '未命名订阅来源';
              const active = selectedChannel === feed.key;
              const badge = feed.review > 0 ? feed.review : feed.total > 0 ? feed.total : null;
              const health = normalizeSourceHealth(feed.sync?.health);
              const info = health ? describeSourceHealth(health) : null;
              const legacyErr = !health && Boolean(
                feed.sync?.last_error || feed.sync?.last_status === 'error' || feed.sync?.last_status === 'failed',
              );
              const historyCount = typeof feed.history_count === 'number' && feed.history_count > 0
                ? Math.trunc(feed.history_count)
                : 0;
              const statusShort = info && info.status !== 'ok'
                ? info.shortLabel
                : legacyErr
                  ? '异常'
                  : '';
              const statusToneClass = info
                ? (info.tone === 'danger'
                  ? 'text-[var(--danger)]'
                  : info.tone === 'info'
                    ? 'text-[var(--ink)]'
                    : 'text-[var(--gold)]')
                : 'text-[var(--danger)]';
              const tipParts = info
                ? [
                    label,
                    info.statusLabel,
                    info.sourceOkClock ? `来源更新：${info.sourceOkClock}` : '还没有获取到完整清单',
                    info.summary,
                    historyCount > 0 ? `往期补齐 ${historyCount} 部` : '',
                  ].filter(Boolean)
                : [
                    label,
                    legacyErr ? (sanitizeHealthText(feed.sync?.last_error) || '上次同步未完成') : '',
                    feed.sync?.last_ok_at
                      ? `上次同步成功：${formatHealthClock(feed.sync.last_ok_at)}`
                      : feed.sync?.last_sync_at
                        ? `最近检查：${formatHealthClock(feed.sync.last_sync_at)}`
                        : feed.last_seen
                          ? `最近记录：${formatHealthClock(feed.last_seen)}`
                          : '',
                    historyCount > 0 ? `往期补齐 ${historyCount} 部` : '',
                  ].filter(Boolean);
              return (
                <GlassCapsule
                  key={feed.key}
                  size="sm"
                  active={active}
                  aria-pressed={active}
                  title={tipParts.join(' · ')}
                  onClick={() => onSelectFeed(active ? '' : feed.key, active ? '' : label)}
                >
                  <span className="max-w-40 truncate">{label}</span>
                  {badge !== null && (
                    <span
                      className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] tabular-nums"
                      title={feed.review > 0 ? '该来源待挑选数' : '该来源收录数'}
                    >
                      {badge}
                    </span>
                  )}
                  {statusShort && (
                    <span className={`text-[10px] font-medium ${statusToneClass}`}>
                      {statusShort}
                    </span>
                  )}
                </GlassCapsule>
              );
            })}
          </div>
          {(() => {
            if (selectedIsFeed) {
              const selectedFeed = feeds.find((f) => f.key === selectedChannel);
              const selectedHealth = normalizeSourceHealth(selectedFeed?.sync?.health);
              const selectedInfo = selectedHealth && selectedHealth.status !== 'ok'
                ? describeSourceHealth(selectedHealth)
                : null;
              const selectedHistory = typeof selectedFeed?.history_count === 'number' && selectedFeed.history_count > 0
                ? Math.trunc(selectedFeed.history_count)
                : 0;
              return (
                <div className="space-y-1 text-[11px] text-[var(--text-dim)]">
                  <p>仅查看这个来源，不会改变下载设置。</p>
                  {selectedInfo && (
                    <p className={selectedInfo.tone === 'danger' ? 'text-[var(--danger)]' : 'text-[var(--gold)]'}>
                      {selectedInfo.statusLabel}：{selectedInfo.summary}
                      {selectedInfo.nextStep ? ` 下一步：${selectedInfo.nextStep}` : ''}
                    </p>
                  )}
                  {selectedHistory > 0 && (
                    <p>往期补齐 {selectedHistory} 部，可在「历史」里查看。</p>
                  )}
                </div>
              );
            }
            const issueCount = feeds.filter((f) => getFeedIssuePriority(f) > 0).length;
            if (issueCount > 0) {
              return (
                <p className="text-[11px] text-[var(--gold)]">
                  有 {issueCount} 个订阅来源状态需关注，点选来源或在上方来源状态条查看详情。
                </p>
              );
            }
            return null;
          })()}
        </div>
      )}

      {/* 旧决定冲突提示（如有） */}
      {showConflictRow && onOpenConflicts && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--gold)]/30 bg-[var(--gold)]/10 px-2.5 py-2 text-[var(--gold)]">
          <span className="inline-flex min-w-0 flex-1 items-center gap-1.5">
            <AlertCircle className="size-3.5 shrink-0" />
            <span>
              {conflictCount > 0
                ? `有 ${conflictCount} 条旧决定冲突待核对`
                : '存在来源或旧决定待核对项，可切到「待核对」查看'}
            </span>
          </span>
          <GlassCapsule size="sm" onClick={onOpenConflicts}>查看待核对</GlassCapsule>
        </div>
      )}

      {/* 待核对线索（顶部一键批处理 + 限高滚动 + 单行一键采纳/忽略） */}
      {showClues && (
      <div className="space-y-2.5">
        {/* 一键批处理工具条 */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {visibleSingle.length > 0 && (
              <PrimaryCta
                size="sm"
                disabled={anyBusy}
                onClick={() => void runBatchAction('confirm_single')}
              >
                {batchBusy === 'confirm_single' ? (
                  <Loader2 className="size-3.5 animate-spin" />
                ) : (
                  <Sparkles className="size-3.5" />
                )}
                <span>
                  {batchBusy === 'confirm_single'
                    ? '正在批量采纳…'
                    : `采纳本页已识别番号 (${visibleSingle.length})`}
                </span>
              </PrimaryCta>
            )}
            {visibleNone.length > 0 && (
              <GlassCapsule
                size="sm"
                disabled={anyBusy}
                onClick={() => void runBatchAction('dismiss_none')}
              >
                {batchBusy === 'dismiss_none' ? (
                  <Loader2 className="size-3.5 animate-spin" />
                ) : (
                  <Trash2 className="size-3.5" />
                )}
                <span>
                  {batchBusy === 'dismiss_none'
                    ? '正在忽略…'
                    : `忽略本页无番号杂项 (${visibleNone.length})`}
                </span>
              </GlassCapsule>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {items.length > 0 && (
              confirmDismissAll ? (
                <div className="inline-flex items-center gap-1.5 rounded-full border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-2.5 py-1 text-[11px]">
                  <span className="text-rose-200">忽略本页预览的 {dismissPreview.length} 条？</span>
                  <button
                    type="button"
                    disabled={anyBusy}
                    onClick={() => void runBatchAction('dismiss_all')}
                    className="rounded-full bg-[var(--danger)] px-2 py-0.5 font-semibold text-white cursor-pointer disabled:opacity-50"
                  >
                    {batchBusy === 'dismiss_all' ? '处理中' : '确认'}
                  </button>
                  <button
                    type="button"
                    disabled={anyBusy}
                    onClick={() => setConfirmDismissAll(false)}
                    className="text-white/65 hover:text-white cursor-pointer"
                  >
                    取消
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  disabled={anyBusy}
                  onClick={() => { setDismissPreview(items.map(item => ({ id: item.ref, revision: item.revision }))); setConfirmDismissAll(true); }}
                  className="inline-flex items-center gap-1 rounded-full border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[11px] text-[var(--text-dim)] hover:border-[var(--danger)]/40 hover:text-rose-200 cursor-pointer disabled:opacity-50"
                >
                  忽略本页 ({items.length})
                </button>
              )
            )}
            <button
              type="button"
              disabled={isFetching || anyBusy}
              onClick={() => void refetch()}
              className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-[var(--text-dim)] hover:text-[var(--ink)] disabled:opacity-50"
            >
              <RefreshCw className={`size-3 ${isFetching ? 'animate-spin' : ''}`} />
              <span>刷新</span>
            </button>
          </div>
        </div>

        {/* 分类筛选小胶囊 */}
        {(summaryTotal > 0 || kindFilter !== 'all') && (
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            {(
              [
                ['all', '全部', summaryTotal],
                ['single', '可直接采纳', singleCount],
                ['multi', '多番号选一', multiCount],
                ['none', '无番号', noneCount],
              ] as const
            ).map(([k, label, cnt]) => {
              const active = kindFilter === k;
              return (
                <button
                  key={k}
                  type="button"
                  disabled={anyBusy}
                  onClick={() => {
                    if (kindFilter === k) return;
                    setKindFilter(k);
                    setOffset(0);
                    setConfirmDismissAll(false);
                  }}
                  className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 transition-colors cursor-pointer tabular-nums ${
                    active
                      ? 'border-[rgba(var(--ink-rgb),0.5)] bg-[var(--soft)] font-medium text-[var(--ink)]'
                      : 'border-white/[0.08] bg-white/[0.03] text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  <span>{label}</span>
                  <span className="opacity-75">({cnt})</span>
                </button>
              );
            })}
          </div>
        )}

        {isLoading ? (
          <p className="py-3 text-[11px] text-[var(--text-dim)]">正在读取待核对线索…</p>
        ) : isError ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--danger)]/30 bg-[var(--danger)]/10 px-2.5 py-2 text-[var(--danger)]">
            <span>暂时无法读取来源线索，不影响当前挑选。</span>
            <GlassCapsule size="sm" onClick={() => void refetch()}>重试</GlassCapsule>
          </div>
        ) : items.length === 0 ? (
          <p className="inline-flex items-center gap-1.5 py-2 text-[11px] text-[var(--text-dim)]">
            <CheckCircle2 className="size-3.5 text-[var(--ink)]" />
            <span>
              {kindFilter === 'all'
                ? '当前没有需要核对编号的入库线索。'
                : '该分类下已无待核对线索。'}
            </span>
          </p>
        ) : (
          <div className="space-y-2">
            {/* 限高紧凑滚动区：绝不撑爆页面遮挡下方片单 */}
            <div className="max-h-[380px] overflow-y-auto pr-1 space-y-1.5">
              {items.map((item) => {
                const title = sanitizeText(item.title) || '未识别标题';
                const source = sanitizeText(item.source);
                const seenAt = formatSeenAt(item.seen_at);
                const candidates = Array.from(
                  new Set(
                    [...(Array.isArray(item.candidates) ? item.candidates : []), item.suggested]
                      .map((v) => sanitizeText(v))
                      .filter(Boolean),
                  ),
                ).slice(0, 4);
                const isManualOpen = Boolean(manualRefs[item.ref]);
                const isSubmitting = submittingRef === item.ref;
                const draft = draftNumbers[item.ref] ?? candidates[0] ?? '';
                const errMsg = itemErrors[item.ref];

                return (
                  <div
                    key={item.ref}
                    className="rounded-xl border border-white/[0.08] bg-black/25 px-3 py-2 space-y-1.5"
                  >
                    <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <p className="truncate font-medium text-white/95" title={title}>
                          {title}
                        </p>
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--text-dim)]">
                          {source && <span className="truncate max-w-44">{source}</span>}
                          {seenAt && <span className="tabular-nums">{seenAt}</span>}
                          {candidates.length === 0 && (
                            <span className="text-white/45">未检测到明确番号</span>
                          )}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                        {item.can_confirm && candidates.map((code) => (
                          <button
                            key={code}
                            type="button"
                            disabled={anyBusy}
                            onClick={() => void submitConfirmNumber(item, code)}
                            className="inline-flex h-7 items-center gap-1 rounded-full bg-emerald-500/20 border border-emerald-400/40 px-2.5 text-[11px] font-semibold text-emerald-200 hover:bg-emerald-500/30 disabled:opacity-50 cursor-pointer"
                          >
                            {isSubmitting ? (
                              <Loader2 className="size-3 animate-spin" />
                            ) : (
                              <Check className="size-3" />
                            )}
                            <span>采纳 {code}</span>
                          </button>
                        ))}
                        {item.can_confirm && (
                          <button
                            type="button"
                            disabled={anyBusy}
                            onClick={() => (isManualOpen ? closeManualInput(item.ref) : openManualInput(item))}
                            className={`inline-flex h-7 items-center gap-1 rounded-full border px-2.5 text-[11px] transition-colors cursor-pointer disabled:opacity-50 ${
                              isManualOpen
                                ? 'border-[rgba(var(--ink-rgb),0.45)] bg-[var(--soft)] text-[var(--ink)]'
                                : 'border-white/10 bg-white/[0.04] text-white/75 hover:text-white hover:bg-white/[0.08]'
                            }`}
                          >
                            <Pencil className="size-3" />
                            <span>{isManualOpen ? '收起' : '手填'}</span>
                          </button>
                        )}
                        {item.can_dismiss !== false && (
                          <button
                            type="button"
                            disabled={anyBusy}
                            onClick={() => void submitDismiss(item)}
                            className="inline-flex h-7 items-center gap-1 rounded-full border border-white/10 bg-white/[0.03] px-2.5 text-[11px] text-[var(--text-dim)] hover:border-[var(--danger)]/40 hover:bg-[var(--danger)]/12 hover:text-rose-200 disabled:opacity-50 cursor-pointer"
                          >
                            <X className="size-3" />
                            <span>忽略</span>
                          </button>
                        )}
                      </div>
                    </div>

                    {item.can_confirm && isManualOpen && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          void submitConfirmNumber(item, draft);
                        }}
                        className="flex flex-wrap items-center gap-1.5 border-t border-white/[0.06] pt-1.5"
                      >
                        <input
                          type="text"
                          value={draft}
                          maxLength={64}
                          disabled={isSubmitting}
                          aria-label="填写作品编号"
                          placeholder="输入番号（如 ABC-123）"
                          onChange={(e) => {
                            const val = e.target.value;
                            setDraftNumbers(prev => ({ ...prev, [item.ref]: val }));
                            if (itemErrors[item.ref]) {
                              setItemErrors(prev => {
                                const next = { ...prev };
                                delete next[item.ref];
                                return next;
                              });
                            }
                          }}
                          className="h-7 min-w-[160px] flex-1 rounded-xl border border-white/15 bg-[var(--bg-raised)] px-2.5 text-xs text-white focus:border-[var(--ink)] focus:outline-none"
                        />
                        <PrimaryCta
                          type="submit"
                          size="sm"
                          disabled={anyBusy || !draft.trim()}
                        >
                          {isSubmitting ? '提交中…' : '确定'}
                        </PrimaryCta>
                      </form>
                    )}

                    {errMsg && (
                      <p role="alert" className="text-[11px] text-[var(--danger)]">{errMsg}</p>
                    )}
                  </div>
                );
              })}
            </div>

            {(offset > 0 || hasMore) && (
              <div className="flex items-center justify-between pt-1 text-[11px] text-[var(--text-dim)]">
                <span className="tabular-nums">
                  第 {offset + 1}–{offset + items.length} 条 / 共 {totalClues} 条
                </span>
                <div className="flex items-center gap-1.5">
                  <GlassCapsule
                    size="sm"
                    disabled={isFetching || anyBusy || offset === 0}
                    onClick={() => setOffset(prev => Math.max(0, prev - INTAKE_LIMIT))}
                  >
                    上一页
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    disabled={isFetching || anyBusy || !hasMore}
                    onClick={() => setOffset(prev => prev + INTAKE_LIMIT)}
                  >
                    下一页
                  </GlassCapsule>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
      )}
    </div>
  );
};
