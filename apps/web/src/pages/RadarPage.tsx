import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  CheckCircle2,
  ClipboardCopy,
  Flame,
  Layers,
  Magnet,
  Radar as RadarIcon,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchRadar, setRadarItemState, toggleRadarFollow, triggerRadarSync } from '@/api/client';
import {
  batchDecidePoolItems,
  decidePoolItem,
  fetchPoolChannels,
  fetchPoolItems,
  fetchPoolTombstones,
  restoreTombstone,
  sniffLinksForItem,
  updatePoolChannel,
  type PoolItem,
} from '@/api/averaV1';
import { MarkBadges } from '@/components/media/MarkBadges';
import { useApp } from '@/state/appStore';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
} from '@/components/ui/GlassKit';

type MainMode = 'pool_wall' | 'pool_swipe' | 'tombstones' | 'radar';

const CHANNEL_FILTERS = [
  { key: '', label: '全部来源' },
  { key: 'actor_radar', label: '演员雷达' },
  { key: 'userscript_import', label: '油猴导入' },
  { key: 'rss', label: 'RSS 订阅' },
  { key: 'manual', label: '手工添加' },
];

const RADAR_TABS = [
  { key: 'all', label: '全部追踪' },
  { key: 'upcoming', label: '即将发售' },
  { key: 'new', label: '近期新作' },
  { key: 'missing', label: '缺片清单' },
  { key: 'owned', label: '已入库' },
  { key: 'noise', label: '降噪折叠' },
];

export const RadarPage: React.FC = () => {
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const [mode, setMode] = useState<MainMode>('pool_wall');
  const [channel, setChannel] = useState('');
  const [stateFilter, setStateFilter] = useState('');
  const [swipeIdx, setSwipeIdx] = useState(0);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [batchBusy, setBatchBusy] = useState(false);
  const [sniffedMap, setSniffedMap] = useState<Record<string, Array<{ uri: string; kind?: string; label?: string; size_text?: string }>>>({});

  // Actor radar state
  const [radarTab, setRadarTab] = useState('all');
  const [actorId, setActorId] = useState(0);
  const [syncing, setSyncing] = useState(false);

  const { data: poolRes, refetch: refetchPool, isLoading: poolLoading } = useQuery({
    queryKey: ['v1-pool-items', channel, stateFilter],
    queryFn: () => fetchPoolItems({ source_channel: channel || undefined, state: stateFilter || undefined, limit: 120 }),
    enabled: !transport.isDemoMode() && (mode === 'pool_wall' || mode === 'pool_swipe'),
  });

  const { data: poolChannels = [], refetch: refetchChannels } = useQuery({
    queryKey: ['v1-pool-channels'],
    queryFn: fetchPoolChannels,
    enabled: !transport.isDemoMode() && mode === 'pool_wall',
  });

  const toggleSelectPoolId = (id: number) =>
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const handleBatchDecide = async (decision: 'want' | 'tombstone' | 'defer') => {
    if (selectedIds.length === 0) return;
    setBatchBusy(true);
    try {
      await batchDecidePoolItems({ item_ids: selectedIds, decision });
      pushToast(
        `已批量处理 ${selectedIds.length} 条（${decision === 'want' ? '标为想看' : decision === 'tombstone' ? '忽略并记入墓碑' : '延后'}）`,
        'accent',
      );
      setSelectedIds([]);
      await refetchPool();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '批量处理失败', 'danger');
    } finally {
      setBatchBusy(false);
    }
  };

  const { data: tombstones = [], refetch: refetchTombstones } = useQuery({
    queryKey: ['v1-pool-tombstones'],
    queryFn: fetchPoolTombstones,
    enabled: !transport.isDemoMode() && mode === 'tombstones',
  });

  const { data: radarData, refetch: refetchRadar } = useQuery({
    queryKey: ['radar', radarTab === 'noise' ? 'all' : radarTab, actorId],
    queryFn: () => fetchRadar(radarTab === 'noise' ? 'all' : radarTab, actorId),
    enabled: mode === 'radar',
  });

  const poolItems: PoolItem[] = poolRes?.items ?? [];
  const swipeCandidates = poolItems.filter((it) => it.state === 'pending' || it.state === 'new' || it.state === 'wanted' || !it.state);
  const currentSwipe = swipeCandidates[swipeIdx % Math.max(1, swipeCandidates.length)];

  const handleDecision = async (item: PoolItem, decision: 'wanted' | 'ignored' | 'skipped') => {
    try {
      await decidePoolItem(item.id, decision);
      pushToast(
        decision === 'wanted'
          ? `${item.number} 已标为想看 ★`
          : decision === 'ignored'
            ? `${item.number} 已忽略并记入永久墓碑`
            : `已跳过 ${item.number}`,
        decision === 'wanted' ? 'accent' : 'info',
      );
      setSwipeIdx((i) => i + 1);
      await refetchPool();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '审片操作失败', 'danger');
    }
  };

  // 键盘 Y / N / S 极速滑卡审片
  useEffect(() => {
    if (mode !== 'pool_swipe' || !currentSwipe) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      const k = e.key.toLowerCase();
      if (k === 'y') {
        e.preventDefault();
        void handleDecision(currentSwipe, 'wanted');
      } else if (k === 'n') {
        e.preventDefault();
        void handleDecision(currentSwipe, 'ignored');
      } else if (k === 's') {
        e.preventDefault();
        void handleDecision(currentSwipe, 'skipped');
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mode, currentSwipe]);

  const handleSniff = async (ck: string) => {
    try {
      const res = await sniffLinksForItem(ck, true);
      const links = (res.links || res.items || []).slice(0, 3);
      setSniffedMap((prev) => ({ ...prev, [ck]: links }));
      if (links.length === 0) {
        pushToast(`${ck} 暂未嗅探到可用磁力/ED2K 链接`, 'info');
      } else {
        pushToast(`已嗅探 ${ck} Top ${links.length} 优选链接`, 'accent');
      }
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '磁力嗅探失败', 'danger');
    }
  };

  const copyAllLinks = (links: Array<{ uri: string }>) => {
    const text = links.map((l) => l.uri).filter(Boolean).join('\n');
    if (!text) return;
    void navigator.clipboard?.writeText(text);
    pushToast(`已批量复制 ${links.length} 条磁力/ED2K 链接`, 'accent');
  };

  const follows = radarData?.follows ?? [];
  const radarItems = radarTab === 'noise' ? radarData?.noise_items ?? [] : radarData?.items ?? [];

  return (
    <div className="space-y-6">
      <AmbientBackdrop />

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">分来源订阅池 & 演员追更雷达</h1>
          <p className="text-xs text-[var(--text-faint)] mt-0.5">
            与正式片库物理隔离 · 实时碰撞库存亮出可洗版对比条 · 支持键盘 Y/N/S 极速滑卡审片与 Top 3 磁力/ED2K 一键复制
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 p-1 rounded-full glass-bar edge-light-subtle edge-light">
          <GlassCapsule size="sm" active={mode === 'pool_wall'} onClick={() => setMode('pool_wall')}>
            <Layers className="w-3.5 h-3.5" /> 订阅池卡片墙 ({poolRes?.total ?? poolItems.length})
          </GlassCapsule>
          <GlassCapsule size="sm" active={mode === 'pool_swipe'} onClick={() => setMode('pool_swipe')}>
            <Flame className="w-3.5 h-3.5" /> 极速滑卡 (Y/N/S)
          </GlassCapsule>
          <GlassCapsule size="sm" active={mode === 'tombstones'} onClick={() => setMode('tombstones')}>
            <ShieldAlert className="w-3.5 h-3.5" /> 墓碑台账
          </GlassCapsule>
          <GlassCapsule size="sm" active={mode === 'radar'} onClick={() => setMode('radar')}>
            <RadarIcon className="w-3.5 h-3.5" /> 演员发售雷达
          </GlassCapsule>
        </div>
      </div>

      {/* Mode 1: 分来源订阅池卡片墙 */}
      {mode === 'pool_wall' ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1.5">
              {CHANNEL_FILTERS.map((ch) => (
                <GlassCapsule key={ch.key || 'all'} size="sm" active={channel === ch.key} onClick={() => setChannel(ch.key)}>
                  {ch.label}
                </GlassCapsule>
              ))}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {[
                { key: '', label: '全部状态' },
                { key: 'pending', label: '待审' },
                { key: 'wanted', label: '已想看' },
              ].map((st) => (
                <GlassCapsule key={st.key || 'all'} size="sm" active={stateFilter === st.key} onClick={() => setStateFilter(st.key)}>
                  {st.label}
                </GlassCapsule>
              ))}
              <GlassCapsule size="sm" onClick={() => void refetchPool()}>
                <RefreshCw className="w-3.5 h-3.5" />
              </GlassCapsule>
            </div>
          </div>

          {/* 当前频道分池策略（人工审片 / 自动推送） */}
          {channel && poolChannels.find((c) => c.channel === channel) ? (
            (() => {
              const chObj = poolChannels.find((c) => c.channel === channel)!;
              const isAuto = chObj.dispatch_mode === 'auto_push';
              return (
                <div className="px-4 py-2.5 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="text-[var(--text-dim)]">
                    当前来源策略：<strong className="text-white">{chObj.name || chObj.channel}</strong> ·{' '}
                    {isAuto ? '命中优选规则自动推送' : '全部进入人工审片墙'}
                  </span>
                  <GlassCapsule
                    size="sm"
                    active={isAuto}
                    onClick={async () => {
                      const nextMode = isAuto ? 'manual_review' : 'auto_push';
                      await updatePoolChannel(chObj.channel, { dispatch_mode: nextMode });
                      pushToast(`已切换为「${nextMode === 'auto_push' ? '自动推送' : '人工审片'}」模式`, 'accent');
                      await refetchChannels();
                    }}
                  >
                    {isAuto ? '切换回人工审片' : '开启自动推送'}
                  </GlassCapsule>
                </div>
              );
            })()
          ) : null}

          {/* 多选批量审片条（batch-decide） */}
          {selectedIds.length > 0 ? (
            <div className="px-4 py-2.5 rounded-2xl bg-[rgba(var(--accent-rgb),0.16)] border border-[rgba(var(--ink-rgb),0.45)] flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-white">已勾选 {selectedIds.length} 条订阅项</span>
              <div className="flex flex-wrap items-center gap-1.5">
                <PrimaryCta size="sm" disabled={batchBusy} onClick={() => void handleBatchDecide('want')}>
                  批量标想看
                </PrimaryCta>
                <GlassCapsule size="sm" disabled={batchBusy} onClick={() => void handleBatchDecide('tombstone')}>
                  批量忽略入墓碑
                </GlassCapsule>
                <GlassCapsule size="sm" disabled={batchBusy} onClick={() => void handleBatchDecide('defer')}>
                  批量延后
                </GlassCapsule>
                <GlassCapsule size="sm" onClick={() => setSelectedIds([])}>
                  取消勾选
                </GlassCapsule>
              </div>
            </div>
          ) : null}

          {!poolLoading && poolItems.length === 0 ? (
            <EmptyGlassState
              icon={<Layers className="w-6 h-6" />}
              title="订阅池暂无待处理条目"
              desc="可使用油猴伴侣从 JavDB/JavBus 一键导入想看片单，或开启演员雷达自动发现新作"
              action={
                <PrimaryCta size="sm" onClick={() => setMode('radar')}>
                  前往演员发售雷达
                </PrimaryCta>
              }
            />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {poolItems.map((it) => {
                const links = sniffedMap[it.canonical_key] ?? it.links ?? [];
                return (
                  <div key={it.id} className="glass-card p-4 flex flex-col justify-between gap-3">
                    <div className="space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <input
                            type="checkbox"
                            checked={selectedIds.includes(it.id)}
                            onChange={() => toggleSelectPoolId(it.id)}
                            className="accent-[var(--accent)] cursor-pointer"
                            title="勾选参与批量审片"
                          />
                          <span className="px-2 py-0.5 rounded-full text-xs font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                            {it.number || it.canonical_key}
                          </span>
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/[0.07] text-[var(--text-dim)]">
                            {it.source_channel}
                          </span>
                        </div>
                        <span className="text-[11px] text-[var(--text-faint)]">{it.state}</span>
                      </div>

                      <div className="text-sm font-semibold text-white line-clamp-2">{it.title || it.number || it.canonical_key}</div>

                      {/* 命中低配库存时高亮可洗版升级对比条 */}
                      {it.upgrade_available ? (
                        <div className="p-2.5 rounded-xl bg-amber-500/15 border border-amber-400/35 text-[11px] text-amber-200 space-y-1">
                          <div className="font-semibold flex items-center gap-1">
                            <Sparkles className="w-3 h-3" /> 命中库存低配版本 · 建议洗版升级
                          </div>
                          {it.owned_marks?.length ? <MarkBadges marks={it.owned_marks} size="xs" /> : null}
                          {it.owned_summary ? <div className="text-[10px] opacity-85">{it.owned_summary}</div> : null}
                        </div>
                      ) : null}

                      {/* 磁力 / ED2K Top 3 */}
                      {links.length > 0 ? (
                        <div className="space-y-1 pt-1">
                          <div className="flex items-center justify-between text-[11px] text-[var(--ink)]">
                            <span>优选资源 Top {links.length}</span>
                            <button
                              type="button"
                              onClick={() => copyAllLinks(links)}
                              className="hover:underline cursor-pointer"
                            >
                              批量复制全部
                            </button>
                          </div>
                          {links.slice(0, 3).map((lk, idx) => (
                            <div key={idx} className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-black/35 text-[11px]">
                              <span className="truncate text-white/85">{lk.label || lk.kind || 'magnet'} {lk.size_text || ''}</span>
                              <button
                                type="button"
                                onClick={() => {
                                  void navigator.clipboard?.writeText(lk.uri);
                                  pushToast('已复制该条磁力/ED2K 链接', 'accent');
                                }}
                                className="text-[var(--ink)] hover:underline shrink-0 cursor-pointer inline-flex items-center gap-0.5"
                              >
                                <ClipboardCopy className="w-3 h-3" /> 复制
                              </button>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-1.5 pt-2 border-t border-[var(--stroke)]">
                      <div className="flex gap-1.5">
                        <PrimaryCta size="sm" onClick={() => void handleDecision(it, 'wanted')}>
                          想看
                        </PrimaryCta>
                        <GlassCapsule size="sm" onClick={() => void handleDecision(it, 'ignored')}>
                          忽略
                        </GlassCapsule>
                      </div>
                      <GlassCapsule size="sm" onClick={() => void handleSniff(it.canonical_key)}>
                        <Magnet className="w-3.5 h-3.5" /> 嗅探磁力
                      </GlassCapsule>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {/* Mode 2: 极速滑卡审片模式（键盘 Y / N / S） */}
      {mode === 'pool_swipe' ? (
        currentSwipe ? (
          <div className="max-w-xl mx-auto glass-card edge-light p-6 space-y-5 text-center">
            <div className="flex items-center justify-between text-xs text-[var(--text-dim)]">
              <span>极速滑卡审片 · 剩余 {swipeCandidates.length} 部</span>
              <span className="font-mono text-[var(--ink)]">快捷键：Y 想看 · N 墓碑 · S 跳过</span>
            </div>
            <div className="aspect-video rounded-2xl overflow-hidden bg-black/50 border border-[var(--stroke)] flex items-center justify-center">
              {currentSwipe.cover ? (
                <img src={transport.resolveMediaUrl(currentSwipe.cover)} alt={currentSwipe.number} className="w-full h-full object-cover" />
              ) : (
                <div className="text-3xl font-bold text-[var(--ink)] tracking-wider">{currentSwipe.number}</div>
              )}
            </div>
            <div className="space-y-1.5">
              <div className="text-xs font-bold text-[var(--ink)]">{currentSwipe.number} · {currentSwipe.source_channel}</div>
              <div className="text-lg font-bold text-white">{currentSwipe.title || currentSwipe.number}</div>
              {currentSwipe.upgrade_available ? (
                <div className="inline-flex items-center gap-1 px-3 py-1 rounded-full bg-amber-500/20 text-amber-200 text-xs">
                  <Sparkles className="w-3.5 h-3.5" /> 可洗版升级（库内已有低配版）
                </div>
              ) : null}
            </div>
            <div className="flex items-center justify-center gap-3 pt-2">
              <GlassCapsule size="lg" onClick={() => void handleDecision(currentSwipe, 'ignored')}>
                <ThumbsDown className="w-4 h-4 text-[var(--danger)]" /> N · 永久忽略
              </GlassCapsule>
              <GlassCapsule size="lg" onClick={() => void handleDecision(currentSwipe, 'skipped')}>
                S · 跳过
              </GlassCapsule>
              <PrimaryCta size="lg" onClick={() => void handleDecision(currentSwipe, 'wanted')}>
                <ThumbsUp className="w-4 h-4" /> Y · 加入想看
              </PrimaryCta>
            </div>
          </div>
        ) : (
          <EmptyGlassState icon={<CheckCircle2 className="w-6 h-6" />} title="所有待审卡片已处理完毕！" desc="订阅池清爽无积压" />
        )
      ) : null}

      {/* Mode 3: 永久墓碑台账 */}
      {mode === 'tombstones' ? (
        <div className="glass-card p-6 space-y-4">
          <SectionHeader title="永久墓碑台账" badge={`${tombstones.length} 条`} subtitle="曾忽略或退订的番号永久不反复打扰，随时可一键复活" />
          {tombstones.length === 0 ? (
            <EmptyGlassState title="墓碑台账为空" />
          ) : (
            <div className="space-y-2">
              {tombstones.map((t, i) => (
                <div key={String(t.canonical_key || i)} className="px-4 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between text-xs">
                  <div>
                    <span className="font-bold text-white">{String(t.canonical_key || t.number)}</span>
                    <span className="text-[var(--text-faint)] ml-2">{String(t.reason || '用户忽略')}</span>
                  </div>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      await restoreTombstone(String(t.canonical_key));
                      pushToast('已从墓碑复活该番号', 'accent');
                      await refetchTombstones();
                    }}
                  >
                    <RotateCcw className="w-3 h-3" /> 复活
                  </GlassCapsule>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : null}

      {/* Mode 4: 原版演员发售雷达 */}
      {mode === 'radar' ? (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1.5">
              {RADAR_TABS.map((t) => (
                <GlassCapsule key={t.key} size="sm" active={radarTab === t.key} onClick={() => setRadarTab(t.key)}>
                  {t.label}
                </GlassCapsule>
              ))}
            </div>
            <PrimaryCta
              size="sm"
              disabled={syncing || radarData?.syncing}
              onClick={async () => {
                setSyncing(true);
                try {
                  await triggerRadarSync();
                  pushToast('已触发演员发售雷达后台同步', 'accent');
                  await refetchRadar();
                } finally {
                  setSyncing(false);
                }
              }}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} /> 立即同步雷达
            </PrimaryCta>
          </div>

          {follows.length > 0 ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3.5">
              {follows.map((f) => {
                const pct = f.total_count > 0 ? Math.round((f.owned_count / f.total_count) * 100) : 0;
                const active = actorId === f.actor_id;
                return (
                  <div
                    key={f.actor_id}
                    onClick={() => setActorId(active ? 0 : f.actor_id)}
                    className={`group glass-card p-4 cursor-pointer space-y-2 relative ${
                      active ? '!border-[rgba(var(--ink-rgb),0.6)] !bg-[rgba(var(--accent-rgb),0.14)]' : ''
                    }`}
                  >
                    <button
                      type="button"
                      onClick={async (e) => {
                        e.stopPropagation();
                        await toggleRadarFollow(f.actor_id, false);
                        pushToast(`已取消追更：${f.actor_name}`, 'info');
                        await refetchRadar();
                      }}
                      className="opacity-0 group-hover:opacity-100 absolute top-2.5 right-2.5 p-1 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                    <div className="flex items-center justify-between text-sm font-bold text-white">
                      <span>{f.actor_name}</span>
                      <span className="text-xs text-[var(--ink)] tabular-nums">{pct}%</span>
                    </div>
                    <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                      <div className="h-full bg-[var(--accent)]" style={{ width: `${pct}%` }} />
                    </div>
                    <div className="text-[11px] text-[var(--text-dim)] tabular-nums">
                      已入库 {f.owned_count} / 总计 {f.total_count} · 缺 {f.missing_count} 部
                    </div>
                  </div>
                );
              })}
            </div>
          ) : null}

          {radarItems.length === 0 ? (
            <EmptyGlassState icon={<RadarIcon className="w-6 h-6" />} title="当前雷达分组暂无条目" desc="在演员详情页开启「追更雷达」即可自动追踪发售日历" />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
              {radarItems.map((it) => (
                <div key={`${it.actor_id}-${it.number}`} className="glass-card p-4 flex flex-col justify-between gap-2.5">
                  <div className="space-y-1">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-bold text-[var(--ink)]">{it.number}</span>
                      <span className="text-[var(--text-faint)]">{it.release_date || ''}</span>
                    </div>
                    <div className="text-sm font-semibold text-white line-clamp-2">{it.title}</div>
                    {it.noise_reason ? (
                      <div className="text-[11px] text-amber-300">降噪折叠：{it.noise_reason}</div>
                    ) : null}
                  </div>
                  <div className="flex items-center justify-between pt-2 border-t border-[var(--stroke)]">
                    {it.metadata_id ? (
                      <GlassCapsule size="sm" onClick={() => navigate(`/item/${it.metadata_id}`)}>
                        查看库内详情
                      </GlassCapsule>
                    ) : (
                      <GlassCapsule
                        size="sm"
                        onClick={async () => {
                          await setRadarItemState(it.number, it.actor_id, radarTab === 'noise' ? 'legit' : 'ignored');
                          pushToast(radarTab === 'noise' ? '已纠偏为正片' : '已忽略该条', 'accent');
                          await refetchRadar();
                        }}
                      >
                        {radarTab === 'noise' ? '纠偏为正片' : '忽略'}
                      </GlassCapsule>
                    )}
                    <span className="text-[11px] text-[var(--text-faint)]">{it.actor_name}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
};
