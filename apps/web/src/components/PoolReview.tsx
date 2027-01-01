import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, ExternalLink, RefreshCw, Sparkles } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { ReviewArtwork, reviewArtworkUrl } from '@/components/MemoryImage';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';

export type PoolReviewStatus =
  | 'ready'
  | 'partial'
  | 'missing'
  | 'queued'
  | 'checking'
  | 'miss'
  | 'error'
  | 'unmatched';

export interface PoolWorkStatus {
  archived: boolean;
  item_id: number | null;
  availability: 'none' | 'online' | 'offline';
  status_label: string;
  progress_label: string;
  marks: string[];
  new_marks: string[];
  resource_count: number;
  origin_count: number;
  available_marks?: string[];
  cracked_resource_count?: number;
  matching_resource_count?: number;
  resource_state?: 'ready' | 'edition_missing' | 'upcoming' | 'searched_empty' | 'unsearched';
  sniffed_at?: string;
  sniff_status?: string;
  noise_reason?: string;
  stage?: string;
  first_seen?: string | null;
  jobs?: { state: string }[];
  revision: string;
}

export interface PoolReviewMeta {
  status: PoolReviewStatus;
  sources?: string[];
  can_check?: boolean;
  auto?: boolean;
  original_title?: string;
  series?: string;
  stills?: string[];
  reasons?: string[];
  origins?: string[];
  notes?: string[];
  missing?: string[];
  message?: string;
  rating?: string;
  received_at?: string | null;
  available_at?: string | null;
  field_sources?: Record<string, string>;
}

export interface PoolReviewSettings {
  enabled: boolean;
  can_manage: boolean;
}

export type PoolReviewAction = 'enable' | 'disable' | 'refresh' | 'visible';

export interface PoolReviewRequest {
  action: PoolReviewAction;
  ids: number[];
  confirm: boolean;
}

export interface PoolReviewItemFields {
  title?: string;
  cover?: string;
  actors?: string[];
  release_date?: string;
  runtime_sec?: number;
  studio?: string;
  tags?: string[];
  plot?: string;
  work?: PoolWorkStatus | null;
  review?: PoolReviewMeta | null;
}

export type PoolReviewItem<T extends object> = T & PoolReviewItemFields;

export type PoolItemsResponseWithReview<T> = T extends undefined
  ? undefined
  : T & { review_settings?: PoolReviewSettings | null };

const VISIBLE_BATCH_LIMIT = 20;
const VISIBLE_DEBOUNCE_MS = 120;
const VISIBLE_NEXT_BATCH_MS = 300;
const VISIBLE_FAIL_COOLDOWN_MS = 15_000;
const VISIBLE_FAIL_COOLDOWN_MAX_MS = 60_000;
const REVIEW_POLL_INTERVAL_MS = 1800;
const REVIEW_POLL_FAIL_COOLDOWN_MS = 20_000;
const REVIEW_POLL_MAX_ROUNDS = 40;
const INITIAL_PREVIEW_STILLS = 8;

const PENDING_POOL_STATES = new Set(['', 'new', 'pending', 'upgrade_available']);
const ACTIVE_REVIEW_STATUSES = new Set<PoolReviewStatus>(['queued', 'checking']);
const RAW_URI_RE = /(?:magnet:|ed2k:|https?:\/\/|ftp:\/\/|thunder:\/\/|urn:btih:|xt=urn:btih:)\S*/gi;

const REVIEW_SOURCE_LABELS: Record<string, string> = {
  r18dev: 'R18.dev', 'r18.dev': 'R18.dev', r18_dev: 'R18.dev',
  javdb: 'JavDB', javbus: 'JavBus', javlibrary: 'JavLibrary', jav321: 'Jav321',
  avbase: 'AVBase', dmm: 'DMM', fanza: 'FANZA', mgstage: 'MGStage', javtrailers: 'JavTrailers',
  tmdb: 'TMDB', bangumi: 'Bangumi', anilist: 'AniList',
  fc2: 'FC2', fc2ppvdb: 'FC2PPVDB', theporndb: 'ThePornDB', tpdb: 'ThePornDB',
  local: '本地索引', library: '本库资料',
};

const FIELD_LABELS: Record<string, string> = {
  title: '标题', original_title: '原题', cover: '封面', actors: '演员',
  release_date: '发行', runtime_sec: '片长', studio: '厂牌', series: '系列',
  tags: '题材', plot: '简介', stills: '剧照', rating: '评分',
};

const WORK_STAGE_LABELS: Record<string, string> = {
  new: '待挑选',
  pending: '待挑选',
  review: '待挑选',
  upgrade_available: '可洗版',
  wanted: '想看',
  skipped: '稍后决定',
  deferred: '稍后决定',
  fulfilled: '已有片源',
  owned_sufficient: '已有片源',
  queued: '原任务排队中',
  verify: '待核实',
  uncertain: '状态待确认',
  ignored: '已跳过',
  tombstoned: '已跳过',
  folded_compilation: '已折叠合集',
};

function formatWorkStageLabel(raw?: string | null): string {
  const clean = sanitizeText(raw);
  if (!clean) return '';
  const key = clean.toLowerCase();
  if (Object.hasOwn(WORK_STAGE_LABELS, key)) return WORK_STAGE_LABELS[key];
  return /[\u4e00-\u9fff]/.test(clean) ? clean : '';
}

function shouldShowWorkStage(stageLabel: string, workStatus: string, workProgress: string): boolean {
  if (!stageLabel) return false;
  if (stageLabel === workStatus || stageLabel === workProgress) return false;
  if (workStatus && workStatus.includes(stageLabel)) return false;
  if (workProgress && workProgress.includes(stageLabel)) return false;
  return true;
}

function sanitizeText(raw?: unknown): string {
  return String(raw || '').replace(RAW_URI_RE, '').replace(/\s+/g, ' ').trim();
}

function dedupeTextList(raw?: ReadonlyArray<unknown> | null): string[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const entry of raw) {
    const clean = sanitizeText(entry);
    if (!clean) continue;
    const key = clean.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(clean);
    }
  }
  return out;
}

export function getSafePoolCoverPath(cover?: string | null): string {
  const raw = typeof cover === 'string' ? cover.trim() : '';
  if (!raw || !raw.startsWith('/') || raw.startsWith('//') || /[\r\n\s\\]/.test(raw)) return '';
  return raw;
}

export function cleanPoolCardTitle(title?: string | null, number?: string | null): string {
  const rawTitle = typeof title === 'string' ? title.trim() : '';
  if (!rawTitle) return '';
  const rawNum = typeof number === 'string' ? number.trim() : '';
  if (!rawNum) return rawTitle;
  if (rawTitle.toLowerCase() === rawNum.toLowerCase()) return '';
  const escaped = rawNum.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const stripped = rawTitle.replace(new RegExp(`^${escaped}(?:\\s*[·\\-:：]\\s*|\\s+)`, 'i'), '').trim();
  return stripped || rawTitle;
}

export function formatPoolReleaseDate(releaseDate?: string | null): { text: string; upcoming: boolean } {
  const clean = typeof releaseDate === 'string' ? releaseDate.trim() : '';
  if (!clean) return { text: '', upcoming: false };
  if (/^\d{4}-\d{2}-\d{2}$/.test(clean)) {
    const now = new Date();
    const pad = (n: number) => String(n).padStart(2, '0');
    const today = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
    if (clean > today) return { text: `待发行 ${clean}`, upcoming: true };
  }
  return { text: clean, upcoming: false };
}

export function formatPoolReviewDuration(runtimeSec?: number | null, withPrefix = true): string {
  if (typeof runtimeSec !== 'number' || !Number.isFinite(runtimeSec) || runtimeSec <= 0) return '';
  const total = Math.round(runtimeSec);
  if (total <= 0) return '';
  let body: string;
  if (total < 60) body = `${total} 秒`;
  else {
    const mins = Math.round(total / 60);
    if (mins < 60) body = `${mins} 分钟`;
    else {
      const hours = Math.floor(mins / 60);
      const rem = mins % 60;
      body = rem > 0 ? `${hours} 小时 ${rem} 分` : `${hours} 小时`;
    }
  }
  return withPrefix ? `资料片长 ${body}` : body;
}

export function formatPoolReviewSources(sources?: string[] | null): string {
  if (!Array.isArray(sources) || sources.length === 0) return '';
  const seen = new Set<string>();
  const labels: string[] = [];
  for (const raw of sources) {
    const clean = sanitizeText(raw);
    if (!clean) continue;
    const key = clean.toLowerCase();
    const label = Object.hasOwn(REVIEW_SOURCE_LABELS, key)
      ? REVIEW_SOURCE_LABELS[key]
      : clean.replace(/[_-]+/g, ' ');
    const norm = label.toLowerCase();
    if (!seen.has(norm)) {
      seen.add(norm);
      labels.push(label);
    }
  }
  return labels.join('、');
}

/** 仅格式化后端明确给出的 ISO 证据日期，缺失或无效直接返回空串，绝不回退本机时间。 */
function formatEvidenceIsoDate(iso?: string | null): string {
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

function resolveRatingWithSource(
  rating?: string | null,
  fieldSources?: Record<string, string> | null,
): { text: string; sourceLabel: string; display: string } {
  const text = sanitizeText(rating);
  if (!text || !fieldSources || typeof fieldSources !== 'object') {
    return { text, sourceLabel: '', display: '' };
  }
  const rawSource = fieldSources.rating ?? fieldSources.Rating ?? '';
  const sourceLabel = rawSource ? formatPoolReviewSources([rawSource]) : '';
  if (!sourceLabel) return { text, sourceLabel: '', display: '' };
  const display = text.toLowerCase().includes(sourceLabel.toLowerCase())
    ? text
    : `${text}（${sourceLabel}）`;
  return { text, sourceLabel, display };
}

function listsHaveDifference(a: string[], b: string[]): boolean {
  if (a.length === 0 || b.length === 0) return false;
  const setA = new Set(a.map((v) => v.toLowerCase()));
  const setB = new Set(b.map((v) => v.toLowerCase()));
  if (setA.size !== setB.size) return true;
  for (const item of setA) {
    if (!setB.has(item)) return true;
  }
  return false;
}

export function isPoolReviewPendingState(state?: string | null): boolean {
  return PENDING_POOL_STATES.has(String(state || '').trim());
}

export function isPoolReviewAutoCandidate(
  item: PoolReviewItemFields & { id: number; state?: string },
): boolean {
  if (!(typeof item.id === 'number' && Number.isSafeInteger(item.id) && item.id > 0)) return false;
  if (!isPoolReviewPendingState(item.state)) return false;
  const rev = item.review;
  if (!rev || rev.can_check !== true || rev.auto !== true) return false;
  return rev.status !== 'queued' && rev.status !== 'checking' && rev.status !== 'unmatched';
}

export function hasActivePoolReview(
  items: ReadonlyArray<{ review?: PoolReviewMeta | null }>,
): boolean {
  return items.some((it) => Boolean(it.review && ACTIVE_REVIEW_STATUSES.has(it.review.status)));
}

export function resolvePoolArchiveItemId(
  item: PoolReviewItemFields & { matched_item_id?: number },
): number {
  const workId = item.work?.item_id;
  if (typeof workId === 'number' && Number.isSafeInteger(workId) && workId > 0) return workId;
  const matched = item.matched_item_id;
  if (typeof matched === 'number' && Number.isSafeInteger(matched) && matched > 0) return matched;
  return 0;
}

function resolveActorsAndTags(
  item: PoolReviewItemFields & { actor_name?: string },
  number: string,
) {
  const rawActors = Array.isArray(item.actors) && item.actors.length > 0
    ? item.actors
    : item.actor_name ? [item.actor_name] : [];
  const actors = dedupeTextList(rawActors);
  const actorKeys = new Set(actors.map((a) => a.toLowerCase()));
  const studio = typeof item.studio === 'string' ? item.studio.trim() : '';
  const series = typeof item.review?.series === 'string' ? item.review.series.trim() : '';
  const numberNorm = number.trim().toLowerCase();
  const studioNorm = studio.toLowerCase();
  const tags = dedupeTextList(item.tags).filter((t) => {
    const low = t.toLowerCase();
    return low !== numberNorm && (!studioNorm || low !== studioNorm) && !actorKeys.has(low);
  });
  return { actors, studio, series, tags };
}

function getReviewActionMeta(
  item: PoolReviewItemFields & { id: number },
  controller: PoolReviewController,
  demoMode: boolean,
) {
  const rev = item.review ?? null;
  const isChecking = Boolean(rev && ACTIVE_REVIEW_STATUSES.has(rev.status)) || controller.isItemRefreshing(item.id);
  const showManualBtn = Boolean(
    rev && rev.can_check === true && !demoMode && controller.canReview && !isChecking && rev.status !== 'unmatched',
  );
  const manualBtnLabel = rev?.status === 'ready'
    ? '刷新资料'
    : rev?.status === 'partial'
      ? '补齐资料'
      : rev?.status === 'miss' || rev?.status === 'error'
        ? '重试补资料'
        : '按番号补资料';
  const statusText = !rev
    ? ''
    : controller.isItemRefreshing(item.id)
      ? '正在提交补资料…'
      : rev.status === 'queued'
        ? '排队补资料…'
        : rev.status === 'checking'
          ? '正在补资料…'
          : rev.status === 'partial'
            ? '部分资料'
            : rev.status === 'miss'
              ? '暂未查到资料'
              : rev.status === 'error'
                ? '补资料失败'
                : rev.status === 'unmatched'
                  ? '暂不支持按番号补查'
                  : '';
  return { rev, isChecking, showManualBtn, manualBtnLabel, statusText };
}

export async function postPoolReview(payload: PoolReviewRequest, signal?: AbortSignal): Promise<unknown> {
  return transport.request<unknown>('/api/v1/pool/review', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
}

function reviewErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && /[\u4e00-\u9fff]/.test(err.message) && err.message.length <= 80) return err.message;
  return fallback;
}

export interface UsePoolReviewOptions {
  active: boolean;
  authorized: boolean;
  authKey: string;
  bossMode: boolean;
  demoMode: boolean;
  poolView: 'cards' | 'swipe';
  pageScopeKey: string;
  items: ReadonlyArray<PoolReviewItemFields & { id: number; state?: string }>;
  activeSwipeId?: number | null;
  reviewSettings?: PoolReviewSettings | null;
  refreshingPool: boolean;
  onRefresh: () => Promise<unknown> | void;
  pushToast: (msg: string, tone?: 'accent' | 'info' | 'danger') => void;
}

export interface PoolReviewController {
  pageVisible: boolean;
  canLoadImages: boolean;
  canReview: boolean;
  autoEnabled: boolean;
  canManageAuto: boolean;
  togglingAuto: boolean;
  confirmEnableOpen: boolean;
  confirmItemId: number | null;
  isItemRefreshing: (id: number) => boolean;
  registerVisibleNode: (id: number) => (node: HTMLElement | null) => void;
  onClickAutoToggle: () => void;
  confirmEnableAuto: () => Promise<void>;
  cancelConfirmEnable: () => void;
  requestManualCheck: (id: number) => void;
  confirmManualCheck: (id: number) => Promise<void>;
  cancelConfirmManual: () => void;
}

export function usePoolReviewController(options: UsePoolReviewOptions): PoolReviewController {
  const {
    active, authorized, authKey, bossMode, demoMode, poolView, pageScopeKey,
    items, activeSwipeId, reviewSettings, refreshingPool, onRefresh, pushToast,
  } = options;

  const [pageVisible, setPageVisible] = useState<boolean>(() =>
    typeof document === 'undefined' ? true : document.visibilityState !== 'hidden',
  );
  const [ackedAuthKey, setAckedAuthKey] = useState<string>('');
  const [confirmEnableOpen, setConfirmEnableOpen] = useState(false);
  const [confirmItemId, setConfirmItemId] = useState<number | null>(null);
  const [togglingAuto, setTogglingAuto] = useState(false);
  const [refreshingIds, setRefreshingIds] = useState<Record<number, boolean>>({});
  const [enableRefreshTick, setEnableRefreshTick] = useState(0);

  const autoEnabled = Boolean(reviewSettings?.enabled);
  const canManageAuto = authorized && Boolean(reviewSettings?.can_manage) && !demoMode;
  const acknowledged = autoEnabled || ackedAuthKey === authKey;
  const canReview = active && authorized && !bossMode && !demoMode && pageVisible;
  const canLoadImages = !bossMode && pageVisible;

  const liveRef = useRef({
    gen: 0, authKey, canReview, autoEnabled, poolView, activeSwipeId: activeSwipeId ?? null,
    refreshingPool, onRefresh, pushToast,
    itemsById: new Map<number, PoolReviewItemFields & { id: number; state?: string }>(),
  });
  const nextMap = new Map<number, PoolReviewItemFields & { id: number; state?: string }>();
  for (const it of items) nextMap.set(it.id, it);
  liveRef.current.authKey = authKey;
  liveRef.current.canReview = canReview;
  liveRef.current.autoEnabled = autoEnabled;
  liveRef.current.poolView = poolView;
  liveRef.current.activeSwipeId = activeSwipeId ?? null;
  liveRef.current.refreshingPool = refreshingPool;
  liveRef.current.onRefresh = onRefresh;
  liveRef.current.pushToast = pushToast;
  liveRef.current.itemsById = nextMap;

  const observedNodesRef = useRef<Map<number, HTMLElement>>(new Map());
  const nodeToIdRef = useRef<WeakMap<Element, number>>(new WeakMap());
  const refCallbacksRef = useRef<Map<number, (node: HTMLElement | null) => void>>(new Map());
  const visibleIdsRef = useRef<Set<number>>(new Set());
  const pendingVisibleIdsRef = useRef<Set<number>>(new Set());
  const sentVisibleIdsRef = useRef<Set<number>>(new Set());
  const inFlightManualRef = useRef<Set<number>>(new Set());
  const inFlightVisibleRef = useRef(false);
  const visibleTimerRef = useRef<number | null>(null);
  const visibleAbortRef = useRef<AbortController | null>(null);
  const manualAbortsRef = useRef<Set<AbortController>>(new Set());
  const toggleAbortRef = useRef<AbortController | null>(null);
  const observerRef = useRef<IntersectionObserver | null>(null);
  const pollRoundsRef = useRef(0);
  const pollFailStreakRef = useRef(0);
  const pollCooldownUntilRef = useRef(0);
  const visibleFailStreakRef = useRef(0);
  const visibleCooldownUntilRef = useRef(0);
  const awaitingEnableRefreshRef = useRef(false);
  const prevAutoEnabledRef = useRef(autoEnabled);

  useEffect(() => {
    if (typeof document === 'undefined') return;
    const onVis = () => setPageVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, []);

  const abortVisible = useCallback(() => {
    if (visibleTimerRef.current !== null) {
      window.clearTimeout(visibleTimerRef.current);
      visibleTimerRef.current = null;
    }
    visibleAbortRef.current?.abort();
    visibleAbortRef.current = null;
    inFlightVisibleRef.current = false;
  }, []);

  const isCurrentlyVisibleId = (id: number): boolean => {
    const live = liveRef.current;
    if (live.poolView === 'swipe') return live.activeSwipeId === id;
    return visibleIdsRef.current.has(id) && Boolean(observedNodesRef.current.get(id)?.isConnected);
  };

  const flushVisibleQueue = useCallback(() => {
    if (visibleTimerRef.current !== null) {
      window.clearTimeout(visibleTimerRef.current);
      visibleTimerRef.current = null;
    }
    const live = liveRef.current;
    if (
      !live.canReview ||
      !live.autoEnabled ||
      awaitingEnableRefreshRef.current ||
      inFlightVisibleRef.current ||
      Date.now() < visibleCooldownUntilRef.current
    ) return;

    const batch: number[] = [];
    for (const id of Array.from(pendingVisibleIdsRef.current)) {
      pendingVisibleIdsRef.current.delete(id);
      if (!isCurrentlyVisibleId(id) || sentVisibleIdsRef.current.has(id) || inFlightManualRef.current.has(id)) continue;
      const item = live.itemsById.get(id);
      if (!item || !isPoolReviewAutoCandidate(item)) continue;
      batch.push(id);
      if (batch.length >= VISIBLE_BATCH_LIMIT) break;
    }
    if (batch.length === 0) return;

    for (const id of batch) sentVisibleIdsRef.current.add(id);
    const ctrl = new AbortController();
    visibleAbortRef.current = ctrl;
    inFlightVisibleRef.current = true;
    const snapGen = live.gen;
    const snapAuth = live.authKey;
    pollRoundsRef.current = 0;

    void postPoolReview({ action: 'visible', ids: batch, confirm: false }, ctrl.signal)
      .then(() => {
        const cur = liveRef.current;
        if (ctrl.signal.aborted || snapGen !== cur.gen || snapAuth !== cur.authKey || !cur.canReview) return;
        visibleFailStreakRef.current = 0;
        visibleCooldownUntilRef.current = 0;
        void cur.onRefresh();
      })
      .catch(() => {
        if (ctrl.signal.aborted || snapGen !== liveRef.current.gen || snapAuth !== liveRef.current.authKey) return;
        visibleFailStreakRef.current += 1;
        visibleCooldownUntilRef.current =
          Date.now() + Math.min(VISIBLE_FAIL_COOLDOWN_MAX_MS, VISIBLE_FAIL_COOLDOWN_MS * visibleFailStreakRef.current);
        pendingVisibleIdsRef.current.clear();
      })
      .finally(() => {
        if (visibleAbortRef.current === ctrl) {
          visibleAbortRef.current = null;
          inFlightVisibleRef.current = false;
        }
        const cur = liveRef.current;
        if (
          !ctrl.signal.aborted &&
          snapGen === cur.gen &&
          snapAuth === cur.authKey &&
          cur.canReview &&
          cur.autoEnabled &&
          !awaitingEnableRefreshRef.current &&
          Date.now() >= visibleCooldownUntilRef.current &&
          pendingVisibleIdsRef.current.size > 0
        ) {
          visibleTimerRef.current = window.setTimeout(flushVisibleQueue, VISIBLE_NEXT_BATCH_MS);
        }
      });
  }, []);

  const enqueueVisibleId = useCallback((id: number) => {
    const live = liveRef.current;
    if (!live.canReview || !live.autoEnabled || awaitingEnableRefreshRef.current || Date.now() < visibleCooldownUntilRef.current) return;
    if (!isCurrentlyVisibleId(id) || sentVisibleIdsRef.current.has(id) || inFlightManualRef.current.has(id) || pendingVisibleIdsRef.current.has(id)) return;
    const item = live.itemsById.get(id);
    if (!item || !isPoolReviewAutoCandidate(item)) return;
    pendingVisibleIdsRef.current.add(id);
    if (!inFlightVisibleRef.current && visibleTimerRef.current === null) {
      visibleTimerRef.current = window.setTimeout(flushVisibleQueue, VISIBLE_DEBOUNCE_MS);
    }
  }, [flushVisibleQueue]);

  useEffect(() => {
    if (typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const id = nodeToIdRef.current.get(entry.target);
          if (!id) continue;
          if (entry.isIntersecting) {
            visibleIdsRef.current.add(id);
            enqueueVisibleId(id);
          } else {
            visibleIdsRef.current.delete(id);
            pendingVisibleIdsRef.current.delete(id);
          }
        }
      },
      { rootMargin: '0px', threshold: 0.1 },
    );
    observerRef.current = observer;
    for (const node of observedNodesRef.current.values()) observer.observe(node);
    return () => {
      observer.disconnect();
      if (observerRef.current === observer) observerRef.current = null;
    };
  }, [enqueueVisibleId]);

  const registerVisibleNode = useCallback((id: number) => {
    let cb = refCallbacksRef.current.get(id);
    if (cb) return cb;
    cb = (node: HTMLElement | null) => {
      const prev = observedNodesRef.current.get(id);
      if (prev === node) return;
      if (prev) {
        observerRef.current?.unobserve(prev);
        observedNodesRef.current.delete(id);
        visibleIdsRef.current.delete(id);
        pendingVisibleIdsRef.current.delete(id);
      }
      if (node) {
        nodeToIdRef.current.set(node, id);
        observedNodesRef.current.set(id, node);
        observerRef.current?.observe(node);
      } else {
        refCallbacksRef.current.delete(id);
      }
    };
    refCallbacksRef.current.set(id, cb);
    return cb;
  }, []);

  // Strict account / auth-loss isolation: abort everything and drop all per-account state.
  useEffect(() => {
    liveRef.current.gen += 1;
    abortVisible();
    toggleAbortRef.current?.abort();
    toggleAbortRef.current = null;
    for (const ctrl of manualAbortsRef.current) ctrl.abort();
    manualAbortsRef.current.clear();
    inFlightManualRef.current.clear();
    sentVisibleIdsRef.current.clear();
    pendingVisibleIdsRef.current.clear();
    pollRoundsRef.current = 0;
    pollFailStreakRef.current = 0;
    pollCooldownUntilRef.current = 0;
    visibleFailStreakRef.current = 0;
    visibleCooldownUntilRef.current = 0;
    awaitingEnableRefreshRef.current = false;
    setConfirmEnableOpen(false);
    setConfirmItemId(null);
    setTogglingAuto(false);
    setRefreshingIds({});
  }, [authKey, authorized, abortVisible]);

  // Reset per-page visible tracking when changing channel/filter/search/page/view.
  useEffect(() => {
    abortVisible();
    sentVisibleIdsRef.current.clear();
    pendingVisibleIdsRef.current.clear();
    pollRoundsRef.current = 0;
    pollFailStreakRef.current = 0;
    pollCooldownUntilRef.current = 0;
    visibleFailStreakRef.current = 0;
    visibleCooldownUntilRef.current = 0;
    setConfirmItemId(null);
    setConfirmEnableOpen(false);
  }, [pageScopeKey, abortVisible]);

  // Single unified effect for auto-enrichment pause/resume, fresh enable after list refresh, and swipe current card.
  const autoCandidateSig = items.filter(isPoolReviewAutoCandidate).map((it) => it.id).join(',');
  useEffect(() => {
    const freshlyEnabled = !prevAutoEnabledRef.current && autoEnabled;
    prevAutoEnabledRef.current = autoEnabled;
    if (!canReview || !autoEnabled) {
      abortVisible();
      pendingVisibleIdsRef.current.clear();
      return;
    }
    if (awaitingEnableRefreshRef.current) return;
    if (freshlyEnabled) {
      sentVisibleIdsRef.current.clear();
      pendingVisibleIdsRef.current.clear();
      visibleFailStreakRef.current = 0;
      visibleCooldownUntilRef.current = 0;
    }
    if (poolView === 'swipe') {
      pendingVisibleIdsRef.current.clear();
      if (activeSwipeId && activeSwipeId > 0) enqueueVisibleId(activeSwipeId);
      return;
    }
    for (const id of visibleIdsRef.current) enqueueVisibleId(id);
  }, [canReview, autoEnabled, poolView, activeSwipeId, autoCandidateSig, enableRefreshTick, enqueueVisibleId, abortVisible]);

  useEffect(() => {
    if (confirmItemId !== null && !liveRef.current.itemsById.has(confirmItemId)) setConfirmItemId(null);
  }, [items, confirmItemId]);

  // Low-frequency polling strictly for queued/checking items while visible & authorized, with error cooldown.
  const hasQueuedOrChecking = hasActivePoolReview(
    poolView === 'swipe'
      ? items.filter((it) => activeSwipeId != null && it.id === activeSwipeId)
      : items,
  );
  useEffect(() => {
    if (!canReview || !hasQueuedOrChecking) return;
    const snapGen = liveRef.current.gen;
    const snapAuth = liveRef.current.authKey;
    const timer = window.setInterval(() => {
      const cur = liveRef.current;
      if (
        !cur.canReview ||
        cur.refreshingPool ||
        pollRoundsRef.current >= REVIEW_POLL_MAX_ROUNDS ||
        Date.now() < pollCooldownUntilRef.current
      ) return;
      pollRoundsRef.current += 1;
      void Promise.resolve(cur.onRefresh())
        .then((res) => {
          if (snapGen !== liveRef.current.gen || snapAuth !== liveRef.current.authKey) return;
          if (res && typeof res === 'object' && 'isError' in res && (res as { isError?: boolean }).isError) {
            pollFailStreakRef.current += 1;
            pollCooldownUntilRef.current =
              Date.now() + Math.min(VISIBLE_FAIL_COOLDOWN_MAX_MS, REVIEW_POLL_FAIL_COOLDOWN_MS * pollFailStreakRef.current);
          } else {
            pollFailStreakRef.current = 0;
            pollCooldownUntilRef.current = 0;
          }
        })
        .catch(() => {
          if (snapGen !== liveRef.current.gen || snapAuth !== liveRef.current.authKey) return;
          pollFailStreakRef.current += 1;
          pollCooldownUntilRef.current =
            Date.now() + Math.min(VISIBLE_FAIL_COOLDOWN_MAX_MS, REVIEW_POLL_FAIL_COOLDOWN_MS * pollFailStreakRef.current);
        });
    }, REVIEW_POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [canReview, hasQueuedOrChecking]);

  useEffect(() => () => {
    liveRef.current.gen += 1;
    abortVisible();
    toggleAbortRef.current?.abort();
    for (const ctrl of manualAbortsRef.current) ctrl.abort();
    manualAbortsRef.current.clear();
    observerRef.current?.disconnect();
  }, [abortVisible]);

  const sendToggleAuto = useCallback(async (action: 'enable' | 'disable') => {
    const live = liveRef.current;
    if (!live.canReview || toggleAbortRef.current) return;
    const ctrl = new AbortController();
    toggleAbortRef.current = ctrl;
    const snapGen = live.gen;
    const snapAuth = live.authKey;
    if (action === 'enable') {
      // 开启显式授权后必须先重取列表拿到最新 review.auto，再允许发 visible。
      awaitingEnableRefreshRef.current = true;
      abortVisible();
      pendingVisibleIdsRef.current.clear();
    }
    setTogglingAuto(true);
    try {
      await postPoolReview({ action, ids: [], confirm: true }, ctrl.signal);
      if (ctrl.signal.aborted || snapGen !== liveRef.current.gen || snapAuth !== liveRef.current.authKey) return;
      if (action === 'enable') {
        setAckedAuthKey(snapAuth);
        setConfirmEnableOpen(false);
        sentVisibleIdsRef.current.clear();
        visibleFailStreakRef.current = 0;
        visibleCooldownUntilRef.current = 0;
        pollRoundsRef.current = 0;
        pollFailStreakRef.current = 0;
        pollCooldownUntilRef.current = 0;
      }
      liveRef.current.pushToast(action === 'enable' ? '已开启待挑选自动补资料' : '已关闭待挑选自动补资料', action === 'enable' ? 'accent' : 'info');
      await liveRef.current.onRefresh();
      if (action === 'enable' && !ctrl.signal.aborted && snapGen === liveRef.current.gen && snapAuth === liveRef.current.authKey) {
        awaitingEnableRefreshRef.current = false;
        setEnableRefreshTick((t) => t + 1);
      }
    } catch (err) {
      if (ctrl.signal.aborted || snapGen !== liveRef.current.gen || snapAuth !== liveRef.current.authKey) return;
      liveRef.current.pushToast(reviewErrorMessage(err, action === 'enable' ? '开启自动补资料失败，请稍后重试' : '关闭自动补资料失败，请稍后重试'), 'danger');
    } finally {
      if (toggleAbortRef.current === ctrl) toggleAbortRef.current = null;
      if (action === 'enable') awaitingEnableRefreshRef.current = false;
      if (snapGen === liveRef.current.gen && snapAuth === liveRef.current.authKey) setTogglingAuto(false);
    }
  }, [abortVisible]);

  const onClickAutoToggle = useCallback(() => {
    if (!canManageAuto || !canReview || togglingAuto) return;
    setConfirmEnableOpen(false);
    setConfirmItemId(null);
    void sendToggleAuto(autoEnabled ? 'disable' : 'enable');
  }, [canManageAuto, canReview, togglingAuto, autoEnabled, sendToggleAuto]);

  const confirmEnableAuto = useCallback(async () => {
    if (!canManageAuto || !canReview || togglingAuto) return;
    await sendToggleAuto('enable');
  }, [canManageAuto, canReview, togglingAuto, sendToggleAuto]);

  const cancelConfirmEnable = useCallback(() => setConfirmEnableOpen(false), []);

  const executeManualCheck = useCallback(async (id: number) => {
    const live = liveRef.current;
    if (!live.canReview || inFlightManualRef.current.has(id)) return;
    if (!live.itemsById.get(id)?.review?.can_check) return;
    const ctrl = new AbortController();
    manualAbortsRef.current.add(ctrl);
    inFlightManualRef.current.add(id);
    const snapGen = live.gen;
    const snapAuth = live.authKey;
    pollRoundsRef.current = 0;
    setConfirmItemId((cur) => (cur === id ? null : cur));
    setRefreshingIds((prev) => ({ ...prev, [id]: true }));
    try {
      await postPoolReview({ action: 'refresh', ids: [id], confirm: true }, ctrl.signal);
      if (ctrl.signal.aborted || snapGen !== liveRef.current.gen || snapAuth !== liveRef.current.authKey) return;
      setAckedAuthKey(snapAuth);
      sentVisibleIdsRef.current.add(id);
      liveRef.current.pushToast('已提交按番号补资料，结果将自动更新', 'info');
      await liveRef.current.onRefresh();
    } catch (err) {
      if (ctrl.signal.aborted || snapGen !== liveRef.current.gen || snapAuth !== liveRef.current.authKey) return;
      liveRef.current.pushToast(reviewErrorMessage(err, '补查资料失败，不影响继续挑选'), 'danger');
    } finally {
      manualAbortsRef.current.delete(ctrl);
      inFlightManualRef.current.delete(id);
      if (snapGen === liveRef.current.gen && snapAuth === liveRef.current.authKey) {
        setRefreshingIds((prev) => {
          if (!prev[id]) return prev;
          const next = { ...prev };
          delete next[id];
          return next;
        });
      }
    }
  }, []);

  const requestManualCheck = useCallback((id: number) => {
    if (!canReview || inFlightManualRef.current.has(id)) return;
    if (!liveRef.current.itemsById.get(id)?.review?.can_check) return;
    setConfirmEnableOpen(false);
    setConfirmItemId(null);
    setAckedAuthKey(liveRef.current.authKey);
    void executeManualCheck(id);
  }, [canReview, executeManualCheck]);

  const confirmManualCheck = useCallback(async (id: number) => {
    setAckedAuthKey(liveRef.current.authKey);
    await executeManualCheck(id);
  }, [executeManualCheck]);

  const cancelConfirmManual = useCallback(() => setConfirmItemId(null), []);
  const isItemRefreshing = useCallback((id: number) => Boolean(refreshingIds[id]), [refreshingIds]);

  return {
    pageVisible, canLoadImages, canReview, autoEnabled, canManageAuto, togglingAuto,
    confirmEnableOpen, confirmItemId, isItemRefreshing, registerVisibleNode,
    onClickAutoToggle, confirmEnableAuto, cancelConfirmEnable,
    requestManualCheck, confirmManualCheck, cancelConfirmManual,
  };
}

export const PoolReviewAutoToggle: React.FC<{ controller: PoolReviewController; disabled?: boolean }> = ({
  controller, disabled,
}) => {
  if (!controller.canManageAuto) return null;
  return (
    <GlassCapsule
      size="sm"
      active={controller.autoEnabled}
      aria-pressed={controller.autoEnabled}
      aria-expanded={!controller.autoEnabled ? controller.confirmEnableOpen : undefined}
      disabled={Boolean(disabled) || controller.togglingAuto}
      onClick={controller.onClickAutoToggle}
      title={controller.autoEnabled ? '浏览待挑选列表时自动按番号补齐缺失资料，点击关闭' : '开启后在浏览待挑选列表时自动按番号补资料'}
    >
      <Sparkles className="size-3.5" />
      {controller.togglingAuto ? '切换中…' : controller.autoEnabled ? '自动补资料 · 开' : '自动补资料'}
    </GlassCapsule>
  );
};

export const PoolReviewEnableConfirmBanner: React.FC<{ controller: PoolReviewController }> = ({ controller }) => {
  if (!controller.canManageAuto || controller.autoEnabled) return null;
  return (
    <div role="region" aria-label="开启自动按番号补资料"
      className="glass-card flex flex-wrap items-center justify-between gap-2.5 border-[var(--stroke-hi)] px-3.5 py-2.5 text-xs">
      <p className="min-w-0 grow basis-64 leading-relaxed text-[var(--text-dim)]">
        自动补资料已关闭。开启后，浏览时会按番号联网查找封面和简介，保留你的选择，不会发起下载。
      </p>
      <div className="flex shrink-0 items-center gap-1.5">
        <GlassCapsule size="sm" active disabled={controller.togglingAuto} onClick={() => void controller.confirmEnableAuto()}>
          {controller.togglingAuto ? '开启中…' : '一键开启自动补资料'}
        </GlassCapsule>
      </div>
    </div>
  );
};

export const PoolReviewCover: React.FC<{
  authKey: string;
  itemId: number;
  cover?: string | null;
  number: string;
  fallbackHint?: string;
  swipe: boolean;
  canLoadImages: boolean;
  onOpenPreview?: (trigger: HTMLElement | null) => void;
  onCopyNumber?: (number: string) => void;
  topLeft: React.ReactNode;
  topRight: React.ReactNode;
  bottomRight: React.ReactNode;
}> = ({
  authKey, itemId, cover, number, fallbackHint, swipe, canLoadImages,
  onOpenPreview, onCopyNumber, topLeft, topRight, bottomRight,
}) => {
  const safePath = getSafePoolCoverPath(cover);
  const coverSig = `${authKey}|${itemId}|${safePath}`;
  const [failedSig, setFailedSig] = useState('');
  const showImage = Boolean(canLoadImages && safePath && failedSig !== coverSig);

  if (!showImage) {
    return (
      <div className={`relative overflow-hidden border-b border-[var(--stroke)] bg-linear-to-r from-[var(--soft)]/45 via-[var(--card)] to-[var(--card)] ${swipe ? 'px-4 py-2.5' : 'px-3 py-2'}`}>
        {onOpenPreview && (
          <button
            type="button"
            aria-label={`查看 ${number} 完整资料`}
            onClick={(e) => onOpenPreview(e.currentTarget)}
            className="absolute inset-0 z-0 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--ink)]"
          />
        )}
        <div className="pointer-events-none relative z-10 flex items-center justify-between gap-2 text-[11px] font-medium">
          <div className="flex min-w-0 flex-1 items-center gap-1.5">
            {topLeft}
            {onCopyNumber ? (
              <button
                type="button"
                title={`点击复制番号 ${number}`}
                onClick={(e) => {
                  e.stopPropagation();
                  onCopyNumber(number);
                }}
                className="pointer-events-auto truncate rounded-md px-1 py-0.5 font-mono text-[11px] text-[var(--ink)] hover:bg-white/10 cursor-pointer"
              >
                {number}
              </button>
            ) : (
              <span className="truncate font-mono text-[11px] text-[var(--ink)]">{number}</span>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {bottomRight && <span className="shrink-0 text-[11px] text-[var(--text-dim)] tabular-nums">{bottomRight}</span>}
            <div className="pointer-events-auto flex shrink-0 items-center gap-1.5">{topRight}</div>
          </div>
        </div>
        {fallbackHint && (
          <p className="pointer-events-none relative z-10 mt-1 truncate text-[11px] text-[var(--text-dim)]">
            {fallbackHint}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="relative aspect-[16/9] overflow-hidden bg-[var(--card)]">
      <ReviewArtwork
        key={coverSig}
        url={safePath}
        alt={number}
        loading="eager"
        onUnavailable={() => setFailedSig(coverSig)}
        className="absolute inset-0 h-full w-full object-cover object-[50%_20%]"
      />
      {onOpenPreview && (
        <button
          type="button"
          aria-label={`查看 ${number} 完整资料`}
          onClick={(e) => onOpenPreview(e.currentTarget)}
          className="absolute inset-0 z-0 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--ink)]"
        />
      )}
      <div className="pointer-events-none relative z-10 flex items-start justify-between gap-1.5 p-2.5 text-[11px] font-medium">
        <div className="flex min-w-0 items-center gap-1.5">{topLeft}</div>
        <div className="pointer-events-auto flex shrink-0 items-center gap-1.5">{topRight}</div>
      </div>
      <div className="pointer-events-none absolute inset-x-0 bottom-0 z-10 flex items-end justify-between gap-2 bg-linear-to-t from-[var(--bg-root)]/90 to-transparent px-3 pt-8 pb-2.5">
        {onCopyNumber ? (
          <button
            type="button"
            title={`点击复制番号 ${number}`}
            onClick={(e) => {
              e.stopPropagation();
              onCopyNumber(number);
            }}
            className="pointer-events-auto truncate rounded-md px-1 -ml-1 py-0.5 font-mono text-xs font-bold tracking-wide text-white hover:bg-white/15 hover:text-[var(--ink)] transition-colors cursor-pointer"
          >
            {number}
          </button>
        ) : (
          <strong className="truncate font-mono text-xs tracking-wide">{number}</strong>
        )}
        <span className="shrink-0 text-xs tabular-nums">{bottomRight}</span>
      </div>
    </div>
  );
};

export const PoolReviewCardDetails: React.FC<{
  item: PoolReviewItemFields & { id: number; actor_name?: string; state?: string; matched_item_id?: number; owned?: boolean };
  number: string;
  channelSource?: string;
  swipe: boolean;
  demoMode: boolean;
  busy: boolean;
  controller: PoolReviewController;
  onOpenPreview: (trigger: HTMLElement | null) => void;
  onOpenArchive?: (itemId: number, hasFiles: boolean) => void;
}> = ({ item, number, channelSource, swipe, demoMode, busy, controller, onOpenPreview, onOpenArchive }) => {
  const [plotExpanded, setPlotExpanded] = useState(false);
  useEffect(() => { setPlotExpanded(false); }, [item.id]);

  const { actors, studio, series, tags } = resolveActorsAndTags(item, number);
  const maxActors = swipe ? 4 : 2;
  const actorsText = actors.length > 0
    ? `${actors.slice(0, maxActors).join(' · ')}${actors.length > maxActors ? ` 等 ${actors.length} 人` : ''}`
    : '';
  const release = formatPoolReleaseDate(item.release_date);
  const runtimeLabel = formatPoolReviewDuration(item.runtime_sec);
  const metaParts = [
    actorsText,
    swipe ? release.text : '',
    runtimeLabel,
    studio,
    series,
  ].filter(Boolean);

  const maxTags = swipe ? 5 : 3;
  const visibleTags = tags.slice(0, maxTags);
  const extraTagCount = tags.length - visibleTags.length;
  const plot = typeof item.plot === 'string' ? item.plot.replace(RAW_URI_RE, '').trim() : '';
  const canExpandPlot = plot.length > (swipe ? 96 : 52) || plot.includes('\n');

  const work = item.work ?? null;
  const workStatus = sanitizeText(work?.status_label);
  const workProgress = sanitizeText(work?.progress_label);
  const rawWorkStage = sanitizeText(work?.stage).toLowerCase();
  const workStageLabel = formatWorkStageLabel(work?.stage);
  const showCardStage = Boolean(
    shouldShowWorkStage(workStageLabel, workStatus, workProgress) &&
    (!workStatus || ['queued', 'verify', 'uncertain', 'ignored'].includes(rawWorkStage)),
  );
  const ownedMarks = dedupeTextList(work?.marks);
  const mentionedMarks = dedupeTextList(work?.new_marks);
  const originCount = typeof work?.origin_count === 'number' && work.origin_count > 1 ? work.origin_count : 0;
  const archiveItemId = resolvePoolArchiveItemId(item);
  const canOpenArchive = Boolean(archiveItemId > 0 && onOpenArchive && (work?.archived || item.owned));
  const archiveHasFiles = work ? work.availability !== 'none' : Boolean(item.owned);

  const { rev, isChecking, showManualBtn, manualBtnLabel, statusText } = getReviewActionMeta(item, controller, demoMode);
  const rawSourcesText = formatPoolReviewSources(rev?.sources);
  const sourcesText = rawSourcesText && channelSource && rawSourcesText.toLowerCase() === channelSource.trim().toLowerCase()
    ? ''
    : rawSourcesText;
  const ratingInfo = resolveRatingWithSource(rev?.rating, rev?.field_sources);
  const reasonPreview = dedupeTextList(rev?.reasons)[0] || '';
  const showConfirm = controller.confirmItemId === item.id && showManualBtn;
  const primaryStatusText = workStatus || (showCardStage ? workStageLabel : '');
  const primaryStatusIsStageWarn = !workStatus && showCardStage && ['queued', 'verify', 'uncertain'].includes(rawWorkStage);
  const hasSecondaryStatusRow = Boolean(
    (workStatus && showCardStage) ||
    workProgress ||
    originCount > 0 ||
    ownedMarks.length > 0 ||
    mentionedMarks.length > 0,
  );

  return (
    <div className="min-w-0 space-y-1.5">
      {(primaryStatusText || ratingInfo.display || canOpenArchive) && (
        <div className="flex items-center justify-between gap-2 text-[11px] leading-4">
          <div className="flex min-w-0 items-center gap-1.5 overflow-hidden">
            {primaryStatusText && (
              <span
                className={`truncate rounded-full px-2 py-0.5 font-medium ${
                  primaryStatusIsStageWarn
                    ? 'bg-[var(--gold)]/15 text-[var(--gold)]'
                    : work?.archived && workStatus
                      ? 'bg-[var(--soft)] text-[var(--ink)]'
                      : 'bg-[var(--stroke)] text-[var(--text-dim)]'
                }`}
                title={primaryStatusText}
              >
                {primaryStatusText}
              </span>
            )}
            {ratingInfo.display && (
              <span className="shrink-0 truncate rounded-full bg-[var(--stroke)] px-2 py-0.5 text-[var(--gold)] tabular-nums" title={ratingInfo.display}>
                {ratingInfo.display}
              </span>
            )}
          </div>
          {canOpenArchive && (
            <button
              type="button"
              onClick={() => onOpenArchive?.(archiveItemId, archiveHasFiles)}
              className="shrink-0 cursor-pointer whitespace-nowrap text-[var(--ink)] hover:underline"
            >
              {archiveHasFiles ? '影片详情 ›' : '作品详情 ›'}
            </button>
          )}
        </div>
      )}

      {hasSecondaryStatusRow && (
        <div className="flex flex-wrap items-center gap-1 text-[10.5px] leading-4">
          {workStatus && showCardStage && (
            <span className={`rounded-full px-2 py-0.5 font-medium ${['queued', 'verify', 'uncertain'].includes(rawWorkStage) ? 'bg-[var(--gold)]/15 text-[var(--gold)]' : 'bg-[var(--stroke)] text-[var(--text-dim)]'}`}>
              {workStageLabel}
            </span>
          )}
          {workProgress && (
            <span className="max-w-full truncate rounded-full border border-[var(--stroke-hi)] bg-[var(--bg-root)]/45 px-2 py-0.5 text-[var(--text-dim)]" title={workProgress}>
              {workProgress}
            </span>
          )}
          {originCount > 0 && (
            <span className="rounded-full bg-[var(--stroke)] px-1.5 py-0.5 text-[var(--text-dim)] tabular-nums">
              {originCount} 处线索
            </span>
          )}
          {ownedMarks.length > 0 && (
            <span
              className="max-w-full truncate rounded-full bg-[var(--stroke)] px-1.5 py-0.5 text-[var(--text-dim)]"
              title={`已收版本标记：${ownedMarks.join('、')}`}
            >
              已收：{ownedMarks.slice(0, swipe ? 3 : 2).join('/')}
            </span>
          )}
          {mentionedMarks.length > 0 && (
            <span
              className="max-w-full truncate rounded-full bg-[var(--soft)] px-1.5 py-0.5 text-[var(--ink)]"
              title={`来源提及版本：${mentionedMarks.join('、')}（未与已收合并为同一实测版本）`}
            >
              来源提及：{mentionedMarks.slice(0, swipe ? 3 : 2).join('/')}
            </span>
          )}
        </div>
      )}

      {metaParts.length > 0 && (
        <p
          className={`${swipe ? 'line-clamp-2' : 'line-clamp-1'} break-words text-[11px] leading-4 text-[var(--text-dim)] tabular-nums`}
          title={actors.length > maxActors ? `${actors.join('、')}${studio ? ` · ${studio}` : ''}` : undefined}
        >
          {metaParts.join(' · ')}
        </p>
      )}

      {reasonPreview && (!plot || swipe) && (
        <p className="truncate text-[11px] text-[var(--text-dim)]" title={reasonPreview}>
          依据：{reasonPreview}
        </p>
      )}

      {visibleTags.length > 0 && (
        <div className="flex flex-wrap items-center gap-1" title={extraTagCount > 0 ? tags.join(' · ') : undefined}>
          {visibleTags.map((tag) => (
            <span key={tag} className="max-w-full truncate rounded-md bg-[var(--stroke)] px-1.5 py-0.5 text-[10px] leading-3.5 text-[var(--text-dim)]">
              {tag}
            </span>
          ))}
          {extraTagCount > 0 && <span className="text-[10px] text-[var(--text-faint)] tabular-nums">+{extraTagCount}</span>}
        </div>
      )}

      {plot && (
        <div className="min-w-0 text-[11px] leading-relaxed text-[var(--text-dim)]">
          <p className={plotExpanded ? 'break-words whitespace-pre-line' : swipe ? 'line-clamp-3 break-words' : 'line-clamp-2 break-words'}>
            {plot}
          </p>
          {canExpandPlot && (
            <button
              type="button"
              aria-expanded={plotExpanded}
              onClick={() => setPlotExpanded((v) => !v)}
              className="mt-0.5 inline-flex cursor-pointer items-center gap-0.5 text-[11px] text-[var(--ink)] hover:underline"
            >
              {plotExpanded ? '收起简介' : '展开简介'}
              <ChevronDown className={`size-3 transition-transform ${plotExpanded ? 'rotate-180' : ''}`} />
            </button>
          )}
        </div>
      )}

      <div className="space-y-1.5 pt-0.5">
        <div className="flex items-center justify-between gap-2 text-[10.5px] leading-4">
          <span className="min-w-0 flex-1 truncate text-[var(--text-faint)]" title={[sourcesText ? `资料来源：${sourcesText}` : '', statusText].filter(Boolean).join(' · ') || undefined}>
            {isChecking ? (
              <span className="inline-flex items-center gap-1 text-[var(--ink)]">
                <RefreshCw className="size-3 animate-spin shrink-0" />
                {statusText}
              </span>
            ) : (
              [sourcesText ? `资料：${sourcesText}` : '', statusText].filter(Boolean).join(' · ')
            )}
          </span>
          <div className="flex shrink-0 items-center gap-1.5 whitespace-nowrap">
            <button
              type="button"
              onClick={(e) => onOpenPreview(e.currentTarget)}
              className="cursor-pointer rounded-full border border-[var(--stroke)] px-2 py-0.5 text-[10.5px] text-[var(--text-dim)] hover:border-[var(--ink)] hover:text-[var(--ink)]"
            >
              查看资料
            </button>
            {showManualBtn && (
              <button
                type="button"
                disabled={busy}
                aria-expanded={showConfirm || undefined}
                onClick={() => controller.requestManualCheck(item.id)}
                className="cursor-pointer rounded-full border border-[var(--stroke)] px-2 py-0.5 text-[10.5px] text-[var(--ink)] hover:border-[var(--ink)] hover:bg-[var(--soft)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                {manualBtnLabel}
              </button>
            )}
          </div>
        </div>
        {showConfirm && (
          <div role="region" aria-label={`确认按番号补查 ${number}`}
            className="space-y-1.5 rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-root)]/60 p-2 text-[11px]">
            <p className="leading-relaxed text-[var(--text-dim)]">
              仅用番号向已启用的资料源查询，补充档案空缺，保留你的选择。
            </p>
            <div className="flex flex-wrap items-center gap-1.5">
              <button type="button" disabled={busy} onClick={() => void controller.confirmManualCheck(item.id)}
                className="cursor-pointer rounded-full bg-[var(--soft)] px-2.5 py-0.5 font-medium text-[var(--ink)] hover:opacity-90 disabled:opacity-50">
                确认补查
              </button>
              <button type="button" disabled={busy} onClick={controller.cancelConfirmManual}
                className="cursor-pointer rounded-full bg-[var(--stroke)] px-2.5 py-0.5 text-[var(--text-dim)] hover:text-[var(--text-primary)]">
                取消
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

export const PoolReviewDialog: React.FC<{
  item: (PoolReviewItemFields & { id: number; canonical_key: string; number?: string; actor_name?: string; state?: string; matched_item_id?: number; owned?: boolean }) | null;
  authKey: string;
  number: string;
  channelDisplay: string;
  allOrigins?: string[];
  clueNotes?: string[];
  demoMode: boolean;
  busy: boolean;
  controller: PoolReviewController;
  onClose: () => void;
  onWant?: () => void;
  wantLabel?: string;
  onReject?: () => void;
  onDefer?: () => void;
  onOpenArchive?: (itemId: number, hasFiles: boolean) => void;
  onOpenLightbox?: (images: Array<{ url: string; title?: string }>, index: number) => void;
}> = ({
  item, authKey, number, channelDisplay, allOrigins, clueNotes = [],
  demoMode, busy, controller, onClose, onWant, wantLabel, onReject, onDefer, onOpenArchive, onOpenLightbox,
}) => {
  const [failedCoverSig, setFailedCoverSig] = useState('');
  const [failedStillSigs, setFailedStillSigs] = useState<Record<string, true>>({});
  const [showAllStills, setShowAllStills] = useState(false);

  useEffect(() => {
    setShowAllStills(false);
    setFailedStillSigs({});
  }, [authKey, item?.id]);

  if (!item) return null;

  const cleanedTitle = cleanPoolCardTitle(item.title, number);
  const displayTitle = cleanedTitle || number;
  const originalTitle = sanitizeText(item.review?.original_title);
  const { actors, studio, series, tags } = resolveActorsAndTags(item, number);
  const release = formatPoolReleaseDate(item.release_date);
  const runtimeBody = formatPoolReviewDuration(item.runtime_sec, false);
  const plot = typeof item.plot === 'string' ? item.plot.replace(RAW_URI_RE, '').trim() : '';

  const work = item.work ?? null;
  const workStatus = sanitizeText(work?.status_label);
  const workProgress = sanitizeText(work?.progress_label);
  const rawWorkStage = sanitizeText(work?.stage).toLowerCase();
  const workStageLabel = formatWorkStageLabel(work?.stage);
  const showWorkStage = shouldShowWorkStage(workStageLabel, workStatus, workProgress);
  const ownedMarks = dedupeTextList(work?.marks);
  const mentionedMarks = dedupeTextList(work?.new_marks);
  const hasDistinctMarkGroups = listsHaveDifference(ownedMarks, mentionedMarks);
  const archiveItemId = resolvePoolArchiveItemId(item);
  const canOpenArchive = Boolean(archiveItemId > 0 && onOpenArchive && (work?.archived || item.owned));
  const archiveHasFiles = work ? work.availability !== 'none' : Boolean(item.owned);

  const { rev, isChecking, showManualBtn, manualBtnLabel, statusText } = getReviewActionMeta(item, controller, demoMode);
  const sourcesText = formatPoolReviewSources(rev?.sources);
  const ratingInfo = resolveRatingWithSource(rev?.rating, rev?.field_sources);
  const reasons = dedupeTextList(rev?.reasons);
  const origins = dedupeTextList(allOrigins ? [channelDisplay, ...allOrigins] : [channelDisplay, ...(rev?.origins ?? [])]);
  const notes = dedupeTextList([...(rev?.notes ?? []), ...clueNotes]);
  const missingFields = dedupeTextList(rev?.missing).map((k) => FIELD_LABELS[k.toLowerCase()] || k);
  const reviewMessage = sanitizeText(rev?.message);
  const fieldSourceEntries = rev?.field_sources && typeof rev.field_sources === 'object'
    ? Object.entries(rev.field_sources)
        .map(([k, v]) => [FIELD_LABELS[k.toLowerCase()] || k, formatPoolReviewSources([v]) || sanitizeText(v)] as const)
        .filter(([, v]) => Boolean(v))
    : [];

  const firstSeenText = formatEvidenceIsoDate(work?.first_seen);
  const receivedAtText = formatEvidenceIsoDate(rev?.received_at);
  const availableAtText = formatEvidenceIsoDate(rev?.available_at);
  const evidenceDates: Array<{ label: string; value: string }> = [
    firstSeenText ? { label: '首次收录', value: firstSeenText } : null,
    receivedAtText ? { label: '收到线索', value: receivedAtText } : null,
    availableAtText ? { label: '片源到库', value: availableAtText } : null,
  ].filter((d): d is { label: string; value: string } => d !== null);

  const safeCover = getSafePoolCoverPath(item.cover);
  const coverSig = `${authKey}|${item.id}|${safeCover}`;
  const showCover = Boolean(controller.canLoadImages && safeCover && failedCoverSig !== coverSig);

  const safeStills = controller.canLoadImages
    ? Array.from(new Set((rev?.stills ?? []).map(getSafePoolCoverPath).filter(Boolean)))
        .filter((path) => !failedStillSigs[`${authKey}|${item.id}|${path}`])
    : [];
  const visibleStills = showAllStills ? safeStills : safeStills.slice(0, INITIAL_PREVIEW_STILLS);

  const facts: Array<{ label: string; value: string }> = [
    release.text ? { label: release.upcoming ? '预计发行' : '发行日期', value: release.text.replace(/^待发行\s+/, '') } : null,
    runtimeBody ? { label: '资料片长', value: runtimeBody } : null,
    series ? { label: '系列', value: series } : null,
    studio ? { label: '厂牌', value: studio } : null,
    ratingInfo.display ? { label: '评分', value: ratingInfo.display } : null,
    sourcesText ? { label: '资料来源', value: sourcesText } : null,
  ].filter((f): f is { label: string; value: string } => f !== null);

  const showConfirm = controller.confirmItemId === item.id && showManualBtn;
  const canDefer = Boolean(onDefer && isPoolReviewPendingState(item.state) && !demoMode &&
    !['queued', 'verify', 'uncertain', 'ignored'].includes(item.work?.stage ?? ''));
  const showStatusCard = Boolean(
    workStatus ||
    workProgress ||
    showWorkStage ||
    ownedMarks.length > 0 ||
    mentionedMarks.length > 0 ||
    (work?.origin_count ?? 0) > 0 ||
    (work?.resource_count ?? 0) > 0,
  );
  const headerMetaSummary = [showStatusCard ? '' : workStatus, release.text, ratingInfo.display].filter(Boolean);

  return (
    <GalleryDialog title={number} onClose={onClose}>
      <div className="min-w-0 space-y-4">
        {showCover && (
          <div className="relative overflow-hidden rounded-2xl border border-[var(--stroke)] bg-[var(--bg-root)]/60">
            <button
              type="button"
              onClick={() => onOpenLightbox?.([{ url: reviewArtworkUrl(safeCover), title: number }], 0)}
              className="block w-full cursor-zoom-in"
              aria-label={`查看大图 ${number}`}
            >
              <ReviewArtwork
                key={coverSig}
                url={safeCover}
                alt={displayTitle}
                loading="eager"
                onUnavailable={() => setFailedCoverSig(coverSig)}
                className="mx-auto max-h-[46dvh] w-full object-contain"
              />
            </button>
          </div>
        )}

        <div className="min-w-0 space-y-1.5">
          <h3 className="break-words text-base font-semibold leading-snug text-[var(--text-primary)] sm:text-lg">
            {displayTitle}
          </h3>
          {originalTitle && originalTitle.toLowerCase() !== displayTitle.toLowerCase() && (
            <p className="break-words text-xs leading-relaxed text-[var(--text-dim)]">原题：{originalTitle}</p>
          )}
          {headerMetaSummary.length > 0 && (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--text-dim)] tabular-nums">
              {headerMetaSummary.map((part, idx) => (
                <span key={`${idx}-${part}`} className={idx === 0 && work?.archived ? 'text-[var(--ink)]' : undefined}>
                  {idx > 0 ? `· ${part}` : part}
                </span>
              ))}
            </div>
          )}
        </div>

        {showStatusCard && (
          <div className="space-y-2 rounded-2xl border border-[var(--stroke)] bg-[var(--card)]/70 p-3 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              {workStatus && (
                <span className={`rounded-full px-2.5 py-0.5 font-medium ${work?.archived ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-[var(--stroke)] text-[var(--text-primary)]'}`}>
                  {workStatus}
                </span>
              )}
              {showWorkStage && (
                <span className={`rounded-full px-2 py-0.5 ${['queued', 'verify', 'uncertain'].includes(rawWorkStage) ? 'bg-[var(--gold)]/15 text-[var(--gold)]' : 'bg-[var(--stroke)] text-[var(--text-dim)]'}`}>
                  {workStageLabel}
                </span>
              )}
              {typeof work?.origin_count === 'number' && work.origin_count > 0 && (
                <span className="rounded-full bg-[var(--stroke)] px-2 py-0.5 text-[var(--text-dim)] tabular-nums">
                  发现来源 {work.origin_count} 处
                </span>
              )}
              {typeof work?.resource_count === 'number' && work.resource_count > 0 && (
                <span className="rounded-full bg-[var(--stroke)] px-2 py-0.5 text-[var(--text-dim)] tabular-nums">
                  记录资源 {work.resource_count} 条
                </span>
              )}
            </div>
            {ownedMarks.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="shrink-0 text-[11px] text-[var(--text-dim)]">已收版本</span>
                {ownedMarks.map((m) => (
                  <span key={`owned:${m}`} className="rounded-full bg-[var(--stroke)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]">
                    {m}
                  </span>
                ))}
              </div>
            )}
            {mentionedMarks.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="shrink-0 text-[11px] text-[var(--text-dim)]">来源提及</span>
                {mentionedMarks.map((m) => (
                  <span key={`mentioned:${m}`} className="rounded-full bg-[var(--soft)] px-2 py-0.5 text-[11px] text-[var(--ink)]">
                    {m}
                  </span>
                ))}
              </div>
            )}
            {hasDistinctMarkGroups && (
              <p className="text-[11px] leading-relaxed text-[var(--text-faint)]">
                已收标记与来源提及标记各自独立，不代表同一份实测版本。
              </p>
            )}
            {workProgress && <p className="break-words text-[var(--text-dim)]">进度：{workProgress}</p>}
          </div>
        )}

        {facts.length > 0 && (
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 border-y border-[var(--stroke)] py-2.5 text-xs sm:grid-cols-3">
            {facts.map((f) => (
              <div key={f.label} className="min-w-0">
                <dt className="text-[11px] text-[var(--text-dim)]">{f.label}</dt>
                <dd className="mt-0.5 break-words font-medium text-[var(--text-primary)] tabular-nums">{f.value}</dd>
              </div>
            ))}
          </dl>
        )}

        {evidenceDates.length > 0 && (
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-2xl border border-[var(--stroke)] bg-[var(--bg-root)]/40 px-3 py-2.5 text-xs sm:grid-cols-3">
            {evidenceDates.map((d) => (
              <div key={d.label} className="min-w-0">
                <dt className="text-[11px] text-[var(--text-dim)]">{d.label}</dt>
                <dd className="mt-0.5 break-words font-medium text-[var(--text-primary)] tabular-nums">{d.value}</dd>
              </div>
            ))}
          </dl>
        )}

        {(actors.length > 0 || tags.length > 0) && (
          <div className="space-y-2 text-xs">
            {actors.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="shrink-0 text-[11px] text-[var(--text-dim)]">演员</span>
                {actors.map((a) => (
                  <span key={a} className="rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-0.5 text-[var(--text-primary)]">
                    {a}
                  </span>
                ))}
              </div>
            )}
            {tags.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="shrink-0 text-[11px] text-[var(--text-dim)]">题材</span>
                {tags.map((t) => (
                  <span key={t} className="rounded-full bg-[var(--stroke)] px-2 py-0.5 text-[11px] text-[var(--text-dim)]">
                    {t}
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {plot && (
          <div className="space-y-1 text-xs">
            <div className="font-medium text-[var(--text-dim)]">简介</div>
            <p className="break-words whitespace-pre-line leading-relaxed text-[var(--text-primary)]/90">{plot}</p>
          </div>
        )}

        {visibleStills.length > 0 && (
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-[var(--text-dim)]">剧照（{safeStills.length}）</span>
              {safeStills.length > INITIAL_PREVIEW_STILLS && (
                <button type="button" onClick={() => setShowAllStills((v) => !v)}
                  className="cursor-pointer text-[var(--ink)] hover:underline">
                  {showAllStills ? '收起剧照' : `展开全部 ${safeStills.length} 张`}
                </button>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {visibleStills.map((path, idx) => {
                const sig = `${authKey}|${item.id}|${path}`;
                return (
                  <button
                    key={sig}
                    type="button"
                    aria-label={`查看剧照 ${idx + 1}`}
                    onClick={() =>
                      onOpenLightbox?.(
                        safeStills.map((p, i) => ({ url: reviewArtworkUrl(p), title: `${number} · 剧照 ${i + 1}` })),
                        idx,
                      )
                    }
                    className="overflow-hidden rounded-xl border border-[var(--stroke)] bg-[var(--card)] cursor-zoom-in"
                  >
                    <ReviewArtwork
                      url={path}
                      alt={`${number} 剧照 ${idx + 1}`}
                      loading="lazy"
                      onUnavailable={() => setFailedStillSigs((prev) => ({ ...prev, [sig]: true }))}
                      className="aspect-[16/10] w-full object-cover"
                    />
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {(reasons.length > 0 || origins.length > 0 || notes.length > 0 || missingFields.length > 0 || reviewMessage || statusText || fieldSourceEntries.length > 0) && (
          <div className="space-y-1.5 rounded-2xl border border-[var(--stroke)] bg-[var(--bg-root)]/45 p-3 text-xs text-[var(--text-dim)]">
            {reasons.length > 0 && <p className="break-words"><span className="text-[var(--text-primary)]">推荐依据：</span>{reasons.join(' · ')}</p>}
            {origins.length > 0 && <p className="break-words"><span className="text-[var(--text-primary)]">来源线索：</span>{origins.join(' · ')}</p>}
            {notes.length > 0 && <p className="break-words"><span className="text-[var(--text-primary)]">补充线索：</span>{notes.join(' · ')}</p>}
            {missingFields.length > 0 && <p className="break-words"><span className="text-[var(--text-primary)]">尚缺资料：</span>{missingFields.join('、')}</p>}
            {(reviewMessage || statusText) && (
              <p className="break-words">
                <span className="text-[var(--text-primary)]">核对状态：</span>
                {isChecking ? (
                  <span className="inline-flex items-center gap-1 text-[var(--ink)]">
                    <RefreshCw className="size-3 animate-spin" />
                    {reviewMessage || statusText}
                  </span>
                ) : (reviewMessage || statusText)}
              </p>
            )}
            {fieldSourceEntries.length > 0 && (
              <details className="pt-1 text-[11px] text-[var(--text-faint)]">
                <summary className="cursor-pointer select-none hover:text-[var(--text-dim)]">
                  查看各字段资料出处（{fieldSourceEntries.length} 项）
                </summary>
                <p className="mt-1 break-words leading-relaxed">
                  {fieldSourceEntries.map(([k, v]) => `${k}（${v}）`).join(' · ')}
                </p>
              </details>
            )}
          </div>
        )}

        {showConfirm && (
          <div role="region" aria-label={`确认按番号补查 ${number}`}
            className="space-y-2 rounded-xl border border-[var(--stroke-hi)] bg-[var(--card)] p-3 text-xs">
            <p className="leading-relaxed text-[var(--text-dim)]">
              仅用番号向已启用的资料源查询，补充已有档案的空缺，不改变选择或发起下载。
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <GlassCapsule size="sm" active disabled={busy} onClick={() => void controller.confirmManualCheck(item.id)}>
                确认补查
              </GlassCapsule>
              <GlassCapsule size="sm" disabled={busy} onClick={controller.cancelConfirmManual}>取消</GlassCapsule>
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2 pt-1">
          {onWant && (
            <PrimaryCta size="sm" disabled={busy} onClick={onWant}>
              {wantLabel || '要 · 下载'}
            </PrimaryCta>
          )}
          {onReject && (
            <GlassCapsule size="sm" disabled={busy} onClick={onReject}>
              不要
            </GlassCapsule>
          )}
          {canDefer && (
            <GlassCapsule size="sm" disabled={busy} onClick={onDefer}>
              稍后
            </GlassCapsule>
          )}
          {showManualBtn && (
            <GlassCapsule size="sm" active disabled={busy} onClick={() => controller.requestManualCheck(item.id)}>
              <RefreshCw className="size-3.5" /> {manualBtnLabel}
            </GlassCapsule>
          )}
          {canOpenArchive && (
            <GlassCapsule size="sm" onClick={() => { onClose(); onOpenArchive?.(archiveItemId, archiveHasFiles); }}>
              <ExternalLink className="size-3.5" /> {archiveHasFiles ? '影片详情' : '作品详情'}
            </GlassCapsule>
          )}
          <GlassCapsule size="sm" className="ml-auto" onClick={onClose}>关闭</GlassCapsule>
        </div>
      </div>
    </GalleryDialog>
  );
};
