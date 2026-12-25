import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApp } from '@/state/appStore';
import { useLocation, useNavigationType, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bookmark,
  Check,
  ChevronDown,
  ChevronUp,
  Clapperboard,
  ExternalLink,
  Film,
  Flame,
  Heart,
  Info,
  ListVideo,
  PanelRightClose,
  PanelRightOpen,
  Pause,
  Play,
  RefreshCw,
  Repeat1,
  RotateCcw,
  Shuffle,
  SlidersHorizontal,
  Sparkles,
  UserCheck,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatTime } from '@/adapters/player';
import {
  fetchChapters,
  fetchClientConfig,
  fetchShorts,
  reportHistory,
  sendShortsFeedback,
  toggleFavorite,
  type ShortsPoolFilter,
} from '@/api/client';
import {
  fetchLocalDramasV1,
  fetchSmartGroupsV1,
  type DramaLibraryItem,
  type DramaLibraryVersion,
} from '@/api/averaV1';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, GlassIconButton, PrimaryCta } from '@/components/ui/GlassKit';
import { LIKED_SHORTS_META_KEY, useScopedShortLikes, type LikedShortRecord } from '@/state/shortLikes';
import type { ShortsItem } from '@/types/amane';

export { LIKED_SHORTS_META_KEY, type LikedShortRecord };

type ShortsMode = 'highlights' | 'cn_clips' | 'drama';

const SHORTS_MODE_STORAGE_KEY = 'avera_shorts_mode_v1';
const SHORTS_POOL_STORAGE_KEY = 'avera_shorts_pool_filter_v1';
const SHORTS_CN_CLOUD_STORAGE_KEY = 'avera_shorts_cn_cloud_v1';

function parseShortsMode(raw: string | null | undefined): ShortsMode | null {
  if (raw === 'highlights' || raw === 'cn_clips' || raw === 'drama') return raw;
  return null;
}

function loadSavedMode(): ShortsMode {
  try {
    return parseShortsMode(localStorage.getItem(SHORTS_MODE_STORAGE_KEY)) ?? 'highlights';
  } catch {
    return 'highlights';
  }
}

function loadSavedCnAllowCloud(): boolean {
  try {
    const raw = localStorage.getItem(SHORTS_CN_CLOUD_STORAGE_KEY);
    if (raw === null) return true;
    return raw !== '0';
  } catch {
    return true;
  }
}

function canPlayDramaVersion(v: DramaLibraryVersion | null | undefined): v is DramaLibraryVersion {
  return Boolean(v && v.online && v.item_id > 0 && v.source_id > 0);
}

function buildDramaShortsItems(drama: DramaLibraryItem): ShortsItem[] {
  const out: ShortsItem[] = [];
  for (const ep of drama.episodes || []) {
    const resumeHit =
      drama.resume &&
      ep.versions.find(
        (v) => canPlayDramaVersion(v) && v.item_id === drama.resume?.item_id && v.source_id === drama.resume?.source_id,
      );
    const chosen = resumeHit || ep.versions.find((v) => canPlayDramaVersion(v));
    if (!chosen) continue;
    const epLabel = ep.label || chosen.episode_label || `第 ${ep.number} 集`;
    out.push({
      meta_id: chosen.item_id,
      number: epLabel,
      canonical_key: chosen.canonical_key || drama.key,
      title: `${drama.title} · ${epLabel}`,
      actor: drama.title,
      cover: drama.poster_url || '',
      thumb: drama.poster_url || '',
      poster: drama.poster_url || '',
      file_key: chosen.file_key || `f${chosen.source_id}`,
      start: chosen.position > 0 && !chosen.finished ? chosen.position : 0,
      dur: chosen.duration || 0,
      cues: [],
      full_play: true,
      content_type: 'comic_3d',
      episode_label: epLabel,
      drama_key: drama.key,
      drama_title: drama.title,
      season: ep.season,
      episode_number: ep.number,
      finished: chosen.finished,
    });
  }
  return out;
}

function pickInitialDramaIndex(drama: DramaLibraryItem, items: ShortsItem[]): number {
  if (!items.length) return 0;
  const targets = [drama.resume, drama.next, drama.first].filter((v): v is DramaLibraryVersion => Boolean(v));
  for (const target of targets) {
    const idx = items.findIndex(
      (it) =>
        it.meta_id === target.item_id &&
        (!target.file_key || !it.file_key || it.file_key === target.file_key),
    );
    if (idx >= 0) return idx;
  }
  const firstUnfinished = items.findIndex((it) => !it.finished);
  return firstUnfinished >= 0 ? firstUnfinished : 0;
}

function splitCueLines(text: string): { primary: string; secondary: string } {
  const lines = text
    .replace(/\r\n/g, '\n')
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length <= 1) return { primary: lines[0] || '', secondary: '' };
  return { primary: lines[0], secondary: lines.slice(1).join('\n') };
}

const DEFAULT_SHORTS_POOL: ShortsPoolFilter = {
  allow_cloud: false,
  group_key: '',
  content_type: '',
  plib: [],
  pstate: '',
  pactor: '',
  ptag: '',
  pyear_from: '',
  pyear_to: '',
  pmin_score: 0,
  dur: 25,
};

function loadShortsPoolFilter(): ShortsPoolFilter {
  try {
    const raw = localStorage.getItem(SHORTS_POOL_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_SHORTS_POOL };
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return { ...DEFAULT_SHORTS_POOL };
    return {
      ...DEFAULT_SHORTS_POOL,
      allow_cloud: Boolean(parsed.allow_cloud),
      group_key: typeof parsed.group_key === 'string' ? parsed.group_key : '',
      content_type: typeof parsed.content_type === 'string' ? parsed.content_type : '',
      plib: Array.isArray(parsed.plib) ? parsed.plib.filter((x: unknown): x is string => typeof x === 'string' && Boolean(x.trim())) : [],
      pstate: parsed.pstate === 'unwatched' || parsed.pstate === 'fav' || parsed.pstate === 'watched' ? parsed.pstate : '',
      pactor: typeof parsed.pactor === 'string' ? parsed.pactor : '',
      ptag: typeof parsed.ptag === 'string' ? parsed.ptag : '',
      pyear_from: typeof parsed.pyear_from === 'string' ? parsed.pyear_from : '',
      pyear_to: typeof parsed.pyear_to === 'string' ? parsed.pyear_to : '',
      pmin_score: typeof parsed.pmin_score === 'number' && Number.isFinite(parsed.pmin_score) ? parsed.pmin_score : 0,
      dur: typeof parsed.dur === 'number' && [15, 25, 45].includes(parsed.dur) ? parsed.dur : 25,
    };
  } catch {
    return { ...DEFAULT_SHORTS_POOL };
  }
}

function countActiveShortsFilters(pool: ShortsPoolFilter, mode: ShortsMode, cnAllowCloud: boolean): number {
  let n = 0;
  if (mode === 'highlights' && pool.allow_cloud) n += 1;
  if (mode === 'cn_clips' && !cnAllowCloud) n += 1;
  if (pool.group_key) n += 1;
  if (mode === 'highlights' && pool.content_type) n += 1;
  if (pool.plib && pool.plib.length > 0) n += 1;
  if (pool.pstate) n += 1;
  if (pool.pactor?.trim()) n += 1;
  if (pool.ptag?.trim()) n += 1;
  if (pool.pyear_from?.trim() || pool.pyear_to?.trim()) n += 1;
  if (pool.pmin_score && pool.pmin_score > 0) n += 1;
  if (mode === 'highlights' && pool.dur && pool.dur !== 25) n += 1;
  return n;
}

const MODE_TABS: Array<{ key: ShortsMode; label: string; shortLabel: string }> = [
  { key: 'highlights', label: '长片高光', shortLabel: '高光' },
  { key: 'cn_clips', label: '国产小片', shortLabel: '小片' },
  { key: 'drama', label: '短剧连刷', shortLabel: '短剧' },
];

export const ShortsPage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { isLiked, toggleLikeShort, linkReceipt, scope } = useScopedShortLikes();
  const { pushToast, bossMode } = useApp();
  const bossModeRef = useRef(bossMode);
  bossModeRef.current = bossMode;
  const location = useLocation();
  const navigationType = useNavigationType();
  const cache = useQueryClient();
  const key = scope?.storageKey;

  const urlMode = parseShortsMode(searchParams.get('mode'));
  const urlDramaKey = searchParams.get('drama') || '';
  const urlCreatorIdRaw = Number(searchParams.get('creator_id') || '0');
  const urlCreatorId = Number.isFinite(urlCreatorIdRaw) && urlCreatorIdRaw > 0 ? Math.floor(urlCreatorIdRaw) : 0;
  const urlCreatorName = searchParams.get('creator_name') || '';

  const [mode, setMode] = useState<ShortsMode>(() => urlMode ?? loadSavedMode());
  const [selectedDramaKey, setSelectedDramaKey] = useState<string>(urlDramaKey);
  const [lockedCreatorId, setLockedCreatorId] = useState<number>(urlCreatorId);
  const [lockedCreatorName, setLockedCreatorName] = useState<string>(urlCreatorName);
  const [loopSingle, setLoopSingle] = useState(false);
  const [playFullCn, setPlayFullCn] = useState(false);
  const [cnAllowCloud, setCnAllowCloud] = useState<boolean>(() => loadSavedCnAllowCloud());
  const [draftCnAllowCloud, setDraftCnAllowCloud] = useState<boolean>(cnAllowCloud);
  const [favMap, setFavMap] = useState<Record<number, boolean>>({});
  const [localFinishedKeys, setLocalFinishedKeys] = useState<Record<string, boolean>>({});

  // Sync URL query params when entering from Dramas / Influencers deep-links
  useEffect(() => {
    if (urlMode && urlMode !== mode) {
      setMode(urlMode);
      try {
        localStorage.setItem(SHORTS_MODE_STORAGE_KEY, urlMode);
      } catch {
        // ignore
      }
    }
    if (urlDramaKey && urlDramaKey !== selectedDramaKey) {
      setSelectedDramaKey(urlDramaKey);
    }
    if (urlCreatorId !== lockedCreatorId) {
      setLockedCreatorId(urlCreatorId);
      setLockedCreatorName(urlCreatorName);
    } else if (urlCreatorName && urlCreatorName !== lockedCreatorName) {
      setLockedCreatorName(urlCreatorName);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlMode, urlDramaKey, urlCreatorId, urlCreatorName]);

  const [saved] = useState(() =>
    navigationType === 'POP'
      ? cache.getQueryData<{ batch: number; index: number }>(['reel-return', key, location.key])
      : undefined,
  );
  const [shortsPool, setShortsPoolState] = useState<ShortsPoolFilter>(() => loadShortsPoolFilter());
  const [scopeOpen, setScopeOpen] = useState(false);
  const [draftPool, setDraftPool] = useState<ShortsPoolFilter>(shortsPool);
  const [batchSeed, setBatchSeed] = useState(saved?.batch ?? 0);
  const [index, setIndex] = useState(saved?.index ?? 0);
  const [drawerOpen, setDrawerOpen] = useState(true);
  const [dramaSheetOpen, setDramaSheetOpen] = useState(false);
  const [actualDurationSec, setActualDurationSec] = useState(0);

  const initializedDramaKeyRef = useRef<string>('');
  const lastReportedPosRef = useRef<number>(-1);
  const currentEpisodeRef = useRef<ShortsItem | undefined>(undefined);
  const currentPosRef = useRef<number>(0);
  const currentDurRef = useRef<number>(0);

  const flushDramaProgress = useCallback(
    (item: ShortsItem | undefined, posSec: number, durSec: number, finished = false) => {
      if (mode !== 'drama' || !item || transport.isDemoMode()) return;
      const safePos = Math.max(0, Math.floor(posSec));
      const safeDur = Math.max(0, Math.floor(durSec || item.dur || 0));
      if (!finished && safePos < 2) return;
      lastReportedPosRef.current = safePos;
      void reportHistory(item.meta_id, finished && safeDur > 0 ? safeDur : safePos, safeDur, finished, {
        fileKey: item.file_key,
      }).then(() => {
        if (finished) {
          setLocalFinishedKeys((prev) => ({
            ...prev,
            [`${item.meta_id}:${item.file_key || ''}`]: true,
          }));
          void cache.invalidateQueries({ queryKey: ['v1-local-dramas'] });
        }
      });
    },
    [mode, cache],
  );

  const switchMode = useCallback(
    (nextMode: ShortsMode) => {
      if (nextMode === mode) return;
      if (mode === 'drama') {
        flushDramaProgress(currentEpisodeRef.current, currentPosRef.current, currentDurRef.current, false);
      }
      setMode(nextMode);
      setIndex(0);
      setActualDurationSec(0);
      setLoopSingle(false);
      setDramaSheetOpen(false);
      try {
        localStorage.setItem(SHORTS_MODE_STORAGE_KEY, nextMode);
      } catch {
        // ignore
      }
      const sp = new URLSearchParams();
      if (nextMode !== 'highlights') sp.set('mode', nextMode);
      if (nextMode === 'drama' && selectedDramaKey) sp.set('drama', selectedDramaKey);
      if (nextMode === 'cn_clips' && lockedCreatorId > 0) {
        sp.set('creator_id', String(lockedCreatorId));
        if (lockedCreatorName) sp.set('creator_name', lockedCreatorName);
      }
      setSearchParams(sp, { replace: true });
    },
    [mode, selectedDramaKey, lockedCreatorId, lockedCreatorName, setSearchParams, flushDramaProgress],
  );

  const lockToCreator = useCallback(
    (creatorId: number, creatorName: string) => {
      setLockedCreatorId(creatorId);
      setLockedCreatorName(creatorName);
      setIndex(0);
      setBatchSeed(0);
      const sp = new URLSearchParams(searchParams);
      sp.set('mode', 'cn_clips');
      if (creatorId > 0) {
        sp.set('creator_id', String(creatorId));
        if (creatorName) sp.set('creator_name', creatorName);
        else sp.delete('creator_name');
      } else {
        sp.delete('creator_id');
        sp.delete('creator_name');
      }
      setSearchParams(sp, { replace: true });
    },
    [searchParams, setSearchParams],
  );

  const selectDrama = useCallback(
    (dramaKey: string) => {
      if (mode === 'drama') {
        flushDramaProgress(currentEpisodeRef.current, currentPosRef.current, currentDurRef.current, false);
      }
      initializedDramaKeyRef.current = '';
      setSelectedDramaKey(dramaKey);
      setActualDurationSec(0);
      const sp = new URLSearchParams(searchParams);
      sp.set('mode', 'drama');
      sp.set('drama', dramaKey);
      setSearchParams(sp, { replace: true });
    },
    [mode, searchParams, setSearchParams, flushDramaProgress],
  );

  const persistShortsPool = useCallback((next: ShortsPoolFilter, nextCnCloud?: boolean) => {
    setShortsPoolState(next);
    if (typeof nextCnCloud === 'boolean') {
      setCnAllowCloud(nextCnCloud);
      try {
        localStorage.setItem(SHORTS_CN_CLOUD_STORAGE_KEY, nextCnCloud ? '1' : '0');
      } catch {
        // ignore
      }
    }
    setIndex(0);
    setBatchSeed((s) => s + 1);
    try {
      localStorage.setItem(SHORTS_POOL_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore storage quota errors
    }
  }, []);

  const openScopeDialog = useCallback(() => {
    setDraftPool({ ...shortsPool, plib: [...(shortsPool.plib ?? [])] });
    setDraftCnAllowCloud(cnAllowCloud);
    setScopeOpen(true);
  }, [shortsPool, cnAllowCloud]);

  const activeScopeCount = useMemo(
    () => countActiveShortsFilters(shortsPool, mode, cnAllowCloud),
    [shortsPool, mode, cnAllowCloud],
  );

  const { data: clientConfig } = useQuery({
    queryKey: ['client-config'],
    queryFn: fetchClientConfig,
    enabled: scopeOpen || activeScopeCount > 0,
    staleTime: 60_000,
  });

  const { data: smartGroups = [] } = useQuery({
    queryKey: ['smart-groups'],
    queryFn: fetchSmartGroupsV1,
    enabled: (scopeOpen || Boolean(shortsPool.group_key)) && !transport.isDemoMode(),
    staleTime: 60_000,
  });

  const activeScopeLabel = useMemo(() => {
    const parts: string[] = [];
    if (shortsPool.group_key) {
      const grp = smartGroups.find((g) => g.group_key === shortsPool.group_key);
      parts.push(grp ? `片单:${grp.name}` : '指定片单');
    }
    if (mode === 'highlights' && shortsPool.content_type) {
      const ct = clientConfig?.content_types?.find((c) => c.key === shortsPool.content_type);
      parts.push(ct?.label || shortsPool.content_type);
    }
    if (mode === 'highlights' && shortsPool.allow_cloud) parts.push('含云盘');
    if (mode === 'cn_clips' && !cnAllowCloud) parts.push('仅本地');
    if (shortsPool.pstate === 'unwatched') parts.push('未看');
    else if (shortsPool.pstate === 'fav') parts.push('收藏');
    else if (shortsPool.pstate === 'watched') parts.push('已看');
    if (shortsPool.pactor?.trim()) parts.push(shortsPool.pactor.trim());
    if (shortsPool.ptag?.trim()) parts.push(`#${shortsPool.ptag.trim()}`);
    if (shortsPool.plib && shortsPool.plib.length > 0) parts.push(`${shortsPool.plib.length}个文件夹`);
    return parts.slice(0, 2).join(' · ');
  }, [shortsPool, smartGroups, clientConfig, mode, cnAllowCloud]);

  const advanced = useRef(false);
  const warned = useRef(false);
  const feedbackFailed = useCallback(() => {
    if (!warned.current) pushToast('推荐反馈未送达，仍可继续浏览。', 'info');
    warned.current = true;
  }, [pushToast]);
  const [muted, setMuted] = useState(true);
  const [paused, setPaused] = useState(false);
  const [clipElapsedSec, setClipElapsedSec] = useState(0);
  const [heartBurst, setHeartBurst] = useState(false);
  const [actorImgFailed, setActorImgFailed] = useState<Record<string, boolean>>({});
  const [dramaPosterFailed, setDramaPosterFailed] = useState<Record<string, boolean>>({});
  const markDramaPosterFailed = useCallback((url: string) => {
    setDramaPosterFailed((prev) => (prev[url] ? prev : { ...prev, [url]: true }));
  }, []);

  const stageRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const pendingSeekTimeRef = useRef<{ target: number; ts: number } | null>(null);
  const enteredAtRef = useRef<number>(Date.now());
  const lastWheelAtRef = useRef<number>(0);
  const clickTimerRef = useRef<number | null>(null);
  const burstTimerRef = useRef<number | null>(null);

  // Mode 1 & Mode 2: Highlights & CN Clips query
  const effectiveShortsFilter = useMemo<ShortsPoolFilter>(() => {
    if (mode === 'cn_clips') {
      return {
        ...shortsPool,
        mode: 'cn_clips',
        content_type: '',
        allow_cloud: cnAllowCloud,
        creator_id: lockedCreatorId > 0 ? lockedCreatorId : undefined,
        play_full: playFullCn || undefined,
        seed: batchSeed,
      };
    }
    return {
      ...shortsPool,
      mode: 'highlights',
      seed: batchSeed,
    };
  }, [mode, shortsPool, cnAllowCloud, lockedCreatorId, playFullCn, batchSeed]);

  const {
    data: feedItems = [],
    isLoading: feedLoading,
    isFetching: feedFetching,
    isError: feedError,
    refetch: refetchFeed,
  } = useQuery({
    queryKey: ['shorts', key, mode, batchSeed, effectiveShortsFilter],
    enabled: mode !== 'drama',
    staleTime: Infinity,
    queryFn: () => fetchShorts(mode === 'cn_clips' ? 36 : 24, effectiveShortsFilter),
  });

  // Mode 3: Drama sequential binge query (reuses existing local dramas API)
  const {
    data: dramaResp,
    isLoading: dramaLoading,
    isFetching: dramaFetching,
    isError: dramaError,
    refetch: refetchDramas,
  } = useQuery({
    queryKey: ['v1-local-dramas'],
    enabled: mode === 'drama' && !transport.isDemoMode(),
    staleTime: 30_000,
    queryFn: fetchLocalDramasV1,
  });

  const playableDramas = useMemo(() => {
    const raw = dramaResp?.items || [];
    return raw.filter((d) => (d.episodes || []).some((ep) => ep.versions.some((v) => canPlayDramaVersion(v))));
  }, [dramaResp]);

  const activeDrama = useMemo<DramaLibraryItem | null>(() => {
    if (!playableDramas.length) return null;
    if (selectedDramaKey) {
      const hit = playableDramas.find((d) => d.key === selectedDramaKey);
      if (hit) return hit;
    }
    const resumed = playableDramas.find((d) => canPlayDramaVersion(d.resume));
    if (resumed) return resumed;
    const followed = playableDramas.find((d) => d.following);
    return followed || playableDramas[0];
  }, [playableDramas, selectedDramaKey]);

  const dramaItems = useMemo<ShortsItem[]>(() => {
    if (!activeDrama) return [];
    return buildDramaShortsItems(activeDrama);
  }, [activeDrama]);

  const hasMultipleSeasons = useMemo(() => {
    const seasons = new Set(
      dramaItems.map((ep) => (typeof ep.season === 'number' && ep.season > 0 ? ep.season : 1)),
    );
    return seasons.size > 1;
  }, [dramaItems]);

  const formatCompactEpisodeLabel = useCallback(
    (ep: ShortsItem, epIdx: number) => {
      const epNum = ep.episode_number || epIdx + 1;
      if (hasMultipleSeasons) {
        return `S${ep.season || 1}·第${epNum}集`;
      }
      return `第 ${epNum} 集`;
    },
    [hasMultipleSeasons],
  );

  // Initialize episode index when switching active drama
  useEffect(() => {
    if (mode !== 'drama' || !activeDrama || !dramaItems.length) return;
    if (initializedDramaKeyRef.current === activeDrama.key) return;
    initializedDramaKeyRef.current = activeDrama.key;
    const initIdx = pickInitialDramaIndex(activeDrama, dramaItems);
    setIndex(initIdx);
  }, [mode, activeDrama, dramaItems]);

  const items = mode === 'drama' ? dramaItems : feedItems;
  const isLoading = mode === 'drama' ? dramaLoading : feedLoading;
  const isFetching = mode === 'drama' ? dramaFetching : feedFetching;
  const isError = mode === 'drama' ? dramaError : feedError;
  const refetch = mode === 'drama' ? refetchDramas : refetchFeed;

  const current = items[index];
  const isFullPlay = Boolean(current?.full_play || mode === 'drama');

  // Keep refs updated for unmount/switch progress flush
  useEffect(() => {
    currentEpisodeRef.current = current;
  }, [current]);
  useEffect(() => {
    currentPosRef.current = clipElapsedSec;
  }, [clipElapsedSec]);

  useEffect(() => {
    return () => {
      if (mode === 'drama') {
        flushDramaProgress(currentEpisodeRef.current, currentPosRef.current, currentDurRef.current, false);
      }
    };
  }, [mode, flushDramaProgress]);

  // 桌面侧栏按需读取当前影片已有剧情分幕（仅长片高光模式启用，零自动触发拆解）
  const { data: chaptersData } = useQuery({
    queryKey: ['shorts-chapters', current?.meta_id],
    enabled: Boolean(mode === 'highlights' && current?.meta_id && drawerOpen),
    staleTime: 5 * 60 * 1000,
    queryFn: () => fetchChapters(current!.meta_id),
  });

  React.useLayoutEffect(() => {
    if (current && mode !== 'drama') {
      cache.setQueryData(['reel-return', key, location.key], { batch: batchSeed, index });
    } else if (items.length && index >= items.length) {
      setIndex(0);
    }
  }, [current, index, items.length, batchSeed, cache, key, location.key, mode]);

  const reportSkipIfFast = useCallback(() => {
    if (!current || mode === 'drama') return;
    const ck = current.canonical_key || current.number;
    const watchMs = Math.max(0, Date.now() - enteredAtRef.current);
    if (ck && watchMs < 3000) {
      void sendShortsFeedback({
        canonical_key: ck,
        event: 'skip_fast',
        watch_ms: watchMs,
        heat_level: current.wave_slot || 'mid',
      }).catch(feedbackFailed);
    }
  }, [current, mode, feedbackFailed]);

  const cycleNextDrama = useCallback(() => {
    if (playableDramas.length <= 1 || !activeDrama) {
      pushToast('当前片库只有这一部可连刷的短剧', 'info');
      return;
    }
    const curPos = playableDramas.findIndex((d) => d.key === activeDrama.key);
    const nextDrama = playableDramas[(curPos + 1) % playableDramas.length];
    selectDrama(nextDrama.key);
    pushToast(`已切换至《${nextDrama.title}》`, 'accent');
  }, [playableDramas, activeDrama, selectDrama, pushToast]);

  const goNext = useCallback(
    (fromComplete = false) => {
      if (!items.length || advanced.current) return;
      advanced.current = true;
      if (mode === 'drama') {
        if (!fromComplete) {
          flushDramaProgress(current, currentPosRef.current, currentDurRef.current, false);
        }
        if (index + 1 < items.length) {
          setIndex((i) => i + 1);
        } else {
          advanced.current = false;
          pushToast(`《${activeDrama?.title || '本剧'}》已是最后一集`, 'info');
        }
        return;
      }
      if (!fromComplete) reportSkipIfFast();
      if (index + 1 < items.length) {
        setIndex((i) => i + 1);
      } else {
        setIndex(0);
        setBatchSeed((s) => s + 1);
      }
    },
    [index, items.length, mode, current, activeDrama, flushDramaProgress, pushToast, reportSkipIfFast],
  );

  const goPrev = useCallback(() => {
    if (mode === 'drama') {
      flushDramaProgress(current, currentPosRef.current, currentDurRef.current, false);
      setIndex((i) => Math.max(0, i - 1));
      return;
    }
    reportSkipIfFast();
    setIndex((i) => Math.max(0, i - 1));
  }, [mode, current, flushDramaProgress, reportSkipIfFast]);

  const jumpToEpisode = useCallback(
    (targetIdx: number) => {
      if (targetIdx === index) return;
      if (mode === 'drama') {
        flushDramaProgress(current, currentPosRef.current, currentDurRef.current, false);
      }
      setIndex(targetIdx);
    },
    [index, mode, current, flushDramaProgress],
  );

  const jumpToFullMovie = useCallback(
    (targetSec?: number) => {
      if (!current) return;
      if (mode === 'drama') {
        flushDramaProgress(current, currentPosRef.current, currentDurRef.current, false);
        const seekAt = targetSec !== undefined ? targetSec : clipElapsedSec;
        const qs = new URLSearchParams();
        if (current.file_key) qs.set('key', current.file_key);
        if (current.drama_key) qs.set('drama', current.drama_key);
        if (seekAt > 1) qs.set('t', seekAt.toFixed(1));
        navigate(`/play/${current.meta_id}?${qs.toString()}`);
        return;
      }
      const ck = current.canonical_key || current.number;
      if (ck) {
        void sendShortsFeedback({
          canonical_key: ck,
          event: 'jump_full',
          watch_ms: Math.max(0, Date.now() - enteredAtRef.current),
          heat_level: current.wave_slot || 'mid',
        }).catch(feedbackFailed);
      }
      const seekAt =
        targetSec !== undefined ? targetSec : isFullPlay ? clipElapsedSec : current.start + clipElapsedSec;
      const keyParam = current.file_key ? `&key=${encodeURIComponent(current.file_key)}` : '';
      navigate(`/play/${current.meta_id}?t=${seekAt.toFixed(3)}${keyParam}`);
    },
    [current, mode, isFullPlay, clipElapsedSec, feedbackFailed, flushDramaProgress, navigate],
  );

  useEffect(() => {
    if (!bossMode) return;
    setPaused(true);
    setMuted(true);
    const v = videoRef.current;
    if (v) {
      v.muted = true;
      if (!v.paused) v.pause();
    }
  }, [bossMode]);

  useEffect(() => {
    advanced.current = false;
    enteredAtRef.current = Date.now();
    lastReportedPosRef.current = -1;
    pendingSeekTimeRef.current = null;
    setActualDurationSec(0);
    setClipElapsedSec(isFullPlay ? (current?.start || 0) : 0);
    setPaused(bossModeRef.current);
  }, [current?.meta_id, current?.file_key, current?.start, batchSeed, index, mode, isFullPlay]);

  const effectiveDurMax = useMemo(() => {
    if (isFullPlay) {
      if (actualDurationSec > 0) return actualDurationSec;
      if (current?.dur && current.dur > 0) return current.dur;
      return 0;
    }
    return Math.max(1, current?.dur || 25);
  }, [isFullPlay, actualDurationSec, current?.dur]);

  useEffect(() => {
    currentDurRef.current = effectiveDurMax;
  }, [effectiveDurMax]);

  const togglePlayPause = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      void v.play().then(() => setPaused(false)).catch(() => setPaused(true));
    } else {
      v.pause();
      setPaused(true);
    }
  }, []);

  const seekRelative = useCallback(
    (deltaSec: number) => {
      if (!current) return;
      const v = videoRef.current;
      const now = Date.now();
      const pending = pendingSeekTimeRef.current;
      const usePending = pending !== null && now - pending.ts < 800;

      if (isFullPlay) {
        const liveBase = usePending
          ? pending.target
          : v && Number.isFinite(v.currentTime)
            ? v.currentTime
            : currentPosRef.current;
        const liveDur =
          v && Number.isFinite(v.duration) && v.duration > 0
            ? v.duration
            : effectiveDurMax;
        const cap = liveDur > 0 ? Math.max(0, liveDur - 0.5) : Math.max(0, liveBase + deltaSec);
        const nextPos = Math.max(0, Math.min(cap, liveBase + deltaSec));
        pendingSeekTimeRef.current = { target: nextPos, ts: now };
        currentPosRef.current = nextPos;
        setClipElapsedSec(nextPos);
        if (v) v.currentTime = nextPos;
        return;
      }

      const durMax = Math.max(1, current.dur || 25);
      const liveAbs = usePending
        ? pending.target
        : v && Number.isFinite(v.currentTime)
          ? v.currentTime
          : current.start + currentPosRef.current;
      const liveRel = Math.max(0, liveAbs - current.start);
      const nextRel = Math.max(0, Math.min(durMax - 0.5, liveRel + deltaSec));
      const nextAbs = current.start + nextRel;
      pendingSeekTimeRef.current = { target: nextAbs, ts: now };
      currentPosRef.current = nextRel;
      setClipElapsedSec(nextRel);
      if (v) {
        v.currentTime = nextAbs;
      }
    },
    [current, isFullPlay, effectiveDurMax],
  );

  const toggleLike = useCallback(
    (item: ShortsItem, forceLike = false) => {
      const { liked: nowLiked, changed, stamp } = toggleLikeShort(item, forceLike);
      if (changed && nowLiked && mode !== 'drama') {
        const ck = item.canonical_key || item.number;
        if (ck) {
          void sendShortsFeedback({
            canonical_key: ck,
            event: 'like',
            watch_ms: Math.max(0, Date.now() - enteredAtRef.current),
            heat_level: item.wave_slot || 'mid',
          })
            .then((id) => {
              if (stamp) linkReceipt(item, stamp, id);
            })
            .catch(() => pushToast('已保存在本机，推荐反馈未送达。', 'info'));
        }
      }
    },
    [toggleLikeShort, linkReceipt, pushToast, mode],
  );

  const handleToggleFavorite = useCallback(
    async (item: ShortsItem) => {
      const next = !favMap[item.meta_id];
      setFavMap((prev) => ({ ...prev, [item.meta_id]: next }));
      try {
        await toggleFavorite(item.meta_id, next);
        pushToast(next ? '已加入收藏' : '已取消收藏', next ? 'accent' : 'info');
      } catch {
        setFavMap((prev) => ({ ...prev, [item.meta_id]: !next }));
        pushToast('收藏操作失败，请稍后重试', 'danger');
      }
    },
    [favMap, pushToast],
  );

  useEffect(() => {
    if (!scopeOpen) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setScopeOpen(false);
      }
    };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [scopeOpen]);

  useEffect(() => {
    if (!dramaSheetOpen) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setDramaSheetOpen(false);
      }
    };
    window.addEventListener('keydown', onEsc);
    return () => window.removeEventListener('keydown', onEsc);
  }, [dramaSheetOpen]);

  useEffect(() => {
    if (!current || scopeOpen || dramaSheetOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
      if (document.querySelector('dialog[open],[role="dialog"]')) return;
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement ||
        (e.target instanceof HTMLElement && e.target.isContentEditable)
      ) return;
      if (e.key === 'ArrowDown' || e.key === 'j' || e.key === 'J') {
        e.preventDefault();
        goNext(false);
      } else if (e.key === 'ArrowUp' || e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        goPrev();
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        seekRelative(5);
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        seekRelative(-5);
      } else if (e.key === 'm' || e.key === 'M') {
        setMuted((v) => !v);
      } else if (e.key === 'l' || e.key === 'L') {
        if (mode === 'drama') return;
        toggleLike(current);
        setHeartBurst(true);
        if (burstTimerRef.current) window.clearTimeout(burstTimerRef.current);
        burstTimerRef.current = window.setTimeout(() => setHeartBurst(false), 620);
      } else if (e.key === 'i' || e.key === 'I') {
        setDrawerOpen((o) => !o);
      } else if (e.key === 'Enter') {
        if (e.target instanceof Element && e.target.closest('button, a, [role="button"], [role="tab"]')) {
          return;
        }
        e.preventDefault();
        jumpToFullMovie();
      } else if (e.key === ' ') {
        e.preventDefault();
        togglePlayPause();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [goNext, goPrev, seekRelative, toggleLike, jumpToFullMovie, togglePlayPause, current, scopeOpen, dramaSheetOpen, mode]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v || !current || transport.isDemoMode()) return;
    const isPrivacyProtected = () =>
      bossModeRef.current || Boolean(document.querySelector('dialog[aria-label="隐私保护"][open]'));
    const onLoaded = () => {
      if (Number.isFinite(v.duration) && v.duration > 0) {
        setActualDurationSec(v.duration);
      }
      if (current.start > 0 && (!Number.isFinite(v.duration) || current.start < v.duration - 1.5)) {
        v.currentTime = current.start;
      }
      if (isPrivacyProtected()) {
        if (!v.paused) v.pause();
        setPaused(true);
      } else {
        void v.play().catch(() => {});
      }
    };
    const onDurationChange = () => {
      if (Number.isFinite(v.duration) && v.duration > 0) {
        setActualDurationSec(v.duration);
      }
    };
    const onTime = () => {
      if (isFullPlay) {
        setClipElapsedSec(v.currentTime);
        if (mode === 'drama') {
          const lastPos = lastReportedPosRef.current;
          if (v.currentTime >= 3 && (lastPos < 0 || Math.abs(v.currentTime - lastPos) >= 8)) {
            const dur = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : current.dur || 0;
            flushDramaProgress(current, v.currentTime, dur, false);
          }
        }
        return;
      }
      const rel = Math.max(0, v.currentTime - current.start);
      setClipElapsedSec(rel);
      if (!advanced.current && current.dur > 0 && v.currentTime >= current.start + current.dur) {
        const ck = current.canonical_key || current.number;
        if (ck) {
          void sendShortsFeedback({
            canonical_key: ck,
            event: 'complete',
            watch_ms: Math.round(current.dur * 1000),
            heat_level: current.wave_slot || 'mid',
          }).catch(feedbackFailed);
        }
        goNext(true);
      }
    };
    const onEnded = () => {
      if (mode === 'cn_clips' && loopSingle) {
        v.currentTime = 0;
        setClipElapsedSec(0);
        if (isPrivacyProtected()) {
          if (!v.paused) v.pause();
          setPaused(true);
        } else {
          void v.play().catch(() => {});
        }
        return;
      }
      if (mode === 'drama') {
        const dur = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : current.dur || 0;
        flushDramaProgress(current, dur, dur, true);
        if (index + 1 < items.length) {
          goNext(true);
        } else {
          setPaused(true);
          pushToast(`《${activeDrama?.title || '本剧'}》全集已刷完！`, 'accent');
        }
        return;
      }
      if (!advanced.current) {
        const ck = current.canonical_key || current.number;
        if (ck) {
          const watchedMs = Math.round(
            (Number.isFinite(v.duration) && v.duration > 0 ? v.duration : current.dur || 25) * 1000,
          );
          void sendShortsFeedback({
            canonical_key: ck,
            event: 'complete',
            watch_ms: watchedMs,
            heat_level: current.wave_slot || 'mid',
          }).catch(feedbackFailed);
        }
        goNext(true);
      }
    };
    v.addEventListener('loadedmetadata', onLoaded);
    v.addEventListener('durationchange', onDurationChange);
    v.addEventListener('timeupdate', onTime);
    v.addEventListener('ended', onEnded);
    return () => {
      v.removeEventListener('loadedmetadata', onLoaded);
      v.removeEventListener('durationchange', onDurationChange);
      v.removeEventListener('timeupdate', onTime);
      v.removeEventListener('ended', onEnded);
    };
  }, [current, isFullPlay, mode, loopSingle, index, items.length, activeDrama, goNext, feedbackFailed, flushDramaProgress, pushToast]);

  const activeCueText = useMemo(() => {
    if (!current || current.hardsub || !current.cues || current.cues.length === 0) return '';
    const relMs = (isFullPlay ? Math.max(0, clipElapsedSec - current.start) : clipElapsedSec) * 1000;
    const hit = current.cues.find((c) => relMs >= c.s && relMs <= c.e);
    return hit ? hit.t : '';
  }, [current, clipElapsedSec, isFullPlay]);

  const activeCue = useMemo(() => splitCueLines(activeCueText), [activeCueText]);

  const touchStartYRef = useRef<number | null>(null);
  const [videoWaiting, setVideoWaiting] = useState(false);
  const [videoFailed, setVideoFailed] = useState(false);

  useEffect(() => {
    setVideoWaiting(false);
    setVideoFailed(false);
  }, [current?.meta_id, current?.file_key, current?.start, batchSeed, mode]);

  useEffect(() => {
    return () => {
      if (clickTimerRef.current) window.clearTimeout(clickTimerRef.current);
      if (burstTimerRef.current) window.clearTimeout(burstTimerRef.current);
    };
  }, []);

  // 只在有片段时接管舞台滚动，空态和其他浮层仍使用自己的滚动。
  const hasClip = Boolean(current);
  useEffect(() => {
    if (!hasClip) return;
    const html = document.documentElement;
    const body = document.body;
    const previous = [html.style.overflow, body.style.overflow];
    html.style.overflow = body.style.overflow = 'hidden';
    window.scrollTo(0, 0);
    return () => {
      html.style.overflow = previous[0];
      body.style.overflow = previous[1];
    };
  }, [hasClip]);

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage || !hasClip) return;
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.defaultPrevented || !(e.target instanceof Element)) return;
      if (e.target.closest('[data-shorts-drawer="true"], [role="dialog"], nav, aside')) return;
      e.preventDefault();
      const now = Date.now();
      if (now - lastWheelAtRef.current < 420 || Math.abs(e.deltaY) < 28) return;
      lastWheelAtRef.current = now;
      if (e.deltaY > 0) goNext(false);
      else goPrev();
    };
    stage.addEventListener('wheel', onWheel, { passive: false });
    return () => stage.removeEventListener('wheel', onWheel);
  }, [hasClip, goNext, goPrev]);

  const modeSwitcherNode = (
    <div
      role="tablist"
      aria-label="刷一刷频道切换"
      className="inline-flex items-center p-0.5 rounded-full bg-black/62 backdrop-blur-md border border-white/15 shrink-0"
    >
      {MODE_TABS.map((tab) => {
        const active = mode === tab.key;
        return (
          <button
            key={tab.key}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => switchMode(tab.key)}
            className={[
              'px-2.5 py-1 rounded-full text-[11px] transition-all cursor-pointer whitespace-nowrap',
              active
                ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold shadow-sm'
                : 'text-white/75 hover:text-white',
            ].join(' ')}
          >
            <span className="hidden sm:inline">{tab.label}</span>
            <span className="sm:hidden">{tab.shortLabel}</span>
          </button>
        );
      })}
    </div>
  );

  const scopeDialogNode = scopeOpen ? (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="配置刷一刷范围"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/72 backdrop-blur-md p-3 sm:p-4"
      onClick={() => setScopeOpen(false)}
    >
      <div
        className="w-full max-w-lg max-h-[86dvh] flex flex-col rounded-3xl bg-[#16121A]/96 border border-[var(--stroke-hi)] edge-light shadow-2xl overflow-hidden text-xs text-[var(--text-primary)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-2 px-5 py-3.5 border-b border-[var(--stroke)]">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="w-4 h-4 text-[var(--ink)]" />
            <h2 className="text-sm font-bold text-white">
              {mode === 'cn_clips' ? '国产小片 · 刷片范围' : '刷一刷范围设置'}
            </h2>
          </div>
          <button
            type="button"
            aria-label="关闭范围设置"
            onClick={() => setScopeOpen(false)}
            className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
          {/* 1. 片源模式 */}
          <div className="space-y-1.5">
            <div className="text-[11px] font-semibold text-[var(--text-dim)]">片源位置</div>
            {mode === 'cn_clips' ? (
              <div className="flex flex-wrap gap-1.5">
                <GlassCapsule
                  size="sm"
                  active={draftCnAllowCloud}
                  onClick={() => setDraftCnAllowCloud(true)}
                >
                  本地 + 云盘全部小片（推荐）
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={!draftCnAllowCloud}
                  onClick={() => setDraftCnAllowCloud(false)}
                >
                  仅本地极速小片
                </GlassCapsule>
              </div>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                <GlassCapsule
                  size="sm"
                  active={!draftPool.allow_cloud}
                  onClick={() => setDraftPool((p) => ({ ...p, allow_cloud: false }))}
                >
                  仅本地极速（默认，零卡顿）
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={Boolean(draftPool.allow_cloud)}
                  onClick={() => setDraftPool((p) => ({ ...p, allow_cloud: true }))}
                >
                  包含云盘片源
                </GlassCapsule>
              </div>
            )}
          </div>

          {/* 2. 我的片单 */}
          {smartGroups.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-[11px] font-semibold text-[var(--text-dim)]">我的片单</div>
              <div className="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto pr-1">
                <GlassCapsule
                  size="sm"
                  active={!draftPool.group_key}
                  onClick={() => setDraftPool((p) => ({ ...p, group_key: '' }))}
                >
                  全部片库
                </GlassCapsule>
                {smartGroups.map((g) => (
                  <GlassCapsule
                    key={g.group_key}
                    size="sm"
                    active={draftPool.group_key === g.group_key}
                    onClick={() =>
                      setDraftPool((p) => ({
                        ...p,
                        group_key: p.group_key === g.group_key ? '' : g.group_key,
                      }))
                    }
                  >
                    <span>{g.name}</span>
                    <span className="ml-1 opacity-65 tabular-nums">{g.item_count}</span>
                  </GlassCapsule>
                ))}
              </div>
            </div>
          )}

          {/* 3. 内容大类（仅长片高光模式可选；国产小片模式固定走国产自拍/小片段） */}
          {mode === 'highlights' && (clientConfig?.content_types?.length ?? 0) > 0 && (
            <div className="space-y-1.5">
              <div className="text-[11px] font-semibold text-[var(--text-dim)]">内容大类</div>
              <div className="flex flex-wrap gap-1.5">
                <GlassCapsule
                  size="sm"
                  active={!draftPool.content_type}
                  onClick={() => setDraftPool((p) => ({ ...p, content_type: '' }))}
                >
                  全部大类
                </GlassCapsule>
                {clientConfig!.content_types!.map((ct) => (
                  <GlassCapsule
                    key={ct.key}
                    size="sm"
                    active={draftPool.content_type === ct.key}
                    onClick={() =>
                      setDraftPool((p) => ({
                        ...p,
                        content_type: p.content_type === ct.key ? '' : ct.key,
                      }))
                    }
                  >
                    {ct.label}
                  </GlassCapsule>
                ))}
              </div>
            </div>
          )}

          {/* 4. 指定文件夹 */}
          {(clientConfig?.libraries?.length ?? 0) > 0 && (
            <div className="space-y-1.5">
              <div className="text-[11px] font-semibold text-[var(--text-dim)]">指定文件夹（可多选，留空不限）</div>
              <div className="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto pr-1">
                {clientConfig!.libraries!.map((lib) => {
                  const libKey = lib.key || String(lib.id);
                  const active = (draftPool.plib ?? []).includes(libKey);
                  return (
                    <GlassCapsule
                      key={lib.id}
                      size="sm"
                      active={active}
                      onClick={() =>
                        setDraftPool((p) => {
                          const cur = p.plib ?? [];
                          const next = cur.includes(libKey) ? cur.filter((x) => x !== libKey) : [...cur, libKey];
                          return { ...p, plib: next };
                        })
                      }
                    >
                      {lib.name}
                    </GlassCapsule>
                  );
                })}
              </div>
            </div>
          )}

          {/* 5. 观看状态 */}
          <div className="space-y-1.5">
            <div className="text-[11px] font-semibold text-[var(--text-dim)]">观看状态</div>
            <div className="flex flex-wrap gap-1.5">
              {([
                { key: '', label: '全部' },
                { key: 'unwatched', label: '只刷未看' },
                { key: 'fav', label: '只刷收藏' },
                { key: 'watched', label: '只刷已看' },
              ] as const).map((opt) => (
                <GlassCapsule
                  key={opt.key || 'all'}
                  size="sm"
                  active={(draftPool.pstate || '') === opt.key}
                  onClick={() => setDraftPool((p) => ({ ...p, pstate: opt.key }))}
                >
                  {opt.label}
                </GlassCapsule>
              ))}
            </div>
          </div>

          {/* 6. 演员、标签、年份与评分 */}
          <div className="grid grid-cols-2 gap-2.5">
            <label className="space-y-1">
              <span className="text-[11px] text-[var(--text-dim)]">
                {mode === 'cn_clips' ? '指定创作者' : '指定演员'}
              </span>
              <input
                type="text"
                value={draftPool.pactor || ''}
                onChange={(e) => setDraftPool((p) => ({ ...p, pactor: e.target.value }))}
                placeholder={mode === 'cn_clips' ? '输入创作者名…' : '输入演员名…'}
                className="w-full rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)] px-3 py-1.5 text-xs text-white placeholder:text-[var(--text-faint)] focus:border-[var(--ink)] focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="text-[11px] text-[var(--text-dim)]">标签关键词</span>
              <input
                type="text"
                value={draftPool.ptag || ''}
                onChange={(e) => setDraftPool((p) => ({ ...p, ptag: e.target.value }))}
                placeholder="如：制服、剧情…"
                className="w-full rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)] px-3 py-1.5 text-xs text-white placeholder:text-[var(--text-faint)] focus:border-[var(--ink)] focus:outline-none"
              />
            </label>
            <div className="space-y-1">
              <span className="text-[11px] text-[var(--text-dim)]">发行年份</span>
              <div className="flex items-center gap-1.5">
                <input
                  type="text"
                  inputMode="numeric"
                  maxLength={4}
                  value={draftPool.pyear_from || ''}
                  onChange={(e) => setDraftPool((p) => ({ ...p, pyear_from: e.target.value.replace(/\D/g, '') }))}
                  placeholder="起"
                  className="min-w-0 w-full rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)] px-2.5 py-1.5 text-xs text-white placeholder:text-[var(--text-faint)] focus:border-[var(--ink)] focus:outline-none"
                />
                <span className="text-[var(--text-dim)]">—</span>
                <input
                  type="text"
                  inputMode="numeric"
                  maxLength={4}
                  value={draftPool.pyear_to || ''}
                  onChange={(e) => setDraftPool((p) => ({ ...p, pyear_to: e.target.value.replace(/\D/g, '') }))}
                  placeholder="止"
                  className="min-w-0 w-full rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)] px-2.5 py-1.5 text-xs text-white placeholder:text-[var(--text-faint)] focus:border-[var(--ink)] focus:outline-none"
                />
              </div>
            </div>
            <div className="space-y-1">
              <span className="text-[11px] text-[var(--text-dim)]">作品最低分</span>
              <div className="flex flex-wrap gap-1">
                {[0, 4, 4.5].map((sc) => (
                  <GlassCapsule
                    key={sc}
                    size="sm"
                    active={(draftPool.pmin_score || 0) === sc}
                    onClick={() => setDraftPool((p) => ({ ...p, pmin_score: sc }))}
                  >
                    {sc === 0 ? '不限' : `≥${sc}`}
                  </GlassCapsule>
                ))}
              </div>
            </div>
          </div>

          {/* 7. 单段时长 */}
          {mode === 'highlights' && (
            <div className="space-y-1.5">
              <div className="text-[11px] font-semibold text-[var(--text-dim)]">每段试刷时长</div>
              <div className="flex flex-wrap gap-1.5">
                {[15, 25, 45].map((sec) => (
                  <GlassCapsule
                    key={sec}
                    size="sm"
                    active={(draftPool.dur || 25) === sec}
                    onClick={() => setDraftPool((p) => ({ ...p, dur: sec }))}
                  >
                    {sec} 秒{sec === 25 ? '（默认）' : ''}
                  </GlassCapsule>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 px-5 py-3 border-t border-[var(--stroke)] bg-black/25">
          <GlassCapsule
            size="sm"
            onClick={() => {
              const reset = { ...DEFAULT_SHORTS_POOL };
              setDraftPool(reset);
              setDraftCnAllowCloud(true);
              persistShortsPool(reset, true);
              setScopeOpen(false);
              pushToast('已恢复默认刷片范围', 'info');
            }}
          >
            <RotateCcw className="w-3.5 h-3.5" /> 恢复默认
          </GlassCapsule>
          <div className="flex items-center gap-2">
            <GlassCapsule size="sm" onClick={() => setScopeOpen(false)}>取消</GlassCapsule>
            <PrimaryCta
              size="sm"
              onClick={() => {
                persistShortsPool(
                  { ...draftPool, plib: [...(draftPool.plib ?? [])] },
                  mode === 'cn_clips' ? draftCnAllowCloud : undefined,
                );
                setScopeOpen(false);
                pushToast('已应用刷一刷范围', 'accent');
              }}
            >
              应用范围
            </PrimaryCta>
          </div>
        </div>
      </div>
    </div>
  ) : null;

  if (!isLoading && items.length === 0) {
    const btnCls =
      'inline-flex items-center gap-1.5 rounded-full border border-[var(--stroke)] bg-[var(--card)] px-4 py-2 text-sm text-inherit hover:bg-[var(--soft)] disabled:opacity-50 cursor-pointer';
    const emptyTitle = isError
      ? '加载失败'
      : mode === 'drama'
        ? '暂无可连刷的短剧'
        : mode === 'cn_clips'
          ? lockedCreatorId > 0
            ? '该创作者暂无可刷短片'
            : '当前范围下暂无国产小片'
          : activeScopeCount > 0
            ? '当前范围下暂无可刷片段'
            : '暂时没得刷';
    const emptyDesc = isError
      ? '未能获取内容，请重试或稍后再看'
      : mode === 'drama'
        ? '已入库并在线的短剧会自动按集连播，可前往「我的短剧」查看或补充剧集'
        : mode === 'cn_clips'
          ? lockedCreatorId > 0
            ? '可以取消创作者锁定，或开启云盘片源后继续刷国产小片'
            : '可前往「刷片范围」确认已开启云盘片源，或先去国产/网黄库看看'
          : activeScopeCount > 0
            ? '可以放宽筛选条件，或开启「包含云盘片源」后重试'
            : '当前暂无可刷的高光片段，可开启「包含云盘片源」或前往片库查看';

    return (
      <div className="flex min-h-[64vh] flex-col items-center justify-center gap-5 px-4">
        {modeSwitcherNode}
        <EmptyGlassState
          icon={mode === 'drama' ? <Clapperboard className="w-6 h-6" /> : <Flame className="w-6 h-6" />}
          title={emptyTitle}
          desc={emptyDesc}
        />
        <div className="flex flex-wrap items-center justify-center gap-3">
          {mode === 'drama' ? (
            <>
              <button type="button" className={btnCls} onClick={() => navigate('/dramas')}>
                <Clapperboard className="w-4 h-4 text-[var(--ink)]" />
                <span>去我的短剧</span>
              </button>
              <button type="button" className={btnCls} onClick={() => switchMode('highlights')}>
                <Film className="w-4 h-4" />
                <span>切回长片高光</span>
              </button>
            </>
          ) : (
            <>
              {mode === 'cn_clips' && lockedCreatorId > 0 && (
                <button
                  type="button"
                  className={btnCls}
                  onClick={() => lockToCreator(0, '')}
                >
                  <X className="w-4 h-4 text-[var(--ink)]" />
                  <span>取消只刷该创作者</span>
                </button>
              )}
              <button type="button" className={btnCls} onClick={openScopeDialog}>
                <SlidersHorizontal className="w-4 h-4 text-[var(--ink)]" />
                <span>调整刷片范围</span>
              </button>
              {activeScopeCount > 0 && (
                <button
                  type="button"
                  className={btnCls}
                  onClick={() => persistShortsPool({ ...DEFAULT_SHORTS_POOL }, true)}
                >
                  <RotateCcw className="w-4 h-4" />
                  <span>恢复默认范围</span>
                </button>
              )}
              <button
                type="button"
                className={btnCls}
                onClick={() => navigate(mode === 'cn_clips' ? '/influencers' : '/library')}
              >
                <ExternalLink className="w-4 h-4" />
                <span>{mode === 'cn_clips' ? '去国产/网黄' : '去片库'}</span>
              </button>
            </>
          )}
          {isError && (
            <button
              type="button"
              className={btnCls}
              disabled={isFetching}
              onClick={() => {
                void refetch();
              }}
            >
              <RefreshCw className={`w-4 h-4 ${isFetching ? 'animate-spin' : ''}`} />
              <span>{isFetching ? '重试中...' : '重试'}</span>
            </button>
          )}
        </div>
        {scopeDialogNode}
      </div>
    );
  }

  const liked = current ? isLiked(current) : false;
  const faved = current ? Boolean(favMap[current.meta_id]) : false;
  const posterUrl = transport.resolveMediaUrl(current?.cover || current?.thumb || current?.poster);
  const rawSignedStream = current
    ? current.play_direct || current.play_remux || transport.resolvePlayUrl(current.meta_id, current.file_key)
    : '';
  const streamUrl = current && !transport.isDemoMode() ? transport.resolveMediaUrl(rawSignedStream) : '';
  const sliderMax = isFullPlay ? Math.max(1, effectiveDurMax || Math.max(clipElapsedSec + 1, 1)) : Math.max(1, current?.dur || 25);
  const curProgress = Math.min(sliderMax, Math.max(0, clipElapsedSec));
  const chapters = mode === 'highlights' && chaptersData?.status === 'ok' ? chaptersData.chapters || [] : [];

  const handleCanvasClick = () => {
    if (!current) return;
    if (mode === 'drama') {
      togglePlayPause();
      return;
    }
    if (clickTimerRef.current) {
      window.clearTimeout(clickTimerRef.current);
      clickTimerRef.current = null;
      toggleLike(current, true);
      setHeartBurst(true);
      if (burstTimerRef.current) window.clearTimeout(burstTimerRef.current);
      burstTimerRef.current = window.setTimeout(() => setHeartBurst(false), 680);
      return;
    }
    clickTimerRef.current = window.setTimeout(() => {
      clickTimerRef.current = null;
      togglePlayPause();
    }, 220);
  };

  const handleTouchStart: React.TouchEventHandler<HTMLDivElement> = (e) => {
    if (e.touches.length !== 1) return;
    touchStartYRef.current = e.touches[0].clientY;
  };

  const handleTouchEnd: React.TouchEventHandler<HTMLDivElement> = (e) => {
    if (touchStartYRef.current === null || e.changedTouches.length === 0) return;
    const dy = e.changedTouches[0].clientY - touchStartYRef.current;
    touchStartYRef.current = null;
    if (Math.abs(dy) < 48) return;
    if (dy < 0) goNext(false);
    else goPrev();
  };

  // 构建桌面伴随队列预览（长片高光 / 国产小片）
  const upNextEntries =
    mode !== 'drama' && items.length > 1
      ? Array.from({ length: Math.min(8, items.length) }, (_, offset) => {
          const idx = (index + offset) % items.length;
          return { idx, item: items[idx], isCurrent: offset === 0 };
        })
      : [];

  const dramaWatchedCount =
    mode === 'drama'
      ? dramaItems.filter(
          (it) => it.finished || localFinishedKeys[`${it.meta_id}:${it.file_key || ''}`],
        ).length
      : 0;

  const dramaSheetNode =
    dramaSheetOpen && mode === 'drama' && activeDrama ? (
      <div
        role="dialog"
        aria-modal="true"
        aria-label="短剧选集"
        className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/72 backdrop-blur-md p-0 sm:p-4"
        onClick={() => setDramaSheetOpen(false)}
      >
        <div
          className="w-full max-w-xl max-h-[82dvh] flex flex-col rounded-t-3xl sm:rounded-3xl bg-[#16121A]/96 border border-[var(--stroke-hi)] edge-light shadow-2xl overflow-hidden text-xs text-[var(--text-primary)]"
          onClick={(e) => e.stopPropagation()}
        >
          <div className="flex items-center justify-between gap-2 px-4 sm:px-5 py-3.5 border-b border-[var(--stroke)]">
            <div className="flex items-center gap-2 min-w-0">
              <ListVideo className="w-4 h-4 text-[var(--ink)] shrink-0" />
              <div className="min-w-0">
                <h2 className="text-sm font-bold text-white truncate">{activeDrama.title}</h2>
                <div className="text-[11px] text-[var(--text-dim)] tabular-nums">
                  当前第 {index + 1} / {dramaItems.length} 集 · 已看 {dramaWatchedCount} 集
                </div>
              </div>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              <GlassCapsule
                size="sm"
                onClick={() => {
                  setDramaSheetOpen(false);
                  navigate(`/dramas/${encodeURIComponent(activeDrama.key)}`);
                }}
              >
                <Clapperboard className="w-3 h-3 text-[var(--ink)]" />
                <span>前往剧集详情页</span>
              </GlassCapsule>
              <button
                type="button"
                aria-label="关闭短剧选集"
                onClick={() => setDramaSheetOpen(false)}
                className="p-1.5 rounded-full text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain p-4 space-y-5">
            <div className="space-y-2">
              <div className="flex items-center justify-between text-[11px] font-semibold text-white/80">
                <span className="inline-flex items-center gap-1.5">
                  <ListVideo className="w-3.5 h-3.5 text-[var(--ink)]" /> 本剧选集
                </span>
                <span className="text-[10px] text-[var(--text-dim)] tabular-nums">
                  点击原地切集
                </span>
              </div>
              <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
                {dramaItems.map((ep, epIdx) => {
                  const isCurrentEp = epIdx === index;
                  const isDone = Boolean(
                    ep.finished || localFinishedKeys[`${ep.meta_id}:${ep.file_key || ''}`],
                  );
                  const compactLabel = formatCompactEpisodeLabel(ep, epIdx);
                  const fullLabel = ep.episode_label || compactLabel;
                  return (
                    <button
                      key={`sheet-${ep.meta_id}-${ep.file_key || epIdx}`}
                      type="button"
                      title={fullLabel}
                      onClick={() => {
                        jumpToEpisode(epIdx);
                        setDramaSheetOpen(false);
                      }}
                      className={[
                        'relative px-2.5 py-2 rounded-xl border text-left transition-colors cursor-pointer',
                        isCurrentEp
                          ? 'bg-[var(--soft)]/80 border-[var(--accent)]/70 text-white'
                          : isDone
                            ? 'bg-emerald-500/[0.08] hover:bg-emerald-500/[0.15] border-emerald-400/25 text-white/80'
                            : 'bg-white/[0.03] hover:bg-white/[0.08] border-white/[0.06] text-white/85',
                      ].join(' ')}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-[11px] font-semibold truncate tabular-nums">
                          {compactLabel}
                        </span>
                        {isCurrentEp ? (
                          <Play className="w-3 h-3 text-[var(--ink)] fill-[var(--ink)] shrink-0" />
                        ) : isDone ? (
                          <Check className="w-3 h-3 text-emerald-300 shrink-0" />
                        ) : null}
                      </div>
                      <div className="text-[9px] text-[var(--text-dim)] truncate mt-0.5 tabular-nums">
                        {isCurrentEp
                          ? '正在播放'
                          : isDone
                            ? '已看完'
                            : ep.start > 0
                              ? `续播 ${formatTime(ep.start)}`
                              : ep.dur > 0
                                ? formatTime(ep.dur)
                                : '未看'}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>

            {playableDramas.length > 1 ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between text-[11px] font-semibold text-white/80">
                  <span className="inline-flex items-center gap-1.5">
                    <Clapperboard className="w-3.5 h-3.5 text-[var(--ink)]" /> 切换其他短剧
                  </span>
                  <span className="text-[10px] text-[var(--text-dim)] tabular-nums">
                    {playableDramas.length} 部可刷
                  </span>
                </div>
                <div className="space-y-1.5">
                  {playableDramas.map((d) => {
                    const active = d.key === activeDrama.key;
                    return (
                      <button
                        key={`sheet-drama-${d.key}`}
                        type="button"
                        onClick={() => {
                          selectDrama(d.key);
                          setDramaSheetOpen(false);
                        }}
                        className={[
                          'w-full flex items-center gap-2.5 p-1.5 rounded-xl border text-left transition-colors cursor-pointer',
                          active
                            ? 'bg-[var(--soft)]/65 border-[var(--accent)]/60'
                            : 'bg-white/[0.025] hover:bg-white/[0.06] border-white/[0.05]',
                        ].join(' ')}
                      >
                        <div className="w-10 h-12 rounded-lg overflow-hidden bg-black/50 shrink-0 flex items-center justify-center">
                          {d.poster_url && !dramaPosterFailed[d.poster_url] ? (
                            <img
                              key={d.poster_url}
                              ref={(img) => {
                                if (img && img.complete && img.naturalWidth === 0 && d.poster_url) {
                                  const failedUrl = d.poster_url;
                                  queueMicrotask(() => markDramaPosterFailed(failedUrl));
                                }
                              }}
                              src={transport.resolveMediaUrl(d.poster_url)}
                              alt=""
                              onLoad={(e) => {
                                if (e.currentTarget.naturalWidth === 0 && d.poster_url) {
                                  markDramaPosterFailed(d.poster_url);
                                }
                              }}
                              onError={() => {
                                if (d.poster_url) markDramaPosterFailed(d.poster_url);
                              }}
                              className="w-full h-full object-cover"
                            />
                          ) : (
                            <Clapperboard className="w-4 h-4 text-white/40" />
                          )}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="text-xs font-medium text-white/95 truncate">{d.title}</div>
                          <div className="text-[10px] text-[var(--text-dim)] mt-0.5 tabular-nums">
                            共 {d.available || d.episodes.length} 集可播
                            {d.resume ? ` · 续看 ${d.resume.episode_label || ''}` : ''}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </div>
    ) : null;

  return (
    <div
      ref={stageRef}
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
      className="relative h-[calc(100dvh-152px)] lg:h-[calc(100vh-88px)] min-h-[480px] w-full flex items-center justify-center lg:items-stretch lg:gap-3.5 touch-pan-x overscroll-none"
    >
      <AmbientBackdrop
        dominant={current?.palette?.dominant}
        secondary={current?.palette?.secondary}
      />

      {isLoading ? (
        <div className="w-full max-w-[440px] lg:max-w-none flex-1 h-full rounded-[24px] bg-white/[0.04] border border-[var(--stroke)] animate-pulse flex flex-col items-center justify-center gap-3 text-xs text-[var(--text-dim)]">
          {modeSwitcherNode}
          <span>
            {mode === 'drama'
              ? '正在加载可连刷短剧…'
              : mode === 'cn_clips'
                ? '正在加载国产小片流…'
                : '正在为你挑选高光片段…'}
          </span>
        </div>
      ) : current ? (
        <>
          {/* 主沉浸视频舞台：移动端保持居中竖卡，桌面端直接铺满大画幅剧场 */}
          <div className="relative w-full max-w-[440px] lg:max-w-none lg:flex-1 min-w-0 h-full max-h-[780px] lg:max-h-none rounded-[26px] lg:rounded-[24px] overflow-hidden border border-[var(--stroke-hi)] shadow-[0_28px_80px_rgba(0,0,0,0.75)] bg-black select-none">
            {/* 模糊封面氛围底 */}
            {posterUrl ? (
              <img
                key={`bg-${posterUrl}`}
                src={posterUrl}
                alt=""
                onError={(e) => {
                  e.currentTarget.style.display = 'none';
                }}
                className="absolute inset-0 w-full h-full object-cover blur-3xl scale-125 opacity-45"
              />
            ) : null}

            {/* 媒体层（单击暂停/继续 · 双击爱心爆发） */}
            <div onClick={handleCanvasClick} className="relative z-10 w-full h-full cursor-pointer">
              {streamUrl && !videoFailed ? (
                <video
                  key={`${mode}-${current.meta_id}-${current.file_key || ''}-${current.start}-${batchSeed}`}
                  ref={videoRef}
                  src={streamUrl}
                  muted={muted}
                  playsInline
                  autoPlay={!bossMode}
                  onPlay={() => setPaused(false)}
                  onPause={(e) => {
                    if (!e.currentTarget.ended) setPaused(true);
                  }}
                  onVolumeChange={(e) => setMuted(e.currentTarget.muted)}
                  onSeeked={(e) => {
                    if (
                      pendingSeekTimeRef.current &&
                      Math.abs(e.currentTarget.currentTime - pendingSeekTimeRef.current.target) < 0.8
                    ) {
                      pendingSeekTimeRef.current = null;
                    }
                  }}
                  onWaiting={() => setVideoWaiting(true)}
                  onCanPlay={() => setVideoWaiting(false)}
                  onPlaying={() => setVideoWaiting(false)}
                  onError={() => {
                    setVideoWaiting(false);
                    setVideoFailed(true);
                  }}
                  className="w-full h-full object-contain"
                />
              ) : (
                <div className="w-full h-full flex flex-col items-center justify-center gap-3 p-6">
                  {posterUrl ? (
                    <img
                      key={`cover-${posterUrl}`}
                      src={posterUrl}
                      alt={current.title}
                      onError={(e) => {
                        e.currentTarget.style.display = 'none';
                      }}
                      className="max-h-[78%] max-w-[92%] rounded-2xl shadow-2xl object-contain"
                    />
                  ) : null}
                  {videoFailed ? (
                    <div className="px-3.5 py-2 rounded-2xl bg-black/75 border border-white/15 text-xs text-white/90 flex items-center gap-3">
                      <span>{mode === 'drama' ? '当前集暂不可播' : '当前片段暂不可播'}</span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          goNext(false);
                        }}
                        className="text-[var(--ink)] font-semibold hover:underline cursor-pointer"
                      >
                        {mode === 'drama' ? '切下一集 →' : '切下一条 →'}
                      </button>
                    </div>
                  ) : null}
                </div>
              )}

              {videoWaiting && !videoFailed && !paused ? (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                  <div className="px-3.5 py-1.5 rounded-full bg-black/65 backdrop-blur-md border border-white/15 text-xs text-white/90">
                    缓冲中…
                  </div>
                </div>
              ) : null}

              {paused ? (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                  <div className="w-16 h-16 rounded-full bg-black/55 backdrop-blur-md border border-white/20 flex items-center justify-center">
                    <Play className="w-7 h-7 text-white fill-white ml-0.5" />
                  </div>
                </div>
              ) : null}

              {heartBurst ? (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center animate-ping">
                  <Heart className="w-20 h-20 fill-[var(--accent)] text-[var(--accent)] drop-shadow-[0_0_24px_rgba(217,83,130,0.85)]" />
                </div>
              ) : null}
            </div>

            {/* 顶部轻悬浮条：3 频道切换 + 进度/锁定状态 + 右侧工具 */}
            <div className="absolute top-3.5 inset-x-3.5 sm:inset-x-4 z-30 flex items-center justify-between gap-2 text-[11px] text-white/85">
              <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                {modeSwitcherNode}
                <span className="hidden md:inline-flex px-2.5 py-1 rounded-full bg-black/55 backdrop-blur-md border border-white/12 tabular-nums truncate max-w-[200px]">
                  {mode === 'drama'
                    ? `${current.episode_label || `第${index + 1}集`} · ${index + 1}/${items.length}`
                    : `${index + 1} / ${items.length}${current.chapter_title ? ` · ${current.chapter_title}` : isFullPlay ? ' · 完整播' : ''}`}
                </span>
                {mode === 'cn_clips' && lockedCreatorId > 0 ? (
                  <button
                    type="button"
                    onClick={() => lockToCreator(0, '')}
                    title="点击取消创作者锁定"
                    className="px-2.5 py-1 rounded-full bg-[var(--soft)]/90 border border-[rgba(var(--ink-rgb),0.45)] text-[var(--ink)] font-medium inline-flex items-center gap-1 cursor-pointer max-w-[160px]"
                  >
                    <UserCheck className="w-3 h-3 shrink-0" />
                    <span className="truncate">{lockedCreatorName || current.actor || '指定创作者'}</span>
                    <X className="w-3 h-3 shrink-0" />
                  </button>
                ) : null}
                {muted ? (
                  <button
                    type="button"
                    aria-label="点击开启声音"
                    title="点击开启声音"
                    onClick={() => setMuted(false)}
                    className="px-2.5 py-1 rounded-full bg-black/65 hover:bg-black/80 backdrop-blur-md border border-white/20 text-white inline-flex items-center gap-1 cursor-pointer shrink-0"
                  >
                    <VolumeX className="w-3 h-3 text-[var(--ink)]" />
                    <span className="hidden sm:inline">点击开声</span>
                  </button>
                ) : null}
              </div>

              <div className="flex items-center gap-1.5 shrink-0">
                {mode === 'drama' ? (
                  <>
                    {playableDramas.length > 1 ? (
                      <button
                        type="button"
                        onClick={cycleNextDrama}
                        title="切换到下一部短剧"
                        className="px-2.5 py-1 rounded-full bg-black/55 hover:bg-black/75 backdrop-blur-md border border-white/12 inline-flex items-center gap-1 cursor-pointer"
                      >
                        <Shuffle className="w-3 h-3 text-[var(--ink)]" />
                        <span>换一部剧</span>
                      </button>
                    ) : null}
                    {activeDrama ? (
                      <button
                        type="button"
                        onClick={() => navigate(`/dramas/${encodeURIComponent(activeDrama.key)}`)}
                        className="hidden sm:inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-black/55 hover:bg-black/75 backdrop-blur-md border border-white/12 cursor-pointer"
                      >
                        <Clapperboard className="w-3 h-3" />
                        <span>剧集页</span>
                      </button>
                    ) : null}
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={openScopeDialog}
                      aria-label="调整刷片范围"
                      title="配置刷一刷片源、片单、大类、状态与时长范围"
                      className={[
                        'px-2.5 py-1 rounded-full backdrop-blur-md border inline-flex items-center gap-1.5 cursor-pointer max-w-[180px]',
                        activeScopeCount > 0
                          ? 'bg-[var(--soft)]/90 border-[rgba(var(--ink-rgb),0.5)] text-[var(--ink)] font-medium'
                          : 'bg-black/55 hover:bg-black/75 border-white/12 text-white/90',
                      ].join(' ')}
                    >
                      <SlidersHorizontal className="w-3 h-3 shrink-0" />
                      <span className="truncate hidden sm:inline">
                        {activeScopeCount > 0 ? activeScopeLabel || `范围 (${activeScopeCount})` : '刷片范围'}
                      </span>
                    </button>
                    <button
                      type="button"
                      aria-label="换一批"
                      title="换一批"
                      onClick={() => {
                        setIndex(0);
                        setBatchSeed((s) => s + 1);
                      }}
                      className="px-2.5 py-1 rounded-full bg-black/55 hover:bg-black/75 backdrop-blur-md border border-white/12 inline-flex items-center gap-1 cursor-pointer"
                    >
                      <RefreshCw className={`w-3 h-3 ${isFetching ? 'animate-spin' : ''}`} />
                      <span className="hidden sm:inline">换一批</span>
                    </button>
                  </>
                )}
                <button
                  type="button"
                  onClick={() => setDrawerOpen((o) => !o)}
                  title={drawerOpen ? '收起侧栏 (I)' : '展开侧栏 (I)'}
                  className="hidden lg:inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-black/55 hover:bg-black/75 backdrop-blur-md border border-white/12 cursor-pointer"
                >
                  {drawerOpen ? <PanelRightClose className="w-3.5 h-3.5" /> : <PanelRightOpen className="w-3.5 h-3.5" />}
                  <span>{drawerOpen ? '纯净全屏' : mode === 'drama' ? '展开选集' : '展开侧栏'}</span>
                </button>
              </div>
            </div>

            {/* 桌面端居中内嵌双语字幕 */}
            {activeCue.primary ? (
              <div
                className={[
                  'pointer-events-none absolute inset-x-6 z-30 flex justify-center',
                  drawerOpen ? 'hidden lg:flex lg:bottom-11' : 'hidden lg:flex lg:bottom-24',
                ].join(' ')}
              >
                <div className="max-w-2xl px-4 py-2 rounded-2xl bg-black/72 backdrop-blur-md border border-white/12 text-center shadow-lg">
                  <div className="text-sm font-semibold text-white leading-snug whitespace-pre-line">
                    {activeCue.primary}
                  </div>
                  {activeCue.secondary ? (
                    <div className="text-xs text-white/75 leading-snug mt-0.5 whitespace-pre-line">
                      {activeCue.secondary}
                    </div>
                  ) : null}
                </div>
              </div>
            ) : null}

            {/* 桌面端右侧极简贴边切条/切集箭头 */}
            <div className="hidden lg:flex absolute right-3.5 top-1/2 -translate-y-1/2 z-30 flex-col items-center gap-2">
              <GlassIconButton
                round
                title={mode === 'drama' ? '上一集 (↑)' : '上一条 (↑)'}
                disabled={index === 0}
                onClick={goPrev}
              >
                <ChevronUp className="w-4 h-4" />
              </GlassIconButton>
              <GlassIconButton
                round
                title={mode === 'drama' ? '下一集 (↓)' : '下一条 (↓)'}
                disabled={mode === 'drama' && index >= items.length - 1}
                onClick={() => goNext(false)}
              >
                <ChevronDown className="w-4 h-4" />
              </GlassIconButton>
            </div>

            {/* 桌面端展开侧栏时的底部极简进度条 */}
            {drawerOpen ? (
              <div className="hidden lg:flex absolute inset-x-0 bottom-0 z-30 px-4 pb-3 pt-8 bg-gradient-to-t from-black/80 via-black/30 to-transparent items-center gap-3">
                <button
                  type="button"
                  onClick={togglePlayPause}
                  className="text-white/90 hover:text-white cursor-pointer"
                  title={paused ? '继续 (Space)' : '暂停 (Space)'}
                >
                  {paused ? <Play className="w-4 h-4 fill-white" /> : <Pause className="w-4 h-4" />}
                </button>
                <span className="text-[11px] text-white/80 tabular-nums shrink-0">
                  {formatTime(isFullPlay ? curProgress : current.start + curProgress)}
                </span>
                <input
                  type="range"
                  min={0}
                  max={sliderMax}
                  step={0.2}
                  value={curProgress}
                  aria-label="播放进度"
                  onChange={(e) => {
                    const nextVal = Number(e.target.value);
                    pendingSeekTimeRef.current = null;
                    setClipElapsedSec(nextVal);
                    if (videoRef.current) {
                      videoRef.current.currentTime = isFullPlay ? nextVal : current.start + nextVal;
                    }
                  }}
                  className="flex-1 h-1 accent-[var(--accent)] cursor-pointer"
                />
                <span className="text-[11px] text-white/65 tabular-nums shrink-0">
                  {isFullPlay
                    ? effectiveDurMax > 0
                      ? formatTime(effectiveDurMax)
                      : '完整播'
                    : `${Math.floor(curProgress)}s / ${Math.floor(sliderMax)}s`}
                </span>
                {mode === 'cn_clips' ? (
                  <button
                    type="button"
                    onClick={() => setLoopSingle((v) => !v)}
                    className={`cursor-pointer transition-colors ${loopSingle ? 'text-[var(--ink)]' : 'text-white/75 hover:text-white'}`}
                    title={loopSingle ? '已开启单条循环' : '单条循环'}
                  >
                    <Repeat1 className="w-4 h-4" />
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => setMuted((v) => !v)}
                  className="text-white/85 hover:text-white cursor-pointer"
                  title={muted ? '开声 (M)' : '静音 (M)'}
                >
                  {muted ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}
                </button>
              </div>
            ) : null}

            {/* 移动端全套叠层 + 桌面收起侧栏时的精简底部条 */}
            <div className={drawerOpen ? 'lg:hidden' : ''}>
              <div className="pointer-events-none absolute inset-x-0 bottom-0 h-60 bg-gradient-to-t from-black/95 via-black/55 to-transparent z-20" />

              <div className="absolute left-4 right-16 bottom-5 z-30 space-y-2">
                {activeCue.primary ? (
                  <div className="lg:hidden px-3 py-1.5 rounded-xl bg-black/68 backdrop-blur-md border border-white/15 leading-snug">
                    <div className="text-xs font-medium text-[var(--gold)] whitespace-pre-line">{activeCue.primary}</div>
                    {activeCue.secondary ? (
                      <div className="text-[11px] text-white/75 mt-0.5 whitespace-pre-line">{activeCue.secondary}</div>
                    ) : null}
                  </div>
                ) : null}

                <div className="flex items-center gap-2 flex-wrap">
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                    {mode === 'drama' ? current.episode_label || `第 ${index + 1} 集` : current.number}
                  </span>
                  <span className="text-[11px] text-white/80 tabular-nums">
                    {isFullPlay
                      ? `${formatTime(curProgress)} / ${effectiveDurMax > 0 ? formatTime(effectiveDurMax) : '完整播'}`
                      : `原片 ${formatTime(current.start + curProgress)} · ${Math.floor(curProgress)}s / ${Math.floor(sliderMax)}s`}
                  </span>
                </div>

                <div className="text-sm font-semibold text-white line-clamp-2 pill-shadow-text">
                  {current.title}
                </div>

                <div className="py-1">
                  <input
                    type="range"
                    min={0}
                    max={sliderMax}
                    step={0.2}
                    value={curProgress}
                    aria-label="播放进度"
                    onChange={(e) => {
                      const nextVal = Number(e.target.value);
                      pendingSeekTimeRef.current = null;
                      setClipElapsedSec(nextVal);
                      if (videoRef.current) {
                        videoRef.current.currentTime = isFullPlay ? nextVal : current.start + nextVal;
                      }
                    }}
                    className="w-full h-1.5 accent-[var(--accent)] cursor-pointer"
                  />
                </div>

                <div className="flex items-center gap-2 pt-0.5 flex-wrap">
                  <GlassCapsule size="sm" onClick={() => jumpToFullMovie()}>
                    <ExternalLink className="w-3 h-3" /> {mode === 'drama' ? '全屏精看' : '接着看正片'}
                  </GlassCapsule>
                  {mode === 'drama' && activeDrama ? (
                    <GlassCapsule size="sm" onClick={() => setDramaSheetOpen(true)}>
                      <ListVideo className="w-3 h-3" /> 选集 ({index + 1}/{items.length})
                    </GlassCapsule>
                  ) : mode === 'cn_clips' && current.actor_id ? (
                    <GlassCapsule
                      size="sm"
                      active={lockedCreatorId === current.actor_id}
                      onClick={() =>
                        lockedCreatorId === current.actor_id
                          ? lockToCreator(0, '')
                          : lockToCreator(current.actor_id!, current.actor || '')
                      }
                    >
                      <UserCheck className="w-3 h-3" />
                      {lockedCreatorId === current.actor_id ? '取消只刷她' : '只刷她'}
                    </GlassCapsule>
                  ) : (
                    <GlassCapsule size="sm" onClick={() => navigate(`/item/${current.meta_id}`)}>
                      详情页
                    </GlassCapsule>
                  )}
                </div>
              </div>

              {/* 移动端 & 桌面纯全屏态右侧操作列 */}
              <div className="absolute right-3 bottom-6 z-30 flex flex-col items-center gap-3">
                {mode !== 'drama' && current.actor ? (
                  <button
                    type="button"
                    title={current.actor}
                    onClick={() => current.actor_id && navigate(`/actors/${current.actor_id}`)}
                    className="w-11 h-11 rounded-full overflow-hidden border-2 border-[var(--accent-2)] shadow-lg cursor-pointer bg-[#221A2B] flex items-center justify-center text-xs font-bold text-white"
                  >
                    {current.actor_img && !actorImgFailed[current.actor_img] ? (
                      <img
                        src={transport.resolveMediaUrl(current.actor_img)}
                        alt={current.actor}
                        onLoad={(e) => {
                          if (e.currentTarget.naturalWidth === 0 && current.actor_img) {
                            setActorImgFailed((prev) => ({ ...prev, [current.actor_img!]: true }));
                          }
                        }}
                        onError={() => {
                          if (current.actor_img) {
                            setActorImgFailed((prev) => ({ ...prev, [current.actor_img!]: true }));
                          }
                        }}
                        className="w-full h-full object-cover object-top"
                      />
                    ) : (
                      <span>{current.actor.slice(0, 1)}</span>
                    )}
                  </button>
                ) : null}

                {mode === 'cn_clips' ? (
                  <>
                    <GlassIconButton
                      round
                      active={faved}
                      title={faved ? '已收藏' : '一键收藏'}
                      onClick={() => void handleToggleFavorite(current)}
                      className="!w-11 !h-11"
                    >
                      <Bookmark className={`w-5 h-5 ${faved ? 'fill-[var(--gold)] text-[var(--gold)]' : ''}`} />
                    </GlassIconButton>
                    <GlassIconButton
                      round
                      active={loopSingle}
                      title={loopSingle ? '关闭单条循环' : '单条循环'}
                      onClick={() => setLoopSingle((v) => !v)}
                      className="!w-11 !h-11"
                    >
                      <Repeat1 className={`w-5 h-5 ${loopSingle ? 'text-[var(--ink)]' : ''}`} />
                    </GlassIconButton>
                  </>
                ) : null}

                {mode !== 'drama' ? (
                  <GlassIconButton
                    round
                    active={liked}
                    title="点赞升温 (L)"
                    onClick={() => toggleLike(current)}
                    className="!w-11 !h-11"
                  >
                    <Heart className={`w-5 h-5 ${liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                  </GlassIconButton>
                ) : null}

                <GlassIconButton
                  round
                  title={paused ? '继续 (Space)' : '暂停 (Space)'}
                  onClick={togglePlayPause}
                  className="!w-11 !h-11"
                >
                  {paused ? <Play className="w-4 h-4" /> : <Pause className="w-4 h-4" />}
                </GlassIconButton>

                <GlassIconButton
                  round
                  title={muted ? '开启声音 (M)' : '静音 (M)'}
                  onClick={() => setMuted((v) => !v)}
                  className="!w-11 !h-11"
                >
                  {muted ? <VolumeX className="w-5 h-5" /> : <Volume2 className="w-5 h-5" />}
                </GlassIconButton>

                <div className="flex flex-col gap-1.5 pt-1 lg:hidden">
                  <GlassIconButton round title="上一条 (↑)" disabled={index === 0} onClick={goPrev}>
                    <ChevronUp className="w-4 h-4" />
                  </GlassIconButton>
                  <GlassIconButton
                    round
                    title="下一条 (↓)"
                    disabled={mode === 'drama' && index >= items.length - 1}
                    onClick={() => goNext(false)}
                  >
                    <ChevronDown className="w-4 h-4" />
                  </GlassIconButton>
                </div>
              </div>
            </div>
          </div>

          {/* 桌面端右侧常驻可折叠工作台：按频道切换「短剧选集」「国产小片流」「高光挑片」 */}
          {drawerOpen ? (
            <aside
              data-shorts-drawer="true"
              className="hidden lg:flex flex-col w-[344px] xl:w-[376px] shrink-0 h-full rounded-[24px] glass-card border border-[var(--stroke)] overflow-hidden"
            >
              {mode === 'drama' && activeDrama ? (
                <>
                  {/* 短剧模式顶部剧集信息卡 */}
                  <div className="p-4 space-y-3 border-b border-white/[0.07]">
                    <div className="flex items-start gap-3">
                      {activeDrama.poster_url && !dramaPosterFailed[activeDrama.poster_url] ? (
                        <img
                          key={activeDrama.poster_url}
                          ref={(img) => {
                            if (img && img.complete && img.naturalWidth === 0 && activeDrama.poster_url) {
                              const failedUrl = activeDrama.poster_url;
                              queueMicrotask(() => markDramaPosterFailed(failedUrl));
                            }
                          }}
                          src={transport.resolveMediaUrl(activeDrama.poster_url)}
                          alt={activeDrama.title}
                          onLoad={(e) => {
                            if (e.currentTarget.naturalWidth === 0 && activeDrama.poster_url) {
                              markDramaPosterFailed(activeDrama.poster_url);
                            }
                          }}
                          onError={() => {
                            if (activeDrama.poster_url) markDramaPosterFailed(activeDrama.poster_url);
                          }}
                          className="w-12 h-16 rounded-xl object-cover border border-white/10 shrink-0"
                        />
                      ) : (
                        <div className="w-12 h-16 rounded-xl bg-[var(--soft)]/60 border border-white/10 flex items-center justify-center shrink-0">
                          <Clapperboard className="w-5 h-5 text-[var(--ink)]" />
                        </div>
                      )}
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[var(--soft)] text-[var(--ink)]">
                            {current.episode_label || `第 ${index + 1} 集`}
                          </span>
                          <span className="text-[10px] text-[var(--text-dim)] tabular-nums">
                            已看 {dramaWatchedCount} / {dramaItems.length} 集
                          </span>
                        </div>
                        <h2 className="text-sm font-semibold text-white leading-snug line-clamp-2">
                          {activeDrama.title}
                        </h2>
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <PrimaryCta size="sm" className="flex-1 justify-center" onClick={() => jumpToFullMovie()}>
                        <ExternalLink className="w-3.5 h-3.5" /> 全屏精看本集
                      </PrimaryCta>
                      <GlassIconButton
                        round
                        title="短剧详情与追更"
                        onClick={() => navigate(`/dramas/${encodeURIComponent(activeDrama.key)}`)}
                      >
                        <Info className="w-4 h-4" />
                      </GlassIconButton>
                    </div>
                  </div>

                  {/* 短剧选集 + 换剧抽屉 */}
                  <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain p-4 space-y-5">
                    <div className="space-y-2">
                      <div className="flex items-center justify-between text-[11px] font-semibold text-white/80">
                        <span className="inline-flex items-center gap-1.5">
                          <ListVideo className="w-3.5 h-3.5 text-[var(--ink)]" /> 本剧选集（播完自动连下一集）
                        </span>
                        <span className="text-[10px] text-[var(--text-dim)] tabular-nums">
                          {index + 1} / {dramaItems.length}
                        </span>
                      </div>
                      <div className="grid grid-cols-2 xl:grid-cols-3 gap-1.5">
                        {dramaItems.map((ep, epIdx) => {
                          const isCurrentEp = epIdx === index;
                          const isDone = Boolean(
                            ep.finished || localFinishedKeys[`${ep.meta_id}:${ep.file_key || ''}`],
                          );
                          const compactLabel = formatCompactEpisodeLabel(ep, epIdx);
                          const fullLabel = ep.episode_label || compactLabel;
                          return (
                            <button
                              key={`${ep.meta_id}-${ep.file_key || epIdx}`}
                              type="button"
                              title={fullLabel}
                              onClick={() => jumpToEpisode(epIdx)}
                              className={[
                                'relative px-2 py-2 rounded-xl border text-left transition-colors cursor-pointer',
                                isCurrentEp
                                  ? 'bg-[var(--soft)]/80 border-[var(--accent)]/70 text-white'
                                  : isDone
                                    ? 'bg-emerald-500/[0.08] hover:bg-emerald-500/[0.15] border-emerald-400/25 text-white/80'
                                    : 'bg-white/[0.03] hover:bg-white/[0.08] border-white/[0.06] text-white/85',
                              ].join(' ')}
                            >
                              <div className="flex items-center justify-between gap-1">
                                <span className="text-[11px] font-semibold truncate tabular-nums">
                                  {compactLabel}
                                </span>
                                {isCurrentEp ? (
                                  <Play className="w-3 h-3 text-[var(--ink)] fill-[var(--ink)] shrink-0" />
                                ) : isDone ? (
                                  <Check className="w-3 h-3 text-emerald-300 shrink-0" />
                                ) : null}
                              </div>
                              <div className="text-[9px] text-[var(--text-dim)] truncate mt-0.5 tabular-nums">
                                {isCurrentEp
                                  ? '正在播放'
                                  : isDone
                                    ? '已看完'
                                    : ep.start > 0
                                      ? `续播 ${formatTime(ep.start)}`
                                      : ep.dur > 0
                                        ? formatTime(ep.dur)
                                        : '未看'}
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    {playableDramas.length > 1 ? (
                      <div className="space-y-2">
                        <div className="flex items-center justify-between text-[11px] font-semibold text-white/80">
                          <span className="inline-flex items-center gap-1.5">
                            <Clapperboard className="w-3.5 h-3.5 text-[var(--ink)]" /> 切换其他短剧
                          </span>
                          <span className="text-[10px] text-[var(--text-dim)] tabular-nums">
                            {playableDramas.length} 部可刷
                          </span>
                        </div>
                        <div className="space-y-1.5">
                          {playableDramas.map((d) => {
                            const active = d.key === activeDrama.key;
                            return (
                              <button
                                key={d.key}
                                type="button"
                                onClick={() => selectDrama(d.key)}
                                className={[
                                  'w-full flex items-center gap-2.5 p-1.5 rounded-xl border text-left transition-colors cursor-pointer',
                                  active
                                    ? 'bg-[var(--soft)]/65 border-[var(--accent)]/60'
                                    : 'bg-white/[0.025] hover:bg-white/[0.06] border-white/[0.05]',
                                ].join(' ')}
                              >
                                <div className="w-10 h-12 rounded-lg overflow-hidden bg-black/50 shrink-0 flex items-center justify-center">
                                  {d.poster_url && !dramaPosterFailed[d.poster_url] ? (
                                    <img
                                      key={d.poster_url}
                                      ref={(img) => {
                                        if (img && img.complete && img.naturalWidth === 0 && d.poster_url) {
                                          const failedUrl = d.poster_url;
                                          queueMicrotask(() => markDramaPosterFailed(failedUrl));
                                        }
                                      }}
                                      src={transport.resolveMediaUrl(d.poster_url)}
                                      alt=""
                                      onLoad={(e) => {
                                        if (e.currentTarget.naturalWidth === 0 && d.poster_url) {
                                          markDramaPosterFailed(d.poster_url);
                                        }
                                      }}
                                      onError={() => {
                                        if (d.poster_url) markDramaPosterFailed(d.poster_url);
                                      }}
                                      className="w-full h-full object-cover"
                                    />
                                  ) : (
                                    <Clapperboard className="w-4 h-4 text-white/40" />
                                  )}
                                </div>
                                <div className="min-w-0 flex-1">
                                  <div className="text-xs font-medium text-white/95 truncate">{d.title}</div>
                                  <div className="text-[10px] text-[var(--text-dim)] mt-0.5 tabular-nums">
                                    共 {d.available || d.episodes.length} 集可播
                                    {d.resume ? ` · 续看 ${d.resume.episode_label || ''}` : ''}
                                  </div>
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </>
              ) : (
                <>
                  {/* 长片高光 / 国产小片 顶部信息卡 */}
                  <div className="p-4 space-y-3.5 border-b border-white/[0.07]">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums truncate">
                          {current.number}
                        </span>
                        {isFullPlay ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/15 border border-emerald-400/30 text-emerald-200 shrink-0">
                            完整连播
                          </span>
                        ) : null}
                      </div>
                      <span className="text-[11px] text-[var(--text-dim)] tabular-nums shrink-0">
                        {isFullPlay
                          ? effectiveDurMax > 0
                            ? `${formatTime(curProgress)} / ${formatTime(effectiveDurMax)}`
                            : formatTime(curProgress)
                          : `原片 ${formatTime(current.start + curProgress)}`}
                      </span>
                    </div>

                    <h2 className="text-sm font-semibold text-white leading-snug line-clamp-3">
                      {current.title}
                    </h2>

                    {current.actor ? (
                      <div className="flex items-center gap-2 p-2 rounded-2xl bg-white/[0.04] border border-white/[0.06]">
                        <button
                          type="button"
                          onClick={() => current.actor_id && navigate(`/actors/${current.actor_id}`)}
                          className="flex items-center gap-2.5 min-w-0 flex-1 text-left cursor-pointer group"
                        >
                          <div className="w-9 h-9 rounded-full overflow-hidden border border-[var(--accent-2)] bg-[#221A2B] flex items-center justify-center text-xs font-bold text-white shrink-0">
                            {current.actor_img && !actorImgFailed[current.actor_img] ? (
                              <img
                                src={transport.resolveMediaUrl(current.actor_img)}
                                alt={current.actor}
                                onLoad={(e) => {
                                  if (e.currentTarget.naturalWidth === 0 && current.actor_img) {
                                    setActorImgFailed((prev) => ({ ...prev, [current.actor_img!]: true }));
                                  }
                                }}
                                onError={() => {
                                  if (current.actor_img) {
                                    setActorImgFailed((prev) => ({ ...prev, [current.actor_img!]: true }));
                                  }
                                }}
                                className="w-full h-full object-cover object-top"
                              />
                            ) : (
                              <span>{current.actor.slice(0, 1)}</span>
                            )}
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="text-xs font-medium text-white group-hover:text-[var(--ink)] truncate transition-colors">
                              {current.actor}
                            </div>
                            <div className="text-[10px] text-[var(--text-dim)]">
                              {mode === 'cn_clips' ? '进入创作者主页' : '进入演员档案与更多作品'}
                            </div>
                          </div>
                        </button>
                        {mode === 'cn_clips' && current.actor_id ? (
                          <GlassCapsule
                            size="sm"
                            active={lockedCreatorId === current.actor_id}
                            onClick={() => {
                              if (lockedCreatorId === current.actor_id) {
                                lockToCreator(0, '');
                                pushToast('已取消锁定，恢复刷全部国产小片', 'info');
                              } else {
                                lockToCreator(current.actor_id!, current.actor || '');
                                pushToast(`已锁定只刷「${current.actor}」的短片`, 'accent');
                              }
                            }}
                          >
                            <UserCheck className="w-3 h-3" />
                            {lockedCreatorId === current.actor_id ? '取消' : '只刷她'}
                          </GlassCapsule>
                        ) : null}
                      </div>
                    ) : null}

                    {/* 国产小片专属快捷开关条 */}
                    {mode === 'cn_clips' ? (
                      <div className="flex flex-wrap items-center gap-1.5">
                        <GlassCapsule
                          size="sm"
                          active={loopSingle}
                          onClick={() => setLoopSingle((v) => !v)}
                        >
                          <Repeat1 className="w-3 h-3" /> {loopSingle ? '单条循环中' : '单条循环'}
                        </GlassCapsule>
                        <GlassCapsule
                          size="sm"
                          active={playFullCn}
                          onClick={() => {
                            setPlayFullCn((v) => !v);
                            setIndex(0);
                          }}
                          title="5分钟以内默认自动完整播；开启后超过5分钟的视频也从头完整播"
                        >
                          <Film className="w-3 h-3" /> {playFullCn ? '长片也完整播' : '超过5分高光切'}
                        </GlassCapsule>
                        <GlassCapsule
                          size="sm"
                          active={faved}
                          onClick={() => void handleToggleFavorite(current)}
                        >
                          <Bookmark className={`w-3 h-3 ${faved ? 'fill-[var(--gold)] text-[var(--gold)]' : ''}`} />
                          {faved ? '已收藏' : '收藏'}
                        </GlassCapsule>
                      </div>
                    ) : null}

                    {/* 主操作组 */}
                    <div className="flex items-center gap-2">
                      <PrimaryCta size="sm" className="flex-1 justify-center" onClick={() => jumpToFullMovie()}>
                        <ExternalLink className="w-3.5 h-3.5" /> {isFullPlay ? '全屏播放器打开' : '接着看正片'}
                      </PrimaryCta>
                      <GlassIconButton
                        round
                        active={liked}
                        title="点赞升温 (L)"
                        onClick={() => toggleLike(current)}
                      >
                        <Heart className={`w-4 h-4 ${liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
                      </GlassIconButton>
                      <GlassIconButton
                        round
                        title="影片详情"
                        onClick={() => navigate(`/item/${current.meta_id}`)}
                      >
                        <Info className="w-4 h-4" />
                      </GlassIconButton>
                    </div>
                  </div>

                  {/* 中段可滚动区：AI 剧情分幕速跳 + 接下来待刷队列 */}
                  <div className="flex-1 min-h-0 overflow-y-auto overscroll-contain p-4 space-y-4">
                    {chapters.length > 0 ? (
                      <div className="space-y-2">
                        <div className="flex items-center justify-between text-[11px] font-semibold text-white/80">
                          <span className="inline-flex items-center gap-1.5">
                            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> AI 剧情分幕
                          </span>
                          <span className="text-[10px] text-[var(--text-dim)]">点任意幕直达正片</span>
                        </div>
                        <div className="space-y-1.5">
                          {chapters.slice(0, 8).map((ch, ci) => (
                            <button
                              key={`${ch.idx ?? ci}-${ch.start_ms}`}
                              type="button"
                              onClick={() => jumpToFullMovie((ch.start_ms || 0) / 1000)}
                              className="w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl bg-white/[0.035] hover:bg-white/[0.08] border border-white/[0.06] text-left transition-colors cursor-pointer"
                            >
                              <div className="min-w-0 flex-1">
                                <div className="text-xs text-white/90 truncate">{ch.title || `第 ${ci + 1} 幕`}</div>
                                {ch.detail ? (
                                  <div className="text-[10px] text-[var(--text-dim)] truncate mt-0.5">{ch.detail}</div>
                                ) : null}
                              </div>
                              <span className="text-[10px] font-mono text-[var(--ink)] tabular-nums shrink-0">
                                {formatTime((ch.start_ms || 0) / 1000)}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    ) : null}

                    {upNextEntries.length > 0 ? (
                      <div className="space-y-2">
                        <div className="flex items-center justify-between text-[11px] font-semibold text-white/80">
                          <span className="inline-flex items-center gap-1.5">
                            <ListVideo className="w-3.5 h-3.5 text-[var(--ink)]" /> 接下来
                          </span>
                          <span className="text-[10px] text-[var(--text-dim)] tabular-nums">
                            {index + 1} / {items.length}
                          </span>
                        </div>
                        <div className="space-y-1.5">
                          {upNextEntries.map(({ idx, item, isCurrent }) => {
                            const thumb = transport.resolveMediaUrl(item.thumb || item.cover || item.poster);
                            return (
                              <button
                                key={`${item.meta_id}-${item.start}-${idx}`}
                                type="button"
                                onClick={() => setIndex(idx)}
                                className={[
                                  'w-full flex items-center gap-2.5 p-1.5 rounded-xl border text-left transition-colors cursor-pointer',
                                  isCurrent
                                    ? 'bg-[var(--soft)]/70 border-[var(--accent)]/60'
                                    : 'bg-white/[0.025] hover:bg-white/[0.06] border-white/[0.05]',
                                ].join(' ')}
                              >
                                <div className="w-16 h-10 rounded-lg overflow-hidden bg-black/50 shrink-0 relative">
                                  {thumb ? (
                                    <img
                                      key={thumb}
                                      src={thumb}
                                      alt=""
                                      onError={(e) => {
                                        e.currentTarget.style.display = 'none';
                                      }}
                                      className="w-full h-full object-cover"
                                    />
                                  ) : null}
                                  {isCurrent ? (
                                    <span className="absolute inset-0 bg-black/35 flex items-center justify-center text-[9px] font-bold text-white">
                                      正在刷
                                    </span>
                                  ) : null}
                                </div>
                                <div className="min-w-0 flex-1">
                                  <div className="flex items-center gap-1.5">
                                    <span className="text-[10px] font-bold text-[var(--ink)] tabular-nums shrink-0">
                                      {item.number}
                                    </span>
                                    {item.full_play && item.dur > 0 ? (
                                      <span className="text-[9px] text-emerald-300/90 tabular-nums shrink-0">
                                        {formatTime(item.dur)}
                                      </span>
                                    ) : null}
                                    {item.actor ? (
                                      <span className="text-[10px] text-[var(--text-dim)] truncate">{item.actor}</span>
                                    ) : null}
                                  </div>
                                  <div className="text-[11px] text-white/85 truncate mt-0.5">
                                    {item.chapter_title || item.title}
                                  </div>
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </>
              )}

              {/* 桌面快捷键轻提示 */}
              <div className="px-4 py-2.5 border-t border-white/[0.07] bg-black/20 text-[10px] text-[var(--text-dim)] flex flex-wrap gap-x-2.5 gap-y-1">
                <span>↑↓ {mode === 'drama' ? '切集' : '切条'}</span>
                <span>←→ 进退5s</span>
                <span>Space 暂停</span>
                {mode !== 'drama' ? <span>L 升温</span> : null}
                <span>Enter 全屏</span>
                <span>I 侧栏</span>
              </div>
            </aside>
          ) : null}
        </>
      ) : null}
      {scopeDialogNode}
      {dramaSheetNode}
    </div>
  );
};
