import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  BookOpen,
  ChevronRight,
  FolderOpen,
  Info,
  Layers,
  Play,
  Sparkles,
  Wand2,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchHome, fetchPlotTags } from '@/api/client';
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
  const { cardTitleFields, cloudPrefs, authUser } = useApp();
  const [heroIdx, setHeroIdx] = useState(0);
  const [deckTab, setDeckTab] = useState<'recommend' | 'plot'>('recommend');
  const [reasonsOpen, setReasonsOpen] = useState(false);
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
    queryKey: ['home'],
    queryFn: () => fetchHome(false),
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

  useEffect(() => {
    if (heroes.length <= 1) return;
    const id = window.setInterval(() => {
      setHeroIdx((i) => (i + 1) % heroes.length);
    }, 8500);
    return () => window.clearInterval(id);
  }, [heroes.length]);

  const handleRefreshHero = async () => {
    await fetchHome(true);
    await refetch();
    setHeroIdx(0);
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

  const sections: Record<string, React.ReactNode> = {
    hero: activeHero ? (
      <section className="relative rounded-3xl overflow-hidden border border-[var(--stroke)] min-h-[400px] md:min-h-[480px] lg:min-h-[520px] flex items-end shadow-[0_24px_64px_rgba(0,0,0,0.55)]">
        <img
          key={activeHero.id}
          src={transport.resolveMediaUrl(activeHero.fanart || activeHero.poster)}
          alt={activeHero.title}
          className="absolute inset-0 w-full h-full object-cover object-[50%_18%] transition-opacity duration-500"
        />
        <div className="absolute inset-0 bg-gradient-to-r from-[#0B0B0F]/95 via-[#0B0B0F]/62 to-transparent" />
        <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F] via-[#0B0B0F]/25 to-transparent" />
        <div
          className="absolute inset-0 opacity-30 mix-blend-screen pointer-events-none"
          style={{
            background: `radial-gradient(circle at 20% 80%, ${activeHero.palette?.dominant || 'var(--accent)'}, transparent 55%)`,
          }}
        />
        <div className="absolute top-4 right-4 z-10 flex items-center gap-2">
          <GlassCapsule
            size="sm"
            edgeLight
            onClick={() => void handleRefreshHero()}
            title="刷新随机推荐池"
          >
            <Wand2 className={`w-3.5 h-3.5 text-[var(--ink)] ${isFetching ? 'animate-spin' : ''}`} />
            随手翻到 · 换一批
          </GlassCapsule>
        </div>
        <div className="relative z-10 p-6 md:p-10 max-w-2xl space-y-3.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="px-2.5 py-0.5 rounded-full text-xs font-bold tracking-wider bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)] tabular-nums">
              {activeHero.number}
            </span>
            <MarkBadges
              marks={activeHero.marks}
              hasChapters={Boolean(activeHero.has_chapters)}
              isOffline={activeHero.is_online === false}
              size="sm"
            />
            {activeHero.studio ? (
              <span className="text-xs text-[var(--text-dim)]">{activeHero.studio}</span>
            ) : null}
          </div>
          <h1 className="text-2xl md:text-4xl font-bold tracking-tight text-white leading-tight line-clamp-2 pill-shadow-text">
            {activeHero.title}
          </h1>
          {activeHero.plot ? (
            <p className="text-xs md:text-sm text-[var(--text-dim)] line-clamp-2 leading-relaxed max-w-xl">
              {activeHero.plot}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <PrimaryCta size="lg" onClick={() => navigate(`/play/${activeHero.id}`)}>
              <Play className="w-4 h-4 fill-current" /> 立即播放
            </PrimaryCta>
            <GlassCapsule size="lg" edgeLight onClick={() => navigate(`/item/${activeHero.id}`)}>
              <Info className="w-4 h-4" /> 详情与章节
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
                <div
                  onClick={() => navigate(`/play/${item.id}?t=${Math.floor(item.position || 0)}`)}
                  className="relative aspect-video bg-black/50 overflow-hidden cursor-pointer"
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
                  <div className="absolute bottom-2.5 inset-x-3 flex items-center justify-between text-xs">
                    <span className="font-bold text-white pill-shadow-text tabular-nums">{item.number}</span>
                    <span className="px-2 py-0.5 rounded-full bg-black/65 text-[var(--ink)] text-[11px] font-medium tabular-nums">
                      续播 {formatTime(item.position || 0)}
                    </span>
                  </div>
                  <div className="absolute inset-x-0 bottom-0 h-1 bg-white/15">
                    <div
                      className="h-full"
                      style={{
                        width: `${pct}%`,
                        background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
                      }}
                    />
                  </div>
                </div>
                <div className="p-3 flex items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => navigate(`/item/${item.id}`)}
                    title="进入影片详情页"
                    className="text-[13px] font-medium text-white hover:text-[var(--ink)] line-clamp-1 text-left flex-1 cursor-pointer transition-colors"
                  >
                    {formatDisplayTitle(item, cardTitleFields)}
                  </button>
                  <button
                    type="button"
                    onClick={() => navigate(`/item/${item.id}`)}
                    className="px-2.5 py-1 rounded-full text-[11px] bg-white/[0.08] hover:bg-white/[0.18] text-[var(--text-dim)] hover:text-white border border-[var(--stroke)] shrink-0 inline-flex items-center gap-1 cursor-pointer transition-colors"
                  >
                    <Info className="w-3 h-3" /> 详情
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </section>
    ) : null,

    libraries: (home?.content_categories && home.content_categories.length > 0) || (home?.libraries && home.libraries.length > 0) || smartGroups.some((g) => g.pinned !== false && g.visibility_mode !== 'private') ? (
      <section className="space-y-6">
        {(() => {
          const homeGroups = smartGroups.filter((g) => g.pinned !== false && g.visibility_mode !== 'private');
          const categories = home?.content_categories ?? [];
          const hasModern = categories.length > 0 || homeGroups.length > 0;
          const activeMode = hasModern ? catalogMode : 'classic';

          return (
            <>
              <SectionHeader
                title={activeMode === 'modern' ? '片库与分组' : '文件夹'}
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
                          <Layers className="w-3.5 h-3.5" /> 大类与分组
                        </GlassCapsule>
                        <GlassCapsule
                          size="sm"
                          active={activeMode === 'classic'}
                          onClick={() => setCatalogMode('classic')}
                        >
                          <FolderOpen className="w-3.5 h-3.5" /> 经典文件夹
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
                /* 经典 Emby 文件夹视图（每库各自独立真封面，无封面走优雅暗纹占位、绝不全部重复贴图） */
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                  {(home?.libraries ?? []).map((lib) => {
                    const rawCover = lib.cover || lib.posters?.[0] || '';
                    const cover = rawCover ? transport.resolveMediaUrl(rawCover) : '';
                    const displayName = lib.disambiguator ? `${lib.name} · ${lib.disambiguator}` : lib.name;
                    return (
                      <div
                        key={lib.id}
                        onClick={() => navigate(`/library?lib=${lib.id}`)}
                        className="group cursor-pointer select-none"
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
        {(home?.rows ?? []).map((row) => (
          <section key={row.id || row.title}>
            <SectionHeader
              title={row.title}
              badge={row.count ? `${row.count} 部` : undefined}
              action={
                <GlassCapsule
                  size="sm"
                  onClick={() =>
                    navigate(row.library_id ? `/library?lib=${row.library_id}` : '/library')
                  }
                >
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
        ))}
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

  const hasAnyHomeContent =
    Boolean(activeHero) ||
    (home?.continue?.length ?? 0) > 0 ||
    (home?.libraries?.length ?? 0) > 0 ||
    (home?.recommend?.length ?? 0) > 0 ||
    (home?.rows?.length ?? 0) > 0;

  return (
    <div className="relative space-y-10 pb-8">
      {/* Dynamic Ambient Glass 随当前 Hero 主色 450ms 平滑着色 */}
      <AmbientBackdrop
        dominant={activeHero?.palette?.dominant}
        secondary={activeHero?.palette?.secondary}
      />

      {!isLoading && !hasAnyHomeContent ? (
        <EmptyGlassState
          title="片库还没有内容"
          desc={
            authUser?.role === 'admin'
              ? '前往管理工作台接入本地/网盘片库，或一键从旧版 Amane 无痛搬家，首页将自动生成推荐与横幅'
              : '请联系管理员为当前账号分配可见片库，或等待片库扫描完成'
          }
          action={
            authUser?.role === 'admin' ? (
              <PrimaryCta size="sm" onClick={() => navigate('/admin?tab=library')}>
                前往接入片库
              </PrimaryCta>
            ) : (
              <GlassCapsule size="sm" onClick={() => void refetch()}>
                刷新首页
              </GlassCapsule>
            )
          }
        />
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
