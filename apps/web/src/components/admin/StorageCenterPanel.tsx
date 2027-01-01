import React, { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Database,
  HardDrive,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { cleanStorageBlock, fetchStorageReport, type BackgroundStorageReport } from '@/api/client';
import { MediaSlimmerCard } from '@/components/admin/MigrationAndCaretakerPanels';
import type { StorageBlock, StorageDbTableStat } from '@/types/amane';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

function formatSizeMb(mb: number | null | undefined): string {
  const v = Number(mb || 0);
  if (!Number.isFinite(v) || v <= 0) return '0 MB';
  if (v >= 1024) return `${(v / 1024).toFixed(2)} GB`;
  if (v >= 10) return `${v.toFixed(1)} MB`;
  return `${v.toFixed(2)} MB`;
}

function formatMeasuredAt(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

const SEGMENT_COLORS = [
  'bg-rose-400',
  'bg-amber-400',
  'bg-sky-400',
  'bg-emerald-400',
  'bg-violet-400',
  'bg-pink-400',
  'bg-slate-400',
];

const RISK_META: Record<string, { label: string; cls: string }> = {
  safe: {
    label: '可安全清理',
    cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-400/30',
  },
  low: {
    label: '按需清理',
    cls: 'bg-amber-500/15 text-amber-200 border-amber-400/30',
  },
  protected: {
    label: '受保护资产',
    cls: 'bg-white/[0.06] text-[var(--text-dim)] border-[var(--stroke)]',
  },
};

export const StorageCenterPanel: React.FC = () => {
  const { pushToast } = useApp();
  const qc = useQueryClient();
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [busyLabel, setBusyLabel] = useState<string>('');
  const [manualRefreshing, setManualRefreshing] = useState(false);

  const [scanFailed, setScanFailed] = useState(false);
  const [expiredStamp, setExpiredStamp] = useState<string>();
  const { data: storage, isLoading, isError, refetch, isFetching } = useQuery<BackgroundStorageReport>({
    queryKey: ['v1-storage-center'],
    queryFn: ({ signal }) => fetchStorageReport({ background: true, signal }),
    staleTime: 30_000,
    retry: false,
    refetchInterval: (query) => (query.state.status !== 'error' && query.state.data?.refreshing === true ? 2000 : false),
  });

  const isNoSnapshot = Boolean(
    storage && (storage.measured_at === null || storage.total_mb === null),
  );
  const hasValidSnapshot = Boolean(storage && !isNoSnapshot);
  const stamp = storage?.measured_at;
  React.useEffect(() => {
    if (!stamp) return;
    const elapsed = Date.now() - Date.parse(stamp);
    const wait = Number.isFinite(elapsed) && elapsed >= 0 && elapsed < 90_000
      ? Math.max(0, 45_000 - elapsed) : 45_000;
    const timer = window.setTimeout(() => setExpiredStamp(stamp), wait);
    return () => window.clearTimeout(timer);
  }, [stamp]);
  const isServerRefreshing = !isError && storage?.refreshing === true;
  const isRefreshing = manualRefreshing || isServerRefreshing;
  const isStale = scanFailed || storage?.stale === true || Boolean(stamp && expiredStamp === stamp);
  const cleanDisabled = isError || isFetching || isRefreshing || isStale || !hasValidSnapshot || busyKey !== null;
  const measuredAtText = formatMeasuredAt(storage?.measured_at);
  const diskTotalMb =
    typeof storage?.disk_total_mb === 'number' && Number.isFinite(storage.disk_total_mb) && storage.disk_total_mb > 0
      ? storage.disk_total_mb
      : undefined;
  const freeMbValue =
    typeof storage?.free_mb === 'number' && Number.isFinite(storage.free_mb)
      ? storage.free_mb
      : typeof storage?.free_gb === 'number' && Number.isFinite(storage.free_gb)
        ? storage.free_gb * 1024
        : undefined;
  const diskUsedPct =
    diskTotalMb !== undefined && freeMbValue !== undefined
      ? Math.min(100, Math.max(0, Math.round(((diskTotalMb - freeMbValue) / diskTotalMb) * 100)))
      : undefined;

  const handleForceRefresh = async () => {
    if (manualRefreshing || busyKey !== null) return;
    setManualRefreshing(true);
    try {
      await qc.cancelQueries({ queryKey: ['v1-storage-center'] });
      const next = await fetchStorageReport({ background: true, refresh: true });
      qc.setQueryData<BackgroundStorageReport>(['v1-storage-center'], next);
      setScanFailed(false);
      pushToast(
        next.refreshing ? '已启动后台重新扫描，请稍候…' : '已重新统计磁盘与数据库占用',
        'accent',
      );
    } catch {
      setScanFailed(true);
      pushToast('刷新空间占用失败，请稍后重试', 'danger');
    } finally {
      setManualRefreshing(false);
    }
  };

  const handleClean = async (
    key: string,
    label: string,
    confirmText?: string,
  ) => {
    if (cleanDisabled) return;
    if (confirmText && !window.confirm(confirmText)) return;
    setBusyKey(key);
    setBusyLabel(label);
    let submitted = false;
    try {
      const checked = await fetchStorageReport({ background: true });
      qc.setQueryData<BackgroundStorageReport>(['v1-storage-center'], checked);
      const target = key === 'backup_keep3' ? 'backup' : key;
      if (checked.refreshing || checked.stale || checked.measured_at === null ||
          checked.measured_at !== storage?.measured_at ||
          !checked.blocks?.some((block) => block.key === target && block.cleanable)) {
        pushToast('统计已更新或正在扫描，请核对最新明细后再确认清理。', 'accent');
        return;
      }
      submitted = true;
      const r = await cleanStorageBlock(key);
      const freed = Number(r.freed_mb ?? 0);
      const keptHint = typeof r.kept === 'number' ? `（已保留最近 ${r.kept} 份）` : '';
      pushToast(
        freed > 0
          ? `已清理「${label}」，释放 ${formatSizeMb(freed)}${keptHint}`
          : `「${label}」已清理完成${keptHint}`,
        'accent',
      );
      // The clean endpoint has already recomputed the report. Never repeat the mutation.
      const result = await refetch();
      if (result.isError) pushToast('清理已完成，空间统计暂时无法更新，请重新扫描。', 'danger');
    } catch {
      setScanFailed(true);
      pushToast(submitted ? '未确认清理结果，请先重新扫描并核对，避免重复操作。' : '无法核对最新空间统计，未执行清理。', 'danger');
    } finally {
      setBusyKey(null);
      setBusyLabel('');
    }
  };

  const blocks = useMemo<StorageBlock[]>(
    () => (hasValidSnapshot ? (storage?.blocks || []).slice().sort((a, b) => (b.used_mb || 0) - (a.used_mb || 0)) : []),
    [storage, hasValidSnapshot],
  );

  // Exclude scrape_raw_cache (nested inside catalog.db) from physical top-level sum bar
  const topSegments = useMemo(() => {
    const physical = blocks.filter((b) => b.key !== 'scrape_raw_cache' && (b.used_mb || 0) > 0.5);
    const total = physical.reduce((acc, b) => acc + (b.used_mb || 0), 0);
    if (total <= 0) return [];
    const primary = physical.slice(0, 6);
    const otherMb = physical.slice(6).reduce((acc, b) => acc + (b.used_mb || 0), 0);
    const list = primary.map((b, i) => ({
      key: b.key,
      label: b.label,
      mb: b.used_mb || 0,
      pct: Math.max(1.5, ((b.used_mb || 0) / total) * 100),
      color: SEGMENT_COLORS[i % SEGMENT_COLORS.length],
    }));
    if (otherMb > 0.5) {
      list.push({
        key: 'others',
        label: '其余项',
        mb: otherMb,
        pct: Math.max(1.5, (otherMb / total) * 100),
        color: SEGMENT_COLORS[6],
      });
    }
    return list;
  }, [blocks]);

  const cleanableBlocks = useMemo(
    () => blocks.filter((b) => b.cleanable),
    [blocks],
  );
  const protectedBlocks = useMemo(
    () => blocks.filter((b) => !b.cleanable),
    [blocks],
  );

  const computedReclaimableMb = useMemo(() => {
    if (typeof storage?.reclaimable_mb === 'number' && storage.reclaimable_mb > 0) {
      return storage.reclaimable_mb;
    }
    return cleanableBlocks.reduce((acc, b) => acc + (b.used_mb || 0), 0);
  }, [storage, cleanableBlocks]);

  const computedProtectedMb = useMemo(() => {
    if (typeof storage?.protected_mb === 'number' && storage.protected_mb > 0) {
      return storage.protected_mb;
    }
    return protectedBlocks.reduce((acc, b) => acc + (b.used_mb || 0), 0);
  }, [storage, protectedBlocks]);

  const renderDbCard = (
    title: string,
    fileName: string,
    info: { total_mb: number; tables: StorageDbTableStat[] } | undefined,
    extraAction?: React.ReactNode,
  ) => {
    if (!info) return null;
    const maxMb = Math.max(1, ...(info.tables || []).map((t) => t.used_mb || 0));
    return (
      <div className="rounded-2xl border border-[var(--stroke)] bg-white/[0.03] p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Database className="w-4 h-4 text-[var(--ink)] shrink-0" />
            <div>
              <div className="text-sm font-semibold text-white">{title}</div>
              <div className="text-[11px] text-[var(--text-faint)] font-mono">{fileName}</div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-sm font-bold text-white tabular-nums">{formatSizeMb(info.total_mb)}</span>
            {extraAction}
          </div>
        </div>
        <div className="space-y-2">
          {(info.tables || []).slice(0, 8).map((t) => {
            const widthPct = Math.max(3, Math.round(((t.used_mb || 0) / maxMb) * 100));
            return (
              <div key={t.name} className="space-y-1 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-white/90 truncate" title={t.name}>
                    {t.label || t.name}
                    {typeof t.rows === 'number' && t.rows > 0 ? (
                      <span className="ml-1.5 text-[10px] text-[var(--text-faint)] tabular-nums">
                        {t.rows.toLocaleString()} 条
                      </span>
                    ) : null}
                  </span>
                  <span className="text-[var(--text-dim)] tabular-nums shrink-0">{formatSizeMb(t.used_mb)}</span>
                </div>
                <div className="h-1.5 rounded-full bg-white/[0.07] overflow-hidden">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-[var(--accent)]/80 to-[var(--ink)]/80"
                    style={{ width: `${widthPct}%` }}
                  />
                </div>
              </div>
            );
          })}
          {(!info.tables || info.tables.length === 0) ? (
            <div className="text-xs text-[var(--text-dim)] py-2">暂无表级统计明细</div>
          ) : null}
        </div>
      </div>
    );
  };

  const scrapeCacheBlock = cleanableBlocks.find((b) => b.key === 'scrape_raw_cache');

  return (
    <div className="space-y-5">
      {/* 顶部总览与构成占比条 */}
      <div className="glass-card p-6 space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <SectionHeader
            title="空间占用与存储治理"
            subtitle="清晰拆分活跃数据库、历史备份、剧照资产与可安全清理缓存；所有清理操作均不触碰影片原盘"
          />
          <div className="flex flex-wrap items-center gap-2">
            {measuredAtText ? (
              <span className="text-[11px] text-[var(--text-faint)] tabular-nums">
                最近统计：{measuredAtText}
              </span>
            ) : null}
            <GlassCapsule
              size="sm"
              disabled={isRefreshing || busyKey !== null}
              onClick={() => void handleForceRefresh()}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
              {isRefreshing ? '扫描中…' : '重新扫描'}
            </GlassCapsule>
          </div>
        </div>

        {isLoading && !storage ? (
          <div className="flex items-center justify-center gap-2 py-8 text-xs text-[var(--text-dim)]">
            <Loader2 className="w-4 h-4 animate-spin text-[var(--ink)]" />
            <span>正在统计磁盘与数据库占用…</span>
          </div>
        ) : isError && !storage ? (
          <div className="rounded-xl border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-200 flex items-center justify-between">
            <span>读取空间占用报告失败，请重试。</span>
            <GlassCapsule size="sm" onClick={() => void refetch()}>重试</GlassCapsule>
          </div>
        ) : isNoSnapshot ? (
          <div className="space-y-4">
            <div className="rounded-xl border border-amber-400/35 bg-amber-500/10 px-4 py-3 text-xs text-amber-100 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                {isRefreshing ? (
                  <Loader2 className="w-4 h-4 animate-spin text-amber-300 shrink-0" />
                ) : (
                  <HardDrive className="w-4 h-4 text-amber-300 shrink-0" />
                )}
                <span>
                  {isRefreshing
                    ? '正在后台首次统计磁盘与数据库占用，完成后将自动展示明细，期间暂不可执行清理…'
                    : '尚未生成有效空间快照，点击重新扫描以获取完整占用明细。'}
                </span>
              </div>
              {!isRefreshing ? (
                <GlassCapsule size="sm" onClick={() => void handleForceRefresh()}>
                  重新扫描
                </GlassCapsule>
              ) : null}
            </div>

            {isError ? (
              <div className="rounded-xl border border-rose-400/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200 flex items-center justify-between gap-2">
                <span>轮询最新扫描进度失败，请重试。</span>
                <GlassCapsule size="sm" disabled={isFetching} onClick={() => void refetch()}>
                  重试
                </GlassCapsule>
              </div>
            ) : null}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="rounded-2xl border border-[var(--stroke)] bg-white/[0.04] p-4 space-y-1">
                <div className="text-[11px] text-[var(--text-dim)]">宿主机磁盘剩余</div>
                <div className="text-xl font-bold text-sky-300 tabular-nums">
                  {typeof storage?.free_mb === 'number'
                    ? formatSizeMb(storage.free_mb)
                    : typeof storage?.free_gb === 'number'
                      ? `${storage.free_gb.toFixed(1)} GB`
                      : '—'}
                </div>
              </div>
              <div className="rounded-2xl border border-[var(--stroke)] bg-white/[0.04] p-4 space-y-1">
                <div className="text-[11px] text-[var(--text-dim)]">宿主机磁盘总量</div>
                <div className="text-xl font-bold text-white/90 tabular-nums">
                  {diskTotalMb !== undefined ? formatSizeMb(diskTotalMb) : '—'}
                </div>
              </div>
            </div>

            {diskUsedPct !== undefined ? (
              <div className="space-y-1.5 text-xs">
                <div className="flex items-center justify-between text-[var(--text-dim)] tabular-nums">
                  <span>磁盘空间使用进度</span>
                  <span>已用 {diskUsedPct}%</span>
                </div>
                <div className="h-2 rounded-full bg-white/[0.07] overflow-hidden">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-[var(--accent)]/80 to-[var(--ink)]/80 transition-all"
                    style={{ width: `${Math.max(2, diskUsedPct)}%` }}
                  />
                </div>
              </div>
            ) : null}
          </div>
        ) : (
          <>
            {isError ? (
              <div className="rounded-xl border border-rose-400/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200 flex items-center justify-between gap-2">
                <span>刷新空间占用失败，当前仍显示上次统计快照。</span>
                <GlassCapsule size="sm" disabled={isFetching} onClick={() => void refetch()}>
                  重试
                </GlassCapsule>
              </div>
            ) : null}

            {(isServerRefreshing || isStale) ? (
              <div className="rounded-xl border border-amber-400/35 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-100 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  {isServerRefreshing ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin text-amber-300 shrink-0" />
                  ) : (
                    <RefreshCw className="w-3.5 h-3.5 text-amber-300 shrink-0" />
                  )}
                  <span>
                    {isServerRefreshing
                      ? '正在后台更新最新空间占用快照，扫描完成前已暂时禁用清理操作…'
                      : '当前空间快照已过期，为保证准确已暂时禁用清理操作，请先重新扫描。'}
                  </span>
                </div>
                {!isServerRefreshing ? (
                  <GlassCapsule size="sm" disabled={isRefreshing || busyKey !== null} onClick={() => void handleForceRefresh()}>
                    立即重新扫描
                  </GlassCapsule>
                ) : null}
              </div>
            ) : null}

            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
              <div className="rounded-2xl border border-[var(--stroke)] bg-white/[0.04] p-4 space-y-1">
                <div className="text-[11px] text-[var(--text-dim)]">AVera 数据总占用</div>
                <div className="text-xl font-bold text-white tabular-nums">{formatSizeMb(storage?.total_mb)}</div>
              </div>
              <div className="rounded-2xl border border-emerald-400/25 bg-emerald-500/[0.07] p-4 space-y-1">
                <div className="text-[11px] text-emerald-200/80">可安全清理释放</div>
                <div className="text-xl font-bold text-emerald-300 tabular-nums">{formatSizeMb(computedReclaimableMb)}</div>
              </div>
              <div className="rounded-2xl border border-[var(--stroke)] bg-white/[0.04] p-4 space-y-1">
                <div className="text-[11px] text-[var(--text-dim)]">受保护核心资产</div>
                <div className="text-xl font-bold text-white/90 tabular-nums">{formatSizeMb(computedProtectedMb)}</div>
              </div>
              <div className="rounded-2xl border border-[var(--stroke)] bg-white/[0.04] p-4 space-y-1">
                <div className="text-[11px] text-[var(--text-dim)]">宿主机磁盘剩余</div>
                <div className="text-xl font-bold text-sky-300 tabular-nums">
                  {typeof storage?.free_gb === 'number'
                    ? `${storage.free_gb.toFixed(1)} GB`
                    : typeof storage?.free_mb === 'number'
                      ? formatSizeMb(storage.free_mb)
                      : '—'}
                </div>
                {diskTotalMb !== undefined ? (
                  <div className="text-[11px] text-[var(--text-faint)] tabular-nums">
                    总量 {formatSizeMb(diskTotalMb)}
                  </div>
                ) : null}
              </div>
            </div>

            {topSegments.length > 0 ? (
              <div className="space-y-2.5">
                <div className="h-3 w-full rounded-full bg-white/[0.07] overflow-hidden flex gap-0.5 p-0.5">
                  {topSegments.map((seg) => (
                    <div
                      key={seg.key}
                      title={`${seg.label}：${formatSizeMb(seg.mb)}`}
                      className={`h-full rounded-full transition-all ${seg.color}`}
                      style={{ width: `${seg.pct}%` }}
                    />
                  ))}
                </div>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs">
                  {topSegments.map((seg) => (
                    <div key={seg.key} className="inline-flex items-center gap-1.5">
                      <span className={`h-2.5 w-2.5 rounded-full shrink-0 ${seg.color}`} />
                      <span className="text-white/85">{seg.label}</span>
                      <span className="text-[var(--text-dim)] tabular-nums">{formatSizeMb(seg.mb)}</span>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </>
        )}
      </div>

      {/* 分区 1：可清理项与一键瘦身 */}
      {cleanableBlocks.length > 0 ? (
        <div className="glass-card p-6 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <SectionHeader
              title="可清理缓存与冗余备份"
              subtitle="按占用从大到小排列，优先清理大头项可瞬间释放数 GB 空间"
            />
          </div>

          {busyKey ? (
            <div className="rounded-xl border border-amber-400/35 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-100 flex items-center gap-2">
              <Loader2 className="w-3.5 h-3.5 animate-spin text-amber-300 shrink-0" />
              <span>正在清理「{busyLabel || busyKey}」，文件数量较多时可能需要数十秒，请耐心等待完成…</span>
            </div>
          ) : null}

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {cleanableBlocks.map((b) => {
              const risk = RISK_META[b.risk_level || 'safe'] || RISK_META.safe;
              const isBusy = busyKey === b.key || (b.key === 'backup' && busyKey === 'backup_keep3');
              const isEmpty = (b.used_mb || 0) < 0.05;
              return (
                <div
                  key={b.key}
                  className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-col justify-between gap-3"
                >
                  <div className="space-y-1.5">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-white">{b.label}</span>
                          <span className={`px-2 py-0.5 rounded-full border text-[10px] ${risk.cls}`}>
                            {risk.label}
                          </span>
                        </div>
                        {typeof b.files === 'number' && b.files > 0 ? (
                          <div className="text-[11px] text-[var(--text-faint)] tabular-nums mt-0.5">
                            {b.files.toLocaleString()} 个文件
                          </div>
                        ) : null}
                      </div>
                      <span className="text-base font-bold text-[var(--ink)] tabular-nums shrink-0">
                        {formatSizeMb(b.used_mb)}
                      </span>
                    </div>
                    {b.desc ? (
                      <p className="text-xs text-[var(--text-dim)] leading-relaxed">{b.desc}</p>
                    ) : null}
                    {b.clean_consequence ? (
                      <p className="text-[11px] text-[var(--text-faint)] leading-relaxed">{b.clean_consequence}</p>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    {b.key === 'backup' ? (
                      <>
                        <PrimaryCta
                          size="sm"
                          disabled={isBusy || cleanDisabled || isEmpty}
                          onClick={() =>
                            void handleClean(
                              'backup_keep3',
                              '历史自动备份（保留最近 3 份）',
                              '仅保留最新的 3 份自动备份并清理更早的历史归档？不影响当前数据。',
                            )
                          }
                        >
                          {busyKey === 'backup_keep3' ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <Sparkles className="w-3.5 h-3.5" />
                          )}
                          保留最近 3 份
                        </PrimaryCta>
                        <GlassCapsule
                          size="sm"
                          disabled={isBusy || cleanDisabled || isEmpty}
                          onClick={() =>
                            void handleClean(
                              b.key,
                              b.label,
                              '确认清空全部历史备份文件？清空后将无法恢复到更早的历史备份。',
                            )
                          }
                        >
                          <Trash2 className="w-3.5 h-3.5" /> 全部清空
                        </GlassCapsule>
                      </>
                    ) : (
                      <GlassCapsule
                        size="sm"
                        disabled={isBusy || cleanDisabled || isEmpty}
                        onClick={() =>
                          void handleClean(
                            b.key,
                            b.label,
                            b.risk_level === 'low' || b.key === 'db_stale_backups'
                              ? `确认执行「${b.clean_label || '清理'}」？${b.clean_consequence || '不会影响活跃数据库与影片原盘。'}`
                              : undefined,
                          )
                        }
                      >
                        {isBusy ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Trash2 className="w-3.5 h-3.5" />
                        )}
                        {isEmpty ? '已清爽' : b.clean_label || '清理缓存'}
                      </GlassCapsule>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
          <div className="pt-2">
            <MediaSlimmerCard />
          </div>
        </div>
      ) : null}

      {/* 分区 2：活跃数据库内部占用明细 */}
      {hasValidSnapshot && storage?.db_breakdown && (storage.db_breakdown.catalog || storage.db_breakdown.user) ? (
        <div className="glass-card p-6 space-y-4">
          <SectionHeader
            title="活跃数据库内部体检"
            subtitle="直观查看片库主库与个人/AI 索引库里各数据表的真实空间占用"
          />
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {renderDbCard(
              '片库与刮削主库',
              'catalog.db',
              storage.db_breakdown.catalog,
              scrapeCacheBlock && (scrapeCacheBlock.used_mb || 0) >= 5 ? (
                <GlassCapsule
                  size="sm"
                  disabled={cleanDisabled}
                  onClick={() =>
                    void handleClean(
                      'scrape_raw_cache',
                      '刮削原始网页缓存并压缩数据库',
                      `确认清空刮削原始网页缓存（${formatSizeMb(scrapeCacheBlock.used_mb)}）并执行数据库空间回收？影片资料完全保留。`,
                    )
                  }
                >
                  {busyKey === 'scrape_raw_cache' ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <Sparkles className="w-3 h-3" />
                  )}
                  清网页缓存瘦身
                </GlassCapsule>
              ) : null,
            )}
            {renderDbCard('个人记录与 AI 索引库', 'user.db', storage.db_breakdown.user)}
          </div>
        </div>
      ) : null}

      {/* 分区 3：受保护核心资产 */}
      {protectedBlocks.length > 0 ? (
        <div className="glass-card p-6 space-y-4">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
            <SectionHeader
              title="受保护核心数据与媒体资产"
              subtitle="包含你的活跃数据库、海报剧照、外挂字幕、演员写真与本地 AI 模型，不会被常规清理误删"
            />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {protectedBlocks.map((b) => (
              <div
                key={b.key}
                className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-white truncate">{b.label}</span>
                  <span className="text-sm font-bold text-white/90 tabular-nums shrink-0">
                    {formatSizeMb(b.used_mb)}
                  </span>
                </div>
                {typeof b.files === 'number' && b.files > 0 ? (
                  <div className="text-[11px] text-[var(--text-faint)] tabular-nums">
                    {b.files.toLocaleString()} 个文件
                  </div>
                ) : null}
                {b.desc ? (
                  <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">{b.desc}</p>
                ) : null}
              </div>
            ))}
          </div>
          <div className="flex items-center gap-2 text-[11px] text-[var(--text-faint)] pt-1">
            <HardDrive className="w-3.5 h-3.5 shrink-0" />
            <span>提示：此处统计的是 AVera 自身数据与缓存目录，不包含你的本地硬盘或网盘影视原文件。</span>
          </div>
        </div>
      ) : null}
    </div>
  );
};
