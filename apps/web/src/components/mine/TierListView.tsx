import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Check, History, RefreshCw, Sparkles, Trash2, Trophy } from 'lucide-react';
import {
  deleteTierSnapshotV1,
  fetchTierCurrentV1,
  fetchTierSnapshotsV1,
  generateTierV1,
  pickTierSnapshotV1,
} from '@/api/averaV1';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

const TIER_COLORS: Record<number, string> = {
  5: '#E04F5F',
  4: '#E89238',
  3: '#D9B63E',
  2: '#4BA874',
  1: '#6D7A91',
  0: '#424756',
};

const KIND_OPTIONS = [
  { key: 'film', label: '影片' },
  { key: 'actor', label: '演员' },
  { key: 'director', label: '导演' },
  { key: 'studio', label: '片商' },
  { key: 'tag', label: '标签' },
  { key: 'series', label: '系列' },
];

const RANGE_OPTIONS = [
  { days: 0, label: '全部时间' },
  { days: 30, label: '近 30 天' },
  { days: 90, label: '近 90 天' },
  { days: 365, label: '近一年' },
];

export const TierListView: React.FC = () => {
  const navigate = useNavigate();
  const { pushToast } = useApp();

  const [kind, setKind] = useState('film');
  const [ratedDays, setRatedDays] = useState(0);
  const [favoriteOnly, setFavoriteOnly] = useState(false);
  const [includeUnrated, setIncludeUnrated] = useState(false);
  const [customTitle, setCustomTitle] = useState('');
  const [busy, setBusy] = useState(false);

  const { data: currentRes, refetch: refetchCurrent } = useQuery({
    queryKey: ['v1-tier-current'],
    queryFn: fetchTierCurrentV1,
    enabled: !transport.isDemoMode(),
  });

  const { data: snapshots = [], refetch: refetchSnaps } = useQuery({
    queryKey: ['v1-tier-snapshots'],
    queryFn: () => fetchTierSnapshotsV1(20),
    enabled: !transport.isDemoMode(),
  });

  const current = currentRes?.data;
  const tiers = current?.tiers || [];

  const handleGenerate = async () => {
    setBusy(true);
    try {
      const res = await generateTierV1({
        kinds: [kind],
        rated_days: ratedDays,
        favorite_only: favoriteOnly,
        include_unrated: includeUnrated,
        title: customTitle.trim() || undefined,
      });
      if (res.data?.id) {
        await pickTierSnapshotV1(res.data.id);
      }
      setCustomTitle('');
      pushToast('已生成并切换为最新座次天梯榜', 'accent');
      await Promise.all([refetchCurrent(), refetchSnaps()]);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '生成天梯榜失败', 'danger');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. 条件配置 + 一键生成（对照鸿蒙 TierPage 顶部配置段） */}
      <div className="glass-card p-5 space-y-4">
        <SectionHeader
          title="从夯到拉 · 个人座次天梯榜"
          subtitle="按你的真实评分自动分档（夯 / 顶级 / 人上人 / NPC / 拉完了），支持多维度定制与历史快照"
        />
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-[var(--text-dim)]">对象：</span>
          {KIND_OPTIONS.map((k) => (
            <GlassCapsule key={k.key} size="sm" active={kind === k.key} onClick={() => setKind(k.key)}>
              {k.label}
            </GlassCapsule>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-[var(--text-dim)]">范围：</span>
          {RANGE_OPTIONS.map((r) => (
            <GlassCapsule key={r.days} size="sm" active={ratedDays === r.days} onClick={() => setRatedDays(r.days)}>
              {r.label}
            </GlassCapsule>
          ))}
          <GlassCapsule size="sm" active={favoriteOnly} onClick={() => setFavoriteOnly((v) => !v)}>
            仅看收藏
          </GlassCapsule>
          <GlassCapsule size="sm" active={includeUnrated} onClick={() => setIncludeUnrated((v) => !v)}>
            包含未评分
          </GlassCapsule>
        </div>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <input
            value={customTitle}
            onChange={(e) => setCustomTitle(e.target.value)}
            placeholder="自定义榜单标题（留空由系统自动起名）…"
            className="flex-1 min-w-[200px] px-3.5 py-2 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white"
          />
          <PrimaryCta size="sm" disabled={busy || transport.isDemoMode()} onClick={() => void handleGenerate()}>
            <RefreshCw className={`w-3.5 h-3.5 ${busy ? 'animate-spin' : ''}`} />
            {busy ? '排座中…' : '生成天梯图'}
          </PrimaryCta>
        </div>
      </div>

      {/* 2. 当前展示的天梯图 */}
      {!current || tiers.length === 0 || (current.total || 0) === 0 ? (
        <EmptyGlassState
          icon={<Trophy className="w-6 h-6" />}
          title="还没有生成座次榜"
          desc={currentRes?.reason || '给几部影片或演员打星后，点上方「生成天梯图」即可排座'}
        />
      ) : (
        <div className="glass-card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-base font-bold text-white flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-[var(--gold)]" /> {current.title}
              </div>
              <div className="text-xs text-[var(--text-dim)] mt-0.5">
                {current.summary} · 共 {current.total} 项 · {String(current.created_at || '').slice(0, 16).replace('T', ' ')}
              </div>
            </div>
          </div>

          <div className="space-y-2.5">
            {tiers.map((slot) => {
              const bg = TIER_COLORS[slot.score] || '#6D7A91';
              return (
                <div key={slot.score} className="rounded-2xl overflow-hidden border border-[var(--stroke)] bg-black/25 flex flex-col sm:flex-row">
                  <div
                    className="sm:w-28 px-4 py-4 flex sm:flex-col items-center justify-center text-center font-bold shrink-0 gap-1.5"
                    style={{ backgroundColor: `${bg}44`, borderRight: `1px solid ${bg}55` }}
                  >
                    <span className="text-base text-white">{slot.title}</span>
                    <span className="text-[11px] text-white/80 tabular-nums">
                      {slot.score > 0 ? `${'★'.repeat(slot.score)}` : '未评'}
                    </span>
                  </div>
                  <div className="flex-1 p-3 flex flex-wrap gap-2.5 items-center min-h-[88px]">
                    {slot.items.length === 0 ? (
                      <span className="text-xs text-[var(--text-faint)] px-2">暂无条目</span>
                    ) : (
                      slot.items.map((entry) => (
                        <button
                          key={`${entry.kind}-${entry.id}-${entry.name}`}
                          type="button"
                          onClick={() => {
                            if (entry.kind === 'film') navigate(`/item/${entry.id}`);
                            else if (entry.kind === 'actor') navigate(`/library?facetKind=actor&facetName=${encodeURIComponent(entry.name)}`);
                            else navigate(`/library?facetKind=${entry.kind}&facetName=${encodeURIComponent(entry.name)}`);
                          }}
                          className="group w-20 text-left cursor-pointer"
                        >
                          <div className="aspect-[116/164] rounded-lg overflow-hidden border border-[var(--stroke)] group-hover:border-[var(--ink)] bg-black/50 flex items-center justify-center">
                            {entry.image ? (
                              <img
                                src={transport.resolveMediaUrl(entry.image)}
                                alt={entry.number || entry.name}
                                className="w-full h-full object-cover"
                              />
                            ) : (
                              <span className="text-xs font-bold text-[var(--ink)] px-1 text-center line-clamp-3">
                                {entry.name}
                              </span>
                            )}
                          </div>
                          <div className="text-[10px] font-semibold text-white/90 truncate mt-1 tabular-nums">
                            {entry.number || entry.name}
                          </div>
                        </button>
                      ))
                    )}
                    {(slot.more || 0) > 0 ? (
                      <span className="px-2.5 py-1 rounded-full bg-white/[0.06] text-[11px] text-[var(--text-dim)]">
                        +{slot.more} 项
                      </span>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 3. 历史生成快照（切换展示 / 删除） */}
      {snapshots.length > 0 ? (
        <div className="glass-card p-5 space-y-3">
          <SectionHeader title="历史天梯快照" badge={`${snapshots.length} 张`} subtitle="可随时回看、设为当前展示或清理旧记录" />
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {snapshots.map((snap) => (
              <div
                key={snap.id}
                className={[
                  'p-3.5 rounded-2xl border flex items-center justify-between gap-3 text-xs',
                  snap.picked
                    ? 'bg-[rgba(var(--accent-rgb),0.14)] border-[rgba(var(--ink-rgb),0.5)]'
                    : 'bg-white/[0.03] border-[var(--stroke)]',
                ].join(' ')}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <div className="flex -space-x-2 shrink-0">
                    {(snap.thumbs || []).slice(0, 3).map((th, i) => (
                      <img
                        key={`${th}-${i}`}
                        src={transport.resolveMediaUrl(th)}
                        alt=""
                        className="w-8 h-11 rounded object-cover border border-black/60"
                      />
                    ))}
                    {(!snap.thumbs || snap.thumbs.length === 0) ? (
                      <div className="w-8 h-11 rounded bg-white/[0.06] flex items-center justify-center">
                        <History className="w-3.5 h-3.5 text-[var(--text-faint)]" />
                      </div>
                    ) : null}
                  </div>
                  <div className="min-w-0">
                    <div className="font-bold text-white truncate">{snap.title}</div>
                    <div className="text-[11px] text-[var(--text-dim)] truncate">{snap.summary}</div>
                    <div className="text-[10px] text-[var(--text-faint)] tabular-nums">
                      {String(snap.created_at || '').slice(0, 16).replace('T', ' ')}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {snap.picked ? (
                    <span className="px-2 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[11px] flex items-center gap-1">
                      <Check className="w-3 h-3" /> 展示中
                    </span>
                  ) : (
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        await pickTierSnapshotV1(snap.id);
                        pushToast(`已切换展示「${snap.title}」`, 'accent');
                        await Promise.all([refetchCurrent(), refetchSnaps()]);
                      }}
                    >
                      设为展示
                    </GlassCapsule>
                  )}
                  <button
                    type="button"
                    title="删除快照"
                    onClick={async () => {
                      await deleteTierSnapshotV1(snap.id);
                      pushToast('已删除该历史快照', 'info');
                      await Promise.all([refetchCurrent(), refetchSnaps()]);
                    }}
                    className="p-1.5 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
};
