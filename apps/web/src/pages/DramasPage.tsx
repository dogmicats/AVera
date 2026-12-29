import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  Bell,
  BellOff,
  Check,
  ChevronDown,
  ChevronUp,
  Clapperboard,
  Copy,
  FolderOpen,
  HelpCircle,
  Loader2,
  Lock,
  Magnet,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { copyToClipboard } from '@/utils/clipboard';
import {
  fetchLocalDramasV1,
  markLocalDramaSeenV1,
  renameDramaSeriesV1,
  sniffLocalDramaResourcesV1,
  toggleLocalDramaFollowV1,
  type CreatorSniffItem,
  type DramaLibraryEpisode,
  type DramaLibraryItem,
  type DramaLibraryVersion,
  type LocalDramaSniffResponse,
} from '@/api/averaV1';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';
import { CreatorDownload } from '@/components/downloads/RadarDownload';
import { resourceLabel } from '@/components/downloads/SaveResource';
import { PublicSources, SourceReportList } from '@/components/media/DiscoverySources';
import { CreatorSourceNotice } from '@/components/SiteRepairLink';
import { SourceCorrectionSheet, type SourceOptionItem } from '@/components/media/SourceCorrectionSheet';
import { useMemoryAccess } from '@/components/PersonalMemory';
import { useApp } from '@/state/appStore';

type DramaTab = 'library' | 'updates';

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

function isCollapsedCandidate(it: CreatorSniffItem): boolean {
  return Boolean(
    it.already_in_downloads || it.match_kind === 'owned' || it.match_kind === 'clip',
  );
}

function matchBadgeClass(it: CreatorSniffItem): string {
  if (it.already_in_downloads) {
    return 'bg-white/[0.08] text-white/65 border-white/[0.12]';
  }
  switch (it.match_kind) {
    case 'fill_gap':
      return 'bg-emerald-500/20 text-emerald-200 border-emerald-400/40';
    case 'new_episode':
      return 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.45)]';
    case 'bundle_with_new':
      return 'bg-amber-500/18 text-amber-200 border-amber-400/40';
    case 'owned':
    case 'clip':
      return 'bg-white/[0.06] text-white/55 border-white/[0.1]';
    default:
      return 'bg-white/[0.07] text-white/75 border-white/[0.14]';
  }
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

interface SniffState {
  key: string;
  query: string;
  loading: boolean;
  data: LocalDramaSniffResponse | null;
  error: string;
}

export const DramasPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { series: paramSeries = '' } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const { authUser, pushToast } = useApp();
  const { enabled: memoryEnabled, scope: memoryScope } = useMemoryAccess();
  const isAdmin = authUser?.role === 'admin';
  const canSniff = Boolean(authUser && (isAdmin || authUser.can_download !== false));

  const rawTab = (searchParams.get('tab') || '').toLowerCase();
  const selectedSeriesKey = paramSeries || searchParams.get('series') || '';

  const [q, setQ] = useState(() => searchParams.get('q') || '');
  const [busyKey, setBusyKey] = useState('');
  const [publicSources, setPublicSources] = useState<string[]>(['sukebei']);

  // Rename state for local series detail
  const [renaming, setRenaming] = useState(false);
  const [renameDraft, setRenameDraft] = useState('');
  const [heroBgBroken, setHeroBgBroken] = useState(false);

  // Source correction sheet from episode card
  const [correctionTarget, setCorrectionTarget] = useState<{
    sourceId: number;
    options: SourceOptionItem[];
  } | null>(null);

  // Local episode-diff sniff & download modal
  const [sniffTarget, setSniffTarget] = useState<DramaLibraryItem | null>(null);
  const [sniffQueryDraft, setSniffQueryDraft] = useState('');
  const [sniffState, setSniffState] = useState<SniffState | null>(null);
  const sniffGenRef = useRef(0);

  const libraryQuery = useQuery({
    queryKey: ['v1-local-dramas', memoryScope],
    enabled: memoryEnabled,
    queryFn: fetchLocalDramasV1,
    staleTime: 20_000,
    placeholderData: (prev, prior) => (prior?.queryKey[1] === memoryScope ? prev : undefined),
  });

  const libraryItems = libraryQuery.data?.items ?? [];
  const libraryUnread = libraryQuery.data?.unread ?? 0;

  const activeTab: DramaTab = rawTab === 'updates' ? 'updates' : 'library';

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
    for (const k of ['v1-local-dramas', 'v1-drama-hub', 'discover-hub-dramas-v2', 'discover-hub-dramas-local', 'browse', 'home']) {
      void qc.invalidateQueries({ queryKey: [k] });
    }
  };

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
    setHeroBgBroken(false);
  }, [selectedLocalDrama?.poster_url]);

  useEffect(() => {
    if (selectedSeriesKey.startsWith('item-') && selectedLocalDrama) {
      navigate(`/dramas/${selectedLocalDrama.key}`, { replace: true });
    } else if (libraryQuery.data && !selectedLocalDrama && /^item-[1-9]\d*$/.test(selectedSeriesKey)) {
      navigate(`/item/${selectedSeriesKey.slice(5)}`, { replace: true });
    }
  }, [libraryQuery.data, selectedSeriesKey, selectedLocalDrama, navigate]);

  const currentSniffTarget = useMemo(() => {
    if (!sniffTarget) return null;
    return libraryItems.find((d) => d.key === sniffTarget.key) || sniffTarget;
  }, [sniffTarget, libraryItems]);

  useEffect(() => {
    if (!sniffTarget) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSniffTarget(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [sniffTarget]);

  const runLocalSniff = async (drama: DramaLibraryItem, customQuery?: string, sourcesOverride?: string[]) => {
    const query = (customQuery ?? drama.title).trim() || drama.title;
    const gen = ++sniffGenRef.current;
    setSniffState({ key: drama.key, query, loading: true, data: null, error: '' });
    try {
      const res = await sniffLocalDramaResourcesV1({
        key: drama.key,
        title: query,
        public_sources: sourcesOverride ?? publicSources,
        limit: 24,
      });
      if (gen !== sniffGenRef.current) return;
      setSniffState({ key: drama.key, query, loading: false, data: res, error: '' });
    } catch (e) {
      if (gen !== sniffGenRef.current) return;
      setSniffState({
        key: drama.key,
        query,
        loading: false,
        data: null,
        error: e instanceof Error ? e.message : '暂时未找到可用片源，可更换关键词或索引源后重试',
      });
    }
  };

  const openSniffModal = (drama: DramaLibraryItem, autoSearch = true) => {
    setSniffTarget(drama);
    setSniffQueryDraft(drama.title);
    if (sniffState?.key !== drama.key) {
      sniffGenRef.current += 1;
      setSniffState(null);
    }
    if (autoSearch) {
      void runLocalSniff(drama, drama.title);
    }
  };

  const handleToggleLocalFollow = async (drama: DramaLibraryItem) => {
    if (busyKey) return;
    setBusyKey(`lfollow-${drama.key}`);
    try {
      await toggleLocalDramaFollowV1(drama.key, !drama.following);
      pushToast(drama.following ? `已取消追更「${drama.title}」` : `已加入在看追更「${drama.title}」`, 'accent');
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

  const followingItems = useMemo(
    () => filteredLibraryItems.filter((d) => d.following),
    [filteredLibraryItems],
  );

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
        <p className="text-xs text-[var(--text-dim)]">当前处于锁屏或未登录状态，登录后即可查看本地短剧与追更。</p>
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

          {drama ? (
            <div className="flex flex-wrap items-center gap-1.5">
              {isAdmin ? (
                <GlassCapsule
                  size="sm"
                  onClick={() => {
                    setRenameDraft(drama.title);
                    setRenaming((v) => !v);
                  }}
                >
                  <Pencil className="w-3.5 h-3.5" /> 修正剧名
                </GlassCapsule>
              ) : null}
              {canSniff ? (
                <GlassCapsule size="sm" onClick={() => openSniffModal(drama, true)}>
                  <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" /> 找缺集 / 搜补集
                </GlassCapsule>
              ) : null}
            </div>
          ) : null}
        </div>

        {libraryQuery.isLoading && !drama ? (
          <SkeletonBlock className="h-64 rounded-3xl" />
        ) : !drama ? (
          <EmptyGlassState
            title="暂时找不到这部短剧"
            desc="可能已被改名或移出短剧库，返回短剧页刷新查看。"
            action={<PrimaryCta size="sm" onClick={closeLocalSeries}>返回短剧</PrimaryCta>}
          />
        ) : (
          <>
            {/* 剧集头图 */}
            <section className="relative rounded-3xl overflow-hidden border border-white/[0.1] bg-[#14101D] p-5 sm:p-6">
              {drama.poster_url && !heroBgBroken ? (
                <div className="pointer-events-none absolute inset-0 opacity-20 blur-2xl scale-110">
                  <img
                    src={transport.resolveMediaUrl(drama.poster_url)}
                    alt=""
                    onLoad={(e) => {
                      if (e.currentTarget.naturalWidth === 0) setHeroBgBroken(true);
                    }}
                    onError={() => setHeroBgBroken(true)}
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
                      <>
                        <PrimaryCta size="sm" onClick={() => navigate(buildPlayUrl(drama.key, playablePrimary))}>
                          <Play className="w-3.5 h-3.5 fill-current" /> {playCtaText}
                        </PrimaryCta>
                        <GlassCapsule
                          size="sm"
                          onClick={() => navigate(`/shorts?mode=drama&drama=${encodeURIComponent(drama.key)}`)}
                          title="进入上下滑连刷模式，自动顺序连播全集"
                        >
                          <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 连刷全集
                        </GlassCapsule>
                      </>
                    ) : null}
                    <GlassCapsule
                      size="sm"
                      active={drama.following}
                      disabled={busyKey === `lfollow-${drama.key}`}
                      onClick={() => void handleToggleLocalFollow(drama)}
                    >
                      {drama.following ? <Bell className="w-3.5 h-3.5" /> : <BellOff className="w-3.5 h-3.5" />}
                      {drama.following ? '在看追更中' : '加入在看追更'}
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

            {/* 管理员修正剧名小条 */}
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
                          <button
                            key={epKey}
                            type="button"
                            disabled={!canSniff}
                            onClick={() => canSniff && openSniffModal(drama, true)}
                            title={canSniff ? '点击搜索缺集片源' : undefined}
                            className="rounded-xl border border-dashed border-amber-400/25 bg-amber-500/[0.04] hover:border-amber-400/50 px-3 py-2.5 flex items-center justify-between gap-2 text-xs text-[var(--text-faint)] cursor-pointer disabled:cursor-default transition-colors"
                          >
                            <span className="truncate">{ep.label}</span>
                            <span className="text-[10px] text-amber-300/90 shrink-0">缺集 · 搜</span>
                          </button>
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

        {currentSniffTarget ? (
          <LocalDramaSniffModal
            drama={currentSniffTarget}
            queryDraft={sniffQueryDraft}
            onQueryDraftChange={setSniffQueryDraft}
            publicSources={publicSources}
            onPublicSourcesChange={setPublicSources}
            sniffState={sniffState?.key === currentSniffTarget.key ? sniffState : null}
            onClose={() => setSniffTarget(null)}
            onSearch={(query, sources) => void runLocalSniff(currentSniffTarget, query, sources)}
            onCopy={async (txt) => {
              const ok = await copyToClipboard(txt);
              pushToast(ok ? '已复制链接（可在下载器中单选分集）' : '复制失败', ok ? 'accent' : 'danger');
            }}
          />
        ) : null}
      </div>
    );
  }

  // ==================== 主 2-Tab 本地短剧频道视图 ====================
  return (
    <div className="space-y-5 pb-8">
      <header className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl md:text-2xl font-bold text-white tracking-tight">短剧</h1>
          <div className="inline-flex items-center p-1 rounded-full bg-white/[0.05] border border-white/[0.08]">
            {(
              [
                ['library', '我的短剧', Clapperboard, libraryItems.length],
                ['updates', '在看追更', Bell, libraryUnread],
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
              placeholder="搜本地短剧剧名或类型…"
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

          <GlassCapsule
            size="sm"
            disabled={libraryQuery.isFetching}
            onClick={() => void libraryQuery.refetch()}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${libraryQuery.isFetching ? 'animate-spin' : ''}`} />
            刷新
          </GlassCapsule>
        </div>
      </header>

      {/* ==================== TAB 1: 我的短剧 ==================== */}
      {activeTab === 'library' ? (
        <div className="space-y-5">
          {libraryQuery.isLoading && !libraryQuery.data ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-4">
              {Array.from({ length: 5 }).map((_, i) => (
                <SkeletonBlock key={i} className="aspect-[2/3] rounded-2xl" />
              ))}
            </div>
          ) : libraryQuery.isError && !libraryQuery.data ? (
            <EmptyGlassState
              title="本地短剧列表暂时加载失败"
              desc="服务器暂时不可用或网络异常，请重试（已有短剧目录不会丢失）。"
              action={
                <PrimaryCta size="sm" onClick={() => void libraryQuery.refetch()}>
                  重新加载
                </PrimaryCta>
              }
            />
          ) : filteredLibraryItems.length === 0 ? (
            <EmptyGlassState
              title={q.trim() ? '本地短剧里没有匹配的剧目' : '本地短剧库还是空的'}
              desc={
                q.trim()
                  ? '试试更换关键词，或清空搜索词查看全部已收录短剧。'
                  : '把短剧目录添加到片库并扫描后，分季分集、续播进度、缺集提醒与搜补集下载都会自动归集在这里。'
              }
              action={
                q.trim() ? (
                  <GlassCapsule size="sm" onClick={() => setQ('')}>
                    清空搜索
                  </GlassCapsule>
                ) : isAdmin ? (
                  <PrimaryCta size="sm" onClick={() => navigate('/admin')}>
                    <FolderOpen className="w-3.5 h-3.5" /> 去添加短剧片库
                  </PrimaryCta>
                ) : undefined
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
                        <>
                          <PrimaryCta
                            size="sm"
                            onClick={() => navigate(buildPlayUrl(heroContinueDrama.key, playable))}
                          >
                            <Play className="w-3.5 h-3.5 fill-current" />
                            {playable === heroContinueDrama.resume
                              ? `继续看 ${playable.episode_label}`
                              : `播放 ${playable.episode_label}`}
                          </PrimaryCta>
                          <GlassCapsule
                            size="sm"
                            onClick={() => navigate(`/shorts?mode=drama&drama=${encodeURIComponent(heroContinueDrama.key)}`)}
                            title="进入短剧连刷模式，上下滑顺序连播"
                          >
                            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 连刷全集
                          </GlassCapsule>
                        </>
                      ) : null}
                      {canSniff ? (
                        <GlassCapsule size="sm" onClick={() => openSniffModal(heroContinueDrama, true)}>
                          <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" /> 搜补集
                        </GlassCapsule>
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
                          {canSniff ? (
                            <button
                              type="button"
                              title="按本地分集搜补集 / 找新集"
                              onClick={(e) => {
                                e.stopPropagation();
                                openSniffModal(drama, true);
                              }}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-white/[0.09] text-white/80 text-[10.5px] cursor-pointer shrink-0"
                            >
                              <Magnet className="w-3 h-3 text-[var(--ink)]" /> 补集
                            </button>
                          ) : null}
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

      {/* ==================== TAB 2: 在看追更（仅本地已入库剧目） ==================== */}
      {activeTab === 'updates' ? (
        <div className="space-y-3">
          {followingItems.length === 0 ? (
            <EmptyGlassState
              title="还没有开启追更的本地短剧"
              desc="进入「我的短剧」点一下「加入在看追更」；新集入库后这里会自动提醒，也可以随时一键搜补集推送下载。"
              action={
                <PrimaryCta size="sm" onClick={() => setTab('library')}>
                  返回我的短剧
                </PrimaryCta>
              }
            />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {followingItems.map((drama) => {
                const target = drama.resume ?? drama.next ?? drama.first;
                const playable = canPlayVersion(target) ? target : null;
                return (
                  <article
                    key={drama.key}
                    className={`rounded-2xl border p-3.5 flex items-center gap-3.5 transition-colors ${
                      drama.unread > 0
                        ? 'bg-[var(--soft)]/45 border-[rgba(var(--ink-rgb),0.45)]'
                        : 'bg-[var(--card)] border-white/[0.08]'
                    }`}
                  >
                    <div
                      onClick={() => openLocalSeries(drama.key)}
                      className="w-16 aspect-[2/3] rounded-xl overflow-hidden border border-white/10 shrink-0 cursor-pointer"
                    >
                      <DramaPosterCard url={drama.poster_url} title={drama.title} />
                    </div>
                    <div className="flex-1 min-w-0 space-y-1.5">
                      <div className="flex items-center gap-2 min-w-0">
                        <button
                          type="button"
                          onClick={() => openLocalSeries(drama.key)}
                          className="text-left text-sm font-bold text-white hover:text-[var(--ink)] truncate cursor-pointer"
                        >
                          {drama.title}
                        </button>
                        {drama.unread > 0 ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500 text-white shrink-0 tabular-nums">
                            +{drama.unread} 新到库
                          </span>
                        ) : null}
                      </div>
                      <div className="text-xs text-[var(--text-dim)] truncate tabular-nums">
                        已收 {drama.total} 集 · {drama.available} 集可播
                        {drama.missing ? ` · ${drama.missing}` : ''}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 pt-1">
                        {playable ? (
                          <PrimaryCta size="sm" onClick={() => navigate(buildPlayUrl(drama.key, playable))}>
                            <Play className="w-3 h-3 fill-current" /> 去播放
                          </PrimaryCta>
                        ) : (
                          <PrimaryCta size="sm" onClick={() => openLocalSeries(drama.key)}>
                            查看选集
                          </PrimaryCta>
                        )}
                        {canSniff ? (
                          <GlassCapsule size="sm" onClick={() => openSniffModal(drama, true)}>
                            <Magnet className="w-3 h-3 text-[var(--ink)]" /> 找新集 / 补集
                          </GlassCapsule>
                        ) : null}
                        {drama.unread > 0 ? (
                          <GlassCapsule
                            size="sm"
                            disabled={busyKey === `lseen-${drama.key}`}
                            onClick={() => void handleMarkLocalSeen(drama)}
                          >
                            <Check className="w-3 h-3" /> 已知晓
                          </GlassCapsule>
                        ) : null}
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {/* ==================== 本地短剧搜索补集 & 下载中心推送弹窗 ==================== */}
      {currentSniffTarget ? (
        <LocalDramaSniffModal
          drama={currentSniffTarget}
          queryDraft={sniffQueryDraft}
          onQueryDraftChange={setSniffQueryDraft}
          publicSources={publicSources}
          onPublicSourcesChange={setPublicSources}
          sniffState={sniffState?.key === currentSniffTarget.key ? sniffState : null}
          onClose={() => setSniffTarget(null)}
          onSearch={(query, sources) => void runLocalSniff(currentSniffTarget, query, sources)}
          onCopy={async (txt) => {
            const ok = await copyToClipboard(txt);
            pushToast(ok ? '已复制链接（可在下载器中单选分集）' : '复制失败', ok ? 'accent' : 'danger');
          }}
        />
      ) : null}
    </div>
  );
};

const LocalDramaSniffModal: React.FC<{
  drama: DramaLibraryItem;
  queryDraft: string;
  onQueryDraftChange: (v: string) => void;
  publicSources: string[];
  onPublicSourcesChange: (sources: string[]) => void;
  sniffState: SniffState | null;
  onClose: () => void;
  onSearch: (query: string, sources: string[]) => void;
  onCopy: (uri: string) => void;
}> = ({
  drama,
  queryDraft,
  onQueryDraftChange,
  publicSources,
  onPublicSourcesChange,
  sniffState,
  onClose,
  onSearch,
  onCopy,
}) => {
  const [showCollapsed, setShowCollapsed] = useState(false);
  const allItems: CreatorSniffItem[] = sniffState?.data?.items ?? [];
  const primaryItems = useMemo(() => allItems.filter((it) => !isCollapsedCandidate(it)), [allItems]);
  const collapsedItems = useMemo(() => allItems.filter((it) => isCollapsedCandidate(it)), [allItems]);
  const summary = sniffState?.data?.local_summary;
  const isDownloadable = (it: CreatorSniffItem) => /^(magnet:|ed2k:)/i.test(String(it.uri || '').trim());

  const renderRow = (it: CreatorSniffItem, idx: number) => (
    <div
      key={`${it.uri || it.title}-${idx}`}
      className={`p-3 rounded-2xl border flex flex-wrap items-center justify-between gap-2.5 text-xs ${
        it.already_in_downloads || it.match_kind === 'owned' || it.match_kind === 'clip'
          ? 'bg-white/[0.02] border-white/[0.06] opacity-75'
          : 'bg-white/[0.04] border-white/[0.09]'
      }`}
    >
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-1.5">
          {it.match_label ? (
            <span className={`px-2 py-0.5 rounded-full text-[10.5px] font-semibold border ${matchBadgeClass(it)}`}>
              {it.match_label}
            </span>
          ) : null}
          {it.already_in_downloads ? (
            <span className="px-2 py-0.5 rounded-full text-[10.5px] font-medium bg-sky-500/15 text-sky-200 border border-sky-400/30">
              已在下载中心
            </span>
          ) : null}
        </div>
        <div className="font-medium text-white line-clamp-2">
          {resourceLabel(it.title, `资源 ${idx + 1}`)}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[10.5px] text-[var(--text-dim)]">
          {it.size_text ? <span>{it.size_text}</span> : null}
          {it.source ? <span>· {it.source}</span> : null}
          {it.match_kind === 'bundle_with_new' ? (
            <span className="text-amber-200/80">· 如只需补新集，可点「复制」在下载器中勾选分集</span>
          ) : null}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 shrink-0">
        {isDownloadable(it) && !it.already_in_downloads ? <CreatorDownload item={it} origin="drama" /> : null}
        {it.uri ? (
          <GlassCapsule size="sm" onClick={() => onCopy(it.uri)}>
            <Copy className="w-3 h-3" /> 复制
          </GlassCapsule>
        ) : null}
      </div>
    </div>
  );

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`搜索补集 · ${drama.title}`}
      className="fixed inset-0 z-50 bg-black/78 backdrop-blur-md flex items-end sm:items-center justify-center sm:p-4"
      onClick={onClose}
    >
      <div
        className="w-full sm:max-w-2xl max-h-[88vh] overflow-y-auto rounded-t-3xl sm:rounded-3xl bg-[#15111F]/98 border border-white/[0.12] p-5 sm:p-6 space-y-4 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 头部本地剧集现状 */}
        <div className="flex items-start gap-3.5">
          <div className="w-16 sm:w-20 aspect-[2/3] rounded-xl overflow-hidden border border-white/15 shrink-0 bg-[#1C1629]">
            <DramaPosterCard url={drama.poster_url} title={drama.title} />
          </div>
          <div className="flex-1 min-w-0 space-y-1.5">
            <div className="flex items-start justify-between gap-2">
              <h3 className="text-base sm:text-lg font-bold text-white leading-snug break-words">
                找缺集 / 搜新集 · {drama.title}
              </h3>
              <button
                type="button"
                aria-label="关闭"
                onClick={onClose}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 text-xs tabular-nums">
              <span className="px-2.5 py-0.5 rounded-full bg-white/[0.08] text-white/90">
                本地已收 {drama.total} 集 · {drama.available} 集可播
              </span>
              {drama.missing ? (
                <span className="px-2.5 py-0.5 rounded-full bg-amber-500/15 text-amber-200 border border-amber-400/35">
                  {drama.missing}
                </span>
              ) : null}
            </div>
            <div className="text-[11px] text-[var(--text-dim)] flex items-center gap-1.5">
              <FolderOpen className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
              <span>建议保存目录：{summary?.suggested_folder || `短剧 / ${drama.title}`}（落盘扫库后自动并入本剧）</span>
            </div>
          </div>
        </div>

        {/* 可编辑搜索词 + 索引源选择 */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            onSearch(queryDraft, publicSources);
          }}
          className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-3.5 space-y-3 text-xs"
        >
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-[180px]">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={queryDraft}
                onChange={(e) => onQueryDraftChange(e.target.value)}
                placeholder="输入剧名或别名进行检索…"
                className="w-full pl-8 pr-3 py-1.5 rounded-xl bg-black/35 border border-white/[0.12] text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
              />
            </div>
            <PrimaryCta size="sm" type="submit" disabled={Boolean(sniffState?.loading) || !queryDraft.trim()}>
              {sniffState?.loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Magnet className="w-3.5 h-3.5" />}
              {sniffState?.loading ? '检索中…' : '搜补集'}
            </PrimaryCta>
          </div>
          <PublicSources value={publicSources} onChange={onPublicSourcesChange} />
          <p className="text-[11px] text-[var(--text-faint)]">
            按标题标注与本地分集自动比对（磁力下载前无法读取种子内部文件树，仅供参考）；推送下载需手动确认，不自动派发。
          </p>
        </form>

        {/* 结果区 */}
        <section className="space-y-3">
          {sniffState?.data?.source_report ? <SourceReportList rows={sniffState.data.source_report} /> : null}
          {sniffState?.data?.failed_sources ? (
            <CreatorSourceNotice failed={sniffState.data.failed_sources} hasItems={allItems.length > 0} />
          ) : null}

          {sniffState?.loading ? (
            <div className="py-8 text-center text-xs text-[var(--text-dim)]">
              正在按已配置的索引源检索并对照本地分集…
            </div>
          ) : sniffState?.error ? (
            <div className="py-4 text-center text-xs text-rose-300">{sniffState.error}</div>
          ) : allItems.length > 0 ? (
            <div className="space-y-3">
              {primaryItems.length > 0 ? (
                <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                  {primaryItems.map((it, idx) => renderRow(it, idx))}
                </div>
              ) : (
                <div className="py-3 text-xs text-[var(--text-dim)]">
                  搜到的资源均已被本地片库涵盖、已在下载队列中，或属于剪辑片段。
                </div>
              )}

              {collapsedItems.length > 0 ? (
                <div className="pt-2 border-t border-white/[0.08] space-y-2">
                  <button
                    type="button"
                    onClick={() => setShowCollapsed((v) => !v)}
                    className="inline-flex items-center gap-1.5 text-xs text-[var(--text-dim)] hover:text-white cursor-pointer"
                  >
                    {showCollapsed ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                    <span>
                      {showCollapsed ? '收起' : '展开'}已折叠的 {collapsedItems.length} 条（片库已有 / 已在下载 / 剪辑）
                    </span>
                  </button>
                  {showCollapsed ? (
                    <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
                      {collapsedItems.map((it, idx) => renderRow(it, idx))}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : sniffState?.data ? (
            <div className="py-4 text-xs text-[var(--text-dim)]">
              {sniffState.data.note || '未找到匹配片源，可尝试去掉副标题或更换别名后再搜。'}
            </div>
          ) : (
            <div className="py-3 text-xs text-[var(--text-dim)]">
              点击上方「搜补集」，将自动对照本地已有集数标出缺集、新集与整包。
            </div>
          )}
        </section>
      </div>
    </div>
  );
};
