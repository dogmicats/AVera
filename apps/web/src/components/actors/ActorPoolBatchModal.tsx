import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Check, Download, Heart, Loader2, RefreshCw } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchPoolItems, type PoolItem } from '@/api/averaV1';
import {
  downloadChoices,
  previewDownloads,
  selectDownload,
  transfersChanged,
  type DownloadChoices,
} from '@/api/downloads';
import { ReviewArtwork } from '@/components/MemoryImage';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

interface PoolResourceLink {
  uri: string;
  marks?: string[];
  version_label?: string;
  size_text?: string;
  badges?: string[];
}

interface PoolItemExt extends PoolItem {
  cover?: string;
  source_label?: string;
  work?: {
    archived?: boolean;
    item_id?: number | null;
    availability?: 'none' | 'online' | 'offline';
    status_label?: string;
    progress_label?: string;
    marks?: string[];
    new_marks?: string[];
    resource_count?: number;
    revision?: string;
  };
  review?: {
    origins?: string[];
    status?: string;
  };
  payload?: {
    version_tags?: string[];
    feed_name?: string;
    title?: string;
  };
}

const CRACK_RE = /破解|LTX|流出|无码|UC(?:\b|[^A-Z0-9])/i;

function isCrackPoolItem(item: PoolItemExt): boolean {
  const hay = [
    item.source_label || '',
    item.payload?.feed_name || '',
    ...(item.review?.origins || []),
    ...(item.work?.marks || []),
    ...(item.work?.new_marks || []),
    ...(item.payload?.version_tags || []),
    item.title || '',
  ].join(' ');
  return CRACK_RE.test(hay);
}

function linkProtocol(uri: string): 'magnet' | 'ed2k' | '' {
  const low = uri.trim().toLowerCase();
  if (low.startsWith('magnet:?')) return 'magnet';
  if (low.startsWith('ed2k://')) return 'ed2k';
  return '';
}

function resolveDefaultRoute(
  choices: DownloadChoices | undefined,
  uri: string,
): { provider: string; useRoute: boolean; selectionRevision: string } | null {
  if (!choices) return null;
  const proto = linkProtocol(uri);
  if (!proto) return null;
  if (choices.restricted) {
    const route = choices.selection?.routes?.[proto];
    const rev = choices.selection?.revision || '';
    if (!route || !route.available || !route.provider || !rev) return null;
    return { provider: route.provider, useRoute: false, selectionRevision: rev };
  }
  const routeProvider = choices.routes?.[proto];
  if (routeProvider && choices.services.some((s) => s.id === routeProvider)) {
    return { provider: routeProvider, useRoute: true, selectionRevision: '' };
  }
  if (choices.services.length === 1) {
    return { provider: choices.services[0].id, useRoute: false, selectionRevision: '' };
  }
  return null;
}

function summarizeRoute(choices: DownloadChoices | undefined): { ready: boolean; summary: string } {
  if (!choices) return { ready: false, summary: '' };
  if (choices.restricted) {
    const ed = choices.selection?.routes?.ed2k;
    const mag = choices.selection?.routes?.magnet;
    const edOk = Boolean(ed?.available && ed.provider);
    const magOk = Boolean(mag?.available && mag.provider);
    if (!edOk && !magOk) return { ready: false, summary: '' };
    if (edOk && magOk && ed!.provider === mag!.provider) {
      return { ready: true, summary: `${ed!.name || ed!.provider}${ed!.folder ? ` · ${ed!.folder}` : ''}` };
    }
    const parts: string[] = [];
    if (edOk) parts.push(`ED2K → ${ed!.name || ed!.provider}${ed!.folder ? `（${ed!.folder}）` : ''}`);
    if (magOk) parts.push(`磁力 → ${mag!.name || mag!.provider}${mag!.folder ? `（${mag!.folder}）` : ''}`);
    return { ready: true, summary: parts.join(' · ') };
  }
  const edSvc = choices.routes?.ed2k ? choices.services.find((s) => s.id === choices.routes?.ed2k) : undefined;
  const magSvc = choices.routes?.magnet ? choices.services.find((s) => s.id === choices.routes?.magnet) : undefined;
  if (edSvc || magSvc) {
    if (edSvc && magSvc && edSvc.id === magSvc.id) return { ready: true, summary: `${edSvc.name} · 默认目录` };
    const parts: string[] = [];
    if (edSvc) parts.push(`ED2K → ${edSvc.name}`);
    if (magSvc) parts.push(`磁力 → ${magSvc.name}`);
    return { ready: true, summary: parts.join(' · ') };
  }
  if (choices.services.length === 1) {
    return { ready: true, summary: `${choices.services[0].name} · 默认目录` };
  }
  return { ready: false, summary: '' };
}

function pickPreferredLink(
  links: PoolResourceLink[],
  choices: DownloadChoices | undefined,
  preferCrack: boolean,
): PoolResourceLink | null {
  const routable = links.filter((l) => resolveDefaultRoute(choices, l.uri) !== null);
  const pool = routable.length > 0 ? routable : links;
  if (!pool.length) return null;
  if (preferCrack) {
    const crackLink = pool.find((l) => {
      const text = [...(l.marks || []), l.version_label || '', ...(l.badges || [])].join(' ');
      return CRACK_RE.test(text);
    });
    if (crackLink) return crackLink;
  }
  return pool[0];
}

export const ActorPoolBatchModal: React.FC<{
  actorId: number;
  actorName: string;
  onClose: () => void;
  onCompleted?: () => void;
}> = ({ actorId, actorName, onClose, onCompleted }) => {
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const [filterKind, setFilterKind] = useState<'crack' | 'all' | string>('crack');
  const [autoDownload, setAutoDownload] = useState(true);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number; current: string } | null>(null);
  const [receipt, setReceipt] = useState<{
    downloaded: number;
    wanted: number;
    existing: number;
    failed: number;
  } | null>(null);
  const cancelledRef = useRef(false);
  const initializedRef = useRef(false);

  useEffect(() => {
    cancelledRef.current = false;
    return () => {
      cancelledRef.current = true;
    };
  }, []);

  const {
    data: poolData,
    isLoading,
    isFetching,
    refetch,
  } = useQuery({
    queryKey: ['actor-pool-pending', actorId],
    queryFn: () => fetchPoolItems({ actor_id: actorId, state: 'review', limit: 200 }),
    enabled: actorId > 0,
  });

  const { data: choices } = useQuery({
    queryKey: ['actor-pool-download-choices'],
    queryFn: downloadChoices,
  });

  const routeInfo = useMemo(() => summarizeRoute(choices), [choices]);
  const allItems = useMemo(() => (poolData?.items || []) as PoolItemExt[], [poolData]);
  const crackItems = useMemo(() => allItems.filter(isCrackPoolItem), [allItems]);

  const sourceLabels = useMemo(() => {
    const counts = new Map<string, number>();
    for (const it of allItems) {
      const lb = (it.source_label || it.payload?.feed_name || '').trim();
      if (lb) counts.set(lb, (counts.get(lb) || 0) + 1);
    }
    return Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1])
      .slice(0, 6);
  }, [allItems]);

  // Default to 'crack' if the actor has crack pending items, otherwise 'all'.
  useEffect(() => {
    if (initializedRef.current || isLoading) return;
    initializedRef.current = true;
    const initialFilter = crackItems.length > 0 ? 'crack' : 'all';
    setFilterKind(initialFilter);
    const initialList = initialFilter === 'crack' ? crackItems : allItems;
    setSelectedIds(new Set(initialList.map((it) => it.id)));
  }, [isLoading, allItems, crackItems]);

  const visibleItems = useMemo(() => {
    if (filterKind === 'all') return allItems;
    if (filterKind === 'crack') return crackItems;
    return allItems.filter((it) => (it.source_label || it.payload?.feed_name || '').trim() === filterKind);
  }, [allItems, crackItems, filterKind]);

  const visibleWithResources = useMemo(
    () => visibleItems.filter((it) => (it.work?.resource_count || 0) > 0),
    [visibleItems],
  );

  const selectedVisible = useMemo(
    () => visibleItems.filter((it) => selectedIds.has(it.id)),
    [visibleItems, selectedIds],
  );

  const toggleItem = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleFilterChange = (nextFilter: string) => {
    setFilterKind(nextFilter);
    const nextList =
      nextFilter === 'all'
        ? allItems
        : nextFilter === 'crack'
          ? crackItems
          : allItems.filter((it) => (it.source_label || it.payload?.feed_name || '').trim() === nextFilter);
    setSelectedIds(new Set(nextList.map((it) => it.id)));
  };

  const handleExecute = async () => {
    if (running || selectedVisible.length === 0) return;
    setRunning(true);
    setReceipt(null);
    const preferCrack = filterKind === 'crack' || CRACK_RE.test(filterKind);
    const canAutoDownload = autoDownload && routeInfo.ready;
    let downloaded = 0;
    let wanted = 0;
    let existing = 0;
    let failed = 0;
    try {
      const liveChoices = canAutoDownload ? await downloadChoices().catch(() => choices) : undefined;
      for (let i = 0; i < selectedVisible.length; i += 1) {
        if (cancelledRef.current) break;
        const item = selectedVisible[i];
        const code = item.canonical_key || item.number || `#${item.id}`;
        setProgress({ done: i, total: selectedVisible.length, current: code });
        try {
          let handled = false;
          if (canAutoDownload && (item.work?.resource_count || 0) > 0) {
            const resData = await transport.request<{ canonical_key: string; items: PoolResourceLink[] }>(
              `/api/v1/pool/items/${item.id}/resources`,
              { method: 'POST', body: '{}' },
            );
            const links = (resData.items || []).filter((l) => /^(magnet:\?|ed2k:\/\/)/i.test(l.uri));
            const picked = pickPreferredLink(links, liveChoices, preferCrack);
            const route = picked ? resolveDefaultRoute(liveChoices, picked.uri) : null;
            if (picked && route) {
              const pvRes = await previewDownloads([
                {
                  item_id: item.id,
                  selected_uri: picked.uri,
                  provider: route.provider,
                  use_route: route.useRoute,
                  selection_revision: route.selectionRevision,
                },
              ]);
              const pv = Array.isArray(pvRes.items) ? pvRes.items[0] : undefined;
              if (pv?.can_confirm) {
                const sel = await selectDownload(
                  item.id,
                  picked.uri,
                  route.provider,
                  route.useRoute,
                  route.selectionRevision,
                  pv.revision,
                  pv.folder_key || '',
                );
                if (sel.created) downloaded += 1;
                else existing += 1;
                handled = true;
              } else if (pv?.existing) {
                existing += 1;
                handled = true;
              }
            }
          }
          if (!handled) {
            await transport.request(`/api/v1/pool/items/${item.id}/decide`, {
              method: 'POST',
              body: JSON.stringify({
                decision: 'want',
                revision: item.work?.revision || '',
              }),
            });
            wanted += 1;
          }
        } catch {
          failed += 1;
        }
      }
      if (!cancelledRef.current) {
        setProgress({ done: selectedVisible.length, total: selectedVisible.length, current: '' });
        setReceipt({ downloaded, wanted, existing, failed });
        if (downloaded > 0) transfersChanged();
        const parts = [
          downloaded > 0 ? `已加入云端下载 ${downloaded} 部` : '',
          wanted > 0 ? `已入库标记想看 ${wanted} 部` : '',
          existing > 0 ? `已有记录 ${existing} 部` : '',
          failed > 0 ? `失败 ${failed} 部` : '',
        ].filter(Boolean);
        pushToast(parts.join('，') || '批量入库已完成', failed > 0 ? 'danger' : 'accent');
        onCompleted?.();
        initializedRef.current = false;
        await refetch();
      }
    } finally {
      if (!cancelledRef.current) setRunning(false);
    }
  };

  const pct = progress && progress.total > 0 ? Math.min(100, Math.round((progress.done / progress.total) * 100)) : 0;

  return (
    <GalleryDialog
      title={`订阅待下载 · ${actorName}`}
      onClose={onClose}
      tools={
        <GlassCapsule
          size="sm"
          disabled={isFetching || running}
          onClick={() => {
            initializedRef.current = false;
            void refetch();
          }}
        >
          <RefreshCw className={`w-3.5 h-3.5 ${isFetching ? 'animate-spin' : ''}`} /> 刷新
        </GlassCapsule>
      }
    >
      <div className="space-y-4">
        {isLoading ? (
          <div className="py-12 flex items-center justify-center gap-2 text-sm text-[var(--text-dim)]">
            <Loader2 className="w-4 h-4 animate-spin text-[var(--ink)]" /> 正在查找 {actorName} 的订阅待下载…
          </div>
        ) : allItems.length === 0 ? (
          <div className="py-10 text-center space-y-2">
            <p className="text-sm text-white/85">当前订阅池里暂无 {actorName} 的待下载作品</p>
            <p className="text-xs text-[var(--text-dim)]">
              已按主名与全部别名核对过订阅源与资料库；如需手动挑选其他来源，可前往「片库挑选」查看。
            </p>
          </div>
        ) : (
          <>
            {/* 筛选与执行模式 */}
            <div className="space-y-2.5 rounded-xl bg-white/[0.04] border border-white/10 p-3 text-xs">
              <div className="flex flex-wrap items-center gap-1.5">
                {crackItems.length > 0 && (
                  <GlassCapsule
                    size="sm"
                    active={filterKind === 'crack'}
                    disabled={running}
                    onClick={() => handleFilterChange('crack')}
                  >
                    仅破解待下载（{crackItems.length}）
                  </GlassCapsule>
                )}
                <GlassCapsule
                  size="sm"
                  active={filterKind === 'all'}
                  disabled={running}
                  onClick={() => handleFilterChange('all')}
                >
                  全部待下载（{allItems.length}）
                </GlassCapsule>
                {sourceLabels.length > 1 &&
                  sourceLabels.map(([lb, cnt]) => (
                    <GlassCapsule
                      key={lb}
                      size="sm"
                      active={filterKind === lb}
                      disabled={running}
                      onClick={() => handleFilterChange(lb)}
                    >
                      {lb}（{cnt}）
                    </GlassCapsule>
                  ))}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-white/10">
                <label className="inline-flex items-center gap-2 cursor-pointer select-none text-white/90">
                  <input
                    type="checkbox"
                    checked={autoDownload && routeInfo.ready}
                    disabled={!routeInfo.ready || running}
                    onChange={(e) => setAutoDownload(e.target.checked)}
                    className="accent-[var(--accent)]"
                  />
                  <span>有可用链接时直接加入云端下载（缺资源则标想看入库）</span>
                </label>
                <span className="text-[11px] text-[var(--text-dim)]">
                  {routeInfo.ready ? `默认去向：${routeInfo.summary}` : '未配置默认云盘去向，将仅标记想看入库'}
                </span>
              </div>
            </div>

            {progress && (running || progress.done > 0) && (
              <div className="rounded-xl bg-black/30 border border-[var(--accent)]/35 p-3 space-y-2 text-xs">
                <div className="flex items-center justify-between text-white tabular-nums">
                  <span className="flex items-center gap-1.5">
                    {running ? <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--ink)]" /> : <Check className="w-3.5 h-3.5 text-emerald-300" />}
                    {running ? `正在处理 ${progress.current || '…'}` : '本批处理完成'}
                  </span>
                  <span>
                    {progress.done}/{progress.total}（{pct}%）
                  </span>
                </div>
                <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                  <div className="h-full bg-[var(--accent)] transition-all duration-200" style={{ width: `${pct}%` }} />
                </div>
              </div>
            )}

            {receipt && (
              <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/30 px-3.5 py-2.5 text-xs flex flex-wrap items-center justify-between gap-2">
                <span className="text-emerald-200">
                  已加入下载 {receipt.downloaded} 部 · 已标想看 {receipt.wanted} 部
                  {receipt.existing > 0 ? ` · 已有记录 ${receipt.existing} 部` : ''}
                  {receipt.failed > 0 ? ` · 失败 ${receipt.failed} 部` : ''}
                </span>
                {receipt.downloaded > 0 && (
                  <GlassCapsule
                    size="sm"
                    onClick={() => {
                      onClose();
                      navigate('/downloads');
                    }}
                  >
                    查看下载队列 →
                  </GlassCapsule>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-1.5">
                <GlassCapsule
                  size="sm"
                  disabled={visibleItems.length === 0 || running}
                  onClick={() => setSelectedIds(new Set(visibleItems.map((it) => it.id)))}
                >
                  全选当前（{visibleItems.length}）
                </GlassCapsule>
                {visibleWithResources.length > 0 && visibleWithResources.length < visibleItems.length && (
                  <GlassCapsule
                    size="sm"
                    disabled={running}
                    onClick={() => setSelectedIds(new Set(visibleWithResources.map((it) => it.id)))}
                  >
                    仅选有链接（{visibleWithResources.length}）
                  </GlassCapsule>
                )}
                <GlassCapsule size="sm" disabled={selectedVisible.length === 0 || running} onClick={() => setSelectedIds(new Set())}>
                  清空
                </GlassCapsule>
              </div>
              <span className="text-[var(--text-dim)] tabular-nums">
                已选 <strong className="text-white">{selectedVisible.length}</strong> / {visibleItems.length} 部
              </span>
            </div>

            <div className="max-h-[46vh] overflow-y-auto space-y-1.5 pr-1">
              {visibleItems.map((item) => {
                const checked = selectedIds.has(item.id);
                const code = item.canonical_key || item.number;
                const resCnt = item.work?.resource_count || 0;
                const marks = Array.from(new Set([...(item.work?.new_marks || []), ...(item.work?.marks || [])]));
                const srcLabel = (item.source_label || item.payload?.feed_name || '').trim();
                return (
                  <button
                    key={item.id}
                    type="button"
                    disabled={running}
                    onClick={() => toggleItem(item.id)}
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
                    {item.cover && item.cover.startsWith('/') ? (
                      <div className="w-14 aspect-video rounded-md overflow-hidden bg-black/40 shrink-0">
                        <ReviewArtwork
                          url={item.cover}
                          alt={code}
                          loading="lazy"
                          className="w-full h-full object-cover object-[50%_20%]"
                        />
                      </div>
                    ) : null}
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-xs font-mono font-semibold text-white shrink-0">{code}</span>
                        {srcLabel && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-white/10 text-[var(--ink)] truncate max-w-[140px]">
                            {srcLabel}
                          </span>
                        )}
                        {marks.slice(0, 3).map((m) => (
                          <span key={m} className="text-[10px] px-1.5 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)]">
                            {m}
                          </span>
                        ))}
                        {item.work?.status_label && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-white/[0.06] text-[var(--text-dim)]">
                            {item.work.status_label}
                          </span>
                        )}
                      </div>
                      {item.title && item.title !== code && (
                        <div className="text-[11px] text-[var(--text-dim)] truncate mt-0.5">{item.title}</div>
                      )}
                    </div>
                    <span className={`text-[11px] shrink-0 tabular-nums ${resCnt > 0 ? 'text-emerald-300' : 'text-[var(--text-faint)]'}`}>
                      {resCnt > 0 ? `${resCnt} 个链接` : '待补链接'}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-white/10">
              <GlassCapsule size="sm" disabled={running} onClick={onClose}>
                关闭
              </GlassCapsule>
              <PrimaryCta
                size="sm"
                disabled={selectedVisible.length === 0 || running}
                onClick={() => void handleExecute()}
              >
                {running ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : autoDownload && routeInfo.ready ? (
                  <Download className="w-3.5 h-3.5" />
                ) : (
                  <Heart className="w-3.5 h-3.5" />
                )}
                {autoDownload && routeInfo.ready
                  ? `一键入库并下载（${selectedVisible.length} 部）`
                  : `一键入库标想看（${selectedVisible.length} 部）`}
              </PrimaryCta>
            </div>
          </>
        )}
      </div>
    </GalleryDialog>
  );
};
