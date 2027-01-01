import React, { useEffect, useMemo, useRef, useState } from 'react';
import { QueuedImage } from '@/components/MemoryImage';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bookmark, Building2, Clapperboard, Heart, Layers, Layers3, Search, Tag, X, type LucideIcon } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchSmartGroupsV1 } from '@/api/averaV1';
import { fetchFacetsPage, toggleFacetFavorite } from '@/api/client';
import { useApp } from '@/state/appStore';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, SkeletonBlock } from '@/components/ui/GlassKit';
import { useMemoryAccess } from '@/components/PersonalMemory';
import { clearPersonalTagNames, rememberPersonalTagName } from '@/components/PersonalTags';
import type { FacetItem } from '@/types/amane';

type FacetKind = 'tag' | 'series' | 'director' | 'studio' | 'user_tag';

const KIND_TABS: Array<{ key: FacetKind; label: string; icon: LucideIcon }> = [
  { key: 'tag', label: '标签', icon: Tag },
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

function facetItemKey(f: FacetItem): string {
  const vf = f as FacetItem & { isVirtual?: boolean; is_virtual?: boolean };
  const isVirtual = Boolean(vf.isVirtual || vf.is_virtual || f.id === 0);
  return `${isVirtual ? 'v' : 'n'}-${f.id}-${f.name}`;
}

const VALID_FACET_SORTS = new Set(['count', 'name', 'recent_update', 'recent_release', 'random', 'my_rating']);

function parseFacetSort(raw: string | null, kind: FacetKind): string {
  const allowed = (kind === 'tag' || kind === 'series' ? SORT_OPTIONS.time : SORT_OPTIONS.basic).map((o) => o.key);
  if (raw && VALID_FACET_SORTS.has(raw) && allowed.includes(raw)) return raw;
  return 'count';
}

function parseFacetOrder(raw: string | null): 'asc' | 'desc' {
  return raw === 'asc' ? 'asc' : 'desc';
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
  const { pushToast, bossMode } = useApp();
  const memoryAccess = useMemoryAccess();

  const requestedKind = searchParams.get('kind');
  const kind: FacetKind = KIND_TABS.find(t => t.key === requestedKind)?.key ?? 'tag';
  const groupKey = searchParams.get('group')?.trim() || '';
  useEffect(() => {
    if (requestedKind === 'plot') {
      navigate(groupKey ? `/discover?tab=plot&group=${encodeURIComponent(groupKey)}` : '/discover?tab=plot', { replace: true });
    }
  }, [requestedKind, groupKey, navigate]);
  const { data: smartGroups = [] } = useQuery({
    queryKey: ['smart-groups'],
    queryFn: fetchSmartGroupsV1,
    enabled: Boolean(groupKey) && !transport.isDemoMode() && !bossMode,
  });
  const activeGroup = smartGroups.find((g) => g.group_key === groupKey);
  const clearGroupScope = () => {
    const next = new URLSearchParams(searchParams);
    next.delete('group');
    setSearchParams(next, { replace: true });
  };
  const [q, setQ] = useState(() => searchParams.get('q') || '');
  const [sortBy, setSortBy] = useState(() => parseFacetSort(searchParams.get('sort'), kind));
  const [order, setOrder] = useState<'asc' | 'desc'>(() => parseFacetOrder(searchParams.get('order')));
  const [onlyFav, setOnlyFav] = useState(() => searchParams.get('fav') === '1');
  const [logoFailed, setLogoFailed] = useState<Record<string, boolean>>({});
  const [failedImgs, setFailedImgs] = useState<ReadonlySet<string>>(new Set());
  const markImgFailed = (url?: string | null) => {
    if (!url) return;
    setFailedImgs((prev) => (prev.has(url) ? prev : new Set(prev).add(url)));
  };

  const serializeFacetFilter = (queryText: string, s: string, ord: 'asc' | 'desc', fav: boolean) =>
    JSON.stringify([queryText, s, ord, fav]);
  const lastSyncedFacetRef = useRef<string>(serializeFacetFilter(q, sortBy, order, onlyFav));

  // Sync URL -> state (e.g. browser back/forward while mounted)
  useEffect(() => {
    const urlQ = searchParams.get('q') || '';
    const urlSort = parseFacetSort(searchParams.get('sort'), kind);
    const urlOrder = parseFacetOrder(searchParams.get('order'));
    const urlFav = searchParams.get('fav') === '1';
    const urlKey = serializeFacetFilter(urlQ, urlSort, urlOrder, urlFav);
    if (urlKey === lastSyncedFacetRef.current) return;
    lastSyncedFacetRef.current = urlKey;
    setQ(urlQ);
    setSortBy(urlSort);
    setOrder(urlOrder);
    setOnlyFav(urlFav);
  }, [searchParams, kind]);

  // Sync state -> URL (preserving kind & group)
  useEffect(() => {
    const stateKey = serializeFacetFilter(q, sortBy, order, onlyFav);
    if (stateKey === lastSyncedFacetRef.current) return;
    lastSyncedFacetRef.current = stateKey;
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (!next.get('kind') && kind !== 'tag') next.set('kind', kind);
        if (q) next.set('q', q);
        else next.delete('q');
        if (sortBy && sortBy !== 'count') next.set('sort', sortBy);
        else next.delete('sort');
        if (order !== 'desc') next.set('order', order);
        else next.delete('order');
        if (onlyFav && kind !== 'user_tag') next.set('fav', '1');
        else next.delete('fav');
        return next;
      },
      { replace: true },
    );
  }, [q, sortBy, order, onlyFav, kind, setSearchParams]);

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
    enabled: (!isUserTag || memoryAccess.enabled) && !bossMode,
  });

  const facets = useMemo(() => {
    const seen = new Set<string>();
    const out: FacetItem[] = [];
    for (const pg of facetsPages?.pages ?? []) {
      for (const it of pg.items) {
        const k = facetItemKey(it);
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

  const hasMore = Boolean(hasMoreFacets);
  const loadingMore = loadingMoreFacets;
  const loadMoreRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = loadMoreRef.current;
    if (!el || !hasMore || loadingMore) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          void fetchNextFacets();
        }
      },
      { rootMargin: '320px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [fetchNextFacets, hasMore, loadingMore]);

  const switchKind = (next: FacetKind) => {
    const nextFav = next === 'user_tag' ? false : onlyFav;
    lastSyncedFacetRef.current = serializeFacetFilter('', 'count', 'desc', nextFav);
    setQ('');
    setSortBy('count');
    setOrder('desc');
    if (next === 'user_tag') setOnlyFav(false);
    const sp: Record<string, string> = { kind: next };
    if (groupKey) sp.group = groupKey;
    if (nextFav) sp.fav = '1';
    setSearchParams(sp, { replace: true });
  };

  const handleToggleFav = async (e: React.MouseEvent, f: FacetItem) => {
    e.stopPropagation();
    const cur = Boolean(f.is_favorite ?? f.favorite);
    try {
      await toggleFacetFavorite(kind, f.id, !cur, f.name);
      pushToast(!cur ? `已收藏「${f.name}」` : `已取消收藏「${f.name}」`, 'accent');
      void qc.invalidateQueries({ queryKey: ['facets-page', kind] });
    } catch {
      pushToast('更新收藏状态失败', 'danger');
    }
  };

  const isLoading = isUserTag && !memoryAccess.enabled ? false : loadingFacets;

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
            {facetsTotal}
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
        </div>
      </div>

      <div role="group" aria-label="选择分类"
        className="grid grid-cols-3 sm:grid-cols-5 gap-1 sm:gap-1.5 p-1.5 rounded-2xl glass-bar edge-light-subtle">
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

      {/* 内容区 */}
      {errorFacets ? (
        <EmptyGlassState
          icon={<Tag className="w-6 h-6" />}
          title="分类列表加载失败"
          desc="请检查网络连接或服务端状态后重试。"
          action={
            <GlassCapsule size="sm" onClick={() => void refetchFacets()}>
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
            const fKey = facetItemKey(f);
            const coverUrl = f.cover && !failedImgs.has(f.cover) ? f.cover : '';
            const posters = posterUrlsOf(f).filter((p) => !failedImgs.has(p));
            const isFav = Boolean(f.is_favorite ?? f.favorite);
            const subParts = [`${f.count} 部`];
            if (Array.isArray(f.prefixes) && f.prefixes.length > 0) subParts.push(f.prefixes.join('/'));
            if (f.last_release) subParts.push(`最近 ${f.last_release}`);
            const returnQs = searchParams.toString();

            return (
              <div
                key={fKey}
                onClick={() =>
                  navigate(`/library?facetKind=${kind}&facetName=${encodeURIComponent(f.name)}`, {
                    state: {
                      returnTo: returnQs ? `/facets?${returnQs}` : `/facets?kind=${kind}`,
                      returnLabel: `返回${KIND_TABS.find((t) => t.key === kind)?.label || '分类'}`,
                    },
                  })
                }
                className="group relative h-[112px] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] bg-[var(--card-hi)] cursor-pointer transition-all"
              >
                {/* 铺满整条的海报墙（优先自定义封面，否则均分展示海报） */}
                <div className="absolute inset-0 flex bg-gradient-to-r from-[#1c1526] via-[#15121d] to-[#120f17]">
                  {coverUrl ? (
                    <QueuedImage
                      src={transport.resolveMediaUrl(coverUrl)}
                      alt={f.name}
                      loading="lazy"
                      onLoad={(e) => {
                        if (e.currentTarget.naturalWidth === 0) markImgFailed(coverUrl);
                      }}
                      onError={() => markImgFailed(coverUrl)}
                      className="w-full h-full object-cover group-hover:scale-[1.02] transition-transform duration-500"
                    />
                  ) : posters.length === 0 ? (
                    <div className="w-full h-full flex items-center justify-center text-2xl font-bold text-[var(--text-faint)]">
                      {kind === 'director' ? '导' : '厂'}
                    </div>
                  ) : (
                    posters.slice(0, 8).map((p, idx) => (
                      <QueuedImage
                        key={`${fKey}-lp-${idx}`}
                        src={transport.resolveMediaUrl(p)}
                        alt=""
                        loading="lazy"
                        onLoad={(e) => {
                          if (e.currentTarget.naturalWidth === 0) markImgFailed(p);
                        }}
                        onError={() => markImgFailed(p)}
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
                      {f.logo && !logoFailed[fKey] ? (
                        <QueuedImage
                          src={transport.resolveMediaUrl(f.logo)}
                          alt={f.name}
                          onLoad={(e) => {
                            if (e.currentTarget.naturalWidth === 0) {
                              setLogoFailed((prev) => ({ ...prev, [fKey]: true }));
                            }
                          }}
                          onError={() => setLogoFailed((prev) => ({ ...prev, [fKey]: true }))}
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
            const fKey = facetItemKey(f);
            const coverUrl = f.cover && !failedImgs.has(f.cover) ? f.cover : '';
            const posters = posterUrlsOf(f).filter((p) => !failedImgs.has(p));
            const isFav = Boolean(f.is_favorite ?? f.favorite);
            const returnQs = searchParams.toString();
            return (
              <div
                key={fKey}
                onClick={() => {
                  if (isUserTag) {
                    const tagId = Number(f.id);
                    if (!Number.isSafeInteger(tagId) || tagId <= 0) return;
                    if (memoryAccess.enabled) rememberPersonalTagName(memoryAccess.scope, tagId, f.name);
                    navigate(`/library?facetKind=user_tag_id&facetName=${tagId}`, {
                      state: {
                        returnTo: returnQs ? `/facets?${returnQs}` : '/facets?kind=user_tag',
                        returnLabel: '返回我的标签',
                      },
                    });
                    return;
                  }
                  navigate(`/library?facetKind=${kind}&facetName=${encodeURIComponent(f.name)}`, {
                    state: {
                      returnTo: returnQs ? `/facets?${returnQs}` : `/facets?kind=${kind}`,
                      returnLabel: `返回${KIND_TABS.find((t) => t.key === kind)?.label || '分类'}`,
                    },
                  });
                }}
                className="group relative h-[118px] rounded-xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] bg-[var(--card-hi)] cursor-pointer transition-all"
              >
                {/* 最多 3 张海报无缝并排铺满卡片 */}
                <div className="absolute inset-0 flex gap-[1px] bg-gradient-to-br from-[#22172c] via-[#171220] to-[#110e17]">
                  {coverUrl ? (
                    <QueuedImage
                      src={transport.resolveMediaUrl(coverUrl)}
                      alt={f.name}
                      loading="lazy"
                      onLoad={(e) => {
                        if (e.currentTarget.naturalWidth === 0) markImgFailed(coverUrl);
                      }}
                      onError={() => markImgFailed(coverUrl)}
                      className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                    />
                  ) : posters.length === 0 ? (
                    <div className="w-full h-full flex items-center justify-center text-xl font-bold text-[var(--text-faint)]">
                      {kind === 'series' ? '系' : '#'}
                    </div>
                  ) : (
                    posters.slice(0, 3).map((p, idx) => (
                      <QueuedImage
                        key={`${fKey}-fp-${idx}`}
                        src={transport.resolveMediaUrl(p)}
                        alt=""
                        loading="lazy"
                        onLoad={(e) => {
                          if (e.currentTarget.naturalWidth === 0) markImgFailed(p);
                        }}
                        onError={() => markImgFailed(p)}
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
            onClick={() => void fetchNextFacets()}
          >
            {loadingMore
              ? '正在加载更多…'
              : `加载更多（已显示 ${facets.length} / 共 ${facetsTotal}）`}
          </GlassCapsule>
        </div>
      ) : null}
    </div>
  );
};
