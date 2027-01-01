import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useNavigate, useNavigationType } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BookOpen,
  Check,
  ChevronRight,
  EyeOff,
  FolderOpen,
  Image as ImageIcon,
  Info,
  Layers,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Star,
  Upload,
  Wand2,
  X,
} from 'lucide-react';
import { useHomeWarmup } from '@/api/warmRoutes';
import { transport } from '@/adapters/transport';
import {
  buildFacetCoverGif,
  deleteCoverAny,
  fetchHome,
  uploadCoverAny,
  type HeroPoolFilter,
  type HomeResponseData,
} from '@/api/client';
import {
  dismissDailyItemV1,
  fetchDailyDecksV1,
  fetchSmartGroupsV1,
  normalizeHomeModules,
} from '@/api/averaV1';
import { useExperienceCapabilities } from '@/api/firstRun';
import { formatTime } from '@/adapters/player';
import { formatFileDuration } from '@/components/FileFacts';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { CardArtwork, getArtworkAccountScope } from '@/components/media/CardArtwork';
import { CategoryCoverCard } from '@/components/media/CategoryCoverCard';
import { PosterCard } from '@/components/media/PosterCard';
import { formatDisplayTitle, MarkBadges } from '@/components/media/MarkBadges';
import { ArrivalsEntry } from '@/components/Arrivals';
import { HeroPreview, useOnStage, type StageStatus } from '@/components/home/HeroPreview';
import { DailyCuratedDecks } from '@/components/home/DailyCuratedDecks';
import { useTonight } from '@/components/Tonight';
import { getAccountSessionKey, useApp } from '@/state/appStore';

const HOME_SCROLL_PREFIX = 'avera:home:scroll:';
const HERO_POOL_STORAGE_PREFIX = 'avera_hero_pool_filter:';
const readHeroPool = (scope: string): HeroPoolFilter => {
  if (!scope) return {};
  try {
    const parsed = JSON.parse(localStorage.getItem(`${HERO_POOL_STORAGE_PREFIX}${scope}`) || 'null');
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? (parsed as HeroPoolFilter) : {};
  } catch { return {}; }
};

export const HomePage: React.FC = () => {
  const navigate = useNavigate();
  const navigationType = useNavigationType();
  const qc = useQueryClient();
  const { cloudPrefs, authUser, transportCfg, pushToast } = useApp();
  const tonight = useTonight();
  const isAdmin = !authUser || authUser.role === 'admin';
  const artworkAccountScope = getArtworkAccountScope(authUser);
  const smartGroupsOwner = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const { data: expCap, hasLoaded: expCapLoaded } = useExperienceCapabilities();
  const canConfigureAi = expCapLoaded ? expCap.can_configure : isAdmin;
  const [heroIdx, setHeroIdx] = useState(0);
  const [poolOpen, setPoolOpen] = useState(false);
  const poolPopoverRef = useRef<HTMLDivElement | null>(null);
  const libCoverMenuRef = useRef<HTMLDivElement | null>(null);
  const [heroPoolScope, setHeroPoolScope] = useState(smartGroupsOwner);
  const [heroPoolState, setHeroPoolState] = useState<HeroPoolFilter>(() => readHeroPool(smartGroupsOwner));
  const [poolDraftState, setPoolDraft] = useState<HeroPoolFilter>(heroPoolState);
  const scopeChanged = heroPoolScope !== smartGroupsOwner;
  const heroPool = scopeChanged ? readHeroPool(smartGroupsOwner) : heroPoolState;
  const poolDraft = scopeChanged ? heroPool : poolDraftState;
  if (scopeChanged) {
    setHeroPoolScope(smartGroupsOwner);
    setHeroPoolState(heroPool);
    setPoolDraft(heroPool);
    setPoolOpen(false);
    setHeroIdx(0);
  }
  const setHeroPool = (next: HeroPoolFilter) => {
    setHeroPoolState(next);
    setPoolDraft(next);
    if (!smartGroupsOwner) return;
    try {
      localStorage.setItem(`${HERO_POOL_STORAGE_PREFIX}${smartGroupsOwner}`, JSON.stringify(next));
    } catch {
      // ignore
    }
  };
  const applyPoolDraft = () => {
    const cleaned: HeroPoolFilter = {
      ...(poolDraft.pstate ? { pstate: poolDraft.pstate } : {}),
      ...(poolDraft.pyear_from && poolDraft.pyear_from >= 1900 ? { pyear_from: poolDraft.pyear_from } : {}),
      ...(poolDraft.ptag?.trim() ? { ptag: poolDraft.ptag.trim() } : {}),
      ...(poolDraft.pmin_score ? { pmin_score: poolDraft.pmin_score } : {}),
    };
    setHeroPool(cleaned);
    setPoolOpen(false);
  };
  const [libCoverMenuId, setLibCoverMenuId] = useState<number | null>(null);
  const [libCoverBusy, setLibCoverBusy] = useState<number | null>(null);

  useEffect(() => {
    if (poolOpen) setPoolDraft(heroPool);
  }, [poolOpen, heroPool]);

  useEffect(() => {
    if (!poolOpen && libCoverMenuId === null) return;
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (poolOpen && poolPopoverRef.current && target && !poolPopoverRef.current.contains(target)) {
        setPoolOpen(false);
      }
      if (libCoverMenuId !== null && libCoverMenuRef.current && target && !libCoverMenuRef.current.contains(target)) {
        setLibCoverMenuId(null);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (poolOpen) {
        e.preventDefault();
        setPoolOpen(false);
      } else if (libCoverMenuId !== null) {
        e.preventDefault();
        setLibCoverMenuId(null);
      }
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [poolOpen, libCoverMenuId]);
  const { stage, visible } = useOnStage();
  const [stageState, setStageState] = useState<{ id: number; status: StageStatus }>();
  const [replay, setReplay] = useState(0);
  const [stageHold, setStageHold] = useState(false);
  const [heroMediaFailed, setHeroMediaFailed] = useState<Record<string, boolean>>({});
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
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = (e: MediaQueryListEvent) => {
      try {
        const saved = localStorage.getItem('avera_hero_live_motion');
        if (saved === '0' || saved === '1') return;
      } catch {
        // ignore
      }
      setHeroLiveEnabledState(!e.matches);
    };
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);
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

  const todayLocalKey = React.useMemo(() => {
    const d = new Date();
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }, []);
  const [dailyBatch, setDailyBatch] = useState<number>(() => {
    try {
      const raw = window.sessionStorage.getItem(`avera:home:daily_batch:${todayLocalKey}`);
      const n = Number(raw || 0);
      return Number.isInteger(n) && n >= 0 && n <= 999 ? n : 0;
    } catch {
      return 0;
    }
  });
  const [shufflingDaily, setShufflingDaily] = useState(false);
  const [dismissedDailyIds, setDismissedDailyIds] = useState<Record<number, boolean>>({});
  const homeQueryKey = React.useMemo(
    () => ['home', smartGroupsOwner, heroPool, dailyBatch] as const,
    [smartGroupsOwner, heroPool, dailyBatch],
  );
  const homeScopeKey = React.useMemo(
    () => JSON.stringify([smartGroupsOwner, heroPool, dailyBatch]),
    [smartGroupsOwner, heroPool, dailyBatch],
  );
  const activeHomeScopeRef = useRef(homeScopeKey);
  activeHomeScopeRef.current = homeScopeKey;
  const homeReqSeqRef = useRef(0);
  const heroRefreshAbortRef = useRef<AbortController | null>(null);
  const [refreshingHero, setRefreshingHero] = useState(false);
  const [partialHomeState, setPartialHomeState] = useState<{
    scopeKey: string;
    data: HomeResponseData;
  } | null>(null);
  const partialHomeRef = useRef(partialHomeState);
  partialHomeRef.current = partialHomeState;

  useEffect(() => {
    heroRefreshAbortRef.current?.abort();
    heroRefreshAbortRef.current = null;
    setRefreshingHero(false);
    setPartialHomeState((prev) => (prev && prev.scopeKey === homeScopeKey ? prev : null));
    return () => {
      heroRefreshAbortRef.current?.abort();
      heroRefreshAbortRef.current = null;
    };
  }, [homeScopeKey]);

  const {
    data: fullHome,
    isLoading,
    isError,
    refetch,
    isFetching,
    isPlaceholderData,
  } = useQuery<HomeResponseData>({
    queryKey: homeQueryKey,
    queryFn: async ({ signal }) => {
      const seq = ++homeReqSeqRef.current;
      const scope = homeScopeKey;
      const cachedComplete = qc.getQueryData<HomeResponseData>(homeQueryKey);
      const hasCompleteCached = Boolean(cachedComplete && cachedComplete.partial !== true);
      const hasPartialForScope = partialHomeRef.current?.scopeKey === scope;

      if (transport.isDemoMode() || hasCompleteCached || hasPartialForScope) {
        const full = await fetchHome(false, heroPool, dailyBatch, 'all', { signal });
        if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
        if (full.partial === true) {
          if (seq === homeReqSeqRef.current && activeHomeScopeRef.current === scope) {
            setPartialHomeState({ scopeKey: scope, data: full });
          }
          throw new Error('首页完整数据尚未就绪');
        }
        if (seq === homeReqSeqRef.current) {
          setPartialHomeState((prev) => (prev?.scopeKey === scope ? null : prev));
        }
        return full;
      }

      const first = await fetchHome(false, heroPool, dailyBatch, 'all', { stage: 'first', signal });
      if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
      if (first.partial !== true) {
        if (seq === homeReqSeqRef.current) {
          setPartialHomeState((prev) => (prev?.scopeKey === scope ? null : prev));
        }
        return first;
      }

      if (seq === homeReqSeqRef.current && activeHomeScopeRef.current === scope) {
        setPartialHomeState({ scopeKey: scope, data: first });
      }

      const full = await fetchHome(false, heroPool, dailyBatch, 'all', { signal });
      if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
      if (full.partial === true) {
        throw new Error('首页完整数据尚未就绪');
      }
      if (seq === homeReqSeqRef.current) {
        setPartialHomeState((prev) => (prev?.scopeKey === scope ? null : prev));
      }
      return full;
    },
    staleTime: 60_000,
    retry: false,
    placeholderData: (prev, prevQuery) =>
      prevQuery?.queryKey[1] === smartGroupsOwner && prev?.partial !== true ? prev : undefined,
  });

  const activePartialHome =
    partialHomeState && partialHomeState.scopeKey === homeScopeKey ? partialHomeState.data : undefined;
  const completeHome = !isPlaceholderData ? fullHome : undefined;
  const home: HomeResponseData | undefined =
    completeHome ?? activePartialHome ?? (isPlaceholderData ? fullHome : undefined);
  const isPartialHome = Boolean(!completeHome && activePartialHome && home === activePartialHome);
  const partialFullFailed = Boolean(isPartialHome && isError);

  const { data: smartGroups = [] } = useQuery({
    queryKey: ['smart-groups', smartGroupsOwner],
    queryFn: fetchSmartGroupsV1,
    enabled: !transport.isDemoMode() && Boolean(authUser),
    staleTime: 60_000,
  });

  const homeScrollKey = `${HOME_SCROLL_PREFIX}${artworkAccountScope}`;
  const scrollRestoredRef = useRef(false);
  useEffect(() => {
    const saveScroll = () => {
      try {
        window.sessionStorage.setItem(homeScrollKey, String(Math.round(window.scrollY)));
      } catch {
        // ignore
      }
    };
    window.addEventListener('scroll', saveScroll, { passive: true });
    return () => {
      window.removeEventListener('scroll', saveScroll);
      saveScroll();
    };
  }, [homeScrollKey]);

  useLayoutEffect(() => {
    if (!home || isPartialHome || scrollRestoredRef.current) return;
    scrollRestoredRef.current = true;
    if (navigationType !== 'POP') return;
    let savedY = 0;
    try {
      savedY = Number(window.sessionStorage.getItem(homeScrollKey) || 0);
    } catch {
      savedY = 0;
    }
    if (!Number.isFinite(savedY) || savedY <= 0) return;
    window.scrollTo(0, savedY);
    const raf1 = window.requestAnimationFrame(() => {
      window.scrollTo(0, savedY);
    });
    const t1 = window.setTimeout(() => {
      if (Math.abs(window.scrollY - savedY) > 24) window.scrollTo(0, savedY);
    }, 120);
    return () => {
      window.cancelAnimationFrame(raf1);
      window.clearTimeout(t1);
    };
  }, [home, isPartialHome, homeScrollKey, navigationType]);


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

  const rawPosterUrl = activeHero?.poster ? transport.resolveMediaUrl(activeHero.poster) : '';
  const rawFanartUrl = activeHero?.fanart ? transport.resolveMediaUrl(activeHero.fanart) : '';
  const heroPosterSrc =
    rawPosterUrl && !heroMediaFailed[rawPosterUrl]
      ? rawPosterUrl
      : rawFanartUrl && !heroMediaFailed[rawFanartUrl]
        ? rawFanartUrl
        : '';
  const heroBackdropSrc =
    rawFanartUrl && !heroMediaFailed[rawFanartUrl]
      ? rawFanartUrl
      : rawPosterUrl && !heroMediaFailed[rawPosterUrl]
        ? rawPosterUrl
        : '';
  const heroBackdropIsFanart = Boolean(heroBackdropSrc && heroBackdropSrc === rawFanartUrl);

  const heroServerWide = activeHero?.live_cover_wide ? transport.resolveMediaUrl(activeHero.live_cover_wide) : '';
  const heroServerLegacyLive = activeHero?.live_cover ? transport.resolveMediaUrl(activeHero.live_cover) : '';
  const heroStill = heroServerWide || heroServerLegacyLive;
  const stageActive = visible && !tonight.drawerOpen && !tonight.suppressed;
  const stageStatus = !heroLiveEnabled ? 'still' : stageState?.id === activeHero?.id && stageState ? stageState.status : 'loading';
  const heroLiveReady = stageStatus === 'playing' || stageStatus === 'finished';
  const showHeroLive = stageStatus === 'loading';
  const showHeroLiveToggle = Boolean(activeHero && (heroStill || !transport.isDemoMode()));
  useEffect(() => {
    setStageState(undefined);
    setStageHold(false);
  }, [activeHero?.id, heroLiveEnabled, replay]);

  const markHeroMediaFailed = (url: string) => {
    if (!url) return;
    setHeroMediaFailed((prev) => (prev[url] ? prev : { ...prev, [url]: true }));
  };

  const heroFact = activeHero?.file_fact;
  const fileSeconds = heroFact?.group_seconds || heroFact?.seconds;
  const metadataSeconds = activeHero?.runtime_sec || activeHero?.runtime;
  const durationCaption = fileSeconds && fileSeconds > 0
    ? `${!heroFact?.online ? '离线记录' : (heroFact.parts > 1 ? '分段合计' : '文件时长')} ${formatFileDuration(fileSeconds)}`
    : metadataSeconds && metadataSeconds > 0 ? `资料片长 ${formatFileDuration(metadataSeconds)}` : '';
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
  const heroPoolActive = Boolean(heroPool.pstate || heroPool.pyear_from || heroPool.ptag || heroPool.pmin_score);
  const emptySetup = home && (home.is_empty_setup || (!isPartialHome && (
    !home.libraries?.length && !home.content_categories?.length && !rawHeroes.length && !home.latest?.length
    && !home.continue?.length && !home.recommend?.length && !home.rows?.some(row => row.items.length)
  )));
  useHomeWarmup(Boolean(home && !isPartialHome && !emptySetup && !transport.isDemoMode()), artworkAccountScope);
  const hasRenderedHero = Boolean(!emptySetup && orderedModules.includes('hero') && rawHeroes.length > 0);

  useEffect(() => {
    if (poolOpen || !stageActive || stageHold || heroes.length <= 1) return;
    // Start the eight seconds at the first painted frame. When generation is
    // busy, keep browsing possible instead of hanging on the first poster.
    const delay = stageStatus === 'loading' ? 14500 : stageStatus === 'finished' ? 1250 : 8650;
    const id = window.setTimeout(() => setHeroIdx((i) => (i + 1) % heroes.length), delay);
    return () => window.clearTimeout(id);
  }, [heroes.length, poolOpen, heroIdx, activeHero?.id, stageStatus, stageActive, stageHold]);

  const nextPoster = heroes.length > 1 ? heroes[(heroIdx + 1) % heroes.length]?.poster : '';
  useEffect(() => {
    if (!hasRenderedHero || !nextPoster || poolOpen || document.hidden) return;
    const image = new Image();
    image.fetchPriority = 'low';
    image.src = transport.resolveMediaUrl(nextPoster);
    return () => { image.removeAttribute('src'); };
  }, [hasRenderedHero, nextPoster, poolOpen]);

  const handleRefreshHero = async () => {
    const targetKey = homeQueryKey;
    const targetScope = homeScopeKey;
    heroRefreshAbortRef.current?.abort();
    const controller = new AbortController();
    heroRefreshAbortRef.current = controller;
    const seq = ++homeReqSeqRef.current;
    setRefreshingHero(true);
    try {
      await qc.cancelQueries({ queryKey: targetKey });
      const fresh = await fetchHome(true, heroPool, dailyBatch, 'all', { signal: controller.signal });
      if (
        controller.signal.aborted ||
        seq !== homeReqSeqRef.current ||
        activeHomeScopeRef.current !== targetScope
      ) {
        return;
      }
      if (fresh.partial === true) {
        setPartialHomeState({ scopeKey: targetScope, data: fresh });
        const full = await fetchHome(false, heroPool, dailyBatch, 'all', { signal: controller.signal });
        if (
          controller.signal.aborted ||
          seq !== homeReqSeqRef.current ||
          activeHomeScopeRef.current !== targetScope
        ) {
          return;
        }
        if (full.partial !== true) {
          qc.setQueryData<HomeResponseData>(targetKey, full);
          setPartialHomeState((prev) => (prev?.scopeKey === targetScope ? null : prev));
        }
      } else {
        qc.setQueryData<HomeResponseData>(targetKey, fresh);
        setPartialHomeState((prev) => (prev?.scopeKey === targetScope ? null : prev));
      }
      setReplay((n) => n + 1);
      setHeroIdx(0);
    } catch (err) {
      if (
        controller.signal.aborted ||
        (err instanceof DOMException && err.name === 'AbortError')
      ) {
        return;
      }
      if (seq === homeReqSeqRef.current && activeHomeScopeRef.current === targetScope) {
        pushToast('暂时无法更换推荐，请稍后再试', 'danger');
      }
    } finally {
      if (heroRefreshAbortRef.current === controller) {
        heroRefreshAbortRef.current = null;
        setRefreshingHero(false);
      }
    }
  };

  const handleShuffleDaily = async () => {
    if (shufflingDaily || transport.isDemoMode()) return;
    const nextBatch = (dailyBatch + 1) % 1000;
    const reqScope = homeScopeKey;
    const targetOwner = smartGroupsOwner;
    const targetPool = heroPool;
    const targetBatch = dailyBatch;
    setShufflingDaily(true);
    try {
      const pack = await fetchDailyDecksV1('all', nextBatch, 12);
      if (activeHomeScopeRef.current !== reqScope) return;
      const base = qc.getQueryData<HomeResponseData>(['home', targetOwner, targetPool, targetBatch]) ?? completeHome;
      if (base && base.partial !== true) {
        qc.setQueryData<HomeResponseData>(['home', targetOwner, targetPool, nextBatch], {
          ...base,
          recommend: pack.recommend ?? base.recommend,
          daily_decks: pack.decks ?? base.daily_decks,
          daily_mode: 'all',
        });
      }
      setDailyBatch(nextBatch);
      try {
        window.sessionStorage.setItem(`avera:home:daily_batch:${todayLocalKey}`, String(nextBatch));
      } catch {
        // ignore storage quota errors
      }
    } catch {
      if (activeHomeScopeRef.current === reqScope) {
        pushToast('切换推荐失败，请稍后重试', 'danger');
      }
    } finally {
      setShufflingDaily(false);
    }
  };

  const handleDismissDailyItem = async (item: { id: number; canonical_key?: string }) => {
    setDismissedDailyIds((prev) => ({ ...prev, [item.id]: true }));
    try {
      await dismissDailyItemV1({ item_id: item.id, canonical_key: item.canonical_key });
      pushToast('已暂时跳过，7 天内不再推荐该片', 'info');
    } catch {
      setDismissedDailyIds((prev) => {
        const copy = { ...prev };
        delete copy[item.id];
        return copy;
      });
      pushToast('操作失败，请稍后重试', 'danger');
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
    hero: rawHeroes.length > 0 || heroPoolActive ? (
      <section ref={stage} data-testid="home-stage" className="relative rounded-2xl md:rounded-3xl glass-card edge-light-subtle border border-[var(--stroke)] !overflow-visible">
        {/* 暗夜影院低饱和氛围层（仅作用于舞台底布，绝不覆盖右侧 16:9 清晰画幅） */}
        <div className="pointer-events-none absolute inset-0 rounded-[inherit] overflow-hidden">
          <div
            className="absolute inset-0 opacity-20 transition-opacity duration-500 motion-reduce:transition-none"
            style={{
              background: `radial-gradient(ellipse at 16% 32%, ${activeHero?.palette?.dominant || 'var(--accent)'}, transparent 58%)`,
            }}
          />
          <div
            className="absolute inset-0 opacity-10 transition-opacity duration-500 motion-reduce:transition-none"
            style={{
              background: `radial-gradient(ellipse at 86% 85%, ${activeHero?.palette?.secondary || 'var(--accent-2)'}, transparent 52%)`,
            }}
          />
          <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-white/15 to-transparent" />
        </div>

        {/* 顶部轻量化控制栏：手机端轻浮于横屏画幅顶沿保留首屏满幅视觉；桌面端保持独立留白带不遮挡预览 */}
        <div
          className={[
            'z-20 flex flex-wrap items-center justify-end gap-1.5 sm:gap-2 px-3 md:px-5 lg:px-6',
            activeHero
              ? 'absolute inset-x-0 top-0 pt-2.5 pb-2 md:relative md:inset-auto md:pt-3 md:pb-2.5 md:min-h-[52px]'
              : 'relative pt-3 pb-2.5 min-h-[52px]',
          ].join(' ')}
        >
          {/* 左上角个人动态轻入口（不挤既有按钮，不展示标题与私密图片） */}
          <ArrivalsEntry variant="hero" />
          {showHeroLiveToggle ? (
            <GlassCapsule
              size="sm"
              active={heroLiveEnabled}
              onClick={() => setHeroLiveEnabled(!heroLiveEnabled)}
              title={heroLiveEnabled ? '切换为静态画幅' : '开启动态画幅'}
              className="!bg-black/35 backdrop-blur-md max-sm:!px-2 max-sm:!gap-1"
            >
              <span
                aria-hidden="true"
                className={[
                  'w-1.5 h-1.5 rounded-full transition-colors',
                  heroLiveReady
                    ? 'bg-[var(--accent-2)]'
                    : showHeroLive
                      ? 'bg-[var(--ink)] animate-pulse motion-reduce:animate-none'
                      : 'bg-[var(--text-faint)]',
                ].join(' ')}
              />
              {heroLiveEnabled ? '动态' : '静态'}
            </GlassCapsule>
          ) : null}
          {heroLiveEnabled && (stageStatus === 'unavailable' || stageStatus === 'finished') && (
            <button type="button" onClick={() => setReplay((n) => n + 1)}
              className="text-xs text-[var(--ink)] cursor-pointer hover:underline">
              {stageStatus === 'finished' ? '重播' : '重试预览'}
            </button>
          )}
          <div ref={poolPopoverRef} className="sm:relative">
            <GlassCapsule
              size="sm"
              active={poolOpen || heroPoolActive || tonight.hasHeroSkips}
              aria-expanded={poolOpen}
              aria-haspopup="dialog"
              onClick={() => setPoolOpen((v) => !v)}
              title="自定义顶部随手翻到挑片范围"
              className="!bg-black/35 backdrop-blur-md max-sm:!px-2 max-sm:!gap-1"
            >
              <SlidersHorizontal className="w-3.5 h-3.5" /> 挑片范围
            </GlassCapsule>
            {poolOpen ? (
              <div
                role="dialog"
                aria-label="横幅自由挑片范围"
                className="absolute top-full right-3 sm:top-auto sm:right-0 sm:mt-2 w-72 max-w-[calc(100%-1.5rem)] sm:max-w-[calc(100vw-2rem)] rounded-2xl glass-bar edge-light bg-black/85 backdrop-blur-2xl border border-[var(--stroke-hi)] p-3.5 shadow-2xl space-y-3 text-xs z-30"
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-[var(--text-primary)]">横幅自由挑片范围</span>
                  {heroPoolActive || poolDraft.pstate || poolDraft.pyear_from || poolDraft.ptag ? (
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
                      active={(poolDraft.pstate || '') === st.k}
                      onClick={() => setPoolDraft({ ...poolDraft, pstate: st.k })}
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
                    value={poolDraft.pyear_from || ''}
                    onChange={(e) => setPoolDraft({ ...poolDraft, pyear_from: Number(e.target.value) || undefined })}
                    onKeyDown={(e) => { if (e.key === 'Enter') applyPoolDraft(); }}
                    className="w-28 px-2.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-[var(--text-primary)] placeholder:text-[var(--text-faint)]"
                  />
                  <input
                    placeholder="指定标签…"
                    value={poolDraft.ptag || ''}
                    onChange={(e) => setPoolDraft({ ...poolDraft, ptag: e.target.value })}
                    onKeyDown={(e) => { if (e.key === 'Enter') applyPoolDraft(); }}
                    className="flex-1 min-w-0 px-2.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-[var(--text-primary)] placeholder:text-[var(--text-faint)]"
                  />
                </div>
                <div className="flex justify-end">
                  <PrimaryCta size="sm" onClick={applyPoolDraft}>应用范围</PrimaryCta>
                </div>

                {/* 当前主视觉轻入口：今晚先跳过（仅内存影响当下横幅，不改原筛选） */}
                <div className="pt-2.5 border-t border-[var(--stroke)] space-y-2.5">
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
                            className="text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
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
            disabled={refreshingHero || (isPartialHome && isFetching)}
            onClick={() => void handleRefreshHero()}
            title="刷新随机推荐池"
            className="!bg-black/35 backdrop-blur-md max-sm:!px-2 max-sm:!gap-1"
          >
            <Wand2 className={`w-3.5 h-3.5 text-[var(--ink)] ${isFetching || refreshingHero ? 'animate-spin motion-reduce:animate-none' : ''}`} />
            换一批
          </GlassCapsule>
        </div>

        {/* 电影级通栏环境弥散舞台（适配非标准比例与分辨率素材：全幅柔焦色光铺底消去纯色留白，右侧 68% 羽化融合主画幅不机械死裁，左侧悬浮排布文字与按钮） */}
        {activeHero ? (
          <div
            key={activeHero.id}
            data-hero-panel=""
            ref={(node) => {
              if (
                node &&
                !node.dataset.revealed &&
                node.animate &&
                !window.matchMedia('(prefers-reduced-motion: reduce)').matches
              ) {
                node.dataset.revealed = '1';
                node.animate([{ opacity: 0.38 }, { opacity: 1 }], { duration: 340, easing: 'ease-out' });
              }
            }}
            className="relative z-10 overflow-hidden rounded-2xl md:rounded-[26px] min-h-[390px] lg:min-h-[455px] xl:min-h-[495px] flex flex-col lg:flex-row lg:items-end"
          >
            {/* 底层：100% 通栏环境色光弥散（彻底消除纯色死空白，同时零拉糊前景主图） */}
            {heroBackdropSrc ? (
              <img
                src={heroBackdropSrc}
                alt=""
                aria-hidden="true"
                onError={() => markHeroMediaFailed(heroBackdropSrc)}
                className="pointer-events-none absolute inset-0 w-full h-full object-cover object-center scale-110 blur-3xl opacity-55 brightness-[0.48] saturate-[1.35] transition-all duration-700"
              />
            ) : (
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-0"
                style={{
                  background: `radial-gradient(ellipse at 65% 40%, ${activeHero.palette?.dominant || 'var(--accent)'}, transparent 72%)`,
                }}
              />
            )}

            {/* 主视觉画幅层：宽屏右置 70% 羽化融入舞台（宽图克制裁剪，竖图/异形图不粗暴裁脸），手机端顶部通栏 3:2 羽化汇入底部 */}
            <div className="relative lg:absolute lg:inset-y-0 lg:right-0 w-full lg:w-[70%] xl:w-[72%] aspect-[3/2] md:aspect-[16/10] lg:aspect-auto lg:h-full z-[1]">
              <button
                type="button"
                onClick={() => navigate(`/item/${activeHero.id}`)}
                aria-label={`查看 ${activeHero.title || activeHero.number || '推荐影片'} 详情`}
                className="group/stage relative block w-full h-full overflow-hidden cursor-pointer text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                style={{
                  WebkitMaskImage:
                    'linear-gradient(to right, transparent 0%, rgba(0,0,0,0.42) 10%, rgba(0,0,0,0.92) 22%, #000 94%, transparent 100%)',
                  maskImage:
                    'linear-gradient(to right, transparent 0%, rgba(0,0,0,0.42) 10%, rgba(0,0,0,0.92) 22%, #000 94%, transparent 100%)',
                }}
              >
                {heroBackdropSrc ? (
                  heroBackdropIsFanart ? (
                    <img
                      key={`${activeHero.id}-backdrop`}
                      src={heroBackdropSrc}
                      alt={activeHero.title || activeHero.number || ''}
                      onError={() => markHeroMediaFailed(heroBackdropSrc)}
                      className="w-full h-full object-cover object-[50%_18%] group-hover/stage:scale-[1.02] motion-reduce:transform-none transition-transform duration-700"
                    />
                  ) : (
                    <img
                      key={`${activeHero.id}-backdrop-port`}
                      src={heroBackdropSrc}
                      alt={activeHero.title || activeHero.number || ''}
                      onError={() => markHeroMediaFailed(heroBackdropSrc)}
                      className="relative z-[1] w-full h-full object-contain object-center px-6 py-4 group-hover/stage:scale-[1.02] motion-reduce:transform-none transition-transform duration-700"
                    />
                  )
                ) : (
                  <div className="w-full h-full flex flex-col items-center justify-center gap-2 px-4 text-center">
                    <ImageIcon className="w-9 h-9 text-[var(--text-faint)]" />
                    <span className="text-xs font-semibold tracking-wider text-[var(--text-dim)] tabular-nums truncate max-w-full">
                      {activeHero.number || formatDisplayTitle(activeHero, ['title'], true)}
                    </span>
                  </div>
                )}

                {heroLiveEnabled && (
                  <HeroPreview
                    key={`${activeHero.id}:${replay}`}
                    itemId={activeHero.id}
                    active={stageActive}
                    canPrepare={activeHero.is_online !== false}
                    fallback={heroStill}
                    onStatus={(status) => setStageState({ id: activeHero.id, status })}
                  />
                )}
              </button>

              {/* 移动端底部平滑羽化暗幕，自然汇入标题区 */}
              <span
                aria-hidden="true"
                className="lg:hidden pointer-events-none absolute inset-x-0 top-0 h-16 z-[3] bg-gradient-to-b from-black/60 via-black/20 to-transparent"
              />
              <span
                aria-hidden="true"
                className="lg:hidden pointer-events-none absolute inset-x-0 bottom-0 h-28 z-[3] bg-gradient-to-t from-[#0A0810] via-[#0A0810]/70 to-transparent"
              />
            </div>

            {/* 桌面端左半区电影暗角梯度：让文字与按钮悬浮在画面与环境光之上，零生硬矩形边界 */}
            <span
              aria-hidden="true"
              className="hidden lg:block pointer-events-none absolute inset-0 z-[2] bg-gradient-to-r from-[#0A0810]/94 via-[#0A0810]/72 via-[38%] to-transparent"
            />
            <span
              aria-hidden="true"
              className="hidden lg:block pointer-events-none absolute inset-x-0 bottom-0 h-32 z-[2] bg-gradient-to-t from-[#0A0810]/85 via-[#0A0810]/30 to-transparent"
            />

            {/* 悬浮文字与操作层（无纯色内框、无冗余大竖图挤占舞台） */}
            <div
              className="relative z-[5] w-full lg:w-[48%] xl:w-[45%] px-4 sm:px-6 lg:pl-8 lg:pr-4 pt-2 lg:pt-20 pb-5 lg:pb-7 flex flex-col justify-end gap-3.5"
              onPointerEnter={(e) => {
                if (e.pointerType === 'mouse') setStageHold(true);
              }}
              onPointerLeave={() => setStageHold(false)}
              onFocus={() => setStageHold(true)}
              onBlur={() => setStageHold(false)}
            >
              <div className="space-y-2.5 min-w-0">
                <div className="flex items-start gap-3.5 min-w-0">
                  {/* 仅当有独立竖海报且大屏时以轻量精致小徽章姿态点缀，不占主视野 */}
                  {heroPosterSrc && heroBackdropIsFanart ? (
                    <button
                      type="button"
                      onClick={() => navigate(`/item/${activeHero.id}`)}
                      aria-label={`打开 ${activeHero.title || activeHero.number || '影片'} 详情`}
                      className="hidden xl:block group/poster relative shrink-0 w-[86px] aspect-[116/164] rounded-xl overflow-hidden bg-black/40 border border-white/15 shadow-[0_12px_28px_rgba(0,0,0,0.55)] cursor-pointer self-end"
                    >
                      <img
                        key={`${activeHero.id}-poster-${heroPosterSrc}`}
                        src={heroPosterSrc}
                        alt={activeHero.title || activeHero.number || ''}
                        onError={() => markHeroMediaFailed(heroPosterSrc)}
                        className="w-full h-full object-cover object-[50%_18%] group-hover/poster:scale-[1.04] transition-transform duration-500"
                      />
                    </button>
                  ) : null}

                  <div className="min-w-0 flex-1 space-y-2">
                    {/* 眉标行：番号 + 服务端标志 */}
                    <div className="flex flex-wrap items-center gap-1.5">
                      {activeHero.number ? (
                        <span className="px-2.5 py-0.5 rounded-full text-xs xl:text-sm font-extrabold tracking-wider bg-[var(--soft)]/90 backdrop-blur-md text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.48)] tabular-nums">
                          {activeHero.number}
                        </span>
                      ) : null}
                      <MarkBadges
                        marks={activeHero.marks}
                        hasChapters={Boolean(activeHero.has_chapters)}
                        isOffline={activeHero.is_online === false}
                        size="sm"
                        max={3}
                      />
                    </div>

                    {/* 电影标题 */}
                    <h1
                      onClick={() => navigate(`/item/${activeHero.id}`)}
                      className="text-lg sm:text-2xl lg:text-[26px] xl:text-[30px] font-extrabold tracking-tight text-white drop-shadow-[0_2px_12px_rgba(0,0,0,0.65)] hover:text-[var(--ink)] transition-colors cursor-pointer leading-[1.22] line-clamp-2 sm:line-clamp-3 break-words"
                    >
                      {formatDisplayTitle(activeHero, ['title'], true)}
                    </h1>

                    {/* 推荐理由：轻金色引语行 */}
                    {heroReason ? (
                      <div className="flex items-center gap-1.5 text-xs text-[var(--gold)]/95 leading-snug">
                        <Sparkles className="w-3.5 h-3.5 shrink-0" />
                        <span className="line-clamp-1">{heroReason}</span>
                      </div>
                    ) : null}

                    {/* 元数据信息带 */}
                    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[13px] xl:text-sm text-white/80">
                      {heroScore > 0 ? (
                        <span className="inline-flex items-center gap-1 text-[var(--gold)] font-bold tabular-nums">
                          <Star className="w-3.5 h-3.5 fill-current" /> {heroScore.toFixed(1)}
                        </span>
                      ) : null}
                      {heroYear ? (
                        <span className="tabular-nums font-medium text-white">{heroYear}</span>
                      ) : null}
                      {durationCaption ? (
                        <span className="tabular-nums" title={fileSeconds ? heroFact?.label : undefined}>{durationCaption}</span>
                      ) : null}
                      {activeHero.studio ? (
                        <span className="text-[var(--text-primary)]/90 max-w-full truncate">
                          {activeHero.studio}
                        </span>
                      ) : null}
                    </div>
                    {/* 演员跟随片名留在资料列，预览区域始终独立。 */}
                {heroCastChips.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {heroCastChips.map((ac) => {
                      const avatarUrl = ac.avatar ? transport.resolveMediaUrl(ac.avatar) : '';
                      const showAvatar = Boolean(avatarUrl && !heroMediaFailed[avatarUrl]);
                      return (
                        <button
                          key={`${ac.id || 0}-${ac.name}`}
                          data-actor-id={ac.id}
                          type="button"
                          onClick={() =>
                            ac.id
                              ? navigate(`/actors/${ac.id}`)
                              : navigate(`/actors?q=${encodeURIComponent(ac.name)}`)
                          }
                          className="inline-flex items-center gap-1.5 pl-1 pr-2.5 py-0.5 rounded-full bg-white/[0.07] hover:bg-white/[0.15] border border-[var(--stroke)] text-[var(--text-primary)] transition-colors cursor-pointer max-w-full"
                        >
                          {showAvatar ? (
                            <img
                              src={avatarUrl}
                              alt={ac.name}
                              onError={() => markHeroMediaFailed(avatarUrl)}
                              className="w-5 h-5 rounded-full object-cover object-top shrink-0"
                            />
                          ) : (
                            <span className="w-5 h-5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] font-bold flex items-center justify-center shrink-0">
                              {ac.name.slice(0, 1)}
                            </span>
                          )}
                          <span className="text-xs font-medium truncate">{ac.name}</span>
                        </button>
                      );
                    })}
                  </div>
                ) : null}

                  </div>
                </div>

                {/* 剧情引子 */}
                {activeHero.plot ? (
                  <p className="text-[13px] sm:text-sm text-[var(--text-dim)] line-clamp-2 leading-relaxed break-words">
                    {activeHero.plot}
                  </p>
                ) : null}
              </div>

              {/* 行动按钮行 + 轮播切换控制（完整展示不截断） */}
              <div className="space-y-2.5 pt-1">
                <div className="flex flex-wrap items-center gap-2">
                  <PrimaryCta
                    onClick={() => activeHero.is_online === false ? navigate(`/item/${activeHero.id}?tab=files`) : openResumeItem(activeHero, true)}
                  >
                    <Play className="w-4 h-4 fill-current" /> {activeHero.is_online === false ? (activeHero.source_count === 0 ? '找片源' : '查看文件') : (activeHero.position || 0) > 10 ? '继续播放' : '立即播放'}
                  </PrimaryCta>
                  <GlassCapsule
                    edgeLight
                    onClick={() => navigate(`/item/${activeHero.id}`)}
                  >
                    <Info className="w-4 h-4" /> 查看详情
                  </GlassCapsule>
                  {tonight.available && (
                    <GlassCapsule active={activeHeroInTonight} onClick={() => tonight.toggle(activeHero.id)}>
                      {activeHeroInTonight ? <Check className="size-4" /> : <Plus className="size-4" />}
                      {activeHeroInTonight ? '已在今晚候选' : '今晚候选'}
                    </GlassCapsule>
                  )}
                  {activeHero.has_story || (expCap.story && activeHero.has_chapters) ? (
                    <GlassCapsule
                      onClick={() => navigate(`/story/${activeHero.id}`)}
                    >
                      <BookOpen className="w-4 h-4 text-[var(--ink)]" /> 视觉小说
                    </GlassCapsule>
                  ) : null}
                </div>

                {heroes.length > 1 || tonight.hasHeroSkips ? (
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5">
                    {heroes.length > 1 ? (
                      <div className="flex items-center gap-1.5">
                        {heroes.slice(0, 6).map((h, i) => (
                          <button
                            key={h.id}
                            type="button"
                            aria-label={`切换到 ${h.number || h.title}`}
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
                    ) : <span />}
                    {tonight.hasHeroSkips ? (
                      <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-[11px] text-[var(--text-dim)]">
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
            </div>
          </div>
        ) : rawHeroes.length === 0 && heroPoolActive ? (
          <div className="relative z-10 px-4 sm:px-6 lg:px-8 pt-4 pb-8 flex flex-col items-start justify-center gap-3 max-w-xl">
            <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-xs font-semibold">
              <SlidersHorizontal className="w-3.5 h-3.5" /> 挑片范围无命中
            </div>
            <h2 className="text-lg md:text-2xl font-bold text-[var(--text-primary)]">
              当前挑片范围下没有找到影片
            </h2>
            <p className="text-xs md:text-sm text-[var(--text-dim)] leading-relaxed">
              可以放宽年份或标签条件，或一键恢复默认挑片范围。
            </p>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <PrimaryCta size="sm" onClick={() => setHeroPool({})}>
                <RotateCcw className="w-3.5 h-3.5" /> 重置挑片范围
              </PrimaryCta>
              <GlassCapsule size="sm" onClick={() => setPoolOpen(true)}>
                调整条件
              </GlassCapsule>
            </div>
          </div>
        ) : (
          <div className="relative z-10 px-4 sm:px-6 lg:px-8 pt-4 pb-8 flex flex-col items-start justify-center gap-3 max-w-xl">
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
                  <CardArtwork
                    scopeKey={`${artworkAccountScope}:continue:${item.id}`}
                    sources={[item.fanart, item.poster]}
                    fallbackMode="resume"
                    imgClassName="object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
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
                              ref={menuOpen ? libCoverMenuRef : undefined}
                              className="absolute top-2 right-2 z-20"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <button
                                type="button"
                                title="自定义封面 / 生成动图"
                                aria-expanded={menuOpen}
                                aria-haspopup="menu"
                                onClick={() => setLibCoverMenuId(menuOpen ? null : lib.id)}
                                className="p-1.5 rounded-full bg-black/55 hover:bg-black/80 text-white/85 opacity-0 max-md:opacity-100 group-hover:opacity-100 focus:opacity-100 transition-opacity cursor-pointer"
                              >
                                <ImageIcon className="w-3.5 h-3.5" />
                              </button>
                              {menuOpen ? (
                                <div
                                  role="menu"
                                  className="absolute right-0 mt-1.5 w-36 rounded-xl bg-[#141219]/95 backdrop-blur-xl border border-[var(--stroke-hi)] p-1.5 shadow-2xl space-y-1 text-[11px] z-30"
                                >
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
                                      setLibCoverBusy(lib.id);
                                      try {
                                        await deleteCoverAny('library', libCoverKey);
                                        pushToast('已恢复默认封面', 'info');
                                        setLibCoverMenuId(null);
                                        await refetch();
                                      } catch {
                                        pushToast('恢复默认封面失败，请稍后重试', 'danger');
                                      } finally {
                                        setLibCoverBusy(null);
                                      }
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

    recommend: isPartialHome && !(home?.recommend?.length) && !(home?.daily_decks?.length) ? null : (
      <section className="max-sm:[&>div:first-child]:flex-wrap max-sm:[&>div:first-child>div]:max-w-full">
        <SectionHeader
          title="每日推荐"
          badge={home?.home_date || '今日'}
          action={
            <div className="flex flex-wrap items-center gap-2 max-sm:max-w-full">
              {((home?.recommend ?? []).length > 0 || (home?.daily_decks ?? []).length > 0) && !transport.isDemoMode() ? (
                <GlassCapsule
                  size="sm"
                  disabled={shufflingDaily}
                  title="按观看记录与剧照特征换一组"
                  onClick={() => void handleShuffleDaily()}
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${shufflingDaily ? 'animate-spin' : ''}`} />
                  {shufflingDaily ? '切换中…' : '换一组'}
                </GlassCapsule>
              ) : null}
            </div>
          }
        />

        <div className="space-y-4">
          <DailyCuratedDecks
              decks={home?.daily_decks ?? []}
              onSaved={() => {
                void qc.invalidateQueries({ queryKey: ['v1-smart-cols'] });
                void qc.invalidateQueries({ queryKey: ['collections'] });
              }}
            />
            {(() => {
              const visibleRecs = (home?.recommend ?? []).filter((it) => !dismissedDailyIds[it.id]).slice(0, 12);
              if (!visibleRecs.length) return null;
              return (
                <div>
                  {(home?.daily_decks ?? []).length > 0 ? (
                    <div className="flex items-center justify-between gap-2 mb-2.5 text-xs font-semibold text-[var(--text-dim)]">
                      <span>单部精选</span>
                    </div>
                  ) : null}
                  <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
                    {visibleRecs.map((item) => (
                      <div key={item.id} className="group/rec relative">
                        <PosterCard
                          item={item}
                          list={visibleRecs}
                          showReason
                        />
                        {!transport.isDemoMode() ? (
                          <button
                            type="button"
                            title="暂时跳过（7 天内不再推荐）"
                            aria-label={`暂时跳过「${item.title || item.number}」`}
                            onClick={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              void handleDismissDailyItem(item);
                            }}
                            className="absolute top-2 right-2 z-10 p-1 rounded-full bg-black/65 hover:bg-black/90 border border-white/15 text-white/75 hover:text-white opacity-0 group-hover/rec:opacity-100 focus:opacity-100 transition-opacity cursor-pointer"
                          >
                            <X className="w-3 h-3" />
                          </button>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </div>
              );
            })()}
          </div>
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
        authUser && authUser.role !== 'admin' ? (
          <section className="glass-card p-6 md:p-10 space-y-4">
            <h1 className="text-xl md:text-2xl font-bold tracking-tight">当前账号尚未分配可见片库</h1>
            <p className="text-sm leading-relaxed text-[var(--text-dim)]">
              你已登录为 <strong className="text-white">{authUser.username || '普通成员'}</strong>，但管理员尚未为你的账号开放片库浏览权限。请联系管理员在片库权限中授权，授权完成后点击下方刷新即可浏览。
            </p>
            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <PrimaryCta size="sm" onClick={() => void refetch()}>刷新首页</PrimaryCta>
            </div>
          </section>
        ) : (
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
          <div className="flex flex-wrap gap-3">
            <PrimaryCta onClick={() => navigate('/admin?tab=sources')}>管理片源</PrimaryCta>
            {canConfigureAi ? (
              <GlassCapsule onClick={() => navigate('/admin?tab=ai')}>配置 AI 模型（可选）</GlassCapsule>
            ) : null}
          </div>
        </section>
        )
      ) : (
        /* 按用户在「外观与标题模板」中编排的顺序渲染首页模块 */
        <>
          {orderedModules.map((key) => (
            <React.Fragment key={key}>{sections[key] || null}</React.Fragment>
          ))}
          {partialFullFailed ? (
            <section className="glass-card p-5 flex flex-wrap items-center justify-between gap-3 text-sm">
              <div className="space-y-1">
                <div className="font-semibold text-[var(--text-primary)]">其余首页内容暂时加载失败</div>
                <p className="text-xs text-[var(--text-dim)]">
                  已保留首屏内容，可点击重试继续加载片库、分组与每日推荐
                </p>
              </div>
              <PrimaryCta size="sm" disabled={isFetching} onClick={() => void refetch()}>
                {isFetching ? '重试中…' : '重试加载完整首页'}
              </PrimaryCta>
            </section>
          ) : isPartialHome ? (
            <section aria-label="正在加载其余首页内容" className="space-y-4">
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
                {Array.from({ length: 6 }).map((_, i) => (
                  <SkeletonBlock key={i} className="aspect-[116/164]" />
                ))}
              </div>
            </section>
          ) : null}
        </>
      )}
    </div>
  );
};
