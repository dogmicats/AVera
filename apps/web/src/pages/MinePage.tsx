import React, { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BarChart3,
  Bookmark,
  Cast,
  Clock,
  Flame,
  FolderHeart,
  Heart,
  History,
  Image as ImageIcon,
  Info,
  MessageSquare,
  Palette,
  Play,
  Plus,
  Sparkles,
  Tag,
  Trash2,
  Trophy,
  Users,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatMs, formatTime } from '@/adapters/player';
import {
  createCollection,
  deleteCollection,
  fetchActors,
  fetchCollections,
  fetchFacets,
  fetchFavorites,
  fetchHighlightPicks,
  fetchHistory,
  fetchStatsCalendar,
  fetchStatsOverview,
  fetchTaste,
  fetchWatchLater,
  setDailyPreset,
} from '@/api/client';
import {
  createMomentPlaylist,
  createSmartCollection,
  fetchAllAnnotations,
  fetchCastTokens,
  fetchLikedStills,
  fetchMomentPlaylists,
  fetchMyComments,
  fetchSmartCollections,
  fetchUpdateManifest,
  revokeCastToken,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import { AppearancePrefsPanel } from '@/components/settings/AppearancePrefsPanel';
import { AccountSelfServicePanel } from '@/components/settings/AccountSelfServicePanel';
import { StatsAndReportView } from '@/components/mine/StatsAndReportView';
import { TierListView } from '@/components/mine/TierListView';
import { LIKED_SHORTS_META_KEY, type LikedShortRecord } from '@/pages/ShortsPage';

type MineTab =
  | 'favorites'
  | 'watch_later'
  | 'history'
  | 'collections'
  | 'assets'
  | 'taste'
  | 'tier'
  | 'stats'
  | 'appearance';

type FavSubTab = 'movies' | 'stills' | 'actors' | 'tag' | 'series' | 'director';

export const MinePage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { pushToast, openLightbox } = useApp();

  const [tab, setTab] = useState<MineTab>(() => (searchParams.get('tab') as MineTab) || 'favorites');
  React.useEffect(() => {
    const qTab = (searchParams.get('tab') as MineTab | null) || 'favorites';
    if (qTab !== tab) setTab(qTab);
  }, [searchParams, tab]);
  const rawFavSub = searchParams.get('sub') as FavSubTab | null;
  const favSub: FavSubTab =
    rawFavSub && (['movies', 'stills', 'actors', 'tag', 'series', 'director'] as const).includes(rawFavSub)
      ? rawFavSub
      : 'movies';
  const setFavSub = (nextSub: FavSubTab) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', 'favorites');
    if (nextSub === 'movies') next.delete('sub');
    else next.set('sub', nextSub);
    setSearchParams(next);
  };
  const [likedShorts, setLikedShorts] = useState<LikedShortRecord[]>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem(LIKED_SHORTS_META_KEY) || '[]');
      return Array.isArray(raw) ? (raw as LikedShortRecord[]) : [];
    } catch {
      return [];
    }
  });

  const [newColName, setNewColName] = useState('');
  const [smartName, setSmartName] = useState('');
  const [smartMinRating, setSmartMinRating] = useState(4);
  const [smartMark, setSmartMark] = useState('中字');
  const [momentName, setMomentName] = useState('');

  const { data: favorites = [] } = useQuery({ queryKey: ['favorites'], queryFn: fetchFavorites });
  const { data: likedStills = [] } = useQuery({
    queryKey: ['v1-liked-stills'],
    queryFn: fetchLikedStills,
    enabled: tab === 'favorites' && favSub === 'stills' && !transport.isDemoMode(),
  });
  const { data: favActorsRes } = useQuery({
    queryKey: ['fav-actors'],
    queryFn: () => fetchActors({ favorite: true, limit: 80 }),
    enabled: tab === 'favorites' && favSub === 'actors',
  });
  const { data: favFacets = [] } = useQuery({
    queryKey: ['fav-facets', favSub],
    queryFn: () => fetchFacets(favSub, ''),
    enabled: tab === 'favorites' && (favSub === 'tag' || favSub === 'series' || favSub === 'director'),
  });

  const { data: watchLater = [] } = useQuery({ queryKey: ['watch-later'], queryFn: fetchWatchLater });
  const { data: history = [] } = useQuery({ queryKey: ['history'], queryFn: fetchHistory });
  const { data: collections = [], refetch: refetchCols } = useQuery({ queryKey: ['collections'], queryFn: fetchCollections });
  const { data: smartCols = [], refetch: refetchSmart } = useQuery({
    queryKey: ['v1-smart-cols'],
    queryFn: fetchSmartCollections,
    enabled: tab === 'collections' && !transport.isDemoMode(),
  });
  const { data: momentLists = [], refetch: refetchMoments } = useQuery({
    queryKey: ['v1-moment-lists'],
    queryFn: fetchMomentPlaylists,
    enabled: tab === 'collections' && !transport.isDemoMode(),
  });

  const { data: myAnns = [] } = useQuery({
    queryKey: ['v1-my-anns'],
    queryFn: fetchAllAnnotations,
    enabled: tab === 'assets' && !transport.isDemoMode(),
  });
  const { data: myPicks = [] } = useQuery({
    queryKey: ['highlight-picks'],
    queryFn: fetchHighlightPicks,
    enabled: tab === 'assets',
  });
  const { data: myComments = [] } = useQuery({
    queryKey: ['v1-my-comments'],
    queryFn: fetchMyComments,
    enabled: tab === 'assets' && !transport.isDemoMode(),
  });

  const { data: taste } = useQuery({ queryKey: ['taste'], queryFn: fetchTaste });
  const { data: stats } = useQuery({ queryKey: ['stats-overview'], queryFn: fetchStatsOverview });
  const { data: calendar = [] } = useQuery({ queryKey: ['stats-calendar'], queryFn: fetchStatsCalendar });
  const { data: castTokens = [], refetch: refetchCast } = useQuery({
    queryKey: ['v1-cast-tokens'],
    queryFn: fetchCastTokens,
    enabled: tab === 'appearance' && !transport.isDemoMode(),
  });
  const { data: updateManifest, refetch: refetchUpdate, isFetching: checkingUpdate } = useQuery({
    queryKey: ['v1-update-manifest'],
    queryFn: fetchUpdateManifest,
    enabled: tab === 'appearance' && !transport.isDemoMode(),
  });

  const switchTab = (next: MineTab) => {
    setTab(next);
    setSearchParams({ tab: next });
  };

  return (
    <div className="space-y-7">
      <AmbientBackdrop />

      {/* 顶部个人观影资产总览卡 */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3.5">
        {[
          { label: '我的收藏', value: stats?.favorites ?? favorites.length, sub: '影片 / 剧照 / 演员 / 分类' },
          { label: '累计观看', value: stats?.history ?? history.length, sub: `看完 ${stats?.finished ?? 0} 部` },
          { label: '片库总量', value: stats?.library_items ?? '—', sub: '已收录影片' },
          {
            label: '观影时长',
            value: stats?.total_hours ? `${stats.total_hours.toFixed(0)}h` : '—',
            sub: stats?.active_days ? `活跃 ${stats.active_days} 天` : '持续累积中',
          },
        ].map((card) => (
          <div key={card.label} className="glass-card p-4">
            <div className="text-xs text-[var(--text-dim)]">{card.label}</div>
            <div className="text-2xl font-bold text-white mt-1 tabular-nums">{card.value}</div>
            <div className="text-[11px] text-[var(--ink)] mt-0.5">{card.sub}</div>
          </div>
        ))}
      </div>

      {/* 主分段切换栏 */}
      <div className="flex flex-wrap items-center gap-1.5 p-1.5 rounded-3xl glass-bar edge-light-subtle edge-light w-fit">
        <GlassCapsule size="sm" active={tab === 'favorites'} onClick={() => switchTab('favorites')}>
          <Heart className="w-3.5 h-3.5" /> 六类收藏
        </GlassCapsule>
        <GlassCapsule size="sm" active={tab === 'watch_later'} onClick={() => switchTab('watch_later')}>
          <Clock className="w-3.5 h-3.5" /> 稍后再看 ({watchLater.length})
        </GlassCapsule>
        <GlassCapsule size="sm" active={tab === 'history'} onClick={() => switchTab('history')}>
          <History className="w-3.5 h-3.5" /> 观看记录 ({history.length})
        </GlassCapsule>
        <GlassCapsule size="sm" active={tab === 'collections'} onClick={() => switchTab('collections')}>
          <FolderHeart className="w-3.5 h-3.5" /> 片单与片段精选
        </GlassCapsule>
        <GlassCapsule size="sm" active={tab === 'assets'} onClick={() => switchTab('assets')}>
          <Bookmark className="w-3.5 h-3.5" /> 亮点 / 截帧 / 影评 / 赞过刷一刷
        </GlassCapsule>
        <GlassCapsule size="sm" active={tab === 'taste'} onClick={() => switchTab('taste')}>
          <Sparkles className="w-3.5 h-3.5" /> 双维口味
        </GlassCapsule>
        <GlassCapsule size="sm" active={tab === 'tier'} onClick={() => switchTab('tier')}>
          <Trophy className="w-3.5 h-3.5" /> 天梯榜
        </GlassCapsule>
        <GlassCapsule size="sm" active={tab === 'stats'} onClick={() => switchTab('stats')}>
          <BarChart3 className="w-3.5 h-3.5" /> 14 项统计与年报
        </GlassCapsule>
        <GlassCapsule size="sm" active={tab === 'appearance'} onClick={() => switchTab('appearance')}>
          <Palette className="w-3.5 h-3.5" /> 外观与标题模板
        </GlassCapsule>
      </div>

      {/* 1. 六类收藏（影片 / 剧照 / 演员 / 导演 / 标签 / 系列） */}
      {tab === 'favorites' ? (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-1.5">
            {([
              ['movies', '收藏影片', Heart],
              ['stills', '收藏剧照', ImageIcon],
              ['actors', '收藏演员', Users],
              ['tag', '收藏标签', Tag],
              ['series', '收藏系列', FolderHeart],
              ['director', '收藏导演', Sparkles],
            ] as const).map(([k, lbl, Icon]) => (
              <GlassCapsule key={k} size="sm" active={favSub === k} onClick={() => setFavSub(k)}>
                <Icon className="w-3.5 h-3.5" /> {lbl}
              </GlassCapsule>
            ))}
          </div>

          {favSub === 'movies' ? (
            favorites.length === 0 ? (
              <EmptyGlassState title="还没有收藏影片" desc="浏览片库时悬停卡片按 F 即可瞬间收藏" />
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
                {favorites.map((m) => (
                  <PosterCard key={m.id} item={m} list={favorites} />
                ))}
              </div>
            )
          ) : favSub === 'stills' ? (
            likedStills.length === 0 ? (
              <EmptyGlassState title="还没有点赞收藏剧照" desc="在剧照抽卡墙或影片详情剧照中点心即可沉淀于此" />
            ) : (
              <div className="columns-2 sm:columns-3 md:columns-4 gap-3 space-y-3">
                {likedStills.map((s, idx) => (
                  <div
                    key={`${String(s.url)}-${idx}`}
                    onClick={() =>
                      openLightbox(
                        likedStills.map((x) => ({
                          url: String(x.url || ''),
                          title: String(x.number || ''),
                          subtitle: String(x.title || ''),
                        })),
                        idx,
                      )
                    }
                    className="break-inside-avoid glass-card overflow-hidden cursor-pointer"
                  >
                    <img src={transport.resolveMediaUrl(String(s.url || ''))} alt="" className="w-full block" />
                  </div>
                ))}
              </div>
            )
          ) : favSub === 'actors' ? (
            (favActorsRes?.items || []).length === 0 ? (
              <EmptyGlassState title="还没有收藏演员" desc="在演员墙或演员宇宙页点击心形即可加入" />
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 gap-4">
                {(favActorsRes?.items || []).map((a) => (
                  <div key={a.id} onClick={() => navigate(`/actors/${a.id}`)} className="glass-card p-3 text-center space-y-2 cursor-pointer">
                    <div className="aspect-square rounded-full overflow-hidden bg-black/40 border border-[var(--stroke)]">
                      {a.image || a.avatar ? (
                        <img src={transport.resolveMediaUrl(a.image || a.avatar)} alt={a.name} className="w-full h-full object-cover" />
                      ) : null}
                    </div>
                    <div className="text-xs font-bold text-white truncate">{a.name}</div>
                  </div>
                ))}
              </div>
            )
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
              {favFacets.filter((f) => f.favorite).length === 0 ? (
                <div className="col-span-full">
                  <EmptyGlassState title={`暂无收藏的${favSub === 'tag' ? '标签' : favSub === 'series' ? '系列' : '导演'}`} />
                </div>
              ) : (
                favFacets
                  .filter((f) => f.favorite)
                  .map((f) => (
                    <div
                      key={f.id}
                      onClick={() => navigate(`/library?facetKind=${favSub}&facetName=${encodeURIComponent(f.name)}`)}
                      className="glass-card p-4 flex items-center justify-between cursor-pointer"
                    >
                      <span className="text-sm font-semibold text-white truncate">{f.name}</span>
                      <span className="text-xs text-[var(--ink)] tabular-nums">{f.count}</span>
                    </div>
                  ))
              )}
            </div>
          )}
        </div>
      ) : null}

      {/* 2. 稍后再看 / 观看记录 */}
      {tab === 'watch_later' || tab === 'history' ? (
        (() => {
          const list = tab === 'watch_later' ? watchLater : history;
          if (list.length === 0) {
            return <EmptyGlassState title="这里暂时空空如也" desc="浏览片库时按 L 加入稍后再看，播放影片后自动同步观看记录" />;
          }
          return (
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
              {list.map((m) => (
                <PosterCard key={m.id} item={m} list={list} />
              ))}
            </div>
          );
        })()
      ) : null}

      {/* 3. 片单中心：静态收藏夹 + 动态智能片单 + 片段级精选 */}
      {tab === 'collections' ? (
        <div className="space-y-6">
          <div className="glass-card p-6 space-y-4">
            <SectionHeader title="收藏夹" />
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (!newColName.trim()) return;
                await createCollection(newColName.trim());
                setNewColName('');
                pushToast('新清单已创建', 'accent');
                await refetchCols();
              }}
              className="flex gap-2 max-w-md"
            >
              <input
                value={newColName}
                onChange={(e) => setNewColName(e.target.value)}
                placeholder="新建自创清单名称…"
                className="flex-1 px-3.5 py-2 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white"
              />
              <PrimaryCta size="sm" type="submit">
                <Plus className="w-3.5 h-3.5" /> 新建清单
              </PrimaryCta>
            </form>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
              {collections.map((c) => (
                <div
                  key={c.id}
                  onClick={() => navigate(`/library?collection=${c.id}`)}
                  className="group glass-card p-5 flex items-center justify-between cursor-pointer"
                >
                  <div>
                    <div className="text-base font-bold text-white">{c.name}</div>
                    <div className="text-xs text-[var(--text-dim)] mt-1 tabular-nums">{c.count ?? c.n ?? 0} 部影片</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={async (e) => {
                        e.stopPropagation();
                        if (!window.confirm(`确定删除清单「${c.name}」吗？`)) return;
                        await deleteCollection(c.id);
                        await refetchCols();
                      }}
                      className="opacity-0 group-hover:opacity-100 p-1.5 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                    <FolderHeart className="w-6 h-6 text-[var(--ink)]" />
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            {/* 动态智能片单 */}
            <div className="glass-card p-6 space-y-4">
              <SectionHeader title="动态智能片单" badge={`${smartCols.length} 个`} subtitle="按规则自动实时刷新命中的影片合集" />
              <div className="flex flex-wrap gap-2 text-xs">
                <input value={smartName} onChange={(e) => setSmartName(e.target.value)} placeholder="片单名（如：五星中字神作）" className="flex-1 px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
                <select value={smartMinRating} onChange={(e) => setSmartMinRating(Number(e.target.value))} className="px-2.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white">
                  <option value={0} className="bg-[#161215]">不限星级</option>
                  <option value={4} className="bg-[#161215]">★4+</option>
                  <option value={5} className="bg-[#161215]">★5</option>
                </select>
                <select value={smartMark} onChange={(e) => setSmartMark(e.target.value)} className="px-2.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white">
                  <option value="" className="bg-[#161215]">不限标记</option>
                  <option value="中字" className="bg-[#161215]">中字</option>
                  <option value="无码" className="bg-[#161215]">无码</option>
                  <option value="破解" className="bg-[#161215]">破解</option>
                </select>
                <PrimaryCta
                  size="sm"
                  disabled={!smartName.trim()}
                  onClick={async () => {
                    await createSmartCollection(smartName.trim(), '规则动态刷新', {
                      min_rating: smartMinRating,
                      marks: smartMark ? [smartMark] : [],
                    });
                    setSmartName('');
                    pushToast('动态智能片单已创建', 'accent');
                    await refetchSmart();
                  }}
                >
                  创建
                </PrimaryCta>
              </div>
              <div className="space-y-2">
                {smartCols.map((sc, i) => (
                  <div key={String(sc.id || i)} className="px-4 py-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between text-xs">
                    <div>
                      <div className="font-bold text-white">{String(sc.name)}</div>
                      <div className="text-[11px] text-[var(--text-faint)]">{String(sc.description || '动态规则匹配')}</div>
                    </div>
                    <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                      {String(sc.match_count ?? sc.count ?? 0)} 部
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {/* 片段级精选 */}
            <div className="glass-card p-6 space-y-4">
              <SectionHeader title="片段精选" badge={`${momentLists.length} 个`} />
              <div className="flex gap-2 text-xs">
                <input value={momentName} onChange={(e) => setMomentName(e.target.value)} placeholder="新建片段精选名称…" className="flex-1 px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
                <PrimaryCta
                  size="sm"
                  disabled={!momentName.trim()}
                  onClick={async () => {
                    await createMomentPlaylist(momentName.trim(), '高光片段连播');
                    setMomentName('');
                    pushToast('片段级精选已创建', 'accent');
                    await refetchMoments();
                  }}
                >
                  创建
                </PrimaryCta>
              </div>
              <div className="space-y-2">
                {momentLists.map((mp, i) => (
                  <div key={String(mp.id || i)} className="px-4 py-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between text-xs">
                    <span className="font-bold text-white">{String(mp.name)}</span>
                    <span className="text-[var(--ink)] tabular-nums">{Array.isArray(mp.items) ? mp.items.length : Number(mp.count ?? 0)} 段</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {/* 4. 个人内容沉淀墙（时间轴亮点 / 高光截帧 / 我的影评） */}
      {tab === 'assets' ? (
        <div className="space-y-6">
          <div className="glass-card p-6 space-y-4">
            <SectionHeader title="亮点批注" badge={`${myAnns.length} 条`} />
            {myAnns.length === 0 ? (
              <div className="text-xs text-[var(--text-dim)]">暂无时间轴批注，播放影片时可在侧栏随时标记精彩瞬间。</div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {myAnns.slice(0, 20).map((a, idx) => (
                  <div
                    key={String(a.id || idx)}
                    onClick={() => {
                      const mid = Number(a.item_id || a.metadata_id || 0);
                      const sec = Math.floor(Number(a.t_ms || Number(a.time_sec || 0) * 1000) / 1000);
                      const fk = a.file_key ? `&key=${encodeURIComponent(String(a.file_key))}` : '';
                      if (mid) navigate(`/play/${mid}?t=${sec}${fk}`);
                    }}
                    className="p-3.5 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] hover:border-[var(--ink)] cursor-pointer space-y-1 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-[var(--ink)]">{String(a.number || a.canonical_key || '')}</span>
                      <span className="px-2 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                        {formatMs(Number(a.t_ms ?? Number(a.time_sec || 0) * 1000))}
                      </span>
                    </div>
                    <div className="text-white/90">{String(a.body || a.text || '')}</div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="glass-card p-6 space-y-4">
            <SectionHeader title="高光截帧" badge={`${myPicks.length} 帧`} />
            {myPicks.length === 0 ? (
              <div className="text-xs text-[var(--text-dim)]">暂无收藏高光截帧。</div>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-3">
                {myPicks.slice(0, 20).map((h, i) => (
                  <div
                    key={`${h.url}-${i}`}
                    onClick={() => h.metadata_id && navigate(`/play/${h.metadata_id}?t=${Math.floor(h.t || 0)}`)}
                    className="glass-card overflow-hidden cursor-pointer"
                  >
                    <img src={transport.resolveMediaUrl(h.url)} alt="" className="w-full aspect-video object-cover" />
                    <div className="p-2 flex justify-between text-[11px]">
                      <span className="font-bold text-white truncate">{h.number}</span>
                      <span className="text-[var(--ink)] tabular-nums">{formatMs(h.ms || (h.t || 0) * 1000)}</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="glass-card p-6 space-y-4">
            <SectionHeader title="赞过的刷一刷" badge={`${likedShorts.length} 条`} subtitle="在刷一刷点心收藏的精彩片段，点击直接空降正片对应秒数" />
            {likedShorts.length === 0 ? (
              <div className="text-xs text-[var(--text-dim)]">还没有赞过的刷一刷片段，去左侧「刷一刷」点心即可沉淀于此。</div>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3">
                {likedShorts.map((ls) => (
                  <div
                    key={`${ls.meta_id}-${ls.start}`}
                    className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex items-center gap-3 text-xs"
                  >
                    <button
                      type="button"
                      onClick={() => navigate(`/play/${ls.meta_id}?t=${Math.floor(ls.start)}`)}
                      className="relative w-24 aspect-video rounded-xl overflow-hidden bg-black/50 shrink-0 cursor-pointer group"
                    >
                      {ls.poster ? (
                        <img src={transport.resolveMediaUrl(ls.poster)} alt={ls.number} className="w-full h-full object-cover" />
                      ) : (
                        <div className="w-full h-full flex items-center justify-center"><Flame className="w-4 h-4 text-[var(--ink)]" /></div>
                      )}
                      <span className="absolute inset-0 bg-black/30 opacity-0 group-hover:opacity-100 flex items-center justify-center transition-opacity">
                        <Play className="w-4 h-4 fill-white text-white" />
                      </span>
                    </button>
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-bold text-[var(--ink)]">{ls.number}</span>
                        <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{formatTime(ls.start)} 起</span>
                      </div>
                      <div className="text-white/90 truncate">{ls.title}</div>
                      <div className="flex items-center gap-2 pt-0.5">
                        <button
                          type="button"
                          onClick={() => navigate(`/play/${ls.meta_id}?t=${Math.floor(ls.start)}`)}
                          className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                        >
                          空降播正片
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            const next = likedShorts.filter((x) => x.meta_id !== ls.meta_id);
                            setLikedShorts(next);
                            try {
                              localStorage.setItem(LIKED_SHORTS_META_KEY, JSON.stringify(next));
                              localStorage.setItem('amane.web.shorts.liked', JSON.stringify(next.map((x) => x.meta_id)));
                            } catch {
                              // ignore
                            }
                          }}
                          className="text-[11px] text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                        >
                          移出
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="glass-card p-6 space-y-4">
            <SectionHeader title="我的影评" badge={`${myComments.length} 条`} />
            {myComments.length === 0 ? (
              <div className="text-xs text-[var(--text-dim)]">暂无个人影评。</div>
            ) : (
              <div className="space-y-2.5">
                {myComments.slice(0, 20).map((c, idx) => (
                  <div key={String(c.id || idx)} className="p-3.5 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] text-xs space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-[var(--ink)] flex items-center gap-1.5">
                        <MessageSquare className="w-3.5 h-3.5" /> {String(c.number || c.canonical_key || '')}
                      </span>
                      <span className="text-[var(--text-faint)]">{String(c.created_at || '').slice(0, 16)}</span>
                    </div>
                    <p className="text-white/90 whitespace-pre-wrap">{String(c.body || '')}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}

      {/* 5. 双维口味画像（离散探索度胶囊，禁用滚动容器内 Slider） */}
      {tab === 'taste' && taste ? (
        <div className="space-y-6">
          <div className="glass-card p-5 space-y-3">
            <SectionHeader
              title="每日推荐取向"
              subtitle={`基于 ${taste.samples.favorites} 部收藏与 ${taste.samples.rated} 条评分实时计算`}
            />
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              {taste.presets.map((p) => {
                const active = taste.preset === p.key;
                return (
                  <button
                    key={p.key}
                    type="button"
                    onClick={async () => {
                      await setDailyPreset(p.key);
                      pushToast(`每日推荐已切换为「${p.label}」`, 'accent');
                      void qc.invalidateQueries({ queryKey: ['taste'] });
                    }}
                    className={[
                      'p-4 rounded-2xl text-left transition-all cursor-pointer border',
                      active
                        ? 'bg-[rgba(var(--accent-rgb),0.2)] border-[rgba(var(--ink-rgb),0.55)]'
                        : 'bg-white/[0.04] border-[var(--stroke)] hover:bg-white/[0.08]',
                    ].join(' ')}
                  >
                    <div className="text-sm font-bold text-white">{p.label}</div>
                    <div className="text-xs text-[var(--text-dim)] mt-1">{p.desc}</div>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {[
              { title: '最爱演员', list: taste.actors },
              { title: '高频标签', list: taste.tags },
              { title: '偏爱厂牌', list: taste.studios },
              { title: '系列与剧情偏好', list: taste.plot_tags?.length ? taste.plot_tags : taste.series },
            ].map((block) => (
              <div key={block.title} className="glass-card p-5 space-y-3">
                <div className="text-sm font-bold text-white">{block.title}</div>
                <div className="space-y-2.5">
                  {(block.list || []).slice(0, 6).map((row) => (
                    <div key={row.name} className="space-y-1">
                      <div className="flex justify-between text-xs">
                        <span className="text-white/90">{row.name}</span>
                        <span className="text-[var(--ink)] tabular-nums">{Math.round(row.ratio * 100)}%</span>
                      </div>
                      <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                        <div
                          className="h-full rounded-full"
                          style={{
                            width: `${Math.max(8, Math.round(row.ratio * 100))}%`,
                            background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
                          }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* 6. 从夯到拉天梯榜（条件生成 + 历史快照 + 设为展示/删除） */}
      {tab === 'tier' ? <TierListView /> : null}

      {/* 7. 14 项统计报表 & 可视化年度观影报告 */}
      {tab === 'stats' ? <StatsAndReportView calendar={calendar} /> : null}

      {/* 8. 个人账号安全、外观偏好、投屏口令 & 版本更新 */}
      {tab === 'appearance' ? (
        <div className="space-y-6">
          <AccountSelfServicePanel />
          <AppearancePrefsPanel />

          <section className="glass-card p-6 space-y-4">
            <SectionHeader
              title="投屏临时口令"
              badge={`${castTokens.length} 条`}
            />
            {castTokens.length === 0 ? (
              <div className="text-xs text-[var(--text-dim)]">当前无生效中的临时投屏口令。</div>
            ) : (
              <div className="space-y-2">
                {castTokens.map((ct, idx) => (
                  <div key={String(ct.token || idx)} className="px-4 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between text-xs">
                    <span className="font-mono text-white/90">
                      <Cast className="w-3.5 h-3.5 inline mr-1.5 text-[var(--ink)]" />
                      {String(ct.token || '').slice(0, 12)}… · 过期时间 {String(ct.expires_at || '').slice(0, 16).replace('T', ' ')}
                    </span>
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        await revokeCastToken(String(ct.token));
                        pushToast('已吊销该投屏口令', 'accent');
                        await refetchCast();
                      }}
                    >
                      吊销
                    </GlassCapsule>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="glass-card p-6 space-y-3">
            <SectionHeader
              title="关于 AVera 与版本更新"
              subtitle="查看当前服务端与客户端版本状态及升级指引"
              action={
                <GlassCapsule size="sm" disabled={checkingUpdate} onClick={() => void refetchUpdate()}>
                  <Info className="w-3.5 h-3.5" /> {checkingUpdate ? '检查中…' : '检查版本'}
                </GlassCapsule>
              }
            />
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
              <div className="p-3.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                <div className="text-[var(--text-dim)]">服务端版本</div>
                <div className="text-sm font-bold text-white mt-1 font-mono">
                  v{String((updateManifest?.server as Record<string, unknown> | undefined)?.version || '0.4.0')}
                </div>
              </div>
              <div className="p-3.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                <div className="text-[var(--text-dim)]">桌面 / Web 版本</div>
                <div className="text-sm font-bold text-[var(--ink)] mt-1 font-mono">v0.4.0-m4</div>
              </div>
              <div className="p-3.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                <div className="text-[var(--text-dim)]">通道与更新说明</div>
                <div className="text-[11px] text-white/85 mt-1">
                  {String((updateManifest?.client as Record<string, unknown> | undefined)?.notes || '通过 Docker 镜像或 GitHub Releases 升级')}
                </div>
              </div>
            </div>
          </section>
        </div>
      ) : null}
    </div>
  );
};
