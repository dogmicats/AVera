import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Camera, Check, Copy, Layers, Sparkles, UserRound, X } from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  claimCreatorSuggestionV1,
  cropCreatorAvatarV1,
  dismissCreatorSuggestionV1,
  fetchCreatorDetailV1,
  fetchCreatorSuggestionsV1,
  fetchCreatorsV1,
  fetchDedupCandidatesV1,
  resolveDedupCandidateV1,
  unlinkCreatorWorkV1,
  type CreatorV1,
} from '@/api/averaV1';
import {
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

interface CreatorWallViewProps {
  creatorKind: 'cn_selfie' | 'western_performer' | 'creators';
  searchQuery: string;
  isAdmin: boolean;
}

export const CreatorWallView: React.FC<CreatorWallViewProps> = ({
  creatorKind,
  searchQuery,
  isAdmin,
}) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useApp();

  const [sort, setSort] = useState<'count_desc' | 'name_asc' | 'recent'>('count_desc');
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [showDedup, setShowDedup] = useState(false);
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [busyKey, setBusyKey] = useState('');

  const { data: listResp, isLoading } = useQuery({
    queryKey: ['v1-creators-wall', creatorKind, searchQuery.trim(), sort],
    queryFn: () =>
      fetchCreatorsV1({
        creator_kind: creatorKind,
        q: searchQuery.trim() || undefined,
        sort,
        limit: 120,
        offset: 0,
      }),
  });

  const { data: detailResp, isLoading: detailLoading } = useQuery({
    queryKey: ['v1-creator-detail', selectedId],
    queryFn: () => fetchCreatorDetailV1(selectedId!),
    enabled: selectedId !== null,
  });

  const { data: suggestionsResp } = useQuery({
    queryKey: ['v1-creator-suggestions'],
    queryFn: () => fetchCreatorSuggestionsV1(16),
    enabled: isAdmin && selectedId === null && creatorKind === 'cn_selfie',
  });

  const { data: dedupResp, refetch: refetchDedup } = useQuery({
    queryKey: ['v1-dedup-candidates', showDedup],
    queryFn: () => fetchDedupCandidatesV1('open', 40),
    enabled: isAdmin && (showDedup || creatorKind === 'cn_selfie'),
  });

  const creators = listResp?.items ?? [];
  const totalCreators = listResp?.total ?? creators.length;
  const suggestions = suggestionsResp?.items ?? [];
  const dedupItems = dedupResp?.items ?? [];
  const dedupTotal = dedupResp?.total ?? dedupItems.length;

  const invalidateAll = () => {
    void qc.invalidateQueries({ queryKey: ['v1-creators-wall'] });
    void qc.invalidateQueries({ queryKey: ['v1-creator-detail'] });
    void qc.invalidateQueries({ queryKey: ['v1-creator-suggestions'] });
    void qc.invalidateQueries({ queryKey: ['v1-dedup-candidates'] });
  };

  // Sub-view B: Drilled-down creator works
  if (selectedId !== null) {
    const cr = detailResp?.creator;
    const works = detailResp?.works ?? [];
    const avatarSrc = cr?.avatar_url || cr?.preview_posters?.[0] || '';
    return (
      <div className="space-y-4">
        <div className="glass-card p-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <GlassCapsule size="sm" onClick={() => setSelectedId(null)}>
              <ArrowLeft className="w-3.5 h-3.5" /> 返回列表
            </GlassCapsule>
            <div className="w-11 h-11 rounded-full overflow-hidden border border-[var(--stroke-hi)] bg-white/[0.06] shrink-0 flex items-center justify-center">
              {avatarSrc ? (
                <img
                  src={transport.resolveMediaUrl(avatarSrc)}
                  alt={cr?.name || ''}
                  className="w-full h-full object-cover"
                />
              ) : (
                <UserRound className="w-5 h-5 text-[var(--text-dim)]" />
              )}
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="text-base font-bold text-white truncate">{cr?.name || '加载中…'}</h2>
                <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums shrink-0">
                  {cr?.item_count ?? works.length} 部作品
                </span>
              </div>
              {cr?.platform ? (
                <div className="text-[11px] text-[var(--text-dim)]">{cr.platform}</div>
              ) : null}
            </div>
          </div>
          {isAdmin && cr ? (
            <div className="flex flex-wrap items-center gap-2">
              <GlassCapsule
                size="sm"
                disabled={busyKey === `crop-${cr.id}`}
                onClick={async () => {
                  setBusyKey(`crop-${cr.id}`);
                  try {
                    await cropCreatorAvatarV1(cr.id);
                    pushToast(`已为「${cr.name}」重新裁切头像`, 'accent');
                    invalidateAll();
                  } catch {
                    pushToast('重裁头像失败，请确认存在本地清晰帧', 'danger');
                  } finally {
                    setBusyKey('');
                  }
                }}
              >
                <Camera className="w-3.5 h-3.5" /> 重裁头像
              </GlassCapsule>
              {cr.open_duplicates > 0 ? (
                <GlassCapsule
                  size="sm"
                  active={showDedup}
                  onClick={() => {
                    setSelectedId(null);
                    setShowDedup(true);
                  }}
                >
                  <Copy className="w-3.5 h-3.5 text-[var(--gold)]" /> 查重 ({cr.open_duplicates})
                </GlassCapsule>
              ) : null}
            </div>
          ) : null}
        </div>

        {detailLoading ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-video rounded-2xl" />
            ))}
          </div>
        ) : works.length === 0 ? (
          <EmptyGlassState title="该创作者名下暂无可见作品" desc="可能已被移出或不在当前权限范围内。" />
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {works.map((w) => {
              const thumb = w.fanart || w.poster || '';
              return (
                <div
                  key={w.id}
                  onClick={() => navigate(`/item/${w.id}`)}
                  className="group glass-card overflow-hidden cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
                >
                  <div className="relative aspect-video bg-black/50 overflow-hidden">
                    {thumb ? (
                      <img
                        src={transport.resolveMediaUrl(thumb)}
                        alt={w.title || w.number}
                        loading="lazy"
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-xs text-[var(--text-faint)]">
                        暂无封面
                      </div>
                    )}
                    {isAdmin ? (
                      <button
                        type="button"
                        title="移出该创作者名下"
                        onClick={async (e) => {
                          e.stopPropagation();
                          setBusyKey(`unlink-${w.id}`);
                          try {
                            await unlinkCreatorWorkV1(selectedId, w.id);
                            pushToast('已从该创作者档案移出', 'info');
                            invalidateAll();
                          } finally {
                            setBusyKey('');
                          }
                        }}
                        className="absolute top-2 right-2 w-7 h-7 rounded-full bg-black/65 text-white/80 hover:text-white opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center cursor-pointer"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    ) : null}
                  </div>
                  <div className="p-3 space-y-1">
                    <div className="text-xs font-semibold text-white line-clamp-2 leading-snug">
                      {w.title || w.number}
                    </div>
                    <div className="text-[11px] text-[var(--text-dim)] flex items-center justify-between gap-2 tabular-nums">
                      <span>{w.release || w.release_date || '—'}</span>
                      {w.studio ? <span className="truncate">{w.studio}</span> : null}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    );
  }

  // Sub-view A: Creator avatar wall + optional inline dedup & suggestions
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[var(--text-dim)] tabular-nums">
            共 {totalCreators} 位{creatorKind === 'western_performer' ? '欧美演员/厂牌' : '网黄 / 创作者'}
          </span>
          <div className="flex items-center gap-1">
            {(
              [
                ['count_desc', '按作品数'],
                ['recent', '最近更新'],
                ['name_asc', '按名称'],
              ] as const
            ).map(([k, lbl]) => (
              <GlassCapsule key={k} size="sm" active={sort === k} onClick={() => setSort(k)}>
                {lbl}
              </GlassCapsule>
            ))}
          </div>
        </div>
        {isAdmin ? (
          <div className="flex flex-wrap items-center gap-2">
            {suggestions.length > 0 ? (
              <GlassCapsule
                size="sm"
                active={showSuggestions}
                onClick={() => setShowSuggestions((v) => !v)}
              >
                <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 待归集 ({suggestions.length})
              </GlassCapsule>
            ) : null}
            <GlassCapsule
              size="sm"
              active={showDedup}
              onClick={() => setShowDedup((v) => !v)}
            >
              <Layers className="w-3.5 h-3.5 text-[var(--gold)]" /> 视觉查重
              {dedupTotal > 0 ? (
                <span className="ml-1 px-1.5 py-0.2 rounded-full text-[10px] font-bold bg-[var(--accent)] text-[var(--on-accent)] tabular-nums">
                  {dedupTotal}
                </span>
              ) : null}
            </GlassCapsule>
          </div>
        ) : null}
      </div>

      {/* Collapsible unclaimed creator suggestions */}
      {isAdmin && showSuggestions && suggestions.length > 0 ? (
        <div className="glass-card p-4 space-y-2.5 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-white">高置信待归集创作者（一键建卡，以后自动归拢）</span>
            <button
              type="button"
              onClick={() => setShowSuggestions(false)}
              className="text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              收起
            </button>
          </div>
          <div className="flex flex-wrap gap-2">
            {suggestions.map((sg) => (
              <div
                key={sg.name}
                className="inline-flex items-center gap-1.5 pl-3 pr-1.5 py-1 rounded-full bg-white/[0.05] border border-[var(--stroke)]"
              >
                <span className="font-medium text-white">{sg.name}</span>
                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{sg.count} 部</span>
                <button
                  type="button"
                  disabled={busyKey === `claim-${sg.name}`}
                  onClick={async () => {
                    setBusyKey(`claim-${sg.name}`);
                    try {
                      await claimCreatorSuggestionV1(sg.name, sg);
                      pushToast(`已归拢「${sg.name}」`, 'accent');
                      invalidateAll();
                    } finally {
                      setBusyKey('');
                    }
                  }}
                  className="px-2 py-0.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-semibold cursor-pointer"
                >
                  建卡
                </button>
                <button
                  type="button"
                  title="忽略并拉黑"
                  disabled={busyKey === `dismiss-${sg.name}`}
                  onClick={async () => {
                    setBusyKey(`dismiss-${sg.name}`);
                    try {
                      await dismissCreatorSuggestionV1(sg.name);
                      invalidateAll();
                    } finally {
                      setBusyKey('');
                    }
                  }}
                  className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
                >
                  <X className="w-3 h-3" />
                </button>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* Inline visual dedup side-by-side drawer */}
      {isAdmin && showDedup ? (
        <div className="glass-card p-4 space-y-3 text-xs border-[rgba(var(--ink-rgb),0.45)]">
          <div className="flex items-center justify-between gap-2">
            <div>
              <div className="font-semibold text-white">视觉指纹查重（跨改名 / 跨重编码 / 跨水印）</div>
              <div className="text-[11px] text-[var(--text-dim)]">
                合并仅折叠为同影片多版本，绝不删除你的原始视频文件。
              </div>
            </div>
            <GlassCapsule size="sm" onClick={() => setShowDedup(false)}>
              关闭查重
            </GlassCapsule>
          </div>
          {dedupItems.length === 0 ? (
            <div className="py-6 text-center text-[var(--text-dim)]">当前没有待处理的视觉重复视频。</div>
          ) : (
            <div className="space-y-3 max-h-[520px] overflow-y-auto pr-1">
              {dedupItems.slice(0, 15).map((cand) => (
                <div
                  key={cand.id}
                  className="p-3 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] font-semibold tabular-nums">
                      相似度 {Math.round(cand.confidence)}%
                    </span>
                    <div className="flex flex-wrap gap-1.5">
                      <PrimaryCta
                        size="sm"
                        disabled={busyKey === `dedup-${cand.id}`}
                        onClick={async () => {
                          setBusyKey(`dedup-${cand.id}`);
                          try {
                            await resolveDedupCandidateV1(cand.id, 'merge_keep_a');
                            pushToast('已合并并保留左版为主版本', 'accent');
                            await refetchDedup();
                            invalidateAll();
                          } finally {
                            setBusyKey('');
                          }
                        }}
                      >
                        <Check className="w-3 h-3" /> 留左合并
                      </PrimaryCta>
                      <GlassCapsule
                        size="sm"
                        disabled={busyKey === `dedup-${cand.id}`}
                        onClick={async () => {
                          setBusyKey(`dedup-${cand.id}`);
                          try {
                            await resolveDedupCandidateV1(cand.id, 'merge_keep_b');
                            pushToast('已合并并保留右版为主版本', 'accent');
                            await refetchDedup();
                            invalidateAll();
                          } finally {
                            setBusyKey('');
                          }
                        }}
                      >
                        留右合并
                      </GlassCapsule>
                      <GlassCapsule
                        size="sm"
                        disabled={busyKey === `dedup-${cand.id}`}
                        onClick={async () => {
                          setBusyKey(`dedup-${cand.id}`);
                          try {
                            await resolveDedupCandidateV1(cand.id, 'dismiss');
                            await refetchDedup();
                            invalidateAll();
                          } finally {
                            setBusyKey('');
                          }
                        }}
                      >
                        不是同一段
                      </GlassCapsule>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {[cand.side_a, cand.side_b].map((side, idx) => (
                      <div key={idx} className="space-y-1.5">
                        <div className="text-white font-medium truncate" title={side.title}>
                          {idx === 0 ? '左版：' : '右版：'}
                          {side.title || '未命名'}
                        </div>
                        {side.quality_label ? (
                          <div className="text-[11px] text-[var(--text-dim)]">{side.quality_label}</div>
                        ) : null}
                        <div className="grid grid-cols-2 gap-1.5">
                          {(side.preview_frames ?? []).slice(0, 2).map((fr, fi) => (
                            <img
                              key={fi}
                              src={transport.resolveMediaUrl(fr)}
                              alt=""
                              loading="lazy"
                              className="w-full aspect-video object-cover rounded-lg bg-black/50"
                            />
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : null}

      {/* Creator avatar card grid */}
      {isLoading ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {Array.from({ length: 12 }).map((_, i) => (
            <SkeletonBlock key={i} className="aspect-[4/5] rounded-2xl" />
          ))}
        </div>
      ) : creators.length === 0 ? (
        <EmptyGlassState
          title={searchQuery.trim() ? '没有找到匹配的创作者' : '还没有归集到创作者档案'}
          desc="可切换到「全部视频」浏览，或在扫描本地目录后自动归集创作者。"
        />
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {creators.map((c: CreatorV1) => {
            const img = c.avatar_url || c.preview_posters?.[0] || '';
            return (
              <div
                key={c.id}
                onClick={() => setSelectedId(c.id)}
                className="group glass-card p-3.5 flex flex-col items-center text-center gap-2.5 cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
              >
                <div className="relative w-24 h-24 rounded-full overflow-hidden border-2 border-[var(--stroke-hi)] group-hover:border-[var(--accent)] bg-white/[0.06] transition-colors shrink-0">
                  {img ? (
                    <img
                      src={transport.resolveMediaUrl(img)}
                      alt={c.name}
                      loading="lazy"
                      className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                    />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center text-xl font-bold text-[var(--ink)]">
                      {c.name.slice(0, 1).toUpperCase()}
                    </div>
                  )}
                </div>
                <div className="min-w-0 w-full space-y-1">
                  <div className="text-sm font-semibold text-white truncate" title={c.name}>
                    {c.name}
                  </div>
                  <div className="flex flex-wrap items-center justify-center gap-1.5 text-[11px]">
                    <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                      {c.item_count} 部
                    </span>
                    {c.open_duplicates > 0 ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-amber-500/20 text-[var(--gold)] tabular-nums">
                        {c.open_duplicates} 重复
                      </span>
                    ) : null}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
