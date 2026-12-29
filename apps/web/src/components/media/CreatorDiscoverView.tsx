import { CreatorDownload } from '@/components/downloads/RadarDownload';
import { CreatorSourceNotice } from '@/components/SiteRepairLink';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { PublicSources, SourceReportList } from './DiscoverySources';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bell,
  Check,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  EyeOff,
  Flame,
  Magnet,
  MoreHorizontal,
  Plug,
  RefreshCw,
  Search,
  Shuffle,
  Sparkles,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { resourceLabel } from '@/components/downloads/SaveResource';
import { copyToClipboard } from '@/utils/clipboard';
import {
  dismissDiscoveredCreatorV1,
  fetchCreatorDiscoverSourcesV1,
  fetchCreatorDiscoverV1,
  refreshCreatorDiscoverV1,
  setCreatorDiscoverDirectorySourceV1,
  subscribeDiscoveredCreatorV1,
  keepCreatorClue,
  sniffDiscoveredCreatorV1,
  type CreatorSniffItem,
  type CreatorSniffResponse,
  type CreatorDiscoverProfile,
} from '@/api/averaV1';
import {
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { IndependentFeed, Pin } from './IndependentFeed';
import { useApp } from '@/state/appStore';

export type CreatorDiscoverMode = 'recommended' | 'hot' | 'recent' | 'following' | 'random';

export interface CreatorDiscoverQueryParams {
  mode: CreatorDiscoverMode;
  scope: 'unowned' | 'owned' | 'all';
  category: string;
  style: string;
  source: string;
  q: string;
  limit: number;
  offset: number;
}

interface CreatorDiscoverViewProps {
  isAdmin: boolean;
  embedded?: boolean;
  onOpenOwnedCreator?: (creatorId: number) => void;
  externalSearch?: string;
  discoverMode?: CreatorDiscoverMode;
  availableModes?: readonly CreatorDiscoverMode[];
  onDiscoverModeChange?: (mode: CreatorDiscoverMode) => void;
  fetchDiscover?: (
    params: CreatorDiscoverQueryParams,
  ) => ReturnType<typeof fetchCreatorDiscoverV1>;
}

const MODE_META: ReadonlyArray<{ key: CreatorDiscoverMode; label: string }> = [
  { key: 'recommended', label: '为你推荐' },
  { key: 'hot', label: '实时飙升' },
  { key: 'recent', label: '最近活跃' },
  { key: 'following', label: '已关注' },
];

type DiscoverProfileCompat = CreatorDiscoverProfile & {
  pin_key?: string;
  pinned?: boolean;
  source_kind?: string;
  profile_label?: string;
  display_bio?: string;
  display_platform?: string;
  trend_badge?: string;
};

const PAGE_SIZE = 36;
const LEGACY_CURATED_LABELS = new Set(['站内精选', '精选底库', '精选发现', '站外精选', '内置资料', '基础参考']);

const EDITORIAL_GRADIENTS = [
  'from-rose-950/85 via-[#241226] to-[#120E1A]',
  'from-fuchsia-950/80 via-[#1E132B] to-[#120E1A]',
  'from-amber-950/75 via-[#24161D] to-[#120E1A]',
  'from-violet-950/85 via-[#18132B] to-[#120E1A]',
  'from-pink-950/80 via-[#251223] to-[#120E1A]',
];

function pickGradient(seed: string): string {
  let h = 0;
  for (let i = 0; i < seed.length; i += 1) {
    h = (h * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return EDITORIAL_GRADIENTS[h % EDITORIAL_GRADIENTS.length];
}

function formatRefreshStamp(raw?: string): string {
  const s = String(raw || '').trim();
  if (!s) return '';
  const m = s.match(/(\d{2}-\d{2})[T\s](\d{2}:\d{2})/);
  return m ? `${m[1]} ${m[2]}` : s.slice(0, 16);
}

function normalizeCompare(text: string): string {
  return text
    .replace(/[\s·•\-_:：/|,，。、「」『』【】()（）#]+/g, '')
    .trim()
    .toLowerCase();
}

const PLATFORM_DISPLAY_MAP: Record<string, string> = {
  onlyfans: 'OnlyFans',
  fansly: 'Fansly',
  fantia: 'Fantia',
  twitter: 'Twitter',
  fansone: 'FansOne',
  swag: 'SWAG',
  jvid: 'JVID',
  myfans: 'myfans',
  candfans: 'CandFans',
  patreon: 'Patreon',
  pornhub: 'Pornhub',
  x: 'X',
};

function normalizePlatformName(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return '';
  const hit = PLATFORM_DISPLAY_MAP[trimmed.toLowerCase()];
  return hit ?? trimmed;
}

function cleanReleaseSnippet(raw: string): string {
  const s = String(raw || '').trim();
  if (!s) return '';
  return s
    .replace(/\*[^*]{1,28}\*/g, ' ')
    .replace(/\[(?:fantia|onlyfans|fansly|fansone|twitter|swag|jvid|ltx[^\]]*|new|nowatermark|watermark|hd|4k|1080p|720p)[^\]]*\]/gi, ' ')
    .replace(/【[^】]{1,24}】/g, ' ')
    .replace(/\((?:1080p|720p|4k|2160p|60fps|hd|mp4|mkv|uncensored|no\s*watermark)\)/gi, ' ')
    .replace(/\b(?:1080p|720p|2160p|4k|60fps|hevc|x264|x265|h264|h265|web-dl|webrip)\b/gi, ' ')
    .replace(/\.(?:mp4|mkv|avi|wmv|mov|ts|zip|rar)\b/gi, ' ')
    .replace(/^\s*\d{3,6}\s*[-_.\s]+/, '')
    .replace(/\b(?:https?:\/\/)?(?:www\.)?[a-z0-9-]+\.(?:com|net|org|tv|cc|me|xyz|top|vip|club|io)\b/gi, ' ')
    .replace(/^[\s\-_|/:·]+|[\s\-_|/:·]+$/g, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

const PLATFORM_TAG_STOPWORDS = new Set([
  'onlyfans',
  'fansly',
  'fantia',
  'twitter',
  'x',
  'fansone',
  'swag',
  'jvid',
  'candfans',
  'manyvids',
  'patreon',
  'myfans',
  'pornhub',
]);

function parseTrendBadge(raw?: string): { rank: number | null; metricLine: string } {
  const s = String(raw || '').trim();
  if (!s) return { rank: null, metricLine: '' };
  const rankMatch = s.match(/#\s*(\d+)/);
  const rank = rankMatch ? Number(rankMatch[1]) : null;
  const cleaned = s
    .replace(/^(?:热榜|发布热度|实时热度)\s*#\s*\d+\s*[·•|/-]*\s*/i, '')
    .replace(/(\d+\s*部)近期资源/g, '$1新作')
    .replace(/新发布/g, '新作')
    .trim();
  return { rank: Number.isFinite(rank) && rank && rank > 0 ? rank : null, metricLine: cleaned };
}

function resolveCleanPlatform(c: DiscoverProfileCompat): string {
  const raw = (c.display_platform || c.platform || '').trim();
  if (!raw || LEGACY_CURATED_LABELS.has(raw)) return '';
  return normalizePlatformName(raw);
}

function resolveCategoryShortLabel(key: string, fallback: string): string {
  if (key === 'all') return '全部';
  if (key === 'cn_selfie') return '国产自拍';
  if (key === 'onlyfans') return 'OnlyFans';
  if (key === 'twitter_creator') return '推特';
  if (key === 'cn_studio') return '热门厂牌';
  return fallback;
}

function resolveSourceOptionLabel(opt: { key: string; label: string; kind?: string }): string {
  const kind = (opt.kind || opt.key || '').trim().toLowerCase();
  if (kind === 'live_trend') return '全网实时热度';
  if (kind === 'curated') return '口碑精选';
  const raw = (opt.label || '').trim();
  if (!raw || LEGACY_CURATED_LABELS.has(raw)) {
    return opt.key === 'all' ? '全部来源' : '口碑精选';
  }
  return raw;
}

function getSearchTerms(c: CreatorDiscoverProfile): string[] {
  const raw =
    c.search_keywords && c.search_keywords.length > 0
      ? c.search_keywords
      : [c.canonical_name, ...(c.aliases || [])];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const entry of raw) {
    const t = String(entry || '').trim();
    if (!t) continue;
    const key = t.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(t);
    if (out.length >= 3) break;
  }
  return out;
}

function friendlyActionError(err: unknown, fallback: string): string {
  const msg = err instanceof Error ? err.message : '';
  if (/401|403|forbidden|unauthorized|无权限|权限不足/i.test(msg)) {
    return '当前账号没有执行该操作的权限';
  }
  if (/timeout|timed out|network|failed to fetch|abort|502|503|504/i.test(msg)) {
    return '网络异常或服务暂未响应，请稍后重试';
  }
  return fallback;
}

export function CreatorDiscoverView(props:CreatorDiscoverViewProps) {
  const {authUser}=useApp();
  const viewer=String(authUser?.id ?? 'guest')+':'+authUser?.role;
  if(props.fetchDiscover || props.discoverMode || props.onOpenOwnedCreator) return <CreatorBoard {...props}/>;
  return <IndependentFeed key={viewer} admin={props.isAdmin} viewer={viewer}>
    {(group, initial)=><CreatorBoard key={group+initial} {...props} group={group} initial={initial}/>}
  </IndependentFeed>;
}

const CreatorBoard: React.FC<CreatorDiscoverViewProps & {group?:string;initial?:string}> = ({
  group, initial,
  isAdmin,
  embedded = false,
  onOpenOwnedCreator,
  externalSearch = '',
  discoverMode,
  availableModes,
  onDiscoverModeChange,
  fetchDiscover,
}) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, authUser, openLightbox, bossMode, lightbox } = useApp();

  const authKey = authUser ? `${authUser.id ?? 'user'}:${authUser.role ?? ''}` : 'guest';
  const actionGenRef = useRef(0);

  const [localMode, setLocalMode] = useState<CreatorDiscoverMode>('hot');
  const [shuffleNonce, setShuffleNonce] = useState(0);
  const visibleModes = useMemo(() => {
    if (!availableModes || availableModes.length === 0 || !onDiscoverModeChange) {
      return MODE_META;
    }
    const allowed = new Set<CreatorDiscoverMode>(availableModes);
    const filtered = MODE_META.filter((m) => allowed.has(m.key));
    return filtered.length > 0 ? filtered : MODE_META.filter((m) => m.key === 'recommended');
  }, [availableModes, onDiscoverModeChange]);

  const activeMode: CreatorDiscoverMode =
    discoverMode && (visibleModes.some((m) => m.key === discoverMode) || discoverMode === 'random')
      ? discoverMode
      : localMode;
  const canFetchMode = activeMode === 'random' || visibleModes.some((m) => m.key === activeMode);

  const [scope, setScope] = useState<'unowned' | 'owned' | 'all'>('all');
  const [category, setCategory] = useState<string>('all');
  const [style, setStyle] = useState<string>('');
  const [source, setSource] = useState<string>('all');
  const [localQ, setLocalQ] = useState<string>(initial||'');
  const [limit, setLimit] = useState<number>(PAGE_SIZE);
  const [adminToolsOpen, setAdminToolsOpen] = useState<boolean>(false);
  const [bioExpanded, setBioExpanded] = useState<boolean>(false);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [directoryBusy, setDirectoryBusy] = useState<boolean>(false);
  const [busyKeys, setBusyKeys] = useState<ReadonlySet<string>>(() => new Set());
  const [activeProfile, setActiveProfile] = useState<DiscoverProfileCompat | null>(null);
  const [failedUrls, setFailedUrls] = useState<ReadonlySet<string>>(() => new Set());
  const [cardPreviewIdx, setCardPreviewIdx] = useState<Record<string, number>>({});

  // Inline live sniff state inside profile sheet
  const [profileSniff, setProfileSniff] = useState<{
    key: string;
    loading: boolean;
    data: CreatorSniffResponse | null;
    error: string;
  } | null>(null);

  // Standalone ad-hoc keyword sniff modal
  const [sniffModal, setSniffModal] = useState<{
    creatorName: string;
    loading: boolean;
    data: CreatorSniffResponse | null;
    error: string;
  } | null>(null);

  const [clueStates, setClueStates] = useState<Record<string, string>>({});
  const clueGenRef = useRef(0);
  const clueBusyRef = useRef(new Set<string>());

  useEffect(() => {
    clueGenRef.current += 1;
    clueBusyRef.current.clear();
    setClueStates({});
  }, [authUser, sniffModal?.creatorName, activeProfile?.canonical_key]);

  useEffect(
    () => () => {
      clueGenRef.current += 1;
      clueBusyRef.current.clear();
    },
    [],
  );

  const isClueItem = (it: CreatorSniffItem) =>
    /^(magnet:|ed2k:)/i.test(String(it.uri || '').trim()) &&
    /^(|magnet|ed2k)$/i.test(String(it.protocol || it.kind || '').trim());

  const clueLabels: Record<string, string> = {
    pending: '保存中…',
    wanted: '已想看',
    owned: '已入库',
    ignored: '已忽略',
    deferred: '已延后',
    shared: '已保留',
  };

  const handleKeepClue = async (it: CreatorSniffItem) => {
    const uri = String(it.uri || '').trim();
    if (!isClueItem(it) || clueBusyRef.current.has(uri) || clueStates[uri]) return;
    const gen = clueGenRef.current;
    clueBusyRef.current.add(uri);
    setClueStates((p) => ({ ...p, [uri]: 'pending' }));
    try {
      const res = await keepCreatorClue(it);
      if (clueGenRef.current !== gen) return;
      setClueStates((p) => ({ ...p, [uri]: res.state || 'wanted' }));
      pushToast(res.message || '已保留线索', res.state === 'wanted' || res.state === 'shared' ? 'accent' : 'info');
      for (const queryKey of [['v1-pool-items'], ['v1-pool-channels'], ['radar', 'feed']]) {
        void qc.invalidateQueries({ queryKey });
      }
    } catch {
      if (clueGenRef.current !== gen) return;
      setClueStates((p) => {
        const n = { ...p };
        delete n[uri];
        return n;
      });
      pushToast('保留线索失败，请稍后重试', 'danger');
    } finally {
      if (clueGenRef.current === gen) clueBusyRef.current.delete(uri);
    }
  };

  const job = useRef(0);
  const profileSniffJob = useRef(0);

  const closeStudioSearch = () => {
    job.current += 1;
    setSniffModal(null);
  };

  useEffect(() => {
    closeStudioSearch();
    profileSniffJob.current += 1;
    setProfileSniff(null);
    return () => {
      job.current += 1;
      profileSniffJob.current += 1;
    };
  }, [authKey]);

  useEffect(() => {
    if (!bossMode) return;
    job.current += 1;
    setSniffModal(null);
  }, [bossMode]);

  useEffect(() => {
    if (!sniffModal || bossMode || Boolean(lightbox)) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      job.current += 1;
      setSniffModal(null);
    };
    window.addEventListener('keydown', onEsc, true);
    return () => window.removeEventListener('keydown', onEsc, true);
  }, [sniffModal, bossMode, lightbox]);

  const [publicSources, setPublicSources] = useState(['sukebei']);

  const handleAdHocSniff = async (c: Pick<CreatorDiscoverProfile, 'canonical_name'> & Partial<CreatorDiscoverProfile>) => {
    if (!isAdmin || !c.canonical_name.trim()) return;
    const generation = ++job.current;
    setSniffModal({ creatorName: c.display_name || c.canonical_name, loading: true, data: null, error: '' });
    try {
      const res = await sniffDiscoveredCreatorV1({
        name: c.canonical_name,
        public_sources: publicSources,
        aliases: c.aliases,
        handles: c.handles,
        limit: 20,
      });
      if (generation !== job.current) return;
      setSniffModal({ creatorName: c.display_name || c.canonical_name, loading: false, data: res, error: '' });
    } catch (e) {
      if (generation !== job.current) return;
      setSniffModal({
        creatorName: c.display_name || c.canonical_name,
        loading: false,
        data: null,
        error: friendlyActionError(e, '暂时未找到片源，可稍后重试或复制搜词。'),
      });
    }
  };

  const handleInlineProfileSniff = async (c: DiscoverProfileCompat) => {
    if (!isAdmin || !c.canonical_name.trim()) return;
    const key = c.canonical_key || c.canonical_name;
    const generation = ++profileSniffJob.current;
    setProfileSniff({ key, loading: true, data: null, error: '' });
    try {
      const res = await sniffDiscoveredCreatorV1({
        name: c.canonical_name,
        public_sources: publicSources,
        aliases: c.aliases,
        handles: c.handles,
        limit: 20,
      });
      if (generation !== profileSniffJob.current) return;
      setProfileSniff({ key, loading: false, data: res, error: '' });
    } catch (e) {
      if (generation !== profileSniffJob.current) return;
      setProfileSniff({
        key,
        loading: false,
        data: null,
        error: friendlyActionError(e, '暂时未搜到新片源，请稍后重试。'),
      });
    }
  };

  const openProfile = (c: DiscoverProfileCompat, autoSniff = false) => {
    setActiveProfile(c);
    setBioExpanded(false);
    const key = c.canonical_key || c.canonical_name;
    if (profileSniff?.key !== key) {
      profileSniffJob.current += 1;
      setProfileSniff(null);
    }
    if (autoSniff && isAdmin) {
      void handleInlineProfileSniff(c);
    }
  };

  const effectiveQ = (embedded ? externalSearch : localQ || externalSearch).trim();

  useEffect(() => {
    actionGenRef.current += 1;
    setActiveProfile(null);
    setBioExpanded(false);
    setBusyKeys(new Set());
    setRefreshing(false);
    setFailedUrls(new Set());
  }, [authKey]);

  useEffect(() => {
    if (!activeProfile) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setActiveProfile(null);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeProfile]);

  useEffect(() => {
    setLimit(PAGE_SIZE);
  }, [activeMode, scope, category, style, source, effectiveQ]);

  const { data, isLoading, isError, refetch, dataUpdatedAt } = useQuery({
    queryKey: [
      'v1-creator-discover',
      authKey,
      activeMode,
      activeMode === 'random' ? shuffleNonce : 0,
      scope,
      category,
      style,
      source,
      effectiveQ,
      limit,
      group,
    ],
    enabled: canFetchMode && !bossMode,
    queryFn: () =>
      fetchDiscover
        ? fetchDiscover({
            mode: activeMode,
            scope,
            category,
            style,
            source,
            q: effectiveQ,
            limit,
            offset: 0,
          })
        : fetchCreatorDiscoverV1({
            mode: activeMode,
            scope,
            category: group === 'cn_studio' ? 'cn_studio' : category === 'all' && group ? 'people' : category,
            style,
            source,
            q: effectiveQ,
            limit,
            offset: 0,
          }),
    staleTime: activeMode === 'random' ? 0 : 30_000,
    placeholderData: (prev, prior) =>
      activeMode !== 'random' &&
      prior?.queryKey[1] === authKey &&
      prior.queryKey[2] === activeMode &&
      prior.queryKey[4] === scope &&
      prior.queryKey[5] === category &&
      prior.queryKey[6] === style &&
      prior.queryKey[7] === source &&
      prior.queryKey[8] === effectiveQ
        ? prev
        : undefined,
  });

  const { data: sourcesInfo, refetch: refetchSources } = useQuery({
    queryKey: ['v1-creator-discover-sources', authKey],
    queryFn: fetchCreatorDiscoverSourcesV1,
    enabled: !bossMode,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!data?.visuals_warming || !canFetchMode || bossMode) return;
    const tid = window.setTimeout(() => {
      void refetch();
    }, 3500);
    return () => window.clearTimeout(tid);
  }, [data?.visuals_warming, dataUpdatedAt, refetch, canFetchMode, bossMode]);

  const items: DiscoverProfileCompat[] = (data?.items ?? []) as DiscoverProfileCompat[];
  const categories = data?.categories ?? [
    { key: 'all', label: '全部分类' },
    { key: 'cn_selfie', label: '国产自拍' },
    { key: 'onlyfans', label: 'OnlyFans' },
    { key: 'twitter_creator', label: '推特女菩萨' },
    { key: 'cn_studio', label: '热门厂牌' },
  ];
  const tasteSet = useMemo(() => new Set(data?.user_taste_tags ?? []), [data?.user_taste_tags]);
  const orderedStyles = useMemo(() => {
    const raw = (data?.styles ?? []).filter((s) => !PLATFORM_TAG_STOPWORDS.has(normalizeCompare(s)));
    const liked = raw.filter((s) => tasteSet.has(s));
    const rest = raw.filter((s) => !tasteSet.has(s));
    return [...liked, ...rest].slice(0, 14);
  }, [data?.styles, tasteSet]);

  const sourceOpts = data?.sources ?? [];
  const pluginCount = sourcesInfo?.registered_plugins?.length ?? 0;
  const directorySources = data?.directory_sources ?? sourcesInfo?.directory_sources;
  const publicVisualsEnabled = Boolean(directorySources?.portraits && directorySources?.identity);
  const showDirectoryEnablePrompt =
    isAdmin && Boolean(directorySources) && (!directorySources?.portraits || !directorySources?.identity);

  const hasActiveFilters = scope !== 'all' || category !== 'all' || Boolean(style) || source !== 'all';

  const resetFilters = () => {
    setScope('all');
    setCategory('all');
    setStyle('');
    setSource('all');
  };

  const currentProfile = useMemo<DiscoverProfileCompat | null>(() => {
    if (!activeProfile) return null;
    const targetKey = activeProfile.canonical_key || activeProfile.canonical_name;
    return items.find((it) => (it.canonical_key || it.canonical_name) === targetKey) || activeProfile;
  }, [activeProfile, items]);

  const markImageFailed = (url: string) => {
    if (!url) return;
    setFailedUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  const resolveAvatarUrl = (c: CreatorDiscoverProfile): string => {
    const trimmed = String(c.avatar_url || '').trim();
    if (!trimmed) return '';
    const resolved = transport.resolveMediaUrl(trimmed);
    if (!resolved || failedUrls.has(resolved)) return '';
    // c4 assets are work preview contact-sheets/screenshots, not face portraits:
    // if duplicated in preview_images, keep it exclusively as a full-bleed 16:10 hero cover.
    const isWorkPreviewAsset =
      /\/creators\/discover\/asset\/c4/i.test(trimmed) && !/\/creators\/discover\/asset\/c5/i.test(trimmed);
    if (isWorkPreviewAsset) {
      const inPreviews = (c.preview_images || []).some((raw) => {
        const p = String(raw || '').trim();
        return p === trimmed || (p && transport.resolveMediaUrl(p) === resolved);
      });
      if (inPreviews) return '';
    }
    return resolved;
  };

  const resolveWorkPreviews = (c: CreatorDiscoverProfile, avatarUrl = ''): string[] => {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const raw of c.preview_images || []) {
      const trimmed = String(raw || '').trim();
      if (!trimmed) continue;
      const resolved = transport.resolveMediaUrl(trimmed);
      if (!resolved || seen.has(resolved) || failedUrls.has(resolved)) continue;
      if (avatarUrl && resolved === avatarUrl) continue;
      seen.add(resolved);
      out.push(resolved);
      if (out.length >= 3) break;
    }
    return out;
  };

  const openOwnedWorks = (cid: number) => {
    if (onOpenOwnedCreator) {
      onOpenOwnedCreator(cid);
    } else {
      navigate(`/influencers?creator=${cid}`);
    }
  };

  const handleCopyKeywords = async (c: CreatorDiscoverProfile) => {
    const terms = getSearchTerms(c).join(' / ');
    if (!terms) return;
    const ok = await copyToClipboard(terms);
    pushToast(ok ? `已复制搜词：${terms}` : '复制失败，请手动复制', ok ? 'accent' : 'danger');
  };

  const handleSubscribe = async (c: DiscoverProfileCompat) => {
    if (!isAdmin) {
      pushToast('当前账号没有追更管理权限', 'info');
      return;
    }
    const k = `sub-${c.canonical_key || c.canonical_name}`;
    if (busyKeys.has(k)) return;
    const gen = actionGenRef.current;
    setBusyKeys((prev) => new Set(prev).add(k));
    try {
      const res = await subscribeDiscoveredCreatorV1({
        canonical_name: c.canonical_name,
        display_name: c.display_name,
        kind: c.kind,
        platform: c.platform,
        aliases: c.aliases,
        handles: c.handles,
        bio: c.bio,
        subscribed: !c.subscribed,
      });
      if (actionGenRef.current !== gen) return;
      const labelName = c.display_name || c.canonical_name;
      pushToast(
        res.subscribed ? `已关注「${labelName}」，并同步到自动识别词典` : `已取消关注「${labelName}」`,
        res.subscribed ? 'accent' : 'info',
      );
      setActiveProfile((prev) =>
        prev && (prev.canonical_key || prev.canonical_name) === (c.canonical_key || c.canonical_name)
          ? { ...prev, subscribed: res.subscribed, creator_id: res.creator_id || prev.creator_id }
          : prev,
      );
      void qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
      void qc.invalidateQueries({ queryKey: ['v1-creator-subscriptions'] });
    } catch (e) {
      if (actionGenRef.current !== gen) return;
      pushToast(friendlyActionError(e, '关注操作未能完成，请稍后重试'), 'danger');
    } finally {
      if (actionGenRef.current === gen) {
        setBusyKeys((prev) => {
          if (!prev.has(k)) return prev;
          const next = new Set(prev);
          next.delete(k);
          return next;
        });
      }
    }
  };

  const handleDismiss = async (c: DiscoverProfileCompat) => {
    if (!isAdmin) {
      pushToast('当前账号没有隐藏推荐的权限', 'info');
      return;
    }
    const ck = c.canonical_key || c.canonical_name;
    const k = `dismiss-${ck}`;
    if (busyKeys.has(k)) return;
    const gen = actionGenRef.current;
    setBusyKeys((prev) => new Set(prev).add(k));
    try {
      await dismissDiscoveredCreatorV1(ck, true);
      if (actionGenRef.current !== gen) return;
      pushToast(`已隐藏「${c.display_name || c.canonical_name}」，后续不再显示`, 'info');
      setActiveProfile((prev) =>
        prev && (prev.canonical_key || prev.canonical_name) === ck ? null : prev,
      );
      void qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
    } catch (e) {
      if (actionGenRef.current !== gen) return;
      pushToast(friendlyActionError(e, '隐藏操作未能完成，请稍后重试'), 'danger');
    } finally {
      if (actionGenRef.current === gen) {
        setBusyKeys((prev) => {
          if (!prev.has(k)) return prev;
          const next = new Set(prev);
          next.delete(k);
          return next;
        });
      }
    }
  };

  const handleRefreshBoard = async () => {
    if (!isAdmin || refreshing) return;
    const gen = actionGenRef.current;
    setRefreshing(true);
    try {
      const res = await refreshCreatorDiscoverV1({ warm_visuals: true, visual_limit: 28 });
      if (actionGenRef.current !== gen) return;
      setFailedUrls(new Set());
      const parts: string[] = [];
      if (res.ingested > 0) {
        parts.push(`已更新 ${res.ingested} 位热门网黄`);
      }
      if (res.visuals_queued > 0) {
        parts.push(`正在补齐 ${res.visuals_queued} 位实景预览图`);
      }
      pushToast(parts.length > 0 ? parts.join(' · ') : '热榜已是最新状态', 'accent');
      await Promise.all([refetch(), refetchSources()]);
    } catch (e) {
      if (actionGenRef.current !== gen) return;
      pushToast(friendlyActionError(e, '更新热榜未能完成，请稍后重试'), 'danger');
    } finally {
      if (actionGenRef.current === gen) setRefreshing(false);
    }
  };

  const handleTogglePublicVisuals = async (enable: boolean) => {
    if (!isAdmin || directoryBusy) return;
    const gen = actionGenRef.current;
    setDirectoryBusy(true);
    try {
      await setCreatorDiscoverDirectorySourceV1('portraits', enable);
      await setCreatorDiscoverDirectorySourceV1('identity', enable);
      if (actionGenRef.current !== gen) return;
      if (enable) {
        setFailedUrls(new Set());
        await refreshCreatorDiscoverV1({ warm_visuals: true, visual_limit: 36 });
        if (actionGenRef.current !== gen) return;
        pushToast('已开启公开封面与头像补图，正在抓取创作者预览图', 'accent');
      } else {
        pushToast('已关闭公开封面与头像自动补图', 'info');
      }
      await Promise.all([refetch(), refetchSources()]);
    } catch (e) {
      if (actionGenRef.current !== gen) return;
      pushToast(friendlyActionError(e, enable ? '开启公开补图失败，请稍后重试' : '关闭公开补图失败，请稍后重试'), 'danger');
    } finally {
      if (actionGenRef.current === gen) setDirectoryBusy(false);
    }
  };

  const activeKey = currentProfile ? currentProfile.canonical_key || currentProfile.canonical_name : '';
  const activeDisplayName = currentProfile
    ? (currentProfile.display_name || currentProfile.canonical_name || '').trim() || '未命名网黄'
    : '';
  const activeAvatarUrl = currentProfile ? resolveAvatarUrl(currentProfile) : '';
  const activePreviews = currentProfile ? resolveWorkPreviews(currentProfile, activeAvatarUrl) : [];
  const activeBio = currentProfile ? (currentProfile.display_bio || currentProfile.bio || '').trim() : '';
  const activePlatform = currentProfile ? resolveCleanPlatform(currentProfile) : '';
  const activeAliases = currentProfile
    ? (currentProfile.aliases || [])
        .map((a) => String(a || '').trim())
        .filter((a) => a && normalizeCompare(a) !== normalizeCompare(activeDisplayName))
    : [];
  const activeTerms = currentProfile ? getSearchTerms(currentProfile) : [];
  const activeSubBusy = activeKey ? busyKeys.has(`sub-${activeKey}`) : false;
  const activeDismissBusy = activeKey ? busyKeys.has(`dismiss-${activeKey}`) : false;
  const isLongActiveBio = activeBio.length > 130;

  // Merge inline live sniff items + cached sample releases cleanly (deduped by URI)
  const mergedProfileReleases = useMemo<CreatorSniffItem[]>(() => {
    if (!currentProfile) return [];
    const liveItems = profileSniff?.key === activeKey && profileSniff.data?.items ? profileSniff.data.items : [];
    const cachedItems = Array.isArray(currentProfile.sample_releases) ? currentProfile.sample_releases : [];
    const seen = new Set<string>();
    const out: CreatorSniffItem[] = [];
    for (const item of [...liveItems, ...cachedItems]) {
      const k = String(item.uri || item.title || '').trim();
      if (!k || seen.has(k)) continue;
      seen.add(k);
      out.push(item);
    }
    return out;
  }, [currentProfile, profileSniff, activeKey]);

  return (
    <div className="space-y-4">
      {/* 清爽两行探索栏：第一行赛道 + 排序视角 + 收录范围，第二行风格横滑条 */}
      <div className="space-y-2.5">
        {/* 独立页（非嵌入模式）才显示搜索框，嵌入「国产/网黄」Tab 时复用顶部统一搜索栏 */}
        {!embedded ? (
          <div className="flex items-center gap-2">
            <div className="relative flex-1 max-w-md">
              <Search className="w-3.5 h-3.5 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                value={localQ}
                onChange={(e) => setLocalQ(e.target.value)}
                placeholder="搜网黄艺名、别名、风格或账号…"
                maxLength={80}
                className="w-full pl-8 pr-7 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--accent)]"
              />
              {localQ ? (
                <button
                  type="button"
                  aria-label="清空搜索"
                  onClick={() => setLocalQ('')}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer"
                >
                  <X className="w-3 h-3" />
                </button>
              ) : null}
            </div>
            {isAdmin && effectiveQ ? (
              <GlassCapsule
                size="sm"
                onClick={() => void handleAdHocSniff({ canonical_name: effectiveQ })}
              >
                <Magnet className="w-3.5 h-3.5" /> 全网搜「{effectiveQ.slice(0, 10)}」
              </GlassCapsule>
            ) : null}
          </div>
        ) : isAdmin && effectiveQ ? (
          <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-2xl bg-white/[0.04] border border-white/[0.08] text-xs">
            <span className="text-[var(--text-dim)] truncate">
              正在筛选「<strong className="text-white">{effectiveQ}</strong>」
            </span>
            <GlassCapsule
              size="sm"
              onClick={() => void handleAdHocSniff({ canonical_name: effectiveQ })}
            >
              <Magnet className="w-3.5 h-3.5" /> 直接全网搜片源
            </GlassCapsule>
          </div>
        ) : null}

        {/* Row 1: 赛道直达 + 排序视角 + 收录筛选 + 管理员热榜维护 */}
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          {/* 赛道大类一键直达 */}
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5 max-w-full">
            {categories.map((cat) => {
              const active = category === cat.key;
              return (
                <button
                  key={cat.key}
                  type="button"
                  onClick={() => setCategory(cat.key)}
                  className={`px-3 py-1.5 rounded-full text-xs font-medium whitespace-nowrap transition-all cursor-pointer ${
                    active
                      ? 'bg-[var(--accent)] text-[var(--on-accent)] shadow-sm'
                      : 'bg-white/[0.05] text-white/75 hover:text-white hover:bg-white/[0.1] border border-white/[0.07]'
                  }`}
                >
                  {resolveCategoryShortLabel(cat.key, cat.label)}
                </button>
              );
            })}
          </div>

          {/* 右侧：视角切换 + 随机换一批 + 收录状态 + 管理员热榜更新 */}
          <div className="flex flex-wrap items-center gap-1.5">
            <div className="inline-flex items-center p-0.5 rounded-full bg-white/[0.04] border border-white/[0.08]">
              {visibleModes.map((m) => (
                <button
                  key={m.key}
                  type="button"
                  onClick={() => {
                    if (m.key !== activeMode) {
                      setLocalMode(m.key);
                      if (m.key === 'following') setScope('all');
                      onDiscoverModeChange?.(m.key);
                    }
                  }}
                  className={`px-2.5 py-1 rounded-full text-[11.5px] font-medium transition-colors cursor-pointer ${
                    activeMode === m.key
                      ? 'bg-white/15 text-white'
                      : 'text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  {m.label}
                </button>
              ))}
              <button
                type="button"
                title="随机逛逛，换一批惊喜"
                onClick={() => {
                  setLocalMode('random');
                  setShuffleNonce((n) => n + 1);
                  onDiscoverModeChange?.('random');
                }}
                className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11.5px] font-medium transition-colors cursor-pointer ${
                  activeMode === 'random'
                    ? 'bg-[var(--soft)] text-[var(--ink)]'
                    : 'text-[var(--text-dim)] hover:text-white'
                }`}
              >
                <Shuffle className="w-3 h-3" /> 换一批
              </button>
            </div>

            {/* 未收录 / 已入库 / 全部 */}
            <div className="inline-flex items-center p-0.5 rounded-full bg-white/[0.04] border border-white/[0.08] text-[11.5px]">
              {(
                [
                  ['all', '全部', data ? data.owned_total + data.unowned_total : null],
                  ['unowned', '未收录', data ? data.unowned_total : null],
                  ['owned', '已入库', data ? data.owned_total : null],
                ] as const
              ).map(([k, lbl, cnt]) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setScope(k)}
                  className={`px-2.5 py-1 rounded-full transition-colors cursor-pointer tabular-nums ${
                    scope === k
                      ? 'bg-white/15 text-white font-medium'
                      : 'text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  {lbl}
                  {cnt != null ? <span className="ml-0.5 opacity-70">{cnt}</span> : null}
                </button>
              ))}
            </div>

            {isAdmin ? (
              <div className="inline-flex items-center gap-1">
                <GlassCapsule
                  size="sm"
                  onClick={() => void handleRefreshBoard()}
                  disabled={refreshing}
                  title={
                    sourcesInfo?.last_refresh_at
                      ? `上次更新：${formatRefreshStamp(sourcesInfo.last_refresh_at)}`
                      : '同步实时热榜并补齐预览图'
                  }
                >
                  <RefreshCw className={`w-3.5 h-3.5 text-[var(--ink)] ${refreshing ? 'animate-spin' : ''}`} />
                  {refreshing ? '更新中…' : '更新热榜'}
                </GlassCapsule>
                <button
                  type="button"
                  aria-label="更多热榜工具"
                  title="补图与来源设置"
                  onClick={() => setAdminToolsOpen((v) => !v)}
                  className={`p-1.5 rounded-full border transition-colors cursor-pointer ${
                    adminToolsOpen
                      ? 'bg-white/15 border-white/25 text-white'
                      : 'bg-white/[0.04] border-white/[0.08] text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  <MoreHorizontal className="w-4 h-4" />
                </button>
              </div>
            ) : null}
          </div>
        </div>

        {/* Row 2: 风格标签横滑条（偏好标签自然排在最前） */}
        {orderedStyles.length > 0 || sourceOpts.length > 2 ? (
          <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
            {sourceOpts.length > 2 ? (
              <div className="flex items-center gap-1 mr-1 pr-2 border-r border-white/10">
                {sourceOpts.map((so) => (
                  <button
                    key={so.key}
                    type="button"
                    onClick={() => setSource(so.key)}
                    className={`px-2.5 py-0.5 rounded-full border transition-colors cursor-pointer ${
                      source === so.key
                        ? 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.45)] font-medium'
                        : 'bg-white/[0.03] text-[var(--text-dim)] border-white/[0.07] hover:text-white'
                    }`}
                  >
                    {resolveSourceOptionLabel(so)}
                  </button>
                ))}
              </div>
            ) : null}

            {orderedStyles.map((s) => {
              const active = style === s;
              const isTaste = tasteSet.has(s);
              return (
                <button
                  key={s}
                  type="button"
                  onClick={() => setStyle(active ? '' : s)}
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full border transition-colors cursor-pointer ${
                    active
                      ? 'bg-[var(--accent)] text-[var(--on-accent)] border-transparent font-semibold'
                      : isTaste
                        ? 'bg-[var(--soft)]/60 text-white/90 border-[rgba(var(--ink-rgb),0.3)] hover:bg-[var(--soft)]'
                        : 'bg-white/[0.04] text-white/70 border-white/[0.07] hover:bg-white/[0.1] hover:text-white'
                  }`}
                >
                  {isTaste && !active ? <Sparkles className="w-2.5 h-2.5 text-[var(--ink)]" /> : null}
                  #{s}
                  {active ? <X className="w-3 h-3" /> : null}
                </button>
              );
            })}

            {hasActiveFilters ? (
              <button
                type="button"
                onClick={resetFilters}
                className="px-2 py-0.5 text-[11px] text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                清空筛选
              </button>
            ) : null}

            {data?.visuals_warming ? (
              <span className="ml-auto inline-flex items-center gap-1 text-[11px] text-[var(--gold)]">
                <RefreshCw className="w-3 h-3 animate-spin" /> 正在补齐预览图…
              </span>
            ) : null}
          </div>
        ) : null}

        {/* 管理员公开补图引导条 */}
        {showDirectoryEnablePrompt ? (
          <div className="rounded-2xl border border-[rgba(var(--ink-rgb),0.28)] bg-[var(--soft)]/55 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2.5 text-xs">
            <span className="text-white/85 leading-relaxed">
              公开头像与作品预览自动补图尚未开启，开启后将自动抓取创作者封面与头像
            </span>
            <PrimaryCta
              size="sm"
              disabled={directoryBusy || refreshing}
              onClick={() => void handleTogglePublicVisuals(true)}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${directoryBusy ? 'animate-spin' : ''}`} />
              {directoryBusy ? '开启并补图中…' : '一键开启并补图'}
            </PrimaryCta>
          </div>
        ) : null}

        {/* 管理员收纳工具面板（平时默认收起） */}
        {isAdmin && adminToolsOpen ? (
          <div className="rounded-2xl border border-white/[0.09] bg-white/[0.03] p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex flex-wrap items-center gap-3">
              {directorySources ? (
                <button
                  type="button"
                  role="switch"
                  aria-checked={publicVisualsEnabled}
                  disabled={directoryBusy || refreshing}
                  onClick={() => void handleTogglePublicVisuals(!publicVisualsEnabled)}
                  className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-full border text-xs transition-colors cursor-pointer disabled:opacity-50 ${
                    publicVisualsEnabled
                      ? 'bg-emerald-500/15 border-emerald-400/40 text-emerald-200'
                      : 'bg-white/[0.04] border-white/15 text-white/75 hover:text-white'
                  }`}
                >
                  <span
                    className={`w-2 h-2 rounded-full ${
                      publicVisualsEnabled ? 'bg-emerald-400' : 'bg-white/35'
                    }`}
                  />
                  <span>公开封面与头像补图：{publicVisualsEnabled ? '已开启' : '已关闭'}</span>
                </button>
              ) : null}
              <CoverReview key={authKey} missing={items.filter((it) => {
                const ava = resolveAvatarUrl(it);
                return !resolveWorkPreviews(it, ava).length && !ava;
              })} />
              <PublicSources value={publicSources} onChange={setPublicSources} />
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
              {sourcesInfo?.last_refresh_at ? (
                <span className="tabular-nums">上次更新 {formatRefreshStamp(sourcesInfo.last_refresh_at)}</span>
              ) : null}
              <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=plugins')}>
                <Plug className="w-3.5 h-3.5 text-violet-300" />
                {pluginCount > 0 ? `榜单插件 (${pluginCount})` : '扩展榜单插件'}
              </GlassCapsule>
            </div>
          </div>
        ) : null}
      </div>

      {/* 杂志级统一卡片墙（等高 16:10 视觉头图，彻底消除参差破洞） */}
      {isLoading && items.length === 0 ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <SkeletonBlock key={i} className="h-72 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <EmptyGlassState
          title="热榜加载失败"
          desc="请检查与服务器的连接状态后重试。"
          action={<PrimaryCta size="sm" onClick={() => void refetch()}>重新加载</PrimaryCta>}
        />
      ) : items.length === 0 ? (
        <EmptyGlassState
          title={
            activeMode === 'following'
              ? '还没有关注任何热榜网黄'
              : scope === 'owned'
                ? '当前筛选下没有已入库的网黄'
                : '没有找到符合条件的网黄'
          }
          desc={
            activeMode === 'following'
              ? '切换到「实时飙升」或「为你推荐」，看到喜欢的点一下「关注」即可。'
              : '试试切换赛道、清空筛选或点「更新热榜」拉取最新动态。'
          }
          action={
            <GlassCapsule
              size="sm"
              onClick={() => {
                resetFilters();
                setLocalQ('');
                if (activeMode === 'following') setLocalMode('hot');
              }}
            >
              回到热榜
            </GlassCapsule>
          }
        />
      ) : (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {items.map((c, idx) => {
              const cardKey = c.canonical_key || c.canonical_name;
              const isOwned = c.owned_count > 0;
              const isLive = c.source_kind === 'live_trend' || c.source === 'live_trend' || c.source === 'plugin';
              const displayRank = activeMode === 'hot' ? idx + 1 : null;
              const avatarUrl = resolveAvatarUrl(c);
              const previews = resolveWorkPreviews(c, avatarUrl);
              const activePreviewIdx = previews.length > 0 ? (cardPreviewIdx[cardKey] ?? 0) % previews.length : 0;
              const activePreviewUrl = previews[activePreviewIdx] || '';
              const displayName = (c.display_name || c.canonical_name || '').trim() || '未命名网黄';
              const platformText = resolveCleanPlatform(c);
              const primaryHandle = (c.handles?.[0] || '').trim();
              const subBusy = busyKeys.has(`sub-${cardKey}`);
              const dismissBusy = busyKeys.has(`dismiss-${cardKey}`);
              const showDismiss = isAdmin && !isOwned;
              const normPlatform = normalizeCompare(platformText);
              const visibleTags = (() => {
                const seen = new Set<string>();
                const out: string[] = [];
                for (const rawTag of c.style_tags || []) {
                  const tg = String(rawTag || '').trim();
                  if (!tg) continue;
                  const normTg = normalizeCompare(tg);
                  if (
                    !normTg ||
                    PLATFORM_TAG_STOPWORDS.has(normTg) ||
                    (normPlatform && normTg === normPlatform) ||
                    seen.has(normTg)
                  ) {
                    continue;
                  }
                  seen.add(normTg);
                  out.push(tg);
                  if (out.length >= 3) break;
                }
                return out;
              })();
              const readyCount = Number(c.ready_release_count || 0);
              const trend = parseTrendBadge(c.trend_badge);
              const rawBioOrReason =
                (c.match_reason && !c.match_reason.startsWith('风格参考') ? c.match_reason : '') ||
                cleanReleaseSnippet(c.display_bio || c.bio || '');
              const highlightLine = trend.metricLine || rawBioOrReason;
              const fallbackWorkExcerpts = (() => {
                const rawPool = [...(c.recent_highlights || []), ...(c.signature_works || [])];
                const seen = new Set<string>();
                const out: string[] = [];
                for (const raw of rawPool) {
                  const cleaned = cleanReleaseSnippet(raw);
                  if (!cleaned || cleaned.length < 3) continue;
                  const norm = normalizeCompare(cleaned);
                  if (!norm || norm === normalizeCompare(displayName) || seen.has(norm)) continue;
                  seen.add(norm);
                  out.push(cleaned);
                  if (out.length >= 2) break;
                }
                return out;
              })();

              return (
                <article
                  key={cardKey}
                  className={[
                    'group rounded-2xl overflow-hidden flex flex-col bg-[var(--card)] border transition-all duration-300 min-w-0 shadow-[0_8px_28px_rgba(0,0,0,0.22)]',
                    isOwned
                      ? 'border-emerald-400/35 hover:border-emerald-400/70'
                      : 'border-white/[0.08] hover:border-[rgba(var(--ink-rgb),0.5)]',
                  ].join(' ')}
                >
                  {/* 杂志级 16:10 单张全出血头图（告别碎裂邮票格；无作品图时启用柔焦人像画报或典雅排印卡面） */}
                  <div
                    onClick={() => openProfile(c)}
                    className="relative aspect-[16/10] w-full overflow-hidden bg-[#15111D] cursor-pointer"
                  >
                    {activePreviewUrl ? (
                      <>
                        <img
                          key={activePreviewUrl}
                          src={activePreviewUrl}
                          alt={displayName}
                          loading="lazy"
                          decoding="async"
                          onError={() => markImageFailed(activePreviewUrl)}
                          className="w-full h-full object-cover object-[50%_18%] group-hover:scale-[1.04] transition-transform duration-500"
                        />
                        {previews.length > 1 ? (
                          <div
                            onClick={(e) => {
                              e.stopPropagation();
                              setCardPreviewIdx((prev) => ({
                                ...prev,
                                [cardKey]: ((prev[cardKey] ?? 0) + 1) % previews.length,
                              }));
                            }}
                            title="切换下一张预览图"
                            className="absolute bottom-2 right-2.5 z-10 inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-black/65 hover:bg-black/85 backdrop-blur-md border border-white/15 text-[10px] text-white/90 tabular-nums cursor-pointer transition-colors"
                          >
                            <span className="inline-flex items-center gap-1">
                              {previews.map((_, idx) => (
                                <span
                                  key={idx}
                                  className={`w-1.5 h-1.5 rounded-full transition-all ${
                                    idx === activePreviewIdx ? 'bg-white scale-110' : 'bg-white/35'
                                  }`}
                                />
                              ))}
                            </span>
                            <span>
                              {activePreviewIdx + 1}/{previews.length}
                            </span>
                          </div>
                        ) : null}
                      </>
                    ) : avatarUrl ? (
                      /* 有头像无作品预览图：编辑部人像画报（柔焦氛围底 + 居中锐利肖像） */
                      <div className="relative w-full h-full flex items-center justify-center overflow-hidden">
                        <img
                          src={avatarUrl}
                          alt=""
                          loading="lazy"
                          decoding="async"
                          onError={() => markImageFailed(avatarUrl)}
                          className="absolute inset-0 w-full h-full object-cover scale-125 blur-xl opacity-45"
                        />
                        <div className="absolute inset-0 bg-gradient-to-b from-black/25 via-black/35 to-[#120E1A]/90" />
                        <div className="relative z-[1] flex flex-col items-center gap-2">
                          <img
                            src={avatarUrl}
                            alt={displayName}
                            loading="lazy"
                            decoding="async"
                            onError={() => markImageFailed(avatarUrl)}
                            className="w-20 h-20 rounded-full object-cover object-top ring-2 ring-white/25 shadow-2xl group-hover:scale-105 transition-transform duration-500"
                          />
                          {platformText ? (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-black/50 text-white/85 border border-white/15 backdrop-blur-md">
                              {platformText}
                            </span>
                          ) : null}
                        </div>
                      </div>
                    ) : (
                      /* 无图时的紧凑信息卡头（展示平台徽章 + 创作者名 + 代表作/近期动态摘录） */
                      <div
                        className={`w-full h-full bg-gradient-to-br ${pickGradient(cardKey)} px-4 pt-10 pb-8 flex flex-col justify-between text-left border-b border-white/[0.06]`}
                      >
                        <div className="flex items-center justify-between gap-2 min-w-0">
                          <div className="min-w-0 flex-1">
                            <div className="text-[15px] font-bold text-white/95 truncate leading-snug">
                              {displayName}
                            </div>
                            {primaryHandle ? (
                              <div className="text-[11px] font-mono text-white/55 truncate mt-0.5">
                                {primaryHandle}
                              </div>
                            ) : null}
                          </div>
                          {platformText ? (
                            <span className="shrink-0 px-2 py-0.5 rounded-full text-[10px] font-medium bg-black/40 text-white/85 border border-white/15">
                              {platformText}
                            </span>
                          ) : null}
                        </div>
                        <div className="space-y-1 min-w-0">
                          {fallbackWorkExcerpts.length > 0 ? (
                            fallbackWorkExcerpts.map((excerpt, i) => (
                              <p
                                key={i}
                                className="text-[11px] text-white/75 line-clamp-1 leading-relaxed flex items-center gap-1.5"
                              >
                                <span className="w-1 h-1 rounded-full bg-[var(--ink)]/80 shrink-0" />
                                <span className="truncate">{excerpt}</span>
                              </p>
                            ))
                          ) : (
                            <p className="text-[11px] text-white/60 line-clamp-2 leading-relaxed">
                              {highlightLine || (isLive ? '近期活跃 · 点击查看档案与可用片源' : '点击查看档案与可用片源')}
                            </p>
                          )}
                        </div>
                      </div>
                    )}

                    <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/65 via-transparent to-black/15" />

                    {/* 左上角标：已入库 / 实时飙升连续排位 / 实时热榜 */}
                    <div className="absolute top-2.5 left-2.5 z-10 flex items-center gap-1.5">
                      {isOwned ? (
                        <span className="px-2 py-0.5 rounded-full text-[10.5px] font-bold bg-emerald-500/90 text-slate-950 shadow inline-flex items-center gap-1 tabular-nums">
                          <CheckCircle2 className="w-3 h-3 shrink-0" /> 已入库 · {c.owned_count} 部
                        </span>
                      ) : displayRank !== null ? (
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10.5px] shadow inline-flex items-center gap-1 tabular-nums ${
                            displayRank <= 3
                              ? 'bg-gradient-to-r from-amber-300 via-rose-300 to-pink-400 text-slate-950 font-extrabold'
                              : 'bg-black/70 text-white/95 border border-white/15 backdrop-blur-md font-semibold'
                          }`}
                        >
                          <Flame className="w-3 h-3 shrink-0" /> #{displayRank}
                        </span>
                      ) : isLive ? (
                        <span className="px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-gradient-to-r from-rose-500/90 to-amber-500/90 text-white shadow inline-flex items-center gap-1">
                          <Flame className="w-3 h-3 shrink-0" /> 实时热榜
                        </span>
                      ) : null}
                    </div>

                    {/* 左下现成可下片源角标 */}
                    {readyCount > 0 ? (
                      <span className="absolute bottom-2 left-2.5 z-10 px-2 py-0.5 rounded-full text-[10px] font-medium bg-black/70 text-emerald-300 border border-emerald-400/35 backdrop-blur-sm inline-flex items-center gap-1 tabular-nums">
                        <Download className="w-2.5 h-2.5" /> 可下 {readyCount} 部
                      </span>
                    ) : null}

                    {/* 右上角：不感兴趣 */}
                    {showDismiss ? (
                      <button
                        type="button"
                        aria-label="不感兴趣，隐藏此推荐"
                        title="不感兴趣"
                        disabled={dismissBusy}
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleDismiss(c);
                        }}
                        className="absolute top-2.5 right-2.5 z-10 w-7 h-7 rounded-full bg-black/65 hover:bg-black/85 text-white/80 hover:text-white border border-white/15 sm:opacity-0 sm:group-hover:opacity-100 focus:opacity-100 transition-opacity flex items-center justify-center cursor-pointer disabled:opacity-50"
                      >
                        <EyeOff className="w-3.5 h-3.5" />
                      </button>
                    ) : null}
                  </div>

                  {/* 卡片信息体（保留独立头像，不与作品图混淆） */}
                  <div
                    onClick={() => openProfile(c)}
                    className="p-3.5 pb-2.5 flex-1 flex flex-col gap-2 cursor-pointer min-w-0"
                  >
                    <div className="flex items-start gap-2.5 min-w-0">
                      {avatarUrl ? (
                        <img
                          key={avatarUrl}
                          src={avatarUrl}
                          alt=""
                          loading="lazy"
                          onError={() => markImageFailed(avatarUrl)}
                          className="w-8 h-8 rounded-full object-cover object-top border border-[var(--stroke)] bg-[var(--card-hi)] shrink-0 mt-0.5"
                        />
                      ) : null}
                      <div className="space-y-0.5 min-w-0 flex-1">
                        <h3 className="text-sm font-bold text-white leading-snug truncate group-hover:text-[var(--ink)] transition-colors">
                          {displayName}
                        </h3>
                        <div className="flex items-center gap-1.5 text-[11px] text-[var(--text-dim)] truncate">
                          {platformText ? <span className="truncate">{platformText}</span> : null}
                          {platformText && primaryHandle ? <span className="opacity-40">·</span> : null}
                          {primaryHandle ? <span className="font-mono text-white/70 truncate">{primaryHandle}</span> : null}
                        </div>
                      </div>
                    </div>

                    {highlightLine ? (
                      <p className="text-[11.5px] text-white/70 line-clamp-1 leading-relaxed">
                        {highlightLine}
                      </p>
                    ) : null}

                    {visibleTags.length > 0 ? (
                      <div className="flex flex-wrap gap-1 mt-auto pt-0.5">
                        {visibleTags.map((tg) => (
                          <button
                            key={tg}
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setStyle(tg === style ? '' : tg);
                            }}
                            className={`px-2 py-0.5 rounded-full text-[10.5px] border transition-colors cursor-pointer truncate max-w-[9rem] ${
                              tg === style
                                ? 'bg-[var(--accent)] text-[var(--on-accent)] border-transparent font-semibold'
                                : 'bg-white/[0.04] text-white/75 border-white/[0.08] hover:bg-white/[0.12]'
                            }`}
                          >
                            #{tg}
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </div>

                  {/* 底部操作条：看本地 / 找片源 + 关注 */}
                  <div className="px-3.5 py-2.5 border-t border-white/[0.06] bg-black/20 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      {group === 'people' && c.pin_key && <Pin id={c.pin_key} saved={!!c.pinned} />}
                      {isOwned && c.creator_id ? (
                        <button
                          type="button"
                          onClick={() => openOwnedWorks(c.creator_id!)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-400/40 text-emerald-200 text-[11px] font-semibold cursor-pointer transition-colors"
                        >
                          看本地 ({c.owned_count}) <ExternalLink className="w-3 h-3" />
                        </button>
                      ) : isAdmin ? (
                        <button
                          type="button"
                          onClick={() => openProfile(c, readyCount === 0)}
                          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium border cursor-pointer transition-colors ${
                            readyCount > 0
                              ? 'bg-emerald-500/15 hover:bg-emerald-500/25 border-emerald-400/35 text-emerald-200'
                              : 'bg-white/[0.06] hover:bg-white/[0.12] border-white/[0.1] text-white/85'
                          }`}
                        >
                          <Magnet className="w-3 h-3" />
                          {readyCount > 0 ? `看片源 (${readyCount})` : '找片源'}
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => void handleCopyKeywords(c)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.1] text-white/80 cursor-pointer"
                        >
                          <Copy className="w-3 h-3" /> 复制搜词
                        </button>
                      )}
                    </div>

                    {isAdmin ? (
                      <button
                        type="button"
                        disabled={subBusy}
                        onClick={() => void handleSubscribe(c)}
                        className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium border transition-colors cursor-pointer disabled:opacity-50 shrink-0 ${
                          c.subscribed
                            ? 'bg-[var(--soft)] border-[rgba(var(--ink-rgb),0.45)] text-[var(--ink)]'
                            : 'bg-white/[0.05] hover:bg-white/[0.12] border-white/[0.1] text-white/80'
                        }`}
                      >
                        {c.subscribed ? <Check className="w-3 h-3" /> : <Bell className="w-3 h-3" />}
                        {c.subscribed ? '已关注' : '关注'}
                      </button>
                    ) : null}
                  </div>
                </article>
              );
            })}
          </div>

          {data?.has_more ? (
            <div className="flex justify-center pt-2">
              <GlassCapsule
                size="md"
                edgeLight
                onClick={() => setLimit((prev) => prev + PAGE_SIZE)}
              >
                加载更多（已显示 {items.length} / {data.total} 位）
              </GlassCapsule>
            </div>
          ) : null}
        </>
      )}

      {/* 沉浸式网黄档案弹窗（看图 + 简介 + 现成可下片源直出，种草拔草一气呵成） */}
      {currentProfile ? (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 bg-black/78 backdrop-blur-md flex items-center justify-center p-3 sm:p-4"
          onClick={() => setActiveProfile(null)}
        >
          <div
            className="w-full max-w-2xl max-h-[88vh] overflow-y-auto rounded-3xl glass-bar edge-light p-4 sm:p-6 space-y-4 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            {/* 顶部身份头 */}
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3 min-w-0 flex-1">
                {activeAvatarUrl ? (
                  <button
                    type="button"
                    aria-label="放大头像"
                    onClick={() =>
                      openLightbox([{ url: activeAvatarUrl, title: activeDisplayName }], 0)
                    }
                    className="w-12 h-12 sm:w-14 sm:h-14 rounded-full overflow-hidden border border-[var(--stroke)] hover:border-[var(--ink)] bg-[var(--card-hi)] shrink-0 cursor-pointer"
                  >
                    <img
                      src={activeAvatarUrl}
                      alt=""
                      onError={() => markImageFailed(activeAvatarUrl)}
                      className="w-full h-full object-cover object-top"
                    />
                  </button>
                ) : null}
                <div className="space-y-1 min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-lg font-bold text-white leading-snug break-words">
                      {activeDisplayName}
                    </h3>
                    {currentProfile.owned_count > 0 ? (
                      <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/25 text-emerald-200 border border-emerald-400/40 shrink-0 tabular-nums">
                        已入库 · {currentProfile.owned_count} 部
                      </span>
                    ) : null}
                    {currentProfile.trend_badge ? (
                      <span className="px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-rose-500/20 text-rose-200 border border-rose-400/35 shrink-0">
                        {currentProfile.trend_badge}
                      </span>
                    ) : null}
                  </div>
                  {activePlatform || activeAliases.length > 0 || currentProfile.handles?.length ? (
                    <div className="text-xs text-[var(--text-dim)] flex flex-wrap items-center gap-x-2 gap-y-1">
                      {activePlatform ? <span>{activePlatform}</span> : null}
                      {activeAliases.length > 0 ? (
                        <>
                          {activePlatform ? <span className="opacity-40">·</span> : null}
                          <span className="break-words">别名：{activeAliases.join(' / ')}</span>
                        </>
                      ) : null}
                      {currentProfile.handles?.length ? (
                        <>
                          {activePlatform || activeAliases.length > 0 ? (
                            <span className="opacity-40">·</span>
                          ) : null}
                          <span className="font-mono text-white/85 break-all">{currentProfile.handles.join(' ')}</span>
                        </>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              </div>
              <button
                type="button"
                aria-label="关闭档案"
                onClick={() => setActiveProfile(null)}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* 优先展示作品预览图（点击灯箱放大，不与独立头像混淆） */}
            {activePreviews.length > 0 ? (
              <div
                className={[
                  'grid gap-2.5',
                  activePreviews.length === 1
                    ? 'grid-cols-1 max-w-[16rem] mx-auto'
                    : activePreviews.length === 2
                      ? 'grid-cols-2'
                      : 'grid-cols-2 sm:grid-cols-3',
                ].join(' ')}
              >
                {activePreviews.map((url, idx) => (
                  <button
                    key={url}
                    type="button"
                    onClick={() =>
                      openLightbox(
                        activePreviews.map((u) => ({
                          url: u,
                          title: `${activeDisplayName} · 作品预览`,
                        })),
                        idx,
                      )
                    }
                    aria-label={`放大第 ${idx + 1} 张作品预览图`}
                    className="aspect-[3/4] rounded-2xl overflow-hidden bg-black/50 border border-white/15 hover:border-[var(--ink)] cursor-pointer group"
                  >
                    <img
                      src={url}
                      alt=""
                      onError={() => markImageFailed(url)}
                      className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                    />
                  </button>
                ))}
              </div>
            ) : null}

            {/* 风格标签 + 简介 */}
            {currentProfile.style_tags?.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {currentProfile.style_tags.map((t) => (
                  <span
                    key={t}
                    className="px-2.5 py-0.5 rounded-full text-xs bg-white/[0.07] text-white/90 border border-white/15"
                  >
                    #{t}
                  </span>
                ))}
              </div>
            ) : null}

            {activeBio ? (
              <div className="space-y-1">
                <p
                  className={[
                    'text-xs sm:text-sm text-white/80 leading-relaxed break-words',
                    isLongActiveBio && !bioExpanded ? 'line-clamp-3' : '',
                  ].join(' ')}
                >
                  {activeBio}
                </p>
                {isLongActiveBio ? (
                  <button
                    type="button"
                    onClick={() => setBioExpanded((prev) => !prev)}
                    className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    {bioExpanded ? '收起简介' : '展开简介'}
                  </button>
                ) : null}
              </div>
            ) : null}

            {/* 主操作条 */}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="flex flex-wrap items-center gap-2">
                {currentProfile.owned_count > 0 && currentProfile.creator_id ? (
                  <PrimaryCta
                    size="sm"
                    onClick={() => {
                      const cid = currentProfile.creator_id!;
                      setActiveProfile(null);
                      openOwnedWorks(cid);
                    }}
                  >
                    打开本地片库 ({currentProfile.owned_count} 部) <ExternalLink className="w-3.5 h-3.5" />
                  </PrimaryCta>
                ) : null}
                {isAdmin ? (
                  <GlassCapsule
                    size="sm"
                    active={Boolean(currentProfile.subscribed)}
                    disabled={activeSubBusy}
                    onClick={() => void handleSubscribe(currentProfile)}
                  >
                    {currentProfile.subscribed ? <Check className="w-3.5 h-3.5" /> : <Bell className="w-3.5 h-3.5" />}
                    {currentProfile.subscribed ? '已关注追更' : '关注并加入识别词典'}
                  </GlassCapsule>
                ) : null}
                {activeTerms.length > 0 ? (
                  <GlassCapsule size="sm" onClick={() => void handleCopyKeywords(currentProfile)}>
                    <Copy className="w-3.5 h-3.5" /> 复制搜词
                  </GlassCapsule>
                ) : null}
              </div>
              {isAdmin && currentProfile.owned_count === 0 ? (
                <button
                  type="button"
                  disabled={activeDismissBusy}
                  onClick={() => void handleDismiss(currentProfile)}
                  className="text-xs text-[var(--text-dim)] hover:text-rose-300 inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                >
                  <EyeOff className="w-3.5 h-3.5" /> 不感兴趣
                </button>
              ) : null}
            </div>

            {/* 内嵌可用片源区（无需二层套娃弹窗，打开即下！） */}
            {isAdmin ? (
              <section className="pt-3 border-t border-white/[0.08] space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                    <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" />
                    <span>可用片源</span>
                    {mergedProfileReleases.length > 0 ? (
                      <span className="text-[11px] font-normal text-emerald-300 tabular-nums">
                        ({mergedProfileReleases.length} 条)
                      </span>
                    ) : null}
                  </div>
                  <GlassCapsule
                    size="sm"
                    disabled={profileSniff?.key === activeKey && profileSniff.loading}
                    onClick={() => void handleInlineProfileSniff(currentProfile)}
                  >
                    <RefreshCw
                      className={`w-3 h-3 ${profileSniff?.key === activeKey && profileSniff.loading ? 'animate-spin' : ''}`}
                    />
                    {profileSniff?.key === activeKey && profileSniff.loading ? '正在检索…' : '全网实时搜片源'}
                  </GlassCapsule>
                </div>

                {profileSniff?.key === activeKey && profileSniff.data?.source_report ? (
                  <SourceReportList rows={profileSniff.data.source_report} />
                ) : null}
                {profileSniff?.key === activeKey && profileSniff.data?.failed_sources ? (
                  <CreatorSourceNotice
                    failed={profileSniff.data.failed_sources}
                    hasItems={mergedProfileReleases.length > 0}
                  />
                ) : null}

                {profileSniff?.key === activeKey && profileSniff.loading && mergedProfileReleases.length === 0 ? (
                  <div className="py-5 text-center text-xs text-[var(--text-dim)]">
                    正在按艺名、别名与社交账号检索可用资源…
                  </div>
                ) : profileSniff?.key === activeKey && profileSniff.error && mergedProfileReleases.length === 0 ? (
                  <div className="py-4 text-center text-xs text-rose-300">{profileSniff.error}</div>
                ) : mergedProfileReleases.length > 0 ? (
                  <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                    {mergedProfileReleases.map((it, idx) => (
                      <div
                        key={`${it.uri || it.title}-${idx}`}
                        className="p-2.5 rounded-2xl bg-white/[0.04] border border-white/[0.08] flex flex-wrap items-center justify-between gap-2.5 text-xs"
                      >
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="font-medium text-white line-clamp-1">
                            {resourceLabel(it.title, `资源 ${idx + 1}`)}
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-[10.5px] text-[var(--text-dim)]">
                            {it.size_text ? <span>{it.size_text}</span> : null}
                            {it.source === 'chart_archive' ? <span className="text-emerald-300/80">热榜直达</span> : null}
                          </div>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                          {isClueItem(it) ? <CreatorDownload item={it} /> : null}
                          {isClueItem(it) ? (
                            <button
                              type="button"
                              disabled={Boolean(clueStates[String(it.uri || '').trim()])}
                              onClick={() => void handleKeepClue(it)}
                              className="cursor-pointer whitespace-nowrap rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-1 text-[11px] font-medium text-[var(--ink)] hover:border-[var(--stroke-hi)] disabled:opacity-60"
                            >
                              {clueLabels[clueStates[String(it.uri || '').trim()]] || '想看'}
                            </button>
                          ) : null}
                          {it.uri ? (
                            <GlassCapsule
                              size="sm"
                              onClick={async () => {
                                const ok = await copyToClipboard(it.uri);
                                pushToast(ok ? '已复制链接' : '复制失败', ok ? 'accent' : 'danger');
                              }}
                            >
                              <Copy className="w-3 h-3" /> 复制
                            </GlassCapsule>
                          ) : null}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="py-3 text-xs text-[var(--text-dim)]">
                    点击右上角「全网实时搜片源」即可按艺名与别名一键查找可下载磁力。
                  </div>
                )}
              </section>
            ) : null}

            {/* 管理员手选封面（默认折叠，不打扰浏览） */}
            {isAdmin ? (
              <div className="pt-2 border-t border-white/[0.06]">
                <CoverPicker key={currentProfile.canonical_key} owner={currentProfile.canonical_key} />
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* 独立搜词嗅探弹窗（直接搜索任意未上榜关键词时使用） */}
      {isAdmin && sniffModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => closeStudioSearch()}
        >
          <div
            className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-5 space-y-4 max-h-[82vh] flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <Magnet className="w-4 h-4 text-[var(--ink)] shrink-0" />
                <h3 className="text-sm font-bold text-white truncate">
                  全网搜片源 · {sniffModal.creatorName}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => closeStudioSearch()}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <SourceReportList rows={sniffModal.data?.source_report} />
            <CreatorSourceNotice failed={sniffModal.data?.failed_sources} hasItems={!!sniffModal.data?.items?.length} />
            {sniffModal.loading ? (
              <div className="py-10 text-center text-xs text-[var(--text-dim)]">
                正在跨源检索可用资源…
              </div>
            ) : sniffModal.error ? (
              <div className="py-6 text-center text-xs text-rose-300">{sniffModal.error}</div>
            ) : (sniffModal.data?.items?.length ?? 0) === 0 ? (
              <div className="py-8 text-center space-y-2">
                <div className="text-xs text-white/85">暂未命中公开直连资源</div>
                <div className="text-[11px] text-[var(--text-dim)]">
                  {sniffModal.data?.note || '可尝试缩短关键词或更换别名后重试。'}
                </div>
              </div>
            ) : (
              <div className="overflow-y-auto space-y-2 pr-1">
                {(sniffModal.data?.items ?? []).map((it, idx) => (
                  <div
                    key={idx}
                    className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-3 text-xs"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="font-medium text-white truncate">
                        {resourceLabel(it.title, `资源 ${idx + 1}`)}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
                        {it.size_text ? <span>{it.size_text}</span> : null}
                        {it.source === 'saved' ? <span>已保存</span> : null}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {isClueItem(it) ? <CreatorDownload item={it} /> : null}
                      {isClueItem(it) ? (
                        <button
                          type="button"
                          disabled={Boolean(clueStates[String(it.uri || '').trim()])}
                          onClick={() => void handleKeepClue(it)}
                          className="cursor-pointer whitespace-nowrap rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-1 text-[11px] font-medium text-[var(--ink)] hover:border-[var(--stroke-hi)] disabled:opacity-60"
                        >
                          {clueLabels[clueStates[String(it.uri || '').trim()]] || '想看'}
                        </button>
                      ) : null}
                      <GlassCapsule
                        size="sm"
                        onClick={async () => {
                          const ok = await copyToClipboard(it.uri);
                          pushToast(ok ? '已复制链接到剪贴板' : '复制失败', ok ? 'accent' : 'danger');
                        }}
                      >
                        <Copy className="w-3 h-3" /> 复制链接
                      </GlassCapsule>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
};

function CoverReview({ missing }: { missing: CreatorDiscoverProfile[] }) {
  const [list, setList] = useState<CreatorDiscoverProfile[]>([]);
  const first = list[0];
  const next = () => setList((prev) => (prev[0] === first ? prev.slice(1) : prev));
  if (!first) {
    return missing.length ? (
      <GlassCapsule size="sm" onClick={() => setList(missing)}>
        手动补图 ({missing.length})
      </GlassCapsule>
    ) : null;
  }
  return (
    <div className="w-full min-w-0 space-y-2 text-xs">
      <div className="flex gap-3 items-center flex-wrap">
        <strong className="break-all">{first.display_name || first.canonical_name}</strong>
        <span>本页还剩 {list.length} 位</span>
        <button type="button" onClick={next} className="underline cursor-pointer">
          跳过
        </button>
        <button type="button" onClick={() => setList([])} className="underline cursor-pointer">
          结束
        </button>
      </div>
      <CoverPicker key={first.canonical_key} owner={first.canonical_key} afterSave={next} />
    </div>
  );
}

function CoverPicker({ owner, afterSave }: { owner: string; afterSave?: () => void }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(!!afterSave);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [failedCandidates, setFailedCandidates] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    setFailedCandidates(new Set());
  }, [owner, open]);
  const markCandidateFailed = (url: string) => {
    if (!url) return;
    setFailedCandidates((prev) => (prev.has(url) ? prev : new Set(prev).add(url)));
  };
  const { captureSession, authUser } = useApp();
  const endpoint = '/api/v1/creators/discover/picture';
  const pictures = useQuery({
    queryKey: ['creator-cover', authUser?.id, owner],
    enabled: open,
    retry: false,
    queryFn: () =>
      transport.request<{ revision: string; candidates: string[]; manual: boolean }>(endpoint, {
        method: 'POST',
        body: JSON.stringify({ key: owner }),
      }),
  });
  const save = async (candidate: string, file?: File) => {
    if (!pictures.data || busy || pictures.isFetching) return;
    const current = captureSession();
    if (file && file.size > 3145728) {
      setMessage('图片不能超过 3 MB');
      return;
    }
    setBusy(true);
    setMessage('');
    try {
      let upload = '';
      if (file) {
        const data = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result));
          reader.onerror = () => reject(new Error('无法读取图片'));
          reader.readAsDataURL(file);
        });
        upload = data.split(',')[1] || '';
        if (!upload) throw new Error('无法读取图片');
      }
      if (!current()) return;
      await transport.request(endpoint, {
        method: 'POST',
        body: JSON.stringify({
          key: owner,
          candidate,
          upload,
          revision: pictures.data.revision,
        }),
      });
      if (!current()) return;
      setOpen(false);
      setMessage('已设为榜单封面');
      afterSave?.();
      await qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '封面未保存，请重新选择');
      void pictures.refetch();
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="space-y-2 text-xs">
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          setOpen(!open);
          setMessage('');
        }}
        className="text-[var(--text-dim)] hover:text-white py-1 cursor-pointer"
      >
        {open ? '收起封面设置' : '更换榜单封面'}
      </button>
      {open &&
        (pictures.isError ? (
          <button type="button" onClick={() => void pictures.refetch()} className="underline cursor-pointer">
            加载失败，重试
          </button>
        ) : pictures.isFetching || !pictures.data ? (
          <span className="text-[var(--text-dim)]">正在读取可选图片…</span>
        ) : afterSave && pictures.data.manual ? (
          <span>已有手选封面，请跳过。</span>
        ) : (
          <div className="space-y-2">
            {pictures.data.candidates.length > 0 && (
              <>
                <p className="text-[var(--text-dim)]">确认是本人后点击设为榜单封面。</p>
                <div className="flex gap-2 flex-wrap">
                  {pictures.data.candidates
                    .filter((url) => !failedCandidates.has(url))
                    .map((url, i) => (
                      <button
                        key={url}
                        type="button"
                        disabled={busy}
                        onClick={() => void save(url)}
                        aria-label={`使用第${i + 1}张作为榜单封面`}
                        className="cursor-pointer"
                      >
                        <img
                          src={transport.resolveMediaUrl(url)}
                          onLoad={(e) => {
                            if (e.currentTarget.naturalWidth === 0) markCandidateFailed(url);
                          }}
                          onError={() => markCandidateFailed(url)}
                          className="rounded-lg w-20 h-24 object-cover"
                          alt="待确认"
                        />
                      </button>
                    ))}
                </div>
              </>
            )}
            <label className="inline-block cursor-pointer underline text-[var(--ink)]">
              上传本机图片
              <input
                type="file"
                className="sr-only"
                accept="image/jpeg,image/png,image/webp"
                disabled={busy}
                onChange={(e) => {
                  const file = e.currentTarget.files?.[0];
                  e.currentTarget.value = '';
                  if (file) void save('', file);
                }}
              />
            </label>
            <p className="text-[var(--text-dim)]">自动更新会保留你手动挑选的封面。</p>
          </div>
        ))}
      {message ? (
        <span role="status" className="block text-[var(--ink)]">
          {busy ? '正在保存…' : message}
        </span>
      ) : null}
    </section>
  );
}
