import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Check, HardDrive, Loader2, RefreshCw } from 'lucide-react';
import { formatBytes } from '@/adapters/player';
import { transfersChanged } from '@/api/downloads';
import {
  checkLocalCopySpace,
  fetchBatchCopyPreview,
  submitBatchLocalCopies,
  type BatchCopyItem,
  type BatchCopySource,
  type BatchCopySubmitItem,
} from '@/api/localCopies';
import { formatLocalCopyError, hasMountFallback } from '@/components/LocalCopies';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

const CRACK_MARK_SET = new Set(['破解', 'LTX', '无码', '流出']);
const CRACK_NAME_RE = /破解|LTX|无码|流出/i;

function isCrackSource(src: BatchCopySource): boolean {
  if (Array.isArray(src.marks) && src.marks.some((m) => CRACK_MARK_SET.has(m))) return true;
  if (CRACK_NAME_RE.test(src.library_name || '')) return true;
  if (CRACK_NAME_RE.test(src.label || '')) return true;
  return false;
}

function sourcePriorityScore(src: BatchCopySource): number {
  let score = 0;
  const marks = new Set(src.marks || []);
  if (marks.has('LTX')) score += 40;
  if (marks.has('破解')) score += 30;
  if (marks.has('流出') || marks.has('无码')) score += 25;
  if (marks.has('中字')) score += 12;
  if (marks.has('4K')) score += 8;
  if (src.method && !src.method.includes('普通')) score += 6;
  return score;
}

function isEligibleForTarget(src: BatchCopySource, targetKey: string): boolean {
  if (!targetKey || !Array.isArray(src.target_keys) || !src.target_keys.includes(targetKey)) return false;
  return Boolean(src.can_save && typeof src.choice === 'string' && src.choice.trim());
}

function defaultChoiceForItem(item: BatchCopyItem, sources: BatchCopySource[], targetKey: string): BatchCopySource[] {
  const eligible = sources.filter((s) => isEligibleForTarget(s, targetKey));
  if (eligible.length === 0) return [];
  // If every eligible source belongs to a single multi-part group, keep all parts together.
  const partGroups = new Set(eligible.map((s) => s.part_group).filter((g): g is number => typeof g === 'number'));
  if (partGroups.size === 1 && eligible.every((s) => typeof s.part_group === 'number' && typeof s.part_number === 'number')) {
    return [...eligible].sort((a, b) => (a.part_number ?? 0) - (b.part_number ?? 0));
  }
  const ranked = [...eligible].sort((a, b) => sourcePriorityScore(b) - sourcePriorityScore(a) || b.size_bytes - a.size_bytes);
  const top = ranked[0];
  if (typeof top.part_group === 'number') {
    const groupParts = eligible
      .filter((s) => s.part_group === top.part_group)
      .sort((a, b) => (a.part_number ?? 0) - (b.part_number ?? 0));
    if (groupParts.length > 0) return groupParts;
  }
  return [top];
}

export const ActorLocalCopyModal: React.FC<{
  actorId: number;
  actorName: string;
  onClose: () => void;
  onCompleted?: () => void;
}> = ({ actorId, actorName, onClose, onCompleted }) => {
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const [targetKey, setTargetKey] = useState('');
  const [editionFilter, setEditionFilter] = useState<'crack' | 'all' | 'sub' | '4k'>('crack');
  const [onlyMissingTarget, setOnlyMissingTarget] = useState(true);
  const [selectedSources, setSelectedSources] = useState<Set<number>>(new Set());
  const [submitting, setSubmitting] = useState(false);
  const [receipt, setReceipt] = useState<{ submitted: number; existing: number; rejected: number; targetName: string } | null>(null);
  const [initialized, setInitialized] = useState(false);

  const {
    data: preview,
    isLoading,
    isFetching,
    refetch,
  } = useQuery({
    queryKey: ['actor-local-copy-preview', actorId, targetKey],
    queryFn: ({ signal }) => fetchBatchCopyPreview({ actorId, targetLibraryKey: targetKey || undefined }, signal),
    enabled: actorId > 0,
  });

  const targets = preview?.targets || [];

  useEffect(() => {
    if (!targetKey && targets.length > 0) {
      const crackTarget = targets.find((t) => CRACK_NAME_RE.test(t.name));
      setTargetKey((crackTarget || targets[0]).library_key);
    }
  }, [targets, targetKey]);

  const activeTarget = useMemo(
    () => targets.find((t) => t.library_key === targetKey) || targets[0] || null,
    [targets, targetKey],
  );
  const activeTargetKey = activeTarget?.library_key || '';

  const { data: spaceData } = useQuery({
    queryKey: ['actor-local-copy-space', activeTargetKey],
    queryFn: ({ signal }) => checkLocalCopySpace(activeTargetKey, signal),
    enabled: Boolean(activeTargetKey),
    staleTime: 15_000,
  });

  const allItems = preview?.items || [];

  const filterSource = (src: BatchCopySource, mode: 'crack' | 'all' | 'sub' | '4k'): boolean => {
    if (!isEligibleForTarget(src, activeTargetKey)) return false;
    if (mode === 'crack') return isCrackSource(src);
    if (mode === 'sub') return Boolean(src.marks?.includes('中字'));
    if (mode === '4k') return Boolean(src.marks?.includes('4K'));
    return true;
  };

  const counts = useMemo(() => {
    const countFor = (mode: 'crack' | 'all' | 'sub' | '4k') =>
      allItems.filter((it) => {
        if (onlyMissingTarget && it.has_target_local) return false;
        return it.sources.some((s) => filterSource(s, mode));
      }).length;
    return {
      crack: countFor('crack'),
      all: countFor('all'),
      sub: countFor('sub'),
      uhd: countFor('4k'),
    };
  }, [allItems, activeTargetKey, onlyMissingTarget]);

  const visibleEntries = useMemo(() => {
    const rows: Array<{ item: BatchCopyItem; sources: BatchCopySource[] }> = [];
    for (const item of allItems) {
      if (onlyMissingTarget && item.has_target_local) continue;
      const matched = item.sources.filter((s) => filterSource(s, editionFilter));
      if (matched.length > 0) rows.push({ item, sources: matched });
    }
    return rows;
  }, [allItems, activeTargetKey, editionFilter, onlyMissingTarget]);

  const buildSmartSelection = (rows: Array<{ item: BatchCopyItem; sources: BatchCopySource[] }>) => {
    const next = new Set<number>();
    for (const { item, sources } of rows) {
      if (item.has_target_local) continue;
      for (const s of defaultChoiceForItem(item, sources, activeTargetKey)) {
        next.add(s.source_id);
      }
    }
    return next;
  };

  useEffect(() => {
    if (initialized || isLoading || !activeTargetKey) return;
    setInitialized(true);
    const defaultMode: 'crack' | 'all' = counts.crack > 0 ? 'crack' : 'all';
    setEditionFilter(defaultMode);
    const initialRows: Array<{ item: BatchCopyItem; sources: BatchCopySource[] }> = [];
    for (const item of allItems) {
      if (onlyMissingTarget && item.has_target_local) continue;
      const matched = item.sources.filter((s) => filterSource(s, defaultMode));
      if (matched.length > 0) initialRows.push({ item, sources: matched });
    }
    setSelectedSources(buildSmartSelection(initialRows));
  }, [initialized, isLoading, activeTargetKey, allItems, counts.crack, onlyMissingTarget]);

  const selectedList = useMemo(() => {
    const out: Array<{ item: BatchCopyItem; src: BatchCopySource }> = [];
    for (const { item, sources } of visibleEntries) {
      for (const src of sources) {
        if (selectedSources.has(src.source_id)) out.push({ item, src });
      }
    }
    return out;
  }, [visibleEntries, selectedSources]);

  const totalSelectedBytes = useMemo(
    () => selectedList.reduce((acc, row) => acc + Number(row.src.size_bytes || 0), 0),
    [selectedList],
  );

  const freeBytes = typeof spaceData?.available_bytes === 'number' ? spaceData.available_bytes : null;
  const overCapacity = freeBytes !== null && totalSelectedBytes > 0 && totalSelectedBytes > freeBytes;

  const toggleSource = (sourceId: number) => {
    setSelectedSources((prev) => {
      const next = new Set(prev);
      if (next.has(sourceId)) next.delete(sourceId);
      else next.add(sourceId);
      return next;
    });
  };

  const handleModeChange = (nextMode: 'crack' | 'all' | 'sub' | '4k') => {
    setEditionFilter(nextMode);
    const rows: Array<{ item: BatchCopyItem; sources: BatchCopySource[] }> = [];
    for (const item of allItems) {
      if (onlyMissingTarget && item.has_target_local) continue;
      const matched = item.sources.filter((s) => filterSource(s, nextMode));
      if (matched.length > 0) rows.push({ item, sources: matched });
    }
    setSelectedSources(buildSmartSelection(rows));
  };

  const handleSubmit = async () => {
    if (submitting || selectedList.length === 0 || !activeTargetKey || overCapacity) return;
    setSubmitting(true);
    setReceipt(null);
    try {
      const payload: BatchCopySubmitItem[] = selectedList.map(({ item, src }) => ({
        item_id: item.item_id,
        source_id: src.source_id,
        target_library_key: activeTargetKey,
        choice: src.choice,
      }));
      const res = await submitBatchLocalCopies(payload);
      if (res.submitted > 0) transfersChanged();
      setReceipt({
        submitted: res.submitted,
        existing: res.existing,
        rejected: res.rejected?.length || 0,
        targetName: activeTarget?.name || '本地片库',
      });
      const msg = [
        res.submitted > 0 ? `已提交 ${res.submitted} 笔保存到「${activeTarget?.name || '本地库'}」` : '',
        res.existing > 0 ? `已有相同任务 ${res.existing} 笔` : '',
        res.rejected?.length ? `未通过 ${res.rejected.length} 笔` : '',
      ]
        .filter(Boolean)
        .join('，');
      pushToast(msg || '批量保存已提交', res.rejected?.length ? 'danger' : 'accent');
      onCompleted?.();
      setInitialized(false);
      await refetch();
    } catch (err) {
      pushToast(formatLocalCopyError(err, '提交保存到本地失败，请检查目标库空间与权限'), 'danger');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <GalleryDialog
      title={`网盘转存本地 · ${actorName}`}
      onClose={onClose}
      tools={
        <div className="flex items-center gap-1.5">
          <GlassCapsule
            size="sm"
            onClick={() => {
              onClose();
              navigate('/downloads?tab=local');
            }}
          >
            本地保存队列
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            disabled={isFetching || submitting}
            onClick={() => {
              setInitialized(false);
              void refetch();
            }}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isFetching ? 'animate-spin' : ''}`} /> 刷新
          </GlassCapsule>
        </div>
      }
    >
      <div className="space-y-4">
        {isLoading && !preview ? (
          <div className="py-12 flex items-center justify-center gap-2 text-sm text-[var(--text-dim)]">
            <Loader2 className="w-4 h-4 animate-spin text-[var(--ink)]" /> 正在核对 {actorName} 的网盘片源与本地目标库…
          </div>
        ) : targets.length === 0 ? (
          <div className="py-10 text-center space-y-2">
            <p className="text-sm text-white/85">尚未配置可接收本地副本的片库</p>
            <p className="text-xs text-[var(--text-dim)]">请先在「管理控制台 → 片库与路径」里开启某个本地片库的「允许接收本地保存」。</p>
          </div>
        ) : (
          <>
            {/* 目标库 + 空间 + 版本快筛 */}
            <div className="space-y-2.5 rounded-xl bg-white/[0.04] border border-white/10 p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[var(--text-dim)]">保存到本地库：</span>
                  {targets.length === 1 ? (
                    <span className="px-2.5 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] font-semibold">
                      {targets[0].name}
                    </span>
                  ) : (
                    <select
                      aria-label="目标本地片库"
                      value={activeTargetKey}
                      disabled={submitting}
                      onChange={(e) => {
                        setTargetKey(e.target.value);
                        setInitialized(false);
                      }}
                      className="px-2.5 py-1 rounded-full bg-white/[0.08] border border-[var(--stroke)] text-xs text-white cursor-pointer"
                    >
                      {targets.map((t) => (
                        <option key={t.library_key} value={t.library_key} className="bg-[var(--bg-raised)]">
                          {t.name}
                        </option>
                      ))}
                    </select>
                  )}
                </div>
                {freeBytes !== null && (
                  <span className={`tabular-nums ${overCapacity ? 'text-rose-300 font-semibold' : 'text-emerald-300'}`}>
                    目标库可用空间 {formatBytes(freeBytes)}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-white/10">
                <div className="flex flex-wrap items-center gap-1.5">
                  <GlassCapsule
                    size="sm"
                    active={editionFilter === 'crack'}
                    disabled={submitting}
                    onClick={() => handleModeChange('crack')}
                  >
                    仅网盘破解（{counts.crack}）
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    active={editionFilter === 'all'}
                    disabled={submitting}
                    onClick={() => handleModeChange('all')}
                  >
                    全部网盘片源（{counts.all}）
                  </GlassCapsule>
                  {counts.sub > 0 && (
                    <GlassCapsule
                      size="sm"
                      active={editionFilter === 'sub'}
                      disabled={submitting}
                      onClick={() => handleModeChange('sub')}
                    >
                      中字（{counts.sub}）
                    </GlassCapsule>
                  )}
                  {counts.uhd > 0 && (
                    <GlassCapsule
                      size="sm"
                      active={editionFilter === '4k'}
                      disabled={submitting}
                      onClick={() => handleModeChange('4k')}
                    >
                      4K（{counts.uhd}）
                    </GlassCapsule>
                  )}
                </div>
                <label className="inline-flex items-center gap-1.5 cursor-pointer select-none text-[11px] text-[var(--text-dim)]">
                  <input
                    type="checkbox"
                    checked={onlyMissingTarget}
                    disabled={submitting}
                    onChange={(e) => setOnlyMissingTarget(e.target.checked)}
                    className="accent-[var(--accent)]"
                  />
                  只看「{activeTarget?.name || '目标库'}」尚未保存的
                </label>
              </div>
            </div>

            {overCapacity && (
              <div className="rounded-xl bg-rose-500/10 border border-rose-500/35 px-3.5 py-2.5 text-xs text-rose-200 flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>
                  所选合计 {formatBytes(totalSelectedBytes)} 超过目标库可用空间 {freeBytes !== null ? formatBytes(freeBytes) : ''}，请减少勾选或先清理空间。
                </span>
              </div>
            )}

            {receipt && (
              <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/30 px-3.5 py-2.5 text-xs flex flex-wrap items-center justify-between gap-2">
                <span className="text-emerald-200">
                  已提交 {receipt.submitted} 笔保存到「{receipt.targetName}」
                  {receipt.existing > 0 ? ` · 已存在任务 ${receipt.existing} 笔` : ''}
                  {receipt.rejected > 0 ? ` · 未通过 ${receipt.rejected} 笔` : ''}
                </span>
                <GlassCapsule
                  size="sm"
                  onClick={() => {
                    onClose();
                    navigate('/downloads?tab=local');
                  }}
                >
                  查看本地保存队列 →
                </GlassCapsule>
              </div>
            )}

            {visibleEntries.length === 0 ? (
              <div className="py-10 text-center space-y-2">
                <p className="text-sm text-white/85">
                  {editionFilter === 'crack'
                    ? `${actorName} 当前没有尚未保存到「${activeTarget?.name || '目标库'}」的网盘破解片源`
                    : `${actorName} 当前没有符合条件的待转存网盘片源`}
                </p>
                {onlyMissingTarget && (
                  <p className="text-xs text-[var(--text-dim)]">说明符合条件的片源已经都在「{activeTarget?.name}」里了，或可切换「全部网盘片源」查看。</p>
                )}
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <GlassCapsule
                      size="sm"
                      disabled={submitting}
                      onClick={() => setSelectedSources(buildSmartSelection(visibleEntries))}
                    >
                      一键全选待转存（{visibleEntries.length} 部）
                    </GlassCapsule>
                    <GlassCapsule size="sm" disabled={selectedList.length === 0 || submitting} onClick={() => setSelectedSources(new Set())}>
                      清空
                    </GlassCapsule>
                  </div>
                  <span className="text-[var(--text-dim)] tabular-nums">
                    已选 <strong className="text-white">{selectedList.length}</strong> 个文件 · 合计{' '}
                    <strong className="text-[var(--ink)]">{formatBytes(totalSelectedBytes)}</strong>
                  </span>
                </div>

                <div className="max-h-[46vh] overflow-y-auto space-y-1.5 pr-1">
                  {visibleEntries.map(({ item, sources }) => (
                    <div key={item.item_id} className="space-y-1">
                      {sources.map((src) => {
                        const checked = selectedSources.has(src.source_id);
                        return (
                          <button
                            key={src.source_id}
                            type="button"
                            disabled={submitting}
                            onClick={() => toggleSource(src.source_id)}
                            className={`w-full flex items-center gap-3 rounded-xl px-3 py-2 text-left border transition-colors ${
                              checked
                                ? 'bg-[var(--accent)]/15 border-[var(--accent)]/60 cursor-pointer'
                                : 'bg-white/[0.03] border-white/10 hover:bg-white/[0.06] cursor-pointer'
                            } disabled:opacity-60`}
                          >
                            <span
                              className={`w-4 h-4 rounded flex items-center justify-center shrink-0 border ${
                                checked ? 'bg-[var(--accent)] border-[var(--accent)] text-white' : 'border-white/30'
                              }`}
                            >
                              {checked && <Check className="w-3 h-3" />}
                            </span>
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-xs font-mono font-semibold text-white shrink-0">{item.number}</span>
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-white/10 text-white/85">
                                  {src.library_name}
                                </span>
                                {(src.marks || []).slice(0, 4).map((m) => (
                                  <span key={m} className="text-[10px] px-1.5 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)]">
                                    {m}
                                  </span>
                                ))}
                                {src.part_number && src.part_count && src.part_count > 1 && (
                                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-white/10 text-[var(--text-dim)]">
                                    第 {src.part_number}/{src.part_count} 段
                                  </span>
                                )}
                                {src.method && (
                                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-white/[0.06] text-[var(--text-dim)]">
                                    {src.method}
                                  </span>
                                )}
                                {item.has_local && !item.has_target_local && (
                                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-200">
                                    其他本地库已有普通版
                                  </span>
                                )}
                                {hasMountFallback(src) && !src.can_save && (
                                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-200">
                                    需核对取回方式
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] text-[var(--text-dim)] truncate mt-0.5">
                                {item.title || src.filename}
                              </div>
                            </div>
                            <span className="text-xs text-[var(--text-dim)] tabular-nums shrink-0">
                              {formatBytes(src.size_bytes)}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  ))}
                </div>

                <div className="flex items-center justify-end gap-2 pt-2 border-t border-white/10">
                  <GlassCapsule size="sm" disabled={submitting} onClick={onClose}>
                    关闭
                  </GlassCapsule>
                  <PrimaryCta
                    size="sm"
                    disabled={selectedList.length === 0 || submitting || overCapacity}
                    onClick={() => void handleSubmit()}
                  >
                    {submitting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <HardDrive className="w-3.5 h-3.5" />}
                    一键保存到「{activeTarget?.name || '本地库'}」（{selectedList.length} 个 · {formatBytes(totalSelectedBytes)}）
                  </PrimaryCta>
                </div>
              </>
            )}
          </>
        )}
      </div>
    </GalleryDialog>
  );
};
