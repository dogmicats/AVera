import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigationType, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BookmarkPlus, BookOpen, ChevronDown, ChevronUp, Eye, Layers, Minus, Plus,
  RotateCcw, SlidersHorizontal, Sparkles, Tag, Users, X,
} from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import {
  browseParams as buildBrowseSearchParams,
  fetchActorDetail,
  fetchActors,
  fetchBrowse,
  fetchClientConfig,
  type BrowseQueryParams,
} from '@/api/client';
import {
  createSmartGroupV1,
  fetchFilterFacetsV1,
  fetchSmartGroupsV1,
  fetchTopFacetSuggestionsPage,
} from '@/api/averaV1';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import {
  AmbientBackdrop, EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader, SkeletonBlock,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import type { ActorItem, MediaItem } from '@/types/amane';

const pageSize = 48;
const MARKS = ['中字', '4K', '无码', '破解', 'LTX', '流出'] as const;
const STATES = { unwatched: '未看', unfinished: '看到一半', watched: '已看', fav: '收藏' } as const;
const SORTS = {
  recent: '最新入库',
  release: '发行日期',
  score: '评分最高',
  duration: '片长',
  random: '随机',
} as const;
const STOCK_OPTIONS: { key: '' | 'no_local' | 'local' | 'mixed' | 'offline'; label: string }[] = [
  { key: '', label: '全部片源' },
  { key: 'no_local', label: '无本地片源（仅云端）' },
  { key: 'local', label: '有本地片源' },
  { key: 'mixed', label: '云端 + 本地双份' },
  { key: 'offline', label: '仅离线' },
];
type DurationBucketKey = '' | 'under_30m' | '30_90m' | '90_150m' | 'over_150m';
const DURATION_OPTIONS: { key: Exclude<DurationBucketKey, ''>; label: string }[] = [
  { key: 'under_30m', label: '短片 <30分' },
  { key: '30_90m', label: '常规 30–90分' },
  { key: '90_150m', label: '长片 90–150分' },
  { key: 'over_150m', label: '超长 >150分' },
];
const LEGACY_DURATION_MAP: Record<string, DurationBucketKey> = {
  short: 'under_30m',
  medium: '30_90m',
  long: '90_150m',
  epic: 'over_150m',
  under_30m: 'under_30m',
  '30_90m': '30_90m',
  '90_150m': '90_150m',
  over_150m: 'over_150m',
};
const AGES = [
  { label: '18-22', min: 18, max: 22 },
  { label: '23-27', min: 23, max: 27 },
  { label: '28-35', min: 28, max: 35 },
  { label: '35+', min: 35, max: undefined },
];
const VISUAL_SUBTABS = [
  { key: 'outfit', label: '穿搭' },
  { key: 'look', label: '外观' },
  { key: 'state', label: '状态' },
  { key: 'scene', label: '场景' },
] as const;
type VisualGroupKey = (typeof VISUAL_SUBTABS)[number]['key'];
type BuilderTabKey = 'base' | 'visual' | 'plot' | 'cast' | 'meta';

const SOURCES = {
  studio: '厂牌',
  studioExclude: '排除厂牌',
  series: '系列',
  seriesExclude: '排除系列',
  director: '导演',
  directorExclude: '排除导演',
} as const;

const INPUT = 'min-w-0 w-full rounded-xl border border-[var(--stroke)] bg-[var(--bg-raised)] px-3 py-1.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-dim)] focus:border-[var(--ink)] focus:outline-none';
const ROW = 'flex flex-wrap items-center gap-1.5';
const SWITCH = 'relative h-5 w-9 shrink-0 cursor-pointer appearance-none rounded-full bg-[var(--stroke-hi)] transition-colors checked:bg-[var(--ink)] disabled:cursor-default disabled:opacity-50 after:absolute after:left-0.5 after:top-0.5 after:size-4 after:rounded-full after:bg-[var(--text-primary)] after:transition-transform checked:after:translate-x-4 checked:after:bg-[var(--on-accent)]';
const STRIP = 'flex flex-wrap items-center gap-1.5 py-0.5 [&>button]:shrink-0';
const GRID = 'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4';

const initialFilters = {
  q: '',
  prefix: '',
  groupKey: '',
  sort: 'recent' as keyof typeof SORTS,
  contentType: '',
  stock: '' as '' | 'no_local' | 'local' | 'mixed' | 'offline',
  sub: '' as '' | 'zh',
  durationBucket: '' as DurationBucketKey,
  state: '' as '' | keyof typeof STATES,
  watchLater: false,
  marks: [] as string[],
  multiVersion: false,
  minRating: 0,
  myRatingNone: false,
  minScore: 0,
  hasStory: false,
  hasChapters: false,
  hasVisual: false,
  satisfied: false,
  minSatisfaction: 0,
  hasPicks: false,
  visualTerms: [] as string[],
  visualMode: 'and' as 'and' | 'or',
  excludeVisualTerms: [] as string[],
  plotTags: [] as string[],
  plotMode: 'and' as 'and' | 'or',
  excludePlotTags: [] as string[],
  actors: [] as ActorItem[],
  excludeActors: [] as ActorItem[],
  femaleN: [] as number[],
  maleN: [] as number[],
  femaleMin: 0,
  maleMin: 0,
  age: '',
  tagNames: [] as string[],
  excludeTagNames: [] as string[],
  yearFrom: '',
  yearTo: '',
  studio: '',
  studioExclude: '',
  series: '',
  seriesExclude: '',
  director: '',
  directorExclude: '',
  libraryIds: [] as number[],
};
type Filters = typeof initialFilters;

interface AdvFilterReturnSnapshot {
  filters: Filters;
  panelOpen: boolean;
  activeTab: BuilderTabKey;
  visualGroup: VisualGroupKey;
  history: { nextOffset: number; ids: number[] }[];
  randomSeed: string;
  scrollTop: number;
}

const RECENT_TWO_YEARS = String(new Date().getFullYear() - 1);
const RECIPES: { name: string; filters: Partial<Filters> }[] = [
  { name: '仅云端高分 · 待存本地', filters: { stock: 'no_local', minRating: 4 } },
  { name: '有视觉小说 · 未看', filters: { hasStory: true, state: 'unwatched' } },
  { name: '单女中字精品', filters: { femaleN: [1], marks: ['中字'] } },
  { name: '已打卡反复回味', filters: { minSatisfaction: 2 } },
  { name: '近两年破解', filters: { marks: ['破解'], yearFrom: RECENT_TWO_YEARS } },
];

const PERSONAL_QUERY_KEYS = new Set(['satisfied', 'min_satisfaction', 'has_picks', 'watchlater']);

function toggle<T>(list: T[], value: T) {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

function useDebounced(value: string) {
  const [ready, setReady] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setReady(value), 250);
    return () => window.clearTimeout(timer);
  }, [value]);
  return ready;
}

function toBrowseQuery(f: Filters, randomSeed?: string): BrowseQueryParams {
  const age = AGES.find((a) => a.label === f.age);
  return {
    q: f.q.trim(),
    prefix: f.prefix.trim().toUpperCase() || undefined,
    groupKey: f.groupKey.trim() || undefined,
    contentType: f.contentType,
    stock: f.stock || undefined,
    sub: f.sub || undefined,
    durationBucket: f.durationBucket || undefined,
    state: f.state,
    watchLater: f.watchLater || undefined,
    marks: f.marks,
    multiVersion: f.multiVersion || undefined,
    minRating: f.minRating,
    myRatingNone: f.myRatingNone || undefined,
    minScore: f.minScore || undefined,
    hasStory: f.hasStory || undefined,
    hasChapters: f.hasChapters || undefined,
    hasVisual: f.hasVisual || undefined,
    satisfied: f.satisfied || undefined,
    minSatisfaction: f.minSatisfaction || undefined,
    hasPicks: f.hasPicks || undefined,
    visualTerms: f.visualTerms,
    visualMode: f.visualMode,
    excludeVisualTerms: f.excludeVisualTerms,
    plotTags: f.plotTags,
    plotMode: f.plotMode,
    excludePlotTags: f.excludePlotTags,
    actorIds: f.actors.map((a) => a.id),
    excludeActorIds: f.excludeActors.map((a) => a.id),
    femaleN: f.femaleN,
    femaleMin: f.femaleMin || undefined,
    maleN: f.maleN,
    maleMin: f.maleMin || undefined,
    castAgeMin: age?.min,
    castAgeMax: age?.max,
    tagNames: f.tagNames,
    excludeTagNames: f.excludeTagNames,
    yearFrom: /^\d{4}$/.test(f.yearFrom.trim()) ? f.yearFrom.trim() : undefined,
    yearTo: /^\d{4}$/.test(f.yearTo.trim()) ? f.yearTo.trim() : undefined,
    studio: f.studio.trim(),
    excludeStudio: f.studioExclude.trim(),
    series: f.series.trim(),
    excludeSeries: f.seriesExclude.trim(),
    director: f.director.trim(),
    excludeDirector: f.directorExclude.trim(),
    libraryIds: f.libraryIds,
    sort: f.sort === 'duration' ? 'runtime' : f.sort,
    order: 'desc',
    randomSeed: f.sort === 'random' ? randomSeed : undefined,
  };
}

function toLibraryQueryRecord(params: BrowseQueryParams): Record<string, string> {
  const sp = buildBrowseSearchParams(params);
  const out: Record<string, string> = {};
  for (const [key, val] of sp.entries()) {
    if (!val || key === 'limit' || key === 'offset' || key === 'sort' || key === 'order' || key === 'random_seed') continue;
    // library_traits.LIBRARY_PARAMS uses `libs` for both single and multi folder filters.
    if (key === 'library_id') {
      out.libs = val;
    } else {
      out[key] = val;
    }
  }
  return out;
}

async function collectMatches<T>(params: BrowseQueryParams, pick: (item: MediaItem) => T, signal?: AbortSignal) {
  const values = new Set<T>();
  let offset = 0;
  do {
    signal?.throwIfAborted();
    const { items, total } = await fetchBrowse({ ...params, sort: 'recent', limit: 200, offset });
    items.forEach((item) => values.add(pick(item)));
    offset += items.length;
    if (offset >= total) break;
    if (!items.length) throw new Error('Incomplete browse results');
  } while (true);
  return values;
}

async function browsePage(
  params: BrowseQueryParams,
  offset: number,
  signal: AbortSignal,
) {
  signal.throwIfAborted();
  const result = await fetchBrowse({ ...params, limit: pageSize, offset }, { signal });
  return {
    items: result.items,
    total: Math.max(0, result.total),
    nextOffset: offset + result.items.length,
  };
}

function errorText(error: unknown, fallback: string) {
  if (error instanceof TransportError) {
    if (error.status === 401) return '登录已过期，请重新登录后重试';
    if (error.status === 403) return '当前账号没有操作权限，请联系管理员授权';
    if (error.message) return error.message;
  }
  return fallback;
}

function Pill({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <GlassCapsule size="sm" active={active} aria-pressed={active} onClick={onClick}>
      {children}
    </GlassCapsule>
  );
}

/** Dual-action pill: click label to INCLUDE, click trailing minus button to EXCLUDE. */
function DualTermPill({
  label,
  count,
  included,
  excluded,
  onInclude,
  onExclude,
}: {
  label: string;
  count?: number;
  included: boolean;
  excluded: boolean;
  onInclude: () => void;
  onExclude: () => void;
}) {
  return (
    <span
      className={`inline-flex items-center overflow-hidden rounded-full border text-xs transition-colors ${
        excluded
          ? 'border-rose-400/50 bg-rose-500/15 text-rose-200'
          : included
            ? 'border-[var(--ink)] bg-[var(--soft)] text-[var(--ink)]'
            : 'border-[var(--stroke)] bg-[var(--bg-raised)]/80 text-[var(--text-secondary)] hover:border-[var(--stroke-hi)] hover:text-[var(--text-primary)]'
      }`}
    >
      <button
        type="button"
        onClick={onInclude}
        aria-pressed={included}
        className={`inline-flex items-center gap-1 py-1 pl-2.5 pr-1.5 text-left transition-colors ${
          excluded ? 'line-through opacity-80' : ''
        }`}
      >
        <span>{label}</span>
        {typeof count === 'number' && (
          <span className="text-[11px] opacity-65 tabular-nums">{count}</span>
        )}
      </button>
      <button
        type="button"
        onClick={onExclude}
        aria-pressed={excluded}
        title={excluded ? `取消排除 ${label}` : `排除 ${label}`}
        aria-label={excluded ? `取消排除 ${label}` : `排除 ${label}`}
        className={`inline-flex items-center justify-center border-l px-1.5 py-1 transition-colors ${
          excluded
            ? 'border-rose-400/40 bg-rose-500/25 text-rose-200'
            : 'border-[var(--stroke)]/70 text-[var(--text-dim)] hover:bg-rose-500/15 hover:text-rose-300'
        }`}
      >
        <Minus className="size-3" />
      </button>
    </span>
  );
}

function ModeSwitch({
  mode,
  onChange,
}: {
  mode: 'and' | 'or';
  onChange: (next: 'and' | 'or') => void;
}) {
  return (
    <div className="inline-flex rounded-full border border-[var(--stroke)] bg-[var(--bg-root)] p-0.5 text-[11px]">
      <button
        type="button"
        onClick={() => onChange('and')}
        className={`rounded-full px-2.5 py-0.5 transition-colors ${
          mode === 'and'
            ? 'bg-[var(--soft)] font-medium text-[var(--ink)]'
            : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
        }`}
      >
        同时满足 (且)
      </button>
      <button
        type="button"
        onClick={() => onChange('or')}
        className={`rounded-full px-2.5 py-0.5 transition-colors ${
          mode === 'or'
            ? 'bg-[var(--soft)] font-medium text-[var(--ink)]'
            : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
        }`}
      >
        满足任一 (或)
      </button>
    </div>
  );
}

export const AdvancedFilterPage: React.FC = () => {
  const { authUser, pushToast, transportCfg } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const accountOwner = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const location = useLocation();
  const navigationType = useNavigationType();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const returnCacheKey = useMemo(
    () => ['adv-filter-return', accountOwner, location.key] as const,
    [accountOwner, location.key],
  );
  const [initialSnapshot] = useState<AdvFilterReturnSnapshot | undefined>(() =>
    navigationType === 'POP'
      ? queryClient.getQueryData<AdvFilterReturnSnapshot>(['adv-filter-return', accountOwner, location.key])
      : undefined,
  );
  const restoredFromPopRef = useRef(Boolean(initialSnapshot));

  const [f, setFilters] = useState<Filters>(() => {
    if (initialSnapshot) return initialSnapshot.filters;
    const groupKey = (searchParams.get('group') || searchParams.get('group_key') || '').trim();
    const contentType = (searchParams.get('ct') || searchParams.get('content_type') || '').trim();
    const rawStock = (searchParams.get('stock') || '').trim();
    const stock: Filters['stock'] =
      rawStock === 'no_local' || rawStock === 'local' || rawStock === 'mixed' || rawStock === 'offline'
        ? rawStock
        : '';
    const rawSub = (searchParams.get('sub') || '').trim();
    const sub: Filters['sub'] = rawSub === 'zh' || rawSub === '1' ? 'zh' : '';
    const rawDuration = (searchParams.get('duration_bucket') || '').trim();
    const durationBucket: DurationBucketKey = LEGACY_DURATION_MAP[rawDuration] ?? '';
    const rawState = (searchParams.get('state') || '').trim();
    const state: Filters['state'] =
      rawState === 'unwatched' || rawState === 'unfinished' || rawState === 'watched' || rawState === 'fav'
        ? rawState
        : '';
    const watchLater = searchParams.get('watchlater') === '1';
    const rawMarks = (searchParams.get('marks') || '')
      .split(',')
      .map((s) => s.trim())
      .filter((s) => (MARKS as readonly string[]).includes(s));
    const rawMyRating = (searchParams.get('myrating') || '').trim();
    const myRatingNone = rawMyRating === 'none';
    const parsedMyRating = Number(rawMyRating);
    const minRating = parsedMyRating === 4 || parsedMyRating === 5 ? parsedMyRating : 0;
    const parsedScore = Number(searchParams.get('min_score') || 0);
    const minScore = Number.isFinite(parsedScore) && parsedScore > 0 ? parsedScore : 0;
    const multiVersion = searchParams.get('multi') === '1';
    const libraryIds = (searchParams.get('libs') || searchParams.get('library_id') || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
      .map(Number)
      .filter((n) => Number.isInteger(n) && n > 0);
    const tagNames = (searchParams.get('tag_names') || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const femaleN = (searchParams.get('female_n') || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
      .map(Number)
      .filter((n) => n === 1 || n === 2 || n === 3);
    const parsedFemaleMin = Number(searchParams.get('female_min') || 0);
    const femaleMin = Number.isInteger(parsedFemaleMin) && parsedFemaleMin > 0 ? parsedFemaleMin : 0;
    const maleN = (searchParams.get('male_n') || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
      .map(Number)
      .filter((n) => n === 0 || n === 1 || n === 2);
    const parsedMaleMin = Number(searchParams.get('male_min') || 0);
    const maleMin = Number.isInteger(parsedMaleMin) && parsedMaleMin > 0 ? parsedMaleMin : 0;
    const rawAge = (searchParams.get('age') || '').trim();
    const age = AGES.some((a) => a.label === rawAge) ? rawAge : '';
    return {
      ...initialFilters,
      groupKey,
      contentType,
      stock,
      sub,
      durationBucket,
      state,
      watchLater,
      marks: rawMarks,
      multiVersion,
      minRating,
      myRatingNone,
      minScore,
      libraryIds,
      tagNames,
      femaleN,
      femaleMin,
      maleN,
      maleMin,
      age,
      q: (searchParams.get('q') || '').trim(),
      prefix: (searchParams.get('prefix') || '').trim().toUpperCase(),
      yearFrom: (searchParams.get('year_from') || '').replace(/\D/g, ''),
      yearTo: (searchParams.get('year_to') || '').replace(/\D/g, ''),
      studio: (searchParams.get('studio') || '').trim(),
      studioExclude: (searchParams.get('exclude_studio') || '').trim(),
      series: (searchParams.get('series') || '').trim(),
      seriesExclude: (searchParams.get('exclude_series') || '').trim(),
      director: (searchParams.get('director') || '').trim(),
      directorExclude: (searchParams.get('exclude_director') || '').trim(),
    };
  });
  const [panelOpen, setPanelOpen] = useState(() => initialSnapshot?.panelOpen ?? true);
  const [activeTab, setActiveTab] = useState<BuilderTabKey>(() => {
    if (initialSnapshot) return initialSnapshot.activeTab;
    const rawTab = (searchParams.get('tab') || '').trim();
    if (rawTab === 'base' || rawTab === 'visual' || rawTab === 'plot' || rawTab === 'cast' || rawTab === 'meta') {
      return rawTab;
    }
    return 'base';
  });
  const [visualGroup, setVisualGroup] = useState<VisualGroupKey>(() => initialSnapshot?.visualGroup ?? 'outfit');
  const [visualSearch, setVisualSearch] = useState('');
  const [plotSearch, setPlotSearch] = useState('');
  const [actorQuery, setActorQuery] = useState('');
  const [tagQuery, setTagQuery] = useState('');
  const [history, setHistory] = useState<{ nextOffset: number; ids: number[] }[]>(
    () => initialSnapshot?.history ?? [],
  );
  const [randomSeed, setRandomSeed] = useState(() => initialSnapshot?.randomSeed ?? String(Date.now()));
  const rollRandomSeed = () => {
    setRandomSeed((prev) => {
      const next = String(Date.now());
      return next === prev ? String(Date.now() + 1) : next;
    });
    setHistory([]);
  };

  const resultsRef = useRef<HTMLElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState('');
  const [pinned, setPinned] = useState(true);
  const [isPrivate, setPrivate] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');

  // Support deep links like /advanced-filter?actor_id=123 or actor_id=123,456
  const initActorIdsRaw = (searchParams.get('actor_id') || '').trim();
  useEffect(() => {
    if (restoredFromPopRef.current) return;
    const ids = initActorIdsRaw
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
      .map(Number)
      .filter((n) => Number.isInteger(n) && n > 0);
    if (!ids.length) return;
    let alive = true;
    void Promise.all(ids.map((aid) => fetchActorDetail(aid).catch(() => null))).then((details) => {
      if (!alive) return;
      const loaded: ActorItem[] = details
        .filter((d): d is NonNullable<typeof d> => Boolean(d))
        .map((d) => ({
          id: d.id,
          name: d.name,
          avatar: d.avatar,
          count: d.count,
        }));
      if (!loaded.length) return;
      setFilters((prev) => {
        const existing = new Set(prev.actors.map((a) => a.id));
        const toAdd = loaded.filter((a) => !existing.has(a.id));
        return toAdd.length ? { ...prev, actors: [...toAdd, ...prev.actors] } : prev;
      });
    });
    return () => { alive = false; };
  }, [initActorIdsRaw]);

  function update(patch: Partial<Filters>) {
    setFilters((prev) => ({ ...prev, ...patch }));
    setHistory([]);
  }

  function replaceFilters(patch: Partial<Filters> = {}) {
    update({ ...initialFilters, ...patch });
    setActorQuery('');
    setTagQuery('');
    setVisualSearch('');
    setPlotSearch('');
  }

  const actorTerm = useDebounced(actorQuery.trim());
  const tagTerm = useDebounced(tagQuery.trim());
  const debouncedQ = useDebounced(f.q);
  const debouncedPrefix = useDebounced(f.prefix);
  const debouncedExcludeDir = useDebounced(f.directorExclude);
  const debouncedStudio = useDebounced(f.studio);
  const debouncedExcludeStudio = useDebounced(f.studioExclude);
  const debouncedSeries = useDebounced(f.series);
  const debouncedExcludeSeries = useDebounced(f.seriesExclude);
  const debouncedDirector = useDebounced(f.director);

  const config = useQuery({
    queryKey: ['client-config', accountOwner],
    queryFn: fetchClientConfig,
    staleTime: 300_000,
  });
  const cfg = config.data;
  const smartGroupsQuery = useQuery({
    queryKey: ['smart-groups', accountOwner],
    queryFn: fetchSmartGroupsV1,
    enabled: !transport.isDemoMode(),
    staleTime: 60_000,
  });
  const smartGroups = smartGroupsQuery.data ?? [];
  const activeScopeGroup = useMemo(
    () => smartGroups.find((g) => g.group_key === f.groupKey),
    [smartGroups, f.groupKey],
  );

  const countsFacets = useQuery({
    queryKey: ['v1-filter-facets', accountOwner, 'counts'],
    queryFn: ({ signal }) => fetchFilterFacetsV1('counts', { signal }),
    enabled: panelOpen && activeTab === 'base',
    staleTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
  });

  const visualFacets = useQuery({
    queryKey: ['v1-filter-facets', accountOwner, 'visual'],
    queryFn: ({ signal }) => fetchFilterFacetsV1('visual', { signal }),
    enabled: (panelOpen && activeTab === 'visual') || f.visualTerms.length > 0 || f.excludeVisualTerms.length > 0,
    staleTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
  });

  const plotFacets = useQuery({
    queryKey: ['v1-filter-facets', accountOwner, 'plot'],
    queryFn: ({ signal }) => fetchFilterFacetsV1('plot', { signal }),
    enabled: panelOpen && activeTab === 'plot',
    staleTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
  });

  const tags = useInfiniteQuery({
    queryKey: ['v1-top-facets-tag', tagTerm],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchTopFacetSuggestionsPage('tag', tagTerm, 60, pageParam),
    getNextPageParam: (last, pages) => (last.has_more ? pages.length * 60 : undefined),
    enabled: panelOpen && activeTab === 'meta' && tagTerm === tagQuery.trim(),
  });
  const tagList = useMemo(
    () => (tags.data?.pages ?? []).flatMap((pg) => pg.items),
    [tags.data],
  );
  const tagTotal = tags.data?.pages?.[0]?.total ?? tagList.length;

  const actors = useQuery({
    queryKey: ['adv-actor-search', actorTerm],
    queryFn: () => fetchActors({ q: actorTerm, limit: 12 }),
    enabled: !!actorTerm && actorTerm === actorQuery.trim(),
  });
  const pickedActorIds = useMemo(
    () => new Set([...f.actors.map((a) => a.id), ...f.excludeActors.map((a) => a.id)]),
    [f.actors, f.excludeActors],
  );
  const actorSuggestions = actors.data?.items.filter((a) => !pickedActorIds.has(a.id)) ?? [];

  const visualTermNameMap = useMemo(() => {
    const map = new Map<string, string>();
    const v = visualFacets.data?.visual;
    if (!v) return map;
    for (const grp of Object.values(v)) {
      for (const item of grp) map.set(item.id, item.name);
    }
    return map;
  }, [visualFacets.data]);

  const filteredVisualTerms = useMemo(() => {
    const list = visualFacets.data?.visual?.[visualGroup] ?? [];
    const kw = visualSearch.trim().toLowerCase();
    if (!kw) return list;
    return list.filter((it) => it.name.toLowerCase().includes(kw) || it.id.toLowerCase().includes(kw));
  }, [visualFacets.data, visualGroup, visualSearch]);

  const filteredPlotTags = useMemo(() => {
    const list = plotFacets.data?.plot_tags ?? [];
    const kw = plotSearch.trim().toLowerCase();
    if (!kw) return list;
    return list.filter((it) => it.name.toLowerCase().includes(kw));
  }, [plotFacets.data, plotSearch]);

  const params = useMemo(
    () => toBrowseQuery(
      {
        ...f,
        q: debouncedQ,
        prefix: debouncedPrefix,
        studio: debouncedStudio,
        studioExclude: debouncedExcludeStudio,
        series: debouncedSeries,
        seriesExclude: debouncedExcludeSeries,
        director: debouncedDirector,
        directorExclude: debouncedExcludeDir,
      },
      f.sort === 'random' ? randomSeed : undefined,
    ),
    [f, debouncedQ, debouncedPrefix, debouncedStudio, debouncedExcludeStudio, debouncedSeries, debouncedExcludeSeries, debouncedDirector, debouncedExcludeDir, randomSeed],
  );

  const page = history.length + 1;
  const offset = history.at(-1)?.nextOffset ?? 0;
  const results = useQuery({
    queryKey: ['advanced-filter-v2', accountOwner, params, offset],
    retry: false,
    queryFn: ({ signal }) => browsePage(params, offset, signal),
    staleTime: f.sort === 'random' ? Infinity : 0,
  });

  // Preserve filter state, active tab, pagination & scroll position across POP navigation from Detail Page
  const pendingScrollTopRef = useRef<number | null>(
    initialSnapshot && initialSnapshot.scrollTop > 0 ? initialSnapshot.scrollTop : null,
  );
  const lastScrollTopRef = useRef<number>(initialSnapshot?.scrollTop ?? 0);
  const returnCacheKeyRef = useRef(returnCacheKey);
  returnCacheKeyRef.current = returnCacheKey;
  const snapshotRef = useRef<AdvFilterReturnSnapshot>({
    filters: f,
    panelOpen,
    activeTab,
    visualGroup,
    history,
    randomSeed,
    scrollTop: lastScrollTopRef.current,
  });
  snapshotRef.current = {
    filters: f,
    panelOpen,
    activeTab,
    visualGroup,
    history,
    randomSeed,
    scrollTop: pendingScrollTopRef.current ?? lastScrollTopRef.current,
  };

  useEffect(() => {
    queryClient.setQueryData<AdvFilterReturnSnapshot>(returnCacheKey, snapshotRef.current);
  }, [queryClient, returnCacheKey, f, panelOpen, activeTab, visualGroup, history, randomSeed]);

  useEffect(() => {
    const onScroll = () => {
      if (pendingScrollTopRef.current !== null) return;
      lastScrollTopRef.current = window.scrollY;
      snapshotRef.current = { ...snapshotRef.current, scrollTop: window.scrollY };
      queryClient.setQueryData<AdvFilterReturnSnapshot>(returnCacheKeyRef.current, snapshotRef.current);
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      window.removeEventListener('scroll', onScroll);
      const finalScroll = pendingScrollTopRef.current ?? lastScrollTopRef.current;
      queryClient.setQueryData<AdvFilterReturnSnapshot>(returnCacheKeyRef.current, {
        ...snapshotRef.current,
        scrollTop: finalScroll,
      });
    };
  }, [queryClient]);

  useLayoutEffect(() => {
    const targetY = pendingScrollTopRef.current;
    if (targetY === null || !results.data) return;
    pendingScrollTopRef.current = null;
    window.scrollTo(0, targetY);
    const rafId = window.requestAnimationFrame(() => {
      window.scrollTo(0, targetY);
    });
    const timerId = window.setTimeout(() => {
      if (Math.abs(window.scrollY - targetY) > 24) {
        window.scrollTo(0, targetY);
      }
    }, 120);
    return () => {
      window.cancelAnimationFrame(rafId);
      window.clearTimeout(timerId);
    };
  }, [results.data]);
  const error = results.error;
  const items = results.data?.items ?? [];
  const total = results.data?.total;
  const pages = Math.max(1, Math.ceil((total ?? 0) / pageSize));
  const hitLabel = error ? '暂时无法统计' : total === undefined ? '正在筛选…' : `命中 ${total} 部`;

  // Per-tab active counts for visual badges
  const tabCounts = useMemo(() => {
    const base =
      (f.groupKey ? 1 : 0) +
      (f.stock ? 1 : 0) +
      (f.sub ? 1 : 0) +
      (f.durationBucket ? 1 : 0) +
      (f.contentType ? 1 : 0) +
      (f.state ? 1 : 0) +
      (f.watchLater ? 1 : 0) +
      f.marks.length +
      (f.multiVersion ? 1 : 0) +
      (f.minRating || f.myRatingNone ? 1 : 0) +
      (f.minScore ? 1 : 0) +
      (f.hasStory ? 1 : 0) +
      (f.hasChapters ? 1 : 0) +
      (f.hasVisual ? 1 : 0) +
      (f.satisfied || f.minSatisfaction ? 1 : 0) +
      (f.hasPicks ? 1 : 0);
    const visual = f.visualTerms.length + f.excludeVisualTerms.length;
    const plot = f.plotTags.length + f.excludePlotTags.length;
    const cast =
      f.actors.length +
      f.excludeActors.length +
      f.femaleN.length +
      f.maleN.length +
      (f.femaleMin ? 1 : 0) +
      (f.maleMin ? 1 : 0) +
      (f.age ? 1 : 0);
    const meta =
      f.tagNames.length +
      f.excludeTagNames.length +
      (f.yearFrom || f.yearTo ? 1 : 0) +
      (f.studio.trim() ? 1 : 0) +
      (f.studioExclude.trim() ? 1 : 0) +
      (f.series.trim() ? 1 : 0) +
      (f.seriesExclude.trim() ? 1 : 0) +
      (f.director.trim() ? 1 : 0) +
      (f.directorExclude.trim() ? 1 : 0) +
      (f.prefix.trim() ? 1 : 0) +
      (f.q.trim() ? 1 : 0) +
      f.libraryIds.length;
    return { base, visual, plot, cast, meta };
  }, [f]);

  // Build active condition chips (include vs exclude)
  const chips: { label: string; exclude?: boolean; remove: () => void }[] = [];
  function chip(label: string, patch: Partial<Filters>, exclude = false) {
    chips.push({ label, exclude, remove: () => update(patch) });
  }

  if (f.groupKey) {
    chip(`范围片单: ${activeScopeGroup?.name ?? f.groupKey}`, { groupKey: '' });
  }
  if (f.stock) {
    const opt = STOCK_OPTIONS.find((o) => o.key === f.stock);
    chip(opt?.label ?? f.stock, { stock: '' });
  }
  if (f.hasStory) chip('有视觉小说', { hasStory: false });
  if (f.hasChapters) chip('已拆解剧情', { hasChapters: false });
  if (f.hasVisual) chip('有剧照索引', { hasVisual: false });
  if (f.sub === 'zh') chip('有中文字幕', { sub: '' });
  if (f.contentType) {
    const channel = cfg?.content_types?.find((c) => c.key === f.contentType);
    chip(`大类: ${channel?.label ?? f.contentType}`, { contentType: '' });
  }
  if (f.state) chip(STATES[f.state], { state: '' });
  if (f.watchLater) chip('稍后再看', { watchLater: false });
  if (f.minRating) chip(f.minRating === 4 ? '我的评分 ≥4★' : '我的评分 5★', { minRating: 0 });
  if (f.myRatingNone) chip('我的评分: 未评分', { myRatingNone: false });
  if (f.minScore) chip(`作品评分 ≥${f.minScore}`, { minScore: 0 });
  if (f.multiVersion) chip('仅多版本', { multiVersion: false });
  if (f.minSatisfaction >= 2) chip(`打卡 ≥ ${f.minSatisfaction} 次`, { minSatisfaction: 0, satisfied: false });
  else if (f.satisfied) chip('已打卡', { satisfied: false });
  if (f.hasPicks) chip('有高光瞬间', { hasPicks: false });
  for (const mark of f.marks) chip(mark, { marks: toggle(f.marks, mark) });
  if (f.durationBucket) {
    const opt = DURATION_OPTIONS.find((d) => d.key === f.durationBucket);
    chip(opt?.label ?? f.durationBucket, { durationBucket: '' });
  }
  for (const t of f.visualTerms) {
    const modeTag = f.visualTerms.length > 1 && f.visualMode === 'or' ? ' (或)' : '';
    chip(`造型: ${visualTermNameMap.get(t) ?? t}${modeTag}`, { visualTerms: toggle(f.visualTerms, t) });
  }
  for (const t of f.excludeVisualTerms) {
    chip(`排除造型: ${visualTermNameMap.get(t) ?? t}`, { excludeVisualTerms: toggle(f.excludeVisualTerms, t) }, true);
  }
  for (const pt of f.plotTags) {
    const modeTag = f.plotTags.length > 1 && f.plotMode === 'or' ? ' (或)' : '';
    chip(`剧情: ${pt}${modeTag}`, { plotTags: toggle(f.plotTags, pt) });
  }
  for (const pt of f.excludePlotTags) {
    chip(`排除剧情: ${pt}`, { excludePlotTags: toggle(f.excludePlotTags, pt) }, true);
  }
  for (const actor of f.actors) {
    chip(`演员: ${actor.name}`, { actors: f.actors.filter((a) => a.id !== actor.id) });
  }
  for (const actor of f.excludeActors) {
    chip(`排除演员: ${actor.name}`, { excludeActors: f.excludeActors.filter((a) => a.id !== actor.id) }, true);
  }
  for (const n of f.femaleN) chip(`女演员: ${n}人`, { femaleN: toggle(f.femaleN, n) });
  for (const n of f.maleN) chip(`男演员: ${n}人`, { maleN: toggle(f.maleN, n) });
  if (f.femaleMin) chip('女演员: 4人+', { femaleMin: 0 });
  if (f.maleMin) chip('男演员: 3人+', { maleMin: 0 });
  if (f.age) chip(`出演年龄: ${f.age}`, { age: '' });
  for (const tag of f.tagNames) chip(`标签: ${tag}`, { tagNames: toggle(f.tagNames, tag) });
  for (const tag of f.excludeTagNames) chip(`排除标签: ${tag}`, { excludeTagNames: toggle(f.excludeTagNames, tag) }, true);
  if (f.yearFrom || f.yearTo) {
    chip(`年份: ${f.yearFrom || '不限'} — ${f.yearTo || '不限'}`, { yearFrom: '', yearTo: '' });
  }
  for (const key of Object.keys(SOURCES) as (keyof typeof SOURCES)[]) {
    if (f[key].trim()) {
      const isExclude = key === 'directorExclude' || key === 'studioExclude' || key === 'seriesExclude';
      chip(`${SOURCES[key]}: ${f[key].trim()}`, { [key]: '' }, isExclude);
    }
  }
  if (f.prefix.trim()) chip(`前缀: ${f.prefix.trim().toUpperCase()}`, { prefix: '' });
  if (f.q.trim()) chip(`片名/番号: ${f.q.trim()}`, { q: '' });
  for (const id of f.libraryIds) {
    const lib = cfg?.libraries?.find((l) => l.id === id);
    chip(`文件夹: ${lib?.name ?? id}`, { libraryIds: toggle(f.libraryIds, id) });
  }

  const active = chips.length > 0;
  const recipe = RECIPES.find(
    (r) => JSON.stringify({ ...initialFilters, ...r.filters, sort: f.sort }) === JSON.stringify(f),
  );

  // Dynamic playlist query vs personal-only guard
  const libraryQuery = useMemo(() => toLibraryQueryRecord(params), [params]);
  const hasPersonalCriteria = useMemo(
    () => Object.keys(libraryQuery).some((k) => PERSONAL_QUERY_KEYS.has(k)),
    [libraryQuery],
  );
  // Shared conditions ALWAYS save as a live self-updating dynamic rule (library_query).
  // Personal conditions (satisfied / min_satisfaction / has_picks / watchlater) are private-only.
  const canSaveDynamic = Object.keys(libraryQuery).length > 0 && !hasPersonalCriteria;

  function openSave() {
    setName((recipe?.name ?? chips.slice(0, 2).map((c) => c.label).join(' · ')).slice(0, 80));
    setPrivate(hasPersonalCriteria);
    setPinned(!hasPersonalCriteria);
    setSaveError('');
    dialog.current?.showModal();
    dialog.current?.querySelector('input')?.select();
  }

  async function saveGroup(event: React.FormEvent) {
    event.preventDefault();
    if (saving || !name.trim() || total === undefined || error) return;
    setSaving(true);
    setSaveError('');
    try {
      const enforcePrivate = isPrivate || hasPersonalCriteria;
      const payload: Parameters<typeof createSmartGroupV1>[0] & {
        include_keys?: string[];
        default_sort?: string;
      } = {
        name: name.trim(),
        pinned: !enforcePrivate && pinned,
        visibility_mode: enforcePrivate ? 'private' : 'normal',
        default_sort: params.sort,
        filter: {},
      };

      if (canSaveDynamic) {
        payload.filter = { library_query: libraryQuery };
      } else {
        // Fallback for personal-only criteria: try dynamic private rule if server supports it,
        // otherwise fall back to private snapshot if personal isolation blocks shared rules.
        try {
          payload.filter = { library_query: libraryQuery };
          const dynResp = await createSmartGroupV1(payload);
          if (dynResp.ok) {
            void queryClient.invalidateQueries({ queryKey: ['smart-groups'] });
            void queryClient.invalidateQueries({ queryKey: ['home'] });
            dialog.current?.close();
            pushToast('已保存为我的片单（自动更新）', 'accent');
            return;
          }
        } catch (dynErr) {
          // If server rejects personal dynamic rule (multi-user privacy protection),
          // seamlessly save as a private member snapshot instead of failing.
          if (!(dynErr instanceof TransportError && dynErr.status === 400)) throw dynErr;
        }
        const keys = page === 1 && items.length === total
          ? new Set(items.map((item) => item.canonical_key))
          : await collectMatches(params, (item) => item.canonical_key);
        const members = Array.from(keys).filter((key): key is string => !!key);
        if (!members.length) {
          setSaveError('当前条件没有命中影片，请先调整条件后再保存');
          return;
        }
        payload.filter = {};
        payload.include_keys = members;
      }

      const response = await createSmartGroupV1(payload);
      if (!response.ok) throw new Error('Group creation failed');
      void queryClient.invalidateQueries({ queryKey: ['smart-groups'] });
      void queryClient.invalidateQueries({ queryKey: ['home'] });
      dialog.current?.close();
      pushToast(canSaveDynamic ? '已保存为动态「我的片单」（新入库自动加入）' : '已保存为私密「我的片单」', 'accent');
    } catch (err) {
      setSaveError(errorText(err, '片单未能保存，请检查连接后重试'));
    } finally {
      setSaving(false);
    }
  }

  function toggleVisualInclude(id: string) {
    if (!f.visualTerms.includes(id) && f.visualTerms.length >= 12) {
      return pushToast('最多同时包含 12 个视觉造型');
    }
    update({
      visualTerms: toggle(f.visualTerms, id),
      excludeVisualTerms: f.excludeVisualTerms.filter((x) => x !== id),
    });
  }

  function toggleVisualExclude(id: string) {
    if (!f.excludeVisualTerms.includes(id) && f.excludeVisualTerms.length >= 12) {
      return pushToast('最多同时排除 12 个视觉造型');
    }
    update({
      excludeVisualTerms: toggle(f.excludeVisualTerms, id),
      visualTerms: f.visualTerms.filter((x) => x !== id),
    });
  }

  function togglePlotInclude(tag: string) {
    if (!f.plotTags.includes(tag) && f.plotTags.length >= 12) {
      return pushToast('最多同时包含 12 个剧情标签');
    }
    update({
      plotTags: toggle(f.plotTags, tag),
      excludePlotTags: f.excludePlotTags.filter((x) => x !== tag),
    });
  }

  function togglePlotExclude(tag: string) {
    if (!f.excludePlotTags.includes(tag) && f.excludePlotTags.length >= 12) {
      return pushToast('最多同时排除 12 个剧情标签');
    }
    update({
      excludePlotTags: toggle(f.excludePlotTags, tag),
      plotTags: f.plotTags.filter((x) => x !== tag),
    });
  }

  function toggleTagInclude(tag: string) {
    if (!f.tagNames.includes(tag) && f.tagNames.length >= 12) {
      return pushToast('最多同时包含 12 个标签');
    }
    update({
      tagNames: toggle(f.tagNames, tag),
      excludeTagNames: f.excludeTagNames.filter((x) => x !== tag),
    });
  }

  function toggleTagExclude(tag: string) {
    if (!f.excludeTagNames.includes(tag) && f.excludeTagNames.length >= 12) {
      return pushToast('最多同时排除 12 个标签');
    }
    update({
      excludeTagNames: toggle(f.excludeTagNames, tag),
      tagNames: f.tagNames.filter((x) => x !== tag),
    });
  }

  function countsRow(female: boolean) {
    const exact = female ? 'femaleN' : 'maleN';
    const minimum = female ? 'femaleMin' : 'maleMin';
    const threshold = female ? 4 : 3;
    return (
      <div className={ROW}>
        <span className="w-14 shrink-0 text-[var(--text-dim)]">{female ? '女演员数' : '男演员数'}</span>
        {(female ? [1, 2, 3] : [1, 2]).map((n) => (
          <Pill
            key={n}
            active={f[exact].includes(n)}
            onClick={() => update({ [exact]: toggle(f[exact], n), [minimum]: 0 })}
          >
            {n}人
          </Pill>
        ))}
        <Pill
          active={f[minimum] === threshold}
          onClick={() => update({ [minimum]: f[minimum] ? 0 : threshold, [exact]: [] })}
        >
          {threshold}人+
        </Pill>
      </div>
    );
  }

  const facetCounts = countsFacets.data?.counts;
  const visualHasCount = visualFacets.data?.counts?.has_visual;
  const builderTabs: { key: BuilderTabKey; label: string; icon: React.ReactNode; badge: number }[] = [
    { key: 'base', label: '基础与片源', icon: <Layers className="size-3.5" />, badge: tabCounts.base },
    { key: 'visual', label: '视觉造型', icon: <Eye className="size-3.5" />, badge: tabCounts.visual },
    { key: 'plot', label: '剧情桥段', icon: <BookOpen className="size-3.5" />, badge: tabCounts.plot },
    { key: 'cast', label: '演员与阵容', icon: <Users className="size-3.5" />, badge: tabCounts.cast },
    { key: 'meta', label: '标签与出处', icon: <Tag className="size-3.5" />, badge: tabCounts.meta },
  ];

  return (
    <div className="min-w-0 space-y-3 text-[var(--text-primary)]">
      <AmbientBackdrop />

      {/* Top Header */}
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-baseline gap-2.5">
          <h1 className="text-2xl font-bold tracking-tight">高级筛选</h1>
          <span className="hidden text-xs text-[var(--text-dim)] sm:inline">
            多维精准组合 · 可保存为自动更新的我的片单
          </span>
        </div>
        <div className={ROW}>
          <GlassCapsule
            size="sm"
            active={!panelOpen && active}
            aria-expanded={panelOpen}
            onClick={() => setPanelOpen((v) => !v)}
          >
            <SlidersHorizontal className="size-3.5" />
            {panelOpen ? '收起条件' : '展开条件'}
            {panelOpen ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
          </GlassCapsule>
          {active && isAdmin && (
            <PrimaryCta size="sm" onClick={openSave}>
              <BookmarkPlus className="size-3.5" /> 保存为我的片单
            </PrimaryCta>
          )}
          {active && (
            <GlassCapsule size="sm" onClick={() => replaceFilters()}>
              <RotateCcw className="size-3.5" /> 清空
            </GlassCapsule>
          )}
        </div>
      </header>

      {/* Quick Recipes */}
      {f.groupKey && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[rgba(var(--ink-rgb),0.4)] bg-[var(--soft)]/60 px-3.5 py-2 text-xs">
          <div className="flex items-center gap-2 text-[var(--ink)] font-medium">
            <Layers className="size-3.5 shrink-0" />
            <span>
              当前筛选范围：片单「{activeScopeGroup?.name ?? f.groupKey}」
              {typeof activeScopeGroup?.item_count === 'number' ? `（共 ${activeScopeGroup.item_count} 部）` : ''}
            </span>
          </div>
          <button
            type="button"
            onClick={() => update({ groupKey: '' })}
            className="inline-flex items-center gap-1 rounded-full border border-[rgba(var(--ink-rgb),0.35)] px-2.5 py-0.5 text-[11px] text-[var(--ink)] hover:bg-white/10 cursor-pointer"
          >
            切换为全库 <X className="size-3" />
          </button>
        </div>
      )}
      <div className={STRIP} role="group" aria-label="快捷筛选">
        <Sparkles className="size-3.5 shrink-0 text-[var(--ink)]" />
        {RECIPES.map((r) => (
          <Pill
            key={r.name}
            active={recipe === r}
            onClick={() => replaceFilters({ ...(recipe === r ? {} : r.filters), sort: f.sort })}
          >
            {r.name}
          </Pill>
        ))}
      </div>

      {/* Compact 5-Tab Condition Builder (default expanded, 1-click collapsible) */}
      {panelOpen && (
        <section className="glass-card overflow-hidden text-xs" aria-label="多维筛选条件面板">
          {/* Tab Bar */}
          <div
            role="tablist"
            aria-label="筛选维度"
            className="flex items-center gap-1 overflow-x-auto border-b border-[var(--stroke)] bg-[var(--bg-root)]/55 px-3 pt-2"
          >
            {builderTabs.map((tab) => {
              const selected = activeTab === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setActiveTab(tab.key)}
                  className={`inline-flex shrink-0 items-center gap-1.5 border-b-2 px-3 py-2 text-xs font-medium transition-colors ${
                    selected
                      ? 'border-[var(--ink)] text-[var(--ink)]'
                      : 'border-transparent text-[var(--text-dim)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  {tab.icon}
                  <span>{tab.label}</span>
                  {tab.badge > 0 && (
                    <span className="rounded-full bg-[var(--soft)] px-1.5 py-0.5 text-[10px] leading-none text-[var(--ink)] tabular-nums">
                      {tab.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          {/* Tab Panel Content */}
          <div className="p-3.5">
            {activeTab === 'base' && (
              <div className="space-y-2.5">
                {smartGroups.length > 0 && (
                  <div className={ROW}>
                    <span className="w-16 shrink-0 text-[var(--text-dim)]">片单范围</span>
                    <Pill active={!f.groupKey} onClick={() => update({ groupKey: '' })}>全部片库</Pill>
                    {smartGroups.map((g) => (
                      <Pill
                        key={g.group_key}
                        active={f.groupKey === g.group_key}
                        onClick={() => update({ groupKey: f.groupKey === g.group_key ? '' : g.group_key })}
                      >
                        {g.name}
                        <span className="ml-1 text-[11px] opacity-65 tabular-nums">{g.item_count}</span>
                      </Pill>
                    ))}
                  </div>
                )}

                <div className={ROW}>
                  <span className="w-16 shrink-0 text-[var(--text-dim)]">片源位置</span>
                  {STOCK_OPTIONS.map((opt) => {
                    const cnt =
                      opt.key === 'no_local'
                        ? facetCounts?.no_local
                        : opt.key === 'local'
                          ? facetCounts?.local
                          : undefined;
                    return (
                      <Pill
                        key={opt.key || 'all'}
                        active={f.stock === opt.key}
                        onClick={() => update({ stock: f.stock === opt.key ? '' : opt.key })}
                      >
                        {opt.label}
                        {typeof cnt === 'number' && cnt > 0 && (
                          <span className="ml-1 text-[11px] opacity-65 tabular-nums">{cnt}</span>
                        )}
                      </Pill>
                    );
                  })}
                </div>

                <div className={ROW}>
                  <span className="w-16 shrink-0 text-[var(--text-dim)]">AI 与加工</span>
                  <Pill active={f.hasStory} onClick={() => update({ hasStory: !f.hasStory })}>
                    有视觉小说
                    {typeof facetCounts?.has_story === 'number' && facetCounts.has_story > 0 && (
                      <span className="ml-1 text-[11px] opacity-65 tabular-nums">{facetCounts.has_story}</span>
                    )}
                  </Pill>
                  <Pill active={f.hasChapters} onClick={() => update({ hasChapters: !f.hasChapters })}>
                    已拆解剧情
                    {typeof facetCounts?.has_chapters === 'number' && facetCounts.has_chapters > 0 && (
                      <span className="ml-1 text-[11px] opacity-65 tabular-nums">{facetCounts.has_chapters}</span>
                    )}
                  </Pill>
                  <Pill active={f.hasVisual} onClick={() => update({ hasVisual: !f.hasVisual })}>
                    有剧照索引
                    {typeof visualHasCount === 'number' && visualHasCount > 0 && (
                      <span className="ml-1 text-[11px] opacity-65 tabular-nums">{visualHasCount}</span>
                    )}
                  </Pill>
                  <Pill active={f.sub === 'zh'} onClick={() => update({ sub: f.sub === 'zh' ? '' : 'zh' })}>
                    有中文字幕
                  </Pill>
                  {countsFacets.isError && (
                    <GlassCapsule size="sm" disabled={countsFacets.isFetching} onClick={() => void countsFacets.refetch()}>
                      {countsFacets.isFetching ? '重试中…' : '统计加载失败，重试'}
                    </GlassCapsule>
                  )}
                </div>

                <div className={ROW}>
                  <span className="w-16 shrink-0 text-[var(--text-dim)]">个人记录</span>
                  {(Object.keys(STATES) as (keyof typeof STATES)[]).map((key) => (
                    <Pill
                      key={key}
                      active={f.state === key}
                      onClick={() => update({ state: f.state === key ? '' : key })}
                    >
                      {STATES[key]}
                    </Pill>
                  ))}
                  <Pill active={f.watchLater} onClick={() => update({ watchLater: !f.watchLater })}>
                    稍后再看
                  </Pill>
                  <span className="hidden sm:inline-block mx-0.5 h-3.5 border-l border-[var(--stroke)]" />
                  <span className="text-[var(--text-dim)]">我的评分</span>
                  {[4, 5].map((n) => (
                    <Pill
                      key={n}
                      active={f.minRating === n}
                      onClick={() => update({ minRating: f.minRating === n ? 0 : n, myRatingNone: false })}
                    >
                      {n === 4 ? '≥4★' : '5★'}
                    </Pill>
                  ))}
                  <Pill
                    active={f.myRatingNone}
                    onClick={() => update({ myRatingNone: !f.myRatingNone, minRating: 0 })}
                  >
                    未评分
                  </Pill>
                  <span className="hidden sm:inline-block mx-0.5 h-3.5 border-l border-[var(--stroke)]" />
                  <span className="text-[var(--text-dim)]">作品分</span>
                  {[4, 4.5].map((s) => (
                    <Pill
                      key={s}
                      active={f.minScore === s}
                      onClick={() => update({ minScore: f.minScore === s ? 0 : s })}
                    >
                      ≥{s}
                    </Pill>
                  ))}
                  <span className="hidden sm:inline-block mx-0.5 h-3.5 border-l border-[var(--stroke)]" />
                  <Pill
                    active={f.satisfied && f.minSatisfaction === 0}
                    onClick={() => update({ satisfied: !(f.satisfied && f.minSatisfaction === 0), minSatisfaction: 0 })}
                  >
                    已打卡
                    {typeof facetCounts?.satisfied === 'number' && facetCounts.satisfied > 0 && (
                      <span className="ml-1 text-[11px] opacity-65 tabular-nums">{facetCounts.satisfied}</span>
                    )}
                  </Pill>
                  <Pill
                    active={f.minSatisfaction === 2}
                    onClick={() => update({ minSatisfaction: f.minSatisfaction === 2 ? 0 : 2, satisfied: false })}
                  >
                    打卡 ≥ 2 次
                  </Pill>
                  <Pill active={f.hasPicks} onClick={() => update({ hasPicks: !f.hasPicks })}>
                    有高光瞬间
                    {typeof facetCounts?.has_picks === 'number' && facetCounts.has_picks > 0 && (
                      <span className="ml-1 text-[11px] opacity-65 tabular-nums">{facetCounts.has_picks}</span>
                    )}
                  </Pill>
                </div>

                <div className="flex flex-wrap items-center gap-x-5 gap-y-2 pt-0.5">
                  <div className={ROW}>
                    <span className="w-16 shrink-0 text-[var(--text-dim)]">大类</span>
                    <Pill active={!f.contentType} onClick={() => update({ contentType: '' })}>全部</Pill>
                    {cfg?.content_types?.map((c) => (
                      <Pill
                        key={c.key}
                        active={f.contentType === c.key}
                        onClick={() => update({ contentType: f.contentType === c.key ? '' : c.key })}
                      >
                        {c.label}
                      </Pill>
                    ))}
                    {config.isError && (
                      <GlassCapsule size="sm" onClick={() => void config.refetch()}>重试加载大类</GlassCapsule>
                    )}
                  </div>
                  <div className={ROW}>
                    <span className="text-[var(--text-dim)]">标记与版本</span>
                    {MARKS.map((mark) => (
                      <Pill
                        key={mark}
                        active={f.marks.includes(mark)}
                        onClick={() => update({ marks: toggle(f.marks, mark) })}
                      >
                        {mark}
                      </Pill>
                    ))}
                    <Pill
                      active={f.multiVersion}
                      onClick={() => update({ multiVersion: !f.multiVersion })}
                    >
                      仅多版本
                    </Pill>
                  </div>
                  <div className={ROW}>
                    <span className="text-[var(--text-dim)]">片长</span>
                    {DURATION_OPTIONS.map((opt) => (
                      <Pill
                        key={opt.key}
                        active={f.durationBucket === opt.key}
                        onClick={() => update({ durationBucket: f.durationBucket === opt.key ? '' : opt.key })}
                      >
                        {opt.label}
                      </Pill>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {activeTab === 'visual' && (
              <div className="space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className={ROW}>
                    {VISUAL_SUBTABS.map((sub) => {
                      const list = visualFacets.data?.visual?.[sub.key] ?? [];
                      const selectedInGroup = list.filter(
                        (it) => f.visualTerms.includes(it.id) || f.excludeVisualTerms.includes(it.id),
                      ).length;
                      return (
                        <Pill
                          key={sub.key}
                          active={visualGroup === sub.key}
                          onClick={() => setVisualGroup(sub.key)}
                        >
                          {sub.label}
                          {visualFacets.data && (
                            <span className="ml-1 text-[11px] opacity-65 tabular-nums">{list.length}</span>
                          )}
                          {selectedInGroup > 0 && (
                            <span className="ml-1 rounded-full bg-[var(--ink)] px-1.5 text-[10px] text-[var(--on-accent)]">
                              {selectedInGroup}
                            </span>
                          )}
                        </Pill>
                      );
                    })}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <ModeSwitch mode={f.visualMode} onChange={(visualMode) => update({ visualMode })} />
                    <input
                      type="search"
                      value={visualSearch}
                      onChange={(e) => setVisualSearch(e.target.value)}
                      placeholder="搜索造型词条…"
                      aria-label="搜索造型词条"
                      className={`${INPUT} !w-40`}
                    />
                    <span className="hidden text-[11px] text-[var(--text-dim)] xl:inline">
                      点击包含 · 点 − 排除
                    </span>
                  </div>
                </div>

                <div className={`${ROW} max-h-44 overflow-y-auto pr-1`} aria-live="polite">
                  {visualFacets.isLoading || (visualFacets.isFetching && !visualFacets.data) ? (
                    <span className="text-[var(--text-dim)]">正在加载视觉造型词条…</span>
                  ) : visualFacets.isError ? (
                    <GlassCapsule size="sm" onClick={() => void visualFacets.refetch()}>加载失败，重试</GlassCapsule>
                  ) : !filteredVisualTerms.length ? (
                    <span className="text-[var(--text-dim)]">
                      {visualSearch.trim() ? '没有匹配的造型词条' : '当前分类暂无已索引的视觉造型'}
                    </span>
                  ) : (
                    filteredVisualTerms.map((term) => (
                      <DualTermPill
                        key={term.id}
                        label={term.name}
                        count={term.count}
                        included={f.visualTerms.includes(term.id)}
                        excluded={f.excludeVisualTerms.includes(term.id)}
                        onInclude={() => toggleVisualInclude(term.id)}
                        onExclude={() => toggleVisualExclude(term.id)}
                      />
                    ))
                  )}
                </div>
              </div>
            )}

            {activeTab === 'plot' && (
              <div className="space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ModeSwitch mode={f.plotMode} onChange={(plotMode) => update({ plotMode })} />
                    <span className="text-[11px] text-[var(--text-dim)]">
                      {plotFacets.data ? `共 ${plotFacets.data.plot_tags.length} 个已拆解桥段 · ` : ''}点击包含，点 − 排除
                    </span>
                  </div>
                  <input
                    type="search"
                    value={plotSearch}
                    onChange={(e) => setPlotSearch(e.target.value)}
                    placeholder="搜索剧情桥段标签…"
                    aria-label="搜索剧情桥段标签"
                    className={`${INPUT} !w-48`}
                  />
                </div>

                <div className={`${ROW} max-h-48 overflow-y-auto pr-1`} aria-live="polite">
                  {plotFacets.isLoading || (plotFacets.isFetching && !plotFacets.data) ? (
                    <span className="text-[var(--text-dim)]">正在加载剧情桥段…</span>
                  ) : plotFacets.isError ? (
                    <GlassCapsule size="sm" onClick={() => void plotFacets.refetch()}>加载失败，重试</GlassCapsule>
                  ) : !filteredPlotTags.length ? (
                    <span className="text-[var(--text-dim)]">
                      {plotSearch.trim() ? '没有匹配的剧情桥段' : '暂无已拆解的剧情标签'}
                    </span>
                  ) : (
                    filteredPlotTags.map((pt) => (
                      <DualTermPill
                        key={pt.name}
                        label={pt.name}
                        count={pt.count}
                        included={f.plotTags.includes(pt.name)}
                        excluded={f.excludePlotTags.includes(pt.name)}
                        onInclude={() => togglePlotInclude(pt.name)}
                        onExclude={() => togglePlotExclude(pt.name)}
                      />
                    ))
                  )}
                </div>
              </div>
            )}

            {activeTab === 'cast' && (
              <div className="grid gap-4 lg:grid-cols-2">
                <div className="min-w-0 space-y-2.5">
                  <div className="flex items-center gap-2">
                    <input
                      type="search"
                      aria-label="搜索演员以包含或排除"
                      placeholder="搜索演员姓名（支持包含或排除）…"
                      className={INPUT}
                      value={actorQuery}
                      onChange={(e) => setActorQuery(e.target.value)}
                    />
                  </div>
                  {actorQuery.trim() ? (
                    <div className={`${ROW} max-h-36 overflow-y-auto pr-1`} aria-live="polite">
                      {actorTerm !== actorQuery.trim() || actors.isLoading ? (
                        <span className="text-[var(--text-dim)]">正在查找演员…</span>
                      ) : actors.error ? (
                        <GlassCapsule size="sm" onClick={() => void actors.refetch()}>演员加载失败，重试</GlassCapsule>
                      ) : actorSuggestions.length === 0 ? (
                        <span className="text-[var(--text-dim)]">没有其他匹配的演员</span>
                      ) : (
                        actorSuggestions.map((a) => (
                          <span
                            key={a.id}
                            className="inline-flex items-center overflow-hidden rounded-full border border-[var(--stroke)] bg-[var(--bg-raised)] text-xs"
                          >
                            <button
                              type="button"
                              onClick={() => {
                                if (f.actors.length >= 20) return pushToast('最多同时包含 20 位演员');
                                update({ actors: [...f.actors, a] });
                                setActorQuery('');
                              }}
                              title={`包含 ${a.name}`}
                              className="inline-flex items-center gap-1.5 py-1 pl-1.5 pr-2 hover:bg-[var(--soft)] hover:text-[var(--ink)]"
                            >
                              <span className="relative grid size-5 place-items-center overflow-hidden rounded-full bg-[var(--soft)]">
                                <Users className="size-3" />
                                {(a.image || a.avatar) && (
                                  <img
                                    src={transport.resolveMediaUrl(a.image || a.avatar)}
                                    alt=""
                                    className="absolute inset-0 size-full object-cover"
                                    onError={(e) => { e.currentTarget.hidden = true; }}
                                  />
                                )}
                              </span>
                              <span>{a.name}</span>
                              <Plus className="size-3 opacity-70" />
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                if (f.excludeActors.length >= 20) return pushToast('最多同时排除 20 位演员');
                                update({ excludeActors: [...f.excludeActors, a] });
                                setActorQuery('');
                              }}
                              title={`排除 ${a.name}`}
                              aria-label={`排除 ${a.name}`}
                              className="border-l border-[var(--stroke)] px-2 py-1.5 text-[var(--text-dim)] hover:bg-rose-500/15 hover:text-rose-300"
                            >
                              <Minus className="size-3" />
                            </button>
                          </span>
                        ))
                      )}
                    </div>
                  ) : (
                    <p className="text-[11px] text-[var(--text-dim)]">
                      输入演员名后，点击姓名可「包含」，点击右侧「−」可「排除」该演员参演的影片。
                    </p>
                  )}
                </div>

                <div className="min-w-0 space-y-2.5">
                  {countsRow(true)}
                  {countsRow(false)}
                  <div className={ROW}>
                    <span className="w-14 shrink-0 text-[var(--text-dim)]">出演年龄</span>
                    {AGES.map(({ label }) => (
                      <Pill
                        key={label}
                        active={f.age === label}
                        onClick={() => update({ age: f.age === label ? '' : label })}
                      >
                        {label}
                      </Pill>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {activeTab === 'meta' && (
              <div className="grid gap-4 lg:grid-cols-2">
                <div className="min-w-0 space-y-2.5">
                  <div className="flex items-center gap-2">
                    <span className="w-14 shrink-0 text-[var(--text-dim)]">发行年份</span>
                    <input
                      className={INPUT}
                      aria-label="起始年份"
                      placeholder="起始年份"
                      inputMode="numeric"
                      maxLength={4}
                      value={f.yearFrom}
                      onChange={(e) => update({ yearFrom: e.target.value.replace(/\D/g, '') })}
                    />
                    <span className="text-[var(--text-dim)]">—</span>
                    <input
                      className={INPUT}
                      aria-label="结束年份"
                      placeholder="结束年份"
                      inputMode="numeric"
                      maxLength={4}
                      value={f.yearTo}
                      onChange={(e) => update({ yearTo: e.target.value.replace(/\D/g, '') })}
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    {(Object.keys(SOURCES) as (keyof typeof SOURCES)[]).map((key) => (
                      <input
                        key={key}
                        className={INPUT}
                        placeholder={SOURCES[key]}
                        aria-label={SOURCES[key]}
                        value={f[key]}
                        onChange={(e) => update({ [key]: e.target.value })}
                      />
                    ))}
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <input
                      type="search"
                      className={`${INPUT} col-span-2`}
                      aria-label="片名或番号包含"
                      placeholder="片名或番号包含（可选，找片推荐用顶部全局搜索）…"
                      value={f.q}
                      onChange={(e) => update({ q: e.target.value })}
                    />
                    <input
                      className={`${INPUT} uppercase`}
                      aria-label="番号前缀"
                      placeholder="番号前缀（如 SSIS）"
                      maxLength={12}
                      value={f.prefix}
                      onChange={(e) => update({ prefix: e.target.value.toUpperCase() })}
                    />
                  </div>
                  <div className={ROW}>
                    <span className="shrink-0 text-[var(--text-dim)]">文件夹</span>
                    {cfg?.libraries?.map((lib) => (
                      <Pill
                        key={lib.id}
                        active={f.libraryIds.includes(lib.id)}
                        onClick={() => {
                          const libraryIds = toggle(f.libraryIds, lib.id);
                          if (libraryIds.length > 12) return pushToast('最多同时筛选 12 个文件夹');
                          update({ libraryIds });
                        }}
                      >
                        {lib.name}
                      </Pill>
                    ))}
                    {cfg && !cfg.libraries?.length && (
                      <span className="text-[var(--text-dim)]">暂无可选文件夹</span>
                    )}
                  </div>
                </div>

                <div className="min-w-0 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium text-[var(--text-secondary)]">多标签筛选</span>
                    <span className="text-[11px] text-[var(--text-dim)]">点击包含 · 点 − 排除</span>
                  </div>
                  <input
                    type="search"
                    className={INPUT}
                    aria-label="筛选标签"
                    placeholder="搜索标签…"
                    value={tagQuery}
                    onChange={(e) => setTagQuery(e.target.value)}
                  />
                  <div
                    className={`${ROW} max-h-40 overflow-y-auto pr-1`}
                    aria-live="polite"
                    onScroll={(e) => {
                      const el = e.currentTarget;
                      if (
                        el.scrollHeight - el.scrollTop - el.clientHeight < 48 &&
                        tags.hasNextPage &&
                        !tags.isFetchingNextPage
                      ) {
                        void tags.fetchNextPage();
                      }
                    }}
                  >
                    {tagTerm !== tagQuery.trim() || tags.isLoading ? (
                      <span className="text-[var(--text-dim)]">正在查找标签…</span>
                    ) : tags.error ? (
                      <GlassCapsule size="sm" onClick={() => void tags.refetch()}>标签加载失败，重试</GlassCapsule>
                    ) : !tagList.length ? (
                      <span className="text-[var(--text-dim)]">没有匹配的标签</span>
                    ) : (
                      <>
                        {tagList.map((t) => (
                          <DualTermPill
                            key={t.name}
                            label={t.name}
                            count={t.count}
                            included={f.tagNames.includes(t.name)}
                            excluded={f.excludeTagNames.includes(t.name)}
                            onInclude={() => toggleTagInclude(t.name)}
                            onExclude={() => toggleTagExclude(t.name)}
                          />
                        ))}
                        {tags.hasNextPage ? (
                          <GlassCapsule
                            size="sm"
                            disabled={tags.isFetchingNextPage}
                            onClick={() => void tags.fetchNextPage()}
                          >
                            {tags.isFetchingNextPage ? '加载中…' : `更多标签 (${tagList.length}/${tagTotal})`}
                          </GlassCapsule>
                        ) : null}
                      </>
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>
        </section>
      )}

      {/* Active Condition Bar (always visible when active, even if panel collapsed) */}
      {active && (
        <div
          className="sticky top-14 z-20 flex flex-wrap items-center gap-1.5 rounded-2xl border border-[var(--stroke)] bg-[var(--bg-elevated)]/90 px-3 py-2 backdrop-blur-md"
          role="group"
          aria-label="已选条件"
        >
          {chips.map(({ label, exclude, remove }, i) =>
            exclude ? (
              <button
                key={`${label}-${i}`}
                type="button"
                onClick={remove}
                aria-label={`移除${label}`}
                className="inline-flex items-center gap-1 rounded-full border border-rose-400/45 bg-rose-500/15 px-2.5 py-1 text-xs text-rose-200 transition-colors hover:bg-rose-500/25"
              >
                <span className="max-w-56 truncate">{label}</span>
                <X className="size-3" />
              </button>
            ) : (
              <GlassCapsule key={`${label}-${i}`} size="sm" active onClick={remove} aria-label={`移除${label}`}>
                <span className="max-w-56 truncate">{label}</span>
                <X className="size-3" />
              </GlassCapsule>
            ),
          )}
        </div>
      )}

      {/* Results Area */}
      <section ref={resultsRef} className="scroll-mt-20 space-y-4" aria-busy={results.isLoading}>
        <div className="flex flex-wrap items-center justify-between gap-2" aria-live="polite">
          <SectionHeader title={hitLabel} />
          <div className="flex items-center gap-2">
            <select
              aria-label="排序"
              className="rounded-xl border border-[var(--stroke)] bg-[var(--bg-raised)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--ink)] focus:outline-none"
              value={f.sort}
              onChange={(e) => {
                const nextSort = e.target.value as keyof typeof SORTS;
                if (nextSort === 'random') {
                  setRandomSeed((prev) => {
                    const next = String(Date.now());
                    return next === prev ? String(Date.now() + 1) : next;
                  });
                }
                update({ sort: nextSort });
              }}
            >
              {Object.entries(SORTS).map(([key, label]) => (
                <option key={key} value={key}>{label}</option>
              ))}
            </select>
            {f.sort === 'random' && (
              <GlassCapsule size="sm" onClick={rollRandomSeed} title="换一批随机排序">
                <RotateCcw className="size-3.5" /> 换一批
              </GlassCapsule>
            )}
          </div>
        </div>

        {error ? (
          <EmptyGlassState
            title="未能加载影片"
            desc={errorText(error, '请检查连接后重试，已选条件会保留')}
            action={<PrimaryCta size="sm" onClick={() => void results.refetch()}>重试</PrimaryCta>}
          />
        ) : !results.data ? (
          <div className={GRID}>
            {Array.from({ length: 6 }, (_, i) => <SkeletonBlock key={i} className="aspect-[116/164]" />)}
          </div>
        ) : items.length ? (
          <div className={GRID}>
            {items.map((m) => <PosterCard key={m.id} item={m} list={items} />)}
          </div>
        ) : (
          <EmptyGlassState
            title={active ? '没有符合全部条件的影片' : '片库暂无影片'}
            desc={active ? '可切换视觉/剧情为「满足任一 (或)」，或移除上方部分条件' : '添加影片后即可在这里筛选'}
            action={active && <PrimaryCta size="sm" onClick={() => replaceFilters()}>清空条件</PrimaryCta>}
          />
        )}

        {results.data && (pages > 1 || page > 1) && (
          <nav aria-label="结果分页" className="flex items-center justify-center gap-3 py-3 text-sm">
            <GlassCapsule
              size="sm"
              disabled={page <= 1}
              className="disabled:opacity-40"
              onClick={() => {
                setHistory(history.slice(0, -1));
                resultsRef.current?.scrollIntoView({ block: 'start' });
              }}
            >
              上一页
            </GlassCapsule>
            <span className="tabular-nums text-[var(--text-dim)]">第 {page} / {pages} 页</span>
            <GlassCapsule
              size="sm"
              disabled={page >= pages}
              className="disabled:opacity-40"
              onClick={() => {
                if (results.data) {
                  setHistory([
                    ...history,
                    {
                      nextOffset: results.data.nextOffset,
                      ids: [],
                    },
                  ]);
                }
                resultsRef.current?.scrollIntoView({ block: 'start' });
              }}
            >
              下一页
            </GlassCapsule>
          </nav>
        )}
      </section>

      {/* Save as Dynamic Playlist Dialog */}
      <dialog
        ref={dialog}
        aria-labelledby="save-group-title"
        onCancel={(e) => { if (saving) e.preventDefault(); }}
        className="glass-card m-auto w-[min(25rem,92vw)] p-5 text-[var(--text-primary)] backdrop:bg-black/75 backdrop:backdrop-blur-md"
      >
        <form className="space-y-4 text-sm" onSubmit={saveGroup}>
          <div className="flex items-center justify-between">
            <h2 id="save-group-title" className="text-lg font-semibold">保存为我的片单</h2>
            <GlassCapsule size="sm" aria-label="关闭" disabled={saving} onClick={() => dialog.current?.close()}>
              <X className="size-4" />
            </GlassCapsule>
          </div>
          <input
            className={INPUT}
            aria-label="片单名称"
            placeholder="片单名称"
            value={name}
            maxLength={80}
            required
            disabled={saving}
            onChange={(e) => setName(e.target.value)}
          />
          <label className="flex items-center justify-between">
            显示在首页
            <input
              className={SWITCH}
              type="checkbox"
              role="switch"
              checked={pinned && !isPrivate && !hasPersonalCriteria}
              disabled={isPrivate || hasPersonalCriteria || saving}
              onChange={(e) => setPinned(e.target.checked)}
            />
          </label>
          <label className="flex items-center justify-between">
            <span>
              设为私密
              <small className="mt-1 block text-xs text-[var(--text-dim)]">
                {hasPersonalCriteria
                  ? '包含个人打卡/高光/稍后再看记录，仅允许私密保存'
                  : '隐藏于首页、搜索和推荐'}
              </small>
            </span>
            <input
              className={SWITCH}
              type="checkbox"
              role="switch"
              checked={isPrivate || hasPersonalCriteria}
              disabled={hasPersonalCriteria || saving}
              onChange={(e) => setPrivate(e.target.checked)}
            />
          </label>
          <p className="rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/70 px-3 py-2 text-xs text-[var(--text-dim)]">
            {canSaveDynamic
              ? '动态片单：后续新入库或新完成剧照/剧情分析的影片，只要符合这组条件就会自动加入。'
              : '包含个人记录条件：将作为私密片单保存，不会暴露给其他成员。'}
          </p>
          {(saveError || error) && (
            <p role="alert" className="text-xs text-rose-300">
              {saveError || errorText(error, '请关闭弹窗并重试加载影片')}
            </p>
          )}
          <div className="flex items-center justify-between gap-3">
            <span aria-live="polite" className="text-[var(--ink)]">{hitLabel}</span>
            <PrimaryCta
              type="submit"
              size="sm"
              className="disabled:opacity-50"
              disabled={saving || !name.trim() || !!error || total === undefined || (!canSaveDynamic && !total)}
            >
              {saving ? '保存中…' : '保存片单'}
            </PrimaryCta>
          </div>
        </form>
      </dialog>
    </div>
  );
};
