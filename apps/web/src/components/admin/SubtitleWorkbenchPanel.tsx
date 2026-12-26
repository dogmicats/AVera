import { SiteRepairLink } from '@/components/SiteRepairLink';
import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink,
  ListChecks,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Sparkles,
  Subtitles,
  Trash2,
  XCircle,
  Zap,
} from 'lucide-react';
import { SubtitleFinder } from '@/components/SubtitleFinder';
import { transport } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';

interface HealthFilmItem {
  metadata_id: number;
  content_type?: string;
  canonical_key: string;
  number: string;
  title: string;
  status: string;
  detail: string;
  queue_state?: string;
  cooldown_until?: string;
  last_miss_reason?: string;
  last_miss_error?: string;
}

interface HealthResp {
  scope?: string;
  total?: number;
  with_sub?: number;
  native_cn?: number;
  missing?: number;
  excluded_no_source?: number;
  cooldown_count?: number;
  actionable_missing?: number;
  matched_total?: number;
  items?: HealthFilmItem[];
  meta?: { total?: number; counts?: { ok?: number; none?: number; foreign?: number } };
}

interface BatchTaskSummary {
  hit: number;
  no_candidates: number;
  low_score: number;
  source_blocked: number;
  error: number;
  failed_total: number;
  retryable_keys: string[];
  has_captcha_block?: boolean;
  blocked_providers?: string[];
}

interface SubtitleProviderInfo {
  id?: string;
  provider_id?: string;
  name?: string;
  label?: string;
  note?: string;
  enabled?: boolean;
  status?: 'ready' | 'captcha' | 'limited' | 'error' | string;
  status_label?: string;
  status_detail?: string;
}

interface BatchTaskResultRow {
  canonical_key: string;
  number?: string;
  title?: string;
  ok: boolean;
  provider?: string;
  name?: string;
  score?: number;
  lang_tag?: string;
  reason_code?: 'no_candidates' | 'low_score' | 'source_blocked' | 'error' | string;
  error?: string;
  next_step?: string;
  cooldown_days?: number;
  blocked_providers?: string[];
  best_candidate?: { name?: string; provider?: string; score?: number; lang?: string } | null;
}

interface SubAutoTask {
  id: number;
  state: string;
  scope: string;
  total: number;
  done: number;
  ok_count: number;
  note?: string;
  error?: string;
  created_at?: string;
  summary?: BatchTaskSummary;
  results?: BatchTaskResultRow[];
}

interface AutopilotResp {
  enabled: boolean;
  schedule_mode: 'auto' | 'night_only' | 'manual' | string;
  last_run_at?: string;
  last_status?: string;
  last_summary?: string;
  running?: boolean;
  actionable_missing?: number;
  cooldown_count?: number;
  excluded_no_source?: number;
}

const REASON_META: Record<string, { label: string; cls: string }> = {
  source_blocked: { label: '站点受限', cls: 'bg-amber-500/15 text-amber-200 border-amber-400/30' },
  low_score: { label: '匹配度偏低', cls: 'bg-sky-500/15 text-sky-200 border-sky-400/30' },
  no_candidates: { label: '暂未找到字幕', cls: 'bg-white/[0.08] text-[var(--text-dim)] border-[var(--stroke)]' },
  error: { label: '网络异常', cls: 'bg-rose-500/15 text-rose-200 border-rose-400/30' },
};

interface OwnedSubItem {
  canonical_key: string;
  filename: string;
  display_name?: string;
  source: string;
  provider: string;
  created_at: string;
  exists: boolean;
  lang: string;
}

const TASK_STATE_LABEL: Record<string, { label: string; cls: string }> = {
  running: { label: '搜索中…', cls: 'text-[var(--ink)]' },
  queued: { label: '排队中', cls: 'text-sky-300' },
  done: { label: '已完成', cls: 'text-emerald-300' },
  cancelled: { label: '已取消', cls: 'text-[var(--text-faint)]' },
  failed: { label: '失败', cls: 'text-rose-300' },
};

export const SubtitleWorkbenchPanel: React.FC = () => {
  const navigate = useNavigate();
  const { pushToast, authUser, transportCfg } = useApp();
  const scope = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';

  const [tab, setTab] = useState<'none' | 'missing' | 'tasks' | 'owned' | 'sources'>('none');
  const [searchQ, setSearchQ] = useState('');
  const [contentType, setContentType] = useState('');
  const [healthScope, setHealthScope] = useState<'owned' | 'all'>('owned');
  const [showCooldown, setShowCooldown] = useState(false);
  const filter = tab === 'missing' ? contentType : '';
  const [ownedQ, setOwnedQ] = useState('');
  const [selectedCks, setSelectedCks] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [autopilotBusy, setAutopilotBusy] = useState(false);
  const [expandedTaskId, setExpandedTaskId] = useState<number | null>(null);
  const [taskDetailFilter, setTaskDetailFilter] = useState<'all' | 'ok' | 'source_blocked' | 'low_score' | 'no_candidates' | 'error'>('all');

  // 单部在线搜字幕弹层状态
  const [searchModal, setSearchModal] = useState<{
    ck?: string;
    number: string;
    lab?: boolean;
    resumeId?: string;
    scope: string;
  } | null>(null);

  const { data: trials, refetch: reloadTrials } = useQuery({
    queryKey: ['subtitle-trials', scope],
    enabled: authUser?.role === 'admin',
    queryFn: () => transport.request<{ items: Array<{ id: string; q: string; saved: number }> }>(
      '/api/v1/subtitles/explore/trials', { cache: 'no-store' },
    ),
    retry: false,
    gcTime: 0,
  });

  const closePicker = () => {
    if (searchModal?.lab) void reloadTrials();
    setSearchModal(null);
  };

  // JavZimu 验证码状态（支持顶部健康条内联快速验证）
  const [captchaOpen, setCaptchaOpen] = useState(false);
  const [captchaId, setCaptchaId] = useState('');
  const [captchaImg, setCaptchaImg] = useState('');
  const [captchaCode, setCaptchaCode] = useState('');
  const [captchaBusy, setCaptchaBusy] = useState(false);

  const { data: health, isError: healthFailed, isLoading: checking, refetch: refetchHealth } = useQuery({
    queryKey: ['v1-sub-health', filter, tab === 'missing' ? searchQ : '', healthScope, showCooldown],
    queryFn: async () => {
      const sp = new URLSearchParams({
        status: 'none',
        limit: '60',
        offset: '0',
        scope: healthScope,
        include_cooldown: showCooldown ? 'true' : 'false',
      });
      if (filter) sp.set('content_type', filter);
      if (tab === 'missing' && searchQ.trim()) sp.set('q', searchQ.trim());
      const result = await transport.request<HealthResp>(`/api/v1/subtitles/health?${sp}`);
      // 旧版 v1 忽略分类参数时，使用支持同一参数的兼容路由，避免跨分类批量补字。
      if (filter && result.items?.some(({ content_type: type }) =>
        type !== undefined && (type === 'fc2' || !type ? 'jav' : type) !== filter)) {
        return transport.request<HealthResp>(`/api/user/subtitles/health?${sp}`);
      }
      return result;
    },
  });

  const { data: autopilot, refetch: refetchAutopilot } = useQuery({
    queryKey: ['v1-sub-autopilot'],
    queryFn: () => transport.request<AutopilotResp>('/api/v1/subtitles/autopilot'),
    retry: false,
    refetchInterval: 20000,
  });

  const { data: tasksResp, refetch: refetchTasks } = useQuery({
    queryKey: ['v1-sub-auto-tasks'],
    queryFn: () => transport.request<{ items?: SubAutoTask[]; active?: number }>('/api/v1/subtitles/auto/tasks?limit=20'),
    refetchInterval: tab === 'tasks' ? 3000 : 15000,
  });

  const { data: expandedTaskDetail, isLoading: loadingTaskDetail } = useQuery({
    queryKey: ['v1-sub-auto-task-detail', expandedTaskId],
    queryFn: () => transport.request<SubAutoTask>(`/api/v1/subtitles/auto/task?id=${expandedTaskId}`),
    enabled: tab === 'tasks' && expandedTaskId !== null,
    refetchInterval: (q) => (q.state.data?.state === 'running' || q.state.data?.state === 'queued' ? 3000 : false),
  });

  const { data: queueResp, refetch: refetchQueue } = useQuery({
    queryKey: ['v1-sub-queue'],
    queryFn: () =>
      transport.request<{ items?: Array<Record<string, unknown>>; counts?: Record<string, number> }>('/api/v1/subtitles/queue'),
    enabled: tab === 'tasks',
  });

  const { data: ownedResp, refetch: refetchOwned } = useQuery({
    queryKey: ['v1-sub-owned', ownedQ],
    queryFn: () => {
      const sp = new URLSearchParams({ limit: '100' });
      if (ownedQ.trim()) sp.set('q', ownedQ.trim());
      return transport.request<{ total?: number; items?: OwnedSubItem[] }>(`/api/v1/subtitles/owned?${sp.toString()}`);
    },
    enabled: tab === 'owned',
  });

  const { data: providersResp, refetch: refetchProviders } = useQuery({
    queryKey: ['v1-sub-providers'],
    queryFn: () =>
      transport.request<{
        providers?: SubtitleProviderInfo[];
        items?: SubtitleProviderInfo[];
      }>('/api/v1/subtitles/providers'),
    refetchInterval: 30000,
  });

  const { data: jzStatus, refetch: refetchJz } = useQuery({
    queryKey: ['v1-sub-javzimu-status'],
    queryFn: () => transport.request<Record<string, unknown>>('/api/v1/subtitles/javzimu/status'),
    refetchInterval: 30000,
  });

  const nativeCn = Number(health?.native_cn ?? 0);
  const withSub = Number(health?.with_sub ?? health?.meta?.counts?.ok ?? 0);
  const missingSub = Number(health?.missing ?? health?.meta?.counts?.none ?? 0);
  const excludedNoSource = Number(health?.excluded_no_source ?? autopilot?.excluded_no_source ?? 0);
  const cooldownCount = Number(health?.cooldown_count ?? autopilot?.cooldown_count ?? 0);
  const actionableMissing = Number(health?.actionable_missing ?? Math.max(0, missingSub - cooldownCount));
  const missingItems = health?.items || [];
  const tasks = tasksResp?.items || [];
  const activeTasks = Number(tasksResp?.active || 0);
  const queueItems = queueResp?.items || [];
  const ownedItems = ownedResp?.items || [];
  const providers = providersResp?.providers || providersResp?.items || [];
  const isAdmin = authUser?.role === 'admin';

  const updateAutopilot = async (patch: {
    enabled?: boolean;
    schedule_mode?: 'auto' | 'night_only' | 'manual';
    run_now?: boolean;
    reset_cooldown?: boolean;
  }, toastMsg: string) => {
    setAutopilotBusy(true);
    try {
      const res = await transport.request<{ ok?: boolean; running?: boolean; run_started?: boolean }>('/api/v1/subtitles/autopilot', {
        method: 'POST',
        body: JSON.stringify(patch),
      });
      if (patch.run_now) {
        if (res?.ok === false) {
          pushToast('启动后台自动补字幕巡检失败', 'danger');
        } else if (res?.run_started === true) {
          pushToast(toastMsg, 'accent');
        } else if (res?.running) {
          pushToast('后台自动补字幕巡检已在运行，未重复启动', 'info');
        } else if (res?.run_started === false) {
          pushToast('未启动新一轮后台自动补字幕巡检', 'info');
        } else {
          pushToast('已提交后台自动补字幕巡检请求', 'accent');
        }
      } else {
        pushToast(toastMsg, 'accent');
      }
      await Promise.all([refetchAutopilot(), refetchHealth(), refetchTasks()]);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '更新后台自动补字幕失败', 'danger');
    } finally {
      setAutopilotBusy(false);
    }
  };

  const allMissingSelected =
    missingItems.length > 0 && missingItems.every((it) => selectedCks.includes(it.canonical_key));

  const startBatchAutoMatch = async (cks: string[]) => {
    if (cks.length === 0) {
      pushToast('没有可处理的缺字幕影片', 'info');
      return;
    }
    setBusy(true);
    try {
      await transport.request('/api/v1/subtitles/auto', {
        method: 'POST',
        body: JSON.stringify({ canonical_keys: cks.slice(0, 200), min_score: 65, lang: 'chs' }),
      });
      pushToast(`已提交 ${Math.min(cks.length, 200)} 部影片后台自动寻字`, 'accent');
      setSelectedCks([]);
      setTab('tasks');
      await refetchTasks();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '启动自动寻字失败', 'danger');
    } finally {
      setBusy(false);
    }
  };

  const openSingleSearch = (ck: string, num: string) => {
    setSearchModal({ ck, number: num, scope });
  };

  const fetchCaptchaChallenge = async () => {
    setCaptchaOpen(true);
    setCaptchaBusy(true);
    try {
      const r = await transport.request<{ captchaId?: string; image?: string; captcha?: string }>('/api/v1/subtitles/captcha');
      setCaptchaId(r.captchaId || '');
      setCaptchaImg(r.image || r.captcha || '');
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '获取验证码失败', 'danger');
    } finally {
      setCaptchaBusy(false);
    }
  };

  const submitCaptchaChallenge = async () => {
    if (!captchaCode.trim()) return;
    setCaptchaBusy(true);
    try {
      const res = await transport.request<{ ok?: boolean; remaining?: number; cleared_cooldown?: number }>('/api/v1/subtitles/captcha', {
        method: 'POST',
        body: JSON.stringify({ captchaId, answer: captchaCode.trim(), code: captchaCode.trim() }),
      });
      if (res?.ok) {
        setCaptchaCode('');
        setCaptchaImg('');
        setCaptchaId('');
        setCaptchaOpen(false);
        const unlocked = res.cleared_cooldown ? `，已解锁 ${res.cleared_cooldown} 部受限影片` : '';
        pushToast(`验证通过（可用配额 ${res.remaining ?? 20} 次${unlocked}）`, 'accent');
        await Promise.all([refetchJz(), refetchProviders(), refetchHealth(), refetchTasks()]);
      } else {
        pushToast('验证码校验未通过，请重试', 'danger');
      }
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '验证码提交失败', 'danger');
    } finally {
      setCaptchaBusy(false);
    }
  };

  const clearTaskHistory = async () => {
    setBusy(true);
    try {
      const r = await transport.request<{ ok?: boolean; removed?: number }>('/api/v1/subtitles/auto/tasks/clear', {
        method: 'POST',
      });
      setExpandedTaskId(null);
      pushToast(r?.removed ? `已清理 ${r.removed} 条历史寻字任务` : '暂无可清理的历史记录', 'accent');
      await refetchTasks();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '清理历史记录失败', 'danger');
    } finally {
      setBusy(false);
    }
  };

  const resolveProviderStatus = (p: SubtitleProviderInfo): {
    status: 'ready' | 'captcha' | 'limited' | 'error';
    label: string;
    detail: string;
    dotCls: string;
    boxCls: string;
  } => {
    const pid = String(p.provider_id || p.id || '').toLowerCase();
    let st = String(p.status || '').toLowerCase();
    if (!st && pid === 'javzimu' && jzStatus && jzStatus.verified === false) {
      st = 'captcha';
    }
    if (st === 'captcha') {
      return {
        status: 'captcha',
        label: p.status_label || '需完成验证',
        detail: p.status_detail || '点击即可快速输入验证码解锁高速抓字',
        dotCls: 'bg-amber-400',
        boxCls: 'border-amber-400/35 bg-amber-500/10 text-amber-100 hover:bg-amber-500/15',
      };
    }
    if (st === 'limited') {
      return {
        status: 'limited',
        label: p.status_label || '限流冷却中',
        detail: p.status_detail || '触发站点限流，批量任务会自动跳过该源',
        dotCls: 'bg-amber-400',
        boxCls: 'border-amber-400/30 bg-amber-500/10 text-amber-200',
      };
    }
    if (st === 'error') {
      return {
        status: 'error',
        label: p.status_label || '暂不可用',
        detail: p.status_detail || '当前来源连接异常',
        dotCls: 'bg-rose-400',
        boxCls: 'border-rose-400/30 bg-rose-500/10 text-rose-200',
      };
    }
    return {
      status: 'ready',
      label: p.status_label || '正常可用',
      detail: p.status_detail || '',
      dotCls: 'bg-emerald-400',
      boxCls: 'border-[var(--stroke)] bg-white/[0.04] text-white/90',
    };
  };

  const finishedTaskCount = tasks.filter((t) => t.state !== 'running' && t.state !== 'queued').length;

  return (
    <section className="glass-card p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2 text-sm font-bold text-white">
            <Subtitles className="w-4 h-4 text-[var(--ink)]" />
            <span>全库字幕管理工作台</span>
            {activeTasks > 0 && <span className="text-xs text-[var(--ink)]">寻字中 {activeTasks}</span>}
          </div>
          <div className="text-[11px] text-[var(--text-faint)]">
            可按影片挑选中、日、英字幕。也能只查编号，不添加影片。
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {authUser?.role === 'admin' ? (
            <GlassCapsule size="sm" onClick={() => setSearchModal({ number: '', lab: true, scope })}>
              试查字幕
            </GlassCapsule>
          ) : null}
          <PrimaryCta
            size="sm"
            disabled={busy || missingItems.length === 0}
            onClick={() => void startBatchAutoMatch(missingItems.filter((i) => !i.cooldown_until).slice(0, 50).map((i) => i.canonical_key))}
          >
            <Zap className="w-3.5 h-3.5" /> 一键补全 50 部新缺字幕
          </PrimaryCta>
          <GlassCapsule
            size="sm"
            active={tab === 'missing'}
            onClick={() => setTab((v) => (v === 'missing' ? 'none' : 'missing'))}
          >
            缺字幕影片 ({actionableMissing.toLocaleString()})
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            active={tab === 'tasks'}
            onClick={() => setTab((v) => (v === 'tasks' ? 'none' : 'tasks'))}
          >
            <ListChecks className="w-3.5 h-3.5" /> 寻字任务 {activeTasks > 0 ? `(${activeTasks})` : ''}
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            active={tab === 'owned'}
            onClick={() => setTab((v) => (v === 'owned' ? 'none' : 'owned'))}
          >
            已保存字幕
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            active={tab === 'sources'}
            onClick={() => setTab((v) => (v === 'sources' ? 'none' : 'sources'))}
          >
            <ShieldCheck className="w-3.5 h-3.5" /> 字幕源
          </GlassCapsule>
          <GlassCapsule size="sm" title="刷新字幕体检" onClick={() => { void refetchHealth(); void refetchTasks(); void refetchAutopilot(); }}>
            <RefreshCw className="w-3.5 h-3.5" />
          </GlassCapsule>
        </div>
      </div>

      {/* 后台自动补字幕控制条 */}
      {autopilot ? (
        <div className="rounded-2xl border border-[var(--stroke)] bg-white/[0.03] px-3.5 py-3 flex flex-wrap items-center justify-between gap-2.5 text-xs">
          <div className="space-y-1 min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <Sparkles className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
              <span className="font-semibold text-white">后台自动补字幕</span>
              <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                autopilot.enabled
                  ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-400/30'
                  : 'bg-white/[0.06] text-[var(--text-dim)] border border-[var(--stroke)]'
              }`}>
                {autopilot.enabled
                  ? (autopilot.schedule_mode === 'auto' ? '开启中 · 全天静默分批' : '开启中 · 仅夜间巡检')
                  : '已暂停'}
              </span>
              {autopilot.running ? (
                <span className="text-[11px] text-[var(--ink)]">正在后台巡检…</span>
              ) : null}
            </div>
            <div className="text-[11px] text-[var(--text-dim)] leading-relaxed">
              仅处理有片源或想看的非中文影片，未检索过的新片优先；全网无源冷却 14 天，站点受限自动短冷却 6 小时且批量自动跳过受限源，不再卡死队头。
              {autopilot.last_summary ? ` 上次巡检：${autopilot.last_summary}` : ''}
            </div>
          </div>
          {isAdmin ? (
            <div className="flex flex-wrap items-center gap-1.5 shrink-0">
              <GlassCapsule
                size="sm"
                active={autopilot.enabled}
                disabled={autopilotBusy}
                onClick={() => void updateAutopilot(
                  { enabled: !autopilot.enabled },
                  autopilot.enabled ? '已暂停后台自动补字幕' : '已开启后台自动补字幕',
                )}
              >
                {autopilot.enabled ? '暂停自动' : '开启自动'}
              </GlassCapsule>
              {autopilot.enabled ? (
                <GlassCapsule
                  size="sm"
                  disabled={autopilotBusy}
                  onClick={() => void updateAutopilot(
                    { schedule_mode: autopilot.schedule_mode === 'auto' ? 'night_only' : 'auto' },
                    autopilot.schedule_mode === 'auto' ? '已切换为仅夜间自动补字幕' : '已切换为全天分批静默补字幕',
                  )}
                >
                  <Clock className="w-3 h-3" />
                  {autopilot.schedule_mode === 'auto' ? '切为仅夜间' : '切为全天静默'}
                </GlassCapsule>
              ) : null}
              <GlassCapsule
                size="sm"
                disabled={autopilotBusy || Boolean(autopilot.running)}
                onClick={() => void updateAutopilot({ run_now: true }, '已启动一轮后台自动补字幕巡检')}
              >
                <Play className="w-3 h-3" /> 立即巡检一轮
              </GlassCapsule>
              {cooldownCount > 0 ? (
                <GlassCapsule
                  size="sm"
                  disabled={autopilotBusy}
                  title="清空 14 天冷却记录，让之前未找到字幕的影片重新参与检索"
                  onClick={() => void updateAutopilot({ reset_cooldown: true }, `已清空 ${cooldownCount} 部影片的寻字冷却`)}
                >
                  <RotateCcw className="w-3 h-3" /> 清空冷却 ({cooldownCount})
                </GlassCapsule>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2.5 text-xs tabular-nums">
        {health ? <>
          <span className="rounded-xl bg-white/5 px-3 py-2">已有字幕 <b className="ml-1 text-emerald-300">{withSub.toLocaleString()}</b></span>
          <span className="rounded-xl bg-white/5 px-3 py-2">
            {healthScope === 'owned' ? '待补字幕（有片源/想看）' : '全部缺字幕'}
            <b className="ml-1 text-amber-200">{actionableMissing.toLocaleString()}</b>
            {cooldownCount > 0 ? <span className="ml-1.5 text-[11px] text-[var(--text-dim)]">（另有 {cooldownCount.toLocaleString()} 部冷却中）</span> : null}
          </span>
          {healthScope === 'owned' && excludedNoSource > 0 && (
            <span className="rounded-full bg-white/5 px-3 py-1 text-[var(--text-dim)]">已自动排除 {excludedNoSource.toLocaleString()} 部无片源作品</span>
          )}
          {nativeCn > 0 && <span className="rounded-full bg-white/5 px-3 py-1 text-[var(--text-dim)]">已排除 {nativeCn.toLocaleString()} 部原生中文免补字</span>}
        </> : healthFailed ? '无法读取字幕状态，请刷新重试' : '正在读取字幕状态…'}
      </div>

      {/* 实时字幕源健康状态条（无需切页即可一眼看出哪个源受限，并支持内联快速验证） */}
      {providers.length > 0 ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-[11px] text-[var(--text-faint)]">字幕源状态</span>
            {providers.map((p, idx) => {
              const info = resolveProviderStatus(p);
              const pid = String(p.provider_id || p.id || idx);
              const isJz = pid.toLowerCase() === 'javzimu';
              const interactive = isJz && info.status === 'captcha';
              const content = (
                <>
                  <span className={`h-2 w-2 rounded-full shrink-0 ${info.dotCls}`} />
                  <span className="font-medium">{p.label || p.name || pid}</span>
                  <span className="text-[11px] opacity-80">· {info.label}</span>
                </>
              );
              return interactive ? (
                <button
                  key={pid}
                  type="button"
                  title={info.detail}
                  onClick={() => void fetchCaptchaChallenge()}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition cursor-pointer ${info.boxCls}`}
                >
                  {content}
                  <span className="ml-0.5 underline underline-offset-2 text-[11px]">立即验证</span>
                </button>
              ) : (
                <span
                  key={pid}
                  title={info.detail}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${info.boxCls}`}
                >
                  {content}
                </span>
              );
            })}
          </div>

          {captchaOpen ? (
            <div className="rounded-2xl border border-amber-400/35 bg-amber-500/[0.08] p-3.5 text-xs space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 font-semibold text-amber-100">
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-300 shrink-0" />
                  <span>完成 JavZimu 验证后将自动解锁受限影片并恢复高速抓字</span>
                </div>
                <div className="flex items-center gap-1.5">
                  <GlassCapsule size="sm" disabled={captchaBusy} onClick={() => void fetchCaptchaChallenge()}>
                    换一张
                  </GlassCapsule>
                  <GlassCapsule size="sm" onClick={() => setCaptchaOpen(false)}>
                    收起
                  </GlassCapsule>
                </div>
              </div>
              {captchaImg ? (
                <div className="flex flex-wrap items-center gap-2">
                  <img src={captchaImg} alt="验证码" className="h-10 rounded-lg bg-white p-1" />
                  <input
                    value={captchaCode}
                    onChange={(e) => setCaptchaCode(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter' && captchaCode.trim()) void submitCaptchaChallenge(); }}
                    placeholder="输入图中字符"
                    className="px-3 py-1.5 rounded-xl bg-white/[0.08] border border-[var(--stroke)] text-white w-36"
                  />
                  <PrimaryCta
                    size="sm"
                    disabled={captchaBusy || !captchaCode.trim()}
                    onClick={() => void submitCaptchaChallenge()}
                  >
                    {captchaBusy ? '校验中…' : '提交验证'}
                  </PrimaryCta>
                </div>
              ) : (
                <div className="text-[11px] text-amber-200/80">正在获取验证码图片…</div>
              )}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Tab 1: 缺字幕影片列表（搜索 + 勾选批量寻字 + 单部在线挑字） */}
      {tab === 'missing' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1.5">
              {[['', '全部需补字'], ['jav', '日本影片 (JAV/FC2)'], ['anime', '里番动漫'], ['western', '欧美影片']].map(([value, label]) => (
                <GlassCapsule key={value} size="sm" active={filter === value}
                  onClick={() => { setContentType(value); setSelectedCks([]); }}>{label}</GlassCapsule>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <GlassCapsule
                size="sm"
                active={healthScope === 'owned'}
                onClick={() => { setHealthScope((s) => (s === 'owned' ? 'all' : 'owned')); setSelectedCks([]); }}
              >
                {healthScope === 'owned' ? '仅看有片源/想看' : '已含无片源作品'}
              </GlassCapsule>
              {cooldownCount > 0 ? (
                <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                  <input
                    type="checkbox"
                    checked={showCooldown}
                    onChange={(e) => { setShowCooldown(e.target.checked); setSelectedCks([]); }}
                    className="accent-[var(--accent)]"
                  />
                  <span>显示冷却中 ({cooldownCount})</span>
                </label>
              ) : null}
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="relative flex-1 min-w-[200px] max-w-md">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                value={searchQ}
                onChange={(e) => { setSearchQ(e.target.value); setSelectedCks([]); }}
                placeholder="按番号或片名搜索缺字幕影片…"
                className="w-full pl-8 pr-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <label className="inline-flex items-center gap-1.5 cursor-pointer text-white">
                <input
                  type="checkbox"
                  checked={allMissingSelected}
                  onChange={() =>
                    setSelectedCks(allMissingSelected ? [] : missingItems.map((i) => i.canonical_key))
                  }
                  className="accent-[var(--accent)]"
                />
                全选当前 ({missingItems.length})
              </label>
              <PrimaryCta
                size="sm"
                disabled={busy || selectedCks.length === 0}
                onClick={() => void startBatchAutoMatch(selectedCks)}
              >
                <Zap className="w-3.5 h-3.5" /> 批量自动寻字 ({selectedCks.length})
              </PrimaryCta>
              <GlassCapsule
                size="sm"
                disabled={busy || selectedCks.length === 0}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await transport.request('/api/v1/subtitles/queue/add', {
                      method: 'POST',
                      body: JSON.stringify({ canonical_keys: selectedCks, lang: 'chs' }),
                    });
                    pushToast(`已将 ${selectedCks.length} 部加入待配队列`, 'accent');
                    setSelectedCks([]);
                    await refetchHealth();
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                加入待配队列
              </GlassCapsule>
            </div>
          </div>

          <div className="space-y-1.5 max-h-[380px] overflow-y-auto pr-1">
            {missingItems.map((it) => {
              const checked = selectedCks.includes(it.canonical_key);
              return (
                <div
                  key={it.canonical_key}
                  className="px-3 py-2.5 rounded-xl bg-black/30 border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2"
                >
                  <label className="flex items-center gap-2.5 min-w-0 flex-1 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setSelectedCks((prev) =>
                          prev.includes(it.canonical_key)
                            ? prev.filter((x) => x !== it.canonical_key)
                            : [...prev, it.canonical_key],
                        )
                      }
                      className="accent-[var(--accent)] shrink-0"
                    />
                    <span className="font-mono font-semibold text-[var(--ink)] shrink-0">{it.number}</span>
                    <span className="text-white/90 truncate">{it.title || it.number}</span>
                    {it.cooldown_until ? (
                      <span
                        title={it.last_miss_error || '上次未找到合格字幕，14 天内自动跳过'}
                        className="px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-400/30 text-[10px] text-amber-200 shrink-0"
                      >
                        冷却中 · {REASON_META[it.last_miss_reason || '']?.label || '暂无合格中字'}
                      </span>
                    ) : it.queue_state ? (
                      <span className="px-1.5 py-0.5 rounded bg-white/[0.08] text-[10px] text-[var(--text-dim)] shrink-0">
                        队列：{it.queue_state}
                      </span>
                    ) : null}
                  </label>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <GlassCapsule size="sm" onClick={() => void openSingleSearch(it.canonical_key, it.number)}>
                      <Search className="w-3 h-3" /> 在线找字
                    </GlassCapsule>
                    <GlassCapsule size="sm" onClick={() => navigate(`/item/${it.metadata_id}`)}>
                      <ExternalLink className="w-3 h-3" /> 详情
                    </GlassCapsule>
                  </div>
                </div>
              );
            })}
            {missingItems.length === 0 ? (
              <div className="py-6 text-center text-[var(--text-dim)]">{checking ? '正在检查…' : healthFailed ? '请刷新后重试' : '没有符合条件的缺字幕影片'}</div>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Tab 2: 自动寻字任务进度与队列 */}
      {tab === 'tasks' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-4 text-xs">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-semibold text-white">批量自动寻字任务 ({tasks.length})</div>
              {finishedTaskCount > 0 ? (
                <GlassCapsule size="sm" disabled={busy} onClick={() => void clearTaskHistory()}>
                  <Trash2 className="w-3 h-3" /> 清理历史记录 ({finishedTaskCount})
                </GlassCapsule>
              ) : null}
            </div>
            {tasks.length === 0 ? (
              <div className="py-4 text-center text-[var(--text-dim)]">暂无后台寻字记录，可在上方点击「一键补全 50 部新缺字幕」启动。</div>
            ) : (
              <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1">
                {tasks.map((t) => {
                  const st = TASK_STATE_LABEL[t.state] || { label: t.state, cls: 'text-[var(--text-dim)]' };
                  const pct = t.total > 0 ? Math.min(100, Math.round((t.done / t.total) * 100)) : 0;
                  const summary = t.summary;
                  const isExpanded = expandedTaskId === t.id;
                  const detailRows = isExpanded ? (expandedTaskDetail?.results || []) : [];
                  const filteredRows = detailRows.filter((row) => {
                    if (taskDetailFilter === 'all') return true;
                    if (taskDetailFilter === 'ok') return row.ok;
                    return !row.ok && (row.reason_code || 'error') === taskDetailFilter;
                  });
                  return (
                    <div key={t.id} className="p-3.5 rounded-xl bg-black/30 border border-[var(--stroke)] space-y-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-white">任务 #{t.id}（{t.scope}）</span>
                          <span className={`font-semibold ${st.cls}`}>{st.label}</span>
                          <span className="text-[var(--text-dim)] tabular-nums">
                            进度 {t.done}/{t.total} · 成功命中 {t.ok_count} 部
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {summary && summary.has_captcha_block ? (
                            <GlassCapsule size="sm" onClick={() => void fetchCaptchaChallenge()}>
                              <AlertTriangle className="w-3 h-3 text-amber-300" /> 完成验证
                            </GlassCapsule>
                          ) : null}
                          {summary && summary.retryable_keys.length > 0 && t.state !== 'running' && t.state !== 'queued' ? (
                            <GlassCapsule
                              size="sm"
                              disabled={busy}
                              onClick={() => void startBatchAutoMatch(summary.retryable_keys)}
                            >
                              <RotateCcw className="w-3 h-3" /> 重试受限项 ({summary.retryable_keys.length})
                            </GlassCapsule>
                          ) : null}
                          {t.done > 0 ? (
                            <GlassCapsule
                              size="sm"
                              active={isExpanded}
                              onClick={() => {
                                setTaskDetailFilter('all');
                                setExpandedTaskId((cur) => (cur === t.id ? null : t.id));
                              }}
                            >
                              {isExpanded ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                              {isExpanded ? '收起明细' : `查看明细 (${t.done})`}
                            </GlassCapsule>
                          ) : null}
                          {(t.state === 'running' || t.state === 'queued') ? (
                            <GlassCapsule
                              size="sm"
                              onClick={async () => {
                                await transport.request('/api/v1/subtitles/auto/task/cancel', {
                                  method: 'POST',
                                  body: JSON.stringify({ id: t.id }),
                                });
                                pushToast(`已取消任务 #${t.id}`, 'info');
                                await refetchTasks();
                              }}
                            >
                              <XCircle className="w-3.5 h-3.5" /> 取消任务
                            </GlassCapsule>
                          ) : null}
                        </div>
                      </div>
                      <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                        <div
                          className="h-full rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--ink)] transition-all"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      {summary ? (
                        <div className="space-y-1.5">
                          <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
                            <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-400/25">
                              已命中 {summary.hit}
                            </span>
                            {summary.source_blocked > 0 ? (
                              <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-200 border border-amber-400/25">
                                站点受限 {summary.source_blocked}（短冷却 6 小时）
                              </span>
                            ) : null}
                            {summary.low_score > 0 ? (
                              <span className="px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-200 border border-sky-400/25">
                                评分/语种未达标 {summary.low_score}（冷却 14 天）
                              </span>
                            ) : null}
                            {summary.no_candidates > 0 ? (
                              <span className="px-2 py-0.5 rounded-full bg-white/[0.06] text-[var(--text-dim)] border border-[var(--stroke)]">
                                全网无源 {summary.no_candidates}（冷却 14 天）
                              </span>
                            ) : null}
                            {summary.error > 0 ? (
                              <span className="px-2 py-0.5 rounded-full bg-rose-500/15 text-rose-200 border border-rose-400/25">
                                网络异常 {summary.error}（短冷却 6 小时）
                              </span>
                            ) : null}
                          </div>
                          {summary.blocked_providers && summary.blocked_providers.length > 0 ? (
                            <div className="text-[11px] text-amber-200/90">
                              本批自动跳过受限源：{summary.blocked_providers.join('、')}（其余健康源已正常检索）
                            </div>
                          ) : null}
                        </div>
                      ) : t.note ? (
                        <div className="text-[11px] text-[var(--text-faint)]">{t.note}</div>
                      ) : null}

                      {isExpanded ? (
                        <div className="pt-2.5 border-t border-[var(--stroke)] space-y-2.5">
                          <div className="flex flex-wrap gap-1.5">
                            {[
                              ['all', `全部 (${detailRows.length})`],
                              ['ok', `已命中 (${detailRows.filter((r) => r.ok).length})`],
                              ['source_blocked', `站点受限 (${detailRows.filter((r) => !r.ok && r.reason_code === 'source_blocked').length})`],
                              ['low_score', `未达标 (${detailRows.filter((r) => !r.ok && r.reason_code === 'low_score').length})`],
                              ['no_candidates', `全网无源 (${detailRows.filter((r) => !r.ok && r.reason_code === 'no_candidates').length})`],
                            ].map(([key, label]) => (
                              <GlassCapsule
                                key={key}
                                size="sm"
                                active={taskDetailFilter === key}
                                onClick={() => setTaskDetailFilter(key as typeof taskDetailFilter)}
                              >
                                {label}
                              </GlassCapsule>
                            ))}
                          </div>
                          {loadingTaskDetail ? (
                            <div className="py-4 text-center text-[var(--text-dim)]">正在读取任务明细…</div>
                          ) : filteredRows.length === 0 ? (
                            <div className="py-3 text-center text-[var(--text-dim)]">当前分类下暂无记录</div>
                          ) : (
                            <div className="space-y-1.5 max-h-[300px] overflow-y-auto pr-1">
                              {filteredRows.map((row, idx) => {
                                const rm = REASON_META[row.reason_code || 'error'] || REASON_META.error;
                                const displayNum = row.number || row.canonical_key;
                                const conciseMiss =
                                  row.reason_code === 'source_blocked'
                                    ? row.best_candidate?.score
                                      ? `其余可用源最高 ${row.best_candidate.score} 分（未达线）`
                                      : '其余可用源暂无匹配 · 已短冷却 6 小时跳过队头'
                                    : row.error || '未找到合格字幕';
                                return (
                                  <div
                                    key={`${row.canonical_key}-${idx}`}
                                    className="px-3 py-2 rounded-lg bg-white/[0.03] border border-[var(--stroke)] flex flex-wrap items-start justify-between gap-2"
                                  >
                                    <div className="min-w-0 flex-1 space-y-0.5">
                                      <div className="flex flex-wrap items-center gap-1.5">
                                        <span className="font-mono font-semibold text-[var(--ink)]">{displayNum}</span>
                                        {row.title ? <span className="text-white/85 truncate max-w-[260px]">{row.title}</span> : null}
                                        {row.ok ? (
                                          <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-400/25 text-[10px]">
                                            已命中 · {row.provider || '在线源'}{row.score ? ` · ${row.score}分` : ''}
                                          </span>
                                        ) : (
                                          <span className={`px-1.5 py-0.5 rounded border text-[10px] ${rm.cls}`}>
                                            {rm.label}
                                          </span>
                                        )}
                                      </div>
                                      {!row.ok ? (
                                        <div className="text-[11px] text-[var(--text-dim)] leading-relaxed truncate">
                                          {conciseMiss}
                                        </div>
                                      ) : row.name ? (
                                        <div className="text-[11px] text-[var(--text-faint)] truncate">{row.name}</div>
                                      ) : null}
                                    </div>
                                    {!row.ok ? (
                                      <GlassCapsule
                                        size="sm"
                                        onClick={() => openSingleSearch(row.canonical_key, displayNum)}
                                      >
                                        <Search className="w-3 h-3" /> 手动挑字
                                      </GlassCapsule>
                                    ) : null}
                                  </div>
                                );
                              })}
                            </div>
                          )}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {queueItems.length > 0 ? (
            <div className="pt-3 border-t border-[var(--stroke)] space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-white">手动待配队列 ({queueItems.length})</span>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const r = await transport.request<{ removed?: number }>('/api/v1/subtitles/queue/clear-dead', { method: 'POST' });
                    pushToast(`已清理 ${r.removed ?? 0} 条失败/跳过项`, 'accent');
                    await refetchQueue();
                  }}
                >
                  清理失败/跳过项
                </GlassCapsule>
              </div>
              <div className="flex flex-wrap gap-2">
                {queueItems.slice(0, 30).map((q, i) => (
                  <span
                    key={`${String(q.canonical_key)}-${i}`}
                    className="px-2.5 py-1 rounded-full bg-white/[0.05] border border-[var(--stroke)] text-[11px] text-white/90"
                  >
                    {String(q.canonical_key)} · <span className="text-[var(--ink)]">{String(q.state || '')}</span>
                  </span>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Tab 3: 已存字幕台账（全库检索与安全移除） */}
      {tab === 'owned' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <input
              value={ownedQ}
              onChange={(e) => setOwnedQ(e.target.value)}
              placeholder="按番号或字幕文件名筛选已托管字幕…"
              className="flex-1 min-w-[200px] max-w-md px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <span className="text-[var(--text-dim)] tabular-nums">
              全库已托管 {(ownedResp?.total ?? ownedItems.length).toLocaleString()} 份字幕
            </span>
          </div>
          <div className="space-y-1.5 max-h-[360px] overflow-y-auto pr-1">
            {ownedItems.map((o) => (
              <div
                key={`${o.canonical_key}-${o.filename}`}
                className="px-3 py-2 rounded-xl bg-black/30 border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2"
              >
                <div className="min-w-0 flex-1 flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-[var(--ink)]">{o.canonical_key}</span>
                  <span className="text-white/90 truncate">{o.display_name || o.filename}</span>
                  <span className="px-1.5 py-0.5 rounded bg-white/[0.07] text-[10px] text-[var(--text-dim)]">
                    {o.provider || o.source || '已托管'}
                  </span>
                  <span className="text-[10px] text-[var(--text-faint)]">{o.lang}</span>
                </div>
                <button
                  type="button"
                  title="安全删除这份托管字幕（不碰原盘）"
                  onClick={async () => {
                    if (!window.confirm(`确认删除 ${o.canonical_key} 的托管字幕 ${o.filename}？`)) return;
                    await transport.request(
                      `/api/v1/subtitles/owned?canonical_key=${encodeURIComponent(o.canonical_key)}&filename=${encodeURIComponent(o.filename)}`,
                      { method: 'DELETE' },
                    );
                    pushToast('已安全移除托管字幕', 'accent');
                    await Promise.all([refetchOwned(), refetchHealth()]);
                  }}
                  className="text-[var(--text-faint)] hover:text-rose-300 cursor-pointer p-1"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
            {ownedItems.length === 0 ? (
              <div className="py-5 text-center text-[var(--text-dim)]">未找到符合条件的托管字幕</div>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Tab 4: 字幕源状态与 JavZimu 验证码 */}
      {tab === 'sources' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            {providers.map((p, idx) => {
              const info = resolveProviderStatus(p);
              return (
                <div
                  key={p.id || p.provider_id || idx}
                  className={`px-3 py-2.5 rounded-xl border space-y-1 ${info.boxCls}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-white">
                      {info.status === 'ready' ? (
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                      ) : (
                        <AlertTriangle className="w-3.5 h-3.5 text-amber-300 shrink-0" />
                      )}
                      {p.label || p.name || p.provider_id || p.id}
                    </span>
                    <span className="text-[11px] opacity-90">{info.label}</span>
                  </div>
                  {info.detail ? (
                    <div className="text-[11px] opacity-75 leading-relaxed">{info.detail}</div>
                  ) : null}
                </div>
              );
            })}
          </div>

          <div className="p-3.5 rounded-xl bg-black/25 border border-[var(--stroke)] space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-semibold text-white">JavZimu 在线字幕源验证状态</div>
                <div className="text-[11px] text-[var(--text-dim)] mt-0.5">
                  {jzStatus?.verified ? '当前已通过验证，可正常高速抓字' : '若遇到人机验证拦截，点右侧获取验证码图完成一次验证即可（通过后自动解锁受限影片）'}
                </div>
              </div>
              <GlassCapsule
                size="sm"
                disabled={captchaBusy}
                onClick={() => void fetchCaptchaChallenge()}
              >
                获取验证码
              </GlassCapsule>
            </div>
            {captchaImg ? (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <img src={captchaImg} alt="验证码" className="h-10 rounded-lg bg-white p-1" />
                <input
                  value={captchaCode}
                  onChange={(e) => setCaptchaCode(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && captchaCode.trim()) void submitCaptchaChallenge(); }}
                  placeholder="输入图中字符"
                  className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-36"
                />
                <PrimaryCta
                  size="sm"
                  disabled={captchaBusy || !captchaCode.trim()}
                  onClick={() => void submitCaptchaChallenge()}
                >
                  {captchaBusy ? '校验中…' : '提交验证'}
                </PrimaryCta>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* 单部在线搜字幕挑选弹窗 */}
      {authUser?.role === 'admin' && trials?.items?.length ? (
        <div className="mt-3 space-y-2 text-xs" aria-label="最近试查">
          <p className="text-[var(--text-dim)]">最近试查 · 仅本人可见，20 分钟后清空</p>
          {trials.items.map((trial) => (
            <div key={trial.id} className="flex flex-wrap items-center gap-2">
              <GlassCapsule size="sm" onClick={() => setSearchModal({
                number: trial.q, lab: true, resumeId: trial.id, scope,
              })}>{trial.q} · 暂存 {trial.saved} 份</GlassCapsule>
              <GlassCapsule size="sm" aria-label={'清理这次试查 ' + trial.q} onClick={async () => {
                try {
                  await transport.request('/api/v1/subtitles/explore/' + encodeURIComponent(trial.id), { method: 'DELETE' });
                } catch {
                  pushToast('未清理。请等正在进行的试查结束后重试', 'danger');
                }
                void reloadTrials();
              }}>清理试查</GlassCapsule>
            </div>
          ))}
        </div>
      ) : null}
      {searchModal && searchModal.scope === scope ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={closePicker}
        >
          <div
            className="w-full max-w-2xl max-h-[82vh] rounded-3xl glass-bar edge-light flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-3.5 border-b border-[var(--stroke)] flex items-center justify-between shrink-0">
              <div className="text-sm font-bold text-white">{searchModal.lab ? '试查字幕' : '挑选字幕 · ' + searchModal.number}</div>
              <GlassCapsule size="sm" onClick={closePicker}>关闭</GlassCapsule>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-2.5 text-xs">
              <SubtitleFinder
                key={scope}
                canonicalKey={searchModal.ck}
                initialQuery={searchModal.number}
                autoSearch={!searchModal.lab}
                lab={searchModal.lab}
                resumeId={searchModal.resumeId}
                onSaved={() => {
                  if (searchModal.lab) { void reloadTrials(); return; }
                  pushToast('已加入影片字幕，原选择已保留', 'accent');
                  void refetchOwned();
                  void refetchHealth();
                }}
                onCaptcha={() => { closePicker(); setTab('sources'); }}
              />
              {!searchModal.lab ? <SiteRepairLink group="字幕" /> : null}
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
};
