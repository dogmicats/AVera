import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Database,
  HardDrive,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { cleanStorageBlock, fetchStorageReport } from '@/api/client';
import { MediaSlimmerCard } from '@/components/admin/MigrationAndCaretakerPanels';
import type { StorageBlock, StorageDbTableStat } from '@/types/amane';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

function formatSizeMb(mb: number | undefined): string {
  const v = Number(mb || 0);
  if (!Number.isFinite(v) || v <= 0) return '0 MB';
  if (v >= 1024) return `${(v / 1024).toFixed(2)} GB`;
  if (v >= 10) return `${v.toFixed(1)} MB`;
  return `${v.toFixed(2)} MB`;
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
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [busyLabel, setBusyLabel] = useState<string>('');
  const [refreshing, setRefreshing] = useState(false);

  const { data: storage, isLoading, isError, refetch } = useQuery({
    queryKey: ['v1-storage-center'],
    queryFn: () => fetchStorageReport(false),
    staleTime: 30_000,
  });

  const handleForceRefresh = async () => {
    setRefreshing(true);
    try {
      await fetchStorageReport(true);
      await refetch();
      pushToast('已重新统计磁盘与数据库占用', 'accent');
    } catch {
      pushToast('刷新空间占用失败，请稍后重试', 'danger');
    } finally {
      setRefreshing(false);
    }
  };

  const handleClean = async (
    key: string,
    label: string,
    confirmText?: string,
  ) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusyKey(key);
    setBusyLabel(label);
    try {
      const r = await cleanStorageBlock(key);
      const freed = Number(r.freed_mb ?? 0);
      const keptHint = typeof r.kept === 'number' ? `（已保留最近 ${r.kept} 份）` : '';
      pushToast(
        freed > 0
          ? `已清理「${label}」，释放 ${formatSizeMb(freed)}${keptHint}`
          : `「${label}」已清理完成${keptHint}`,
        'accent',
      );
      await fetchStorageReport(true);
      await refetch();
    } catch (err) {
      pushToast(err instanceof Error ? err.message : `清理「${label}」失败`, 'danger');
    } finally {
      setBusyKey(null);
      setBusyLabel('');
    }
  };

  const blocks = useMemo<StorageBlock[]>(
    () => (storage?.blocks || []).slice().sort((a, b) => (b.used_mb || 0) - (a.used_mb || 0)),
    [storage],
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
          <GlassCapsule
            size="sm"
            disabled={refreshing || busyKey !== null}
            onClick={() => void handleForceRefresh()}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            {refreshing ? '扫描中…' : '重新扫描'}
          </GlassCapsule>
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
        ) : (
          <>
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
                          disabled={isBusy || busyKey !== null || isEmpty}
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
                          disabled={isBusy || busyKey !== null || isEmpty}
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
                        disabled={isBusy || busyKey !== null || isEmpty}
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
      {storage?.db_breakdown && (storage.db_breakdown.catalog || storage.db_breakdown.user) ? (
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
                  disabled={busyKey !== null}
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
