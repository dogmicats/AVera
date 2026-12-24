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
  const activePlotActor = (searchParams.get('actor') || '').trim();
  const activePinMid = Number(searchParams.get('pin') || 0);
  const activePinChapter = Number(searchParams.get('chidx') || 0);
  const activeChannelId = Number(searchParams.get('ch') || 0);
  const classicGallery = searchParams.get('classic') === '1';
  const galleryDeepView = (searchParams.get('gv') || '').trim();
  const galleryDeepMode = searchParams.get('gmode') === 'actors' ? 'actors' : undefined;
  const galleryDeepTerms = useMemo(
    () =>
      (searchParams.get('gterms') || '')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    [searchParams],
  );
  const galleryDeepKey = `${galleryDeepView}:${galleryDeepMode || ''}:${galleryDeepTerms.join(',')}`;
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
  const [plotHeroOrigin, setPlotHeroOrigin] = useState<PlotHeroOrigin | null>(null);
  const setActivePlotTagId = (id: number, pinMid = 0, pinChapter = 0) => {
    const next = new URLSearchParams(searchParams);
    if (id > 0) {
      next.set('tag', String(id));
      if (pinMid > 0) next.set('pin', String(pinMid));
      else next.delete('pin');
      if (pinChapter > 0) next.set('chidx', String(pinChapter));
      else next.delete('chidx');
    } else {
      next.delete('tag');
      next.delete('pin');
      next.delete('chidx');
      next.delete('actor');
      setPlotHeroOrigin(null);
    }
    if (next.get('tab') !== 'plot' && id > 0) next.set('tab', 'plot');
    setSearchParams(next);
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
    view === 'gallery' && !groupKey && !classicGallery && activeChannelId === 0 && galleryConnected && Boolean(gallerySession);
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
    queryKey: ['visual-channels', authUser?.id ?? authUser?.user_id, groupKey],
    queryFn: () => fetchVisualChannels(groupKey || undefined),
    enabled: view === 'hub' || useClassicGallery,
  });

  const { data: channelPool = [], isError: channelError, isFetching: channelLoading, refetch: reloadChannel } = useQuery({
    queryKey: ['visual-channel-stills', authUser?.id ?? authUser?.user_id, activeChannelId, groupKey],
    queryFn: () => fetchVisualChannelStills(activeChannelId, groupKey || undefined),
    enabled: useClassicGallery && activeChannelId > 0,
  });

  const viewer = authUser?.id ?? authUser?.user_id;
  const effectivePlotSort: PlotTagSort = view === 'plot' ? plotSort : hubPlotMode;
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
    enabled: view === 'hub' || view === 'plot',
  });
  const plotTags = useMemo(() => tagsQuery.data?.pages.flatMap(p => p.items) ?? [], [tagsQuery.data]);
  const filmsQuery = useInfiniteQuery({
    queryKey: ['plot-tag-media-paged', viewer, activePlotTagId, activePinMid, activePinChapter, groupKey, activePlotActor],
    initialPageParam: 1,
    queryFn: ({ pageParam }) =>
      fetchPlotTagMedia(activePlotTagId, pageParam, {
        pinMid: activePinMid,
        pinChapter: activePinChapter,
        groupKey: groupKey || undefined,
        actor: activePlotActor || undefined,
      }),
    getNextPageParam: (p, pages) => p.items.length && pages.length * 40 < p.total ? pages.length + 1 : undefined,
    enabled: view === 'plot' && activePlotTagId > 0,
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
      navigate(activeHeroOrigin.fromPath);
      return;
    }
    setActivePlotTagId(0);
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
    enabled: view === 'hub' || view === 'clips',
  });

  const { data: virtualFacets = [] } = useQuery({
    queryKey: ['v1-virtual-facets', authUser?.id ?? authUser?.user_id],
    queryFn: fetchVirtualFacets,
    enabled: view === 'hub' && !transport.isDemoMode(),
  });

  const { data: storyBooksRes } = useQuery({
    queryKey: ['discover-story-bookshelf', authUser?.id ?? authUser?.user_id],
    queryFn: () => fetchAnalyzedFilmsV1({ story_only: true, limit: 24, include_counts: true }),
    enabled: (view === 'hub' || view === 'plot' || view === 'analyzed') && !transport.isDemoMode(),
    staleTime: 60_000,
  });

  const { data: hubDramaData } = useQuery({
    queryKey: ['discover-hub-dramas-local', authUser?.id ?? authUser?.user_id],
    queryFn: fetchLocalDramasV1,
    enabled: view === 'hub' && !transport.isDemoMode(),
    staleTime: 120_000,
    retry: false,
  });

  const { data: hubCreatorsRes } = useQuery({
    queryKey: ['discover-hub-creators', authUser?.id ?? authUser?.user_id],
    queryFn: () => fetchCreatorDiscoverV1({ mode: 'hot', scope: 'all', limit: 48, offset: 0 }),
    enabled: view === 'hub' && !transport.isDemoMode(),
    staleTime: 120_000,
    retry: false,
  });

  const hubDramas = useMemo(() => {
    type DramaCard = {
      key: string;
      title: string;
      following: boolean;
      poster_url: string;
      owned_count: number;
      episode_count: number;
      source_count: number;
      isLocal: boolean;
    };
    const out: DramaCard[] = [];
    const seen = new Set<string>();
    const pushDrama = (d: DramaCard) => {
      const k = d.title.trim().toLowerCase() || d.key;
      if (!k || seen.has(k)) return;
      seen.add(k);
      out.push(d);
    };
    for (const it of Array.isArray(hubDramaData?.items) ? hubDramaData.items : []) {
      pushDrama({
        key: String(it.key || ''),
        title: String(it.title || '').trim() || '未命名短剧',
        following: it.following === true,
        poster_url: String(it.poster_url || '').trim(),
        owned_count: Number(it.available || 0),
        episode_count: Number(it.total || it.available || 0),
        source_count: 1,
        isLocal: true,
      });
    }
    out.sort((a, b) => {
      const sa = (a.poster_url ? 10 : 0) + (a.following ? 5 : 0) + (a.owned_count > 0 ? 3 : 0);
      const sb = (b.poster_url ? 10 : 0) + (b.following ? 5 : 0) + (b.owned_count > 0 ? 3 : 0);
      return sb - sa;
    });
    return out.slice(0, 4);
  }, [hubDramaData]);

  // 严禁回退到通用演员表（避免男优与动画厂牌混入「热门创作者」）
  const hubCreators = useMemo(() => {
    type CreatorCard = {
      key: string;
      name: string;
      sub: string;
      pic: string;
      actorId: number;
    };
    const withPhoto: CreatorCard[] = [];
    const withoutPhoto: CreatorCard[] = [];
    const seen = new Set<string>();

    for (const c of (Array.isArray(hubCreatorsRes?.items) ? hubCreatorsRes.items : []) as CreatorDiscoverProfile[]) {
      const name = String(c.display_name || c.canonical_name || '').trim();
      const norm = name.toLowerCase();
      if (!name || seen.has(norm)) continue;
      seen.add(norm);
      const pic = firstArt(c.avatar_url, c.preview_images?.[0]) || '';
      const card: CreatorCard = {
        key: `disc-${c.canonical_key}`,
        name,
        sub: c.style_tags?.[0] || c.platform || (c.owned_count > 0 ? `已收 ${c.owned_count} 部` : ''),
        pic,
        actorId: c.creator_id && c.creator_id > 0 ? c.creator_id : 0,
      };
      if (pic) withPhoto.push(card);
      else withoutPhoto.push(card);
    }

    // 优先展示有实景照片的真实创作者；若不足 4 位则仅补真实创作者（绝不混普通演员）
    if (withPhoto.length >= 3) {
      return withPhoto.slice(0, 6);
    }
    return [...withPhoto, ...withoutPhoto].slice(0, 4);
  }, [hubCreatorsRes, failedArt]);

  const storyProgressMap = useMemo(
    () => readAllStoryProgress(getArtworkAccountScope(authUser)),
    [authUser],
  );
  const storyBooks = useMemo(() => {
    const raw = Array.isArray(storyBooksRes?.items) ? storyBooksRes.items : [];
    const normalized = raw
      .map((it) => normalizeShelfBook(it, true))
      .filter((b) => b.id > 0);
    // 默认把最近翻阅过的书自然提到前面
    return normalized.sort((a, b) => {
      const pa = storyProgressMap[a.id]?.updatedAt ?? 0;
      const pb = storyProgressMap[b.id]?.updatedAt ?? 0;
      if (pa !== pb) return pb - pa;
      return (b.storyUpdatedAt || b.updatedAt).localeCompare(a.storyUpdatedAt || a.updatedAt);
    });
  }, [storyBooksRes, storyProgressMap]);
  const storyTotal = Number(storyBooksRes?.story_total ?? storyBooksRes?.total ?? storyBooks.length ?? 0);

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
       * Layer 0：发现 · 影院画报式内容漫游（零胶囊堆砌 · 零宣传空卡 · 纯内容说话）
       * =================================================================== */}
      {view === 'hub' ? (
        <div className="space-y-11" data-testid="discover-editorial-hub">
          {/* 极简页头 + 零滚动全玩法直达条 */}
          <header className="space-y-3.5 pt-1">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div className="flex flex-wrap items-baseline gap-3">
                <h1 className="text-2xl md:text-[28px] font-bold text-white tracking-tight">发现</h1>
                <p className="text-xs text-[var(--text-dim)]">
                  凭画面、造型、剧情与书架，随手逛片库
                </p>
              </div>
            </div>

            <nav
              aria-label="发现玩法直达"
              className="flex items-center gap-2 overflow-x-auto pb-1 -mx-1 px-1 no-scrollbar"
            >
              {(
                [
                  {
                    key: 'gallery',
                    label: '视觉画廊 · 造型墙',
                    icon: <Layers className="w-3.5 h-3.5 text-[var(--ink)]" />,
                    onClick: () => switchView('gallery'),
                  },
                  {
                    key: 'plot',
                    label: '剧情桥段',
                    icon: <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" />,
                    onClick: () => switchView('plot'),
                  },
                  {
                    key: 'analyzed',
                    label: storyTotal > 0 ? `视觉小说书架 · ${storyTotal}` : '视觉小说书架',
                    icon: <BookOpen className="w-3.5 h-3.5 text-[var(--gold)]" />,
                    onClick: () => switchView('analyzed'),
                  },
                  {
                    key: 'swipe',
                    label: '全屏划卡盲盒',
                    icon: <Flame className="w-3.5 h-3.5 text-rose-400" />,
                    onClick: () => switchView('swipe'),
                  },
                  {
                    key: 'gacha',
                    label: '剧照墙',
                    icon: <ImageIcon className="w-3.5 h-3.5 text-sky-300" />,
                    onClick: () => switchView('gacha'),
                  },
                  {
                    key: 'clips',
                    label: clipPicks.length > 0 ? `高光瞬间 · ${clipPicks.length}` : '高光瞬间',
                    icon: <Clapperboard className="w-3.5 h-3.5 text-amber-300" />,
                    onClick: () => switchView('clips'),
                  },
                ] as const
              ).map((entryItem) => (
                <button
                  key={entryItem.key}
                  type="button"
                  onClick={entryItem.onClick}
                  className="shrink-0 inline-flex items-center gap-1.5 rounded-full bg-white/[0.045] hover:bg-white/[0.09] border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.45)] px-3.5 py-1.5 text-xs font-medium text-white/90 hover:text-white transition-all cursor-pointer"
                >
                  {entryItem.icon}
                  <span>{entryItem.label}</span>
                </button>
              ))}
            </nav>
          </header>

          {/* ===============================================================
           * 区块 1 · 首屏双核互动舞台（左右严格等高 · 不对称剧照拼版 + 全出血翻牌盲盒）
           * =============================================================== */}
          <section ref={chapter1Ref} className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch scroll-mt-24">
            {/* 左 8 列：凭画面心动（左 1 大主剧照 + 右 2x2 紧凑剧照，零文字遮脸、零黑洞留白） */}
            <div className="lg:col-span-8 flex flex-col gap-3">
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-base font-bold text-white tracking-tight">凭画面心动</h2>
                <div className="flex items-center gap-4 text-xs">
                  <button
                    type="button"
                    onClick={() => void refreshStills()}
                    className="inline-flex items-center gap-1.5 text-[var(--text-dim)] hover:text-white cursor-pointer transition-colors"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${gachaLoading ? 'animate-spin' : ''}`} />
                    换一墙
                  </button>
                  <button
                    type="button"
                    data-testid="discover-portal-gacha"
                    onClick={() => switchView('gacha')}
                    className="inline-flex items-center gap-0.5 text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    剧照墙 <ChevronRight className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              {!gachaLoading && !contactSheetStills.some(Boolean) && (gachaError || failedArt.size > 0) ? (
                <div className="h-[310px] sm:h-[340px] lg:h-[364px] rounded-2xl border border-white/[0.08] bg-white/[0.02] flex items-center justify-center">
                  <button
                    type="button"
                    className="text-sm text-[var(--ink)] hover:underline cursor-pointer"
                    onClick={() => void refreshStills()}
                  >
                    这批画面暂时打不开，点这里换一墙
                  </button>
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-12 gap-2.5 sm:h-[344px] lg:h-[364px] overflow-hidden">
                  {/* 主视觉大剧照（手机端 16:9 紧凑主图，桌面端左半幅全高） */}
                  {(() => {
                    const heroStill = contactSheetStills[0];
                    if (!heroStill) {
                      return (
                        <div
                          onClick={() => switchView('gacha')}
                          className="sm:col-span-6 aspect-[16/9] sm:aspect-auto sm:h-full min-h-0 rounded-2xl border border-white/[0.06] cursor-pointer"
                          style={{ background: 'linear-gradient(135deg, rgba(var(--accent-rgb), 0.16), rgba(18,15,24,0.94))' }}
                        />
                      );
                    }
                    return (
                      <div
                        key={`lead-${heroStill.url}`}
                        onClick={() => heroStill.metadata_id && navigate(`/item/${heroStill.metadata_id}`)}
                        className="group relative sm:col-span-6 aspect-[16/9] sm:aspect-auto sm:h-full min-h-0 rounded-2xl overflow-hidden bg-[#191620] cursor-pointer border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
                      >
                        <img
                          src={transport.resolveMediaUrl(heroStill.url)}
                          onLoad={(e) => {
                            const img = e.currentTarget;
                            if (
                              img.naturalWidth < 300 ||
                              img.naturalHeight < 170 ||
                              img.naturalHeight > img.naturalWidth * 1.12
                            ) {
                              rejectArt(heroStill.url);
                            }
                          }}
                          onError={() => rejectArt(heroStill.url)}
                          alt=""
                          className="absolute inset-0 w-full h-full object-cover object-[50%_20%] group-hover:scale-[1.04] transition-transform duration-500"
                        />
                        <div className="absolute top-2.5 right-2.5 z-10 flex gap-1.5 opacity-0 max-md:opacity-100 group-hover:opacity-100 transition-opacity">
                          <button
                            type="button"
                            title="找类似画面"
                            onClick={(e) => {
                              e.stopPropagation();
                              void openFindSimilar(heroStill);
                            }}
                            className="w-8 h-8 rounded-full bg-black/60 backdrop-blur-md text-white border border-white/20 flex items-center justify-center hover:bg-black/80 cursor-pointer"
                          >
                            <Search className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            title="收藏剧照"
                            onClick={async (e) => {
                              e.stopPropagation();
                              const curLiked = likedStillsMap[heroStill.url] ?? Boolean(heroStill.liked);
                              const nextLiked = !curLiked;
                              setLikedStillsMap((prev) => ({ ...prev, [heroStill.url]: nextLiked }));
                              try {
                                await toggleLikeStill(heroStill.url, heroStill.metadata_id, nextLiked);
                                pushToast(nextLiked ? '已收藏这张剧照 ♥' : '已取消剧照收藏', 'accent');
                              } catch {
                                setLikedStillsMap((prev) => ({ ...prev, [heroStill.url]: curLiked }));
                                pushToast('剧照收藏更新失败', 'danger');
                              }
                            }}
                            className="w-8 h-8 rounded-full bg-black/60 backdrop-blur-md text-white border border-white/20 flex items-center justify-center hover:bg-black/80 cursor-pointer"
                          >
                            <Heart className={`w-3.5 h-3.5 ${(likedStillsMap[heroStill.url] ?? Boolean(heroStill.liked)) ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                          </button>
                        </div>
                      </div>
                    );
                  })()}

                  {/* 手机端：1 行 4 格紧凑缩略剧照带（整区高度收进一屏）；桌面端：右半幅 2x2 剧照网格 */}
                  <div className="sm:col-span-6 grid grid-cols-4 sm:grid-cols-2 sm:grid-rows-2 gap-2 sm:gap-2.5 sm:h-full min-h-0 overflow-hidden">
                    {[1, 2, 3, 4].map((idx) => {
                      const s = contactSheetStills[idx];
                      if (!s) {
                        return (
                          <div
                            key={idx}
                            onClick={() => switchView('gacha')}
                            className="aspect-[4/3] sm:aspect-auto sm:h-full min-h-0 rounded-xl sm:rounded-2xl border border-white/[0.06] cursor-pointer"
                            style={{
                              background: `linear-gradient(135deg, rgba(var(--accent-rgb), ${0.1 + (idx % 3) * 0.04}), rgba(18,15,24,0.92))`,
                            }}
                          />
                        );
                      }
                      return (
                        <div
                          key={`${s.url}-${idx}`}
                          onClick={() => s.metadata_id && navigate(`/item/${s.metadata_id}`)}
                          className="group relative aspect-[4/3] sm:aspect-auto sm:h-full min-h-0 rounded-xl sm:rounded-2xl overflow-hidden bg-[#191620] cursor-pointer border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
                        >
                          <img
                            src={transport.resolveMediaUrl(s.url)}
                            onLoad={(e) => {
                              const img = e.currentTarget;
                              if (
                                img.naturalWidth < 300 ||
                                img.naturalHeight < 170 ||
                                img.naturalHeight > img.naturalWidth * 1.12
                              ) {
                                rejectArt(s.url);
                              }
                            }}
                            onError={() => rejectArt(s.url)}
                            alt=""
                            loading="lazy"
                            className="absolute inset-0 w-full h-full object-cover object-[50%_20%] group-hover:scale-[1.06] transition-transform duration-500"
                          />
                          <div className="absolute top-2 right-2 z-10 flex gap-1 opacity-0 max-md:opacity-100 group-hover:opacity-100 transition-opacity">
                            <button
                              type="button"
                              title="找类似画面"
                              onClick={(e) => {
                                e.stopPropagation();
                                void openFindSimilar(s);
                              }}
                              className="w-7 h-7 rounded-full bg-black/60 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                            >
                              <Search className="w-3 h-3" />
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
                              className="w-7 h-7 rounded-full bg-black/60 backdrop-blur-md text-white border border-white/20 flex items-center justify-center cursor-pointer"
                            >
                              <Heart className={`w-3 h-3 ${(likedStillsMap[s.url] ?? Boolean(s.liked)) ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            {/* 右 4 列：划卡盲盒（全出血立体翻牌 + 真实滑出微动效 + 极简圆形动作钮） */}
            <div className="lg:col-span-4 flex flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-base font-bold text-white tracking-tight">划卡盲盒</h2>
                <button
                  type="button"
                  data-testid="discover-portal-swipe"
                  onClick={() => switchView('swipe')}
                  className="inline-flex items-center gap-0.5 text-xs text-[var(--ink)] hover:underline cursor-pointer"
                >
                  全屏盲盒 <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>

              {swipeCard ? (
                <div className="relative h-[320px] sm:h-[344px] lg:h-[364px]">
                  {/* 底层下一张卡（微微探头，切卡时顺滑顶上） */}
                  {nextSwipeCard && nextSwipeCard.id !== swipeCard.id ? (
                    <div
                      className={`absolute inset-x-3 -top-2 bottom-2.5 rounded-2xl overflow-hidden border border-white/[0.09] bg-[#16131E] pointer-events-none transition-all duration-200 ${
                        hubSwipeAnim ? 'scale-[0.99] opacity-85 -translate-y-0.5' : 'scale-[0.95] opacity-55'
                      }`}
                    >
                      {nextSwipeArt ? (
                        <img
                          src={transport.resolveMediaUrl(nextSwipeArt)}
                          onError={() => rejectArt(nextSwipeArt)}
                          alt=""
                          className="w-full h-full object-cover object-[50%_18%] blur-[1.5px] opacity-60"
                        />
                      ) : null}
                    </div>
                  ) : null}

                  {/* 当前全出血翻牌卡 */}
                  <div
                    onClick={() => navigate(`/item/${swipeCard.id}`)}
                    className={`relative h-full rounded-2xl overflow-hidden border border-white/[0.14] hover:border-[rgba(var(--ink-rgb),0.55)] bg-[#14111B] cursor-pointer group shadow-[0_20px_50px_rgba(0,0,0,0.55)] transition-all duration-200 ease-out ${
                      hubSwipeAnim === 'left'
                        ? '-translate-x-10 -rotate-3 opacity-0'
                        : hubSwipeAnim === 'right'
                          ? 'translate-x-10 rotate-3 opacity-0'
                          : hubSwipeAnim === 'up'
                            ? '-translate-y-6 scale-95 opacity-0'
                            : 'translate-x-0 rotate-0 opacity-100'
                    }`}
                  >
                    {swipeArt ? (
                      <img
                        key={swipeCard.id}
                        src={transport.resolveMediaUrl(swipeArt)}
                        onError={() => rejectArt(swipeArt)}
                        alt={swipeCard.title}
                        className="absolute inset-0 w-full h-full object-cover object-[50%_18%] group-hover:scale-[1.03] transition-transform duration-500"
                      />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-2xl font-bold font-mono text-white/25">
                        {swipeCard.number}
                      </div>
                    )}
                    <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/95 via-black/35 to-transparent" />
                    <div className="absolute top-3 left-3">
                      <MarkBadges marks={swipeCard.marks} hasChapters={swipeCard.has_chapters} size="xs" />
                    </div>

                    {/* 底部片名与 3 枚极简圆形操作钮 */}
                    <div className="absolute bottom-3.5 inset-x-4 space-y-3">
                      <div className="space-y-0.5">
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <span className="font-mono font-bold text-[var(--ink)]">{swipeCard.number}</span>
                          <span className="text-white/70 truncate">
                            {(swipeCard.actors || []).slice(0, 2).join(' · ')}
                          </span>
                        </div>
                        <div className="text-sm font-bold text-white line-clamp-1 pill-shadow-text">
                          {swipeCard.title}
                        </div>
                      </div>

                      <div className="flex items-center justify-center gap-4 pt-0.5">
                        <button
                          type="button"
                          title="跳过 · 换一张"
                          aria-label="换一张"
                          data-testid="discover-mini-swipe-skip"
                          onClick={(e) => {
                            e.stopPropagation();
                            triggerHubSwipe('left');
                          }}
                          className="w-10 h-10 rounded-full bg-black/55 hover:bg-white/15 backdrop-blur-md border border-white/20 text-white/90 flex items-center justify-center cursor-pointer transition-all hover:scale-105 active:scale-95"
                        >
                          <X className="w-4 h-4" />
                        </button>
                        <button
                          type="button"
                          title="加入今晚候选"
                          aria-label="今晚候选"
                          disabled={!tonight.available}
                          onClick={(e) => {
                            e.stopPropagation();
                            triggerHubSwipe('up', () => {
                              tonight.add(swipeCard.id);
                            });
                          }}
                          className="w-10 h-10 rounded-full bg-black/55 hover:bg-white/15 backdrop-blur-md border border-white/20 text-[var(--ink)] disabled:opacity-40 flex items-center justify-center cursor-pointer transition-all hover:scale-105 active:scale-95"
                        >
                          <TonightIcon className="w-4 h-4" />
                        </button>
                        <button
                          type="button"
                          title="收藏这部作品"
                          aria-label="收藏"
                          onClick={(e) => {
                            e.stopPropagation();
                            const target = swipeCard;
                            triggerHubSwipe('right', () => {
                              void toggleFavorite(target.id, true).then(() => {
                                pushToast(`${target.number} 已收藏 ♥`, 'accent');
                              });
                            });
                          }}
                          className="w-11 h-11 rounded-full bg-[var(--accent)] hover:brightness-110 text-[var(--on-accent)] shadow-lg flex items-center justify-center cursor-pointer transition-all hover:scale-105 active:scale-95"
                        >
                          <Heart className="w-4 h-4 fill-current" />
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="h-[320px] sm:h-[344px] lg:h-[364px] rounded-2xl border border-white/[0.08] bg-white/[0.02] flex flex-col items-center justify-center text-center p-6 space-y-2">
                  <Flame className="w-6 h-6 text-[var(--ink)] opacity-60" />
                  <div className="text-xs text-[var(--text-dim)]">接入影片后即可在这里随手翻牌盲选</div>
                </div>
              )}
            </div>
          </section>

          {/* ===============================================================
           * 区块 2 · 剧情桥段（无模型且无历史成果时：成员自动收起不占位，管理员一步直达 AI 配置）
           * =============================================================== */}
          {plotTags.length > 0 || !plotModelMissing || canConfigureAi ? (
          <section ref={chapter2Ref} className="space-y-4 scroll-mt-24" data-testid="discover-portal-plot">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-baseline gap-5">
                <h2 className="text-base font-bold text-white tracking-tight">剧情桥段</h2>
                {plotTags.length > 0 ? (
                  <div className="flex items-center gap-3.5 text-xs">
                    <button
                      type="button"
                      onClick={() => {
                        if (hubPlotMode === 'discover') handleShufflePlotTags();
                        else {
                          setHubPlotMode('discover');
                          setPlotSort('discover');
                        }
                      }}
                      className={`cursor-pointer transition-colors ${
                        hubPlotMode === 'discover' ? 'text-white font-semibold' : 'text-[var(--text-dim)] hover:text-white/85'
                      }`}
                    >
                      惊喜发现
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        if (hubPlotMode === 'hidden') handleShufflePlotTags();
                        else {
                          setHubPlotMode('hidden');
                          setPlotSort('hidden');
                        }
                      }}
                      className={`cursor-pointer transition-colors ${
                        hubPlotMode === 'hidden' ? 'text-white font-semibold' : 'text-[var(--text-dim)] hover:text-white/85'
                      }`}
                    >
                      小众宝藏
                    </button>
                  </div>
                ) : null}
              </div>

              <div className="flex items-center gap-4 text-xs">
                {plotTags.length > 0 ? (
                  <button
                    type="button"
                    onClick={handleShufflePlotTags}
                    className="inline-flex items-center gap-1 text-[var(--text-dim)] hover:text-white cursor-pointer transition-colors"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${tagsQuery.isFetching ? 'animate-spin' : ''}`} />
                    换一批
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => (plotTags.length === 0 && plotModelMissing && canConfigureAi ? navigate('/admin?tab=ai') : switchView('plot'))}
                  className="inline-flex items-center gap-0.5 text-[var(--ink)] hover:underline cursor-pointer"
                >
                  {plotTags.length > 0
                    ? `全部 ${tagsQuery.data?.pages[0]?.total ?? plotTags.length} 个`
                    : plotModelMissing && canConfigureAi
                      ? '去配置 AI 模型'
                      : '查看剧情桥段'}
                  <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            {plotTags.length > 0 ? (
              <div className="flex overflow-x-auto snap-x snap-mandatory gap-3 pb-1 -mx-1 px-1 sm:mx-0 sm:px-0 sm:pb-0 sm:grid sm:grid-cols-2 lg:grid-cols-4 sm:gap-4 no-scrollbar">
                {plotTags.slice(0, 4).map((tag) => (
                  <div
                    key={tag.id}
                    onClick={(e) => openPlotTag(tag, e.currentTarget)}
                    className="group relative w-[76vw] max-w-[290px] shrink-0 snap-start sm:w-auto sm:max-w-none aspect-[16/10] rounded-2xl overflow-hidden border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-all bg-[var(--card)]"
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
                    <div className="absolute bottom-3 inset-x-3.5 space-y-0.5">
                      <div className="flex items-center justify-between gap-2 text-sm">
                        <span className="font-bold text-white truncate"># {tag.name}</span>
                        <span className="text-xs text-[var(--ink)] tabular-nums shrink-0">{tag.count || 0} 部</span>
                      </div>
                      {tag.hook_quote ? (
                        <p className="text-[11px] text-[var(--gold)] line-clamp-1">{tag.hook_quote}</p>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div
                onClick={() => (plotModelMissing && canConfigureAi ? navigate('/admin?tab=ai') : switchView('plot'))}
                className="rounded-2xl border border-white/[0.08] bg-white/[0.02] px-5 py-6 flex items-center justify-between gap-4 cursor-pointer hover:border-[rgba(var(--ink-rgb),0.45)] transition-colors"
              >
                <div className="space-y-0.5">
                  <div className="text-sm font-semibold text-white">
                    {plotModelMissing ? '配置 AI 模型后开启剧情桥段' : '还没有沉淀剧情桥段'}
                  </div>
                  <p className="text-xs text-[var(--text-dim)]">
                    在影片详情页拆解章节后，这里会自动生长出带封面剧照和台词金句的桥段入口
                  </p>
                </div>
                <ChevronRight className="w-4 h-4 text-[var(--ink)] shrink-0" />
              </div>
            )}
          </section>
          ) : null}

          {/* ===============================================================
           * 区块 3 · 视觉画廊特色大卡 + 暗金书腰故事书架 + 高光瞬间
           * =============================================================== */}
          <section className="space-y-10">
            {/* 3A · 视觉画廊：不规则杂志感氛围拼图大卡（与首页海报行彻底拉开差距） */}
            <div
              data-testid="discover-portal-gallery"
              className="rounded-2xl border border-white/[0.08] bg-gradient-to-br from-[#191322]/90 via-[#13101B]/95 to-[#100D16] p-5 space-y-4"
            >
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-baseline gap-2.5 min-w-0">
                  <h2 className="text-base font-bold text-white tracking-tight shrink-0 whitespace-nowrap">视觉画廊</h2>
                  <span className="hidden sm:inline text-xs text-[var(--text-faint)] truncate">
                    按穿搭、外观、状态与场景逛造型墙与剧照
                    {visualChannels.length > 0 ? ` · ${visualChannels.length} 个主题` : ''}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => switchView('gallery')}
                  className="inline-flex items-center gap-0.5 text-xs text-[var(--ink)] hover:underline cursor-pointer shrink-0 whitespace-nowrap"
                >
                  进入画廊 <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>

              {visualChannels.length > 0 ? (
                <div
                  className={`grid grid-cols-1 gap-3 overflow-hidden ${
                    visualChannels.length === 1
                      ? 'lg:grid-cols-1 lg:h-[220px]'
                      : 'lg:grid-cols-12 lg:h-[268px]'
                  }`}
                >
                  {/* 左主氛围大图 */}
                  {(() => {
                    const leadCh = visualChannels[0];
                    const leadArt = firstArt(...(leadCh.covers || []), leadCh.cover, contactSheetStills[1]?.url);
                    return (
                      <div
                        onClick={() => switchView('gallery')}
                        className={`group relative aspect-[16/10] lg:aspect-auto lg:h-full min-h-0 rounded-xl overflow-hidden border border-white/[0.09] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer bg-[#16131E] transition-all ${
                          visualChannels.length === 1 ? '' : 'lg:col-span-5'
                        }`}
                      >
                        {leadArt ? (
                          <img
                            src={transport.resolveMediaUrl(leadArt)}
                            onError={() => rejectArt(leadArt)}
                            alt={leadCh.name}
                            loading="lazy"
                            className="absolute inset-0 w-full h-full object-cover object-[50%_20%] group-hover:scale-105 transition-transform duration-500"
                          />
                        ) : (
                          <div
                            className="absolute inset-0"
                            style={{
                              background: `linear-gradient(135deg, ${leadCh.color_hint || 'rgba(var(--accent-rgb),0.36)'}55, #14111B)`,
                            }}
                          />
                        )}
                        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/90 via-black/25 to-transparent" />
                        <div className="absolute bottom-3.5 inset-x-4 flex items-baseline justify-between gap-2">
                          <span className="text-base font-bold text-white truncate pill-shadow-text">
                            {leadCh.name}
                          </span>
                          {leadCh.count ? (
                            <span className="text-xs text-[var(--ink)] tabular-nums shrink-0">{leadCh.count} 帧</span>
                          ) : null}
                        </div>
                      </div>
                    );
                  })()}

                  {/* 右 7 列：氛围主题拼格（根据频道数量自适应 1~4 格） */}
                  {visualChannels.length > 1 ? (
                    <div
                      className={`lg:col-span-7 grid gap-3 lg:h-full min-h-0 overflow-hidden ${
                        visualChannels.length === 2
                          ? 'grid-cols-1 grid-rows-1'
                          : visualChannels.length === 3
                            ? 'grid-cols-2 grid-rows-1'
                            : 'grid-cols-2 grid-rows-2'
                      }`}
                    >
                      {visualChannels.slice(1, 5).map((ch, idx) => {
                        const art = firstArt(...(ch.covers || []), ch.cover, contactSheetStills[(idx + 2) % 6]?.url);
                        return (
                          <div
                            key={ch.id}
                            onClick={() => switchView('gallery')}
                            className="group relative aspect-[16/10] lg:aspect-auto lg:h-full min-h-0 rounded-xl overflow-hidden border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer transition-all bg-[#16131E]"
                          >
                            {art ? (
                              <img
                                src={transport.resolveMediaUrl(art)}
                                onError={() => rejectArt(art)}
                                alt={ch.name}
                                loading="lazy"
                                className="absolute inset-0 w-full h-full object-cover object-[50%_20%] group-hover:scale-105 transition-transform duration-500"
                              />
                            ) : (
                              <div
                                className="absolute inset-0"
                                style={{
                                  background: `linear-gradient(135deg, ${ch.color_hint || 'rgba(var(--accent-rgb),0.32)'}55, #14111B)`,
                                }}
                              />
                            )}
                            <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/88 via-black/25 to-transparent" />
                            <div className="absolute bottom-2.5 inset-x-3 flex items-center justify-between gap-2">
                              <span className="text-xs sm:text-[13px] font-semibold text-white truncate pill-shadow-text">
                                {ch.name}
                              </span>
                              {ch.count ? (
                                <span className="text-[10px] text-white/65 tabular-nums shrink-0">{ch.count}</span>
                              ) : null}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              ) : (
                <div
                  onClick={() => switchView('gallery')}
                  className="rounded-xl border border-white/[0.06] bg-white/[0.015] px-5 py-5 flex items-center justify-between gap-4 cursor-pointer hover:border-[rgba(var(--ink-rgb),0.45)] transition-colors"
                >
                  <div className="text-xs text-[var(--text-dim)]">
                    按场景、穿搭与画面光影逛剧照，也可以一句话自建专属主题频道
                  </div>
                  <span className="text-xs text-[var(--ink)] shrink-0">打开视觉画廊 →</span>
                </div>
              )}
            </div>

            {/* 3B · 故事书架：4 列大间距暗金书腰精装画廊（与完整书房视觉完全统一） */}
            {storyBooks.length > 0 ? (
              <div className="space-y-5" data-testid="discover-story-bookshelf">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-baseline gap-2.5">
                    <h2 className="text-base font-bold text-white tracking-tight">故事书架</h2>
                    <span className="text-xs text-[var(--text-faint)] tabular-nums">
                      已成书 {storyTotal} 卷 · 暗金腰封精装
                    </span>
                  </div>
                  <div className="flex items-center gap-4 text-xs">
                    {storyBooks.length > 4 ? (
                      <button
                        type="button"
                        onClick={() => setHubStoryOffset((o) => (o + 4) % storyBooks.length)}
                        className="inline-flex items-center gap-1 text-[var(--text-dim)] hover:text-white cursor-pointer transition-colors"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                        换一排
                      </button>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => switchView('analyzed')}
                      className="inline-flex items-center gap-0.5 text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      进入书架 <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-2 lg:grid-cols-4 gap-x-4 sm:gap-x-8 lg:gap-x-9 gap-y-7 sm:gap-y-8">
                  {Array.from({ length: Math.min(4, storyBooks.length) }).map((_, i) => {
                    const book = storyBooks[(hubStoryOffset + i) % storyBooks.length];
                    const prog = storyProgressMap[book.id];
                    return (
                      <ObiBookCard
                        key={`${book.canonicalKey}-${i}`}
                        book={book}
                        progress={prog}
                        failedCovers={failedArt}
                        onCoverError={rejectArt}
                        onOpenStory={(b) => {
                          const chQuery = prog && prog.chapterIdx > 0 ? `?ch=${prog.chapterIdx + 1}` : '';
                          navigate(`/story/${b.id}${chQuery}`);
                        }}
                        onOpenDetail={(b) => navigate(`/item/${b.id}`)}
                        compact
                      />
                    );
                  })}
                </div>
              </div>
            ) : null}

            {/* 3C · 高光瞬间（仅在已有收藏高光时自然出现，点一下直接跳秒播放） */}
            {clipPicks.length > 0 ? (
              <div className="space-y-3.5" data-testid="discover-portal-clips">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-baseline gap-2.5">
                    <h2 className="text-base font-bold text-white tracking-tight">高光瞬间</h2>
                    <span className="text-xs text-[var(--text-faint)] tabular-nums">{clipPicks.length} 段收藏</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => switchView('clips')}
                    className="inline-flex items-center gap-0.5 text-xs text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    全部高光 <ChevronRight className="w-3.5 h-3.5" />
                  </button>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3.5">
                  {clipPicks.slice(0, 4).map((c, idx) => {
                    const clipThumb = firstArt(c.url);
                    return (
                      <div
                        key={`${c.metadata_id}-${c.ms}-${idx}`}
                        onClick={() => {
                          if (!c.metadata_id) return;
                          if (!c.file_key || c.version_status === 'offline') {
                            navigate(`/item/${c.metadata_id}`);
                            return;
                          }
                          void replay(c.metadata_id, 'pick', 0, c.file_key, c.ms ?? c.t * 1000);
                        }}
                        className="group relative aspect-video rounded-2xl overflow-hidden border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer bg-[#16131E]"
                      >
                        {clipThumb ? (
                          <img
                            src={transport.resolveMediaUrl(clipThumb)}
                            onError={() => rejectArt(clipThumb)}
                            alt=""
                            loading="lazy"
                            className="absolute inset-0 w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                          />
                        ) : (
                          <div className="absolute inset-0 bg-gradient-to-br from-[rgba(var(--accent-rgb),0.22)] via-[#1A1524] to-[#110E18] flex items-center justify-center">
                            <span className="w-10 h-10 rounded-full bg-white/[0.08] border border-white/15 flex items-center justify-center text-white/75 group-hover:scale-110 transition-transform">
                              <Play className="w-4 h-4 fill-current ml-0.5" />
                            </span>
                          </div>
                        )}
                        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/88 via-transparent to-transparent" />
                        <div className="absolute bottom-2 inset-x-2.5 flex items-center justify-between gap-2 text-[11px]">
                          <span className="inline-flex items-center gap-1 font-mono font-bold text-[var(--ink)] tabular-nums">
                            <Play className="w-3 h-3 fill-current" />
                            {formatMs(c.ms)}
                          </span>
                          <span className="font-mono text-white/85 truncate">{c.number}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : null}
          </section>

          {/* ===============================================================
           * 区块 4 · 热门短剧 & 热门创作者（真实内容双栏橱窗，彻底消灭空紫盒子）
           * =============================================================== */}
          <section ref={chapter3Ref} className="space-y-6 scroll-mt-24" data-testid="discover-tools-dock">
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              {/* 左栏：本地短剧橱窗 */}
              <div
                data-testid="discover-portal-dramas"
                className="rounded-2xl border border-white/[0.08] bg-white/[0.02] p-5 flex flex-col justify-between gap-4"
              >
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-base font-bold text-white tracking-tight">我的短剧</h2>
                  <div className="flex items-center gap-4 text-xs">
                    <button
                      type="button"
                      onClick={() => navigate('/dramas?tab=updates')}
                      className="text-[var(--text-dim)] hover:text-white cursor-pointer transition-colors"
                    >
                      在看追更
                    </button>
                    <button
                      type="button"
                      onClick={() => navigate('/dramas')}
                      className="inline-flex items-center gap-0.5 text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      进入短剧 <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>

                {hubDramas.length > 0 ? (
                  <div className="grid grid-cols-2 gap-3">
                    {hubDramas.map((d) => {
                      const dramaArt = firstArt(d.poster_url);
                      return (
                        <div
                          key={`loc-${d.key}`}
                          onClick={() =>
                            d.key
                              ? navigate(`/dramas/${encodeURIComponent(d.key)}`)
                              : navigate('/dramas')
                          }
                          className="group relative aspect-[16/10] rounded-xl overflow-hidden border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer bg-[#171320] transition-all"
                        >
                          {dramaArt ? (
                            <img
                              src={transport.resolveMediaUrl(dramaArt)}
                              onError={() => rejectArt(dramaArt)}
                              alt={d.title}
                              loading="lazy"
                              className="absolute inset-0 w-full h-full object-cover object-[50%_20%] group-hover:scale-105 transition-transform duration-500"
                            />
                          ) : (
                            <div className="absolute inset-0 bg-gradient-to-br from-[rgba(var(--accent-rgb),0.22)] via-[#1A1525] to-[#120F1A]" />
                          )}
                          <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/92 via-black/35 to-transparent" />
                          <div className="absolute bottom-2.5 inset-x-3 space-y-0.5">
                            <div className="text-xs font-bold text-white line-clamp-1 pill-shadow-text">{d.title}</div>
                            <div className="text-[10px] text-white/65 tabular-nums flex items-center gap-2">
                              {d.following ? <span className="text-[var(--ink)]">在看</span> : null}
                              {d.owned_count > 0 ? (
                                <span>已收 {d.owned_count} 集</span>
                              ) : d.episode_count > 0 ? (
                                <span>共 {d.episode_count} 集</span>
                              ) : null}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div
                    onClick={() => navigate('/dramas')}
                    className="flex-1 min-h-[140px] rounded-xl border border-white/[0.06] bg-white/[0.015] p-5 flex items-center justify-between gap-4 cursor-pointer hover:border-[rgba(var(--ink-rgb),0.45)] transition-colors"
                  >
                    <div className="space-y-1">
                      <div className="text-sm font-semibold text-white">管理本地短剧、续播与搜补集</div>
                      <p className="text-xs text-[var(--text-dim)]">入库扫描后自动分季分集，支持缺集检索与推送下载</p>
                    </div>
                    <ChevronRight className="w-4 h-4 text-[var(--ink)] shrink-0" />
                  </div>
                )}
              </div>

              {/* 右栏：热门国产/网黄真实橱窗 */}
              <div className="rounded-2xl border border-white/[0.08] bg-white/[0.02] p-5 flex flex-col justify-between gap-4">
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-base font-bold text-white tracking-tight">热门国产/网黄</h2>
                  <button
                    type="button"
                    onClick={() => navigate('/influencers?tab=hot')}
                    className="inline-flex items-center gap-0.5 text-xs text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    进入国产/网黄 <ChevronRight className="w-3.5 h-3.5" />
                  </button>
                </div>

                {hubCreators.length > 0 ? (
                  <div
                    className={`grid gap-3 ${
                      hubCreators.length <= 2
                        ? 'grid-cols-2'
                        : hubCreators.length === 4
                          ? 'grid-cols-2'
                          : 'grid-cols-2 sm:grid-cols-3'
                    }`}
                  >
                    {hubCreators.map((c) => {
                      const pic = firstArt(c.pic);
                      return (
                        <div
                          key={c.key}
                          onClick={() =>
                            c.actorId > 0
                              ? navigate(`/actors/${c.actorId}`)
                              : navigate('/influencers?tab=hot')
                          }
                          className="group relative aspect-[4/3] rounded-xl overflow-hidden border border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.55)] cursor-pointer bg-[#171320] transition-all"
                        >
                          {pic ? (
                            <img
                              src={transport.resolveMediaUrl(pic)}
                              onError={() => rejectArt(pic)}
                              alt={c.name}
                              loading="lazy"
                              className="absolute inset-0 w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                            />
                          ) : (
                            <div className="absolute inset-0 bg-gradient-to-br from-rose-500/20 via-[#1B1528] to-[#120F1A] flex items-center justify-center">
                              <span className="text-xl font-bold text-white/25">
                                {c.name.slice(0, 1)}
                              </span>
                            </div>
                          )}
                          <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/92 via-black/30 to-transparent" />
                          <div className="absolute bottom-2 inset-x-2.5 space-y-0.5">
                            <div className="text-xs font-bold text-white truncate pill-shadow-text">
                              {c.name}
                            </div>
                            <div className="text-[10px] text-white/65 truncate">{c.sub}</div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div
                    onClick={() => navigate('/influencers?tab=hot')}
                    className="flex-1 min-h-[140px] rounded-xl border border-white/[0.06] bg-white/[0.015] p-5 flex items-center justify-between gap-4 cursor-pointer hover:border-[rgba(var(--ink-rgb),0.45)] transition-colors"
                  >
                    <div className="space-y-1">
                      <div className="text-sm font-semibold text-white">逛逛热门国产/网黄</div>
                      <p className="text-xs text-[var(--text-dim)]">支持一键搜源、关注追新与直达本地作品</p>
                    </div>
                    <ChevronRight className="w-4 h-4 text-[var(--ink)] shrink-0" />
                  </div>
                )}
              </div>
            </div>

            {/* 页底极简细分割线轻链接（零胶囊底座、不重复摆「已拆解影片」） */}
            <footer className="border-t border-white/[0.07] pt-5 flex flex-wrap items-center justify-between gap-3 text-xs text-[var(--text-dim)]">
              <span>更多片库索引</span>
              <div className="flex flex-wrap items-center gap-5">
                <button
                  type="button"
                  onClick={() => switchView('prefix')}
                  className="hover:text-white cursor-pointer transition-colors"
                >
                  番号前缀字典
                  {topPrefixes.length > 0 ? (
                    <span className="ml-1.5 text-[10px] text-[var(--text-faint)] font-mono">
                      {topPrefixes.slice(0, 2).map((p) => p.prefix).join('/')}
                    </span>
                  ) : null}
                </button>
                <button
                  type="button"
                  onClick={() => switchView('self_facet')}
                  className="hover:text-white cursor-pointer transition-colors"
                >
                  自建虚拟分类
                  {virtualFacets.length > 0 ? (
                    <span className="ml-1 text-[10px] text-[var(--text-faint)] tabular-nums">({virtualFacets.length})</span>
                  ) : null}
                </button>
                {storyBooks.length === 0 ? (
                  <button
                    type="button"
                    onClick={() => switchView('analyzed')}
                    className="hover:text-white cursor-pointer transition-colors"
                  >
                    故事书架
                  </button>
                ) : null}
                {clipPicks.length === 0 ? (
                  <button
                    type="button"
                    onClick={() => switchView('clips')}
                    className="hover:text-white cursor-pointer transition-colors"
                  >
                    高光瞬间
                  </button>
                ) : null}
              </div>
            </footer>
          </section>
        </div>
      ) : (
        /* ===================================================================
         * Layer 1：聚焦子视图（极简返回导航 + 当页专属操作，零多余胶囊）
         * =================================================================== */
        <div className="space-y-6" data-testid={`discover-subview-${view}`}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              {view !== 'gallery' && view !== 'plot' && view !== 'analyzed' ? (
                <GlassCapsule size="sm" onClick={() => switchView('hub')}>
                  <ArrowLeft className="w-3.5 h-3.5" /> 返回发现
                </GlassCapsule>
              ) : null}
              <h1
                className={
                  view === 'gallery' || view === 'plot' || view === 'analyzed'
                    ? 'text-2xl md:text-[26px] font-bold text-white tracking-tight'
                    : 'text-xl font-bold text-white tracking-tight'
                }
              >
                {VIEW_TITLES[view]}
              </h1>
              {groupKey && (view === 'plot' || view === 'gallery') ? (
                <button
                  type="button"
                  onClick={clearGroupScope}
                  title="点击清除分组范围，切回全库视角"
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)] hover:brightness-110 cursor-pointer"
                >
                  <span>分组：{activeGroup ? `${activeGroup.icon || ''} ${activeGroup.name}`.trim() : groupKey}</span>
                  <X className="w-3 h-3" />
                </button>
              ) : null}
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
              {view === 'plot' || view === 'analyzed' ? null : null}
            </div>
          </div>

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
                className={`relative z-10 flex items-center justify-between gap-2.5 px-4 py-3 rounded-xl text-left transition-colors duration-200 cursor-pointer ${
                  view === 'plot' ? 'text-white' : 'text-[var(--text-dim)] hover:text-white/90'
                }`}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <span
                    className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 transition-all duration-300 ${
                      view === 'plot'
                        ? 'bg-[rgba(var(--accent-rgb),0.28)] text-[var(--ink)] scale-105'
                        : 'bg-white/[0.05] text-[var(--text-dim)]'
                    }`}
                  >
                    <Sparkles className="w-4 h-4" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-sm font-bold tracking-tight flex items-center gap-2">
                      <span>剧情桥段</span>
                      {tagsQuery.data?.pages[0]?.total ? (
                        <span className="rounded-full bg-black/30 px-2 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--ink)]">
                          {tagsQuery.data.pages[0].total}
                        </span>
                      ) : null}
                    </div>
                    <div className="text-[11px] text-[var(--text-dim)] truncate">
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
                className={`relative z-10 flex items-center justify-between gap-2.5 px-4 py-3 rounded-xl text-left transition-colors duration-200 cursor-pointer ${
                  view === 'analyzed' ? 'text-white' : 'text-[var(--text-dim)] hover:text-white/90'
                }`}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <span
                    className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 transition-all duration-300 ${
                      view === 'analyzed'
                        ? 'bg-[rgba(245,196,105,0.22)] text-[var(--gold)] scale-105'
                        : 'bg-white/[0.05] text-[var(--text-dim)]'
                    }`}
                  >
                    <BookOpen className="w-4 h-4" />
                  </span>
                  <div className="min-w-0">
                    <div className="text-sm font-bold tracking-tight flex items-center gap-2">
                      <span>视觉小说书架</span>
                      {storyTotal > 0 ? (
                        <span className="rounded-full bg-black/30 px-2 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--gold)]">
                          {storyTotal} 本
                        </span>
                      ) : null}
                    </div>
                    <div className="text-[11px] text-[var(--text-dim)] truncate">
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
          {view === 'plot' && !activePlotTagId ? (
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
            activePlotTagId > 0 ? (() => {
              const matchedTag = plotTags.find((t) => t.id === activePlotTagId);
              const heroName = plotTagDetail?.tag?.name || activeHeroOrigin?.name || matchedTag?.name || '剧情桥段';
              const heroCount = plotTagDetail?.total ?? activeHeroOrigin?.count ?? matchedTag?.count ?? 0;
              const heroQuote =
                activeHeroOrigin?.hookQuote ||
                plotTagDetail?.scenes?.[0]?.quote_text ||
                matchedTag?.hook_quote ||
                '';
              const heroCovers =
                activeHeroOrigin?.covers?.length
                  ? activeHeroOrigin.covers
                  : matchedTag
                    ? collectPlotTagArt(matchedTag)
                    : [plotTagDetail?.scenes?.[0]?.thumb, plotTagDetail?.scenes?.[0]?.fanart].filter(
                        (u): u is string => Boolean(u),
                      );
              const spotlightScene = plotTagDetail?.scenes?.[0];

              return (
                <div className="space-y-6">
                  <PlotTagDetailHero
                    key={`hero-${activePlotTagId}`}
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

                  <div key={`body-${activePlotTagId}`} className="space-y-6 plot-hero-rise">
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
                          <section className="space-y-2.5">
                            <div className="flex items-center justify-between gap-2">
                              <SectionHeader title="常演该桥段的演员" />
                              {activePlotActor ? (
                                <button
                                  type="button"
                                  onClick={() => setActivePlotActor('')}
                                  className="text-xs text-[var(--ink)] hover:underline cursor-pointer"
                                >
                                  清除演员筛选
                                </button>
                              ) : null}
                            </div>
                            <div className="flex items-center gap-2 overflow-x-auto pb-1 no-scrollbar">
                              <button
                                type="button"
                                onClick={() => setActivePlotActor('')}
                                className={`shrink-0 rounded-full px-3 py-1.5 text-xs border transition-colors cursor-pointer ${
                                  !activePlotActor
                                    ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.5)] text-[var(--ink)] font-semibold'
                                    : 'bg-white/[0.04] border-white/[0.08] text-[var(--text-dim)] hover:text-white'
                                }`}
                              >
                                全部演员
                              </button>
                              {(plotTagDetail.top_actors ?? []).map((act) => {
                                const isActive = activePlotActor === act.name;
                                return (
                                  <div
                                    key={`${act.actor_id}-${act.name}`}
                                    className={`shrink-0 inline-flex items-center gap-1.5 rounded-full pl-1.5 pr-2.5 py-1 border transition-all ${
                                      isActive
                                        ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.55)] text-[var(--ink)]'
                                        : 'bg-white/[0.04] border-white/[0.08] text-white/85 hover:border-white/25'
                                    }`}
                                  >
                                    <button
                                      type="button"
                                      onClick={() => setActivePlotActor(isActive ? '' : act.name)}
                                      className="inline-flex items-center gap-2 text-xs cursor-pointer"
                                    >
                                      {act.avatar ? (
                                        <img
                                          src={transport.resolveMediaUrl(act.avatar)}
                                          alt={act.name}
                                          className="w-6 h-6 rounded-full object-cover object-top"
                                        />
                                      ) : (
                                        <span className="w-6 h-6 rounded-full bg-white/10 flex items-center justify-center text-[10px] font-bold">
                                          {act.name.slice(0, 1)}
                                        </span>
                                      )}
                                      <span className={isActive ? 'font-semibold' : ''}>{act.name}</span>
                                      <span className="text-[11px] opacity-65 tabular-nums">{act.count} 部</span>
                                    </button>
                                    {act.actor_id > 0 ? (
                                      <button
                                        type="button"
                                        title={`进入 ${act.name} 详情页`}
                                        onClick={() => navigate(`/actors/${act.actor_id}`)}
                                        className="ml-0.5 text-[11px] opacity-60 hover:opacity-100 hover:text-[var(--ink)] cursor-pointer"
                                      >
                                        <ArrowUpRight className="w-3.5 h-3.5" />
                                      </button>
                                    ) : null}
                                  </div>
                                );
                              })}
                            </div>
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
                onDetail={(metadataId) => navigate(`/item/${metadataId}`)}
                onActor={(actorId) => navigate(`/actors/${actorId}`)}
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
