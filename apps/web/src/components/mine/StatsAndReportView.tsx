import React, { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BarChart3, Calendar, Clock, EyeOff, Flame, Share2, Sparkles, Tag, Trash2, TrendingUp, Trophy } from 'lucide-react';
import { clearSatisfactionV1, fetchStatsReport, hideFacetTagV1 } from '@/api/averaV1';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, SectionHeader } from '@/components/ui/GlassKit';
import { useSatisfactionLabelMode } from '@/components/ui/SatisfactionButton';
import { ShareableReportCardModal, type ShareReportPayload } from '@/components/mine/ShareableReportCardModal';

type StatsKind = 'annual' | 'satisfaction' | 'trend' | 'when' | 'heat' | 'top' | 'funnel' | 'dropoff' | 'idle' | 'tag-hygiene' | 'conflict';

const REPORT_TABS: Array<{ key: StatsKind; label: string; subtleLabel?: string }> = [
  { key: 'annual', label: '年度观影报告' },
  { key: 'satisfaction', label: '社保战绩', subtleLabel: '心动战绩' },
  { key: 'trend', label: '周度趋势' },
  { key: 'when', label: '活跃时段' },
  { key: 'heat', label: '片内热度' },
  { key: 'top', label: '偏好榜单' },
  { key: 'funnel', label: '收藏转化' },
  { key: 'dropoff', label: '完播留存' },
  { key: 'idle', label: '长期吃灰' },
  { key: 'tag-hygiene', label: '标签卫生' },
  { key: 'conflict', label: '评分反差' },
];

function derivePersona(params: {
  satCount: number;
  satUnique: number;
  peakHour: number;
  maxStreak: number;
  totalHours: number;
  subtle: boolean;
}): { title: string; subtitle: string } {
  const { satCount, satUnique, peakHour, maxStreak, totalHours, subtle } = params;
  const repeatRatio = satUnique > 0 ? satCount / satUnique : 0;
  const lateNight = peakHour >= 23 || (peakHour >= 0 && peakHour <= 4);
  if (satCount >= 20 && repeatRatio >= 2) {
    return {
      title: subtle ? '专一重温 · 心动典藏家' : '专一战神 · 反复重温党',
      subtitle: `同一批神作能反复用出火花（均片 ${repeatRatio.toFixed(1)} 次），身体比评分更诚实`,
    };
  }
  if (satCount >= 10 && lateNight) {
    return {
      title: subtle ? '午夜逐光 · 深夜鉴赏家' : '凌晨战神 · 深夜实战派',
      subtitle: `火力最旺集中在 ${String(peakHour).padStart(2, '0')}:00 档，越夜越懂自己要什么`,
    };
  }
  if (satCount >= 1) {
    return {
      title: subtle ? '节奏恰好 · 灵感收藏家' : '精准出击 · 效率鉴赏派',
      subtitle: `已留下 ${satCount} 次实战认证，不靠完播率装正经，只认真正戳中的瞬间`,
    };
  }
  if (maxStreak >= 7) {
    return {
      title: '日更打卡 · 长情影迷',
      subtitle: `最长连续 ${maxStreak} 天点亮观影日历，保持着令人羡慕的稳定节奏`,
    };
  }
  if (totalHours >= 20) {
    return {
      title: '沉浸漫游 · 深夜影院常客',
      subtitle: `已累计沉浸 ${totalHours.toFixed(1)} 小时，去给最戳你的那部点亮第一次打卡吧`,
    };
  }
  return {
    title: '新晋藏家 · 旅程刚启程',
    subtitle: '多看几部或随手点亮一次打卡，这里会自动长出你的专属观影人格',
  };
}

const RANGE_PRESETS: Array<{ key: number; label: string }> = [
  { key: 0, label: '全部' },
  { key: 7, label: '近 7 天' },
  { key: 30, label: '近 30 天' },
  { key: 90, label: '近 90 天' },
];

const WEEKDAY_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

function fmtHours(sec: number): string {
  if (!sec || sec <= 0) return '0 分钟';
  const h = sec / 3600;
  if (h >= 1) return `${h.toFixed(1)} 小时`;
  return `${Math.max(1, Math.round(sec / 60))} 分钟`;
}

export const StatsAndReportView: React.FC<{
  calendar: Array<{ date?: string; d?: string; count?: number; f?: number; seconds?: number; s?: number }>;
}> = ({ calendar }) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, authUser } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const visibleReportTabs = useMemo(
    () => (isAdmin ? REPORT_TABS : REPORT_TABS.filter((r) => r.key !== 'tag-hygiene')),
    [isAdmin],
  );
  const currentYear = new Date().getFullYear();
  const [kind, setKind] = useState<StatsKind>('annual');
  const [annualYear, setAnnualYear] = useState(currentYear);
  const [rangeDays, setRangeDays] = useState<number>(0);
  const [topKind, setTopKind] = useState<'actor' | 'tag' | 'studio'>('actor');
  const [dropKind, setDropKind] = useState<'actor' | 'tag'>('actor');
  const [idleDays, setIdleDays] = useState<number>(30);
  const [labelMode, setLabelMode] = useSatisfactionLabelMode();
  const [shareOpen, setShareOpen] = useState(false);
  const [confirmClearSat, setConfirmClearSat] = useState(false);
  const satWord = labelMode === 'subtle' ? '心动高光' : '社保';

  // Full 371-day (53x7) padded calendar grid normalizing both {d,s,f} and {date,count,seconds}
  const calGrid = useMemo(() => {
    const byDate = new Map<string, { films: number; secs: number }>();
    for (const raw of calendar || []) {
      const dtStr = String(raw.date || raw.d || '').slice(0, 10);
      if (!dtStr) continue;
      const films = Number(raw.count ?? raw.f ?? 0);
      const secs = Number(raw.seconds ?? raw.s ?? 0);
      byDate.set(dtStr, { films, secs });
    }
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const cells: Array<{ date: string; films: number; secs: number }> = [];
    let activeDays = 0;
    let maxStreak = 0;
    let curStreak = 0;
    let bestDay: { date: string; films: number; secs: number } | null = null;
    for (let i = 370; i >= 0; i--) {
      const dObj = new Date(today.getTime() - i * 86400000);
      const key = `${dObj.getFullYear()}-${String(dObj.getMonth() + 1).padStart(2, '0')}-${String(dObj.getDate()).padStart(2, '0')}`;
      const hit = byDate.get(key) || { films: 0, secs: 0 };
      if (hit.films > 0 || hit.secs > 0) {
        activeDays += 1;
        curStreak += 1;
        if (curStreak > maxStreak) maxStreak = curStreak;
        if (!bestDay || hit.secs > bestDay.secs || (hit.secs === bestDay.secs && hit.films > bestDay.films)) {
          bestDay = { date: key, ...hit };
        }
      } else {
        curStreak = 0;
      }
      cells.push({ date: key, ...hit });
    }
    return { cells, activeDays, maxStreak, bestDay };
  }, [calendar]);

  const dateRangeQs = useMemo(() => {
    if (!rangeDays) return '';
    const to = new Date();
    const from = new Date(to.getTime() - rangeDays * 86400000);
    const fmt = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
    return `from=${fmt(from)}&to=${fmt(to)}`;
  }, [rangeDays]);

  const queryStr = useMemo(() => {
    const parts: string[] = [];
    if (kind === 'annual') parts.push(`year=${annualYear}`);
    else if (kind === 'satisfaction') {
      if (dateRangeQs) parts.push(dateRangeQs);
    } else if (kind === 'top') parts.push(`kind=${topKind}&limit=12`);
    else if (kind === 'dropoff') parts.push(`kind=${dropKind}&limit=12`);
    else if (kind === 'idle') parts.push(`days=${idleDays}`);
    if (dateRangeQs && ['trend', 'when', 'heat', 'top', 'dropoff', 'conflict'].includes(kind)) {
      parts.push(dateRangeQs);
    }
    return parts.join('&');
  }, [kind, annualYear, topKind, dropKind, idleDays, dateRangeQs]);

  const { data: resp, isLoading } = useQuery({
    queryKey: ['v1-stats-visual', kind, queryStr],
    queryFn: () => fetchStatsReport(kind, queryStr),
    enabled: !transport.isDemoMode(),
  });

  const { data: satHeroResp } = useQuery({
    queryKey: ['v1-stats-satisfaction', 'hero'],
    queryFn: () => fetchStatsReport('satisfaction', 'limit=12'),
    enabled: !transport.isDemoMode(),
  });

  const { data: annualHeroResp } = useQuery({
    queryKey: ['v1-stats-annual-hero', currentYear],
    queryFn: () => fetchStatsReport('annual', `year=${currentYear}`),
    enabled: !transport.isDemoMode(),
  });

  const { data: dropCurveResp } = useQuery({
    queryKey: ['v1-stats-dropcurve', dateRangeQs],
    queryFn: () => fetchStatsReport('dropcurve', dateRangeQs),
    enabled: kind === 'dropoff' && !transport.isDemoMode(),
  });

  const ok = resp ? Boolean((resp as Record<string, unknown>).ok ?? true) : false;
  const reason = String((resp as Record<string, unknown> | undefined)?.reason || '');
  const d = ((resp as Record<string, unknown> | undefined)?.data ?? resp ?? {}) as Record<string, unknown>;

  const satHero = ((satHeroResp as Record<string, unknown> | undefined)?.data ?? {}) as Record<string, unknown>;
  const annualHero = ((annualHeroResp as Record<string, unknown> | undefined)?.data ?? {}) as Record<string, unknown>;

  const heroData = useMemo<ShareReportPayload>(() => {
    const satCount = Number(satHero.total_count || 0);
    const satUniqueFilms = Number(satHero.unique_films || 0);
    const satHours = Array.isArray(satHero.hours) ? (satHero.hours as number[]) : [];
    const annualHours = Array.isArray(annualHero.hour_secs) ? (annualHero.hour_secs as number[]) : [];
    const hourCurve = satHours.some((x) => x > 0) ? satHours : annualHours.length === 24 ? annualHours : Array(24).fill(0);
    const peakHour =
      typeof satHero.peak_hour === 'number' && satHero.peak_hour >= 0
        ? satHero.peak_hour
        : hourCurve.some((x) => x > 0)
          ? hourCurve.indexOf(Math.max(...hourCurve))
          : -1;
    const totalHours = Number(annualHero.hours || 0);
    const totalFilms = Number(annualHero.films || 0);
    const activeDays = Math.max(calGrid.activeDays, Number(annualHero.days || 0), Number(satHero.active_days || 0));
    const maxStreak = Math.max(calGrid.maxStreak, Number(annualHero.max_streak || 0), Number(satHero.longest_streak || 0));
    const avgMinute = Number(satHero.avg_minute || 0);
    const satTagNames = Array.isArray(satHero.top_tags)
      ? (satHero.top_tags as Array<{ name: string }>).map((x) => x.name)
      : [];
    const annualTagNames = Array.isArray(annualHero.top_tags)
      ? (annualHero.top_tags as Array<{ name: string }>).map((x) => x.name)
      : [];
    const topTags = Array.from(new Set([...satTagNames, ...annualTagNames])).slice(0, 6);
    const persona = derivePersona({
      satCount,
      satUnique: satUniqueFilms,
      peakHour,
      maxStreak,
      totalHours,
      subtle: labelMode === 'subtle',
    });
    return {
      year: currentYear,
      personaTitle: persona.title,
      personaSubtitle: persona.subtitle,
      totalHours,
      totalFilms,
      activeDays,
      maxStreak,
      satCount,
      satUniqueFilms,
      avgMinute,
      peakHour,
      hourCurve,
      topTags,
    };
  }, [satHero, annualHero, calGrid, currentYear, labelMode]);

  return (
    <div className="space-y-6">
      {/* 0. 黑曜石 Bento 观影人格总览 + 一键脱敏战报 */}
      {!transport.isDemoMode() ? (
        <div
          className="glass-card p-6 relative overflow-hidden border border-[rgba(var(--accent-rgb),0.28)] space-y-5"
          style={{
            background:
              'radial-gradient(circle at 12% 15%, rgba(var(--accent-rgb), 0.16), transparent 48%), radial-gradient(circle at 90% 85%, rgba(139, 92, 246, 0.12), transparent 48%), var(--surface)',
          }}
        >
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-1.5 min-w-0">
              <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-white/[0.08] border border-white/10 text-[10px] font-semibold text-[var(--ink)]">
                {labelMode === 'subtle' ? <Sparkles className="w-3 h-3 text-[var(--gold)]" /> : <Flame className="w-3 h-3 text-rose-400" />}
                {currentYear} 私人观影人格总览
              </div>
              <h2 className="text-xl sm:text-2xl font-extrabold text-white tracking-tight">
                {heroData.personaTitle}
              </h2>
              <p className="text-xs text-[var(--text-dim)] max-w-xl">{heroData.personaSubtitle}</p>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 shrink-0">
              <GlassCapsule
                size="sm"
                active={labelMode === 'direct'}
                onClick={() => setLabelMode(labelMode === 'direct' ? 'subtle' : 'direct')}
                title="一键切换「社保」与「心动高光」称呼（全站同步）"
              >
                {labelMode === 'subtle' ? <Sparkles className="w-3 h-3 text-[var(--gold)]" /> : <Flame className="w-3 h-3 text-rose-400" />}
                {labelMode === 'subtle' ? '隐晦模式：心动高光' : '直球模式：社保'}
              </GlassCapsule>
              <GlassCapsule size="sm" edgeLight onClick={() => setShareOpen(true)}>
                <Share2 className="w-3.5 h-3.5 text-[var(--ink)]" /> 生成脱敏战报
              </GlassCapsule>
            </div>
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10">
              <div className="text-[11px] text-[var(--text-dim)]">{currentYear} 年度沉浸</div>
              <div className="text-2xl font-extrabold text-white mt-1 tabular-nums">{heroData.totalHours.toFixed(1)} h</div>
              <div className="text-[11px] text-[var(--text-faint)] mt-0.5">看过 {heroData.totalFilms} 部作品</div>
            </div>
            <button
              type="button"
              onClick={() => setKind('satisfaction')}
              className="text-left p-4 rounded-2xl bg-[rgba(var(--accent-rgb),0.14)] border border-[rgba(var(--accent-rgb),0.38)] hover:bg-[rgba(var(--accent-rgb),0.2)] transition-colors cursor-pointer"
            >
              <div className="text-[11px] text-[var(--ink)] flex items-center gap-1">
                {labelMode === 'subtle' ? <Sparkles className="w-3 h-3" /> : <Flame className="w-3 h-3 text-rose-400" />}
                累计{satWord}打卡
              </div>
              <div className="text-2xl font-extrabold text-white mt-1 tabular-nums">{heroData.satCount} 次</div>
              <div className="text-[11px] text-white/70 mt-0.5">
                {heroData.satCount > 0 ? `覆盖 ${heroData.satUniqueFilms} 部 · 点此看战神榜` : '在详情页或播放页一键打卡'}
              </div>
            </button>
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10">
              <div className="text-[11px] text-[var(--text-dim)]">近一年活跃纪录</div>
              <div className="text-2xl font-extrabold text-white mt-1 tabular-nums">{heroData.activeDays} 天</div>
              <div className="text-[11px] text-[var(--text-faint)] mt-0.5">最长连续 {heroData.maxStreak} 天</div>
            </div>
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10">
              <div className="text-[11px] text-[var(--text-dim)]">
                {labelMode === 'subtle' ? '黄金高光时刻' : '黄金交卷时刻'}
              </div>
              <div className="text-2xl font-extrabold text-[var(--gold)] mt-1 tabular-nums">
                {heroData.avgMinute > 0 ? `第 ${Math.round(heroData.avgMinute)} 分` : '待片内打卡'}
              </div>
              <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
                {heroData.avgMinute <= 0
                  ? heroData.peakHour >= 0
                    ? `常在 ${String(heroData.peakHour).padStart(2, '0')}:00 时段打卡 · 播放时打卡记分钟`
                    : '播放视频时点打卡可记录片内分钟'
                  : heroData.peakHour >= 0
                    ? `常在 ${String(heroData.peakHour).padStart(2, '0')}:00 时段打卡`
                    : '按播放器内打卡时刻统计'}
              </div>
            </div>
          </div>
        </div>
      ) : null}

      <ShareableReportCardModal
        open={shareOpen}
        onClose={() => setShareOpen(false)}
        data={heroData}
        defaultMode={labelMode}
      />

      {/* 1. 年度观影热力日历（完整 53 周网格 + 活跃天数与连续纪录） */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="观影热力日历"
          subtitle={
            calGrid.activeDays > 0
              ? `近一年活跃 ${calGrid.activeDays} 天 · 最长连续 ${calGrid.maxStreak} 天${calGrid.bestDay ? ` · 单日峰值 ${calGrid.bestDay.date}（${fmtHours(calGrid.bestDay.secs)}）` : ''}`
              : '近一年每日观影热力图，颜色随当前主题联动'
          }
          action={
            <div className="flex items-center gap-1.5 text-[10px] text-[var(--text-dim)]">
              <span>少</span>
              {[0.06, 0.25, 0.5, 0.75, 1].map((a) => (
                <span
                  key={a}
                  className="w-2.5 h-2.5 rounded-[2px]"
                  style={{ backgroundColor: a <= 0.06 ? 'rgba(255,255,255,0.06)' : `rgba(var(--accent-rgb), ${a})` }}
                />
              ))}
              <span>多</span>
            </div>
          }
        />
        <div className="overflow-x-auto pb-2">
          <div className="grid grid-rows-7 grid-flow-col gap-1 w-max">
            {calGrid.cells.map((day) => {
              const score = day.secs > 0 ? day.secs / 1800 : day.films;
              const alpha =
                score <= 0 ? 0.06 : score <= 1 ? 0.28 : score <= 2.5 ? 0.52 : score <= 4.5 ? 0.76 : 1;
              return (
                <div
                  key={day.date}
                  title={`${day.date} · ${day.films} 部${day.secs > 0 ? ` · ${fmtHours(day.secs)}` : ''}`}
                  className="w-3 h-3 rounded-[3px]"
                  style={{
                    backgroundColor:
                      score <= 0 ? 'rgba(255,255,255,0.06)' : `rgba(var(--accent-rgb), ${alpha})`,
                  }}
                />
              );
            })}
          </div>
        </div>
      </div>

      {/* 2. 深度统计与可视化年度报告 */}
      <div className="glass-card p-6 space-y-5">
        <SectionHeader
          title="观影统计"
          subtitle="多维度观影行为洞察，支持按时间范围动态筛选"
          action={
            <div className="flex flex-wrap items-center gap-1.5">
              {['satisfaction', 'trend', 'when', 'heat', 'top', 'dropoff', 'conflict'].includes(kind) ? (
                <div className="flex items-center gap-1">
                  {RANGE_PRESETS.map((rp) => (
                    <GlassCapsule key={rp.key} size="sm" active={rangeDays === rp.key} onClick={() => setRangeDays(rp.key)}>
                      {rp.label}
                    </GlassCapsule>
                  ))}
                </div>
              ) : null}
              {kind === 'annual' ? (
                <div className="flex items-center gap-1">
                  {[currentYear - 1, currentYear].map((yr) => (
                    <GlassCapsule key={yr} size="sm" active={annualYear === yr} onClick={() => setAnnualYear(yr)}>
                      {yr} 年
                    </GlassCapsule>
                  ))}
                </div>
              ) : kind === 'top' ? (
                <div className="flex items-center gap-1">
                  {(['actor', 'tag', 'studio'] as const).map((tk) => (
                    <GlassCapsule key={tk} size="sm" active={topKind === tk} onClick={() => setTopKind(tk)}>
                      {tk === 'actor' ? '演员' : tk === 'tag' ? '标签' : '片商'}
                    </GlassCapsule>
                  ))}
                </div>
              ) : kind === 'dropoff' ? (
                <div className="flex items-center gap-1">
                  {(['actor', 'tag'] as const).map((dk) => (
                    <GlassCapsule key={dk} size="sm" active={dropKind === dk} onClick={() => setDropKind(dk)}>
                      {dk === 'actor' ? '按演员' : '按标签'}
                    </GlassCapsule>
                  ))}
                </div>
              ) : kind === 'idle' ? (
                <div className="flex items-center gap-1">
                  {[30, 90, 180].map((dd) => (
                    <GlassCapsule key={dd} size="sm" active={idleDays === dd} onClick={() => setIdleDays(dd)}>
                      超过 {dd} 天
                    </GlassCapsule>
                  ))}
                </div>
              ) : null}
            </div>
          }
        />

        <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-1 [&>button]:shrink-0">
          {visibleReportTabs.map((r) => (
            <GlassCapsule key={r.key} size="sm" active={kind === r.key} onClick={() => setKind(r.key)}>
              {labelMode === 'subtle' && r.subtleLabel ? r.subtleLabel : r.label}
            </GlassCapsule>
          ))}
        </div>

        {transport.isDemoMode() ? (
          <EmptyGlassState icon={<BarChart3 className="w-6 h-6" />} title="演示模式未连接真实统计库" desc="连接 AVera 服务器后自动展示你的真实观影统计图表。" />
        ) : isLoading ? (
          <div className="py-10 text-center text-xs text-[var(--text-dim)]">正在实时计算统计图表…</div>
        ) : !ok ? (
          <EmptyGlassState
            icon={<BarChart3 className="w-6 h-6" />}
            title={reason || '当前区间暂无足够观影数据'}
            desc="正常观看影片并积累评分与收藏后，此处将自动呈现完整趋势与偏好分析。"
          />
        ) : kind === 'satisfaction' ? (
          /* === 社保 / 心动实战战绩 === */
          (() => {
            const topFilms = Array.isArray(d.top_films)
              ? (d.top_films as Array<{ id: number; canonical_key: string; number: string; title: string; count: number; avg_pos_sec: number; user_rating: number }>)
              : [];
            const topActors = Array.isArray(d.top_actors)
              ? (d.top_actors as Array<{ name: string; count: number; films: number }>)
              : [];
            const topTags = Array.isArray(d.top_tags)
              ? (d.top_tags as Array<{ name: string; count: number; films: number }>)
              : [];
            const hours = Array.isArray(d.hours) ? (d.hours as number[]) : Array(24).fill(0);
            const maxHr = Math.max(1, ...hours);
            const posBuckets = Array.isArray(d.position_buckets) ? (d.position_buckets as number[]) : Array(10).fill(0);
            const maxPos = Math.max(1, ...posBuckets);
            const paradox = (d.paradox || {}) as {
              honest_body?: Array<{ id: number; number: string; title: string; count: number; user_rating: number }>;
              paper_five_star?: Array<{ id: number; number: string; title: string; user_rating: number }>;
            };
            const honestBody = Array.isArray(paradox.honest_body) ? paradox.honest_body : [];
            const paperFive = Array.isArray(paradox.paper_five_star) ? paradox.paper_five_star : [];
            const bestDay = d.best_day as { date?: string; count?: number } | null;

            return (
              <div className="space-y-5">
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                  <div className="p-4 rounded-2xl bg-[rgba(var(--accent-rgb),0.14)] border border-[rgba(var(--accent-rgb),0.36)]">
                    <div className="text-[11px] text-[var(--ink)]">区间{satWord}总计</div>
                    <div className="text-2xl font-extrabold text-white mt-1 tabular-nums">{Number(d.total_count || 0)} 次</div>
                    <div className="text-[11px] text-[var(--text-dim)] mt-0.5">分布于 {Number(d.unique_films || 0)} 部作品</div>
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[11px] text-[var(--text-dim)]">实战活跃天数</div>
                    <div className="text-2xl font-extrabold text-white mt-1 tabular-nums">{Number(d.active_days || 0)} 天</div>
                    <div className="text-[11px] text-[var(--text-faint)] mt-0.5">最长连续 {Number(d.longest_streak || 0)} 天</div>
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[11px] text-[var(--text-dim)]">{labelMode === 'subtle' ? '平均高光时刻' : '平均交卷时刻'}</div>
                    <div className="text-2xl font-extrabold text-[var(--gold)] mt-1 tabular-nums">
                      {Number(d.avg_minute || 0) > 0 ? `第 ${Math.round(Number(d.avg_minute))} 分` : '待片内打卡'}
                    </div>
                    <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
                      {Number(d.avg_minute || 0) <= 0
                        ? typeof d.peak_hour === 'number' && d.peak_hour >= 0
                          ? `常在 ${String(d.peak_hour).padStart(2, '0')}:00 时段打卡 · 播放时打卡记分钟`
                          : '播放视频时点打卡可记录片内分钟'
                        : typeof d.peak_hour === 'number' && d.peak_hour >= 0
                          ? `常在 ${String(d.peak_hour).padStart(2, '0')}:00 时段打卡`
                          : '按播放器内打卡时刻统计'}
                    </div>
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[11px] text-[var(--text-dim)]">火力最强单日</div>
                    <div className="text-lg font-extrabold text-white mt-1 tabular-nums">{bestDay?.date || '—'}</div>
                    <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
                      {bestDay ? `当日 ${bestDay.count || 0} 次` : '暂无峰值日'}
                    </div>
                  </div>
                </div>

                {/* 战神榜：作品 / 演员 / 题材 */}
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <Trophy className="w-3.5 h-3.5 text-[var(--gold)]" /> {labelMode === 'subtle' ? '年度心动 Top 作品' : '年度真·战神作品榜'}
                    </div>
                    {topFilms.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂无记录</div>
                    ) : (
                      topFilms.slice(0, 8).map((f, idx) => (
                        <button
                          key={f.canonical_key}
                          type="button"
                          onClick={() => f.id && navigate(`/item/${f.id}`)}
                          className="w-full flex items-center justify-between gap-2 text-xs hover:text-[var(--ink)] cursor-pointer text-left"
                        >
                          <span className="truncate">
                            <span className="text-[var(--text-faint)] mr-1.5 tabular-nums">{idx + 1}.</span>
                            <span className="font-mono text-[var(--ink)] mr-1">{f.number}</span>
                            {f.title}
                          </span>
                          <span className="text-rose-300 font-bold shrink-0 tabular-nums">×{f.count}</span>
                        </button>
                      ))
                    )}
                  </div>

                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <Flame className="w-3.5 h-3.5 text-rose-400" /> {labelMode === 'subtle' ? '最戳你的演员' : '实战 Top 演员'}
                    </div>
                    {topActors.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂无演员分布</div>
                    ) : (
                      topActors.slice(0, 8).map((a, idx) => (
                        <button
                          key={a.name}
                          type="button"
                          onClick={() => navigate(`/actors?q=${encodeURIComponent(a.name)}`)}
                          className="w-full flex items-center justify-between gap-2 text-xs hover:text-[var(--ink)] cursor-pointer"
                        >
                          <span className="truncate">
                            <span className="text-[var(--text-faint)] mr-1.5 tabular-nums">{idx + 1}.</span>
                            {a.name}
                          </span>
                          <span className="text-[var(--ink)] shrink-0 tabular-nums">{a.count} 次 · {a.films} 部</span>
                        </button>
                      ))
                    )}
                  </div>

                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <Tag className="w-3.5 h-3.5 text-[var(--ink)]" /> 身体最诚实的题材
                    </div>
                    {topTags.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂无题材分布</div>
                    ) : (
                      <div className="flex flex-wrap gap-1.5">
                        {topTags.slice(0, 12).map((tg) => (
                          <span
                            key={tg.name}
                            className="px-2.5 py-1 rounded-full bg-white/[0.06] border border-white/10 text-[11px] text-white/90"
                          >
                            {tg.name} <span className="text-rose-300 font-semibold tabular-nums">×{tg.count}</span>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>

                {/* 24小时作息 + 10段片长进度热区 */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <Clock className="w-3.5 h-3.5 text-[var(--ink)]" /> 24 小时火力分布
                    </div>
                    <div className="grid grid-cols-24 gap-1 items-end h-20">
                      {hours.map((v, hr) => (
                        <div key={hr} className="flex flex-col items-center gap-1 h-full justify-end" title={`${hr}:00 · ${v} 次`}>
                          <div
                            className="w-full rounded-t-sm"
                            style={{
                              height: `${v > 0 ? Math.max(12, Math.round((v / maxHr) * 100)) : 5}%`,
                              background: v > 0 ? 'linear-gradient(180deg, #fb7185, #8b5cf6)' : 'rgba(255,255,255,0.08)',
                            }}
                          />
                        </div>
                      ))}
                    </div>
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <TrendingUp className="w-3.5 h-3.5 text-[var(--gold)]" /> {labelMode === 'subtle' ? '片内高光进度热区（0%–100%）' : '片内交卷进度热区（0%–100%）'}
                    </div>
                    <div className="grid grid-cols-10 gap-1.5 items-end h-20">
                      {posBuckets.map((v, idx) => (
                        <div key={idx} className="flex flex-col items-center gap-1 h-full justify-end" title={`${idx * 10}%–${(idx + 1) * 10}% · ${v} 次`}>
                          <div
                            className="w-full rounded-t-md"
                            style={{
                              height: `${v > 0 ? Math.max(14, Math.round((v / maxPos) * 100)) : 6}%`,
                              background: v > 0 ? 'linear-gradient(180deg, var(--gold), var(--accent))' : 'rgba(255,255,255,0.08)',
                            }}
                          />
                          <span className="text-[9px] text-[var(--text-faint)] tabular-nums">{idx * 10}%</span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>

                {/* 口嫌体正直双栏反差榜 */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2">
                    <div className="text-xs font-semibold text-white">口嫌体正直（评分 ≤ 3★ 或未评分，却实战 ≥ 2 次）</div>
                    {honestBody.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂时非常表里如一</div>
                    ) : (
                      honestBody.map((it) => (
                        <button key={it.number} type="button" onClick={() => it.id && navigate(`/item/${it.id}`)} className="w-full flex justify-between text-xs hover:text-[var(--ink)] cursor-pointer">
                          <span className="truncate"><span className="font-mono text-[var(--ink)] mr-1">{it.number}</span>{it.title}</span>
                          <span className="text-rose-300 shrink-0 tabular-nums">{it.user_rating ? `★${it.user_rating}` : '未评'} · ×{it.count}</span>
                        </button>
                      ))
                    )}
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2">
                    <div className="text-xs font-semibold text-white">嘴上打五星，身体却很老实（5★ 但 0 次）</div>
                    {paperFive.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">你的五星私藏全都名副其实</div>
                    ) : (
                      paperFive.map((it) => (
                        <button key={it.number} type="button" onClick={() => it.id && navigate(`/item/${it.id}`)} className="w-full flex justify-between text-xs hover:text-[var(--ink)] cursor-pointer">
                          <span className="truncate"><span className="font-mono text-[var(--ink)] mr-1">{it.number}</span>{it.title}</span>
                          <span className="text-[var(--gold)] shrink-0">★{it.user_rating} · 0 次</span>
                        </button>
                      ))
                    )}
                  </div>
                </div>

                {/* 隐私清理控制（E01） */}
                <div className="flex justify-end">
                  {confirmClearSat ? (
                    <div className="inline-flex items-center gap-2 text-xs">
                      <span className="text-rose-300">确认清空本账号全部{satWord}记录？此操作不可撤销</span>
                      <GlassCapsule
                        size="sm"
                        onClick={async () => {
                          try {
                            await clearSatisfactionV1();
                            setConfirmClearSat(false);
                            void qc.invalidateQueries({ queryKey: ['v1-stats-visual'] });
                            void qc.invalidateQueries({ queryKey: ['v1-stats-satisfaction'] });
                            void qc.invalidateQueries({ queryKey: ['satisfaction'] });
                            pushToast(`已清空全部${satWord}记录`, 'info');
                          } catch {
                            pushToast('清空失败', 'danger');
                          }
                        }}
                      >
                        确认清空
                      </GlassCapsule>
                      <GlassCapsule size="sm" onClick={() => setConfirmClearSat(false)}>取消</GlassCapsule>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmClearSat(true)}
                      className="inline-flex items-center gap-1 text-[11px] text-[var(--text-faint)] hover:text-rose-300 cursor-pointer"
                    >
                      <Trash2 className="w-3 h-3" /> 清空我的{satWord}记录
                    </button>
                  )}
                </div>
              </div>
            );
          })()
        ) : kind === 'annual' ? (
          /* === 年度观影故事报告（对照鸿蒙 YearReportPage 7 屏主题） === */
          (() => {
            const months = Array.isArray(d.months) ? (d.months as number[]) : Array(12).fill(0);
            const maxMonth = Math.max(1, ...months);
            const hourSecs = Array.isArray(d.hour_secs) ? (d.hour_secs as number[]) : Array(24).fill(0);
            const maxHour = Math.max(1, ...hourSecs);
            const best = d.best as { d?: string; s?: number; f?: number } | null;
            const topFilms = Array.isArray(d.top_films) ? (d.top_films as Array<{ id: number; number: string; title: string; seconds: number }>) : [];
            const topActors = Array.isArray(d.top_actors) ? (d.top_actors as Array<{ name: string; films: number; hours: number }>) : [];
            const topTags = Array.isArray(d.top_tags) ? (d.top_tags as Array<{ name: string; films: number; hours: number }>) : [];

            return (
              <div className="space-y-5">
                {/* 概览卡 */}
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                  <div className="p-4 rounded-2xl bg-[rgba(var(--accent-rgb),0.12)] border border-[rgba(var(--ink-rgb),0.3)]">
                    <div className="text-[11px] text-[var(--ink)]">{String(d.year || annualYear)} 年度总时长</div>
                    <div className="text-2xl font-bold text-white mt-1 tabular-nums">{Number(d.hours || 0).toFixed(1)} h</div>
                    <div className="text-[11px] text-[var(--text-dim)] mt-0.5">累计 {Number(d.films || 0)} 部影片</div>
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[11px] text-[var(--text-dim)]">活跃观影天数</div>
                    <div className="text-2xl font-bold text-white mt-1 tabular-nums">{Number(d.days || 0)} 天</div>
                    <div className="text-[11px] text-[var(--text-faint)] mt-0.5">最长连续 {Number(d.max_streak || 0)} 天</div>
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[11px] text-[var(--text-dim)]">完播打卡日</div>
                    <div className="text-2xl font-bold text-white mt-1 tabular-nums">{Number(d.finished_days || 0)} 天</div>
                    <div className="text-[11px] text-[var(--text-faint)] mt-0.5">有完整看完影片的日期</div>
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[11px] text-[var(--text-dim)]">最沉浸的一天</div>
                    <div className="text-lg font-bold text-[var(--gold)] mt-1 tabular-nums">{best?.d || '—'}</div>
                    <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
                      {best ? `${fmtHours(best.s || 0)} · ${best.f || 0} 部` : '暂无峰值日'}
                    </div>
                  </div>
                </div>

                {/* 12 个月节奏柱图 */}
                <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
                  <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                    <Calendar className="w-3.5 h-3.5 text-[var(--ink)]" /> 12 个月观影节奏
                  </div>
                  <div className="grid grid-cols-12 gap-2 items-end h-32 pt-2">
                    {months.map((s, idx) => {
                      const pct = s > 0 ? Math.max(8, Math.round((s / maxMonth) * 100)) : 3;
                      return (
                        <div key={idx} className="flex flex-col items-center gap-1 h-full justify-end" title={`${idx + 1}月 · ${fmtHours(s)}`}>
                          <div
                            className="w-full rounded-t-md transition-all"
                            style={{
                              height: `${pct}%`,
                              background: s > 0 ? 'linear-gradient(180deg, var(--accent-2), var(--accent))' : 'rgba(255,255,255,0.08)',
                            }}
                          />
                          <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{idx + 1}月</span>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* 24 小时作息分布 */}
                <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
                  <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                    <Clock className="w-3.5 h-3.5 text-[var(--ink)]" /> 24 小时观影作息
                  </div>
                  <div className="grid grid-cols-24 gap-1 items-end h-20">
                    {hourSecs.map((s, hr) => {
                      const pct = s > 0 ? Math.max(10, Math.round((s / maxHour) * 100)) : 4;
                      return (
                        <div key={hr} className="flex flex-col items-center gap-1 h-full justify-end" title={`${hr}:00 · ${fmtHours(s)}`}>
                          <div
                            className="w-full rounded-t-sm"
                            style={{
                              height: `${pct}%`,
                              backgroundColor: s > 0 ? 'var(--accent)' : 'rgba(255,255,255,0.07)',
                              opacity: s > 0 ? 0.35 + (s / maxHour) * 0.65 : 1,
                            }}
                          />
                          {hr % 4 === 0 ? <span className="text-[9px] text-[var(--text-faint)]">{hr}</span> : <span className="text-[9px] opacity-0">.</span>}
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* 年度最爱影片 / 演员 / 标签 */}
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <Trophy className="w-3.5 h-3.5 text-[var(--gold)]" /> 年度沉浸 Top 影片
                    </div>
                    {topFilms.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂无</div>
                    ) : (
                      topFilms.slice(0, 6).map((f, i) => (
                        <button
                          key={`${f.number}-${i}`}
                          type="button"
                          onClick={() => f.id && navigate(`/item/${f.id}`)}
                          className="w-full flex items-center justify-between gap-2 text-left text-xs hover:text-[var(--ink)] cursor-pointer"
                        >
                          <span className="truncate">
                            <span className="text-[var(--gold)] font-bold mr-1.5">{i + 1}.</span>
                            <span className="font-mono text-[var(--ink)] mr-1">{f.number}</span>
                            <span className="text-white/85">{f.title}</span>
                          </span>
                          <span className="text-[11px] text-[var(--text-dim)] shrink-0 tabular-nums">{fmtHours(f.seconds)}</span>
                        </button>
                      ))
                    )}
                  </div>

                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 年度最爱演员
                    </div>
                    {topActors.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂无</div>
                    ) : (
                      topActors.map((a, i) => (
                        <button
                          key={a.name}
                          type="button"
                          onClick={() => navigate(`/library?facetKind=actor&facetName=${encodeURIComponent(a.name)}`)}
                          className="w-full flex items-center justify-between gap-2 text-xs hover:text-[var(--ink)] cursor-pointer"
                        >
                          <span className="truncate text-white/90">{i + 1}. {a.name}</span>
                          <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{a.hours}h · {a.films}部</span>
                        </button>
                      ))
                    )}
                  </div>

                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <Tag className="w-3.5 h-3.5 text-[var(--ink)]" /> 年度高频标签
                    </div>
                    {topTags.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂无</div>
                    ) : (
                      topTags.map((t, i) => (
                        <button
                          key={t.name}
                          type="button"
                          onClick={() => navigate(`/library?facetKind=tag&facetName=${encodeURIComponent(t.name)}`)}
                          className="w-full flex items-center justify-between gap-2 text-xs hover:text-[var(--ink)] cursor-pointer"
                        >
                          <span className="truncate text-white/90">{i + 1}. {t.name}</span>
                          <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{t.hours}h · {t.films}部</span>
                        </button>
                      ))
                    )}
                  </div>
                </div>
              </div>
            );
          })()
        ) : kind === 'trend' ? (
          /* === 周度趋势柱图 === */
          (() => {
            const weeks = Array.isArray(d.weeks)
              ? (d.weeks as Array<{ week: string; from: string; films: number; finished: number; hours: number; rate: number }>)
              : [];
            const maxSec = Math.max(0.1, ...weeks.map((w) => w.hours || 0));
            return (
              <div className="space-y-4">
                <div className="grid grid-cols-12 gap-2 items-end h-44 pt-4">
                  {weeks.map((w) => {
                    const pct = w.hours > 0 ? Math.max(8, Math.round((w.hours / maxSec) * 100)) : 3;
                    return (
                      <div
                        key={w.week}
                        className="flex flex-col items-center gap-1 h-full justify-end"
                        title={`${w.week} (${w.from}) · ${w.hours}h · ${w.films}部 (完播 ${w.finished})`}
                      >
                        {w.hours > 0 ? <span className="text-[10px] text-[var(--ink)] tabular-nums">{w.hours}h</span> : null}
                        <div
                          className="w-full rounded-t-lg transition-all"
                          style={{
                            height: `${pct}%`,
                            background: w.hours > 0 ? 'linear-gradient(180deg, var(--accent-2), var(--accent))' : 'rgba(255,255,255,0.08)',
                          }}
                        />
                        <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{w.from.slice(5)}</span>
                      </div>
                    );
                  })}
                </div>
                <div className="text-xs text-[var(--text-dim)] flex items-center gap-1.5">
                  <TrendingUp className="w-3.5 h-3.5 text-[var(--ink)]" /> 近 {weeks.length} 周共观看 {Number(d.films || 0)} 部独立影片
                </div>
              </div>
            );
          })()
        ) : kind === 'when' ? (
          /* === 活跃时段：24h + 星期分布 === */
          (() => {
            const hours = Array.isArray(d.hours) ? (d.hours as number[]) : Array(24).fill(0);
            const weekdays = Array.isArray(d.weekdays) ? (d.weekdays as number[]) : Array(7).fill(0);
            const maxH = Math.max(1, ...hours);
            const maxW = Math.max(1, ...weekdays);
            const peakH = Number(d.peak_hour ?? -1);
            const peakW = Number(d.peak_weekday ?? -1);
            return (
              <div className="space-y-5">
                <div className="flex flex-wrap gap-3 text-xs">
                  <span className="px-3 py-1.5 rounded-full bg-[var(--soft)] text-[var(--ink)]">
                    黄金时段：{peakH >= 0 ? `${peakH}:00 – ${(peakH + 1) % 24}:00` : '暂无'}
                  </span>
                  <span className="px-3 py-1.5 rounded-full bg-white/[0.06] text-white">
                    最活跃星期：{peakW >= 0 ? WEEKDAY_LABELS[peakW] : '暂无'}
                  </span>
                </div>
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
                    <div className="text-xs font-semibold text-white">按小时分布（0–23 时）</div>
                    <div className="grid grid-cols-24 gap-1 items-end h-28">
                      {hours.map((s, hr) => (
                        <div key={hr} className="flex flex-col items-center gap-1 h-full justify-end" title={`${hr}:00 · ${fmtHours(s)}`}>
                          <div
                            className="w-full rounded-t"
                            style={{
                              height: `${s > 0 ? Math.max(10, Math.round((s / maxH) * 100)) : 4}%`,
                              backgroundColor: hr === peakH ? 'var(--accent-2)' : 'var(--accent)',
                              opacity: s > 0 ? 0.35 + (s / maxH) * 0.65 : 0.12,
                            }}
                          />
                          {hr % 4 === 0 ? <span className="text-[9px] text-[var(--text-faint)]">{hr}</span> : <span className="text-[9px] opacity-0">.</span>}
                        </div>
                      ))}
                    </div>
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                    <div className="text-xs font-semibold text-white">按星期分布</div>
                    {weekdays.map((s, idx) => (
                      <div key={idx} className="flex items-center gap-3 text-xs">
                        <span className="w-8 text-[var(--text-dim)] shrink-0">{WEEKDAY_LABELS[idx]}</span>
                        <div className="flex-1 h-2.5 rounded-full bg-white/10 overflow-hidden">
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${s > 0 ? Math.max(4, Math.round((s / maxW) * 100)) : 0}%`,
                              background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
                            }}
                          />
                        </div>
                        <span className="w-16 text-right text-[11px] text-[var(--text-dim)] tabular-nums">{fmtHours(s)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            );
          })()
        ) : kind === 'top' ? (
          /* === 偏好榜单（演员/标签/片商） === */
          (() => {
            const items = Array.isArray(d.items) ? (d.items as Array<{ id?: number; name: string; films: number; seconds: number; hours: number }>) : [];
            const maxS = Math.max(1, ...items.map((x) => x.seconds || 0));
            return (
              <div className="space-y-2.5">
                {items.map((row, idx) => (
                  <button
                    key={row.name}
                    type="button"
                    onClick={() => {
                      if (topKind === 'actor' && row.id && row.id > 0) navigate(`/actors/${row.id}`);
                      else navigate(`/library?facetKind=${topKind}&facetName=${encodeURIComponent(row.name)}`);
                    }}
                    className="w-full p-3 rounded-xl bg-white/[0.03] hover:bg-white/[0.07] border border-[var(--stroke)] text-left space-y-1.5 cursor-pointer"
                  >
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-white truncate">
                        <span className="text-[var(--gold)] mr-2 tabular-nums">#{idx + 1}</span>
                        {row.name}
                      </span>
                      <span className="text-[var(--ink)] tabular-nums shrink-0">
                        {row.hours} 小时 · {row.films} 部
                      </span>
                    </div>
                    <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                      <div
                        className="h-full rounded-full"
                        style={{
                          width: `${Math.max(6, Math.round((row.seconds / maxS) * 100))}%`,
                          background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
                        }}
                      />
                    </div>
                  </button>
                ))}
              </div>
            );
          })()
        ) : kind === 'funnel' ? (
          /* === 收藏 → 点开 → 看完 转化漏斗 === */
          (() => {
            const fav = Number(d.favorited || 0);
            const opened = Number(d.opened || 0);
            const fin = Number(d.finished || 0);
            const stages = [
              { label: `近 ${Number(d.days || 90)} 天新增收藏`, count: fav, pct: 100 },
              { label: '实际点开观看（≥1分钟）', count: opened, pct: Math.round(Number(d.open_rate || 0) * 100) },
              { label: '完整看完（达到完播线）', count: fin, pct: Math.round(Number(d.overall || 0) * 100) },
            ];
            return (
              <div className="space-y-3 max-w-2xl">
                {stages.map((st, idx) => (
                  <div key={st.label} className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-semibold text-white">{idx + 1}. {st.label}</span>
                      <span className="text-[var(--ink)] font-bold tabular-nums">{st.count} 部 ({st.pct}%)</span>
                    </div>
                    <div className="h-2.5 rounded-full bg-white/10 overflow-hidden">
                      <div
                        className="h-full rounded-full"
                        style={{
                          width: `${Math.max(4, st.pct)}%`,
                          background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            );
          })()
        ) : kind === 'heat' ? (
          /* === 片内热度曲线 === */
          (() => {
            const buckets = Array.isArray(d.buckets) ? (d.buckets as number[]) : [];
            const maxB = Math.max(1, ...buckets);
            const peakIdx = buckets.length > 0 ? buckets.indexOf(maxB) : -1;
            return (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
                  <span>把每部影片等分为 20 段，统计你实际最常停留的精彩区间。</span>
                  {peakIdx >= 0 ? (
                    <span className="px-2.5 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] font-semibold tabular-nums">
                      黄金高能段：{peakIdx * 5}% – {(peakIdx + 1) * 5}%
                    </span>
                  ) : null}
                </div>
                <div className="h-44 flex items-end gap-1.5 pt-4">
                  {buckets.map((val, idx) => {
                    const pct = Math.max(4, Math.round((val / maxB) * 100));
                    const isPeak = idx === peakIdx;
                    return (
                      <div
                        key={idx}
                        title={`${idx * 5}%–${(idx + 1) * 5}% · 停留 ${fmtHours(val)}`}
                        className="flex-1 flex flex-col items-center gap-1 h-full justify-end"
                      >
                        <div
                          className="w-full rounded-t-md transition-all"
                          style={{
                            height: `${pct}%`,
                            background: isPeak ? 'var(--gold)' : 'rgba(var(--accent-rgb), 0.72)',
                          }}
                        />
                        {idx % 4 === 0 ? (
                          <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{idx * 5}%</span>
                        ) : (
                          <span className="text-[10px] opacity-0">0</span>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })()
        ) : kind === 'dropoff' ? (
          /* === 完播与弃看率 + 10 段弃看留存曲线 === */
          (() => {
            const items = Array.isArray(d.items) ? (d.items as Array<{ id?: number; name: string; opened: number; dropped: number; rate: number }>) : [];
            const dcData = ((dropCurveResp as Record<string, unknown> | undefined)?.data ?? dropCurveResp ?? {}) as Record<string, unknown>;
            const reached = Array.isArray(dcData.reached) ? (dcData.reached as number[]) : [];
            const avgRt = Number(dcData.avg_runtime_secs || 0);
            let steepest = -1;
            let maxDrop = 0;
            for (let i = 1; i < reached.length; i++) {
              const delta = (reached[i - 1] || 0) - (reached[i] || 0);
              if (delta > maxDrop) {
                maxDrop = delta;
                steepest = i;
              }
            }
            return (
              <div className="space-y-5">
                {reached.length > 0 ? (
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-white">片内留存曲线（10 段进度）</span>
                      <span className="text-[var(--text-dim)] tabular-nums">
                        {steepest > 0 ? `最大流失点：${steepest * 10}% 附近` : ''}
                        {avgRt > 0 ? ` · 均片长 ${Math.round(avgRt / 60)} 分钟` : ''}
                      </span>
                    </div>
                    <div className="h-32 flex items-end gap-2">
                      {reached.map((rVal, idx) => {
                        const pct = Math.round((rVal || 0) * 100);
                        return (
                          <div key={idx} title={`看到 ${idx * 10}% 以上：${pct}%`} className="flex-1 flex flex-col items-center gap-1 h-full justify-end">
                            <span className="text-[10px] text-[var(--text-dim)] tabular-nums">{pct}%</span>
                            <div
                              className="w-full rounded-t-md"
                              style={{
                                height: `${Math.max(4, pct)}%`,
                                background: idx === steepest ? '#F59E0B' : 'rgba(var(--accent-rgb), 0.72)',
                              }}
                            />
                            <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{idx * 10}%</span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                <div className="text-xs text-[var(--text-dim)]">
                  共点开 {Number(d.opened || 0)} 部影片，其中弃看 {Number(d.dropped || 0)} 部（至少 {Number(d.min_sample || 5)} 部样本才上榜）。
                </div>
                {items.length === 0 ? (
                  <div className="text-xs text-[var(--text-faint)] py-4">暂无达到统计样本门槛的弃看条目。</div>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {items.map((it) => {
                      const pct = Math.round((it.rate || 0) * 100);
                      return (
                        <button
                          key={it.name}
                          type="button"
                          onClick={() => {
                            if (dropKind === 'actor' && it.id && it.id > 0) navigate(`/actors/${it.id}`);
                            else navigate(`/library?facetKind=${dropKind}&facetName=${encodeURIComponent(it.name)}`);
                          }}
                          className="p-3.5 rounded-xl bg-white/[0.03] hover:bg-white/[0.06] border border-[var(--stroke)] space-y-1.5 text-xs text-left cursor-pointer"
                        >
                          <div className="flex justify-between">
                            <span className="font-semibold text-white truncate">{it.name}</span>
                            <span className="text-amber-300 tabular-nums">弃看率 {pct}%（{it.dropped}/{it.opened}）</span>
                          </div>
                          <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                            <div className="h-full rounded-full bg-amber-400" style={{ width: `${Math.max(4, pct)}%` }} />
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })()
        ) : kind === 'idle' ? (
          /* === 吃灰收藏与冷落演员/片商 === */
          (() => {
            const idleItems = Array.isArray(d.items) ? (d.items as Array<{ id: number; number: string; title: string; fav_at: string }>) : [];
            const coldActors = Array.isArray(d.cold_actors) ? (d.cold_actors as Array<{ id: number; name: string; films: number }>) : [];
            const coldStudios = Array.isArray(d.cold_studios) ? (d.cold_studios as Array<{ name: string; films: number }>) : [];
            return (
              <div className="space-y-4 text-xs">
                <div className="text-[var(--text-dim)]">
                  共有 <strong className="text-white">{Number(d.total || 0)}</strong> 部收藏超过 {idleDays} 天仍未播放。
                </div>
                {coldActors.length > 0 ? (
                  <div className="space-y-1.5">
                    <div className="text-[11px] font-semibold text-white/80">收藏了却一直没看的演员</div>
                    <div className="flex flex-wrap gap-1.5">
                      {coldActors.map((a) => (
                        <GlassCapsule key={a.name} size="sm" onClick={() => a.id > 0 ? navigate(`/actors/${a.id}`) : navigate(`/library?facetKind=actor&facetName=${encodeURIComponent(a.name)}`)}>
                          {a.name} · {a.films} 部
                        </GlassCapsule>
                      ))}
                    </div>
                  </div>
                ) : null}
                {coldStudios.length > 0 ? (
                  <div className="space-y-1.5">
                    <div className="text-[11px] font-semibold text-white/80">吃灰片商</div>
                    <div className="flex flex-wrap gap-1.5">
                      {coldStudios.map((s) => (
                        <GlassCapsule key={s.name} size="sm" onClick={() => navigate(`/library?facetKind=studio&facetName=${encodeURIComponent(s.name)}`)}>
                          {s.name} · {s.films} 部
                        </GlassCapsule>
                      ))}
                    </div>
                  </div>
                ) : null}
                {idleItems.length === 0 ? (
                  <div className="text-[var(--text-faint)] py-3">没有吃灰超过 {idleDays} 天的收藏影片，消化得很好！</div>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                    {idleItems.slice(0, 20).map((it) => (
                      <button
                        key={it.number}
                        type="button"
                        onClick={() => it.id && navigate(`/item/${it.id}`)}
                        className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.07] border border-[var(--stroke)] flex items-center justify-between gap-2 text-left cursor-pointer"
                      >
                        <span className="truncate">
                          <span className="font-mono text-[var(--ink)] mr-1.5">{it.number}</span>
                          <span className="text-white">{it.title}</span>
                        </span>
                        <span className="text-[10px] text-[var(--text-faint)] shrink-0 tabular-nums">
                          {String(it.fav_at || '').slice(0, 10)}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            );
          })()
        ) : kind === 'tag-hygiene' ? (
          /* === 标签卫生（支持一键隐藏） === */
          (() => {
            const items = Array.isArray(d.items) ? (d.items as Array<{ name: string; films: number; coverage: number; reason: string }>) : [];
            const reasonMap: Record<string, string> = {
              near_all: '覆盖过高（缺乏区分度）',
              studio_name: '与片商名重复',
              brand_like: '疑似厂牌/编号噪声',
            };
            return (
              <div className="space-y-3">
                <div className="text-xs text-[var(--text-dim)]">
                  自动检测出 {items.length} 个噪声或冗余标签（已隐藏 {Number(d.hidden || 0)} 个）。
                </div>
                {items.length === 0 ? (
                  <div className="text-xs text-emerald-300 py-4">片库标签非常干净，未发现明显噪声标签。</div>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                    {items.map((it) => (
                      <div key={it.name} className="px-4 py-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2 text-xs">
                        <div className="min-w-0">
                          <div className="font-semibold text-white truncate">{it.name}</div>
                          <div className="text-[11px] text-[var(--text-faint)]">{reasonMap[it.reason] || it.reason}</div>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <span className="text-[11px] text-[var(--ink)] tabular-nums">
                            {it.films} 部 ({Math.round((it.coverage || 0) * 100)}%)
                          </span>
                          <button
                            type="button"
                            onClick={async () => {
                              try {
                                await hideFacetTagV1(it.name);
                                pushToast(`已隐藏标签「${it.name}」`, 'accent');
                                void qc.invalidateQueries({ queryKey: ['v1-stats-visual'] });
                              } catch {
                                pushToast('隐藏标签失败', 'danger');
                              }
                            }}
                            className="px-2 py-1 rounded-full bg-white/10 hover:bg-white/20 text-[11px] text-white inline-flex items-center gap-1 cursor-pointer"
                          >
                            <EyeOff className="w-3 h-3" /> 隐藏
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })()
        ) : (
          /* === 评分反差与回看 === */
          (() => {
            const highLow = Array.isArray(d.high_low) ? (d.high_low as Array<{ id: number; number: string; title: string; score: number; ratio: number }>) : [];
            const repeats = Array.isArray(d.repeats) ? (d.repeats as Array<{ id: number; number: string; title: string; replays: number; secs: number }>) : [];
            const vs = (d.vs_upstream || {}) as { count?: number; mean_diff?: number; harsh?: number };
            return (
              <div className="space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                  <div className="p-3.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[var(--text-dim)]">与大众评分均差</div>
                    <div className="text-lg font-bold text-white mt-1 tabular-nums">
                      {vs.count ? `${(vs.mean_diff || 0) > 0 ? '+' : ''}${vs.mean_diff}` : '—'}
                    </div>
                  </div>
                  <div className="p-3.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[var(--text-dim)]">打分偏严比例</div>
                    <div className="text-lg font-bold text-white mt-1 tabular-nums">
                      {vs.count ? `${Math.round((vs.harsh || 0) * 100)}%` : '—'}
                    </div>
                  </div>
                  <div className="p-3.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[var(--text-dim)]">高分未看完 / 多次回看未打分</div>
                    <div className="text-lg font-bold text-[var(--gold)] mt-1 tabular-nums">
                      {highLow.length} / {repeats.length}
                    </div>
                  </div>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2">
                    <div className="text-xs font-semibold text-white">高分但只看了一点（★4+ & 进度 &lt; 30%）</div>
                    {highLow.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂无此类反差影片</div>
                    ) : (
                      highLow.map((it) => (
                        <button key={it.number} type="button" onClick={() => it.id && navigate(`/item/${it.id}`)} className="w-full flex justify-between text-xs hover:text-[var(--ink)] cursor-pointer">
                          <span className="truncate"><span className="font-mono text-[var(--ink)] mr-1">{it.number}</span>{it.title}</span>
                          <span className="text-[var(--gold)] shrink-0">★{it.score} · {Math.round(it.ratio * 100)}%</span>
                        </button>
                      ))
                    )}
                  </div>
                  <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2">
                    <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                      <Flame className="w-3.5 h-3.5 text-[var(--ink)]" /> 反复回看但还没打分
                    </div>
                    {repeats.length === 0 ? (
                      <div className="text-[11px] text-[var(--text-faint)]">暂无此类回看影片</div>
                    ) : (
                      repeats.map((it) => (
                        <button key={it.number} type="button" onClick={() => it.id && navigate(`/item/${it.id}`)} className="w-full flex justify-between text-xs hover:text-[var(--ink)] cursor-pointer">
                          <span className="truncate"><span className="font-mono text-[var(--ink)] mr-1">{it.number}</span>{it.title}</span>
                          <span className="text-[var(--ink)] shrink-0">回看 {it.replays} 次</span>
                        </button>
                      ))
                    )}
                  </div>
                </div>
              </div>
            );
          })()
        )}
      </div>
    </div>
  );
};
