import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useNavigationType, useSearchParams } from 'react-router-dom';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowDownWideNarrow, ArrowUpNarrowWide, Heart, Layers, Search, SlidersHorizontal, Star, Users, X } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchSmartGroupsV1 } from '@/api/averaV1';
import { defaultActors } from '@/api/warmRoutes';
import { fetchActors } from '@/api/client';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, SkeletonBlock } from '@/components/ui/GlassKit';

const ACTOR_CT_TABS: Array<{ key: string; label: string }> = [
  { key: 'jav', label: '日本影片' },
  { key: 'western', label: '欧美' },
  { key: 'cn', label: '国产' },
  { key: 'all', label: '全部大类' },
];

const SORT_OPTIONS: Array<{ key: string; label: string }> = [
  { key: 'count', label: '作品数' },
  { key: 'my_rating', label: '我的评分' },
  { key: 'name', label: '姓名' },
  { key: 'birthday', label: '出生日期' },
  { key: 'height', label: '身高' },
  { key: 'cup', label: '罩杯' },
  { key: 'bust', label: '胸围' },
  { key: 'waist', label: '腰围' },
  { key: 'hip', label: '臀围' },
  { key: 'updated_at', label: '最近更新' },
];

const AGE_BANDS: Array<{ key: string; label: string; minAge?: number; maxAge?: number }> = [
  { key: '', label: '不限' },
  { key: '18-24', label: '18–24 岁', minAge: 18, maxAge: 24 },
  { key: '25-29', label: '25–29 岁', minAge: 25, maxAge: 29 },
  { key: '30-34', label: '30–34 岁', minAge: 30, maxAge: 34 },
  { key: '35+', label: '35 岁+', minAge: 35 },
];

const HEIGHT_BANDS: Array<{ key: string; label: string; min?: number; max?: number }> = [
  { key: '', label: '不限' },
  { key: '<155', label: '155 以下', max: 155 },
  { key: '155-162', label: '155–162', min: 155, max: 162 },
  { key: '163-169', label: '163–169', min: 163, max: 169 },
  { key: '170+', label: '170 以上', min: 170 },
];

const CUP_BANDS: Array<{ key: string; label: string; min?: string; max?: string }> = [
  { key: '', label: '不限' },
  { key: 'A-C', label: 'A–C', min: 'A', max: 'C' },
  { key: 'D-F', label: 'D–F', min: 'D', max: 'F' },
  { key: 'G+', label: 'G+', min: 'G' },
];

function ageBandToBirthday(bandKey: string): { birthdayMin?: string; birthdayMax?: string } {
  const b = AGE_BANDS.find((x) => x.key === bandKey);
  if (!b || (!b.minAge && !b.maxAge)) return {};
  const now = new Date();
  const fmt = (yrOffset: number) => `${now.getFullYear() - yrOffset}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  return {
    birthdayMin: b.maxAge ? fmt(b.maxAge + 1) : undefined,
    birthdayMax: b.minAge ? fmt(b.minAge) : undefined,
  };
}

type ActorReturn = {
  drawerOpen: boolean; rating: string; hasImageOnly: boolean; ageBand: string;
  heightBand: string; cupBand: string; birthplace: string; top: number;
};

export const ActorsPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const location = useLocation();
  const nav = useNavigationType();
  const { authUser, transportCfg } = useApp();
  const scope = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const entry = location.state?.underlayKey ?? location.key;
  const returnKey = useMemo(() => ['actors-return', scope, entry], [scope, entry]);
  const searchReturnKey = useMemo(() => ['actors-return', scope, location.search], [scope, location.search]);
  const [saved] = useState(() => {
    if (nav !== 'POP' || !scope) return undefined;
    return (
      qc.getQueryData<ActorReturn>(returnKey) ??
      qc.getQueryData<ActorReturn>(searchReturnKey)
    );
  });
  const [searchParams, setSearchParams] = useSearchParams();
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
  const [q, setQ] = useState(() => searchParams.get('q') || '');
  const [debouncedQ, setDebouncedQ] = useState(() => searchParams.get('q') || '');
  const [gender, setGender] = useState<'female' | 'male' | 'all'>(() => {
    const g = searchParams.get('gender');
    return g === 'female' || g === 'male' || g === 'all' ? g : defaultActors.gender;
  });
  const [contentType, setContentType] = useState<string>(() => searchParams.get('ct') || defaultActors.contentType);
  const [favOnly, setFavOnly] = useState(() => searchParams.get('fav') === '1');
  const [sort, setSort] = useState<string>(() => searchParams.get('sort') || defaultActors.sort);
  const [order, setOrder] = useState<'desc' | 'asc'>(() => (searchParams.get('order') === 'asc' ? 'asc' : defaultActors.order));
  const [drawerOpen, setDrawerOpen] = useState(saved?.drawerOpen ?? false);
  const [rating, setRating] = useState(saved?.rating ?? '');
  const [hasImageOnly, setHasImageOnly] = useState(saved?.hasImageOnly ?? false);
  const [ageBand, setAgeBand] = useState(saved?.ageBand ?? '');
  const [heightBand, setHeightBand] = useState(saved?.heightBand ?? '');
  const [cupBand, setCupBand] = useState(saved?.cupBand ?? '');
  const [birthplace, setBirthplace] = useState(saved?.birthplace ?? '');
  const [debouncedBirthplace, setDebouncedBirthplace] = useState(saved?.birthplace ?? '');
  const [hoveredActorId, setHoveredActorId] = useState<number | null>(null);
  const [brokenAvatars, setBrokenAvatars] = useState<Record<string, boolean>>({});
  const markAvatarBroken = useCallback((url: string) => {
    setBrokenAvatars((prev) => (prev[url] ? prev : { ...prev, [url]: true }));
  }, []);
  const { key: navKey } = useLocation();
  const [livePrefEnabled, setLivePrefEnabled] = useState(() => { try { return window.localStorage.getItem('avera.livePortrait.enabled') !== '0'; } catch { return true; } });
  const [prefersReducedMotion, setPrefersReducedMotion] = useState(() => { try { return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches); } catch { return false; } });
  const allowLivePortrait = livePrefEnabled && !prefersReducedMotion;
  useEffect(() => {
    const syncPref = () => { try { setLivePrefEnabled(window.localStorage.getItem('avera.livePortrait.enabled') !== '0'); } catch { setLivePrefEnabled(true); } };
    const onStorage = (e: StorageEvent) => { if (e.key === null || e.key === 'avera.livePortrait.enabled') syncPref(); };
    const onVisible = () => { if (document.visibilityState === 'visible') syncPref(); };
    let mq: MediaQueryList | null = null;
    try { mq = window.matchMedia?.('(prefers-reduced-motion: reduce)') ?? null; } catch { mq = null; }
    const onMotion = () => setPrefersReducedMotion(Boolean(mq?.matches));
    syncPref();
    onMotion();
    window.addEventListener('storage', onStorage);
    window.addEventListener('focus', syncPref);
    window.addEventListener('pageshow', syncPref);
    document.addEventListener('visibilitychange', onVisible);
    if (typeof mq?.addEventListener === 'function') mq.addEventListener('change', onMotion);
    else mq?.addListener?.(onMotion);
    return () => {
      window.removeEventListener('storage', onStorage);
      window.removeEventListener('focus', syncPref);
      window.removeEventListener('pageshow', syncPref);
      document.removeEventListener('visibilitychange', onVisible);
      if (typeof mq?.removeEventListener === 'function') mq.removeEventListener('change', onMotion);
      else mq?.removeListener?.(onMotion);
    };
  }, [navKey]);
  useEffect(() => { if (!allowLivePortrait) setHoveredActorId(null); }, [allowLivePortrait]);

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedQ(q.trim()), 250);
    return () => window.clearTimeout(t);
  }, [q]);

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedBirthplace(birthplace.trim()), 250);
    return () => window.clearTimeout(t);
  }, [birthplace]);

  // 同步核心筛选至 URL，确保从演员详情后退无损恢复状态
  useEffect(() => {
    const next = new URLSearchParams();
    if (groupKey) next.set('group', groupKey);
    if (debouncedQ) next.set('q', debouncedQ);
    if (contentType !== defaultActors.contentType) next.set('ct', contentType);
    if (gender !== defaultActors.gender) next.set('gender', gender);
    if (favOnly) next.set('fav', '1');
    if (sort !== defaultActors.sort) next.set('sort', sort);
    if (order !== defaultActors.order) next.set('order', order);
    if (next.toString() !== searchParams.toString()) {
      setSearchParams(next, { replace: true });
    }
  }, [groupKey, debouncedQ, contentType, gender, favOnly, sort, order, searchParams, setSearchParams]);

  const activeFilterCount =
    (rating ? 1 : 0) +
    (hasImageOnly ? 1 : 0) +
    (ageBand ? 1 : 0) +
    (heightBand ? 1 : 0) +
    (gender !== 'male' && cupBand ? 1 : 0) +
    (debouncedBirthplace ? 1 : 0);

  const queryParams = useMemo(() => {
    const bd = ageBandToBirthday(ageBand);
    const hb = HEIGHT_BANDS.find((x) => x.key === heightBand);
    const cb = gender !== 'male' ? CUP_BANDS.find((x) => x.key === cupBand) : undefined;
    return {
      q: debouncedQ,
      gender,
      contentType,
      favorite: favOnly,
      sort,
      order,
      rating: rating || undefined,
      hasImage: hasImageOnly ? true : undefined,
      birthdayMin: bd.birthdayMin,
      birthdayMax: bd.birthdayMax,
      heightMin: hb?.min,
      heightMax: hb?.max,
      cupMin: cb?.min,
      cupMax: cb?.max,
      birthplace: debouncedBirthplace || undefined,
      groupKey: groupKey || undefined,
    };
  }, [debouncedQ, gender, contentType, favOnly, sort, order, rating, hasImageOnly, ageBand, heightBand, cupBand, debouncedBirthplace, groupKey]);

  const PAGE_SIZE = 60;
  const { data, isLoading, isError, refetch, fetchNextPage, hasNextPage, isFetchingNextPage } = useInfiniteQuery({
    queryKey: ['actors', queryParams],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchActors({ ...queryParams, limit: PAGE_SIZE, offset: pageParam }),
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, p) => sum + p.items.length, 0);
      return loaded < (lastPage.total || 0) ? loaded : undefined;
    },
  });

  const items = useMemo(() => (data?.pages ?? []).flatMap((p) => p.items), [data]);
  const total = data?.pages?.[0]?.total ?? items.length;

  const restored = useRef(false);
  const scrollYRef = useRef<number>(saved?.top ?? 0);
  const scrollInputAtRef = useRef<number>(0);
  const stateSnapshotRef = useRef({
    drawerOpen,
    rating,
    hasImageOnly,
    ageBand,
    heightBand,
    cupBand,
    birthplace,
  });
  stateSnapshotRef.current = {
    drawerOpen,
    rating,
    hasImageOnly,
    ageBand,
    heightBand,
    cupBand,
    birthplace,
  };

  React.useLayoutEffect(() => {
    if (!saved || restored.current || !items.length) return;
    restored.current = true;
    scrollYRef.current = saved.top;
    window.scrollTo(0, saved.top);
  }, [saved, items.length]);

  useEffect(() => {
    if (!scope) return;
    const persistReturn = (top: number) => {
      const snap: ActorReturn = { ...stateSnapshotRef.current, top };
      qc.setQueryData<ActorReturn>(returnKey, snap);
      qc.setQueryData<ActorReturn>(searchReturnKey, snap);
    };
    const markUserScrollIntent = () => {
      scrollInputAtRef.current = Date.now();
    };
    const onScroll = () => {
      const y = window.scrollY;
      if (y > 0 || Date.now() - scrollInputAtRef.current < 400) {
        scrollYRef.current = y;
        persistReturn(y);
      }
    };
    window.addEventListener('wheel', markUserScrollIntent, { passive: true });
    window.addEventListener('touchmove', markUserScrollIntent, { passive: true });
    window.addEventListener('keydown', markUserScrollIntent, { passive: true });
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      window.removeEventListener('wheel', markUserScrollIntent);
      window.removeEventListener('touchmove', markUserScrollIntent);
      window.removeEventListener('keydown', markUserScrollIntent);
      window.removeEventListener('scroll', onScroll);
    };
  }, [qc, scope, returnKey, searchReturnKey]);

  React.useLayoutEffect(() => {
    if (!scope) return;
    const remember = () => {
      const top = window.scrollY > 0 ? window.scrollY : scrollYRef.current;
      const snapshot: ActorReturn = {
        drawerOpen,
        rating,
        hasImageOnly,
        ageBand,
        heightBand,
        cupBand,
        birthplace,
        top,
      };
      qc.setQueryData<ActorReturn>(returnKey, snapshot);
      qc.setQueryData<ActorReturn>(searchReturnKey, snapshot);
    };
    remember();
    return () => { remember(); };
  }, [qc, scope, returnKey, searchReturnKey, drawerOpen, rating, hasImageOnly, ageBand, heightBand, cupBand, birthplace]);

  const resetFilters = () => {
    setRating('');
    setHasImageOnly(false);
    setAgeBand('');
    setHeightBand('');
    setCupBand('');
    setBirthplace('');
  };

  return (
    <div className="space-y-4">
      <AmbientBackdrop />
      {/* 顶部两层清晰布局：第一层标题+大类，第二层搜索与快捷过滤 */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-bold text-white tracking-tight">演员</h1>
            <span className="text-xs text-[var(--text-dim)] tabular-nums">{total} 位</span>
            {groupKey ? (
              <button
                type="button"
                onClick={clearGroupScope}
                title="点击清除分组范围，切回全库演员"
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)] hover:brightness-110 cursor-pointer"
              >
                <Layers className="w-3 h-3" />
                <span>分组：{activeGroup ? `${activeGroup.icon || ''} ${activeGroup.name}`.trim() : groupKey}</span>
                <X className="w-3 h-3" />
              </button>
            ) : null}
          </div>
          <div className="flex items-center gap-1 p-1 rounded-full glass-bar edge-light-subtle">
            {ACTOR_CT_TABS.map((ct) => (
              <GlassCapsule
                key={ct.key}
                size="sm"
                active={contentType === ct.key}
                onClick={() => setContentType(ct.key)}
              >
                {ct.label}
              </GlassCapsule>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[180px] max-w-xs">
            <Search className="w-4 h-4 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="搜索演员姓名或别名…"
              className="pl-9 pr-8 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)] w-full"
            />
            {q ? (
              <button
                type="button"
                aria-label="清空搜索"
                onClick={() => setQ('')}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-faint)] hover:text-white cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            ) : null}
          </div>
          {(['female', 'male', 'all'] as const).map((g) => (
            <GlassCapsule key={g} size="sm" active={gender === g} onClick={() => setGender(g)}>
              {g === 'female' ? '女演员' : g === 'male' ? '男演员' : '全部性别'}
            </GlassCapsule>
          ))}
          <GlassCapsule size="sm" active={favOnly} onClick={() => setFavOnly((v) => !v)}>
            <Heart className={`w-3.5 h-3.5 ${favOnly ? 'fill-current' : ''}`} /> 仅收藏
          </GlassCapsule>
          <select
            aria-label="演员排序"
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            className="px-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white cursor-pointer"
          >
            {SORT_OPTIONS.map((o) => (
              <option key={o.key} value={o.key} className="bg-[var(--bg-raised)] text-white">
                按{o.label}
              </option>
            ))}
          </select>
          <GlassCapsule
            size="sm"
            onClick={() => setOrder((o) => (o === 'desc' ? 'asc' : 'desc'))}
            title={order === 'desc' ? '降序' : '升序'}
          >
            {order === 'desc' ? <ArrowDownWideNarrow className="w-3.5 h-3.5" /> : <ArrowUpNarrowWide className="w-3.5 h-3.5" />}
          </GlassCapsule>
          <GlassCapsule size="sm" active={drawerOpen || activeFilterCount > 0} onClick={() => setDrawerOpen((v) => !v)}>
            <SlidersHorizontal className="w-3.5 h-3.5" /> 筛选{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}
          </GlassCapsule>
        </div>
      </div>

      {/* 折叠式多维筛选抽屉 */}
      {drawerOpen ? (
        <div className="glass-card p-4 space-y-3 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[var(--text-dim)] w-14 shrink-0">评分</span>
            {([
              { k: '', l: '不限' },
              { k: '5', l: '★5' },
              { k: '4', l: '★4+' },
              { k: '3', l: '★3+' },
              { k: 'none', l: '未评分' },
            ] as const).map((r) => (
              <GlassCapsule key={r.k || 'all'} size="sm" active={rating === r.k} onClick={() => setRating(r.k)}>
                {r.l}
              </GlassCapsule>
            ))}
            <GlassCapsule size="sm" active={hasImageOnly} onClick={() => setHasImageOnly((v) => !v)}>
              仅看有头像
            </GlassCapsule>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[var(--text-dim)] w-14 shrink-0">年龄</span>
            {AGE_BANDS.map((b) => (
              <GlassCapsule key={b.key || 'all'} size="sm" active={ageBand === b.key} onClick={() => setAgeBand(b.key)}>
                {b.label}
              </GlassCapsule>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[var(--text-dim)] w-14 shrink-0">身高</span>
            {HEIGHT_BANDS.map((b) => (
              <GlassCapsule key={b.key || 'all'} size="sm" active={heightBand === b.key} onClick={() => setHeightBand(b.key)}>
                {b.label}
              </GlassCapsule>
            ))}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {gender !== 'male' ? (
                <>
                  <span className="text-[var(--text-dim)] w-14 shrink-0">罩杯</span>
                  {CUP_BANDS.map((b) => (
                    <GlassCapsule key={b.key || 'all'} size="sm" active={cupBand === b.key} onClick={() => setCupBand(b.key)}>
                      {b.label}
                    </GlassCapsule>
                  ))}
                </>
              ) : null}
              <input
                value={birthplace}
                onChange={(e) => setBirthplace(e.target.value)}
                placeholder="出生地关键词（如 东京）…"
                className="px-3 py-1 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white w-44"
              />
            </div>
            {activeFilterCount > 0 ? (
              <button type="button" onClick={resetFilters} className="text-[var(--ink)] hover:underline cursor-pointer">
                清空筛选
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      {isError ? (
        <EmptyGlassState
          icon={<Users className="w-6 h-6" />}
          title="演员列表加载失败"
          desc="请检查网络连接或服务端状态后重试。"
          action={
            <GlassCapsule size="sm" onClick={() => void refetch()}>
              重试加载
            </GlassCapsule>
          }
        />
      ) : isLoading ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {Array.from({ length: 12 }).map((_, i) => (
            <SkeletonBlock key={i} className="aspect-square rounded-2xl" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <EmptyGlassState
          icon={<Users className="w-6 h-6" />}
          title="未找到匹配演员"
          desc={q || favOnly || activeFilterCount > 0 ? '可以放宽筛选条件或清空搜索词再看。' : undefined}
          action={
            q || favOnly || activeFilterCount > 0 ? (
              <GlassCapsule
                size="sm"
                onClick={() => {
                  setQ('');
                  setFavOnly(false);
                  resetFilters();
                }}
              >
                重置全部筛选
              </GlassCapsule>
            ) : undefined
          }
        />
      ) : (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
            {items.map((actor) => {
              const livePortrait = actor.live_portrait?.trim() ? transport.resolveMediaUrl(actor.live_portrait.trim()) : '';
              const avatar = [actor.image, actor.avatar]
                .map((src) => (src?.trim() ? transport.resolveMediaUrl(src.trim()) : ''))
                .find((url) => Boolean(url) && (!livePortrait || url !== livePortrait)) || '';
              const showLive = Boolean(allowLivePortrait && livePortrait && hoveredActorId === actor.id);
              const extra = actor as typeof actor & { myRating?: number; bust?: number; waist?: number; hip?: number; height?: number };
              const bwh =
                extra.bust && extra.waist && extra.hip
                  ? `B${extra.bust} W${extra.waist} H${extra.hip}`
                  : '';
              return (
                <div
                  key={actor.id}
                  data-actor-id={actor.id}
                  role="link" tabIndex={0}
                  onKeyDown={(e) => { if (e.key === 'Enter') navigate(`/actors/${actor.id}`); }}
                  onClick={() => navigate(`/actors/${actor.id}`)}
                  onMouseEnter={() => allowLivePortrait && livePortrait && setHoveredActorId(actor.id)}
                  onMouseLeave={() => setHoveredActorId((cur) => (cur === actor.id ? null : cur))}
                  className="group glass-card p-3 flex flex-col items-center text-center cursor-pointer"
                >
                  <div className="relative w-full aspect-square rounded-2xl overflow-hidden bg-black/40 border border-[var(--stroke)] mb-3">
                    {avatar && !brokenAvatars[avatar] ? (
                      <img
                        ref={(img) => {
                          if (img && img.complete && img.naturalWidth === 0) {
                            queueMicrotask(() => markAvatarBroken(avatar));
                          }
                        }}
                        src={avatar}
                        alt={actor.name}
                        loading="lazy"
                        onLoad={(e) => {
                          if (e.currentTarget.naturalWidth === 0) markAvatarBroken(avatar);
                        }}
                        onError={() => markAvatarBroken(avatar)}
                        className="w-full h-full object-cover object-top group-hover:scale-105 transition-transform duration-500"
                      />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-2xl font-bold text-[var(--text-faint)]">
                        {actor.name.slice(0, 1)}
                      </div>
                    )}
                    {showLive ? (
                      <img
                        src={livePortrait}
                        alt=""
                        aria-hidden="true"
                        className="absolute inset-0 w-full h-full object-cover object-top transition-opacity duration-300"
                        onError={(e) => { e.currentTarget.hidden = true; }}
                      />
                    ) : null}
                    {livePortrait ? (
                      <span
                        title={allowLivePortrait ? '悬停预览动态肖像' : '已有动态肖像，当前按静态显示'}
                        className="absolute bottom-2 left-2 px-1.5 py-0.5 rounded-full bg-black/60 backdrop-blur-md border border-white/15 text-[9px] font-semibold tracking-wider uppercase text-white/90 inline-flex items-center gap-1"
                      >
                        <span className={`w-1.5 h-1.5 rounded-full bg-[var(--accent)] ${showLive ? 'animate-pulse' : 'opacity-80'}`} />
                        LIVE
                      </span>
                    ) : null}
                    {extra.myRating && extra.myRating > 0 ? (
                      <span className="absolute top-2 left-2 px-1.5 py-0.5 rounded-full bg-black/65 backdrop-blur-md text-[10px] font-bold text-[var(--gold)] inline-flex items-center gap-0.5">
                        <Star className="w-2.5 h-2.5 fill-current" /> {extra.myRating}
                      </span>
                    ) : null}
                    {actor.favorite ? (
                      <span className="absolute top-2 right-2 w-6 h-6 rounded-full bg-black/60 backdrop-blur-md flex items-center justify-center text-[var(--accent)]">
                        <Heart className="w-3.5 h-3.5 fill-current" />
                      </span>
                    ) : null}
                  </div>
                  <div className="text-sm font-semibold text-white group-hover:text-[var(--ink)] transition-colors truncate w-full">
                    {actor.name}
                  </div>
                  <div className="text-[11px] text-[var(--text-dim)] mt-0.5 tabular-nums truncate w-full">
                    {actor.count ?? actor.media_count ?? 0} 部
                    {extra.height ? ` · ${extra.height}cm` : ''}
                    {actor.cup ? ` · ${actor.cup}罩杯` : ''}
                  </div>
                  {bwh ? (
                    <div className="text-[10px] text-[var(--text-faint)] mt-0.5 tabular-nums truncate w-full">
                      {bwh}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>

          {hasNextPage ? (
            <div className="flex justify-center pt-2">
              <GlassCapsule onClick={() => void fetchNextPage()} disabled={isFetchingNextPage}>
                {isFetchingNextPage ? '加载中…' : `加载更多 (${items.length} / ${total})`}
              </GlassCapsule>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
};
