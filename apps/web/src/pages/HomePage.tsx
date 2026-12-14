import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BookOpen,
  Bookmark,
  Check,
  ChevronRight,
  EyeOff,
  FolderOpen,
  Image as ImageIcon,
  Info,
  Layers,
  Play,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Star,
  Upload,
  Wand2,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  buildFacetCoverGif,
  deleteCoverAny,
  ensureItemLiveCover,
  fetchHome,
  fetchPlotTags,
  toggleWatchLater,
  uploadCoverAny,
  type HeroPoolFilter,
} from '@/api/client';
import { fetchSmartGroupsV1, normalizeHomeModules } from '@/api/averaV1';
import { useExperienceCapabilities } from '@/api/firstRun';
import { formatTime } from '@/adapters/player';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { CategoryCoverCard } from '@/components/media/CategoryCoverCard';
import { PosterCard } from '@/components/media/PosterCard';
import { formatDisplayTitle, MarkBadges } from '@/components/media/MarkBadges';
import { ArrivalsEntry } from '@/components/Arrivals';
import { useTonight } from '@/components/Tonight';
import { useApp } from '@/state/appStore';

export const HomePage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { cloudPrefs, authUser, pushToast } = useApp();
  const tonight = useTonight();
  const isAdmin = !authUser || authUser.role === 'admin';
  const { data: expCap, hasLoaded: expCapLoaded } = useExperienceCapabilities();
  const canConfigureAi = expCapLoaded ? expCap.can_configure : isAdmin;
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
  const [heroLiveUrls, setHeroLiveUrls] = useState<Record<number, string>>({});
  const [heroLiveEnabled, setHeroLiveEnabledState] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem('avera_hero_live_motion');
      if (saved === '0') return false;
      if (saved === '1') return true;
      return !(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch {
      return true;
    }
  });
  const setHeroLiveEnabled = (next: boolean) => {
    setHeroLiveEnabledState(next);
    try {
      localStorage.setItem('avera_hero_live_motion', next ? '1' : '0');
    } catch {
      // ignore
    }
  };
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
    enabled: !transport.isDemoMode(),
  });
  const showPlotDeckTab = expCap.plot_split || plotTags.length > 0;
  const activeDeckTab: 'recommend' | 'plot' = showPlotDeckTab ? deckTab : 'recommend';
  const [heroWlMap, setHeroWlMap] = useState<Record<number, boolean>>({});

  const rawHeroes = home?.hero?.length ? home.hero : home?.banners ?? [];
  const skipHeroIdSet = React.useMemo(() => new Set(tonight.skipHeroIds), [tonight.skipHeroIds]);
  const heroes = React.useMemo(
    () =>
      rawHeroes.filter((item) => {
        if (skipHeroIdSet.has(item.id)) return false;
        if (tonight.skipHeroTag) {
          const tags = (item as { tags?: string[] }).tags;
          if (Array.isArray(tags) && tags.includes(tonight.skipHeroTag)) return false;
        }
        return true;
      }),
    [rawHeroes, skipHeroIdSet, tonight.skipHeroTag],
  );
  const activeHero = heroes.length > 0 ? heroes[heroIdx % heroes.length] : undefined;
  const heroAllSkipped = rawHeroes.length > 0 && heroes.length === 0;
  const activeHeroInTonight = activeHero ? tonight.has(activeHero.id) : false;
  const heroAvailableTags = React.useMemo(() => {
    const out: string[] = [];
    const seen = new Set<string>();
    const collect = (src?: unknown) => {
      if (!Array.isArray(src)) return;
      for (const raw of src) {
        const tag = typeof raw === 'string' ? raw.trim() : '';
        if (!tag || seen.has(tag)) continue;
        seen.add(tag);
        out.push(tag);
        if (out.length >= 6) return;
      }
    };
    if (activeHero) collect((activeHero as { tags?: string[] }).tags);
    if (out.length === 0) {
      for (const h of rawHeroes) {
        collect((h as { tags?: string[] }).tags);
        if (out.length >= 6) break;
      }
    }
    if (tonight.skipHeroTag && !seen.has(tonight.skipHeroTag)) {
      out.unshift(tonight.skipHeroTag);
    }
    return out.slice(0, 6);
  }, [activeHero, rawHeroes, tonight.skipHeroTag]);

  const artwork = transport.resolveMediaUrl(activeHero?.fanart || activeHero?.poster);
  const heroServerLive = activeHero?.live_cover_wide || activeHero?.live_cover || '';
  const heroLiveSrc = activeHero
    ? heroLiveUrls[activeHero.id] || (heroServerLive ? transport.resolveMediaUrl(heroServerLive) : '')
    : '';
  const showHeroLive = Boolean(heroLiveEnabled && heroLiveSrc);
  const artworkRatio = artwork ? heroRatios[artwork] : undefined;
  const heroIsPortrait = !showHeroLive && typeof artworkRatio === 'number' && artworkRatio < 1.25;

  useEffect(() => {
    if (!heroLiveEnabled || !activeHero?.id || heroLiveSrc || transport.isDemoMode()) return;
    let cancelled = false;
    const tid = window.setTimeout(async () => {
      try {
        const res = await ensureItemLiveCover(activeHero.id, 'wide');
        if (!cancelled && res.ok && res.url) {
          setHeroLiveUrls((prev) => ({ ...prev, [activeHero.id]: transport.resolveMediaUrl(res.url!) }));
        }
      } catch {
        // ignore cloud/unavailable hero
      }
    }, 600);
    return () => {
      cancelled = true;
      window.clearTimeout(tid);
    };
  }, [activeHero?.id, heroLiveEnabled, heroLiveSrc]);
  const handleHeroImgLoad = (e: React.SyntheticEvent<HTMLImageElement>) => {
    const { naturalWidth, naturalHeight } = e.currentTarget;
    if (!artwork || !naturalWidth || !naturalHeight) return;
    const ratio = naturalWidth / naturalHeight;
    setHeroRatios((prev) => (prev[artwork] === ratio ? prev : { ...prev, [artwork]: ratio }));
  };
  const heroRuntimeMin = activeHero?.runtime ? Math.round(activeHero.runtime / 60) : activeHero?.duration ? Math.round(activeHero.duration / 60) : 0;
  const heroYear = (activeHero?.release_date || activeHero?.release)?.slice(0, 4) || '';
  const heroScore = Number(activeHero?.score || 0);
  const heroCastChips = React.useMemo(() => {
    if (!activeHero) return [] as Array<{ id?: number; name: string; avatar?: string }>;
    if (activeHero.actor_details && activeHero.actor_details.length > 0) {
      return activeHero.actor_details.slice(0, 3);
    }
    return (activeHero.actors ?? []).slice(0, 3).map((name): { id?: number; name: string; avatar?: string } => ({ name }));
  }, [activeHero]);
  const heroReason = activeHero?.reason_text || activeHero?.reason || '';
  const openResumeItem = (
    item: {
      id: number;
      position?: number;
      resume_file_key?: string | null;
      resume_status?: 'matched' | 'unassigned' | 'unmatched' | string | null;
    },
    requireThreshold = false,
  ) => {
    const pos = Math.max(0, Math.floor(item.position || 0));
    if (requireThreshold && (item.position || 0) <= 10) {
      navigate(`/play/${item.id}`);
      return;
    }
    const key = typeof item.resume_file_key === 'string' ? item.resume_file_key.trim() : '';
    if (key) {
      navigate(`/play/${item.id}?t=${pos}&key=${encodeURIComponent(key)}`);
      return;
    }
    if (item.resume_status === 'unassigned' || item.resume_status === 'unmatched') {
      pushToast('原观看版本未确认，请先在详情页选择片源', 'info');
      navigate(`/item/${item.id}`);
      return;
    }
    navigate(`/play/${item.id}?t=${pos}`);
  };
  const heroWatchLater = activeHero ? (heroWlMap[activeHero.id] ?? Boolean(activeHero.watch_later)) : false;
  const handleToggleHeroWatchLater = async () => {
    if (!activeHero) return;
    const next = !heroWatchLater;
    setHeroWlMap((prev) => ({ ...prev, [activeHero.id]: next }));
    try {
      await toggleWatchLater(activeHero.id, next);
      pushToast(next ? '已加入「稍后再看」' : '已移出「稍后再看」', next ? 'accent' : 'info');
    } catch {
      setHeroWlMap((prev) => ({ ...prev, [activeHero.id]: !next }));
      pushToast('更新稍后再看失败', 'danger');
    }
  };
  const heroPoolActive = Boolean(heroPool.pstate || heroPool.pyear_from || heroPool.ptag || heroPool.pmin_score);
  const integrateContinueInHero = Boolean(
    activeHero &&
    home?.continue &&
    home.continue.length > 0 &&
    orderedModules.includes('hero') &&
    orderedModules.includes('continue'),
  );
  const emptySetup = home && (home.is_empty_setup || (
    !home.libraries?.length && !home.content_categories?.length && !rawHeroes.length && !home.latest?.length
    && !home.continue?.length && !home.recommend?.length && !home.rows?.some(row => row.items.length)
  ));
  const hasRenderedHero = Boolean(!emptySetup && orderedModules.includes('hero') && rawHeroes.length > 0);

  useEffect(() => {
    if (poolOpen || heroes.length <= 1) return;
    const id = window.setInterval(() => {
      setHeroIdx((i) => (i + 1) % heroes.length);
    }, 8500);
    return () => window.clearInterval(id);
  }, [heroes.length, poolOpen]);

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
    hero: rawHeroes.length > 0 ? (
      <section
        className={[
          'group/hero -mx-4 md:-mx-7 -mt-2 relative overflow-hidden bg-[#0B0B0F] flex flex-col justify-between',
          heroAllSkipped
            ? 'min-h-[300px] md:min-h-[340px]'
            : integrateContinueInHero
              ? 'min-h-[580px] md:min-h-[640px] lg:min-h-[72vh] max-h-[860px]'
              : 'min-h-[460px] md:min-h-[540px] lg:min-h-[64vh] max-h-[760px]',
        ].join(' ')}
      >
        {/* 全幅沉浸电影级视觉舞台（横图满屏呼吸 + 上部 18% 焦点绝不砍头；竖图柔光全屏底幕 + 右侧画廊大海报） */}
        {activeHero ? (
          <>
            {heroIsPortrait ? (
              <>
                <img
                  src={artwork}
                  alt=""
                  aria-hidden="true"
                  className="absolute inset-0 w-full h-full object-cover object-[50%_20%] opacity-42 blur-2xl scale-110 pointer-events-none"
                />
                <div className="hidden md:flex absolute inset-y-0 right-0 w-[44%] items-center justify-end pt-14 pb-24 pr-10 lg:pr-16 pointer-events-none z-10">
                  <img
                    key={`${activeHero.id}-port`}
                    src={artwork}
                    alt={activeHero.title || activeHero.number || ''}
                    onLoad={handleHeroImgLoad}
                    onClick={() => navigate(`/item/${activeHero.id}`)}
                    className="pointer-events-auto cursor-pointer h-[84%] max-h-[440px] w-auto max-w-full object-contain rounded-2xl shadow-[0_32px_90px_rgba(0,0,0,0.88)] ring-1 ring-white/25 group-hover/hero:scale-[1.02] transition-transform duration-700"
                  />
                </div>
              </>
            ) : (
              <div className="hidden md:block absolute inset-0 overflow-hidden pointer-events-none">
                <img
                  key={`${activeHero.id}-${showHeroLive ? 'live' : 'land'}`}
                  src={showHeroLive ? heroLiveSrc : artwork}
                  alt={activeHero.title || activeHero.number || ''}
                  onLoad={showHeroLive ? undefined : handleHeroImgLoad}
                  onClick={() => navigate(`/item/${activeHero.id}`)}
                  className="pointer-events-auto cursor-pointer w-full h-full object-cover object-[50%_18%] group-hover/hero:scale-[1.03] transition-transform duration-1000"
                />
              </div>
            )}

            {/* 动态主色环境光与多段影院暗角遮罩（左侧与底部丝滑融入暗夜画布） */}
            <div
              className="absolute inset-0 opacity-45 pointer-events-none"
              style={{
                background: `radial-gradient(ellipse at 18% 60%, ${activeHero.palette?.dominant || 'var(--accent)'}, transparent 60%)`,
              }}
            />
            <div className="pointer-events-none absolute inset-0 bg-gradient-to-r from-[#0B0B0F] via-[#0B0B0F]/78 via-36% to-[#0B0B0F]/10" />
            <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-[#0B0B0F] via-[#0B0B0F]/45 via-32% to-black/25" />

            {/* 移动端全幅顶图 */}
            <div className="md:hidden relative z-10 w-full px-4 pt-14">
              <img
                key={`${activeHero.id}-mob`}
                src={artwork}
                alt={activeHero.title || activeHero.number || ''}
                onLoad={handleHeroImgLoad}
                onClick={() => navigate(`/item/${activeHero.id}`)}
                className={
                  heroIsPortrait
                    ? 'cursor-pointer h-[270px] mx-auto w-auto max-w-full object-contain rounded-2xl shadow-2xl ring-1 ring-white/20'
                    : 'cursor-pointer w-full aspect-[16/10] object-cover object-[50%_18%] rounded-2xl shadow-2xl ring-1 ring-white/15'
                }
              />
            </div>
          </>
        ) : (
          <div
            className="absolute inset-0 opacity-35 pointer-events-none"
            style={{
              background: 'radial-gradient(ellipse at 25% 50%, var(--accent), transparent 65%)',
            }}
          />
        )}

        {/* 左上角个人动态轻入口（不挤既有按钮，不展示标题与私密图片） */}
        <ArrivalsEntry variant="hero" />

        {/* 右上角极轻浮层控制条（动态/静态 · 挑片范围 · 换一批） */}
        <div className="absolute top-4 right-4 md:right-7 z-20 flex items-center gap-2">
          {activeHero && heroLiveSrc ? (
            <GlassCapsule
              size="sm"
              active={heroLiveEnabled}
              onClick={() => setHeroLiveEnabled(!heroLiveEnabled)}
              title={heroLiveEnabled ? '切换为静态横幅' : '开启横幅动态画幅'}
              className="!bg-black/45 backdrop-blur-md"
            >
              {heroLiveEnabled ? '动态' : '静态'}
            </GlassCapsule>
          ) : null}
          <div className="relative">
            <GlassCapsule
              size="sm"
              active={poolOpen || heroPoolActive || tonight.hasHeroSkips}
              onClick={() => setPoolOpen((v) => !v)}
              title="自定义顶部随手翻到挑片范围"
              className="!bg-black/45 backdrop-blur-md"
            >
              <SlidersHorizontal className="w-3.5 h-3.5" /> 挑片范围
            </GlassCapsule>
            {poolOpen ? (
              <div className="absolute right-0 mt-2 w-72 max-w-[calc(100vw-2rem)] rounded-2xl bg-[#141219]/95 backdrop-blur-xl border border-[var(--stroke-hi)] p-3.5 shadow-2xl space-y-3 text-xs z-30">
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

                {/* 当前主视觉轻入口：今晚候选 + 今晚先跳过（仅内存影响当下横幅，不改原筛选） */}
                <div className="pt-2.5 border-t border-[var(--stroke)] space-y-2.5">
                  {activeHero && tonight.available ? (
                    <button
                      type="button"
                      onClick={() => tonight.toggle(activeHero.id)}
                      className={[
                        'w-full px-2.5 py-1.5 rounded-xl border flex items-center justify-between gap-2 transition-colors cursor-pointer',
                        activeHeroInTonight
                          ? 'bg-[rgba(var(--accent-rgb),0.20)] border-[rgba(var(--ink-rgb),0.5)] text-[var(--ink)]'
                          : 'bg-white/[0.06] hover:bg-white/[0.12] border-[var(--stroke)] text-white',
                      ].join(' ')}
                    >
                      <span className="inline-flex items-center gap-1.5 font-medium truncate">
                        {activeHeroInTonight ? <Check className="w-3.5 h-3.5 shrink-0" /> : <Plus className="w-3.5 h-3.5 shrink-0" />}
                        {activeHeroInTonight ? '从今晚候选移出这部' : '把这部加入今晚候选'}
                      </span>
                      {tonight.count > 0 ? (
                        <span className="text-[10px] tabular-nums opacity-80 shrink-0">{tonight.count}</span>
                      ) : null}
                    </button>
                  ) : null}

                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[var(--text-primary)]">今晚先跳过</span>
                      {tonight.hasHeroSkips ? (
                        <div className="flex items-center gap-2 text-[11px]">
                          <button
                            type="button"
                            onClick={() => tonight.undoHeroSkip()}
                            className="inline-flex items-center gap-1 text-[var(--ink)] hover:underline cursor-pointer"
                          >
                            <RotateCcw className="w-3 h-3" /> 撤销
                          </button>
                          <button
                            type="button"
                            onClick={() => tonight.clearHeroSkips()}
                            className="text-[var(--text-dim)] hover:text-white cursor-pointer"
                          >
                            全部恢复
                          </button>
                        </div>
                      ) : null}
                    </div>

                    {activeHero ? (
                      <GlassCapsule
                        size="sm"
                        onClick={() => tonight.skipHeroItem(activeHero.id)}
                        className="w-full justify-center"
                      >
                        <EyeOff className="w-3.5 h-3.5" /> 先跳过当前这部
                      </GlassCapsule>
                    ) : null}

                    {heroAvailableTags.length > 0 ? (
                      <div className="space-y-1">
                        <div className="text-[11px] text-[var(--text-faint)]">今晚先跳过这种风格</div>
                        <div className="flex flex-wrap gap-1">
                          {heroAvailableTags.map((tag) => {
                            const active = tonight.skipHeroTag === tag;
                            return (
                              <GlassCapsule
                                key={tag}
                                size="sm"
                                active={active}
                                onClick={() => tonight.toggleSkipHeroTag(tag)}
                              >
                                {tag}
                              </GlassCapsule>
                            );
                          })}
                        </div>
                      </div>
                    ) : null}
                  </div>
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
            换一批
          </GlassCapsule>
        </div>

        {/* 主视觉信息区（左锚排版，突出 AVera 番号/主演/评分/剧情特色；全部临时跳过时保留横幅与恢复入口） */}
        {activeHero ? (
          <div
            className={[
              'relative z-10 max-w-2xl px-5 md:px-10 lg:px-12 space-y-4',
              integrateContinueInHero ? 'pt-8 md:pt-20 pb-6' : 'pt-8 md:pt-24 pb-10',
            ].join(' ')}
          >
            {/* 眉标行：番号 + 统一服务端标志 + 个性化眼缘胶囊 */}
            <div className="flex flex-wrap items-center gap-2">
              {activeHero.number ? (
                <span className="px-3 py-0.5 rounded-full text-xs font-extrabold tracking-widest bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.45)] tabular-nums backdrop-blur-md">
                  {activeHero.number}
                </span>
              ) : null}
              <MarkBadges
                marks={activeHero.marks}
                hasChapters={Boolean(activeHero.has_chapters)}
                isOffline={activeHero.is_online === false}
                size="sm"
              />
              {heroReason ? (
                <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] bg-amber-500/18 text-[var(--gold)] border border-amber-400/30 backdrop-blur-md">
                  <Sparkles className="w-3 h-3" /> {heroReason}
                </span>
              ) : null}
            </div>

            {/* 电影级大标题 */}
            <h1 className="text-2xl sm:text-3xl lg:text-4xl xl:text-[42px] font-extrabold tracking-tight text-white leading-[1.15] line-clamp-2 pill-shadow-text">
              {formatDisplayTitle(activeHero, ['title'], true)}
            </h1>

            {/* 元数据信息带：评分 + 年份 + 片长 + 片商 + 可直达主演头像芯片 */}
            <div className="flex flex-wrap items-center gap-2.5 text-xs text-white/85">
              {heroScore > 0 ? (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-amber-400/20 text-[var(--gold)] font-bold tabular-nums border border-amber-300/30">
                  <Star className="w-3 h-3 fill-current" /> {heroScore.toFixed(1)}
                </span>
              ) : null}
              {heroYear ? <span className="tabular-nums font-medium">{heroYear}</span> : null}
              {heroRuntimeMin > 0 ? (
                <>
                  <span className="text-white/35">·</span>
                  <span className="tabular-nums">{heroRuntimeMin} 分钟</span>
                </>
              ) : null}
              {activeHero.studio ? (
                <>
                  <span className="text-white/35">·</span>
                  <span className="px-2 py-0.5 rounded-md bg-white/[0.08] border border-white/10 text-white/90">
                    {activeHero.studio}
                  </span>
                </>
              ) : null}
              {heroCastChips.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1.5 pl-0.5">
                  {heroCastChips.map((ac) => (
                    <button
                      key={`${ac.id || 0}-${ac.name}`}
                      type="button"
                      onClick={() =>
                        ac.id
                          ? navigate(`/actors/${ac.id}`)
                          : navigate(`/actors?q=${encodeURIComponent(ac.name)}`)
                      }
                      className="inline-flex items-center gap-1.5 pl-1 pr-2.5 py-0.5 rounded-full bg-white/[0.10] hover:bg-white/[0.20] border border-white/15 text-white transition-colors cursor-pointer backdrop-blur-md"
                    >
                      {ac.avatar ? (
                        <img
                          src={transport.resolveMediaUrl(ac.avatar)}
                          alt={ac.name}
                          className="w-5 h-5 rounded-full object-cover object-top"
                        />
                      ) : (
                        <span className="w-5 h-5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] font-bold flex items-center justify-center">
                          {ac.name.slice(0, 1)}
                        </span>
                      )}
                      <span className="text-xs font-medium">{ac.name}</span>
                    </button>
                  ))}
                </div>
              ) : null}
            </div>

            {/* 2 行剧情引子 */}
            {activeHero.plot ? (
              <p className="text-xs md:text-sm text-white/75 line-clamp-2 leading-relaxed max-w-xl">
                {activeHero.plot}
              </p>
            ) : null}

            {/* 行动按钮行 + 轮播切换点 */}
            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <PrimaryCta
                size="lg"
                onClick={() => openResumeItem(activeHero, true)}
              >
                <Play className="w-4 h-4 fill-current" /> {(activeHero.position || 0) > 10 ? '继续播放' : '立即播放'}
              </PrimaryCta>
              <GlassCapsule
                size="lg"
                edgeLight
                onClick={() => navigate(`/item/${activeHero.id}`)}
                className="!bg-black/40 backdrop-blur-md"
              >
                <Info className="w-4 h-4" /> 查看详情
              </GlassCapsule>
              <GlassCapsule
                size="lg"
                active={heroWatchLater}
                onClick={() => void handleToggleHeroWatchLater()}
                className="!bg-black/40 backdrop-blur-md"
              >
                <Bookmark className={`w-4 h-4 ${heroWatchLater ? 'fill-current text-[var(--ink)]' : ''}`} />
                {heroWatchLater ? '已在稍后再看' : '稍后再看'}
              </GlassCapsule>
              {activeHero.has_story || (expCap.story && activeHero.has_chapters) ? (
                <GlassCapsule
                  size="lg"
                  onClick={() => navigate(`/story/${activeHero.id}`)}
                  className="!bg-black/40 backdrop-blur-md"
                >
                  <BookOpen className="w-4 h-4 text-[var(--ink)]" /> 视觉小说
                </GlassCapsule>
              ) : null}
            </div>

            {heroes.length > 1 || tonight.hasHeroSkips ? (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                {heroes.length > 1 ? (
                  <div className="flex items-center gap-1.5">
                    {heroes.slice(0, 6).map((h, i) => (
                      <button
                        key={h.id}
                        type="button"
                        aria-label={`切换到 ${h.number}`}
                        onClick={() => setHeroIdx(i)}
                        className={[
                          'h-1.5 rounded-full transition-all cursor-pointer',
                          i === heroIdx % heroes.length
                            ? 'w-8 bg-[var(--accent-2)]'
                            : 'w-2 bg-white/35 hover:bg-white/65',
                        ].join(' ')}
                      />
                    ))}
                  </div>
                ) : null}
                {tonight.hasHeroSkips ? (
                  <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-black/45 border border-[var(--stroke)] text-[11px] text-[var(--text-dim)] backdrop-blur-md">
                    <span>
                      已暂跳过
                      {tonight.skipHeroIds.length > 0 ? ` ${tonight.skipHeroIds.length} 部` : ''}
                      {tonight.skipHeroTag ? ` · ${tonight.skipHeroTag}` : ''}
                    </span>
                    <button
                      type="button"
                      onClick={() => tonight.undoHeroSkip()}
                      className="text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      撤销
                    </button>
                  </span>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : (
          <div className="relative z-10 px-5 md:px-10 lg:px-12 pt-20 pb-12 flex flex-col items-start justify-center gap-3 max-w-xl">
            <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-xs font-semibold">
              <EyeOff className="w-3.5 h-3.5" /> 今晚先跳过
            </div>
            <h2 className="text-lg md:text-2xl font-bold text-[var(--text-primary)]">
              这一批都跳过了
            </h2>
            <p className="text-xs md:text-sm text-[var(--text-dim)] leading-relaxed">
              仅临时排除当下横幅
              {tonight.skipHeroIds.length > 0 ? `（已跳过 ${tonight.skipHeroIds.length} 部` : '（'}
              {tonight.skipHeroTag ? `${tonight.skipHeroIds.length > 0 ? ' · ' : ''}暂不看「${tonight.skipHeroTag}」` : ''}
              ），未修改你的原挑片范围设置。
            </p>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <PrimaryCta size="sm" onClick={() => tonight.clearHeroSkips()}>
                <RotateCcw className="w-3.5 h-3.5" /> 恢复全部横幅
              </PrimaryCta>
              <GlassCapsule size="sm" onClick={() => tonight.undoHeroSkip()}>
                撤销上一步
              </GlassCapsule>
            </div>
          </div>
        )}

        {/* 影院式底幕无缝叠层：「继续观看」紧贴 Hero 下缘大气层，零断层直达续播 */}
        {integrateContinueInHero && home?.continue ? (
          <div className="relative z-10 px-4 md:px-10 lg:px-12 pb-6 pt-3 bg-gradient-to-t from-[#0B0B0F] via-[#0B0B0F]/82 to-transparent space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="w-1 h-4 rounded-full bg-[var(--accent)]" />
                <h2 className="text-sm md:text-base font-bold text-white tracking-tight">继续观看</h2>
              </div>
              <button
                type="button"
                onClick={() => navigate('/mine?tab=history')}
                className="inline-flex items-center gap-1 text-xs text-white/75 hover:text-white cursor-pointer transition-colors"
              >
                全部记录 <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
              {home.continue.slice(0, 5).map((item) => {
                const resumeMeta = item as typeof item & {
                  resume_file_key?: string;
                  resume_status?: 'matched' | 'unassigned' | 'unmatched';
                  resume_label?: string;
                };
                const resumeUnconfirmed =
                  !resumeMeta.resume_file_key?.trim() &&
                  (resumeMeta.resume_status === 'unassigned' || resumeMeta.resume_status === 'unmatched');
                const resumeHint = resumeMeta.resume_label || (resumeUnconfirmed ? '待选版本' : '');
                const pct =
                  item.duration && item.position
                    ? Math.min(100, Math.round((item.position / item.duration) * 100))
                    : 0;
                return (
                  <div
                    key={item.id}
                    className="group rounded-2xl overflow-hidden bg-black/45 backdrop-blur-md border border-white/12 hover:border-[rgba(var(--ink-rgb),0.6)] transition-all shadow-xl"
                  >
                    <button
                      type="button"
                      aria-label={`续播 ${item.title || item.number}`}
                      onClick={() => openResumeItem(resumeMeta)}
                      className="block w-full relative aspect-video bg-black/60 overflow-hidden cursor-pointer"
                    >
                      <img
                        src={transport.resolveMediaUrl(item.fanart || item.poster)}
                        alt={item.title}
                        loading="lazy"
                        className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                      />
                      <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/15 to-transparent" />
                      <div className="absolute inset-0 flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity">
                        <span className="w-10 h-10 rounded-full cta-gem flex items-center justify-center shadow-lg">
                          <Play className="w-4 h-4 fill-current" />
                        </span>
                      </div>
                      <span className="absolute bottom-2 right-2 px-2 py-0.5 rounded-md bg-[var(--accent)]/90 text-[var(--on-accent)] text-[10px] font-bold tabular-nums shadow">
                        {formatTime(item.position || 0)}
                      </span>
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
                    <div className="px-2.5 py-2 flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => navigate(`/item/${item.id}`)}
                        title={item.title || item.number}
                        className="min-w-0 flex-1 text-left cursor-pointer"
                      >
                        <div className="text-xs font-medium text-white group-hover:text-[var(--ink)] truncate transition-colors">
                          {formatDisplayTitle(item, ['title'], true)}
                        </div>
                        <div className="text-[10px] text-white/55 truncate tabular-nums">
                          {item.number}{resumeHint ? ` · ${resumeHint}` : ''}
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() => navigate(`/item/${item.id}`)}
                        className="px-2 py-0.5 rounded-full bg-white/[0.08] hover:bg-white/[0.18] text-[10px] text-white/85 shrink-0 cursor-pointer transition-colors"
                      >
                        详情
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ) : null}
      </section>
    ) : null,

    continue: !integrateContinueInHero && home?.continue && home.continue.length > 0 ? (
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
            const resumeMeta = item as typeof item & {
              resume_file_key?: string;
              resume_status?: 'matched' | 'unassigned' | 'unmatched';
              resume_label?: string;
            };
            const resumeUnconfirmed =
              !resumeMeta.resume_file_key?.trim() &&
              (resumeMeta.resume_status === 'unassigned' || resumeMeta.resume_status === 'unmatched');
            const resumeHint = resumeMeta.resume_label || (resumeUnconfirmed ? '待选版本' : '');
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
                  onClick={() => openResumeItem(resumeMeta)}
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
                    <span className="truncate text-xs text-[var(--text-dim)] tabular-nums">
                      {item.number}{resumeHint ? ` · ${resumeHint}` : ''}
                    </span>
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
                      {categories.map((cat) => (
                        <CategoryCoverCard
                          key={cat.key}
                          themeKey={cat.key}
                          title={cat.label}
                          countLabel={`${cat.count.toLocaleString()} 部`}
                          posters={cat.posters?.map((url) => transport.resolveMediaUrl(url))}
                          hasCustomCover={cat.has_custom_cover}
                          customCover={cat.cover ? transport.resolveMediaUrl(cat.cover) : ''}
                          onClick={() => navigate(`/library?ct=${encodeURIComponent(cat.key)}`)}
                        />
                      ))}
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
                        {homeGroups.map((g) => (
                          <CategoryCoverCard
                            key={g.group_key}
                            themeKey="group"
                            badgeText="GROUP"
                            title={g.icon ? `${g.icon} ${g.name}` : g.name}
                            countLabel={`${g.item_count.toLocaleString()} 部`}
                            posters={g.preview_posters?.map((url) => transport.resolveMediaUrl(url))}
                            onClick={() => navigate(`/library?group=${encodeURIComponent(g.group_key)}`)}
                          />
                        ))}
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
                    const displayName = lib.disambiguator ? `${lib.name} · ${lib.disambiguator}` : lib.name;
                    const libCoverKey = `lib-${lib.id}`;
                    const menuOpen = libCoverMenuId === lib.id;
                    const isBusy = libCoverBusy === lib.id;
                    return (
                      <CategoryCoverCard
                        key={lib.id}
                        themeKey="folder"
                        title={displayName}
                        countLabel={`${lib.count.toLocaleString()} 部`}
                        posters={lib.posters?.map((url) => transport.resolveMediaUrl(url))}
                        hasCustomCover={lib.has_custom_cover}
                        customCover={lib.cover ? transport.resolveMediaUrl(lib.cover) : ''}
                        onClick={() => navigate(`/library?lib=${lib.id}`)}
                        topRightOverlay={
                          isAdmin && !transport.isDemoMode() ? (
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
                          ) : null
                        }
                      />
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
              {showPlotDeckTab ? (
                <div className="flex items-center gap-1.5 p-1 rounded-full glass-bar edge-light-subtle edge-light">
                  <GlassCapsule
                    size="sm"
                    active={activeDeckTab === 'recommend'}
                    onClick={() => setDeckTab('recommend')}
                  >
                    推荐影片
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    active={activeDeckTab === 'plot'}
                    onClick={() => setDeckTab('plot')}
                  >
                    <Sparkles className="w-3.5 h-3.5" /> 剧情桥段
                  </GlassCapsule>
                </div>
              ) : null}
            </div>
          }
        />

        {activeDeckTab === 'recommend' ? (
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

      {!hasRenderedHero ? <ArrivalsEntry variant="bar" /> : null}

      {emptySetup ? (
        <section className="glass-card p-6 md:p-10 space-y-7">
          <h1 className="text-xl md:text-3xl font-bold tracking-tight">
            {canConfigureAi ? '欢迎来到 AVera · 三步开启私人影音库' : '欢迎来到 AVera · 开启私人影音库'}
          </h1>
          <ol className={`grid gap-6 ${canConfigureAi ? 'md:grid-cols-3' : 'md:grid-cols-2'}`}>
            {([
              [FolderOpen, '接入影片文件夹或无痛搬家', '在管理 → 片源添加本地或网盘文件夹，也可从旧版 Amane、Emby 或 Jvedio 只读导入。'],
              ...(canConfigureAi
                ? [[Wand2, '连接 AI（可选）', '在管理 → AI 模型配置 DeepSeek、Gemini 等模型，解锁剧情拆解与视觉小说。'] as const]
                : []),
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
              {canConfigureAi ? (
                <GlassCapsule onClick={() => navigate('/admin?tab=ai')}>配置 AI 模型（可选）</GlassCapsule>
              ) : null}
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
