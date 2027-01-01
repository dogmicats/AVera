import { MyMemories, useMemoryAccess, useReplayMoment } from '@/components/PersonalMemory';
import { MemoryImage } from '@/components/MemoryImage';
import React, { useState } from 'react';
import { Navigate, useLocation, useNavigate, useNavigationType, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query';
import {
  BarChart3,
  Cast,
  Edit3,
  Flame,
  FolderHeart,
  Heart,
  History,
  Image as ImageIcon,
  Info,
  MessageSquare,
  Play,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Trophy,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatMs, formatTime } from '@/adapters/player';
import {
  clearHistory,
  createCollection,
  deleteCollection,
  deleteHistoryItem,
  deleteItemComment,
  fetchActors,
  fetchBrowse,
  fetchCollections,
  fetchFacets,
  fetchMinePage,
  fetchHighlightPicks,
  fetchStatsCalendar,
  fetchStatsOverview,
  fetchTaste,
  renameCollection,
  setDailyPreset,
} from '@/api/client';
import {
  createMomentPlaylist,
  createSmartCollection,
  deleteMomentPlaylist,
  deleteMomentPlaylistItem,
  deleteSmartCollection,
  fetchAllAnnotations,
  fetchCastTokens,
  fetchLikedStills,
  fetchMomentPlaylists,
  fetchMyComments,
  fetchSmartCollectionItems,
  fetchSmartCollections,
  previewSmartCollection,
  updateSmartCollection,
  fetchUpdateManifest,
  revokeCastToken,
} from '@/api/averaV1';
import type { MediaItem, StatsOverview } from '@/types/amane';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import { AppearancePrefsPanel } from '@/components/settings/AppearancePrefsPanel';
import { AccountSelfServicePanel } from '@/components/settings/AccountSelfServicePanel';
import { StatsAndReportView } from '@/components/mine/StatsAndReportView';
import { TierListView } from '@/components/mine/TierListView';
import { getServerPathCopy, useServerEnvironment } from '@/components/admin/ServerPathGuide';
import { useScopedShortLikes } from '@/state/shortLikes';

const pillars = [
  ['favorites', '收藏', Heart],
  ['collections', '片单', FolderHeart],
  ['footprint', '足迹', History],
  ['stats', '统计', BarChart3],
  ['tier', '天梯榜', Trophy],
] as const;

const favoriteTabs = [
  ['movies', '影片'], ['stills', '剧照'], ['actors', '演员'],
  ['tag', '标签'], ['series', '系列'], ['director', '导演'],
] as const;
const assetTabs = [
  ['picks', '高光截帧'], ['annotations', '时间轴批注'], ['shorts', '赞过的刷一刷'], ['comments', '我的影评'],
] as const;
const footprintTabs = [
  ['history', '观看记录'], ['ratings', '我的评分'], ['watch_later', '稍后再看'], ...assetTabs,
] as const;
const statsTabs = [['report', '观影统计'], ['taste', '口味画像']] as const;
const settingsTabs = [['layout', '外观'], ['account', '我的账号'], ['about', '关于']] as const;

type Pillar = typeof pillars[number][0];
type FavoriteTab = typeof favoriteTabs[number][0];
type AssetTab = typeof assetTabs[number][0];
export type PreferenceSub = typeof settingsTabs[number][0];
type Options<K extends string> = readonly (readonly [K, string])[];

function selected<K extends string>(options: Options<K>, value: string | null): K {
  return (options.find(([key]) => key === value) ?? options[0])[0];
}

export function normalizePreferenceSub(value: string | null | undefined): PreferenceSub {
  if (value === 'appearance') return 'layout';
  return selected(settingsTabs, value ?? null);
}

// 旧链接把二级入口放在 tab 中。直接从地址解析，前进、后退和刷新共用同一份状态。
function readMineRoute(params: URLSearchParams) {
  const tab = params.get('tab');
  const sub = params.get('sub');
  if (tab === 'assets' || (tab === 'footprint' && sub === 'assets')) {
    return { tab: 'footprint', sub: selected(assetTabs, params.get('asset')) } as const;
  }
  const footprint = footprintTabs.find(([key]) => key === tab);
  if (footprint || tab === 'footprint') {
    return { tab: 'footprint', sub: footprint?.[0] ?? selected(footprintTabs, sub) } as const;
  }
  if (tab === 'tier' || (tab === 'insights' && sub === 'tier')) return { tab: 'tier' } as const;
  if (tab === 'insights') {
    return { tab: 'stats', sub: sub === 'stats' || sub === 'report' ? 'report' : 'taste' } as const;
  }
  if (tab === 'taste') return { tab: 'stats', sub: 'taste' } as const;
  if (tab === 'stats') return { tab, sub: selected(statsTabs, sub) } as const;
  if (tab === 'collections') return { tab } as const;
  return { tab: 'favorites', sub: selected(favoriteTabs, sub) } as const;
}

function SubPills<K extends string>({ label, options, active, counts, onChange }: {
  label: string;
  options: Options<K>;
  active: K;
  counts?: Record<K, number | undefined>;
  onChange: (key: K) => void;
}) {
  return (
    <nav aria-label={label} className="flex flex-wrap gap-2">
      {options.map(([key, name]) => (
        <GlassCapsule
          key={key}
          size="sm"
          active={active === key}
          aria-pressed={active === key}
          onClick={() => onChange(key)}
        >
          {name}
          {counts && <span className="text-[var(--ink)] tabular-nums">{counts[key] ?? '—'}</span>}
        </GlassCapsule>
      ))}
    </nav>
  );
}

function useMinePages<T extends { id: number }>(
  key: readonly unknown[], size: number, load: (offset: number) => Promise<{ items: T[]; total: number }>,
  enabled = true,
) {
  const { authUser } = useApp();
  const query = useInfiniteQuery({
    queryKey: [key[0], 'pages', authUser?.id ?? authUser?.user_id, ...key.slice(1)],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => load(pageParam),
    getNextPageParam: (last, _pages, offset) => offset + size < last.total ? offset + size : undefined,
    enabled,
    retry: false,
  });
  const items = [...new Map(query.data?.pages.flatMap(page => page.items.map(item => [item.id, item] as const))).values()];
  const more = query.hasNextPage ? (
    <div className="flex items-center justify-center py-3 gap-2 text-xs">
      {query.isFetchNextPageError && <span role="alert">未能加载下一页</span>}
      <button type="button" className="px-4 py-2 rounded-full border border-[var(--stroke)] cursor-pointer"
        disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>
        {query.isFetchingNextPage ? '加载中…' : query.isFetchNextPageError ? '重试加载' : '加载更多'}
      </button>
    </div>
  ) : null;
  return { ...query, items, total: query.data?.pages[0]?.total, more };
}

function useHistoryPages(order: 'recent' | 'plays', term = '', unfinished = false) {
  return useMinePages(['history', order, term, unfinished], 120,
    offset => fetchMinePage('history', offset, order, term, unfinished));
}

function queryNotice(query: UseQueryResult) {
  if (query.data !== undefined) return null;
  if (query.isError) {
    return (
      <div role="alert" className="flex items-center gap-3 text-xs text-[var(--text-dim)]">
        无法加载，请检查连接或账号权限
        <GlassCapsule size="sm" onClick={() => void query.refetch()}>重试</GlassCapsule>
      </div>
    );
  }
  if (query.isLoading || query.isPaused) {
    return <p role="status" className="text-sm text-[var(--text-dim)]">{query.isPaused ? '等待网络连接' : '加载中…'}</p>;
  }
  return null;
}

function PosterGrid({ items, title, desc }: { items: MediaItem[]; title: string; desc: string }) {
  const navigate = useNavigate();
  if (!items.length) {
    return (
      <EmptyGlassState
        title={title}
        desc={desc}
        action={<GlassCapsule onClick={() => navigate('/library')}>去片库</GlassCapsule>}
      />
    );
  }
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
      {items.map((item) => <PosterCard key={item.id} item={item} list={items} />)}
    </div>
  );
}

// 统计概览还会透传服务端的 hours、days，旧数据使用 total_hours、active_days。
function watchTotals(stats?: StatsOverview) {
  const seconds = stats?.total_seconds;
  const hours = stats?.total_hours ?? (stats && 'hours' in stats && typeof stats.hours === 'number'
    ? stats.hours
    : seconds != null ? seconds / 3600 : undefined);
  const days = stats?.active_days ?? (stats && 'days' in stats && typeof stats.days === 'number' ? stats.days : undefined);
  return { hours, days };
}

function MyRatings({ onOpenMemories }: { onOpenMemories: () => void }) {
  const limit = 48;
  const { enabled: canOpenMemories, scope: memoryScope } = useMemoryAccess();
  const { authUser, connected, bossMode } = useApp();
  const client = useQueryClient();
  const locationKey = useLocation().key;
  const navigation = useNavigationType();
  const [saved] = React.useState(() => navigation === 'POP' && canOpenMemories
    ? client.getQueryData<{ sort: string; page: number }>(['ratings-return', memoryScope, locationKey]) : undefined);
  const [sort, setSort] = React.useState(saved?.sort ?? 'rated_at');
  const [page, setPage] = React.useState(saved?.page ?? 0);
  React.useEffect(() => {
    client.removeQueries({ queryKey: ['ratings-return', memoryScope, locationKey], exact: true });
  }, [client, memoryScope, locationKey]);
  const [memoryNotice, setMemoryNotice] = React.useState('');
  React.useEffect(() => {
    setMemoryNotice('');
  }, [canOpenMemories, memoryScope]);
  const ratings = useQuery({
    queryKey: ['my-ratings', memoryScope, sort, page],
    queryFn: () => fetchBrowse({ minRating: 1, sort, order: 'desc', limit, offset: page * limit }),
    staleTime: 0,
  });
  const { total = 0, items = [] } = ratings.data ?? {};
  const handleOpenMemories = () => {
    // An isolated LAN can reach AVera while the browser reports no internet.
    if (!canOpenMemories) {
      const msg = transport.isDemoMode()
        ? '演示模式暂不支持搜索观影记录。'
        : bossMode
          ? '当前模式暂不可查看观影记录。'
          : authUser === null
            ? '请先登录后再搜索我的观影记录。'
            : !connected
              ? '当前处于离线或未连接状态，联网后可搜索我的观影记录。'
              : '当前暂无法查看观影记录，请稍后再试。';
      setMemoryNotice(msg);
      return;
    }
    setMemoryNotice('');
    client.setQueryData(['ratings-return', memoryScope, locationKey], { sort, page });
    onOpenMemories();
  };
  return (
    <section className="space-y-4" aria-label="我的评分记录">
      <div className="flex items-center gap-2 flex-wrap">
        {([['rated_at', '最近评分'], ['myrating', '高分在前']] as const).map(([key, label]) => (
          <GlassCapsule key={key} size="sm" active={key === sort} onClick={() => { setSort(key); setPage(0); }}>{label}</GlassCapsule>
        ))}
        <GlassCapsule size="sm" onClick={handleOpenMemories}>搜观影记录</GlassCapsule>
        {ratings.data && <span className="ml-auto text-xs text-[var(--text-dim)]">{total} 部</span>}
      </div>
      {memoryNotice && (
        <p role="status" className="text-xs text-[var(--text-dim)] break-words">
          {memoryNotice}
        </p>
      )}
      {queryNotice(ratings) ?? (items.length ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {items.map((item) => (
            <article key={item.id} className="min-w-0">
              <PosterCard item={item} list={items} />
              <div className="mt-2 text-xs flex flex-wrap items-center gap-x-2 text-[var(--text-dim)]">
                <span className="text-[var(--gold)]">★ {item.my_rating} / 5</span>
                {item.rated_at && <time dateTime={item.rated_at}>{new Date(item.rated_at).toLocaleDateString()}</time>}
              </div>
            </article>
          ))}
        </div>
      ) : <EmptyGlassState title={page ? '本页已没有评分' : '还没有评过分'} desc="在影片详情点亮星星，就能在这里按评分时间或分数回看。" />)}
      {(page > 0 || total > limit) && (
        <div className="flex justify-center gap-3">
          <GlassCapsule disabled={!page} onClick={() => setPage(page - 1)}>上一页</GlassCapsule>
          <GlassCapsule disabled={(page + 1) * limit >= total} onClick={() => setPage(page + 1)}>下一页</GlassCapsule>
        </div>
      )}
    </section>
  );
}

export const PersonalPreferences: React.FC<{
  active: PreferenceSub;
  onChange: (sub: PreferenceSub) => void;
  hideSubPills?: boolean;
}> = ({ active, onChange, hideSubPills = false }) => {
  const { authUser, connected, bossMode, transportCfg } = useApp();
  if (!connected || !authUser || bossMode) return null;
  const sessionKey = `${getAccountSessionKey(authUser, transportCfg)}|${transportCfg.serverBase}`;

  return (
    <div className="space-y-5">
      {!hideSubPills ? <SubPills label="个人偏好" options={settingsTabs} active={active} onChange={onChange} /> : null}
      {active === 'layout' && <AppearancePrefsPanel key={`layout:${sessionKey}`} />}
      {active === 'account' && <AccountSelfServicePanel key={`account:${sessionKey}`} />}
      {active === 'about' && <AboutVersion key={`about:${sessionKey}`} sessionKey={sessionKey} />}
    </div>
  );
};

export const PreferencesPage: React.FC = () => {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const { authUser, connected, bossMode, capabilities } = useApp();

  if (!connected || !authUser || bossMode) return null;

  const sub = normalizePreferenceSub(params.get('sub'));
  const isAdmin = authUser.role === 'admin' && (!capabilities || capabilities.role === 'admin');

  const handleSubChange = (next: PreferenceSub) => {
    const updated = new URLSearchParams(params);
    updated.set('sub', next);
    if (updated.toString() !== params.toString()) setParams(updated);
  };

  return (
    <div className="min-w-0 max-w-6xl mx-auto space-y-5">
      <AmbientBackdrop />
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold text-white tracking-tight">个人偏好</h1>
          <p className="text-xs text-[var(--text-faint)] mt-0.5">
            外观布局、账号安全与版本信息
          </p>
        </div>
        {isAdmin ? (
          <GlassCapsule size="sm" onClick={() => navigate('/admin')}>
            管理与设置
          </GlassCapsule>
        ) : null}
      </header>
      <PersonalPreferences active={sub} onChange={handleSubChange} />
    </div>
  );
};

export const MinePage: React.FC = () => {
  const [params] = useSearchParams();
  const { authUser, connected, capabilities } = useApp();
  const rawTab = params.get('tab');

  if (rawTab === 'settings' || rawTab === 'appearance') {
    if (!connected || !authUser) return null;
    const isAdmin = authUser.role === 'admin' && (!capabilities || capabilities.role === 'admin');
    const sub = rawTab === 'appearance' && !params.get('sub')
      ? 'layout'
      : normalizePreferenceSub(params.get('sub'));
    const target = isAdmin ? `/admin?tab=preferences&sub=${sub}` : `/preferences?sub=${sub}`;
    return <Navigate to={target} replace />;
  }

  return <MineContent />;
};

const MineContent: React.FC = () => {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const { authUser, connected, capabilities } = useApp();
  const name = authUser?.display_name || authUser?.username || '我的空间';
  const isAdmin = Boolean(
    connected && authUser?.role === 'admin' && (!capabilities || capabilities.role === 'admin'),
  );
  const route = readMineRoute(params);
  const pillarBar = React.useRef<HTMLDivElement>(null);
  React.useLayoutEffect(() => {
    const bar = pillarBar.current;
    const active = bar?.querySelector<HTMLButtonElement>('[aria-pressed="true"]');
    if (!bar || !active || bar.scrollWidth <= bar.clientWidth) return;
    bar.scrollLeft = active.offsetLeft - (bar.clientWidth - active.offsetWidth) / 2;
  }, [route.tab]);

  const [memoryFocusToken, setMemoryFocusToken] = useState(0);
  const clearMemoryFocus = React.useCallback(() => setMemoryFocusToken(0), []);
  const go = (tab: Pillar, sub?: string, focusMemories = false) => {
    if (focusMemories) setMemoryFocusToken((n) => n + 1);
    else setMemoryFocusToken(0);
    const next = new URLSearchParams(params);
    next.set('tab', tab);
    if (sub) next.set('sub', sub);
    else next.delete('sub');
    next.delete('asset');
    if (next.toString() !== params.toString()) setParams(next);
  };

  const favorites = useMinePages(['favorites'], 120, offset => fetchMinePage('favorites', offset));
  const watchLater = useMinePages(['watch-later'], 120, offset => fetchMinePage('watch_later', offset));
  const history = useHistoryPages('recent');
  const favoritesSettled = route.tab !== 'favorites' || route.sub !== 'movies' || favorites.isPaused || favorites.data !== undefined || favorites.isError;
  const { data: stats } = useQuery({ queryKey: ['stats-overview'], queryFn: fetchStatsOverview, enabled: favoritesSettled });
  const { data: calendar = [] } = useQuery({ queryKey: ['stats-calendar'], queryFn: fetchStatsCalendar, enabled: favoritesSettled });
  const favoriteCount = favorites.total;
  const { hours, days } = watchTotals(stats);
  const metrics = [
    { label: '收藏', value: favoriteCount, jump: () => go('favorites') },
    { label: '稍后再看', value: watchLater.total, jump: () => go('footprint', 'watch_later') },
    { label: '看过', value: history.total, jump: () => go('footprint', 'history') },
    { label: '累计', value: hours != null ? `${Number(hours.toFixed(1))}h` : undefined, jump: () => go('stats', 'report') },
  ];

  return (
    <div className="min-w-0 space-y-5">
      <AmbientBackdrop />
      <header className="glass-card p-4 sm:p-5 relative flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div className="flex items-center gap-3.5 min-w-0">
          <span
            aria-hidden="true"
            className="grid place-items-center size-11 sm:size-13 shrink-0 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-lg font-bold text-[var(--ink)] shadow-[0_0_24px_var(--soft)]"
          >
            {Array.from(name.trim())[0]?.toUpperCase()}
          </span>
          <div className="min-w-0">
            <h1 className="truncate text-lg font-bold tracking-tight" title={name}>{name}</h1>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 mt-1 text-xs text-[var(--text-dim)]">
              {metrics.map(({ label, value, jump }) => (
                <button
                  key={label}
                  type="button"
                  onClick={jump}
                  className="inline-flex items-baseline gap-1 hover:text-white transition-colors cursor-pointer whitespace-nowrap"
                >
                  <span>{label}</span>
                  <span className="font-semibold text-[var(--ink)] tabular-nums">{value ?? '—'}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
        {connected && authUser ? (
          <div className="flex items-center shrink-0 self-start sm:self-center">
            <GlassCapsule
              size="sm"
              onClick={() => navigate(isAdmin ? '/admin?tab=preferences' : '/preferences')}
            >
              <SlidersHorizontal className="size-3.5 text-[var(--ink)]" /> 个人偏好
            </GlassCapsule>
          </div>
        ) : null}
      </header>

      <nav aria-label="我的空间" className="glass-bar edge-light-subtle edge-light rounded-2xl w-fit max-w-full">
        <div ref={pillarBar} className="relative flex flex-nowrap gap-1 overflow-x-auto no-scrollbar rounded-2xl p-1">
          {pillars.map(([key, label, Icon]) => (
            <GlassCapsule
              key={key}
              active={route.tab === key}
              aria-pressed={route.tab === key}
              onClick={() => go(key)}
              className="shrink-0 whitespace-nowrap max-sm:px-2 max-sm:text-xs"
            >
              <Icon className="hidden sm:block size-4" /> {label}
            </GlassCapsule>
          ))}
        </div>
      </nav>

      {route.tab === 'favorites' && (
        <Favorites
          active={route.sub}
          onChange={(sub) => go('favorites', sub)}
          movies={favorites}
          count={favoriteCount}
          memoryFocusToken={memoryFocusToken}
          onMemoryFocusHandled={clearMemoryFocus}
        />
      )}
      {route.tab === 'collections' && <Collections />}
      {route.tab === 'footprint' && (
        <>
          <SubPills label="足迹" options={footprintTabs} active={route.sub} onChange={(sub) => go('footprint', sub)} />
          {route.sub === 'history' && <WatchHistoryView />}
          {route.sub === 'ratings' && <MyRatings onOpenMemories={() => go('favorites', undefined, true)} />}
          {route.sub === 'watch_later' && (queryNotice(watchLater) ?? (
            <><PosterGrid items={watchLater.items} title="还没有待看影片" desc="在今晚候选里点「留到以后」，下次还能回来继续看。" />{watchLater.more}</>
          ))}
          {route.sub !== 'history' && route.sub !== 'ratings' && route.sub !== 'watch_later' && <Assets active={route.sub} />}
        </>
      )}
      {route.tab === 'stats' && (
        <>
          <SubPills label="统计" options={statsTabs} active={route.sub} onChange={(sub) => go('stats', sub)} />
          {route.sub === 'taste' && <Taste />}
          {route.sub === 'report' && (
            <>
              <div className="flex flex-wrap gap-x-5 gap-y-2 text-sm text-[var(--text-dim)] tabular-nums">
                <span>片库 {stats?.library_items ?? '—'} 部</span>
                <span>看完 {stats?.finished ?? '—'} 部</span>
                <span>活跃 {days ?? '—'} 天</span>
              </div>
              <StatsAndReportView calendar={calendar} />
            </>
          )}
        </>
      )}
      {route.tab === 'tier' && <TierListView />}
    </div>
  );
};

function WatchHistoryView() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useApp();
  const [order, setOrder] = useState<'recent' | 'plays'>('recent');
  const [kw, setKw] = useState('');
  const [unfinishedOnly, setUnfinishedOnly] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState(false);
  const deletingRef = React.useRef(false);

  const [term, setTerm] = useState('');
  React.useEffect(() => {
    const timer = window.setTimeout(() => setTerm(kw.trim()), 200);
    return () => window.clearTimeout(timer);
  }, [kw]);
  const searching = term !== kw.trim();
  const q = useHistoryPages(order, term, unfinishedOnly);
  const isFinished = (m: { finished?: boolean | null; duration?: number | null; position?: number | null }) =>
    typeof m.finished === 'boolean' ? m.finished : Boolean(m.duration && m.duration > 0 && m.position != null && m.position / m.duration >= 0.95);

  const filtered = searching ? [] : q.items;
  React.useEffect(() => {
    if (!filtered.length) setConfirmClear(false);
  }, [filtered.length]);

  const runDelete = async (task: () => Promise<unknown>, toastMsg: string, keepConfirm?: boolean) => {
    if (deletingRef.current) return;
    deletingRef.current = true;
    setDeleting(true);
    if (!keepConfirm) setConfirmClear(false);
    setDeleteError(false);
    try {
      await task();
      pushToast(toastMsg, 'info');
      const statsKeys = [
        ['stats-overview'], ['stats-calendar'], ['v1-stats-visual'],
        ['v1-stats-satisfaction'], ['v1-stats-annual-hero'], ['v1-stats-dropcurve'],
      ] as const;
      qc.removeQueries({ queryKey: ['home'] });
      statsKeys.forEach((queryKey) => qc.removeQueries({ queryKey, type: 'inactive' }));
      void Promise.all([
        qc.invalidateQueries({ queryKey: ['history'] }),
        qc.invalidateQueries({ queryKey: ['home'] }),
        qc.invalidateQueries({ queryKey: ['item-detail'] }),
        qc.invalidateQueries({ queryKey: ['stats'] }),
        qc.invalidateQueries({ queryKey: ['mine-stats'] }),
        qc.invalidateQueries({ queryKey: ['user-stats'] }),
        ...statsKeys.map((queryKey) => qc.invalidateQueries({ queryKey })),
      ]);
    } catch {
      setDeleteError(true);
    } finally {
      setConfirmClear(false);
      deletingRef.current = false;
      setDeleting(false);
    }
  };



  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              maxLength={512} value={kw}
              onChange={(e) => { setKw(e.target.value); setConfirmClear(false); }}
              placeholder="搜番号、片名或演员…"
              className="pl-8 pr-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white w-48 focus:outline-none focus:border-[var(--ink)]"
            />
          </div>
          <GlassCapsule size="sm" active={order === 'recent'} onClick={() => { setOrder('recent'); setConfirmClear(false); }}>最近观看</GlassCapsule>
          <GlassCapsule size="sm" active={order === 'plays'} onClick={() => { setOrder('plays'); setConfirmClear(false); }}>看得最多</GlassCapsule>
          <GlassCapsule size="sm" active={unfinishedOnly} onClick={() => { setUnfinishedOnly((v) => !v); setConfirmClear(false); }}>仅未看完</GlassCapsule>
        </div>
        {filtered.length > 0 && !deleteError ? (
          <GlassCapsule
            size="sm"
            active={confirmClear}
            onClick={() => {
              if (deletingRef.current) return;
              if (!deleteError) setConfirmClear(true);
            }}
          >
            <Trash2 className="w-3.5 h-3.5" /> 清空全部观看记录
          </GlassCapsule>
        ) : null}
      </div>
      {confirmClear && filtered.length > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--danger)]/40 bg-white/[0.06] px-3 py-2 text-xs">
          <span className="text-[var(--text-dim)]">清空全部观看记录？也会清空当前筛选外的记录，无法恢复</span>
          <div className="flex items-center gap-2">
            <button type="button" disabled={deleting} onClick={() => setConfirmClear(false)} className="px-2.5 py-1 rounded-full border border-[var(--stroke)] text-[var(--text-dim)] hover:text-white cursor-pointer disabled:opacity-50">取消</button>
            <button type="button" disabled={deleting} onClick={() => { if (filtered.length > 0) void runDelete(() => clearHistory(), '已清空全部观影历史', true); }} className="px-2.5 py-1 rounded-full border border-[var(--danger)]/50 text-[var(--danger)] hover:bg-white/[0.06] cursor-pointer disabled:opacity-50">{deleting ? '清空中…' : '确认清空'}</button>
          </div>
        </div>
      ) : null}
      {deleteError ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--danger)]/40 bg-white/[0.06] px-3 py-2 text-xs">
          <span className="text-[var(--danger)]">未能移除，请刷新记录后重试</span>
          <button type="button" onClick={() => { setDeleteError(false); void qc.invalidateQueries({ queryKey: ['history'] }); }} className="px-2.5 py-1 rounded-full border border-[var(--stroke)] text-white hover:border-[var(--ink)] cursor-pointer">刷新记录</button>
        </div>
      ) : null}

      {searching ? <p role="status">正在搜索…</p> : queryNotice(q) ?? (filtered.length === 0 ? (
        term || unfinishedOnly ? <EmptyGlassState title="没有符合条件的观看记录" desc="换个关键词或取消筛选试试。" /> :
          <EmptyGlassState title="还没有观看记录" desc="播放影片后，可以在这里按进度续播或管理记录。" />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {filtered.map((m) => {
            const resumeMeta = m as MediaItem & {
              resume_file_key?: string | null;
              resume_status?: 'matched' | 'unassigned' | 'unmatched' | string | null;
              resume_label?: string | null;
            };
            const resumeKey = typeof resumeMeta.resume_file_key === 'string' ? resumeMeta.resume_file_key.trim() : '';
            const resumeUnconfirmed =
              !resumeKey &&
              (resumeMeta.resume_status === 'unassigned' || resumeMeta.resume_status === 'unmatched');
            const dur = m.duration || 0;
            const pos = m.position || 0;
            const posSec = Math.max(0, Math.floor(pos));
            const pct = dur > 0 ? Math.min(100, Math.floor(Math.max(0, pos) * 1000 / dur) / 10) : 0;
            const done = isFinished(m);
            const handleResume = () => {
              if (resumeKey) {
                navigate(`/play/${m.id}?t=${posSec}&key=${encodeURIComponent(resumeKey)}`);
                return;
              }
              if (resumeUnconfirmed) {
                pushToast('原观看版本未确认，请先在详情页选择片源', 'info');
                navigate(`/item/${m.id}`);
                return;
              }
              navigate(`/play/${m.id}?t=${posSec}`);
            };
            return (
              <div key={m.id} className="glass-card p-3 flex items-center gap-3 text-xs group">
                <button
                  type="button"
                  onClick={handleResume}
                  className="relative w-28 aspect-video rounded-xl overflow-hidden bg-black/50 shrink-0 cursor-pointer"
                >
                  {(m.fanart || m.poster) ? (
                    <img
                      src={transport.resolveMediaUrl(m.fanart || m.poster)}
                      alt={m.number}
                      className="w-full h-full object-cover object-[50%_20%]"
                    />
                  ) : null}
                  <div className="absolute inset-x-0 bottom-0 h-1 bg-white/15">
                    <div className="h-full bg-[var(--accent)]" style={{ width: `${pct}%` }} />
                  </div>
                </button>
                <div className="min-w-0 flex-1 space-y-1">
                  <button
                    type="button"
                    onClick={() => navigate(`/item/${m.id}`)}
                    className="block text-left font-semibold text-white hover:text-[var(--ink)] truncate w-full cursor-pointer"
                  >
                    <span className="font-mono text-[var(--ink)] mr-1.5">{m.number}</span>
                    {m.title}
                  </button>
                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)] tabular-nums">
                    {done ? (
                      <span className="text-emerald-300 font-medium">✓ 已看完 · {formatTime(pos)}{dur > 0 ? ` · ${pct}%` : ''}</span>
                    ) : (
                      <span>看到 {formatTime(pos)}{dur > 0 ? ` · ${pct}%` : ''}</span>
                    )}
                    {resumeMeta.resume_label ? (
                      <span className="truncate max-w-[12rem]">· {resumeMeta.resume_label}</span>
                    ) : resumeUnconfirmed ? (
                      <span className="text-[var(--gold)]">· 原版本未确认</span>
                    ) : null}
                    {(() => {
                      const playsCount = Number((m as MediaItem & { plays?: number }).plays || 0);
                      return playsCount > 1 ? <span>· 播过 {playsCount} 次</span> : null;
                    })()}
                    {m.my_rating ? <span className="text-[var(--gold)]">· ★{m.my_rating}</span> : null}
                  </div>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <GlassCapsule size="sm" onClick={handleResume}>
                    <Play className="w-3 h-3 fill-current" /> 续播
                  </GlassCapsule>
                  <button
                    type="button"
                    title="移除该条记录"
                    disabled={deleting || deleteError}
                    onClick={() => void runDelete(() => deleteHistoryItem(m.id), `已移除 ${m.number} 的观看记录`)}
                    className="p-1.5 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      ))}
      {!searching && q.more}
    </div>
  );
}

function facetUrl(kind: string, name: string) {
  return `/library?facetKind=${kind}&facetName=${encodeURIComponent(name)}`;
}

function useFavoriteFacets(kind: 'tag' | 'series' | 'director', enabled = true) {
  return useQuery({
    queryKey: ['fav-facets', kind],
    queryFn: () => fetchFacets(kind, '', { favorite: true, limit: 500 }),
    select: (items) => items.filter((item) => item.favorite ?? item.is_favorite),
    enabled,
  });
}

function Favorites({ active, onChange, movies, count, memoryFocusToken, onMemoryFocusHandled }: {
  active: FavoriteTab;
  onChange: (tab: FavoriteTab) => void;
  movies: ReturnType<typeof useMinePages<MediaItem>>;
  count?: number;
  memoryFocusToken?: number;
  onMemoryFocusHandled?: () => void;
}) {
  const navigate = useNavigate();
  const { openLightbox } = useApp();
  const secondaryReady = active !== 'movies' || movies.isPaused || movies.data !== undefined || movies.isError;
  const stills = useQuery({
    queryKey: ['v1-liked-stills'],
    queryFn: fetchLikedStills,
    enabled: !transport.isDemoMode() && secondaryReady,
  });
  const actors = useMinePages(['fav-actors'], 80, offset => fetchActors({ favorite: true, limit: 80, offset }), secondaryReady);
  const tag = useFavoriteFacets('tag', secondaryReady);
  const series = useFavoriteFacets('series', secondaryReady);
  const director = useFavoriteFacets('director', secondaryReady);
  const queries = { movies, stills, actors, tag, series, director };
  const facets = active === 'tag' || active === 'series' || active === 'director' ? queries[active].data : undefined;
  const counts = {
    movies: count,
    stills: stills.data?.length,
    actors: actors.total,
    tag: tag.data?.length,
    series: series.data?.length,
    director: director.data?.length,
  };
  const images = (stills.data ?? []).map((s) => ({
    url: String(s.url || ''),
    title: String(s.number || ''),
    subtitle: String(s.title || ''),
  }));

  return (
    <div className="space-y-4">
      <MyMemories autoFocusToken={memoryFocusToken} onAutoFocusHandled={onMemoryFocusHandled} />
      <SubPills label="收藏" options={favoriteTabs} active={active} onChange={onChange} counts={counts} />
      {queryNotice(queries[active]) ?? (
        active === 'movies' ? (
          <PosterGrid items={movies.items} title="还没有收藏影片" desc="在影片详情点爱心即可收藏。" />
        ) : active === 'stills' ? (
          images.length ? (
            <div className="columns-2 sm:columns-3 md:columns-4 gap-3">
              {images.map((image, idx) => (
                <button
                  type="button"
                  key={`${image.url}-${idx}`}
                  onClick={() => openLightbox(images, idx)}
                  className="glass-card block mb-3 w-full break-inside-avoid overflow-hidden cursor-zoom-in"
                >
                  <MemoryImage
                    url={image.url}
                    alt={image.title || image.subtitle || `剧照 ${idx + 1}`}
                    loading="lazy"
                    className="w-full block"
                  />
                </button>
              ))}
            </div>
          ) : <EmptyGlassState icon={<ImageIcon />} title="还没有收藏剧照" desc="打开剧照，点爱心收藏。" />
        ) : active === 'actors' ? (
          actors.items.length ? (
            <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 gap-4">
              {actors.items.map((a) => (
                <button
                  type="button"
                  key={a.id}
                  onClick={() => navigate(`/actors/${a.id}`)}
                  className="glass-card p-3 space-y-2 cursor-pointer"
                >
                  <span className="grid place-items-center aspect-square rounded-full overflow-hidden bg-[var(--soft)] border border-[var(--stroke)]">
                    {a.image || a.avatar ? (
                      <img src={transport.resolveMediaUrl(a.image || a.avatar)} alt="" loading="lazy" className="w-full h-full object-cover object-top" />
                    ) : <span className="text-xl text-[var(--ink)]">{Array.from(a.name)[0]}</span>}
                  </span>
                  <span className="block text-sm font-semibold truncate">{a.name}</span>
                </button>
              ))}
            </div>
          ) : <EmptyGlassState title="还没有收藏演员" desc="在演员页点爱心收藏。" />
        ) : facets?.length ? (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
            {facets.map((f) => (
              <button
                type="button"
                key={f.id}
                onClick={() => navigate(facetUrl(active, f.name))}
                className="glass-card p-4 flex items-center justify-between gap-2 cursor-pointer"
              >
                <span className="text-sm font-semibold truncate">{f.name}</span>
                <span className="shrink-0 text-xs text-[var(--ink)] tabular-nums">{f.count} 部</span>
              </button>
            ))}
          </div>
        ) : <EmptyGlassState title={`还没有收藏${favoriteTabs.find(([key]) => key === active)?.[1]}`} />
      )}
      {active === 'movies' ? movies.more : active === 'actors' ? actors.more : null}
    </div>
  );
}

const creators = [
  ['playlist', '新建片单', '片单'],
  ['moment', '新建片段精选', '片段精选'],
] as const;
type Creator = typeof creators[number][0];
const fieldClass = 'min-w-0 px-3 py-2 rounded-xl bg-[var(--soft)] border border-[var(--stroke)] focus:border-[var(--ink)]';
const cardGrid = 'grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3';

function cleanDisplayLabel(raw: unknown): string {
  const text = typeof raw === 'string' ? raw.trim() : '';
  if (!text) return '';
  const looksLikePath =
    /^(?:[A-Za-z]:[\\/]|\\\\|\/|~\/|\.\.?\/|file:\/\/)/i.test(text) ||
    text.includes('\\') ||
    (/(?:^|\S)\/\S/.test(text) && /\.(?:mp4|mkv|avi|wmv|mov|ts|m2ts|iso|rmvb|flv|webm|m4v|strm|mpg|mpeg)$/i.test(text));
  if (!looksLikePath) return text;
  const stripped = text.replace(/^file:\/\//i, '').replace(/[\\/]+$/, '');
  const parts = stripped.split(/[\\/]+/).filter(Boolean);
  const base = parts[parts.length - 1] || '';
  return /^[A-Za-z]:$/.test(base) ? '' : base;
}

function isQuickSaveMomentList(mp: { quick_save?: unknown }): boolean {
  return mp.quick_save === true || Number(mp.quick_save) === 1;
}

function Collections() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, authUser } = useApp();
  const owner = authUser?.local_scope ?? authUser?.user_id ?? authUser?.id;
  const [creator, setCreator] = useState<Creator | null>(null);
  const [names, setNames] = useState({ playlist: '', moment: '' });
  const [smartMinRating, setSmartMinRating] = useState(0);
  const [smartMark, setSmartMark] = useState('');
  const [editing, setEditing] = useState<number | null>(null);
  const [original, setOriginal] = useState<Record<string, unknown>>({});
  const [actor, setActor] = useState('');
  const [tag, setTag] = useState('');
  const [year, setYear] = useState('');
  const [unwatched, setUnwatched] = useState(false);
  const [preview, setPreview] = useState<{key: string; text: string}>();
  const [checking, setChecking] = useState(false);
  const form = React.useRef<HTMLFormElement>(null);
  const rules = {
    ...original, actor: actor.trim(), tag: tag.trim(), min_year: Number(year || 0), unwatched,
    min_rating: smartMinRating,
    marks: smartMark === '__existing' ? original.marks : smartMark ? [smartMark] : [],
  };
  const hasAutoRules = Boolean(
    editing !== null
    || smartMinRating > 0
    || (smartMark && smartMark !== '__existing')
    || (smartMark === '__existing' && Array.isArray(original.marks) && original.marks.length > 0)
    || actor.trim()
    || tag.trim()
    || Number(year || 0) > 0
    || unwatched
    || Object.keys(original).some((k) => !['actor', 'tag', 'min_year', 'unwatched', 'min_rating', 'marks'].includes(k) && Boolean(original[k])),
  );
  const fingerprint = JSON.stringify([owner, rules]);
  const configure = (id: number | null, name = '', existing: Record<string, unknown> = {}) => {
    setEditing(id);
    setOriginal(existing);
    setNames(prev => ({...prev, playlist: name}));
    setActor(String(existing.actor || ''));
    setTag(String(existing.tag || ''));
    setYear(String(existing.min_year || ''));
    setUnwatched(Boolean(existing.unwatched));
    setSmartMinRating(id === null ? 0 : Number(existing.min_rating || 0));
    const marks = existing.marks;
    setSmartMark(id === null ? '' : !marks || (Array.isArray(marks) && !marks.length) ? ''
      : Array.isArray(marks) && marks.length === 1 && ['中字', '无码', '破解', 'LTX'].includes(marks[0]) ? marks[0] : '__existing');
    setPreview(undefined);
    setCreator('playlist');
    window.requestAnimationFrame(() => form.current?.scrollIntoView({ block: 'center' }));
  };
  const [saving, setSaving] = useState(false);
  const [renamingFolderId, setRenamingFolderId] = useState<number | null>(null);
  const [renamingFolderName, setRenamingFolderName] = useState('');
  const [openSmartId, setOpenSmartId] = useState<number | null>(null);
  const [openMomentId, setOpenMomentId] = useState<number | null>(null);
  const [momentSession, setMomentSession] = useState(0);
  const [replayingSegKey, setReplayingSegKey] = useState<string | null>(null);
  const [deletingPlaylistIds, setDeletingPlaylistIds] = useState<Record<number, boolean>>({});
  const [deletingEntryIds, setDeletingEntryIds] = useState<Record<number, boolean>>({});
  const replaySeqRef = React.useRef(0);
  const replayingRef = React.useRef(false);
  const openMomentIdRef = React.useRef<number | null>(null);
  openMomentIdRef.current = openMomentId;
  const deletingPlaylistRef = React.useRef<Set<number>>(new Set());
  const deletingEntryRef = React.useRef<Set<number>>(new Set());

  const folders = useQuery({ queryKey: ['collections'], queryFn: fetchCollections });
  const smart = useQuery({
    queryKey: ['v1-smart-cols', owner],
    queryFn: fetchSmartCollections,
    enabled: !transport.isDemoMode(),
  });
  const smartItems = useQuery({
    queryKey: ['v1-smart-col-items', openSmartId, owner],
    queryFn: () => fetchSmartCollectionItems(openSmartId!),
    enabled: openSmartId != null && !transport.isDemoMode(),
  });
  const { enabled: canSeeMemories, scope: memoryScope } = useMemoryAccess();
  const moments = useQuery({
    queryKey: ['v1-moment-lists', memoryScope],
    queryFn: fetchMomentPlaylists,
    enabled: canSeeMemories,
    gcTime: 0,
  });

  const activeMomentPl = openMomentId != null
    ? (moments.data ?? []).find((m) => Number(m.id) === openMomentId)
    : undefined;
  const replayMoment = useReplayMoment(
    activeMomentPl ? `moment:${openMomentId}:${momentSession}` : `moment:closed:${momentSession}`,
  );

  const setMomentView = (nextId: number | null) => {
    replaySeqRef.current += 1;
    replayingRef.current = false;
    setReplayingSegKey(null);
    setOpenMomentId(nextId);
    setMomentSession((n) => n + 1);
  };

  const syncPersonalRecords = () => {
    void qc.invalidateQueries({ queryKey: ['personal-memory', memoryScope] });
  };

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!creator || saving) return;
    const name = names[creator].trim();
    if (!name) return;
    setSaving(true);
    try {
      if (creator === 'playlist') {
        if (hasAutoRules) {
          if (editing !== null) {
            await updateSmartCollection(editing, { name, rules });
            void qc.invalidateQueries({ queryKey: ['v1-smart-col-items', editing, owner] });
          } else {
            await createSmartCollection(name, '按条件自动更新', rules);
          }
          await smart.refetch();
        } else {
          await createCollection(name);
          await folders.refetch();
        }
      } else {
        await createMomentPlaylist(name, '高光片段连播');
        await moments.refetch();
      }
      setNames((prev) => ({ ...prev, [creator]: '' }));
      setCreator(null);
      setEditing(null);
      pushToast(
        creator === 'playlist' && editing !== null
          ? `已更新片单「${name}」`
          : creator === 'playlist' && hasAutoRules
            ? `已创建片单「${name}」（自动更新）`
            : `已创建「${name}」`,
        'accent',
      );
    } catch {
      pushToast('创建失败，请检查名称和连接后重试', 'danger');
    } finally {
      setSaving(false);
    }
  };

  const remove = async (id: number, name: string) => {
    const { askConfirm } = await import('@/components/ui/ConfirmDialog');
    if (!(await askConfirm({
      title: '删除片单',
      message: `确定删除片单「${name}」吗？（不会删除任何影片文件）`,
      confirmLabel: '确认删除',
      danger: true,
    }))) return;
    try {
      await deleteCollection(id);
      await folders.refetch();
    } catch {
      pushToast('删除失败，请检查连接后重试', 'danger');
    }
  };

  const totalPlaylists = (folders.data?.length ?? 0) + (smart.data?.length ?? 0);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap gap-2">
        {creators.map(([key, label]) => (
          <GlassCapsule
            key={key}
            active={creator === key}
            aria-expanded={creator === key}
            disabled={saving}
            onClick={() => creator === key ? setCreator(null) : key === 'playlist' ? configure(null) : setCreator(key)}
          >
            <Plus className={`size-4 transition-transform ${creator === key ? 'rotate-45' : ''}`} /> {label}
          </GlassCapsule>
        ))}
      </div>
      {creator && (
        <form ref={form} onSubmit={create} className="glass-card p-4 flex flex-wrap items-center gap-2 text-sm">
          <input
            key={creator}
            autoFocus
            disabled={saving}
            value={names[creator]}
            onChange={(e) => setNames({ ...names, [creator]: e.target.value })}
            aria-label="名称"
            placeholder={`${creators.find(([key]) => key === creator)?.[2]}名称`}
            className={`${fieldClass} flex-1 basis-48`}
          />
          {creator === 'playlist' && (
            <details key={editing ?? 'new'} open={editing !== null} className="basis-full">
              <summary className="cursor-pointer text-xs text-[var(--ink)]">
                添加自动更新条件（可选 · 留空则手动往里加片）
              </summary>
              <fieldset disabled={saving} className="mt-2.5 flex flex-wrap items-center gap-2">
                <select
                  aria-label="最低星级"
                  value={smartMinRating}
                  onChange={(e) => setSmartMinRating(Number(e.target.value))}
                  className={fieldClass}
                >
                  <option value={0}>不限星级</option>
                  {![0, 4, 5].includes(smartMinRating) && <option value={smartMinRating}>★{smartMinRating}+</option>}
                  <option value={4}>★4+</option>
                  <option value={5}>★5</option>
                </select>
                <select
                  aria-label="影片标记"
                  value={smartMark}
                  onChange={(e) => setSmartMark(e.target.value)}
                  className={fieldClass}
                >
                  {smartMark === '__existing' && <option value="__existing">保留原标记 · {String(original.marks)}</option>}
                  <option value="">不限标记</option>
                  <option value="中字">中字</option>
                  <option value="无码">无码</option>
                  <option value="破解">破解</option>
                  <option value="LTX">LTX</option>
                </select>
                <input className={fieldClass} value={actor} onChange={e => setActor(e.target.value)} aria-label="演员全名" placeholder="演员全名" />
                <input className={fieldClass} value={tag} onChange={e => setTag(e.target.value)} aria-label="标签全名" placeholder="标签全名" />
                <input className={fieldClass} value={year} onChange={e => setYear(e.target.value)} aria-label="最早发行年份" placeholder="最早发行年份" type="number" min={1} max={9999} />
                <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={unwatched} onChange={e => setUnwatched(e.target.checked)} />仅看未播</label>
                {hasAutoRules && (
                  <button type="button" className="text-xs text-[var(--ink)] cursor-pointer" disabled={checking || saving} onClick={async () => {
                    setChecking(true);
                    try {
                      const result = await previewSmartCollection(rules);
                      setPreview({ key: fingerprint, text: `匹配 ${result.total} 部 · ${result.items.map(it => it.number || it.title).join('、') || '可放宽条件'}` });
                    } catch { setPreview({ key: fingerprint, text: '无法预览，请检查条件后重试。' }); }
                    finally { setChecking(false); }
                  }}>{checking ? '正在核对…' : '预览匹配'}</button>
                )}
              </fieldset>
              {preview?.key === fingerprint && <div className="mt-1.5 break-all text-xs text-[var(--text-dim)]" role="status">{preview.text}</div>}
            </details>
          )}
          <PrimaryCta size="sm" type="submit" disabled={saving || !names[creator].trim()}>
            {saving ? '保存中…' : creator === 'playlist' && editing !== null ? '保存修改' : '创建'}
          </PrimaryCta>
        </form>
      )}

      <section className="space-y-3">
        <SectionHeader
          title="我的片单"
          badge={String(totalPlaylists)}
          subtitle="手动收藏与按条件自动更新的片单统一收纳在这里"
          action={
            <GlassCapsule size="sm" onClick={() => navigate('/library?collection=none')}>
              查看未归类收藏
            </GlassCapsule>
          }
        />
        {queryNotice(folders) ?? (totalPlaylists > 0 ? (
          <div className={cardGrid}>
            {(smart.data ?? []).map((sc, i) => {
              const sid = Number(sc.id ?? i);
              const active = openSmartId === sid;
              return (
                <div
                  key={`auto-${sid}`}
                  className={`group glass-card p-4 flex items-center gap-3 transition-colors ${active ? 'border-[var(--ink)] bg-[var(--soft)]' : ''}`}
                >
                  <button
                    type="button"
                    onClick={() => setOpenSmartId(active ? null : sid)}
                    className="flex items-center gap-3 min-w-0 flex-1 text-left cursor-pointer"
                  >
                    <span className="grid size-12 shrink-0 place-items-center rounded-xl bg-[var(--soft)] text-[var(--gold)]">
                      <Sparkles className="size-5" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="font-semibold truncate">{String(sc.name)}</span>
                        <span className="shrink-0 px-1.5 py-0.5 rounded-full text-[10px] bg-emerald-500/15 text-emerald-300 border border-emerald-400/25">
                          自动更新
                        </span>
                      </div>
                      <div className="text-xs text-[var(--text-dim)] truncate mt-0.5">
                        {String(sc.matched_count ?? sc.match_count ?? sc.count ?? 0)} 部影片
                        {sc.description ? ` · ${String(sc.description)}` : ''}
                      </div>
                    </div>
                  </button>
                  <button
                    type="button"
                    className="shrink-0 text-xs text-[var(--ink)] cursor-pointer"
                    disabled={saving || !sc.rules}
                    onClick={() => configure(sid, String(sc.name), sc.rules as Record<string, unknown>)}
                  >
                    条件
                  </button>
                  <button
                    type="button"
                    title="删除片单"
                    onClick={async () => {
                      const { askConfirm } = await import('@/components/ui/ConfirmDialog');
                      if (!(await askConfirm({
                        title: '删除片单',
                        message: `确定删除片单「${String(sc.name)}」吗？`,
                        confirmLabel: '确认删除',
                        danger: true,
                      }))) return;
                      try {
                        await deleteSmartCollection(sid);
                        if (openSmartId === sid) setOpenSmartId(null);
                      } catch (err) {
                        pushToast(err instanceof Error ? err.message : '删除片单失败，请稍后重试', 'danger');
                      }
                      pushToast('已删除片单', 'info');
                      await smart.refetch();
                    }}
                    className="p-1.5 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              );
            })}
            {(folders.data ?? []).map((c) => (
              <div key={`col-${c.id}`} className="group glass-card relative flex items-center">
                {renamingFolderId === c.id ? (
                  <form
                    onSubmit={async (e) => {
                      e.preventDefault();
                      if (!renamingFolderName.trim()) return;
                      await renameCollection(c.id, renamingFolderName.trim());
                      setRenamingFolderId(null);
                      pushToast('片单已重命名', 'accent');
                      await folders.refetch();
                    }}
                    className="flex items-center gap-2 p-3 w-full"
                  >
                    <input
                      autoFocus
                      value={renamingFolderName}
                      onChange={(e) => setRenamingFolderName(e.target.value)}
                      className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg bg-black/30 border border-[var(--stroke)] text-xs text-white"
                    />
                    <PrimaryCta size="sm" type="submit">保存</PrimaryCta>
                    <GlassCapsule size="sm" onClick={() => setRenamingFolderId(null)}>取消</GlassCapsule>
                  </form>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => navigate(`/library?collection=${c.id}`)}
                      className="flex w-full min-w-0 gap-3 items-center p-4 pr-20 text-left cursor-pointer"
                    >
                      <span className="grid size-12 shrink-0 place-items-center rounded-xl bg-[var(--soft)] text-[var(--ink)] overflow-hidden">
                        {c.covers?.[0] ? (
                          <img src={transport.resolveMediaUrl(c.covers[0])} loading="lazy" alt="" className="w-full h-full object-cover" />
                        ) : <FolderHeart className="size-6" />}
                      </span>
                      <span className="min-w-0">
                        <span className="block font-semibold truncate">{c.name}</span>
                        <span className="text-xs text-[var(--text-dim)] tabular-nums">{c.count ?? c.n ?? 0} 部影片</span>
                      </span>
                    </button>
                    <div className="absolute right-2.5 flex items-center gap-0.5 [@media(hover:hover)]:opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 transition-opacity">
                      <button
                        type="button"
                        aria-label={`重命名片单「${c.name}」`}
                        onClick={() => {
                          setRenamingFolderId(c.id);
                          setRenamingFolderName(c.name);
                        }}
                        className="p-1.5 cursor-pointer text-[var(--text-dim)] hover:text-white"
                      >
                        <Edit3 className="size-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label={`删除片单「${c.name}」`}
                        onClick={() => void remove(c.id, c.name)}
                        className="p-1.5 cursor-pointer text-[var(--text-dim)] hover:text-[var(--danger)]"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </div>
                  </>
                )}
              </div>
            ))}
          </div>
        ) : <p className="text-xs text-[var(--text-dim)]">还没有片单；可以从首页「今日片单」一键收藏，或点击上方新建</p>)}

        {openSmartId != null ? (
          <div className="glass-card p-4 space-y-3">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-white">片单内影片 ({smartItems.data?.length ?? 0} 部)</span>
              <button type="button" onClick={() => setOpenSmartId(null)} className="text-[var(--text-dim)] hover:text-white cursor-pointer">
                收起
              </button>
            </div>
            {smartItems.isLoading ? (
              <div className="text-xs text-[var(--text-dim)]">正在评估片单…</div>
            ) : (smartItems.data?.length ?? 0) === 0 ? (
              <div className="text-xs text-[var(--text-faint)]">当前片库暂无符合条件的影片。</div>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-3">
                {(smartItems.data ?? []).slice(0, 24).map((raw, idx) => {
                  const mid = Number(raw.id || 0);
                  return (
                    <button
                      key={mid || idx}
                      type="button"
                      onClick={() => mid && navigate(`/item/${mid}`)}
                      className="glass-card overflow-hidden text-left cursor-pointer group"
                    >
                      <div className="aspect-[2/3] bg-black/50 overflow-hidden">
                        {raw.poster ? (
                          <img
                            src={transport.resolveMediaUrl(String(raw.poster))}
                            alt={String(raw.number || '')}
                            className="w-full h-full object-cover object-top group-hover:scale-105 transition-transform"
                          />
                        ) : null}
                      </div>
                      <div className="p-2 text-[11px]">
                        <div className="font-mono font-bold text-[var(--ink)] truncate">{String(raw.number || raw.canonical_key || '')}</div>
                        <div className="text-white/85 truncate">{String(raw.title || '')}</div>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        ) : null}
      </section>

      <section className="space-y-3">
        <SectionHeader title="片段精选" badge={moments.data?.length.toString()} subtitle="点击展开收藏的片段与章节，按原版本回看" />
        {!canSeeMemories ? <p className="text-xs text-[var(--text-dim)]">连接服务并登录后可查看自己的片段精选。</p> : queryNotice(moments) ?? (moments.data?.length ? (
          <div className={cardGrid}>
            {moments.data.map((mp, i) => {
              const pid = Number(mp.id ?? i);
              const segs = Array.isArray(mp.items) ? (mp.items as Array<Record<string, unknown>>) : [];
              const active = openMomentId === pid;
              const isQuickSave = isQuickSaveMomentList(mp as typeof mp & { quick_save?: unknown });
              const playlistName = String(mp.name || '').trim() || (isQuickSave ? '收藏的片段与章节' : '');
              const isDeletingPlaylist = Boolean(deletingPlaylistIds[pid]);
              return (
                <div
                  key={pid}
                  className={`group glass-card p-4 flex items-center gap-3 transition-colors ${active ? 'border-[var(--ink)] bg-[var(--soft)]' : ''}`}
                >
                  <button
                    type="button"
                    onClick={() => setMomentView(active ? null : pid)}
                    className="flex items-center gap-3 min-w-0 flex-1 text-left cursor-pointer"
                  >
                    <Play className="size-6 shrink-0 text-[var(--ink)]" />
                    <span className="flex items-center gap-1.5 min-w-0 flex-1">
                      <span className="font-semibold truncate">{playlistName}</span>
                      {isQuickSave ? (
                        <span className="px-1.5 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)] text-[10px] shrink-0">
                          自动归集
                        </span>
                      ) : null}
                    </span>
                    <span className="text-xs text-[var(--ink)] tabular-nums shrink-0">{segs.length} 段</span>
                  </button>
                  <button
                    type="button"
                    title="删除片段精选"
                    disabled={isDeletingPlaylist}
                    aria-busy={isDeletingPlaylist}
                    onClick={async () => {
                      if (deletingPlaylistRef.current.has(pid)) return;
                      const { askConfirm } = await import('@/components/ui/ConfirmDialog');
                      if (!(await askConfirm({
                        title: '删除片段精选',
                        message: `确定删除片段精选「${playlistName}」吗？`,
                        confirmLabel: '确认删除',
                        danger: true,
                      }))) return;
                      deletingPlaylistRef.current.add(pid);
                      setDeletingPlaylistIds((prev) => ({ ...prev, [pid]: true }));
                      try {
                        await deleteMomentPlaylist(pid);
                        if (openMomentIdRef.current === pid) setMomentView(null);
                        pushToast('已删除片段精选', 'info');
                        syncPersonalRecords();
                        await moments.refetch();
                      } catch {
                        pushToast('删除失败，请检查连接后重试', 'danger');
                      } finally {
                        deletingPlaylistRef.current.delete(pid);
                        setDeletingPlaylistIds((prev) => {
                          const next = { ...prev };
                          delete next[pid];
                          return next;
                        });
                      }
                    }}
                    className="p-1.5 text-[var(--text-faint)] hover:text-[var(--danger)] enabled:cursor-pointer"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        ) : (
          <p className="text-xs text-[var(--text-dim)]">
            还没有片段精选。可在播放器「存片段 / 动图」或影片详情「剧情章节」中收藏片段与章节。
          </p>
        ))}

        {activeMomentPl && openMomentId != null ? (() => {
          const playlistId = openMomentId;
          const segs = Array.isArray(activeMomentPl.items) ? (activeMomentPl.items as Array<Record<string, unknown>>) : [];
          const isActiveQuickSave = isQuickSaveMomentList(activeMomentPl as typeof activeMomentPl & { quick_save?: unknown });
          const activePlaylistName = String(activeMomentPl.name || '').trim() || (isActiveQuickSave ? '收藏的片段与章节' : '');
          const isDeletingActivePlaylist = Boolean(deletingPlaylistIds[playlistId]);
          return (
            <div className="glass-card p-4 space-y-2.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-2 min-w-0">
                  <span className="font-semibold text-white truncate">{activePlaylistName}</span>
                  {isActiveQuickSave ? (
                    <span className="px-1.5 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)] text-[10px] shrink-0">
                      自动归集
                    </span>
                  ) : null}
                  <span className="text-[var(--text-dim)] tabular-nums shrink-0">· {segs.length} 段精选</span>
                </span>
                <button type="button" onClick={() => setMomentView(null)} className="text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0">
                  收起
                </button>
              </div>
              {segs.length === 0 ? (
                <div className="text-[var(--text-faint)]">
                  该清单尚未加入内容，可在播放器「存片段 / 动图」或影片详情「剧情章节」中收藏。
                </div>
              ) : (
                <div className="space-y-2">
                  {segs.map((seg, idx) => {
                    const mid = Number(seg.item_id || 0);
                    const rawStartMs = Number(seg.start_ms);
                    const startMs = Number.isFinite(rawStartMs) && rawStartMs > 0 ? rawStartMs : 0;
                    const hasEndMs = seg.end_ms != null && seg.end_ms !== '' && Number.isFinite(Number(seg.end_ms));
                    const endMs = hasEndMs ? Number(seg.end_ms) : null;
                    const rangeText = endMs != null && endMs > startMs
                      ? `${formatMs(startMs)} - ${formatMs(endMs)}`
                      : formatMs(startMs);
                    const segKind: 'chapter' | 'segment' = seg.moment_kind === 'chapter' ? 'chapter' : 'segment';
                    const entryId = Number(seg.id || 0);
                    const rowKey = `${playlistId}:${entryId || idx}`;
                    const segFileKey = typeof seg.file_key === 'string' ? seg.file_key.trim() : '';
                    const segVersionStatus = typeof seg.version_status === 'string' ? seg.version_status : '';
                    const segUnconfirmed =
                      segVersionStatus === 'unassigned' || segVersionStatus === 'unmatched';
                    const segVersionLabel = cleanDisplayLabel(seg.file_label);
                    const segCode = cleanDisplayLabel(seg.number || seg.canonical_key);
                    const segWorkTitle = cleanDisplayLabel(seg.title);
                    const segNote = cleanDisplayLabel(seg.label || seg.quote_text);
                    const segWorkText = [segCode, segWorkTitle && segWorkTitle !== segCode ? segWorkTitle : '']
                      .filter(Boolean)
                      .join(' · ');
                    const segHeadline =
                      segNote && segNote !== segWorkText && segNote !== segCode && segNote !== segWorkTitle
                        ? segNote
                        : '';
                    const isChecking = replayingSegKey === rowKey;
                    const isRemoving = entryId > 0 && Boolean(deletingEntryIds[entryId]);
                    const handlePlaySeg = async () => {
                      if (!mid || isRemoving || isDeletingActivePlaylist) return;
                      if (segUnconfirmed) {
                        replaySeqRef.current += 1;
                        replayingRef.current = false;
                        setReplayingSegKey(null);
                        pushToast(
                          segKind === 'chapter'
                            ? '该章节原版本未确认，请在详情页已有版本中选择'
                            : '该片段原版本未确认，请在详情页已有版本中选择',
                          'info',
                        );
                        navigate(`/item/${mid}?tab=files&moment_ms=${startMs}`);
                        return;
                      }
                      if (replayingRef.current || replayingSegKey != null) return;
                      replayingRef.current = true;
                      const seq = ++replaySeqRef.current;
                      setReplayingSegKey(rowKey);
                      try {
                        await replayMoment(mid, segKind, entryId, segFileKey || undefined, startMs);
                      } catch {
                        if (replaySeqRef.current === seq) {
                          pushToast('校验回看版本失败，请稍后重试', 'danger');
                        }
                      } finally {
                        if (replaySeqRef.current === seq) {
                          replayingRef.current = false;
                          setReplayingSegKey(null);
                        }
                      }
                    };
                    const handleRemoveSeg = async () => {
                      if (entryId <= 0 || deletingEntryRef.current.has(entryId) || deletingPlaylistRef.current.has(playlistId)) {
                        return;
                      }
                      deletingEntryRef.current.add(entryId);
                      setDeletingEntryIds((prev) => ({ ...prev, [entryId]: true }));
                      try {
                        await deleteMomentPlaylistItem(playlistId, entryId);
                        pushToast(segKind === 'chapter' ? '已移出该章节' : '已移出该片段', 'info');
                        syncPersonalRecords();
                        await moments.refetch();
                      } catch {
                        pushToast('移出失败，请检查连接后重试', 'danger');
                      } finally {
                        deletingEntryRef.current.delete(entryId);
                        setDeletingEntryIds((prev) => {
                          const next = { ...prev };
                          delete next[entryId];
                          return next;
                        });
                      }
                    };
                    return (
                      <div key={entryId || idx} className="p-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2">
                        <button
                          type="button"
                          disabled={!mid || replayingSegKey != null || isRemoving || isDeletingActivePlaylist}
                          aria-busy={isChecking}
                          onClick={() => void handlePlaySeg()}
                          className="min-w-0 flex-1 text-left enabled:cursor-pointer space-y-1"
                        >
                          <span className="flex flex-wrap items-center gap-1.5">
                            <span className="px-1.5 py-0.5 rounded border border-[var(--stroke)] text-[var(--text-dim)] text-[10px] shrink-0">
                              {segKind === 'chapter' ? '章节' : '片段'}
                            </span>
                            <span className="px-2 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)] font-mono tabular-nums shrink-0">
                              {rangeText}
                            </span>
                            {segVersionLabel ? (
                              <span
                                title={segVersionLabel}
                                className="px-1.5 py-0.5 rounded border border-[var(--stroke)] text-[var(--text-dim)] text-[10px] truncate max-w-[12rem] shrink-0"
                              >
                                {segVersionLabel}
                              </span>
                            ) : null}
                            {segUnconfirmed ? (
                              <span className="px-1.5 py-0.5 rounded bg-[var(--soft)] text-[var(--gold)] text-[10px] shrink-0">
                                版本未确认 · 选片源
                              </span>
                            ) : null}
                            {isChecking ? (
                              <span className="text-[11px] text-[var(--text-dim)] shrink-0">校验中…</span>
                            ) : null}
                          </span>
                          {segHeadline || segWorkText ? (
                            <span className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 min-w-0">
                              {segHeadline ? (
                                <span className="font-semibold text-white truncate max-w-full" title={segHeadline}>
                                  {segHeadline}
                                </span>
                              ) : null}
                              {segWorkText ? (
                                <span
                                  className={
                                    segHeadline
                                      ? 'text-[11px] text-[var(--text-dim)] truncate max-w-full'
                                      : 'font-semibold text-white truncate max-w-full'
                                  }
                                  title={segWorkText}
                                >
                                  {segWorkText}
                                </span>
                              ) : null}
                            </span>
                          ) : null}
                        </button>
                        {entryId > 0 ? (
                          <button
                            type="button"
                            title={segKind === 'chapter' ? '移出章节' : '移出片段'}
                            disabled={isRemoving || isDeletingActivePlaylist}
                            aria-busy={isRemoving}
                            onClick={() => void handleRemoveSeg()}
                            className="p-1 text-[var(--text-faint)] hover:text-[var(--danger)] enabled:cursor-pointer shrink-0"
                          >
                            <Trash2 className="size-3.5" />
                          </button>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })() : null}
      </section>
    </div>
  );
}

function Assets({ active }: { active: AssetTab }) {
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const replay = useReplayMoment(active);
  const { records: likedShorts, removeLikedShort } = useScopedShortLikes({
    enableMigration: active === 'shorts',
  });

  const picks = useQuery({ queryKey: ['highlight-picks'], queryFn: fetchHighlightPicks, enabled: active === 'picks' });
  const annotations = useQuery({
    queryKey: ['v1-my-anns'],
    queryFn: fetchAllAnnotations,
    enabled: active === 'annotations' && !transport.isDemoMode(),
  });
  const comments = useQuery({
    queryKey: ['v1-my-comments'],
    queryFn: fetchMyComments,
    enabled: active === 'comments' && !transport.isDemoMode(),
  });

  const unlike = (item: typeof likedShorts[number]) => {
    if (!removeLikedShort(item)) {
      pushToast('移出失败，请检查浏览器存储权限', 'danger');
    }
  };

  return (
    <section className="space-y-4 border-t border-[var(--stroke)] pt-4">
      {active === 'picks' && (queryNotice(picks) ?? (picks.data?.length ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-3">
          {picks.data.map((h, i) => {
            const ms = h.ms || (h.t || 0) * 1000;
            return (
              <button
                type="button"
                key={`${h.url}-${i}`}
                disabled={!h.metadata_id}
                onClick={() => h.metadata_id && void replay(h.metadata_id, 'pick', 0, h.file_key, ms)}
                className="glass-card overflow-hidden enabled:cursor-pointer"
              >
                <MemoryImage url={h.url} loading="lazy" alt="" className="w-full aspect-video object-cover" />
                {h.file_label && <span className="block px-2 pt-2 text-xs text-[var(--text-dim)] truncate">{h.file_label}</span>}
                <span className="p-2 flex justify-between gap-2 text-xs">
                  <span className="font-bold truncate">{h.number || h.title}</span>
                  <span className="text-[var(--ink)] tabular-nums">{formatMs(ms)}</span>
                </span>
              </button>
            );
          })}
        </div>
      ) : <EmptyGlassState title="还没有高光截帧" />))}

      {active === 'annotations' && (queryNotice(annotations) ?? (annotations.data?.length ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {annotations.data.map((a, idx) => {
            const mid = Number(a.item_id || a.metadata_id || 0);
            const ms = Number(a.t_ms ?? Number(a.time_sec || 0) * 1000);
            const vStatus = String(a.version_status || (a.file_key ? 'unmatched' : 'unassigned'));
            const matchedFk = a.file_key && vStatus === 'matched' ? String(a.file_key) : '';
            const vLabel = String(a.file_label || (vStatus === 'unassigned' ? '历史未分版本' : matchedFk ? '已匹配版本' : '原版本待核对'));
            const isUnassigned = vStatus === 'unassigned' || vStatus === 'unmatched';
            return (
              <button
                key={String(a.id ?? idx)}
                type="button"
                disabled={!mid}
                onClick={() => void replay(mid, 'annotation', Number(a.id), matchedFk, ms)}
                className="glass-card p-4 text-left enabled:cursor-pointer space-y-2 text-sm"
              >
                <span className="flex items-center justify-between gap-2 text-xs text-[var(--ink)]">
                  <span className="flex items-center gap-2 min-w-0">
                    <span className="font-bold truncate">{String(a.number || a.canonical_key || '')}</span>
                    {vLabel ? (
                      <span
                        title={vLabel}
                        className={[
                          'px-2 py-0.5 rounded-full text-[10px] border max-w-[58%] truncate',
                          isUnassigned
                            ? 'bg-amber-500/15 text-amber-200 border-amber-400/35'
                            : 'bg-white/[0.08] text-white/80 border-white/15',
                        ].join(' ')}
                      >
                        {vLabel}
                      </span>
                    ) : null}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-[var(--soft)] tabular-nums shrink-0">{formatMs(ms)}</span>
                </span>
                <span className="block whitespace-pre-wrap break-words">{String(a.body || a.text || '')}</span>
              </button>
            );
          })}
        </div>
      ) : <EmptyGlassState title="还没有时间轴批注" desc="播放时，在侧栏为当前画面添加批注。" />))}

      {active === 'shorts' && (likedShorts.length ? (
        <div className={cardGrid}>
          {likedShorts.map((ls) => (
            <div key={`${ls.meta_id}-${ls.file_key}-${ls.start}`} className="glass-card p-3 flex items-center gap-3 text-xs">
              <button
                type="button"
                onClick={() => navigate(ls.file_key ? `/play/${ls.meta_id}?t=${ls.start}&key=${encodeURIComponent(ls.file_key)}` : `/item/${ls.meta_id}`)}
                className="flex items-center gap-3 min-w-0 flex-1 text-left cursor-pointer"
              >
                <span className="grid place-items-center w-20 aspect-video rounded-xl overflow-hidden bg-[var(--soft)] shrink-0">
                  {ls.poster ? (
                    <img src={transport.resolveMediaUrl(ls.poster)} loading="lazy" alt="" className="w-full h-full object-cover" />
                  ) : <Flame className="size-4 text-[var(--ink)]" />}
                </span>
                <span className="min-w-0 space-y-1">
                  <span className="block truncate font-bold text-[var(--ink)]">{ls.number}</span>
                  <span className="block truncate">{ls.title}</span>
                  <span className="block tabular-nums text-[var(--text-dim)]">{ls.file_key ? `从 ${formatTime(ls.start)} 播放` : `原版本未记录 · 选择片源 · ${formatTime(ls.start)}`}</span>
                </span>
              </button>
              <button
                type="button"
                onClick={() => unlike(ls)}
                className="p-1 text-[var(--text-dim)] hover:text-[var(--danger)] cursor-pointer"
              >
                移出
              </button>
            </div>
          ))}
        </div>
      ) : (
        <EmptyGlassState
          title="还没有赞过的片段"
          action={<GlassCapsule onClick={() => navigate('/shorts')}>去刷一刷</GlassCapsule>}
        />
      ))}

      {active === 'comments' && (queryNotice(comments) ?? (comments.data?.length ? (
        <div className="space-y-3">
          {comments.data.map((c, idx) => {
            const mid = Number(c.item_id || c.metadata_id || 0);
            const cid = Number(c.id || 0);
            return (
              <article key={String(c.id ?? idx)} className="glass-card p-4 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <button
                    type="button"
                    disabled={!mid}
                    onClick={() => mid && navigate(`/item/${mid}`)}
                    className="font-bold text-[var(--ink)] hover:underline flex items-center gap-1.5 enabled:cursor-pointer"
                  >
                    <MessageSquare className="size-3.5" /> {String(c.number || c.canonical_key || '')}
                  </button>
                  <div className="flex items-center gap-2">
                    <span className="text-[var(--text-faint)]">{String(c.created_at || '').slice(0, 16).replace('T', ' ')}</span>
                    {mid > 0 && cid > 0 ? (
                      <button
                        type="button"
                        title="删除影评"
                        onClick={async () => {
                          await deleteItemComment(mid, cid);
                          pushToast('已删除这条影评', 'info');
                          await comments.refetch();
                        }}
                        className="p-1 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    ) : null}
                  </div>
                </div>
                <p className="text-sm whitespace-pre-wrap break-words">{String(c.body || '')}</p>
              </article>
            );
          })}
        </div>
      ) : <EmptyGlassState title="还没有影评" />))}
    </section>
  );
}

function Taste() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useApp();
  const query = useQuery({ queryKey: ['taste'], queryFn: fetchTaste });
  const taste = query.data;
  if (!taste) return queryNotice(query);

  const extraTaste = taste as typeof taste & {
    prefixes?: Array<{ name: string; count: number; ratio: number }>;
  };
  const blocks = [
    { title: '最爱演员', kind: 'actor', list: taste.actors },
    { title: '高频标签', kind: 'tag', list: taste.tags },
    { title: '偏爱厂牌', kind: 'studio', list: taste.studios },
    taste.plot_tags?.length
      ? { title: '剧情偏好', kind: 'tag', list: taste.plot_tags }
      : { title: '偏爱系列', kind: 'series', list: taste.series },
    ...(taste.eras?.length ? [{ title: '偏爱年代', kind: 'era', list: taste.eras }] : []),
    ...(extraTaste.prefixes?.length ? [{ title: '常看番号前缀', kind: 'prefix', list: extraTaste.prefixes }] : []),
  ].filter((block) => block.list?.length);
  const ratioPct = Math.round(Number(taste.explore_ratio ?? 0.25) * 100);

  return (
    <div className="space-y-5">
      <section className="glass-card p-5 space-y-4">
        <SectionHeader
          title="每日推荐"
          subtitle={`收藏 ${taste.samples.favorites} 部 · 评分 ${taste.samples.rated} 条 · 隐式观看 ${taste.samples.watched} 部`}
        />
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          {taste.presets.map((p) => {
            const active = taste.preset === p.key;
            return (
              <button
                key={p.key}
                type="button"
                aria-pressed={active}
                onClick={async () => {
                  try {
                    await setDailyPreset(p.key);
                    pushToast(`每日推荐已切换为「${p.label}」`, 'accent');
                    void qc.invalidateQueries({ queryKey: ['taste'] });
                  } catch {
                    pushToast('切换失败，请检查连接后重试', 'danger');
                  }
                }}
                className={[
                  'p-4 rounded-2xl text-left transition-colors cursor-pointer border',
                  active
                    ? 'bg-[var(--soft)] border-[var(--ink)] text-[var(--ink)]'
                    : 'border-[var(--stroke)] hover:border-[var(--stroke-hi)]',
                ].join(' ')}
              >
                <span className="block text-sm font-bold">{p.label}</span>
                <span className="block text-xs text-[var(--text-dim)] mt-1">{p.desc}</span>
              </button>
            );
          })}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-[var(--stroke)] text-xs">
          <span className="text-[var(--text-dim)]">探索惊喜比例（越高越常出现新演员与新厂牌）</span>
          <ExploreRatioSlider
            preset={taste.preset}
            ratioPct={ratioPct}
            onSaved={() => void qc.invalidateQueries({ queryKey: ['taste'] })}
            onError={() => pushToast('保存探索比例失败', 'danger')}
          />
        </div>
      </section>

      {blocks.length ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {blocks.map((block) => (
            <section key={block.kind + block.title} className="glass-card p-5">
              <h2 className="text-sm font-bold mb-2">{block.title}</h2>
              {block.list.slice(0, 6).map((row) => {
                const percent = Math.round(row.ratio * 100);
                return (
                  <button
                    key={row.name}
                    type="button"
                    onClick={() => {
                      if (block.kind === 'prefix') navigate(`/library?q=${encodeURIComponent(row.name)}`);
                      else if (block.kind === 'era') navigate(`/library?q=${encodeURIComponent(row.name.replace(/s$/i, ''))}`);
                      else navigate(facetUrl(block.kind, row.name));
                    }}
                    className="block w-full py-2 space-y-1.5 cursor-pointer hover:text-[var(--ink)]"
                  >
                    <span className="flex justify-between gap-3 text-xs">
                      <span className="truncate">{row.name}</span>
                      <span className="text-[var(--ink)] tabular-nums">{percent}%</span>
                    </span>
                    <span className="block h-1.5 rounded-full bg-[var(--stroke)] overflow-hidden">
                      <span
                        className="block h-full rounded-full"
                        style={{
                          width: `${Math.max(8, percent)}%`,
                          background: 'linear-gradient(90deg, var(--accent), var(--ink))',
                        }}
                      />
                    </span>
                  </button>
                );
              })}
            </section>
          ))}
        </div>
      ) : <EmptyGlassState title="还没有口味画像" desc="收藏影片或为影片评分后，就能看到偏好。" />}
    </div>
  );
}

function CastLinks({ sessionKey }: { sessionKey: string }) {
  const { pushToast, authUser, connected, bossMode } = useApp();
  const cast = useQuery({
    queryKey: ['v1-cast-tokens', sessionKey],
    queryFn: fetchCastTokens,
    enabled: !transport.isDemoMode() && Boolean(connected && authUser && !bossMode),
  });

  return (
    <section className="glass-card p-5">
      <SectionHeader title="投屏临时口令" badge={cast.data?.length.toString()} />
      {queryNotice(cast) ?? (cast.data?.length ? (
        <div className="space-y-2">
          {cast.data.map((ct, idx) => (
            <div key={String(ct.token || idx)} className="px-4 py-3 rounded-xl border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-mono">
                <Cast className="size-3.5 inline mr-1.5 text-[var(--ink)]" />
                {String(ct.token || '').slice(0, 12)}… · {String(ct.expires_at || '').slice(0, 16).replace('T', ' ')} 到期
              </span>
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  try {
                    await revokeCastToken(String(ct.token));
                    pushToast('已停用该投屏口令', 'accent');
                    await cast.refetch();
                  } catch {
                    pushToast('停用失败，请检查连接后重试', 'danger');
                  }
                }}
              >
                停用
              </GlassCapsule>
            </div>
          ))}
        </div>
      ) : <p className="text-xs text-[var(--text-dim)]">暂无有效口令</p>)}
    </section>
  );
}

function AboutVersion({ sessionKey }: { sessionKey: string }) {
  const { authUser, connected, bossMode } = useApp();
  const serverEnv = useServerEnvironment();
  const pathCopy = getServerPathCopy(serverEnv);
  const update = useQuery({
    queryKey: ['v1-update-manifest', sessionKey],
    queryFn: fetchUpdateManifest,
    enabled: !transport.isDemoMode() && Boolean(connected && authUser && !bossMode),
  });
  const server = update.data?.server as Record<string, unknown> | undefined;
  const client = update.data?.client as Record<string, unknown> | undefined;
  const clientNote = typeof client?.notes === 'string' ? client.notes.trim() : '';

  return (
    <section className="glass-card p-5">
      <SectionHeader
        title="关于 AVera"
        action={
          <GlassCapsule size="sm" disabled={update.isFetching} onClick={() => void update.refetch()}>
            <Info className="size-3.5" /> {update.isFetching ? '检查中…' : '检查版本'}
          </GlassCapsule>
        }
      />
      {update.isError && <p role="alert" className="mb-3 text-xs text-[var(--danger)]">检查失败，请稍后重试。</p>}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
        <div className="p-3.5 rounded-xl border border-[var(--stroke)] min-w-0">
          <div className="text-[var(--text-dim)]">服务端版本</div>
          <div className="text-sm font-bold mt-1 font-mono">{server?.version ? `v${String(server.version)}` : '—'}</div>
          {pathCopy.envLabel ? (
            <div className="text-[11px] text-[var(--text-dim)] mt-1 break-words">{pathCopy.envLabel}</div>
          ) : null}
        </div>
        <div className="p-3.5 rounded-xl border border-[var(--stroke)] min-w-0">
          <div className="text-[var(--text-dim)]">桌面与 Web 版本</div>
          <div className="text-sm font-bold text-[var(--ink)] mt-1 font-mono">{client?.version ? `v${String(client.version)}` : '—'}</div>
        </div>
        <div className="p-3.5 rounded-xl border border-[var(--stroke)] min-w-0">
          <div className="text-[var(--text-dim)]">更新说明</div>
          <div className="mt-1 leading-relaxed break-words">{clientNote || pathCopy.upgradeNote}</div>
          {clientNote && (serverEnv === 'windows' || serverEnv === 'docker') ? (
            <div className="mt-1.5 text-[11px] text-[var(--text-dim)] leading-relaxed break-words">
              {pathCopy.upgradeNote}
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}

function ExploreRatioSlider({
  preset,
  ratioPct,
  onSaved,
  onError,
}: {
  preset: string;
  ratioPct: number;
  onSaved: () => void;
  onError: () => void;
}) {
  const [draft, setDraft] = useState(ratioPct);
  const commitTimerRef = React.useRef<number | null>(null);
  React.useEffect(() => {
    setDraft(ratioPct);
  }, [ratioPct]);
  React.useEffect(() => {
    return () => {
      if (commitTimerRef.current) window.clearTimeout(commitTimerRef.current);
    };
  }, []);
  const commit = (val: number) => {
    if (commitTimerRef.current) window.clearTimeout(commitTimerRef.current);
    commitTimerRef.current = window.setTimeout(async () => {
      try {
        await setDailyPreset(preset, val / 100);
        onSaved();
      } catch {
        onError();
      }
    }, 300);
  };
  return (
    <div className="flex items-center gap-2.5">
      <input
        type="range"
        min={0}
        max={50}
        step={5}
        value={draft}
        onChange={(e) => {
          const v = Number(e.target.value);
          setDraft(v);
          commit(v);
        }}
        className="w-36 accent-[var(--accent)] cursor-pointer"
      />
      <span className="w-10 text-right font-mono text-[var(--ink)] tabular-nums">{draft}%</span>
    </div>
  );
}
