import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { HiddenMetadata } from '@/components/HiddenMetadata';
import { listHiddenMetadata, restoreHiddenMetadata } from '@/api/catalogMetadata';
import { useLocation, useNavigate, useNavigationType, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient, type InfiniteData } from '@tanstack/react-query';
import { useWindowVirtualizer, type VirtualItem } from '@tanstack/react-virtual';
import {
  fetchV1Libraries as fetchV1LibrariesForDiscovery,
  type AveraLibrary as AveraLibraryDiscovery,
} from '@/api/averaV1';
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronLeft,
  ChevronUp,
  BookmarkPlus,
  Columns3,
  Eye,
  Grid2x2,
  Image as ImageIcon,
  LayoutGrid,
  List,
  Lock,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Star,
  Tag,
  Trash2,
  Users,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { FILE_CRITERIA_KEYS, MaterialFilters, StockFilter, describeCriterion, type Criteria } from '@/components/LibraryFilters';
import { FileFacts } from '@/components/FileFacts';
import { browseParams, type BrowseQueryParams, fetchBrowse, fetchClientConfig, toggleFavorite } from '@/api/client';
import {
  createSmartGroupV1,
  deleteSmartGroupV1,
  fetchSmartGroupsV1,
  fetchTopFacetSuggestionsPage,
  previewSmartGroupV1,
  quickAddNumbersV1,
  type QuickAddCatalogItem,
} from '@/api/averaV1';
import { browsePageKey } from '@/api/warmRoutes';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  GlassIconButton,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import { CardArtwork, getArtworkAccountScope } from '@/components/media/CardArtwork';
import { DEFAULT_CARD_TITLE_FIELDS, formatDisplayTitle, MarkBadges, type CardTitleField } from '@/components/media/MarkBadges';
import { askConfirm } from '@/components/ui/ConfirmDialog';
import { CreatorWallView, StudioWallView } from '@/components/media/CreatorWallView';
import { ContentChannels, channelLabel } from '@/components/media/ContentChannels';
import { useMemoryAccess } from '@/components/PersonalMemory';
import { clearPersonalTagNames, getPersonalTagName } from '@/components/PersonalTags';
import type { LayoutMode, LibraryInfo, MediaItem, SavedView } from '@/types/amane';

const SORT_OPTIONS = [
  { key: 'recent', label: '首次收录' },
  { key: 'latest_source', label: '新增片源' },
  { key: 'first_source', label: '首次有文件' },
  { key: 'metadata_updated', label: '资料更新' },
  { key: 'release', label: '发行日期' },
  { key: 'file_size', label: '文件大小' },
  { key: 'length', label: '片长' },
  { key: 'score', label: '作品评分' },
  { key: 'myrating', label: '我的评分' },
  { key: 'number', label: '番号' },
  { key: 'versions', label: '多版本数' },
  { key: 'cast_age', label: '出演年龄' },
  { key: 'random', label: '随机漫游' },
];

const MARK_OPTIONS = ['中字', '4K', '无码', '破解', 'LTX', '流出'];

const LANDSCAPE_CHANNELS = new Set(['western', 'cn_studio', 'cn', 'cn_selfie', 'fc2']);
const ACTIVE_SCAN_STATUSES = new Set(['queued', 'scanning']);
const PROBLEM_SCAN_STATUSES = new Set(['offline', 'partial', 'error']);
type BrowsePage = Awaited<ReturnType<typeof fetchBrowse>>;
const libraryLabel = (lib: LibraryInfo) => lib.disambiguator ? `${lib.name} · ${lib.disambiguator}` : lib.name;

const AGE_BANDS: Array<{ key: string; label: string; min?: number; max?: number }> = [
  { key: '', label: '全部年龄' },
  { key: '18-22', label: '18–22 岁', min: 18, max: 22 },
  { key: '23-28', label: '23–28 岁', min: 23, max: 28 },
  { key: '29-35', label: '29–35 岁', min: 29, max: 35 },
  { key: '36+', label: '36+ 岁', min: 36, max: 90 },
];

const WATCH_STATES: Array<{ key: '' | 'unwatched' | 'watched' | 'fav' | 'rated'; label: string }> = [
  { key: '', label: '全部' },
  { key: 'unwatched', label: '未看过' },
  { key: 'watched', label: '已看过' },
  { key: 'fav', label: '已收藏' },
  { key: 'rated', label: '高分 (≥4星)' },
];

const CURRENT_YEAR = new Date().getFullYear();
const YEAR_PRESETS: Array<{ key: string; label: string; from: string; to: string }> = [
  { key: 'all', label: '全部年份', from: '', to: '' },
  { key: 'recent1', label: `${CURRENT_YEAR - 1}–${CURRENT_YEAR}`, from: String(CURRENT_YEAR - 1), to: '' },
  { key: '2020+', label: '2020 后', from: '2020', to: '' },
  { key: '2015-2019', label: '2015–2019', from: '2015', to: '2019' },
  { key: 'pre2015', label: '2014 及以前', from: '', to: '2014' },
];

function useDebouncedText(value: string, delay = 250): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    if (!value.trim()) {
      setDebounced('');
      return;
    }
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

function useGridCols(layout: LayoutMode, densityPref: number): number {
  const [w, setW] = useState(() => (typeof window !== 'undefined' ? window.innerWidth : 1280));
  useEffect(() => {
    const onResize = () => setW(window.innerWidth);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  if (layout === 'list') return 1;
  if (layout === 'justified') {
    if (w >= 1280) return densityPref <= 2 ? 3 : 4;
    if (w >= 1024) return 3;
    if (w >= 640) return 2;
    return 1;
  }
  // grid：消费云端偏好 grid_columns (2=大图疏朗 / 3=标准 / 4=紧凑高密)
  const delta = densityPref <= 2 ? -2 : densityPref === 3 ? -1 : 0;
  if (w >= 1280) return Math.max(3, 6 + delta);
  if (w >= 1024) return Math.max(3, 5 + delta);
  if (w >= 768) return Math.max(2, 4 + delta);
  if (w >= 640) return Math.max(2, 3 + Math.min(0, delta));
  return 2;
}

// Keep only layout geometry for the most recent visit. A POP must not
// re-estimate the already measured rows above the chosen poster.
let lastGrid: {
  key: string;
  width: number;
  cols: number;
  layout: LayoutMode;
  margin: number;
  y: number;
  rows: VirtualItem[];
} | null = null;

export const LibraryPage: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const returnState = location.state as { returnTo?: string; returnLabel?: string } | null;
  const safeReturnTo =
    typeof returnState?.returnTo === 'string' &&
    returnState.returnTo.startsWith('/') &&
    !returnState.returnTo.startsWith('//')
      ? returnState.returnTo
      : '';
  const safeReturnLabel =
    typeof returnState?.returnLabel === 'string' ? returnState.returnLabel.trim() : '';
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { savedViews, addSavedView, removeSavedView, openQuickLook, pushToast, cloudPrefs, updateCloudPrefs, authUser, connected, bossMode, transportCfg } = useApp();
  const memoryAccess = useMemoryAccess();
  const isAdmin = authUser?.role === 'admin';
  const owner = authUser?.user_id ?? authUser?.id ?? 0;
  const listHidden = useCallback((query: string, start: number, signal: AbortSignal) =>
    listHiddenMetadata(owner, query, start, signal), [owner]);
  const restoreHidden = useCallback(async (id: number) => {
    await restoreHiddenMetadata(owner, id);
    await Promise.all(['client-config', 'browse', 'smart-groups', 'group-preview', 'lib-hot-tags', 'home']
      .map(key => qc.invalidateQueries({ queryKey: [key] })));
  }, [owner, qc]);
  const prevPersonalTagScopeRef = useRef(memoryAccess.scope);
  useEffect(() => {
    if (!memoryAccess.enabled || (prevPersonalTagScopeRef.current && prevPersonalTagScopeRef.current !== memoryAccess.scope)) {
      clearPersonalTagNames();
    }
    prevPersonalTagScopeRef.current = memoryAccess.scope;
  }, [memoryAccess.enabled, memoryAccess.scope]);

  const savedView = savedViews.find((view) => view.id === searchParams.get('sv'));
  const contentType = searchParams.get('ct') ?? savedView?.contentType ?? '';
  const activeGroupKey = searchParams.get('group')?.trim() ?? savedView?.groupKey ?? '';
  const accountOwner = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const artworkAccountScope = getArtworkAccountScope(authUser);
  const groups = useQuery({
    queryKey: ['smart-groups', accountOwner],
    queryFn: fetchSmartGroupsV1,
    enabled: !transport.isDemoMode(),
    staleTime: 60_000,
  });
  const smartGroups = groups.data ?? [];
  const activeGroup = smartGroups.find((g) => g.group_key === activeGroupKey);
  const exitGroup = () => selectGroup('');
  const selectGroup = (groupKey: string) => {
    setShowAdvanced(false);
    setSearchParams(groupKey ? { group: groupKey } : {}, { state: location.state });
  };
  const seriesChannel = contentType === 'anime' || contentType === 'comic_3d';
  const urlView = searchParams.get('view') || '';
  const cnViewMode: 'creators' | 'videos' =
    contentType === 'cn_selfie' && ['videos', 'unfiled'].includes(urlView) ? 'videos' : 'creators';
  const westernViewMode: 'videos' | 'actors' | 'studios' =
    contentType === 'western'
      ? urlView === 'actors'
        ? 'actors'
        : urlView === 'studios'
          ? 'studios'
          : 'videos'
      : 'videos';
  const seriesCollapse = seriesChannel ? urlView !== 'episodes' : false;
  const setChannelView = (nextView: string, extra?: Record<string, string>) => {
    const next = new URLSearchParams(searchParams);
    next.delete('episodes_of');
    next.delete('creator');
    next.delete('creator_order');
    next.delete('unassigned');
    next.delete('dedup');
    if (nextView) next.set('view', nextView);
    else next.delete('view');
    if (extra) {
      for (const [k, v] of Object.entries(extra)) {
        if (v) next.set(k, v);
        else next.delete(k);
      }
    }
    setSearchParams(next, { state: location.state });
  };
  const creatorKind = contentType === 'cn_selfie' && cnViewMode === 'creators' ? 'cn_selfie'
    : contentType === 'western' && westernViewMode === 'actors' ? 'western_performer' : null;
  const studioWallActive = contentType === 'western' && westernViewMode === 'studios';
  const customWallActive = Boolean(creatorKind || studioWallActive);
  const summarySessionKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
  const canShowPicks = Boolean(authUser) && !transport.isDemoMode() && connected !== false && !bossMode;
  const shortForm = contentType === 'cn_selfie' || contentType === 'clip';
  const markOptions = !contentType || contentType === 'jav' ? MARK_OPTIONS : shortForm ? [] : ['中字'];
  const [expandedLibraries, setExpandedLibraries] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [manageGroupsOpen, setManageGroupsOpen] = useState(false);

  const [quickScrapeOpen, setQuickScrapeOpen] = useState(false);
  const [quickScrapeInput, setQuickScrapeInput] = useState('');
  const [quickScrapeNow, setQuickScrapeNow] = useState(true);
  const [quickAddWanted, setQuickAddWanted] = useState(false);
  const [quickScrapeBusy, setQuickScrapeBusy] = useState(false);
  const [quickScrapeResult, setQuickScrapeResult] = useState<{
    ok: boolean;
    created: number;
    existing: number;
    items: QuickAddCatalogItem[];
    error?: string;
  } | null>(null);
  const quickScrapeRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!quickScrapeOpen) return;
    const onDown = (e: MouseEvent) => {
      if (quickScrapeRef.current && !quickScrapeRef.current.contains(e.target as Node)) {
        setQuickScrapeOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setQuickScrapeOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [quickScrapeOpen]);
  const runQuickScrape = async (overrideNumber?: string) => {
    const raw = (overrideNumber ?? quickScrapeInput).trim();
    if (!raw || quickScrapeBusy) return;
    if (overrideNumber !== undefined) setQuickScrapeInput(raw);
    setQuickScrapeOpen(true);
    setQuickScrapeBusy(true);
    setQuickScrapeResult(null);
    try {
      const r = await quickAddNumbersV1({
        number: raw,
        scrape_now: quickScrapeNow,
        add_wanted: quickAddWanted,
      });
      const resItems = Array.isArray(r.items) ? r.items : [];
      const ok = Boolean(r.ok && resItems.length > 0);
      setQuickScrapeResult({
        ok,
        created: Number(r.created || 0),
        existing: Number(r.existing || 0),
        items: resItems,
        error: ok ? undefined : '未解析出有效番号，请检查输入格式',
      });
      if (ok) {
        void qc.invalidateQueries({ queryKey: ['browse'] });
        void qc.invalidateQueries({ queryKey: ['client-config'] });
        void qc.invalidateQueries({ queryKey: ['v1-pool-summary'] });
        const summary =
          resItems.length === 1
            ? resItems[0].status === 'existing'
              ? `${resItems[0].number} 库内已存在`
              : `已建档入库 ${resItems[0].number}`
            : `已处理 ${resItems.length} 个番号（新建 ${r.created} · 已有 ${r.existing}）`;
        pushToast(summary, 'accent');
      }
    } catch (err) {
      setQuickScrapeResult({
        ok: false,
        created: 0,
        existing: 0,
        items: [],
        error: err instanceof Error ? err.message : '建档入库失败，请检查网络连接',
      });
    } finally {
      setQuickScrapeBusy(false);
    }
  };
  const looksLikeScrapeCode = (text: string) => /^[A-Za-z]{2,8}[-_ ]?\d{2,6}[A-Za-z]?$/.test(text.trim());
  const isDramaSeriesCard = (item: MediaItem) =>
    Boolean((seriesCollapse && contentType === 'comic_3d') || (item.content_type === 'comic_3d' && Number(item.series_episode_count || 0) > 1));
  const selectChannel = (key: string) => {
    const next = new URLSearchParams(searchParams);
    next.delete('group');
    if (savedView?.groupKey) next.delete('sv');
    next.delete('preset');
    next.delete('view');
    next.delete('creator');
    next.delete('creator_order');
    next.delete('unassigned');
    next.delete('dedup');
    if (key || savedView?.contentType) next.set('ct', key);
    else next.delete('ct');
    setSearchParams(next, { state: location.state });
    setExpandedLibraries(false);
  };
  const [q, setQ] = useState(() => searchParams.get('q') || '');
  const [debouncedQ, setDebouncedQ] = useState(() => searchParams.get('q') || '');
  useEffect(() => {
    const trimmed = q.trim();
    if (!trimmed) {
      setDebouncedQ('');
      return;
    }
    const timer = window.setTimeout(() => setDebouncedQ(q), 220);
    return () => window.clearTimeout(timer);
  }, [q]);
  const [libraryIds, setLibraryIds] = useState<number[]>(() => {
    if (searchParams.get('stock') === 'missing') return [];
    const lib = searchParams.get('lib');
    return lib ? [Number(lib)].filter(Boolean) : [];
  });
  const [collectionId, setCollectionId] = useState<number>(() => Number(searchParams.get('collection') || 0));
  const [facetKind, setFacetKind] = useState(() => searchParams.get('facetKind') || '');
  const [facetName, setFacetName] = useState(() => searchParams.get('facetName') || '');
  const [sort, setSortState] = useState(() => {
    try {
      const s = localStorage.getItem('avera_lib_sort');
      if (s === 'file_duration' || s === 'runtime') return 'length';
      if (s && SORT_OPTIONS.some((o) => o.key === s)) return s;
    } catch {
      // ignore
    }
    return 'recent';
  });
  const [order, setOrderState] = useState<'asc' | 'desc'>(() => {
    try {
      const o = localStorage.getItem('avera_lib_order');
      if (o === 'asc' || o === 'desc') return o;
    } catch {
      // ignore
    }
    return 'desc';
  });
  const [randomSeed, setRandomSeed] = useState(() => String(Date.now()));
  const rollRandomSeed = () => {
    setRandomSeed((prev) => {
      const next = String(Date.now());
      return next === prev ? String(Date.now() + 1) : next;
    });
  };
  const setSort = (next: string) => {
    if (next === 'random' && sort !== 'random') {
      rollRandomSeed();
    }
    setSortState(next);
    try {
      localStorage.setItem('avera_lib_sort', next);
    } catch {
      // ignore
    }
  };
  const setOrder = (next: 'asc' | 'desc' | ((prev: 'asc' | 'desc') => 'asc' | 'desc')) => {
    setOrderState((prev) => {
      const val = typeof next === 'function' ? next(prev) : next;
      try {
        localStorage.setItem('avera_lib_order', val);
      } catch {
        // ignore
      }
      return val;
    });
  };
  const [selectedMarks, setMarks] = useState<string[]>([]);
  const [minRating, setMinRating] = useState(0);
  const [watchState, setWatchState] = useState<'' | 'unwatched' | 'watched' | 'fav' | 'rated'>('');
  const [watchLaterOnly, setWatchLaterOnly] = useState(false);
  const [multiOnly, setMultiOnly] = useState(false);
  const [onlineOnly, setOnlineOnly] = useState(false);
  const [criteria, setCriteria] = useState<Criteria>({});
  const applyCriteriaPatch = (patch: Criteria) => {
    setCriteria((old) => {
      const next = { ...old };
      for (const [key, value] of Object.entries(patch)) {
        if (value) next[key] = value;
        else delete next[key];
      }
      if (patch.stock === 'missing') {
        delete next.sub;
        for (const k of FILE_CRITERIA_KEYS) delete next[k];
      }
      return next;
    });
    if (patch.stock === 'missing' || patch.stock === 'offline') setOnlineOnly(false);
    if (patch.stock === 'missing') {
      setMultiOnly(false);
      setLibraryIds([]);
      setMarks([]);
    }
  };
  const setCriterion = (key: string, value: string) => applyCriteriaPatch({ [key]: value });
  const [qmode, setQmode] = useState<'and' | 'or'>('and');
  const [yearFrom, setYearFrom] = useState(() => searchParams.get('yearFrom') || '');
  const [yearTo, setYearTo] = useState(() => searchParams.get('yearTo') || '');
  const [prefix, setPrefix] = useState(() => searchParams.get('prefix') || '');
  const [minScore, setMinScore] = useState(0);
  const [studio, setStudio] = useState(() => searchParams.get('studio') || '');
  const [series, setSeries] = useState('');
  const [director, setDirector] = useState('');
  const debouncedPrefix = useDebouncedText(prefix, 250);
  const debouncedStudio = useDebouncedText(studio, 250);
  const debouncedSeries = useDebouncedText(series, 250);
  const debouncedDirector = useDebouncedText(director, 250);
  const [tagNames, setTagNames] = useState<string[]>(() => {
    const raw = searchParams.get('tag') || searchParams.get('tags') || '';
    return raw ? raw.split(',').map((s) => s.trim()).filter(Boolean) : [];
  });
  const [ageBand, setAgeBand] = useState('');
  const [femaleN, setFemaleN] = useState<number[]>([]);
  const [femaleMin, setFemaleMin] = useState(0);
  const [maleN, setMaleN] = useState<number[]>([]);
  const [maleMin, setMaleMin] = useState(0);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [savePopoverOpen, setSavePopoverOpen] = useState(false);
  const [saveName, setSaveName] = useState('');
  const [savePinned, setSavePinned] = useState(true);
  const [savePrivate, setSavePrivate] = useState(false);
  const [saving, setSaving] = useState(false);
  const savePopoverRef = useRef<HTMLDivElement | null>(null);
  const [manualLayout, setManualLayoutState] = useState<LayoutMode | undefined>(() => {
    try {
      const saved = localStorage.getItem('avera_lib_layout');
      if (saved === 'masonry' || saved === 'justified' || saved === 'grid' || saved === 'list') return saved;
    } catch {
      // ignore
    }
    return undefined;
  });
  const setLayout = (next: LayoutMode) => {
    setManualLayoutState(next);
    try {
      localStorage.setItem('avera_lib_layout', next);
    } catch {
      // ignore
    }
  };
  const layout = manualLayout ?? (LANDSCAPE_CHANNELS.has(contentType) ? 'justified' : 'grid');
  const marks = selectedMarks.filter((mark) => markOptions.includes(mark));

  // 点击外部或按 Escape 自动收起「存为分组」浮层
  useEffect(() => {
    if (!savePopoverOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (savePopoverRef.current && !savePopoverRef.current.contains(e.target as Node)) {
        setSavePopoverOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSavePopoverOpen(false);
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [savePopoverOpen]);

  // A channel/sub-view click updates the URL without reapplying the rest of a saved view.
  const sourceParams = new URLSearchParams(searchParams);
  sourceParams.delete('ct');
  sourceParams.delete('group');
  sourceParams.delete('view');
  sourceParams.delete('creator');
  sourceParams.delete('creator_order');
  sourceParams.delete('unassigned');
  sourceParams.delete('dedup');
  sourceParams.delete('preset');
  const source = sourceParams.toString();
  const nav = useNavigationType();
  const historyKey = useMemo(() => ['library-return', memoryAccess.scope, location.key, location.search],
    [memoryAccess.scope, location.key, location.search]);
  const resumed = useMemo(() => nav === 'POP' && memoryAccess.scope
    ? qc.getQueryData<{ filters: Omit<SavedView, 'id' | 'name'>; advanced: boolean; open: boolean; randomSeed?: string }>(historyKey)
    : undefined, [nav, memoryAccess.scope, historyKey, qc]);

  React.useLayoutEffect(() => {
    const sv = resumed?.filters ?? savedView;
    if (resumed) {
      setShowAdvanced(resumed.advanced);
      setShowFilters(resumed.open);
    }
    if (sv) {
      setLibraryIds(sv.libraryIds || []);
      setSort(sv.sort || 'recent');
      if (resumed?.randomSeed) setRandomSeed(resumed.randomSeed);
      setOrder(sv.order || 'desc');
      setMarks(sv.marks || []);
      setMinRating(sv.minRating || 0);
      setQ(sv.q || '');
      setDebouncedQ(sv.q || '');
      setCollectionId(sv.collectionId || 0);
      setFacetKind(sv.facetKind || '');
      setFacetName(sv.facetName || '');
      setWatchState(sv.watchState || '');
      setWatchLaterOnly(Boolean(sv.watchLater));
      setMultiOnly(Boolean(sv.multiOnly));
      setOnlineOnly(Boolean(sv.onlineOnly));
      setCriteria(sv.criteria ?? {});
      setQmode(sv.qmode || 'and');
      setYearFrom(sv.yearFrom || '');
      setYearTo(sv.yearTo || '');
      setPrefix(sv.prefix || '');
      setMinScore(sv.minScore || 0);
      setStudio(sv.studio || '');
      setSeries(sv.series || '');
      setDirector(sv.director || '');
      setTagNames(sv.tagNames || []);
      setAgeBand(sv.ageBand || '');
      setFemaleN(sv.femaleN || []);
      setFemaleMin(sv.femaleMin || 0);
      setMaleN(sv.maleN || []);
      setMaleMin(sv.maleMin || 0);
      return;
    }
    const params = new URLSearchParams(source);
    setMarks([]);
    setMinRating(0);
    resetAdvancedOnly();
    const requested = params.get('stock') || '';
    if (describeCriterion('stock', requested)) setCriteria({ stock: requested });
    const lib = params.get('lib');
    setLibraryIds(requested === 'missing' || !lib ? [] : [Number(lib)].filter(Boolean));
    const qs = params.get('q');
    setQ(qs || '');
    setDebouncedQ(qs || '');
    const col = params.get('collection');
    setCollectionId(col ? Number(col) || 0 : 0);
    const fk = params.get('facetKind');
    const fn = params.get('facetName');
    if (fk && fn) {
      setFacetKind(fk);
      setFacetName(fn);
    } else {
      setFacetKind('');
      setFacetName('');
    }
    setYearFrom(params.get('yearFrom') || '');
    setYearTo(params.get('yearTo') || '');
    setPrefix(params.get('prefix') || '');
    setStudio(params.get('studio') || '');
    const rawTag = params.get('tag') || params.get('tags') || '';
    setTagNames(rawTag ? rawTag.split(',').map((s) => s.trim()).filter(Boolean) : []);
  }, [source, savedView, resumed, activeGroupKey]);

  // Remove unavailable criteria even when arriving via back/forward or a saved link.
  useEffect(() => {
    if (contentType && contentType !== 'jav') {
      setMarks((prev) => prev.filter((m) => !shortForm && m === '中字'));
    }
    if (shortForm) {
      setPrefix('');
      setAgeBand('');
      setFemaleN([]);
      setMaleN([]);
      setFemaleMin(0);
      setMaleMin(0);
    }
  }, [contentType, shortForm, source, savedView]);

  // Eagle Alt+1/2/3/4 布局形态快捷键
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!e.altKey) return;
      if (e.key === '1') {
        e.preventDefault();
        setLayout('masonry');
      } else if (e.key === '2') {
        e.preventDefault();
        setLayout('justified');
      } else if (e.key === '3') {
        e.preventDefault();
        setLayout('grid');
      } else if (e.key === '4') {
        e.preventDefault();
        setLayout('list');
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const { data: cfg } = useQuery({
    queryKey: ['client-config', accountOwner],
    queryFn: fetchClientConfig,
    staleTime: 300_000,
  });

  const {
    data: hotTagsPages,
    fetchNextPage: fetchMoreHotTags,
    hasNextPage: hasMoreHotTags,
    isFetchingNextPage: loadingMoreHotTags,
  } = useInfiniteQuery({
    queryKey: ['lib-hot-tags'],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchTopFacetSuggestionsPage('tag', '', 40, pageParam),
    getNextPageParam: (last, pages) => (last.has_more ? pages.length * 40 : undefined),
    enabled: showAdvanced && !creatorKind,
    staleTime: 5 * 60 * 1000,
  });
  const hotTags = useMemo(
    () => (hotTagsPages?.pages ?? []).flatMap((pg) => pg.items),
    [hotTagsPages],
  );
  const hotTagsTotal = hotTagsPages?.pages?.[0]?.total ?? hotTags.length;

  const activeAge = AGE_BANDS.find((a) => a.key === ageBand);
  const effectiveQuery = debouncedQ.trim();
  const previousChannel = useRef(contentType);
  useEffect(() => {
    if (!cfg || previousChannel.current === contentType) return;
    previousChannel.current = contentType;
    if (contentType) {
      const matching = new Set(cfg.libraries.filter(lib => (lib.content_type_counts?.[contentType] ?? 0) > 0).map(lib => lib.id));
      setLibraryIds(ids => ids.filter(id => matching.has(id)));
    }
  }, [cfg, contentType]);
  const libraries = (cfg?.libraries ?? []).filter(lib =>
    !contentType || libraryIds.includes(lib.id) || (lib.content_type_counts?.[contentType] ?? 0) > 0);
  const shouldCollapseLibraries = libraries.length > 9;
  const visibleLibraries = expandedLibraries || !shouldCollapseLibraries
    ? libraries
    : libraries.filter((lib, i) => i < 8 || libraryIds.includes(lib.id));
  const hiddenLibraryCount = Math.max(0, libraries.length - visibleLibraries.length);
  // Include overrides are members even outside the saved years. Only new filters
  // may hide them. Keep the saved bounds for derived groups and older servers.
  const validYearFrom = /^\d{4}$/.test(yearFrom.trim()) ? yearFrom.trim() : '';
  const validYearTo = /^\d{4}$/.test(yearTo.trim()) ? yearTo.trim() : '';
  const savedFrom = [activeGroup?.filter.year_from, validYearFrom].filter(Boolean).sort().at(-1);
  const savedTo = [activeGroup?.filter.year_to, validYearTo].filter(Boolean).sort()[0];
  const from = activeGroup?.include_keys?.length ? validYearFrom || undefined : savedFrom;
  const to = activeGroup?.include_keys?.length ? validYearTo || undefined : savedTo;

  const isPersonalTagFacet = facetKind === 'user_tag_id';
  const personalTagLabel = isPersonalTagFacet && memoryAccess.enabled
    ? getPersonalTagName(memoryAccess.scope, facetName)
    : undefined;
  const facetDisplayLabel = isPersonalTagFacet
    ? (personalTagLabel ? `我的标签 · ${personalTagLabel}` : '我的标签')
    : facetName;

  // Personal lists, existing saved groups and direct links keep their full
  // scope. Ordinary library browsing separates uncollected records by default.
  const exactPrefix = searchParams.get('prefix_exact') === '1' && !!prefix && prefix === searchParams.get('prefix');
  const defaultStock = exactPrefix || activeGroupKey || collectionId || facetName || savedView || watchLaterOnly || effectiveQuery
    || (cfg?.content_types?.length && cfg.owned_counts && !Object.values(cfg.owned_counts).some(Boolean)) ? 'all' : 'owned';
  const stock = criteria.stock || defaultStock;
  const selectedCriteria = { ...criteria, stock };
  const channels = cfg?.content_types?.map((row) => {
    const owned = cfg.owned_counts ? (cfg.owned_counts[row.key] ?? 0) : row.count;
    return { ...row, count: stock === 'owned' ? owned : stock === 'missing' ? row.count - owned : row.count };
  });
  const browseQuery: BrowseQueryParams = {
      criteria: selectedCriteria,
      q: effectiveQuery,
      contentType,
      unfiled: contentType === "cn_selfie" && urlView === "unfiled",
      seriesCollapse: (seriesChannel && seriesCollapse) || (!contentType && !effectiveQuery && !activeGroupKey
        && !collectionId && !facetName && !savedView && !watchLaterOnly && !libraryIds.length && urlView !== 'videos'),
      prefixExact: exactPrefix,
      episodeGroup: seriesChannel && !seriesCollapse ? searchParams.get('episodes_of') || undefined : undefined,
      groupKey: activeGroupKey,
      qmode,
      sort,
      order,
      randomSeed: sort === 'random' ? randomSeed : undefined,
      libraryIds,
      marks,
      minRating,
      minScore: minScore > 0 ? minScore : undefined,
      state: watchState || undefined,
      watchLater: watchLaterOnly || undefined,
      multiVersion: multiOnly || undefined,
      onlineOnly: onlineOnly || undefined,
      yearFrom: from,
      yearTo: to,
      prefix: debouncedPrefix.trim() || undefined,
      studio: debouncedStudio.trim() || undefined,
      series: debouncedSeries.trim() || undefined,
      director: debouncedDirector.trim() || undefined,
      tagNames: tagNames.length > 0 ? tagNames : undefined,
      collectionId: collectionId > 0 ? collectionId : undefined,
      facetKind: facetKind || undefined,
      facetName: facetName || undefined,
      castAgeMin: activeAge?.min,
      castAgeMax: activeAge?.max,
      castAgeGender: activeAge?.min ? 'female' : undefined,
      femaleN: femaleN.length > 0 ? femaleN : undefined,
      femaleMin: femaleMin > 0 ? femaleMin : undefined,
      maleN: maleN.length > 0 ? maleN : undefined,
      maleMin: maleMin > 0 ? maleMin : undefined,
  };
  const browseQueryKey = browsePageKey(browseQuery, isPersonalTagFacet ? memoryAccess.scope : '');
  const browseSignature = JSON.stringify(browseQueryKey);
  const latestBrowseSignatureRef = useRef(browseSignature);
  latestBrowseSignatureRef.current = browseSignature;
  const fetchBrowsePage = async (offset: number, signal?: AbortSignal) => {
    try {
      const page = await fetchBrowse({ ...browseQuery, limit: 48, offset }, signal ? { signal } : undefined);
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
      return page;
    } catch (err) {
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
      throw err;
    }
  };

  const {
    data,
    isLoading,
    isError,
    isFetching,
    refetch,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
  } = useInfiniteQuery({
    enabled: !customWallActive && (!activeGroupKey || !!activeGroup),
    queryKey: browseQueryKey,
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => fetchBrowsePage(pageParam, signal),
    getNextPageParam: (lastPage) => {
      if (!lastPage.items?.length) return undefined;
      const next = (lastPage.offset || 0) + lastPage.items.length;
      return next < (lastPage.total || 0) ? next : undefined;
    },
  });

  const { data: poolSummary } = useQuery({
    queryKey: ['v1-pool-summary', summarySessionKey, transportCfg.serverBase],
    queryFn: () =>
      transport.request<{
        review: number;
        recent: number;
        wanted: number;
        issues: number;
        catalog_total?: number;
        owned?: number;
        metadata_only?: number;
      }>('/api/v1/pool/summary'),
    enabled: canShowPicks && !isLoading,
    retry: false,
    staleTime: 30_000,
  });

  const rawItems = useMemo(() => data?.pages.flatMap((p) => p.items || []) ?? [], [data]);
  const dedupedRawItems = useMemo(() => {
    const seen = new Set<number>();
    const out: MediaItem[] = [];
    for (const item of rawItems) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      out.push(item);
    }
    return out;
  }, [rawItems]);
  const pageCount = data?.pages?.length ?? 0;
  const lastBrowsePage = pageCount > 0 ? data?.pages[pageCount - 1] : undefined;
  const browseTotal = lastBrowsePage?.total ?? data?.pages?.[0]?.total ?? dedupedRawItems.length;

  // Keep the first cards under the user's finger as the rest of a new disk arrives.
  // Check progress once even if the first 48 are already present. A settled library never polls.
  const hasActiveFilter = Boolean(
    contentType ||
    activeGroupKey ||
    savedView ||
    effectiveQuery ||
    searchParams.toString() ||
    customWallActive ||
    libraryIds.length > 0 ||
    marks.length > 0 ||
    minRating > 0 ||
    watchState ||
    watchLaterOnly ||
    multiOnly ||
    onlineOnly ||
    Object.keys(criteria).length ||
    qmode !== 'and' ||
    yearFrom.trim() ||
    yearTo.trim() ||
    prefix.trim() ||
    minScore > 0 ||
    studio.trim() ||
    series.trim() ||
    director.trim() ||
    tagNames.length > 0 ||
    ageBand ||
    femaleN.length > 0 ||
    femaleMin > 0 ||
    maleN.length > 0 ||
    maleMin > 0 ||
    collectionId > 0 ||
    facetKind ||
    facetName,
  );
  const isDefaultSort = sort === 'recent' && order === 'desc';
  const initialBrowse = isAdmin && !hasActiveFilter && !isLoading && !isError;
  const [followingScan, setFollowingScan] = useState(false);
  const [scanSessionActive, setScanSessionActive] = useState(false);
  const [scanKnownTotal, setScanKnownTotal] = useState(0);
  const [syncedDiscovered, setSyncedDiscovered] = useState(0);
  const [driftExhaustedTotal, setDriftExhaustedTotal] = useState(0);
  const [refreshingNextBatch, setRefreshingNextBatch] = useState(false);
  const refreshNextBatchAbortRef = useRef<AbortController | null>(null);
  const watchDiscovery = initialBrowse;

  const discovery = useQuery<AveraLibraryDiscovery[]>({
    queryKey: ['v1-libraries-discovery', authUser?.user_id ?? authUser?.id ?? authUser?.username],
    queryFn: fetchV1LibrariesForDiscovery,
    enabled: watchDiscovery,
    retry: false,
    staleTime: 0,
    refetchInterval: (query) => {
      if (query.state.status === 'error') return false;
      return query.state.data?.some((l) => ACTIVE_SCAN_STATUSES.has(l.monitor_status ?? '')) ? 1800 : false;
    },
  });
  const discoveryDegraded = watchDiscovery && discovery.isError;
  const monitored = watchDiscovery && !discovery.isError ? discovery.data ?? [] : [];
  const scanning = monitored.some((lib) => ACTIVE_SCAN_STATUSES.has(lib.monitor_status ?? ''));
  const problem = scanSessionActive || dedupedRawItems.length < 48
    ? monitored.find((lib) => PROBLEM_SCAN_STATUSES.has(lib.monitor_status ?? ''))
    : undefined;
  const discovered = monitored.reduce((sum, lib) => sum + (lib.monitor_status ? Number(lib.item_count || 0) : 0), 0);
  const effectiveDiscovered = initialBrowse ? Math.max(discovered, scanKnownTotal) : 0;

  const pinActive = initialBrowse && isDefaultSort && (scanning || scanSessionActive);
  const pinnedOrderRef = useRef<Map<number, MediaItem>>(new Map());
  const pinnedSignatureRef = useRef(browseSignature);
  const items: MediaItem[] = useMemo(() => {
    if (!pinActive || pinnedSignatureRef.current !== browseSignature || pinnedOrderRef.current.size === 0) {
      return dedupedRawItems;
    }
    const freshById = new Map(dedupedRawItems.map((item) => [item.id, item]));
    const merged: MediaItem[] = [];
    for (const [id, pinnedItem] of pinnedOrderRef.current.entries()) {
      const fresh = freshById.get(id);
      merged.push(fresh ?? pinnedItem);
      if (fresh) freshById.delete(id);
    }
    for (const item of freshById.values()) {
      merged.push(item);
    }
    return merged;
  }, [dedupedRawItems, pinActive, browseSignature]);

  const hasUnfetchedDiscovery =
    initialBrowse && (scanSessionActive || dedupedRawItems.length < 48) &&
    !discovery.isError &&
    effectiveDiscovered > Math.max(browseTotal, syncedDiscovered);
  const total = hasUnfetchedDiscovery
    ? Math.max(browseTotal, effectiveDiscovered, items.length)
    : Math.max(browseTotal, pinActive ? items.length : 0);
  const summaryCatalogTotal = typeof poolSummary?.catalog_total === 'number' ? poolSummary.catalog_total : 0;
  const summaryOwned = typeof poolSummary?.owned === 'number' ? poolSummary.owned : null;
  const summaryMetadataOnly = typeof poolSummary?.metadata_only === 'number'
    ? poolSummary.metadata_only
    : Math.max(0, summaryCatalogTotal - (summaryOwned ?? 0));
  const isZeroOwnedWithMetadata =
    !hasActiveFilter &&
    stock === 'owned' &&
    !isLoading &&
    !isError &&
    items.length === 0 &&
    total === 0 &&
    summaryMetadataOnly > 0;
  const canLoadMorePage =
    Boolean(hasNextPage) && (!scanSessionActive || items.length < total || hasUnfetchedDiscovery);
  const canRefreshNextBatch =
    initialBrowse &&
    !discovery.isError &&
    !canLoadMorePage &&
    items.length > 0 &&
    (hasUnfetchedDiscovery ||
      (scanSessionActive && browseTotal > items.length && browseTotal > driftExhaustedTotal));

  const reportedProblem = useRef('');
  const syncTargetRef = useRef(0);
  const wasScanningRef = useRef(false);
  const countBeforeAutoFetchRef = useRef<number | null>(null);
  const emptyAutoPageRef = useRef(0);

  useEffect(() => {
    pinnedOrderRef.current.clear();
    pinnedSignatureRef.current = browseSignature;
    syncTargetRef.current = 0;
    wasScanningRef.current = false;
    countBeforeAutoFetchRef.current = null;
    emptyAutoPageRef.current = 0;
    setFollowingScan(false);
    setScanSessionActive(false);
    setScanKnownTotal(0);
    setSyncedDiscovered(0);
    setDriftExhaustedTotal(0);
  }, [browseSignature, isAdmin, hasActiveFilter]);

  useEffect(() => {
    refreshNextBatchAbortRef.current?.abort();
    refreshNextBatchAbortRef.current = null;
    setRefreshingNextBatch(false);
    return () => {
      refreshNextBatchAbortRef.current?.abort();
      refreshNextBatchAbortRef.current = null;
    };
  }, [browseSignature, customWallActive]);

  useEffect(() => {
    if (!initialBrowse || !isDefaultSort) {
      pinnedOrderRef.current.clear();
      return;
    }
    if (scanning || scanSessionActive || (watchDiscovery && items.length > 0 && items.length < 48)) {
      pinnedSignatureRef.current = browseSignature;
      for (const item of items) pinnedOrderRef.current.set(item.id, item);
    }
  }, [initialBrowse, isDefaultSort, scanning, scanSessionActive, watchDiscovery, browseSignature, items]);

  useEffect(() => {
    const justFinished = wasScanningRef.current && !scanning && !discovery.isError && discovery.isFetched;
    wasScanningRef.current = scanning;

    if (scanning && initialBrowse) {
      setFollowingScan(true);
      if (isDefaultSort) setScanSessionActive(true);
    } else if (!initialBrowse || (!discovery.isError && discovery.isFetched && !scanning)) {
      setFollowingScan(false);
    }

    if (initialBrowse && !discovery.isError && discovered > 0 && (scanning || followingScan || justFinished)) {
      setScanKnownTotal((prev) => Math.max(prev, discovered));
    }

    if (justFinished && initialBrowse) {
      void qc.invalidateQueries({ queryKey: ['client-config'] });
      void qc.invalidateQueries({ queryKey: ['smart-groups'] });
    }

    if (!problem) {
      reportedProblem.current = '';
      return;
    }
    const key = [problem.library_key, problem.monitor_status].join('|');
    if (items.length && reportedProblem.current !== key) {
      reportedProblem.current = key;
      pushToast(`「${problem.name}」${problem.last_error || '未能完整读取'}。其他影片可以继续看，请到管理片源检查目录后重试。`, 'info');
    }
  }, [
    problem,
    items.length,
    scanning,
    followingScan,
    discovered,
    discovery.isError,
    discovery.isFetched,
    initialBrowse,
    isDefaultSort,
    pushToast,
    qc,
  ]);

  const shouldAutoSyncBrowse =
    initialBrowse &&
    !discovery.isError &&
    !isFetching &&
    !isFetchingNextPage &&
    !refreshingNextBatch &&
    effectiveDiscovered > Math.max(browseTotal, syncedDiscovered) &&
    effectiveDiscovered > syncTargetRef.current &&
    (items.length === 0 || (isDefaultSort && pageCount === 1 && (scanSessionActive || items.length < 48)));

  useEffect(() => {
    if (!shouldAutoSyncBrowse) return;
    const sig = browseSignature;
    const target = effectiveDiscovered;
    syncTargetRef.current = Math.max(syncTargetRef.current, target);
    void refetch().then((res) => {
      if (!res.isError && res.status === 'success' && latestBrowseSignatureRef.current === sig) {
        setSyncedDiscovered((prev) => Math.max(prev, target));
      }
    });
    void qc.invalidateQueries({ queryKey: ['client-config'] });
    void qc.invalidateQueries({ queryKey: ['smart-groups'] });
  }, [shouldAutoSyncBrowse, effectiveDiscovered, refetch, qc, browseSignature]);

  const refreshNextBatch = async () => {
    if (refreshingNextBatch || isFetching || isFetchingNextPage) return;
    const sig = browseSignature;
    const pages = data?.pages ?? [];
    const currentLastPage = pages[pages.length - 1];
    const nextTailOffset = currentLastPage
      ? (currentLastPage.offset || 0) + (currentLastPage.items?.length || 0)
      : 0;
    const knownIds = new Set(items.map((item) => item.id));

    refreshNextBatchAbortRef.current?.abort();
    const controller = new AbortController();
    refreshNextBatchAbortRef.current = controller;
    setRefreshingNextBatch(true);
    try {
      const tailPage = await fetchBrowsePage(nextTailOffset, controller.signal);
      if (controller.signal.aborted || latestBrowseSignatureRef.current !== sig) return;

      const tailNewCount = (tailPage.items || []).filter((item) => !knownIds.has(item.id)).length;
      const tailTotal = Number(tailPage.total || 0);

      if (tailNewCount > 0) {
        qc.setQueryData<InfiniteData<BrowsePage, number>>(browseQueryKey, (old) => {
          if (!old || old.pages.length === 0) {
            return { pages: [tailPage], pageParams: [nextTailOffset] };
          }
          return {
            pages: [...old.pages, tailPage],
            pageParams: [...old.pageParams, nextTailOffset],
          };
        });
        setSyncedDiscovered((prev) => Math.max(prev, effectiveDiscovered, tailTotal));
        syncTargetRef.current = Math.max(syncTargetRef.current, effectiveDiscovered, tailTotal);
        setDriftExhaustedTotal(0);
        emptyAutoPageRef.current = 0;
        void qc.invalidateQueries({ queryKey: ['client-config'] });
        void qc.invalidateQueries({ queryKey: ['smart-groups'] });
        return;
      }

      if (nextTailOffset > 0 && (tailTotal > knownIds.size || effectiveDiscovered > knownIds.size)) {
        const headPage = await fetchBrowsePage(0, controller.signal);
        if (controller.signal.aborted || latestBrowseSignatureRef.current !== sig) return;

        const headNewCount = (headPage.items || []).filter((item) => !knownIds.has(item.id)).length;
        const headTotal = Number(headPage.total || 0);

        qc.setQueryData<InfiniteData<BrowsePage, number>>(browseQueryKey, (old) => {
          if (pinActive || !old || old.pages.length === 0) {
            return { pages: [headPage], pageParams: [0] };
          }
          return {
            pages: [...old.pages, headPage],
            pageParams: [...old.pageParams, 0],
          };
        });
        setSyncedDiscovered((prev) => Math.max(prev, effectiveDiscovered, headTotal));
        syncTargetRef.current = Math.max(syncTargetRef.current, effectiveDiscovered, headTotal);
        emptyAutoPageRef.current = 0;
        if (headNewCount === 0) {
          setDriftExhaustedTotal(Math.max(headTotal, tailTotal));
        } else {
          setDriftExhaustedTotal(0);
          void qc.invalidateQueries({ queryKey: ['client-config'] });
          void qc.invalidateQueries({ queryKey: ['smart-groups'] });
        }
        return;
      }

      if (tailTotal > browseTotal) {
        qc.setQueryData<InfiniteData<BrowsePage, number>>(browseQueryKey, (old) => {
          if (!old || old.pages.length === 0) return old;
          const nextPages = old.pages.slice();
          const lastIdx = nextPages.length - 1;
          nextPages[lastIdx] = { ...nextPages[lastIdx], total: tailTotal };
          return { ...old, pages: nextPages };
        });
      }
      setSyncedDiscovered((prev) => Math.max(prev, effectiveDiscovered, tailTotal));
      syncTargetRef.current = Math.max(syncTargetRef.current, effectiveDiscovered, tailTotal);
      setDriftExhaustedTotal(Math.max(tailTotal, browseTotal));
    } catch {
      if (controller.signal.aborted) return;
      if (latestBrowseSignatureRef.current === sig) {
        pushToast('暂时无法刷新下一批影片，请检查连接后重试。', 'info');
      }
    } finally {
      if (refreshNextBatchAbortRef.current === controller) {
        refreshNextBatchAbortRef.current = null;
        setRefreshingNextBatch(false);
      }
    }
  };

  const discoveryEmptyMeta = scanning
    ? { title: '正在发现影片', desc: '找到的影片会陆续出现在这里，可以直接播放。', actionLabel: '刷新' }
    : problem
      ? { title: problem.last_error || '片库未能完整读取', desc: problem.fix_hint, actionLabel: '管理片源' }
      : discovery.isError
        ? { title: '暂时无法确认扫描进度', desc: '请检查连接后刷新，已经找到的影片仍可观看。', actionLabel: '刷新' }
        : null;
  const handleManualDiscoveryRefresh = () => {
    if (problem && !scanning) return navigate('/admin?tab=sources');
    syncTargetRef.current = 0;
    setDriftExhaustedTotal(0);
    void discovery.refetch();
    if (items.length === 0 || pageCount <= 1) {
      void refetch();
    }
  };

  // TanStack Virtual 万级列表窗口行虚拟化（与顶栏 grid_columns 默认 3 列保持一致）
  const cols = useGridCols(layout, Number(cloudPrefs.grid_columns || 3));
  const rowCount = creatorKind || layout === 'masonry' ? 0 : Math.ceil(items.length / Math.max(1, cols));
  const listContainerRef = useRef<HTMLDivElement | null>(null);

  const [resumeGrid] = useState(() => (
    nav === 'POP' && lastGrid?.key === location.key && lastGrid.cols === cols
    && lastGrid.layout === layout && lastGrid.width === window.innerWidth ? lastGrid : null
  ));
  const rowVirtualizer = useWindowVirtualizer({
    count: rowCount,
    estimateSize: () => (layout === 'list' ? 84 : layout === 'justified' ? 245 : 330),
    overscan: 4,
    scrollMargin: listContainerRef.current?.offsetTop ?? resumeGrid?.margin ?? 0,
    ...(resumeGrid ? { initialMeasurementsCache: resumeGrid.rows, initialOffset: resumeGrid.y } : {}),
  });
  React.useLayoutEffect(() => () => {
    if (rowVirtualizer.options.count && (rowVirtualizer.scrollOffset ?? 0) > 0) {
      lastGrid = {
        key: location.key, width: window.innerWidth, cols, layout,
        margin: rowVirtualizer.options.scrollMargin,
        y: rowVirtualizer.scrollOffset ?? 0,
        rows: rowVirtualizer.takeSnapshot(),
      };
    } else {
      lastGrid = null;
    }
  }, [rowVirtualizer, location.key, cols, layout]);

  useEffect(() => {
    if (isFetchingNextPage || countBeforeAutoFetchRef.current === null) return;
    if (items.length > countBeforeAutoFetchRef.current) {
      emptyAutoPageRef.current = 0;
    } else {
      emptyAutoPageRef.current += 1;
    }
    countBeforeAutoFetchRef.current = null;
  }, [isFetchingNextPage, items.length]);

  // 滚到底部自动续页
  const virtualItems = rowVirtualizer.getVirtualItems();
  useEffect(() => {
    if (
      layout === 'masonry' ||
      !canLoadMorePage ||
      isFetchingNextPage ||
      refreshingNextBatch ||
      // Inserts at the front can shift a complete page into the pinned set.
      // Continue only across the finite overlap with already loaded cards.
      emptyAutoPageRef.current >= (scanSessionActive ? 1 + Math.ceil(items.length / 48) : 1) ||
      virtualItems.length === 0
    ) {
      return;
    }
    const last = virtualItems[virtualItems.length - 1];
    if (last && last.index >= rowCount - 2) {
      countBeforeAutoFetchRef.current = items.length;
      void fetchNextPage();
    }
  }, [virtualItems, rowCount, layout, canLoadMorePage, isFetchingNextPage, refreshingNextBatch, scanSessionActive, items.length, fetchNextPage]);

  const toggleLibrary = (id: number) =>
    setLibraryIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  const toggleMark = (mk: string) =>
    setMarks((prev) => (prev.includes(mk) ? prev.filter((x) => x !== mk) : [...prev, mk]));
  const toggleFemaleCount = (n: number) => {
    setFemaleMin(0);
    setFemaleN((prev) => (prev.includes(n) ? prev.filter((x) => x !== n) : [...prev, n]));
  };
  const toggleFemaleFourPlus = () => {
    setFemaleN([]);
    setFemaleMin((v) => (v === 4 ? 0 : 4));
  };
  const toggleMaleCount = (n: number) => {
    setMaleMin(0);
    setMaleN((prev) => (prev.includes(n) ? prev.filter((x) => x !== n) : [...prev, n]));
  };
  const toggleMaleThreePlus = () => {
    setMaleN([]);
    setMaleMin((v) => (v === 3 ? 0 : 3));
  };
  const toggleTagName = (t: string) =>
    setTagNames((prev) => (prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t]));

  const advancedFilters: Array<{ label: string; remove: () => void }> = [];
  if (watchState) advancedFilters.push({ label: WATCH_STATES.find((w) => w.key === watchState)?.label || watchState, remove: () => setWatchState('') });
  if (watchLaterOnly) advancedFilters.push({ label: '稍后再看', remove: () => setWatchLaterOnly(false) });
  if (multiOnly) advancedFilters.push({ label: '仅多版本', remove: () => setMultiOnly(false) });
  if (onlineOnly) advancedFilters.push({ label: '仅在线片源', remove: () => setOnlineOnly(false) });
  if (qmode === 'or') advancedFilters.push({ label: '任一关键词', remove: () => setQmode('and') });
  if (yearFrom || yearTo) advancedFilters.push({
    label: `${yearFrom || '…'}–${yearTo || '今'}年`, remove: () => { setYearFrom(''); setYearTo(''); },
  });
  if (prefix.trim()) advancedFilters.push({ label: `前缀 ${prefix.trim()}`, remove: () => setPrefix('') });
  if (minScore) advancedFilters.push({ label: `作品评分 ≥ ${minScore}`, remove: () => setMinScore(0) });
  if (studio.trim()) advancedFilters.push({ label: `片商 ${studio.trim()}`, remove: () => setStudio('') });
  if (series.trim()) advancedFilters.push({ label: `系列 ${series.trim()}`, remove: () => setSeries('') });
  if (director.trim()) advancedFilters.push({ label: `导演 ${director.trim()}`, remove: () => setDirector('') });
  for (const tag of tagNames) advancedFilters.push({ label: `标签 ${tag}`, remove: () => toggleTagName(tag) });
  if (ageBand) advancedFilters.push({ label: activeAge?.label || ageBand, remove: () => setAgeBand('') });
  for (const n of femaleN) advancedFilters.push({ label: `${n} 女`, remove: () => toggleFemaleCount(n) });
  for (const n of maleN) advancedFilters.push({ label: `${n} 男`, remove: () => toggleMaleCount(n) });
  if (femaleMin) advancedFilters.push({ label: `${femaleMin}+ 女`, remove: () => setFemaleMin(0) });
  if (maleMin) advancedFilters.push({ label: `${maleMin}+ 男`, remove: () => setMaleMin(0) });
  for (const [key, value] of Object.entries(criteria)) {
    if (key !== 'stock') {
      const label = describeCriterion(key, value);
      if (label) advancedFilters.push({ label, remove: () => setCriterion(key, '') });
    }
  }
  const advancedActiveCount = advancedFilters.length;

  const filters: typeof advancedFilters = [];
  if (stock !== defaultStock) filters.push({ label: describeCriterion('stock', stock), remove: () => setCriterion('stock', '') });
  if (contentType) filters.push({ label: channelLabel(contentType, cfg?.content_types), remove: () => selectChannel('') });
  if (q.trim()) filters.push({ label: `搜「${q.trim()}」`, remove: () => setQ('') });
  if (facetName) filters.push({ label: facetDisplayLabel, remove: () => { setFacetKind(''); setFacetName(''); } });
  if (collectionId) filters.push({ label: `清单 #${collectionId}`, remove: () => setCollectionId(0) });
  for (const id of libraryIds) {
    const lib = libraries.find((l) => l.id === id);
    filters.push({ label: lib ? libraryLabel(lib) : `目录 #${id}`, remove: () => toggleLibrary(id) });
  }
  for (const mark of marks) filters.push({ label: mark, remove: () => toggleMark(mark) });
  if (minRating) filters.push({ label: minRating === 5 ? '仅5星' : `≥${minRating}星`, remove: () => setMinRating(0) });
  filters.push(...advancedFilters);
  const currentFilterSummary = filters.map((f) =>
    isPersonalTagFacet && f.label === facetDisplayLabel ? '我的标签' : f.label,
  );

  const personalView = Boolean(watchLaterOnly || collectionId || isPersonalTagFacet || activeGroupKey);
  const canGroup = isAdmin && !personalView && !transport.isDemoMode();
  const buildGroupFilterSpec = () => {
    const libraryKeys = libraries.filter((lib) => libraryIds.includes(lib.id) && lib.key).map((lib) => lib.key);
    const param = browseParams(browseQuery);
    for (const key of ['limit', 'offset', 'order', 'sort', 'random_seed', 'series_collapse', 'group_key', 'library_id', 'libs']) param.delete(key);
    if (libraryKeys.length) param.set('libs', libraryKeys.join(','));
    return {
      library_query: Object.fromEntries(param),
      content_types: contentType ? [contentType] : undefined,
      libraries: libraryKeys.length > 0 ? libraryKeys : undefined,
      marks: marks.length > 0 ? marks : undefined,
      min_rating: minRating > 0 ? minRating : undefined,
      q: effectiveQuery || undefined,
      year_from: savedFrom || undefined,
      year_to: savedTo || undefined,
      studio: debouncedStudio.trim() || undefined,
      tags: tagNames.length > 0 ? tagNames : undefined,
      series: debouncedSeries.trim() || undefined,
      prefix: debouncedPrefix.trim() || undefined,
      state: watchState || undefined,
      min_score: minScore > 0 ? minScore : undefined,
      online_only: onlineOnly || undefined,
      multi_version: multiOnly || undefined,
    };
  };

  const groupPreviewFilter = canGroup ? buildGroupFilterSpec() : {};
  const { data: previewRes, isFetching: previewFetching, isError: previewError } = useQuery({
    queryKey: ['group-preview', groupPreviewFilter],
    queryFn: () => previewSmartGroupV1(groupPreviewFilter),
    enabled: savePopoverOpen && canGroup && filters.length > 0,
    staleTime: 10_000,
  });
  const previewHitCount = previewRes?.ok ? previewRes.total : total;

  const openSaveFilterPopover = () => {
    if (!savePopoverOpen) {
      const suggested =
        currentFilterSummary.slice(0, 2).join(' · ') ||
        (sort === 'score' ? '高分精选' : '我的分组');
      setSaveName(suggested);
      setSavePinned(true);
      setSavePrivate(false);
    }
    setSavePopoverOpen((v) => !v);
  };

  const currentFilters: Omit<SavedView, 'id' | 'name'> = {
    criteria,
    groupKey: activeGroupKey || undefined,
    contentType: contentType || undefined,
    libraryIds,
    sort,
    order,
    marks,
    minRating,
    colorMood: '',
    q,
    collectionId: collectionId || undefined,
    facetKind: facetKind || undefined,
    facetName: facetName || undefined,
    watchState: watchState || undefined,
    watchLater: watchLaterOnly || undefined,
    multiOnly: multiOnly || undefined,
    onlineOnly: onlineOnly || undefined,
    qmode: qmode !== 'and' ? qmode : undefined,
    yearFrom: yearFrom.trim() || undefined,
    yearTo: yearTo.trim() || undefined,
    prefix: prefix.trim() || undefined,
    minScore: minScore > 0 ? minScore : undefined,
    studio: studio.trim() || undefined,
    series: series.trim() || undefined,
    director: director.trim() || undefined,
    tagNames: tagNames.length > 0 ? tagNames : undefined,
    ageBand: ageBand || undefined,
    femaleN: femaleN.length > 0 ? femaleN : undefined,
    femaleMin: femaleMin > 0 ? femaleMin : undefined,
    maleN: maleN.length > 0 ? maleN : undefined,
    maleMin: maleMin > 0 ? maleMin : undefined,
  };
  // Keep transient filters only in the existing account query cache. A new
  // visit starts fresh, browser Back returns to the exact selection.
  useEffect(() => {
    if (memoryAccess.scope) qc.setQueryData(historyKey, {
      filters: currentFilters, advanced: showAdvanced, open: showFilters, randomSeed,
    });
  }, [qc, historyKey, memoryAccess.scope, browseSignature, showFilters, showAdvanced, q, randomSeed]);

  const confirmSaveView = async () => {
    if (saving || (canGroup && previewFetching)) return;
    const finalName = saveName.trim();
    if (!finalName) {
      pushToast('请先输入分组名称', 'danger');
      return;
    }
    const libraryKeys = libraries.filter(lib => libraryIds.includes(lib.id) && lib.key).map(lib => lib.key);
    if (canGroup && (previewError || libraryKeys.length !== libraryIds.length)) {
      pushToast('未能核对全部条件。请检查目录和筛选范围，再试一次。', 'danger');
      return;
    }
    if (canGroup) {
      setSaving(true);
      try {
        await createSmartGroupV1({
          name: finalName,
          pinned: savePrivate ? false : savePinned,
          visibility_mode: savePrivate ? 'private' : 'normal',
          filter: buildGroupFilterSpec(),
        });
        setSavePopoverOpen(false);
        void qc.invalidateQueries({ queryKey: ['smart-groups'] });
        pushToast(`已保存分组「${finalName}」`, 'accent');
        return;
      } catch {
        pushToast('分组没有保存。请检查权限与连接，原筛选条件已保留。', 'danger');
        return;
      } finally {
        setSaving(false);
      }
    }
    addSavedView({ ...currentFilters, name: finalName, criteria: selectedCriteria });
    setSavePopoverOpen(false);
  };

  function resetAdvancedOnly() {
    setCriteria({});
    setWatchState('');
    setWatchLaterOnly(false);
    setMultiOnly(false);
    setOnlineOnly(false);
    setQmode('and');
    setYearFrom('');
    setYearTo('');
    setPrefix('');
    setMinScore(0);
    setStudio('');
    setSeries('');
    setDirector('');
    setTagNames([]);
    setAgeBand('');
    setFemaleN([]);
    setFemaleMin(0);
    setMaleN([]);
    setMaleMin(0);
  }

  const handleQuickFav = async (item: MediaItem) => {
    const next = !item.favorite;
    await toggleFavorite(item.id, next);
    pushToast(`${item.number} ${next ? '已加入收藏 ♥' : '已取消收藏'}`, 'accent');
    qc.setQueriesData<{ pages?: Array<{ items?: MediaItem[] }>; pageParams?: unknown[] }>(
      { queryKey: ['browse'] },
      (old) => {
        if (!old?.pages) return old;
        return {
          ...old,
          pages: old.pages.map((p) => ({
            ...p,
            items: p.items?.map((it) => (it.id === item.id ? { ...it, favorite: next } : it)),
          })),
        };
      },
    );
    if (watchState === 'fav' || activeGroupKey) {
      void qc.invalidateQueries({ queryKey: ['browse'] });
    }
  };

  const resetAll = () => {
    setQ('');
    setLibraryIds([]);
    setMarks([]);
    setMinRating(0);
    resetAdvancedOnly();
    setCollectionId(0);
    setFacetKind('');
    setFacetName('');
    setSearchParams({});
  };

  const goToAdvancedFilter = (tab?: 'cast') => {
    const sp = new URLSearchParams();
    if (tab) sp.set('tab', tab);
    if (activeGroupKey) sp.set('group', activeGroupKey);
    if (contentType) sp.set('ct', contentType);
    if (libraryIds.length) sp.set('libs', libraryIds.join(','));
    if (q.trim()) sp.set('q', q.trim());
    if (stock && stock !== 'all' && stock !== 'owned') sp.set('stock', stock);
    if (criteria.sub === '1' || criteria.sub === 'zh') sp.set('sub', 'zh');
    if (marks.length) sp.set('marks', marks.join(','));
    if (watchState === 'rated') {
      sp.set('myrating', String(Math.max(4, minRating)));
    } else {
      if (watchState) sp.set('state', watchState);
      if (minRating > 0) sp.set('myrating', String(minRating));
    }
    if (watchLaterOnly) sp.set('watchlater', '1');
    if (minScore > 0) sp.set('min_score', String(minScore));
    if (multiOnly) sp.set('multi', '1');
    if (validYearFrom) sp.set('year_from', validYearFrom);
    if (validYearTo) sp.set('year_to', validYearTo);
    if (prefix.trim()) sp.set('prefix', prefix.trim().toUpperCase());
    if (studio.trim()) sp.set('studio', studio.trim());
    if (series.trim()) sp.set('series', series.trim());
    if (director.trim()) sp.set('director', director.trim());
    if (tagNames.length) sp.set('tag_names', tagNames.join(','));
    if (femaleN.length) sp.set('female_n', femaleN.join(','));
    if (femaleMin > 0) sp.set('female_min', String(femaleMin));
    if (maleN.length) sp.set('male_n', maleN.join(','));
    if (maleMin > 0) sp.set('male_min', String(maleMin));
    const ageMap: Record<string, string> = {
      '18-22': '18-22',
      '23-28': '23-27',
      '29-35': '28-35',
      '36+': '35+',
    };
    if (ageBand && ageMap[ageBand]) sp.set('age', ageMap[ageBand]);
    const qs = sp.toString();
    navigate(qs ? `/advanced-filter?${qs}` : '/advanced-filter');
  };

  return (
    <div className="space-y-3">
      <AmbientBackdrop />

      {/* 顶部控制条 */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            {safeReturnTo && safeReturnLabel ? (
              <GlassCapsule size="sm" onClick={() => navigate(safeReturnTo)}>
                <ChevronLeft className="w-3.5 h-3.5" />
                <span className="max-w-[12rem] truncate">{bossMode ? '返回上一页' : safeReturnLabel}</span>
              </GlassCapsule>
            ) : null}
            <h1 className="text-2xl font-bold text-white tracking-tight">
              {activeGroup
                ? `${activeGroup.icon || '✨'} ${activeGroup.name}`
                : facetName
                  ? `${facetDisplayLabel}`
                  : collectionId > 0
                    ? `清单 #${collectionId}`
                    : '媒体库'}
            </h1>
            {!customWallActive ? (
              <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                {isZeroOwnedWithMetadata
                  ? '有片源 0 部'
                  : `${total} ${seriesCollapse ? '个系列' : browseQuery.seriesCollapse ? '项' : '部'}`}
              </span>
            ) : null}
            {canShowPicks && !activeGroupKey ? (
              <div className="flex flex-wrap items-center gap-1.5">
                <div
                  role="group"
                  aria-label="片库挑选入口"
                  className="inline-flex items-center gap-0.5 rounded-full glass-bar edge-light-subtle p-0.5 text-xs"
                >
                  <button
                    type="button"
                    onClick={() => navigate('/library/picks?state=review')}
                    className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 font-medium text-[var(--ink)] bg-[var(--soft)]/70 hover:bg-[var(--soft)] transition-colors cursor-pointer whitespace-nowrap"
                  >
                    <span>待挑选</span>
                    {(poolSummary?.review ?? 0) > 0 ? (
                      <span className="rounded-full bg-[var(--bg-root)]/60 px-1.5 text-[11px] tabular-nums">
                        {poolSummary!.review}
                      </span>
                    ) : null}
                  </button>
                  <button
                    type="button"
                    onClick={() => navigate('/library/picks?state=recent')}
                    className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06] transition-colors cursor-pointer whitespace-nowrap"
                  >
                    <span>订阅更新</span>
                    {(poolSummary?.recent ?? 0) > 0 ? (
                      <span className="rounded-full bg-[var(--stroke)] px-1.5 text-[11px] tabular-nums">
                        {poolSummary!.recent}
                      </span>
                    ) : null}
                  </button>
                  <button
                    type="button"
                    onClick={() => navigate('/library/picks?state=wanted')}
                    className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06] transition-colors cursor-pointer whitespace-nowrap"
                  >
                    <span>想看</span>
                    {(poolSummary?.wanted ?? 0) > 0 ? (
                      <span className="rounded-full bg-[var(--stroke)] px-1.5 text-[11px] tabular-nums">
                        {poolSummary!.wanted}
                      </span>
                    ) : null}
                  </button>
                </div>
                <GlassCapsule
                  size="sm"
                  dim
                  title="关注雷达与来源管理"
                  onClick={() => navigate('/library/picks?mode=radar')}
                >
                  <span>追更雷达</span>
                  {(poolSummary?.issues ?? 0) > 0 ? (
                    <span className="rounded-full bg-[var(--gold)]/20 px-1.5 text-[11px] text-[var(--gold)] tabular-nums">
                      {poolSummary!.issues}
                    </span>
                  ) : null}
                </GlassCapsule>
              </div>
            ) : null}
            {!contentType && !effectiveQuery && !libraryIds.length && !activeGroupKey && !watchLaterOnly && !savedView && !collectionId && !facetName &&
              <GlassCapsule size="sm" active={urlView === 'videos'} onClick={() => setChannelView(urlView === 'videos' ? 'collections' : 'videos')}>
                {urlView === 'videos' ? '按创作者和剧集归集' : '展开全部作品'}
              </GlassCapsule>}
            {!bossMode && !activeGroupKey && (cfg?.owned_counts?.comic_3d ?? 0) > 0 && !customWallActive && (
              <GlassCapsule size="sm" onClick={() => navigate('/library/dramas')}>我的短剧</GlassCapsule>
            )}
            {activeGroupKey ? (
              <GlassCapsule size="sm" onClick={exitGroup}>
                退出片单 <X className="w-3 h-3" />
              </GlassCapsule>
            ) : null}
          </div>
        </div>

        {!customWallActive ? (
        <div className="flex flex-wrap items-center gap-2">
          {/* 内联列数密度缩放（宽大 / 标准 / 紧凑，窄屏隐藏以免占位） */}
          <div className="hidden sm:flex items-center gap-0.5 p-1 rounded-2xl glass-bar edge-light-subtle text-[11px]">
            {([
              { cols: 2, label: '宽大' },
              { cols: 3, label: '标准' },
              { cols: 4, label: '紧凑' },
            ] as const).map((d) => {
              const curCols = Number(cloudPrefs.grid_columns || 3);
              const active = curCols === d.cols;
              return (
                <button
                  key={d.cols}
                  type="button"
                  onClick={() => void updateCloudPrefs({ grid_columns: d.cols })}
                  className={`px-2 py-1 rounded-xl transition-colors cursor-pointer ${
                    active ? 'bg-[var(--soft)] text-[var(--ink)] font-semibold' : 'text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  {d.label}
                </button>
              );
            })}
          </div>
          <div className="flex items-center gap-1 p-1 rounded-2xl glass-bar edge-light-subtle edge-light">
            <GlassIconButton
              className="!w-8 !h-8 !rounded-xl"
              edgeLight={false}
              active={layout === 'masonry'}
              title="瀑布流 (Alt+1)"
              onClick={() => setLayout('masonry')}
            >
              <Columns3 className="w-4 h-4" />
            </GlassIconButton>
            <GlassIconButton
              className="!w-8 !h-8 !rounded-xl"
              edgeLight={false}
              active={layout === 'justified'}
              title="等高横图行 (Alt+2)"
              onClick={() => setLayout('justified')}
            >
              <LayoutGrid className="w-4 h-4" />
            </GlassIconButton>
            <GlassIconButton
              className="!w-8 !h-8 !rounded-xl"
              edgeLight={false}
              active={layout === 'grid'}
              title="标准海报墙 (Alt+3)"
              onClick={() => setLayout('grid')}
            >
              <Grid2x2 className="w-4 h-4" />
            </GlassIconButton>
            <GlassIconButton
              className="!w-8 !h-8 !rounded-xl"
              edgeLight={false}
              active={layout === 'list'}
              title="高密度列表 (Alt+4)"
              onClick={() => setLayout('list')}
            >
              <List className="w-4 h-4" />
            </GlassIconButton>
          </div>
        </div>
        ) : null}
      </div>

      {/* 顶部片库频道条：在片单内部时不再混入无关的全库内容大类，保持片单视图干净聚焦 */}
      {!activeGroupKey && (cfg?.content_types?.length || smartGroups.length > 0) ? (
        <div className="space-y-2">
          <div className="space-y-2 min-w-0">
            <ContentChannels channels={channels ?? []}
              value={activeGroupKey ? '__none__' : contentType} onChange={selectChannel}>
              {smartGroups.map((g) => (
                <GlassCapsule
                  key={g.group_key}
                  size="sm"
                  active={activeGroupKey === g.group_key}
                  onClick={() => selectGroup(activeGroupKey === g.group_key ? '' : g.group_key)}
                >
                  {g.visibility_mode === 'private' ? <Lock className="w-3 h-3 text-[var(--gold)]" /> : null}
                  <span className="truncate max-w-44">{g.name}</span>
                  <span className="rounded-full px-1.5 text-[11px] bg-[var(--stroke)] tabular-nums">{g.item_count}</span>
                </GlassCapsule>
              ))}
              <GlassCapsule
                size="sm"
                onClick={() => {
                  setShowFilters(true);
                  openSaveFilterPopover();
                }}
              >
                <Plus className="w-3.5 h-3.5 text-[var(--ink)]" /> 新建
              </GlassCapsule>
              {smartGroups.length > 0 && isAdmin ? (
                <button
                  type="button"
                  onClick={() => setManageGroupsOpen((v) => !v)}
                  className="ml-1 text-[11px] text-[var(--text-faint)] hover:text-white cursor-pointer"
                >
                  {manageGroupsOpen ? '完成' : '管理'}
                </button>
              ) : null}
            </ContentChannels>

            {contentType === 'cn_selfie' ? (
              <div className="flex items-center gap-1 p-1 rounded-full glass-bar edge-light-subtle shrink-0">
                <GlassCapsule size="sm" active={cnViewMode === 'creators'} onClick={() => setChannelView('creators')}>
                  <Users className="w-3.5 h-3.5" /> 按网黄
                </GlassCapsule>
                <GlassCapsule size="sm" active={cnViewMode === 'videos'} onClick={() => setChannelView('videos')}>
                  {urlView === 'unfiled' ? '其他作品 · 查看全部视频' : '全部视频'}
                </GlassCapsule>
              </div>
            ) : contentType === 'western' ? (
              <div className="flex items-center gap-1 p-1 rounded-full glass-bar edge-light-subtle shrink-0">
                <GlassCapsule size="sm" active={westernViewMode === 'videos'} onClick={() => setChannelView('videos')}>
                  全部影片
                </GlassCapsule>
                <GlassCapsule size="sm" active={westernViewMode === 'actors'} onClick={() => setChannelView('actors')}>
                  <Users className="w-3.5 h-3.5" /> 按演员
                </GlassCapsule>
                <GlassCapsule size="sm" active={westernViewMode === 'studios'} onClick={() => setChannelView('studios')}>
                  按厂牌
                </GlassCapsule>
              </div>
            ) : seriesChannel ? (
              <div className="flex items-center gap-1 p-1 rounded-full glass-bar edge-light-subtle shrink-0">
                <GlassCapsule size="sm" active={seriesCollapse} onClick={() => setChannelView('series')}>
                  按系列折叠
                </GlassCapsule>
                <GlassCapsule size="sm" active={!seriesCollapse && !browseQuery.episodeGroup} onClick={() => setChannelView('episodes')}>
                  全部单集
                </GlassCapsule>
                {browseQuery.episodeGroup && <GlassCapsule size="sm" active onClick={() => navigate(-1)}>返回系列</GlassCapsule>}
              </div>
            ) : null}
          </div>

          {manageGroupsOpen && smartGroups.length > 0 ? (
            <div className="glass-card p-3 flex flex-wrap items-center gap-2 text-xs">
              <span className="text-[var(--text-dim)]">管理已保存分组：</span>
              {smartGroups.map((g) => (
                <span
                  key={g.group_key}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-white"
                >
                  {g.visibility_mode === 'private' ? <Lock className="w-3 h-3 text-[var(--gold)]" /> : null}
                  <span>{g.name}</span>
                  <button
                    type="button"
                    title="删除分组"
                    onClick={async () => {
                      if (!(await askConfirm({
                        title: '删除分组',
                        message: `确认删除分组「${g.name}」吗？（不会影响任何影片文件）`,
                        confirmLabel: '确认删除',
                        danger: true,
                      }))) return;
                      try {
                        await deleteSmartGroupV1(g.group_key);
                        if (activeGroupKey === g.group_key) exitGroup();
                        void qc.invalidateQueries({ queryKey: ['smart-groups'] });
                        pushToast(`已删除分组「${g.name}」`, 'info');
                      } catch (err) {
                        pushToast(err instanceof Error ? err.message : '删除分组失败，请稍后重试', 'danger');
                      }
                    }}
                    className="text-[var(--text-dim)] hover:text-rose-300 cursor-pointer"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </span>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      <div className={creatorKind ? 'relative z-10' : 'glass-card relative z-10 p-3.5 space-y-3'}>
        <div className="flex flex-wrap items-center gap-2">
          {savedViews.length > 0 && (
            <details className={creatorKind ? "md:hidden w-full text-xs text-[var(--text-dim)] order-last" : "md:hidden w-full text-xs text-[var(--text-dim)]"}>
              <summary className="cursor-pointer py-1.5 text-[var(--ink)]">常用筛选 · {savedView?.name || savedViews.length}</summary>
              <div className="max-h-52 overflow-y-auto">
                {savedViews.map(view => (
                  <div key={view.id} className="flex items-center">
                    <button type="button" className="text-left truncate flex-1 py-3" onClick={e => {
                      e.currentTarget.closest('details')?.removeAttribute('open');
                      navigate(`/library?sv=${encodeURIComponent(view.id)}`);
                    }}>{view.name}</button>
                    <button type="button" aria-label={`删除常用筛选 ${view.name}`} className="px-3 py-3"
                      onClick={() => removeSavedView(view.id)}>移除</button>
                  </div>
                ))}
              </div>
            </details>
          )}
          <div className="relative min-w-0 basis-full lg:flex-1 lg:basis-56 lg:mr-auto">
            <Search className="w-4 h-4 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input value={q} onChange={(e) => setQ(e.target.value)}
              placeholder={
                studioWallActive ? '搜索厂牌名…' : creatorKind === 'western_performer' ? '搜索演员或别名…' : creatorKind ? '搜索创作者或别名…' : '搜当前片库的番号、标题或演员…'
              }
              aria-label="搜索媒体库"
              className="w-full pl-9 pr-8 py-2 rounded-xl bg-[var(--bg-root)] border border-[var(--stroke)] text-sm placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]" />
            {q && (
              <button type="button" aria-label="清空搜索" onClick={() => setQ('')}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-dim)] hover:text-[var(--ink)] cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            )}
          </div>
          {!customWallActive ? (
          <>
          <div className="flex items-center gap-1">
            <label className="inline-flex items-center max-w-full rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] pl-3 pr-2 text-xs text-[var(--text-dim)]">
              <span className="shrink-0">排序：</span>
              <select value={sort} onChange={(e) => setSort(e.target.value)} aria-label="排序"
                title="片长优先用文件实测时长，缺失时参考资料。仅看已测量的文件请用更多筛选。"
                className="min-w-0 max-w-[14rem] py-2 cursor-pointer text-[var(--text-primary)] bg-[var(--bg-raised)]">
                {sort === 'runtime' && <option hidden value="runtime">按资料时长</option>}
                {sort === 'file_duration' && <option hidden value="file_duration">按文件时长</option>}
                {SORT_OPTIONS.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
              </select>
            </label>
            <GlassIconButton className="!w-8 !h-8" edgeLight={false}
              title={order === 'desc' ? '当前降序，切换为升序' : '当前升序，切换为降序'}
              onClick={() => setOrder(order === 'desc' ? 'asc' : 'desc')}>
              {order === 'desc' ? <ArrowDown className="w-4 h-4" /> : <ArrowUp className="w-4 h-4" />}
            </GlassIconButton>
            {sort === 'random' ? (
              <GlassIconButton
                className="!w-8 !h-8"
                edgeLight={false}
                title="换一批随机排序"
                aria-label="换一批随机排序"
                onClick={rollRandomSeed}
              >
                <RefreshCw className="w-4 h-4" />
              </GlassIconButton>
            ) : null}
          </div>
          {(() => {
            const panelFilterCount = libraryIds.length + marks.length + (minRating > 0 ? 1 : 0) + advancedActiveCount;
            return (
              <GlassCapsule
                size="sm"
                active={showFilters || panelFilterCount > 0}
                aria-expanded={showFilters}
                onClick={() => {
                  if (showFilters) {
                    setShowFilters(false);
                    setShowAdvanced(false);
                  } else {
                    setShowFilters(true);
                  }
                }}
                title="展开或收起片库筛选（目录、特征、观看状态、年份、时长、标签、片商等）"
              >
                <SlidersHorizontal className="w-3.5 h-3.5" />
                <span>{showFilters ? '收起筛选' : '筛选'}</span>
                {panelFilterCount > 0 ? (
                  <span className="ml-0.5 px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-[var(--accent)] text-[var(--on-accent)] tabular-nums">
                    {panelFilterCount}
                  </span>
                ) : null}
                {showFilters ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
              </GlassCapsule>
            );
          })()}
          <GlassCapsule
            size="sm"
            onClick={() => goToAdvancedFilter()}
            title={
              activeGroup
                ? `带入片单「${activeGroup.name}」与当前条件进入高级筛选`
                : '带入当前范围与条件进入多维高级筛选（支持造型、剧情、排除等）'
            }
          >
            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" />
            <span>高级筛选</span>
          </GlassCapsule>

          {isAdmin && !transport.isDemoMode() && !bossMode ? (
            <div ref={quickScrapeRef} className="relative">
              <GlassCapsule
                size="sm"
                active={quickScrapeOpen}
                aria-expanded={quickScrapeOpen}
                onClick={() => {
                  if (!quickScrapeOpen && looksLikeScrapeCode(q) && !quickScrapeInput) {
                    setQuickScrapeInput(q.trim().toUpperCase());
                  }
                  setQuickScrapeOpen((v) => !v);
                }}
                title="手动输入单个或多个全新番号，直接建档刮削入库"
              >
                <Plus className="w-3.5 h-3.5 text-[var(--ink)]" />
                <span>加番号</span>
              </GlassCapsule>
              {quickScrapeOpen ? (
                <div className="absolute right-0 mt-2 w-96 max-w-[calc(100vw-2rem)] p-4 rounded-2xl bg-[var(--bg-raised)] backdrop-blur-2xl border border-[var(--stroke-hi)] edge-light z-50 space-y-3 shadow-2xl">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-white">手动添加番号直接入库</span>
                    <button
                      type="button"
                      aria-label="关闭添加番号"
                      onClick={() => setQuickScrapeOpen(false)}
                      className="text-[var(--text-dim)] hover:text-white cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                  <textarea
                    autoFocus
                    rows={2}
                    value={quickScrapeInput}
                    onChange={(e) => setQuickScrapeInput(e.target.value)}
                    onKeyDown={(e) => {
                      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !e.nativeEvent.isComposing) {
                        e.preventDefault();
                        void runQuickScrape();
                      }
                    }}
                    placeholder="输入单个或多个番号（逗号、空格或换行分隔，最多 20 个）&#10;例如：SONE-123, PPPD-130"
                    className="w-full px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke-hi)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--accent)] font-mono uppercase resize-none"
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--text-dim)]">
                      <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={quickScrapeNow}
                          onChange={(e) => setQuickScrapeNow(e.target.checked)}
                          className="accent-[var(--accent)]"
                        />
                        <span>立即联网刮削</span>
                      </label>
                      <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={quickAddWanted}
                          onChange={(e) => setQuickAddWanted(e.target.checked)}
                          className="accent-[var(--accent)]"
                        />
                        <span>同时加入想看</span>
                      </label>
                    </div>
                    <PrimaryCta
                      size="sm"
                      disabled={quickScrapeBusy || !quickScrapeInput.trim()}
                      onClick={() => void runQuickScrape()}
                    >
                      {quickScrapeBusy ? '入库中…' : '建档入库'}
                    </PrimaryCta>
                  </div>
                  <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                    无需本地视频文件即可提前建档与查取封面简介；日后同名视频入库会自动合并到同一条目。
                  </p>
                  {quickScrapeResult ? (
                    <div
                      className={`rounded-xl border p-3 space-y-2 text-xs max-h-56 overflow-y-auto ${
                        quickScrapeResult.ok
                          ? 'border-[var(--stroke-hi)] bg-[var(--card)]'
                          : 'border-rose-500/30 bg-rose-500/10'
                      }`}
                    >
                      {quickScrapeResult.ok ? (
                        <div className="space-y-2">
                          <div className="text-[11px] text-[var(--text-dim)]">
                            新建 {quickScrapeResult.created} 部 · 库内已有 {quickScrapeResult.existing} 部
                          </div>
                          {quickScrapeResult.items.map((it) => (
                            <div
                              key={`${it.canonical_key}-${it.item_id}`}
                              className="flex items-center justify-between gap-2 p-2 rounded-lg bg-white/[0.04] border border-white/[0.06]"
                            >
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5">
                                  <span className="font-mono font-bold text-[var(--ink)]">{it.number}</span>
                                  <span className={`px-1.5 py-0.2 rounded text-[10px] ${
                                    it.status === 'existing'
                                      ? 'bg-white/10 text-[var(--text-dim)]'
                                      : 'bg-emerald-500/15 text-emerald-300'
                                  }`}>
                                    {it.status === 'existing' ? '已存在' : '已建档'}
                                  </span>
                                  {it.scraped ? (
                                    <span className="text-[10px] text-emerald-300/90">已补资料</span>
                                  ) : it.scrape_note ? (
                                    <span className="text-[10px] text-amber-300/90 truncate">{it.scrape_note}</span>
                                  ) : null}
                                </div>
                                {it.title && it.title !== it.number ? (
                                  <div className="text-[11px] text-white/85 truncate mt-0.5">{it.title}</div>
                                ) : null}
                              </div>
                              {it.item_id > 0 ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setQuickScrapeOpen(false);
                                    navigate(`/item/${it.item_id}`);
                                  }}
                                  className="shrink-0 px-2.5 py-1 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] hover:brightness-110 cursor-pointer"
                                >
                                  查看 →
                                </button>
                              ) : null}
                            </div>
                          ))}
                        </div>
                      ) : (
                        <div className="text-rose-200 leading-relaxed">
                          {quickScrapeResult.error || '未能入库，请确认番号是否正确或稍后重试。'}
                        </div>
                      )}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}

          {(filters.length > 0 || savePopoverOpen) ? (
          <div ref={savePopoverRef} className="relative ml-auto">
            <GlassCapsule
              size="sm"
              edgeLight
              active={savePopoverOpen}
              onClick={openSaveFilterPopover}
            >
              <BookmarkPlus className="w-3.5 h-3.5 text-[var(--ink)]" /> {canGroup ? '保存为分组' : '存为常用筛选'}
            </GlassCapsule>

            {savePopoverOpen ? (
              <div className="absolute right-0 mt-2 w-72 max-w-[calc(100vw-3rem)] p-4 rounded-2xl bg-[var(--bg-raised)] backdrop-blur-2xl border border-[var(--stroke-hi)] edge-light z-50 space-y-3 shadow-2xl">
                <input
                  autoFocus
                  value={saveName}
                  onChange={(e) => setSaveName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.nativeEvent.isComposing && e.keyCode !== 229 && !e.repeat) void confirmSaveView();
                  }}
                  placeholder={canGroup ? "输入分组名称" : "筛选名称"}
                  className="w-full px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke-hi)] text-xs text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent)]"
                />

                {canGroup ? <div className="space-y-2 text-xs">
                  <label className="flex items-center justify-between gap-2 cursor-pointer">
                    <span className={savePrivate ? 'text-[var(--text-faint)]' : 'text-[var(--text-primary)]'}>
                      显示在首页
                    </span>
                    <input
                      type="checkbox"
                      disabled={savePrivate}
                      checked={!savePrivate && savePinned}
                      onChange={(e) => setSavePinned(e.target.checked)}
                      className="accent-[var(--accent)] w-4 h-4"
                    />
                  </label>
                  <label className="flex items-start justify-between gap-2 cursor-pointer">
                    <div>
                      <div className="text-[var(--text-primary)]">设为私密</div>
                      <div className="text-[10px] text-[var(--text-faint)]">隐藏于首页、搜索和推荐</div>
                    </div>
                    <input
                      type="checkbox"
                      checked={savePrivate}
                      onChange={(e) => setSavePrivate(e.target.checked)}
                      className="mt-0.5 accent-[var(--accent)] w-4 h-4"
                    />
                  </label>
                </div> : <p className="text-xs text-[var(--text-dim)]">保留在本机常用筛选中，不共享个人条件。</p>}

                <div className="flex items-center justify-between gap-2 pt-2 border-t border-[var(--stroke)]">
                  <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                    {canGroup && previewError ? '条件未能核对' : previewFetching ? '统计中…' : `命中 ${previewHitCount.toLocaleString()} 部`}
                  </span>
                  <PrimaryCta size="sm" disabled={saving || (canGroup && (previewFetching || previewError))} onClick={() => void confirmSaveView()}>
                    {saving ? '保存中…' : '保存'}
                  </PrimaryCta>
                </div>
              </div>
            ) : null}
          </div>
          ) : null}
          </>
          ) : null}
        </div>

        {!customWallActive && (
          <div className="flex items-start gap-2">
            <span className="w-10 pt-1.5 shrink-0 text-xs text-[var(--text-dim)]">片源</span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <StockFilter values={selectedCriteria} change={setCriterion} />
                {isAdmin && !transport.isDemoMode() && stock !== 'missing' && (
                  <GlassCapsule size="sm" onClick={() => navigate('/library/source-review')}>片源核对</GlassCapsule>
                )}
                {stock === 'missing' && owner > 0 && !transport.isDemoMode() && (
                  <HiddenMetadata key={memoryAccess.scope} total={cfg?.hidden_metadata_count ?? 0}
                    list={listHidden} restore={restoreHidden} />
                )}
              </div>
            </div>
          </div>
        )}

        {!customWallActive && showFilters && (
          <div className="space-y-2 pt-3 border-t border-[var(--stroke)]">
            {libraries.length > 0 && stock !== 'missing' && (
              <div className="flex items-start gap-2">
                <span className="w-10 pt-1.5 shrink-0 text-xs text-[var(--text-dim)]">目录</span>
                <div className="flex flex-wrap gap-1.5 min-w-0">
                  {visibleLibraries.map((lib) => (
                    <GlassCapsule key={lib.id} size="sm" active={libraryIds.includes(lib.id)}
                      onClick={() => toggleLibrary(lib.id)}>{libraryLabel(lib)}</GlassCapsule>
                  ))}
                  {shouldCollapseLibraries && (
                    <GlassCapsule size="sm" className="text-[var(--ink)]" aria-expanded={expandedLibraries}
                      onClick={() => setExpandedLibraries(!expandedLibraries)}>
                      {expandedLibraries ? <>收起 <ChevronUp className="w-3 h-3" /></>
                        : <>还有 +{hiddenLibraryCount} 个 <ChevronDown className="w-3 h-3" /></>}
                    </GlassCapsule>
                  )}
                </div>
              </div>
            )}
            <div className="flex items-start gap-2">
              <span className="w-10 pt-1.5 shrink-0 text-xs text-[var(--text-dim)]">特征</span>
              <div className="flex flex-wrap gap-1.5">
                {markOptions.map((mark) => (
                  <GlassCapsule key={mark} size="sm" active={marks.includes(mark)}
                    onClick={() => toggleMark(mark)}>{mark}</GlassCapsule>
                ))}
                <GlassCapsule size="sm" active={minRating > 0}
                  onClick={() => setMinRating(minRating === 0 ? 4 : minRating === 4 ? 5 : 0)}>
                  <Star className="w-3 h-3 text-[var(--gold)] fill-current" />
                  {minRating === 0 ? '评分' : minRating === 4 ? '≥4星' : '仅5星'}
                </GlassCapsule>
              </div>
            </div>
            <div className="flex items-center justify-between pt-1">
              <button
                type="button"
                aria-expanded={showAdvanced}
                onClick={() => setShowAdvanced((v) => !v)}
                className="inline-flex items-center gap-1.5 text-xs text-[var(--ink)] hover:opacity-85 cursor-pointer"
              >
                <span>{showAdvanced ? '收起高级条件' : '展开高级条件（观看状态、年份、实测时长、大小、标签、片商等）'}</span>
                {advancedActiveCount > 0 && !showAdvanced ? (
                  <span className="px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-[var(--accent)] text-[var(--on-accent)] tabular-nums">
                    {advancedActiveCount}
                  </span>
                ) : null}
                {showAdvanced ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
              </button>
            </div>
          </div>
        )}

        {/* 多维高级筛选抽屉（观看状态 / 发行年份 / 评分与前缀 / 阵容与年龄 / 归属与标签叠加） */}
        {!customWallActive && showFilters && showAdvanced ? (
          <div className="pt-3.5 border-t border-[var(--stroke)] space-y-3 text-xs">
            {/* 第 1 行：观看状态 + 资源条件 + 多词匹配 */}
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[var(--text-faint)] shrink-0">观看状态：</span>
                {WATCH_STATES.map((ws) => (
                  <GlassCapsule
                    key={ws.key || 'all'}
                    size="sm"
                    active={watchState === ws.key}
                    onClick={() => setWatchState(ws.key)}
                  >
                    {ws.label}
                  </GlassCapsule>
                ))}
                <GlassCapsule size="sm" active={watchLaterOnly} onClick={() => setWatchLaterOnly((v) => !v)}>
                  稍后再看
                </GlassCapsule>
              </div>

              <div className="h-4 w-px bg-[var(--stroke)] hidden lg:block" />

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[var(--text-faint)] shrink-0">资源：</span>
                <GlassCapsule size="sm" disabled={stock === 'missing'} active={multiOnly} onClick={() => setMultiOnly((v) => !v)}>
                  仅多版本
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={qmode === 'or'}
                  onClick={() => setQmode((m) => (m === 'and' ? 'or' : 'and'))}
                  title="搜索多个关键词时，切换「全部同时满足」或「命中任一即可」"
                >
                  多词：{qmode === 'or' ? '任一满足' : '全部满足'}
                </GlassCapsule>
              </div>
            </div>
            <MaterialFilters values={selectedCriteria} change={setCriterion} changeMany={applyCriteriaPatch} />

            {/* 第 2 行：发行年份 + 番号前缀 + 作品评分 */}
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[var(--text-faint)] shrink-0">发行年份：</span>
                {YEAR_PRESETS.map((yp) => {
                  const active = yearFrom === yp.from && yearTo === yp.to;
                  return (
                    <GlassCapsule
                      key={yp.key}
                      size="sm"
                      active={active && yp.key !== 'all'}
                      onClick={() => {
                        setYearFrom(yp.from);
                        setYearTo(yp.to);
                      }}
                    >
                      {yp.label}
                    </GlassCapsule>
                  );
                })}
                <div className="inline-flex items-center gap-1 ml-1">
                  <input
                    value={yearFrom}
                    onChange={(e) => setYearFrom(e.target.value.replace(/[^\d]/g, '').slice(0, 4))}
                    placeholder="起"
                    aria-label="起始年份"
                    className="w-14 px-2 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-center text-white placeholder:text-[var(--text-faint)] tabular-nums focus:outline-none focus:border-[var(--ink)]"
                  />
                  <span className="text-[var(--text-faint)]">–</span>
                  <input
                    value={yearTo}
                    onChange={(e) => setYearTo(e.target.value.replace(/[^\d]/g, '').slice(0, 4))}
                    placeholder="止"
                    aria-label="结束年份"
                    className="w-14 px-2 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-center text-white placeholder:text-[var(--text-faint)] tabular-nums focus:outline-none focus:border-[var(--ink)]"
                  />
                </div>
              </div>

              {!shortForm && <>
              <div className="h-4 w-px bg-[var(--stroke)] hidden lg:block" />

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[var(--text-faint)] shrink-0">番号前缀：</span>
                <input
                  value={prefix}
                  onChange={(e) => setPrefix(e.target.value.toUpperCase().slice(0, 12))}
                  placeholder="如 SSIS"
                  aria-label="番号前缀"
                  className="w-24 px-2.5 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white placeholder:text-[var(--text-faint)] uppercase focus:outline-none focus:border-[var(--ink)]"
                />
              </div>
              </>}

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[var(--text-faint)] shrink-0">作品评分：</span>
                {[
                  { v: 0, label: '不限' },
                  { v: 4, label: '≥ 4.0' },
                  { v: 4.5, label: '≥ 4.5' },
                ].map((opt) => (
                  <GlassCapsule
                    key={opt.v}
                    size="sm"
                    active={minScore === opt.v && opt.v > 0}
                    onClick={() => setMinScore(opt.v)}
                  >
                    {opt.label}
                  </GlassCapsule>
                ))}
              </div>
            </div>

            {/* 第 3 行：出演年龄 + 女优人数 + 男优人数 */}
            {!shortForm && (
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[var(--text-faint)] shrink-0">出演年龄：</span>
                {AGE_BANDS.map((ab) => (
                  <GlassCapsule
                    key={ab.key || 'all'}
                    size="sm"
                    active={ageBand === ab.key}
                    onClick={() => setAgeBand(ab.key)}
                  >
                    {ab.label}
                  </GlassCapsule>
                ))}
              </div>

              <div className="h-4 w-px bg-[var(--stroke)] hidden lg:block" />

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[var(--text-faint)] inline-flex items-center gap-1 shrink-0">
                  <Users className="w-3.5 h-3.5 text-[var(--ink)]" /> 女优：
                </span>
                {[1, 2, 3].map((n) => (
                  <GlassCapsule
                    key={n}
                    size="sm"
                    active={femaleN.includes(n)}
                    onClick={() => toggleFemaleCount(n)}
                  >
                    {n} 女
                  </GlassCapsule>
                ))}
                <GlassCapsule size="sm" active={femaleMin === 4} onClick={toggleFemaleFourPlus}>
                  4+ 女
                </GlassCapsule>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[var(--text-faint)] shrink-0">男优：</span>
                {[0, 1, 2].map((n) => (
                  <GlassCapsule
                    key={n}
                    size="sm"
                    active={maleN.includes(n)}
                    onClick={() => toggleMaleCount(n)}
                  >
                    {n} 男
                  </GlassCapsule>
                ))}
                <GlassCapsule size="sm" active={maleMin === 3} onClick={toggleMaleThreePlus}>
                  3+ 男
                </GlassCapsule>
              </div>
            </div>
            )}

            {/* 第 4 行：片商 / 系列 / 导演精准筛选 + 热门标签叠加 */}
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[var(--text-faint)] shrink-0">精准归属：</span>
              <input
                value={studio}
                onChange={(e) => setStudio(e.target.value)}
                placeholder="片商（如 S1）"
                className="w-40 px-2.5 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
              />
              <input
                value={series}
                onChange={(e) => setSeries(e.target.value)}
                placeholder="系列名"
                className="w-36 px-2.5 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
              />
              <input
                value={director}
                onChange={(e) => setDirector(e.target.value)}
                placeholder="导演名"
                className="w-32 px-2.5 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
              />
            </div>

            {hotTags.length > 0 ? (
              <div
                className="flex flex-wrap items-center gap-1.5 max-h-40 overflow-y-auto pr-1"
                onScroll={(e) => {
                  const el = e.currentTarget;
                  if (el.scrollHeight - el.scrollTop - el.clientHeight < 40 && hasMoreHotTags && !loadingMoreHotTags) {
                    void fetchMoreHotTags();
                  }
                }}
              >
                <span className="text-[var(--text-faint)] shrink-0">多标签叠加：</span>
                {hotTags.map((t) => {
                  const active = tagNames.includes(t.name);
                  return (
                    <GlassCapsule
                      key={t.name}
                      size="sm"
                      active={active}
                      onClick={() => toggleTagName(t.name)}
                    >
                      {t.name}
                    </GlassCapsule>
                  );
                })}
                {hasMoreHotTags ? (
                  <GlassCapsule
                    size="sm"
                    disabled={loadingMoreHotTags}
                    onClick={() => void fetchMoreHotTags()}
                  >
                    {loadingMoreHotTags ? '加载中…' : `加载更多 (${hotTags.length}/${hotTagsTotal})`}
                  </GlassCapsule>
                ) : null}
              </div>
            ) : null}

            {/* 底部汇总操作条 */}
            <div className="pt-2 border-t border-white/[0.06] flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex items-center gap-2 text-[var(--text-dim)]">
                <span>
                  {advancedActiveCount > 0 ? `已叠加 ${advancedActiveCount} 项高级条件` : '点选任意条件实时组合筛选'}
                </span>
                {advancedActiveCount > 0 ? (
                  <button
                    type="button"
                    onClick={resetAdvancedOnly}
                    className="inline-flex items-center gap-1 text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    <RotateCcw className="w-3 h-3" /> 清空高级条件
                  </button>
                ) : null}
              </div>
              <button
                type="button"
                onClick={() => goToAdvancedFilter('cast')}
                className="text-[var(--ink)] hover:underline cursor-pointer"
              >
                需要指定多位演员找共演？前往「高级筛选」→
              </button>
            </div>
          </div>
        ) : null}

        {!customWallActive && filters.length > 0 && (
          <div className="flex items-start gap-3 pt-2 border-t border-[var(--stroke)]">
            <div className="flex flex-wrap gap-1.5 min-w-0">
              {filters.map(({ label, remove }, i) => (
                <button type="button" key={`${i}-${label}`} onClick={remove} aria-label={`移除${label}`}
                  className="inline-flex items-center max-w-full gap-1 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[11px] px-2 py-1 cursor-pointer">
                  <span className="truncate">{label}</span><X className="w-3 h-3 shrink-0" />
                </button>
              ))}
            </div>
            <button type="button" onClick={resetAll}
              className="ml-auto shrink-0 py-1 text-xs text-[var(--text-dim)] hover:text-[var(--ink)] cursor-pointer">
              重置全部
            </button>
          </div>
        )}
      </div>

      {/* 主内容区：网黄/演员人物墙 OR 欧美厂牌墙 OR 虚拟化海报/系列折叠墙 */}
      {studioWallActive ? (
        <StudioWallView
          contentType="western"
          searchQuery={q}
          onSelectStudio={(st) => {
            setStudio(st);
            setChannelView('videos', { studio: st });
          }}
        />
      ) : creatorKind ? (
        <CreatorWallView creatorKind={creatorKind} searchQuery={q} isAdmin={isAdmin} />
      ) : (
      <>
      <div ref={listContainerRef}>
        {isError && !items.length ? (
          <EmptyGlassState title="媒体库暂时无法加载" desc="请检查连接和访问权限后重试。"
            action={<GlassCapsule onClick={() => void refetch()}>重新加载</GlassCapsule>} />
        ) : isLoading ? (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
            {Array.from({ length: 12 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-[116/164]" />
            ))}
          </div>
        ) : items.length === 0 ? (
          isZeroOwnedWithMetadata && !scanning ? (
            <EmptyGlassState
              title="有片源 0 部"
              desc={`已收录的作品暂时没有片源（当前有 ${summaryMetadataOnly} 部仅资料记录）。`}
              action={
                <div className="flex flex-wrap items-center justify-center gap-2">
                  <PrimaryCta size="sm" onClick={() => setCriterion('stock', 'missing')}>
                    查看仅资料（{summaryMetadataOnly}）
                  </PrimaryCta>
                  <GlassCapsule size="sm" onClick={() => setCriterion('stock', 'all')}>
                    查看全部条目{summaryCatalogTotal > 0 ? `（${summaryCatalogTotal}）` : ''}
                  </GlassCapsule>
                </div>
              }
            />
          ) : (
            <EmptyGlassState
              title={
                filters.length
                  ? '没有符合条件的影片'
                  : (discoveryEmptyMeta?.title ?? '媒体库里还没有影片')
              }
              desc={
                filters.length
                  ? '试试其他关键词，或移除上方的筛选条件。'
                  : (discoveryEmptyMeta?.desc ?? '添加片库并完成扫描后，影片会显示在这里。')
              }
              action={
                isAdmin && !transport.isDemoMode() && !bossMode && looksLikeScrapeCode(q) ? (
                  <PrimaryCta size="sm" disabled={quickScrapeBusy} onClick={() => void runQuickScrape(q.trim().toUpperCase())}>
                    <Sparkles className="w-3.5 h-3.5" />
                    {quickScrapeBusy ? '刮削中…' : `直接联网刮削「${q.trim().toUpperCase()}」并入库`}
                  </PrimaryCta>
                ) : !filters.length && discoveryEmptyMeta?.actionLabel ? (
                  <GlassCapsule onClick={handleManualDiscoveryRefresh}>
                    {discoveryEmptyMeta.actionLabel}
                  </GlassCapsule>
                ) : undefined
              }
            />
          )
        ) : layout === 'masonry' ? (
          <div className="columns-2 sm:columns-3 md:columns-4 lg:columns-5 gap-4 space-y-4">
            {items.map((item, idx) => (
              <div key={item.id} className="break-inside-avoid">
                <PosterCard dramaSeries={isDramaSeriesCard(item)}
                  item={item}
                  list={items}
                  variant={idx % 3 === 0 ? 'landscape' : 'poster'}
                  showFileFacts
                  fileFactsSort={sort}
                  onQuickFav={handleQuickFav}
                />
              </div>
            ))}
          </div>
        ) : (
          <div
            style={{
              height: `${rowVirtualizer.getTotalSize()}px`,
              width: '100%',
              position: 'relative',
            }}
          >
            {virtualItems.map((vRow) => {
              const startIdx = vRow.index * cols;
              const rowSlice = items.slice(startIdx, startIdx + cols);
              return (
                <div
                  key={vRow.key}
                  data-index={vRow.index}
                  ref={rowVirtualizer.measureElement}
                  style={{
                    position: 'absolute',
                    top: 0,
                    left: 0,
                    width: '100%',
                    transform: `translateY(${vRow.start - rowVirtualizer.options.scrollMargin}px)`,
                  }}
                  className={layout === 'list' ? 'pb-2' : 'pb-4'}
                >
                  {layout === 'list' ? (
                    rowSlice.map((item) => item.collection_kind ? (
                      <div key={item.id} className="glass-card p-3 max-w-xs">
                        <PosterCard item={item} list={items} variant="landscape" />
                      </div>
                    ) : (
                      <div
                        key={item.id}
                        onClick={() => navigate(isDramaSeriesCard(item) ? `/library/dramas/item-${item.id}` : `/item/${item.id}`)}
                        className="glass-card relative overflow-hidden px-4 py-3 flex items-center gap-4 hover:bg-white/[0.04] cursor-pointer transition-colors"
                      >
                        <div className="relative w-24 aspect-video rounded-lg overflow-hidden shrink-0 bg-black/50">
                          {bossMode ? (
                            <div className="w-full h-full flex items-center justify-center bg-white/[0.05] text-[10px] text-[var(--text-faint)]">
                              已遮罩
                            </div>
                          ) : (
                            <CardArtwork
                              scopeKey={`${artworkAccountScope}:list:${item.id}`}
                              sources={[item.fanart, item.poster]}
                              loading="lazy"
                              fallbackMode="resume"
                              className="w-full h-full"
                            />
                          )}
                          {item.duration && item.duration > 0 && item.position && item.position > 0 ? (
                            <div className="absolute inset-x-0 bottom-0 h-1 bg-black/60">
                              <div
                                className="h-full bg-[var(--accent)]"
                                style={{ width: `${Math.min(100, Math.max(2, Math.round((item.position / item.duration) * 100)))}%` }}
                              />
                            </div>
                          ) : null}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="text-xs font-bold text-[var(--ink)] tabular-nums">
                              {bossMode ? `媒体 #${item.id}` : item.number}
                            </span>
                            {!bossMode ? (
                              <MarkBadges
                                marks={item.marks}
                                hasChapters={Boolean(item.has_chapters)}
                                isOffline={item.is_online === false}
                                size="xs"
                              />
                            ) : null}
                          </div>
                          <div className="text-sm font-medium text-white truncate mt-0.5">
                            {(() => {
                              if (bossMode) return '已开启隐私保护模式';
                              const effectiveFields =
                                (cloudPrefs.card_title_fields as CardTitleField[] | undefined) || DEFAULT_CARD_TITLE_FIELDS;
                              const isDefaultTemplate =
                                effectiveFields.length === DEFAULT_CARD_TITLE_FIELDS.length &&
                                effectiveFields.every((field, idx) => field === DEFAULT_CARD_TITLE_FIELDS[idx]);
                              return isDefaultTemplate
                                ? formatDisplayTitle(item, ['title'], true)
                                : formatDisplayTitle(item, effectiveFields);
                            })()}
                          </div>
                          <div className="text-xs text-[var(--text-dim)] truncate">
                            {bossMode
                              ? '点击或关闭隐私保护后查看详情'
                              : `${(item.actors || []).join(' · ')}${item.studio ? ` · ${item.studio}` : ''}`}
                          </div>
                          {!bossMode ? <FileFacts item={item} sort={sort} /> : null}
                        </div>
                        <div className="hidden md:flex items-center gap-3 text-xs text-[var(--text-dim)] tabular-nums shrink-0">
                          <span>{item.release || '—'}</span>
                          {item.score ? <span className="text-[var(--gold)]">★ {item.score.toFixed(1)}</span> : null}
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <GlassIconButton
                            className="!w-8 !h-8"
                            title="快速预览"
                            aria-label="快速预览"
                            onClick={(e) => {
                              e.stopPropagation();
                              openQuickLook(item, items);
                            }}
                          >
                            <Eye className="w-3.5 h-3.5" />
                          </GlassIconButton>
                          <PrimaryCta
                            size="sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              navigate(item.is_online === false ? `/item/${item.id}?tab=files` : `/play/${item.id}`);
                            }}
                          >
                            {item.is_online === false ? '找片源' : <Play className="w-3.5 h-3.5 fill-current" />}
                          </PrimaryCta>
                        </div>
                      </div>
                    ))
                  ) : (
                    <div
                      className="grid gap-4"
                      style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}
                    >
                      {rowSlice.map((item) => (
                        <div key={item.id} className="relative">
                          <PosterCard dramaSeries={isDramaSeriesCard(item)}
                            item={item}
                            list={items}
                            variant={layout === 'justified' ? 'landscape' : 'poster'}
                            showFileFacts
                            fileFactsSort={sort}
                            onQuickFav={handleQuickFav}
                          />
                          {item.series_episode_count && item.episode_group_key ? (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                if (isDramaSeriesCard(item)) {
                                  navigate(`/library/dramas/item-${item.id}`);
                                } else {
                                  setChannelView('episodes', { episodes_of: item.episode_group_key! });
                                }
                              }}
                              className="absolute top-2 left-2 max-w-[90%] z-10 px-2 py-1 rounded-xl text-[11px] font-bold bg-[var(--accent)] text-[var(--on-accent)] shadow-md tabular-nums cursor-pointer"
                            >
                              已收 {item.series_episode_count} 集
                              {item.series_numbers?.length ? ` · 第 ${item.series_numbers.join('、')} 集` : ''}
                              {item.series_gaps?.length ? ` · 缺 ${item.series_gaps.slice(0, 3).join('、')}${item.series_gaps.length > 3 ? '…' : ''}` : ''} ›
                            </button>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 手动加载更多与首次扫描末尾轻量刷新提示（始终位于列表末尾，不顶开现有卡片） */}
      {canLoadMorePage ? (
        <div className="flex flex-col items-center gap-2 pt-4">
          <GlassCapsule
            size="lg"
            edgeLight
            onClick={() => {
              emptyAutoPageRef.current = 0;
              void fetchNextPage();
            }}
            disabled={isFetchingNextPage}
          >
            {isFetchingNextPage ? '加载中…' : `加载更多（已加载 ${items.length} / ${total}）`}
          </GlassCapsule>
          {scanning ? (
            <span className="text-xs text-[var(--text-dim)]">正在持续发现更多影片</span>
          ) : null}
        </div>
      ) : canRefreshNextBatch ? (
        <div className="flex flex-col items-center gap-2 pt-4">
          <GlassCapsule
            size="lg"
            edgeLight
            onClick={() => void refreshNextBatch()}
            disabled={refreshingNextBatch}
          >
            {refreshingNextBatch
              ? '正在刷新下一批…'
              : `发现新影片，刷新下一批（已加载 ${items.length} / ${total}）`}
          </GlassCapsule>
          {scanning ? (
            <span className="text-xs text-[var(--text-dim)]">正在持续发现更多影片</span>
          ) : null}
        </div>
      ) : items.length > 0 && discoveryDegraded ? (
        <div className="flex flex-wrap items-center justify-center gap-2 pt-4 text-xs text-[var(--text-dim)]">
          <span>暂时无法同步扫描进度，已显示的影片仍可正常观看</span>
          <GlassCapsule size="sm" onClick={handleManualDiscoveryRefresh}>
            重新检查
          </GlassCapsule>
        </div>
      ) : items.length > 0 && scanning ? (
        <div className="flex justify-center pt-4 text-xs text-[var(--text-dim)]">
          正在继续发现更多影片…
        </div>
      ) : null}
      </>
      )}
    </div>
  );
};
