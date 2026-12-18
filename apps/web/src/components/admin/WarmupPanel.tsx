import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  Square,
  Zap,
} from 'lucide-react';
import { useExperienceCapabilities } from '@/api/firstRun';
import { TransportError } from '@/adapters/transport';
import {
  controlPortraitTask,
  getWarmupStatus,
  setWarmupLanePaused,
  startPortraitTask,
  type ChapterWarmMode,
  type PortraitTaskAction,
  type PortraitTaskState,
  type WarmupLaneKey,
  type WarmupPortraitJob,
  type WarmupStatus,
} from '@/api/warmup';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';
import { PortraitStorage } from './PortraitStorage';

export interface WarmupPanelProps {
  onBack?: () => void;
  onGoChapters?: () => void;
}

type BadgeTone = 'active' | 'paused' | 'done' | 'warn' | 'error' | 'muted';
type PendingActorAction = PortraitTaskAction | 'retry';

const LANE_ORDER: readonly WarmupLaneKey[] = ['covers', 'portraits', 'photos', 'creators', 'vision'];
const DEFAULT_HISTORY_LIMIT = 5;
const ACTIVE_POLL_INTERVAL_MS = 5000;

const LANE_META: Record<WarmupLaneKey, { title: string; desc: string }> = {
  covers: { title: '动态封面', desc: '提前生成影片的动态预览' },
  portraits: { title: '演员动态肖像', desc: '从本地作品中挑选清晰的本人画面' },
  photos: { title: '演员写真', desc: '提前加载演员详情页的写真' },
  creators: { title: '创作者图片', desc: '为站外创作者补齐头像和代表作品预览' },
  vision: { title: '剧照找图', desc: '按剧照里的画面寻找相似作品' },
};

const CHAPTER_MODE_LABELS: Record<ChapterWarmMode, { title: string; hint: string }> = {
  on_demand: { title: '按需生成', hint: '在影片详情主动拆解时才生成章节' },
  new_only: { title: '仅处理新入库影片', hint: '仅对后续新增入库的影片自动生成章节' },
  backfill: { title: '补齐全库章节', hint: '按限额逐步补齐片库已有影片的章节信息' },
};

const PORTRAIT_STATE_META: Record<PortraitTaskState, { label: string; tone: BadgeTone; fallback: string }> = {
  running: { label: '制作中', tone: 'active', fallback: '正在筛选合适片段并制作动态肖像' },
  pending: { label: '排队中', tone: 'active', fallback: '已加入队列，等待开始制作' },
  paused: { label: '已暂停', tone: 'paused', fallback: '任务已暂停，可随时继续或停止' },
  ready: { label: '已完成', tone: 'done', fallback: '动态肖像已准备就绪' },
  stopped: { label: '已停止', tone: 'muted', fallback: '任务已手动停止' },
  changed: { label: '已改为手选', tone: 'muted', fallback: '制作期间已手动选定肖像，本次任务结束' },
  miss: { label: '未找到合适画面', tone: 'warn', fallback: '遍历多轮后暂未找到合适的人物镜头' },
  full: { label: '队列已满未入队', tone: 'warn', fallback: '当前任务队列已满，未能加入执行' },
  error: { label: '制作失败', tone: 'error', fallback: '制作出现异常，可稍后到演员页重试' },
  idle: { label: '暂无任务', tone: 'muted', fallback: '当前没有制作任务' },
};

const ACTIVE_STATES = new Set<PortraitTaskState>(['running', 'pending', 'paused']);
const HISTORY_STATES = new Set<PortraitTaskState>(['ready', 'stopped', 'changed', 'miss', 'error', 'full']);

function validActorId(id?: number): number | null {
  return typeof id === 'number' && Number.isSafeInteger(id) && id > 0 ? id : null;
}

function omitKey<K extends string | number, V>(record: Partial<Record<K, V>>, key: K): Partial<Record<K, V>> {
  if (!(key in record)) return record;
  const next = { ...record };
  delete next[key];
  return next;
}

function toFriendlyError(error: unknown, fallback: string): string {
  const message = error instanceof Error ? error.message : '';
  const status = error instanceof TransportError ? error.status : 0;
  if (status === 401 || /401|unauthorized|未登录|登录.*过期/i.test(message)) {
    return '登录已过期，请刷新页面重新登录。';
  }
  if (status === 403 || /403|forbidden|权限/i.test(message)) return '当前账号没有操作权限，请确认登录账号。';
  if (/network|fetch|timeout|502|503|504|超时|网络/i.test(message)) return '连接中断，进度可能有变。请刷新查看。';
  return fallback;
}

function formatUpdatedTime(ts?: number): string {
  if (typeof ts !== 'number' || !Number.isFinite(ts) || ts <= 0) return '';
  const ms = ts > 1e12 ? ts : ts * 1000;
  const diffSec = Math.floor((Date.now() - ms) / 1000);
  if (diffSec >= 0 && diffSec < 60) return '刚刚更新';
  if (diffSec >= 60 && diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  const d = new Date(ms);
  const now = new Date();
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) {
    return `今天 ${hh}:${mm}`;
  }
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${hh}:${mm}`;
}

function validStatus(data: WarmupStatus): boolean {
  return Boolean(data?.ok && data.chapters && Array.isArray(data.jobs)
    && LANE_ORDER.every(key => typeof data.lanes?.[key]?.paused === 'boolean'));
}

function badgeClass(tone: BadgeTone): string {
  if (tone === 'active' || tone === 'done') return 'bg-[var(--soft)] text-[var(--ink)]';
  if (tone === 'paused' || tone === 'warn') return 'bg-[var(--card-hi)] text-[var(--gold)]';
  if (tone === 'error') return 'bg-[var(--card-hi)] text-[var(--danger)]';
  return 'bg-[var(--card-hi)] text-[var(--text-dim)]';
}

function resolveStandardBadge(
  paused: boolean,
  running: boolean,
  scheduled: boolean,
  runningLabel = '处理中',
): { text: string; tone: BadgeTone } {
  if (paused && running) return { text: '本条后暂停', tone: 'paused' };
  if (paused) return { text: '自动已暂停', tone: 'paused' };
  if (running) return { text: runningLabel, tone: 'active' };
  return scheduled ? { text: '自动已开启', tone: 'done' } : { text: '定期调度关闭', tone: 'muted' };
}

function describeJobMessage(job: WarmupPortraitJob): string {
  const msg = (job.message || '').trim();
  if (msg) return msg;
  const parts: string[] = [];
  if (typeof job.checked === 'number' && job.checked > 0) parts.push(`已检查 ${job.checked} 部`);
  if (typeof job.frames === 'number' && job.frames > 0) parts.push(`候选 ${job.frames} 帧`);
  return parts.length > 0 ? parts.join(' · ') : (PORTRAIT_STATE_META[job.state]?.fallback ?? '状态已更新');
}

interface LaneDisplay {
  paused: boolean;
  badgeText: string;
  badgeTone: BadgeTone;
  detail: string;
  failed: boolean;
  updated?: number;
  progress: { done: number; total: number } | null;
  note: string;
}

function buildLaneDisplay(
  lane: WarmupLaneKey,
  status: WarmupStatus,
  activeJobCount: number,
  portraitAutoRunning: boolean,
): LaneDisplay {
  if (lane === 'covers') {
    const d = status.lanes.covers;
    const b = resolveStandardBadge(d.paused, Boolean(d.running), status.scheduled);
    return {
      paused: d.paused,
      badgeText: b.text,
      badgeTone: b.tone,
      detail: typeof d.done === 'number' ? `已完成 ${d.done.toLocaleString()} 部` : '还没有本轮生成记录',
      failed: Boolean(d.failed),
      updated: d.updated,
      progress: null,
      note: '',
    };
  }
  if (lane === 'portraits') {
    const d = status.lanes.portraits;
    const b = resolveStandardBadge(d.paused, portraitAutoRunning, status.scheduled, '自动制作中');
    return {
      paused: d.paused,
      badgeText: b.text,
      badgeTone: b.tone,
      detail: activeJobCount > 0 ? `共 ${activeJobCount} 个任务，含已暂停的任务` : '当前没有待制作的肖像',
      failed: Boolean(d.failed),
      updated: d.updated,
      progress: null,
      note: '',
    };
  }
  if (lane === 'photos') {
    const d = status.lanes.photos;
    const b = resolveStandardBadge(d.paused, Boolean(d.running), status.scheduled);
    const hasProgress = typeof d.total === 'number' && d.total > 0 && typeof d.done === 'number';
    return {
      paused: d.paused,
      badgeText: b.text,
      badgeTone: b.tone,
      detail: hasProgress
        ? `已处理 ${d.done!.toLocaleString()} / ${d.total!.toLocaleString()}`
        : typeof d.done === 'number'
          ? `已处理 ${d.done.toLocaleString()} 项`
          : '暂无进行中的写真缓存',
      failed: Boolean(d.failed),
      updated: d.updated,
      progress: hasProgress ? { done: d.done!, total: d.total! } : null,
      note: '',
    };
  }
  if (lane === 'creators') {
    const d = status.lanes.creators;
    const badge = resolveStandardBadge(d.paused, d.pending > 0, true, '补图中');
    return {
      paused: d.paused,
      badgeText: badge.text,
      badgeTone: badge.tone,
      detail: d.pending > 0 ? `正在处理 ${d.pending.toLocaleString()} 位创作者的图片` : '当前没有补图任务',
      failed: false,
      progress: null,
      note: '',
    };
  }
  const d = status.lanes.vision;
  let badge: { text: string; tone: BadgeTone };
  if (d.running && !d.automatic && d.paused) badge = { text: '手动运行中 · 自动已暂停', tone: 'paused' };
  else if (d.running && d.automatic && d.paused) badge = { text: '本条后暂停', tone: 'paused' };
  else if (d.running) badge = { text: d.automatic ? '自动索引中' : '手动索引中', tone: 'active' };
  else if (d.paused) badge = { text: '自动已暂停', tone: 'paused' };
  else badge = status.scheduled ? { text: '自动已开启', tone: 'done' } : { text: '定期调度关闭', tone: 'muted' };

  return {
    paused: d.paused,
    badgeText: badge.text,
    badgeTone: badge.tone,
    detail:
      d.total > 0
        ? `本轮已处理 ${d.done.toLocaleString()} / ${d.total.toLocaleString()} 部`
        : d.done > 0
          ? `本轮已处理 ${d.done.toLocaleString()} 部`
          : '暂无本轮处理记录',
    failed: false,
    progress: d.total > 0 ? { done: d.done, total: d.total } : null,
    note: d.paused ? '此开关与视觉引擎的闲时处理设置同步' : '',
  };
}

export const WarmupPanel: React.FC<WarmupPanelProps> = ({ onBack, onGoChapters }) => {
  const navigate = useNavigate();
  const tasksRef = useRef<HTMLElement>(null);
  const queryClient = useQueryClient();
  const { capabilities, openConnectModal, pushToast } = useApp();
  const { data: expCap } = useExperienceCapabilities();

  const isAdmin = capabilities?.role === 'admin';
  const isForbidden = Boolean(capabilities && capabilities.role !== 'admin');
  const hasChapterSettings = Boolean(expCap?.backfill && expCap?.plot_split);

  const [status, setStatus] = useState<WarmupStatus | null>(null);
  const [refreshing, setRefreshing] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [pendingLanes, setPendingLanes] = useState<Partial<Record<WarmupLaneKey, boolean>>>({});
  const [laneErrors, setLaneErrors] = useState<Partial<Record<WarmupLaneKey, string>>>({});
  const [pendingActors, setPendingActors] = useState<Partial<Record<number, PendingActorAction>>>({});
  const [jobErrors, setJobErrors] = useState<Partial<Record<number, string>>>({});
  const [showAllHistory, setShowAllHistory] = useState(false);
  const [storageRefreshSignal, setStorageRefreshSignal] = useState(0);
  // Reads may arrive after a write. Only the latest read with no intervening
  // control can replace the board. Concurrent writes own only their own row.
  const writes = useRef(new Set<string | number>());
  const overlapping = useRef(false);
  const generation = useRef(0);
  const reading = useRef(false);
  const mounted = useRef(false);

  const loadStatus = useCallback(async (silent = false) => {
    if (!isAdmin || !mounted.current || reading.current || writes.current.size) return;
    if (silent && document.visibilityState !== 'visible') return;
    const seq = ++generation.current;
    reading.current = true;
    if (!silent) setRefreshing(true);
    try {
      const next = await getWarmupStatus();
      if (seq !== generation.current) return;
      if (!validStatus(next)) throw new Error();
      setStatus(next);
      setLoadError('');
      setLaneErrors({});
      if (!silent) {
        setJobErrors({});
      } else {
        setJobErrors(prev => {
          const keys = Object.keys(prev);
          if (!keys.length) return prev;
          const missIds = new Set(
            next.jobs
              .filter(j => j.state === 'miss')
              .map(j => validActorId(j.actor_id))
              .filter((id): id is number => id !== null),
          );
          let changed = false;
          const kept: Partial<Record<number, string>> = {};
          for (const rawKey of keys) {
            const id = Number(rawKey);
            const msg = prev[id];
            if (missIds.has(id) && msg) kept[id] = msg;
            else changed = true;
          }
          return changed ? kept : prev;
        });
      }
    } catch (err) {
      if (seq === generation.current) setLoadError(toFriendlyError(err, '暂时读不到最新进度，请重试。'));
    } finally {
      if (seq === generation.current) {
        reading.current = false;
        setRefreshing(false);
      }
    }
  }, [isAdmin]);

  useEffect(() => {
    if (isAdmin) return;
    setStatus(null);
    setLoadError('');
    setLaneErrors({});
    setJobErrors({});
    setPendingLanes({});
    setPendingActors({});
    setShowAllHistory(false);
  }, [isAdmin]);

  const handleManualRefresh = () => {
    setStorageRefreshSignal((n) => n + 1);
    void loadStatus();
  };

  useEffect(() => {
    mounted.current = true;
    void loadStatus();
    function onVisibility() {
      if (document.visibilityState === 'visible') void loadStatus(true);
    }
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      mounted.current = false;
      generation.current++;
      reading.current = false;
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [loadStatus]);

  const active = status && (status.lanes.covers.running || status.lanes.photos.running ||
    status.lanes.vision.running || status.lanes.creators.pending > 0 ||
    status.jobs.some(j => j.state === 'running' || j.state === 'pending'));
  useEffect(() => {
    if (!active || loadError) return;
    const timer = window.setInterval(() => void loadStatus(true), ACTIVE_POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [active, loadError, loadStatus]);

  function begin(key: string | number) {
    if (!isAdmin || writes.current.has(key)) return false;
    if (writes.current.size) overlapping.current = true;
    writes.current.add(key);
    generation.current++;
    reading.current = false;
    setRefreshing(false);
    return true;
  }

  function end(key: string | number) {
    writes.current.delete(key);
    if (!writes.current.size && overlapping.current) {
      overlapping.current = false;
      void loadStatus(true);
    }
  }

  async function handleToggleLane(lane: WarmupLaneKey, paused: boolean) {
    if (!begin(lane)) return;
    const name = LANE_META[lane].title;
    setPendingLanes(prev => ({ ...prev, [lane]: true }));
    setLaneErrors(prev => omitKey(prev, lane));
    try {
      const next = await setWarmupLanePaused(lane, paused);
      if (lane === 'vision') void queryClient.invalidateQueries({ queryKey: ['admin-vision-engine'] });
      if (!mounted.current) return;
      if (!validStatus(next) || next.lanes[lane].paused !== paused) throw new Error();
      if (overlapping.current) {
        setStatus(prev => prev && ({ ...prev, lanes: { ...prev.lanes, [lane]: next.lanes[lane] } }));
      } else {
        setStatus(next);
        setLoadError('');
      }
      pushToast(`${name}自动处理已${paused ? '暂停' : '开启'}`, 'accent');
    } catch (err) {
      if (mounted.current) {
        const message = toFriendlyError(err, `无法确认${name}的设置，请刷新查看。`);
        setLaneErrors(prev => ({ ...prev, [lane]: message }));
      }
    } finally {
      if (mounted.current) setPendingLanes(prev => omitKey(prev, lane));
      end(lane);
    }
  }

  async function handleJobAction(job: WarmupPortraitJob, action: PortraitTaskAction) {
    const id = job.actor_id;
    if (!id || !begin(id)) return;
    setPendingActors(prev => ({ ...prev, [id]: action }));
    setJobErrors(prev => omitKey(prev, id));
    try {
      const task = await controlPortraitTask(id, action);
      if (!mounted.current) return;
      if (!task?.ok || !PORTRAIT_STATE_META[task.state] || (task.state !== 'idle' && task.actor_id !== id)) {
        throw new Error();
      }
      setStatus(prev => prev && ({
        ...prev,
        jobs: task.state === 'idle'
          ? prev.jobs.filter(j => j.actor_id !== id)
          : prev.jobs.map(j => j.actor_id === id ? { ...j, ...task } : j),
      }));
      const label = task.state === 'idle' ? '任务已移除' : PORTRAIT_STATE_META[task.state].label;
      pushToast(`${job.name} · ${label}`, 'accent');
    } catch (err) {
      if (mounted.current) {
        const message = toFriendlyError(err, '无法确认任务进度，请刷新查看。');
        setJobErrors(prev => ({ ...prev, [id]: message }));
      }
    } finally {
      if (mounted.current) setPendingActors(prev => omitKey(prev, id));
      end(id);
    }
  }

  async function handleRetryJob(job: WarmupPortraitJob) {
    const id = validActorId(job.actor_id);
    if (id === null || job.state !== 'miss' || !begin(id)) return;
    setPendingActors(prev => ({ ...prev, [id]: 'retry' }));
    setJobErrors(prev => omitKey(prev, id));
    try {
      const task = await startPortraitTask(id, false);
      if (!mounted.current) return;
      if (!task || !PORTRAIT_STATE_META[task.state] || (task.actor_id != null && task.actor_id !== id)) {
        throw new Error();
      }
      if (task.state === 'full') {
        setJobErrors(prev => ({ ...prev, [id]: '当前任务队列已满，未能加入执行，请稍后再试。' }));
        return;
      }
      if (task.state === 'error') {
        setJobErrors(prev => ({ ...prev, [id]: '未能重新开始查找，请稍后重试。' }));
        return;
      }
      if (!task.ok || task.state === 'idle') {
        throw new Error();
      }
      const actorName = job.name?.trim() || `演员 #${id}`;
      const nextJob: WarmupPortraitJob = {
        name: job.name,
        actor_id: id,
        state: task.state,
        message: task.message ?? '',
        auto: typeof task.auto === 'boolean' ? task.auto : false,
        ...(typeof task.updated === 'number' ? { updated: task.updated } : {}),
        ...(typeof task.checked === 'number' ? { checked: task.checked } : {}),
        ...(typeof task.frames === 'number' ? { frames: task.frames } : {}),
      };
      setStatus(prev => prev && ({
        ...prev,
        jobs: [nextJob, ...prev.jobs.filter(j => j.actor_id !== id)],
      }));
      pushToast(`${actorName} · ${PORTRAIT_STATE_META[task.state].label}`, 'accent');
    } catch (err) {
      if (mounted.current) {
        const message = err instanceof TransportError && err.status === 404
          ? '演员资料已经变动，请刷新列表。'
          : toFriendlyError(err, '未能重新加入队列，请稍后重试。');
        setJobErrors(prev => ({ ...prev, [id]: message }));
      }
    } finally {
      if (mounted.current) setPendingActors(prev => omitKey(prev, id));
      end(id);
    }
  }

  const { activeJobs, historyJobs, portraitAutoRunning } = useMemo(() => {
    const active: WarmupPortraitJob[] = [];
    const history: WarmupPortraitJob[] = [];
    let autoRunning = false;

    for (const job of status?.jobs ?? []) {
      if (ACTIVE_STATES.has(job.state)) {
        active.push(job);
        if (job.auto && job.state === 'running') autoRunning = true;
      } else if (HISTORY_STATES.has(job.state)) {
        history.push(job);
      }
    }

    const rank: Record<string, number> = { running: 0, pending: 1, paused: 2 };
    active.sort((a, b) => (rank[a.state] ?? 9) - (rank[b.state] ?? 9) || (b.updated ?? 0) - (a.updated ?? 0));
    history.sort((a, b) => (b.updated ?? 0) - (a.updated ?? 0));
    return { activeJobs: active, historyJobs: history, portraitAutoRunning: autoRunning };
  }, [status]);

  if (isForbidden) {
    return (
      <div className="glass-card p-8 text-center space-y-3">
        <div className="text-base font-bold text-[var(--text-primary)]">只有管理员可以设置图片与章节</div>
        <p className="text-xs text-[var(--text-dim)]">当前账号没有管理权限，无法查看或调整自动生成设置。</p>
        <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
          {onBack ? (
            <GlassCapsule size="sm" onClick={onBack}>
              <ArrowLeft className="w-3.5 h-3.5" /> 返回总览
            </GlassCapsule>
          ) : null}
          <PrimaryCta size="sm" onClick={openConnectModal}>切换管理员账号</PrimaryCta>
        </div>
      </div>
    );
  }

  if (!isAdmin) {
    return (
      <div className="glass-card p-8 text-center space-y-3">
        <div className="text-sm font-semibold text-[var(--text-primary)]">正在确认管理员权限…</div>
        <p className="text-xs text-[var(--text-dim)]">权限确认前不会读取或修改任何后台处理任务。</p>
      </div>
    );
  }

  const visibleHistory = showAllHistory ? historyJobs : historyJobs.slice(0, DEFAULT_HISTORY_LIMIT);
  const chapterMode = status?.chapters.warm_mode ?? 'on_demand';
  const chapterMeta = CHAPTER_MODE_LABELS[chapterMode] ?? {
    title: chapterMode,
    hint: '按当前片库规则自动处理影片章节',
  };

  const renderJobRow = (job: WarmupPortraitJob, index: number, interactive: boolean) => {
    const actorId = validActorId(job.actor_id);
    const actorName = job.name?.trim() || (actorId ? `演员 #${actorId}` : '未命名演员');
    const stateMeta = PORTRAIT_STATE_META[job.state] ?? PORTRAIT_STATE_META.idle;
    const busyAction = actorId !== null ? pendingActors[actorId] : undefined;
    const busy = Boolean(busyAction);
    const errText = actorId !== null ? jobErrors[actorId] : '';
    const updatedText = formatUpdatedTime(job.updated);
    const key =
      actorId !== null
        ? interactive
          ? `active-${actorId}`
          : `hist-${actorId}-${index}`
        : `job-${actorName}-${index}`;

    return (
      <div key={key} data-portrait={actorId} className="py-3.5 space-y-2">
        <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-start justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {actorId !== null ? (
                <button
                  type="button"
                  onClick={() => navigate(`/actors/${actorId}`)}
                  className="text-sm font-semibold text-[var(--text-primary)] hover:text-[var(--ink)] hover:underline cursor-pointer text-left truncate max-w-full"
                >
                  {actorName}
                </button>
              ) : (
                <span className="text-sm font-semibold text-[var(--text-primary)] truncate max-w-full">{actorName}</span>
              )}
              <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${badgeClass(stateMeta.tone)}`}>
                {stateMeta.label}
              </span>
              <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--card-hi)] border border-[var(--stroke)] text-[var(--text-dim)]">
                {job.auto ? '自动任务' : '手动任务'}
              </span>
              {updatedText ? <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{updatedText}</span> : null}
            </div>
            <div className="text-xs text-[var(--text-dim)] leading-relaxed break-words">{describeJobMessage(job)}</div>
            {interactive && job.auto && job.state === 'paused' ? (
              <div className="text-[11px] text-[var(--text-dim)]">
                继续这次制作，不会开启其他自动任务。
              </div>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {interactive && actorId !== null ? (
              <>
                {job.state === 'paused' ? (
                  <GlassCapsule size="sm" disabled={busy} onClick={() => void handleJobAction(job, 'resume')}>
                    <PlayCircle className="w-3.5 h-3.5" />
                    {busyAction === 'resume' ? '继续中…' : '继续'}
                  </GlassCapsule>
                ) : (
                  <GlassCapsule size="sm" disabled={busy} onClick={() => void handleJobAction(job, 'pause')}>
                    <PauseCircle className="w-3.5 h-3.5" />
                    {busyAction === 'pause' ? '暂停中…' : '暂停'}
                  </GlassCapsule>
                )}
                <GlassCapsule size="sm" disabled={busy} onClick={() => void handleJobAction(job, 'stop')}>
                  <Square className="w-3 h-3" />
                  {busyAction === 'stop' ? '停止中…' : '停止'}
                </GlassCapsule>
              </>
            ) : null}
            {!interactive && isAdmin && actorId !== null && job.state === 'miss' ? (
              <GlassCapsule size="sm" disabled={busy} onClick={() => void handleRetryJob(job)}>
                <RefreshCw className={`w-3.5 h-3.5 ${busyAction === 'retry' ? 'animate-spin' : ''}`} />
                {busyAction === 'retry' ? '排队中…' : '再找一批'}
              </GlassCapsule>
            ) : null}
            {actorId !== null ? (
              <GlassCapsule size="sm" onClick={() => navigate(`/actors/${actorId}`)}>
                演员详情 <ArrowRight className="w-3 h-3" />
              </GlassCapsule>
            ) : null}
          </div>
        </div>

        {errText ? (
          <div className="px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke-hi)] text-[11px] text-[var(--danger)] flex items-center gap-1.5">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            <span className="min-w-0 break-words">{errText}</span>
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <div className="space-y-6">
      <div className="glass-card p-5 sm:p-6 flex flex-wrap items-center justify-between gap-4 border-[var(--stroke-hi)]">
        <div className="min-w-0 basis-full md:flex-1 space-y-1.5">
          <div className="inline-flex items-center gap-2 text-xs font-semibold text-[var(--ink)]">
            <Zap className="w-3.5 h-3.5" />
            图片与章节
            {status ? (
              <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${badgeClass(status.scheduled ? 'done' : 'paused')}`}>
                {status.scheduled ? '定时处理已开启' : '定时处理已关闭'}
              </span>
            ) : null}
          </div>
          <div className="text-base sm:text-lg font-bold text-[var(--text-primary)]">后台正在准备什么</div>
          <p className="text-xs text-[var(--text-dim)] leading-relaxed">
            暂停只影响自动处理。手动制作的肖像可在下方单独暂停和继续。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {status && (activeJobs.length || historyJobs.length) ? (
            <GlassCapsule size="sm" onClick={() => tasksRef.current?.scrollIntoView({ block: 'start' })}>
              查看肖像任务{activeJobs.length ? ` · ${activeJobs.length}` : ''}
            </GlassCapsule>
          ) : null}
          {onBack ? (
            <GlassCapsule size="sm" onClick={onBack}>
              <ArrowLeft className="w-3.5 h-3.5" /> 返回总览
            </GlassCapsule>
          ) : null}
          <GlassCapsule size="sm" disabled={refreshing} onClick={handleManualRefresh}>
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            {refreshing ? '刷新中…' : '刷新状态'}
          </GlassCapsule>
        </div>
      </div>

      {status && !status.scheduled ? (
        <div className="glass-card p-4 sm:p-5 border-[var(--stroke-hi)] space-y-1">
          <div className="text-xs sm:text-sm font-semibold text-[var(--gold)]">已关闭定时处理</div>
          <div className="text-xs text-[var(--text-dim)] leading-relaxed">
            定时任务暂不运行，仍可手动制作。
          </div>
        </div>
      ) : null}

      {loadError ? (
        <div className="glass-card p-4 border-[var(--stroke-hi)] bg-[var(--card)] flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2 text-[var(--danger)] min-w-0 flex-1">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span className="break-words">{loadError}</span>
          </div>
          <GlassCapsule size="sm" disabled={refreshing} onClick={handleManualRefresh}>重试</GlassCapsule>
        </div>
      ) : null}

      {refreshing && !status ? (
        <div className="glass-card p-8 text-center text-xs text-[var(--text-dim)]">正在读取后台处理状态…</div>
      ) : null}

      {status ? (
        <>
          <section className="glass-card p-5 sm:p-6 space-y-4">
            <SectionHeader
              title="自动生成"
              subtitle="前五项无需大模型。部分图片来自已启用的站点。"
            />
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {LANE_ORDER.map((lane) => {
                const meta = LANE_META[lane];
                const view = buildLaneDisplay(lane, status, activeJobs.length, portraitAutoRunning);
                const busy = Boolean(pendingLanes[lane]);
                const laneErr = laneErrors[lane];
                const updatedText = formatUpdatedTime(view.updated);
                const pct =
                  view.progress && view.progress.total > 0
                    ? Math.min(100, Math.max(0, Math.round((view.progress.done / view.progress.total) * 100)))
                    : 0;

                return (
                  <div
                    key={lane}
                    role="group"
                    aria-label={meta.title}
                    className="rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke)] p-4 sm:p-5 flex flex-col justify-between gap-3.5"
                  >
                    <div className="space-y-2.5">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-sm font-bold text-[var(--text-primary)]">{meta.title}</span>
                            <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${badgeClass(view.badgeTone)}`}>
                              {view.badgeText}
                            </span>
                          </div>
                          <p className="text-xs text-[var(--text-dim)] leading-relaxed">{meta.desc}</p>
                        </div>
                        <GlassCapsule
                          size="sm"
                          active={view.paused}
                          disabled={busy}
                          className="shrink-0"
                          onClick={() => void handleToggleLane(lane, !view.paused)}
                        >
                          {view.paused ? <PlayCircle className="w-3.5 h-3.5" /> : <PauseCircle className="w-3.5 h-3.5" />}
                          {busy ? '处理中…' : view.paused ? '继续自动' : '暂停自动'}
                        </GlassCapsule>
                      </div>

                      {view.progress ? (
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between gap-2 text-xs tabular-nums">
                            <span className="text-[var(--text-dim)]">{view.detail}</span>
                            <span className="text-[var(--text-dim)]">{pct}%</span>
                          </div>
                          <div
                            role="progressbar"
                            aria-label={`${meta.title}处理进度`}
                            aria-valuenow={pct}
                            aria-valuetext={view.detail}
                            className="h-1.5 rounded-full overflow-hidden bg-[var(--stroke)]"
                          >
                            <div
                              className="h-full rounded-full transition-[width] bg-gradient-to-r from-[var(--accent)] to-[var(--ink)]"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      ) : (
                        <div className="text-xs text-[var(--text-dim)] tabular-nums">{view.detail}</div>
                      )}

                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--text-dim)] tabular-nums">
                        {view.failed ? <span className="text-[var(--gold)]">上轮有未完成的任务</span> : null}
                        {updatedText ? <span>{updatedText}</span> : null}
                        {view.note ? <span>{view.note}</span> : null}
                      </div>
                    </div>

                    {lane === 'portraits' ? (
                      <PortraitStorage refreshSignal={storageRefreshSignal} />
                    ) : null}

                    {laneErr ? (
                      <div className="px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke-hi)] text-[11px] text-[var(--danger)] flex items-center gap-1.5">
                        <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                        <span className="min-w-0 break-words">{laneErr}</span>
                      </div>
                    ) : null}
                  </div>
                );
              })}
              <div className="rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke)] p-4 sm:p-5 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-sm font-bold text-[var(--text-primary)]">影片章节</span>
                  {hasChapterSettings && onGoChapters ? (
                    <GlassCapsule size="sm" onClick={onGoChapters}>
                      前往章节设置 <ArrowRight className="w-3.5 h-3.5" />
                    </GlassCapsule>
                  ) : null}
                </div>
                {hasChapterSettings ? (
                  <>
                    <p className="text-xs text-[var(--text-dim)] leading-relaxed">{chapterMeta.hint}</p>
                    <p className="text-xs">
                      {chapterMeta.title}{chapterMode !== 'on_demand' && status.chapters.offpeak_only ? ' · 仅闲时运行' : ''}
                    </p>
                  </>
                ) : (
                  <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                    在「AI 模型」中启用章节拆解后，可以在这里查看自动生成方式。
                  </p>
                )}
              </div>
            </div>
          </section>

          <section ref={tasksRef} className="glass-card p-5 sm:p-6 space-y-5 scroll-mt-20">
            <div className="space-y-2">
              <SectionHeader
                title="动态肖像任务"
                subtitle="点击演员名查看作品和当前肖像"
                badge={`${activeJobs.length} 项`}
              />
              {activeJobs.length > 0 ? (
                <div className="divide-y divide-[var(--stroke)]">
                  {activeJobs.map((job, idx) => renderJobRow(job, idx, true))}
                </div>
              ) : (
                <div className="rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke)] px-4 py-5 text-xs text-[var(--text-dim)] flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 text-[var(--ink)] shrink-0" />
                  <span>还没有任务。可从演员详情开始制作。</span>
                </div>
              )}
            </div>

            <div className="border-t border-[var(--stroke)] pt-5 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <SectionHeader
                  title="最近肖像任务记录"
                  badge={`${historyJobs.length} 条`}
                />
                {historyJobs.length > DEFAULT_HISTORY_LIMIT ? (
                  <GlassCapsule
                    size="sm"
                    aria-expanded={showAllHistory}
                    onClick={() => setShowAllHistory((v) => !v)}
                  >
                    {showAllHistory ? '收起历史' : `查看全部 ${historyJobs.length} 条`}
                  </GlassCapsule>
                ) : null}
              </div>

              {visibleHistory.length > 0 ? (
                <div className="divide-y divide-[var(--stroke)]">
                  {visibleHistory.map((job, idx) => renderJobRow(job, idx, false))}
                </div>
              ) : (
                <div className="rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke)] px-4 py-4 text-xs text-[var(--text-dim)]">
                  暂无最近的动态肖像任务记录。
                </div>
              )}
            </div>
          </section>
        </>
      ) : null}
    </div>
  );
};
