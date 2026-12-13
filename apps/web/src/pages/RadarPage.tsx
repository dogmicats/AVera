import React, { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  ClipboardCopy,
  GalleryHorizontalEnd,
  LayoutGrid,
  Layers,
  Magnet,
  Plus,
  Radar as RadarIcon,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  X,
  Zap,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';
import type { RadarFollow, RadarItem, RadarResponse } from '@/types/amane';
import { fetchRadar, setRadarItemState, toggleRadarFollow, triggerRadarSync } from '@/api/client';
import {
  batchDecidePoolItems,
  createRadarSubscription,
  deleteRadarSubscription,
  fetchRadarSubscriptions,
  importPoolBatch,
  type RadarSubscription,
  type RadarKind,
  createOrUpdatePoolChannel,
  decidePoolItem,
  fetchPoolChannels,
  fetchPoolItems,
  fetchPoolTombstones,
  restoreTombstone,
  sniffLinksForItem,
  updatePoolChannel,
  type PoolChannelConfig,
  type PoolItem,
} from '@/api/averaV1';
import { MarkBadges } from '@/components/media/MarkBadges';
import { useApp } from '@/state/appStore';
import { copyToClipboard } from '@/utils/clipboard';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  GlassIconButton,
  PrimaryCta,
  SectionHeader,
} from '@/components/ui/GlassKit';

type MainMode = 'radar' | 'pool' | 'tombstones';
type PoolView = 'cards' | 'swipe';
type PoolDecision = 'wanted' | 'ignored' | 'skipped';
type PoolLink = NonNullable<PoolItem['links']>[number] & { badges?: string[] };

// 部分来源将海报、链接和版本对比放在导入时的原始资料中。
type ReviewItem = PoolItem & {
  payload?: {
    poster_url?: string;
    links?: string[];
    compare?: { current_label?: string; incoming_label?: string };
  };
};

const kindLabels: Record<RadarKind, string> = {
  actor: '演员', studio: '厂牌', series: '系列', director: '导演', keyword: '关键词',
};
const inputClass = 'rounded-xl border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 text-[var(--text-primary)]';

function radarError(err: unknown) {
  if (err instanceof Error && /[\u4e00-\u9fff]/.test(err.message)) return err.message;
  return '请检查服务连接与账号权限后重试';
}

const CHANNEL_LABELS: Record<string, string> = {
  actor_radar: '雷达发现',
  userscript: '油猴导入',
  rss: 'RSS 订阅',
  javdb_watchlist: 'JavDB 想看',
  manual_mcp: '手动添加',
};
const FALLBACK_CHANNELS: PoolChannelConfig[] = Object.entries(CHANNEL_LABELS).map(([channel, name]) => ({
  channel, name, is_builtin: true, enabled: true, dispatch_mode: 'manual_review',
}));

function channelLabel(channel: string, name?: string) {
  if (Object.hasOwn(CHANNEL_LABELS, channel)) return CHANNEL_LABELS[channel];
  if (name && name !== channel) return name;
  return channel?.startsWith('custom:') ? channel.slice(7) : '其他来源';
}

const POOL_FILTERS = [
  { key: '', label: '全部' },
  { key: 'new', label: '待审' },
  { key: 'upgrade_available', label: '可洗版' },
  { key: 'wanted', label: '想看' },
  { key: 'deferred', label: '延后' },
];

const STATE_LABELS: Record<string, string> = {
  new: '待审', pending: '待审', upgrade_available: '待审',
  wanted: '已想看', deferred: '已延后', tombstoned: '已忽略',
  owned_sufficient: '已入库', fulfilled: '已入库',
};

function ignoredReason(reason: unknown) {
  const value = String(reason || '').trim();
  if (value === 'user_batch') return '批量忽略';
  if (value === 'mcp_tombstone') return '助手代为忽略';
  if (value === 'unsubscribed') return '已取消追更';
  if (!value || value === 'user_skipped' || value === 'user_ignored') return '手动忽略';
  return /^[a-z]+(_[a-z]+)+$/i.test(value) ? '已忽略' : value;
}

const RADAR_TABS = [
  { key: 'all', label: '全部缺片' },
  { key: 'upcoming', label: '即将发售' },
  { key: 'missing_new', label: '近期新作' },
  { key: 'missing_old', label: '历史缺片' },
  { key: 'wanted', label: '想看' },
];

function StatusBanner({ data, selected, syncing }: {
  data?: RadarResponse;
  selected?: RadarFollow;
  syncing: boolean;
}) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const state = data?.sync_state;
  if (syncing) return (
    <div role="status" className="flex items-center gap-2 rounded-2xl bg-[var(--soft)] border border-[var(--stroke-hi)] px-4 py-3 text-sm text-[var(--ink)]">
      <RefreshCw className="size-4 animate-spin shrink-0" />
      {state?.last_message || '正在扫描追更履历并与片库比对…'}
    </div>
  );
  if (!data) return null;
  const failed = selected?.last_status === 'error' ? selected : data.follows?.find(f => f.last_status === 'error');
  const provider = data.providers?.find(p => p.in_cooldown || p.fail_count > 0);
  if (state?.last_status === 'error' || state?.last_error || failed || provider) {
    return (
      <div role="alert" className="space-y-2 rounded-2xl border border-[var(--danger)]/30 bg-[var(--danger)]/10 px-4 py-3 text-[var(--danger)]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-sm break-words">{failed && `${failed.actor_name} · `}
            {failed?.last_error || state?.last_error || provider?.last_error || state?.last_message || '数据源暂不可用，请稍后重试'}</span>
          <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=scraper')}>检查连接设置 ›</GlassCapsule>
        </div>
        <div className="flex flex-wrap gap-2">
          {data.providers?.map(p => <span key={p.provider} title={p.last_error}
            className={`rounded-full px-2 py-1 text-xs bg-[var(--bg-root)]/65 ${p.in_cooldown ? 'text-[var(--gold)]' : p.fail_count ? 'text-[var(--danger)]' : 'text-[var(--text-primary)]'}`}>
            {p.provider}: {p.in_cooldown ? `${p.cooldown_mins} 分钟后重试` : p.fail_count > 0 ? '异常' : '正常'}
          </span>)}
        </div>
      </div>
    );
  }
  const f = selected || (data.follows?.length === 1 ? data.follows[0] : undefined);
  return <p className="text-xs text-[var(--text-dim)] tabular-nums">
    <span className="text-[var(--ink)]">✦ </span>
    {f ? `${f.actor_name} · 正片已收 ${f.owned_count}/${f.total_count} 部 · 缺 ${Math.max(0, f.total_count - f.owned_count)} 部`
      : state?.last_message || `共追踪 ${data.follows?.length ?? 0} 位演员 · ${data.tab_counts?.all ?? data.items.length} 部缺片`}
  </p>;
}

function RadarCover({ item, full = false }: { item: RadarItem; full?: boolean }) {
  return (
    <span className={`relative grid place-items-center overflow-hidden bg-[var(--bg-root)]/65 ${full ? 'rounded-2xl' : 'aspect-[16/9]'}`}>
      <span className="col-start-1 row-start-1 font-bold tracking-wider text-[var(--text-dim)]">{item.number}</span>
      {item.cover && <img key={item.cover} src={transport.resolveMediaUrl(item.cover)} alt={item.number}
        loading={full ? 'eager' : 'lazy'} onError={e => { e.currentTarget.hidden = true; }}
        className={full ? 'col-start-1 row-start-1 w-full max-h-[46dvh] object-contain' :
          'absolute inset-0 size-full object-cover transition-transform duration-500 group-hover:scale-[1.035]'} />}
    </span>
  );
}

type RadarAction = 'wanted' | 'new' | 'ignored' | 'legit';
function CinemaGrid({ items, noise = false, busy, preview, change, copy }: {
  items: RadarItem[];
  noise?: boolean;
  busy: boolean;
  preview: (item: RadarItem) => void;
  change: (item: RadarItem, action: RadarAction) => void;
  copy: (value: string) => void;
}) {
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
      {items.map(it => {
        const wanted = it.state === 'wanted';
        const [badge, color] = noise ? [it.noise_reason || '合集 / VR', 'bg-[var(--gold)] text-[var(--bg-root)]']
          : it.bucket === 'upcoming' ? ['即将发售', 'bg-[var(--soft)] text-[var(--ink)]']
          : it.bucket === 'missing_new' ? ['新作未收', 'bg-[var(--accent)] text-[var(--on-accent)]']
          : [it.owned ? '已入库' : '待补档', 'bg-[var(--bg-root)]/75'];
        return (
          <article key={`${it.actor_id}-${it.number}`} className={`glass-card overflow-hidden ${wanted ? 'ring-1 ring-[var(--ink)]' : ''}`}>
            <button aria-haspopup="dialog" className="group w-full text-left cursor-pointer" onClick={() => preview(it)}>
              <span className="block relative">
                <RadarCover item={it} />
                <span className={`absolute top-3 left-3 max-w-[75%] truncate rounded-full px-2.5 py-1 text-xs font-semibold shadow-lg backdrop-blur-md ${color}`}>{badge}</span>
                {wanted && <span className="absolute top-3 right-3 text-[var(--ink)] rounded-full bg-[var(--bg-root)]/75 px-2">♥</span>}
                <span className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-[var(--bg-root)]/90 to-transparent pt-10 p-3 flex items-end justify-between gap-2 tabular-nums">
                  <strong className="truncate tracking-wide">{it.number}</strong>
                  <span className="text-xs text-[var(--text-primary)]/85 shrink-0">{it.release_date}</span>
                </span>
              </span>
              <span className="block px-3 pt-3">
                <span className="line-clamp-2 break-words min-h-10 text-sm font-semibold leading-5 group-hover:text-[var(--ink)]">{it.title || it.number}</span>
                <span className="mt-2 flex gap-2 h-4 text-xs text-[var(--text-dim)]">
                  <span className="truncate">{[it.actor_name, it.runtime && it.runtime > 0 ? `${it.runtime} 分钟` : ''].filter(Boolean).join(' · ')}</span>
                  {!!it.stills?.length && <span className="shrink-0 ml-auto">{it.stills.length} 图</span>}
                </span>
              </span>
            </button>
            <div className="flex gap-1.5 p-3">
              <GlassCapsule size="sm" className="flex-1" active={wanted} disabled={busy}
                onClick={() => change(it, noise ? 'legit' : wanted ? 'new' : 'wanted')}>
                {noise ? '标为正片' : wanted ? '♥ 想看' : '♡ 想看'}
              </GlassCapsule>
              <GlassCapsule size="sm" onClick={() => copy(it.number)}>复制</GlassCapsule>
              <GlassCapsule size="sm" disabled={busy} aria-label={`忽略 ${it.number}`} title="忽略" onClick={() => change(it, 'ignored')}>✕</GlassCapsule>
            </div>
          </article>
        );
      })}
    </div>
  );
}

export const RadarPage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { pushToast, authUser, capabilities, openLightbox } = useApp();
  const isAdmin = !authUser || authUser.role === 'admin';
  const [drawer, setDrawer] = useState<'subscribe' | 'import' | null>(null);
  const [mode, setMode] = useState<MainMode>('radar');
  const [channel, setChannel] = useState('');
  const [stateFilter, setStateFilter] = useState('');
  const [poolView, setPoolView] = useState<PoolView>('cards');
  const [reviewedIds, setReviewedIds] = useState<number[]>([]);
  const [deciding, setDeciding] = useState(false);
  const [ignoredSearch, setIgnoredSearch] = useState('');
  const [batchMode, setBatchMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [batchActionSpec, setBatchActionSpec] = useState('');
  const [batchBusy, setBatchBusy] = useState(false);
  const busy = deciding || batchBusy;
  const [sniffedMap, setSniffedMap] = useState<Record<string, PoolLink[]>>({});

  // Custom sub-pool creation & channel policy drawer state
  const [createPoolOpen, setCreatePoolOpen] = useState(false);
  const [newPoolSlug, setNewPoolSlug] = useState('');
  const [newPoolName, setNewPoolName] = useState('');
  const [newPoolMode, setNewPoolMode] = useState<'manual_review' | 'auto_push'>('manual_review');
  const [newPoolInterval, setNewPoolInterval] = useState('0');
  const [creatingPool, setCreatingPool] = useState(false);

  const [policyOpen, setPolicyOpen] = useState(false);
  const [policyEnabled, setPolicyEnabled] = useState(true);
  const [policyInterval, setPolicyInterval] = useState('0');
  const [policyBlocked, setPolicyBlocked] = useState('');
  const [policySkipComp, setPolicySkipComp] = useState(true);
  const [policyRequireLinks, setPolicyRequireLinks] = useState(false);
  const [policyMaxPerRun, setPolicyMaxPerRun] = useState('20');
  const [savingPolicy, setSavingPolicy] = useState(false);

  // Actor radar state (support ?actor_id= deep-link from Actor Detail)
  const [radarTab, setRadarTab] = useState('all');
  const [actorId, setActorId] = useState(() => Number(searchParams.get('actor_id') || 0) || 0);
  const [startingSync, setStartingSync] = useState(false);
  const [showNoise, setShowNoise] = useState(false);
  const [preview, setPreview] = useState<RadarItem | null>(null);
  const [sniffing, setSniffing] = useState('');

  const { data: poolRes, refetch: refetchPool, isLoading: poolLoading, isFetching: refreshingPool, isError: poolError } = useQuery({
    queryKey: ['v1-pool-items', channel, stateFilter],
    queryFn: () => fetchPoolItems({ source_channel: channel || undefined, state: stateFilter || undefined, limit: 120 }),
    enabled: !transport.isDemoMode() && mode === 'pool',
  });

  const { data: poolChannelsRaw = [], refetch: refetchChannels } = useQuery({
    queryKey: ['v1-pool-channels'],
    queryFn: fetchPoolChannels,
    enabled: !transport.isDemoMode(),
  });

  const poolChannels: PoolChannelConfig[] = poolChannelsRaw.length > 0 ? poolChannelsRaw : FALLBACK_CHANNELS;
  const activeChannelObj = channel ? poolChannels.find((c) => c.channel === channel) : undefined;
  const pendingCount = poolChannelsRaw.some(ch => ch.pending_count != null)
    ? poolChannelsRaw.reduce((total, ch) => total + (ch.pending_count ?? 0), 0)
    : poolRes?.counts && Object.keys(poolRes.counts).length
      ? (poolRes.counts.new ?? 0) + (poolRes.counts.upgrade_available ?? 0)
      : poolRes?.total;
  const poolPluginActions = (capabilities?.plugins?.actions || []).filter(
    (a) => !a.requires_admin || isAdmin,
  );

  useEffect(() => {
    if (!activeChannelObj) {
      setPolicyOpen(false);
      return;
    }
    const f = activeChannelObj.auto_push_filters || {};
    setPolicyEnabled(Boolean(activeChannelObj.enabled));
    setPolicyInterval(String(activeChannelObj.poll_interval_minutes ?? 0));
    setPolicyBlocked(Array.isArray(f.blocked_keywords) ? f.blocked_keywords.join(', ') : '');
    setPolicySkipComp(Boolean(f.skip_compilations ?? true));
    setPolicyRequireLinks(Boolean(f.require_links ?? false));
    setPolicyMaxPerRun(String(f.max_per_run ?? 20));
  }, [activeChannelObj]);

  const poolItems: ReviewItem[] = poolRes?.items ?? [];
  const selectedOnPage = poolItems.filter(it => selectedIds.includes(it.id)).map(it => it.id);
  const batchActive = batchMode || selectedIds.length > 0;
  const exitBatch = () => {
    setBatchMode(false);
    setSelectedIds([]);
    setBatchActionSpec('');
  };
  const changePoolView = (view: PoolView) => {
    if (poolView === view) return;
    exitBatch();
    setReviewedIds([]);
    setPoolView(view);
  };
  const selectChannel = (next: string) => {
    setChannel(next);
    setPolicyOpen(false);
    setCreatePoolOpen(false);
    setReviewedIds([]);
    exitBatch();
  };

  const toggleSelectPoolId = (id: number) =>
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const handleBatchDecide = async (decision: 'want' | 'tombstone' | 'defer') => {
    if (!selectedOnPage.length || busy || poolError) return;
    setBatchBusy(true);
    try {
      const result = await batchDecidePoolItems({
        item_ids: selectedOnPage,
        decision,
        trigger_action: decision === 'want' && batchActionSpec ? batchActionSpec : undefined,
      });
      const failed = Number(result.failed || 0);
      const action = decision === 'want' ? '加入想看' : decision === 'tombstone' ? '忽略' : '延后';
      if (failed) pushToast(`有 ${failed} 部未能${action}，请刷新后重试`, 'danger');
      else pushToast(`已将 ${selectedOnPage.length} 部作品${action}`, 'accent');
      exitBatch();
      await refreshPool();
    } catch (e) {
      pushToast(`批量操作失败，${radarError(e)}`, 'danger');
    } finally {
      setBatchBusy(false);
    }
  };

  const { data: tombstones = [], refetch: refetchTombstones, isLoading: ignoredLoading, isError: ignoredError } = useQuery({
    queryKey: ['v1-pool-tombstones'],
    queryFn: fetchPoolTombstones,
    enabled: !transport.isDemoMode() && mode === 'tombstones',
  });

  const { data: radarData, refetch: refetchRadar, isError: radarFailed, isLoading: loadingRadar } = useQuery({
    queryKey: ['radar', 'feed', radarTab, actorId],
    queryFn: () => fetchRadar(radarTab, actorId),
    enabled: mode === 'radar',
    staleTime: 0,
    refetchInterval: ({ state: { data } }) => startingSync || data?.syncing || data?.sync_state?.running ? 1800 : false,
  });
  const running = Boolean(radarData?.syncing || radarData?.sync_state?.running);
  const syncing = startingSync || running;

  const swipeCandidates = poolItems.filter(it => !reviewedIds.includes(it.id) &&
    (!it.state || ['pending', 'new', 'wanted', 'upgrade_available'].includes(it.state) ||
      (stateFilter === 'deferred' && it.state === 'deferred')));
  const currentSwipe = poolError ? undefined : swipeCandidates[0];
  const handleDecision = async (item: PoolItem, decision: PoolDecision) => {
    if (busy) return;
    const label = item.number || item.canonical_key;
    setDeciding(true);
    try {
      await decidePoolItem(item.id, decision);
      pushToast(
        decision === 'wanted' ? `${label} 已加入想看` : decision === 'ignored' ? `${label} 已忽略` : `已跳过 ${label}`,
        decision === 'wanted' ? 'accent' : 'info',
      );
      // 操作会改变服务端排序，按已审 ID 前进，避免刷新后跳过下一部。
      if (poolView === 'swipe') setReviewedIds(prev => [...prev, item.id]);
      setSelectedIds(prev => prev.filter(id => id !== item.id));
      await refreshPool();
    } catch (e) {
      pushToast(`操作失败，${radarError(e)}`, 'danger');
    } finally {
      setDeciding(false);
    }
  };

  useEffect(() => {
    if (mode !== 'pool' || poolView !== 'swipe' || !currentSwipe || busy || drawer || createPoolOpen || policyOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.repeat || e.isComposing || e.ctrlKey || e.altKey || e.metaKey || e.defaultPrevented) return;
      if (e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.closest('input, textarea, select, [role="dialog"]'))) return;
      const key = e.key.toLowerCase();
      if (key !== 'y' && key !== 's' && key !== 'n') return;
      e.preventDefault();
      void handleDecision(currentSwipe, key === 'y' ? 'wanted' : key === 's' ? 'skipped' : 'ignored');
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mode, poolView, currentSwipe, busy, drawer, createPoolOpen, policyOpen]);

  const handleSniff = async (ck: string) => {
    setSniffing(ck);
    try {
      const res = await sniffLinksForItem(ck, true);
      if (res.skipped_unreleased) {
        setSniffedMap((prev) => ({ ...prev, [ck]: [] }));
        pushToast(`${ck} 尚未到发售日期，暂不查找资源链接`, 'info');
        return;
      }
      const raw = res.links || res.items || res.top_resources || [];
      const links = raw.slice(0, 6).map((l) => ({
        uri: l.uri,
        kind: l.kind || l.protocol || 'magnet',
        label: l.label || l.title || l.uri,
        size_text: l.size_text || '',
        score: l.score ?? l.quality_score ?? 0,
        badges: l.badges || [],
      }));
      setSniffedMap((prev) => ({ ...prev, [ck]: links }));
      if (links.length === 0) {
        pushToast(`${ck} 暂未找到可用磁力/ED2K 链接`, 'info');
      } else {
        pushToast(`为 ${ck} 找到 ${links.length} 条可用链接`, 'accent');
      }
    } catch (e) {
      pushToast(`查找链接失败，${radarError(e)}`, 'danger');
    } finally {
      setSniffing('');
    }
  };

  const copy = async (value: string, message = `已复制 ${value}`) => {
    const ok = await copyToClipboard(value);
    if (ok) {
      pushToast(message, 'accent');
    } else {
      window.prompt('浏览器未允许自动复制，请手动复制', value);
    }
  };

  const copyAllLinks = (links: Array<{ uri: string }>) => {
    const text = links.map(l => l.uri).filter(Boolean).join('\n');
    if (text) void copy(text, `已批量复制 ${links.length} 条磁力/ED2K 链接`);
  };

  const qc = useQueryClient();
  const [kind, setKind] = useState<RadarKind>('actor');
  const [target, setTarget] = useState('');
  const [policy, setPolicy] = useState<RadarSubscription['mode']>('new_only');
  const [post, setPost] = useState('');
  const [saving, setSaving] = useState(false);
  const { data: subscriptions = [], isError: subscriptionError, refetch: reloadSubscriptions } = useQuery({
    queryKey: ['radar', 'subscriptions'],
    queryFn: fetchRadarSubscriptions,
    enabled: mode === 'radar' && !transport.isDemoMode(),
  });

  const refreshPool = () => Promise.all(['v1-pool-items', 'v1-pool-channels', 'v1-pool-tombstones'].map(key =>
    qc.invalidateQueries({ queryKey: [key] })));
  const restore = useMutation({
    mutationFn: restoreTombstone,
    onSuccess: async (_, key) => {
      pushToast(`已恢复 ${key}`, 'accent');
      await refreshPool();
    },
    onError: err => pushToast(`恢复失败，${radarError(err)}`, 'danger'),
  });
  const ignoredQuery = ignoredSearch.trim().toLowerCase();
  const ignoredItems = tombstones.filter(t =>
    [t.number, t.canonical_key].some(value => String(value || '').toLowerCase().includes(ignoredQuery)));

  const refreshRadar = () => Promise.all(['radar', 'actor'].map(key =>
    qc.invalidateQueries({ queryKey: [key] })));

  // 异步扫描完成后再刷新订阅池，避免提前切到卡片墙时命中旧缓存。
  const wasRunning = React.useRef(false);
  useEffect(() => {
    if (!radarData) return;
    if (wasRunning.current && !running) void refreshPool();
    wasRunning.current = running;
  }, [running, radarData]);

  const handleSync = async (scan: 'incremental' | 'full') => {
    if (syncing) return;
    setStartingSync(true);
    try {
      const res = await triggerRadarSync(actorId, scan);
      if (res.actors_checked != null && res.discovered != null && res.enqueued_to_pool != null) {
        pushToast(`已检查 ${res.actors_checked} 项追更，发现 ${res.discovered} 部新作，${res.enqueued_to_pool} 部加入待审池`, 'accent');
      } else {
        pushToast('正在更新追更雷达', 'info');
      }
      await Promise.all([refreshRadar(), refreshPool()]);
    } catch (err) {
      pushToast(`雷达同步失败，${radarError(err)}`, 'danger');
    } finally {
      setStartingSync(false);
    }
  };

  const updateItem = useMutation({
    mutationFn: ({ item, action }: { item: RadarItem; action: RadarAction }) => {
      const legacy = radarData?.legacyBuckets;
      return setRadarItemState(legacy && item.canonical_key ? item.canonical_key : item.number, item.actor_id,
        legacy && action === 'legit' ? 'promoted_regular' : action);
    },
    onSuccess: async (_, { item, action }) => {
      setPreview(current => current?.number === item.number ? { ...current, state: action } : current);
      pushToast({ wanted: '已加入想看', new: '已取消想看', ignored: '已忽略', legit: '已还原为正片' }[action], 'accent');
      await Promise.all([qc.invalidateQueries({ queryKey: ['radar', 'feed'] }), refreshPool()]);
    },
    onError: err => pushToast(`状态未更新，请确认服务支持此操作。${radarError(err)}`, 'danger'),
  });

  const saveEntry = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    setSaving(true);
    try {
      if (drawer === 'subscribe') {
        if (!target.trim()) return;
        await createRadarSubscription({ kind, target_value: target.trim(), mode: policy });
        setTarget('');
        setActorId(0);
        setRadarTab('all');
        switchTab('radar');
        pushToast('订阅已保存，可以立即同步雷达', 'accent');
        await refreshRadar();
      } else {
        if (!post.trim()) return;
        // 复用订阅池的多番号拆分、去重与库存过滤规则。
        const res = await importPoolBatch([{ body: post.trim() }], 'manual_mcp');
        if (res.skipped_channel_disabled) throw new Error('手动添加已暂停，请在待审池的「手动添加」规则中开启');
        if (!res.ok) throw new Error('添加失败，请稍后重试');
        const added = res.inserted_new + res.upgrade_available;
        const skipped = res.skipped_owned + res.skipped_tombstone + res.skipped_filtered;
        if (!added && !skipped) throw new Error('没有识别到番号，请使用 ABC-123 格式');
        pushToast(`已添加 ${added} 条，跳过已入库或已过滤的 ${skipped} 条`, added ? 'accent' : 'info');
        setPost('');
        selectChannel('manual_mcp');
        setStateFilter('');
        setPoolView('cards');
        setMode('pool');
        await refreshPool();
      }
      setDrawer(null);
    } catch (err) {
      pushToast(radarError(err), 'danger');
    } finally {
      setSaving(false);
    }
  };

  const cancelFollow = async (name: string, subscription?: RadarSubscription, id = 0) => {
    setSaving(true);
    try {
      if (subscription?.id) await deleteRadarSubscription(subscription.id);
      else await toggleRadarFollow(id, false, name);
      if (id === actorId) setActorId(0);
      await refreshRadar();
      pushToast(`已取消追更「${name}」`, 'info');
    } catch (err) {
      pushToast(`取消追更失败，${radarError(err)}`, 'danger');
    } finally {
      setSaving(false);
    }
  };

  const follows = radarData?.follows ?? [];
  const actors = new Map(follows.map(f => {
    const name = f.actor_name || f.name || '';
    return [name.toLowerCase(), { name, follow: f, subscription: undefined as RadarSubscription | undefined }] as const;
  }));
  const otherSubscriptions = subscriptions.filter(s => s.kind !== 'actor');
  for (const subscription of subscriptions) {
    if (subscription.kind !== 'actor') continue;
    const name = subscription.target_value;
    const key = name.toLowerCase();
    const follow = actors.get(key)?.follow ?? {
      actor_id: 0, actor_name: name, total_count: 0, owned_count: 0, missing_count: 0,
    };
    actors.set(key, { name, follow, subscription });
  }
  const radarItems = radarData?.items ?? [];
  const noiseItems = radarData?.noise_items ?? [];
  const noiseCount = radarData?.noise_count ?? noiseItems.length;
  const selected = actorId ? follows.find(f => f.actor_id === actorId) : undefined;
  const gridProps = {
    busy: updateItem.isPending || transport.isDemoMode(),
    change: (item: RadarItem, action: RadarAction) => updateItem.mutate({ item, action }),
    preview: setPreview, copy,
  };
  const links = preview && sniffedMap[preview.number];
  const results = React.useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!preview || transport.isDemoMode()) return;
    const ck = preview.number;
    if (sniffedMap[ck]) return;
    let alive = true;
    sniffLinksForItem(ck, false)
      .then((res) => {
        if (!alive) return;
        const raw = res.links || res.items || res.top_resources || [];
        if (raw.length > 0) {
          setSniffedMap((prev) => ({
            ...prev,
            [ck]: raw.slice(0, 6).map((l) => ({
              uri: l.uri,
              kind: l.kind || l.protocol || 'magnet',
              label: l.label || l.title || l.uri,
              size_text: l.size_text || '',
              score: l.score ?? l.quality_score ?? 0,
              badges: l.badges || [],
            })),
          }));
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [preview?.number]);
  useEffect(() => {
    if (links) results.current?.scrollIntoView({ block: 'nearest' });
  }, [links]);
  const openDrawer = (next: 'subscribe' | 'import') => {
    if (transport.isDemoMode()) pushToast('连接服务器后即可追更或添加番号', 'info');
    else {
      setCreatePoolOpen(false);
      setPolicyOpen(false);
      setDrawer(drawer === next ? null : next);
    }
  };

  const switchTab = (next: MainMode) => {
    if (mode === next) return;
    setDrawer(null);
    setPolicyOpen(false);
    setCreatePoolOpen(false);
    exitBatch();
    setReviewedIds([]);
    setMode(next);
  };

  const renderPoolCard = (item: ReviewItem) => {
    const it = { ...item, cover: item.cover || item.payload?.poster_url };
    const number = it.number || it.canonical_key;
    const source = channelLabel(it.source_channel, poolChannels.find(ch => ch.channel === it.source_channel)?.name);
    const swipe = poolView === 'swipe';
    const checked = selectedIds.includes(it.id);
    const comparison = it.payload?.compare;
    const upgrade = !!it.upgrade_available || it.state === 'upgrade_available';
    const importedLinks = Array.isArray(it.payload?.links) ? it.payload.links : [];
    const existingLinks = it.links?.length ? it.links : importedLinks
      .filter(uri => /^(magnet:|ed2k:)/i.test(uri)).map(uri => ({ uri }));
    const resources: PoolLink[] = sniffedMap[it.canonical_key]?.length ? sniffedMap[it.canonical_key] : existingLinks;
    const sniffButton = (
      <GlassCapsule size="sm" disabled={!!sniffing || transport.isDemoMode()} onClick={() => void handleSniff(it.canonical_key)}>
        <Magnet className="size-3.5" />
        {sniffing === it.canonical_key ? '嗅探中…' : swipe ? '嗅探磁力' : '磁力'}
      </GlassCapsule>
    );

    return (
      <article key={it.id} className={`group glass-card flex min-w-0 flex-col overflow-hidden ${swipe ? 'mx-auto max-w-xl edge-light' : ''} ${checked ? 'ring-2 ring-[var(--ink)]' : ''}`}>
        <div className="relative aspect-[16/9] overflow-hidden bg-linear-to-br from-[var(--soft)] via-[var(--card)] to-[var(--bg-root)]">
          <div className="absolute inset-0 grid place-items-center px-4" aria-hidden="true">
            <strong className="max-w-full truncate font-mono text-2xl tracking-wider text-[var(--ink)]">{number}</strong>
          </div>
          {it.cover && <img key={it.cover} src={transport.resolveMediaUrl(it.cover)} alt={number}
            loading={swipe ? 'eager' : 'lazy'} onError={e => { e.currentTarget.hidden = true; }}
            className="absolute inset-0 w-full h-full object-cover object-[50%_20%]" />}
          <div className="absolute inset-x-0 top-0 flex items-start justify-between gap-1.5 p-2.5 text-[11px] font-medium">
            <div className="flex min-w-0 items-center gap-1.5">
              <span className="truncate rounded-full bg-[var(--bg-root)]/80 px-2 py-1 backdrop-blur-md" title={source}>{source}</span>
              <span className="shrink-0 rounded-full bg-[var(--soft)] px-2 py-1 text-[var(--ink)]">{STATE_LABELS[it.state] || '待审'}</span>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              {upgrade && <span className="inline-flex items-center gap-1 rounded-full bg-[var(--bg-root)]/90 px-2 py-1 text-[var(--gold)]">
                <Sparkles className="size-3" /> 可洗版
              </span>}
              {!swipe && <label className={`cursor-pointer items-center rounded-lg bg-[var(--bg-root)]/75 p-1.5 ${batchActive ? 'flex' : 'hidden group-hover:flex'}`}>
                <input type="checkbox" aria-label={`选择 ${number}`} checked={checked} disabled={busy}
                  onChange={() => toggleSelectPoolId(it.id)} className="size-4 cursor-pointer accent-[var(--accent)]" />
              </label>}
            </div>
          </div>
          <div className="absolute inset-x-0 bottom-0 flex items-end justify-between gap-2 bg-linear-to-t from-[var(--bg-root)]/90 to-transparent px-3 pb-2.5 pt-8">
            <strong className="truncate font-mono text-sm tracking-wide">{it.cover && number}</strong>
            <span className="shrink-0 text-xs tabular-nums">{swipe ? `剩余 ${swipeCandidates.length} 部` : it.release_date}</span>
          </div>
        </div>

        <div className={`flex flex-1 flex-col gap-3 ${swipe ? 'p-4 sm:p-5' : 'p-3'}`}>
          <div className="flex items-start justify-between gap-2">
            <h3 className={`line-clamp-2 break-words font-semibold ${swipe ? 'text-base' : 'min-h-10 text-sm leading-5'}`}>
              {it.title || it.actor_name || number}
            </h3>
            {swipe && <div className="shrink-0">{sniffButton}</div>}
          </div>
          {upgrade && <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-[var(--gold)]/25 bg-[var(--gold)]/10 px-2.5 py-2 text-xs text-[var(--gold)]">
            <span>库内 · {it.owned_summary || comparison?.current_label || '已有版本'}</span>
            {!!it.owned_marks?.length && <MarkBadges marks={it.owned_marks} size="xs" />}
            <span>→ {comparison?.incoming_label || '更高画质'}</span>
          </div>}

          {resources.length > 0 && <div className="space-y-1 text-xs">
            <div className="flex items-center justify-between pb-1 text-[var(--text-dim)]">
              <span>优选链接</span>
              <button type="button" className="cursor-pointer text-[var(--ink)] hover:underline" onClick={() => copyAllLinks(resources)}>
                复制全部（{resources.length}）
              </button>
            </div>
            {resources.slice(0, 3).map((link, index) => (
              <button type="button" key={index} onClick={() => void copy(link.uri, '已复制资源链接')}
                className="flex w-full cursor-pointer items-center gap-2 rounded-lg bg-[var(--bg-root)]/50 px-2.5 py-2 text-left hover:bg-[var(--soft)]">
                <span className="flex-1 truncate">{index + 1}. {link.label || (link.kind?.toLowerCase() === 'ed2k' || /^ed2k:/i.test(link.uri) ? 'ED2K' : '磁力链接')}</span>
                <span className="text-[var(--text-dim)]">{link.size_text}</span>
                <span className="inline-flex shrink-0 items-center gap-1 text-[var(--ink)]"><ClipboardCopy className="size-3" />复制</span>
              </button>
            ))}
          </div>}

          {swipe ? <div className="space-y-3">
            <p className="text-center text-xs tracking-wide text-[var(--text-dim)]">Y 想看 · S 跳过 · N 忽略</p>
            <div className="grid grid-cols-3 gap-2 whitespace-nowrap">
              <PrimaryCta size="lg" className="px-2!" disabled={busy} onClick={() => void handleDecision(it, 'wanted')}>♡ 想看</PrimaryCta>
              <GlassCapsule size="lg" disabled={busy} onClick={() => void handleDecision(it, 'skipped')}>跳过</GlassCapsule>
              <GlassCapsule size="lg" disabled={busy} onClick={() => void handleDecision(it, 'ignored')}>忽略</GlassCapsule>
            </div>
          </div> : <div className="mt-auto flex items-center gap-1.5 whitespace-nowrap">
            <PrimaryCta size="sm" className="flex-1" disabled={busy} onClick={() => void handleDecision(it, 'wanted')}>
              {it.state === 'wanted' ? '♥ 想看' : '♡ 想看'}
            </PrimaryCta>
            <GlassCapsule size="sm" disabled={busy} onClick={() => void handleDecision(it, 'ignored')}>忽略</GlassCapsule>
            {sniffButton}
          </div>}
        </div>
      </article>
    );
  };

  return (
    <div className="min-w-0 space-y-5">
      <AmbientBackdrop />

      <header className="relative flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold tracking-tight">订阅池</h1>
          <nav aria-label="订阅池" className="glass-bar edge-light edge-light-subtle flex items-center gap-1 whitespace-nowrap rounded-full p-1">
            <GlassCapsule size="sm" active={mode === 'radar'} aria-pressed={mode === 'radar'} onClick={() => switchTab('radar')}>
              <RadarIcon className="size-3.5" /> 追更雷达
            </GlassCapsule>
            <GlassCapsule size="sm" active={mode === 'pool'} aria-pressed={mode === 'pool'} onClick={() => switchTab('pool')}>
              待审池
              {pendingCount != null && <span className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] tabular-nums" aria-live="polite">
                {pendingCount}
              </span>}
            </GlassCapsule>
            <GlassCapsule size="sm" dim active={mode === 'tombstones'} aria-pressed={mode === 'tombstones'} onClick={() => switchTab('tombstones')}>
              已忽略
            </GlassCapsule>
          </nav>
        </div>
        <div className="flex max-w-full items-center gap-1.5 overflow-x-auto whitespace-nowrap py-1.5 sm:overflow-visible [&>button]:shrink-0">
          <GlassCapsule size="sm" active={drawer === 'subscribe'} aria-expanded={drawer === 'subscribe'} disabled={saving}
            onClick={() => openDrawer('subscribe')}>
            <Plus className="size-3.5" /> 追更
          </GlassCapsule>
          <GlassCapsule size="sm" active={drawer === 'import'} aria-expanded={drawer === 'import'} disabled={saving}
            onClick={() => openDrawer('import')}>
            <Plus className="size-3.5" /> 粘贴番号
          </GlassCapsule>
          {mode === 'radar' && <>
            <GlassCapsule size="sm" dim disabled={syncing || transport.isDemoMode()} onClick={() => void handleSync('full')}>
              全量深扫
            </GlassCapsule>
            <PrimaryCta size="sm" disabled={syncing || transport.isDemoMode()} onClick={() => void handleSync('incremental')}>
              <RefreshCw className={`size-3.5 ${syncing ? 'animate-spin' : ''}`} /> 增量更新
            </PrimaryCta>
          </>}
        </div>
      </header>

      {drawer && (
        <form key={drawer} onSubmit={saveEntry}
          className="glass-card relative p-4 motion-safe:transition-all! motion-safe:duration-200 starting:-translate-y-2 starting:opacity-0">
          <fieldset disabled={saving} className="flex flex-wrap items-center gap-3 text-sm">
            {drawer === 'subscribe' ? <>
              <select aria-label="追更类型" className={inputClass} value={kind} onChange={e => setKind(e.target.value as RadarKind)}>
                {Object.entries(kindLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              <input required aria-label="订阅名称" value={target} onChange={e => setTarget(e.target.value)}
                className={`flex-1 min-w-40 ${inputClass}`} placeholder={`输入${kindLabels[kind]}${kind === 'keyword' ? '' : '名称'}`} />
              <select aria-label="追更范围" className={inputClass} value={policy}
                onChange={e => setPolicy(e.target.value as RadarSubscription['mode'])}>
                <option value="new_only">仅追新作</option>
                <option value="full_backfill">补齐历史</option>
              </select>
            </> : (
              <textarea rows={3} required aria-label="想看番号或帖子" className={`w-full ${inputClass}`}
                value={post} onChange={e => setPost(e.target.value)} placeholder="粘贴多个番号或整段帖子，自动拆分去重。例如 ABC-123、DEF-456" />
            )}
            <PrimaryCta type="submit" disabled={saving || !(drawer === 'subscribe' ? target : post).trim()}>
              {saving ? '提交中…' : drawer === 'subscribe' ? '保存订阅' : '加入待审池'}
            </PrimaryCta>
            <GlassCapsule disabled={saving} onClick={() => setDrawer(null)}>取消</GlassCapsule>
          </fieldset>
        </form>
      )}

      {mode === 'pool' && (
        <section className="relative min-w-0 space-y-4">
          <div className="space-y-1">
            <div data-testid="pool-channels-bar" className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--stroke)] pb-2">
              <div role="group" aria-label="来源" className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5 py-1">
                <GlassCapsule size="sm" active={!channel} aria-pressed={!channel} onClick={() => selectChannel('')}>全部</GlassCapsule>
                {poolChannels.map(ch => (
                  <GlassCapsule key={ch.channel} size="sm" active={channel === ch.channel} aria-pressed={channel === ch.channel}
                    onClick={() => selectChannel(ch.channel)} className={ch.enabled ? 'shrink-0' : 'shrink-0 opacity-60'}>
                    {ch.dispatch_mode === 'auto_push' && <Zap className="size-3 text-[var(--gold)]" aria-label="自动推送" />}
                    <span className="max-w-36 truncate">{channelLabel(ch.channel, ch.name)}</span>
                    {ch.pending_count != null && <span className="rounded-full bg-[var(--stroke-hi)] px-1.5 text-[11px] tabular-nums">
                      {ch.pending_count}
                    </span>}
                  </GlassCapsule>
                ))}
                {isAdmin && !transport.isDemoMode() && (
                  <GlassCapsule size="sm" data-testid="btn-create-subpool" active={createPoolOpen} aria-expanded={createPoolOpen}
                    className="shrink-0" onClick={() => {
                      setDrawer(null);
                      setPolicyOpen(false);
                      setCreatePoolOpen(v => !v);
                    }}>
                    <Plus className="size-3.5" /> 新建子池
                  </GlassCapsule>
                )}
              </div>
              {activeChannelObj && <GlassCapsule size="sm" className="shrink-0" active={policyOpen} aria-expanded={policyOpen}
                onClick={() => {
                  setDrawer(null);
                  setCreatePoolOpen(false);
                  setPolicyOpen(v => !v);
                }}>
                <SlidersHorizontal className="size-3.5" /> 规则
              </GlassCapsule>}
            </div>

            <div className="flex items-center justify-between gap-2 whitespace-nowrap">
              <div role="group" aria-label="作品状态" className="flex min-w-0 items-center gap-1.5 overflow-x-auto py-2">
                {POOL_FILTERS.map(st => (
                  <GlassCapsule key={st.key} size="sm" active={stateFilter === st.key} aria-pressed={stateFilter === st.key}
                    onClick={() => {
                      if (stateFilter === st.key) return;
                      setStateFilter(st.key);
                      setReviewedIds([]);
                      exitBatch();
                    }}>
                    {st.label}
                  </GlassCapsule>
                ))}
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <div role="group" aria-label="浏览方式" className="glass-bar flex gap-1 rounded-full p-1">
                  <GlassCapsule size="sm" active={poolView === 'cards'} aria-pressed={poolView === 'cards'} onClick={() => changePoolView('cards')}>
                    <LayoutGrid className="hidden size-3.5 sm:block" /> 卡片
                  </GlassCapsule>
                  <GlassCapsule size="sm" active={poolView === 'swipe'} aria-pressed={poolView === 'swipe'} onClick={() => changePoolView('swipe')}>
                    <GalleryHorizontalEnd className="hidden size-3.5 sm:block" /> 滑卡
                  </GlassCapsule>
                </div>
                <GlassCapsule size="sm" active={batchActive} aria-pressed={batchActive} disabled={busy}
                  onClick={() => {
                    if (batchActive) exitBatch();
                    else {
                      changePoolView('cards');
                      setBatchMode(true);
                    }
                  }}>批量</GlassCapsule>
                <GlassIconButton round title="刷新待审池" aria-label="刷新待审池" disabled={refreshingPool || transport.isDemoMode()}
                  onClick={() => {
                    setReviewedIds([]);
                    void Promise.all([refetchPool(), refetchChannels()]);
                  }}>
                  <RefreshCw className={`size-3.5 ${refreshingPool ? 'animate-spin' : ''}`} />
                </GlassIconButton>
              </div>
            </div>
          </div>

          {/* 管理员新建子池表单 */}
          {createPoolOpen && isAdmin ? (
            <form
              data-testid="create-subpool-form"
              onSubmit={async (e) => {
                e.preventDefault();
                const rawSlug = newPoolSlug.trim().toLowerCase();
                if (!rawSlug) {
                  pushToast('请填写子池短名（如 s1_4k）', 'danger');
                  return;
                }
                const slug = rawSlug.includes(':') ? rawSlug : `custom:${rawSlug}`;
                setCreatingPool(true);
                try {
                  await createOrUpdatePoolChannel({
                    channel: slug,
                    name: newPoolName.trim() || slug,
                    enabled: true,
                    dispatch_mode: newPoolMode,
                    poll_interval_minutes: Math.max(0, Number(newPoolInterval) || 0),
                  });
                  pushToast(`自定义子池「${newPoolName.trim() || rawSlug}」已创建`, 'accent');
                  setNewPoolSlug('');
                  setNewPoolName('');
                  setNewPoolMode('manual_review');
                  setNewPoolInterval('0');
                  setCreatePoolOpen(false);
                  await refetchChannels();
                  selectChannel(slug);
                } catch (err) {
                  pushToast(`创建子池失败，${radarError(err)}`, 'danger');
                } finally {
                  setCreatingPool(false);
                }
              }}
              className="glass-card p-4 space-y-3 text-xs"
            >
              <div className="font-semibold text-[var(--text-primary)]">新建子池</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                <input
                  value={newPoolSlug}
                  onChange={(e) => setNewPoolSlug(e.target.value)}
                  placeholder="子池短名（如 s1_4k）"
                  className={inputClass}
                />
                <input
                  value={newPoolName}
                  onChange={(e) => setNewPoolName(e.target.value)}
                  placeholder="显示名称（如 S1 4K 精选）"
                  className={inputClass}
                />
                <select
                  value={newPoolMode}
                  onChange={(e) => setNewPoolMode(e.target.value as 'manual_review' | 'auto_push')}
                  className={inputClass}
                >
                  <option value="manual_review" className="bg-[var(--card)]">人工审片（先看卡再决定）</option>
                  <option value="auto_push" className="bg-[var(--card)]">自动推送（符合规则时直接推送）</option>
                </select>
                <label className="flex items-center gap-2 whitespace-nowrap text-[var(--text-dim)]">
                  检查间隔
                  <input type="number" min={0} max={10080} value={newPoolInterval} className={`min-w-0 flex-1 ${inputClass}`}
                    onChange={e => setNewPoolInterval(e.target.value)} />
                  分钟（0 为手动）
                </label>
              </div>
              <div className="flex justify-end gap-2">
                <GlassCapsule size="sm" onClick={() => setCreatePoolOpen(false)}>取消</GlassCapsule>
                <PrimaryCta size="sm" type="submit" disabled={creatingPool || !newPoolSlug.trim()}>
                  {creatingPool ? '创建中…' : '创建子池'}
                </PrimaryCta>
              </div>
            </form>
          ) : null}

          {/* 当前子池分池策略 + 过滤规则配置（manual_review / auto_push + auto_push_filters） */}
          {activeChannelObj && policyOpen ? (
            (() => {
              const chObj = activeChannelObj;
              const isAuto = chObj.dispatch_mode === 'auto_push';
              return (
                <div className="glass-card overflow-hidden text-xs" data-testid="channel-policy-bar">
                  <div className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-[var(--text-dim)]">
                      <strong className="text-[var(--text-primary)]">{channelLabel(chObj.channel, chObj.name)}</strong>
                      <span
                        className={[
                          'px-2 py-0.5 rounded-full text-[10px]',
                          chObj.enabled ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-[var(--stroke-hi)] text-[var(--text-dim)]',
                        ].join(' ')}
                      >
                        {chObj.enabled ? '启用中' : '已暂停'}
                      </span>
                      <span>·</span>
                      <span>{isAuto ? '自动推送' : '人工审片'}</span>
                      {chObj.poll_interval_minutes ? (
                        <span className="text-[11px] text-[var(--text-dim)]">· 每 {chObj.poll_interval_minutes} 分钟检查一次</span>
                      ) : null}
                    </div>
                    {isAdmin ? (
                      <div className="flex flex-wrap items-center gap-1.5">
                        <GlassCapsule
                          size="sm"
                          active={isAuto}
                          disabled={savingPolicy}
                          onClick={async () => {
                            const nextMode = isAuto ? 'manual_review' : 'auto_push';
                            setSavingPolicy(true);
                            try {
                              await updatePoolChannel(chObj.channel, { dispatch_mode: nextMode });
                              pushToast(isAuto ? '已切回人工审片' : '已开启自动推送', 'accent');
                              await refetchChannels();
                            } catch (err) {
                              pushToast(`切换失败，${radarError(err)}`, 'danger');
                            } finally {
                              setSavingPolicy(false);
                            }
                          }}
                        >
                          <Zap className="w-3 h-3" /> {isAuto ? '切回人工审片' : '开启自动推送'}
                        </GlassCapsule>
                      </div>
                    ) : null}
                  </div>

                  {isAdmin ? (
                    <div className="px-4 py-3.5 border-t border-[var(--stroke)] bg-[var(--bg-root)]/65 space-y-3">
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                        <div>
                          <label className="block text-[11px] text-[var(--text-dim)] mb-1">屏蔽关键词（逗号分隔）</label>
                          <input
                            value={policyBlocked}
                            onChange={(e) => setPolicyBlocked(e.target.value)}
                            placeholder="VR, 合集, BEST, 总集篇"
                            className={`w-full ${inputClass}`}
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] text-[var(--text-dim)] mb-1">单次自动推送上限</label>
                          <input
                            type="number"
                            min={1}
                            max={200}
                            value={policyMaxPerRun}
                            onChange={(e) => setPolicyMaxPerRun(e.target.value)}
                            className={`w-full ${inputClass}`}
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] text-[var(--text-dim)] mb-1">检查间隔（分钟，0 为手动）</label>
                          <input
                            type="number"
                            min={0}
                            max={10080}
                            value={policyInterval}
                            onChange={(e) => setPolicyInterval(e.target.value)}
                            className={`w-full ${inputClass}`}
                          />
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-4">
                          <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                            <input
                              type="checkbox"
                              checked={policyEnabled}
                              onChange={(e) => setPolicyEnabled(e.target.checked)}
                              className="accent-[var(--accent)]"
                            />
                            启用该子池
                          </label>
                          <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                            <input
                              type="checkbox"
                              checked={policySkipComp}
                              onChange={(e) => setPolicySkipComp(e.target.checked)}
                              className="accent-[var(--accent)]"
                            />
                            自动跳过合集/精选
                          </label>
                          <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                            <input
                              type="checkbox"
                              checked={policyRequireLinks}
                              onChange={(e) => setPolicyRequireLinks(e.target.checked)}
                              className="accent-[var(--accent)]"
                            />
                            仅推送有资源链接的作品
                          </label>
                        </div>
                        <PrimaryCta
                          size="sm"
                          disabled={savingPolicy}
                          onClick={async () => {
                            setSavingPolicy(true);
                            try {
                              const kws = policyBlocked
                                .split(/[,，\n]/)
                                .map((s) => s.trim())
                                .filter(Boolean);
                              await updatePoolChannel(chObj.channel, {
                                enabled: policyEnabled,
                                poll_interval_minutes: Math.max(0, Number(policyInterval) || 0),
                                auto_push_filters: {
                                  blocked_keywords: kws,
                                  skip_compilations: policySkipComp,
                                  require_links: policyRequireLinks,
                                  max_per_run: Math.max(1, Number(policyMaxPerRun) || 20),
                                },
                              });
                              pushToast(`子池「${channelLabel(chObj.channel, chObj.name)}」规则已保存`, 'accent');
                              await refetchChannels();
                              setPolicyOpen(false);
                            } catch (err) {
                              pushToast(`保存规则失败，${radarError(err)}`, 'danger');
                            } finally {
                              setSavingPolicy(false);
                            }
                          }}
                        >
                          {savingPolicy ? '保存中…' : '保存子池规则'}
                        </PrimaryCta>
                      </div>
                    </div>
                  ) : null}
                </div>
              );
            })()
          ) : null}

          {batchActive && !poolError && (
            <div className="glass-card flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs">
              <div className="flex items-center gap-2">
                <span className="font-semibold tabular-nums text-[var(--ink)]">已选 {selectedOnPage.length} 部</span>
                <GlassCapsule size="sm" disabled={busy || !poolItems.length}
                  onClick={() => setSelectedIds(selectedOnPage.length === poolItems.length ? [] : poolItems.map(it => it.id))}>
                  {poolItems.length && selectedOnPage.length === poolItems.length ? '取消全选' : '全选本页'}
                </GlassCapsule>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {poolPluginActions.length > 0 && (
                  <select value={batchActionSpec} aria-label="加入想看后的操作" disabled={busy}
                    onChange={e => setBatchActionSpec(e.target.value)} className={`max-w-52 ${inputClass}`}>
                    <option value="">仅加入想看</option>
                    {poolPluginActions.map(a => (
                      <option key={`${a.plugin_id}:${a.id}`} value={`${a.plugin_id}:${a.id}`}>加入想看并{a.label}</option>
                    ))}
                  </select>
                )}
                <PrimaryCta size="sm" disabled={busy || !selectedOnPage.length} onClick={() => void handleBatchDecide('want')}>
                  批量想看
                </PrimaryCta>
                <GlassCapsule size="sm" disabled={busy || !selectedOnPage.length} onClick={() => void handleBatchDecide('tombstone')}>
                  批量忽略
                </GlassCapsule>
                <GlassCapsule size="sm" disabled={busy || !selectedOnPage.length} onClick={() => void handleBatchDecide('defer')}>
                  批量延后
                </GlassCapsule>
                <GlassCapsule size="sm" disabled={busy} onClick={exitBatch}>取消</GlassCapsule>
              </div>
            </div>
          )}

          {poolLoading ? <RefreshCw className="mx-auto size-5 animate-spin" aria-label="正在加载待审池" />
            : poolError ? <EmptyGlassState title="暂时无法读取待审池" desc="请检查连接后重试"
              action={<GlassCapsule onClick={() => void refetchPool()}>重新加载</GlassCapsule>} />
            : !poolItems.length ? (
              <EmptyGlassState icon={<Layers className="size-6" />}
                title={channel || stateFilter ? '没有符合筛选条件的作品' : '待审池还是空的'}
                desc="可以追更新作、粘贴番号，或用油猴伴侣导入想看片单"
                action={channel || stateFilter
                  ? <GlassCapsule onClick={() => { selectChannel(''); setStateFilter(''); }}>清除筛选</GlassCapsule>
                  : <PrimaryCta size="sm" onClick={() => switchTab('radar')}>前往追更雷达</PrimaryCta>} />
            ) : poolView === 'cards' ? (
              <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,18rem),1fr))] gap-4">
                {poolItems.map(renderPoolCard)}
              </div>
            ) : currentSwipe ? renderPoolCard(currentSwipe) : (
              <EmptyGlassState icon={<CheckCircle2 className="size-6" />} title="这组卡片看完了"
                action={<GlassCapsule onClick={() => changePoolView('cards')}>查看卡片</GlassCapsule>} />
            )}
        </section>
      )}

      {mode === 'tombstones' && (
        <section className="relative">
          <div className="flex flex-wrap items-start justify-between gap-x-4">
            <SectionHeader title="已忽略" badge={ignoredLoading || ignoredError ? undefined : `${ignoredItems.length} 部`}
              subtitle="已忽略的番号不会再重复推送，随时可恢复" />
            <label className="mb-4 flex items-center gap-2 rounded-full border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 focus-within:border-[var(--ink)]">
              <Search className="size-4 text-[var(--text-dim)]" />
              <input type="search" aria-label="筛选番号" placeholder="筛选番号…" className="w-40 bg-transparent text-sm outline-none"
                value={ignoredSearch} onChange={e => setIgnoredSearch(e.target.value)} />
            </label>
          </div>
          {ignoredLoading ? <RefreshCw className="mx-auto size-5 animate-spin" aria-label="正在加载已忽略的作品" />
            : ignoredError ? <EmptyGlassState title="暂时无法读取已忽略的作品" desc="请检查连接后重试"
              action={<GlassCapsule onClick={() => void refetchTombstones()}>重新加载</GlassCapsule>} />
            : !ignoredItems.length ? <EmptyGlassState title={ignoredQuery ? '没有匹配的番号' : '暂无已忽略的作品'}
              action={ignoredQuery && <GlassCapsule onClick={() => setIgnoredSearch('')}>清除筛选</GlassCapsule>} />
            : (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {ignoredItems.map(t => {
                  const key = String(t.canonical_key || t.number || '');
                  return (
                    <article key={key} className="glass-card flex items-center justify-between gap-3 px-4 py-3">
                      <div className="min-w-0">
                        <h3 className="truncate font-mono text-sm font-semibold">{String(t.number || key)}</h3>
                        <p className="mt-1 break-words text-xs text-[var(--text-dim)]">{ignoredReason(t.reason)}</p>
                      </div>
                      <GlassCapsule size="sm" className="shrink-0" disabled={!key || restore.isPending} onClick={() => restore.mutate(key)}>
                        <RotateCcw className="size-3.5" /> {restore.isPending && restore.variables === key ? '恢复中…' : '恢复'}
                      </GlassCapsule>
                    </article>
                  );
                })}
              </div>
            )}
        </section>
      )}

      {mode === 'radar' && (
        <section className="relative space-y-4">
          {subscriptionError && <GlassCapsule onClick={() => void reloadSubscriptions()}>订阅读取失败，点击重试</GlassCapsule>}
          <div className="flex items-center gap-2.5 overflow-x-auto pb-1">
            <GlassCapsule active={!actorId} className="shrink-0" onClick={() => setActorId(0)}>
              全部追更 ({actors.size} 位演员)
            </GlassCapsule>
            {Array.from(actors.values()).map(({ name, follow: f, subscription }) => {
              const progressPct = f.total_count > 0 ? Math.min(100, Math.round(f.owned_count * 100 / f.total_count)) : 0;
              const active = actorId > 0 && actorId === f.actor_id;
              return (
                <div key={name} className={`group relative shrink-0 rounded-2xl border ${active ? 'border-[var(--accent)] bg-[var(--soft)]' : 'border-[var(--stroke)] bg-[var(--stroke)] hover:border-[var(--stroke-hi)]'}`}>
                  <button className="flex items-center gap-2 p-2 pr-7 enabled:cursor-pointer" disabled={!f.actor_id}
                    title={subscription?.mode === 'full_backfill' ? '补齐历史' : '仅追新作'} aria-pressed={active}
                    onClick={() => setActorId(f.actor_id)}>
                    <span className="relative grid place-items-center rounded-full size-10 bg-[var(--bg-root)]/65 text-sm">
                      {name.slice(0, 1)}
                      {f.avatar && <img src={transport.resolveMediaUrl(f.avatar)} loading="lazy" alt=""
                        className="absolute inset-0 size-full rounded-full object-cover object-top" onError={e => { e.currentTarget.hidden = true; }} />}
                      {f.last_status === 'error' && <span title={f.last_error}
                        className="absolute -top-0.5 -right-0.5 size-4 rounded-full text-xs bg-[var(--danger)] text-[var(--text-primary)] font-bold">!</span>}
                    </span>
                    <span className="space-y-1.5 min-w-32">
                      <span className="flex justify-between gap-2 items-center">
                        <strong className="text-sm truncate max-w-36">{name}</strong>
                        <span className="text-xs tabular-nums text-[var(--ink)]">{f.owned_count}/{f.total_count}</span>
                      </span>
                      <span className="block rounded-full h-1 overflow-hidden bg-[var(--stroke-hi)]">
                        <span className="block h-full rounded-full bg-[var(--accent)] transition-[width]" style={{ width: `${progressPct}%` }} />
                      </span>
                    </span>
                  </button>
                  <button aria-label={`取消追更 ${name}`} title="取消追更" disabled={saving || transport.isDemoMode()}
                    className="absolute top-1 right-1 grid place-items-center size-5 bg-[var(--bg-root)]/70 rounded-full cursor-pointer hover:bg-[var(--danger)]/50 md:opacity-0 group-hover:opacity-100 focus:opacity-100"
                    onClick={() => void cancelFollow(name, subscription, f.actor_id)}><X className="size-3" /></button>
                </div>
              );
            })}
          </div>
          {!!otherSubscriptions.length && <div className="flex flex-wrap gap-2">
            {otherSubscriptions.map(sub => (
              <span key={sub.id} className="flex items-center gap-2 rounded-full bg-[var(--stroke)] pl-3 pr-1 py-1 text-xs text-[var(--text-dim)]">
                {kindLabels[sub.kind]} · {sub.target_value} · {sub.mode === 'new_only' ? '仅追新作' : '补齐历史'}
                <button disabled={saving || transport.isDemoMode()} aria-label={`取消追更 ${sub.target_value}`}
                  className="rounded-full hover:bg-[var(--danger)]/25 p-1 cursor-pointer" onClick={() => void cancelFollow(sub.target_value, sub)}>
                  <X className="size-3" />
                </button>
              </span>
            ))}
          </div>}

          <StatusBanner data={radarData} selected={selected} syncing={syncing} />
          <div className="flex flex-wrap gap-2">
            {RADAR_TABS.map(t => (
              <GlassCapsule key={t.key} active={radarTab === t.key} onClick={() => setRadarTab(t.key)}>
                {t.label} <span className="tabular-nums opacity-75">{radarData?.tab_counts?.[t.key] ?? '—'}</span>
              </GlassCapsule>
            ))}
          </div>
          {radarFailed && <GlassCapsule onClick={() => void refetchRadar()}>雷达加载失败，请检查连接后重试</GlassCapsule>}
          {loadingRadar ? <RefreshCw className="mx-auto size-5 animate-spin" aria-label="正在加载雷达" />
            : radarItems.length ? <CinemaGrid items={radarItems} {...gridProps} />
            : !radarFailed && <EmptyGlassState icon={<RadarIcon className="size-6" />}
              title={syncing ? '正在扫描履历并与片库比对…' : actors.size || otherSubscriptions.length ? '当前筛选下暂无作品' : '还没有追更订阅'}
              desc={syncing ? '扫描结果将自动刷新' : '添加追更订阅后，点击「增量更新」查看新作'} />}

          {noiseCount > 0 && (
            <div className="space-y-4 border-t border-[var(--stroke)] pt-4">
              <button aria-expanded={showNoise} className="w-full py-2 text-sm text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
                onClick={() => setShowNoise(!showNoise)}>已自动过滤 {noiseCount} 部合集 / VR（{showNoise ? '收起' : '展开核查'}）</button>
              {showNoise && <CinemaGrid items={noiseItems} noise {...gridProps} />}
            </div>
          )}

          {preview && (
            <GalleryDialog title={preview.number} onClose={() => setPreview(null)}
              tools={<span className="text-xs text-[var(--text-dim)] tabular-nums">
                {[preview.release_date, preview.runtime ? `${preview.runtime} 分钟` : ''].filter(Boolean).join(' · ')}
              </span>}>
              <div className="space-y-4">
                <RadarCover item={preview} full />
                <h3 className="font-semibold leading-relaxed break-words">{preview.title || preview.number}</h3>
                {!!preview.stills?.length && <div className="flex gap-2 overflow-x-auto pb-1">
                  {preview.stills.map((url, index) => (
                    <button key={`${index}-${url}`} className="shrink-0 cursor-zoom-in"
                      onClick={() => openLightbox((preview.stills || []).map(url => ({ url, title: preview.number })), index)}>
                      <img alt={`${preview.number} 剧照 ${index + 1}`} src={transport.resolveMediaUrl(url)}
                        className="h-24 rounded-xl object-cover" loading="lazy" onError={e => { e.currentTarget.parentElement!.hidden = true; }} />
                    </button>
                  ))}
                </div>}
                <div className="flex flex-wrap gap-2">
                  <PrimaryCta size="lg" disabled={gridProps.busy} onClick={() => gridProps.change(preview, preview.state === 'wanted' ? 'new' : 'wanted')}>
                    {preview.state === 'wanted' ? '♥ 已标想看' : '♡ 加入想看'}
                  </PrimaryCta>
                  <GlassCapsule size="lg" onClick={() => void copy(preview.number)}>复制番号</GlassCapsule>
                  <GlassCapsule size="lg" disabled={!!sniffing || transport.isDemoMode()} onClick={() => void handleSniff(preview.number)}>
                    <Magnet className="size-4" /> {sniffing === preview.number ? '嗅探中…' : '嗅探磁力'}
                  </GlassCapsule>
                  {preview.owned && !!preview.metadata_id && <GlassCapsule size="lg" onClick={() => navigate(`/item/${preview.metadata_id}`)}>查看库内详情</GlassCapsule>}
                </div>
                {links && <div ref={results} className="space-y-2 text-xs" aria-live="polite">
                  {links.length > 0 ? <button className="text-[var(--ink)] cursor-pointer font-medium" onClick={() => copyAllLinks(links)}>
                    优选磁力/ED2K 链接 · 复制全部（{links.length}）
                  </button> : <span className="text-[var(--text-dim)]">暂无可用磁力或 ED2K 链接（可点击上方「嗅探磁力」实时拉取）</span>}
                  {links.map((link, i) => (
                    <div key={i} className="flex gap-2 items-center rounded-xl bg-[var(--stroke)] px-2.5 py-2">
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="truncate font-medium text-[var(--text-primary)]" title={link.uri}>{i + 1}. {link.label || link.uri}</div>
                        <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-[var(--text-dim)]">
                          {(link.badges || []).slice(0, 4).map((b) => (
                            <span key={b} className="rounded-md bg-white/[0.08] px-1.5 py-0.5 text-[var(--text-secondary)]">{b}</span>
                          ))}
                          {link.size_text && <span className="tabular-nums font-medium text-[var(--accent)]">{link.size_text}</span>}
                        </div>
                      </div>
                      <GlassCapsule size="sm" onClick={() => void copy(link.uri, '已复制资源链接')}>复制</GlassCapsule>
                    </div>
                  ))}
                </div>}
              </div>
            </GalleryDialog>
          )}
        </section>
      )}
    </div>
  );
};
