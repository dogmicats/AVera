import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  BookOpen,
  CheckCheck,
  CheckCircle2,
  ChevronRight,
  Clock,
  RefreshCw,
  X,
} from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { STORY_STYLE_OPTIONS } from '@/components/StoryReadings';
import { GlassCapsule, GlassIconButton } from '@/components/ui/GlassKit';

export const WRITING_RECENT_QUERY_KEY = ['writing-recent'] as const;

export type WritingActivityState = 'writing' | 'ready' | 'failed' | 'interrupted';

export interface WritingActivityItem {
  ticket: string;
  item_id: number;
  title: string;
  number: string;
  style: string;
  chapter: number;
  written: number;
  total: number;
  state: WritingActivityState;
  seen: boolean;
  started_at: string;
  updated_at: string;
}

export interface WritingActivityResponse {
  items: WritingActivityItem[];
}

interface WritingActivityQueryData {
  items: WritingActivityItem[];
  unsupported: boolean;
}

export type WritingGroupKey = 'writing' | 'unread' | 'unfinished' | 'seen';

const VALID_STATES = new Set<WritingActivityState>(['writing', 'ready', 'failed', 'interrupted']);

const GROUP_ORDER: readonly WritingGroupKey[] = ['writing', 'unread', 'unfinished', 'seen'];

const GROUP_PRIORITY: Record<WritingGroupKey, number> = {
  writing: 0,
  unread: 1,
  unfinished: 2,
  seen: 3,
};

const GROUP_LABELS: Record<WritingGroupKey, string> = {
  writing: '进行中',
  unread: '完成未读',
  unfinished: '未完成',
  seen: '已查看',
};

// 避免多处复用 useWritingActivity 时同一次路由切换触发重复刷新


function parseTimestamp(raw?: string): number {
  if (!raw) return 0;
  const trimmed = raw.trim();
  if (!trimmed) return 0;
  let ms = Date.parse(trimmed);
  if (!Number.isFinite(ms) && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(trimmed)) {
    ms = Date.parse(trimmed.replace(' ', 'T'));
  }
  return Number.isFinite(ms) ? ms : 0;
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

function formatClockTime(raw?: string): string {
  const ms = parseTimestamp(raw);
  if (!ms) return '';
  const d = new Date(ms);
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  const hm = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  return sameDay ? hm : `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${hm}`;
}

export function formatWritingTime(raw?: string): string {
  const ms = parseTimestamp(raw);
  if (!ms) return '';
  const nowMs = Date.now();
  const diff = nowMs - ms;
  if (diff >= 0 && diff < 60_000) return '刚刚';
  if (diff >= 60_000 && diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff >= 3_600_000 && diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  const d = new Date(ms);
  const now = new Date(nowMs);
  const datePart =
    d.getFullYear() === now.getFullYear()
      ? `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
      : `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  return `${datePart} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function normalizeWritingItem(raw: unknown): WritingActivityItem | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Record<string, unknown>;
  const ticket = typeof r.ticket === 'string' ? r.ticket.trim() : '';
  const itemId = Number(r.item_id);
  const state =
    typeof r.state === 'string' && VALID_STATES.has(r.state as WritingActivityState)
      ? (r.state as WritingActivityState)
      : null;
  if (!ticket || !Number.isFinite(itemId) || itemId <= 0 || !state) return null;
  const chapter = Number(r.chapter);
  const written = Number(r.written);
  const total = Number(r.total);
  return {
    ticket,
    item_id: itemId,
    title: typeof r.title === 'string' ? r.title.trim() : '',
    number: typeof r.number === 'string' ? r.number.trim() : '',
    style: typeof r.style === 'string' ? r.style.trim() : '',
    chapter: Number.isFinite(chapter) && chapter > 0 ? Math.floor(chapter) : 0,
    written: Number.isFinite(written) && written > 0 ? Math.floor(written) : 0,
    total: Number.isFinite(total) && total > 0 ? Math.floor(total) : 0,
    state,
    seen: Boolean(r.seen),
    started_at: typeof r.started_at === 'string' ? r.started_at : '',
    updated_at: typeof r.updated_at === 'string' ? r.updated_at : '',
  };
}

export function getWritingGroup(item: WritingActivityItem): WritingGroupKey {
  if (item.state === 'writing') return 'writing';
  if (item.state === 'ready' && !item.seen) return 'unread';
  if ((item.state === 'failed' || item.state === 'interrupted') && !item.seen) return 'unfinished';
  return 'seen';
}

export function sortWritingItems(items: readonly WritingActivityItem[]): WritingActivityItem[] {
  return [...items].sort((a, b) => {
    const groupDiff = GROUP_PRIORITY[getWritingGroup(a)] - GROUP_PRIORITY[getWritingGroup(b)];
    if (groupDiff !== 0) return groupDiff;
    const updatedDiff =
      parseTimestamp(b.updated_at || b.started_at) - parseTimestamp(a.updated_at || a.started_at);
    if (updatedDiff !== 0) return updatedDiff;
    const startedDiff = parseTimestamp(b.started_at) - parseTimestamp(a.started_at);
    if (startedDiff !== 0) return startedDiff;
    return a.ticket.localeCompare(b.ticket);
  });
}

function resolveStyleLabel(styleId: string): string {
  const found = STORY_STYLE_OPTIONS.find((opt) => opt.id === styleId);
  return found?.shortLabel || found?.label || styleId || '视觉小说';
}

function formatItemTitle(item: WritingActivityItem): string {
  const title = item.title.trim();
  if (title) return title;
  if (item.number.trim()) return item.number.trim();
  return `作品 #${item.item_id}`;
}

export function formatWritingScope(item: WritingActivityItem, explicitWhole = false): string {
  const styleLabel = resolveStyleLabel(item.style);
  if (item.chapter > 0) return `${styleLabel} · 第 ${item.chapter} 章`;
  return explicitWhole ? `${styleLabel} · 整篇` : styleLabel;
}

export function formatWritingProgress(item: WritingActivityItem): string {
  if (item.state === 'writing') {
    if (item.chapter > 0) {
      if (item.total > 0 && item.written > 0 && item.written < item.total) {
        return `正在写第 ${item.chapter} 章（${item.written} / ${item.total}）`;
      }
      if (item.total > 0 && item.written >= item.total) {
        return `第 ${item.chapter} 章收尾保存中`;
      }
      return `准备中 · 第 ${item.chapter} 章`;
    }
    if (item.total <= 0) return '准备中';
    if (item.written <= 0) return `准备中（共 ${item.total} 章）`;
    if (item.written < item.total) return `已写 ${item.written} / ${item.total} 章`;
    return `已写 ${item.written} / ${item.total} 章，保存中`;
  }
  if (item.state === 'ready') {
    if (item.chapter > 0) return `第 ${item.chapter} 章已写好`;
    if (item.total > 0) return `共 ${item.total} 章已写好`;
    return '已写好，可前往阅读';
  }
  if (item.state === 'failed') {
    if (item.chapter > 0) return `第 ${item.chapter} 章未能写完`;
    if (item.total > 0 && item.written > 0) return `未能写完（已写 ${item.written} / ${item.total} 章）`;
    return '未能写完';
  }
  if (item.chapter > 0) return `第 ${item.chapter} 章已中断`;
  if (item.total > 0 && item.written > 0) return `写作已中断（已写 ${item.written} / ${item.total} 章）`;
  return '写作已中断';
}

function shortTicketLabel(ticket: string): string {
  const clean = ticket.replace(/[^a-zA-Z0-9]/g, '');
  const tail = (clean || ticket).slice(-4).toUpperCase();
  return tail ? `#${tail}` : '';
}

function getErrorStatus(err: unknown): number {
  if (err instanceof TransportError) return err.status;
  if (err && typeof err === 'object' && typeof (err as { status?: unknown }).status === 'number') {
    return (err as { status: number }).status;
  }
  return 0;
}

async function fetchWritingActivity(): Promise<WritingActivityQueryData> {
  try {
    const payload = await transport.request<WritingActivityResponse>('/api/user/writing', {cache: 'no-store'});
    const rawItems = Array.isArray(payload?.items) ? payload.items : [];
    const items = rawItems
      .map(normalizeWritingItem)
      .filter((item): item is WritingActivityItem => item !== null);
    return { items, unsupported: false };
  } catch (err) {
    if (getErrorStatus(err) === 404) {
      return { items: [], unsupported: true };
    }
    throw err;
  }
}

export interface UseWritingActivityOptions {
  enabled?: boolean;
}

export interface UseWritingActivityResult {
  items: WritingActivityItem[];
  activeCount: number;
  unreadCount: number;
  unfinishedCount: number;
  badgeCount: number;
  hasActive: boolean;
  unsupported: boolean;
  enabled: boolean;
  isLoading: boolean;
  isFetching: boolean;
  isError: boolean;
  error: unknown;
  dataUpdatedAt: number;
  queryKey: readonly ['writing-recent', string, string];
  refetch: () => Promise<unknown>;
}

export function useWritingActivity(options?: UseWritingActivityOptions): UseWritingActivityResult {
  const { connected, authUser, bossMode, transportCfg, captureSession } = useApp();
  const location = useLocation();
  const queryClient = useQueryClient();

  const [pageVisible, setPageVisible] = useState<boolean>(() =>
    typeof document === 'undefined' ? true : !document.hidden,
  );

  useEffect(() => {
    if (typeof document === 'undefined') return;
    const onVisibilityChange = () => setPageVisible(!document.hidden);
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => document.removeEventListener('visibilitychange', onVisibilityChange);
  }, []);

  const sessionEligible = Boolean(
    connected &&
      authUser &&
      !bossMode &&
      !transport.isDemoMode() &&
      transportCfg.mode !== 'demo',
  );
  const sessionKey = sessionEligible && authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const serverBase = sessionEligible ? (transportCfg.serverBase || '') : '';
  const queryEnabled = sessionEligible && (options?.enabled ?? true);

  const queryKey = useMemo(
    () => ['writing-recent', sessionKey, serverBase] as const,
    [sessionKey, serverBase],
  );

  // 切号、退出登录或进入隐私遮挡时立即清掉旧账号缓存，不留存内存数据
  useEffect(() => {
    if (!sessionEligible) {
      queryClient.removeQueries({ queryKey: WRITING_RECENT_QUERY_KEY });
      return;
    }
    queryClient.removeQueries({
      queryKey: WRITING_RECENT_QUERY_KEY,
      predicate: (q) => q.queryKey[1] !== sessionKey || q.queryKey[2] !== serverBase,
    });
  }, [sessionEligible, sessionKey, serverBase, queryClient]);

  const query = useQuery<WritingActivityQueryData>({
    queryKey,
    enabled: queryEnabled,
    retry: false,
    staleTime: 2500,
    refetchOnMount: (q) => !q.state.data?.unsupported,
    refetchOnWindowFocus: (q) => !q.state.data?.unsupported,
    refetchOnReconnect: (q) => !q.state.data?.unsupported,
    refetchIntervalInBackground: false,
    refetchInterval: (q) => {
      if (!pageVisible || !queryEnabled) return false;
      if (q.state.status === 'error') return false;
      const d = q.state.data;
      if (!d || d.unsupported) return false;
      return d.items.some((item) => item.state === 'writing') ? 5000 : false;
    },
    queryFn: async () => {
      const stillCurrent = captureSession();
      const result = await fetchWritingActivity();
      if (!stillCurrent()) {
        throw new Error('session-changed');
      }
      return result;
    },
  });

  // 路由切换时按需更新一次，跳过旧端 404 与后台状态
  const lastPathRef = useRef(location.pathname);
  useEffect(() => {
    const prevPath = lastPathRef.current;
    lastPathRef.current = location.pathname;
    if (prevPath === location.pathname) return;
    if (!queryEnabled || !pageVisible || query.data?.unsupported) return;
    void queryClient.invalidateQueries({ queryKey, exact: true, refetchType: 'active' });
  }, [
    location.pathname,
    queryEnabled,
    pageVisible,
    query.data?.unsupported,
    sessionKey,
    serverBase,
    queryClient,
    queryKey,
  ]);

  const items = useMemo(() => {
    if (!sessionEligible || query.data?.unsupported) return [];
    return sortWritingItems(query.data?.items ?? []);
  }, [sessionEligible, query.data?.unsupported, query.data?.items]);

  const activeCount = useMemo(
    () => items.filter((item) => item.state === 'writing').length,
    [items],
  );
  const unreadCount = useMemo(
    () => items.filter((item) => item.state === 'ready' && !item.seen).length,
    [items],
  );
  const unfinishedCount = useMemo(
    () =>
      items.filter((item) => (item.state === 'failed' || item.state === 'interrupted') && !item.seen)
        .length,
    [items],
  );
  const badgeCount = activeCount + unreadCount + unfinishedCount;

  const refetch = useCallback(() => {
    if (!queryEnabled) return Promise.resolve();
    return query.refetch();
  }, [queryEnabled, query]);

  return {
    items,
    activeCount,
    unreadCount,
    unfinishedCount,
    badgeCount,
    hasActive: activeCount > 0,
    unsupported: Boolean(query.data?.unsupported),
    enabled: queryEnabled,
    isLoading: query.isLoading,
    isFetching: query.isFetching,
    isError: query.isError,
    error: query.error,
    dataUpdatedAt: query.dataUpdatedAt,
    queryKey,
    refetch,
  };
}

function buildCompactSummary(activity: UseWritingActivityResult): string {
  const lead = activity.items[0];
  if (!lead) return activity.isError ? '更新失败，点击重试' : '';
  if (activity.activeCount > 0) {
    const progress = formatWritingProgress(lead);
    return activity.activeCount > 1
      ? `${activity.activeCount} 篇写作中 · ${progress}`
      : progress;
  }
  if (activity.unreadCount > 0) {
    return activity.unreadCount > 1
      ? `${activity.unreadCount} 篇已写好待查看`
      : `${formatItemTitle(lead)} 已写好`;
  }
  if (activity.unfinishedCount > 0) {
    return `${activity.unfinishedCount} 篇未完成`;
  }
  return `共 ${activity.items.length} 条记录`;
}

export interface WritingActivityEntryProps {
  activity: UseWritingActivityResult;
  open: boolean;
  onToggle: () => void;
}

export const WritingActivityTrigger: React.FC<WritingActivityEntryProps> = ({
  activity,
  open,
  onToggle,
}) => {
  if (activity.unsupported) return null;
  if (activity.items.length === 0 && !open) return null;

  const { badgeCount, activeCount, unreadCount, unfinishedCount } = activity;
  const badgeTone =
    activeCount > 0
      ? 'bg-[var(--accent)] text-[var(--on-accent)]'
      : 'bg-[var(--gold)] text-[var(--bg-root)]';

  const titleText =
    activeCount > 0
      ? `写作记录 · ${activeCount} 篇写作中`
      : unreadCount > 0
        ? `写作记录 · ${unreadCount} 篇已完成未读`
        : unfinishedCount > 0
          ? `写作记录 · ${unfinishedCount} 篇未完成`
          : '写作记录';

  return (
    <button
      type="button"
      data-writing-trigger="1"
      data-testid="writing-activity-toggle"
      title={titleText}
      aria-label="写作记录"
      aria-haspopup="dialog"
      aria-expanded={open}
      onClick={onToggle}
      className={[
        'hidden sm:inline-flex items-center justify-center gap-1.5 h-9 w-9 xl:w-auto xl:px-3 shrink-0 relative rounded-full glass-capsule text-xs transition-colors focus-visible:outline-2 focus-visible:outline-[var(--gold)] cursor-pointer',
        open
          ? 'text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.45)]'
          : 'text-[var(--text-primary)] hover:text-[var(--ink)]',
      ].join(' ')}
    >
      <BookOpen className="w-[16px] h-[16px] shrink-0" />
      <span className="hidden xl:inline font-medium whitespace-nowrap">写作记录</span>
      {activeCount > 0 ? (
        <span className="hidden xl:inline-flex items-center gap-1 text-[11px] text-[var(--ink)] tabular-nums">
          <RefreshCw className="w-3 h-3 animate-spin" />
          {activeCount}
        </span>
      ) : badgeCount > 0 ? (
        <span
          className={[
            'hidden xl:inline-flex items-center justify-center rounded-full min-w-4 px-1 text-[10px] font-semibold leading-4 tabular-nums',
            badgeTone,
          ].join(' ')}
        >
          {badgeCount > 99 ? '99+' : badgeCount}
        </span>
      ) : null}
      {badgeCount > 0 ? (
        <span
          className={[
            'xl:hidden absolute -top-1 -right-1 rounded-full min-w-4 px-1 text-[10px] leading-4 tabular-nums',
            badgeTone,
          ].join(' ')}
        >
          {badgeCount > 99 ? '99+' : badgeCount}
        </span>
      ) : null}
    </button>
  );
};

export const WritingActivityStrip: React.FC<WritingActivityEntryProps> = ({
  activity,
  open,
  onToggle,
}) => {
  if (activity.unsupported) return null;
  if (activity.items.length === 0 && !open) return null;

  const { badgeCount, activeCount } = activity;
  const summary = buildCompactSummary(activity);
  const badgeTone =
    activeCount > 0
      ? 'bg-[var(--accent)] text-[var(--on-accent)]'
      : 'bg-[var(--gold)] text-[var(--bg-root)]';

  return (
    <div className="sm:hidden px-4 pb-2">
      <button
        type="button"
        data-writing-trigger="1"
        data-testid="writing-activity-strip"
        aria-label="打开写作记录"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={onToggle}
        className={[
          'w-full h-9 px-3 rounded-2xl glass-bar edge-light-subtle flex items-center justify-between gap-2 text-xs text-left transition-colors cursor-pointer',
          open ? 'border border-[rgba(var(--ink-rgb),0.45)]' : '',
        ].join(' ')}
      >
        <span className="inline-flex items-center gap-2 min-w-0">
          {activeCount > 0 ? (
            <RefreshCw className="w-3.5 h-3.5 text-[var(--ink)] animate-spin shrink-0" />
          ) : (
            <BookOpen className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
          )}
          <span className="font-medium text-white shrink-0">写作记录</span>
          {summary ? (
            <span className="text-[var(--text-dim)] truncate tabular-nums">{summary}</span>
          ) : null}
        </span>
        <span className="inline-flex items-center gap-1.5 shrink-0">
          {badgeCount > 0 ? (
            <span
              className={[
                'rounded-full min-w-4 px-1.5 text-[10px] font-semibold leading-4 text-center tabular-nums',
                badgeTone,
              ].join(' ')}
            >
              {badgeCount > 99 ? '99+' : badgeCount}
            </span>
          ) : null}
          <ChevronRight className="w-3.5 h-3.5 text-[var(--text-faint)]" />
        </span>
      </button>
    </div>
  );
};

export interface WritingActivityPanelProps {
  activity: UseWritingActivityResult;
  onClose: () => void;
}

export const WritingActivityPanel: React.FC<WritingActivityPanelProps> = ({
  activity,
  onClose,
}) => {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { pushToast } = useApp();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [clearingAll, setClearingAll] = useState(false);

  const unseenTotal = activity.unreadCount + activity.unfinishedCount;

  const handleClearAllUnread = async () => {
    if (clearingAll || unseenTotal <= 0) return;
    setClearingAll(true);
    try {
      const res = await transport.request<{ ok?: boolean; cleared?: number }>('/api/user/writing/seen-all', {
        method: 'POST',
        body: '{}',
      });
      queryClient.setQueryData<WritingActivityQueryData>(activity.queryKey, (old) => {
        if (!old) return old;
        return {
          ...old,
          items: old.items.map((it) => (it.state === 'writing' ? it : { ...it, seen: true })),
        };
      });
      const cleared = typeof res?.cleared === 'number' ? res.cleared : unseenTotal;
      pushToast(cleared > 0 ? `已清理 ${cleared} 条未读写作记录` : '已清理未读写作记录', 'accent');
      void activity.refetch();
    } catch {
      pushToast('清理未读失败，请稍后重试', 'danger');
    } finally {
      setClearingAll(false);
    }
  };

  // 打开面板时仅在数据较久未更新时温和刷新；关闭面板不发起任何请求
  const refreshedOnOpenRef = useRef(false);
  useEffect(() => {
    if (refreshedOnOpenRef.current) return;
    refreshedOnOpenRef.current = true;
    if (activity.unsupported || activity.isFetching) return;
    if (!activity.dataUpdatedAt || Date.now() - activity.dataUpdatedAt > 5000) {
      void activity.refetch();
    }
  }, [activity]);

  useEffect(() => {
    const onPointerDown = (ev: PointerEvent) => {
      const target = ev.target as Element | null;
      if (panelRef.current && target && panelRef.current.contains(target)) return;
      if (target && target.closest('[data-writing-trigger="1"]')) return;
      onClose();
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    return () => document.removeEventListener('pointerdown', onPointerDown, true);
  }, [onClose]);

  const { groups, titleCounts, scopeCounts } = useMemo(() => {
    const tCounts = new Map<string, number>();
    const sCounts = new Map<string, number>();
    const grouped: Record<WritingGroupKey, WritingActivityItem[]> = {
      writing: [],
      unread: [],
      unfinished: [],
      seen: [],
    };
    for (const item of activity.items) {
      grouped[getWritingGroup(item)].push(item);
      const titleKey = formatItemTitle(item);
      tCounts.set(titleKey, (tCounts.get(titleKey) || 0) + 1);
      const scopeKey = `${titleKey}|${item.style}|${item.chapter}`;
      sCounts.set(scopeKey, (sCounts.get(scopeKey) || 0) + 1);
    }
    return { groups: grouped, titleCounts: tCounts, scopeCounts: sCounts };
  }, [activity.items]);

  const handleOpenItem = (item: WritingActivityItem) => {
    onClose();
    navigate('/story/' + item.item_id + '?writing=' + encodeURIComponent(item.ticket));
  };

  if (activity.unsupported) return null;

  return (
    <div
      ref={panelRef}
      role="dialog"
      aria-label="写作记录"
      data-testid="writing-activity-panel"
      className="fixed inset-x-3 top-[104px] sm:inset-x-auto sm:right-4 lg:right-7 sm:top-[62px] sm:w-[368px] max-h-[calc(100dvh-184px)] sm:max-h-[72dvh] rounded-2xl bg-[var(--bg-raised)]/95 backdrop-blur-xl border border-[var(--stroke-hi)] edge-light shadow-2xl z-50 flex flex-col overflow-hidden"
    >
      <div className="px-3.5 py-2.5 border-b border-[var(--stroke)] flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <BookOpen className="w-4 h-4 text-[var(--ink)] shrink-0" />
          <span className="text-xs font-semibold text-white">写作记录</span>
          {activity.items.length > 0 ? (
            <span className="text-[11px] text-[var(--text-faint)] tabular-nums">
              {activity.items.length}
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {unseenTotal > 0 ? (
            <button
              type="button"
              disabled={clearingAll}
              onClick={() => void handleClearAllUnread()}
              title="将所有已完成与未完成的写作记录一键标为已读"
              className="inline-flex items-center gap-1 px-2 py-1 rounded-full border border-[var(--stroke-hi)] bg-white/[0.06] hover:bg-[var(--soft)] hover:text-[var(--ink)] text-[11px] font-medium text-white/90 transition-colors cursor-pointer disabled:opacity-50"
            >
              <CheckCheck className="w-3.5 h-3.5 shrink-0" />
              {clearingAll ? '清理中…' : '一键清未读'}
            </button>
          ) : null}
          <GlassIconButton
            round
            title="刷新写作记录"
            onClick={() => {
              if (!activity.isFetching) void activity.refetch();
            }}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${activity.isFetching ? 'animate-spin' : ''}`} />
          </GlassIconButton>
          <GlassIconButton round title="关闭" onClick={onClose}>
            <X className="w-3.5 h-3.5" />
          </GlassIconButton>
        </div>
      </div>

      <div className="overflow-y-auto p-2 space-y-2.5">
        {activity.isError ? (
          <div
            role="alert"
            className="rounded-xl border border-amber-400/30 bg-amber-400/10 text-amber-200 px-3 py-2.5 text-xs flex items-center justify-between gap-2"
          >
            <span className="inline-flex items-center gap-1.5 min-w-0">
              <AlertCircle className="w-3.5 h-3.5 shrink-0" />
              <span className="leading-snug">暂时无法更新写作记录</span>
            </span>
            <GlassCapsule
              size="sm"
              disabled={activity.isFetching}
              onClick={() => void activity.refetch()}
            >
              刷新
            </GlassCapsule>
          </div>
        ) : null}

        {activity.items.length === 0 && !activity.isError ? (
          <div className="px-3 py-6 text-center text-xs text-[var(--text-dim)]">
            {activity.isLoading ? '正在获取写作记录…' : '当前没有写作记录'}
          </div>
        ) : null}

        {GROUP_ORDER.map((groupKey) => {
          const list = groups[groupKey];
          if (list.length === 0) return null;
          return (
            <section key={groupKey} className="space-y-1">
              <div className="px-2 pt-0.5 text-[10px] font-semibold tracking-wider text-[var(--text-faint)]">
                {GROUP_LABELS[groupKey]}
              </div>
              {list.map((item) => {
                const title = formatItemTitle(item);
                const scopeKey = `${title}|${item.style}|${item.chapter}`;
                const sameTitleMultiple = (titleCounts.get(title) || 0) > 1;
                const sameScopeMultiple = (scopeCounts.get(scopeKey) || 0) > 1;
                const scopeLabel = formatWritingScope(item, sameTitleMultiple);
                const progressText = formatWritingProgress(item);
                const timeText = formatWritingTime(item.updated_at || item.started_at);
                const startedClock = formatClockTime(item.started_at || item.updated_at);
                const ticketTag = shortTicketLabel(item.ticket);
                const showRealBar = item.state === 'writing' && item.total > 0 && item.written > 0;
                const realRatio = showRealBar
                  ? Math.min(100, Math.max(0, Math.round((item.written / item.total) * 100)))
                  : 0;

                const statusPill =
                  item.state === 'writing'
                    ? {
                        label: '写作中',
                        cls: 'bg-[rgba(var(--accent-rgb),0.22)] text-[var(--ink)]',
                      }
                    : item.state === 'ready' && !item.seen
                      ? {
                          label: '未读',
                          cls: 'bg-[var(--gold)] text-[var(--bg-root)] font-semibold',
                        }
                      : item.state === 'failed'
                        ? {
                            label: '未写完',
                            cls: 'bg-amber-400/10 text-amber-200 border border-amber-400/30',
                          }
                        : item.state === 'interrupted'
                          ? {
                              label: '已中断',
                              cls: 'bg-amber-400/10 text-amber-200 border border-amber-400/30',
                            }
                          : {
                              label: '已查看',
                              cls: 'bg-emerald-400/10 text-emerald-200',
                            };

                return (
                  <button
                    key={item.ticket}
                    type="button"
                    onClick={() => handleOpenItem(item)}
                    className="w-full px-3 py-2.5 rounded-xl text-left transition-colors cursor-pointer bg-white/[0.04] hover:bg-white/[0.08] border border-transparent hover:border-[var(--stroke)] space-y-1.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="text-xs font-semibold text-white truncate min-w-0">
                        {title}
                      </div>
                      <span
                        className={[
                          'px-1.5 py-0.5 rounded-md text-[10px] leading-tight shrink-0',
                          statusPill.cls,
                        ].join(' ')}
                      >
                        {statusPill.label}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--text-dim)]">
                      <span>{scopeLabel}</span>
                      {item.number && item.number !== title ? (
                        <span className="text-[var(--text-faint)] tabular-nums">{item.number}</span>
                      ) : null}
                      {sameScopeMultiple ? (
                        <span className="text-[10px] text-[var(--text-faint)] tabular-nums">
                          {startedClock ? `发起 ${startedClock}` : ''}
                          {startedClock && ticketTag ? ' · ' : ''}
                          {ticketTag}
                        </span>
                      ) : null}
                    </div>

                    <div className="flex items-center justify-between gap-2 text-[11px] tabular-nums">
                      <span className="inline-flex items-center gap-1.5 text-white/80 min-w-0 truncate">
                        {item.state === 'writing' ? (
                          <RefreshCw className="w-3 h-3 text-[var(--ink)] animate-spin shrink-0" />
                        ) : item.state === 'ready' ? (
                          <CheckCircle2 className="w-3 h-3 text-emerald-200 shrink-0" />
                        ) : (
                          <AlertCircle className="w-3 h-3 text-amber-200 shrink-0" />
                        )}
                        <span className="truncate">{progressText}</span>
                      </span>
                      {timeText ? (
                        <span
                          title={formatClockTime(item.updated_at || item.started_at)}
                          className="inline-flex items-center gap-1 text-[10px] text-[var(--text-faint)] shrink-0"
                        >
                          <Clock className="w-2.5 h-2.5 shrink-0" />
                          {timeText}
                        </span>
                      ) : null}
                    </div>

                    {showRealBar ? (
                      <div className="h-1 w-full rounded-full bg-white/10 overflow-hidden">
                        <div
                          className="h-full rounded-full bg-[var(--accent)] transition-[width] duration-300"
                          style={{ width: `${realRatio}%` }}
                        />
                      </div>
                    ) : null}
                  </button>
                );
              })}
            </section>
          );
        })}
      </div>
    </div>
  );
};
