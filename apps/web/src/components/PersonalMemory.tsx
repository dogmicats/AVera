import { MemoryImage } from './MemoryImage';
import { transport, TransportError } from '@/adapters/transport';
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { Bookmark, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Heart, Loader2, Play, Search, Star, X } from 'lucide-react';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import {
  fetchWorkMemories, fetchWorkMemory, formatMemoryDate, formatMemoryMs, hasWorkMemory,
  mapPlayFailureReason, momentKey, PERSONAL_MEMORY_PAGE_SIZE, personalMemoryItemKey, personalMemoryListKey,
  saveBookmark, verifyMemoryPlay, type MemoryMoment, type MemoryMomentKind, type MemoryMomentStatus,
  type SaveBookmarkPayload, type SaveBookmarkResult, type WorkMemory, type WorkMemoryMatchKind,
} from '@/api/personalMemory';

export interface PersonalMemoryProps { itemId: number; onLists?: () => void; onNotes?: () => void; onHighlights?: () => void; initialOpen?: boolean }

const CARD = 'rounded-2xl border border-[var(--stroke)] bg-[var(--card)] backdrop-blur-md text-[var(--text-primary)]';
const CHIP = 'inline-flex items-center gap-1 rounded-full border border-[var(--stroke)] bg-[color-mix(in_srgb,var(--text-primary)_7%,transparent)] px-2 py-0.5 text-[11px]';
const FOCUS = 'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--text-primary)]';
const LINK = `text-xs text-[var(--text-dim)] hover:text-[var(--text-primary)] px-2 py-1 rounded-lg hover:bg-[color-mix(in_srgb,var(--text-primary)_8%,transparent)] transition-colors ${FOCUS}`;
const BTN_PAGE = `inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-[var(--stroke)] disabled:opacity-40 ${FOCUS}`;
const STATUS_TEXT: Record<MemoryMomentStatus, string> = { matched: '回到这一幕', offline: '原文件离线', unknown: '版本不明', changed: '原版已变' };
const MOMENT_KIND_LABEL: Record<MemoryMomentKind, string> = { pick: '截帧', annotation: '批注', segment: '片段', chapter: '章节' };
const MATCH_KIND_LABEL: Record<WorkMemoryMatchKind, string> = {
  comment: '作品评价',
  list: '作品清单',
  annotation: '时点批注',
  chapter: '章节',
  segment: '片段',
};

function normCompare(text?: string): string {
  return (text ?? '').trim().replace(/\s+/g, ' ').toLocaleLowerCase();
}

function momentDisplaysText(moment: MemoryMoment, target: string): boolean {
  const needle = normCompare(target);
  if (!needle) return false;
  const matched = normCompare(moment.matched_text);
  const body = normCompare(moment.body);
  return Boolean(
    (matched && (matched === needle || matched.includes(needle) || needle.includes(matched))) ||
    (body && (body === needle || body.includes(needle) || needle.includes(body))),
  );
}

type WorkClue = { kind: WorkMemoryMatchKind | 'legacy'; label: string; text: string; isMatch: boolean };

function resolveWorkClue(work: WorkMemory): WorkClue | null {
  const matchText = (work.match ?? '').trim();
  const matchKind = work.match_kind;
  const firstComment = (work.comments[0]?.body ?? '').trim();

  if (matchText) {
    if (matchKind === 'comment') {
      return { kind: 'comment', label: MATCH_KIND_LABEL.comment, text: matchText, isMatch: true };
    }
    if (matchKind === 'list') {
      return { kind: 'list', label: MATCH_KIND_LABEL.list, text: matchText, isMatch: true };
    }
    if (matchKind === 'annotation' || matchKind === 'chapter' || matchKind === 'segment') {
      if (work.moments.some((m) => momentDisplaysText(m, matchText))) return null;
      return { kind: matchKind, label: MATCH_KIND_LABEL[matchKind], text: matchText, isMatch: true };
    }
    const needle = normCompare(matchText);
    if (work.comments.some((c) => normCompare(c.body) === needle)) {
      return { kind: 'comment', label: MATCH_KIND_LABEL.comment, text: matchText, isMatch: true };
    }
    if (work.collections.some((c) => normCompare(c.name) === needle)) {
      return { kind: 'list', label: MATCH_KIND_LABEL.list, text: matchText, isMatch: true };
    }
    if (work.moments.some((m) => momentDisplaysText(m, matchText))) return null;
    return { kind: 'legacy', label: '', text: matchText, isMatch: true };
  }

  if (firstComment) {
    return { kind: 'comment', label: MATCH_KIND_LABEL.comment, text: firstComment, isMatch: false };
  }
  return null;
}

function getErrorStatus(err: unknown): number | undefined {
  if (err instanceof TransportError) return err.status;
  if (typeof err === 'object' && err !== null && 'status' in err && typeof (err as { status?: unknown }).status === 'number') {
    return (err as { status: number }).status;
  }
  return undefined;
}

export function useMemoryAccess() {
  const { authUser, connected, bossMode, transportCfg } = useApp();
  const ready = connected && !bossMode && authUser !== null && !transport.isDemoMode();
  const scope = ready && authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  return { enabled: ready && Boolean(scope), scope };
}

function useMemoryPlay(opts: { enabled: boolean; scope: string; open: boolean; lockedItemId?: number; onLeave?: (itemId: number) => void }) {
  const navigate = useNavigate();
  const [pendingKey, setPendingKey] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const seqRef = useRef(0), abortRef = useRef<AbortController | null>(null), mountedRef = useRef(true), liveRef = useRef(opts);
  liveRef.current = opts;

  const resetPlay = useCallback(() => {
    seqRef.current += 1; abortRef.current?.abort(); abortRef.current = null;
    setPendingKey(null); setNotice('');
  }, []);

  useEffect(() => { resetPlay(); }, [opts.enabled, opts.open, opts.scope, opts.lockedItemId, resetPlay]);
  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; seqRef.current += 1; abortRef.current?.abort(); };
  }, []);

  const triggerPlay = useCallback(async (itemId: number, m: MemoryMoment) => {
    if (m.status !== 'matched' || !liveRef.current.enabled || !liveRef.current.open) return;
    abortRef.current?.abort();
    const ctrl = new AbortController(); abortRef.current = ctrl;
    const seq = ++seqRef.current, snapScope = liveRef.current.scope;
    setPendingKey(`${itemId}:${momentKey(m)}`); setNotice('');
    const valid = () =>
      mountedRef.current && seq === seqRef.current && liveRef.current.enabled && liveRef.current.open &&
      liveRef.current.scope === snapScope && (liveRef.current.lockedItemId === undefined || liveRef.current.lockedItemId === itemId);
    try {
      const res = await verifyMemoryPlay(itemId, { kind: m.kind, id: m.id, source_id: m.source_id, ms: m.ms }, ctrl.signal);
      if (!valid()) return;
      if (res?.ok === true && res.source_id === m.source_id && res.ms === m.ms) {
        liveRef.current.onLeave?.(itemId);
        navigate(`/play/${itemId}?key=f${res.source_id}&t=${res.ms / 1000}`);
      } else setNotice(mapPlayFailureReason(res?.reason));
    } catch {
      if (valid()) setNotice(mapPlayFailureReason());
    } finally {
      if (mountedRef.current && seq === seqRef.current) setPendingKey(null);
    }
  }, [navigate]);

  return { pendingKey, notice, triggerPlay, resetPlay };
}

// Keep the old single-version action. A work-level chapter has no cut of
// its own, so multiple cuts use the existing time-and-version picker.
export function useChapterJump(context: string, replace = false) {
  const navigate = useNavigate();
  const { enabled, scope } = useMemoryAccess();
  const current = useRef<AbortController | null>(null);
  const location = useLocation();
  useEffect(() => () => current.current?.abort(), [location.key, context, scope]);
  return async (itemId: number, start: number, close?: () => void) => {
    const ms = Math.max(0, Math.round(Number(start) || 0));
    if (transport.isDemoMode()) { close?.(); navigate(`/play/${itemId}?t=${ms / 1000}`, { replace }); return; }
    if (!enabled || !itemId) return;
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    let key = '';
    try {
      const target = await transport.request<{ file_key: string }>(`/api/v1/memories/${itemId}/chapter-target`, { signal: controller.signal });
      if (/^f[1-9]\d*$/.test(target.file_key)) key = target.file_key;
    } catch { /* the existing picker can explain missing files */ }
    if (controller.signal.aborted) return;
    close?.();
    navigate(key ? `/play/${itemId}?t=${ms / 1000}&key=${key}` : `/item/${itemId}?tab=files&moment_ms=${ms}`, { replace });
  };
}

export function useSaveBookmark(itemId: number, context: string) {
  const { enabled, scope } = useMemoryAccess();
  const { pushToast } = useApp();
  const qc = useQueryClient();
  const location = useLocation();
  const canSave = enabled && Number.isSafeInteger(itemId) && itemId > 0;
  const [saving, setSaving] = useState(false);
  const inFlightRef = useRef(false);
  const seqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);
  const liveRef = useRef({ enabled: canSave, scope, itemId, context, locKey: location.key });
  liveRef.current = { enabled: canSave, scope, itemId, context, locKey: location.key };

  useEffect(() => {
    seqRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    inFlightRef.current = false;
    setSaving(false);
    return () => {
      seqRef.current += 1;
      abortRef.current?.abort();
      abortRef.current = null;
      inFlightRef.current = false;
    };
  }, [canSave, scope, itemId, context, location.key]);

  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);

  const save = useCallback(async (payload: SaveBookmarkPayload): Promise<SaveBookmarkResult | null> => {
    if (inFlightRef.current) return null;
    const snap = liveRef.current;
    if (transport.isDemoMode()) {
      pushToast('演示模式暂不支持保存真实收藏记录。', 'info');
      return null;
    }
    if (!snap.enabled) {
      pushToast('当前账号暂无法保存收藏记录，请确认已登录并连接服务。', 'info');
      return null;
    }
    if (
      (payload.kind !== 'chapter' && payload.kind !== 'segment') ||
      !Number.isSafeInteger(payload.source_id) || payload.source_id < 1 ||
      !Number.isSafeInteger(payload.start_ms) || !Number.isSafeInteger(payload.end_ms) ||
      payload.start_ms < 0 || payload.start_ms >= payload.end_ms
    ) {
      pushToast('未确定有效的版本或时间区间，暂无法收藏。', 'info');
      return null;
    }

    inFlightRef.current = true;
    const seq = ++seqRef.current;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setSaving(true);
    const isCurrent = () =>
      mountedRef.current &&
      !ctrl.signal.aborted &&
      seq === seqRef.current &&
      liveRef.current.enabled &&
      liveRef.current.scope === snap.scope &&
      liveRef.current.itemId === snap.itemId &&
      liveRef.current.context === snap.context &&
      liveRef.current.locKey === snap.locKey;

    try {
      const res = await saveBookmark(snap.itemId, payload, ctrl.signal);
      if (!isCurrent()) return null;
      if (!res || res.ok !== true || typeof res.created !== 'boolean' ||
          !Number.isSafeInteger(res.id) || res.id < 1 ||
          !Number.isSafeInteger(res.playlist_id) || res.playlist_id < 1 ||
          res.kind !== payload.kind || res.source_id !== payload.source_id ||
          res.ms !== payload.start_ms || res.end_ms !== payload.end_ms) {
        pushToast('未能确认收藏结果，请在「片段精选」查看或重新收藏。', 'info');
        return null;
      }
      const listName = typeof res.name === 'string' && res.name.trim() ? res.name.trim() : '收藏的片段与章节';
      const rangeText = `${formatMemoryMs(res.ms)}–${formatMemoryMs(res.end_ms)}`;
      const kindLabel = res.kind === 'chapter' ? '章节' : '片段';
      void qc.invalidateQueries({ queryKey: ['personal-memory', snap.scope] });
      void qc.invalidateQueries({ queryKey: ['v1-moment-lists', snap.scope] });
      if (res.created) {
        pushToast(`已收藏${kindLabel}（${rangeText}）到「${listName}」`, 'accent');
      } else {
        pushToast(`已在「${listName}」中收藏过该区间（${rangeText}）`, 'info');
      }
      return res;
    } catch (err) {
      if (!isCurrent()) return null;
      const status = getErrorStatus(err);
      if (status === 409 && err instanceof TransportError && err.message.includes('文件与库中的版本不一致')) {
        pushToast('文件已变化，请在「管理片源」重新扫描片库，再确认收藏位置。', 'info');
      } else if (status === 409 && err instanceof TransportError && err.message.includes('超出了所选版本')) {
        pushToast('这段时间超出了当前版本，请确认文件和终点后再收藏。', 'info');
      } else if (status === 409) {
        pushToast(
          payload.kind === 'chapter'
            ? '章节或版本已变化，请刷新确认后再收藏。'
            : '影片版本已变化，请刷新确认后再收藏。',
          'info',
        );
      } else if (status === 401 || status === 403) {
        pushToast('当前账号无权保存收藏记录，请检查登录状态。', 'danger');
      } else if (status === 404) {
        pushToast('未找到对应的版本或章节，请刷新页面后确认。', 'info');
      } else if (status === 400 || status === 422) {
        pushToast('收藏参数无效，请确认版本和时间区间后重试。', 'info');
      } else if (status === 0 || status === 408) {
        pushToast('没有收到收藏结果，请在「片段精选」查看或重新收藏。', 'danger');
      } else {
        pushToast('收藏失败，请稍后重试。', 'danger');
      }
      return null;
    } finally {
      if (seq === seqRef.current) {
        inFlightRef.current = false;
        if (abortRef.current === ctrl) abortRef.current = null;
        if (mountedRef.current) setSaving(false);
      }
    }
  }, [pushToast, qc]);

  return { enabled: canSave, saving, save };
}

export function useReplayMoment(context: string) {
  const { enabled, scope } = useMemoryAccess();
  const { pushToast } = useApp();
  const navigate = useNavigate();
  const current = useRef<AbortController | null>(null);
  useEffect(() => () => current.current?.abort(), [context, enabled, scope]);
  return useCallback(async (
    itemId: number, kind: MemoryMomentKind, id: number, key: string | undefined, ms: number,
    onReady?: () => void,
  ) => {
    current.current?.abort();
    const source_id = Number(key?.replace(/^f/, ''));
    if (transport.isDemoMode()) {
      onReady?.();
      navigate(`/play/${itemId}?t=${ms / 1000}`);
      return;
    }
    if (!enabled || !Number.isSafeInteger(source_id) || source_id < 1) {
      pushToast('这条记录还没有对应的版本，请在影片详情查看。', 'info');
      return;
    }
    const controller = new AbortController();
    current.current = controller;
    try {
      const res = await verifyMemoryPlay(itemId, { kind, id, source_id, ms }, controller.signal);
      if (controller.signal.aborted) return;
      if (res.ok && res.source_id === source_id && res.ms === ms) {
        onReady?.();
        navigate(`/play/${itemId}?key=f${source_id}&t=${ms / 1000}`);
        return;
      }
      pushToast(mapPlayFailureReason(res?.reason), 'info');
      return;
    } catch { /* leave the original control usable */ }
    if (!controller.signal.aborted) pushToast(mapPlayFailureReason(), 'info');
  }, [navigate, pushToast, enabled, scope]);
}

function MomentRow({ itemId, moment, pending, onPlay }: { itemId: number; moment: MemoryMoment; pending: boolean; onPlay: (id: number, m: MemoryMoment) => void }) {
  const matched = moment.status === 'matched';
  const kindLabel = MOMENT_KIND_LABEL[moment.kind] ?? '标记';
  const hasRange = (moment.kind === 'chapter' || moment.kind === 'segment') &&
    typeof moment.end_ms === 'number' && Number.isFinite(moment.end_ms) && moment.end_ms > moment.ms;
  const timeText = hasRange ? `${formatMemoryMs(moment.ms)}–${formatMemoryMs(moment.end_ms!)}` : formatMemoryMs(moment.ms);
  const dateText = formatMemoryDate(moment.at);
  const versionLabel = (moment.label ?? '').trim();
  const playlistCount = typeof moment.playlist_count === 'number' && Number.isFinite(moment.playlist_count) && moment.playlist_count > 1
    ? Math.floor(moment.playlist_count)
    : 0;
  const bodyText = (moment.body ?? '').trim();
  const matchedText = (moment.matched_text ?? '').trim();
  const normBody = normCompare(bodyText);
  const normMatched = normCompare(matchedText);
  const showMatched = Boolean(matchedText);
  const showBody = Boolean(
    bodyText &&
    (!showMatched || (!normBody.includes(normMatched) && !normMatched.includes(normBody))),
  );
  const ariaSnippet = matchedText || bodyText;
  const inner = (
    <div className="flex items-center gap-2.5 w-full min-w-0">
      {moment.url && <MemoryImage loading="lazy" decoding="async" url={moment.url} alt={`${kindLabel} ${timeText}`} className="w-16 h-10 rounded-lg shrink-0 object-cover" />}
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[11px] text-[var(--text-dim)] min-w-0">
          <span className="text-[var(--text-primary)] font-medium shrink-0">{kindLabel}</span>
          <span className="tabular-nums font-medium text-[var(--text-primary)] shrink-0">{timeText}</span>
          {versionLabel && (
            <span className="rounded-md border border-[var(--stroke)] bg-[color-mix(in_srgb,var(--text-primary)_7%,transparent)] px-1.5 py-0.5 text-[11px] leading-tight text-[var(--text-primary)] break-words max-w-full">
              {versionLabel}
            </span>
          )}
          {playlistCount > 1 && <span className={`${CHIP} shrink-0`}>已入 {playlistCount} 个片单</span>}
          {dateText && <span className="shrink-0">{dateText}</span>}
          <span className={`${CHIP} shrink-0`}>{STATUS_TEXT[moment.status]}</span>
        </div>
        {showMatched && (
          <p className="text-xs text-[var(--text-primary)] leading-snug break-words">
            {matchedText}
          </p>
        )}
        {showBody && (
          <p className={showMatched ? 'text-[11px] text-[var(--text-dim)] line-clamp-2 break-words' : 'text-xs text-[var(--text-primary)] line-clamp-2 break-words'}>
            {bodyText}
          </p>
        )}
        {!matched && <p className="text-[11px] text-[var(--text-dim)]">记录仍在，找到原版本后再回看。</p>}
      </div>
      {matched && (
        <span className="shrink-0 w-7 h-7 rounded-full border border-[var(--stroke)] flex items-center justify-center text-[var(--text-primary)]" aria-hidden="true">
          {pending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5 ml-0.5" />}
        </span>
      )}
    </div>
  );
  return matched ? (
    <button
      type="button" disabled={pending} aria-busy={pending}
      aria-label={`回看${kindLabel} ${timeText}${versionLabel ? ` ${versionLabel}` : ''}${ariaSnippet ? `：${ariaSnippet}` : ''}`}
      onClick={() => onPlay(itemId, moment)}
      className={`w-full text-left rounded-xl border border-[var(--stroke)] bg-[color-mix(in_srgb,var(--card)_45%,transparent)] hover:bg-[color-mix(in_srgb,var(--text-primary)_8%,transparent)] px-2.5 py-2 min-h-[44px] transition-colors disabled:opacity-60 ${FOCUS}`}
    >{inner}</button>
  ) : (
    <div className="w-full rounded-xl border border-[var(--stroke)] bg-[color-mix(in_srgb,var(--card)_30%,transparent)] px-2.5 py-2 opacity-85">{inner}</div>
  );
}

function MemoryShell({ title, meta, summary, open, onToggle, notice, regionLabel, children, anchorId }: {
  title: string; meta?: string; summary: string; open: boolean; onToggle: () => void; notice: string; regionLabel: string; children: ReactNode; anchorId?: string;
}) {
  const panelId = useId();
  return (
    <section id={anchorId} className={CARD} aria-label={title}>
      <button type="button" aria-expanded={open} aria-controls={panelId} onClick={onToggle} className={`w-full text-left px-3.5 py-3 min-h-[48px] flex items-center gap-2.5 rounded-2xl hover:bg-[color-mix(in_srgb,var(--text-primary)_5%,transparent)] transition-colors ${FOCUS}`}>
        <Bookmark className="w-4 h-4 shrink-0 text-[var(--text-dim)]" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="text-sm font-medium truncate">{title}</span>
            {meta && <span className="text-[11px] text-[var(--text-dim)] shrink-0">{meta}</span>}
          </div>
          {!open && summary && <p className="text-xs text-[var(--text-dim)] line-clamp-2 break-words mt-0.5">{summary}</p>}
        </div>
        {open ? <ChevronUp className="w-4 h-4 shrink-0 text-[var(--text-dim)]" aria-hidden="true" /> : <ChevronDown className="w-4 h-4 shrink-0 text-[var(--text-dim)]" aria-hidden="true" />}
      </button>
      {open && (
        <div id={panelId} role="region" aria-label={regionLabel} className="border-t border-[var(--stroke)] px-3.5 py-3 space-y-3">
          {children}
          {notice && <p role="status" aria-live="polite" className="text-xs text-[var(--text-dim)] rounded-xl border border-[var(--stroke)] px-2.5 py-1.5">{notice}</p>}
          <div className="flex items-center justify-between pt-1 text-[11px] text-[var(--text-dim)]">
            <span>仅展示本人主动留下的记录</span>
            <button type="button" onClick={onToggle} className={LINK}>收起</button>
          </div>
        </div>
      )}
    </section>
  );
}

function buildSummary(item: WorkMemory): string {
  const parts: string[] = [];
  if (item.favorite) parts.push('已收藏');
  if (item.score > 0) parts.push(`我的评分 ${item.score} 星`);
  if (item.collections.length) parts.push(`「${item.collections[0].name}」${item.collections.length > 1 ? `+${item.collections.length - 1}` : ''}`);
  if (item.comment_count > 0) parts.push(`${item.comment_count} 条评价`);
  if (item.moment_count > 0) parts.push(`${item.moment_count} 处标记`);
  return parts.join(' · ');
}

export function PersonalMemory({ itemId, onLists, onNotes, onHighlights, initialOpen = false }: PersonalMemoryProps) {
  const { enabled, scope } = useMemoryAccess();
  const [open, setOpen] = useState(Boolean(initialOpen));
  const [allNotes, setAllNotes] = useState(false);
  const [allMoments, setAllMoments] = useState(false);
  useEffect(() => { setOpen(Boolean(initialOpen)); setAllNotes(false); setAllMoments(false); }, [itemId, scope, initialOpen]);
  const query = useQuery({ queryKey: personalMemoryItemKey(scope, itemId), queryFn: ({ signal }) => fetchWorkMemory(itemId, signal), enabled: enabled && Number.isFinite(itemId) && itemId > 0, retry: false, staleTime: 0, gcTime: 0 });
  const { pendingKey, notice, triggerPlay, resetPlay } = useMemoryPlay({ enabled, scope, open, lockedItemId: itemId });
  const item = query.data?.item;
  const hasMemory = hasWorkMemory(item);
  useEffect(() => {
    if (initialOpen && hasMemory && enabled) {
      const raf = requestAnimationFrame(() => document.getElementById('my-work-record')?.scrollIntoView({ block: 'center' }));
      return () => cancelAnimationFrame(raf);
    }
  }, [initialOpen, itemId, hasMemory, enabled]);
  if (!enabled || query.isPending || query.isError || !hasWorkMemory(item)) return null;
  const hasTags = item.favorite || item.score > 0 || item.collections.length > 0;
  const visibleNotes = allNotes ? item.comments : item.comments.slice(0, 3);
  const visibleMoments = allMoments ? item.moments : item.moments.slice(0, 4);
  const toggleOpen = () => { if (open) { resetPlay(); setAllNotes(false); setAllMoments(false); } setOpen((v) => !v); };

  return (
    <MemoryShell anchorId="my-work-record" title="我与这部作品" meta={formatMemoryDate(item.updated_at)} summary={buildSummary(item)} open={open} onToggle={toggleOpen} notice={notice} regionLabel="我与这部作品的记录详情">
      {hasTags && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
            {item.favorite && <span className={CHIP}><Heart className="w-3 h-3" aria-hidden="true" />已收藏</span>}
            {item.score > 0 && <span className={CHIP}><Star className="w-3 h-3" aria-hidden="true" />我的评分 {item.score} / 5</span>}
            {item.collections.map((c) => <span key={c.id} className={`${CHIP} max-w-[11rem] truncate`}>{c.name}</span>)}
          </div>
          {onLists && <button type="button" onClick={onLists} className={`${LINK} shrink-0`}>管理清单</button>}
        </div>
      )}
      {item.comments.length > 0 && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-[var(--text-dim)]">我的笔记（{item.comment_count || item.comments.length}）</span>
            {onNotes && <button type="button" onClick={onNotes} className={LINK}>查看评价</button>}
          </div>
          {visibleNotes.map((c) => (
            <div key={c.id} className="rounded-xl border border-[var(--stroke)] bg-[color-mix(in_srgb,var(--card)_38%,transparent)] px-2.5 py-2 space-y-1">
              <p className="text-xs leading-relaxed whitespace-pre-wrap break-words line-clamp-4">{c.body}</p>
              {formatMemoryDate(c.at) && <p className="text-[11px] text-[var(--text-dim)]">{formatMemoryDate(c.at)}</p>}
            </div>
          ))}
          {item.comments.length > 3 && <button type="button" onClick={() => setAllNotes((v) => !v)} className={LINK}>{allNotes ? '收起部分笔记' : `展开其余 ${item.comments.length - 3} 条笔记`}</button>}
        </div>
      )}
      {item.moments.length > 0 && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-[var(--text-dim)]">
              {item.moments.some((m) => m.kind === 'chapter' || m.kind === 'segment') ? '片段、章节与标记' : '标记与截帧'}（{item.moment_count || item.moments.length}）
            </span>
            {onHighlights && item.moments.some(m => m.kind === "pick") && <button type="button" onClick={onHighlights} className={LINK}>查看高光</button>}
          </div>
          {visibleMoments.map((m) => <MomentRow key={momentKey(m)} itemId={item.item_id} moment={m} pending={pendingKey === `${item.item_id}:${momentKey(m)}`} onPlay={triggerPlay} />)}
          {item.moments.length > 4 && <button type="button" onClick={() => setAllMoments((v) => !v)} className={LINK}>{allMoments ? '收起部分片段' : `展开其余 ${item.moments.length - 4} 处片段`}</button>}
        </div>
      )}
    </MemoryShell>
  );
}

type ReadingPosition = { query: string; offset: number; history: number[]; itemId: number };

export interface MyMemoriesProps {
  autoFocusToken?: number;
  onAutoFocusHandled?: () => void;
}

export function MyMemories({ autoFocusToken = 0, onAutoFocusHandled }: MyMemoriesProps = {}) {
  const { enabled, scope } = useMemoryAccess();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const loc = useLocation();
  const nav = useNavigationType();
  const [saved] = useState(() => enabled && nav === 'POP'
    ? qc.getQueryData<ReadingPosition>(['memory-return', scope, loc.key]) : undefined);
  const pendingScroll = useRef(saved?.itemId);
  const pendingFocusRef = useRef(false);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const feedbackRef = useRef<HTMLElement | null>(null);
  const [open, setOpen] = useState(Boolean(saved));
  const [requestedOpen, setRequestedOpen] = useState(false);
  const [input, setInput] = useState(saved?.query ?? '');
  const [queryText, setQueryText] = useState(saved?.query ?? '');
  const [offset, setOffset] = useState(saved?.offset ?? 0);
  const [history, setHistory] = useState<number[]>(saved?.history ?? []);
  const remember = (itemId: number) => {
    qc.setQueryData(['memory-return', scope, loc.key], { query: queryText, offset, history, itemId });
  };
  const { pendingKey, notice, triggerPlay, resetPlay } = useMemoryPlay({ enabled, scope, open, onLeave: remember });
  const clearSearch = useCallback(() => { setInput(''); setQueryText(''); setOffset(0); setHistory([]); }, []);
  useEffect(() => {
    const t = window.setTimeout(() => {
      const next = input.trim();
      if (next !== queryText) { setOffset(0); setHistory([]); setQueryText(next); resetPlay(); }
    }, 260);
    return () => window.clearTimeout(t);
  }, [input, queryText, resetPlay]);
  const lastScope = useRef(scope);
  useEffect(() => {
    if (!enabled || lastScope.current !== scope) {
      pendingScroll.current = undefined;
      pendingFocusRef.current = false;
      setOpen(false);
      setRequestedOpen(false);
      clearSearch();
    }
    lastScope.current = scope;
    qc.removeQueries({ queryKey: ['memory-return', scope, loc.key] });
  }, [enabled, scope, clearSearch, qc, loc.key]);
  useEffect(() => {
    if (!autoFocusToken || !enabled) return;
    pendingFocusRef.current = true;
    setRequestedOpen(true);
    onAutoFocusHandled?.();
  }, [autoFocusToken, enabled, onAutoFocusHandled]);
  const baseQuery = useQuery({ queryKey: personalMemoryListKey(scope, '', 0), queryFn: ({ signal }) => fetchWorkMemories('', 0, signal), enabled, retry: false, staleTime: 0, gcTime: 0 });
  const isFiltered = queryText !== '' || offset > 0;
  const searchQuery = useQuery({ queryKey: personalMemoryListKey(scope, queryText, offset), queryFn: ({ signal }) => fetchWorkMemories(queryText, offset, signal), enabled: enabled && open && isFiltered, retry: false, staleTime: 0, gcTime: 0 });
  const ready = (isFiltered ? searchQuery : baseQuery).isSuccess && baseQuery.isSuccess;
  useEffect(() => {
    if (!enabled || !ready || !open || !pendingScroll.current) return;
    const raf = requestAnimationFrame(() => {
      const el = document.getElementById(`memory-result-${pendingScroll.current}`);
      el?.scrollIntoView({ block: 'center' });
      pendingScroll.current = undefined;
    });
    return () => cancelAnimationFrame(raf);
  }, [ready, open, enabled]);
  const baseTotal = baseQuery.data?.total ?? 0;
  useEffect(() => {
    if (!requestedOpen || !enabled) return;
    if (baseQuery.isSuccess && baseTotal > 0) {
      setOpen(true);
      setRequestedOpen(false);
      return;
    }
    const raf = requestAnimationFrame(() => {
      feedbackRef.current?.scrollIntoView?.({ block: 'nearest' });
    });
    return () => cancelAnimationFrame(raf);
  }, [requestedOpen, enabled, baseQuery.isSuccess, baseTotal]);
  useEffect(() => {
    if (!enabled || !open || !baseQuery.isSuccess || baseTotal === 0 || !pendingFocusRef.current) return;
    const raf = requestAnimationFrame(() => {
      pendingFocusRef.current = false;
      const inputEl = searchInputRef.current;
      if (inputEl) {
        inputEl.scrollIntoView?.({ block: 'center' });
        inputEl.focus();
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [enabled, open, baseQuery.isSuccess, baseTotal]);
  if (!enabled) return null;
  if (baseQuery.isPending || baseQuery.isError || baseTotal === 0) {
    if (!requestedOpen) return null;
    const dismissRequested = () => {
      pendingFocusRef.current = false;
      setRequestedOpen(false);
    };
    return (
      <section ref={feedbackRef} className={`${CARD} px-3.5 py-3 space-y-2`} aria-label="我的观影记录">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <Bookmark className="w-4 h-4 shrink-0 text-[var(--text-dim)]" aria-hidden="true" />
            <span className="text-sm font-medium truncate">我的观影记录</span>
          </div>
          <button type="button" onClick={dismissRequested} className={`${LINK} shrink-0`}>收起</button>
        </div>
        {baseQuery.isPaused ? (
          <div role="status" className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
            <span className="break-words">当前处于离线状态，联网后可读取并搜索我的观影记录。</span>
            <button type="button" onClick={() => void baseQuery.refetch()} className={`${LINK} shrink-0`}>重试</button>
          </div>
        ) : baseQuery.isPending ? (
          <p role="status" className="flex items-center gap-2 text-xs text-[var(--text-dim)]">
            <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" aria-hidden="true" />
            <span>正在读取我的观影记录…</span>
          </p>
        ) : baseQuery.isError ? (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
            <span className="break-words">暂时无法读取我的观影记录，请检查连接后重试。</span>
            <button type="button" onClick={() => void baseQuery.refetch()} className={`${LINK} shrink-0`}>重试</button>
          </div>
        ) : (
          <p role="status" className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
            还没有观影记录。收藏、评分、评价和保存的片段都会出现在这里。
          </p>
        )}
      </section>
    );
  }
  const active = isFiltered ? searchQuery : baseQuery;
  const items = active.data?.items ?? [], total = active.data?.total ?? 0, nextOffset = active.data?.next_offset ?? null;
  const toggleOpen = () => { if (open) { resetPlay(); clearSearch(); } setOpen((v) => !v); };

  return (
    <MemoryShell title="我的观影记录" summary={`共 ${baseTotal} 部 · 搜自己的评价、清单、批注或片段台词`} open={open} onToggle={toggleOpen} notice={notice} regionLabel="搜索与浏览我的作品记忆">
      <div className="space-y-1.5">
        <div className="relative flex items-center">
          <Search className="w-4 h-4 text-[var(--text-dim)] absolute left-3 pointer-events-none" aria-hidden="true" />
          <input
            ref={searchInputRef}
            type="search" maxLength={140} spellCheck={false} autoComplete="off" value={input} aria-label="搜索自己留过的评价、片段、台词、清单、片名或编号" placeholder="片名 / 编号 / 清单 / 当年写的一句话"
            onChange={(e) => { resetPlay(); setInput(e.target.value); }}
            onKeyDown={(e) => { if (e.key === 'Enter') { const next = input.trim(); if (next !== queryText) { setQueryText(next); setOffset(0); setHistory([]); } } }}
            className={`[&::-webkit-search-cancel-button]:hidden w-full rounded-xl border border-[var(--stroke)] bg-[var(--card)] pl-9 pr-8 py-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-dim)] ${FOCUS}`}
          />
          {input && <button type="button" aria-label="清空搜索" onClick={clearSearch} className={`absolute right-1.5 p-1.5 rounded-lg text-[var(--text-dim)] hover:text-[var(--text-primary)] ${FOCUS}`}><X className="w-3.5 h-3.5" aria-hidden="true" /></button>}
        </div>
        <p className="text-[11px] text-[var(--text-dim)] leading-snug break-words">仅搜自己留过的评价、批注、片段与台词记录，不搜整片字幕。</p>
      </div>

      {active.isPending ? (
        <div className="flex items-center justify-center gap-2 py-6 text-xs text-[var(--text-dim)]"><Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />正在查找记录…</div>
      ) : active.isError ? (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-[var(--stroke)] px-3 py-2.5 text-xs text-[var(--text-dim)]">
          <span>暂时无法读取记录，请稍后再试</span>
          <button type="button" onClick={() => active.refetch()} className={LINK}>重试</button>
        </div>
      ) : items.length === 0 ? (
        <div className="text-center py-5 space-y-2 text-xs text-[var(--text-dim)]">
          <p>{queryText ? `未找到与「${queryText}」相关的记录` : '暂无记录'}</p>
          {queryText && <button type="button" onClick={clearSearch} className={LINK}>查看全部记录</button>}
        </div>
      ) : (
        <div className="space-y-2.5">
          {items.map((work) => {
            const topClue = resolveWorkClue(work);
            const headerCollections = topClue?.kind === 'list'
              ? work.collections.filter((c) => work.match_id ? c.id !== work.match_id : normCompare(c.name) !== normCompare(topClue.text))
              : work.collections;
            const hasMatchedMoment = work.moments.some((m) => Boolean(m.matched_text?.trim()));
            const showRecentMomentHint = Boolean(
              queryText &&
              work.moments.length > 0 &&
              !hasMatchedMoment &&
              (!topClue || topClue.kind === 'comment' || topClue.kind === 'list'),
            );
            return (
              <article key={work.item_id} id={`memory-result-${work.item_id}`} className="rounded-xl border border-[var(--stroke)] bg-[color-mix(in_srgb,var(--card)_35%,transparent)] p-2.5 space-y-2">
                <button type="button" onClick={() => { remember(work.item_id); navigate(`/item/${work.item_id}?memory=1`); }} className={`w-full text-left flex items-center gap-2.5 min-h-[44px] rounded-lg hover:bg-[color-mix(in_srgb,var(--text-primary)_6%,transparent)] p-1 -m-1 transition-colors ${FOCUS}`}>
                  {work.poster && <MemoryImage loading="lazy" decoding="async" url={work.poster} alt={work.title || work.number} className="w-11 h-14 rounded-lg shrink-0 object-cover" />}
                  <div className="min-w-0 flex-1 space-y-1">
                    <p className="text-sm font-medium line-clamp-1 break-all">{work.title || work.number}</p>
                    <div className="flex flex-wrap items-center gap-1 text-[11px] text-[var(--text-dim)]">
                      {work.number && <span className="truncate max-w-[8rem]">{work.number}</span>}
                      {work.favorite && <span className={CHIP}><Heart className="w-3 h-3" aria-hidden="true" />收藏</span>}
                      {work.score > 0 && <span className={CHIP}><Star className="w-3 h-3" aria-hidden="true" />{work.score}★</span>}
                      {headerCollections.slice(0, 2).map((c) => <span key={c.id} className={`${CHIP} max-w-[7rem] truncate`}>{c.name}</span>)}
                      {headerCollections.length > 2 && <span>+{headerCollections.length - 2}</span>}
                    </div>
                  </div>
                  <ChevronRight className="w-4 h-4 shrink-0 text-[var(--text-dim)]" aria-hidden="true" />
                </button>
                {topClue && (
                  <p className={`text-xs leading-relaxed break-words ${topClue.isMatch ? 'text-[var(--text-primary)]' : 'text-[var(--text-dim)] line-clamp-2'}`}>
                    {topClue.label && (
                      <span className={`${CHIP} mr-1.5 align-baseline text-[var(--text-primary)]`}>
                        {topClue.label}
                      </span>
                    )}
                    {topClue.text}
                  </p>
                )}
                {work.moments.length > 0 && (
                  <div className="space-y-1.5">
                    {showRecentMomentHint && <p className="text-[11px] text-[var(--text-dim)]">最近保存的画面和片段</p>}
                    {work.moments.map((m) => <MomentRow key={momentKey(m)} itemId={work.item_id} moment={m} pending={pendingKey === `${work.item_id}:${momentKey(m)}`} onPlay={triggerPlay} />)}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}

      {(offset > 0 || nextOffset !== null) && (
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs text-[var(--text-dim)]">
          <button type="button" disabled={offset === 0 || active.isFetching} className={BTN_PAGE} onClick={() => { setOffset(history.length ? history[history.length - 1] : Math.max(0, offset - PERSONAL_MEMORY_PAGE_SIZE)); setHistory((h) => h.slice(0, -1)); resetPlay(); }}><ChevronLeft className="w-3.5 h-3.5" aria-hidden="true" />上一页</button>
          <span className="tabular-nums">第 {history.length + 1} 页 · 共 {total} 部</span>
          <button type="button" disabled={nextOffset === null || active.isFetching} className={BTN_PAGE} onClick={() => { if (nextOffset === null) return; setHistory((h) => [...h, offset]); setOffset(nextOffset); resetPlay(); }}>下一页<ChevronRight className="w-3.5 h-3.5" aria-hidden="true" /></button>
        </div>
      )}
    </MemoryShell>
  );
}
