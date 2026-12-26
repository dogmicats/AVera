import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Bell,
  Camera,
  Clock,
  Copy,
  Film,
  Flame,
  HelpCircle,
  Magnet,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Shuffle,
  SlidersHorizontal,
  Sparkles,
  UserPlus,
  UserRound,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchItemStreams } from '@/api/client';
import { formatBytes, formatTime } from '@/adapters/player';
import { copyToClipboard } from '@/utils/clipboard';
import {
  claimItemToCreatorV1,
  cropCreatorAvatarV1,
  fetchCnFeedV1,
  fetchCreatorDetailV1,
  fetchCreatorSubscriptionsV1,
  fetchCreatorsV1,
  reorganizeCnInfluencersV1,
  sniffCreatorResourcesV1,
  toggleCreatorSubscribeV1,
  unlinkCreatorWorkV1,
  type CnFeedItemV1,
  type CreatorDetailOrder,
  type CreatorSniffResponse,
  type CreatorV1,
  type ReorganizeCnResponse,
} from '@/api/averaV1';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';
import { CreatorDiscoverView } from '@/components/media/CreatorDiscoverView';
import { SourceCorrectionSheet, type SourceOptionItem } from '@/components/media/SourceCorrectionSheet';
import { CreatorEditor, CreatorMaintenance } from '@/components/media/CreatorMaintenance';
import { CreatorDownload } from '@/components/downloads/RadarDownload';
import { CreatorSourceNotice } from '@/components/SiteRepairLink';
import { PublicSources, SourceReportList } from '@/components/media/DiscoverySources';
import { useApp } from '@/state/appStore';

type InfluencerTab = 'creators' | 'videos' | 'hot';
type CreatorSort = 'count_desc' | 'latest_source' | 'random';
type FeedScope = 'all' | 'unassigned';
type FeedLength = 'all' | 'long' | 'short';
type FeedSort = 'latest' | 'duration_desc' | 'random';

function parseCreatorSort(raw: string | null): CreatorSort {
  return raw === 'latest_source' || raw === 'random' ? raw : 'count_desc';
}
function parseFeedScope(raw: string | null): FeedScope {
  return raw === 'unassigned' ? 'unassigned' : 'all';
}
function parseFeedLength(raw: string | null): FeedLength {
  return raw === 'long' || raw === 'short' ? raw : 'all';
}
function parseFeedSort(raw: string | null): FeedSort {
  return raw === 'duration_desc' || raw === 'random' ? raw : 'latest';
}

function toThumbAssetUrl(url: string, w = 480): string {
  const s = String(url || '').trim();
  if (!s) return '';
  if (s.includes('/api/v1/media/asset?') && !/[?&]w=\d+/i.test(s)) {
    return `${s}&w=${w}`;
  }
  return s;
}

function collectVisualUrls(creator: CreatorV1, thumbWidth = 480): string[] {
  const raw = [
    ...(Array.isArray(creator.preview_images) ? creator.preview_images : []),
    ...(Array.isArray(creator.preview_posters) ? creator.preview_posters : []),
  ];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of raw) {
    const s = String(item || '').trim();
    if (!s) continue;
    const resolved = toThumbAssetUrl(transport.resolveMediaUrl(s).trim(), thumbWidth);
    if (resolved && !seen.has(resolved)) {
      seen.add(resolved);
      out.push(resolved);
    }
    if (out.length >= 3) break;
  }
  return out;
}

function cleanBioText(creator?: CreatorV1 | null): string {
  const raw = String(creator?.display_bio || creator?.bio || '').trim();
  if (!raw || /^片库中有 \d+ 部作品/.test(raw)) return '';
  return raw;
}

const SafeImg: React.FC<{
  src: string;
  alt: string;
  className?: string;
  fallback: React.ReactNode;
}> = ({ src, alt, className = '', fallback }) => {
  const [broken, setBroken] = useState(false);
  useEffect(() => setBroken(false), [src]);
  if (!src || broken) return <>{fallback}</>;
  return (
    <img
      src={src}
      alt={alt}
      loading="lazy"
      decoding="async"
      onLoad={(e) => {
        if (e.currentTarget.naturalWidth === 0) setBroken(true);
      }}
      onError={() => setBroken(true)}
      className={className}
    />
  );
};

const InfluencerCard: React.FC<{
  creator: CreatorV1;
  isSubscribed: boolean;
  busy: boolean;
  isAdmin: boolean;
  onOpen: (id: number) => void;
  onToggleSub: (id: number, name: string) => void;
  onSniff: (id: number, name: string) => void;
}> = ({ creator, isSubscribed, busy, isAdmin, onOpen, onToggleSub, onSniff }) => {
  const previews = useMemo(() => collectVisualUrls(creator, 480), [creator]);
  const avatarUrl = creator.avatar_url ? toThumbAssetUrl(transport.resolveMediaUrl(creator.avatar_url), 240) : '';
  const tags = useMemo(() => {
    const list = [
      ...(Array.isArray(creator.style_tags) ? creator.style_tags : []),
      ...(Array.isArray(creator.tags) ? creator.tags : []),
    ];
    const plat = (creator.display_platform || creator.platform || '').trim();
    if (plat && !['站内精选', '片库记录'].includes(plat)) list.unshift(plat);
    return Array.from(new Set(list.map((s) => String(s || '').trim()).filter(Boolean))).slice(0, 2);
  }, [creator]);

  return (
    <article
      onClick={() => onOpen(creator.id)}
      className="group relative rounded-2xl overflow-hidden border border-white/[0.08] bg-[var(--card)] hover:border-[rgba(var(--ink-rgb),0.48)] transition-all duration-300 cursor-pointer flex flex-col min-w-0 shadow-[0_8px_28px_rgba(0,0,0,0.22)]"
    >
      {/* Top Visual Gallery Collage (INS / OnlyFans Creator Banner) */}
      <div className="relative aspect-[16/10] w-full overflow-hidden bg-[#15111D]">
        {previews.length >= 3 ? (
          <div className="grid grid-cols-3 gap-0.5 w-full h-full">
            <div className="col-span-2 h-full overflow-hidden">
              <SafeImg
                src={previews[0]}
                alt={creator.name}
                className="w-full h-full object-cover object-[50%_20%] group-hover:scale-105 transition-transform duration-500"
                fallback={<div className="w-full h-full bg-white/[0.03]" />}
              />
            </div>
            <div className="grid grid-rows-2 gap-0.5 h-full">
              {previews.slice(1, 3).map((u, idx) => (
                <div key={idx} className="overflow-hidden">
                  <SafeImg
                    src={u}
                    alt=""
                    className="w-full h-full object-cover object-[50%_20%] group-hover:scale-105 transition-transform duration-500"
                    fallback={<div className="w-full h-full bg-white/[0.03]" />}
                  />
                </div>
              ))}
            </div>
          </div>
        ) : previews.length >= 1 ? (
          <SafeImg
            src={previews[0]}
            alt={creator.name}
            className="w-full h-full object-cover object-[50%_20%] group-hover:scale-105 transition-transform duration-500"
            fallback={<div className="w-full h-full bg-gradient-to-br from-rose-500/15 via-[#1C1628] to-[#120F1A]" />}
          />
        ) : avatarUrl ? (
          <div className="relative w-full h-full overflow-hidden">
            <SafeImg
              src={avatarUrl}
              alt=""
              className="w-full h-full object-cover scale-125 blur-xl opacity-45"
              fallback={<div className="w-full h-full bg-gradient-to-br from-rose-500/15 via-[#1C1628] to-[#120F1A]" />}
            />
            <div className="absolute inset-0 bg-gradient-to-t from-[#120F1A] via-[#120F1A]/35 to-transparent" />
          </div>
        ) : (
          <div className="w-full h-full bg-gradient-to-br from-rose-500/12 via-[#1B1526] to-[#110E18] flex items-center justify-center">
            <span className="text-3xl font-bold tracking-wider text-white/[0.12] select-none">
              {creator.name.slice(0, 2).toUpperCase()}
            </span>
          </div>
        )}

        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-[#120F1A] via-black/20 to-transparent" />

        {/* Subtle work count top-right */}
        <span className="absolute top-2.5 right-2.5 px-2 py-0.5 rounded-full text-[11px] font-medium bg-black/60 backdrop-blur-md text-white/90 border border-white/10 tabular-nums">
          {creator.item_count} 部
        </span>

        {/* Quick hover actions top-left */}
        <div
          className="absolute top-2.5 left-2.5 flex items-center gap-1.5 opacity-95 md:opacity-0 md:group-hover:opacity-100 transition-opacity"
          onClick={(e) => e.stopPropagation()}
        >
          <button
            type="button"
            disabled={busy}
            title={isSubscribed ? '取消关注' : '关注追新'}
            onClick={() => onToggleSub(creator.id, creator.name)}
            className={`p-1.5 rounded-full backdrop-blur-md border transition-colors cursor-pointer ${
              isSubscribed
                ? 'bg-[var(--accent)] text-[var(--on-accent)] border-transparent'
                : 'bg-black/55 text-white/85 border-white/15 hover:bg-black/75'
            }`}
          >
            <Bell className="w-3.5 h-3.5" />
          </button>
          {isAdmin ? (
            <button
              type="button"
              title="搜片源"
              onClick={() => onSniff(creator.id, creator.name)}
              className="p-1.5 rounded-full bg-black/55 hover:bg-black/75 text-white/85 border border-white/15 backdrop-blur-md transition-colors cursor-pointer"
            >
              <Magnet className="w-3.5 h-3.5" />
            </button>
          ) : null}
        </div>
      </div>

      {/* Footer with overlapping face avatar */}
      <div className="relative px-3.5 pb-3.5 pt-2 flex items-center gap-3 min-w-0">
        <div className="-mt-7 w-12 h-12 rounded-full overflow-hidden border-2 border-[#120F1A] ring-1 ring-white/20 bg-[#1B1626] shrink-0 shadow-lg flex items-center justify-center">
          <SafeImg
            src={avatarUrl || previews[0] || ''}
            alt={creator.name}
            className="w-full h-full object-cover object-top"
            fallback={<UserRound className="w-5 h-5 text-white/35" />}
          />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 min-w-0">
            <h3 className="text-sm font-semibold text-white truncate" title={creator.name}>
              {creator.name}
            </h3>
            {isSubscribed ? (
              <span className="shrink-0 w-1.5 h-1.5 rounded-full bg-[var(--accent)]" title="已关注" />
            ) : null}
          </div>
          <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-[var(--text-dim)] truncate">
            {tags.length > 0 ? (
              tags.map((t) => (
                <span key={t} className="truncate">
                  #{t}
                </span>
              ))
            ) : (creator.measured_seconds ?? 0) > 0 ? (
              <span className="tabular-nums">共 {formatTime(creator.measured_seconds ?? 0)}</span>
            ) : (
              <span>点击查看作品集</span>
            )}
          </div>
        </div>
      </div>
    </article>
  );
};

export const InfluencersPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { authUser, pushToast, bossMode, lightbox } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const [searchParams, setSearchParams] = useSearchParams();

  const rawTab = (searchParams.get('tab') || 'creators').toLowerCase();
  const activeTab: InfluencerTab = rawTab === 'videos' || rawTab === 'hot' ? rawTab : 'creators';
  const selectedCreatorId = useMemo(() => {
    const raw = Number(searchParams.get('creator') || '0');
    return Number.isFinite(raw) && raw > 0 ? raw : null;
  }, [searchParams]);

  const [q, setQ] = useState(() => searchParams.get('q') || '');
  const [creatorSort, setCreatorSort] = useState<CreatorSort>(() => parseCreatorSort(searchParams.get('csort')));
  const [shuffleSeed, setShuffleSeed] = useState(0);
  const [feedScope, setFeedScope] = useState<FeedScope>(() => parseFeedScope(searchParams.get('fscope')));
  const [feedLength, setFeedLength] = useState<FeedLength>(() => parseFeedLength(searchParams.get('flen')));
  const [feedSort, setFeedSort] = useState<FeedSort>(() => parseFeedSort(searchParams.get('fsort')));
  const [feedShuffleSeed, setFeedShuffleSeed] = useState(0);
  const [detailOrder, setDetailOrder] = useState<CreatorDetailOrder>('default');
  const [detailSortByDuration, setDetailSortByDuration] = useState(true);
  const [showEditDrawer, setShowEditDrawer] = useState(false);
  const [showManageDrawer, setShowManageDrawer] = useState(false);
  const [reorganizing, setReorganizing] = useState(false);
  const [lastReorg, setLastReorg] = useState<ReorganizeCnResponse | null>(null);
  const [busyKey, setBusyKey] = useState('');
  const [assignModalItem, setAssignModalItem] = useState<CnFeedItemV1 | null>(null);
  const [assignFilter, setAssignFilter] = useState('');
  const [correctionTarget, setCorrectionTarget] = useState<{
    sourceId: number;
    options: SourceOptionItem[];
  } | null>(null);
  const [sniffSources, setSniffSources] = useState<string[]>(['sukebei', 'csv_index', 'bay_index']);
  const [sniffModal, setSniffModal] = useState<{
    id: number;
    name: string;
    loading: boolean;
    data: CreatorSniffResponse | null;
    error: string;
  } | null>(null);
  const sniffGen = useRef(0);

  const serializeInfluencerFilters = (
    queryText: string,
    cSort: CreatorSort,
    fScope: FeedScope,
    fLen: FeedLength,
    fSort: FeedSort,
  ) => JSON.stringify([queryText, cSort, fScope, fLen, fSort]);
  const lastSyncedFilterRef = useRef<string>(
    serializeInfluencerFilters(q, creatorSort, feedScope, feedLength, feedSort),
  );

  // Sync URL -> state on external navigation
  useEffect(() => {
    const urlQ = searchParams.get('q') || '';
    const urlCSort = parseCreatorSort(searchParams.get('csort'));
    const urlFScope = parseFeedScope(searchParams.get('fscope'));
    const urlFLen = parseFeedLength(searchParams.get('flen'));
    const urlFSort = parseFeedSort(searchParams.get('fsort'));
    const urlKey = serializeInfluencerFilters(urlQ, urlCSort, urlFScope, urlFLen, urlFSort);
    if (urlKey === lastSyncedFilterRef.current) return;
    lastSyncedFilterRef.current = urlKey;
    setQ(urlQ);
    setCreatorSort(urlCSort);
    setFeedScope(urlFScope);
    setFeedLength(urlFLen);
    setFeedSort(urlFSort);
  }, [searchParams]);

  // Sync state -> URL (preserving tab, creator, and other params)
  useEffect(() => {
    const stateKey = serializeInfluencerFilters(q, creatorSort, feedScope, feedLength, feedSort);
    if (stateKey === lastSyncedFilterRef.current) return;
    lastSyncedFilterRef.current = stateKey;
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (q) next.set('q', q);
        else next.delete('q');
        if (creatorSort !== 'count_desc') next.set('csort', creatorSort);
        else next.delete('csort');
        if (feedScope !== 'all') next.set('fscope', feedScope);
        else next.delete('fscope');
        if (feedLength !== 'all') next.set('flen', feedLength);
        else next.delete('flen');
        if (feedSort !== 'latest') next.set('fsort', feedSort);
        else next.delete('fsort');
        return next;
      },
      { replace: true },
    );
  }, [q, creatorSort, feedScope, feedLength, feedSort, setSearchParams]);

  useEffect(() => {
    if (!bossMode) return;
    sniffGen.current += 1;
    setShowManageDrawer(false);
    setAssignModalItem(null);
    setSniffModal(null);
  }, [bossMode]);

  useEffect(() => {
    if (!(showManageDrawer || assignModalItem || sniffModal) || bossMode || Boolean(lightbox)) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      if (sniffModal) {
        sniffGen.current += 1;
        setSniffModal(null);
      } else if (assignModalItem) {
        setAssignModalItem(null);
      } else if (showManageDrawer) {
        setShowManageDrawer(false);
      }
    };
    window.addEventListener('keydown', onEsc, true);
    return () => window.removeEventListener('keydown', onEsc, true);
  }, [showManageDrawer, assignModalItem, sniffModal, bossMode, lightbox]);

  const setTab = (tab: InfluencerTab) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', tab);
    next.delete('creator');
    setSearchParams(next);
  };

  const openCreator = (id: number) => {
    setShowEditDrawer(false);
    const next = new URLSearchParams(searchParams);
    next.set('tab', 'creators');
    next.set('creator', String(id));
    setSearchParams(next);
  };

  const openCorrectionForItem = async (itemId: number) => {
    if (!isAdmin || busyKey) return;
    setBusyKey(`corr-${itemId}`);
    try {
      const list = await fetchItemStreams(itemId);
      const valid = list.filter((s) => Number(s.file_id) > 0);
      if (!valid.length) {
        pushToast('这条记录暂未关联可修正的本地文件', 'info');
        return;
      }
      setCorrectionTarget({
        sourceId: Number(valid[0].file_id),
        options: valid.map((s) => ({
          id: Number(s.file_id),
          label: s.name || `文件 #${s.file_id}`,
        })),
      });
    } catch {
      pushToast('暂时无法读取该视频的文件信息，请稍后重试', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const closeCreator = () => {
    setShowEditDrawer(false);
    const next = new URLSearchParams(searchParams);
    next.delete('creator');
    setSearchParams(next);
  };

  // Subscriptions
  const { data: subsData } = useQuery({
    queryKey: ['v1-creator-subs', authUser?.id],
    queryFn: () => fetchCreatorSubscriptionsV1(),
    enabled: !bossMode,
    staleTime: 60_000,
  });
  const subscribedIds = useMemo(
    () => new Set<number>((subsData?.creator_ids ?? []).map((x) => Number(x))),
    [subsData],
  );

  // Stories strip: recently active / followed influencers
  const { data: storiesData } = useQuery({
    queryKey: ['v1-cn-stories', authUser?.id],
    queryFn: () => fetchCreatorsV1({ creator_kind: 'cn_selfie', owned_only: true, sort: 'latest_source', limit: 16 }),
    enabled: activeTab === 'creators' && selectedCreatorId === null && !q.trim() && !bossMode,
    staleTime: 120_000,
  });
  const storiesList = useMemo(() => {
    const items = storiesData?.items ?? [];
    return [...items].sort((a, b) => Number(subscribedIds.has(b.id)) - Number(subscribedIds.has(a.id))).slice(0, 14);
  }, [storiesData, subscribedIds]);

  // Tab 1: Creators infinite wall
  const {
    data: creatorsPages,
    isLoading: creatorsLoading,
    isError: creatorsError,
    refetch: refetchCreators,
    hasNextPage: hasMoreCreators,
    fetchNextPage: fetchMoreCreators,
    isFetchingNextPage: fetchingMoreCreators,
  } = useInfiniteQuery({
    queryKey: ['v1-influencers-wall', authUser?.id, q.trim(), creatorSort, creatorSort === 'random' ? shuffleSeed : 0],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchCreatorsV1({
        creator_kind: 'cn_selfie',
        owned_only: true,
        q: q.trim() || undefined,
        sort: creatorSort,
        limit: 24,
        offset: pageParam,
      }),
    getNextPageParam: (last, _, offset) =>
      last.items.length && offset + last.items.length < last.total ? offset + last.items.length : undefined,
    enabled: activeTab === 'creators' && selectedCreatorId === null && !bossMode,
  });
  const creators = useMemo(
    () => [...new Map((creatorsPages?.pages ?? []).flatMap((p) => p.items.map((c) => [c.id, c] as const))).values()],
    [creatorsPages],
  );
  const totalCreators = creatorsPages?.pages[0]?.total ?? creators.length;

  // Quick list of creators for assigning unassigned videos
  const { data: quickCreators } = useQuery({
    queryKey: ['v1-influencers-assign-list', authUser?.id],
    queryFn: () => fetchCreatorsV1({ creator_kind: 'cn_selfie', owned_only: true, sort: 'count_desc', limit: 120 }),
    enabled: Boolean(assignModalItem) && !bossMode,
    staleTime: 60_000,
  });

  // Tab 2: Visual Video Feed (刷片)
  const {
    data: feedPages,
    isLoading: feedLoading,
    isError: feedError,
    refetch: refetchFeed,
    hasNextPage: hasMoreFeed,
    fetchNextPage: fetchMoreFeed,
    isFetchingNextPage: fetchingMoreFeed,
  } = useInfiniteQuery({
    queryKey: ['v1-cn-feed', authUser?.id, feedScope, feedLength, feedSort, q.trim(), feedSort === 'random' ? feedShuffleSeed : 0],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchCnFeedV1({
        scope: feedScope,
        length: feedLength,
        sort: feedSort,
        q: q.trim() || undefined,
        limit: 24,
        offset: pageParam,
      }),
    getNextPageParam: (last, _, offset) =>
      last.items.length && offset + last.items.length < last.total ? offset + last.items.length : undefined,
    enabled: activeTab === 'videos' && selectedCreatorId === null && !bossMode,
  });
  const feedItems = useMemo(
    () => [...new Map((feedPages?.pages ?? []).flatMap((p) => p.items.map((it) => [it.id, it] as const))).values()],
    [feedPages],
  );
  const totalFeed = feedPages?.pages[0]?.total ?? feedItems.length;

  // Drilled-in Creator Detail
  const {
    data: detailPages,
    isLoading: detailLoading,
    isError: detailError,
    refetch: refetchDetail,
    hasNextPage: hasMoreDetail,
    fetchNextPage: fetchMoreDetail,
    isFetchingNextPage: fetchingMoreDetail,
  } = useInfiniteQuery({
    queryKey: ['v1-influencer-detail', authUser?.id, selectedCreatorId, detailOrder],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchCreatorDetailV1(selectedCreatorId as number, true, pageParam, detailOrder),
    getNextPageParam: (last, _, offset) =>
      last.works.length && (last.has_more || offset + last.works.length < (last.total ?? 0))
        ? offset + last.works.length
        : undefined,
    enabled: selectedCreatorId !== null && !bossMode,
  });
  const detailCreator = detailPages?.pages[0]?.creator ?? null;
  const detailWorks = useMemo(() => {
    const raw = [...new Map((detailPages?.pages ?? []).flatMap((p) => p.works.map((w) => [w.id, w] as const))).values()];
    if (detailSortByDuration && detailOrder === 'default') {
      return [...raw].sort((a, b) => (Number(b.duration || b.runtime || 0) - Number(a.duration || a.runtime || 0)) || (b.id - a.id));
    }
    return raw;
  }, [detailPages, detailSortByDuration, detailOrder]);

  const invalidateAll = () => {
    void qc.invalidateQueries({ queryKey: ['v1-influencers-wall'] });
    void qc.invalidateQueries({ queryKey: ['v1-cn-stories'] });
    void qc.invalidateQueries({ queryKey: ['v1-cn-feed'] });
    void qc.invalidateQueries({ queryKey: ['v1-influencer-detail'] });
    void qc.invalidateQueries({ queryKey: ['v1-creator-subs'] });
    void qc.invalidateQueries({ queryKey: ['v1-creators'] });
  };

  const handleToggleSub = async (id: number, name: string) => {
    if (busyKey) return;
    setBusyKey(`sub-${id}`);
    try {
      const res = await toggleCreatorSubscribeV1(id);
      pushToast(res.subscribed ? `已关注「${name}」` : `已取消关注「${name}」`, res.subscribed ? 'accent' : 'info');
      invalidateAll();
    } catch {
      pushToast('关注操作失败，请稍后重试', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleSniff = async (id: number, name: string, sourcesOverride?: string[]) => {
    if (!isAdmin) return;
    const sources = sourcesOverride ?? sniffSources;
    const gen = ++sniffGen.current;
    setSniffModal((prev) => ({
      id,
      name,
      loading: true,
      data: prev && prev.id === id ? prev.data : null,
      error: '',
    }));
    try {
      const data = await sniffCreatorResourcesV1(id, 20, sources);
      if (gen !== sniffGen.current) return;
      setSniffModal({ id, name, loading: false, data, error: '' });
    } catch {
      if (gen !== sniffGen.current) return;
      setSniffModal({ id, name, loading: false, data: null, error: '暂时未找到可用资源，可稍后重试。' });
    }
  };

  const handleCropAvatar = async (cr: CreatorV1) => {
    if (!isAdmin || busyKey) return;
    setBusyKey(`crop-${cr.id}`);
    try {
      await cropCreatorAvatarV1(cr.id);
      pushToast(`已更新「${cr.name}」头像`, 'accent');
      invalidateAll();
    } catch {
      pushToast('暂时没有可用本地画面裁切头像', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleRunSmartReorganize = async () => {
    if (!isAdmin || reorganizing) return;
    setReorganizing(true);
    try {
      const res = await reorganizeCnInfluencersV1({
        dry_run: false,
        use_llm: true,
        backfill_visuals: true,
        visual_limit: 160,
      });
      setLastReorg(res);
      const s = res.summary;
      pushToast(
        `整理完成：清伪名 ${s.removed_garbage} · 挖出博主 ${s.rescued_creators} · 合并 ${s.merged_variants} · 补图 ${s.covers_generated + s.avatars_generated}`,
        'accent',
      );
      invalidateAll();
    } catch {
      pushToast('智能整理失败，请稍后重试', 'danger');
    } finally {
      setReorganizing(false);
    }
  };

  const handleAssignItem = async (creatorId: number, creatorName: string) => {
    if (!assignModalItem || busyKey) return;
    setBusyKey(`assign-${assignModalItem.id}`);
    try {
      await claimItemToCreatorV1(creatorId, assignModalItem.id);
      pushToast(`已归入「${creatorName}」`, 'accent');
      setAssignModalItem(null);
      setAssignFilter('');
      invalidateAll();
    } catch {
      pushToast('归入失败，请稍后重试', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  // ==================== Drilled-In Influencer Profile View ====================
  if (selectedCreatorId !== null) {
    const cr = detailCreator;
    const avatarUrl = cr?.avatar_url ? transport.resolveMediaUrl(cr.avatar_url) : '';
    const heroBg = cr ? collectVisualUrls(cr)[0] || avatarUrl : '';
    const bio = cleanBioText(cr);
    const aliases = (cr?.aliases ?? []).filter((a) => a && a.toLowerCase() !== (cr?.name || '').toLowerCase()).slice(0, 4);

    return (
      <div className="space-y-5">
        <div className="flex items-center justify-between gap-3">
          <GlassCapsule size="sm" onClick={closeCreator}>
            <ArrowLeft className="w-3.5 h-3.5" /> 返回国产/网黄
          </GlassCapsule>
          {isAdmin && cr ? (
            <GlassCapsule size="sm" active={showEditDrawer} onClick={() => setShowEditDrawer((v) => !v)}>
              <Pencil className="w-3.5 h-3.5" /> {showEditDrawer ? '收起编辑' : '编辑资料'}
            </GlassCapsule>
          ) : null}
        </div>

        {/* Hero Profile Banner */}
        <section className="relative rounded-3xl overflow-hidden border border-white/[0.1] bg-[#161120]">
          {heroBg ? (
            <SafeImg
              src={heroBg}
              alt=""
              className="pointer-events-none absolute inset-0 w-full h-full object-cover scale-110 blur-2xl opacity-30"
              fallback={null}
            />
          ) : null}
          <div className="pointer-events-none absolute inset-0 bg-gradient-to-r from-[#120F1A]/95 via-[#120F1A]/80 to-[#120F1A]/55" />

          <div className="relative p-5 md:p-7 flex flex-col md:flex-row md:items-center justify-between gap-5">
            <div className="flex items-center gap-4 min-w-0">
              <div className="w-20 h-20 md:w-24 md:h-24 rounded-full overflow-hidden border-2 border-white/25 bg-[#1E182B] shrink-0 shadow-2xl flex items-center justify-center">
                <SafeImg
                  src={avatarUrl || heroBg}
                  alt={cr?.name || ''}
                  className="w-full h-full object-cover object-top"
                  fallback={<UserRound className="w-9 h-9 text-white/30" />}
                />
              </div>
              <div className="min-w-0 space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <h1 className="text-xl md:text-2xl font-bold text-white tracking-tight">
                    {cr?.name || (detailLoading ? '加载中…' : '博主主页')}
                  </h1>
                  {cr ? (
                    <span className="px-2.5 py-0.5 rounded-full text-xs bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                      {cr.item_count ?? detailWorks.length} 部作品
                    </span>
                  ) : null}
                  {cr && (cr.measured_seconds ?? 0) > 0 ? (
                    <span className="text-xs text-[var(--text-dim)] tabular-nums">
                      共 {formatTime(cr.measured_seconds ?? 0)}
                    </span>
                  ) : null}
                </div>
                {aliases.length > 0 ? (
                  <div className="text-xs text-[var(--text-dim)] truncate">
                    别名：{aliases.join(' · ')}
                  </div>
                ) : null}
                {bio ? <p className="text-xs text-white/75 max-w-2xl line-clamp-2 leading-relaxed">{bio}</p> : null}
              </div>
            </div>

            {cr ? (
              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <PrimaryCta
                  size="sm"
                  onClick={() =>
                    navigate(
                      `/shorts?mode=cn_clips&creator_id=${cr.id}&creator_name=${encodeURIComponent(cr.name)}`,
                    )
                  }
                  title="像刷短视频一样连续刷这位博主的全部片段（5分钟内完整播放）"
                >
                  <Play className="w-3.5 h-3.5 fill-current" /> 连续刷短片
                </PrimaryCta>
                <GlassCapsule
                  size="sm"
                  active={subscribedIds.has(cr.id)}
                  disabled={busyKey === `sub-${cr.id}`}
                  onClick={() => void handleToggleSub(cr.id, cr.name)}
                >
                  <Bell className="w-3.5 h-3.5" />
                  {subscribedIds.has(cr.id) ? '已关注' : '关注追新'}
                </GlassCapsule>
                {isAdmin ? (
                  <>
                    <GlassCapsule size="sm" onClick={() => void handleSniff(cr.id, cr.name)}>
                      <Magnet className="w-3.5 h-3.5" /> 搜片源
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      disabled={busyKey === `crop-${cr.id}`}
                      onClick={() => void handleCropAvatar(cr)}
                    >
                      <Camera className="w-3.5 h-3.5" /> 换头像
                    </GlassCapsule>
                  </>
                ) : null}
              </div>
            ) : null}
          </div>
        </section>

        {/* Collapsible Editor (hidden by default!) */}
        {isAdmin && showEditDrawer && cr ? (
          <CreatorEditor key={cr.id} creator={cr} changed={invalidateAll} />
        ) : null}

        {/* Works Sort Strip */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            <GlassCapsule
              size="sm"
              active={detailOrder === 'default' && detailSortByDuration}
              onClick={() => {
                setDetailOrder('default');
                setDetailSortByDuration(true);
              }}
            >
              时长最长（优先正片）
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              active={detailOrder === 'latest_source'}
              onClick={() => {
                setDetailOrder('latest_source');
                setDetailSortByDuration(false);
              }}
            >
              最近入库
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              active={detailOrder === 'release'}
              onClick={() => {
                setDetailOrder('release');
                setDetailSortByDuration(false);
              }}
            >
              按日期
            </GlassCapsule>
          </div>
          <span className="text-[11px] text-[var(--text-faint)] tabular-nums">
            共 {detailPages?.pages[0]?.total ?? detailWorks.length} 部
          </span>
        </div>

        {/* Works Grid */}
        {detailLoading ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-video rounded-2xl" />
            ))}
          </div>
        ) : detailError ? (
          <EmptyGlassState
            title="加载失败"
            desc="请检查网络连接后重试。"
            action={<GlassCapsule size="sm" onClick={() => void refetchDetail()}>重试</GlassCapsule>}
          />
        ) : detailWorks.length === 0 ? (
          <EmptyGlassState title="名下暂无可见视频" desc="可能已被移出或当前账号未授权对应媒体库。" />
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {detailWorks.map((w) => {
              const rawThumb = w.fanart || w.poster || '';
              const thumb = rawThumb ? toThumbAssetUrl(transport.resolveMediaUrl(rawThumb), 480) : '';
              const dur = Number(w.duration || (w.runtime ? w.runtime * 60 : 0) || 0);
              const sizeBytes = Number((w as unknown as { file_size?: number }).file_size || 0);
              return (
                <article
                  key={w.id}
                  onClick={() => navigate(`/item/${w.id}`)}
                  className="group rounded-2xl overflow-hidden border border-white/[0.08] bg-[var(--card)] hover:border-[rgba(var(--ink-rgb),0.48)] transition-all cursor-pointer flex flex-col min-w-0"
                >
                  <div className="relative aspect-video bg-[#13101B] overflow-hidden">
                    <SafeImg
                      src={thumb}
                      alt={w.title}
                      className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      fallback={
                        <div className="w-full h-full flex items-center justify-center bg-gradient-to-br from-white/[0.04] to-transparent">
                          <Play className="w-8 h-8 text-white/20" />
                        </div>
                      }
                    />
                    {dur > 0 ? (
                      <span className="absolute bottom-2 right-2 px-1.5 py-0.5 rounded bg-black/75 text-[11px] font-medium text-white tabular-nums">
                        {formatTime(dur)}
                      </span>
                    ) : null}
                  </div>
                  <div className="p-3 flex items-start justify-between gap-2 min-w-0">
                    <div className="min-w-0 flex-1 space-y-1">
                      <h3 className="text-xs font-medium text-white line-clamp-2 leading-snug">{w.title}</h3>
                      {sizeBytes > 0 ? (
                        <div className="text-[10.5px] text-[var(--text-faint)] tabular-nums">
                          {formatBytes(sizeBytes)}
                        </div>
                      ) : null}
                    </div>
                    {isAdmin ? (
                      <div className="flex items-center gap-0.5 shrink-0">
                        <button
                          type="button"
                          title="识别错了？修正归属"
                          onClick={(e) => {
                            e.stopPropagation();
                            void openCorrectionForItem(w.id);
                          }}
                          className="p-1 rounded-lg text-white/35 hover:text-amber-300 hover:bg-white/[0.06] cursor-pointer"
                        >
                          <HelpCircle className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          title="从此博主名下移出（不删文件）"
                          onClick={async (e) => {
                            e.stopPropagation();
                            if (busyKey) return;
                            setBusyKey(`unlink-${w.id}`);
                            try {
                              await unlinkCreatorWorkV1(selectedCreatorId, w.id);
                              pushToast('已移出为散片', 'info');
                              invalidateAll();
                            } catch {
                              pushToast('移出失败', 'danger');
                            } finally {
                              setBusyKey('');
                            }
                          }}
                          className="p-1 rounded-lg text-white/30 hover:text-rose-300 hover:bg-white/[0.06] cursor-pointer"
                        >
                          <X className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    ) : null}
                  </div>
                </article>
              );
            })}
          </div>
        )}

        {hasMoreDetail ? (
          <div className="flex justify-center pt-2">
            <GlassCapsule size="sm" disabled={fetchingMoreDetail} onClick={() => void fetchMoreDetail()}>
              {fetchingMoreDetail ? '加载中…' : '加载更多作品'}
            </GlassCapsule>
          </div>
        ) : null}

        {sniffModal ? (
          <SniffModalView
            modal={sniffModal}
            sources={sniffSources}
            onSourcesChange={setSniffSources}
            onResearch={() => void handleSniff(sniffModal.id, sniffModal.name, sniffSources)}
            onClose={() => {
              sniffGen.current += 1;
              setSniffModal(null);
            }}
            onCopy={async (uri) => {
              const ok = await copyToClipboard(uri);
              pushToast(ok ? '已复制链接' : '复制失败', ok ? 'accent' : 'danger');
            }}
          />
        ) : null}

        {isAdmin && correctionTarget ? (
          <SourceCorrectionSheet
            sourceId={correctionTarget.sourceId}
            availableSources={correctionTarget.options}
            onClose={() => setCorrectionTarget(null)}
            onChanged={invalidateAll}
          />
        ) : null}
      </div>
    );
  }

  // ==================== Main 3-Tab「国产/网黄」View ====================
  return (
    <div className="space-y-5">
      {/* Clean Top Header */}
      <header className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl md:text-2xl font-bold text-white tracking-tight">国产/网黄</h1>
          <div className="inline-flex items-center p-1 rounded-full bg-white/[0.05] border border-white/[0.08]">
            {(
              [
                ['creators', '博主', Sparkles],
                ['videos', '刷片', Film],
                ['hot', '热门网黄', Flame],
              ] as const
            ).map(([key, label, Icon]) => {
              const active = activeTab === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setTab(key)}
                  className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-medium transition-all cursor-pointer ${
                    active
                      ? 'bg-[var(--accent)] text-[var(--on-accent)] shadow-sm'
                      : 'text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative flex-1 lg:w-64">
            <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder={activeTab === 'videos' ? '搜片名或博主…' : '搜博主、别名或账号…'}
              className="w-full pl-8 pr-8 py-1.5 rounded-full text-xs bg-white/[0.05] border border-white/[0.09] text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[rgba(var(--ink-rgb),0.55)]"
            />
            {q ? (
              <button
                type="button"
                onClick={() => setQ('')}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-faint)] hover:text-white cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            ) : null}
          </div>

          {isAdmin ? (
            <GlassCapsule size="sm" active={showManageDrawer} onClick={() => setShowManageDrawer(true)}>
              <SlidersHorizontal className="w-3.5 h-3.5" /> 整理
            </GlassCapsule>
          ) : null}
        </div>
      </header>

      {/* ==================== TAB 1: 博主 ==================== */}
      {activeTab === 'creators' ? (
        <div className="space-y-5">
          {/* Top Stories-Style Avatar Strip (Recently updated & followed) */}
          {!q.trim() && storiesList.length > 0 ? (
            <section className="space-y-2">
              <div className="flex items-center justify-between text-xs text-[var(--text-dim)]">
                <span>最近更新与关注</span>
                <span className="text-[11px] text-[var(--text-faint)] tabular-nums">共 {totalCreators} 位博主</span>
              </div>
              <div className="flex items-center gap-3.5 overflow-x-auto pb-2 scrollbar-thin">
                {storiesList.map((c) => {
                  const av = c.avatar_url
                    ? toThumbAssetUrl(transport.resolveMediaUrl(c.avatar_url), 240)
                    : collectVisualUrls(c, 240)[0] || '';
                  const sub = subscribedIds.has(c.id);
                  return (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => openCreator(c.id)}
                      className="group flex flex-col items-center gap-1.5 shrink-0 w-16 cursor-pointer"
                    >
                      <div
                        className={`w-14 h-14 rounded-full p-[2px] transition-transform duration-300 group-hover:scale-105 ${
                          sub
                            ? 'bg-gradient-to-tr from-[var(--accent)] via-rose-400 to-amber-300'
                            : 'bg-white/15 group-hover:bg-white/30'
                        }`}
                      >
                        <div className="w-full h-full rounded-full overflow-hidden bg-[#161120] border-2 border-[#0E0B14] flex items-center justify-center">
                          <SafeImg
                            src={av}
                            alt={c.name}
                            className="w-full h-full object-cover object-top"
                            fallback={
                              <span className="text-xs font-semibold text-white/50">
                                {c.name.slice(0, 2)}
                              </span>
                            }
                          />
                        </div>
                      </div>
                      <span className="text-[11px] text-white/80 group-hover:text-white truncate w-full text-center">
                        {c.name}
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>
          ) : null}

          {/* Minimal Sort Strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <GlassCapsule size="sm" active={creatorSort === 'count_desc'} onClick={() => setCreatorSort('count_desc')}>
                作品最多
              </GlassCapsule>
              <GlassCapsule
                size="sm"
                active={creatorSort === 'latest_source'}
                onClick={() => setCreatorSort('latest_source')}
              >
                最近入库
              </GlassCapsule>
              <GlassCapsule
                size="sm"
                active={creatorSort === 'random'}
                onClick={() => {
                  setCreatorSort('random');
                  setShuffleSeed((s) => s + 1);
                }}
              >
                <Shuffle className="w-3.5 h-3.5" /> 随机逛逛
              </GlassCapsule>
            </div>
            <button
              type="button"
              onClick={() => setTab('videos')}
              className="text-xs text-[var(--ink)] hover:underline cursor-pointer"
            >
              不按人找，直接去刷片 →
            </button>
          </div>

          {/* Influencer Grid */}
          {creatorsLoading ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4 gap-4">
              {Array.from({ length: 8 }).map((_, i) => (
                <SkeletonBlock key={i} className="aspect-[16/12] rounded-2xl" />
              ))}
            </div>
          ) : creatorsError ? (
            <EmptyGlassState
              title="暂时无法加载博主列表"
              desc="请检查服务连接后重试。"
              action={<GlassCapsule size="sm" onClick={() => void refetchCreators()}>重新加载</GlassCapsule>}
            />
          ) : creators.length === 0 ? (
            <EmptyGlassState
              title={q.trim() ? '没有找到匹配的博主' : '还没有识别到博主'}
              desc={q.trim() ? '可以换个关键词，或切换到「刷片」直接搜视频。' : '你可以直接去「刷片」看全部视频，或在右上角点「整理」一键提取博主。'}
              action={
                <div className="flex gap-2">
                  <PrimaryCta size="sm" onClick={() => setTab('videos')}>去刷片</PrimaryCta>
                  {isAdmin ? <GlassCapsule size="sm" onClick={() => setShowManageDrawer(true)}>智能整理</GlassCapsule> : null}
                </div>
              }
            />
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4 gap-4">
              {creators.map((c) => (
                <InfluencerCard
                  key={c.id}
                  creator={c}
                  isSubscribed={subscribedIds.has(c.id)}
                  busy={busyKey === `sub-${c.id}`}
                  isAdmin={isAdmin}
                  onOpen={openCreator}
                  onToggleSub={(id, name) => void handleToggleSub(id, name)}
                  onSniff={(id, name) => void handleSniff(id, name)}
                />
              ))}
            </div>
          )}

          {hasMoreCreators ? (
            <div className="flex justify-center pt-2">
              <GlassCapsule size="sm" disabled={fetchingMoreCreators} onClick={() => void fetchMoreCreators()}>
                {fetchingMoreCreators ? '加载中…' : '加载更多博主'}
              </GlassCapsule>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ==================== TAB 2: 刷片（全量视频与散片墙） ==================== */}
      {activeTab === 'videos' ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <GlassCapsule size="sm" active={feedScope === 'all'} onClick={() => setFeedScope('all')}>
                全部视频
              </GlassCapsule>
              <GlassCapsule size="sm" active={feedScope === 'unassigned'} onClick={() => setFeedScope('unassigned')}>
                仅看散片
              </GlassCapsule>
              <span className="mx-1 text-white/15">|</span>
              <GlassCapsule size="sm" active={feedLength === 'all'} onClick={() => setFeedLength('all')}>
                不限时长
              </GlassCapsule>
              <GlassCapsule size="sm" active={feedLength === 'long'} onClick={() => setFeedLength('long')}>
                长片正片 (&gt;10分)
              </GlassCapsule>
              <GlassCapsule size="sm" active={feedLength === 'short'} onClick={() => setFeedLength('short')}>
                短片段
              </GlassCapsule>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <GlassCapsule size="sm" active={feedSort === 'latest'} onClick={() => setFeedSort('latest')}>
                最近入库
              </GlassCapsule>
              <GlassCapsule size="sm" active={feedSort === 'duration_desc'} onClick={() => setFeedSort('duration_desc')}>
                <Clock className="w-3.5 h-3.5" /> 时长最长
              </GlassCapsule>
              <GlassCapsule
                size="sm"
                active={feedSort === 'random'}
                onClick={() => {
                  setFeedSort('random');
                  setFeedShuffleSeed((s) => s + 1);
                }}
              >
                <Shuffle className="w-3.5 h-3.5" /> 随机刷
              </GlassCapsule>
              <span className="ml-1 text-[11px] text-[var(--text-faint)] tabular-nums">共 {totalFeed} 部</span>
            </div>
          </div>

          {feedLoading ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
              {Array.from({ length: 12 }).map((_, i) => (
                <SkeletonBlock key={i} className="aspect-video rounded-2xl" />
              ))}
            </div>
          ) : feedError ? (
            <EmptyGlassState
              title="暂时无法加载视频列表"
              desc="请稍后重试。"
              action={<GlassCapsule size="sm" onClick={() => void refetchFeed()}>重新加载</GlassCapsule>}
            />
          ) : feedItems.length === 0 ? (
            <EmptyGlassState
              title="当前条件下没有视频"
              desc="试试放宽时长或切换回「全部视频」。"
              action={
                <GlassCapsule
                  size="sm"
                  onClick={() => {
                    setFeedScope('all');
                    setFeedLength('all');
                    setQ('');
                  }}
                >
                  重置筛选
                </GlassCapsule>
              }
            />
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
              {feedItems.map((it) => {
                const thumb = it.poster ? toThumbAssetUrl(transport.resolveMediaUrl(it.poster), 480) : '';
                return (
                  <article
                    key={it.id}
                    onClick={() => navigate(`/item/${it.id}`)}
                    className="group rounded-2xl overflow-hidden border border-white/[0.08] bg-[var(--card)] hover:border-[rgba(var(--ink-rgb),0.48)] transition-all cursor-pointer flex flex-col min-w-0"
                  >
                    <div className="relative aspect-video bg-[#13101B] overflow-hidden">
                      <SafeImg
                        src={thumb}
                        alt={it.title}
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                        fallback={
                          <div className="w-full h-full flex items-center justify-center bg-gradient-to-br from-white/[0.04] to-transparent">
                            <Play className="w-8 h-8 text-white/20" />
                          </div>
                        }
                      />
                      {it.resolution ? (
                        <span className="absolute top-2 left-2 px-1.5 py-0.5 rounded bg-black/70 text-[10px] font-semibold text-white/90">
                          {it.resolution}
                        </span>
                      ) : null}
                      {it.duration_sec > 0 ? (
                        <span className="absolute bottom-2 right-2 px-1.5 py-0.5 rounded bg-black/75 text-[11px] font-medium text-white tabular-nums">
                          {formatTime(it.duration_sec)}
                        </span>
                      ) : null}
                    </div>
                    <div className="p-3 space-y-2 flex-1 flex flex-col justify-between min-w-0">
                      <h3 className="text-xs font-medium text-white line-clamp-2 leading-snug">{it.title}</h3>
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        {it.creators.length > 0 ? (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              openCreator(it.creators[0].id);
                            }}
                            className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] hover:brightness-110 truncate max-w-[160px] cursor-pointer"
                          >
                            {it.creators[0].name}
                          </button>
                        ) : (
                          <span className="text-[var(--text-faint)]">散片</span>
                        )}
                        <div className="flex items-center gap-1.5 shrink-0">
                          {it.file_size > 0 ? (
                            <span className="text-[10.5px] text-[var(--text-faint)] tabular-nums">
                              {formatBytes(it.file_size)}
                            </span>
                          ) : null}
                          {isAdmin ? (
                            <button
                              type="button"
                              title="识别错了？修正归属"
                              onClick={(e) => {
                                e.stopPropagation();
                                void openCorrectionForItem(it.id);
                              }}
                              className="p-1 rounded-full text-white/40 hover:text-amber-300 hover:bg-white/[0.08] cursor-pointer"
                            >
                              <HelpCircle className="w-3.5 h-3.5" />
                            </button>
                          ) : null}
                          {isAdmin && !it.has_creator ? (
                            <button
                              type="button"
                              title="顺手归到某位博主名下"
                              onClick={(e) => {
                                e.stopPropagation();
                                setAssignModalItem(it);
                              }}
                              className="p-1 rounded-full text-white/45 hover:text-[var(--ink)] hover:bg-white/[0.08] cursor-pointer"
                            >
                              <UserPlus className="w-3.5 h-3.5" />
                            </button>
                          ) : null}
                        </div>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}

          {hasMoreFeed ? (
            <div className="flex justify-center pt-2">
              <GlassCapsule size="sm" disabled={fetchingMoreFeed} onClick={() => void fetchMoreFeed()}>
                {fetchingMoreFeed ? '加载中…' : '加载更多视频'}
              </GlassCapsule>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ==================== TAB 3: 热门网黄 ==================== */}
      {activeTab === 'hot' ? (
        <CreatorDiscoverView
          embedded
          isAdmin={isAdmin}
          externalSearch={q}
          onOpenOwnedCreator={(id) => openCreator(id)}
        />
      ) : null}

      {/* ==================== 整理抽屉（管理员按需展开，平时完全不可见） ==================== */}
      {isAdmin && showManageDrawer ? (
        <div
          className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex justify-end"
          onClick={() => setShowManageDrawer(false)}
        >
          <div
            className="w-full max-w-lg h-full bg-[#13101B] border-l border-white/[0.1] p-5 overflow-y-auto space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-base font-bold text-white">整理国产/网黄库</h2>
                <p className="text-xs text-[var(--text-dim)] mt-0.5">
                  仅整理归属与封面，绝不删除任何原视频文件
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowManageDrawer(false)}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-4 space-y-3">
              <div className="space-y-1">
                <div className="text-sm font-semibold text-white">一键智能整理与补图</div>
                <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                  自动剥离广告与水印伪名、从长目录名中精准提取真实博主、合并同人变体、同步热门网黄头像，并为本地视频补齐高清封面与人脸头像。
                </p>
              </div>
              <PrimaryCta
                size="sm"
                disabled={reorganizing}
                onClick={() => void handleRunSmartReorganize()}
              >
                <RefreshCw className={`w-3.5 h-3.5 ${reorganizing ? 'animate-spin' : ''}`} />
                {reorganizing ? '正在智能整理…' : '立即智能整理'}
              </PrimaryCta>
              {lastReorg ? (
                <div className="grid grid-cols-3 gap-2 pt-2 border-t border-white/[0.07] text-center text-xs">
                  <div className="rounded-xl bg-white/[0.04] p-2">
                    <div className="text-white font-bold tabular-nums">{lastReorg.summary.removed_garbage}</div>
                    <div className="text-[10px] text-[var(--text-dim)]">清理伪名</div>
                  </div>
                  <div className="rounded-xl bg-white/[0.04] p-2">
                    <div className="text-white font-bold tabular-nums">{lastReorg.summary.rescued_creators}</div>
                    <div className="text-[10px] text-[var(--text-dim)]">识别博主</div>
                  </div>
                  <div className="rounded-xl bg-white/[0.04] p-2">
                    <div className="text-white font-bold tabular-nums">
                      {lastReorg.summary.covers_generated + lastReorg.summary.avatars_generated}
                    </div>
                    <div className="text-[10px] text-[var(--text-dim)]">补齐封面/头像</div>
                  </div>
                </div>
              ) : null}
            </div>

            <CreatorMaintenance changed={invalidateAll} />
          </div>
        </div>
      ) : null}

      {/* Quick Assign Modal for unassigned videos */}
      {assignModalItem ? (
        <div
          className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setAssignModalItem(null)}
        >
          <div
            className="w-full max-w-md rounded-2xl border border-white/[0.1] bg-[#15111E] p-4 space-y-3"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-sm font-semibold text-white">归入博主名下</div>
                <div className="text-[11px] text-[var(--text-dim)] truncate">{assignModalItem.title}</div>
              </div>
              <button
                type="button"
                onClick={() => setAssignModalItem(null)}
                className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <input
              type="text"
              value={assignFilter}
              onChange={(e) => setAssignFilter(e.target.value)}
              placeholder="输入博主名筛选…"
              className="w-full px-3 py-2 rounded-xl text-xs bg-white/[0.05] border border-white/[0.1] text-white"
            />
            <div className="max-h-60 overflow-y-auto space-y-1">
              {(quickCreators?.items ?? [])
                .filter((c) => !assignFilter.trim() || c.name.toLowerCase().includes(assignFilter.trim().toLowerCase()))
                .slice(0, 40)
                .map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    disabled={Boolean(busyKey)}
                    onClick={() => void handleAssignItem(c.id, c.name)}
                    className="w-full flex items-center justify-between px-3 py-2 rounded-xl hover:bg-white/[0.08] text-left text-xs text-white cursor-pointer"
                  >
                    <span className="truncate">{c.name}</span>
                    <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{c.item_count} 部</span>
                  </button>
                ))}
            </div>
          </div>
        </div>
      ) : null}

      {sniffModal ? (
        <SniffModalView
          modal={sniffModal}
          sources={sniffSources}
          onSourcesChange={setSniffSources}
          onResearch={() => void handleSniff(sniffModal.id, sniffModal.name, sniffSources)}
          onClose={() => {
            sniffGen.current += 1;
            setSniffModal(null);
          }}
          onCopy={async (uri) => {
            const ok = await copyToClipboard(uri);
            pushToast(ok ? '已复制链接' : '复制失败', ok ? 'accent' : 'danger');
          }}
        />
      ) : null}

      {isAdmin && correctionTarget ? (
        <SourceCorrectionSheet
          sourceId={correctionTarget.sourceId}
          availableSources={correctionTarget.options}
          onClose={() => setCorrectionTarget(null)}
          onChanged={invalidateAll}
        />
      ) : null}
    </div>
  );
};

const SniffModalView: React.FC<{
  modal: { id: number; name: string; loading: boolean; data: CreatorSniffResponse | null; error: string };
  sources: string[];
  onSourcesChange: (ids: string[]) => void;
  onResearch: () => void;
  onClose: () => void;
  onCopy: (uri: string) => void;
}> = ({ modal, sources, onSourcesChange, onResearch, onClose, onCopy }) => {
  const items = modal.data?.items ?? [];
  return (
    <div
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl max-h-[82vh] rounded-2xl border border-white/[0.1] bg-[#15111E] p-5 flex flex-col gap-3"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-bold text-white">搜片源 · {modal.name}</h3>
            {modal.data?.queries?.length ? (
              <p className="text-[11px] text-[var(--text-dim)]">检索词：{modal.data.queries.join(' · ')}</p>
            ) : null}
          </div>
          <button type="button" onClick={onClose} className="p-1.5 rounded-full hover:bg-white/10 text-white/60 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex flex-wrap items-start justify-between gap-2 rounded-xl bg-white/[0.03] border border-white/[0.08] px-3 py-2">
          <div className="min-w-0 flex-1">
            <PublicSources value={sources} onChange={onSourcesChange} />
          </div>
          <GlassCapsule size="sm" disabled={modal.loading} onClick={onResearch}>
            <RefreshCw className={`w-3 h-3 ${modal.loading ? 'animate-spin' : ''}`} />
            {modal.loading ? '搜索中…' : '重新搜索'}
          </GlassCapsule>
        </div>

        <div className="overflow-y-auto space-y-2 pr-1">
          <SourceReportList rows={modal.data?.source_report} />
          <CreatorSourceNotice failed={modal.data?.failed_sources} hasItems={items.length > 0} />
          {modal.loading ? (
            <div className="py-10 text-center text-xs text-[var(--text-dim)]">正在搜索可用片源…</div>
          ) : modal.error ? (
            <div className="p-3 rounded-xl bg-rose-500/10 text-xs text-rose-200">{modal.error}</div>
          ) : items.length === 0 ? (
            <EmptyGlassState title="暂未找到可用磁力或直链" desc="可尝试复制艺名手动搜索，或检查网络代理配置。" />
          ) : (
            items.map((it, idx) => (
              <div
                key={`${it.uri}-${idx}`}
                className="p-3 rounded-xl bg-white/[0.04] border border-white/[0.08] flex items-center justify-between gap-3"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="text-xs font-medium text-white line-clamp-2">{it.title || it.label || it.uri}</div>
                  <div className="flex flex-wrap items-center gap-1.5 text-[10.5px] text-[var(--text-dim)]">
                    {it.size_text ? <span>{it.size_text}</span> : null}
                    {it.source ? <span>· {it.source}</span> : null}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {/^(magnet:|ed2k:)/i.test(String(it.uri || '')) ? <CreatorDownload item={it} /> : null}
                  <GlassCapsule size="sm" onClick={() => onCopy(it.uri)}>
                    <Copy className="w-3 h-3" /> 复制
                  </GlassCapsule>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
