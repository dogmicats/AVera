import React, { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Clapperboard,
  Flame,
  FolderPlus,
  Hash,
  Heart,
  Image as ImageIcon,
  Layers,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Tag,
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
  fetchFacets,
  fetchHighlightPicks,
  fetchPlotTagMedia,
  fetchPlotTags,
  fetchSimilarStills,
  fetchStillsGacha,
  fetchVisualChannels,
  fetchVisualChannelStills,
  toggleLikeStill,
} from '@/api/client';
import { useApp } from '@/state/appStore';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import type { StillItem } from '@/types/amane';

type DiscoverTab = 'facets' | 'plot' | 'gallery' | 'gacha' | 'clips' | 'prefix' | 'series_by_tag' | 'swipe' | 'self_facet';

export const DiscoverPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { pushToast, openLightbox } = useApp();

  const initialTab = (searchParams.get('tab') as DiscoverTab) || 'plot';
  const [tab, setTab] = useState<DiscoverTab>(initialTab);
  React.useEffect(() => {
    const qTab = searchParams.get('tab') as DiscoverTab | null;
    if (qTab && qTab !== tab) setTab(qTab);
  }, [searchParams]);
  const [facetKind, setFacetKind] = useState<'tag' | 'series' | 'studio' | 'director'>('tag');
  const [facetQ, setFacetQ] = useState('');

  const [activePlotTagId, setActivePlotTagId] = useState<number>(() => Number(searchParams.get('tag') || 0));
  const [plotSubView, setPlotSubView] = useState<'tags' | 'analyzed'>('tags');
  const [activeChannelId, setActiveChannelId] = useState<number>(0);
  const [gachaSeed, setGachaSeed] = useState(0);
  const [similarModal, setSimilarModal] = useState<{ source: StillItem; items: StillItem[]; loading: boolean } | null>(null);
  const [newChannelOpen, setNewChannelOpen] = useState(false);
  const [chName, setChName] = useState('');
  const [chPrompt, setChPrompt] = useState('');
  const [chColor, setChColor] = useState('#D95382');

  const { data: facets = [] } = useQuery({
    queryKey: ['facets', facetKind, facetQ],
    queryFn: () => fetchFacets(facetKind, facetQ),
    enabled: tab === 'facets',
  });

  const { data: plotTags = [] } = useQuery({
    queryKey: ['plot-tags'],
    queryFn: () => fetchPlotTags(''),
    enabled: tab === 'plot',
  });

  const { data: plotTagDetail } = useQuery({
    queryKey: ['plot-tag-media', activePlotTagId],
    queryFn: () => fetchPlotTagMedia(activePlotTagId),
    enabled: tab === 'plot' && activePlotTagId > 0,
  });

  const { data: channelsRes } = useQuery({
    queryKey: ['visual-channels'],
    queryFn: fetchVisualChannels,
    enabled: tab === 'gallery',
  });

  const { data: channelStills = [] } = useQuery({
    queryKey: ['visual-channel-stills', activeChannelId],
    queryFn: () => fetchVisualChannelStills(activeChannelId),
    enabled: tab === 'gallery' && activeChannelId > 0,
  });

  const { data: gachaStills = [], isFetching: gachaLoading } = useQuery({
    queryKey: ['stills-gacha', gachaSeed],
    queryFn: () => fetchStillsGacha(36),
    enabled: tab === 'gacha',
  });

  const { data: clipPicks = [] } = useQuery({
    queryKey: ['highlight-picks'],
    queryFn: fetchHighlightPicks,
    enabled: tab === 'clips',
  });

  const switchTab = (next: DiscoverTab) => {
    setTab(next);
    setSearchParams({ tab: next });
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
    <div className="space-y-6">
      <AmbientBackdrop />

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">发现广场</h1>
          <p className="text-xs text-[var(--text-faint)] mt-0.5">
            AI 剧情桥段墙 · SigLIP 2 视觉画廊 · 以图找相似 · 剧照抽卡 · 高光片段墙 · 分类体系
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 p-1.5 rounded-3xl glass-bar edge-light-subtle edge-light">
          <GlassCapsule size="sm" active={tab === 'plot'} onClick={() => switchTab('plot')}>
            <Sparkles className="w-3.5 h-3.5" /> 剧情桥段
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'gallery'} onClick={() => switchTab('gallery')}>
            <Layers className="w-3.5 h-3.5" /> 视觉画廊
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'gacha'} onClick={() => switchTab('gacha')}>
            <ImageIcon className="w-3.5 h-3.5" /> 剧照抽卡
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'clips'} onClick={() => switchTab('clips')}>
            <Clapperboard className="w-3.5 h-3.5" /> 独立片段墙
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'facets'} onClick={() => switchTab('facets')}>
            <Tag className="w-3.5 h-3.5" /> 分类体系
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'prefix'} onClick={() => switchTab('prefix')}>
            <Hash className="w-3.5 h-3.5" /> 番号前缀字典
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'series_by_tag'} onClick={() => switchTab('series_by_tag')}>
            <Search className="w-3.5 h-3.5" /> 按标签找系列
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'swipe'} onClick={() => switchTab('swipe')}>
            <Flame className="w-3.5 h-3.5" /> 划卡选片 / 演员
          </GlassCapsule>
          <GlassCapsule size="sm" active={tab === 'self_facet'} onClick={() => switchTab('self_facet')}>
            <FolderPlus className="w-3.5 h-3.5" /> 自建分类
          </GlassCapsule>
        </div>
      </div>

      {/* 1. AI 剧情桥段墙 + 已拆解影片（v3.0.1.0 AnalyzedFilmsPage 对齐） */}
      {tab === 'plot' ? (
        <div className="space-y-6">
          {activePlotTagId === 0 ? (
            <div className="flex items-center gap-2">
              <GlassCapsule size="sm" active={plotSubView === 'tags'} onClick={() => setPlotSubView('tags')}>
                <Sparkles className="w-3.5 h-3.5" /> 剧情桥段标签墙
              </GlassCapsule>
              <GlassCapsule size="sm" active={plotSubView === 'analyzed'} onClick={() => setPlotSubView('analyzed')}>
                <Layers className="w-3.5 h-3.5" /> 已用 AI 拆解的影片
              </GlassCapsule>
            </div>
          ) : null}
          {activePlotTagId === 0 && plotSubView === 'analyzed' ? (
            <AnalyzedFilmsPanel />
          ) : activePlotTagId > 0 && plotTagDetail ? (
            <div className="space-y-6">
              <div className="flex items-center gap-3">
                <GlassCapsule size="sm" onClick={() => setActivePlotTagId(0)}>
                  ← 返回全部桥段
                </GlassCapsule>
                <h2 className="text-xl font-bold text-white"># {plotTagDetail.tag.name}</h2>
                <span className="text-xs text-[var(--ink)]">{plotTagDetail.total} 部关联影片</span>
              </div>

              {plotTagDetail.scenes && plotTagDetail.scenes.length > 0 ? (
                <section>
                  <SectionHeader title="直达桥段片段" subtitle="点击任意片段直接跳转到该幕开始秒数" />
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
          )}
        </div>
      ) : null}

      {/* 2. SigLIP 2 视觉频道画廊 + 自定义频道新建 */}
      {tab === 'gallery' ? (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {(channelsRes?.items ?? []).map((ch) => (
                <GlassCapsule
                  key={ch.id}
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
            <GlassCapsule size="sm" edgeLight onClick={() => setNewChannelOpen(true)}>
              <Plus className="w-3.5 h-3.5 text-[var(--ink)]" /> 新建自定义频道
            </GlassCapsule>
          </div>

          {activeChannelId === 0 ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              {(channelsRes?.items ?? []).map((ch) => (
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

      {/* 3. 剧照抽卡瀑布流 */}
      {tab === 'gacha' ? (
        <div className="space-y-4">
          <div className="flex justify-end">
            <GlassCapsule size="sm" edgeLight onClick={() => setGachaSeed((s) => s + 1)}>
              <RefreshCw className={`w-3.5 h-3.5 ${gachaLoading ? 'animate-spin' : ''}`} /> 换一批随机剧照
            </GlassCapsule>
          </div>
          <div className="columns-2 sm:columns-3 lg:columns-4 gap-3.5 space-y-3.5">
            {gachaStills.map((s, idx) => (
              <div
                key={`${s.url}-${idx}`}
                className="group relative break-inside-avoid rounded-2xl overflow-hidden border border-[var(--stroke)] bg-[var(--card)]"
              >
                <img
                  src={transport.resolveMediaUrl(s.url)}
                  alt={s.number || ''}
                  onClick={() =>
                    openLightbox(
                      gachaStills.map((x) => ({
                        url: x.url,
                        title: x.number,
                        subtitle: x.title,
                        metadataId: x.metadata_id,
                      })),
                      idx,
                    )
                  }
                  className="w-full block cursor-zoom-in hover:brightness-105 transition"
                />
                <div className="absolute top-2.5 right-2.5 flex gap-1.5 opacity-0 group-hover:opacity-100 transition-opacity">
                  <button
                    type="button"
                    onClick={() => void openFindSimilar(s)}
                    className="px-2.5 py-1 rounded-full bg-black/70 backdrop-blur-md text-[11px] text-white border border-white/20 cursor-pointer"
                  >
                    找相似
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await toggleLikeStill(s.url, s.metadata_id, !s.liked);
                      pushToast('剧照喜爱状态已更新', 'accent');
                    }}
                    className="w-7 h-7 rounded-full bg-black/70 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                  >
                    <Heart className={`w-3.5 h-3.5 ${s.liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                  </button>
                </div>
                <div className="px-3 py-2 flex items-center justify-between text-xs">
                  <button
                    type="button"
                    onClick={() => navigate(`/item/${s.metadata_id}`)}
                    className="font-bold text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    {s.number}
                  </button>
                  <span className="text-[var(--text-dim)] truncate ml-2">{s.title}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* 4. 独立片段墙 */}
      {tab === 'clips' ? (
        clipPicks.length === 0 ? (
          <EmptyGlassState
            icon={<Clapperboard className="w-6 h-6" />}
            title="还没有收藏的高光截帧"
            desc="在播放页按 S 键，或在影片详情高光条中收藏精彩时间点，它们会汇聚成你的专属跳秒片段墙"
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

      {/* 5. 分类体系（精准 facet_kind + facet_name 跳转） */}
      {tab === 'facets' ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            {([
              ['tag', '标签'],
              ['series', '系列'],
              ['studio', '制作商'],
              ['director', '导演'],
            ] as const).map(([k, label]) => (
              <GlassCapsule key={k} size="sm" active={facetKind === k} onClick={() => setFacetKind(k)}>
                {label}
              </GlassCapsule>
            ))}
            <div className="relative ml-auto">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                value={facetQ}
                onChange={(e) => setFacetQ(e.target.value)}
                placeholder="筛选分类…"
                className="pl-8 pr-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white focus:outline-none focus:border-[var(--ink)]"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3.5">
            {facets.map((f) => (
              <div
                key={f.id}
                onClick={() => {
                  if (facetKind === 'director') {
                    navigate(`/library?q=${encodeURIComponent(f.name)}`);
                  } else {
                    navigate(`/library?facetKind=${facetKind}&facetName=${encodeURIComponent(f.name)}`);
                  }
                }}
                className="glass-card overflow-hidden cursor-pointer group"
              >
                {f.cover || f.posters?.[0]?.url ? (
                  <div className="aspect-[16/9] bg-black/50 overflow-hidden">
                    <img
                      src={transport.resolveMediaUrl(f.cover || f.posters?.[0]?.url)}
                      alt={f.name}
                      className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                    />
                  </div>
                ) : null}
                <div className="p-3 flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-white truncate">{f.name}</span>
                  <span className="text-xs text-[var(--ink)] tabular-nums shrink-0">{f.count}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {tab === 'prefix' ? <PrefixDictPanel /> : null}
      {tab === 'series_by_tag' ? <SeriesByTagsPanel /> : null}
      {tab === 'swipe' ? <SwipeDiscoveryPanel /> : null}
      {tab === 'self_facet' ? <VirtualFacetsPanel /> : null}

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
              <h3 className="text-base font-bold text-white">新建自定义 SigLIP 2 视觉频道</h3>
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
                <label className="block text-[var(--text-dim)] mb-1">画面语义描述（用于向量匹配全库剧照）</label>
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
                  <div className="text-sm font-bold text-white">SigLIP 2 跨片视觉相似画面</div>
                  <div className="text-xs text-[var(--text-dim)]">点击任意相似剧照直达影片详情</div>
                </div>
              </div>
              <button type="button" onClick={() => setSimilarModal(null)} className="p-1.5 text-[var(--text-dim)] hover:text-white cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto">
              {similarModal.loading ? (
                <div className="py-12 text-center text-sm text-[var(--text-dim)]">正在比对全库视觉向量…</div>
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
