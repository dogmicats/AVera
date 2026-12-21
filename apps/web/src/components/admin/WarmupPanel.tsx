import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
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
  type PortraitTaskReason,
  type PortraitTaskState,
  type WarmupLaneKey,
  type WarmupPortraitJob,
  type WarmupStatus,
} from '@/api/warmup';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { PreviewScope } from './PreviewScope';
import { PortraitStorage } from './PortraitStorage';
import { AdvancedFold } from './ScraperQualityOrganizerPanels';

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
  running: { label: '制作中', tone: 'active', fallback: '正在从本地作品找清晰的本人片段，可以离开。' },
  pending: { label: '排队中', tone: 'active', fallback: '已加入队列，等待空闲时开始，可以离开。' },
  paused: { label: '已暂停', tone: 'paused', fallback: '已暂停，恢复后会从当前位置继续。' },
  ready: { label: '已完成', tone: 'done', fallback: '动态肖像已就绪，可到演员详情查看。' },
  stopped: { label: '已停止', tone: 'muted', fallback: '已手动停止，已保留原有肖像。' },
  changed: { label: '保留原图', tone: 'muted', fallback: '肖像或参考资料有变化，这次没有替换。' },
  miss: { label: '未找到合适画面', tone: 'warn', fallback: '暂未找到合适的本人镜头，已保留原头像。可再找一批或在播放影片时手选。' },
  full: { label: '队列已满未入队', tone: 'warn', fallback: '当前任务队列已满，已保留原头像，可稍后再试。' },
  error: { label: '处理未完成', tone: 'error', fallback: '本次处理未完成，已保留原头像。请稍后查看状态或到演员详情确认。' },
  idle: { label: '暂无任务', tone: 'muted', fallback: '当前没有制作任务。' },
};

type KnownPortraitReason = Exclude<PortraitTaskReason, ''>;

const PORTRAIT_REASON_META: Record<
  KnownPortraitReason,
  { label: string; tone: BadgeTone; message: string; retryable: boolean }
> = {
  cached: {
    label: '沿用现图',
    tone: 'done',
    message: '已有合格动态肖像，继续沿用现图。',
    retryable: false,
  },
  generated: {
    label: '已生成',
    tone: 'done',
    message: '动态肖像已就绪，可到演员详情查看。',
    retryable: false,
  },
  changed: {
    label: '保留原图',
    tone: 'muted',
    message: '肖像或参考资料有变化，这次没有替换。',
    retryable: false,
  },
  no_reference: {
    label: '缺参考照',
    tone: 'warn',
    message: '缺少可靠的本人参考照，已保留原头像。可到演员详情补充照片。',
    retryable: false,
  },
  storage: {
    label: '空间不足',
    tone: 'warn',
    message: '肖像空间不足，已保留原头像。可在上方查看空间或调高上限。',
    retryable: false,
  },
  permission: {
    label: '权限有变化',
    tone: 'warn',
    message: '发起任务的账号已无法访问本地影片，已保留原头像。',
    retryable: false,
  },
  no_files: {
    label: '无本地影片',
    tone: 'warn',
    message: '暂未找到可用的本地影片，已保留原头像。确认本地影片可用后再查。',
    retryable: true,
  },
  gone: {
    label: '资料已变动',
    tone: 'muted',
    message: '演员资料已移除或变动，本次任务已结束。',
    retryable: false,
  },
  exhausted: {
    label: '这批没选到',
    tone: 'warn',
    message: '这批画面里没找到合适的片段，已保留原头像。也可以播放时手选。',
    retryable: true,
  },
  no_match: {
    label: '没选到合适片段',
    tone: 'warn',
    message: '这批画面里没找到合适的本人镜头，已保留原头像。可以播放时手选。',
    retryable: true,
  },
  no_motion: {
    label: '片段不合适',
    tone: 'warn',
    message: '没能在整段画面里持续看清本人，已保留原头像。可以播放时手选。',
    retryable: true,
  },
  no_frames: {
    label: '未读到可用画面',
    tone: 'warn',
    message: '暂未从本地影片读出可用画面，已保留原头像。确认影片文件可读后再试。',
    retryable: true,
  },
  ffmpeg_missing: {
    label: '缺少视频工具',
    tone: 'error',
    message: '服务器缺少视频处理工具，无法制作动态肖像，已保留原头像。修复环境后再试。',
    retryable: false,
  },
  detector_unavailable: {
    label: '识别暂不可用',
    tone: 'error',
    message: '人脸识别服务暂不可用，无法核对本人，已保留原头像。服务恢复后再试。',
    retryable: false,
  },
};

const ACTIVE_STATES = new Set<PortraitTaskState>(['running', 'pending', 'paused']);
const HISTORY_STATES = new Set<PortraitTaskState>(['ready', 'stopped', 'changed', 'miss', 'error', 'full']);

function getKnownReason(reason?: string): KnownPortraitReason | null {
  if (!reason) return null;
  return Object.prototype.hasOwnProperty.call(PORTRAIT_REASON_META, reason)
    ? (reason as KnownPortraitReason)
    : null;
}

function canRetryJob(job: Pick<WarmupPortraitJob, 'state' | 'reason'>): boolean {
  if (job.state !== 'miss') return false;
  const known = getKnownReason(job.reason);
  return known ? PORTRAIT_REASON_META[known].retryable : true;
}

function sanitizeServerMessage(raw?: string): string {
  const msg = typeof raw === 'string' ? raw.trim() : '';
  if (!msg) return '';
  if (
    /[a-zA-Z]:[\\/]/.test(msg) ||
    /\\\\[^\s\\]+\\/.test(msg) ||
    /(?:^|[\s(])\/(?:mnt|var|tmp|home|root|etc|usr|opt|data|media|volume\d*|srv|Users|Volumes|app|storage)\b/i.test(msg) ||
    /\b(?:traceback|exception|errno|stderr|stdout|http\s*\d{3})\b/i.test(msg) ||
    /\b[a-z]{2,}_[a-z]{2,}\b/.test(msg)
  ) {
    return '';
  }
  return msg;
}

function resolveJobDisplay(job: Pick<WarmupPortraitJob, 'state' | 'reason' | 'message'>): {
  label: string;
  tone: BadgeTone;
  message: string;
} {
  const stateMeta = PORTRAIT_STATE_META[job.state] ?? PORTRAIT_STATE_META.idle;
  const knownReason = getKnownReason(job.reason);
  if (knownReason && !ACTIVE_STATES.has(job.state)) {
    const reasonMeta = PORTRAIT_REASON_META[knownReason];
    return {
      label: reasonMeta.label,
      tone: reasonMeta.tone,
      message: reasonMeta.message,
    };
  }

  const cleanMsg = sanitizeServerMessage(job.message);
  if (ACTIVE_STATES.has(job.state)) {
    const isYielding = Boolean(cleanMsg && /播放|让路|忙/.test(cleanMsg));
    if (job.state === 'pending' && isYielding) {
      return { label: '等空闲', tone: 'paused', message: '正在播放或处理其他任务，空闲后会继续。' };
    }
    const displayMsg = job.state === 'pending' && /接着看|换一批/.test(cleanMsg)
      ? '还会继续找其他画面，可以离开。' : stateMeta.fallback;
    return {
      label: stateMeta.label,
      tone: stateMeta.tone,
      message: displayMsg,
    };
  }

  if (job.state === 'error' || job.state === 'miss') {
    return {
      label: stateMeta.label,
      tone: stateMeta.tone,
      message: stateMeta.fallback,
    };
  }

  return {
    label: stateMeta.label,
    tone: stateMeta.tone,
    message: cleanMsg && !/^已抽看\s*\d+\s*部/.test(cleanMsg) ? cleanMsg : stateMeta.fallback,
  };
}

interface AnalysisDetailItem {
  label: string;
  value: string;
}

interface AnalysisDetails {
  items: AnalysisDetailItem[];
  notes: string[];
}

function nonNegInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
    ? Math.floor(value)
    : null;
}

function buildAnalysisDetails(job: WarmupPortraitJob): AnalysisDetails | null {
  const a = job.analysis && typeof job.analysis === 'object' ? job.analysis : undefined;
  const checked = nonNegInt(job.checked);
  const frames = nonNegInt(job.frames);
  const frameNew = nonNegInt(a?.frame_new);
  const frameReused = nonNegInt(a?.frame_reused);
  const previewNew = nonNegInt(a?.preview_new);
  const previewReused = nonNegInt(a?.preview_reused);
  const stills = nonNegInt(a?.stills);
  const sheets = nonNegInt(a?.sheets);
  const prioritized = nonNegInt(a?.prioritized);
  const uncached = nonNegInt(a?.uncached);
  const previewMissing = nonNegInt(a?.preview_missing);

  const hasPositiveWork =
    (checked !== null && checked > 0) ||
    (frames !== null && frames > 0) ||
    (frameNew !== null && frameNew > 0) ||
    (frameReused !== null && frameReused > 0) ||
    (previewNew !== null && previewNew > 0) ||
    (previewReused !== null && previewReused > 0) ||
    (stills !== null && stills > 0) ||
    (sheets !== null && sheets > 0) ||
    (prioritized !== null && prioritized > 0) ||
    (uncached !== null && uncached > 0) ||
    (previewMissing !== null && previewMissing > 0);

  if (!hasPositiveWork) return null;

  const items: AnalysisDetailItem[] = [];
  if (checked !== null && checked > 0) {
    items.push({ label: '本地作品', value: `${checked.toLocaleString()} 部` });
  }
  if (frames !== null && frames > 0) {
    items.push({ label: '为这位演员检查', value: `${frames.toLocaleString()} 次` });
  }
  if (frameReused !== null && (frameReused > 0 || frameNew !== null)) {
    items.push({ label: '沿用已查画面', value: `${frameReused.toLocaleString()} 次` });
  }
  if (frameNew !== null && (frameNew > 0 || frameReused !== null)) {
    items.push({ label: '新查原片位置', value: `${frameNew.toLocaleString()} 次` });
  }
  if (prioritized !== null && prioritized > 0) {
    items.push({ label: '按预览优先查看', value: `${prioritized.toLocaleString()} 次` });
  }
  if (previewReused !== null && previewReused > 0) {
    items.push({ label: '沿用已有预览', value: `${previewReused.toLocaleString()} 项` });
  }
  if (previewNew !== null && previewNew > 0) {
    items.push({ label: '查看已有预览', value: `${previewNew.toLocaleString()} 项` });
  }
  if (stills !== null && stills > 0) {
    items.push({ label: '参考片段截图', value: `${stills.toLocaleString()} 张` });
  }
  if (sheets !== null && sheets > 0) {
    items.push({ label: '参考进度条预览', value: `${sheets.toLocaleString()} 组` });
  }
  if (uncached !== null && uncached > 0) {
    items.push({ label: '检查结果未能保存', value: `${uncached.toLocaleString()} 处` });
  }
  if (previewMissing !== null && previewMissing > 0) {
    items.push({ label: '预览未能读取', value: `${previewMissing.toLocaleString()} 次` });
  }

  if (items.length === 0) return null;

  const notes: string[] = [];
  if (frameNew !== null && (frameNew > 0 || frameReused !== null)) {
    notes.push('新查原片位置包含读取失败的尝试。');
  }
  if (
    (prioritized !== null && prioritized > 0) ||
    (previewReused !== null && previewReused > 0) ||
    (previewNew !== null && previewNew > 0) ||
    (stills !== null && stills > 0) ||
    (sheets !== null && sheets > 0)
  ) {
    notes.push('预览用来找位置，确认本人时会核对原片。');
  }

  const why = [
    ['没看到人脸', a?.absent], ['不够清晰或完整', a?.unclear], ['与参考照不符', a?.identity],
    ['多人同框，无法确认', a?.group], ['片段不稳定', a?.unstable],
  ] as const;
  for (const [label, amount] of why) {
    const count = nonNegInt(amount);
    if (count) items.push({ label, value: `${count.toLocaleString()} 次` });
  }
  return { items, notes };
}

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

interface PortraitActiveCounts {
  total: number;
  manual: number;
  auto: number;
  paused: number;
}

function formatPortraitLaneDetail(counts: PortraitActiveCounts): string {
  if (counts.total <= 0) return '当前没有待制作的肖像';
  const parts: string[] = [];
  if (counts.manual > 0) parts.push(`手动 ${counts.manual}`);
  if (counts.auto > 0) parts.push(`自动 ${counts.auto}`);
  const summary = parts.length > 0 ? `排队和制作中共 ${counts.total} 项 · ${parts.join(' · ')}` : `共 ${counts.total} 个任务`;
  return counts.paused > 0 ? `${summary}（含暂停 ${counts.paused}）` : summary;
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
  activeCounts: PortraitActiveCounts,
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
      detail: formatPortraitLaneDetail(activeCounts),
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
  const portraitLaneRef = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();
  const { capabilities, openConnectModal, pushToast, authUser, transportCfg } = useApp();
  const entry = useLocation();
  const nav = useNavigationType();
  const account = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const returnKey = useMemo(() => ['portrait-return', account, entry.key], [account, entry.key]);
  type Bookmark = { id: number; offset: number; all: boolean; expanded: Record<string, boolean> };
  const [back] = useState(() => nav === 'POP' && account
    ? queryClient.getQueryData<Bookmark>(returnKey) : undefined);
  const settled = useRef(false);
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
  const [showAllHistory, setShowAllHistory] = useState(back?.all ?? false);
  const [expandedJobs, setExpandedJobs] = useState<Record<string, boolean>>(back?.expanded ?? {});

  function openActor(id: number) {
    const row = document.querySelector<HTMLElement>(`[data-portrait="${id}"]`);
    if (row && account) {
      queryClient.setQueryData<Bookmark>(returnKey, {
        id, offset: row.getBoundingClientRect().top, all: showAllHistory, expanded: expandedJobs,
      });
    }
    navigate(`/actors/${id}`);
  }

  useEffect(() => {
    if (!back || !isAdmin || !status || settled.current) return;
    const el = document.querySelector<HTMLElement>(`[data-portrait="${back.id}"]`);
    if (!el) return;
    const raf = requestAnimationFrame(() => {
      settled.current = true;
      el.scrollIntoView({ block: 'center', behavior: 'instant' });
      const offset = Math.max(80, Math.min(back.offset, window.innerHeight - 160));
      window.scrollBy({ top: el.getBoundingClientRect().top - offset, behavior: 'instant' });
      el.querySelector('button')?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(raf);
  }, [back, status, isAdmin]);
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
              .filter(j => canRetryJob(j))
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
    setExpandedJobs({});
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
      const label = task.state === 'idle' ? '任务已移除' : resolveJobDisplay(task).label;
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
    if (id === null || !canRetryJob(job) || !begin(id)) return;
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
        setJobErrors(prev => ({ ...prev, [id]: resolveJobDisplay(task).message }));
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
        ...(typeof task.reason === 'string' ? { reason: task.reason } : {}),
        ...(task.analysis && typeof task.analysis === 'object' ? { analysis: task.analysis } : {}),
      };
      setStatus(prev => prev && ({
        ...prev,
        jobs: [nextJob, ...prev.jobs.filter(j => j.actor_id !== id)],
      }));
      pushToast(`${actorName} · ${resolveJobDisplay(task).label}`, 'accent');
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

  const { activeJobs, historyJobs, portraitAutoRunning, portraitActiveCounts, historySubtitle } = useMemo(() => {
    const active: WarmupPortraitJob[] = [];
    const history: WarmupPortraitJob[] = [];
    let autoRunning = false;
    let manualActive = 0;
    let autoActive = 0;
    let pausedActive = 0;
    let manualHistory = 0;
    let autoHistory = 0;
    let generatedHistory = 0;
    let cachedHistory = 0;

    for (const job of status?.jobs ?? []) {
      if (ACTIVE_STATES.has(job.state)) {
        active.push(job);
        if (job.auto) {
          autoActive += 1;
          if (job.state === 'running') autoRunning = true;
        } else {
          manualActive += 1;
        }
        if (job.state === 'paused') pausedActive += 1;
      } else if (HISTORY_STATES.has(job.state)) {
        history.push(job);
        if (job.auto) autoHistory += 1;
        else manualHistory += 1;
        if (job.state === 'ready' && job.reason === 'generated') generatedHistory += 1;
        if (job.state === 'ready' && job.reason === 'cached') cachedHistory += 1;
      }
    }

    const rank: Record<string, number> = { running: 0, pending: 1, paused: 2 };
    active.sort(
      (a, b) =>
        (rank[a.state] ?? 9) - (rank[b.state] ?? 9) ||
        Number(Boolean(a.auto)) - Number(Boolean(b.auto)) ||
        (b.updated ?? 0) - (a.updated ?? 0),
    );
    history.sort((a, b) => (b.updated ?? 0) - (a.updated ?? 0));

    const summaryParts: string[] = [];
    if (manualHistory > 0) summaryParts.push(`手动 ${manualHistory}`);
    if (autoHistory > 0) summaryParts.push(`自动 ${autoHistory}`);
    if (generatedHistory > 0) summaryParts.push(`新生成 ${generatedHistory}`);
    if (cachedHistory > 0) summaryParts.push(`沿用现图 ${cachedHistory}`);

    return {
      activeJobs: active,
      historyJobs: history,
      portraitAutoRunning: autoRunning,
      portraitActiveCounts: {
        total: active.length,
        manual: manualActive,
        auto: autoActive,
        paused: pausedActive,
      },
      historySubtitle: summaryParts.join(' · '),
    };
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

  const buildStableRowKeys = (jobs: WarmupPortraitJob[], prefix: string): string[] => {
    const seen = new Map<string, number>();
    return jobs.map((job) => {
      const id = validActorId(job.actor_id);
      const base = id !== null ? `${prefix}-${id}` : `${prefix}-name-${job.name?.trim() || 'unnamed'}`;
      const count = seen.get(base) ?? 0;
      seen.set(base, count + 1);
      return count === 0 ? base : `${base}-${count}`;
    });
  };

  const activeRowKeys = buildStableRowKeys(activeJobs, 'active');
  const historyRowKeys = buildStableRowKeys(visibleHistory, 'hist');

  const renderJobRow = (job: WarmupPortraitJob, rowKey: string, interactive: boolean) => {
    const actorId = validActorId(job.actor_id);
    const actorName = job.name?.trim() || (actorId ? `演员 #${actorId}` : '未命名演员');
    const display = resolveJobDisplay(job);
    const knownReason = getKnownReason(job.reason);
    const canOpenActor = actorId !== null && knownReason !== 'gone';
    const busyAction = actorId !== null ? pendingActors[actorId] : undefined;
    const busy = Boolean(busyAction);
    const errText = actorId !== null ? jobErrors[actorId] : '';
    const updatedText = formatUpdatedTime(job.updated);
    const details = buildAnalysisDetails(job);
    const expandKey = actorId !== null ? `actor:${actorId}` : `name:${actorName}`;
    const isDetailsOpen = Boolean(expandedJobs[expandKey]);
    const analysisPanelId = `portrait-analysis-${rowKey}`;

    return (
      <div key={rowKey} data-portrait={actorId} className="py-3.5 space-y-2">
        <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-start justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              {canOpenActor ? (
                <button
                  type="button"
                  onClick={() => openActor(actorId)}
                  className="text-sm font-semibold text-[var(--text-primary)] hover:text-[var(--ink)] hover:underline cursor-pointer text-left truncate max-w-full rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
                >
                  {actorName}
                </button>
              ) : (
                <span className="text-sm font-semibold text-[var(--text-primary)] truncate max-w-full">{actorName}</span>
              )}
              <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${badgeClass(display.tone)}`}>
                {display.label}
              </span>
              <span
                className={
                  job.auto
                    ? 'px-2 py-0.5 rounded-full text-[11px] bg-[var(--card-hi)] border border-[var(--stroke)] text-[var(--text-dim)]'
                    : 'px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] border border-[var(--stroke-hi)] text-[var(--ink)]'
                }
              >
                {job.auto ? '自动任务' : '手动任务'}
              </span>
              {updatedText ? <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{updatedText}</span> : null}
            </div>
            <div className="text-xs text-[var(--text-dim)] leading-relaxed break-words">{display.message}</div>
            {interactive && job.auto && job.state === 'paused' ? (
              <div className="text-[11px] text-[var(--text-dim)]">
                继续这次制作，不会开启其他自动任务。
              </div>
            ) : null}
            {details ? (
              <div className="pt-0.5">
                <button
                  type="button"
                  aria-expanded={isDetailsOpen}
                  aria-controls={analysisPanelId}
                  onClick={() =>
                    setExpandedJobs((prev) => ({
                      ...prev,
                      [expandKey]: !prev[expandKey],
                    }))
                  }
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ink)] hover:underline cursor-pointer rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
                >
                  <span>检查了哪些画面</span>
                  {isDetailsOpen ? (
                    <ChevronUp className="w-3.5 h-3.5 shrink-0" />
                  ) : (
                    <ChevronDown className="w-3.5 h-3.5 shrink-0" />
                  )}
                </button>
                {isDetailsOpen ? (
                  <div
                    id={analysisPanelId}
                    className="mt-2 rounded-xl bg-[var(--card-hi)] border border-[var(--stroke)] px-3 py-2.5 space-y-1.5 text-xs min-w-0"
                  >
                    <div className="space-y-1">
                      {details.items.map((item) => (
                        <div
                          key={item.label}
                          className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 tabular-nums"
                        >
                          <span className="text-[var(--text-dim)]">{item.label}</span>
                          <span className="text-[var(--text-primary)]">{item.value}</span>
                        </div>
                      ))}
                    </div>
                    {details.notes.length > 0 ? (
                      <div className="border-t border-[var(--stroke)] pt-1.5 space-y-0.5 text-[11px] text-[var(--text-dim)] leading-relaxed">
                        {details.notes.map((note) => (
                          <p key={note}>{note}</p>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ) : null}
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
            {!interactive && isAdmin && actorId !== null && canRetryJob(job) ? (
              <GlassCapsule size="sm" disabled={busy} onClick={() => void handleRetryJob(job)}>
                <RefreshCw className={`w-3.5 h-3.5 ${busyAction === 'retry' ? 'animate-spin' : ''}`} />
                {busyAction === 'retry' ? '排队中…' : '再找一批'}
              </GlassCapsule>
            ) : null}
            {!interactive && knownReason === 'storage' ? (
              <GlassCapsule
                size="sm"
                onClick={() => {
                  const panel = portraitLaneRef.current;
                  panel?.scrollIntoView({ block: 'center' });
                  const button = panel?.querySelector<HTMLButtonElement>('button[aria-expanded]');
                  if (button?.getAttribute('aria-expanded') === 'false') button.click();
                  button?.focus({ preventScroll: true });
                }}
              >
                查看空间
              </GlassCapsule>
            ) : null}
            {canOpenActor ? (
              <GlassCapsule size="sm" onClick={() => openActor(actorId)}>
                {!interactive && knownReason === 'no_reference' ? '去补照片' : '演员详情'}{' '}
                <ArrowRight className="w-3 h-3" />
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

      <PreviewScope />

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
              title="流畅度预设（一键生效）"
              subtitle="按你的硬盘空间与观影体验选一档即可，其余后台会自动安排"
            />
            {(() => {
              const isPaused = (k: WarmupLaneKey) => Boolean(status.lanes?.[k]?.paused);
              const activeCount = LANE_ORDER.filter((k) => !isPaused(k)).length;
              const applyPreset = async (label: string, enableLanes: readonly WarmupLaneKey[]) => {
                const wantSet = new Set<WarmupLaneKey>(enableLanes);
                for (const lane of LANE_ORDER) {
                  const wantPaused = !wantSet.has(lane);
                  if (isPaused(lane) !== wantPaused) {
                    await handleToggleLane(lane, wantPaused);
                  }
                }
                pushToast(`已切换为「${label}」模式`, 'accent');
              };
              const presetBusy = Object.values(pendingLanes).some(Boolean);
              const presets = [
                {
                  id: 'light',
                  title: '省空间',
                  desc: '只提前加载轻量演员头像，不占额外硬盘空间',
                  lanes: ['photos', 'creators'] as const,
                  active: activeCount <= 2 && isPaused('covers') && isPaused('portraits'),
                },
                {
                  id: 'balanced',
                  title: '均衡流畅（推荐）',
                  desc: '提前准备动态封面与演员写真，浏览丝滑又省空间',
                  lanes: ['covers', 'photos', 'creators'] as const,
                  active: !isPaused('covers') && !isPaused('photos') && isPaused('portraits'),
                },
                {
                  id: 'full',
                  title: '极致丝滑',
                  desc: '全部开启（含演员动态肖像与以图搜图），体验拉满',
                  lanes: ['covers', 'portraits', 'photos', 'creators', 'vision'] as const,
                  active: activeCount === LANE_ORDER.length,
                },
              ];
              return (
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
                  {presets.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      disabled={presetBusy}
                      onClick={() => void applyPreset(p.title, p.lanes)}
                      className={[
                        'p-4 rounded-2xl border text-left transition-colors cursor-pointer space-y-1.5',
                        p.active
                          ? 'bg-[rgba(var(--accent-rgb),0.16)] border-[rgba(var(--ink-rgb),0.45)]'
                          : 'bg-[var(--bg-raised)] border-[var(--stroke)] hover:bg-white/[0.06]',
                      ].join(' ')}
                    >
                      <div className="text-sm font-bold text-white">{p.title}</div>
                      <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">{p.desc}</p>
                    </button>
                  ))}
                </div>
              );
            })()}
          </section>

          <AdvancedFold
            title="逐项微调（高级）"
            subtitle="单独控制动态封面、演员肖像、写真、创作者图、剧照找图与影片章节"
            badge={`${LANE_ORDER.filter((k) => !status.lanes?.[k]?.paused).length}/${LANE_ORDER.length} 项开启`}
            defaultOpen={false}
          >
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {LANE_ORDER.map((lane) => {
                const meta = LANE_META[lane];
                const view = buildLaneDisplay(lane, status, portraitActiveCounts, portraitAutoRunning);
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
                    ref={lane === 'portraits' ? portraitLaneRef : undefined}
                    role="group"
                    aria-label={meta.title}
                    className={`rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke)] p-4 sm:p-5 flex flex-col justify-between gap-3.5${lane === 'portraits' ? ' scroll-mt-20' : ''}`}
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
                    在「AI 助手」中启用章节拆解后，可以在这里查看自动生成方式。
                  </p>
                )}
              </div>
            </div>
          </AdvancedFold>

          <section ref={tasksRef} className="glass-card p-5 sm:p-6 space-y-5 scroll-mt-20">
            <div className="space-y-2">
              <SectionHeader
                title="动态肖像任务"
                subtitle="点击演员名查看作品和当前肖像"
                badge={`${activeJobs.length} 项`}
              />
              {activeJobs.length > 0 ? (
                <div className="divide-y divide-[var(--stroke)]">
                  {activeJobs.map((job, idx) => renderJobRow(job, activeRowKeys[idx], true))}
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
                  subtitle={historySubtitle || undefined}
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
                  {visibleHistory.map((job, idx) => renderJobRow(job, historyRowKeys[idx], false))}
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
