import React, { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useInfiniteQuery } from '@tanstack/react-query';
import { ArrowDownWideNarrow, ArrowUpNarrowWide, Heart, Search, SlidersHorizontal, Star, Users } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { defaultActors } from '@/api/warmRoutes';
import { fetchActors } from '@/api/client';
import { EmptyGlassState, GlassCapsule, SkeletonBlock } from '@/components/ui/GlassKit';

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

export const ActorsPage: React.FC = () => {
  const navigate = useNavigate();
  const [q, setQ] = useState('');
  const [gender, setGender] = useState<'female' | 'male' | 'all'>(defaultActors.gender);
  const [contentType, setContentType] = useState<string>(defaultActors.contentType);
  const [favOnly, setFavOnly] = useState(false);
  const [sort, setSort] = useState<string>(defaultActors.sort);
  const [order, setOrder] = useState<'desc' | 'asc'>(defaultActors.order);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [rating, setRating] = useState('');
  const [hasImageOnly, setHasImageOnly] = useState(false);
  const [ageBand, setAgeBand] = useState('');
  const [heightBand, setHeightBand] = useState('');
  const [cupBand, setCupBand] = useState('');
  const [birthplace, setBirthplace] = useState('');
  const [hoveredActorId, setHoveredActorId] = useState<number | null>(null);

  const activeFilterCount =
    (rating ? 1 : 0) +
    (hasImageOnly ? 1 : 0) +
    (ageBand ? 1 : 0) +
    (heightBand ? 1 : 0) +
    (cupBand ? 1 : 0) +
    (birthplace.trim() ? 1 : 0);

  const queryParams = useMemo(() => {
    const bd = ageBandToBirthday(ageBand);
    const hb = HEIGHT_BANDS.find((x) => x.key === heightBand);
    const cb = CUP_BANDS.find((x) => x.key === cupBand);
    return {
      q,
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
      birthplace: birthplace.trim() || undefined,
    };
  }, [q, gender, contentType, favOnly, sort, order, rating, hasImageOnly, ageBand, heightBand, cupBand, birthplace]);

  const PAGE_SIZE = 60;
  const { data, isLoading, fetchNextPage, hasNextPage, isFetchingNextPage } = useInfiniteQuery({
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

  const resetFilters = () => {
    setRating('');
    setHasImageOnly(false);
    setAgeBand('');
    setHeightBand('');
    setCupBand('');
    setBirthplace('');
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-baseline gap-2">
            <h1 className="text-2xl font-bold text-white tracking-tight">演员</h1>
            <span className="text-xs text-[var(--text-dim)] tabular-nums">{total} 位</span>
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
          <div className="relative">
            <Search className="w-4 h-4 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="搜索演员姓名或别名…"
              className="pl-9 pr-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)] w-48"
            />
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
              <option key={o.key} value={o.key} className="bg-[#141219] text-white">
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
              <span className="text-[var(--text-dim)] w-14 shrink-0">罩杯</span>
              {CUP_BANDS.map((b) => (
                <GlassCapsule key={b.key || 'all'} size="sm" active={cupBand === b.key} onClick={() => setCupBand(b.key)}>
                  {b.label}
                </GlassCapsule>
              ))}
              <input
                value={birthplace}
                onChange={(e) => setBirthplace(e.target.value)}
                placeholder="出生地关键词（如 东京）…"
                className="ml-2 px-3 py-1 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white w-44"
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

      {isLoading ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
          {Array.from({ length: 12 }).map((_, i) => (
            <SkeletonBlock key={i} className="aspect-[3/4]" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <EmptyGlassState icon={<Users className="w-6 h-6" />} title="未找到匹配演员" />
      ) : (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
            {items.map((actor) => {
              const avatar = transport.resolveMediaUrl(actor.image || actor.avatar);
              const livePortrait = actor.live_portrait ? transport.resolveMediaUrl(actor.live_portrait) : '';
              const showLive = Boolean(livePortrait && hoveredActorId === actor.id);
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
                  onMouseEnter={() => livePortrait && setHoveredActorId(actor.id)}
                  onMouseLeave={() => setHoveredActorId((cur) => (cur === actor.id ? null : cur))}
                  className="group glass-card p-3 flex flex-col items-center text-center cursor-pointer"
                >
                  <div className="relative w-full aspect-square rounded-2xl overflow-hidden bg-black/40 border border-[var(--stroke)] mb-3">
                    {avatar ? (
                      <img
                        src={avatar}
                        alt={actor.name}
                        loading="lazy"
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
                        title="悬停预览动态肖像"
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
