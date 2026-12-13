import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BookOpen,
  ChevronRight,
  FolderOpen,
  Image as ImageIcon,
  Info,
  Layers,
  Play,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Upload,
  Wand2,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  buildFacetCoverGif,
  deleteCoverAny,
  fetchHome,
  fetchPlotTags,
  uploadCoverAny,
  type HeroPoolFilter,
} from '@/api/client';
import { fetchSmartGroupsV1, normalizeHomeModules } from '@/api/averaV1';
import { formatTime } from '@/adapters/player';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import { formatDisplayTitle, MarkBadges } from '@/components/media/MarkBadges';
import { useApp } from '@/state/appStore';

export const HomePage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { cloudPrefs, authUser, pushToast } = useApp();
  const isAdmin = !authUser || authUser.role === 'admin';
  const [heroIdx, setHeroIdx] = useState(0);
  const [deckTab, setDeckTab] = useState<'recommend' | 'plot'>('recommend');
  const [reasonsOpen, setReasonsOpen] = useState(false);
  const [poolOpen, setPoolOpen] = useState(false);
  const [heroPool, setHeroPoolState] = useState<HeroPoolFilter>(() => {
    try {
      const raw = localStorage.getItem('avera_hero_pool_filter');
      return raw ? (JSON.parse(raw) as HeroPoolFilter) : {};
    } catch {
      return {};
    }
  });
  const setHeroPool = (next: HeroPoolFilter) => {
    setHeroPoolState(next);
    try {
      localStorage.setItem('avera_hero_pool_filter', JSON.stringify(next));
    } catch {
      // ignore
    }
  };
  const [libCoverMenuId, setLibCoverMenuId] = useState<number | null>(null);
  const [libCoverBusy, setLibCoverBusy] = useState<number | null>(null);
  const [heroRatios, setHeroRatios] = useState<Record<string, number>>({});
  const coverFileRef = useRef<HTMLInputElement | null>(null);
  const uploadTargetKeyRef = useRef<string>('');
  const [catalogMode, setCatalogModeState] = useState<'modern' | 'classic'>(() => {
    try {
      const saved = localStorage.getItem('avera_home_catalog_mode');
      if (saved === 'classic' || saved === 'modern') return saved;
    } catch {
      // ignore
    }
    return 'modern';
  });
  const setCatalogMode = (next: 'modern' | 'classic') => {
    setCatalogModeState(next);
    try {
      localStorage.setItem('avera_home_catalog_mode', next);
    } catch {
      // ignore
    }
  };

  const orderedModules = React.useMemo(
    () => normalizeHomeModules(cloudPrefs.home_modules),
    [cloudPrefs.home_modules],
  );

  const { data: home, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ['home', heroPool],
    queryFn: () => fetchHome(false, heroPool),
  });

  const { data: smartGroups = [] } = useQuery({
    queryKey: ['smart-groups'],
    queryFn: fetchSmartGroupsV1,
    enabled: !transport.isDemoMode(),
  });

  const { data: plotTags = [] } = useQuery({
    queryKey: ['home-plot-tags'],
    queryFn: () => fetchPlotTags(''),
  });

  const heroes = home?.hero?.length ? home.hero : home?.banners ?? [];
  const activeHero = heroes[heroIdx % Math.max(1, heroes.length)];

  const artwork = transport.resolveMediaUrl(activeHero?.fanart || activeHero?.poster);
  const artworkRatio = artwork ? heroRatios[artwork] : undefined;
  const heroIsPortrait = typeof artworkRatio === 'number' && artworkRatio < 1.25;
  const handleHeroImgLoad = (e: React.SyntheticEvent<HTMLImageElement>) => {
    const { naturalWidth, naturalHeight } = e.currentTarget;
    if (!artwork || !naturalWidth || !naturalHeight) return;
    const ratio = naturalWidth / naturalHeight;
    setHeroRatios((prev) => (prev[artwork] === ratio ? prev : { ...prev, [artwork]: ratio }));
  };
  const heroRuntimeMin = activeHero?.runtime ? Math.round(activeHero.runtime / 60) : activeHero?.duration ? Math.round(activeHero.duration / 60) : 0;
  const heroMeta = [
    activeHero?.studio,
    (activeHero?.release_date || activeHero?.release)?.slice(0, 4),
    heroRuntimeMin > 0 ? `${heroRuntimeMin} 分钟` : '',
  ].filter(Boolean);
  const heroPoolActive = Boolean(heroPool.pstate || heroPool.pyear_from || heroPool.ptag || heroPool.pmin_score);
  const emptySetup = home && (home.is_empty_setup || (
    !home.libraries?.length && !home.content_categories?.length && !heroes.length && !home.latest?.length
    && !home.continue?.length && !home.recommend?.length && !home.rows?.some(row => row.items.length)
  ));

  useEffect(() => {
    if (heroes.length <= 1) return;
    const id = window.setInterval(() => {
      setHeroIdx((i) => (i + 1) % heroes.length);
    }, 8500);
    return () => window.clearInterval(id);
  }, [heroes.length]);

  const handleRefreshHero = async () => {
    try {
      const fresh = await fetchHome(true, heroPool);
      qc.setQueryData(['home', heroPool], fresh);
      setHeroIdx(0);
    } catch {
      pushToast('暂时无法更换推荐，请稍后再试', 'danger');
    }
  };

  if (isLoading && !home) {
    return (
      <div className="space-y-8">
        <SkeletonBlock className="w-full h-[380px] md:h-[440px] rounded-3xl" />
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <SkeletonBlock key={i} className="aspect-[116/164]" />
          ))}
        </div>
      </div>
    );
  }

  const homeGroups = smartGroups.filter((g) => g.pinned !== false && g.visibility_mode !== 'private');
  const categories = home?.content_categories ?? [];
  const hasModern = categories.length > 0 || homeGroups.length > 0;
  const activeMode = hasModern ? catalogMode : 'classic';
  const displayRows =
    activeMode === 'modern' && (home?.category_rows?.length ?? 0) > 0
      ? (home?.category_rows ?? [])
      : (home?.rows ?? []);

  const sections: Record<string, React.ReactNode> = {
    hero: activeHero ? (
      <section className="min-h-[340px] md:h-[380px] lg:h-[410px] rounded-3xl overflow-hidden border border-[var(--stroke)] relative bg-[#0B0B0F] flex flex-col md:flex-row md:items-center">
        <img
          src={artwork}
          alt=""
          aria-hidden="true"
          className="absolute inset-0 w-full h-full object-cover opacity-35 blur-2xl scale-110 pointer-events-none"
        />
        <div className="absolute inset-0 opacity-35 pointer-events-none" style={{
          background: `radial-gradient(ellipse at 28% 82%, ${activeHero.palette?.dominant || 'var(--accent)'}, transparent 66%)`,
        }} />
        {/* 桌面端右侧视觉舞台：横图按真实比例完整贴右羽化（零裁切），竖图/方图自动切换浮雕海报卡（绝不砍头） */}
        {heroIsPortrait ? (
          <div className="hidden md:flex absolute inset-y-0 right-0 w-[44%] items-center justify-center pt-14 pb-6 pr-8 pointer-events-none z-10">
            <img
              key={`${activeHero.id}-port`}
              src={artwork}
              alt={activeHero.title || activeHero.number || ''}
              onLoad={handleHeroImgLoad}
              onClick={() => navigate(`/item/${activeHero.id}`)}
              className="pointer-events-auto cursor-pointer h-full max-h-[324px] w-auto max-w-full object-contain rounded-2xl shadow-[0_24px_60px_rgba(0,0,0,0.75)] ring-1 ring-white/20 hover:scale-[1.03] transition-transform duration-300"
            />
          </div>
        ) : (
          <div className="hidden md:flex absolute inset-y-0 right-0 w-[66%] items-center justify-end pointer-events-none">
            <img
              key={`${activeHero.id}-land`}
              src={artwork}
              alt={activeHero.title || activeHero.number || ''}
              onLoad={handleHeroImgLoad}
              onClick={() => navigate(`/item/${activeHero.id}`)}
              className="pointer-events-auto cursor-pointer h-full w-auto max-w-full object-contain object-right"
              style={{
                maskImage: 'linear-gradient(to right, transparent 0%, black 18%, black 100%)',
                WebkitMaskImage: 'linear-gradient(to right, transparent 0%, black 18%, black 100%)',
              }}
            />
          </div>
        )}
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/75 via-black/25 to-transparent md:bg-gradient-to-r md:from-black/75 md:via-black/30 md:to-transparent" />
        {/* 移动端完整展示区 */}
        <div className="md:hidden relative z-10 w-full flex justify-center pt-14 px-5">
          <img
            key={`${activeHero.id}-mob`}
            src={artwork}
            alt={activeHero.title || activeHero.number || ''}
            onLoad={handleHeroImgLoad}
            onClick={() => navigate(`/item/${activeHero.id}`)}
            className={
              heroIsPortrait
                ? 'cursor-pointer h-[220px] w-auto max-w-full object-contain rounded-2xl shadow-2xl ring-1 ring-white/20'
                : 'cursor-pointer w-full max-h-[220px] object-contain rounded-2xl shadow-xl ring-1 ring-white/15'
            }
          />
        </div>
        <div className="absolute top-4 right-4 z-20 flex items-center gap-2">
          <div className="relative">
            <GlassCapsule
              size="sm"
              active={poolOpen || heroPoolActive}
              onClick={() => setPoolOpen((v) => !v)}
              title="自定义顶部随手翻到挑片范围"
              className="!bg-black/45 backdrop-blur-md"
            >
              <SlidersHorizontal className="w-3.5 h-3.5" /> 挑片范围
            </GlassCapsule>
            {poolOpen ? (
              <div className="absolute right-0 mt-2 w-72 rounded-2xl bg-[#141219]/95 backdrop-blur-xl border border-[var(--stroke-hi)] p-3.5 shadow-2xl space-y-3 text-xs z-30">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-white">横幅自由挑片范围</span>
                  {heroPoolActive ? (
                    <button
                      type="button"
                      onClick={() => setHeroPool({})}
                      className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      重置
                    </button>
                  ) : null}
                </div>
                <div className="flex flex-wrap gap-1">
                  {([
                    { k: '', l: '全部' },
                    { k: 'unwatched', l: '未看' },
                    { k: 'fav', l: '收藏' },
                    { k: 'rated', l: '已评分' },
                  ] as const).map((st) => (
                    <GlassCapsule
                      key={st.k || 'all'}
                      size="sm"
                      active={(heroPool.pstate || '') === st.k}
                      onClick={() => setHeroPool({ ...heroPool, pstate: st.k })}
                    >
                      {st.l}
                    </GlassCapsule>
                  ))}
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="number"
                    min={1990}
                    max={2030}
                    placeholder="起始年份"
                    value={heroPool.pyear_from || ''}
                    onChange={(e) => setHeroPool({ ...heroPool, pyear_from: Number(e.target.value) || undefined })}
                    className="w-28 px-2.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                  />
                  <input
                    placeholder="指定标签…"
                    value={heroPool.ptag || ''}
                    onChange={(e) => setHeroPool({ ...heroPool, ptag: e.target.value })}
                    className="flex-1 min-w-0 px-2.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                  />
                </div>
                <div className="flex justify-end">
                  <PrimaryCta size="sm" onClick={() => setPoolOpen(false)}>应用范围</PrimaryCta>
                </div>
              </div>
            ) : null}
          </div>
          <GlassCapsule
            size="sm"
            edgeLight
            onClick={() => void handleRefreshHero()}
            title="刷新随机推荐池"
            className="!bg-black/45 backdrop-blur-md"
          >
            <Wand2 className={`w-3.5 h-3.5 text-[var(--ink)] ${isFetching ? 'animate-spin' : ''}`} />
            随手翻到 · 换一批
          </GlassCapsule>
        </div>
        <div className="relative z-10 max-w-xl md:w-[54%] p-5 md:p-7 lg:p-9 space-y-3.5">
          <div className="flex flex-wrap items-center gap-2">
            {activeHero.number && <span className="px-2.5 py-0.5 rounded-full text-xs font-bold tracking-wider bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)] tabular-nums">
              {activeHero.number}
            </span>}
            <MarkBadges
              marks={activeHero.marks}
              hasChapters={Boolean(activeHero.has_chapters)}
              isOffline={activeHero.is_online === false}
              size="sm"
            />
            {heroMeta.length ? (
              <span className="text-xs text-white/75">{heroMeta.join(' · ')}</span>
            ) : null}
          </div>
          <h1 className="text-2xl lg:text-3xl xl:text-4xl font-bold tracking-tight text-white leading-tight line-clamp-2 pill-shadow-text">
            {formatDisplayTitle(activeHero, ['title'], true)}
          </h1>
          {activeHero.plot ? (
            <p className="text-xs md:text-sm text-white/75 line-clamp-2 leading-relaxed max-w-xl">
              {activeHero.plot}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <PrimaryCta
              size="lg"
              onClick={() =>
                navigate(
                  (activeHero.position || 0) > 10
                    ? `/play/${activeHero.id}?t=${Math.floor(activeHero.position || 0)}`
                    : `/play/${activeHero.id}`,
                )
              }
            >
              <Play className="w-4 h-4 fill-current" /> {(activeHero.position || 0) > 10 ? '继续播放' : '立即播放'}
            </PrimaryCta>
            <GlassCapsule size="lg" edgeLight onClick={() => navigate(`/item/${activeHero.id}`)}>
              <Info className="w-4 h-4" /> 查看详情
            </GlassCapsule>
            {activeHero.has_chapters || activeHero.has_story ? (
              <GlassCapsule size="lg" onClick={() => navigate(`/story/${activeHero.id}`)}>
                <BookOpen className="w-4 h-4 text-[var(--ink)]" /> 视觉小说
              </GlassCapsule>
            ) : null}
          </div>
          {heroes.length > 1 ? (
            <div className="flex items-center gap-1.5 pt-2">
              {heroes.slice(0, 6).map((h, i) => (
                <button
                  key={h.id}
                  type="button"
                  aria-label={`切换到 ${h.number}`}
                  onClick={() => setHeroIdx(i)}
                  className={[
                    'h-1.5 rounded-full transition-all cursor-pointer',
                    i === heroIdx % heroes.length
                      ? 'w-7 bg-[var(--accent-2)]'
                      : 'w-2 bg-white/30 hover:bg-white/60',
                  ].join(' ')}
                />
              ))}
            </div>
          ) : null}
        </div>
      </section>
    ) : null,

    continue: home?.continue && home.continue.length > 0 ? (
      <section>
        <SectionHeader
          title="继续观看"
          action={
            <GlassCapsule size="sm" onClick={() => navigate('/mine?tab=history')}>
              全部记录 <ChevronRight className="w-3.5 h-3.5" />
            </GlassCapsule>
          }
        />
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {home.continue.slice(0, 4).map((item) => {
            const pct =
              item.duration && item.position
                ? Math.min(100, Math.round((item.position / item.duration) * 100))
                : 0;
            return (
              <div
                key={item.id}
                className="group glass-card overflow-hidden"
              >
                <button type="button" aria-label={`续播 ${item.title || item.number}`}
                  onClick={() => navigate(`/play/${item.id}?t=${Math.floor(item.position || 0)}`)}
                  className="block w-full relative aspect-video bg-black/50 overflow-hidden cursor-pointer"
                >
                  <img
                    src={transport.resolveMediaUrl(item.fanart || item.poster)}
                    alt={item.title}
                    className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                  />
                  <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-transparent" />
                  <div className="absolute inset-0 flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity">
                    <span className="w-11 h-11 rounded-full cta-gem flex items-center justify-center">
                      <Play className="w-5 h-5 fill-current" />
                    </span>
                  </div>
                  <div className="absolute bottom-2.5 left-3 flex items-center text-xs">
                    <span className="px-2 py-0.5 rounded-full bg-black/65 text-[var(--ink)] text-[11px] font-medium tabular-nums">
                      续播 {formatTime(item.position || 0)}
                    </span>
                  </div>
                  <div className="absolute inset-x-0 bottom-0 h-[3px] bg-white/15">
                    <div
                      className="h-full"
                      style={{
                        width: `${pct}%`,
                        background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
                      }}
                    />
                  </div>
                </button>
                <div className="px-3 py-2.5 space-y-1.5">
                  <button
                    type="button"
                    onClick={() => navigate(`/item/${item.id}`)}
                    title="进入影片详情页"
                    className="text-[13px] font-medium text-white hover:text-[var(--ink)] block w-full truncate text-left cursor-pointer transition-colors"
                  >
                    {formatDisplayTitle(item, ['title'], true)}
                  </button>
                  <div className="flex items-center justify-between gap-3">
                    <span className="truncate text-xs text-[var(--text-dim)] tabular-nums">{item.number}</span>
                    <GlassCapsule size="sm" onClick={() => navigate(`/item/${item.id}`)}>详情</GlassCapsule>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </section>
    ) : null,

    libraries: (home?.content_categories && home.content_categories.length > 0) || (home?.libraries && home.libraries.length > 0) || homeGroups.length > 0 ? (
      <section className="space-y-6">
        {(() => {
          return (
            <>
              <SectionHeader
                title={activeMode === 'modern' ? '片库' : '文件夹'}
                badge={
                  activeMode === 'modern'
                    ? `${categories.length} 个大类${homeGroups.length > 0 ? ` · ${homeGroups.length} 个分组` : ''}`
                    : `${home?.libraries?.length ?? 0} 个`
                }
                action={
                  <div className="flex flex-wrap items-center gap-2">
                    {hasModern && (home?.libraries?.length ?? 0) > 0 ? (
                      <div className="flex items-center gap-1 p-1 rounded-full glass-bar edge-light-subtle">
                        <GlassCapsule
                          size="sm"
                          active={activeMode === 'modern'}
                          onClick={() => setCatalogMode('modern')}
                        >
                          <Layers className="w-3.5 h-3.5" /> 分组
                        </GlassCapsule>
                        <GlassCapsule
                          size="sm"
                          active={activeMode === 'classic'}
                          onClick={() => setCatalogMode('classic')}
                        >
                          <FolderOpen className="w-3.5 h-3.5" /> 文件夹
                        </GlassCapsule>
                      </div>
                    ) : null}
                    <GlassCapsule size="sm" onClick={() => navigate('/library')}>
                      全部片库 <ChevronRight className="w-3.5 h-3.5" />
                    </GlassCapsule>
                  </div>
                }
              />

              {activeMode === 'modern' ? (
                <div className="space-y-5">
                  {/* 内容大类卡片（各自独立真封面） */}
                  {categories.length > 0 ? (
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                      {categories.map((cat) => {
                        const cover = cat.cover || cat.posters?.[0] ? transport.resolveMediaUrl(cat.cover || cat.posters?.[0]) : '';
                        return (
                          <div
                            key={cat.key}
                            onClick={() => navigate(`/library?ct=${encodeURIComponent(cat.key)}`)}
                            className="group cursor-pointer select-none"
                          >
                            <div className="relative aspect-[16/9] rounded-2xl overflow-hidden border border-[var(--stroke)] group-hover:border-[var(--accent)] transition-all shadow-lg">
                              {cover ? (
                                <img
                                  src={cover}
                                  alt={cat.label}
                                  loading="lazy"
                                  className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                                />
                              ) : (
                                <div className="w-full h-full bg-gradient-to-br from-[var(--card)] via-white/[0.04] to-black/60 flex items-center justify-center text-2xl font-bold text-white/15">
                                  {cat.label.slice(0, 2)}
                                </div>
                              )}
                              <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/30 to-transparent" />
                              <div className="absolute bottom-3 left-3.5 right-3.5 flex items-end justify-between">
                                <div className="min-w-0">
                                  <div className="text-sm font-bold text-white pill-shadow-text truncate">
                                    {cat.label}
                                  </div>
                                  <div className="text-[11px] text-white/80 tabular-nums">
                                    {cat.count.toLocaleString()} 部
                                  </div>
                                </div>
                                <ChevronRight className="w-4 h-4 text-white/80 group-hover:translate-x-0.5 transition-transform shrink-0" />
                              </div>
                            </div>
                            {cover ? (
                              <div className="h-7 overflow-hidden rounded-b-2xl pointer-events-none -mt-0.5">
                                <img
                                  src={cover}
                                  alt=""
                                  aria-hidden="true"
                                  className="w-full aspect-[16/9] object-cover object-[50%_18%] -scale-y-100 lib-reflection-mask opacity-75"
                                />
                              </div>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  ) : null}

                  {/* 用户固定到首页的自建分组 */}
                  {homeGroups.length > 0 ? (
                    <div className="space-y-3">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold text-[var(--text-dim)]">我的分组</span>
                        <button
                          type="button"
                          onClick={() => navigate('/library')}
                          className="text-[var(--ink)] hover:underline cursor-pointer"
                        >
                          去片库新建 →
                        </button>
                      </div>
                      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                        {homeGroups.map((g) => {
                          const cover = g.preview_posters?.[0] ? transport.resolveMediaUrl(g.preview_posters[0]) : '';
                          return (
                            <div
                              key={g.group_key}
                              onClick={() => navigate(`/library?group=${encodeURIComponent(g.group_key)}`)}
                              className="group cursor-pointer select-none"
                            >
                              <div className="relative aspect-[16/9] rounded-2xl overflow-hidden border border-[rgba(var(--ink-rgb),0.45)] group-hover:border-[var(--accent)] transition-all shadow-lg">
                                {cover ? (
                                  <img
                                    src={cover}
                                    alt={g.name}
                                    loading="lazy"
                                    className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                                  />
                                ) : (
                                  <div className="w-full h-full bg-gradient-to-br from-[var(--soft)] via-[var(--card)] to-black/60 flex items-center justify-center text-2xl font-bold text-white/20">
                                    {g.name.slice(0, 2)}
                                  </div>
                                )}
                                <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/30 to-transparent" />
                                <div className="absolute bottom-3 left-3.5 right-3.5 flex items-end justify-between">
                                  <div className="min-w-0">
                                    <div className="text-sm font-bold text-white pill-shadow-text truncate">
                                      {g.icon ? `${g.icon} ` : ''}
                                      {g.name}
                                    </div>
                                    <div className="text-[11px] text-white/80 tabular-nums">{g.item_count} 部</div>
                                  </div>
                                  <ChevronRight className="w-4 h-4 text-white/80 group-hover:translate-x-0.5 transition-transform shrink-0" />
                                </div>
                              </div>
                              {cover ? (
                                <div className="h-7 overflow-hidden rounded-b-2xl pointer-events-none -mt-0.5">
                                  <img
                                    src={cover}
                                    alt=""
                                    aria-hidden="true"
                                    className="w-full aspect-[16/9] object-cover object-[50%_18%] -scale-y-100 lib-reflection-mask opacity-75"
                                  />
                                </div>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ) : null}
                </div>
              ) : (
                /* 经典 Emby 文件夹视图（支持自定义封面/海报动图/恢复默认 + 倒影） */
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                  <input
                    ref={coverFileRef}
                    type="file"
                    accept="image/*"
                    className="hidden"
                    onChange={async (e) => {
                      const f = e.target.files?.[0];
                      e.target.value = '';
                      const key = uploadTargetKeyRef.current;
                      if (!f || !key) return;
                      try {
                        await uploadCoverAny('library', key, f);
                        pushToast('已更新文件夹封面', 'accent');
                        await refetch();
                      } catch {
                        pushToast('上传封面失败', 'danger');
                      } finally {
                        setLibCoverMenuId(null);
                      }
                    }}
                  />
                  {(home?.libraries ?? []).map((lib) => {
                    const rawCover = lib.cover || lib.posters?.[0] || '';
                    const cover = rawCover ? transport.resolveMediaUrl(rawCover) : '';
                    const displayName = lib.disambiguator ? `${lib.name} · ${lib.disambiguator}` : lib.name;
                    const libCoverKey = `lib-${lib.id}`;
                    const menuOpen = libCoverMenuId === lib.id;
                    const isBusy = libCoverBusy === lib.id;
                    return (
                      <div
                        key={lib.id}
                        onClick={() => navigate(`/library?lib=${lib.id}`)}
                        className="group relative cursor-pointer select-none"
                      >
                        <div className="relative aspect-[16/9] rounded-2xl overflow-hidden border border-[var(--stroke)] group-hover:border-[rgba(var(--ink-rgb),0.5)] transition-all">
                          {cover ? (
                            <img
                              src={cover}
                              alt={displayName}
                              loading="lazy"
                              className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                            />
                          ) : (
                            <div className="w-full h-full bg-gradient-to-br from-[var(--card)] via-white/[0.04] to-black/60 flex items-center justify-center text-xl font-bold text-white/15">
                              {lib.name.slice(0, 3)}
                            </div>
                          )}
                          <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-black/25 to-transparent" />
                          {isAdmin && !transport.isDemoMode() ? (
                            <div
                              className="absolute top-2 right-2 z-20"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <button
                                type="button"
                                title="自定义封面 / 生成动图"
                                onClick={() => setLibCoverMenuId(menuOpen ? null : lib.id)}
                                className="p-1.5 rounded-full bg-black/55 hover:bg-black/80 text-white/85 opacity-0 group-hover:opacity-100 focus:opacity-100 transition-opacity cursor-pointer"
                              >
                                <ImageIcon className="w-3.5 h-3.5" />
                              </button>
                              {menuOpen ? (
                                <div className="absolute right-0 mt-1.5 w-40 rounded-xl bg-[#141219]/95 backdrop-blur-xl border border-[var(--stroke-hi)] p-1.5 shadow-2xl space-y-1 text-[11px] z-30">
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() => {
                                      uploadTargetKeyRef.current = libCoverKey;
                                      coverFileRef.current?.click();
                                    }}
                                    className="w-full px-2.5 py-1.5 rounded-lg hover:bg-white/10 text-left text-white flex items-center gap-1.5 cursor-pointer"
                                  >
                                    <Upload className="w-3 h-3" /> 上传封面 / GIF
                                  </button>
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={async () => {
                                      setLibCoverBusy(lib.id);
                                      try {
                                        await buildFacetCoverGif('library', libCoverKey);
                                        pushToast(`已为「${lib.name}」合成海报动图封面`, 'accent');
                                        await refetch();
                                      } catch {
                                        pushToast('合成海报动图失败', 'danger');
                                      } finally {
                                        setLibCoverBusy(null);
                                        setLibCoverMenuId(null);
                                      }
                                    }}
                                    className="w-full px-2.5 py-1.5 rounded-lg hover:bg-white/10 text-left text-white flex items-center gap-1.5 cursor-pointer"
                                  >
                                    <Sparkles className="w-3 h-3 text-[var(--gold)]" /> {isBusy ? '合成中…' : '海报做动图'}
                                  </button>
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={async () => {
                                      await deleteCoverAny('library', libCoverKey);
                                      pushToast('已恢复默认封面', 'info');
                                      setLibCoverMenuId(null);
                                      await refetch();
                                    }}
                                    className="w-full px-2.5 py-1.5 rounded-lg hover:bg-white/10 text-left text-[var(--text-dim)] flex items-center gap-1.5 cursor-pointer"
                                  >
                                    <RotateCcw className="w-3 h-3" /> 恢复默认封面
                                  </button>
                                </div>
                              ) : null}
                            </div>
                          ) : null}
                          <div className="absolute bottom-3 left-3.5 right-3.5 flex items-end justify-between">
                            <div className="min-w-0">
                              <div className="text-sm font-bold text-white pill-shadow-text truncate">{displayName}</div>
                              <div className="text-[11px] text-white/75 tabular-nums">{lib.count} 部</div>
                            </div>
                            <ChevronRight className="w-4 h-4 text-white/70 group-hover:translate-x-0.5 transition-transform shrink-0" />
                          </div>
                        </div>
                        {cover ? (
                          <div className="h-7 overflow-hidden rounded-b-2xl pointer-events-none -mt-0.5">
                            <img
                              src={cover}
                              alt=""
                              aria-hidden="true"
                              className="w-full aspect-[16/9] object-cover object-[50%_18%] -scale-y-100 lib-reflection-mask opacity-75"
                            />
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              )}
            </>
          );
        })()}
      </section>
    ) : null,

    recommend: (
      <section>
        <SectionHeader
          title="每日推荐"
          badge={home?.home_date || '今日'}
          action={
            <div className="flex flex-wrap items-center gap-2">
              {(home?.recommend ?? []).length > 0 ? (
                <GlassCapsule size="sm" onClick={() => setReasonsOpen(true)}>
                  <Sparkles className="w-3.5 h-3.5 text-[var(--gold)]" /> 今日推荐理由
                </GlassCapsule>
              ) : null}
              <div className="flex items-center gap-1.5 p-1 rounded-full glass-bar edge-light-subtle edge-light">
                <GlassCapsule
                  size="sm"
                  active={deckTab === 'recommend'}
                  onClick={() => setDeckTab('recommend')}
                >
                  推荐影片
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={deckTab === 'plot'}
                  onClick={() => setDeckTab('plot')}
                >
                  <Sparkles className="w-3.5 h-3.5" /> 剧情桥段
                </GlassCapsule>
              </div>
            </div>
          }
        />

        {deckTab === 'recommend' ? (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
            {(home?.recommend ?? []).slice(0, 12).map((item) => (
              <PosterCard
                key={item.id}
                item={item}
                list={home?.recommend}
                showReason
              />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {plotTags.slice(0, 8).map((tag) => (
              <div
                key={tag.id}
                onClick={() => navigate(`/discover?tab=plot&tag=${tag.id}`)}
                className="group relative aspect-[16/10] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.5)] cursor-pointer"
              >
                {tag.cover || tag.covers?.[0] ? (
                  <img
                    src={transport.resolveMediaUrl(tag.cover || tag.covers?.[0])}
                    alt={tag.name}
                    className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                  />
                ) : (
                  <div className="w-full h-full bg-[var(--card)]" />
                )}
                <div className="absolute inset-0 bg-gradient-to-t from-black/88 via-black/35 to-transparent" />
                <div className="absolute bottom-3 inset-x-3.5 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-bold text-white"># {tag.name}</span>
                    {tag.count ? (
                      <span className="text-[11px] text-[var(--ink)] tabular-nums">{tag.count} 片段</span>
                    ) : null}
                  </div>
                  {tag.hook_quote ? (
                    <p className="text-[11px] text-[var(--gold)] line-clamp-1">{tag.hook_quote}</p>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    ),

    rows: (
      <>
        {displayRows.map((row) => {
          const targetPath = row.group_key
            ? `/library?group=${encodeURIComponent(row.group_key)}`
            : row.content_type
              ? `/library?ct=${encodeURIComponent(row.content_type)}`
              : row.library_id
                ? `/library?lib=${row.library_id}`
                : '/library';
          const badgeText =
            row.kind === 'group'
              ? `分组${row.count ? ` · ${row.count} 部` : ''}`
              : row.count
                ? `${row.count} 部`
                : undefined;
          return (
            <section key={row.id || row.title}>
              <SectionHeader
                title={row.title}
                badge={badgeText}
                action={
                  <GlassCapsule size="sm" onClick={() => navigate(targetPath)}>
                    查看更多 <ChevronRight className="w-3.5 h-3.5" />
                  </GlassCapsule>
                }
              />
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
                {row.items.slice(0, 6).map((item) => (
                  <PosterCard key={item.id} item={item} list={row.items} />
                ))}
              </div>
            </section>
          );
        })}
      </>
    ),
  };

  if (isError && !home) {
    return (
      <div className="py-12">
        <EmptyGlassState
          title="首页内容暂时加载失败"
          desc="请检查与 AVera 服务器的连接状态后点击重试"
          action={
            <PrimaryCta size="sm" onClick={() => void refetch()}>
              重新加载首页
            </PrimaryCta>
          }
        />
      </div>
    );
  }

  return (
    <div className="relative space-y-10 pb-8">
      {/* Dynamic Ambient Glass 随当前 Hero 主色 450ms 平滑着色 */}
      <AmbientBackdrop
        dominant={activeHero?.palette?.dominant}
        secondary={activeHero?.palette?.secondary}
      />

      {emptySetup ? (
        <section className="glass-card p-6 md:p-10 space-y-7">
          <h1 className="text-xl md:text-3xl font-bold tracking-tight">欢迎来到 AVera · 三步开启私人影音库</h1>
          <ol className="grid md:grid-cols-3 gap-6">
            {([
              [FolderOpen, '接入影片文件夹或无痛搬家', '在管理 → 片源添加本地或网盘文件夹，也可从旧版 Amane、Emby 或 Jvedio 只读导入。'],
              [Wand2, '连接 AI（可选）', '在管理 → AI 模型配置 DeepSeek、Gemini 等模型，解锁剧情拆解与视觉小说。'],
              [Sparkles, '开启体验', '影片入库后，自动生成片库大类、每日推荐与专属动态氛围光。'],
            ] as const).map(([Icon, title, desc], index) => (
              <li key={index} className="space-y-2">
                <div className="flex items-center gap-2 text-[var(--ink)]"><Icon className="w-5 h-5" /> 0{index + 1}</div>
                <h2 className="font-semibold">{title}</h2>
                <p className="text-sm leading-relaxed text-[var(--text-dim)]">{desc}</p>
              </li>
            ))}
          </ol>
          {authUser && authUser.role !== 'admin' ? (
            <div className="flex items-center gap-3 text-sm">请联系管理员接入或分配可见片库。
              <GlassCapsule size="sm" onClick={() => void refetch()}>刷新首页</GlassCapsule>
            </div>
          ) : (
            <div className="flex flex-wrap gap-3">
              <PrimaryCta onClick={() => navigate('/admin?tab=sources')}>管理片源</PrimaryCta>
              <GlassCapsule onClick={() => navigate('/admin?tab=ai')}>配置 AI 模型（可选）</GlassCapsule>
            </div>
          )}
        </section>
      ) : (
        /* 按用户在「外观与标题模板」中编排的顺序渲染首页模块 */
        orderedModules.map((key) => (
          <React.Fragment key={key}>{sections[key] || null}</React.Fragment>
        ))
      )}

      {/* 今日推荐理由完整列表弹窗（对照鸿蒙 ReasonsPage） */}
      {reasonsOpen ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setReasonsOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-2xl max-h-[82vh] rounded-3xl glass-bar edge-light p-6 flex flex-col gap-4 shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-base font-bold text-white flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-[var(--gold)]" /> 今日推荐理由
                </h3>
                <p className="text-xs text-[var(--text-dim)] mt-0.5">
                  {home?.home_date || '今日固定快照'} · 点击任意影片直达详情
                </p>
              </div>
              <button type="button" onClick={() => setReasonsOpen(false)} className="p-1.5 text-[var(--text-dim)] hover:text-white cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="overflow-y-auto space-y-2.5 pr-1">
              {(home?.recommend ?? []).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setReasonsOpen(false);
                    navigate(`/item/${item.id}`);
                  }}
                  className="w-full p-3 rounded-2xl bg-white/[0.04] hover:bg-white/[0.08] border border-[var(--stroke)] flex items-center gap-3.5 text-left cursor-pointer transition-colors"
                >
                  <img
                    src={transport.resolveMediaUrl(item.poster || item.fanart)}
                    alt={item.number}
                    className="w-12 h-16 rounded-lg object-cover shrink-0 bg-black/50"
                  />
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-center gap-2 text-xs">
                      <span className="font-mono font-bold text-[var(--ink)]">{item.number}</span>
                      <span className="text-white font-medium truncate">{item.title}</span>
                    </div>
                    <div className="pl-2.5 border-l-2 border-[var(--gold)] text-xs text-[var(--gold)] leading-relaxed">
                      {item.reason_text || item.reason || '贴合你的近期评分与口味偏好'}
                    </div>
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};
