import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  Bell,
  BookOpen,
  CheckCheck,
  ChevronLeft,
  ChevronRight,
  FolderOpen,
  Heart,
  Radar,
  RefreshCw,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { isShelfNumber } from '@/api/radarShelf';
import {
  EmptyGlassState,
  GlassCapsule,
  GlassIconButton,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export type ArrivalPeriod = 'unread' | 'today';

export interface ArrivalRow {
  id: number;
  kind: 'ready' | 'follow';
  title: string;
  number: string;
  reason: string;
  status: string;
  at: string;
  read: boolean;
  item_id: number | null;
  source_id: number | null;
  can_want: boolean;
}

export interface ArrivalIncomplete {
  target: string;
  reason: string;
}

export interface ArrivalsResponse {
  unread: number;
  drama_unread?: number;
  today: number;
  next_before: number | null;
  items: ArrivalRow[];
  incomplete: ArrivalIncomplete[];
}

export type ArrivalsEntryVariant = 'hero' | 'bar' | 'radar';

interface ResumeSnapshot {
  accountKey: string;
  pathname: string;
  locationKey: string;
  period: ArrivalPeriod;
  cursorStack: number[];
  scrollTop: number;
  ts: number;
}

const RESUME_STORAGE_KEY = 'avera_arrivals_resume_v1';
const RESUME_TTL_MS = 30 * 60 * 1000;
let memoryResumeSnapshot: ResumeSnapshot | null = null;

const RAW_URI_RE =
  /(?:https?|ftp|file):\/\/\S+|(?:magnet:|ed2k:|thunder:|urn:btih:|xt=urn:btih:)\S*/gi;
const WIN_PATH_RE = /(?:[A-Za-z]:\\|\\\\[^\s\\]+\\)[^\s,，。;；)）]+/g;
const UNIX_PATH_RE =
  /(^|[\s(（:：])\/(?:mnt|volume\d*|home|Users|root|var|etc|tmp|opt|srv|data|media|nas|share|storage)\/[^\s,，。;；)）]+/gi;

function sanitizePublicText(raw: unknown): string {
  const text = String(raw ?? '')
    .replace(RAW_URI_RE, '')
    .replace(WIN_PATH_RE, '')
    .replace(UNIX_PATH_RE, '$1')
    .replace(/\s+/g, ' ')
    .trim();
  return text;
}

function toSafeInt(value: unknown, fallback = 0): number {
  const n = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(n) ? Math.max(0, Math.floor(n)) : fallback;
}

function toNullableId(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const n = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : null;
}

function normalizeArrivalsResponse(raw: unknown): ArrivalsResponse {
  const obj = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
  const rawItems = Array.isArray(obj.items) ? obj.items : [];
  const rawIncomplete = Array.isArray(obj.incomplete) ? obj.incomplete : [];

  const items: ArrivalRow[] = [];
  for (const entry of rawItems) {
    if (!entry || typeof entry !== 'object') continue;
    const r = entry as Record<string, unknown>;
    const id = toNullableId(r.id);
    if (id === null) continue;
    items.push({
      id,
      kind: r.kind === 'ready' ? 'ready' : 'follow',
      title: sanitizePublicText(r.title),
      number: sanitizePublicText(r.number),
      reason: sanitizePublicText(r.reason),
      status: sanitizePublicText(r.status),
      at: typeof r.at === 'string' ? r.at : '',
      read: Boolean(r.read),
      item_id: toNullableId(r.item_id),
      source_id: toNullableId(r.source_id),
      can_want: Boolean(r.can_want),
    });
  }

  const incomplete: ArrivalIncomplete[] = [];
  for (const entry of rawIncomplete) {
    if (!entry || typeof entry !== 'object') continue;
    const inc = entry as Record<string, unknown>;
    const target = sanitizePublicText(inc.target);
    const reason = sanitizePublicText(inc.reason);
    if (!target && !reason) continue;
    incomplete.push({
      target: target || '未命名订阅',
      reason: reason || '尚未完成检查',
    });
  }

  return {
    unread: toSafeInt(obj.unread, 0),
    drama_unread: toSafeInt(obj.drama_unread, 0),
    today: toSafeInt(obj.today, 0),
    next_before: toNullableId(obj.next_before),
    items,
    incomplete,
  };
}

function formatArrivalTime(iso?: string | null): { short: string; full: string } {
  if (!iso) return { short: '', full: '' };
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return { short: '', full: '' };

  const pad = (n: number) => String(n).padStart(2, '0');
  const full = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const now = new Date();
  const diffMin = Math.floor((now.getTime() - d.getTime()) / 60000);

  if (diffMin >= -2 && diffMin < 1) return { short: '刚刚', full };
  if (diffMin >= 1 && diffMin < 60) return { short: `${diffMin} 分钟前`, full };

  const isSameLocalDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  if (isSameLocalDay) {
    return { short: `今天 ${pad(d.getHours())}:${pad(d.getMinutes())}`, full };
  }
  if (d.getFullYear() === now.getFullYear()) {
    return { short: `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`, full };
  }
  return { short: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`, full };
}

function saveResumeSnapshot(snap: ResumeSnapshot): void {
  memoryResumeSnapshot = snap;
  try {
    sessionStorage.setItem(RESUME_STORAGE_KEY, JSON.stringify(snap));
  } catch {
    // ignore storage restriction
  }
}

function clearResumeSnapshot(): void {
  memoryResumeSnapshot = null;
  try {
    sessionStorage.removeItem(RESUME_STORAGE_KEY);
  } catch {
    // ignore
  }
}

function consumeResumeSnapshot(
  accountKey: string,
  pathname: string,
  locationKey: string,
): ResumeSnapshot | null {
  let snap: ResumeSnapshot | null = memoryResumeSnapshot;
  if (!snap) {
    try {
      const raw = sessionStorage.getItem(RESUME_STORAGE_KEY);
      if (raw) snap = JSON.parse(raw) as ResumeSnapshot;
    } catch {
      snap = null;
    }
  }
  if (!snap) return null;
  if (Date.now() - snap.ts > RESUME_TTL_MS) {
    clearResumeSnapshot();
    return null;
  }
  if (
    snap.accountKey !== accountKey ||
    snap.pathname !== pathname ||
    snap.locationKey !== locationKey
  ) {
    return null;
  }
  clearResumeSnapshot();
  return snap;
}

export async function fetchArrivals(
  period: ArrivalPeriod = 'unread',
  before = 0,
): Promise<ArrivalsResponse> {
  const offsetMin = -new Date().getTimezoneOffset();
  const safeBefore = Number.isFinite(before) && before > 0 ? Math.floor(before) : 0;
  const url =
    `/api/v1/discovery/updates?period=${encodeURIComponent(period)}` +
    `&offset_min=${encodeURIComponent(String(offsetMin))}` +
    `&before=${encodeURIComponent(String(safeBefore))}`;
  const raw = await transport.request<Partial<ArrivalsResponse>>(url);
  return normalizeArrivalsResponse(raw);
}

export async function markArrivalsSeen(ids: number[]): Promise<{ confirmed: number }> {
  return transport.request<{ confirmed: number }>('/api/v1/discovery/updates/seen', {
    method: 'POST',
    body: JSON.stringify({ ids }),
  });
}

export async function wantArrivalItem(id: number): Promise<unknown> {
  return transport.request<unknown>(
    `/api/v1/discovery/updates/${encodeURIComponent(String(id))}/want`,
    {
      method: 'POST',
      body: JSON.stringify({}),
    },
  );
}

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const nodes = container.querySelectorAll<HTMLElement>(
    'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
  );
  return Array.from(nodes).filter((el) => el.offsetParent !== null);
}

export const ArrivalsEntry: React.FC<{ variant: ArrivalsEntryVariant }> = ({ variant }) => {
  const navigate = useNavigate();
  const location = useLocation();
  const navType = useNavigationType();
  const qc = useQueryClient();
  const { authUser, connected, bossMode, pushToast } = useApp();
  const titleId = useId();

  const demoMode = transport.isDemoMode();
  const accountKey = authUser ? getAccountSessionKey(authUser, transport.getConfig()) : '';
  const available = Boolean(connected && accountKey && !demoMode && !bossMode);

  const [open, setOpen] = useState(false);
  const [period, setPeriod] = useState<ArrivalPeriod>('unread');
  const [cursorStack, setCursorStack] = useState<number[]>([0]);
  const [markingSeen, setMarkingSeen] = useState(false);
  const [wantingId, setWantingId] = useState<number | null>(null);

  const prevAccountRef = useRef<string>(accountKey);
  const opEpochRef = useRef<number>(0);
  const seenBusyRef = useRef<boolean>(false);
  const wantBusyRef = useRef<boolean>(false);
  const drawerPanelRef = useRef<HTMLDivElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const navigatingOutRef = useRef<boolean>(false);
  const pendingScrollTopRef = useRef<number | null>(null);

  const currentBefore = cursorStack[cursorStack.length - 1] ?? 0;
  const pageNum = cursorStack.length;

  // 轻入口摘要与离开期间首页共享同一查询键，避免重复请求。
  const summaryQuery = useQuery({
    queryKey: ['discovery-updates', accountKey, 'unread', 0],
    queryFn: () => fetchArrivals('unread', 0),
    enabled: available,
    staleTime: 20_000,
    refetchOnWindowFocus: true,
    refetchInterval: open ? false : 120_000,
    retry: false,
  });

  const drawerQuery = useQuery({
    queryKey: ['discovery-updates', accountKey, period, currentBefore],
    queryFn: () => fetchArrivals(period, currentBefore),
    enabled: available && open,
    staleTime: 10_000,
    retry: false,
  });

  // 切号时立即清空本地状态、废止在途回调并隔离结果，防止串号。
  useEffect(() => {
    if (prevAccountRef.current === accountKey) return;
    prevAccountRef.current = accountKey;
    opEpochRef.current += 1;
    seenBusyRef.current = false;
    wantBusyRef.current = false;
    pendingScrollTopRef.current = null;
    clearResumeSnapshot();
    setOpen(false);
    setPeriod('unread');
    setCursorStack([0]);
    setMarkingSeen(false);
    setWantingId(null);
  }, [accountKey]);

  useEffect(() => {
    return () => {
      opEpochRef.current += 1;
      seenBusyRef.current = false;
      wantBusyRef.current = false;
    };
  }, []);

  // 从详情页返回（POP 且同历史记录项、同账号）时恢复抽屉位置，不污染常规首页访问。
  useEffect(() => {
    if (!available || navType !== 'POP') return;
    const snap = consumeResumeSnapshot(accountKey, location.pathname, location.key);
    if (!snap) return;
    const restoredStack =
      Array.isArray(snap.cursorStack) && snap.cursorStack.length > 0 && snap.cursorStack[0] === 0
        ? snap.cursorStack
        : [0];
    setPeriod(snap.period === 'today' ? 'today' : 'unread');
    setCursorStack(restoredStack);
    pendingScrollTopRef.current = Number.isFinite(snap.scrollTop) ? Math.max(0, snap.scrollTop) : 0;
    setOpen(true);
  }, [accountKey, available, location.key, location.pathname, navType]);

  useEffect(() => {
    if (!available) { setOpen(false); opEpochRef.current += 1; }
  }, [available]);

  const activeData = drawerQuery.data ?? (period === 'unread' && currentBefore === 0 ? summaryQuery.data : undefined);
  const countSource = drawerQuery.data ?? summaryQuery.data;
  const dramaCount = countSource?.drama_unread ?? 0;
  const unreadCount = (countSource?.unread ?? 0) + dramaCount;
  const todayCount = countSource?.today ?? 0;
  const incompleteList = activeData?.incomplete ?? countSource?.incomplete ?? [];
  const items = activeData?.items ?? [];

  // 恢复抽屉滚动位置。
  useEffect(() => {
    if (!open || !drawerQuery.isSuccess || pendingScrollTopRef.current === null) return;
    const el = listRef.current;
    if (!el) return;
    el.scrollTop = pendingScrollTopRef.current;
    pendingScrollTopRef.current = null;
  }, [open, drawerQuery.isSuccess, items.length]);

  const closeDrawer = useCallback(() => {
    setOpen(false);
    clearResumeSnapshot();
  }, []);

  // 抽屉打开时锁定背景滚动、托管焦点、监听 Esc 与焦点循环。
  useEffect(() => {
    if (!open) return;
    navigatingOutRef.current = false;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const rafId = window.requestAnimationFrame(() => {
      drawerPanelRef.current?.focus();
    });

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        closeDrawer();
        return;
      }
      if (e.key === 'Tab' && drawerPanelRef.current) {
        const focusables = getFocusableElements(drawerPanelRef.current);
        if (focusables.length === 0) {
          e.preventDefault();
          drawerPanelRef.current.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (e.shiftKey) {
          if (active === first || !drawerPanelRef.current.contains(active)) {
            e.preventDefault();
            last.focus();
          }
        } else if (active === last || !drawerPanelRef.current.contains(active)) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      window.cancelAnimationFrame(rafId);
      window.removeEventListener('keydown', onKeyDown, true);
      document.body.style.overflow = prevOverflow;
      if (!navigatingOutRef.current && previousFocusRef.current?.isConnected) {
        previousFocusRef.current.focus();
      }
    };
  }, [open, closeDrawer]);

  const pageUnreadIds = useMemo(
    () => items.filter((row) => !row.read).map((row) => row.id),
    [items],
  );
  const nextBefore =
    activeData?.next_before != null &&
    activeData.next_before > 0 &&
    activeData.next_before !== currentBefore
      ? activeData.next_before
      : null;
  const hasPrev = cursorStack.length > 1;
  const hasNext = nextBefore !== null;
  const actionBusy = markingSeen || wantingId !== null;
  const isRefreshing = drawerQuery.isFetching;

  const openDrawer = () => {
    const initialPeriod: ArrivalPeriod =
      !demoMode && countSource && unreadCount === 0 && countSource.today > 0
        ? 'today'
        : 'unread';
    setPeriod(initialPeriod);
    setCursorStack([0]);
    setOpen(true);
    if (!demoMode) {
      void qc.invalidateQueries({ queryKey: ['discovery-updates', accountKey] });
    }
  };

  const switchPeriod = (next: ArrivalPeriod) => {
    if (period === next || actionBusy) return;
    opEpochRef.current += 1;
    setPeriod(next);
    setCursorStack([0]);
    listRef.current?.scrollTo({ top: 0 });
  };

  const handleRefresh = () => {
    if (demoMode || isRefreshing || actionBusy) return;
    setCursorStack([0]);
    listRef.current?.scrollTo({ top: 0 });
    void qc.invalidateQueries({ queryKey: ['discovery-updates', accountKey] });
  };

  const handlePrevPage = () => {
    if (!hasPrev || isRefreshing || actionBusy) return;
    setCursorStack((prev) => (prev.length > 1 ? prev.slice(0, -1) : [0]));
    listRef.current?.scrollTo({ top: 0 });
  };

  const handleNextPage = () => {
    if (!hasNext || nextBefore === null || isRefreshing || actionBusy) return;
    setCursorStack((prev) => [...prev, nextBefore]);
    listRef.current?.scrollTo({ top: 0 });
  };

  const handleMarkPageSeen = async (only?: number) => {
    if (
      demoMode ||
      seenBusyRef.current ||
      actionBusy ||
      isRefreshing ||
      drawerQuery.isError ||
      pageUnreadIds.length === 0
    ) {
      return;
    }
    const idsToMark = only ? pageUnreadIds.filter((id) => id === only) : [...pageUnreadIds];
    if (!idsToMark.length) return;
    const reqEpoch = opEpochRef.current;
    const reqAccount = accountKey;
    const reqPeriod = period;
    seenBusyRef.current = true;
    setMarkingSeen(true);
    try {
      const result = await markArrivalsSeen(idsToMark);
      if (opEpochRef.current !== reqEpoch || prevAccountRef.current !== reqAccount) return;
      pushToast(result.confirmed === idsToMark.length ? (only ? '已标记为已读' : `本页 ${result.confirmed} 条已读`) : '动态已有变化，已为你刷新', 'accent');
      // 离开期间（未读流）标记后会移除当前页条目，重置分页游标避免停留在失效页。
      if (reqPeriod === 'unread' && (!only || pageUnreadIds.length <= 1)) {
        setCursorStack([0]);
        listRef.current?.scrollTo({ top: 0 });
      }
      await qc.invalidateQueries({ queryKey: ['discovery-updates', reqAccount] });
    } catch {
      if (opEpochRef.current === reqEpoch && prevAccountRef.current === reqAccount) {
        pushToast('标记已读失败，请稍后重试', 'danger');
      }
    } finally {
      if (prevAccountRef.current === reqAccount) {
        seenBusyRef.current = false;
        setMarkingSeen(false);
      }
    }
  };

  const handleWant = async (row: ArrivalRow) => {
    if (demoMode || !row.can_want || wantBusyRef.current || actionBusy) return;
    const reqEpoch = opEpochRef.current;
    const reqAccount = accountKey;
    wantBusyRef.current = true;
    setWantingId(row.id);
    try {
      await wantArrivalItem(row.id);
      if (opEpochRef.current !== reqEpoch || prevAccountRef.current !== reqAccount) return;
      const label = row.number || row.title || '该作品';
      pushToast(`${label} 已加入想看，可在订阅池跟进`, 'accent');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['discovery-updates', reqAccount] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-items'] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-channels'] }),
        qc.invalidateQueries({ queryKey: ['radar', 'feed'] }),
      ]);
    } catch {
      if (opEpochRef.current === reqEpoch && prevAccountRef.current === reqAccount) {
        pushToast('加入想看失败，请稍后重试', 'danger');
      }
    } finally {
      if (prevAccountRef.current === reqAccount) {
        wantBusyRef.current = false;
        setWantingId(null);
      }
    }
  };

  const handleOpenItemFiles = (itemId: number, source: number | null) => {
    navigatingOutRef.current = true;
    saveResumeSnapshot({
      accountKey,
      pathname: location.pathname,
      locationKey: location.key,
      period,
      cursorStack,
      scrollTop: listRef.current?.scrollTop ?? 0,
      ts: Date.now(),
    });
    setOpen(false);
    navigate(`/item/${itemId}?tab=files${source ? '&arrival=' + source : ''}`);
  };

  const handleOpenShelfDetail = (number: string) => {
    const cleaned = number.trim();
    if (!available || demoMode || !cleaned || !isShelfNumber(cleaned)) return;
    navigatingOutRef.current = true;
    saveResumeSnapshot({
      accountKey,
      pathname: location.pathname,
      locationKey: location.key,
      period,
      cursorStack,
      scrollTop: listRef.current?.scrollTop ?? 0,
      ts: Date.now(),
    });
    setOpen(false);
    navigate(`/radar/shelf?number=${encodeURIComponent(cleaned)}`);
  };

  const handleGoRadar = () => {
    navigatingOutRef.current = true;
    clearResumeSnapshot();
    setOpen(false);
    if (location.pathname !== '/radar') {
      navigate('/radar');
    }
  };

  const hasSignal =
    !demoMode &&
    Boolean(countSource) &&
    (unreadCount > 0 || todayCount > 0 || incompleteList.length > 0);

  // 首页轻入口文案：不暴露作品标题/番号/图片，且绝不把未查完计入新片。
  const homeTriggerCopy = useMemo(() => {
    const incCount = incompleteList.length;
    if (dramaCount > 0 && unreadCount === dramaCount) {
      return { compact: `短剧 ${dramaCount}`, full: `${dramaCount} 部短剧有新集` };
    }
    if (unreadCount > 0) {
      return {
        compact: `动态 ${unreadCount}`,
        full: incCount > 0 ? `离开期间 ${unreadCount} 条新动态 · ${incCount} 项未查完` : `离开期间 ${unreadCount} 条新动态`,
      };
    }
    if (todayCount > 0) {
      return {
        compact: `今日 ${todayCount}`,
        full: incCount > 0 ? `今天 ${todayCount} 条动态 · ${incCount} 项未查完` : `今天 ${todayCount} 条动态`,
      };
    }
    return {
      compact: `未查完 ${incCount}`,
      full: `${incCount} 项追更未查完`,
    };
  }, [unreadCount, todayCount, incompleteList.length, dramaCount]);

  let triggerNode: React.ReactNode = null;
  if (variant === 'radar') {
    triggerNode = (
      <GlassCapsule
        size="sm"
        active={open}
        edgeLight={unreadCount > 0}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={
          unreadCount > 0
            ? `离开期间有 ${unreadCount} 条未读动态`
            : incompleteList.length > 0
              ? `有 ${incompleteList.length} 项未查完`
              : todayCount > 0
                ? `今天共有 ${todayCount} 条动态`
                : '查看离开期间与今日动态'
        }
        onClick={openDrawer}
      >
        <Bell className={`size-3.5 ${unreadCount > 0 ? 'text-[var(--ink)]' : ''}`} />
        <span>动态</span>
        {!demoMode && unreadCount > 0 ? (
          <span className="rounded-full bg-[var(--accent)] px-1.5 text-[11px] font-semibold leading-4 text-[var(--on-accent)] tabular-nums">
            {unreadCount}
          </span>
        ) : !demoMode && incompleteList.length > 0 ? (
          <span className="rounded-full bg-[var(--gold)]/20 px-1.5 text-[11px] leading-4 text-[var(--gold)] tabular-nums">
            未查完 {incompleteList.length}
          </span>
        ) : !demoMode && todayCount > 0 ? (
          <span className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] leading-4 text-[var(--text-dim)] tabular-nums">
            今日 {todayCount}
          </span>
        ) : null}
      </GlassCapsule>
    );
  } else if (!demoMode) {
    const capsule = (
      <GlassCapsule
        size="sm"
        active={open}
        edgeLight={unreadCount > 0}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={hasSignal ? homeTriggerCopy.full : '查看个人动态'}
        onClick={openDrawer}
        className={
          variant === 'hero'
            ? 'max-w-full bg-[var(--bg-root)]/60 backdrop-blur-md max-sm:!px-2 max-sm:!gap-1'
            : 'max-w-full'
        }
      >
        <span className="relative flex size-3.5 shrink-0 items-center justify-center">
          <Bell className={`size-3.5 ${unreadCount > 0 ? 'text-[var(--ink)]' : 'text-[var(--text-secondary)]'}`} />
          {unreadCount > 0 ? (
            <span
              aria-hidden="true"
              className="absolute -right-0.5 -top-0.5 size-1.5 rounded-full bg-[var(--accent)]"
            />
          ) : null}
        </span>
        <span className="truncate">今日动态</span>
        {hasSignal && (
          <span className="shrink-0 rounded-full bg-[var(--soft)] px-1.5 text-[11px] text-[var(--ink)] tabular-nums">
            {unreadCount > 0 ? `${unreadCount} 未读` : todayCount > 0 ? todayCount : '待重试'}
          </span>
        )}
        <ChevronRight className="size-3.5 shrink-0 opacity-75" />
      </GlassCapsule>
    );

    triggerNode =
      variant === 'hero' ? (
        <div className="mr-auto min-w-0 max-w-full sm:max-w-md">
          {capsule}
        </div>
      ) : (
        <div className="relative z-10 flex items-center -mb-5">{capsule}</div>
      );
  }

  const drawerPortal =
    available && open && typeof document !== 'undefined'
      ? createPortal(
          <div
            className="fixed inset-0 z-[60] flex items-end justify-end bg-[var(--bg-root)]/70 backdrop-blur-sm sm:items-stretch"
            onClick={closeDrawer}
          >
            <div
              ref={drawerPanelRef}
              role="dialog"
              aria-modal="true"
              aria-labelledby={titleId}
              tabIndex={-1}
              onClick={(e) => e.stopPropagation()}
              className="glass-bar edge-light flex h-[88dvh] w-full flex-col overflow-hidden rounded-t-3xl border-t border-[var(--stroke-hi)] bg-[var(--bg-root)]/95 text-[var(--text-primary)] shadow-2xl outline-none sm:h-full sm:max-w-[460px] sm:rounded-l-3xl sm:rounded-tr-none sm:border-l sm:border-t-0"
            >
              {/* 顶部标题栏 + 模式切换 */}
              <div className="shrink-0 space-y-3 border-b border-[var(--stroke)] px-4 pb-3.5 pt-4 sm:px-5">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h2 id={titleId} className="flex items-center gap-2 text-base font-bold tracking-tight">
                      <Bell className="size-4 shrink-0 text-[var(--ink)]" />
                      <span>个人动态</span>
                    </h2>
                    <p className="mt-0.5 text-xs text-[var(--text-dim)]">
                      {period === 'unread'
                        ? '仅你标记过的动态会移出未读'
                        : '按本地日期汇总今天的全部动态（含已读）'}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {!demoMode ? (
                      <GlassIconButton
                        round
                        title="刷新动态"
                        aria-label="刷新动态"
                        disabled={isRefreshing || actionBusy}
                        onClick={handleRefresh}
                      >
                        <RefreshCw className={`size-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
                      </GlassIconButton>
                    ) : null}
                    <GlassIconButton
                      round
                      title="关闭"
                      aria-label="关闭个人动态"
                      onClick={closeDrawer}
                    >
                      <X className="size-4" />
                    </GlassIconButton>
                  </div>
                </div>

                {!demoMode ? (
                  <div
                    role="group"
                    aria-label="动态范围"
                    className="glass-bar edge-light-subtle inline-flex max-w-full items-center gap-1 rounded-full p-1"
                  >
                    <GlassCapsule
                      size="sm"
                      active={period === 'unread'}
                      disabled={actionBusy}
                      aria-pressed={period === 'unread'}
                      onClick={() => switchPeriod('unread')}
                    >
                      <span>离开期间</span>
                      {countSource ? (
                        <span className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] tabular-nums">
                          {unreadCount}
                        </span>
                      ) : null}
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      active={period === 'today'}
                      disabled={actionBusy}
                      aria-pressed={period === 'today'}
                      onClick={() => switchPeriod('today')}
                    >
                      <span>今天</span>
                      {countSource ? (
                        <span className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] tabular-nums">
                          {todayCount}
                        </span>
                      ) : null}
                    </GlassCapsule>
                  </div>
                ) : null}
              </div>

              {/* 主体滚动区 */}
              <div
                ref={listRef}
                className="min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain px-4 py-4 sm:px-5"
              >
                {demoMode ? (
                  <EmptyGlassState
                    icon={<Bell className="size-6" />}
                    title="演示模式暂不拉取个人动态"
                    desc="连接 AVera 服务器后，可在此查看离开期间的新变化与今天记录。"
                  />
                ) : drawerQuery.isLoading && !activeData ? (
                  <div className="space-y-3" aria-label="正在加载动态">
                    {Array.from({ length: 4 }).map((_, idx) => (
                      <SkeletonBlock key={idx} className="h-24 w-full rounded-2xl" />
                    ))}
                  </div>
                ) : drawerQuery.isError && !activeData ? (
                  <EmptyGlassState
                    icon={<AlertCircle className="size-6" />}
                    title="动态暂时读取失败"
                    desc="请检查与服务器的连接状态后点击重试"
                    action={
                      <PrimaryCta size="sm" onClick={() => void drawerQuery.refetch()}>
                        重新加载
                      </PrimaryCta>
                    }
                  />
                ) : (
                  <>
                    {drawerQuery.isError ? (
                      <div
                        role="alert"
                        className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--danger)]/30 bg-[var(--danger)]/10 px-3 py-2.5 text-xs text-[var(--danger)]"
                      >
                        <span>刷新失败，当前显示上次结果</span>
                        <GlassCapsule size="sm" onClick={() => void drawerQuery.refetch()}>
                          重试
                        </GlassCapsule>
                      </div>
                    ) : null}

                    {/* 未查完单独列出，不计入新片数量 */}
                    {incompleteList.length > 0 ? (
                      <section
                        aria-label="未查完的追更项"
                        className="space-y-2 rounded-2xl border border-[var(--gold)]/30 bg-[var(--gold)]/10 p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 font-semibold text-[var(--gold)]">
                            <AlertCircle className="size-3.5 shrink-0" />
                            <span>未查完（{incompleteList.length} 项 · 未计入新片）</span>
                          </div>
                          <button
                            type="button"
                            onClick={handleGoRadar}
                            className="inline-flex shrink-0 cursor-pointer items-center gap-0.5 font-medium text-[var(--ink)] hover:underline"
                          >
                            去订阅页查看 <ChevronRight className="size-3" />
                          </button>
                        </div>
                        <ul className="space-y-1.5">
                          {incompleteList.map((inc, idx) => (
                            <li
                              key={`${inc.target}-${idx}`}
                              className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 rounded-xl bg-[var(--bg-root)]/45 px-2.5 py-1.5"
                            >
                              <strong className="max-w-full truncate font-medium text-[var(--text-primary)]">
                                {inc.target}
                              </strong>
                              <span className="min-w-0 break-words text-[11px] text-[var(--text-dim)]">
                                {inc.reason}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </section>
                    ) : null}

                    {period === 'unread' && pageNum === 1 && dramaCount > 0 && (
                      <button type="button" data-testid="drama-arrival" disabled={actionBusy} onClick={() => {
                        navigatingOutRef.current = true;
                        clearResumeSnapshot();
                        setOpen(false);
                        navigate('/discover?tab=dramas&series=following');
                      }} className="flex w-full items-center justify-between gap-2 rounded-2xl border border-[var(--stroke-hi)] bg-[var(--soft)] p-4 text-left text-sm">
                        <span>{dramaCount} 部短剧有新集</span>
                        <span className="text-[var(--ink)]">查看追更 →</span>
                      </button>
                    )}
                    {items.length === 0 && !(period === 'unread' && pageNum === 1 && dramaCount > 0) ? (
                      pageNum > 1 ? (
                        <EmptyGlassState
                          icon={<Bell className="size-6" />}
                          title="当前页已无更多记录"
                          desc="刚确认的内容可能已改变分页位置，可回到第一页继续查看。"
                          action={
                            <GlassCapsule
                              size="sm"
                              onClick={() => {
                                setCursorStack([0]);
                                listRef.current?.scrollTo({ top: 0 });
                              }}
                            >
                              回到第一页
                            </GlassCapsule>
                          }
                        />
                      ) : period === 'unread' ? (
                        <EmptyGlassState
                          icon={<CheckCheck className="size-6" />}
                          title={
                            incompleteList.length > 0
                              ? '离开期间暂无新的未读片目'
                              : todayCount > 0
                                ? '离开期间的变化都已确认'
                                : '暂无新的个人动态'
                          }
                          desc={
                            incompleteList.length > 0
                              ? '上方未查完的追更项不计入新片，可前往订阅页重试。'
                              : todayCount > 0
                                ? `今天共有 ${todayCount} 条动态，可切到「今天」随时回看。`
                                : '片库新到位或追更命中时，会在这里按账号汇总。'
                          }
                          action={
                            todayCount > 0 ? (
                              <GlassCapsule size="sm" onClick={() => switchPeriod('today')}>
                                查看今天（{todayCount}）
                              </GlassCapsule>
                            ) : incompleteList.length > 0 ? (
                              <GlassCapsule size="sm" onClick={handleGoRadar}>
                                <Radar className="size-3.5" /> 去订阅页查看
                              </GlassCapsule>
                            ) : undefined
                          }
                        />
                      ) : (
                        <EmptyGlassState
                          icon={<Bell className="size-6" />}
                          title="今天暂无个人动态"
                          desc={
                            unreadCount > 0
                              ? `离开期间还有 ${unreadCount} 条更早的未读变化，可切到「离开期间」查看。`
                              : '今天有库内版本变化或追更命中时，会按本地日期记录在这里。'
                          }
                          action={
                            unreadCount > 0 ? (
                              <GlassCapsule size="sm" onClick={() => switchPeriod('unread')}>
                                查看离开期间（{unreadCount}）
                              </GlassCapsule>
                            ) : undefined
                          }
                        />
                      )
                    ) : (
                      <ul className={`space-y-2.5 ${isRefreshing ? 'opacity-80 transition-opacity' : ''}`}>
                        {items.map((row) => {
                          const resolvedItemId = row.item_id !== null && row.item_id > 0 ? row.item_id : 0;
                          const hasItemFile = resolvedItemId > 0;
                          const timeInfo = formatArrivalTime(row.at);
                          const displayTitle = row.title || row.number || '未命名条目';
                          const showSeparateNumber = Boolean(row.number && row.number !== displayTitle);
                          const isRowWanting = wantingId === row.id;
                          const shelfNumber = String(row.number || '').trim();
                          const canViewShelf =
                            available &&
                            !demoMode &&
                            row.kind === 'follow' &&
                            !hasItemFile &&
                            Boolean(shelfNumber) &&
                            isShelfNumber(shelfNumber);

                          return (
                            <li
                              key={row.id}
                              className={`rounded-2xl border p-3.5 transition-colors ${
                                row.read
                                  ? 'border-[var(--stroke)] bg-[var(--card)]/55'
                                  : 'border-[var(--stroke-hi)] bg-[var(--card)]/90'
                              }`}
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                                <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                                  {!row.read ? (
                                    <span
                                      aria-label="未读"
                                      className="size-2 shrink-0 rounded-full bg-[var(--accent)]"
                                    />
                                  ) : null}
                                  <span
                                    className={`rounded-full px-2 py-0.5 font-medium ${
                                      row.kind === 'ready'
                                        ? 'bg-[var(--soft)] text-[var(--ink)]'
                                        : 'bg-[var(--stroke)] text-[var(--text-secondary)]'
                                    }`}
                                  >
                                    {row.kind === 'ready' ? '片库更新' : '追更动态'}
                                  </span>
                                  {row.status ? (
                                    <span className="max-w-44 truncate rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2 py-0.5 text-[var(--text-primary)]">
                                      {row.status}
                                    </span>
                                  ) : null}
                                  {row.read ? (
                                    <span className="rounded-full bg-[var(--stroke)] px-1.5 py-0.5 text-[10px] text-[var(--text-dim)]">
                                      已读
                                    </span>
                                  ) : (
                                    <button type="button" className="inline-flex items-center gap-1 rounded-full bg-[var(--soft)] text-[var(--ink)] px-2 py-1 hover:underline cursor-pointer disabled:opacity-50"
                                      disabled={actionBusy || isRefreshing || drawerQuery.isError}
                                      onClick={() => void handleMarkPageSeen(row.id)}>
                                      <CheckCheck className="size-3.5" />标记已读
                                    </button>
                                  )}
                                </div>
                                {timeInfo.short ? (
                                  <time
                                    dateTime={row.at}
                                    title={timeInfo.full}
                                    className="shrink-0 text-[11px] text-[var(--text-dim)] tabular-nums"
                                  >
                                    {timeInfo.short}
                                  </time>
                                ) : null}
                              </div>

                              <div className="mt-2 space-y-1">
                                {showSeparateNumber ? (
                                  <div className="font-mono text-xs font-bold tracking-wide text-[var(--ink)]">
                                    {row.number}
                                  </div>
                                ) : null}
                                <h3 className="line-clamp-2 break-words text-sm font-semibold leading-5 text-[var(--text-primary)]">
                                  {displayTitle}
                                </h3>
                                {row.reason ? (
                                  <p className="break-words text-xs leading-relaxed text-[var(--text-dim)]">
                                    {row.reason}
                                  </p>
                                ) : null}
                              </div>

                              <div className="mt-3 flex flex-wrap items-center gap-2">
                                {hasItemFile ? (
                                  <PrimaryCta
                                    size="sm"
                                    disabled={actionBusy}
                                    onClick={() => handleOpenItemFiles(resolvedItemId, row.source_id)}
                                  >
                                    <FolderOpen className="size-3.5" /> 查看文件
                                  </PrimaryCta>
                                ) : null}
                                {row.can_want ? (
                                  hasItemFile ? (
                                    <GlassCapsule
                                      size="sm"
                                      disabled={actionBusy || isRefreshing}
                                      onClick={() => void handleWant(row)}
                                    >
                                      <Heart className="size-3.5" />
                                      {isRowWanting ? '提交中…' : '想看'}
                                    </GlassCapsule>
                                  ) : (
                                    <PrimaryCta
                                      size="sm"
                                      disabled={actionBusy || isRefreshing}
                                      onClick={() => void handleWant(row)}
                                    >
                                      <Heart className="size-3.5" />
                                      {isRowWanting ? '提交中…' : '想看'}
                                    </PrimaryCta>
                                  )
                                ) : null}
                                {canViewShelf ? (
                                  <GlassCapsule
                                    size="sm"
                                    disabled={actionBusy}
                                    onClick={() => handleOpenShelfDetail(shelfNumber)}
                                  >
                                    <BookOpen className="size-3.5" /> 看资料
                                  </GlassCapsule>
                                ) : null}
                                {!hasItemFile ? (
                                  <GlassCapsule
                                    size="sm"
                                    dim
                                    disabled={actionBusy}
                                    onClick={handleGoRadar}
                                  >
                                    <Radar className="size-3.5" /> 去订阅池查看
                                  </GlassCapsule>
                                ) : null}
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </>
                )}
              </div>

              {/* 底部显式确认 + 分页栏 */}
              {!demoMode && activeData ? (
                <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--stroke)] bg-[var(--bg-root)]/70 px-4 py-3 sm:px-5">
                  <GlassCapsule
                    size="sm"
                    active={pageUnreadIds.length > 0}
                    disabled={
                      pageUnreadIds.length === 0 ||
                      actionBusy ||
                      isRefreshing ||
                      drawerQuery.isError
                    }
                    onClick={() => void handleMarkPageSeen()}
                  >
                    <CheckCheck className="size-3.5" />
                    {markingSeen
                      ? '标记中…'
                      : pageUnreadIds.length > 0
                        ? `标记本页已读 (${pageUnreadIds.length})`
                        : '标记本页已读'}
                  </GlassCapsule>

                  <div className="flex items-center gap-1.5">
                    <GlassCapsule
                      size="sm"
                      disabled={!hasPrev || isRefreshing || actionBusy}
                      onClick={handlePrevPage}
                    >
                      <ChevronLeft className="size-3.5" /> 上一页
                    </GlassCapsule>
                    <span className="px-1.5 text-xs text-[var(--text-dim)] tabular-nums">
                      第 {pageNum} 页
                    </span>
                    <GlassCapsule
                      size="sm"
                      disabled={!hasNext || isRefreshing || actionBusy}
                      onClick={handleNextPage}
                    >
                      下一页 <ChevronRight className="size-3.5" />
                    </GlassCapsule>
                  </div>
                </div>
              ) : null}
            </div>
          </div>,
          document.body,
        )
      : null;

  return (
    <>
      {available ? triggerNode : null}
      {drawerPortal}
    </>
  );
};
