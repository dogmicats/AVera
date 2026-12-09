import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useWindowVirtualizer } from '@tanstack/react-virtual';
import {
  ArrowDownUp,
  BookmarkPlus,
  Columns3,
  Eye,
  Grid2x2,
  LayoutGrid,
  List,
  Play,
  Search,
  SlidersHorizontal,
  Sparkles,
  Star,
  Users,
  X,
} from 'lucide-react';
import { COLOR_MOOD_SWATCHES } from '@/design/palettes';
import { transport } from '@/adapters/transport';
import { fetchBrowse, fetchCastFind, fetchClientConfig, toggleFavorite } from '@/api/client';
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
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { savedViews, addSavedView, openQuickLook, pushToast, cloudPrefs } = useApp();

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
  const [multiOnly, setMultiOnly] = useState(false);
  const [ageBand, setAgeBand] = useState('');
  const [femaleN, setFemaleN] = useState<number[]>([]);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [colorMood, setColorMood] = useState('');
  const [layout, setLayout] = useState<LayoutMode>('grid');

  // 应用 URL 参数 (?sv= / ?lib= / ?q= / ?collection= / ?facetKind=&facetName=)
  useEffect(() => {
    const svId = searchParams.get('sv');
    if (svId) {
      const sv = savedViews.find((x) => x.id === svId);
      if (sv) {
        setLibraryIds(sv.libraryIds);
        setSort(sv.sort);
        setOrder(sv.order);
        setMarks(sv.marks);
        setMinRating(sv.minRating);
        setColorMood(sv.colorMood);
        setQ(sv.q);
        setCollectionId(sv.collectionId || 0);
        setFacetKind(sv.facetKind || '');
        setFacetName(sv.facetName || '');
      }
      return;
    }
    const lib = searchParams.get('lib');
    if (lib) setLibraryIds([Number(lib)].filter(Boolean));
    const qs = searchParams.get('q');
    if (qs !== null) setQ(qs);
    const col = searchParams.get('collection');
    if (col) setCollectionId(Number(col) || 0);
    const fk = searchParams.get('facetKind');
    const fn = searchParams.get('facetName');
    if (fk && fn) {
      setFacetKind(fk);
      setFacetName(fn);
    }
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

  const activeSwatch = COLOR_MOOD_SWATCHES.find((s) => s.id === colorMood);
  const activeAge = AGE_BANDS.find((a) => a.key === ageBand);
  const effectiveQuery = useMemo(() => {
    if (q.trim()) return q.trim();
    if (activeSwatch) return activeSwatch.keywords[0];
    return '';
  }, [q, activeSwatch]);

  const usingCastFind = femaleN.length > 0;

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
        usingCastFind,
        femaleN,
        effectiveQuery,
        sort,
        order,
        libraryIds,
        marks,
        minRating,
        multiOnly,
        ageBand,
        collectionId,
        facetKind,
        facetName,
      },
    ],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => {
      if (usingCastFind) {
        return fetchCastFind({ femaleN, limit: 48, offset: pageParam });
      }
      return fetchBrowse({
        limit: 48,
        offset: pageParam,
        q: effectiveQuery,
        sort,
        order,
        libraryIds,
        marks,
        minRating,
        multiVersion: multiOnly,
        collectionId: collectionId > 0 ? collectionId : undefined,
        facetKind: facetKind || undefined,
        facetName: facetName || undefined,
        castAgeMin: activeAge?.min,
        castAgeMax: activeAge?.max,
        castAgeGender: activeAge?.min ? 'female' : undefined,
      });
    },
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
  const toggleFemaleCount = (n: number) =>
    setFemaleN((prev) => (prev.includes(n) ? prev.filter((x) => x !== n) : [...prev, n]));

  const handleSaveView = () => {
    const label =
      window.prompt(
        '给当前筛选组合起一个快捷视图名称（将固定到左侧导轨）：',
        facetName || q || activeSwatch?.label || marks.join('+') || '我的常用筛选',
      ) || '';
    if (!label.trim()) return;
    addSavedView({
      name: label.trim(),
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
    });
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
    setMultiOnly(false);
    setAgeBand('');
    setFemaleN([]);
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
            <h1 className="text-2xl font-bold text-white tracking-tight">
              {facetName ? `${facetName}` : collectionId > 0 ? `清单 #${collectionId}` : '媒体库'}
            </h1>
            <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
              {total} 部
            </span>
            {facetName ? (
              <GlassCapsule size="sm" onClick={() => { setFacetKind(''); setFacetName(''); setSearchParams({}); }}>
                清除分类筛选 <X className="w-3 h-3" />
              </GlassCapsule>
            ) : null}
            {collectionId > 0 ? (
              <GlassCapsule size="sm" onClick={() => { setCollectionId(0); setSearchParams({}); }}>
                退出清单视图 <X className="w-3 h-3" />
              </GlassCapsule>
            ) : null}
          </div>
          <p className="text-xs text-[var(--text-faint)] mt-0.5">
            悬停海报 300ms 雪碧图/关键帧擦洗 · Space 预览 · F 收藏 · L 稍后再看 · 1–5 评分 · T 归类
          </p>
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
            active={showAdvanced || femaleN.length > 0 || Boolean(ageBand) || multiOnly}
            onClick={() => setShowAdvanced((v) => !v)}
          >
            <SlidersHorizontal className="w-3.5 h-3.5" /> 进阶甄选
          </GlassCapsule>

          <GlassCapsule size="sm" edgeLight onClick={handleSaveView}>
            <BookmarkPlus className="w-3.5 h-3.5 text-[var(--ink)]" /> 固定视图
          </GlassCapsule>
        </div>
      </div>

      {/* 多维筛选面板 */}
      <div className="glass-card p-4 space-y-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[200px] max-w-sm">
            <Search className="w-4 h-4 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="筛选番号 / 标题 / 演员 / 标签…"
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

        {/* 进阶甄选抽屉：出演年龄段 + 女优人数找共演 + 仅多版本 */}
        {showAdvanced ? (
          <div className="pt-3 border-t border-[var(--stroke)] flex flex-wrap items-center gap-3 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[var(--text-faint)]">出演年龄：</span>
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

            <div className="h-4 w-px bg-[var(--stroke)] hidden md:block" />

            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[var(--text-faint)] inline-flex items-center gap-1">
                <Users className="w-3.5 h-3.5 text-[var(--ink)]" /> 找共演人数：
              </span>
              {[1, 2, 3, 4].map((n) => (
                <GlassCapsule
                  key={n}
                  size="sm"
                  active={femaleN.includes(n)}
                  onClick={() => toggleFemaleCount(n)}
                >
                  {n === 4 ? '4+ 女' : `${n} 女`}
                </GlassCapsule>
              ))}
            </div>

            <GlassCapsule size="sm" active={multiOnly} onClick={() => setMultiOnly((v) => !v)}>
              仅多版本
            </GlassCapsule>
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
