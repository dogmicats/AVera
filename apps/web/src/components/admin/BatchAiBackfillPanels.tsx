import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { CheckCircle2, Languages, Pause, Play, Plus, RefreshCw, Sparkles, Tag } from 'lucide-react';
import {
  fetchTranslateBackfillStatus,
  fetchTranslatePlan,
  resumeV1IdleBackfill,
  saveTranslatePolicy,
  startTranslateBackfillBg,
  stopTranslateBackfillBg,
} from '@/api/averaV1';
import {
  addCustomPlotTag,
  backfillPlotTagsZeroAi,
  fetchChaptersBackfillEstimate,
  fetchChaptersBackfillStatus,
  saveChaptersPolicy,
  startChaptersBackfill,
  stopChaptersBackfill,
  toggleVisionEngine,
  updateVisionEngineSettings,
} from '@/api/client';
import { useExperienceCapabilities } from '@/api/firstRun';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';
import { getVisionStatus, performVisionAction } from '@/api/visionEngine';
import { VisionEngine } from './VisionEngine';

const CHAP_BATCH_OPTIONS = [10, 20, 50, 100];
const TRANS_BATCH_OPTIONS = [10, 30, 100, 200];
const VISION_BATCH_OPTIONS = [50, 100, 150, 500];

type IdleTrack = 'vision' | 'chapters' | 'translate';

interface IdleBackfillStats {
  last_tick_at?: string;
  today_date?: string;
  today_vision?: number;
  today_chapters?: number;
  today_translate?: number;
  last_vision_at?: string;
  last_chapters_at?: string;
  last_translate_at?: string;
  last_status?: string;
  track_status?: Partial<Record<IdleTrack, string>>;
  track_note?: Partial<Record<IdleTrack, string>>;
}

function formatIdleTime(iso?: string): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function renderIdleStatusLine(
  enabled: boolean,
  track: IdleTrack,
  stats: IdleBackfillStats | undefined,
  todayCount: number,
  lastAt: string | undefined,
  unitLabel: string,
  opts?: {
    running?: boolean;
    resuming?: boolean;
    onResume?: () => void;
  },
): React.ReactNode {
  if (!enabled) {
    return (
      <div className="text-[11px] text-[var(--text-faint)]">
        后台空闲自动补齐未开启（切到「后台补齐」或勾选开关后，每 15 分钟空闲自动推进）
      </div>
    );
  }
  const ownTime = formatIdleTime(lastAt);
  const tickTime = formatIdleTime(stats?.last_tick_at);
  const timeSuffix = ownTime ? ` · 上次 ${ownTime}` : tickTime ? ` · 巡检 ${tickTime}` : '';
  const rawTrackState = stats?.track_status?.[track];
  const fallbackGlobal =
    track === 'vision'
      ? (stats?.last_status === 'yielded_playback' ? 'yielded_playback' : 'idle')
      : (stats?.last_status || 'idle');
  let trackState = rawTrackState || fallbackGlobal;
  // Local vision model is completely decoupled from cloud LLM quota/circuit breaker.
  if (track === 'vision' && (trackState === 'fuse_tripped' || trackState === 'offpeak_wait')) {
    trackState = 'idle';
  }
  const note = track === 'vision' && rawTrackState === 'fuse_tripped' ? '' : (stats?.track_note?.[track] || '').trim();
  const isAlert = trackState === 'fuse_tripped' || trackState === 'disabled' || trackState === 'error';
  const effectiveWarn = !opts?.running && (trackState === 'fuse_tripped' || trackState === 'disabled');
  const effectiveErr = !opts?.running && trackState === 'error';
  const statusTag = opts?.running
    ? '当前批次运行中（空闲值守已开启）'
    : trackState === 'fuse_tripped'
      ? note || '触发额度或熔断保护，已暂停'
      : trackState === 'error'
        ? note || '本轮自动执行异常，等待重试'
        : trackState === 'disabled'
          ? note || '模型未就绪或已暂停'
          : trackState === 'yielded_playback'
            ? '观影避让中'
            : trackState === 'offpeak_wait'
              ? '等待夜间低价时段'
              : '后台空闲值守中（每 15 分钟）';
  const boxCls = effectiveErr
    ? 'bg-rose-500/[0.08] border-rose-400/25'
    : effectiveWarn
      ? 'bg-amber-500/[0.08] border-amber-400/25'
      : 'bg-emerald-500/[0.07] border-emerald-400/20';
  const textCls = effectiveErr ? 'text-rose-200' : effectiveWarn ? 'text-amber-200' : 'text-emerald-200';
  const countCls = effectiveErr ? 'text-rose-100/90' : effectiveWarn ? 'text-amber-100/90' : 'text-emerald-100/90';
  const dotCls = effectiveErr ? 'bg-rose-400' : effectiveWarn ? 'bg-amber-400' : 'bg-emerald-400';
  const showResumeBtn = track !== 'vision' && isAlert && !opts?.running && Boolean(opts?.onResume);
  return (
    <div className={`flex flex-wrap items-center justify-between gap-1.5 rounded-xl border px-2.5 py-1.5 text-[11px] tabular-nums ${boxCls}`}>
      <span className={`inline-flex items-center gap-1.5 ${textCls}`}>
        <span className={`h-1.5 w-1.5 rounded-full shrink-0 ${dotCls}`} />
        <span>{statusTag}</span>
      </span>
      <div className="flex items-center gap-2">
        <span className={countCls}>
          今日自动 +{todayCount} {unitLabel}
          {timeSuffix}
        </span>
        {showResumeBtn ? (
          <button
            type="button"
            disabled={opts?.resuming}
            onClick={opts?.onResume}
            className="px-2 py-0.5 rounded-full bg-white/12 hover:bg-white/20 border border-white/20 text-white text-[10px] font-medium cursor-pointer disabled:opacity-50"
          >
            {opts?.resuming ? '恢复中…' : '解除暂停并巡检'}
          </button>
        ) : null}
      </div>
    </div>
  );
}

export const BatchAiBackfillPanels: React.FC = () => {
  const { pushToast } = useApp();
  const { data: expCap } = useExperienceCapabilities();

  const [chapLimit, setChapLimit] = useState(20);
  const [transLimit, setTransLimit] = useState(30);
  const [visionLimit, setVisionLimit] = useState(100);
  const [newTagName, setNewTagName] = useState('');
  const [newTagAliases, setNewTagAliases] = useState('');
  const [tagBusy, setTagBusy] = useState(false);
  const [resumingIdle, setResumingIdle] = useState(false);

  const { data: chapStatus, refetch: refetchChapStatus } = useQuery({
    queryKey: ['admin-chapters-bf-status'],
    queryFn: fetchChaptersBackfillStatus,
    refetchInterval: (q) => (q.state.data?.running ? 1500 : false),
  });

  const { data: chapEst, refetch: refetchChapEst } = useQuery({
    queryKey: ['admin-chapters-bf-est', chapLimit],
    queryFn: () => fetchChaptersBackfillEstimate(chapLimit),
    refetchInterval: chapStatus?.running ? 5000 : false,
  });

  const { data: transStatus, refetch: refetchTransStatus } = useQuery({
    queryKey: ['admin-translate-bf-status'],
    queryFn: fetchTranslateBackfillStatus,
    refetchInterval: (q) => (q.state.data?.running ? 1500 : false),
  });

  const { data: transPlan, refetch: refetchTransPlan } = useQuery({
    queryKey: ['admin-translate-plan', transLimit],
    queryFn: () => fetchTranslatePlan(transLimit),
    refetchInterval: transStatus?.running ? 5000 : false,
  });

  const { data: vision, refetch: refetchVision, isError: visionError } = useQuery({
    queryKey: ['admin-vision-engine'],
    queryFn: getVisionStatus,
    refetchInterval: (q) => (q.state.data?.download?.downloading ? 1200 : q.state.data?.backfilling ? 2000 : false),
  });

  const chapRunning = Boolean(chapStatus?.running);
  const chapTotal = Number(chapStatus?.total || 0);
  const chapDone = Number(chapStatus?.done || 0);
  const chapPct = chapTotal > 0 ? Math.min(100, Math.round((chapDone / chapTotal) * 100)) : 0;
  const policy = chapStatus?.policy || chapEst?.policy || { warm_mode: 'on_demand' as const, offpeak_only: false };

  const transRunning = Boolean(transStatus?.running);
  const transTotal = Number(transStatus?.total || 0);
  const transDone = Number(transStatus?.done || 0);
  const transPct = transTotal > 0 ? Math.min(100, Math.round((transDone / transTotal) * 100)) : 0;
  const transPending = Number(transPlan?.pending_total ?? transPlan?.total ?? 0);
  const transDoneTotal = Number(transPlan?.done_total ?? 0);
  const transEligible = Number(transPlan?.eligible_total ?? 0);
  const transCovPct = transEligible > 0 ? Math.min(100, Math.round((transDoneTotal / transEligible) * 100)) : 0;
  const transPolicy = transStatus?.policy || transPlan?.policy || { warm_mode: 'new_only' as const, offpeak_only: false };

  const visionRunning = Boolean(vision?.backfilling || vision?.backfill?.running);
  const visionBf = vision?.backfill;
  const visionMovies = Number(vision?.indexed_movies ?? 0);
  const visionWithStills = Number(vision?.catalog_items_with_stills ?? 0);
  const visionCovPct = visionWithStills > 0 ? Math.min(100, Math.round((visionMovies / visionWithStills) * 100)) : 0;

  const chapIdleStats = ((chapStatus as { idle_stats?: IdleBackfillStats } | undefined)?.idle_stats ??
    (chapEst as { idle_stats?: IdleBackfillStats } | undefined)?.idle_stats);
  const transIdleStats = ((transStatus as { idle_stats?: IdleBackfillStats } | undefined)?.idle_stats ??
    (transPlan as { idle_stats?: IdleBackfillStats } | undefined)?.idle_stats);
  const visionIdleStats = (vision as { idle_stats?: IdleBackfillStats } | undefined)?.idle_stats;

  const handleResumeIdle = async () => {
    if (resumingIdle) return;
    setResumingIdle(true);
    try {
      const res = await resumeV1IdleBackfill();
      pushToast(
        res?.triggered
          ? '已解除保护暂停，并立即发起一轮后台巡检'
          : res?.busy
            ? '已解除保护暂停，后台正在巡检中'
            : '已解除保护暂停，将按计划继续推进',
        'accent',
      );
      await Promise.all([
        refetchChapStatus(),
        refetchChapEst(),
        refetchTransStatus(),
        refetchTransPlan(),
        refetchVision(),
      ]);
    } catch {
      pushToast('解除暂停失败，请检查模型配置或稍后重试', 'info');
    } finally {
      setResumingIdle(false);
    }
  };

  const showPlotBackfill = (expCap.backfill && expCap.plot_split) || chapRunning;
  const showTranslateBackfill = (expCap.backfill && expCap.translate) || transRunning;
  const visibleTopCards = (showPlotBackfill ? 1 : 0) + (showTranslateBackfill ? 1 : 0) + 1;
  const topGridCls =
    visibleTopCards >= 3
      ? 'grid grid-cols-1 lg:grid-cols-3 gap-4'
      : visibleTopCards === 2
        ? 'grid grid-cols-1 lg:grid-cols-2 gap-4'
        : 'grid grid-cols-1 gap-4';

  return (
    <div className="space-y-4">
      {(!showPlotBackfill || !showTranslateBackfill) && expCap.can_configure ? (
        <div className="glass-card px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
          <div className="flex flex-wrap items-center gap-2">
            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
            <span>
              已按当前模型状态收起
              {[
                !showPlotBackfill ? '「批量剧情拆解」' : '',
                !showTranslateBackfill ? '「批量中文补译」' : '',
              ]
                .filter(Boolean)
                .join('与')}
              ；配置并启用对应 AI 模型后自动展开。
            </span>
          </div>
          <div className="flex items-center gap-3 text-[11px] tabular-nums text-white/70">
            {!showPlotBackfill && (chapEst?.done_total ?? 0) > 0 ? (
              <span>已有拆解 {chapEst?.done_total} 部</span>
            ) : null}
            {!showTranslateBackfill && transDoneTotal > 0 ? (
              <span>已有中译 {transDoneTotal} 部</span>
            ) : null}
          </div>
        </div>
      ) : null}
      <div className={topGridCls}>
        {/* 1. 批量剧情拆解 */}
        {showPlotBackfill ? (
        <div className="glass-card p-5 flex flex-col justify-between gap-4">
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <Sparkles className="w-4 h-4 text-[var(--ink)]" /> 批量剧情拆解
              </div>
              <span className="text-[11px] px-2 py-0.5 rounded-full bg-white/[0.06] text-[var(--text-dim)] tabular-nums">
                已拆 {chapEst?.done_total ?? 0} · 待拆 {chapEst?.pending_total ?? 0}
              </span>
            </div>

            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              仅针对已入库片源或想看正片自动提炼章节与剧情桥段（不消耗未下载订阅片）；优先处理已有字幕的影片，缺字幕时先尝试自动补字幕。
            </p>
            {((chapEst?.excluded_unowned ?? 0) > 0 || (chapEst?.no_sub_cooldown ?? 0) > 0) ? (
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)] tabular-nums">
                {(chapEst?.excluded_unowned ?? 0) > 0 ? (
                  <span className="px-2 py-0.5 rounded-full bg-white/[0.04] border border-white/[0.06]">
                    已自动排除 {chapEst?.excluded_unowned} 部未下载订阅片
                  </span>
                ) : null}
                {(chapEst?.no_sub_cooldown ?? 0) > 0 ? (
                  <span className="px-2 py-0.5 rounded-full bg-white/[0.04] border border-white/[0.06]">
                    暂缺字幕冷却中 {chapEst?.no_sub_cooldown} 部
                  </span>
                ) : null}
              </div>
            ) : null}

            {/* 批次选择 + 费用预估 */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1">
                {CHAP_BATCH_OPTIONS.map((n) => (
                  <button
                    key={n}
                    type="button"
                    disabled={chapRunning}
                    onClick={() => setChapLimit(n)}
                    className={`px-2.5 py-1 rounded-full text-[11px] border transition-colors cursor-pointer ${
                      chapLimit === n
                        ? 'bg-[var(--accent)]/25 border-[var(--accent)] text-white'
                        : 'bg-white/[0.04] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white'
                    }`}
                  >
                    {n} 部
                  </button>
                ))}
              </div>
              {chapEst && (
                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                  本批 {chapEst.batch_count} 部 · 预估约 ¥{chapEst.est_cny.toFixed(2)}
                </span>
              )}
            </div>

            {/* 触发策略 */}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-white/[0.06] text-[11px]">
              <div className="flex items-center gap-1">
                {([
                  { id: 'on_demand', label: '点开时拆' },
                  { id: 'new_only', label: '新片自动' },
                  { id: 'backfill', label: '后台补齐' },
                ] as const).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={async () => {
                      const res = await saveChaptersPolicy({ warm_mode: opt.id });
                      if (opt.id === 'backfill') {
                        pushToast(
                          res?.triggered
                            ? '已开启「后台补齐」，并立即开始推进待拆队列'
                            : '已开启「后台补齐」，后台巡检将按节奏自动推进',
                          'accent',
                        );
                      } else {
                        pushToast(`拆解触发策略已设为「${opt.label}」`, 'accent');
                      }
                      await Promise.all([refetchChapStatus(), refetchChapEst()]);
                    }}
                    className={`px-2 py-0.5 rounded-full border cursor-pointer ${
                      policy.warm_mode === opt.id
                        ? 'bg-white/15 border-white/40 text-white'
                        : 'bg-transparent border-white/10 text-[var(--text-dim)] hover:text-white'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <label className="inline-flex items-center gap-1.5 text-[var(--text-dim)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={Boolean(policy.offpeak_only)}
                  onChange={async (e) => {
                    await saveChaptersPolicy({ offpeak_only: e.target.checked });
                    pushToast(e.target.checked ? '已开启夜间低价时段运行' : '已改为全天随时可运行', 'accent');
                    await Promise.all([refetchChapStatus(), refetchChapEst()]);
                  }}
                />
                仅夜间低价时段
              </label>
            </div>

            {renderIdleStatusLine(
              policy.warm_mode === 'backfill',
              'chapters',
              chapIdleStats,
              Number(chapIdleStats?.today_chapters ?? 0),
              chapIdleStats?.last_chapters_at,
              '部',
              { running: chapRunning, resuming: resumingIdle, onResume: handleResumeIdle },
            )}

            {/* 实时进度条 + 最近记录 */}
            {(chapRunning || chapDone > 0) && (
              <div className="space-y-1.5 rounded-xl bg-black/25 border border-white/[0.06] p-2.5 text-[11px]">
                <div className="flex items-center justify-between text-white/90 tabular-nums">
                  <span>
                    {chapRunning
                      ? `正在处理 ${chapStatus?.current_number || '…'} · ${chapStatus?.current_stage || ''}`
                      : chapStatus?.current_stage || '最近一批已完成'}
                  </span>
                  <span>
                    {chapDone}/{chapTotal} ({chapPct}%)
                  </span>
                </div>
                <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                  <div className="h-full bg-[var(--accent)] transition-all duration-300" style={{ width: `${chapPct}%` }} />
                </div>
                <div className="flex items-center gap-3 text-[var(--text-dim)] tabular-nums">
                  <span className="text-emerald-300">成功 {chapStatus?.ok_count ?? 0}</span>
                  <span>跳过 {chapStatus?.skipped ?? 0}</span>
                  {(chapStatus?.errors ?? 0) > 0 && <span className="text-rose-300">失败 {chapStatus?.errors}</span>}
                </div>
                {!!chapStatus?.recent_log?.length && (
                  <div className="space-y-0.5 pt-1 border-t border-white/[0.06] text-[10px] text-[var(--text-dim)] max-h-24 overflow-y-auto">
                    {chapStatus.recent_log.slice(-5).map((line, i) => (
                      <div key={i} className="truncate">{line}</div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="flex flex-wrap gap-2">
            {chapRunning ? (
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  await stopChaptersBackfill();
                  pushToast('已请求停止本批拆解', 'info');
                  await refetchChapStatus();
                }}
              >
                <Pause className="w-3.5 h-3.5" /> 停止拆解
              </GlassCapsule>
            ) : (
              <PrimaryCta
                size="sm"
                disabled={(chapEst?.pending_total ?? 1) === 0}
                onClick={async () => {
                  try {
                    const res = await startChaptersBackfill(chapLimit);
                    const total = typeof res?.total === 'number' && Number.isFinite(res.total) ? res.total : null;
                    if (res?.already_running) {
                      pushToast('已有剧情拆解任务在运行，未新增批次', 'info');
                    } else if (res?.ok === false) {
                      pushToast(res.last_error || '启动剧情拆解失败', 'danger');
                    } else if (total !== null && total <= 0) {
                      pushToast('当前无可拆解内容', 'info');
                    } else if (total !== null) {
                      pushToast(`已启动 ${total} 部后台剧情拆解`, 'accent');
                    } else {
                      pushToast('已提交后台剧情拆解请求', 'accent');
                    }
                    await refetchChapStatus();
                  } catch (e) {
                    pushToast(e instanceof Error ? e.message : '启动剧情拆解失败', 'danger');
                  }
                }}
              >
                <Play className="w-3.5 h-3.5" /> 开始拆解 {chapLimit} 部
              </PrimaryCta>
            )}
          </div>
        </div>
        ) : null}

        {/* 2. 批量中文补译 */}
        {showTranslateBackfill ? (
        <div className="glass-card p-5 flex flex-col justify-between gap-4">
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <Languages className="w-4 h-4 text-[var(--ink)]" /> 批量中文补译
              </div>
              <span className="text-[11px] px-2 py-0.5 rounded-full bg-white/[0.06] text-[var(--text-dim)] tabular-nums">
                已译 {transDoneTotal} · 待译 {transPending}
              </span>
            </div>

            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              将未翻译的外文标题与剧情简介补齐为自然中文；已译过的词条会自动复用历史缓存，不会重复计费。
            </p>

            {/* 覆盖率条 + 缓存统计 */}
            {transEligible > 0 && (
              <div className="space-y-1 text-[11px]">
                <div className="flex items-center justify-between text-white/85 tabular-nums">
                  <span>中文覆盖率 {transCovPct}%（待译标题 {transPlan?.pending_title ?? 0} · 简介 {transPlan?.pending_plot ?? 0}）</span>
                  <span className="text-[var(--text-dim)]">缓存 {transPlan?.cache_entries ?? 0} 条</span>
                </div>
                <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                  <div className="h-full bg-sky-400/80 transition-all duration-300" style={{ width: `${transCovPct}%` }} />
                </div>
              </div>
            )}

            {/* 批次选择 + 费用预估 */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1">
                {TRANS_BATCH_OPTIONS.map((n) => (
                  <button
                    key={n}
                    type="button"
                    disabled={transRunning}
                    onClick={() => setTransLimit(n)}
                    className={`px-2.5 py-1 rounded-full text-[11px] border transition-colors cursor-pointer ${
                      transLimit === n
                        ? 'bg-[var(--accent)]/25 border-[var(--accent)] text-white'
                        : 'bg-white/[0.04] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white'
                    }`}
                  >
                    {n} 部
                  </button>
                ))}
              </div>
              {transPlan && (
                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                  本批 {transPlan.batch_count ?? Math.min(transLimit, transPending)} 部 · 预估约 ¥{(transPlan.est_cny ?? 0).toFixed(2)}
                </span>
              )}
            </div>

            {/* 触发策略 + 仅夜间低价时段（与左侧剧情拆解一致） */}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-white/[0.06] text-[11px]">
              <div className="flex items-center gap-1">
                {([
                  { id: 'on_demand', label: '手动补译' },
                  { id: 'new_only', label: '新片自动' },
                  { id: 'backfill', label: '后台补齐' },
                ] as const).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={async () => {
                      const res = (await saveTranslatePolicy({ warm_mode: opt.id })) as { triggered?: boolean } | undefined;
                      if (opt.id === 'backfill') {
                        pushToast(
                          res?.triggered
                            ? '已开启「后台补齐」，并立即开始推进待译队列'
                            : '已开启「后台补齐」，后台空闲将每 15 分钟自动推进',
                          'accent',
                        );
                      } else {
                        pushToast(`中文补译策略已设为「${opt.label}」`, 'accent');
                      }
                      await Promise.all([refetchTransStatus(), refetchTransPlan()]);
                    }}
                    className={`px-2 py-0.5 rounded-full border cursor-pointer ${
                      transPolicy.warm_mode === opt.id
                        ? 'bg-white/15 border-white/40 text-white'
                        : 'bg-transparent border-white/10 text-[var(--text-dim)] hover:text-white'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <label className="inline-flex items-center gap-1.5 text-[var(--text-dim)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={Boolean(transPolicy.offpeak_only)}
                  onChange={async (e) => {
                    await saveTranslatePolicy({ offpeak_only: e.target.checked });
                    pushToast(e.target.checked ? '已开启仅夜间低价时段自动补译' : '已改为全天随时可自动补译', 'accent');
                    await Promise.all([refetchTransStatus(), refetchTransPlan()]);
                  }}
                />
                仅夜间低价时段
              </label>
            </div>

            {renderIdleStatusLine(
              transPolicy.warm_mode === 'backfill',
              'translate',
              transIdleStats,
              Number(transIdleStats?.today_translate ?? 0),
              transIdleStats?.last_translate_at,
              '部',
              { running: transRunning, resuming: resumingIdle, onResume: handleResumeIdle },
            )}

            {(transRunning || transDone > 0) && (
              <div className="space-y-1.5 rounded-xl bg-black/25 border border-white/[0.06] p-2.5 text-[11px]">
                <div className="flex items-center justify-between text-white/90 tabular-nums">
                  <span>
                    {transRunning
                      ? `正在补译 ${transStatus?.current_number || '…'}`
                      : transStatus?.stopped_reason || '本批补译完成'}
                  </span>
                  <span>
                    {transDone}/{transTotal} ({transPct}%)
                  </span>
                </div>
                <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                  <div className="h-full bg-[var(--accent)] transition-all duration-300" style={{ width: `${transPct}%` }} />
                </div>
                <div className="flex items-center gap-3 text-[var(--text-dim)] tabular-nums">
                  <span className="text-emerald-300">新译 {transStatus?.translated ?? 0}</span>
                  <span className="text-sky-300">缓存命中 {transStatus?.cache_hits ?? 0}</span>
                  {(transStatus?.failed ?? 0) > 0 && <span className="text-amber-300">保留原文 {transStatus?.failed}</span>}
                </div>
                {!!transStatus?.recent_log?.length && (
                  <div className="space-y-0.5 pt-1 border-t border-white/[0.06] text-[10px] text-[var(--text-dim)] max-h-24 overflow-y-auto">
                    {transStatus.recent_log.slice(-5).map((line, i) => (
                      <div key={i} className="truncate">{line}</div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="flex flex-wrap gap-2">
            {transRunning ? (
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  await stopTranslateBackfillBg();
                  pushToast('已请求停止批量补译', 'info');
                  await refetchTransStatus();
                }}
              >
                <Pause className="w-3.5 h-3.5" /> 停止补译
              </GlassCapsule>
            ) : (
              <PrimaryCta
                size="sm"
                disabled={transPending === 0}
                onClick={async () => {
                  try {
                    const res = await startTranslateBackfillBg(transLimit, true);
                    const total = typeof res?.total === 'number' && Number.isFinite(res.total) ? res.total : null;
                    if (res?.already_running) {
                      pushToast('已有中文补译任务在运行，未新增批次', 'info');
                    } else if (res?.ok === false) {
                      pushToast(res.stopped_reason || '启动中文补译失败', 'danger');
                    } else if (total !== null && total <= 0) {
                      pushToast('当前无可补译内容', 'info');
                    } else if (total !== null) {
                      pushToast(`已启动 ${total} 部后台中文补译`, 'accent');
                    } else {
                      pushToast('已提交后台中文补译请求', 'accent');
                    }
                    await Promise.all([refetchTransStatus(), refetchTransPlan()]);
                  } catch (e) {
                    pushToast(e instanceof Error ? e.message : '启动中文补译失败', 'danger');
                  }
                }}
              >
                <Play className="w-3.5 h-3.5" /> 开始补译 {transLimit} 部
              </PrimaryCta>
            )}
          </div>
        </div>
        ) : null}

        {/* 3. 剧照视觉理解 */}
        <div className="glass-card p-5 flex flex-col justify-between gap-4">
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <CheckCircle2 className="w-4 h-4 text-[var(--ink)]" /> 剧照视觉理解
              </div>
              <span className="text-[11px] px-2 py-0.5 rounded-full bg-white/[0.06] text-[var(--text-dim)] tabular-nums">
                {vision ? `${visionCovPct}% 覆盖` : visionError ? '暂不可用' : '核对剧照中…'}
              </span>
            </div>

            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              按造型、光影和构图找相似画面。只分析本地、已缓存或在线剧照，不读取网盘正片。
            </p>

            {visionError ? (
              <button type="button" className="text-xs text-[var(--ink)]" onClick={() => refetchVision()}>未读到剧照分析状态，点此重试</button>
            ) : <VisionEngine status={vision} refresh={refetchVision} />}
            {/* 覆盖率条 */}
            {vision && <div className="space-y-1 text-[11px]">
              <div className="flex items-center justify-between text-white/85 tabular-nums">
                <span>当前可用 {vision.indexed_stills ?? 0} 张</span>
                <span className="text-[var(--text-dim)]">
                  {visionMovies} / {visionWithStills} 部
                </span>
              </div>
              <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                <div className="h-full bg-emerald-400/80 transition-all duration-300" style={{ width: `${visionCovPct}%` }} />
              </div>
            </div>}

            {Boolean(vision?.sem_stills) && (
              <p className="text-[11px] text-[var(--text-dim)]">
                {vision?.linked_sem_stills !== undefined
                  ? `其中 ${vision.linked_sem_stills} 张可按画面语义匹配。已保存的旧记录不会因换图被删除。`
                  : `已保存 ${vision?.sem_stills} 条语义索引`}
              </p>
            )}
            {/* 批次 + 闲时开关 */}
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex items-center gap-1">
                {VISION_BATCH_OPTIONS.map((n) => (
                  <button
                    key={n}
                    type="button"
                    disabled={visionRunning}
                    onClick={() => setVisionLimit(n)}
                    className={`px-2 py-0.5 rounded-full border cursor-pointer ${
                      visionLimit === n
                        ? 'bg-[var(--accent)]/25 border-[var(--accent)] text-white'
                        : 'bg-white/[0.04] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white'
                    }`}
                  >
                    {n} 部
                  </button>
                ))}
              </div>
              <label className="inline-flex items-center gap-1.5 text-[var(--text-dim)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={vision?.idle_warmup !== false}
                  onChange={async (e) => {
                    const enabled = e.target.checked;
                    try {
                      await updateVisionEngineSettings({ idle_warmup: enabled });
                      pushToast(enabled ? '已开启空闲自动补齐' : '已关闭空闲自动补齐', 'accent');
                    } catch {
                      pushToast('设置没有保存，请稍后重试', 'info');
                    }
                    await refetchVision();
                  }}
                />
                空闲自动补齐
              </label>
            </div>

            {renderIdleStatusLine(
              vision?.idle_warmup !== false,
              'vision',
              visionIdleStats,
              Number(visionIdleStats?.today_vision ?? 0),
              visionIdleStats?.last_vision_at,
              '部',
              { running: visionRunning },
            )}

            {visionRunning && visionBf && (
              <div className="rounded-xl bg-black/25 border border-white/[0.06] p-2.5 text-[11px] space-y-1 text-white/90 tabular-nums">
                <div className="flex items-center justify-between">
                  <span>正在分析 {visionBf.current_number || '…'}</span>
                  <span>
                    {visionBf.done ?? 0}/{visionBf.total ?? 0} 部 · 新增 {visionBf.indexed ?? 0} 张
                  </span>
                </div>
              </div>
            )}
          </div>

          <div className="flex flex-wrap gap-2">
            {(vision?.files_ready || (vision && !vision.hardware)) && <GlassCapsule
              size="sm"
              active={Boolean(vision?.enabled)}
              disabled={!vision || visionRunning || !!vision.download?.downloading}
              onClick={async () => {
                try {
                  await toggleVisionEngine(!vision?.enabled);
                  await refetchVision();
                } catch {
                  pushToast('无法切换本地语义找图，请稍后重试', 'info');
                }
              }}
            >
              {vision?.enabled ? '停用本地语义' : '启用本地语义'}
            </GlassCapsule>}
            <PrimaryCta
              size="sm"
              disabled={!vision}
              onClick={async () => {
                try {
                  const next = await performVisionAction(visionRunning ? 'backfill/stop' : 'backfill', visionLimit);
                  pushToast(visionRunning ? '正在暂停剧照分析' : next.nothing_to_do ? '已有剧照都已分析'
                    : next.already_running ? '正在补齐剧照' : `本批分析 ${next.backfill?.total || 0} 部`, 'accent');
                  await refetchVision();
                } catch {
                  pushToast('无法更新补齐任务，请刷新状态后重试', 'info');
                }
              }}
            >
              {visionRunning ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
              {visionRunning ? '暂停补齐' : `补齐 ${visionLimit} 部`}
            </PrimaryCta>
          </div>
        </div>
      </div>

      {/* 剧情标签演进与免 AI 全库刷新 */}
      <div className="glass-card p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-sm font-bold text-white">
            <Tag className="w-4 h-4 text-[var(--ink)]" /> 剧情标签自动演进与免 AI 全库刷新
            <span className="text-[11px] font-normal px-2 py-0.5 rounded-full bg-white/[0.06] text-[var(--text-dim)] tabular-nums">
              已生效 {chapEst?.active_plot_tags ?? 0} 个 · 候选中 {chapEst?.candidate_plot_tags ?? 0} 个
            </span>
          </div>
          <p className="text-xs text-[var(--text-dim)] leading-relaxed">
            随着新影片拆解，高频新剧情会自动升格为正式标签，并瞬间免 AI 回填到全部已拆解影片中，不消耗任何模型额度。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input
            value={newTagName}
            onChange={(e) => setNewTagName(e.target.value)}
            placeholder="新增剧情标签（如：时间停止）"
            className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-xs text-white w-44 focus:outline-none focus:border-[var(--accent)]"
          />
          <input
            value={newTagAliases}
            onChange={(e) => setNewTagAliases(e.target.value)}
            placeholder="同义词，逗号分隔（可选）"
            className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-xs text-white w-44 focus:outline-none focus:border-[var(--accent)]"
          />
          <GlassCapsule
            size="sm"
            disabled={tagBusy || !newTagName.trim()}
            onClick={async () => {
              setTagBusy(true);
              try {
                const aliasesArr = newTagAliases
                  .split(/[,，、/\s]+/)
                  .map((s) => s.trim())
                  .filter(Boolean);
                const res = await addCustomPlotTag(newTagName.trim(), aliasesArr);
                pushToast(
                  res.summary || `已添加剧情标签「${res.tag || newTagName.trim()}」，免 AI 新增 ${res.new_bindings ?? 0} 条关联`,
                  'accent',
                );
                setNewTagName('');
                setNewTagAliases('');
                await refetchChapEst();
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '新增剧情标签失败', 'danger');
              } finally {
                setTagBusy(false);
              }
            }}
          >
            <Plus className="w-3.5 h-3.5" /> 添加并回填
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            disabled={tagBusy}
            onClick={async () => {
              setTagBusy(true);
              try {
                const res = await backfillPlotTagsZeroAi();
                pushToast(
                  res.summary || `已完成全库免 AI 刷新：扫描 ${res.films_scanned} 部已拆影片，新增 ${res.new_bindings} 条标签关联（耗时 ${res.elapsed_ms}ms）`,
                  'accent',
                );
                await refetchChapEst();
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '全库标签刷新失败', 'danger');
              } finally {
                setTagBusy(false);
              }
            }}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${tagBusy ? 'animate-spin' : ''}`} /> 免 AI 刷新全库标签
          </GlassCapsule>
        </div>
      </div>
    </div>
  );
};
