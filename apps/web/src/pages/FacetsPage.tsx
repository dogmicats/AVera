import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bookmark, Building2, Clapperboard, Heart, Layers, Layers3, Search, Split, Tag, X, type LucideIcon } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchSmartGroupsV1 } from '@/api/averaV1';
import { fetchFacetsPage, fetchPlotTagsPage, toggleFacetFavorite, type PlotTagSort } from '@/api/client';
import {
  PlotSortCapsulesBar,
  buildPlotTagUrl,
  capturePlotCardOrigin,
  nextPlotSeed,
} from '@/components/discover/PlotTagHeroMorph';
import { useExperienceCapabilities } from '@/api/firstRun';
import { useApp } from '@/state/appStore';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';
import { SceneArt, collectPlotTagArt } from '@/components/media/SceneArt';
import { useMemoryAccess } from '@/components/PersonalMemory';
import { clearPersonalTagNames, rememberPersonalTagName } from '@/components/PersonalTags';
import type { FacetItem } from '@/types/amane';

type FacetKind = 'tag' | 'plot' | 'series' | 'director' | 'studio' | 'user_tag';

const KIND_TABS: Array<{ key: FacetKind; label: string; icon: LucideIcon }> = [
  { key: 'tag', label: '标签', icon: Tag },
  { key: 'plot', label: '剧情', icon: Split },
  { key: 'series', label: '系列', icon: Layers3 },
  { key: 'director', label: '导演', icon: Clapperboard },
  { key: 'studio', label: '制片商', icon: Building2 },
  { key: 'user_tag', label: '我的标签', icon: Bookmark },
];

const SORT_OPTIONS: Record<'time' | 'basic', Array<{ key: string; label: string; defOrder: 'asc' | 'desc' }>> = {
  time: [
    { key: 'count', label: '作品数', defOrder: 'desc' },
    { key: 'name', label: '名称', defOrder: 'asc' },
    { key: 'recent_update', label: '最近更新', defOrder: 'desc' },
    { key: 'recent_release', label: '最新发布', defOrder: 'desc' },
    { key: 'random', label: '随机', defOrder: 'desc' },
  ],
  basic: [
    { key: 'count', label: '作品数', defOrder: 'desc' },
    { key: 'name', label: '名称', defOrder: 'asc' },
    { key: 'my_rating', label: '我的评分', defOrder: 'desc' },
  ],
};

function posterUrlsOf(f: FacetItem): string[] {
  if (!Array.isArray(f.posters)) return [];
  return f.posters
    .map((p) => (typeof p === 'string' ? p : p?.url || ''))
    .filter(Boolean);
}

/**
 * 独立分类页（1:1 对齐旧版鸿蒙 FacetsTab.ets）：
 * - 标签 / 系列 / 我的标签：3 张海报无缝横向拼贴铺满卡片 + 底部暗渐变压字 + 右上角收藏心
 * - 导演 / 制片商：宽幅长条卡（最多 8 张海报平铺整条 + 左侧横渐变 + 圆形厂牌 Logo / 首字徽章）
 * - 剧情：16:10 视觉卡片直达剧情桥段墙
 */
export const FacetsPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { pushToast, authUser } = useApp();
  const memoryAccess = useMemoryAccess();
  const isAdmin = !authUser || authUser.role === 'admin';
  const { data: expCap, hasLoaded: expCapLoaded } = useExperienceCapabilities();
  const canConfigureAi = expCapLoaded ? expCap.can_configure : isAdmin;

  const requestedKind = searchParams.get('kind');
  const kind: FacetKind = KIND_TABS.find(t => t.key === requestedKind)?.key ?? 'tag';
  const groupKey = searchParams.get('group')?.trim() || '';
  const { data: smartGroups = [] } = useQuery({
    queryKey: ['smart-groups'],
    queryFn: fetchSmartGroupsV1,
    enabled: Boolean(groupKey) && !transport.isDemoMode(),
  });
  const activeGroup = smartGroups.find((g) => g.group_key === groupKey);
  const clearGroupScope = () => {
    const next = new URLSearchParams(searchParams);
    next.delete('group');
    setSearchParams(next, { replace: true });
  };
  const [q, setQ] = useState('');
  const [sortBy, setSortBy] = useState('count');
  const [order, setOrder] = useState<'asc' | 'desc'>('desc');
  const [onlyFav, setOnlyFav] = useState(false);
  const [logoFailed, setLogoFailed] = useState<Record<number, boolean>>({});

  const isLane = kind === 'director' || kind === 'studio';
  const isUserTag = kind === 'user_tag';
  const effectiveOnlyFav = isUserTag ? false : onlyFav;
  const hasTimeSort = kind === 'tag' || kind === 'series';
  const sortOpts = hasTimeSort ? SORT_OPTIONS.time : SORT_OPTIONS.basic;

  const prevUserTagScopeRef = useRef(memoryAccess.scope);
  useEffect(() => {
    if (!memoryAccess.enabled || (prevUserTagScopeRef.current && prevUserTagScopeRef.current !== memoryAccess.scope)) {
      clearPersonalTagNames();
      qc.removeQueries({ queryKey: ['facets-page', 'user_tag'] });
    }
    prevUserTagScopeRef.current = memoryAccess.scope;
  }, [memoryAccess.enabled, memoryAccess.scope, qc]);

  const PAGE_SIZE = 120;

  const {
    data: facetsPages,
    isLoading: loadingFacets,
    isError: errorFacets,
    refetch: refetchFacets,
    fetchNextPage: fetchNextFacets,
    hasNextPage: hasMoreFacets,
    isFetchingNextPage: loadingMoreFacets,
  } = useInfiniteQuery({
    queryKey: isUserTag
      ? ['facets-page', kind, memoryAccess.scope, q, sortBy, order, false, groupKey]
      : ['facets-page', kind, q, sortBy, order, onlyFav, groupKey],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchFacetsPage(kind, q, { sort: sortBy, order, favorite: effectiveOnlyFav, groupKey: groupKey || undefined, limit: PAGE_SIZE, offset: pageParam }),
    getNextPageParam: (lastPage) => (lastPage.has_more ? lastPage.offset + lastPage.limit : undefined),
    enabled: kind !== 'plot' && (!isUserTag || memoryAccess.enabled),
  });

  const [plotSort, setPlotSort] = useState<PlotTagSort>(() => {
    try {
      const saved = window.sessionStorage.getItem('avera:facets:plot_sort');
      if (saved === 'discover' || saved === 'fresh' || saved === 'hidden' || saved === 'random' || saved === 'popular') {
        return saved;
      }
    } catch { /* ignore */ }
    return 'discover';
  });
  const [plotSeed, setPlotSeed] = useState<number>(() => {
    try {
      const saved = Number(window.sessionStorage.getItem('avera:facets:plot_seed') || 0);
      if (Number.isFinite(saved) && saved > 0) return saved;
    } catch { /* ignore */ }
    return nextPlotSeed(0);
  });
  useEffect(() => {
    try {
      window.sessionStorage.setItem('avera:facets:plot_sort', plotSort);
      window.sessionStorage.setItem('avera:facets:plot_seed', String(plotSeed));
    } catch { /* ignore */ }
  }, [plotSort, plotSeed]);

  const {
    data: plotPages,
    isLoading: loadingPlot,
    isFetching: fetchingPlot,
    isError: errorPlot,
    refetch: refetchPlot,
    fetchNextPage: fetchNextPlot,
    hasNextPage: hasMorePlot,
    isFetchingNextPage: loadingMorePlot,
  } = useInfiniteQuery({
    queryKey: ['facets-plot-tags', q, plotSort, plotSeed, groupKey],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchPlotTagsPage(q, { limit: PAGE_SIZE, offset: pageParam, sort: plotSort, seed: plotSeed, groupKey: groupKey || undefined }),
    getNextPageParam: (lastPage) => (lastPage.has_more ? lastPage.offset + lastPage.limit : undefined),
    placeholderData: (prev) => prev,
    enabled: kind === 'plot',
  });

  const facets = useMemo(() => {
    const seen = new Set<string>();
    const out: FacetItem[] = [];
    for (const pg of facetsPages?.pages ?? []) {
      for (const it of pg.items) {
        const k = `${it.id}:${it.name}`;
        if (!seen.has(k)) {
          seen.add(k);
          out.push(it);
        }
      }
    }
    return out;
  }, [facetsPages]);
  const facetsTotal = facetsPages?.pages?.[0]?.total ?? facets.length;

  useEffect(() => {
    if (!isUserTag || !memoryAccess.enabled) return;
    for (const f of facets) rememberPersonalTagName(memoryAccess.scope, f.id, f.name);
  }, [isUserTag, memoryAccess.enabled, memoryAccess.scope, facets]);

  const plotTags = useMemo(() => {
    const seen = new Set<number>();
    const out = [];
    for (const pg of plotPages?.pages ?? []) {
      for (const it of pg.items) {
        if (!seen.has(it.id)) {
          seen.add(it.id);
          out.push(it);
        }
      }
    }
    return out;
  }, [plotPages]);
  const plotTotal = plotPages?.pages?.[0]?.total ?? plotTags.length;

  const hasMore = kind === 'plot' ? Boolean(hasMorePlot) : Boolean(hasMoreFacets);
  const loadingMore = kind === 'plot' ? loadingMorePlot : loadingMoreFacets;
  const loadMoreRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = loadMoreRef.current;
    if (!el || !hasMore || loadingMore) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          if (kind === 'plot') void fetchNextPlot();
          else void fetchNextFacets();
        }
      },
      { rootMargin: '320px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [fetchNextFacets, fetchNextPlot, hasMore, kind, loadingMore]);

  const switchKind = (next: FacetKind) => {
    setQ('');
    setSortBy('count');
    setOrder('desc');
    const sp: Record<string, string> = { kind: next };
    if (groupKey) sp.group = groupKey;
    setSearchParams(sp);
  };

  const handleToggleFav = async (e: React.MouseEvent, f: FacetItem) => {
    e.stopPropagation();
    const cur = Boolean(f.is_favorite ?? f.favorite);
    try {
      await toggleFacetFavorite(kind, f.id, !cur);
      pushToast(!cur ? `已收藏「${f.name}」` : `已取消收藏「${f.name}」`, 'accent');
      void qc.invalidateQueries({ queryKey: ['facets-page', kind] });
    } catch {
      pushToast('更新收藏状态失败', 'danger');
    }
  };

  const isLoading = kind === 'plot' ? loadingPlot : (isUserTag && !memoryAccess.enabled ? false : loadingFacets);

  return (
    <div className="space-y-5">
      <AmbientBackdrop />

      {/* 顶部标题 + 搜索 + 排序与收藏筛选 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold text-white tracking-tight">
            {KIND_TABS.find((t) => t.key === kind)?.label || '分类'}
          </h1>
          <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
            {kind === 'plot' ? plotTotal : facetsTotal}
          </span>
          {groupKey ? (
            <button
              type="button"
              onClick={clearGroupScope}
              title="点击清除分组范围，切回全库分类"
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)] hover:brightness-110 cursor-pointer"
            >
              <Layers className="w-3 h-3" />
              <span>分组：{activeGroup ? `${activeGroup.icon || ''} ${activeGroup.name}`.trim() : groupKey}</span>
              <X className="w-3 h-3" />
            </button>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2 w-full sm:w-auto md:max-lg:w-full">
          <div className="relative min-w-20 flex-1 sm:min-w-44 md:max-lg:min-w-24">
            <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder={`搜索${KIND_TABS.find((t) => t.key === kind)?.label || '分类'}…`}
              className="pl-8 pr-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)] w-full"
            />
          </div>

          {kind !== 'plot' ? (
            <>
              <select
                aria-label="分类排序" value={sortBy}
                onChange={(e) => {
                  const opt = sortOpts.find((o) => o.key === e.target.value);
                  setSortBy(e.target.value);
                  if (opt) setOrder(opt.defOrder);
                }}
                className="px-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white cursor-pointer"
              >
                {sortOpts.map((o) => (
                  <option key={o.key} value={o.key} className="bg-[var(--bg-raised)]">
                    {o.label}
                  </option>
                ))}
              </select>

              <GlassCapsule
                size="sm"
                title={order === 'desc' ? '当前降序，点击切升序' : '当前升序，点击切降序'}
                onClick={() => setOrder((o) => (o === 'desc' ? 'asc' : 'desc'))}
              >
                {order === 'desc' ? '↓ 降序' : '↑ 升序'}
              </GlassCapsule>

              {kind !== 'user_tag' ? (
                <GlassCapsule size="sm" active={onlyFav} onClick={() => setOnlyFav((v) => !v)}>
                  <Heart className={`w-3.5 h-3.5 ${onlyFav ? 'fill-current' : ''}`} /> 只看收藏
                </GlassCapsule>
              ) : null}
            </>
          ) : null}
        </div>
      </div>

      <div role="group" aria-label="选择分类"
        className="grid grid-cols-3 sm:grid-cols-6 gap-1 sm:gap-1.5 p-1.5 rounded-2xl glass-bar edge-light-subtle">
        {KIND_TABS.map(({ key, label, icon: Icon }) => (
          <button key={key} type="button" onClick={() => switchKind(key)} aria-pressed={kind === key}
            className={`relative flex items-center justify-center
              gap-1.5 min-h-10 lg:min-h-11 rounded-xl border transition-colors cursor-pointer
              text-xs sm:text-sm font-semibold focus-visible:outline-2 focus-visible:outline-[var(--ink)]
              ${kind === key
                ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] edge-light edge-light-accent'
                : 'border-transparent text-[var(--text-dim)] hover:text-[var(--text-primary)] hover:bg-[var(--card-hi)]'}`}>
            <Icon aria-hidden className="size-4 shrink-0" />
            <span className="leading-none truncate">{label}</span>
          </button>
        ))}
      </div>

      {kind === 'plot' && !q.trim() ? (
        <PlotSortCapsulesBar
          sort={plotSort}
          onSelectSort={(next) => {
            if (next === plotSort && (next === 'discover' || next === 'hidden' || next === 'random')) {
              setPlotSeed((s) => nextPlotSeed(s));
              return;
            }
            setPlotSort(next);
            if (next === 'discover' || next === 'hidden' || next === 'random') {
              setPlotSeed((s) => (s > 0 ? s : nextPlotSeed(0)));
            }
          }}
          onShuffle={() => {
            if (plotSort === 'popular' || plotSort === 'fresh') {
              setPlotSort('discover');
            }
            setPlotSeed((s) => nextPlotSeed(s));
          }}
          fetching={fetchingPlot}
          canRandomOpen={plotTags.length > 1}
          onRandomOpen={() => {
            const pick = plotTags[Math.floor(Math.random() * plotTags.length)];
            if (pick) {
              navigate(buildPlotTagUrl(pick), {
                state: { plotHero: capturePlotCardOrigin(null, pick, { fromPath: '/facets?kind=plot', fromLabel: '返回剧情分类' }) },
              });
            }
          }}
        />
      ) : null}

      {/* 内容区 */}
      {(kind === 'plot' ? errorPlot : errorFacets) ? (
        <EmptyGlassState
          icon={<Tag className="w-6 h-6" />}
          title="分类列表加载失败"
          desc="请检查网络连接或服务端状态后重试。"
          action={
            <GlassCapsule size="sm" onClick={() => void (kind === 'plot' ? refetchPlot() : refetchFacets())}>
              重试加载
            </GlassCapsule>
          }
        />
      ) : isLoading ? (
        <div className={isLane ? 'space-y-3' : 'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3.5'}>
          {Array.from({ length: isLane ? 6 : 15 }).map((_, i) => (
            <SkeletonBlock key={i} className={isLane ? 'h-28 rounded-2xl' : 'h-28 rounded-xl'} />
          ))}
        </div>
      ) : kind === 'plot' ? (
        plotTags.length === 0 ? (
          <EmptyGlassState
            icon={<Tag className="w-6 h-6" />}
            title={
              q.trim()
                ? `没有找到「${q.trim()}」`
                : expCapLoaded && !expCap.plot_split
                  ? '尚未配置 AI 剧情拆解模型'
                  : '暂无剧情分类'
            }
            desc={
              q.trim()
                ? undefined
                : expCapLoaded && !expCap.plot_split
                  ? canConfigureAi
                    ? '配置 AI 模型后，可在影片详情页拆解章节并沉淀剧情桥段'
                    : '请联系管理员配置 AI 模型后开启剧情桥段功能'
                  : '在影片详情页点击「立即 AI 拆解章节」，系统会自动沉淀剧情桥段与台词金句'
            }
            action={
              !q.trim() && expCapLoaded && !expCap.plot_split && canConfigureAi ? (
                <PrimaryCta size="sm" onClick={() => navigate('/admin?tab=ai')}>
                  前往配置 AI 模型
                </PrimaryCta>
              ) : undefined
            }
          />
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
            {plotTags.map((tag) => (
              <div
                key={tag.id}
                onClick={(e) =>
                  navigate(buildPlotTagUrl(tag), {
                    state: {
                      plotHero: capturePlotCardOrigin(e.currentTarget, tag, {
                        fromPath: '/facets?kind=plot',
                        fromLabel: '返回剧情分类',
                      }),
                    },
                  })
                }
                className="group relative aspect-[16/10] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-all bg-[var(--card)]"
              >
                <SceneArt
                  sources={collectPlotTagArt(tag)}
                  alt={tag.name}
                  label={tag.name}
                  hint={tag.category}
                  variant="plot"
                  imgClassName="object-[50%_20%] group-hover:scale-105 transition-transform duration-500 motion-reduce:transform-none"
                />
                <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/90 via-black/35 to-transparent" />
                <div className="absolute bottom-3 inset-x-3.5 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-bold text-white truncate">{tag.name}</span>
                    <span className="text-xs text-[var(--ink)] tabular-nums shrink-0">{tag.count || 0} 部</span>
                  </div>
                  {tag.hook_quote ? (
                    <p className="text-[11px] text-[var(--gold)] line-clamp-1">{tag.hook_quote}</p>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )
      ) : facets.length === 0 ? (
        isUserTag ? (
          <EmptyGlassState
            icon={<Tag className="w-6 h-6" />}
            title={
              q.trim()
                ? `没有找到「${q.trim()}」`
                : !memoryAccess.enabled
                  ? '暂无我的标签'
                  : '还没有我的标签'
            }
            desc={
              q.trim()
                ? undefined
                : !memoryAccess.enabled
                  ? '登录账号后，可在作品详情页添加仅自己可见的个人标签'
                  : '在任意作品详情页点击「+ 我的标签」添加，与公共标签分开，仅自己可见'
            }
            action={
              !q.trim() && memoryAccess.enabled ? (
                <GlassCapsule size="sm" onClick={() => navigate('/library')}>
                  去媒体库看看
                </GlassCapsule>
              ) : undefined
            }
          />
        ) : (
          <EmptyGlassState
            icon={<Tag className="w-6 h-6" />}
            title={q ? `没有找到「${q}」` : onlyFav ? '还没有收藏的分类' : '暂无分类数据'}
          />
        )
      ) : isLane ? (
        /* 导演 / 制片商：长条海报拼贴卡（1:1 对齐 FacetsTab.ets LaneCell） */
        <div className="space-y-3">
          {facets.map((f) => {
            const posters = posterUrlsOf(f);
            const isFav = Boolean(f.is_favorite ?? f.favorite);
            const subParts = [`${f.count} 部`];
            if (Array.isArray(f.prefixes) && f.prefixes.length > 0) subParts.push(f.prefixes.join('/'));
            if (f.last_release) subParts.push(`最近 ${f.last_release}`);

            return (
              <div
                key={f.id}
                onClick={() =>
                  navigate(`/library?facetKind=${kind}&facetName=${encodeURIComponent(f.name)}`, {
                    state: { returnTo: `/facets?kind=${kind}`, returnLabel: `返回${KIND_TABS.find((t) => t.key === kind)?.label || '分类'}` },
                  })
                }
                className="group relative h-[112px] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] bg-[var(--card-hi)] cursor-pointer transition-all"
              >
                {/* 铺满整条的海报墙（优先自定义封面，否则均分展示海报） */}
                <div className="absolute inset-0 flex">
                  {f.cover ? (
                    <img
                      src={transport.resolveMediaUrl(f.cover)}
                      alt={f.name}
                      loading="lazy"
                      className="w-full h-full object-cover group-hover:scale-[1.02] transition-transform duration-500"
                    />
                  ) : posters.length === 0 ? (
                    <div className="w-full h-full flex items-center justify-center text-2xl font-bold text-[var(--text-faint)]">
                      {kind === 'director' ? '导' : '厂'}
                    </div>
                  ) : (
                    posters.slice(0, 8).map((p, idx) => (
                      <img
                        key={`${f.id}-lp-${idx}`}
                        src={transport.resolveMediaUrl(p)}
                        alt=""
                        loading="lazy"
                        style={{ width: `${100 / Math.min(8, posters.length)}%` }}
                        className="h-full object-cover object-[50%_18%] shrink-0"
                      />
                    ))
                  )}
                </div>

                {/* 左侧到右侧渐变暗幕（文字清晰可读） */}
                <div
                  className="absolute inset-0 pointer-events-none"
                  style={{
                    background: 'linear-gradient(90deg, rgba(11,11,15,0.92) 0%, rgba(11,11,15,0.68) 42%, rgba(11,11,15,0.08) 100%)',
                  }}
                />

                {/* 左下内容区（制片商带圆形 Logo / 首字圆圈） */}
                <div className="relative z-10 h-full px-4 py-3 flex items-end gap-3 max-w-[65%]">
                  {kind === 'studio' ? (
                    <div className="w-11 h-11 rounded-full overflow-hidden bg-[var(--card-hi)] border border-white/20 shrink-0 flex items-center justify-center shadow-lg">
                      {f.logo && !logoFailed[f.id] ? (
                        <img
                          src={transport.resolveMediaUrl(f.logo)}
                          alt={f.name}
                          onError={() => setLogoFailed((prev) => ({ ...prev, [f.id]: true }))}
                          className="w-full h-full object-contain bg-white/90 p-0.5"
                        />
                      ) : (
                        <span className="text-base font-bold text-[var(--accent)]">
                          {(f.name || '厂').slice(0, 1)}
                        </span>
                      )}
                    </div>
                  ) : null}
                  <div className="min-w-0">
                    <div className="text-base font-bold text-white truncate pill-shadow-text">{f.name}</div>
                    <div className="text-[11px] text-white/75 truncate mt-0.5 tabular-nums">
                      {subParts.join(' · ')}
                    </div>
                  </div>
                </div>

                {/* 右上收藏心 */}
                <button
                  type="button"
                  title={isFav ? '取消收藏' : '收藏分类'}
                  onClick={(e) => void handleToggleFav(e, f)}
                  className="absolute top-2.5 right-2.5 z-20 w-7 h-7 rounded-full bg-black/55 backdrop-blur-md flex items-center justify-center hover:bg-black/75 cursor-pointer"
                >
                  <Heart className={`w-3.5 h-3.5 ${isFav ? 'fill-[var(--accent)] text-[var(--accent)]' : 'text-white/85'}`} />
                </button>
              </div>
            );
          })}
        </div>
      ) : (
        /* 标签 / 系列 / 我的标签：3 海报并排封面卡（1:1 对齐 FacetsTab.ets Cell） */
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3.5">
          {facets.map((f) => {
            const posters = posterUrlsOf(f);
            const isFav = Boolean(f.is_favorite ?? f.favorite);
            return (
              <div
                key={f.id}
                onClick={() => {
                  if (isUserTag) {
                    const tagId = Number(f.id);
                    if (!Number.isSafeInteger(tagId) || tagId <= 0) return;
                    if (memoryAccess.enabled) rememberPersonalTagName(memoryAccess.scope, tagId, f.name);
                    navigate(`/library?facetKind=user_tag_id&facetName=${tagId}`, {
                      state: { returnTo: '/facets?kind=user_tag', returnLabel: '返回我的标签' },
                    });
                    return;
                  }
                  navigate(`/library?facetKind=${kind}&facetName=${encodeURIComponent(f.name)}`, {
                    state: { returnTo: `/facets?kind=${kind}`, returnLabel: `返回${KIND_TABS.find((t) => t.key === kind)?.label || '分类'}` },
                  });
                }}
                className="group relative h-[118px] rounded-xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] bg-[var(--card-hi)] cursor-pointer transition-all"
              >
                {/* 最多 3 张海报无缝并排铺满卡片 */}
                <div className="absolute inset-0 flex gap-[1px] bg-black/40">
                  {f.cover ? (
                    <img
                      src={transport.resolveMediaUrl(f.cover)}
                      alt={f.name}
                      loading="lazy"
                      className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                    />
                  ) : posters.length === 0 ? (
                    <div className="w-full h-full flex items-center justify-center text-xl font-bold text-[var(--text-faint)]">
                      {kind === 'series' ? '系' : '#'}
                    </div>
                  ) : (
                    posters.slice(0, 3).map((p, idx) => (
                      <img
                        key={`${f.id}-fp-${idx}`}
                        src={transport.resolveMediaUrl(p)}
                        alt=""
                        loading="lazy"
                        style={{ width: `${100 / Math.min(3, posters.length)}%` }}
                        className="h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      />
                    ))
                  )}
                </div>

                {/* 底部渐变遮罩 */}
                <div
                  className="absolute inset-x-0 bottom-0 h-[66%] pointer-events-none"
                  style={{
                    background: 'linear-gradient(180deg, rgba(11,11,15,0) 0%, rgba(11,11,15,0.72) 52%, rgba(11,11,15,0.96) 100%)',
                  }}
                />

                {/* 左下标题与计数 */}
                <div className="absolute inset-x-0 bottom-0 z-10 px-3 pb-2.5 pt-1">
                  <div className="text-[13px] font-semibold text-white leading-tight line-clamp-2 pill-shadow-text">
                    {f.name}
                  </div>
                  <div className="text-[11px] text-white/75 tabular-nums mt-0.5">{f.count} 部</div>
                </div>

                {/* 右上收藏心 */}
                {kind !== 'user_tag' ? (
                  <button
                    type="button"
                    title={isFav ? '取消收藏' : '收藏分类'}
                    onClick={(e) => void handleToggleFav(e, f)}
                    className="absolute top-2 right-2 z-20 w-6 h-6 rounded-full bg-black/55 backdrop-blur-md flex items-center justify-center opacity-85 hover:opacity-100 cursor-pointer"
                  >
                    <Heart className={`w-3 h-3 ${isFav ? 'fill-[var(--accent)] text-[var(--accent)]' : 'text-white'}`} />
                  </button>
                ) : null}
              </div>
            );
          })}
        </div>
      )}

      {/* 底部无限滚动哨兵 + 手动兜底加载按钮，确保所有标签都能拉到底 */}
      {!isLoading && hasMore ? (
        <div ref={loadMoreRef} className="pt-4 pb-6 flex flex-col items-center gap-2">
          <GlassCapsule
            size="sm"
            disabled={loadingMore}
            onClick={() => {
              if (kind === 'plot') void fetchNextPlot();
              else void fetchNextFacets();
            }}
          >
            {loadingMore
              ? '正在加载更多…'
              : `加载更多（已显示 ${kind === 'plot' ? plotTags.length : facets.length} / 共 ${kind === 'plot' ? plotTotal : facetsTotal}）`}
          </GlassCapsule>
        </div>
      ) : null}
    </div>
  );
};
