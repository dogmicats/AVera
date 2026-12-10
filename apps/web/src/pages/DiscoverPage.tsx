import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowUpRight,
  BookOpen,
  ChevronRight,
  Clapperboard,
  Dices,
  Flame,
  FolderPlus,
  Hash,
  Heart,
  Image as ImageIcon,
  Info,
  Layers,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import {
  AnalyzedFilmsPanel,
  PrefixDictPanel,
  SeriesByTagsPanel,
  SwipeDiscoveryPanel,
  VirtualFacetsPanel,
} from '@/components/discover/DiscoverParityPanels';
import { transport } from '@/adapters/transport';
import { formatMs } from '@/adapters/player';
import {
  createVisualChannel,
  deleteVisualChannel,
  fetchBrowse,
  fetchHighlightPicks,
  fetchPlotTagMedia,
  fetchPlotTags,
  fetchSimilarStills,
  fetchStillsGacha,
  fetchVisualChannels,
  fetchVisualChannelStills,
  toggleLikeStill,
} from '@/api/client';
import { MarkBadges } from '@/components/media/MarkBadges';
import { useApp } from '@/state/appStore';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import type { MediaItem, StillItem } from '@/types/amane';

type DiscoverView =
  | 'hub'
  | 'plot'
  | 'analyzed'
  | 'gallery'
  | 'gacha'
  | 'clips'
  | 'prefix'
  | 'series_by_tag'
  | 'swipe'
  | 'self_facet';

const VIEW_TITLES: Record<Exclude<DiscoverView, 'hub'>, string> = {
  plot: '剧情桥段',
  analyzed: '已拆解影片',
  gallery: '视觉画廊',
  gacha: '剧照抽卡',
  clips: '高光片段墙',
  prefix: '番号前缀字典',
  series_by_tag: '按标签找系列',
  swipe: '划卡盲盒',
  self_facet: '自建分类',
};

const VALID_VIEWS = new Set<string>([
  'hub',
  'plot',
  'analyzed',
  'gallery',
  'gacha',
  'clips',
  'prefix',
  'series_by_tag',
  'swipe',
  'self_facet',
]);

export const DiscoverPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { pushToast, openLightbox, cloudPrefs } = useApp();

  const resolveView = (raw: string | null): DiscoverView =>
    raw && VALID_VIEWS.has(raw) ? (raw as DiscoverView) : 'hub';

  const [view, setView] = useState<DiscoverView>(() => resolveView(searchParams.get('tab')));
  const [activePlotTagId, setActivePlotTagId] = useState<number>(() => Number(searchParams.get('tag') || 0));
  const [activeChannelId, setActiveChannelId] = useState<number>(0);
  const [gachaSeed, setGachaSeed] = useState(0);
  const [heroIdx, setHeroIdx] = useState(0);
  const [heroShuffleSeed, setHeroShuffleSeed] = useState(0);
  const [diceSpinning, setDiceSpinning] = useState(false);

  const [similarModal, setSimilarModal] = useState<{ source: StillItem; items: StillItem[]; loading: boolean } | null>(null);
  const [newChannelOpen, setNewChannelOpen] = useState(false);
  const [chName, setChName] = useState('');
  const [chPrompt, setChPrompt] = useState('');
  const [chColor, setChColor] = useState('#D95382');

  useEffect(() => {
    const next = resolveView(searchParams.get('tab'));
    if (next !== view) setView(next);
    const qTag = Number(searchParams.get('tag') || 0);
    if (qTag > 0 && qTag !== activePlotTagId) setActivePlotTagId(qTag);
  }, [searchParams]);

  const switchView = (next: DiscoverView, extraParams?: Record<string, string>) => {
    setView(next);
    if (next === 'hub') {
      setActivePlotTagId(0);
      setActiveChannelId(0);
      setSearchParams({});
    } else {
      setSearchParams({ tab: next, ...(extraParams || {}) });
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  // --- 数据源：大厅与子视图共享缓存，零重复请求 ---
  const { data: randomBrowse } = useQuery({
    queryKey: ['discover-random-pool', heroShuffleSeed],
    queryFn: () => fetchBrowse({ sort: 'random', limit: 24 }),
    enabled: view === 'hub',
  });

  const { data: gachaStills = [], isFetching: gachaLoading } = useQuery({
    queryKey: ['stills-gacha', gachaSeed],
    queryFn: () => fetchStillsGacha(view === 'gacha' ? 36 : 16),
    enabled: view === 'hub' || view === 'gacha',
  });

  const { data: channelsRes } = useQuery({
    queryKey: ['visual-channels'],
    queryFn: fetchVisualChannels,
    enabled: view === 'hub' || view === 'gallery',
  });

  const { data: channelStills = [] } = useQuery({
    queryKey: ['visual-channel-stills', activeChannelId],
    queryFn: () => fetchVisualChannelStills(activeChannelId),
    enabled: view === 'gallery' && activeChannelId > 0,
  });

  const { data: plotTags = [] } = useQuery({
    queryKey: ['plot-tags'],
    queryFn: () => fetchPlotTags(''),
    enabled: view === 'hub' || view === 'plot',
  });

  const { data: plotTagDetail } = useQuery({
    queryKey: ['plot-tag-media', activePlotTagId],
    queryFn: () => fetchPlotTagMedia(activePlotTagId),
    enabled: view === 'plot' && activePlotTagId > 0,
  });

  const { data: clipPicks = [] } = useQuery({
    queryKey: ['highlight-picks'],
    queryFn: fetchHighlightPicks,
    enabled: view === 'hub' || view === 'clips',
  });

  // 灵感聚焦池：优先带高质量横图/封面的随机佳作
  const inspirationPool: MediaItem[] = useMemo(() => {
    const items = randomBrowse?.items ?? [];
    const withArt = items.filter((m) => Boolean(m.fanart || m.poster));
    return withArt.length > 0 ? withArt : items;
  }, [randomBrowse]);

  const activeHero: MediaItem | undefined =
    inspirationPool[heroIdx % Math.max(1, inspirationPool.length)];

  // 剧照拼图与一眼心动画廊源（无 extrafanart 时自动用库内高清剧照/横图优雅兜底）
  const visualMosaicPool: StillItem[] = useMemo(() => {
    if (gachaStills.length > 0) return gachaStills;
    return inspirationPool
      .filter((m) => Boolean(m.fanart || m.poster))
      .map((m) => ({
        url: (m.fanart || m.poster)!,
        metadata_id: m.id,
        number: m.number,
        title: m.title,
        liked: Boolean(m.favorite),
        actors: m.actors,
      }));
  }, [gachaStills, inspirationPool]);

  const visualChannels = channelsRes?.items ?? [];

  const handleShuffleHero = () => {
    setDiceSpinning(true);
    window.setTimeout(() => setDiceSpinning(false), 420);
    if (inspirationPool.length > 1 && heroIdx + 1 < Math.min(8, inspirationPool.length)) {
      setHeroIdx((i) => i + 1);
    } else {
      setHeroIdx(0);
      setHeroShuffleSeed((s) => s + 1);
    }
  };

  const openFindSimilar = async (still: StillItem) => {
    setSimilarModal({ source: still, items: [], loading: true });
    try {
      const items = await fetchSimilarStills(still.url, still.metadata_id);
      setSimilarModal({ source: still, items, loading: false });
    } catch {
      setSimilarModal({ source: still, items: [], loading: false });
    }
  };

  return (
    <div className="relative space-y-8 pb-10">
      <AmbientBackdrop
        dominant={view === 'hub' ? activeHero?.palette?.dominant : undefined}
        secondary={view === 'hub' ? activeHero?.palette?.secondary : undefined}
      />

      {/* ===================================================================
       * Layer 0：发现大厅（映画级视觉策展 · 告别平铺胶囊罗列）
       * =================================================================== */}
      {view === 'hub' ? (
        <div className="space-y-9" data-testid="discover-editorial-hub">
          {/* 顶部三联映画 Bento 视窗 */}
          <section className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            {/* 左 7 列：此刻灵感 · 电影感主视窗 */}
            <div className="lg:col-span-7 relative rounded-3xl overflow-hidden border border-[var(--stroke-hi)] min-h-[380px] md:min-h-[430px] flex flex-col justify-between shadow-[0_24px_64px_rgba(0,0,0,0.58)] group bg-[#120F18]">
              {activeHero && (activeHero.fanart || activeHero.poster) ? (
                <img
                  key={activeHero.id}
                  src={transport.resolveMediaUrl(activeHero.fanart || activeHero.poster)}
                  alt={activeHero.title}
                  className="absolute inset-0 w-full h-full object-cover transition-transform duration-700 group-hover:scale-[1.03]"
                />
              ) : (
                <div
                  className="absolute inset-0"
                  style={{
                    background:
                      'radial-gradient(circle at 25% 25%, rgba(var(--accent-rgb), 0.34), transparent 58%), radial-gradient(circle at 80% 80%, rgba(var(--ink-rgb), 0.18), transparent 55%), #120F18',
                  }}
                />
              )}
              <div className="absolute inset-0 bg-gradient-to-r from-[#0B0B0F]/95 via-[#0B0B0F]/58 to-transparent" />
              <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F] via-[#0B0B0F]/30 to-transparent" />

              {/* 顶角灵感徽章 + 摇骰子换灵感 */}
              <div className="relative z-10 p-5 md:p-6 flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-black/45 backdrop-blur-md border border-white/15 text-[11px] font-semibold text-[var(--ink)]">
                  <Sparkles className="w-3.5 h-3.5" />
                  {activeHero?.has_chapters
                    ? '剧情精选 · 此刻灵感'
                    : activeHero?.my_rating && activeHero.my_rating >= 5
                      ? '五星私藏 · 此刻灵感'
                      : '此刻灵感'}
                </span>
                <GlassCapsule size="sm" edgeLight onClick={handleShuffleHero}>
                  <Dices className={`w-3.5 h-3.5 text-[var(--ink)] transition-transform duration-300 ${diceSpinning ? 'rotate-180' : ''}`} />
                  换一个灵感
                </GlassCapsule>
              </div>

              {/* 底部电影信息与直达动作 */}
              <div className="relative z-10 p-6 md:p-8 max-w-2xl space-y-3.5">
                {activeHero ? (
                  <>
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
                      {(activeHero.actors?.length || activeHero.studio) ? (
                        <span className="text-xs text-white/75 truncate max-w-xs">
                          {[...(activeHero.actors || []).slice(0, 2), activeHero.studio].filter(Boolean).join(' · ')}
                        </span>
                      ) : null}
                    </div>

                    <h1 className="text-2xl md:text-3xl font-bold text-white leading-tight line-clamp-2 pill-shadow-text">
                      {activeHero.title}
                    </h1>

                    {activeHero.plot ? (
                      <p className="text-xs md:text-sm text-white/70 line-clamp-2 leading-relaxed max-w-xl">
                        {activeHero.plot}
                      </p>
                    ) : null}

                    <div className="flex flex-wrap items-center gap-2.5 pt-1">
                      <PrimaryCta size="md" onClick={() => navigate(`/play/${activeHero.id}`)}>
                        <Play className="w-4 h-4 fill-current" /> 立即播放
                      </PrimaryCta>
                      <GlassCapsule size="md" edgeLight onClick={() => navigate(`/item/${activeHero.id}`)}>
                        <Info className="w-4 h-4" /> 查看详情
                      </GlassCapsule>
                      {activeHero.has_chapters || activeHero.has_story ? (
                        <GlassCapsule size="md" onClick={() => navigate(`/story/${activeHero.id}`)}>
                          <BookOpen className="w-4 h-4 text-[var(--ink)]" /> 视觉小说
                        </GlassCapsule>
                      ) : null}
                    </div>

                    {inspirationPool.length > 1 ? (
                      <div className="flex items-center gap-1.5 pt-1">
                        {inspirationPool.slice(0, 6).map((h, i) => (
                          <button
                            key={h.id}
                            type="button"
                            aria-label={`切换到 ${h.number}`}
                            onClick={() => setHeroIdx(i)}
                            className={[
                              'h-1.5 rounded-full transition-all cursor-pointer',
                              i === heroIdx % Math.min(6, inspirationPool.length)
                                ? 'w-7 bg-[var(--accent-2)]'
                                : 'w-2 bg-white/30 hover:bg-white/60',
                            ].join(' ')}
                          />
                        ))}
                      </div>
                    ) : null}
                  </>
                ) : (
                  <div className="space-y-3">
                    <h1 className="text-2xl md:text-3xl font-bold text-white">探索你的私人片库</h1>
                    <p className="text-xs text-[var(--text-dim)]">
                      接入影片后，这里将自动呈现剧照灵感、划卡盲盒、光影画廊与剧情金句。
                    </p>
                    <PrimaryCta size="sm" onClick={() => navigate('/library')}>
                      前往片库
                    </PrimaryCta>
                  </div>
                )}
              </div>
            </div>

            {/* 右 5 列：三大高视觉张力直达传送门 */}
            <div className="lg:col-span-5 flex flex-col gap-4">
              {/* 上方大图拼贴：沉浸剧照抽卡墙 */}
              <button
                type="button"
                data-testid="discover-portal-gacha"
                onClick={() => switchView('gacha')}
                className="group relative flex-1 min-h-[214px] rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] bg-[#14111B] text-left cursor-pointer transition-all shadow-xl"
              >
                <div className="absolute inset-0 grid grid-cols-2 grid-rows-2 gap-1 p-1.5">
                  {Array.from({ length: 4 }).map((_, i) => {
                    const st = visualMosaicPool[i];
                    return (
                      <div key={i} className="rounded-xl overflow-hidden bg-white/[0.04]">
                        {st?.url ? (
                          <img
                            src={transport.resolveMediaUrl(st.url)}
                            alt=""
                            className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                          />
                        ) : (
                          <div
                            className="w-full h-full"
                            style={{
                              background: `linear-gradient(135deg, rgba(var(--accent-rgb), ${0.14 + i * 0.04}), rgba(20,17,27,0.9))`,
                            }}
                          />
                        )}
                      </div>
                    );
                  })}
                </div>
                <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F]/95 via-[#0B0B0F]/35 to-transparent pointer-events-none" />
                <div className="absolute inset-x-5 bottom-4 flex items-end justify-between gap-2">
                  <div>
                    <div className="inline-flex items-center gap-1.5 text-base font-bold text-white pill-shadow-text">
                      <ImageIcon className="w-4 h-4 text-[var(--ink)]" /> 沉浸剧照抽卡
                    </div>
                    <div className="text-xs text-white/70 mt-0.5">不看番号凭第一眼直觉挑片</div>
                  </div>
                  <span className="w-9 h-9 rounded-full bg-white/10 backdrop-blur-md border border-white/15 flex items-center justify-center text-white group-hover:bg-[var(--accent)] group-hover:text-[var(--on-accent)] transition-colors">
                    <ArrowUpRight className="w-4 h-4" />
                  </span>
                </div>
              </button>

              {/* 下方双联：划卡盲盒 + 视觉画廊 */}
              <div className="grid grid-cols-2 gap-4 h-[196px]">
                {/* 划卡盲盒：扇形叠卡预览 */}
                <button
                  type="button"
                  data-testid="discover-portal-swipe"
                  onClick={() => switchView('swipe')}
                  className="group relative rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] bg-[#14111B] p-4 flex flex-col justify-between text-left cursor-pointer transition-all shadow-xl"
                >
                  <div
                    className="absolute inset-0 opacity-60 pointer-events-none"
                    style={{
                      background:
                        'radial-gradient(circle at 50% 20%, rgba(var(--accent-rgb), 0.30), transparent 70%)',
                    }}
                  />
                  {/* 三张微型扇形叠卡 */}
                  <div className="relative h-24 flex items-center justify-center pt-1">
                    {[-1, 0, 1].map((offset) => {
                      const sample = inspirationPool[(heroIdx + offset + 2 + inspirationPool.length) % Math.max(1, inspirationPool.length)];
                      const art = sample?.poster || sample?.fanart;
                      const rot =
                        offset === -1
                          ? '-rotate-12 -translate-x-6 group-hover:-rotate-16 group-hover:-translate-x-8'
                          : offset === 1
                            ? 'rotate-12 translate-x-6 group-hover:rotate-16 group-hover:translate-x-8'
                            : 'z-10 scale-105 group-hover:-translate-y-1';
                      return (
                        <div
                          key={offset}
                          className={`absolute w-14 aspect-[116/164] rounded-lg overflow-hidden border border-white/25 bg-[#1D1826] shadow-xl transition-transform duration-300 ${rot}`}
                        >
                          {art ? (
                            <img src={transport.resolveMediaUrl(art)} alt="" className="w-full h-full object-cover" />
                          ) : (
                            <div className="w-full h-full bg-gradient-to-br from-[var(--soft)] to-black/60" />
                          )}
                        </div>
                      );
                    })}
                  </div>
                  <div className="relative z-10 flex items-end justify-between gap-1">
                    <div>
                      <div className="text-sm font-bold text-white flex items-center gap-1">
                        <Flame className="w-3.5 h-3.5 text-[var(--ink)]" /> 划卡盲盒
                      </div>
                      <div className="text-[11px] text-[var(--text-dim)]">影片 / 演员随心翻</div>
                    </div>
                    <ChevronRight className="w-4 h-4 text-white/60 group-hover:translate-x-0.5 transition-transform shrink-0" />
                  </div>
                </button>

                {/* 视觉画廊：光影氛围入口 */}
                <button
                  type="button"
                  data-testid="discover-portal-gallery"
                  onClick={() => switchView('gallery')}
                  className="group relative rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] bg-[#14111B] p-4 flex flex-col justify-between text-left cursor-pointer transition-all shadow-xl"
                >
                  {visualChannels[0]?.covers?.[0] || visualChannels[0]?.cover ? (
                    <img
                      src={transport.resolveMediaUrl(visualChannels[0].covers?.[0] || visualChannels[0].cover)}
                      alt=""
                      className="absolute inset-0 w-full h-full object-cover opacity-45 group-hover:scale-105 transition-transform duration-500"
                    />
                  ) : (
                    <div
                      className="absolute inset-0"
                      style={{
                        background:
                          'radial-gradient(circle at 20% 25%, rgba(126,98,232,0.35), transparent 60%), radial-gradient(circle at 85% 75%, rgba(217,83,130,0.3), transparent 60%)',
                      }}
                    />
                  )}
                  <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F]/95 via-[#0B0B0F]/45 to-transparent pointer-events-none" />
                  <div className="relative z-10 flex items-center gap-1.5">
                    {['#D95382', '#D4913B', '#7E62E8', '#2BA89C'].map((c) => (
                      <span
                        key={c}
                        className="w-2.5 h-2.5 rounded-full border border-white/30 shadow"
                        style={{ backgroundColor: c }}
                      />
                    ))}
                    {visualChannels.length > 0 ? (
                      <span className="ml-auto px-2 py-0.5 rounded-full bg-black/55 text-[10px] text-white/80 tabular-nums">
                        {visualChannels.length} 频道
                      </span>
                    ) : null}
                  </div>
                  <div className="relative z-10 flex items-end justify-between gap-1">
                    <div>
                      <div className="text-sm font-bold text-white flex items-center gap-1">
                        <Layers className="w-3.5 h-3.5 text-[var(--ink)]" /> 视觉画廊
                      </div>
                      <div className="text-[11px] text-white/70">按光影氛围逛片</div>
                    </div>
                    <ChevronRight className="w-4 h-4 text-white/60 group-hover:translate-x-0.5 transition-transform shrink-0" />
                  </div>
                </button>
              </div>
            </div>
          </section>

          {/* 2. 一眼心动 · 沉浸纯图剧照带（零番号文字，点图直达影片详情） */}
          {visualMosaicPool.length > 0 ? (
            <section className="space-y-4">
              <SectionHeader
                title="一眼心动"
                action={
                  <div className="flex items-center gap-2">
                    <GlassCapsule size="sm" onClick={() => setGachaSeed((s) => s + 1)}>
                      <RefreshCw className={`w-3.5 h-3.5 ${gachaLoading ? 'animate-spin' : ''}`} /> 换一批
                    </GlassCapsule>
                    <GlassCapsule size="sm" onClick={() => switchView('gacha')}>
                      全屏剧照墙 <ChevronRight className="w-3.5 h-3.5" />
                    </GlassCapsule>
                  </div>
                }
              />
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2.5">
                {visualMosaicPool.slice(0, 8).map((s, idx) => (
                  <div
                    key={`${s.url}-${idx}`}
                    onClick={() => s.metadata_id && navigate(`/item/${s.metadata_id}`)}
                    className="group relative aspect-[16/10] rounded-2xl overflow-hidden bg-[#1D1B24] cursor-pointer border border-white/[0.06] hover:border-[rgba(var(--ink-rgb),0.5)] transition-all"
                  >
                    <img
                      src={transport.resolveMediaUrl(s.url)}
                      alt=""
                      loading="lazy"
                      className="w-full h-full object-cover group-hover:scale-[1.04] transition-transform duration-500"
                    />
                    <div className="absolute top-2 right-2 flex gap-1.5 opacity-0 group-hover:opacity-100 transition-opacity">
                      <button
                        type="button"
                        title="找类似画面"
                        onClick={(e) => {
                          e.stopPropagation();
                          void openFindSimilar(s);
                        }}
                        className="w-7 h-7 rounded-full bg-black/65 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                      >
                        <Search className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        title="收藏剧照"
                        onClick={async (e) => {
                          e.stopPropagation();
                          await toggleLikeStill(s.url, s.metadata_id, !s.liked);
                          pushToast('剧照喜爱状态已更新', 'accent');
                        }}
                        className="w-7 h-7 rounded-full bg-black/65 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                      >
                        <Heart className={`w-3.5 h-3.5 ${s.liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {/* 3. 视觉画廊频道精选（仅在有视觉频道数据时优雅展开） */}
          {visualChannels.length > 0 ? (
            <section className="space-y-4">
              <SectionHeader
                title="视觉画廊"
                badge={`${visualChannels.length} 个氛围频道`}
                action={
                  <div className="flex items-center gap-2">
                    <GlassCapsule size="sm" onClick={() => setNewChannelOpen(true)}>
                      <Plus className="w-3.5 h-3.5 text-[var(--ink)]" /> 新建频道
                    </GlassCapsule>
                    <GlassCapsule size="sm" onClick={() => switchView('gallery')}>
                      全部频道 <ChevronRight className="w-3.5 h-3.5" />
                    </GlassCapsule>
                  </div>
                }
              />
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                {visualChannels.slice(0, 4).map((ch) => (
                  <div
                    key={ch.id}
                    onClick={() => {
                      setActiveChannelId(ch.id);
                      switchView('gallery');
                    }}
                    className="glass-card overflow-hidden cursor-pointer group"
                  >
                    <div className="grid grid-cols-2 gap-0.5 aspect-[16/10] bg-black/40 overflow-hidden">
                      {(ch.covers || (ch.cover ? [ch.cover] : [])).slice(0, 2).map((c, idx) => (
                        <img
                          key={idx}
                          src={transport.resolveMediaUrl(c)}
                          alt={ch.name}
                          className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                        />
                      ))}
                    </div>
                    <div className="p-3.5 flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        {ch.color_hint ? (
                          <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: ch.color_hint }} />
                        ) : null}
                        <span className="text-sm font-bold text-white truncate">{ch.name}</span>
                      </div>
                      <span className="text-[11px] text-[var(--ink)] tabular-nums shrink-0">{ch.count || 0} 张</span>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {/* 4. 剧情与金句切入（仅在有 AI 剧情桥段时展示，无数据时绝不留空框） */}
          {plotTags.length > 0 ? (
            <section className="space-y-4">
              <SectionHeader
                title="凭台词与桥段入戏"
                badge={`${plotTags.length} 个桥段`}
                action={
                  <div className="flex items-center gap-2">
                    <GlassCapsule size="sm" onClick={() => switchView('analyzed')}>
                      <BookOpen className="w-3.5 h-3.5 text-[var(--ink)]" /> 已拆解影片
                    </GlassCapsule>
                    <GlassCapsule size="sm" onClick={() => switchView('plot')}>
                      全部桥段 <ChevronRight className="w-3.5 h-3.5" />
                    </GlassCapsule>
                  </div>
                }
              />
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                {plotTags.slice(0, 4).map((tag) => (
                  <div
                    key={tag.id}
                    onClick={() => {
                      setActivePlotTagId(tag.id);
                      switchView('plot', { tag: String(tag.id) });
                    }}
                    className="group relative aspect-[16/10] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-all"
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
                    <div className="absolute inset-0 bg-gradient-to-t from-black/92 via-black/35 to-transparent" />
                    <div className="absolute bottom-3 inset-x-3.5 space-y-1">
                      <div className="flex items-center justify-between">
                        <span className="text-base font-bold text-white"># {tag.name}</span>
                        <span className="text-xs text-[var(--ink)] tabular-nums">{tag.count || 0}</span>
                      </div>
                      {tag.hook_quote ? (
                        <p className="text-[11px] text-[var(--gold)] line-clamp-1">{tag.hook_quote}</p>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {/* 5. 高光片段精选（有收藏截帧时直接亮出可跳秒画廊） */}
          {clipPicks.length > 0 ? (
            <section className="space-y-4">
              <SectionHeader
                title="高光片段精选"
                badge={`${clipPicks.length} 段`}
                action={
                  <GlassCapsule size="sm" onClick={() => switchView('clips')}>
                    全部片段 <ChevronRight className="w-3.5 h-3.5" />
                  </GlassCapsule>
                }
              />
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                {clipPicks.slice(0, 4).map((p, idx) => (
                  <div
                    key={`${p.metadata_id}-${p.ms}-${idx}`}
                    onClick={() => navigate(`/play/${p.metadata_id || 0}?t=${Math.floor(p.t)}`)}
                    className="glass-card overflow-hidden cursor-pointer group"
                  >
                    <div className="relative aspect-video bg-black/50">
                      <img
                        src={transport.resolveMediaUrl(p.url)}
                        alt={p.number || ''}
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      />
                      <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-transparent" />
                      <span className="absolute bottom-2.5 left-2.5 px-2 py-0.5 rounded bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-bold tabular-nums inline-flex items-center gap-1">
                        <Play className="w-3 h-3 fill-current" /> {formatMs(p.ms)}
                      </span>
                      {p.number ? (
                        <span className="absolute bottom-2.5 right-2.5 text-xs font-bold text-white pill-shadow-text">
                          {p.number}
                        </span>
                      ) : null}
                    </div>
                    {p.title ? <div className="p-3 text-xs text-white line-clamp-1">{p.title}</div> : null}
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {/* 6. 进阶探索工具坞（优雅收在底部，绝不喧宾夺主） */}
          <section className="space-y-3.5">
            <SectionHeader title="更多探索方式" />
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="discover-tools-dock">
              {([
                {
                  viewKey: 'prefix' as const,
                  icon: Hash,
                  title: '番号前缀字典',
                  hint: '按字母与厂牌速查',
                },
                {
                  viewKey: 'series_by_tag' as const,
                  icon: Search,
                  title: '按标签找系列',
                  hint: '多标签交集挖宝藏',
                },
                {
                  viewKey: 'clips' as const,
                  icon: Clapperboard,
                  title: '高光片段墙',
                  hint: clipPicks.length > 0 ? `${clipPicks.length} 段精彩跳秒` : '收藏片段一键空降',
                },
                {
                  viewKey: 'analyzed' as const,
                  icon: BookOpen,
                  title: '剧情与轻小说',
                  hint: plotTags.length > 0 ? `${plotTags.length} 个剧情桥段` : '已拆解章节影片',
                },
                {
                  viewKey: 'self_facet' as const,
                  icon: FolderPlus,
                  title: '自建虚拟分类',
                  hint: '专属个人标签归档',
                },
              ]).map((tool) => {
                const Icon = tool.icon;
                return (
                  <button
                    key={tool.viewKey}
                    type="button"
                    onClick={() => switchView(tool.viewKey)}
                    className="group glass-card p-4 text-left flex flex-col justify-between gap-3 hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-all"
                  >
                    <div className="flex items-center justify-between">
                      <span className="w-9 h-9 rounded-xl bg-[var(--soft)] text-[var(--ink)] flex items-center justify-center group-hover:scale-105 transition-transform">
                        <Icon className="w-4 h-4" />
                      </span>
                      <ChevronRight className="w-4 h-4 text-[var(--text-faint)] group-hover:text-white group-hover:translate-x-0.5 transition-all" />
                    </div>
                    <div>
                      <div className="text-sm font-bold text-white">{tool.title}</div>
                      <div className="text-[11px] text-[var(--text-dim)] mt-0.5 truncate">{tool.hint}</div>
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
        </div>
      ) : (
        /* ===================================================================
         * Layer 1：聚焦子视图（极简返回导航 + 专属操作，零多余胶囊）
         * =================================================================== */
        <div className="space-y-6" data-testid={`discover-subview-${view}`}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <GlassCapsule size="sm" onClick={() => switchView('hub')}>
                <ArrowLeft className="w-3.5 h-3.5" /> 发现大厅
              </GlassCapsule>
              <h1 className="text-xl font-bold text-white tracking-tight">
                {VIEW_TITLES[view]}
              </h1>
            </div>

            {/* 仅显示当前子视图最核心的 1-2 个上下文动作 */}
            <div className="flex items-center gap-2">
              {view === 'gacha' ? (
                <GlassCapsule size="sm" edgeLight onClick={() => setGachaSeed((s) => s + 1)}>
                  <RefreshCw className={`w-3.5 h-3.5 ${gachaLoading ? 'animate-spin' : ''}`} /> 换一批
                </GlassCapsule>
              ) : null}
              {view === 'gallery' ? (
                <>
                  {activeChannelId > 0 ? (
                    <GlassCapsule size="sm" onClick={() => setActiveChannelId(0)}>
                      全部频道
                    </GlassCapsule>
                  ) : null}
                  <GlassCapsule size="sm" edgeLight onClick={() => setNewChannelOpen(true)}>
                    <Plus className="w-3.5 h-3.5 text-[var(--ink)]" /> 新建频道
                  </GlassCapsule>
                </>
              ) : null}
              {view === 'plot' || view === 'analyzed' ? (
                <div className="flex items-center gap-1.5 p-1 rounded-full glass-bar edge-light-subtle edge-light">
                  <GlassCapsule
                    size="sm"
                    active={view === 'plot'}
                    onClick={() => {
                      setActivePlotTagId(0);
                      switchView('plot');
                    }}
                  >
                    <Sparkles className="w-3.5 h-3.5" /> 剧情桥段
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    active={view === 'analyzed'}
                    onClick={() => switchView('analyzed')}
                  >
                    <BookOpen className="w-3.5 h-3.5" /> 已拆解影片
                  </GlassCapsule>
                </div>
              ) : null}
            </div>
          </div>

          {/* Sub 1: AI 剧情桥段 */}
          {view === 'plot' ? (
            activePlotTagId > 0 && plotTagDetail ? (
              <div className="space-y-6">
                <div className="flex items-center gap-3">
                  <GlassCapsule size="sm" onClick={() => setActivePlotTagId(0)}>
                    ← 全部桥段
                  </GlassCapsule>
                  <h2 className="text-lg font-bold text-white"># {plotTagDetail.tag.name}</h2>
                  <span className="text-xs text-[var(--ink)]">{plotTagDetail.total} 部影片</span>
                </div>

                {plotTagDetail.scenes && plotTagDetail.scenes.length > 0 ? (
                  <section>
                    <SectionHeader title="直达桥段片段" />
                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                      {plotTagDetail.scenes.map((sc, i) => (
                        <div
                          key={`${sc.metadata_id}-${sc.chapter_idx}-${i}`}
                          onClick={() => navigate(`/play/${sc.metadata_id}?t=${Math.floor(sc.start_ms / 1000)}`)}
                          className="glass-card overflow-hidden cursor-pointer group"
                        >
                          <div className="relative aspect-video bg-black/50">
                            <img
                              src={transport.resolveMediaUrl(sc.thumb || sc.fanart || sc.poster)}
                              alt={sc.chapter_title}
                              className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                            />
                            <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-transparent to-transparent" />
                            <span className="absolute bottom-2.5 left-3 px-2 py-0.5 rounded bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-bold tabular-nums">
                              {formatMs(sc.start_ms)}
                            </span>
                            <span className="absolute bottom-2.5 right-3 text-xs font-bold text-white pill-shadow-text">
                              {sc.number}
                            </span>
                          </div>
                          <div className="p-3.5 space-y-1">
                            <div className="text-sm font-semibold text-white line-clamp-1">{sc.chapter_title}</div>
                            {sc.quote_text ? <p className="text-xs text-[var(--gold)] line-clamp-1">{sc.quote_text}</p> : null}
                            <p className="text-[11px] text-[var(--text-dim)] line-clamp-1">{sc.title}</p>
                          </div>
                        </div>
                      ))}
                    </div>
                  </section>
                ) : null}

                <section>
                  <SectionHeader title="关联影片" />
                  <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
                    {plotTagDetail.items.map((m) => (
                      <PosterCard key={m.id} item={m} list={plotTagDetail.items} />
                    ))}
                  </div>
                </section>
              </div>
            ) : plotTags.length === 0 ? (
              <EmptyGlassState
                icon={<Sparkles className="w-6 h-6" />}
                title="还没有生成剧情桥段"
                desc="在影片详情页点击「立即 AI 拆解章节」，系统会自动沉淀剧情桥段与台词金句"
              />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                {plotTags.map((tag) => (
                  <div
                    key={tag.id}
                    onClick={() => setActivePlotTagId(tag.id)}
                    className="group relative aspect-[16/10] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-all"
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
                    <div className="absolute inset-0 bg-gradient-to-t from-black/90 via-black/35 to-transparent" />
                    <div className="absolute top-3 left-3">
                      {tag.category ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] bg-black/55 backdrop-blur-md text-white/85 border border-white/15">
                          {tag.category}
                        </span>
                      ) : null}
                    </div>
                    <div className="absolute bottom-3 inset-x-3.5 space-y-1">
                      <div className="flex items-center justify-between">
                        <span className="text-base font-bold text-white"># {tag.name}</span>
                        <span className="text-xs text-[var(--ink)] tabular-nums">{tag.count || 0}</span>
                      </div>
                      {tag.hook_quote ? <p className="text-[11px] text-[var(--gold)] line-clamp-1">{tag.hook_quote}</p> : null}
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : null}

          {view === 'analyzed' ? <AnalyzedFilmsPanel /> : null}

          {/* Sub 2: 视觉画廊 */}
          {view === 'gallery' ? (
            <div className="space-y-5">
              {visualChannels.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2">
                  {visualChannels.map((ch) => (
                    <GlassCapsule
                      key={ch.id}
                      size="sm"
                      active={activeChannelId === ch.id}
                      onClick={() => setActiveChannelId(activeChannelId === ch.id ? 0 : ch.id)}
                    >
                      {ch.color_hint ? (
                        <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: ch.color_hint }} />
                      ) : null}
                      <span>{ch.name}</span>
                      {ch.count ? <span className="text-[11px] opacity-70 tabular-nums">{ch.count}</span> : null}
                    </GlassCapsule>
                  ))}
                </div>
              ) : null}

              {activeChannelId === 0 ? (
                visualChannels.length === 0 ? (
                  <EmptyGlassState
                    icon={<Layers className="w-6 h-6" />}
                    title="暂无视觉画廊频道"
                    desc="点击右上角「新建频道」，用大白话描述想要的画面氛围即可开始按光影逛片"
                    action={
                      <PrimaryCta size="sm" onClick={() => setNewChannelOpen(true)}>
                        <Plus className="w-3.5 h-3.5" /> 新建自定义频道
                      </PrimaryCta>
                    }
                  />
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    {visualChannels.map((ch) => (
                      <div
                        key={ch.id}
                        onClick={() => setActiveChannelId(ch.id)}
                        className="glass-card overflow-hidden cursor-pointer group relative"
                      >
                        <div className="grid grid-cols-2 gap-0.5 aspect-[16/10] bg-black/40 overflow-hidden">
                          {(ch.covers || (ch.cover ? [ch.cover] : [])).slice(0, 2).map((c, idx) => (
                            <img
                              key={idx}
                              src={transport.resolveMediaUrl(c)}
                              alt={ch.name}
                              className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                            />
                          ))}
                        </div>
                        <div className="p-3.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-sm font-bold text-white truncate">{ch.name}</span>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <span className="text-[11px] text-[var(--ink)] tabular-nums">{ch.count || 0} 张</span>
                              {ch.is_builtin === 0 ? (
                                <button
                                  type="button"
                                  title="删除自定义频道"
                                  onClick={async (e) => {
                                    e.stopPropagation();
                                    await deleteVisualChannel(ch.id);
                                    pushToast(`已删除视觉频道「${ch.name}」`, 'accent');
                                    void qc.invalidateQueries({ queryKey: ['visual-channels'] });
                                  }}
                                  className="p-1 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                                >
                                  <Trash2 className="w-3.5 h-3.5" />
                                </button>
                              ) : null}
                            </div>
                          </div>
                          {ch.prompt_text ? (
                            <p className="text-[11px] text-[var(--text-dim)] mt-1 line-clamp-1">{ch.prompt_text}</p>
                          ) : null}
                        </div>
                      </div>
                    ))}
                  </div>
                )
              ) : (
                <div className="columns-2 sm:columns-3 lg:columns-4 gap-3.5 space-y-3.5">
                  {channelStills.map((s, idx) => (
                    <div
                      key={`${s.url}-${idx}`}
                      className="group relative break-inside-avoid rounded-2xl overflow-hidden border border-[var(--stroke)] bg-[var(--card)]"
                    >
                      <img
                        src={transport.resolveMediaUrl(s.url)}
                        alt={s.number || ''}
                        onClick={() =>
                          openLightbox(
                            channelStills.map((x) => ({
                              url: x.url,
                              title: x.number,
                              subtitle: x.title,
                              metadataId: x.metadata_id,
                            })),
                            idx,
                          )
                        }
                        className="w-full block cursor-zoom-in"
                      />
                      <div className="p-2.5 flex items-center justify-between gap-2 text-xs">
                        <button
                          type="button"
                          onClick={() => navigate(`/item/${s.metadata_id}`)}
                          className="font-bold text-[var(--ink)] hover:underline cursor-pointer truncate"
                        >
                          {s.number || `#${s.metadata_id}`}
                        </button>
                        <button
                          type="button"
                          onClick={() => void openFindSimilar(s)}
                          className="px-2 py-0.5 rounded-full bg-white/10 hover:bg-white/20 text-[11px] text-white cursor-pointer shrink-0"
                        >
                          找类似画面
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : null}

          {/* Sub 3: 沉浸式剧照抽卡墙（纯图零番号文字，点击直达详情） */}
          {view === 'gacha' ? (
            gachaStills.length === 0 ? (
              <EmptyGlassState
                icon={<ImageIcon className="w-6 h-6" />}
                title="暂无可抽卡的剧照"
                desc="刮削补全剧照后，这里将汇集全库沉浸式海报墙"
              />
            ) : (
              <div
                className="gap-2 space-y-2"
                style={{
                  columnCount: Math.max(2, Math.min(4, Number(cloudPrefs.still_columns || 3))),
                }}
              >
                {gachaStills.map((s, idx) => (
                  <div
                    key={`${s.url}-${idx}`}
                    onClick={() => s.metadata_id && navigate(`/item/${s.metadata_id}`)}
                    className="group relative break-inside-avoid rounded-xl overflow-hidden bg-[#2E2E36] cursor-pointer"
                  >
                    <img
                      src={transport.resolveMediaUrl(s.url)}
                      alt=""
                      loading="lazy"
                      className="w-full block group-hover:scale-[1.02] group-hover:brightness-105 transition duration-300"
                    />
                    <div className="absolute top-2 right-2 flex gap-1.5 opacity-0 group-hover:opacity-100 transition-opacity">
                      <button
                        type="button"
                        title="找类似画面"
                        onClick={(e) => {
                          e.stopPropagation();
                          void openFindSimilar(s);
                        }}
                        className="w-7 h-7 rounded-full bg-black/65 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                      >
                        <Search className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        title="收藏剧照"
                        onClick={async (e) => {
                          e.stopPropagation();
                          await toggleLikeStill(s.url, s.metadata_id, !s.liked);
                          pushToast('剧照喜爱状态已更新', 'accent');
                        }}
                        className="w-7 h-7 rounded-full bg-black/65 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                      >
                        <Heart className={`w-3.5 h-3.5 ${s.liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : null}

          {/* Sub 4: 高光片段墙 */}
          {view === 'clips' ? (
            clipPicks.length === 0 ? (
              <EmptyGlassState
                icon={<Clapperboard className="w-6 h-6" />}
                title="还没有收藏的高光截帧"
                desc="在播放页按 S 键，或在影片详情高光条中收藏精彩时间点，它们会汇聚于此"
              />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
                {clipPicks.map((p, idx) => (
                  <div
                    key={`${p.metadata_id}-${p.ms}-${idx}`}
                    onClick={() => navigate(`/play/${p.metadata_id || 0}?t=${Math.floor(p.t)}`)}
                    className="glass-card overflow-hidden cursor-pointer group"
                  >
                    <div className="relative aspect-video bg-black/50">
                      <img
                        src={transport.resolveMediaUrl(p.url)}
                        alt={p.number || ''}
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      />
                      <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-transparent" />
                      <span className="absolute bottom-2.5 left-2.5 px-2 py-0.5 rounded bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-bold tabular-nums inline-flex items-center gap-1">
                        <Play className="w-3 h-3 fill-current" /> {formatMs(p.ms)}
                      </span>
                      {p.number ? (
                        <span className="absolute bottom-2.5 right-2.5 text-xs font-bold text-white pill-shadow-text">
                          {p.number}
                        </span>
                      ) : null}
                    </div>
                    {p.title ? <div className="p-3 text-xs text-white line-clamp-1">{p.title}</div> : null}
                  </div>
                ))}
              </div>
            )
          ) : null}

          {view === 'prefix' ? <PrefixDictPanel /> : null}
          {view === 'series_by_tag' ? <SeriesByTagsPanel /> : null}
          {view === 'swipe' ? <SwipeDiscoveryPanel /> : null}
          {view === 'self_facet' ? <VirtualFacetsPanel /> : null}
        </div>
      )}

      {/* 新建自定义视觉频道弹窗 */}
      {newChannelOpen ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setNewChannelOpen(false)}
        >
          <div
            className="w-full max-w-md rounded-3xl glass-bar edge-light p-6 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-white">新建自定义视觉频道</h3>
              <button type="button" onClick={() => setNewChannelOpen(false)} className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="block text-[var(--text-dim)] mb-1">频道名称</label>
                <input
                  value={chName}
                  onChange={(e) => setChName(e.target.value)}
                  placeholder="如：深夜霓虹雨景"
                  className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
              </div>
              <div>
                <label className="block text-[var(--text-dim)] mb-1">画面氛围描述</label>
                <textarea
                  rows={3}
                  value={chPrompt}
                  onChange={(e) => setChPrompt(e.target.value)}
                  placeholder="描述光线、氛围、服装或场景，如：夜晚雨中霓虹反光、柔和暖灯室内特写…"
                  className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[var(--text-dim)]">主色标：</span>
                {['#D95382', '#7E62E8', '#4E7AE6', '#2BA89C', '#D4913B', '#D96857'].map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setChColor(c)}
                    className={`w-6 h-6 rounded-full cursor-pointer border-2 ${chColor === c ? 'border-white scale-110' : 'border-transparent'}`}
                    style={{ backgroundColor: c }}
                  />
                ))}
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <GlassCapsule size="sm" onClick={() => setNewChannelOpen(false)}>取消</GlassCapsule>
              <PrimaryCta
                size="sm"
                onClick={async () => {
                  if (!chName.trim() || !chPrompt.trim()) return;
                  await createVisualChannel(chName.trim(), chPrompt.trim(), chColor);
                  setChName('');
                  setChPrompt('');
                  setNewChannelOpen(false);
                  pushToast('自定义视觉频道已创建', 'accent');
                  void qc.invalidateQueries({ queryKey: ['visual-channels'] });
                }}
              >
                创建频道
              </PrimaryCta>
            </div>
          </div>
        </div>
      ) : null}

      {/* 以图找相似弹窗 */}
      {similarModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setSimilarModal(null)}
        >
          <div
            className="w-full max-w-4xl max-h-[82vh] flex flex-col rounded-3xl glass-bar edge-light overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-4 border-b border-[var(--stroke)] flex items-center justify-between">
              <div className="flex items-center gap-3">
                <img src={transport.resolveMediaUrl(similarModal.source.url)} alt="" className="w-12 h-8 rounded object-cover" />
                <div>
                  <div className="text-sm font-bold text-white">跨片相似画面</div>
                  <div className="text-xs text-[var(--text-dim)]">点击任意剧照直达影片详情</div>
                </div>
              </div>
              <button type="button" onClick={() => setSimilarModal(null)} className="p-1.5 text-[var(--text-dim)] hover:text-white cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto">
              {similarModal.loading ? (
                <div className="py-12 text-center text-sm text-[var(--text-dim)]">正在比对全库相似画面…</div>
              ) : (
                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
                  {similarModal.items.map((it, i) => (
                    <div
                      key={`${it.url}-${i}`}
                      onClick={() => {
                        setSimilarModal(null);
                        navigate(`/item/${it.metadata_id}`);
                      }}
                      className="glass-card overflow-hidden cursor-pointer"
                    >
                      <img src={transport.resolveMediaUrl(it.url)} alt="" className="w-full aspect-video object-cover" />
                      <div className="p-2 text-xs font-bold text-[var(--ink)]">{it.number || `#${it.metadata_id}`}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};
