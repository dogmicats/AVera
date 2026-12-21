import React, { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, CheckCircle2, RefreshCw } from 'lucide-react';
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

export interface PoolIntakeItem {
  ref: string;
  revision: string;
  title: string;
  source: string;
  message: string;
  seen_at: string;
  suggested: string;
  can_confirm: boolean;
}

export interface PoolIntakeResponse {
  feeds: PoolIntakeFeed[];
  items: PoolIntakeItem[];
  total: number;
  has_more: boolean;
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
  pushToast,
}) => {
  const qc = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [expandedRefs, setExpandedRefs] = useState<Record<string, boolean>>({});
  const [draftNumbers, setDraftNumbers] = useState<Record<string, string>>({});
  const [confirmingRef, setConfirmingRef] = useState<string | null>(null);
  const [itemErrors, setItemErrors] = useState<Record<string, string>>({});
  const [submittingRef, setSubmittingRef] = useState<string | null>(null);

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
    queryKey: ['v1-pool-intake', authKey, serverBase, offset],
    queryFn: ({ signal }) =>
      transport.request<PoolIntakeResponse>(`/api/v1/pool/intake?offset=${offset}&limit=${INTAKE_LIMIT}`, { signal }),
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
    setExpandedRefs({});
    setDraftNumbers({});
    setConfirmingRef(null);
    setItemErrors({});
    setSubmittingRef(null);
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
      setConfirmingRef(null);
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

  const openEditor = (item: PoolIntakeItem) => {
    const cleanSuggested = sanitizeText(item.suggested);
    setExpandedRefs(prev => ({ ...prev, [item.ref]: true }));
    setDraftNumbers(prev => (Object.hasOwn(prev, item.ref) ? prev : { ...prev, [item.ref]: cleanSuggested }));
    setItemErrors(prev => {
      if (!prev[item.ref]) return prev;
      const next = { ...prev };
      delete next[item.ref];
      return next;
    });
  };

  const closeEditor = (ref: string) => {
    if (submittingRef === ref) return;
    setExpandedRefs(prev => ({ ...prev, [ref]: false }));
    if (confirmingRef === ref) setConfirmingRef(null);
    setItemErrors(prev => {
      if (!prev[ref]) return prev;
      const next = { ...prev };
      delete next[ref];
      return next;
    });
  };

  const requestStepTwo = (item: PoolIntakeItem) => {
    if (confirmBusyRef.current || !item.can_confirm) return;
    const raw = (draftNumbers[item.ref] ?? '').trim();
    if (!raw) {
      setItemErrors(prev => ({ ...prev, [item.ref]: '请先填写可靠的作品编号。' }));
      return;
    }
    const clean = sanitizeText(raw);
    if (!clean || RAW_URI_RE.test(raw) || FEED_KEY_RE.test(raw) || clean.length > 64) {
      RAW_URI_RE.lastIndex = 0;
      FEED_KEY_RE.lastIndex = 0;
      setItemErrors(prev => ({ ...prev, [item.ref]: '请只填写可靠的作品编号，不要粘贴网址或资源链接。' }));
      return;
    }
    RAW_URI_RE.lastIndex = 0;
    FEED_KEY_RE.lastIndex = 0;
    setItemErrors(prev => {
      if (!prev[item.ref]) return prev;
      const next = { ...prev };
      delete next[item.ref];
      return next;
    });
    setConfirmingRef(item.ref);
  };

  const submitConfirm = async (item: PoolIntakeItem) => {
    if (confirmBusyRef.current || !enabled || !item.can_confirm) return;
    const number = sanitizeText(draftNumbers[item.ref] ?? '');
    if (!number) {
      setConfirmingRef(null);
      setItemErrors(prev => ({ ...prev, [item.ref]: '请先填写可靠的作品编号。' }));
      return;
    }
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
      // 仅清理本条线索的输入状态，不清空其他待核对线索。
      setExpandedRefs(prev => {
        const next = { ...prev };
        delete next[item.ref];
        return next;
      });
      setDraftNumbers(prev => {
        const next = { ...prev };
        delete next[item.ref];
        return next;
      });
      setConfirmingRef(prev => (prev === item.ref ? null : prev));
      pushToast(
        added
          ? `${canonicalKey} 已收录作品档案（未标记想看，未触发下载）`
          : `${canonicalKey} 已关联已有作品档案（未标记想看，未触发下载）`,
        'accent',
      );
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['v1-pool-intake', reqAuthKey] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-summary'] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-items'] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-channels'] }),
        qc.invalidateQueries({ queryKey: ['radar', 'feed'] }),
      ]);
      onConfirmed?.(canonicalKey, added);
    } catch (err) {
      if (confirmReqIdRef.current !== reqId || authKeyRef.current !== reqAuthKey) return;
      const parsed = formatConfirmError(err);
      // 失败保留当前输入内容供核对；若 revision 冲突则刷新以取得最新 revision。
      setConfirmingRef(null);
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

      {/* 待核对线索（需核实编号的入库线索） */}
      {showClues && (
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-[var(--text-primary)] font-medium">
            <span>待核对线索</span>
            {totalClues > 0 && (
              <span className="rounded-full bg-[var(--gold)]/15 px-1.5 py-0.5 text-[11px] text-[var(--gold)] tabular-nums">
                {totalClues}
              </span>
            )}
          </div>
          <button
            type="button"
            disabled={isFetching || submittingRef !== null}
            onClick={() => void refetch()}
            className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-[var(--text-dim)] hover:text-[var(--ink)] disabled:opacity-50"
          >
            <RefreshCw className={`size-3 ${isFetching ? 'animate-spin' : ''}`} />
            <span>刷新线索</span>
          </button>
        </div>

        {isLoading ? (
          <p className="text-[11px] text-[var(--text-dim)]">正在读取订阅来源与待核对线索…</p>
        ) : isError ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--danger)]/30 bg-[var(--danger)]/10 px-2.5 py-2 text-[var(--danger)]">
            <span>暂时无法读取来源线索，不影响当前挑选。</span>
            <GlassCapsule size="sm" onClick={() => void refetch()}>重试</GlassCapsule>
          </div>
        ) : items.length === 0 ? (
          <p className="inline-flex items-center gap-1.5 text-[11px] text-[var(--text-dim)]">
            <CheckCircle2 className="size-3.5 text-[var(--ink)]" />
            <span>当前没有需要核对编号的入库线索。</span>
          </p>
        ) : (
          <div className="space-y-2">
            {items.map((item) => {
              const title = sanitizeText(item.title) || '未识别标题';
              const source = sanitizeText(item.source);
              const message = sanitizeText(item.message) || '来源标题暂未匹配出可靠作品编号';
              const seenAt = formatSeenAt(item.seen_at);
              const suggested = sanitizeText(item.suggested);
              const isOpen = Boolean(expandedRefs[item.ref]);
              const isConfirming = confirmingRef === item.ref;
              const isSubmitting = submittingRef === item.ref;
              const draft = draftNumbers[item.ref] ?? suggested;
              const errMsg = itemErrors[item.ref];

              return (
                <div
                  key={item.ref}
                  className="space-y-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/45 p-2.5"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <p className="break-words font-medium text-[var(--text-primary)] leading-snug">{title}</p>
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--text-dim)]">
                        {source && <span className="truncate max-w-44">{source}</span>}
                        {seenAt && <span className="tabular-nums">{seenAt}</span>}
                        {!isOpen && suggested && (
                          <span className="text-[var(--ink)]">参考编号：{suggested}</span>
                        )}
                      </div>
                    </div>
                    {item.can_confirm && !isOpen && (
                      <GlassCapsule
                        size="sm"
                        disabled={submittingRef !== null}
                        onClick={() => openEditor(item)}
                      >
                        核对编号
                      </GlassCapsule>
                    )}
                  </div>

                  <p className="text-[11px] leading-relaxed text-[var(--text-dim)]">{message}</p>

                  {item.can_confirm && isOpen && (
                    <div className="space-y-2 border-t border-[var(--stroke)]/70 pt-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <input
                          type="text"
                          value={draft}
                          maxLength={64}
                          disabled={isSubmitting}
                          aria-label="填写可靠的作品编号"
                          placeholder="填写可靠的作品编号（如 ABC-123）"
                          onChange={(e) => {
                            const val = e.target.value;
                            setDraftNumbers(prev => ({ ...prev, [item.ref]: val }));
                            if (confirmingRef === item.ref) setConfirmingRef(null);
                            if (itemErrors[item.ref]) {
                              setItemErrors(prev => {
                                const next = { ...prev };
                                delete next[item.ref];
                                return next;
                              });
                            }
                          }}
                          className="min-w-0 flex-1 rounded-xl border border-[var(--stroke)] bg-[var(--bg-raised)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
                        />
                        {!isConfirming && (
                          <>
                            <GlassCapsule
                              size="sm"
                              disabled={submittingRef !== null || !draft.trim()}
                              onClick={() => requestStepTwo(item)}
                            >
                              下一步确认
                            </GlassCapsule>
                            <GlassCapsule
                              size="sm"
                              dim
                              disabled={isSubmitting}
                              onClick={() => closeEditor(item.ref)}
                            >
                              收起
                            </GlassCapsule>
                          </>
                        )}
                      </div>

                      {isConfirming && (
                        <div className="space-y-2 rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-raised)]/80 p-2.5 text-[11px]">
                          <p className="leading-relaxed text-[var(--text-primary)]">
                            确认按编号「<strong className="text-[var(--ink)]">{sanitizeText(draft)}</strong>」收录或复用作品档案？
                          </p>
                          <p className="leading-relaxed text-[var(--text-dim)]">
                            仅收录或复用作品档案，不附带原帖图片、内容与链接，不表达想看，不发起下载，也不会清空其他待核对线索。
                          </p>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <PrimaryCta
                              size="sm"
                              disabled={isSubmitting}
                              onClick={() => void submitConfirm(item)}
                            >
                              {isSubmitting ? '提交中…' : '确认收录档案'}
                            </PrimaryCta>
                            <GlassCapsule
                              size="sm"
                              disabled={isSubmitting}
                              onClick={() => setConfirmingRef(null)}
                            >
                              返回修改
                            </GlassCapsule>
                            <GlassCapsule
                              size="sm"
                              dim
                              disabled={isSubmitting}
                              onClick={() => closeEditor(item.ref)}
                            >
                              取消
                            </GlassCapsule>
                          </div>
                        </div>
                      )}

                      {errMsg && (
                        <p role="alert" className="text-[11px] text-[var(--danger)]">{errMsg}</p>
                      )}
                    </div>
                  )}
                </div>
              );
            })}

            {(offset > 0 || hasMore) && (
              <div className="flex items-center justify-between pt-1 text-[11px] text-[var(--text-dim)]">
                <span className="tabular-nums">
                  第 {offset + 1}–{offset + items.length} 条 / 共 {totalClues} 条
                </span>
                <div className="flex items-center gap-1.5">
                  <GlassCapsule
                    size="sm"
                    disabled={isFetching || submittingRef !== null || offset === 0}
                    onClick={() => setOffset(prev => Math.max(0, prev - INTAKE_LIMIT))}
                  >
                    上一页
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    disabled={isFetching || submittingRef !== null || !hasMore}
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
