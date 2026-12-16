import React, { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BarChart3, Calendar, Clock, EyeOff, Flame, Sparkles, Tag, TrendingUp, Trophy } from 'lucide-react';
import { fetchStatsReport, hideFacetTagV1 } from '@/api/averaV1';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, SectionHeader } from '@/components/ui/GlassKit';

type StatsKind = 'annual' | 'trend' | 'when' | 'heat' | 'top' | 'funnel' | 'dropoff' | 'idle' | 'tag-hygiene' | 'conflict';

const REPORT_TABS: Array<{ key: StatsKind; label: string }> = [
  { key: 'annual', label: '年度观影报告' },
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
    else if (kind === 'top') parts.push(`kind=${topKind}&limit=12`);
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

  const { data: dropCurveResp } = useQuery({
    queryKey: ['v1-stats-dropcurve', dateRangeQs],
    queryFn: () => fetchStatsReport('dropcurve', dateRangeQs),
    enabled: kind === 'dropoff' && !transport.isDemoMode(),
  });

  const ok = resp ? Boolean((resp as Record<string, unknown>).ok ?? true) : false;
  const reason = String((resp as Record<string, unknown> | undefined)?.reason || '');
  const d = ((resp as Record<string, unknown> | undefined)?.data ?? resp ?? {}) as Record<string, unknown>;

  return (
    <div className="space-y-6">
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
              {['trend', 'when', 'heat', 'top', 'dropoff', 'conflict'].includes(kind) ? (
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
              {r.label}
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
