import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  Bell,
  BellOff,
  Check,
  CheckCircle2,
  Clapperboard,
  Copy,
  ExternalLink,
  Flame,
  HelpCircle,
  Loader2,
  Lock,
  Magnet,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Shuffle,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { copyToClipboard } from '@/utils/clipboard';
import {
  fetchDramaHubV1,
  inspectCatalogDramaEpisodesV1,
  markCatalogDramaSeenV1,
  markLocalDramaSeenV1,
  refreshDramaBoardsV1,
  renameDramaSeriesV1,
  retryDramaBoardV1,
  sniffDramaResourcesV1,
  toggleCatalogDramaFollowV1,
  toggleDramaBoardsEnabledV1,
  toggleLocalDramaFollowV1,
  type CreatorSniffItem,
  type CreatorSniffResponse,
  type DramaHubCard,
  type DramaLibraryEpisode,
  type DramaLibraryItem,
  type DramaLibraryVersion,
} from '@/api/averaV1';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';
import { CreatorDownload } from '@/components/downloads/RadarDownload';
import { resourceLabel } from '@/components/downloads/SaveResource';
import { PublicSources, SourceReportList } from '@/components/media/DiscoverySources';
import { CreatorSourceNotice } from '@/components/SiteRepairLink';
import { SourceCorrectionSheet, type SourceOptionItem } from '@/components/media/SourceCorrectionSheet';
import { ShortDramaView } from '@/components/media/ShortDramaView';
import { useMemoryAccess } from '@/components/PersonalMemory';
import { useApp } from '@/state/appStore';

type DramaTab = 'library' | 'hot' | 'updates';
type HotFilter = 'all' | 'serial' | 'complete' | 'following' | 'owned';
type HotSort = 'hot' | 'recent' | 'random';

const POSTER_GRADIENTS = [
  'from-rose-950/90 via-[#251329] to-[#110D19]',
  'from-violet-950/90 via-[#1B1330] to-[#110D19]',
  'from-amber-950/85 via-[#25171C] to-[#110D19]',
  'from-fuchsia-950/85 via-[#21132B] to-[#110D19]',
  'from-indigo-950/90 via-[#14172C] to-[#110D19]',
];

function pickPosterGradient(seed: string): string {
  let h = 0;
  for (let i = 0; i < seed.length; i += 1) h = (h * 31 + seed.charCodeAt(i)) >>> 0;
  return POSTER_GRADIENTS[h % POSTER_GRADIENTS.length];
}

function formatSec(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
    : `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
}

function canPlayVersion(v: DramaLibraryVersion | null | undefined): v is DramaLibraryVersion {
  return Boolean(v && v.online && v.item_id > 0 && v.source_id > 0);
}

function buildPlayUrl(dramaKey: string, v: DramaLibraryVersion): string {
  const qs = new URLSearchParams({ key: v.file_key || `f${v.source_id}`, drama: dramaKey });
  if (v.position > 0 && !v.finished) qs.set('t', String(Math.floor(v.position)));
  return `/play/${v.item_id}?${qs.toString()}`;
}

function groupSeasons(episodes: DramaLibraryEpisode[]) {
  const out: Array<{ season: number; list: DramaLibraryEpisode[] }> = [];
  const idx = new Map<number, number>();
  for (const ep of episodes) {
    const pos = idx.get(ep.season);
    if (pos !== undefined) out[pos].list.push(ep);
    else {
      idx.set(ep.season, out.length);
      out.push({ season: ep.season, list: [ep] });
    }
  }
  return out;
}

function progLabel(v: DramaLibraryVersion): string {
  if (!v.online) return '离线';
  if (v.finished) return '已看完';
  if (v.position > 0) return `看到 ${formatSec(v.position)}`;
  return '';
}

const DramaPosterCard: React.FC<{
  url?: string;
  title: string;
  subtitle?: string;
  className?: string;
}> = ({ url, title, subtitle, className = '' }) => {
  const [broken, setBroken] = useState(false);
  const resolved = url ? transport.resolveMediaUrl(url) : '';
  useEffect(() => setBroken(false), [resolved]);

  if (resolved && !broken) {
    return (
      <img
        src={resolved}
        alt={title}
        loading="lazy"
        onLoad={(e) => {
          if (e.currentTarget.naturalWidth === 0) setBroken(true);
        }}
        onError={() => setBroken(true)}
        className={`w-full h-full object-cover object-[50%_18%] ${className}`}
      />
    );
  }
  return (
    <div
      className={`w-full h-full bg-gradient-to-br ${pickPosterGradient(title)} p-3.5 flex flex-col justify-between select-none ${className}`}
    >
      <div className="flex items-center justify-between text-[10px] text-white/45">
        <Clapperboard className="w-4 h-4 opacity-70" />
        <span>短剧</span>
      </div>
      <div className="space-y-1.5">
        <div className="h-0.5 w-6 rounded-full bg-[var(--ink)]/80" />
        <div className="text-sm sm:text-base font-bold text-white/95 leading-snug line-clamp-3 break-words">
          {title}
        </div>
        {subtitle ? <div className="text-[10.5px] text-white/55 truncate">{subtitle}</div> : null}
      </div>
    </div>
  );
};

export const DramasPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { series: paramSeries = '' } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const { authUser, pushToast } = useApp();
  const { enabled: memoryEnabled, scope: memoryScope } = useMemoryAccess();
  const isAdmin = authUser?.role === 'admin';

  const rawTab = (searchParams.get('tab') || '').toLowerCase();
  const selectedSeriesKey = paramSeries || searchParams.get('series') || '';

  const [hotFilter, setHotFilter] = useState<HotFilter>('all');
  const [hotSort, setHotSort] = useState<HotSort>('hot');
  const [shuffleNonce, setShuffleNonce] = useState(0);
  const [q, setQ] = useState(() => searchParams.get('q') || '');
  const [busyKey, setBusyKey] = useState('');
  const [manageDrawerOpen, setManageDrawerOpen] = useState(false);
  const [customFeedsExpanded, setCustomFeedsExpanded] = useState(false);
  const [publicSources, setPublicSources] = useState<string[]>(['sukebei']);

  // Rename state for local series detail
  const [renaming, setRenaming] = useState(false);
  const [renameDraft, setRenameDraft] = useState('');

  // Source correction sheet from episode card
  const [correctionTarget, setCorrectionTarget] = useState<{
    sourceId: number;
    options: SourceOptionItem[];
  } | null>(null);

  // Hot drama profile & inline sniff modal
  const [activeHotCard, setActiveHotCard] = useState<DramaHubCard | null>(null);
  const [profileSniff, setProfileSniff] = useState<{
    title: string;
    loading: boolean;
    data: CreatorSniffResponse | null;
    error: string;
  } | null>(null);
  const sniffGenRef = useRef(0);

  const hubQuery = useQuery({
    queryKey: [
      'v1-drama-hub',
      memoryScope,
      hotFilter,
      hotSort,
      hotSort === 'random' ? shuffleNonce : 0,
      q.trim(),
    ],
    enabled: memoryEnabled,
    queryFn: () =>
      fetchDramaHubV1({
        filter: hotFilter,
        sort: hotSort,
        q: q.trim(),
      }),
    staleTime: hotSort === 'random' ? 0 : 20_000,
    placeholderData: (prev, prior) =>
      hotSort !== 'random' && prior?.queryKey[1] === memoryScope ? prev : undefined,
  });

  const hub = hubQuery.data;
  const libraryItems = hub?.library_items ?? [];
  const hotItems = hub?.hot_items ?? [];
  const updates = hub?.updates ?? [];
  const boardsMeta = hub?.boards_meta;

  // Auto-pick sensible default tab: if user has local dramas, show library; otherwise jump straight to hot!
  const activeTab: DramaTab = useMemo(() => {
    if (rawTab === 'library' || rawTab === 'hot' || rawTab === 'updates') return rawTab;
    if (hub && libraryItems.length === 0 && hotItems.length > 0) return 'hot';
    return 'library';
  }, [rawTab, hub, libraryItems.length, hotItems.length]);

  const setTab = (tab: DramaTab) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', tab);
    next.delete('series');
    setSearchParams(next);
  };

  const openLocalSeries = (key: string) => {
    setRenaming(false);
    navigate(`/dramas/${key}`);
  };

  const closeLocalSeries = () => {
    setRenaming(false);
    navigate('/dramas?tab=library');
  };

  const invalidateDramaQueries = () => {
    for (const k of ['v1-drama-hub', 'discover-hub-dramas', 'discover-hub-dramas-library', 'browse', 'home']) {
      void qc.invalidateQueries({ queryKey: [k] });
    }
  };

  // Match `/dramas/:series` or legacy `/library/dramas/item-123` or `catalog-xxx`
  const selectedLocalDrama = useMemo(() => {
    if (!selectedSeriesKey) return null;
    return (
      libraryItems.find(
        (d) =>
          d.key === selectedSeriesKey ||
          (selectedSeriesKey.startsWith('item-') &&
            d.episodes.some((ep) => ep.versions.some((v) => String(v.item_id) === selectedSeriesKey.slice(5)))),
      ) || null
    );
  }, [selectedSeriesKey, libraryItems]);

  useEffect(() => {
    if (selectedSeriesKey.startsWith('item-') && selectedLocalDrama) {
      navigate(`/dramas/${selectedLocalDrama.key}`, { replace: true });
    } else if (hub && !selectedLocalDrama && /^item-[1-9]\d*$/.test(selectedSeriesKey)) {
      navigate(`/item/${selectedSeriesKey.slice(5)}`, { replace: true });
    }
  }, [hub, selectedSeriesKey, selectedLocalDrama, navigate]);

  // Keep modal card fresh after refetch
  const currentHotCard = useMemo(() => {
    if (!activeHotCard) return null;
    return (
      hotItems.find((h) => h.key === activeHotCard.key) ||
      updates.find((h) => h.key === activeHotCard.key) ||
      activeHotCard
    );
  }, [activeHotCard, hotItems, updates]);

  useEffect(() => {
    if (!activeHotCard) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setActiveHotCard(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [activeHotCard]);

  const handleSniffTitle = async (title: string) => {
    const clean = title.trim();
    if (!clean) return;
    const gen = ++sniffGenRef.current;
    setProfileSniff({ title: clean, loading: true, data: null, error: '' });
    try {
      const res = await sniffDramaResourcesV1({
        title: clean,
        public_sources: publicSources,
        limit: 20,
      });
      if (gen !== sniffGenRef.current) return;
      setProfileSniff({ title: clean, loading: false, data: res, error: '' });
    } catch (e) {
      if (gen !== sniffGenRef.current) return;
      setProfileSniff({
        title: clean,
        loading: false,
        data: null,
        error: e instanceof Error ? e.message : '暂时未找到可用片源，可稍后重试',
      });
    }
  };

  const openHotModal = (card: DramaHubCard, autoSniff = false) => {
    setActiveHotCard(card);
    if (profileSniff?.title !== card.title) {
      sniffGenRef.current += 1;
      setProfileSniff(null);
    }
    if (autoSniff) {
      void handleSniffTitle(card.title);
    }
  };

  const handleToggleLocalFollow = async (drama: DramaLibraryItem) => {
    if (busyKey) return;
    setBusyKey(`lfollow-${drama.key}`);
    try {
      await toggleLocalDramaFollowV1(drama.key, !drama.following);
      pushToast(drama.following ? `已取消在看「${drama.title}」` : `已加入在看「${drama.title}」`, 'accent');
      invalidateDramaQueries();
    } catch {
      pushToast('更新在看状态失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleMarkLocalSeen = async (drama: DramaLibraryItem) => {
    if (busyKey) return;
    setBusyKey(`lseen-${drama.key}`);
    try {
      await markLocalDramaSeenV1(drama.key, drama.revision);
      pushToast('已清除新集提醒', 'info');
      invalidateDramaQueries();
    } catch {
      pushToast('清除提醒失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleToggleHotFollow = async (card: DramaHubCard) => {
    if (busyKey) return;
    setBusyKey(`hfollow-${card.key}`);
    try {
      const nextFollow = !card.following;
      if (card.following_key) {
        await toggleCatalogDramaFollowV1(card.following_key, nextFollow);
      } else if (card.local_key) {
        await toggleLocalDramaFollowV1(card.local_key, nextFollow);
      }
      pushToast(nextFollow ? `已追更「${card.title}」` : `已取消追更「${card.title}」`, nextFollow ? 'accent' : 'info');
      invalidateDramaQueries();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '更新追更状态失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleMarkHotSeen = async (card: DramaHubCard) => {
    if (busyKey) return;
    setBusyKey(`hseen-${card.key}`);
    try {
      if (card.following_key && card.revision > 0) {
        await markCatalogDramaSeenV1(card.following_key, card.revision);
      }
      if (card.local_key) {
        const local = libraryItems.find((x) => x.key === card.local_key);
        if (local && local.unread > 0) {
          await markLocalDramaSeenV1(local.key, local.revision);
        }
      }
      pushToast('已标记已读', 'info');
      invalidateDramaQueries();
    } catch {
      pushToast('标记已读失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleInspectEpisodes = async (card: DramaHubCard) => {
    if (!card.following_key || busyKey) return;
    setBusyKey(`inspect-${card.key}`);
    try {
      await inspectCatalogDramaEpisodesV1(card.following_key, true);
      pushToast('已核对最新集数目录', 'accent');
      invalidateDramaQueries();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '暂时无法核对该剧目录', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleRenameLocal = async (drama: DramaLibraryItem) => {
    const trimmed = renameDraft.trim();
    if (!trimmed || trimmed === drama.title || busyKey) return;
    setBusyKey(`rename-${drama.key}`);
    try {
      const res = await renameDramaSeriesV1(drama.key, trimmed);
      pushToast(`已修正剧名为「${res.title}」（已锁定，复扫不会覆盖）`, 'accent');
      setRenaming(false);
      invalidateDramaQueries();
      if (res.new_key && res.new_key !== drama.key) {
        navigate(`/dramas/${res.new_key}`, { replace: true });
      }
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '修改剧名失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleRefreshBoards = async () => {
    if (!isAdmin || busyKey) return;
    setBusyKey('refresh-boards');
    try {
      if (boardsMeta && !boardsMeta.enabled) {
        await toggleDramaBoardsEnabledV1(true);
      }
      await refreshDramaBoardsV1();
      pushToast('已触发热门短剧更新，榜单与海报正在同步', 'accent');
      invalidateDramaQueries();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '刷新热榜失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const filteredLibraryItems = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return libraryItems;
    return libraryItems.filter(
      (d) =>
        d.title.toLowerCase().includes(needle) ||
        (d.note || '').toLowerCase().includes(needle) ||
        (d.genre || '').toLowerCase().includes(needle),
    );
  }, [libraryItems, q]);

  const filteredUpdates = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return updates;
    return updates.filter((u) => u.title.toLowerCase().includes(needle));
  }, [updates, q]);

  const heroContinueDrama = useMemo(() => {
    if (q.trim() || libraryItems.length === 0) return null;
    return (
      libraryItems.find((d) => canPlayVersion(d.resume)) ||
      libraryItems.find((d) => canPlayVersion(d.next)) ||
      libraryItems.find((d) => canPlayVersion(d.first)) ||
      libraryItems[0]
    );
  }, [libraryItems, q]);

  if (!memoryEnabled) {
    return (
      <section className="rounded-3xl glass-card edge-light p-8 text-center space-y-2.5 max-w-lg mx-auto my-8">
        <div className="w-11 h-11 mx-auto rounded-2xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center text-[var(--ink)]">
          <Lock className="w-5 h-5" />
        </div>
        <h2 className="text-base font-bold text-white">短剧频道已暂停显示</h2>
        <p className="text-xs text-[var(--text-dim)]">当前处于锁屏或未登录状态，登录后即可继续追剧。</p>
      </section>
    );
  }

  // ==================== 整剧详情页视图 (`/dramas/:series`) ====================
  if (selectedSeriesKey) {
    const drama = selectedLocalDrama;
    const primaryTarget = drama ? drama.resume ?? drama.next ?? drama.first : null;
    const playablePrimary = canPlayVersion(primaryTarget) ? primaryTarget : null;
    const playCtaText = !playablePrimary
      ? ''
      : playablePrimary === drama?.resume
        ? `继续看 ${playablePrimary.episode_label}${playablePrimary.position > 0 && !playablePrimary.finished ? ` · ${formatSec(playablePrimary.position)}` : ''}`
        : playablePrimary === drama?.next
          ? `看下一集 · ${playablePrimary.episode_label}`
          : `开始播放 · ${playablePrimary.episode_label}`;
    const seasons = drama ? groupSeasons(drama.episodes) : [];

    return (
      <div className="space-y-6 pb-8">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <button
            type="button"
            onClick={closeLocalSeries}
            className="inline-flex items-center gap-1.5 text-xs text-[var(--text-dim)] hover:text-white cursor-pointer"
          >
            <ArrowLeft className="w-4 h-4" /> 返回短剧
          </button>

          {drama && isAdmin ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <GlassCapsule
                size="sm"
                onClick={() => {
                  setRenameDraft(drama.title);
                  setRenaming((v) => !v);
                }}
              >
                <Pencil className="w-3.5 h-3.5" /> 修正剧名
              </GlassCapsule>
              <GlassCapsule
                size="sm"
                onClick={() => {
                  const matchedHot = hotItems.find((h) => h.local_key === drama.key) || {
                    key: drama.directory_key || drama.key,
                    merged_keys: [],
                    title: drama.title,
                    poster_url: drama.poster_url || '',
                    cover_state: drama.poster_url ? 'ready' : 'missing',
                    status: drama.status || `片库已有 ${drama.total} 集`,
                    reported: drama.listed || drama.total,
                    complete: false,
                    rank: 0,
                    sources: [],
                    episodes: [],
                    following: drama.following,
                    following_key: drama.directory_key || '',
                    revision: 0,
                    new_numbers: [],
                    unread: drama.unread,
                    local_key: drama.key,
                    local_available: drama.available,
                    local_total: drama.total,
                    local_missing: drama.missing,
                    local_resume: drama.resume,
                  };
                  openHotModal(matchedHot, true);
                }}
              >
                <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" /> 找缺集 / 搜片源
              </GlassCapsule>
            </div>
          ) : null}
        </div>

        {hubQuery.isLoading && !drama ? (
          <SkeletonBlock className="h-64 rounded-3xl" />
        ) : !drama ? (
          <EmptyGlassState
            title="暂时找不到这部短剧"
            desc="可能已被改名或移出短剧库，返回短剧频道刷新查看。"
            action={<PrimaryCta size="sm" onClick={closeLocalSeries}>返回短剧</PrimaryCta>}
          />
        ) : (
          <>
            {/* 电影级剧集头图 */}
            <section className="relative rounded-3xl overflow-hidden border border-white/[0.1] bg-[#14101D] p-5 sm:p-6">
              {drama.poster_url ? (
                <div className="pointer-events-none absolute inset-0 opacity-20 blur-2xl scale-110">
                  <img
                    src={transport.resolveMediaUrl(drama.poster_url)}
                    alt=""
                    className="w-full h-full object-cover"
                  />
                </div>
              ) : null}
              <div className="pointer-events-none absolute inset-0 bg-gradient-to-r from-[#120E1B]/95 via-[#120E1B]/85 to-[#120E1B]/70" />

              <div className="relative z-10 flex flex-col sm:flex-row gap-5 items-start">
                <div className="w-28 sm:w-36 aspect-[2/3] rounded-2xl overflow-hidden border border-white/15 shadow-xl shrink-0 bg-[#1B1526]">
                  <DramaPosterCard url={drama.poster_url} title={drama.title} subtitle={drama.year || drama.genre} />
                </div>

                <div className="flex-1 min-w-0 space-y-3">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <h1 className="text-xl sm:text-2xl font-bold text-white leading-tight break-words">
                        {drama.title}
                      </h1>
                      {drama.unread > 0 ? (
                        <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)]">
                          新到 {drama.unread} 集
                        </span>
                      ) : null}
                    </div>
                    <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-dim)] tabular-nums">
                      <span>已收 {drama.total} 集 · {drama.available} 集可播</span>
                      {drama.listed ? <span>· 全剧列出 {drama.listed} 集</span> : null}
                      {drama.year ? <span>· {drama.year}</span> : null}
                      {drama.genre ? <span>· {drama.genre}</span> : null}
                    </div>
                  </div>

                  {drama.missing ? (
                    <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-amber-500/12 border border-amber-400/35 text-xs text-amber-200">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                      <span>{drama.missing}</span>
                    </div>
                  ) : null}

                  {drama.plot ? (
                    <p className="text-xs sm:text-sm text-white/75 leading-relaxed line-clamp-3">{drama.plot}</p>
                  ) : null}

                  {drama.note ? <p className="text-[11.5px] text-[var(--text-dim)]">{drama.note}</p> : null}

                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    {playablePrimary ? (
                      <PrimaryCta size="sm" onClick={() => navigate(buildPlayUrl(drama.key, playablePrimary))}>
                        <Play className="w-3.5 h-3.5 fill-current" /> {playCtaText}
                      </PrimaryCta>
                    ) : null}
                    <GlassCapsule
                      size="sm"
                      active={drama.following}
                      disabled={busyKey === `lfollow-${drama.key}`}
                      onClick={() => void handleToggleLocalFollow(drama)}
                    >
                      {drama.following ? <Bell className="w-3.5 h-3.5" /> : <BellOff className="w-3.5 h-3.5" />}
                      {drama.following ? '在看中' : '加入在看'}
                    </GlassCapsule>
                    {drama.unread > 0 ? (
                      <GlassCapsule
                        size="sm"
                        disabled={busyKey === `lseen-${drama.key}`}
                        onClick={() => void handleMarkLocalSeen(drama)}
                      >
                        <Check className="w-3.5 h-3.5" /> 清除新集提醒
                      </GlassCapsule>
                    ) : null}
                  </div>
                </div>
              </div>
            </section>

            {/* 管理员修正剧名小条（零磁盘改动，自动上锁） */}
            {isAdmin && renaming ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void handleRenameLocal(drama);
                }}
                className="rounded-2xl border border-white/[0.12] bg-white/[0.04] p-4 flex flex-wrap items-center gap-2.5 text-xs"
              >
                <span className="text-white/85 font-medium">修正剧名：</span>
                <input
                  type="text"
                  value={renameDraft}
                  onChange={(e) => setRenameDraft(e.target.value)}
                  maxLength={80}
                  placeholder="输入干净剧名（不改磁盘文件）"
                  className="flex-1 min-w-[180px] px-3 py-1.5 rounded-xl bg-black/35 border border-white/[0.14] text-white focus:outline-none focus:border-[var(--ink)]"
                />
                <PrimaryCta size="sm" type="submit" disabled={!renameDraft.trim() || Boolean(busyKey)}>
                  {busyKey === `rename-${drama.key}` ? '保存中…' : '保存并锁定'}
                </PrimaryCta>
                <GlassCapsule size="sm" type="button" onClick={() => setRenaming(false)}>
                  取消
                </GlassCapsule>
              </form>
            ) : null}

            {/* 网格选集区 */}
            <section className="space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-bold text-white">选集播放</h2>
                <span className="text-[11px] text-[var(--text-faint)] tabular-nums">共 {drama.episodes.length} 集</span>
              </div>

              {seasons.map((group) => (
                <div key={group.season} className="space-y-2">
                  {seasons.length > 1 || group.season > 0 ? (
                    <div className="text-xs font-semibold text-[var(--text-dim)]">
                      {group.season ? `第 ${group.season} 季` : '未标季'}
                    </div>
                  ) : null}
                  <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-2">
                    {group.list.map((ep, idx) => {
                      const epKey = `${group.season}-${ep.number}-${idx}`;
                      if (ep.missing || ep.versions.length === 0) {
                        return (
                          <div
                            key={epKey}
                            className="rounded-xl border border-dashed border-white/[0.12] bg-white/[0.02] px-3 py-2.5 flex items-center justify-between gap-2 text-xs text-[var(--text-faint)]"
                          >
                            <span className="truncate">{ep.label}</span>
                            <span className="text-[10px] text-amber-300/90 shrink-0">缺集</span>
                          </div>
                        );
                      }

                      if (ep.versions.length === 1) {
                        const v = ep.versions[0];
                        const ok = canPlayVersion(v);
                        const prog = progLabel(v);
                        return (
                          <div
                            key={epKey}
                            className={`group relative rounded-xl border transition-all flex items-center justify-between gap-1.5 px-3 py-2.5 ${
                              ok
                                ? v.unread
                                  ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.45)] text-white'
                                  : 'bg-white/[0.05] border-white/[0.09] hover:border-[rgba(var(--ink-rgb),0.5)] text-white'
                                : 'bg-white/[0.02] border-white/[0.06] text-[var(--text-dim)] opacity-60'
                            }`}
                          >
                            <button
                              type="button"
                              disabled={!ok}
                              onClick={() => navigate(buildPlayUrl(drama.key, v))}
                              className="min-w-0 flex-1 text-left space-y-0.5 cursor-pointer disabled:cursor-not-allowed"
                            >
                              <div className="flex items-center gap-1.5 text-xs font-medium">
                                {ok ? <Play className="w-3 h-3 text-[var(--ink)] fill-current shrink-0" /> : null}
                                <span className="truncate">{ep.label}</span>
                                {v.unread ? <span className="text-[10px] text-[var(--ink)] font-bold">新</span> : null}
                              </div>
                              <div className="text-[10.5px] text-[var(--text-dim)] truncate tabular-nums">
                                {[v.where, prog || v.label].filter(Boolean).join(' · ')}
                              </div>
                            </button>
                            {isAdmin ? (
                              <button
                                type="button"
                                title="识别错了？修正此文件归属"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setCorrectionTarget({
                                    sourceId: v.source_id,
                                    options: [{ id: v.source_id, label: `${ep.label} · ${v.label}` }],
                                  });
                                }}
                                className="p-1 rounded-lg text-white/30 hover:text-amber-300 hover:bg-white/10 opacity-0 group-hover:opacity-100 focus:opacity-100 transition-opacity cursor-pointer shrink-0"
                              >
                                <HelpCircle className="w-3.5 h-3.5" />
                              </button>
                            ) : null}
                          </div>
                        );
                      }

                      return (
                        <div
                          key={epKey}
                          className="col-span-full rounded-xl border border-white/[0.09] bg-white/[0.03] p-3 space-y-2"
                        >
                          <div className="flex items-center justify-between text-xs">
                            <span className="font-semibold text-white">{ep.label}</span>
                            <span className="text-[10.5px] text-[var(--text-dim)]">{ep.versions.length} 个版本</span>
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            {ep.versions.map((v, vIdx) => {
                              const ok = canPlayVersion(v);
                              const prog = progLabel(v);
                              return (
                                <button
                                  key={`${v.source_id}-${vIdx}`}
                                  type="button"
                                  disabled={!ok}
                                  onClick={() => navigate(buildPlayUrl(drama.key, v))}
                                  className="px-3 py-1.5 rounded-lg border border-white/[0.12] bg-white/[0.06] hover:bg-white/[0.12] text-xs text-white inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                                >
                                  {ok ? <Play className="w-3 h-3 text-[var(--ink)] fill-current" /> : null}
                                  <span>{v.label || `版本 ${vIdx + 1}`}</span>
                                  {v.where ? <span className="text-[10px] text-[var(--text-faint)]">{v.where}</span> : null}
                                  {prog ? <span className="text-[10px] text-[var(--text-dim)]">{prog}</span> : null}
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ))}
            </section>
          </>
        )}

        {isAdmin && correctionTarget ? (
          <SourceCorrectionSheet
            sourceId={correctionTarget.sourceId}
            availableSources={correctionTarget.options}
            onClose={() => setCorrectionTarget(null)}
            onChanged={invalidateDramaQueries}
          />
        ) : null}

        {currentHotCard ? (
          <DramaProfileModal
            card={currentHotCard}
            isAdmin={isAdmin}
            busyKey={busyKey}
            sniffState={profileSniff?.title === currentHotCard.title ? profileSniff : null}
            onClose={() => setActiveHotCard(null)}
            onOpenLocal={(k) => {
              setActiveHotCard(null);
              openLocalSeries(k);
            }}
            onToggleFollow={() => void handleToggleHotFollow(currentHotCard)}
            onInspect={() => void handleInspectEpisodes(currentHotCard)}
            onSniff={() => void handleSniffTitle(currentHotCard.title)}
            onCopy={async (txt) => {
              const ok = await copyToClipboard(txt);
              pushToast(ok ? '已复制链接' : '复制失败', ok ? 'accent' : 'danger');
            }}
          />
        ) : null}
      </div>
    );
  }

  // ==================== 主 3-Tab「短剧」频道视图 ====================
  return (
    <div className="space-y-5 pb-8">
      {/* 极简顶部导航头 */}
      <header className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl md:text-2xl font-bold text-white tracking-tight">短剧</h1>
          <div className="inline-flex items-center p-1 rounded-full bg-white/[0.05] border border-white/[0.08]">
            {(
              [
                ['library', '在看 / 片库', Clapperboard, libraryItems.length],
                ['hot', '热门短剧', Flame, hub?.hot_total ?? 0],
                ['updates', '追更动态', Bell, hub?.updates_unread ?? 0],
              ] as const
            ).map(([key, label, Icon, badge]) => {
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
                  <span>{label}</span>
                  {key === 'updates' && badge > 0 ? (
                    <span className="px-1.5 py-0.2 rounded-full text-[10px] font-bold bg-rose-500 text-white tabular-nums">
                      {badge}
                    </span>
                  ) : key === 'library' && badge > 0 ? (
                    <span className={`text-[10.5px] tabular-nums ${active ? 'opacity-85' : 'opacity-60'}`}>
                      {badge}
                    </span>
                  ) : null}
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
              placeholder="搜剧名或类型…"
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
            <GlassCapsule size="sm" active={manageDrawerOpen} onClick={() => setManageDrawerOpen(true)}>
              <SlidersHorizontal className="w-3.5 h-3.5" /> 来源
              {boardsMeta && boardsMeta.warning_boards > 0 ? (
                <span className="w-1.5 h-1.5 rounded-full bg-amber-400" />
              ) : null}
            </GlassCapsule>
          ) : null}
        </div>
      </header>

      {/* ==================== TAB 1: 在看 / 片库 ==================== */}
      {activeTab === 'library' ? (
        <div className="space-y-5">
          {hubQuery.isLoading && !hub ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-4">
              {Array.from({ length: 5 }).map((_, i) => (
                <SkeletonBlock key={i} className="aspect-[2/3] rounded-2xl" />
              ))}
            </div>
          ) : filteredLibraryItems.length === 0 ? (
            <EmptyGlassState
              title={q.trim() ? '片库里没有匹配的短剧' : '本地短剧片库还是空的'}
              desc={
                q.trim()
                  ? '试试更换关键词，或者切到「热门短剧」全网搜一下。'
                  : '可以先逛逛「热门短剧」一键找片源下载，或把短剧文件夹添加到短剧片库。'
              }
              action={
                <PrimaryCta size="sm" onClick={() => setTab('hot')}>
                  <Flame className="w-3.5 h-3.5" /> 去逛热门短剧
                </PrimaryCta>
              }
            />
          ) : (
            <>
              {/* 顶部继续追剧横卡 */}
              {heroContinueDrama ? (() => {
                const target = heroContinueDrama.resume ?? heroContinueDrama.next ?? heroContinueDrama.first;
                const playable = canPlayVersion(target) ? target : null;
                return (
                  <section className="relative rounded-3xl overflow-hidden border border-white/[0.1] bg-[#161121] p-4 sm:p-5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
                    <div className="flex items-center gap-4 min-w-0">
                      <div
                        onClick={() => openLocalSeries(heroContinueDrama.key)}
                        className="w-16 sm:w-20 aspect-[2/3] rounded-xl overflow-hidden border border-white/15 shrink-0 cursor-pointer"
                      >
                        <DramaPosterCard url={heroContinueDrama.poster_url} title={heroContinueDrama.title} />
                      </div>
                      <div className="min-w-0 space-y-1">
                        <div className="text-[11px] font-medium text-[var(--ink)] flex items-center gap-1.5">
                          <Sparkles className="w-3 h-3" /> 继续追剧
                        </div>
                        <button
                          type="button"
                          onClick={() => openLocalSeries(heroContinueDrama.key)}
                          className="text-left text-base sm:text-lg font-bold text-white hover:text-[var(--ink)] line-clamp-1 cursor-pointer"
                        >
                          {heroContinueDrama.title}
                        </button>
                        <div className="text-xs text-[var(--text-dim)] tabular-nums">
                          已收 {heroContinueDrama.total} 集 · {heroContinueDrama.available} 集可播
                          {heroContinueDrama.missing ? ` · ${heroContinueDrama.missing}` : ''}
                        </div>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      {playable ? (
                        <PrimaryCta
                          size="sm"
                          onClick={() => navigate(buildPlayUrl(heroContinueDrama.key, playable))}
                        >
                          <Play className="w-3.5 h-3.5 fill-current" />
                          {playable === heroContinueDrama.resume
                            ? `继续看 ${playable.episode_label}`
                            : `播放 ${playable.episode_label}`}
                        </PrimaryCta>
                      ) : null}
                      <GlassCapsule size="sm" onClick={() => openLocalSeries(heroContinueDrama.key)}>
                        全部选集
                      </GlassCapsule>
                    </div>
                  </section>
                );
              })() : null}

              {/* 2:3 竖版本地短剧海报墙 */}
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-4">
                {filteredLibraryItems.map((drama) => {
                  const primary = drama.resume ?? drama.next ?? drama.first;
                  const playable = canPlayVersion(primary) ? primary : null;
                  return (
                    <article
                      key={drama.key}
                      onClick={() => openLocalSeries(drama.key)}
                      className="group rounded-2xl overflow-hidden border border-white/[0.08] bg-[var(--card)] hover:border-[rgba(var(--ink-rgb),0.5)] transition-all duration-300 cursor-pointer flex flex-col min-w-0 shadow-[0_8px_24px_rgba(0,0,0,0.22)]"
                    >
                      <div className="relative aspect-[2/3] w-full overflow-hidden bg-[#15111E]">
                        <DramaPosterCard
                          url={drama.poster_url}
                          title={drama.title}
                          subtitle={`已收 ${drama.total} 集`}
                          className="group-hover:scale-105 transition-transform duration-500"
                        />
                        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/75 via-transparent to-black/20" />
                        <div className="absolute top-2 left-2 flex flex-wrap gap-1">
                          {drama.unread > 0 ? (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500 text-white shadow tabular-nums">
                              新到 {drama.unread} 集
                            </span>
                          ) : drama.following ? (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-black/65 text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)] backdrop-blur-sm">
                              在看
                            </span>
                          ) : null}
                        </div>
                        <div className="absolute bottom-2 inset-x-2.5 flex items-center justify-between gap-1 text-[10.5px]">
                          <span className="px-2 py-0.5 rounded-full bg-black/70 text-white/90 tabular-nums backdrop-blur-sm">
                            已收 {drama.total} 集
                          </span>
                          {drama.missing ? (
                            <span className="px-2 py-0.5 rounded-full bg-amber-500/85 text-slate-950 font-semibold">
                              缺集
                            </span>
                          ) : null}
                        </div>
                      </div>
                      <div className="p-3 space-y-2 flex-1 flex flex-col justify-between min-w-0">
                        <h3 className="text-xs sm:text-sm font-bold text-white line-clamp-2 leading-snug group-hover:text-[var(--ink)] transition-colors">
                          {drama.title}
                        </h3>
                        <div className="flex items-center justify-between gap-1.5 pt-1">
                          {playable ? (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                navigate(buildPlayUrl(drama.key, playable));
                              }}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-[var(--soft)] hover:brightness-110 text-[var(--ink)] text-[11px] font-semibold cursor-pointer truncate"
                            >
                              <Play className="w-2.5 h-2.5 fill-current shrink-0" />
                              <span className="truncate">{playable.episode_label}</span>
                            </button>
                          ) : (
                            <span className="text-[11px] text-[var(--text-faint)]">查看选集</span>
                          )}
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            </>
          )}
        </div>
      ) : null}

      {/* ==================== TAB 2: 热门短剧（跨源合并竖版海报墙） ==================== */}
      {activeTab === 'hot' ? (
        <div className="space-y-4">
          {/* 极简筛选与排序条 */}
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
              {(
                [
                  ['all', '全部'],
                  ['serial', '热播连载'],
                  ['complete', '已完结'],
                  ['following', '我在追'],
                  ['owned', '本地已有'],
                ] as const
              ).map(([k, lbl]) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setHotFilter(k)}
                  className={`px-3 py-1.5 rounded-full text-xs font-medium whitespace-nowrap transition-all cursor-pointer ${
                    hotFilter === k
                      ? 'bg-[var(--accent)] text-[var(--on-accent)] shadow-sm'
                      : 'bg-white/[0.05] text-white/75 hover:text-white hover:bg-white/[0.1] border border-white/[0.07]'
                  }`}
                >
                  {lbl}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <div className="inline-flex items-center p-0.5 rounded-full bg-white/[0.04] border border-white/[0.08]">
                {(
                  [
                    ['hot', '按热度'],
                    ['recent', '最近更新'],
                  ] as const
                ).map(([k, lbl]) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setHotSort(k)}
                    className={`px-2.5 py-1 rounded-full text-[11.5px] font-medium transition-colors cursor-pointer ${
                      hotSort === k ? 'bg-white/15 text-white' : 'text-[var(--text-dim)] hover:text-white'
                    }`}
                  >
                    {lbl}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => {
                    setHotSort('random');
                    setShuffleNonce((n) => n + 1);
                  }}
                  className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11.5px] font-medium transition-colors cursor-pointer ${
                    hotSort === 'random' ? 'bg-[var(--soft)] text-[var(--ink)]' : 'text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  <Shuffle className="w-3 h-3" /> 换一批
                </button>
              </div>

              {isAdmin ? (
                <GlassCapsule
                  size="sm"
                  disabled={busyKey === 'refresh-boards' || Boolean(boardsMeta?.checking)}
                  onClick={() => void handleRefreshBoards()}
                >
                  <RefreshCw
                    className={`w-3.5 h-3.5 text-[var(--ink)] ${
                      busyKey === 'refresh-boards' || boardsMeta?.checking ? 'animate-spin' : ''
                    }`}
                  />
                  {busyKey === 'refresh-boards' || boardsMeta?.checking ? '更新中…' : '更新热榜'}
                </GlassCapsule>
              ) : null}
            </div>
          </div>

          {q.trim() ? (
            <div className="flex items-center justify-between gap-2 px-3.5 py-2 rounded-2xl bg-white/[0.04] border border-white/[0.08] text-xs">
              <span className="text-[var(--text-dim)] truncate">
                正在筛选「<strong className="text-white">{q.trim()}</strong>」
              </span>
              <GlassCapsule
                size="sm"
                onClick={() => {
                  openHotModal(
                    {
                      key: 'search-adhoc',
                      merged_keys: [],
                      title: q.trim(),
                      poster_url: '',
                      cover_state: 'missing',
                      status: '全网直接搜片源',
                      reported: 0,
                      complete: false,
                      rank: 0,
                      sources: [],
                      episodes: [],
                      following: false,
                      following_key: '',
                      revision: 0,
                      new_numbers: [],
                      unread: 0,
                      local_key: '',
                      local_available: 0,
                      local_total: 0,
                      local_missing: '',
                      local_resume: null,
                    },
                    true,
                  );
                }}
              >
                <Magnet className="w-3.5 h-3.5" /> 全网直搜「{q.trim().slice(0, 12)}」
              </GlassCapsule>
            </div>
          ) : null}

          {hubQuery.isLoading && hotItems.length === 0 ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-4">
              {Array.from({ length: 10 }).map((_, i) => (
                <SkeletonBlock key={i} className="aspect-[2/3] rounded-2xl" />
              ))}
            </div>
          ) : hotItems.length === 0 ? (
            <EmptyGlassState
              title="当前条件下没有匹配的短剧"
              desc={
                boardsMeta && !boardsMeta.enabled && isAdmin
                  ? '尚未开启热门短剧公开剧单，点下方一键拉取最新热榜。'
                  : '试试切换筛选条件或清空搜索词。'
              }
              action={
                boardsMeta && !boardsMeta.enabled && isAdmin ? (
                  <PrimaryCta size="sm" onClick={() => void handleRefreshBoards()}>
                    拉取最新热榜
                  </PrimaryCta>
                ) : (
                  <GlassCapsule
                    size="sm"
                    onClick={() => {
                      setHotFilter('all');
                      setQ('');
                    }}
                  >
                    查看全部热门短剧
                  </GlassCapsule>
                )
              }
            />
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-4">
              {hotItems.map((card) => {
                const isOwned = card.local_available > 0 || Boolean(card.local_key);
                const subBusy = busyKey === `hfollow-${card.key}`;
                return (
                  <article
                    key={card.key}
                    className={`group rounded-2xl overflow-hidden bg-[var(--card)] border transition-all duration-300 flex flex-col min-w-0 shadow-[0_8px_24px_rgba(0,0,0,0.22)] ${
                      isOwned
                        ? 'border-emerald-400/35 hover:border-emerald-400/70'
                        : 'border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.5)]'
                    }`}
                  >
                    {/* 2:3 竖版大海报 */}
                    <div
                      onClick={() => openHotModal(card)}
                      className="relative aspect-[2/3] w-full overflow-hidden bg-[#15111E] cursor-pointer"
                    >
                      <DramaPosterCard
                        url={card.poster_url}
                        title={card.title}
                        subtitle={card.status}
                        className="group-hover:scale-105 transition-transform duration-500"
                      />
                      <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-black/20" />

                      {/* 左上状态角标 */}
                      <div className="absolute top-2 left-2 flex flex-wrap gap-1">
                        {isOwned ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/90 text-slate-950 shadow tabular-nums inline-flex items-center gap-1">
                            <CheckCircle2 className="w-2.5 h-2.5" /> 已收 {card.local_available} 集
                          </span>
                        ) : card.rank > 0 ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-gradient-to-r from-rose-500/95 to-amber-500/95 text-white shadow tabular-nums">
                            热榜 #{card.rank}
                          </span>
                        ) : card.unread > 0 ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500 text-white shadow tabular-nums">
                            更新 {card.unread} 集
                          </span>
                        ) : null}
                      </div>

                      {/* 左下集数/完结状态 */}
                      <div className="absolute bottom-2 inset-x-2.5 flex items-center justify-between gap-1 text-[10.5px]">
                        <span className="px-2 py-0.5 rounded-full bg-black/70 text-white/90 backdrop-blur-sm truncate">
                          {card.status}
                        </span>
                        {card.sources.length > 1 ? (
                          <span className="px-1.5 py-0.5 rounded-full bg-black/65 text-white/70 text-[10px] shrink-0">
                            {card.sources.length} 源
                          </span>
                        ) : null}
                      </div>
                    </div>

                    {/* 剧名与底部快捷动作 */}
                    <div className="p-3 flex-1 flex flex-col justify-between gap-2.5 min-w-0">
                      <button
                        type="button"
                        onClick={() => openHotModal(card)}
                        className="text-left text-xs sm:text-sm font-bold text-white line-clamp-2 leading-snug group-hover:text-[var(--ink)] transition-colors cursor-pointer"
                      >
                        {card.title}
                      </button>

                      <div className="flex items-center justify-between gap-1.5 pt-1 border-t border-white/[0.06]">
                        {isOwned && card.local_key ? (
                          <button
                            type="button"
                            onClick={() => openLocalSeries(card.local_key)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-400/35 text-emerald-200 text-[11px] font-semibold cursor-pointer"
                          >
                            <Play className="w-2.5 h-2.5 fill-current" /> 看本地
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => openHotModal(card, true)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.1] text-white/85 text-[11px] font-medium cursor-pointer"
                          >
                            <Magnet className="w-3 h-3 text-[var(--ink)]" /> 找片源
                          </button>
                        )}

                        <button
                          type="button"
                          disabled={subBusy || (!card.following_key && !card.local_key)}
                          onClick={() => void handleToggleHotFollow(card)}
                          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium border transition-colors cursor-pointer disabled:opacity-50 ${
                            card.following
                              ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.45)] text-[var(--ink)]'
                              : 'bg-white/[0.04] hover:bg-white/[0.1] border-white/[0.1] text-white/75'
                          }`}
                        >
                          {card.following ? <Check className="w-3 h-3" /> : <Bell className="w-3 h-3" />}
                          {card.following ? '在追' : '追更'}
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {/* ==================== TAB 3: 追更动态 ==================== */}
      {activeTab === 'updates' ? (
        <div className="space-y-3">
          {filteredUpdates.length === 0 ? (
            <EmptyGlassState
              title="还没有正在追更的短剧"
              desc="在「热门短剧」或「在看 / 片库」里点一下「追更 / 在看」，有新集更新时这里会第一时间提醒。"
              action={
                <PrimaryCta size="sm" onClick={() => setTab('hot')}>
                  去挑几部短剧追
                </PrimaryCta>
              }
            />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {filteredUpdates.map((u) => (
                <article
                  key={u.key}
                  className={`rounded-2xl border p-3.5 flex items-center gap-3.5 transition-colors ${
                    u.unread > 0
                      ? 'bg-[var(--soft)]/45 border-[rgba(var(--ink-rgb),0.45)]'
                      : 'bg-[var(--card)] border-white/[0.08]'
                  }`}
                >
                  <div
                    onClick={() => (u.local_key ? openLocalSeries(u.local_key) : openHotModal(u))}
                    className="w-16 aspect-[2/3] rounded-xl overflow-hidden border border-white/10 shrink-0 cursor-pointer"
                  >
                    <DramaPosterCard url={u.poster_url} title={u.title} />
                  </div>
                  <div className="flex-1 min-w-0 space-y-1.5">
                    <div className="flex items-center gap-2 min-w-0">
                      <button
                        type="button"
                        onClick={() => (u.local_key ? openLocalSeries(u.local_key) : openHotModal(u))}
                        className="text-left text-sm font-bold text-white hover:text-[var(--ink)] truncate cursor-pointer"
                      >
                        {u.title}
                      </button>
                      {u.unread > 0 ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500 text-white shrink-0 tabular-nums">
                          +{u.unread} 新集
                        </span>
                      ) : null}
                    </div>
                    <div className="text-xs text-[var(--text-dim)] truncate">
                      {u.status}
                      {u.local_available > 0 ? ` · 本地可播 ${u.local_available} 集` : ''}
                      {u.new_numbers.length > 0 ? ` · 新到第 ${u.new_numbers.slice(0, 4).join('、')} 集` : ''}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      {u.local_key ? (
                        <PrimaryCta size="sm" onClick={() => openLocalSeries(u.local_key)}>
                          <Play className="w-3 h-3 fill-current" /> 去播放
                        </PrimaryCta>
                      ) : null}
                      <GlassCapsule size="sm" onClick={() => openHotModal(u, true)}>
                        <Magnet className="w-3 h-3 text-[var(--ink)]" /> 找新集片源
                      </GlassCapsule>
                      {u.unread > 0 ? (
                        <GlassCapsule
                          size="sm"
                          disabled={busyKey === `hseen-${u.key}`}
                          onClick={() => void handleMarkHotSeen(u)}
                        >
                          <Check className="w-3 h-3" /> 已知晓
                        </GlassCapsule>
                      ) : null}
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}
        </div>
      ) : null}

      {/* ==================== 沉浸式剧集档案 + 一键下载弹窗 ==================== */}
      {currentHotCard ? (
        <DramaProfileModal
          card={currentHotCard}
          isAdmin={isAdmin}
          busyKey={busyKey}
          sniffState={profileSniff?.title === currentHotCard.title ? profileSniff : null}
          onClose={() => setActiveHotCard(null)}
          onOpenLocal={(k) => {
            setActiveHotCard(null);
            openLocalSeries(k);
          }}
          onToggleFollow={() => void handleToggleHotFollow(currentHotCard)}
          onInspect={() => void handleInspectEpisodes(currentHotCard)}
          onSniff={() => void handleSniffTitle(currentHotCard.title)}
          onCopy={async (txt) => {
            const ok = await copyToClipboard(txt);
            pushToast(ok ? '已复制链接' : '复制失败', ok ? 'accent' : 'danger');
          }}
        />
      ) : null}

      {/* ==================== 管理员来源与自建源抽屉（平时完全隐藏，主屏零杂乱） ==================== */}
      {isAdmin && manageDrawerOpen ? (
        <div
          className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex justify-end"
          onClick={() => setManageDrawerOpen(false)}
        >
          <div
            className="w-full max-w-lg h-full bg-[#13101B] border-l border-white/[0.1] p-5 overflow-y-auto space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-base font-bold text-white">短剧来源与维护</h2>
                <p className="text-xs text-[var(--text-dim)] mt-0.5">
                  管理公开短剧榜单、补图、搜片源站点与自建粘贴源
                </p>
              </div>
              <button
                type="button"
                onClick={() => setManageDrawerOpen(false)}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* 公开剧单开关与一键刷新 */}
            <div className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-4 space-y-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div className="font-semibold text-white">公开热门短剧榜单</div>
                <span className="text-[11px] text-[var(--text-dim)]">
                  {boardsMeta ? `${boardsMeta.healthy_boards}/${boardsMeta.total_boards} 正常` : ''}
                </span>
              </div>
              <div className="flex flex-wrap gap-2">
                <PrimaryCta
                  size="sm"
                  disabled={busyKey === 'refresh-boards'}
                  onClick={() => void handleRefreshBoards()}
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${busyKey === 'refresh-boards' ? 'animate-spin' : ''}`} />
                  刷新全网热榜
                </PrimaryCta>
                {boardsMeta ? (
                  <GlassCapsule
                    size="sm"
                    disabled={Boolean(busyKey)}
                    onClick={async () => {
                      setBusyKey('toggle-boards');
                      try {
                        await toggleDramaBoardsEnabledV1(!boardsMeta.enabled);
                        pushToast(boardsMeta.enabled ? '已暂停站外短剧自动查新' : '已开启站外短剧查新', 'info');
                        invalidateDramaQueries();
                      } finally {
                        setBusyKey('');
                      }
                    }}
                  >
                    {boardsMeta.enabled ? '暂停自动查新' : '开启自动查新'}
                  </GlassCapsule>
                ) : null}
              </div>

              {boardsMeta?.boards?.length ? (
                <div className="space-y-1.5 pt-2 border-t border-white/[0.06]">
                  {boardsMeta.boards.map((b) => (
                    <div
                      key={b.source}
                      className="flex items-center justify-between gap-2 py-1.5 px-2.5 rounded-xl bg-white/[0.025]"
                    >
                      <div className="min-w-0">
                        <div className="text-white/90 font-medium truncate">
                          {b.name} <span className="text-[var(--text-faint)] font-normal">· {b.count} 部</span>
                        </div>
                        {b.warning ? (
                          <div className="text-[10.5px] text-amber-300 truncate">{b.warning}</div>
                        ) : b.cover_missing && b.cover_missing > 0 ? (
                          <div className="text-[10.5px] text-[var(--text-dim)]">暂缺 {b.cover_missing} 张海报</div>
                        ) : null}
                      </div>
                      <div className="flex items-center gap-1 shrink-0">
                        {b.cover_retryable && b.cover_retryable > 0 ? (
                          <button
                            type="button"
                            disabled={Boolean(busyKey)}
                            onClick={async () => {
                              setBusyKey(`cover-${b.source}`);
                              try {
                                await retryDramaBoardV1({ source: b.source, covers_only: true });
                                pushToast(`已开始为「${b.name}」补图`, 'accent');
                                invalidateDramaQueries();
                              } finally {
                                setBusyKey('');
                              }
                            }}
                            className="px-2 py-1 rounded-full bg-white/[0.07] hover:bg-white/[0.15] text-[10.5px] text-white cursor-pointer"
                          >
                            补图
                          </button>
                        ) : null}
                        <button
                          type="button"
                          disabled={Boolean(busyKey)}
                          onClick={async () => {
                            setBusyKey(`retry-${b.source}`);
                            try {
                              await retryDramaBoardV1({ source: b.source });
                              pushToast(`已重试「${b.name}」`, 'accent');
                              invalidateDramaQueries();
                            } finally {
                              setBusyKey('');
                            }
                          }}
                          className="px-2 py-1 rounded-full bg-white/[0.07] hover:bg-white/[0.15] text-[10.5px] text-white cursor-pointer"
                        >
                          重试
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>

            {/* 搜片源搜索引擎选择 */}
            <div className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-4 space-y-2 text-xs">
              <div className="font-semibold text-white">搜片源默认索引</div>
              <PublicSources value={publicSources} onChange={setPublicSources} />
            </div>

            {/* 折叠式自建/粘贴源（保留既有全部能力，彻底不污染主屏） */}
            <div className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-4 space-y-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="font-semibold text-white">
                    自建榜单与粘贴导入
                    {boardsMeta?.custom_feeds_count ? ` (${boardsMeta.custom_feeds_count})` : ''}
                  </div>
                  <p className="text-[11px] text-[var(--text-dim)] mt-0.5">
                    粘贴自定义剧单、磁力列表或外部 RSS 地址
                  </p>
                </div>
                <GlassCapsule size="sm" onClick={() => setCustomFeedsExpanded((v) => !v)}>
                  {customFeedsExpanded ? '收起' : '展开'}
                </GlassCapsule>
              </div>
              {customFeedsExpanded ? <ShortDramaView isAdmin={isAdmin} /> : null}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};

const DramaProfileModal: React.FC<{
  card: DramaHubCard;
  isAdmin: boolean;
  busyKey: string;
  sniffState: { title: string; loading: boolean; data: CreatorSniffResponse | null; error: string } | null;
  onClose: () => void;
  onOpenLocal: (localKey: string) => void;
  onToggleFollow: () => void;
  onInspect: () => void;
  onSniff: () => void;
  onCopy: (uri: string) => void;
}> = ({
  card,
  isAdmin,
  busyKey,
  sniffState,
  onClose,
  onOpenLocal,
  onToggleFollow,
  onInspect,
  onSniff,
  onCopy,
}) => {
  const isOwned = card.local_available > 0 || Boolean(card.local_key);
  const items: CreatorSniffItem[] = sniffState?.data?.items ?? [];
  const isDownloadable = (it: CreatorSniffItem) => /^(magnet:|ed2k:)/i.test(String(it.uri || '').trim());

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={card.title}
      className="fixed inset-0 z-50 bg-black/78 backdrop-blur-md flex items-end sm:items-center justify-center sm:p-4"
      onClick={onClose}
    >
      <div
        className="w-full sm:max-w-2xl max-h-[88vh] overflow-y-auto rounded-t-3xl sm:rounded-3xl bg-[#15111F]/98 border border-white/[0.12] p-5 sm:p-6 space-y-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 头部海报 + 剧集档案 */}
        <div className="flex items-start gap-4">
          <div className="w-24 sm:w-28 aspect-[2/3] rounded-2xl overflow-hidden border border-white/15 shrink-0 bg-[#1C1629]">
            <DramaPosterCard url={card.poster_url} title={card.title} subtitle={card.status} />
          </div>
          <div className="flex-1 min-w-0 space-y-2">
            <div className="flex items-start justify-between gap-2">
              <h3 className="text-lg font-bold text-white leading-snug break-words">{card.title}</h3>
              <button
                type="button"
                aria-label="关闭"
                onClick={onClose}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="px-2.5 py-0.5 rounded-full bg-white/[0.08] text-white/90">{card.status}</span>
              {card.rank > 0 ? (
                <span className="px-2.5 py-0.5 rounded-full bg-rose-500/20 text-rose-200 border border-rose-400/35">
                  热榜 #{card.rank}
                </span>
              ) : null}
              {isOwned ? (
                <span className="px-2.5 py-0.5 rounded-full bg-emerald-500/20 text-emerald-200 border border-emerald-400/35 tabular-nums">
                  本地已收 {card.local_available} 集
                </span>
              ) : null}
            </div>

            {card.sources.length > 0 ? (
              <div className="text-[11px] text-[var(--text-dim)]">
                来源：{card.sources.map((s) => s.source_name).join(' · ')}
              </div>
            ) : null}

            <div className="flex flex-wrap items-center gap-2 pt-1">
              {isOwned && card.local_key ? (
                <PrimaryCta size="sm" onClick={() => onOpenLocal(card.local_key)}>
                  <Play className="w-3.5 h-3.5 fill-current" /> 打开本地剧集 <ExternalLink className="w-3 h-3" />
                </PrimaryCta>
              ) : null}
              {card.following_key || card.local_key ? (
                <GlassCapsule
                  size="sm"
                  active={card.following}
                  disabled={busyKey === `hfollow-${card.key}`}
                  onClick={onToggleFollow}
                >
                  {card.following ? <Check className="w-3.5 h-3.5" /> : <Bell className="w-3.5 h-3.5" />}
                  {card.following ? '已追更' : '追更这部剧'}
                </GlassCapsule>
              ) : null}
              {isAdmin && card.following_key && card.episodes.length === 0 ? (
                <GlassCapsule
                  size="sm"
                  disabled={busyKey === `inspect-${card.key}`}
                  onClick={onInspect}
                >
                  <RefreshCw className={`w-3 h-3 ${busyKey === `inspect-${card.key}` ? 'animate-spin' : ''}`} />
                  核对分集目录
                </GlassCapsule>
              ) : null}
            </div>
          </div>
        </div>

        {/* 逐集进度预览（如有） */}
        {card.episodes.length > 0 ? (
          <div className="space-y-2 pt-3 border-t border-white/[0.08]">
            <div className="text-xs font-semibold text-white/85">已列出分集 ({card.episodes.length} 集)</div>
            <div className="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto">
              {card.episodes.slice(0, 60).map((ep) => {
                const isNew = card.new_numbers.includes(ep.number);
                return (
                  <span
                    key={`${ep.season ?? 0}-${ep.number}`}
                    className={`px-2.5 py-1 rounded-lg text-[11px] tabular-nums border ${
                      isNew
                        ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.45)] text-[var(--ink)] font-semibold'
                        : 'bg-white/[0.04] border-white/[0.08] text-white/75'
                    }`}
                  >
                    第 {ep.number} 集
                  </span>
                );
              })}
            </div>
          </div>
        ) : null}

        {/* 内嵌可用片源区（打通下载中心一键直推！） */}
        <section className="space-y-3 pt-3 border-t border-white/[0.08]">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
              <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" />
              <span>可用片源</span>
              {items.length > 0 ? (
                <span className="text-[11px] font-normal text-emerald-300 tabular-nums">({items.length} 条)</span>
              ) : null}
            </div>
            <GlassCapsule size="sm" disabled={Boolean(sniffState?.loading)} onClick={onSniff}>
              {sniffState?.loading ? (
                <Loader2 className="w-3 h-3 animate-spin" />
              ) : (
                <RefreshCw className="w-3 h-3" />
              )}
              {sniffState?.loading ? '正在检索…' : items.length > 0 ? '重新搜片源' : '一键搜片源'}
            </GlassCapsule>
          </div>

          {sniffState?.data?.source_report ? <SourceReportList rows={sniffState.data.source_report} /> : null}
          {sniffState?.data?.failed_sources ? (
            <CreatorSourceNotice failed={sniffState.data.failed_sources} hasItems={items.length > 0} />
          ) : null}

          {sniffState?.loading ? (
            <div className="py-6 text-center text-xs text-[var(--text-dim)]">
              正在按剧名检索全网可用磁力与合集资源…
            </div>
          ) : sniffState?.error ? (
            <div className="py-4 text-center text-xs text-rose-300">{sniffState.error}</div>
          ) : items.length > 0 ? (
            <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
              {items.map((it, idx) => (
                <div
                  key={`${it.uri || it.title}-${idx}`}
                  className="p-3 rounded-2xl bg-white/[0.04] border border-white/[0.08] flex flex-wrap items-center justify-between gap-2.5 text-xs"
                >
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="font-medium text-white line-clamp-2">
                      {resourceLabel(it.title, `资源 ${idx + 1}`)}
                    </div>
                    <div className="flex flex-wrap items-center gap-2 text-[10.5px] text-[var(--text-dim)]">
                      {it.size_text ? <span>{it.size_text}</span> : null}
                      {it.source ? <span>· {it.source}</span> : null}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    {isDownloadable(it) ? <CreatorDownload item={it} /> : null}
                    {it.uri ? (
                      <GlassCapsule size="sm" onClick={() => onCopy(it.uri)}>
                        <Copy className="w-3 h-3" /> 复制
                      </GlassCapsule>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="py-3 text-xs text-[var(--text-dim)]">
              点击右上角「一键搜片源」，搜到磁力后可直接推送到下载中心。
            </div>
          )}
        </section>
      </div>
    </div>
  );
};
