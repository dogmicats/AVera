import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useWindowVirtualizer } from '@tanstack/react-virtual';
import {
  ArrowDownUp,
  ArrowLeft,
  BookmarkPlus,
  Columns3,
  Eye,
  Filter,
  Grid2x2,
  LayoutGrid,
  List,
  Play,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Star,
  Users,
  X,
} from 'lucide-react';
import { COLOR_MOOD_SWATCHES } from '@/design/palettes';
import { transport } from '@/adapters/transport';
import { fetchBrowse, fetchClientConfig, toggleFavorite } from '@/api/client';
import { fetchTopFacetSuggestions } from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  GlassIconButton,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import type { LayoutMode, MediaItem } from '@/types/amane';

const SORT_OPTIONS = [
  { key: 'recent', label: '最近更新' },
  { key: 'release', label: '发行日期' },
  { key: 'score', label: '评分最高' },
  { key: 'cast_age', label: '出演年龄' },
  { key: 'random', label: '随机漫游' },
];

const MARK_OPTIONS = ['中字', '无码', '破解', '流出'];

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

export const LibraryPage: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { savedViews, addSavedView, openQuickLook, pushToast, cloudPrefs } = useApp();
  const navState = (location.state as { returnTo?: string; returnLabel?: string } | null) || null;

  const [q, setQ] = useState(() => searchParams.get('q') || '');
  const [libraryIds, setLibraryIds] = useState<number[]>(() => {
    const lib = searchParams.get('lib');
    return lib ? [Number(lib)].filter(Boolean) : [];
  });
  const [collectionId, setCollectionId] = useState<number>(() => Number(searchParams.get('collection') || 0));
  const [facetKind, setFacetKind] = useState(() => searchParams.get('facetKind') || '');
  const [facetName, setFacetName] = useState(() => searchParams.get('facetName') || '');
  const [sort, setSort] = useState('recent');
  const [order, setOrder] = useState<'asc' | 'desc'>('desc');
  const [marks, setMarks] = useState<string[]>([]);
  const [minRating, setMinRating] = useState(0);
  const [watchState, setWatchState] = useState<'' | 'unwatched' | 'watched' | 'fav' | 'rated'>('');
  const [watchLaterOnly, setWatchLaterOnly] = useState(false);
  const [multiOnly, setMultiOnly] = useState(false);
  const [onlineOnly, setOnlineOnly] = useState(false);
  const [qmode, setQmode] = useState<'and' | 'or'>('and');
  const [yearFrom, setYearFrom] = useState(() => searchParams.get('yearFrom') || '');
  const [yearTo, setYearTo] = useState(() => searchParams.get('yearTo') || '');
  const [prefix, setPrefix] = useState(() => searchParams.get('prefix') || '');
  const [minScore, setMinScore] = useState(0);
  const [studio, setStudio] = useState('');
  const [series, setSeries] = useState('');
  const [director, setDirector] = useState('');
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
  const savePopoverRef = useRef<HTMLDivElement | null>(null);
  const [colorMood, setColorMood] = useState('');
  const [layout, setLayout] = useState<LayoutMode>('grid');

  // 点击外部或按 Escape 自动收起「保存当前筛选」浮层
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

  // 应用 URL 参数 (?sv= / ?lib= / ?q= / ?collection= / ?facetKind=&facetName=)
  useEffect(() => {
    const svId = searchParams.get('sv');
    if (svId) {
      const sv = savedViews.find((x) => x.id === svId);
      if (sv) {
        setLibraryIds(sv.libraryIds || []);
        setSort(sv.sort || 'recent');
        setOrder(sv.order || 'desc');
        setMarks(sv.marks || []);
        setMinRating(sv.minRating || 0);
        setColorMood(sv.colorMood || '');
        setQ(sv.q || '');
        setCollectionId(sv.collectionId || 0);
        setFacetKind(sv.facetKind || '');
        setFacetName(sv.facetName || '');
        setWatchState(sv.watchState || '');
        setWatchLaterOnly(Boolean(sv.watchLater));
        setMultiOnly(Boolean(sv.multiOnly));
        setOnlineOnly(Boolean(sv.onlineOnly));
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
      }
      return;
    }
    const lib = searchParams.get('lib');
    setLibraryIds(lib ? [Number(lib)].filter(Boolean) : []);
    const qs = searchParams.get('q');
    setQ(qs || '');
    const col = searchParams.get('collection');
    setCollectionId(col ? Number(col) || 0 : 0);
    const fk = searchParams.get('facetKind');
    const fn = searchParams.get('facetName');
    if (fk && fn) {
      setFacetKind(fk);
      setFacetName(fn);
    } else {
      setFacetKind('');
      setFacetName('');
    }
    setYearFrom(searchParams.get('yearFrom') || '');
    setYearTo(searchParams.get('yearTo') || '');
    setPrefix(searchParams.get('prefix') || '');
    const rawTag = searchParams.get('tag') || searchParams.get('tags') || '';
    setTagNames(rawTag ? rawTag.split(',').map((s) => s.trim()).filter(Boolean) : []);
  }, [searchParams, savedViews]);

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
    queryKey: ['client-config'],
    queryFn: fetchClientConfig,
  });

  const { data: hotTags = [] } = useQuery({
    queryKey: ['lib-hot-tags'],
    queryFn: () => fetchTopFacetSuggestions('tag', '', 14),
    enabled: showAdvanced,
    staleTime: 5 * 60 * 1000,
  });

  const activeSwatch = COLOR_MOOD_SWATCHES.find((s) => s.id === colorMood);
  const activeAge = AGE_BANDS.find((a) => a.key === ageBand);
  const effectiveQuery = useMemo(() => {
    if (q.trim()) return q.trim();
    if (activeSwatch) return activeSwatch.keywords[0];
    return '';
  }, [q, activeSwatch]);

  const advancedActiveCount = useMemo(() => {
    let n = 0;
    if (watchState) n += 1;
    if (watchLaterOnly) n += 1;
    if (multiOnly) n += 1;
    if (onlineOnly) n += 1;
    if (qmode === 'or') n += 1;
    if (yearFrom.trim() || yearTo.trim()) n += 1;
    if (prefix.trim()) n += 1;
    if (minScore > 0) n += 1;
    if (studio.trim()) n += 1;
    if (series.trim()) n += 1;
    if (director.trim()) n += 1;
    if (tagNames.length > 0) n += tagNames.length;
    if (ageBand) n += 1;
    if (femaleN.length > 0 || femaleMin > 0) n += 1;
    if (maleN.length > 0 || maleMin > 0) n += 1;
    return n;
  }, [
    watchState,
    watchLaterOnly,
    multiOnly,
    onlineOnly,
    qmode,
    yearFrom,
    yearTo,
    prefix,
    minScore,
    studio,
    series,
    director,
    tagNames,
    ageBand,
    femaleN,
    femaleMin,
    maleN,
    maleMin,
  ]);

  const {
    data,
    isLoading,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
  } = useInfiniteQuery({
    queryKey: [
      'browse',
      {
        effectiveQuery,
        qmode,
        sort,
        order,
        libraryIds,
        marks,
        minRating,
        minScore,
        watchState,
        watchLaterOnly,
        multiOnly,
        onlineOnly,
        yearFrom,
        yearTo,
        prefix,
        studio,
        series,
        director,
        tagNames,
        ageBand,
        femaleN,
        femaleMin,
        maleN,
        maleMin,
        collectionId,
        facetKind,
        facetName,
      },
    ],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchBrowse({
        limit: 48,
        offset: pageParam,
        q: effectiveQuery,
        qmode,
        sort,
        order,
        libraryIds,
        marks,
        minRating,
        minScore: minScore > 0 ? minScore : undefined,
        state: watchState || undefined,
        watchLater: watchLaterOnly || undefined,
        multiVersion: multiOnly || undefined,
        onlineOnly: onlineOnly || undefined,
        yearFrom: yearFrom.trim() || undefined,
        yearTo: yearTo.trim() || undefined,
        prefix: prefix.trim() || undefined,
        studio: studio.trim() || undefined,
        series: series.trim() || undefined,
        director: director.trim() || undefined,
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
      }),
    getNextPageParam: (lastPage) => {
      const next = (lastPage.offset || 0) + (lastPage.items?.length || 0);
      return next < (lastPage.total || 0) ? next : undefined;
    },
  });

  const items: MediaItem[] = useMemo(
    () => data?.pages.flatMap((p) => p.items || []) ?? [],
    [data],
  );
  const total = data?.pages?.[0]?.total ?? items.length;

  // TanStack Virtual 万级列表窗口行虚拟化（联动云端 grid_columns 列数偏好）
  const cols = useGridCols(layout, Number(cloudPrefs.grid_columns || 4));
  const rowCount = layout === 'masonry' ? 0 : Math.ceil(items.length / Math.max(1, cols));
  const listContainerRef = useRef<HTMLDivElement | null>(null);

  const rowVirtualizer = useWindowVirtualizer({
    count: rowCount,
    estimateSize: () => (layout === 'list' ? 84 : layout === 'justified' ? 245 : 330),
    overscan: 4,
    scrollMargin: listContainerRef.current?.offsetTop ?? 0,
  });

  // 滚到底部自动续页
  const virtualItems = rowVirtualizer.getVirtualItems();
  useEffect(() => {
    if (layout === 'masonry' || !hasNextPage || isFetchingNextPage || virtualItems.length === 0) return;
    const last = virtualItems[virtualItems.length - 1];
    if (last && last.index >= rowCount - 2) {
      void fetchNextPage();
    }
  }, [virtualItems, rowCount, layout, hasNextPage, isFetchingNextPage, fetchNextPage]);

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

  const currentFilterSummary = useMemo(() => {
    const parts: string[] = [];
    if (q.trim()) parts.push(`关键词「${q.trim()}」`);
    if (facetName) parts.push(facetName);
    if (marks.length > 0) parts.push(marks.join('+'));
    if (minRating > 0) parts.push(`≥${minRating}星`);
    if (watchState) {
      const ws = WATCH_STATES.find((x) => x.key === watchState);
      if (ws) parts.push(ws.label);
    }
    if (watchLaterOnly) parts.push('稍后再看');
    if (yearFrom || yearTo) parts.push(`${yearFrom || '…'}–${yearTo || '今'}年`);
    if (prefix.trim()) parts.push(`${prefix.trim().toUpperCase()}前缀`);
    if (studio.trim()) parts.push(studio.trim());
    if (tagNames.length > 0) parts.push(tagNames.join('+'));
    if (activeSwatch) parts.push(activeSwatch.label);
    return parts;
  }, [q, facetName, marks, minRating, watchState, watchLaterOnly, yearFrom, yearTo, prefix, studio, tagNames, activeSwatch]);

  const openSaveFilterPopover = () => {
    if (!savePopoverOpen) {
      const suggested =
        currentFilterSummary.slice(0, 2).join(' · ') ||
        (sort === 'score' ? '高分精选' : '我的常用筛选');
      setSaveName(suggested);
    }
    setSavePopoverOpen((v) => !v);
  };

  const confirmSaveView = () => {
    const finalName = saveName.trim();
    if (!finalName) {
      pushToast('请先给这组筛选起个名字', 'danger');
      return;
    }
    addSavedView({
      name: finalName,
      libraryIds,
      sort,
      order,
      marks,
      minRating,
      colorMood,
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
    });
    setSavePopoverOpen(false);
    pushToast(`已保存「${finalName}」到左侧「常用筛选」`, 'accent');
  };

  const resetAdvancedOnly = () => {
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
  };

  const handleQuickFav = async (item: MediaItem) => {
    const next = !item.favorite;
    await toggleFavorite(item.id, next);
    pushToast(`${item.number} ${next ? '已加入收藏 ♥' : '已取消收藏'}`, 'accent');
    void qc.invalidateQueries({ queryKey: ['browse'] });
  };

  const resetAll = () => {
    setQ('');
    setLibraryIds([]);
    setMarks([]);
    setMinRating(0);
    resetAdvancedOnly();
    setColorMood('');
    setCollectionId(0);
    setFacetKind('');
    setFacetName('');
    setSearchParams({});
  };

  return (
    <div className="space-y-6">
      <AmbientBackdrop dominant={activeSwatch?.hex} />

      {/* 顶部控制条 */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            {navState?.returnTo && navState?.returnLabel ? (
              <GlassCapsule
                size="sm"
                active
                onClick={() => navigate(navState.returnTo!)}
                title="一步返回来源页面 (Alt+←)"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                <span>{navState.returnLabel}</span>
              </GlassCapsule>
            ) : null}
            <h1 className="text-2xl font-bold text-white tracking-tight">
              {facetName ? `${facetName}` : collectionId > 0 ? `清单 #${collectionId}` : '媒体库'}
            </h1>
            <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
              {total} 部
            </span>
            {facetName ? (
              <GlassCapsule size="sm" onClick={() => { setFacetKind(''); setFacetName(''); setSearchParams({}); }}>
                清除{facetKind === 'actor' ? '演员' : '分类'}筛选 <X className="w-3 h-3" />
              </GlassCapsule>
            ) : null}
            {yearFrom || yearTo ? (
              <GlassCapsule
                size="sm"
                active
                onClick={() => {
                  setYearFrom('');
                  setYearTo('');
                }}
              >
                {yearFrom && yearFrom === yearTo ? `${yearFrom} 年` : `${yearFrom || '…'}–${yearTo || '今'} 年`}
                <X className="w-3 h-3" />
              </GlassCapsule>
            ) : null}
            {tagNames.map((tn) => (
              <GlassCapsule
                key={`title-tag-${tn}`}
                size="sm"
                active
                onClick={() => setTagNames((prev) => prev.filter((x) => x !== tn))}
              >
                标签：{tn} <X className="w-3 h-3" />
              </GlassCapsule>
            ))}
            {collectionId > 0 ? (
              <GlassCapsule size="sm" onClick={() => { setCollectionId(0); setSearchParams({}); }}>
                退出清单视图 <X className="w-3 h-3" />
              </GlassCapsule>
            ) : null}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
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
              title="标准海报墙 (Alt+3 · 虚拟滚动)"
              onClick={() => setLayout('grid')}
            >
              <Grid2x2 className="w-4 h-4" />
            </GlassIconButton>
            <GlassIconButton
              className="!w-8 !h-8 !rounded-xl"
              edgeLight={false}
              active={layout === 'list'}
              title="高密度列表 (Alt+4 · 虚拟滚动)"
              onClick={() => setLayout('list')}
            >
              <List className="w-4 h-4" />
            </GlassIconButton>
          </div>

          <GlassCapsule
            size="sm"
            active={showAdvanced || advancedActiveCount > 0}
            onClick={() => setShowAdvanced((v) => !v)}
            title="展开更多筛选条件（年份、观看状态、标签叠加、阵容人数、片商系列等）"
          >
            <SlidersHorizontal className="w-3.5 h-3.5" />
            <span>更多筛选</span>
            {advancedActiveCount > 0 ? (
              <span className="ml-0.5 px-1.5 py-0.2 rounded-full text-[10px] font-bold bg-[var(--accent)] text-[var(--on-accent)] tabular-nums">
                {advancedActiveCount}
              </span>
            ) : null}
          </GlassCapsule>

          <div ref={savePopoverRef} className="relative">
            <GlassCapsule
              size="sm"
              edgeLight
              active={savePopoverOpen}
              onClick={openSaveFilterPopover}
              title="将当前筛选条件保存到左侧「常用筛选」，下次一键打开"
            >
              <BookmarkPlus className="w-3.5 h-3.5 text-[var(--ink)]" /> 保存当前筛选
            </GlassCapsule>

            {savePopoverOpen ? (
              <div className="absolute right-0 mt-2 w-80 p-4 rounded-2xl bg-[#161116]/96 backdrop-blur-2xl border border-[var(--stroke-hi)] edge-light z-50 space-y-3 shadow-2xl">
                <div>
                  <div className="text-xs font-semibold text-white">保存到左侧「常用筛选」</div>
                  <div className="text-[11px] text-[var(--text-dim)] mt-0.5">
                    把当前这套筛选条件存成快捷入口，以后随时一键切回。
                  </div>
                </div>
                {currentFilterSummary.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {currentFilterSummary.slice(0, 6).map((tag) => (
                      <span
                        key={tag}
                        className="px-2 py-0.5 rounded-full text-[10px] bg-white/[0.08] text-[var(--ink)] border border-[var(--stroke)]"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                ) : (
                  <div className="text-[11px] text-[var(--text-faint)]">
                    当前为默认排序视图（也可以先选几个筛选条件再保存）
                  </div>
                )}
                <div className="flex items-center gap-2">
                  <input
                    autoFocus
                    value={saveName}
                    onChange={(e) => setSaveName(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') confirmSaveView();
                    }}
                    placeholder="起个好记的名字，如：未看中字高分"
                    className="flex-1 min-w-0 px-3 py-1.5 rounded-xl bg-white/[0.07] border border-[var(--stroke-hi)] text-xs text-white focus:outline-none focus:border-[var(--accent)]"
                  />
                  <PrimaryCta size="sm" onClick={confirmSaveView}>
                    保存
                  </PrimaryCta>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </div>

      {/* 多维筛选面板 */}
      <div className="glass-card p-4 space-y-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[200px] max-w-sm">
            <Filter className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="列表内过滤关键词（自然语言找片请用顶栏）…"
              className="w-full pl-9 pr-8 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
            />
            {q ? (
              <button
                type="button"
                onClick={() => setQ('')}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            ) : null}
          </div>

          {(cfg?.libraries ?? []).map((lib) => (
            <GlassCapsule
              key={lib.id}
              size="sm"
              active={libraryIds.includes(lib.id)}
              onClick={() => toggleLibrary(lib.id)}
            >
              {lib.name}
            </GlassCapsule>
          ))}

          <div className="h-4 w-px bg-[var(--stroke)] mx-1 hidden sm:block" />
          {MARK_OPTIONS.map((mk) => (
            <GlassCapsule
              key={mk}
              size="sm"
              active={marks.includes(mk)}
              onClick={() => toggleMark(mk)}
            >
              {mk}
            </GlassCapsule>
          ))}

          <GlassCapsule
            size="sm"
            active={minRating >= 4}
            onClick={() => setMinRating((v) => (v === 0 ? 4 : v === 4 ? 5 : 0))}
          >
            <Star className="w-3 h-3 text-[var(--gold)] fill-current" />
            {minRating === 0 ? '评分' : minRating === 4 ? '≥ 4 星' : '仅 5 星'}
          </GlassCapsule>

          <div className="ml-auto flex flex-wrap items-center gap-1.5">
            {SORT_OPTIONS.map((s) => (
              <GlassCapsule
                key={s.key}
                size="sm"
                dim
                active={sort === s.key}
                onClick={() => setSort(s.key)}
              >
                {s.label}
              </GlassCapsule>
            ))}
            <GlassIconButton
              className="!w-8 !h-8 !rounded-full"
              edgeLight={false}
              title={`切换升降序（当前 ${order === 'desc' ? '降序' : '升序'}）`}
              onClick={() => setOrder((o) => (o === 'desc' ? 'asc' : 'desc'))}
            >
              <ArrowDownUp className="w-3.5 h-3.5" />
            </GlassIconButton>
          </div>
        </div>

        {/* 多维更多筛选抽屉（观看状态 / 发行年份 / 评分与前缀 / 阵容与年龄 / 归属与标签叠加） */}
        {showAdvanced ? (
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
                <GlassCapsule size="sm" active={multiOnly} onClick={() => setMultiOnly((v) => !v)}>
                  仅多版本
                </GlassCapsule>
                <GlassCapsule size="sm" active={onlineOnly} onClick={() => setOnlineOnly((v) => !v)}>
                  仅在线可播
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={qmode === 'or'}
                  onClick={() => setQmode((m) => (m === 'and' ? 'or' : 'and'))}
                  title="搜索多个关键词时，切换「全部同时满足」或「命中任一即可」"
                >
                  多词：{qmode === 'or' ? '任一满足 (OR)' : '全部满足 (AND)'}
                </GlassCapsule>
              </div>
            </div>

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

            {/* 第 4 行：片商 / 系列 / 导演精准筛选 + 热门标签叠加 */}
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[var(--text-faint)] shrink-0">精准归属：</span>
              <input
                value={studio}
                onChange={(e) => setStudio(e.target.value)}
                placeholder="片商（精确名，如 S1）"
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
              <div className="flex flex-wrap items-center gap-1.5">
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
                onClick={() => navigate('/advanced-filter')}
                className="text-[var(--ink)] hover:underline cursor-pointer"
              >
                需要指定多位演员找共演？前往「高级筛选」→
              </button>
            </div>
          </div>
        ) : null}

        {/* Eagle OKLCH 色彩情绪筛选条 */}
        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--stroke)]">
          <span className="text-[11px] text-[var(--text-faint)] inline-flex items-center gap-1 mr-1">
            <Sparkles className="w-3 h-3 text-[var(--ink)]" /> 色彩情绪筛选：
          </span>
          {COLOR_MOOD_SWATCHES.map((sw) => {
            const active = colorMood === sw.id;
            return (
              <button
                key={sw.id}
                type="button"
                onClick={() => setColorMood(active ? '' : sw.id)}
                className={[
                  'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] transition-all cursor-pointer',
                  active
                    ? 'bg-white/15 text-white border border-white/45 shadow-md'
                    : 'bg-white/[0.04] text-[var(--text-dim)] hover:text-white border border-transparent',
                ].join(' ')}
              >
                <span className="w-3 h-3 rounded-full border border-white/30" style={{ backgroundColor: sw.hex }} />
                {sw.label}
              </button>
            );
          })}
          {(colorMood || marks.length > 0 || libraryIds.length > 0 || minRating > 0 || femaleN.length > 0 || ageBand) ? (
            <button
              type="button"
              onClick={resetAll}
              className="text-[11px] text-[var(--ink)] hover:underline ml-auto cursor-pointer"
            >
              重置全部筛选
            </button>
          ) : null}
        </div>
      </div>

      {/* 影片内容区：TanStack Virtual 虚拟化网格/行/列表 + Masonry 瀑布流 */}
      <div ref={listContainerRef}>
        {isLoading ? (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
            {Array.from({ length: 12 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-[116/164]" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <EmptyGlassState
            title="当前筛选条件下没有命中影片"
            desc="试试放宽片库范围、清除色彩情绪卡或重置筛选"
            action={<GlassCapsule onClick={resetAll}>重置全部筛选</GlassCapsule>}
          />
        ) : layout === 'masonry' ? (
          <div className="columns-2 sm:columns-3 md:columns-4 lg:columns-5 gap-4 space-y-4">
            {items.map((item, idx) => (
              <div key={item.id} className="break-inside-avoid">
                <PosterCard
                  item={item}
                  list={items}
                  variant={idx % 3 === 0 ? 'landscape' : 'poster'}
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
                    rowSlice.map((item) => (
                      <div
                        key={item.id}
                        onClick={() => navigate(`/item/${item.id}`)}
                        className="glass-card px-4 py-3 flex items-center gap-4 hover:bg-white/[0.04] cursor-pointer transition-colors"
                      >
                        <img
                          src={transport.resolveMediaUrl(item.fanart || item.poster)}
                          alt={item.number}
                          className="w-24 aspect-video rounded-lg object-cover shrink-0 bg-black/50"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="text-xs font-bold text-[var(--ink)] tabular-nums">{item.number}</span>
                            {(item.marks || []).map((mk) => (
                              <span key={mk} className="px-1.5 py-0.5 rounded text-[10px] bg-white/10 text-white/90">
                                {mk}
                              </span>
                            ))}
                          </div>
                          <div className="text-sm font-medium text-white truncate mt-0.5">{item.title}</div>
                          <div className="text-xs text-[var(--text-dim)] truncate">
                            {(item.actors || []).join(' · ')} {item.studio ? `· ${item.studio}` : ''}
                          </div>
                        </div>
                        <div className="hidden md:flex items-center gap-3 text-xs text-[var(--text-dim)] tabular-nums shrink-0">
                          <span>{item.release || '—'}</span>
                          {item.score ? <span className="text-[var(--gold)]">★ {item.score.toFixed(1)}</span> : null}
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <GlassIconButton
                            className="!w-8 !h-8"
                            title="QuickLook"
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
                              navigate(`/play/${item.id}`);
                            }}
                          >
                            <Play className="w-3.5 h-3.5 fill-current" />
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
                        <PosterCard
                          key={item.id}
                          item={item}
                          list={items}
                          variant={layout === 'justified' ? 'landscape' : 'poster'}
                          onQuickFav={handleQuickFav}
                        />
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 手动加载更多兜底（瀑布流或自动加载后） */}
      {hasNextPage ? (
        <div className="flex justify-center pt-4">
          <GlassCapsule size="lg" edgeLight onClick={() => void fetchNextPage()} disabled={isFetchingNextPage}>
            {isFetchingNextPage ? '加载中…' : `加载更多（已加载 ${items.length} / ${total}）`}
          </GlassCapsule>
        </div>
      ) : null}
    </div>
  );
};
