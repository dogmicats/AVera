import { useReplayMoment } from '@/components/PersonalMemory';
import { useChapterJump } from '@/components/PersonalMemory';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { QueuedImage } from '@/components/MemoryImage';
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
  Maximize2,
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
import { ObiBookCard, normalizeShelfBook } from '@/components/discover/StoryBookshelf';
import { getArtworkAccountScope } from '@/components/media/CardArtwork';
import { readAllStoryProgress } from '@/utils/storyProgress';
import {
  PlotSortCapsulesBar,
  PlotTagDetailHero,
  capturePlotCardOrigin,
  nextPlotSeed,
  type PlotHeroOrigin,
} from '@/components/discover/PlotTagHeroMorph';
import { transport } from '@/adapters/transport';
import { formatMs } from '@/adapters/player';
import {
  createVisualChannel,
  deleteVisualChannel,
  fetchBrowse,
  fetchHighlightPicks,
  fetchPlotTagMedia,
  fetchPlotTagsPage,
  type PlotTagSort,
  fetchSimilarStills,
  fetchStillsGacha,
  fetchVisualChannels,
  fetchVisualChannelStills,
  toggleFavorite,
  toggleLikeStill,
} from '@/api/client';
import {
  fetchAnalyzedFilmsV1,
  fetchCreatorDiscoverV1,
  fetchLocalDramasV1,
  fetchSmartGroupsV1,
  fetchVirtualFacets,
  type CreatorDiscoverProfile,
} from '@/api/averaV1';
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
import { HorizontalScrollRail } from '@/components/ui/HorizontalScrollRail';
import { PosterCard } from '@/components/media/PosterCard';
import { SceneArt, collectPlotTagArt } from '@/components/media/SceneArt';
import { CreatorDiscoverView } from '@/components/media/CreatorDiscoverView';
import { VisualExplorer } from '@/components/gallery/VisualExplorer';
import type { Photo as GalleryPhoto } from '@/components/gallery/gallery';
import type { MediaItem, PlotTagItem, StillItem } from '@/types/amane';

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
  plot: '故事书架',
  analyzed: '故事书架',
  gallery: '视觉画廊',
  gacha: '剧照抽卡墙',
  clips: '高光瞬间',
  prefix: '番号前缀字典',
  swipe: '划卡盲盒',
  self_facet: '自建虚拟分类',
  creators: '热门国产/网黄',
  dramas: '我的短剧',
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
  const { pushToast, openLightbox, cloudPrefs, authUser, connected, bossMode, lightbox } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const [likedStillsMap, setLikedStillsMap] = useState<Record<string, boolean>>({});
  const { data: expCap, hasLoaded: expCapLoaded } = useExperienceCapabilities();
  const canConfigureAi = expCapLoaded ? expCap.can_configure : isAdmin;

  const resolveView = (raw: string | null): DiscoverView =>
    raw && VALID_VIEWS.has(raw) ? (raw as DiscoverView) : 'hub';

  const [browseDrama, setBrowseDrama] = useState(false);
  const [view, setView] = useState<DiscoverView>(() => resolveView(searchParams.get('tab') || searchParams.get('view')));
  const activePlotTagId = Number(searchParams.get('tag') || 0);
  const activePlotTagName = (searchParams.get('tagName') || '').trim();
  const activePlotActor = (searchParams.get('actor') || '').trim();
  const activePinMid = Number(searchParams.get('pin') || 0);
  const activePinChapter = Number(searchParams.get('chidx') || 0);
  const activeChannelId = Number(searchParams.get('ch') || 0);
  const classicGallery = searchParams.get('classic') === '1';
  const galleryDeepView = (searchParams.get('gv') || '').trim();
  const galleryDeepMode = searchParams.get('gmode') === 'actors' ? 'actors' : undefined;
  const galleryDeepLabel = (searchParams.get('glabel') || '').trim();
  const galleryDeepTerms = useMemo(
    () =>
      (searchParams.get('gterms') || '')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    [searchParams],
  );
  const galleryDeepKey = `${galleryDeepView}:${galleryDeepMode || ''}:${galleryDeepLabel}:${galleryDeepTerms.join(',')}`;
  const groupKey = searchParams.get('group')?.trim() || '';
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
  const [plotHeroOrigin, setPlotHeroOrigin] = useState<PlotHeroOrigin | null>(null);
  const setActivePlotTagId = (id: number, pinMid = 0, pinChapter = 0, replace = false) => {
    const next = new URLSearchParams(searchParams);
    if (id > 0) {
      next.set('tag', String(id));
      if (pinMid > 0) next.set('pin', String(pinMid));
      else next.delete('pin');
      if (pinChapter > 0) next.set('chidx', String(pinChapter));
      else next.delete('chidx');
    } else {
      next.delete('tag');
      next.delete('tagName');
      next.delete('pin');
      next.delete('chidx');
      next.delete('actor');
      setPlotHeroOrigin(null);
    }
    if (next.get('tab') !== 'plot' && id > 0) next.set('tab', 'plot');
    setSearchParams(next, replace ? { replace: true } : undefined);
  };
  const setActivePlotActor = (actorName: string) => {
    const next = new URLSearchParams(searchParams);
    const trimmed = actorName.trim();
    if (trimmed) next.set('actor', trimmed);
    else next.delete('actor');
    setSearchParams(next, { replace: true });
  };
  const openPlotTag = (tag: PlotTagItem, el?: HTMLElement | null) => {
    const origin = capturePlotCardOrigin(el ?? null, tag);
    setPlotHeroOrigin(origin);
    setView('plot');
    setActivePlotTagId(tag.id, origin.pinMid, origin.pinChapter);
    window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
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
  const [hubSwipeAnim, setHubSwipeAnim] = useState<'left' | 'right' | 'up' | null>(null);
  const [hubStoryOffset, setHubStoryOffset] = useState(0);
  const [hubPlotMode, setHubPlotMode] = useState<'discover' | 'hidden'>('discover');

  const triggerHubSwipe = (dir: 'left' | 'right' | 'up', after?: () => void) => {
    if (hubSwipeAnim) return;
    setHubSwipeAnim(dir);
    window.setTimeout(() => {
      after?.();
      setMiniSwipeIdx((i) => i + 1);
      setHubSwipeAnim(null);
    }, 180);
  };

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
  const effectiveIncognito = Boolean(bossMode);
  const galleryRestore = nav === 'POP';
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
  const [plotSort, setPlotSort] = useState<PlotTagSort>(() => {
    try {
      const saved = window.sessionStorage.getItem('avera:plot:sort');
      if (saved === 'discover' || saved === 'fresh' || saved === 'hidden' || saved === 'random' || saved === 'popular') {
        return saved;
      }
    } catch { /* ignore */ }
    return 'discover';
  });
  const [plotSeed, setPlotSeed] = useState<number>(() => {
    try {
      const saved = Number(window.sessionStorage.getItem('avera:plot:seed') || 0);
      if (Number.isFinite(saved) && saved > 0) return saved;
    } catch { /* ignore */ }
    return nextPlotSeed(0);
  });
  useEffect(() => {
    try {
      window.sessionStorage.setItem('avera:plot:sort', plotSort);
      window.sessionStorage.setItem('avera:plot:seed', String(plotSeed));
    } catch { /* ignore */ }
  }, [plotSort, plotSeed]);
  const handleSelectPlotSort = (next: PlotTagSort) => {
    if (next === plotSort && (next === 'discover' || next === 'hidden' || next === 'random')) {
      setPlotSeed((s) => nextPlotSeed(s));
      return;
    }
    setPlotSort(next);
    if (next === 'discover' || next === 'hidden' || next === 'random') {
      setPlotSeed((s) => (s > 0 ? s : nextPlotSeed(0)));
    }
  };
  const handleShufflePlotTags = () => {
    if (plotSort === 'popular' || plotSort === 'fresh') {
      setPlotSort('discover');
    }
    setPlotSeed((s) => nextPlotSeed(s));
  };
  useEffect(() => {
    const t = window.setTimeout(() => setPlotSearch(plotQ.trim()), 250);
    return () => window.clearTimeout(t);
  }, [plotQ]);
  const [newChannelOpen, setNewChannelOpen] = useState(false);
  const [chName, setChName] = useState('');
  const [chPrompt, setChPrompt] = useState('');
  const [chColor, setChColor] = useState('#D95382');

  useEffect(() => {
    if (!bossMode) return;
    setNewChannelOpen(false);
    trail.current = [];
    setSimilarModal(null);
  }, [bossMode]);

  useEffect(() => {
    if ((!newChannelOpen && !similarModal) || bossMode || Boolean(lightbox)) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      if (newChannelOpen) setNewChannelOpen(false);
      if (similarModal) {
        trail.current = [];
        setSimilarModal(null);
        qc.removeQueries({ queryKey: ['similar-results', session, entry], exact: true });
      }
    };
    window.addEventListener('keydown', onEsc, true);
    return () => window.removeEventListener('keydown', onEsc, true);
  }, [newChannelOpen, similarModal, bossMode, lightbox, qc, session, entry]);

  useEffect(() => {
    const next = resolveView(searchParams.get('tab') || searchParams.get('view'));
    if (next !== view) setView(next);
  }, [searchParams, view]);

  const switchView = (next: DiscoverView, extraParams?: Record<string, string>) => {
    setBrowseDrama(next === 'dramas');
    setView(next);
    if (next === 'hub') {
      setSearchParams({}, { replace: true });
    } else {
      setSearchParams({ tab: next, ...(extraParams || {}) }, { replace: true });
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const isDiscoverWall = view === 'hub' || view === 'gacha';
  const [wallExtra, setWallExtra] = useState<StillItem[]>([]);
  const [wallLoadingMore, setWallLoadingMore] = useState(false);
  const [wallCols, setWallCols] = useState<3 | 4 | 5>(() => {
    const saved = Number(cloudPrefs.still_columns || 4);
    if (saved <= 3) return 3;
    if (saved >= 5) return 5;
    return 4;
  });
  const wallSentinelRef = useRef<HTMLDivElement | null>(null);

  const { data: gachaPool = [], isFetching: gachaLoading, isError: gachaError, refetch: drawStills } = useQuery({
    queryKey: ['stills-gacha', authUser?.id],
    queryFn: () => fetchStillsGacha(36),
    enabled: isDiscoverWall && !bossMode,
  });

  const shouldProbeGallery =
    view === 'gallery' && !groupKey && !classicGallery && activeChannelId === 0 && galleryConnected && Boolean(gallerySession);
  const galleryStatus = useQuery({
    queryKey: ['gallery-status', gallerySession],
    queryFn: () => transport.request<{ available?: boolean }>('/api/v1/gallery/status'),
    enabled: shouldProbeGallery && !bossMode,
    retry: false,
    staleTime: 60_000,
  });
  const galleryStatusPending = shouldProbeGallery && galleryStatus.isPending;
  const useNewGallery = shouldProbeGallery && galleryStatus.data?.available === true;
  const useClassicGallery = view === 'gallery' && !useNewGallery && !galleryStatusPending;

  const { data: channelsRes } = useQuery({
    queryKey: ['visual-channels', authUser?.id ?? authUser?.user_id, groupKey],
    queryFn: () => fetchVisualChannels(groupKey || undefined),
    enabled: useClassicGallery && !bossMode,
  });

  const { data: channelPool = [], isError: channelError, isFetching: channelLoading, refetch: reloadChannel } = useQuery({
    queryKey: ['visual-channel-stills', authUser?.id ?? authUser?.user_id, activeChannelId, groupKey],
    queryFn: () => fetchVisualChannelStills(activeChannelId, groupKey || undefined),
    enabled: useClassicGallery && activeChannelId > 0 && !bossMode,
  });

  const viewer = authUser?.id ?? authUser?.user_id;
  const effectivePlotSort: PlotTagSort = plotSort;
  const tagsQuery = useInfiniteQuery({
    queryKey: ['plot-tags-paged', viewer, view === 'plot' ? plotSearch : '', effectivePlotSort, plotSeed, groupKey],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchPlotTagsPage(view === 'plot' ? plotSearch : '', {
        offset: pageParam,
        limit: 120,
        sort: effectivePlotSort,
        seed: plotSeed,
        groupKey: groupKey || undefined,
      }),
    getNextPageParam: p => p.has_more && p.items.length ? p.offset + p.items.length : undefined,
    placeholderData: (prev) => prev,
    enabled: view === 'plot' && !bossMode,
  });
  const plotTags = useMemo(() => tagsQuery.data?.pages.flatMap(p => p.items) ?? [], [tagsQuery.data]);
  const filmsQuery = useInfiniteQuery({
    queryKey: ['plot-tag-media-paged', viewer, activePlotTagId, activePlotTagName, activePinMid, activePinChapter, groupKey, activePlotActor],
    initialPageParam: 1,
    queryFn: ({ pageParam, signal }) =>
      fetchPlotTagMedia(activePlotTagId, pageParam, {
        tagName: activePlotTagName || undefined,
        pinMid: activePinMid,
        pinChapter: activePinChapter,
        groupKey: groupKey || undefined,
        actor: activePlotActor || undefined,
        signal,
      }),
    getNextPageParam: (p, pages) => p.items.length && pages.length * 40 < p.total ? pages.length + 1 : undefined,
    enabled: view === 'plot' && (activePlotTagId > 0 || Boolean(activePlotTagName)) && !bossMode,
  });
  const routePlotHero = (loc.state as { plotHero?: PlotHeroOrigin } | null)?.plotHero ?? null;
  const activeHeroOrigin = useMemo<PlotHeroOrigin | null>(() => {
    if (plotHeroOrigin && plotHeroOrigin.tagId === activePlotTagId) return plotHeroOrigin;
    if (routePlotHero && routePlotHero.tagId === activePlotTagId) return routePlotHero;
    return null;
  }, [plotHeroOrigin, routePlotHero, activePlotTagId]);
  const closePlotTag = () => {
    if (activeHeroOrigin?.fromPath) {
      setPlotHeroOrigin(null);
      navigate(activeHeroOrigin.fromPath, { replace: true });
      return;
    }
    setActivePlotTagId(0, 0, 0, true);
  };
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
    enabled: view === 'clips' && !bossMode,
  });

  const { data: storyBooksRes } = useQuery({
    queryKey: ['discover-story-bookshelf', authUser?.id ?? authUser?.user_id],
    queryFn: () => fetchAnalyzedFilmsV1({ story_only: true, limit: 24, include_counts: true }),
    enabled: (view === 'plot' || view === 'analyzed') && !transport.isDemoMode() && !bossMode,
    staleTime: 60_000,
  });

  const storyTotal = Number(storyBooksRes?.story_total ?? storyBooksRes?.total ?? 0);

  // Keep the original slot for React, but use the filtered position for the lightbox.
  // Re-indexing on every failed image remounts and reloads all later tiles.
  const visibleStills = (items: StillItem[]) => items.flatMap((s, slot) =>
    firstArt(s.url) ? [{ ...s, slot }] : []);
  const combinedWallPool = useMemo(() => {
    const seen = new Set<string>();
    const out: StillItem[] = [];
    for (const s of [...gachaPool, ...wallExtra]) {
      if (!s.url || seen.has(s.url)) continue;
      seen.add(s.url);
      out.push(s);
    }
    return out;
  }, [gachaPool, wallExtra]);
  const gachaStills = visibleStills(combinedWallPool);
  const channelStills = visibleStills(channelPool);
  const refreshStills = async () => {
    if (gachaLoading) return;
    setWallExtra([]);
    const result = await drawStills();
    if (result.isError) {
      if (gachaStills.length) pushToast('暂时没能换一批，原来的剧照还在。', 'info');
      return;
    }
    setFailedArt(new Set());
  };
  const appendMoreStills = React.useCallback(async () => {
    if (wallLoadingMore || gachaLoading) return;
    setWallLoadingMore(true);
    try {
      const more = await fetchStillsGacha(36);
      if (Array.isArray(more) && more.length > 0) {
        setWallExtra((prev) => {
          const seen = new Set(prev.map((x) => x.url));
          const fresh = more.filter((x) => x.url && !seen.has(x.url));
          return fresh.length ? [...prev, ...fresh] : prev;
        });
      }
    } catch {
      // ignore transient append failures
    } finally {
      setWallLoadingMore(false);
    }
  }, [wallLoadingMore, gachaLoading]);

  useEffect(() => {
    if (!isDiscoverWall || gachaStills.length === 0 || bossMode) return;
    const el = wallSentinelRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          void appendMoreStills();
        }
      },
      { rootMargin: '640px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [isDiscoverWall, gachaStills.length, appendMoreStills, bossMode]);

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

  const isDiscoverStage = view === 'hub' || view === 'gacha' || view === 'swipe';

  return (
    <div className="relative space-y-6 pb-12">
      <AmbientBackdrop />

      {/* ===================================================================
       * Layer 0：发现 · 无边框全屏剧照墙 + 划一划（极致纯粹，零多余信息干扰）
       * =================================================================== */}
      {isDiscoverStage ? (
        <div className="space-y-4" data-testid="discover-editorial-hub">
          {/* 极简浮空切换顶栏：剧照墙 | 划一划 */}
          <header className="flex flex-wrap items-center justify-between gap-3">
            <div
              role="tablist"
              aria-label="发现模式切换"
              className="inline-flex items-center gap-1 p-1 rounded-full bg-white/[0.045] border border-white/[0.09] backdrop-blur-xl shadow-[0_6px_24px_rgba(0,0,0,0.3)]"
            >
              <button
                type="button"
                role="tab"
                aria-selected={isDiscoverWall}
                data-testid="discover-portal-gacha"
                onClick={() => switchView('hub')}
                className={`inline-flex items-center gap-1.5 rounded-full px-4 py-1.5 text-xs font-semibold transition-all cursor-pointer ${
                  isDiscoverWall
                    ? 'bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.45)] shadow-[0_2px_12px_rgba(var(--accent-rgb),0.22)]'
                    : 'border border-transparent text-[var(--text-dim)] hover:text-white'
                }`}
              >
                <ImageIcon className="w-3.5 h-3.5" />
                <span>剧照墙</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={view === 'swipe'}
                data-testid="discover-portal-swipe"
                onClick={() => switchView('swipe')}
                className={`inline-flex items-center gap-1.5 rounded-full px-4 py-1.5 text-xs font-semibold transition-all cursor-pointer ${
                  view === 'swipe'
                    ? 'bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.45)] shadow-[0_2px_12px_rgba(var(--accent-rgb),0.22)]'
                    : 'border border-transparent text-[var(--text-dim)] hover:text-white'
                }`}
              >
                <Flame className="w-3.5 h-3.5" />
                <span>划一划</span>
              </button>
            </div>

            {isDiscoverWall ? (
              <div className="flex items-center gap-2">
                <div
                  role="group"
                  aria-label="剧照墙列数"
                  className="hidden md:inline-flex items-center gap-0.5 rounded-full bg-white/[0.04] border border-white/[0.08] p-0.5 text-[11px]"
                >
                  {([3, 4, 5] as const).map((n) => (
                    <button
                      key={n}
                      type="button"
                      aria-pressed={wallCols === n}
                      onClick={() => setWallCols(n)}
                      className={`px-2.5 py-1 rounded-full cursor-pointer transition-colors ${
                        wallCols === n
                          ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold'
                          : 'text-[var(--text-dim)] hover:text-white'
                      }`}
                    >
                      {n} 列
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={() => void refreshStills()}
                  className="inline-flex items-center gap-1.5 rounded-full bg-white/[0.055] hover:bg-white/[0.1] border border-white/[0.1] px-3.5 py-1.5 text-xs font-medium text-white/90 hover:text-white transition-all cursor-pointer"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${gachaLoading ? 'animate-spin' : ''}`} />
                  <span>换一墙</span>
                </button>
              </div>
            ) : null}
          </header>

          {view === 'swipe' ? (
            <SwipeDiscoveryPanel />
          ) : gachaStills.length === 0 ? (
            <EmptyGlassState
              icon={<ImageIcon className="w-6 h-6" />}
              title={gachaLoading ? '正在铺开剧照墙…' : gachaError || gachaPool.length ? '这批剧照暂时打不开' : '暂无可展示的剧照'}
              desc={!gachaLoading && !gachaError && !gachaPool.length ? '刮削补全剧照后，这里将汇集全库无边框沉浸剧照墙' : undefined}
              action={!gachaLoading && (gachaError || gachaPool.length > 0)
                ? <GlassCapsule size="sm" onClick={() => void refreshStills()}>重新加载</GlassCapsule>
                : undefined}
            />
          ) : (
            /* 无边框全出血沉浸式剧照瀑布流（突破外层留白，纯画面震撼铺开） */
            <div className="-mx-3 sm:-mx-5 lg:-mx-8">
              <div
                className={
                  wallCols === 3
                    ? 'columns-2 md:columns-3 gap-[3px]'
                    : wallCols === 5
                      ? 'columns-2 sm:columns-3 lg:columns-4 2xl:columns-5 gap-[3px]'
                      : 'columns-2 sm:columns-3 xl:columns-4 gap-[3px]'
                }
              >
                {gachaStills.map((s, idx) => {
                  const isLiked = likedStillsMap[s.url] ?? Boolean(s.liked);
                  return (
                    <div
                      key={`${s.url}-${s.slot}`}
                      onClick={() => s.metadata_id && navigate(`/item/${s.metadata_id}`)}
                      className="group relative mb-[3px] break-inside-avoid overflow-hidden bg-[#121017] cursor-pointer"
                    >
                      <img
                        src={transport.resolveMediaUrl((s as StillItem & { thumb_url?: string }).thumb_url || s.url)}
                        onLoad={(e) => {
                          const img = e.currentTarget;
                          if (img.naturalWidth < 260 || img.naturalHeight < 150) {
                            rejectArt(s.url);
                          }
                        }}
                        onError={() => rejectArt(s.url)}
                        alt=""
                        decoding="async"
                        loading={idx < 12 ? 'eager' : 'lazy'}
                        className="w-full block transition-transform duration-500 ease-out group-hover:scale-[1.03] group-hover:brightness-[1.04]"
                      />
                      {/* 仅悬停轻浮操作，平时 100% 零遮挡 */}
                      <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/55 via-transparent to-black/25 opacity-0 group-hover:opacity-100 transition-opacity duration-200" />
                      <div className="absolute top-2 right-2 z-10 flex items-center gap-1.5 opacity-0 max-md:opacity-100 group-hover:opacity-100 transition-opacity duration-200">
                        <button
                          type="button"
                          title="全屏看原图"
                          onClick={(e) => {
                            e.stopPropagation();
                            openLightbox(
                              gachaStills.map((item) => ({
                                url: transport.resolveMediaUrl(item.url),
                                title: item.number || item.title || '',
                                metadataId: item.metadata_id,
                              })),
                              idx,
                            );
                          }}
                          className="w-8 h-8 rounded-full bg-black/60 hover:bg-black/85 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer transition-colors"
                        >
                          <Maximize2 className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          title="找类似画面"
                          onClick={(e) => {
                            e.stopPropagation();
                            void openFindSimilar(s);
                          }}
                          className="w-8 h-8 rounded-full bg-black/60 hover:bg-black/85 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer transition-colors"
                        >
                          <Search className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          title={isLiked ? '取消剧照收藏' : '收藏剧照'}
                          onClick={async (e) => {
                            e.stopPropagation();
                            const nextLiked = !isLiked;
                            setLikedStillsMap((prev) => ({ ...prev, [s.url]: nextLiked }));
                            try {
                              await toggleLikeStill(s.url, s.metadata_id, nextLiked);
                              pushToast(nextLiked ? '已收藏这张剧照 ♥' : '已取消剧照收藏', 'accent');
                            } catch {
                              setLikedStillsMap((prev) => ({ ...prev, [s.url]: isLiked }));
                              pushToast('剧照收藏更新失败', 'danger');
                            }
                          }}
                          className="w-8 h-8 rounded-full bg-black/60 hover:bg-black/85 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer transition-colors"
                        >
                          <Heart className={`w-3.5 h-3.5 ${isLiked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                        </button>
                      </div>
                      {s.number ? (
                        <div className="pointer-events-none absolute bottom-2 left-2.5 z-10 opacity-0 group-hover:opacity-100 transition-opacity duration-200">
                          <span className="px-2 py-0.5 rounded-full bg-black/60 backdrop-blur-md text-[11px] font-mono text-white/90 border border-white/15">
                            {s.number}
                          </span>
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>

              <div ref={wallSentinelRef} className="flex justify-center pt-6">
                <button
                  type="button"
                  disabled={wallLoadingMore}
                  onClick={() => void appendMoreStills()}
                  className="inline-flex items-center gap-2 rounded-full bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.1] px-5 py-2 text-xs text-[var(--text-dim)] hover:text-white transition-all cursor-pointer disabled:opacity-50"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${wallLoadingMore ? 'animate-spin' : ''}`} />
                  <span>{wallLoadingMore ? '正在加载更多剧照…' : '继续铺开更多剧照'}</span>
                </button>
              </div>
            </div>
          )}
        </div>
      ) : (
        /* ===================================================================
         * Layer 1：聚焦子视图（视觉画廊 / 故事书架 / 兼容深链）
         * =================================================================== */
        <div className="space-y-6" data-testid={`discover-subview-${view}`}>
          {!(view === 'gallery' && useNewGallery && !groupKey) ? (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                {view !== 'gallery' && view !== 'plot' && view !== 'analyzed' ? (
                  <GlassCapsule size="sm" onClick={() => switchView('hub')}>
                    <ArrowLeft className="w-3.5 h-3.5" /> 返回发现
                  </GlassCapsule>
                ) : null}
                {!(view === 'gallery' && useNewGallery) ? (
                  <h1
                    className={
                      view === 'gallery' || view === 'plot' || view === 'analyzed'
                        ? 'text-2xl md:text-[26px] font-bold text-white tracking-tight'
                        : 'text-xl font-bold text-white tracking-tight'
                    }
                  >
                    {VIEW_TITLES[view]}
                  </h1>
                ) : null}
                {groupKey && (view === 'plot' || view === 'gallery') ? (
                  <button
                    type="button"
                    onClick={clearGroupScope}
                    title="点击清除片单范围，切回全库视角"
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)] hover:brightness-110 cursor-pointer"
                  >
                    <span>片单：{activeGroup ? `${activeGroup.icon || ''} ${activeGroup.name}`.trim() : groupKey}</span>
                    <X className="w-3 h-3" />
                  </button>
                ) : null}
              </div>

              <div className="flex items-center gap-2">
                {view === 'gallery' && useClassicGallery ? (
                  <>
                    {classicGallery && galleryConnected ? (
                      <GlassCapsule size="sm" onClick={returnToFeaturedGallery}>
                        返回视觉画廊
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
              </div>
            </div>
          ) : null}

          {/* 故事书架一体双舞台切换器：剧情桥段 ↔ 视觉小说书架 */}
          {view === 'plot' || view === 'analyzed' ? (
            <div
              role="tablist"
              aria-label="故事书架模式切换"
              className="relative grid grid-cols-2 gap-1.5 p-1.5 rounded-2xl bg-white/[0.035] border border-white/[0.08] backdrop-blur-xl shadow-[0_8px_30px_rgba(0,0,0,0.28)]"
            >
              <div
                aria-hidden="true"
                className={`pointer-events-none absolute top-1.5 bottom-1.5 w-[calc(50%-0.5rem)] rounded-xl transition-transform duration-300 ease-out border ${
                  view === 'plot'
                    ? 'translate-x-0 bg-gradient-to-br from-[rgba(var(--accent-rgb),0.26)] via-[rgba(var(--accent-rgb),0.12)] to-white/[0.04] border-[rgba(var(--ink-rgb),0.48)] shadow-[0_6px_22px_rgba(var(--accent-rgb),0.18)]'
                    : 'translate-x-[calc(100%+0.375rem)] bg-gradient-to-br from-[rgba(245,196,105,0.22)] via-[rgba(245,196,105,0.09)] to-white/[0.04] border-[rgba(245,196,105,0.45)] shadow-[0_6px_22px_rgba(245,196,105,0.14)]'
                }`}
              />
              <button
                type="button"
                role="tab"
                aria-selected={view === 'plot'}
                onClick={() => switchView('plot')}
                className={`relative z-10 flex items-center justify-between px-2.5 py-2.5 gap-2 sm:px-4 sm:py-3.5 sm:gap-3 rounded-xl text-left transition-colors duration-200 cursor-pointer min-w-0 ${
                  view === 'plot' ? 'text-white' : 'text-[var(--text-dim)] hover:text-white/90'
                }`}
              >
                <div className="flex items-center gap-2 sm:gap-3 min-w-0">
                  <span
                    className={`w-8 h-8 sm:w-9 sm:h-9 rounded-xl flex items-center justify-center shrink-0 transition-all duration-300 ${
                      view === 'plot'
                        ? 'bg-[rgba(var(--accent-rgb),0.28)] text-[var(--ink)] scale-105'
                        : 'bg-white/[0.05] text-[var(--text-dim)]'
                    }`}
                  >
                    <Sparkles className="w-4 h-4" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-[13px] sm:text-sm font-bold tracking-tight flex items-center gap-1.5 sm:gap-2 min-w-0">
                      <span className="truncate">剧情桥段</span>
                      {tagsQuery.data?.pages[0]?.total ? (
                        <span className="rounded-full bg-black/30 px-1.5 sm:px-2 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--ink)] shrink-0">
                          {tagsQuery.data.pages[0].total}
                        </span>
                      ) : null}
                    </div>
                    <div className="hidden sm:block text-[11px] text-[var(--text-dim)] truncate">
                      按剧情标签筛选，直达对应高能片段
                    </div>
                  </div>
                </div>
                <ChevronRight
                  className={`w-4 h-4 shrink-0 transition-transform duration-300 hidden sm:block ${
                    view === 'plot' ? 'text-[var(--ink)] translate-x-0.5' : 'text-white/20'
                  }`}
                />
              </button>

              <button
                type="button"
                role="tab"
                aria-selected={view === 'analyzed'}
                onClick={() => switchView('analyzed')}
                className={`relative z-10 flex items-center justify-between px-2.5 py-2.5 gap-2 sm:px-4 sm:py-3.5 sm:gap-3 rounded-xl text-left transition-colors duration-200 cursor-pointer min-w-0 ${
                  view === 'analyzed' ? 'text-white' : 'text-[var(--text-dim)] hover:text-white/90'
                }`}
              >
                <div className="flex items-center gap-2 sm:gap-3 min-w-0">
                  <span
                    className={`w-8 h-8 sm:w-9 sm:h-9 rounded-xl flex items-center justify-center shrink-0 transition-all duration-300 ${
                      view === 'analyzed'
                        ? 'bg-[rgba(245,196,105,0.22)] text-[var(--gold)] scale-105'
                        : 'bg-white/[0.05] text-[var(--text-dim)]'
                    }`}
                  >
                    <BookOpen className="w-4 h-4" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-[13px] sm:text-sm font-bold tracking-tight flex items-center gap-1.5 sm:gap-2 min-w-0">
                      <span className="truncate">视觉小说书架</span>
                      {storyTotal > 0 ? (
                        <span className="rounded-full bg-black/30 px-1.5 sm:px-2 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--gold)] shrink-0">
                          {storyTotal} 本
                        </span>
                      ) : null}
                    </div>
                    <div className="hidden sm:block text-[11px] text-[var(--text-dim)] truncate">
                      完整改编成册的图文轻小说，沉浸翻阅
                    </div>
                  </div>
                </div>
                <ChevronRight
                  className={`w-4 h-4 shrink-0 transition-transform duration-300 hidden sm:block ${
                    view === 'analyzed' ? 'text-[var(--gold)] translate-x-0.5' : 'text-white/20'
                  }`}
                />
              </button>
            </div>
          ) : null}

          {/* Sub 1: AI 剧情桥段 */}
          {view === 'plot' && !(activePlotTagId > 0 || Boolean(activePlotTagName)) ? (
            <div className="space-y-3">
              <div className="relative">
                <Search className="w-4 h-4 text-[var(--text-faint)] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  aria-label="搜索桥段"
                  value={plotQ}
                  onChange={e => setPlotQ(e.target.value)}
                  placeholder="搜索全部桥段…"
                  className="w-full rounded-xl bg-[var(--card)] border border-[var(--stroke)] pl-10 pr-8 py-2 text-sm text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
                />
                {plotQ ? (
                  <button
                    type="button"
                    aria-label="清空桥段搜索"
                    onClick={() => setPlotQ('')}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-faint)] hover:text-white cursor-pointer"
                  >
                    <X className="w-4 h-4" />
                  </button>
                ) : null}
              </div>

              {!plotSearch ? (
                <PlotSortCapsulesBar
                  sort={plotSort}
                  onSelectSort={handleSelectPlotSort}
                  onShuffle={handleShufflePlotTags}
                  fetching={tagsQuery.isFetching}
                  canRandomOpen={plotTags.length > 1}
                  onRandomOpen={() => {
                    const pick = plotTags[Math.floor(Math.random() * plotTags.length)];
                    if (pick) openPlotTag(pick);
                  }}
                />
              ) : null}
            </div>
          ) : null}
          {view === 'plot' ? (
            activePlotTagId > 0 || Boolean(activePlotTagName) ? (() => {
              const matchedTag = plotTags.find((t) => t.id === activePlotTagId || (activePlotTagName && t.name === activePlotTagName));
              const rawTagName = plotTagDetail?.tag?.name || activePlotTagName || activeHeroOrigin?.name || matchedTag?.name || '剧情桥段';
              const heroName = activePlotActor ? `${rawTagName} · ${activePlotActor}` : rawTagName;
              const heroCount = plotTagDetail?.total ?? activeHeroOrigin?.count ?? matchedTag?.count ?? 0;
              const heroQuote =
                (activePlotActor ? plotTagDetail?.scenes?.[0]?.quote_text : '') ||
                activeHeroOrigin?.hookQuote ||
                plotTagDetail?.scenes?.[0]?.quote_text ||
                matchedTag?.hook_quote ||
                '';
              const actorFilteredCovers = [
                plotTagDetail?.scenes?.[0]?.thumb,
                plotTagDetail?.scenes?.[0]?.fanart,
                plotTagDetail?.items?.[0]?.fanart,
                plotTagDetail?.items?.[0]?.poster,
              ].filter((u): u is string => Boolean(u));
              const heroCovers = activePlotActor && actorFilteredCovers.length > 0
                ? actorFilteredCovers
                : activeHeroOrigin?.covers?.length
                  ? activeHeroOrigin.covers
                  : matchedTag
                    ? collectPlotTagArt(matchedTag)
                    : actorFilteredCovers;
              const spotlightScene = plotTagDetail?.scenes?.[0];

              return (
                <div className="space-y-6">
                  <PlotTagDetailHero
                    key={`hero-${activePlotTagId}-${activePlotTagName}`}
                    tagId={activePlotTagId}
                    name={heroName}
                    count={heroCount}
                    hookQuote={heroQuote}
                    covers={heroCovers}
                    origin={activeHeroOrigin}
                    spotlightScene={spotlightScene}
                    backLabel={activeHeroOrigin?.fromLabel || '全部桥段'}
                    onBack={closePlotTag}
                    onJumpSpotlight={(sc) => void jumpChapter(sc.metadata_id, sc.start_ms)}
                  />

                  <div key={`body-${activePlotTagId}-${activePlotTagName}`} className="space-y-6 plot-hero-rise">
                    {!plotTagDetail && activePlotActor && (
                      <div className="glass-card px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                        <div className="flex items-center gap-2 text-sm min-w-0">
                          <span className="shrink-0 text-[var(--text-dim)]">
                            {filmsQuery.isError ? '按演员筛选失败，' : '正在按演员筛选 '}
                          </span>
                          <span className="font-medium text-[var(--ink)] truncate">{activePlotActor}</span>
                        </div>
                        <GlassCapsule onClick={() => setActivePlotActor('')}>清除</GlassCapsule>
                      </div>
                    )}
                    {!plotTagDetail ? (
                      filmsQuery.isError ? (
                        <GlassCapsule onClick={() => void filmsQuery.refetch()}>影片读取失败，重试</GlassCapsule>
                      ) : (
                        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                          {Array.from({ length: 3 }).map((_, idx) => (
                            <div key={idx} className="glass-card overflow-hidden">
                              <div className="aspect-video glass-shimmer" />
                              <div className="p-3.5 space-y-2">
                                <div className="h-4 w-2/3 rounded glass-shimmer" />
                                <div className="h-3 w-full rounded glass-shimmer" />
                              </div>
                            </div>
                          ))}
                        </div>
                      )
                    ) : (
                      <>
                        {(plotTagDetail.top_actors && plotTagDetail.top_actors.length > 0) || activePlotActor ? (
                          <section className="space-y-3">
                            <div className="flex items-center justify-between gap-2">
                              <SectionHeader
                                title="常演该桥段的演员"
                                badge={plotTagDetail.top_actors?.length ? `${plotTagDetail.top_actors.length} 位` : undefined}
                              />
                              {activePlotActor ? (
                                <button
                                  type="button"
                                  onClick={() => setActivePlotActor('')}
                                  className="inline-flex items-center gap-1 rounded-full bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.4)] px-2.5 py-1 text-xs text-[var(--ink)] hover:brightness-110 cursor-pointer transition-all"
                                >
                                  <X className="w-3 h-3" />
                                  <span>清除「{activePlotActor}」</span>
                                </button>
                              ) : null}
                            </div>
                            <HorizontalScrollRail
                              expandable
                              expandLabel="展开全部"
                              collapseLabel="收起横排"
                              ariaLabel="常演该桥段的演员列表"
                              trackClassName="flex items-center gap-2.5 py-0.5"
                              wrapClassName="flex flex-wrap items-center gap-2.5"
                            >
                              <button
                                type="button"
                                onClick={() => setActivePlotActor('')}
                                className={`shrink-0 h-12 rounded-2xl px-4 text-xs font-medium border transition-all cursor-pointer ${
                                  !activePlotActor
                                    ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.55)] text-[var(--ink)] shadow-[0_4px_16px_rgba(var(--accent-rgb),0.18)]'
                                    : 'bg-white/[0.035] border-white/[0.08] text-[var(--text-dim)] hover:text-white hover:border-white/20'
                                }`}
                              >
                                全部演员
                              </button>
                              {(plotTagDetail.top_actors ?? []).map((act) => {
                                const isActive = activePlotActor === act.name;
                                return (
                                  <div
                                    key={`${act.actor_id}-${act.name}`}
                                    className={`group shrink-0 inline-flex items-center gap-2.5 h-12 rounded-2xl pl-2 pr-2.5 border transition-all ${
                                      isActive
                                        ? 'bg-gradient-to-r from-[rgba(var(--accent-rgb),0.22)] to-[rgba(var(--accent-rgb),0.08)] border-[rgba(var(--ink-rgb),0.55)] shadow-[0_4px_18px_rgba(var(--accent-rgb),0.2)]'
                                        : 'bg-white/[0.035] hover:bg-white/[0.065] border-white/[0.08] hover:border-white/20'
                                    }`}
                                  >
                                    <button
                                      type="button"
                                      onClick={() => setActivePlotActor(isActive ? '' : act.name)}
                                      className="inline-flex items-center gap-2.5 text-left cursor-pointer min-w-0"
                                    >
                                      <span
                                        className={`relative w-8 h-8 rounded-full overflow-hidden shrink-0 ring-1 transition-all ${
                                          isActive
                                            ? 'ring-[var(--ink)]'
                                            : 'ring-white/15 group-hover:ring-white/35'
                                        }`}
                                      >
                                        {firstArt(act.avatar) ? (
                                          <QueuedImage
                                            src={transport.resolveMediaUrl(act.avatar!)}
                                            alt={act.name}
                                            loading="lazy"
                                            onLoad={(e) => {
                                              if (e.currentTarget.naturalWidth === 0) rejectArt(act.avatar);
                                            }}
                                            onError={() => rejectArt(act.avatar)}
                                            className="w-full h-full object-cover object-top"
                                          />
                                        ) : (
                                          <span className="w-full h-full bg-white/10 flex items-center justify-center text-xs font-bold text-white/75">
                                            {act.name.slice(0, 1)}
                                          </span>
                                        )}
                                      </span>
                                      <span className="min-w-0 leading-tight">
                                        <span className={`block text-[12.5px] truncate max-w-[110px] ${isActive ? 'font-semibold text-[var(--ink)]' : 'font-medium text-white/90 group-hover:text-white'}`}>
                                          {act.name}
                                        </span>
                                        <span className="block text-[10.5px] text-[var(--text-faint)] tabular-nums mt-0.5">
                                          {act.count} 部作品
                                        </span>
                                      </span>
                                    </button>
                                    {act.actor_id > 0 ? (
                                      <button
                                        type="button"
                                        title={`进入 ${act.name} 主页`}
                                        aria-label={`进入 ${act.name} 主页`}
                                        onClick={() => navigate(`/actors/${act.actor_id}`)}
                                        className="w-6 h-6 rounded-full bg-white/[0.06] hover:bg-[var(--soft)] text-[var(--text-faint)] hover:text-[var(--ink)] flex items-center justify-center transition-colors cursor-pointer shrink-0"
                                      >
                                        <ArrowUpRight className="w-3.5 h-3.5" />
                                      </button>
                                    ) : null}
                                  </div>
                                );
                              })}
                            </HorizontalScrollRail>
                          </section>
                        ) : null}

                        {plotTagDetail.scenes && plotTagDetail.scenes.length > 0 ? (
                          <section>
                            <SectionHeader title="直达桥段片段" />
                            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                              {plotTagDetail.scenes.map((sc, i) => {
                                const isPinnedScene = Boolean(
                                  sc.is_pinned || (i === 0 && activePinMid > 0 && sc.metadata_id === activePinMid),
                                );
                                return (
                                  <div
                                    key={`${sc.metadata_id}-${sc.chapter_idx}-${i}`}
                                    onClick={() => void jumpChapter(sc.metadata_id, sc.start_ms)}
                                    className={`glass-card overflow-hidden cursor-pointer group transition-all ${
                                      isPinnedScene ? 'ring-1 ring-[rgba(var(--ink-rgb),0.55)] border-[rgba(var(--ink-rgb),0.45)]' : ''
                                    }`}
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
                                      {isPinnedScene ? (
                                        <span className="absolute top-2.5 left-3 px-2.5 py-0.5 rounded-full bg-black/65 backdrop-blur-md border border-[rgba(var(--ink-rgb),0.5)] text-[10px] font-semibold text-[var(--gold)] inline-flex items-center gap-1">
                                          <Sparkles className="w-3 h-3" /> 封面同款桥段
                                        </span>
                                      ) : null}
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
                                );
                              })}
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
                      </>
                    )}
                  </div>
                </div>
              );
            })() : tagsQuery.isLoading ? (
              <div className="py-10 text-center text-sm text-[var(--text-dim)]">正在读取桥段…</div>
            ) : tagsQuery.isError && !plotTags.length ? (
              <GlassCapsule onClick={() => void tagsQuery.refetch()}>读取失败，重试</GlassCapsule>
            ) : plotSearch && !plotTags.length ? (
              <GlassCapsule onClick={() => setPlotQ('')}>没有找到相关桥段，清空搜索</GlassCapsule>
            ) : plotTags.length === 0 ? (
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
                      前往视觉小说书架
                    </GlassCapsule>
                  )
                }
              />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                {plotTags.map((tag) => (
                  <div
                    key={tag.id}
                    onClick={(e) => openPlotTag(tag, e.currentTarget)}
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

          {view === 'analyzed' ? (
            <div key="stage-analyzed" className="plot-hero-rise">
              <AnalyzedFilmsPanel />
            </div>
          ) : null}

          {/* Sub 2: 视觉画廊 */}
          {view === 'gallery' ? (
            galleryStatusPending ? (
              <div className="glass-card rounded-2xl p-8 text-center text-xs text-[var(--text-dim)]" role="status">
                正在连接视觉画廊…
              </div>
            ) : useNewGallery ? (
              <VisualExplorer
                key={`${gallerySession}:${entry}:${effectiveIncognito ? 'priv' : 'std'}:${galleryDeepKey}`}
                session={gallerySession}
                entry={entry}
                restore={galleryRestore && !galleryDeepTerms.length && !galleryDeepMode}
                columns={Math.max(2, Math.min(6, Number(cloudPrefs.still_columns || 3)))}
                incognito={effectiveIncognito}
                initialView={
                  galleryDeepView === 'outfit' ||
                  galleryDeepView === 'look' ||
                  galleryDeepView === 'state' ||
                  galleryDeepView === 'scene' ||
                  galleryDeepView === 'action' ||
                  galleryDeepView === 'angle' ||
                  galleryDeepView === 'featured' ||
                  galleryDeepView === 'mine'
                    ? galleryDeepView
                    : undefined
                }
                initialResultView={galleryDeepMode}
                initialTerms={galleryDeepTerms.length > 0 ? galleryDeepTerms : undefined}
                initialLabel={galleryDeepLabel || undefined}
                onDetail={(metadataId) => navigate(`/item/${metadataId}`)}
                onActor={(actorId) => navigate(`/actors/${actorId}`)}
                onViewer={(viewerPhotos: GalleryPhoto[], index: number) =>
                  openLightbox(
                    viewerPhotos.map((p) => ({
                      url: p.url,
                      title: p.number,
                      subtitle: p.title,
                      metadataId: p.metadata_id,
                      galleryTerms: p.resolved_terms,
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
                onClearDeepLink={() => {
                  if (
                    !searchParams.has('gterms') &&
                    !searchParams.has('glabel') &&
                    !searchParams.has('gmode') &&
                    !searchParams.has('gv')
                  ) {
                    return;
                  }
                  const next = new URLSearchParams(searchParams);
                  next.delete('gterms');
                  next.delete('glabel');
                  next.delete('gmode');
                  next.delete('gv');
                  setSearchParams(next, { replace: true });
                }}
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
                                onLoad={(e) => {
                                  if (e.currentTarget.naturalWidth === 0) rejectArt(c);
                                }}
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
                                    const { askConfirm } = await import('@/components/ui/ConfirmDialog');
                                    if (!(await askConfirm({
                                      title: '删除自定义频道',
                                      message: `确定要删除视觉频道「${ch.name}」吗？删除后不会影响片库中的影片。`,
                                      confirmLabel: '确认删除',
                                      danger: true,
                                    }))) return;
                                    try {
                                      await deleteVisualChannel(ch.id);
                                      pushToast(`已删除视觉频道「${ch.name}」`, 'accent');
                                      void qc.invalidateQueries({ queryKey: ['visual-channels'] });
                                    } catch (err) {
                                      pushToast(err instanceof Error ? err.message : '删除频道失败，请稍后重试', 'danger');
                                    }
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
                        onLoad={(e) => {
                          if (e.currentTarget.naturalWidth === 0) rejectArt(s.url);
                        }}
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
                          onLoad={(e) => {
                            if (e.currentTarget.naturalWidth === 0) rejectArt(p.url);
                          }}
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
                          onLoad={(e) => {
                            if (e.currentTarget.naturalWidth === 0) rejectArt(p.live_clip);
                          }}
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
          {view === 'self_facet' ? <VirtualFacetsPanel /> : null}
          {view === 'creators' ? <CreatorDiscoverView isAdmin={isAdmin} /> : null}
          {view === 'dramas' ? (
            <EmptyGlassState
              title="短剧频道已独立收纳本地短剧"
              desc="已入库短剧的分季选集、在看追更与缺集搜索下载统一收口在短剧频道。"
              action={<PrimaryCta size="sm" onClick={() => navigate('/dramas')}>进入我的短剧</PrimaryCta>}
            />
          ) : null}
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
                  <img
                    src={transport.resolveMediaUrl(similarModal.source.url)}
                    alt=""
                    className="w-12 h-8 rounded object-cover"
                    onLoad={(e) => {
                      if (e.currentTarget.naturalWidth === 0) rejectArt(similarModal.source.url);
                    }}
                    onError={() => rejectArt(similarModal.source.url)}
                  />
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
                        <img
                          src={transport.resolveMediaUrl(it.url)}
                          alt=""
                          className="w-full aspect-video object-cover"
                          onLoad={(e) => {
                            if (e.currentTarget.naturalWidth === 0) rejectArt(it.url);
                          }}
                          onError={() => rejectArt(it.url)}
                        />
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
