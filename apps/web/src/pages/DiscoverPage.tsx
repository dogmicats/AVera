import { useReplayMoment } from '@/components/PersonalMemory';
import { useChapterJump } from '@/components/PersonalMemory';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigationType, useNavigate, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowUpRight,
  BookOpen,
  ChevronRight,
  Clapperboard,
  Layers as TonightIcon,
  Compass,
  EyeOff,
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
  SkipForward,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import {
  AnalyzedFilmsPanel,
  PrefixDictPanel,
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
  fetchPlotTagsPage,
  fetchSimilarStills,
  fetchStillsGacha,
  fetchVisualChannels,
  fetchVisualChannelStills,
  toggleFavorite,
  toggleLikeStill,
} from '@/api/client';
import { fetchAnalyzedFilmsV1, fetchVirtualFacets } from '@/api/averaV1';
import { useExperienceCapabilities } from '@/api/firstRun';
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
import { SceneArt, collectPlotTagArt } from '@/components/media/SceneArt';
import { CreatorDiscoverView } from '@/components/media/CreatorDiscoverView';
import { ShortDramaView } from '@/components/media/ShortDramaView';
import { VisualExplorer } from '@/components/gallery/VisualExplorer';
import type { Photo as GalleryPhoto } from '@/components/gallery/gallery';
import type { MediaItem, StillItem } from '@/types/amane';

type DiscoverView =
  | 'hub'
  | 'plot'
  | 'analyzed'
  | 'gallery'
  | 'gacha'
  | 'clips'
  | 'prefix'
  | 'swipe'
  | 'self_facet'
  | 'creators'
  | 'dramas';

const VIEW_TITLES: Record<Exclude<DiscoverView, 'hub'>, string> = {
  plot: '剧情桥段',
  analyzed: '已拆解影片',
  gallery: '视觉画廊',
  gacha: '沉浸剧照抽卡',
  clips: '高光片段墙',
  prefix: '番号前缀字典',
  swipe: '划卡盲盒',
  self_facet: '自建虚拟分类',
  creators: '热门网黄榜',
  dramas: '热门短剧',
};

const VALID_VIEWS = new Set<string>([
  'hub',
  'plot',
  'analyzed',
  'gallery',
  'gacha',
  'clips',
  'prefix',
  'swipe',
  'self_facet',
  'creators',
  'dramas',
]);

const parseGalleryImageMid = (url: string): number => {
  const m = url.match(/^\/api\/v1\/gallery\/images\/(\d+)\/[^/?#]+(?:\?[^#]*)?$/);
  if (!m) return 0;
  const id = Number(m[1]);
  return id > 0 && Number.isSafeInteger(id) ? id : 0;
};

import { useTonight } from '@/components/Tonight';

export const DiscoverPage: React.FC = () => {
  const tonight = useTonight();
  const navigate = useNavigate();
  const jumpChapter = useChapterJump("discovery");
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { pushToast, openLightbox, cloudPrefs, authUser, connected, bossMode } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const [likedStillsMap, setLikedStillsMap] = useState<Record<string, boolean>>({});
  const { data: expCap, hasLoaded: expCapLoaded } = useExperienceCapabilities();
  const canConfigureAi = expCapLoaded ? expCap.can_configure : isAdmin;

  const resolveView = (raw: string | null): DiscoverView =>
    raw && VALID_VIEWS.has(raw) ? (raw as DiscoverView) : 'hub';

  const [browseDrama, setBrowseDrama] = useState(false);
  const [view, setView] = useState<DiscoverView>(() => resolveView(searchParams.get('tab') || searchParams.get('view')));
  const activePlotTagId = Number(searchParams.get('tag') || 0);
  const activeChannelId = Number(searchParams.get('ch') || 0);
  const classicGallery = searchParams.get('classic') === '1';
  const setActivePlotTagId = (id: number) => {
    const next = new URLSearchParams(searchParams);
    if (id > 0) next.set('tag', String(id));
    else next.delete('tag');
    if (next.get('tab') !== 'plot' && id > 0) next.set('tab', 'plot');
    setSearchParams(next);
  };
  const setActiveChannelId = (id: number) => {
    const next = new URLSearchParams(searchParams);
    if (id > 0) next.set('ch', String(id));
    else next.delete('ch');
    if (next.get('tab') !== 'gallery' && id > 0) next.set('tab', 'gallery');
    setSearchParams(next);
  };
  // Failures belong to this visit only. A manual retry can reuse the very same URL.
  const [failedArt, setFailedArt] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => { setFailedArt(new Set()); }, [view, activeChannelId]);
  const rejectArt = (url?: string | null) => {
    if (url) setFailedArt((prev) => prev.has(url) ? prev : new Set(prev).add(url));
  };
  const firstArt = (...urls: Array<string | null | undefined>) =>
    urls.find((url): url is string => Boolean(url && !failedArt.has(url)));

  const [miniSwipeIdx, setMiniSwipeIdx] = useState(0);

  const chapter1Ref = useRef<HTMLElement | null>(null);
  const chapter2Ref = useRef<HTMLElement | null>(null);
  const chapter3Ref = useRef<HTMLElement | null>(null);

  type Match = { source: StillItem; items: StillItem[]; loading: boolean; failed?: boolean; top?: number };
  const loc = useLocation();
  const nav = useNavigationType();
  const session = authUser?.local_scope ?? authUser?.id ?? authUser?.user_id;
  const gallerySession = session ? String(session) : '';
  const entry = loc.state?.underlayKey ?? loc.key;
  const galleryConnected = Boolean(authUser) && !transport.isDemoMode() && connected !== false;
  const galleryPrivacyKey = useMemo(
    () => ['visual-gallery-privacy', gallerySession, entry] as const,
    [gallerySession, entry],
  );
  const galleryScopeKey = `${gallerySession}:${entry}`;
  const cachedGalleryPrivacy =
    nav === 'POP' && gallerySession
      ? qc.getQueryData<{ sessionIncognito: boolean; effectiveIncognito: boolean }>(galleryPrivacyKey)
      : undefined;
  const [incognitoOverride, setIncognitoOverride] = useState<{ scope: string; value: boolean } | null>(null);
  const hasLocalIncognitoToggle = Boolean(incognitoOverride && incognitoOverride.scope === galleryScopeKey);
  const sessionIncognito =
    incognitoOverride && incognitoOverride.scope === galleryScopeKey
      ? incognitoOverride.value
      : Boolean(cachedGalleryPrivacy?.sessionIncognito);
  const effectiveIncognito = Boolean(bossMode || sessionIncognito);
  useEffect(() => {
    if (!gallerySession || view !== 'gallery') return;
    qc.setQueryData(galleryPrivacyKey, { sessionIncognito, effectiveIncognito });
  }, [qc, galleryPrivacyKey, gallerySession, view, sessionIncognito, effectiveIncognito]);
  const toggleSessionIncognito = () => {
    if (bossMode) return;
    setIncognitoOverride({ scope: galleryScopeKey, value: !sessionIncognito });
  };
  const galleryRestore =
    nav === 'POP' &&
    !hasLocalIncognitoToggle &&
    (cachedGalleryPrivacy === undefined || cachedGalleryPrivacy.effectiveIncognito === effectiveIncognito);
  const returnToFeaturedGallery = () => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', 'gallery');
    next.delete('classic');
    next.delete('ch');
    next.delete('view');
    setSearchParams(next);
  };
  const openLegacyGallery = () => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', 'gallery');
    next.set('classic', '1');
    next.delete('view');
    setSearchParams(next);
  };
  const similarKey = ['similar-results', session, entry];
  const [history] = useState(() => nav === 'POP' && session && view === 'gallery'
    ? qc.getQueryData<Match[]>(similarKey) : undefined);
  const trail = useRef<Match[]>(history?.slice(0, -1) ?? []);
  const resultsRef = useRef<HTMLDivElement>(null);
  const [similarModal, setSimilarModal] = useState<Match | null>(history?.at(-1) ?? null);
  React.useLayoutEffect(() => {
    if (resultsRef.current) resultsRef.current.scrollTop = similarModal?.top ?? 0;
  }, [similarModal]);
  const dismissMatches = () => {
    trail.current = [];
    setSimilarModal(null);
    qc.removeQueries({queryKey: similarKey, exact: true});
  };
  const [showTemplates, setShowTemplates] = useState(false);
  const [showAllChannels, setShowAllChannels] = useState(false);
  const [plotQ, setPlotQ] = useState(searchParams.get('plotq') || '');
  const [plotSearch, setPlotSearch] = useState(plotQ);
  useEffect(() => {
    const t = window.setTimeout(() => setPlotSearch(plotQ.trim()), 250);
    return () => window.clearTimeout(t);
  }, [plotQ]);
  const [newChannelOpen, setNewChannelOpen] = useState(false);
  const [chName, setChName] = useState('');
  const [chPrompt, setChPrompt] = useState('');
  const [chColor, setChColor] = useState('#D95382');

  useEffect(() => {
    const next = resolveView(searchParams.get('tab') || searchParams.get('view'));
    if (next !== view) setView(next);
  }, [searchParams, view]);

  const switchView = (next: DiscoverView, extraParams?: Record<string, string>) => {
    setBrowseDrama(next === 'dramas');
    setView(next);
    if (next === 'hub') {
      setSearchParams({});
    } else {
      setSearchParams({ tab: next, ...(extraParams || {}) });
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  // --- 数据源：大厅与子视图共享缓存 ---
  const { data: randomBrowse } = useQuery({
    queryKey: ['discover-random-pool'],
    queryFn: () => fetchBrowse({ sort: 'random', limit: 36, onlineOnly: true }),
    enabled: view === 'hub',
  });

  const { data: gachaPool = [], isFetching: gachaLoading, isError: gachaError, refetch: drawStills } = useQuery({
    queryKey: ['stills-gacha', authUser?.id],
    queryFn: () => fetchStillsGacha(view === 'gacha' ? 36 : 18),
    enabled: view === 'hub' || view === 'gacha',
  });

  const shouldProbeGallery =
    view === 'gallery' && !classicGallery && activeChannelId === 0 && galleryConnected && Boolean(gallerySession);
  const galleryStatus = useQuery({
    queryKey: ['gallery-status', gallerySession],
    queryFn: () => transport.request<{ available?: boolean }>('/api/v1/gallery/status'),
    enabled: shouldProbeGallery,
    retry: false,
    staleTime: 60_000,
  });
  const galleryStatusPending = shouldProbeGallery && galleryStatus.isPending;
  const useNewGallery = shouldProbeGallery && galleryStatus.data?.available === true;
  const useClassicGallery = view === 'gallery' && !useNewGallery && !galleryStatusPending;

  const { data: channelsRes } = useQuery({
    queryKey: ['visual-channels', authUser?.id ?? authUser?.user_id],
    queryFn: fetchVisualChannels,
    enabled: view === 'hub' || useClassicGallery,
  });

  const { data: channelPool = [], isError: channelError, isFetching: channelLoading, refetch: reloadChannel } = useQuery({
    queryKey: ['visual-channel-stills', authUser?.id ?? authUser?.user_id, activeChannelId],
    queryFn: () => fetchVisualChannelStills(activeChannelId),
    enabled: useClassicGallery && activeChannelId > 0,
  });

  const viewer = authUser?.id ?? authUser?.user_id;
  const tagsQuery = useInfiniteQuery({
    queryKey: ['plot-tags-paged', viewer, view === 'plot' ? plotSearch : ''],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchPlotTagsPage(view === 'plot' ? plotSearch : '', { offset: pageParam, limit: 120 }),
    getNextPageParam: p => p.has_more && p.items.length ? p.offset + p.items.length : undefined,
    enabled: view === 'hub' || view === 'plot',
  });
  const plotTags = useMemo(() => tagsQuery.data?.pages.flatMap(p => p.items) ?? [], [tagsQuery.data]);
  const filmsQuery = useInfiniteQuery({
    queryKey: ['plot-tag-media-paged', viewer, activePlotTagId],
    initialPageParam: 1,
    queryFn: ({ pageParam }) => fetchPlotTagMedia(activePlotTagId, pageParam),
    getNextPageParam: (p, pages) => p.items.length && pages.length * 40 < p.total ? pages.length + 1 : undefined,
    enabled: view === 'plot' && activePlotTagId > 0,
  });
  const plotReturn = useRef('');
  React.useLayoutEffect(() => {
    if (view !== 'plot' || !session) return;
    const queryKey = ['plot-return', session, entry, activePlotTagId];
    if (plotReturn.current !== entry && nav === 'POP') {
      const cached = qc.getQueryData<{ top: number; q: string }>(queryKey);
      if (cached && cached.q !== plotQ) { setPlotQ(cached.q); setPlotSearch(cached.q.trim()); return; }
      if (activePlotTagId ? !filmsQuery.data : !tagsQuery.data) return;
      if (cached) window.scrollTo(0, cached.top);
    }
    plotReturn.current = entry;
    const save = () => qc.setQueryData(queryKey, {top: window.scrollY, q: plotQ});
    save();
    window.addEventListener('scroll', save, { passive: true });
    return () => window.removeEventListener('scroll', save);
  }, [viewer, session, entry, view, nav, qc, activePlotTagId, tagsQuery.data, filmsQuery.data, plotQ]);
  const plotTagDetail = useMemo(() => filmsQuery.data && ({
    ...filmsQuery.data.pages[0],
    items: filmsQuery.data.pages.flatMap(p => p.items),
    scenes: filmsQuery.data.pages.flatMap(p => p.scenes ?? []),
  }), [filmsQuery.data]);

  const replay = useReplayMoment(view);
  const { data: clipPicks = [], isLoading: picksLoading, isError: picksError, refetch: reloadPicks } = useQuery({
    queryKey: ['highlight-picks', authUser?.id ?? authUser?.user_id],
    queryFn: fetchHighlightPicks,
    enabled: view === 'hub' || view === 'clips',
  });

  const { data: virtualFacets = [] } = useQuery({
    queryKey: ['v1-virtual-facets', authUser?.id ?? authUser?.user_id],
    queryFn: fetchVirtualFacets,
    enabled: view === 'hub' && !transport.isDemoMode(),
  });

  const { data: storyBooksRes } = useQuery({
    queryKey: ['discover-story-bookshelf', authUser?.id ?? authUser?.user_id],
    queryFn: () => fetchAnalyzedFilmsV1({ story_only: true, limit: 12 }),
    enabled: view === 'hub' && !transport.isDemoMode(),
    staleTime: 60_000,
  });
  const storyBooks = useMemo(() => {
    const raw = Array.isArray(storyBooksRes?.items) ? storyBooksRes.items : [];
    return raw
      .map((it) => ({
        id: Number(it.id || it.metadata_id || 0),
        number: String(it.number || '').trim(),
        title: String(it.title || it.number || '').trim(),
        poster: String(it.poster || '').trim(),
        fanart: String(it.fanart || '').trim(),
        chapterCount: Number(it.chapter_count || 0),
        storyTitle: String(it.story_title || '').trim(),
      }))
      .filter((b) => b.id > 0);
  }, [storyBooksRes]);
  const storyTotal = Number(storyBooksRes?.total || storyBooks.length || 0);

  const catalogPool: MediaItem[] = useMemo(() => {
    const items = randomBrowse?.items ?? [];
    const withArt = items.filter((m) => Boolean(m.fanart || m.poster));
    return withArt.length > 0 ? withArt : items;
  }, [randomBrowse]);

  // 实时迷你划卡盲盒卡片
  const swipeCard: MediaItem | undefined =
    catalogPool[miniSwipeIdx % Math.max(1, catalogPool.length)];
  const nextSwipeCard: MediaItem | undefined =
    catalogPool[(miniSwipeIdx + 1) % Math.max(1, catalogPool.length)];

  const swipeArt = firstArt(swipeCard?.fanart, swipeCard?.poster);
  const nextSwipeArt = firstArt(nextSwipeCard?.fanart, nextSwipeCard?.poster);
  // Keep the original slot for React, but use the filtered position for the lightbox.
  // Re-indexing on every failed image remounts and reloads all later tiles.
  const visibleStills = (items: StillItem[]) => items.flatMap((s, slot) =>
    firstArt(s.url) ? [{ ...s, slot }] : []);
  const gachaStills = visibleStills(gachaPool);
  const channelStills = visibleStills(channelPool);
  const refreshStills = async () => {
    if (gachaLoading) return;
    const result = await drawStills();
    if (result.isError) {
      if (gachaStills.length) pushToast('暂时没能换一批，原来的剧照还在。', 'info');
      return;
    }
    setFailedArt(new Set());
  };

  // Replace a failed slot as a whole. Its detail link, like and similar-image
  // actions must always belong to the image the user actually sees.
  const contactSheetStills = useMemo(() => {
    const fallback: StillItem[] = [];
    for (const m of catalogPool) {
      const url = [m.fanart, m.poster].find((src) => src && !failedArt.has(src));
      if (url) fallback.push({
        url, metadata_id: m.id, number: m.number, title: m.title,
        liked: !gachaPool.length && Boolean(m.favorite), actors: m.actors,
      });
    }
    if (!gachaPool.length) return fallback.slice(0, 6);
    const visible = gachaPool.slice(0, 6);
    const used = new Set(visible.map((s) => s.url));
    const spare = [...gachaPool.slice(6), ...fallback];
    return visible.map((s) => {
      if (s.url && !failedArt.has(s.url)) return s;
      const next = spare.find((item) => item.url && !used.has(item.url) && !failedArt.has(item.url));
      if (next) used.add(next.url);
      return next;
    });
  }, [gachaPool, catalogPool, failedArt]);
  const clipArt = firstArt(clipPicks[0]?.url, contactSheetStills[5]?.url);

  // 从库内真实片源提取 Top 番号前缀（用于「番号前缀字典」视觉卡片）
  const topPrefixes = useMemo(() => {
    const map = new Map<string, { prefix: string; count: number; art?: string }>();
    for (const it of catalogPool) {
      const m = (it.number || '').toUpperCase().match(/^([A-Z]{2,8})[-_\s]?\d/);
      if (!m) continue;
      const pfx = m[1];
      const cur = map.get(pfx);
      if (cur) {
        cur.count += 1;
      } else {
        map.set(pfx, { prefix: pfx, count: 1, art: it.poster || it.fanart });
      }
    }
    return [...map.values()].sort((a, b) => b.count - a.count).slice(0, 4);
  }, [catalogPool]);

  const channels = channelsRes?.items ?? [];
  const isCompat = (ch: typeof channels[number]) => Boolean((ch as typeof ch & { compatibility_only?: boolean }).compatibility_only) && ch.is_builtin !== 0;
  const hasContent = (ch: typeof channels[number]) => !ch.is_builtin || (!isCompat(ch) && (!!ch.count || !!ch.cover || !!ch.covers?.length));
  const populated = channels.filter(hasContent);
  const templateCount = channels.length - populated.length;
  const visualChannels = view === 'gallery' && showTemplates ? channels : populated;
  const visibleClassicChannels = useMemo(() => {
    if (showAllChannels || visualChannels.length <= 12) return visualChannels;
    return [...visualChannels]
      .sort((a, b) => Number(b.count || 0) - Number(a.count || 0))
      .slice(0, 12);
  }, [visualChannels, showAllChannels]);
  const plotModelMissing = expCapLoaded && !expCap.plot_split && plotTags.length === 0;
  const plotPortalSources = useMemo(
    () => plotTags.slice(0, 4).flatMap((t) => collectPlotTagArt(t)),
    [plotTags],
  );

  const openFindSimilar = React.useCallback(async (still: StillItem) => {
    const current = { source: still, items: [], loading: true };
    setSimilarModal(current);
    try {
      const items = await fetchSimilarStills(still.url, still.metadata_id);
      setSimilarModal(prev => prev === current ? { source: still, items, loading: false } : prev);
    } catch {
      setSimilarModal(prev => prev === current ? { source: still, items: [], loading: false, failed: true } : prev);
    }
  }, []);

  // Existing detail links carry the signed picture, not just a movie id.
  // Consume once and remove the temporary URL from the current history entry.
  const openedSource = useRef('');
  useEffect(() => {
    const url = searchParams.get('similar') || '';
    if (!url) {
      openedSource.current = '';
      return;
    }
    const id = Number(searchParams.get('mid'));
    if (view !== 'gallery' || openedSource.current === url) return;
    openedSource.current = url;
    const next = new URLSearchParams(searchParams);
    next.set('tab', 'gallery');
    for (const key of ['similar', 'mid', 'view']) next.delete(key);
    setSearchParams(next, { replace: true });
    if (id > 0 && Number.isSafeInteger(id) && (
      /^\/(?:api\/v1\/media\/(?:asset|proxy)|api\/user\/(?:img|vision\/portrait|res\/[a-f0-9]+)|img)\?/.test(url)
      || parseGalleryImageMid(url) === id
    )) {
      void openFindSimilar({ url, metadata_id: id });
    }
  }, [view, searchParams, setSearchParams, openFindSimilar]);

  const scrollToRef = (ref: React.RefObject<HTMLElement | null>) => {
    ref.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  return (
    <div className="relative space-y-8 pb-12">
      <AmbientBackdrop
        dominant={view === 'hub' ? swipeCard?.palette?.dominant : undefined}
        secondary={view === 'hub' ? swipeCard?.palette?.secondary : undefined}
      />

      {/* ===================================================================
       * Layer 0：发现 · 选片实验室（三章叙事引导 · 零首页Hero重复 · 全卡片视觉化）
       * =================================================================== */}
      {view === 'hub' ? (
        <div className="space-y-10" data-testid="discover-editorial-hub">
          {/* 顶部叙事引导头：一句话点明「想怎么选片，就怎么选片」 */}
          <header className="flex flex-col lg:flex-row lg:items-end justify-between gap-4 pt-1">
            <div className="space-y-1.5">
              <div className="inline-flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-[var(--ink)] uppercase">
                <Compass className="w-3.5 h-3.5" /> 随心选片方式
              </div>
              <h1 className="text-2xl md:text-3xl font-bold text-white tracking-tight">
                今晚，你想怎么挑片？
              </h1>
              <p className="text-xs md:text-[13px] text-[var(--text-dim)] max-w-2xl leading-relaxed">
                不靠翻页硬找——你可以凭第一眼画面心动、像翻牌一样盲选、按视觉主题与剧情台词入戏，或者按厂牌与标签交叉挖宝。
              </p>
            </div>

            {/* 三章轻引导索引（帮用户一眼看懂全页脉络，点哪滚哪，绝非功能堆砌栏） */}
            <nav className="flex flex-wrap items-center gap-1.5 shrink-0" aria-label="选片方式导览">
              <button
                type="button"
                onClick={() => scrollToRef(chapter1Ref)}
                className="px-3 py-1.5 rounded-full bg-white/[0.05] hover:bg-white/[0.11] border border-[var(--stroke)] text-xs text-white/90 inline-flex items-center gap-1.5 cursor-pointer transition-colors"
              >
                <span className="font-mono text-[10px] text-[var(--ink)]">01</span> 看图挑片
              </button>
              <button
                type="button"
                onClick={() => scrollToRef(chapter2Ref)}
                className="px-3 py-1.5 rounded-full bg-white/[0.05] hover:bg-white/[0.11] border border-[var(--stroke)] text-xs text-white/90 inline-flex items-center gap-1.5 cursor-pointer transition-colors"
              >
                <span className="font-mono text-[10px] text-[var(--ink)]">02</span> 沉浸选片
              </button>
              <button
                type="button"
                onClick={() => scrollToRef(chapter3Ref)}
                className="px-3 py-1.5 rounded-full bg-white/[0.05] hover:bg-white/[0.11] border border-[var(--stroke)] text-xs text-white/90 inline-flex items-center gap-1.5 cursor-pointer transition-colors"
              >
                <span className="font-mono text-[10px] text-[var(--ink)]">03</span> 热榜追更
              </button>
            </nav>
          </header>

          {/* ===============================================================
           * Chapter 01 · 凭第一眼画面与直觉（双核实时互动区 · 零重复首页 Hero）
           * 左 7 列：6 格纯画面「剧照抽卡墙」实时可点可换
           * 右 5 列：可直接在当前页翻牌的「划卡盲盒」立体叠卡
           * =============================================================== */}
          <section ref={chapter1Ref} className="grid grid-cols-1 lg:grid-cols-12 gap-5 scroll-mt-24">
            {/* 左 7 列：沉浸剧照抽卡 · 实时 6 格纯图联系表 */}
            <div className="lg:col-span-7 rounded-3xl glass-card edge-light p-4 md:p-5 flex flex-col justify-between gap-4 shadow-[0_24px_60px_rgba(0,0,0,0.48)]">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-white flex items-center gap-1.5">
                    <ImageIcon className="w-4 h-4 text-[var(--ink)]" /> 凭第一眼画面挑片
                  </h2>
                  <p className="text-[11px] text-[var(--text-dim)] mt-0.5">
                    隐藏番号与标题，只看剧照氛围——点中心动画面直接进详情
                  </p>
                </div>
                <div className="flex items-center gap-1.5">
                  <GlassCapsule size="sm" onClick={() => void refreshStills()}>
                    <RefreshCw className={`w-3.5 h-3.5 ${gachaLoading ? 'animate-spin' : ''}`} /> 换一墙
                  </GlassCapsule>
                  <PrimaryCta
                    size="sm"
                    data-testid="discover-portal-gacha"
                    onClick={() => switchView('gacha')}
                  >
                    全屏抽卡墙 <ArrowUpRight className="w-3.5 h-3.5" />
                  </PrimaryCta>
                </div>
              </div>

              {/* 3x2 实时纯图剧照格 */}
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 flex-1">
                {!gachaLoading && !contactSheetStills.some(Boolean) && (gachaError || failedArt.size > 0) ? (
                  <button type="button" className="col-span-full py-8 text-sm text-[var(--ink)] cursor-pointer"
                    onClick={() => void refreshStills()}>
                    这批图片暂时打不开，点这里换一墙
                  </button>
                ) : Array.from({ length: 6 }).map((_, idx) => {
                  const s = contactSheetStills[idx];
                  if (!s) {
                    return (
                      <div
                        key={idx}
                        onClick={() => switchView('gacha')}
                        className="aspect-[16/11] rounded-2xl border border-white/[0.06] cursor-pointer"
                        style={{
                          background: `linear-gradient(135deg, rgba(var(--accent-rgb), ${0.12 + (idx % 3) * 0.05}), rgba(18,15,24,0.92))`,
                        }}
                      />
                    );
                  }
                  return (
                    <div
                      key={`${s.url}-${idx}`}
                      onClick={() => s.metadata_id && navigate(`/item/${s.metadata_id}`)}
                      className="group relative aspect-[16/11] rounded-2xl overflow-hidden bg-[#1D1B24] cursor-pointer border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.65)] transition-all"
                    >
                      <img
                        src={transport.resolveMediaUrl(s.url)}
                        onError={() => rejectArt(s.url)}
                        alt=""
                        loading="lazy"
                        className="w-full h-full object-cover group-hover:scale-[1.06] transition-transform duration-500"
                      />
                      <div className="absolute top-2 right-2 flex gap-1 opacity-0 max-md:opacity-100 group-hover:opacity-100 transition-opacity">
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
                            const curLiked = likedStillsMap[s.url] ?? Boolean(s.liked);
                            const nextLiked = !curLiked;
                            setLikedStillsMap((prev) => ({ ...prev, [s.url]: nextLiked }));
                            try {
                              await toggleLikeStill(s.url, s.metadata_id, nextLiked);
                              pushToast(nextLiked ? '已收藏这张剧照 ♥' : '已取消剧照收藏', 'accent');
                            } catch {
                              setLikedStillsMap((prev) => ({ ...prev, [s.url]: curLiked }));
                              pushToast('剧照收藏更新失败', 'danger');
                            }
                          }}
                          className="w-7 h-7 rounded-full bg-black/65 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                        >
                          <Heart className={`w-3.5 h-3.5 ${(likedStillsMap[s.url] ?? Boolean(s.liked)) ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* 右 5 列：实时可玩的「划卡盲盒」立体叠卡区 */}
            <div className="lg:col-span-5 rounded-3xl glass-card edge-light p-4 md:p-5 flex flex-col justify-between gap-3.5 shadow-[0_24px_60px_rgba(0,0,0,0.48)] relative overflow-hidden">
              <div
                className="absolute -top-16 -right-16 w-56 h-56 rounded-full blur-3xl opacity-25 pointer-events-none"
                style={{ backgroundColor: swipeCard?.palette?.dominant || 'var(--accent)' }}
              />

              <div className="relative z-10 flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-white flex items-center gap-1.5">
                    <Flame className="w-4 h-4 text-[var(--ink)]" /> 划卡盲盒
                  </h2>
                  <p className="text-[11px] text-[var(--text-dim)] mt-0.5">
                    拿不定主意？直接在这里随手翻牌决定
                  </p>
                </div>
                <GlassCapsule
                  size="sm"
                  data-testid="discover-portal-swipe"
                  onClick={() => switchView('swipe')}
                >
                  全屏盲盒 <ArrowUpRight className="w-3.5 h-3.5" />
                </GlassCapsule>
              </div>

              {swipeCard ? (
                <div className="relative z-10 flex-1 flex flex-col justify-between gap-3 pt-2">
                  {/* 立体叠卡主视觉 */}
                  <div className="relative flex-1 min-h-[205px]">
                    {nextSwipeCard && nextSwipeCard.id !== swipeCard.id ? (
                      <div className="absolute inset-x-4 -top-2.5 bottom-3 rounded-2xl overflow-hidden border border-white/10 bg-[#171320] scale-[0.95] opacity-60 pointer-events-none">
                        {nextSwipeArt ? (
                          <img
                            src={transport.resolveMediaUrl(nextSwipeArt)}
                            onError={() => rejectArt(nextSwipeArt)}
                            alt=""
                            className="w-full h-full object-cover blur-[2px] opacity-45"
                          />
                        ) : null}
                      </div>
                    ) : null}

                    <div
                      onClick={() => navigate(`/item/${swipeCard.id}`)}
                      className="relative h-full min-h-[205px] rounded-2xl overflow-hidden border border-[var(--stroke-hi)] bg-[#14111B] cursor-pointer group shadow-2xl"
                    >
                      {swipeArt ? (
                        <img
                          key={swipeCard.id}
                          src={transport.resolveMediaUrl(swipeArt)}
                          onError={() => rejectArt(swipeArt)}
                          alt={swipeCard.title}
                          className="w-full h-full object-cover group-hover:scale-[1.04] transition-transform duration-500"
                        />
                      ) : (
                        <div className="w-full h-full flex items-center justify-center text-2xl font-bold font-mono text-white/25">
                          {swipeCard.number}
                        </div>
                      )}
                      <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F]/95 via-[#0B0B0F]/30 to-transparent" />
                      <div className="absolute top-2.5 left-2.5">
                        <MarkBadges marks={swipeCard.marks} hasChapters={swipeCard.has_chapters} size="xs" />
                      </div>
                      <div className="absolute bottom-3 inset-x-3.5 space-y-1">
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <span className="font-mono font-bold text-[var(--ink)]">{swipeCard.number}</span>
                          <span className="text-white/65 truncate">
                            {(swipeCard.actors || []).slice(0, 2).join(' · ')}
                          </span>
                        </div>
                        <div className="text-sm font-bold text-white line-clamp-1 pill-shadow-text">
                          {swipeCard.title}
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* 原地即时翻牌动作条 */}
                  <div className="grid grid-cols-3 gap-2">
                    <button
                      type="button"
                      data-testid="discover-mini-swipe-skip"
                      onClick={() => setMiniSwipeIdx((i) => i + 1)}
                      className="h-9 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-[var(--stroke)] text-xs text-white/90 inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors"
                    >
                      <SkipForward className="w-3.5 h-3.5" /> 换一张
                    </button>
                    <button
                      type="button"
                      disabled={!tonight.available}
                      onClick={() => {
                        if (tonight.add(swipeCard.id)) setMiniSwipeIdx((i) => i + 1);
                      }}
                      className="h-9 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-[var(--stroke)] text-xs text-white/90 inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors"
                    >
                      <TonightIcon className="size-3.5 text-[var(--ink)]" /> 今晚候选
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        await toggleFavorite(swipeCard.id, true);
                        pushToast(`${swipeCard.number} 已收藏 ♥`, 'accent');
                        setMiniSwipeIdx((i) => i + 1);
                      }}
                      className="h-9 rounded-full cta-gem text-xs font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer"
                    >
                      <Heart className="w-3.5 h-3.5 fill-current" /> 收藏
                    </button>
                  </div>
                </div>
              ) : (
                <div className="flex-1 flex flex-col items-center justify-center text-center py-10 space-y-2">
                  <Flame className="w-7 h-7 text-[var(--ink)] opacity-60" />
                  <div className="text-xs text-[var(--text-dim)]">接入影片后即可在这里随手翻牌盲选</div>
                </div>
              )}
            </div>
          </section>

          {/* ===============================================================
           * Chapter 02 · 凭氛围、台词与高光入戏（全视觉大图三联卡 + 按需展开精选带）
           * =============================================================== */}
          <section ref={chapter2Ref} className="space-y-5 scroll-mt-24">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] font-mono font-bold">
                    02
                  </span>
                  <h2 className="text-lg font-bold text-white">换个维度入戏</h2>
                </div>
                <p className="text-xs text-[var(--text-dim)] mt-0.5">
                  按题材场景逛剧照、顺着桥段台词入戏，或直接空降收藏过的高光瞬间
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              {/* 卡片 A：视觉画廊（光影氛围） */}
              <div
                data-testid="discover-portal-gallery"
                onClick={() => switchView('gallery')}
                className="group relative rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] min-h-[248px] bg-[#14111B] flex flex-col justify-between p-5 cursor-pointer transition-all shadow-xl"
              >
                {/* 2x2 氛围双色剧照背景 */}
                <div className="absolute inset-0 grid grid-cols-2 gap-0.5 opacity-60">
                  {[0, 1].map((i) => {
                    const art = firstArt(
                      ...(visualChannels[i]?.covers || []), visualChannels[i]?.cover, contactSheetStills[i + 2]?.url,
                    );
                    return art ? (
                      <img
                        key={i}
                        src={transport.resolveMediaUrl(art)}
                        onError={() => rejectArt(art)}
                        alt=""
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-700"
                      />
                    ) : (
                      <div
                        key={i}
                        className="w-full h-full"
                        style={{
                          background:
                            i === 0
                              ? 'linear-gradient(135deg, rgba(217,83,130,0.34), #130F1A)'
                              : 'linear-gradient(135deg, rgba(126,98,232,0.34), #130F1A)',
                        }}
                      />
                    );
                  })}
                </div>
                <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F] via-[#0B0B0F]/62 to-[#0B0B0F]/25" />

                <div className="relative z-10 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    {(visualChannels.length > 0
                      ? visualChannels.slice(0, 4).map((c) => c.color_hint || '#D95382')
                      : ['#D95382', '#D4913B', '#7E62E8', '#2BA89C']
                    ).map((color, i) => (
                      <span
                        key={`${color}-${i}`}
                        className="w-3 h-3 rounded-full border border-white/35 shadow"
                        style={{ backgroundColor: color }}
                      />
                    ))}
                  </div>
                  <span className="px-2.5 py-0.5 rounded-full bg-black/55 backdrop-blur-md text-[11px] text-white/85 border border-white/10">
                    {visualChannels.length > 0 ? `${visualChannels.length} 个主题频道` : '支持自定义频道'}
                  </span>
                </div>

                <div className="relative z-10 space-y-2.5">
                  <div>
                    <h3 className="text-lg font-bold text-white flex items-center gap-2 pill-shadow-text">
                      <Layers className="w-4 h-4 text-[var(--ink)]" /> 视觉画廊
                    </h3>
                    <p className="text-xs text-white/70 mt-0.5">
                      按场景、穿搭造型与画面状态逛剧照，也支持一句话自建专属频道
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {(visualChannels.length > 0
                      ? visualChannels.slice(0, 3).map((ch) => ({ id: ch.id, name: ch.name }))
                      : [{ id: 0, name: '新建频道' }]
                    ).map((item, idx) => (
                      <span
                        key={`${item.name}-${idx}`}
                        onClick={(e) => {
                          if (item.id > 0) {
                            e.stopPropagation();
                            switchView('gallery', { ch: String(item.id) });
                          }
                        }}
                        className="px-2.5 py-1 rounded-full bg-white/[0.10] hover:bg-white/[0.20] backdrop-blur-md text-[11px] text-white border border-white/15 transition-colors"
                      >
                        {item.name}
                      </span>
                    ))}
                  </div>
                </div>
              </div>

              {/* 卡片 B：剧情桥段与视觉轻小说 */}
              <div
                data-testid="discover-portal-plot"
                onClick={() => switchView(plotTags.length > 0 ? 'plot' : plotModelMissing ? 'plot' : 'analyzed')}
                className="group relative rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] min-h-[248px] bg-[var(--card)] flex flex-col justify-between p-5 cursor-pointer transition-all shadow-xl"
              >
                <SceneArt
                  fill
                  sources={plotPortalSources}
                  variant="portal"
                  readyOpacityClass="opacity-55"
                  imgClassName="object-[50%_20%] group-hover:scale-105 transition-transform duration-700 motion-reduce:transform-none"
                />
                <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/90 via-black/60 to-black/20" />

                <div className="relative z-10 flex items-center justify-between gap-2 flex-nowrap">
                  <span
                    className="px-2.5 py-0.5 rounded-full bg-black/55 backdrop-blur-md text-[11px] text-[var(--gold)] border inline-flex items-center gap-1 whitespace-nowrap shrink-0"
                    style={{ borderColor: 'color-mix(in srgb, var(--gold) 28%, transparent)' }}
                  >
                    <Sparkles className="w-3 h-3 shrink-0" />
                    {plotTags.length > 0
                      ? `${tagsQuery.data?.pages[0]?.total ?? plotTags.length} 个剧情桥段`
                      : plotModelMissing
                        ? 'AI 拆解 · 未配置'
                        : '剧情章节 · 轻小说'}
                  </span>
                  {plotModelMissing ? (
                    canConfigureAi ? (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          navigate('/admin?tab=ai');
                        }}
                        className="px-2.5 py-0.5 rounded-full bg-white/10 hover:bg-white/20 text-[11px] text-white/90 cursor-pointer whitespace-nowrap shrink-0"
                      >
                        配置 AI 模型 →
                      </button>
                    ) : null
                  ) : (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        switchView('analyzed');
                      }}
                      className="px-2.5 py-0.5 rounded-full bg-white/10 hover:bg-white/20 text-[11px] text-white/90 cursor-pointer whitespace-nowrap shrink-0"
                    >
                      已拆解影片 →
                    </button>
                  )}
                </div>

                <div className="relative z-10 space-y-2.5">
                  {plotTags[0]?.hook_quote ? (
                    <div className="pl-2.5 border-l-2 border-[var(--gold)] text-xs text-[var(--gold)] italic line-clamp-1">
                      {plotTags[0].hook_quote}
                    </div>
                  ) : null}
                  <div>
                    <h3 className="text-lg font-bold text-white flex items-center gap-2 pill-shadow-text">
                      <BookOpen className="w-4 h-4 text-[var(--ink)]" /> 顺着桥段与台词入戏
                    </h3>
                    <p className="text-xs text-white/70 mt-0.5">
                      {plotModelMissing
                        ? canConfigureAi
                          ? '在管理后台配置 AI 模型后，可按桥段跳秒直达关键一幕并阅读视觉轻小说'
                          : '需管理员在后台配置 AI 模型后启用剧情桥段与视觉轻小说'
                        : '按剧情桥段跳秒直达关键一幕，或用视觉轻小说模式先读故事再看正片'}
                    </p>
                  </div>
                  <div className="flex items-center justify-between text-[11px] text-[var(--ink)] font-medium">
                    <span>
                      {plotTags.length > 0
                        ? '进入全部桥段与台词墙'
                        : plotModelMissing
                          ? canConfigureAi
                            ? '前往配置 AI 模型后启用'
                            : '当前尚未配置 AI 模型'
                          : '在影片详情页拆解章节后自动生成'}
                    </span>
                    <ArrowUpRight className="w-4 h-4 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-transform" />
                  </div>
                </div>
              </div>

              {/* 卡片 C：优先展示已有内容（有高光展示高光墙，无高光且有已写故事展示故事书架） */}
              {clipPicks.length === 0 && storyBooks.length > 0 ? (
                <div
                  data-testid="discover-portal-stories"
                  onClick={() => navigate(`/story/${storyBooks[0].id}`)}
                  className="group relative rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] min-h-[248px] bg-[#14111B] flex flex-col justify-between p-5 cursor-pointer transition-all shadow-xl"
                >
                  {firstArt(storyBooks[0]?.fanart, storyBooks[0]?.poster) ? (
                    <img
                      src={transport.resolveMediaUrl(firstArt(storyBooks[0]?.fanart, storyBooks[0]?.poster) || '')}
                      alt={storyBooks[0].title}
                      className="absolute inset-0 w-full h-full object-cover opacity-55 group-hover:scale-105 transition-transform duration-700"
                    />
                  ) : (
                    <div
                      className="absolute inset-0"
                      style={{
                        background:
                          'radial-gradient(circle at 75% 25%, rgba(212,145,59,0.28), transparent 60%), #14111B',
                      }}
                    />
                  )}
                  <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F] via-[#0B0B0F]/65 to-[#0B0B0F]/25" />

                  <div className="relative z-10 flex items-center justify-between gap-2">
                    <span className="px-2.5 py-0.5 rounded-full bg-amber-500/85 text-slate-950 text-[11px] font-bold tabular-nums inline-flex items-center gap-1 shadow">
                      <BookOpen className="w-3 h-3 shrink-0" /> 已有 {storyTotal} 部可读
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        switchView('analyzed');
                      }}
                      className="px-2.5 py-0.5 rounded-full bg-black/55 hover:bg-black/75 backdrop-blur-md text-[11px] text-white/90 border border-white/15 cursor-pointer"
                    >
                      查看全部 →
                    </button>
                  </div>

                  <div className="relative z-10 space-y-2.5">
                    <div>
                      <h3 className="text-lg font-bold text-white flex items-center gap-2 pill-shadow-text">
                        <BookOpen className="w-4 h-4 text-[var(--gold)]" /> 故事书架
                      </h3>
                      <p className="text-xs text-white/75 mt-0.5">
                        已为你写好的图文轻小说，不用等待生成，点开就能边读故事边跳正片
                      </p>
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-[var(--gold)] font-medium">
                      <span className="truncate pr-2">
                        立即翻开 · {storyBooks[0].number || storyBooks[0].title}
                      </span>
                      <ArrowUpRight className="w-4 h-4 shrink-0 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-transform" />
                    </div>
                  </div>
                </div>
              ) : (
                <div
                  data-testid="discover-portal-clips"
                  onClick={() => switchView('clips')}
                  className="group relative rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] min-h-[248px] bg-[#14111B] flex flex-col justify-between p-5 cursor-pointer transition-all shadow-xl"
                >
                  {clipArt ? (
                    <img
                      src={transport.resolveMediaUrl(clipArt)}
                      onError={() => rejectArt(clipArt)}
                      alt=""
                      className="absolute inset-0 w-full h-full object-cover opacity-55 group-hover:scale-105 transition-transform duration-700"
                    />
                  ) : (
                    <div
                      className="absolute inset-0"
                      style={{
                        background:
                          'radial-gradient(circle at 75% 25%, rgba(var(--accent-rgb),0.32), transparent 60%), #14111B',
                      }}
                    />
                  )}
                  <div className="absolute inset-0 bg-gradient-to-t from-[#0B0B0F] via-[#0B0B0F]/65 to-[#0B0B0F]/25" />

                  <div className="relative z-10 flex items-center justify-between gap-2">
                    <span className="px-2.5 py-0.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-bold tabular-nums inline-flex items-center gap-1 shadow">
                      <Play className="w-3 h-3 fill-current" />
                      {clipPicks[0] ? formatMs(clipPicks[0].ms) : '秒级空降'}
                    </span>
                    <span className="px-2.5 py-0.5 rounded-full bg-black/55 backdrop-blur-md text-[11px] text-white/85 border border-white/10">
                      {clipPicks.length > 0 ? `${clipPicks.length} 段高光` : '播放按 S 收藏'}
                    </span>
                  </div>

                  <div className="relative z-10 space-y-2.5">
                    <div>
                      <h3 className="text-lg font-bold text-white flex items-center gap-2 pill-shadow-text">
                        <Clapperboard className="w-4 h-4 text-[var(--ink)]" /> 空降高光片段墙
                      </h3>
                      <p className="text-xs text-white/70 mt-0.5">
                        把平时截下的名场面汇成专属跳秒画廊，点一下直接落到最精彩的秒数
                      </p>
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-[var(--ink)] font-medium">
                      <span>{clipPicks[0]?.number ? `最近收藏 · ${clipPicks[0].number}` : '随时随地一键直达高潮'}</span>
                      <ArrowUpRight className="w-4 h-4 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-transform" />
                    </div>
                  </div>
                </div>
              )}
            </div>

            {/* 故事书架直读带（已有已生成故事时直接摆上书架，点开即读，零额外模型开销） */}
            {storyBooks.length > 0 ? (
              <div className="space-y-2.5 pt-1" data-testid="discover-story-bookshelf">
                <div className="flex items-center justify-between text-xs text-[var(--text-dim)]">
                  <span className="inline-flex items-center gap-1.5 text-white/90 font-medium">
                    <BookOpen className="w-3.5 h-3.5 text-[var(--gold)]" />
                    故事书架 · 已写好 {storyTotal} 部（点开即读）
                  </span>
                  <button
                    type="button"
                    onClick={() => switchView('analyzed')}
                    className="text-[var(--ink)] hover:underline cursor-pointer inline-flex items-center gap-0.5"
                  >
                    全部已拆解 <ChevronRight className="w-3.5 h-3.5" />
                  </button>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
                  {storyBooks.slice(0, 6).map((book) => {
                    const cover = firstArt(book.fanart, book.poster);
                    return (
                      <div
                        key={book.id}
                        onClick={() => navigate(`/story/${book.id}`)}
                        className="group relative aspect-[16/10] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-amber-400/55 cursor-pointer transition-all bg-[var(--card)]"
                      >
                        {cover ? (
                          <img
                            src={transport.resolveMediaUrl(cover)}
                            onError={() => rejectArt(cover)}
                            alt={book.title}
                            loading="lazy"
                            className="w-full h-full object-cover object-[50%_20%] group-hover:scale-105 transition-transform duration-500"
                          />
                        ) : (
                          <div className="w-full h-full bg-gradient-to-br from-amber-500/20 to-[#14111B]" />
                        )}
                        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/92 via-black/40 to-transparent" />
                        <div className="absolute top-2 left-2">
                          <span className="px-2 py-0.5 rounded-full bg-black/65 text-[10px] font-semibold text-amber-200 border border-amber-400/30">
                            故事可读
                          </span>
                        </div>
                        <div className="absolute bottom-2 inset-x-2.5 space-y-0.5">
                          <div className="text-xs font-bold text-white line-clamp-1">
                            {book.storyTitle || book.title}
                          </div>
                          <div className="text-[10px] text-white/65 font-mono truncate">
                            {book.number}{book.chapterCount > 0 ? ` · ${book.chapterCount} 幕` : ''}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : null}

            {/* 热门剧情桥段快捷入口（带真实 16:9 剧照封面与台词金句） */}
            {plotTags.length > 0 ? (
              <div className="space-y-2.5 pt-1">
                <div className="flex items-center justify-between text-xs text-[var(--text-dim)]">
                  <span>热门剧情桥段</span>
                  <button
                    type="button"
                    onClick={() => switchView('plot')}
                    className="text-[var(--ink)] hover:underline cursor-pointer inline-flex items-center gap-0.5"
                  >
                    全部桥段 <ChevronRight className="w-3.5 h-3.5" />
                  </button>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
                  {plotTags.slice(0, 4).map((tag) => (
                    <div
                      key={tag.id}
                      onClick={() => {
                        switchView('plot', { tag: String(tag.id) });
                      }}
                      className="group relative aspect-[16/9] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-all bg-[var(--card)]"
                    >
                      <SceneArt
                        sources={collectPlotTagArt(tag)}
                        alt={tag.name}
                        label={tag.name}
                        hint={tag.category}
                        variant="plot"
                        imgClassName="object-[50%_20%] group-hover:scale-105 transition-transform duration-500 motion-reduce:transform-none"
                      />
                      <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/92 via-black/35 to-transparent" />
                      <div className="absolute bottom-2.5 inset-x-3 space-y-0.5">
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <span className="font-bold text-white truncate"># {tag.name}</span>
                          <span className="text-[var(--ink)] tabular-nums shrink-0">{tag.count || 0} 部</span>
                        </div>
                        {tag.hook_quote ? (
                          <p className="text-[11px] text-[var(--gold)] line-clamp-1">{tag.hook_quote}</p>
                        ) : null}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </section>

          {/* ===============================================================
           * Chapter 03 · 实时热榜与追更（以剧为核心：短剧 · 以人为核心：创作者）
           * 辅助工具收敛到页脚轻入口条，聚焦而不删功能
           * =============================================================== */}
          <section ref={chapter3Ref} className="space-y-5 scroll-mt-24" data-testid="discover-tools-dock">
            <div>
              <div className="flex items-center gap-2">
                <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] font-mono font-bold">
                  03
                </span>
                <h2 className="text-lg font-bold text-white">热榜发现与追更</h2>
              </div>
              <p className="text-xs text-[var(--text-dim)] mt-0.5">
                以「剧」追更新短剧、以「人」发掘热门创作者——看中就能一键搜源、追更入库
              </p>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* 主推卡 1：热门短剧（以剧为核心：续播、缺集、一键搜片源） */}
              <div
                data-testid="discover-portal-dramas"
                role="button"
                tabIndex={0}
                onClick={() => switchView('dramas')}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    switchView('dramas');
                  }
                }}
                className="group relative rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)] min-h-[212px] bg-[var(--card)] flex flex-col justify-between gap-4 p-5 cursor-pointer transition-all shadow-xl"
              >
                <div
                  className="absolute inset-0 opacity-80 pointer-events-none"
                  style={{
                    background:
                      'radial-gradient(circle at 22% 18%, rgba(var(--accent-rgb), 0.28), transparent 56%), radial-gradient(circle at 82% 84%, rgba(var(--ink-rgb), 0.18), transparent 56%)',
                  }}
                />
                <div className="relative z-10 flex items-start justify-between gap-2">
                  <span className="px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke)] text-[11px] font-semibold inline-flex items-center gap-1 min-w-0">
                    <Flame className="w-3 h-3 shrink-0" />
                    <span className="truncate">以剧追更 · 搜片源与续播</span>
                  </span>
                  <span className="w-8 h-8 rounded-full bg-white/10 border border-white/15 flex items-center justify-center text-white/80 group-hover:bg-[var(--accent)] group-hover:text-[var(--on-accent)] transition-colors shrink-0">
                    <ArrowUpRight className="w-4 h-4" />
                  </span>
                </div>

                <div className="relative z-10 space-y-2.5">
                  <div>
                    <h3 className="text-base font-bold text-white flex items-center gap-1.5">
                      <Clapperboard className="w-4 h-4 text-[var(--ink)] shrink-0" /> 热门短剧
                    </h3>
                    <p className="text-xs text-[var(--text-dim)] mt-0.5 leading-relaxed">
                      顶部直达在追短剧续播，下方浏览热门新剧、核对本地缺集，看中直接一键搜片源下载
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <button type="button" className="rounded-full px-3 py-1 text-xs bg-[var(--soft)] text-[var(--ink)] cursor-pointer"
                      onClick={e => { e.stopPropagation(); navigate('/library/dramas'); }}
                      onKeyDown={e => e.stopPropagation()}>我的短剧 · 接着看</button>
                    {['实时新剧', '一键搜片源', '缺集提醒'].map((lbl) => (
                      <span
                        key={lbl}
                        className="px-2.5 py-0.5 rounded-full bg-white/[0.08] text-[11px] text-white/90 border border-[var(--stroke)]"
                      >
                        {lbl}
                      </span>
                    ))}
                  </div>
                </div>
              </div>

              {/* 主推卡 2：热门创作者实时榜（以人为核心：全网实时热度、追更与一键搜源） */}
              <div
                onClick={() => switchView('creators')}
                className="group relative rounded-3xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.6)] min-h-[212px] bg-[#14111B] flex flex-col justify-between p-5 cursor-pointer transition-all shadow-xl"
              >
                <div
                  className="absolute inset-0 opacity-80 pointer-events-none"
                  style={{
                    background:
                      'radial-gradient(circle at 20% 20%, rgba(236,72,153,0.28), transparent 55%), radial-gradient(circle at 85% 80%, rgba(139,92,246,0.28), transparent 55%)',
                  }}
                />
                <div className="relative z-10 flex items-start justify-between gap-2">
                  <span className="px-2.5 py-0.5 rounded-full bg-rose-500/25 text-rose-200 border border-rose-400/35 text-[11px] font-semibold inline-flex items-center gap-1">
                    <Flame className="w-3 h-3 shrink-0" /> 以人追更 · 全网实时热度
                  </span>
                  <span className="w-8 h-8 rounded-full bg-white/10 border border-white/15 flex items-center justify-center text-white/80 group-hover:bg-[var(--accent)] group-hover:text-[var(--on-accent)] transition-colors shrink-0">
                    <ArrowUpRight className="w-4 h-4" />
                  </span>
                </div>

                <div className="relative z-10 space-y-2.5">
                  <div>
                    <h3 className="text-base font-bold text-white flex items-center gap-1.5">
                      <Compass className="w-4 h-4 text-[var(--ink)]" /> 热门网黄榜
                    </h3>
                    <p className="text-xs text-white/65 mt-0.5">
                      按全网近期活跃度发现高热创作者，支持一键搜资源下载、追更提醒与直达本地作品
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {['OnlyFans', 'Fansly', '国产自拍', '推特热门'].map((lbl) => (
                      <span
                        key={lbl}
                        className="px-2.5 py-0.5 rounded-full bg-white/[0.10] text-[11px] text-white/90 border border-white/15"
                      >
                        {lbl}
                      </span>
                    ))}
                  </div>
                </div>
              </div>
            </div>

            {/* 辅助片库工具与专题（安静收纳在底部，不抢焦点、不删入口） */}
            <div className="rounded-2xl glass-bar edge-light-subtle px-4 py-3 flex flex-wrap items-center justify-between gap-3">
              <span className="text-xs text-[var(--text-dim)] font-medium">更多片库工具与专题</span>
              <div className="flex flex-wrap items-center gap-2">
                <GlassCapsule size="sm" onClick={() => switchView('prefix')}>
                  <Hash className="w-3.5 h-3.5 text-[var(--ink)]" />
                  番号前缀字典
                  {topPrefixes.length > 0 ? (
                    <span className="text-[10px] opacity-65 font-mono">
                      {topPrefixes.slice(0, 2).map((p) => p.prefix).join('/')}
                    </span>
                  ) : null}
                </GlassCapsule>
                <GlassCapsule size="sm" onClick={() => switchView('self_facet')}>
                  <FolderPlus className="w-3.5 h-3.5 text-[var(--ink)]" />
                  自建虚拟分类
                  {virtualFacets.length > 0 ? (
                    <span className="text-[10px] opacity-65 tabular-nums">({virtualFacets.length})</span>
                  ) : null}
                </GlassCapsule>
                <GlassCapsule size="sm" onClick={() => switchView('analyzed')}>
                  <BookOpen className="w-3.5 h-3.5 text-[var(--gold)]" />
                  已拆解影片
                </GlassCapsule>
                {clipPicks.length === 0 ? (
                  <GlassCapsule size="sm" onClick={() => switchView('clips')}>
                    <Play className="w-3.5 h-3.5 text-[var(--ink)]" />
                    高光片段墙
                  </GlassCapsule>
                ) : null}
              </div>
            </div>
          </section>
        </div>
      ) : (
        /* ===================================================================
         * Layer 1：聚焦子视图（极简返回导航 + 当页专属操作，零多余胶囊）
         * =================================================================== */
        <div className="space-y-6" data-testid={`discover-subview-${view}`}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <GlassCapsule size="sm" onClick={() => switchView('hub')}>
                <ArrowLeft className="w-3.5 h-3.5" /> 返回发现
              </GlassCapsule>
              <h1 className="text-xl font-bold text-white tracking-tight">
                {VIEW_TITLES[view]}
              </h1>
            </div>

            <div className="flex items-center gap-2">
              {view === 'gacha' ? (
                <GlassCapsule size="sm" edgeLight onClick={() => void refreshStills()}>
                  <RefreshCw className={`w-3.5 h-3.5 ${gachaLoading ? 'animate-spin' : ''}`} /> 换一批
                </GlassCapsule>
              ) : null}
              {view === 'gallery' && useNewGallery ? (
                <GlassCapsule
                  size="sm"
                  active={effectiveIncognito}
                  disabled={Boolean(bossMode)}
                  title={bossMode ? '全局遮罩已开启，当前处于无痕保护' : '开启后本次探索不记录偏好与最近浏览，返回该次探索保持'}
                  onClick={toggleSessionIncognito}
                >
                  <EyeOff className="w-3.5 h-3.5 text-[var(--ink)]" />
                  {bossMode ? '全局无痕中' : sessionIncognito ? '本次无痕：已开' : '本次无痕'}
                </GlassCapsule>
              ) : view === 'gallery' && useClassicGallery ? (
                <>
                  {classicGallery && galleryConnected ? (
                    <GlassCapsule size="sm" onClick={returnToFeaturedGallery}>
                      返回精选画廊
                    </GlassCapsule>
                  ) : null}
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
          {view === 'plot' && !activePlotTagId && <input aria-label="搜索桥段" value={plotQ}
            onChange={e => setPlotQ(e.target.value)} placeholder="搜索全部桥段"
            className="w-full rounded-xl bg-[var(--card)] border border-[var(--stroke)] px-4 py-2" />}
          {view === 'plot' ? (
            activePlotTagId && !plotTagDetail ? (
              filmsQuery.isError ? <GlassCapsule onClick={() => void filmsQuery.refetch()}>影片读取失败，重试</GlassCapsule> : '正在读取影片…'
            ) : activePlotTagId > 0 && plotTagDetail ? (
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
                          onClick={() => void jumpChapter(sc.metadata_id, sc.start_ms)}
                          className="glass-card overflow-hidden cursor-pointer group"
                        >
                          <div className="relative aspect-video bg-[var(--card)]">
                            <SceneArt
                              sources={[sc.thumb, sc.fanart]}
                              alt={sc.chapter_title}
                              label={sc.chapter_title}
                              hint={sc.number}
                              variant="scene"
                              imgClassName="group-hover:scale-105 transition-transform duration-500 motion-reduce:transform-none"
                            />
                            <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/85 via-transparent to-transparent" />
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
                  {filmsQuery.hasNextPage && <GlassCapsule disabled={filmsQuery.isFetchingNextPage} onClick={() => void filmsQuery.fetchNextPage()}>
                    {filmsQuery.isError ? '加载失败，重试' : '加载更多影片'} · {plotTagDetail.items.length}/{plotTagDetail.total}
                  </GlassCapsule>}
                </section>
              </div>
            ) : tagsQuery.isLoading ? '正在读取桥段…' : tagsQuery.isError && !plotTags.length ?
              <GlassCapsule onClick={() => void tagsQuery.refetch()}>读取失败，重试</GlassCapsule> : plotSearch && !plotTags.length ?
              <GlassCapsule onClick={() => setPlotQ('')}>没有找到相关桥段，清空搜索</GlassCapsule> : plotTags.length === 0 ? (
              <EmptyGlassState
                icon={<Sparkles className="w-6 h-6" />}
                title={plotModelMissing ? '尚未配置 AI 剧情拆解模型' : '还没有生成剧情桥段'}
                desc={
                  plotModelMissing
                    ? canConfigureAi
                      ? '配置 DeepSeek、Gemini 等模型后，可在影片详情页一键拆解剧情桥段与视觉轻小说'
                      : '请联系管理员在后台配置 AI 模型后启用剧情桥段功能'
                    : '在影片详情页点击「立即 AI 拆解章节」，系统会自动沉淀剧情桥段与台词金句'
                }
                action={
                  plotModelMissing ? (
                    canConfigureAi ? (
                      <PrimaryCta size="sm" onClick={() => navigate('/admin?tab=ai')}>
                        前往配置 AI 模型
                      </PrimaryCta>
                    ) : <GlassCapsule onClick={() => navigate('/library')}>去片库浏览</GlassCapsule>
                  ) : (
                    <GlassCapsule size="sm" onClick={() => switchView('analyzed')}>
                      查看已拆解影片
                    </GlassCapsule>
                  )
                }
              />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                {plotTags.map((tag) => (
                  <div
                    key={tag.id}
                    onClick={() => setActivePlotTagId(tag.id)}
                    className="group relative aspect-[16/10] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-all bg-[var(--card)]"
                  >
                    <SceneArt
                      sources={collectPlotTagArt(tag)}
                      alt={tag.name}
                      label={tag.name}
                      hint={tag.category ? undefined : '剧情桥段'}
                      variant="plot"
                      imgClassName="object-[50%_20%] group-hover:scale-105 transition-transform duration-500 motion-reduce:transform-none"
                    />
                    <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/90 via-black/35 to-transparent" />
                    <div className="absolute top-3 left-3">
                      {tag.category ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] bg-black/55 backdrop-blur-md text-white/85 border border-white/15">
                          {tag.category}
                        </span>
                      ) : null}
                    </div>
                    <div className="absolute bottom-3 inset-x-3.5 space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-base font-bold text-white truncate"># {tag.name}</span>
                        <span className="text-xs text-[var(--ink)] tabular-nums shrink-0">{tag.count || 0}</span>
                      </div>
                      {tag.hook_quote ? <p className="text-[11px] text-[var(--gold)] line-clamp-1">{tag.hook_quote}</p> : null}
                    </div>
                  </div>
                ))}
                {tagsQuery.hasNextPage && <GlassCapsule disabled={tagsQuery.isFetchingNextPage} onClick={() => void tagsQuery.fetchNextPage()}>
                  {tagsQuery.isError ? '加载失败，重试' : '加载更多桥段'} · {plotTags.length}/{tagsQuery.data?.pages[0]?.total}
                </GlassCapsule>}
              </div>
            )
          ) : null}

          {view === 'analyzed' ? <AnalyzedFilmsPanel /> : null}

          {/* Sub 2: 视觉画廊 */}
          {view === 'gallery' ? (
            galleryStatusPending ? (
              <div className="glass-card rounded-2xl p-8 text-center text-xs text-[var(--text-dim)]" role="status">
                正在连接视觉画廊…
              </div>
            ) : useNewGallery ? (
              <VisualExplorer
                key={`${gallerySession}:${entry}:${effectiveIncognito ? 'priv' : 'std'}`}
                session={gallerySession}
                entry={entry}
                restore={galleryRestore}
                columns={Math.max(2, Math.min(6, Number(cloudPrefs.still_columns || 3)))}
                incognito={effectiveIncognito}
                onDetail={(metadataId) => navigate(`/item/${metadataId}`)}
                onViewer={(viewerPhotos: GalleryPhoto[], index: number) =>
                  openLightbox(
                    viewerPhotos.map((p) => ({
                      url: p.url,
                      title: p.number,
                      subtitle: p.title,
                      metadataId: p.metadata_id,
                    })),
                    index,
                  )
                }
                onSimilar={(url) => {
                  const mid = parseGalleryImageMid(url);
                  if (mid > 0) {
                    void openFindSimilar({ url, metadata_id: mid });
                  } else {
                    pushToast('无法识别该画面的作品编号，暂时不能找相似。', 'info');
                  }
                }}
                onLegacy={openLegacyGallery}
                onSavedStills={() => navigate('/mine?tab=favorites&sub=stills')}
              />
            ) : (
            <div className="space-y-5">
              {templateCount > 0 && <GlassCapsule size="sm" active={showTemplates} onClick={() => setShowTemplates(v => !v)}>
                {showTemplates ? '收起以往频道与模板' : `以往频道与模板 (${templateCount})`}
              </GlassCapsule>}
              {visualChannels.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2">
                  {visibleClassicChannels.map((ch) => (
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
                  {visualChannels.length > 12 ? (
                    <GlassCapsule size="sm" onClick={() => setShowAllChannels((v) => !v)}>
                      {showAllChannels ? '收起为精选 12 个' : `展开全部 ${visualChannels.length} 个频道`}
                    </GlassCapsule>
                  ) : null}
                </div>
              ) : null}

              {activeChannelId === 0 ? (
                visualChannels.length === 0 ? (
                  <EmptyGlassState
                    icon={<Layers className="w-6 h-6" />}
                    title="暂无视觉频道"
                    desc="可按题材、穿搭或场景创建频道，已有匹配的剧照会显示在这里。"
                    action={
                      <PrimaryCta size="sm" onClick={() => setNewChannelOpen(true)}>
                        <Plus className="w-3.5 h-3.5" /> 新建自定义频道
                      </PrimaryCta>
                    }
                  />
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    {visibleClassicChannels.map((ch) => (
                      <div
                        key={ch.id}
                        onClick={() => setActiveChannelId(ch.id)}
                        className="glass-card overflow-hidden cursor-pointer group relative"
                      >
                        <div className="grid grid-cols-2 gap-0.5 aspect-[16/10] bg-black/40 overflow-hidden">
                          {(() => {
                            const arts = Array.from(new Set([...(ch.covers ?? []), ...(ch.cover ? [ch.cover] : [])])).filter((c) => firstArt(c)).slice(0, 2);
                            return arts.length > 0 ? arts.map((c, idx) => (
                              <img
                                key={idx}
                                src={transport.resolveMediaUrl(c)}
                                onError={() => rejectArt(c)}
                                alt={ch.name}
                                className={`w-full h-full min-h-0 object-cover group-hover:scale-105 transition-transform duration-500 ${arts.length === 1 ? 'col-span-2' : ''}`}
                              />
                            )) : (
                              <div className="col-span-2 flex items-center justify-center px-3 text-center text-xs text-[var(--text-dim)]">
                                {ch.is_builtin === 2 ? '此前解锁的旧主题，当前暂无可展示封面' : '暂无可展示封面'}
                              </div>
                            );
                          })()}
                        </div>
                        <div className="p-3.5">
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="text-sm font-bold text-white truncate">{ch.name}</span>
                              {ch.is_builtin === 2 ? (
                                <span className="shrink-0 rounded-full bg-[var(--soft)] px-1.5 py-0.5 text-[10px] text-[var(--ink)]">此前解锁</span>
                              ) : null}
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <span className="text-[11px] text-[var(--ink)] tabular-nums">{ch.count ? `约 ${ch.count} 部` : '待匹配'}</span>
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
              ) : !channelStills.length && !channelLoading ? (
                <EmptyGlassState
                  title={channelError || channelPool.length ? '这个频道的图片暂时打不开' : '这个频道还没有剧照'}
                  action={<GlassCapsule size="sm" onClick={() => {
                    setFailedArt(new Set());
                    void reloadChannel();
                  }}>重新加载</GlassCapsule>}
                />
              ) : (
                <div className="columns-2 sm:columns-3 lg:columns-4 gap-3.5 space-y-3.5">
                  {channelStills.map((s, idx) => (
                    <div
                      key={`${s.url}-${s.slot}`}
                      className="group relative break-inside-avoid rounded-2xl overflow-hidden border border-[var(--stroke)] bg-[var(--card)]"
                    >
                      <img
                        src={transport.resolveMediaUrl(s.url)}
                        onError={() => rejectArt(s.url)}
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
            )
          ) : null}

          {/* Sub 3: 沉浸式剧照抽卡墙（纯图零番号文字，点击直达详情） */}
          {view === 'gacha' ? (
            gachaStills.length === 0 ? (
              <EmptyGlassState
                icon={<ImageIcon className="w-6 h-6" />}
                title={gachaLoading ? '正在抽取剧照…' : gachaError || gachaPool.length ? '这批剧照暂时打不开' : '暂无可抽卡的剧照'}
                desc={!gachaLoading && !gachaError && !gachaPool.length ? '刮削补全剧照后，这里将汇集全库沉浸式海报墙' : undefined}
                action={!gachaLoading && (gachaError || gachaPool.length > 0)
                  ? <GlassCapsule size="sm" onClick={() => void refreshStills()}>重新抽取</GlassCapsule>
                  : undefined}
              />
            ) : (
              <div
                className="gap-2 space-y-2"
                style={{
                  columnCount: Math.max(2, Math.min(4, Number(cloudPrefs.still_columns || 3))),
                }}
              >
                {gachaStills.map((s) => (
                  <div
                    key={`${s.url}-${s.slot}`}
                    onClick={() => s.metadata_id && navigate(`/item/${s.metadata_id}`)}
                    className="group relative break-inside-avoid rounded-xl overflow-hidden bg-[#2E2E36] cursor-pointer"
                  >
                    <img
                      src={transport.resolveMediaUrl(s.url)}
                      onError={() => rejectArt(s.url)}
                      alt=""
                      loading="lazy"
                      className="w-full block group-hover:scale-[1.02] group-hover:brightness-105 transition duration-300"
                    />
                    <div className="absolute top-2 right-2 flex gap-1.5 opacity-0 max-md:opacity-100 group-hover:opacity-100 transition-opacity">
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
                          const curLiked = likedStillsMap[s.url] ?? Boolean(s.liked);
                          const nextLiked = !curLiked;
                          setLikedStillsMap((prev) => ({ ...prev, [s.url]: nextLiked }));
                          try {
                            await toggleLikeStill(s.url, s.metadata_id, nextLiked);
                            pushToast(nextLiked ? '已收藏这张剧照 ♥' : '已取消剧照收藏', 'accent');
                          } catch {
                            setLikedStillsMap((prev) => ({ ...prev, [s.url]: curLiked }));
                            pushToast('剧照收藏更新失败', 'danger');
                          }
                        }}
                        className="w-7 h-7 rounded-full bg-black/65 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                      >
                        <Heart className={`w-3.5 h-3.5 ${(likedStillsMap[s.url] ?? Boolean(s.liked)) ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : null}

          {/* Sub 4: 高光片段墙 */}
          {view === 'clips' ? (
            picksError ? <EmptyGlassState title="暂时无法读取高光" desc="请检查连接，收藏记录不会因此移除。"
              action={<GlassCapsule onClick={() => void reloadPicks()}>重试</GlassCapsule>} /> :
            picksLoading ? <p role="status">正在读取高光…</p> : clipPicks.length === 0 ? (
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
                    onClick={() => {
                      if (!p.metadata_id) return;
                      if (!p.file_key || p.version_status === 'offline') {
                        pushToast('原版本暂时无法确认，请到文件页核对。', 'info');
                        navigate(`/item/${p.metadata_id}?tab=files`);
                        return;
                      }
                      void replay(p.metadata_id, 'pick', 0, p.file_key, p.ms ?? p.t * 1000);
                    }}
                    className="glass-card overflow-hidden cursor-pointer group"
                  >
                    <div className="relative aspect-video bg-black/50">
                      {firstArt(p.url) ? (
                        <img
                          src={transport.resolveMediaUrl(p.url)}
                          onError={() => rejectArt(p.url)}
                          alt={p.number || ''}
                          className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                        />
                      ) : (
                        <SceneArt fill variant="scene" label={p.number || p.title} hint={formatMs(p.ms)} />
                      )}
                      {p.live_clip && !failedArt.has(p.live_clip) ? (
                        <img
                          src={transport.resolveMediaUrl(p.live_clip)}
                          onError={() => rejectArt(p.live_clip)}
                          alt=""
                          loading="lazy"
                          className="absolute inset-0 w-full h-full object-cover opacity-0 group-hover:opacity-100 transition-opacity duration-200 pointer-events-none"
                        />
                      ) : null}
                      {firstArt(p.live_clip) ? (
                        <span className="absolute top-2 left-2 z-10 px-1.5 py-0.5 rounded bg-black/65 backdrop-blur-sm border border-white/15 text-[9px] font-semibold tracking-wider text-white/90 group-hover:opacity-0 transition-opacity">
                          LIVE
                        </span>
                      ) : null}
                      <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-transparent pointer-events-none" />
                      <span className="absolute bottom-2.5 left-2.5 z-10 px-2 py-0.5 rounded bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-bold tabular-nums inline-flex items-center gap-1">
                        <Play className="w-3 h-3 fill-current" /> {formatMs(p.ms)}
                      </span>
                      {p.number ? (
                        <span className="absolute bottom-2.5 right-2.5 z-10 text-xs font-bold text-white pill-shadow-text">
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
          {view === 'swipe' ? <SwipeDiscoveryPanel /> : null}
          {view === 'self_facet' ? <VirtualFacetsPanel /> : null}
          {view === 'creators' ? <CreatorDiscoverView isAdmin={isAdmin} /> : null}
          {view === 'dramas' ? <>
            <div className="mb-3 flex items-center flex-wrap gap-2">
              <GlassCapsule size="sm" onClick={() => navigate('/library/dramas')}>我的短剧 · 接着看</GlassCapsule>
              <span className="text-xs text-[var(--text-dim)]">看片库已有的剧集，设置新集到库提醒</span>
            </div>
            <ShortDramaView isAdmin={isAdmin} browse={browseDrama} />
          </> : null}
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
              <p className="text-[var(--text-dim)]">此频道的名称和描述仅当前账号可见。</p>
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
          onClick={dismissMatches}
        >
          <div
            className="w-full max-w-4xl max-h-[82vh] flex flex-col rounded-3xl glass-bar edge-light overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-4 border-b border-[var(--stroke)] flex items-center justify-between">
              <div className="flex items-center gap-3">
                {firstArt(similarModal.source.url) ? (
                  <img src={transport.resolveMediaUrl(similarModal.source.url)} alt="" className="w-12 h-8 rounded object-cover"
                    onError={() => rejectArt(similarModal.source.url)} />
                ) : null}
                <div>
                  <div className="text-sm font-bold text-white">跨片相似画面</div>
                  <div className="text-xs text-[var(--text-dim)]">{similarModal.items.length ? '点击剧照查看影片' : '按这张图的画面特征查找'}</div>
                </div>
              </div>
              {trail.current.length > 0 && <GlassCapsule size="sm" onClick={() => setSimilarModal(trail.current.pop() ?? null)}>上一步</GlassCapsule>}
              <button type="button" aria-label="关闭相似画面" onClick={dismissMatches} className="p-1.5 text-[var(--text-dim)] hover:text-white cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div ref={resultsRef} className="p-5 overflow-y-auto">
              {similarModal.loading ? (
                <div className="py-12 text-center text-sm text-[var(--text-dim)]">正在比对全库相似画面…</div>
              ) : similarModal.failed ? (
                <div className="py-8 text-center text-sm text-[var(--text-dim)]">
                  暂时无法读取剧照
                  <button type="button" className="ml-3 text-[var(--ink)]" onClick={() => openFindSimilar(similarModal.source)}>重试</button>
                </div>
              ) : similarModal.items.length === 0 ? (
                <div className="py-8 text-center text-sm text-[var(--text-dim)]">
                  已分析的剧照里还没有相近的画面，试试另一张。
                </div>
              ) : (
                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
                  {similarModal.items.map((it, i) => (
                    <div
                      key={`${it.url}-${i}`}
                      onClick={() => {
                        if (session) qc.setQueryData(similarKey, [...trail.current, {...similarModal, top: resultsRef.current?.scrollTop}]);
                        navigate(`/item/${it.metadata_id}`);
                      }}
                      className="glass-card overflow-hidden cursor-pointer"
                    >
                      {firstArt(it.url) ? (
                        <img src={transport.resolveMediaUrl(it.url)} alt="" className="w-full aspect-video object-cover"
                          onError={() => rejectArt(it.url)} />
                      ) : (
                        <SceneArt variant="scene" label={it.number} className="w-full aspect-video" />
                      )}
                      <div className="flex flex-wrap items-center justify-between gap-1 p-2 text-xs text-[var(--ink)]">
                        <strong>{it.number || `#${it.metadata_id}`}</strong>
                        <button type="button" onClick={e => {
                          e.stopPropagation();
                          trail.current = [...trail.current.slice(-9), {...similarModal, top: resultsRef.current?.scrollTop}];
                          void openFindSimilar(it);
                        }}>沿这张找</button>
                      </div>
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
