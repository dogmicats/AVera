import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  ClipboardCopy,
  Flame,
  Layers,
  Magnet,
  Plus,
  Radar as RadarIcon,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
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
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
} from '@/components/ui/GlassKit';

type MainMode = 'pool_wall' | 'pool_swipe' | 'tombstones' | 'radar';

const kindLabels: Record<RadarKind, string> = {
  actor: '演员', studio: '厂牌', series: '系列', director: '导演', keyword: '关键词',
};
const inputClass = 'rounded-xl border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 text-white';

function radarError(err: unknown) {
  if (err instanceof Error && /[\u4e00-\u9fff]/.test(err.message)) return err.message;
  return '请检查服务连接与账号权限后重试';
}

const FALLBACK_CHANNELS: PoolChannelConfig[] = [
  { channel: 'actor_radar', name: '演员发售雷达', is_builtin: true, enabled: true, dispatch_mode: 'manual_review' },
  { channel: 'userscript', name: '油猴伴侣导入', is_builtin: true, enabled: true, dispatch_mode: 'manual_review' },
  { channel: 'rss', name: 'RSS 订阅流', is_builtin: true, enabled: true, dispatch_mode: 'manual_review' },
  { channel: 'javdb_watchlist', name: 'JavDB 想看片单', is_builtin: true, enabled: true, dispatch_mode: 'manual_review' },
  { channel: 'manual_mcp', name: '手动加入', is_builtin: true, enabled: true, dispatch_mode: 'manual_review' },
];

const STATE_LABELS: Record<string, string> = {
  new: '待审',
  upgrade_available: '可洗版',
  wanted: '已想看',
  deferred: '已延后',
  tombstoned: '已入墓碑',
  owned_sufficient: '库存满足',
};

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
      <div role="alert" className="space-y-2 rounded-2xl border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-rose-200">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-sm break-words">{failed && `${failed.actor_name} · `}
            {failed?.last_error || state?.last_error || provider?.last_error || state?.last_message || '数据源暂不可用，请稍后重试'}</span>
          <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=scraper')}>去配代理 ›</GlassCapsule>
        </div>
        <div className="flex flex-wrap gap-2">
          {data.providers?.map(p => <span key={p.provider} title={p.last_error}
            className={`rounded-full px-2 py-1 text-xs bg-black/25 ${p.in_cooldown ? 'text-amber-200' : p.fail_count ? 'text-rose-200' : 'text-emerald-200'}`}>
            {p.provider}: {p.in_cooldown ? `冷却(${p.cooldown_mins}m)` : p.fail_count > 0 ? '异常' : '正常'}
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
    <span className={`relative grid place-items-center overflow-hidden bg-black/35 ${full ? 'rounded-2xl' : 'aspect-[1.48]'}`}>
      <span className="col-start-1 row-start-1 font-bold tracking-wider text-[var(--text-faint)] py-12">{item.number}</span>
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
        const [badge, color] = noise ? [it.noise_reason || '合集 / VR', 'bg-amber-300/90 text-black shadow-amber-500/20']
          : it.bucket === 'upcoming' ? ['即将发售', 'bg-violet-500/90 shadow-violet-500/40']
          : it.bucket === 'missing_new' ? ['新作未收', 'bg-rose-500/90 shadow-rose-500/40']
          : [it.owned ? '已入库' : '待补档', 'bg-black/60 shadow-black/30'];
        return (
          <article key={`${it.actor_id}-${it.number}`} className={`glass-card overflow-hidden ${wanted ? 'ring-1 ring-[var(--ink)]' : ''}`}>
            <button aria-haspopup="dialog" className="group w-full text-left cursor-pointer" onClick={() => preview(it)}>
              <span className="block relative">
                <RadarCover item={it} />
                <span className={`absolute top-3 left-3 max-w-[75%] truncate rounded-full px-2.5 py-1 text-xs font-semibold shadow-lg backdrop-blur-md ${color}`}>{badge}</span>
                {wanted && <span className="absolute top-3 right-3 text-rose-400 rounded-full bg-black/60 px-2">♥</span>}
                <span className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/90 to-transparent pt-10 p-3 flex items-end justify-between gap-2 tabular-nums">
                  <strong className="truncate tracking-wide">{it.number}</strong>
                  <span className="text-xs text-white/85 shrink-0">{it.release_date}</span>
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
  const { pushToast, authUser, capabilities, openLightbox } = useApp();
  const isAdmin = !authUser || authUser.role === 'admin';
  const [drawer, setDrawer] = useState<'subscribe' | 'import' | null>(null);
  const [mode, setMode] = useState<MainMode>('radar');
  const [channel, setChannel] = useState('');
  const [stateFilter, setStateFilter] = useState('');
  const [swipeIdx, setSwipeIdx] = useState(0);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [batchActionSpec, setBatchActionSpec] = useState('');
  const [batchBusy, setBatchBusy] = useState(false);
  const [sniffedMap, setSniffedMap] = useState<Record<string, Array<{ uri: string; kind?: string; label?: string; size_text?: string }>>>({});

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

  // Actor radar state
  const [radarTab, setRadarTab] = useState('all');
  const [actorId, setActorId] = useState(0);
  const [startingSync, setStartingSync] = useState(false);
  const [showNoise, setShowNoise] = useState(false);
  const [preview, setPreview] = useState<RadarItem | null>(null);
  const [sniffing, setSniffing] = useState('');

  const { data: poolRes, refetch: refetchPool, isLoading: poolLoading } = useQuery({
    queryKey: ['v1-pool-items', channel, stateFilter],
    queryFn: () => fetchPoolItems({ source_channel: channel || undefined, state: stateFilter || undefined, limit: 120 }),
    enabled: !transport.isDemoMode() && (mode === 'pool_wall' || mode === 'pool_swipe'),
  });

  const { data: poolChannelsRaw = [], refetch: refetchChannels } = useQuery({
    queryKey: ['v1-pool-channels'],
    queryFn: fetchPoolChannels,
    enabled: !transport.isDemoMode() && (mode === 'pool_wall' || mode === 'pool_swipe'),
  });

  const poolChannels: PoolChannelConfig[] = poolChannelsRaw.length > 0 ? poolChannelsRaw : FALLBACK_CHANNELS;
  const activeChannelObj = channel ? poolChannels.find((c) => c.channel === channel) : undefined;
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

  const toggleSelectPoolId = (id: number) =>
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const handleBatchDecide = async (decision: 'want' | 'tombstone' | 'defer') => {
    if (selectedIds.length === 0) return;
    setBatchBusy(true);
    try {
      await batchDecidePoolItems({
        item_ids: selectedIds,
        decision,
        trigger_action: decision === 'want' && batchActionSpec ? batchActionSpec : undefined,
      });
      pushToast(
        `已批量处理 ${selectedIds.length} 条（${decision === 'want' ? '标为想看' : decision === 'tombstone' ? '忽略并记入墓碑' : '延后'}）`,
        'accent',
      );
      setSelectedIds([]);
      await Promise.all([refetchPool(), refetchChannels()]);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '批量处理失败', 'danger');
    } finally {
      setBatchBusy(false);
    }
  };

  const { data: tombstones = [], refetch: refetchTombstones } = useQuery({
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

  const poolItems: PoolItem[] = poolRes?.items ?? [];
  const swipeCandidates = poolItems.filter((it) => it.state === 'pending' || it.state === 'new' || it.state === 'wanted' || !it.state);
  const currentSwipe = swipeCandidates[swipeIdx % Math.max(1, swipeCandidates.length)];

  const handleDecision = async (item: PoolItem, decision: 'wanted' | 'ignored' | 'skipped') => {
    const label = item.number || item.canonical_key;
    try {
      await decidePoolItem(item.id, decision);
      pushToast(
        decision === 'wanted'
          ? `${label} 已标为想看 ★`
          : decision === 'ignored'
            ? `${label} 已忽略并记入永久墓碑`
            : `已跳过 ${label}`,
        decision === 'wanted' ? 'accent' : 'info',
      );
      setSwipeIdx((i) => i + 1);
      await Promise.all([refetchPool(), refetchChannels()]);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '审片操作失败', 'danger');
    }
  };

  // 键盘 Y / N / S 极速滑卡审片
  useEffect(() => {
    if (mode !== 'pool_swipe' || !currentSwipe || drawer) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      const k = e.key.toLowerCase();
      if (k === 'y') {
        e.preventDefault();
        void handleDecision(currentSwipe, 'wanted');
      } else if (k === 'n') {
        e.preventDefault();
        void handleDecision(currentSwipe, 'ignored');
      } else if (k === 's') {
        e.preventDefault();
        void handleDecision(currentSwipe, 'skipped');
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mode, currentSwipe, drawer]);

  const handleSniff = async (ck: string) => {
    setSniffing(ck);
    try {
      const res = await sniffLinksForItem(ck, true);
      const links = (res.links || res.items || []).slice(0, 3);
      setSniffedMap((prev) => ({ ...prev, [ck]: links }));
      if (links.length === 0) {
        pushToast(`${ck} 暂未嗅探到可用磁力/ED2K 链接`, 'info');
      } else {
        pushToast(`已嗅探 ${ck} Top ${links.length} 优选链接`, 'accent');
      }
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '磁力嗅探失败', 'danger');
    } finally {
      setSniffing('');
    }
  };

  const copy = async (value: string, message = `已复制 ${value}`) => {
    try {
      await navigator.clipboard.writeText(value);
      pushToast(message, 'accent');
    } catch {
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

  const refreshPool = () => Promise.all(['v1-pool-items', 'v1-pool-channels'].map(key =>
    qc.invalidateQueries({ queryKey: [key] })));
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
        pushToast(`已巡检 ${res.actors_checked} 位订阅目标，发现 ${res.discovered} 条新作，入池 ${res.enqueued_to_pool} 条`, 'accent');
      } else {
        pushToast('已提交雷达同步任务', 'info');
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
        setMode('radar');
        pushToast('订阅已保存，可以立即同步雷达', 'accent');
        await refreshRadar();
      } else {
        if (!post.trim()) return;
        // 复用订阅池的多番号拆分、去重与库存过滤规则。
        const res = await importPoolBatch([{ body: post.trim() }], 'manual_mcp');
        if (res.skipped_channel_disabled) throw new Error('手动入池已停用，请在订阅池设置中开启');
        if (!res.ok) throw new Error('入池失败，请稍后重试');
        const added = res.inserted_new + res.upgrade_available;
        const skipped = res.skipped_owned + res.skipped_tombstone + res.skipped_filtered;
        if (!added && !skipped) throw new Error('没有识别到番号，请使用 ABC-123 格式');
        pushToast(`入池 ${added} 条，跳过已入库或已过滤的 ${skipped} 条`, added ? 'accent' : 'info');
        setPost('');
        setChannel('manual_mcp');
        setStateFilter('');
        setSelectedIds([]);
        setMode('pool_wall');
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
    if (links) results.current?.scrollIntoView({ block: 'nearest' });
  }, [links]);
  const openDrawer = (next: 'subscribe' | 'import') => {
    if (transport.isDemoMode()) pushToast('连接服务器后即可添加订阅和入池', 'info');
    else setDrawer(drawer === next ? null : next);
  };

  return (
    <div className="space-y-6">
      <AmbientBackdrop />

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold text-white tracking-tight">订阅池与雷达</h1>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 p-1 rounded-2xl lg:rounded-full glass-bar edge-light-subtle edge-light">
          <GlassCapsule size="sm" active={mode === 'radar'} onClick={() => setMode('radar')}>
            <RadarIcon className="w-3.5 h-3.5" /> 演员发售雷达
          </GlassCapsule>
          <GlassCapsule size="sm" active={mode === 'pool_wall'} onClick={() => setMode('pool_wall')}>
            <Layers className="w-3.5 h-3.5" /> 订阅池卡片墙{poolRes && ` (${poolRes.total ?? poolItems.length})`}
          </GlassCapsule>
          <GlassCapsule size="sm" active={mode === 'pool_swipe'} onClick={() => setMode('pool_swipe')}>
            <Flame className="w-3.5 h-3.5" /> 极速滑卡 (Y/N/S)
          </GlassCapsule>
          <GlassCapsule size="sm" active={mode === 'tombstones'} onClick={() => setMode('tombstones')}>
            <ShieldAlert className="w-3.5 h-3.5" /> 墓碑台账
          </GlassCapsule>
        </div>
      </div>

      <div className="flex flex-wrap justify-between gap-2">
        <div className="flex flex-wrap gap-2">
          <GlassCapsule active={drawer === 'subscribe'} aria-expanded={drawer === 'subscribe'} disabled={saving} onClick={() => openDrawer('subscribe')}>
            <Plus className="size-4" /> 添加追更订阅
          </GlassCapsule>
          <GlassCapsule active={drawer === 'import'} aria-expanded={drawer === 'import'} disabled={saving} onClick={() => openDrawer('import')}>
            <Plus className="size-4" /> 手动入池
          </GlassCapsule>
        </div>
        {mode === 'radar' && <div className="flex gap-2">
          <GlassCapsule disabled={syncing || transport.isDemoMode()} onClick={() => void handleSync('full')}>全量深扫</GlassCapsule>
          <PrimaryCta disabled={syncing || transport.isDemoMode()} onClick={() => void handleSync('incremental')}>
            <RefreshCw className={`size-4 ${syncing ? 'animate-spin' : ''}`} /> 增量更新
          </PrimaryCta>
        </div>}
      </div>

      {drawer && (
        <form onSubmit={saveEntry} className="glass-card space-y-4 p-5">
          <fieldset disabled={saving} className="flex flex-wrap items-center gap-3 text-sm">
            {drawer === 'subscribe' ? <>
              <select aria-label="订阅维度" className={inputClass} value={kind} onChange={e => setKind(e.target.value as RadarKind)}>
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
              {saving ? '提交中…' : drawer === 'subscribe' ? '保存订阅' : '添加到订阅池'}
            </PrimaryCta>
          </fieldset>
        </form>
      )}

      {/* Mode 1: 分来源订阅池卡片墙 */}
      {mode === 'pool_wall' ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            {/* 动态分池切换栏（内置 5 池 + 任意自定义子池 + 实时待审角标） */}
            <div className="flex flex-wrap items-center gap-1.5" data-testid="pool-channels-bar">
              <GlassCapsule
                size="sm"
                active={channel === ''}
                onClick={() => {
                  setChannel('');
                  setSelectedIds([]);
                }}
              >
                全部子池
              </GlassCapsule>
              {poolChannels.map((ch) => {
                const pending = Number(ch.pending_count ?? 0);
                const isAuto = ch.dispatch_mode === 'auto_push';
                return (
                  <GlassCapsule
                    key={ch.channel}
                    size="sm"
                    active={channel === ch.channel}
                    onClick={() => {
                      setChannel(ch.channel);
                      setSelectedIds([]);
                    }}
                    className={!ch.enabled ? 'opacity-55' : ''}
                  >
                    {isAuto ? <Zap className="w-3 h-3 text-amber-300" /> : null}
                    <span>{ch.name || ch.channel}</span>
                    {pending > 0 ? (
                      <span className="px-1.5 py-0.2 rounded-full text-[10px] bg-white/15 tabular-nums">
                        {pending}
                      </span>
                    ) : null}
                  </GlassCapsule>
                );
              })}
              {isAdmin && !transport.isDemoMode() ? (
                <GlassCapsule
                  size="sm"
                  active={createPoolOpen}
                  onClick={() => setCreatePoolOpen((v) => !v)}
                  data-testid="btn-create-subpool"
                >
                  <Plus className="w-3.5 h-3.5 text-[var(--ink)]" /> 新建子池
                </GlassCapsule>
              ) : null}
            </div>

            <div className="flex flex-wrap gap-1.5">
              {[
                { key: '', label: '全部活跃' },
                { key: 'new', label: '待审新作' },
                { key: 'upgrade_available', label: '可洗版' },
                { key: 'wanted', label: '已想看' },
                { key: 'deferred', label: '已延后' },
              ].map((st) => (
                <GlassCapsule key={st.key || 'all'} size="sm" active={stateFilter === st.key} onClick={() => setStateFilter(st.key)}>
                  {st.label}
                </GlassCapsule>
              ))}
              {poolItems.length > 0 ? (
                <GlassCapsule
                  size="sm"
                  onClick={() =>
                    setSelectedIds((prev) =>
                      prev.length === poolItems.length ? [] : poolItems.map((x) => x.id),
                    )
                  }
                >
                  {selectedIds.length === poolItems.length ? '取消全选' : '全选本页'}
                </GlassCapsule>
              ) : null}
              <GlassCapsule
                size="sm"
                onClick={() => {
                  void refetchPool();
                  void refetchChannels();
                }}
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </GlassCapsule>
            </div>
          </div>

          {/* 管理员新建自定义订阅子池表单 */}
          {createPoolOpen && isAdmin ? (
            <form
              data-testid="create-subpool-form"
              onSubmit={async (e) => {
                e.preventDefault();
                const rawSlug = newPoolSlug.trim().toLowerCase();
                if (!rawSlug) {
                  pushToast('请填写子池标识（如 custom:s1_4k）', 'danger');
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
                  pushToast(`自定义子池「${newPoolName.trim() || slug}」已创建`, 'accent');
                  setNewPoolSlug('');
                  setNewPoolName('');
                  setNewPoolMode('manual_review');
                  setNewPoolInterval('0');
                  setCreatePoolOpen(false);
                  await refetchChannels();
                  setChannel(slug);
                } catch (err) {
                  pushToast(err instanceof Error ? err.message : '创建子池失败', 'danger');
                } finally {
                  setCreatingPool(false);
                }
              }}
              className="p-4 rounded-2xl bg-black/30 border border-[rgba(var(--ink-rgb),0.4)] space-y-3 text-xs"
            >
              <div className="font-semibold text-white">新建自定义订阅子池</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
                <input
                  value={newPoolSlug}
                  onChange={(e) => setNewPoolSlug(e.target.value)}
                  placeholder="子池标识（如 s1_4k）"
                  className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
                <input
                  value={newPoolName}
                  onChange={(e) => setNewPoolName(e.target.value)}
                  placeholder="显示名称（如 S1 4K 精选）"
                  className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
                <select
                  value={newPoolMode}
                  onChange={(e) => setNewPoolMode(e.target.value as 'manual_review' | 'auto_push')}
                  className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                >
                  <option value="manual_review" className="bg-[#161215]">人工审片（先看卡再决定）</option>
                  <option value="auto_push" className="bg-[#161215]">自动推送（命中规则免审直推）</option>
                </select>
                <input
                  type="number"
                  min={0}
                  max={10080}
                  value={newPoolInterval}
                  onChange={(e) => setNewPoolInterval(e.target.value)}
                  placeholder="轮询间隔分钟（0=手动）"
                  className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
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
          {activeChannelObj ? (
            (() => {
              const chObj = activeChannelObj;
              const isAuto = chObj.dispatch_mode === 'auto_push';
              return (
                <div className="rounded-2xl bg-white/[0.04] border border-[var(--stroke)] overflow-hidden text-xs" data-testid="channel-policy-bar">
                  <div className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-[var(--text-dim)]">
                      <strong className="text-white">{chObj.name || chObj.channel}</strong>
                      <span className="font-mono text-[10px] text-[var(--text-faint)]">{chObj.channel}</span>
                      <span
                        className={[
                          'px-2 py-0.5 rounded-full text-[10px]',
                          chObj.enabled ? 'bg-emerald-500/15 text-emerald-300' : 'bg-white/10 text-[var(--text-faint)]',
                        ].join(' ')}
                      >
                        {chObj.enabled ? '启用中' : '已暂停'}
                      </span>
                      <span>·</span>
                      <span>{isAuto ? '⚡ 自动推送模式' : '人工审片模式'}</span>
                      {chObj.poll_interval_minutes ? (
                        <span className="text-[11px] text-[var(--text-faint)]">· 每 {chObj.poll_interval_minutes} 分钟轮询</span>
                      ) : null}
                    </div>
                    {isAdmin ? (
                      <div className="flex flex-wrap items-center gap-1.5">
                        <GlassCapsule
                          size="sm"
                          active={isAuto}
                          onClick={async () => {
                            const nextMode = isAuto ? 'manual_review' : 'auto_push';
                            await updatePoolChannel(chObj.channel, { dispatch_mode: nextMode });
                            pushToast(`「${chObj.name || chObj.channel}」已切换为${nextMode === 'auto_push' ? '自动推送' : '人工审片'}`, 'accent');
                            await refetchChannels();
                          }}
                        >
                          <Zap className="w-3 h-3" /> {isAuto ? '切回人工审片' : '开启自动推送'}
                        </GlassCapsule>
                        <GlassCapsule size="sm" active={policyOpen} onClick={() => setPolicyOpen((v) => !v)}>
                          <SlidersHorizontal className="w-3 h-3" /> 过滤与推送规则
                        </GlassCapsule>
                      </div>
                    ) : null}
                  </div>

                  {policyOpen && isAdmin ? (
                    <div className="px-4 py-3.5 border-t border-[var(--stroke)] bg-black/25 space-y-3">
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                        <div>
                          <label className="block text-[11px] text-[var(--text-faint)] mb-1">屏蔽关键词（逗号分隔）</label>
                          <input
                            value={policyBlocked}
                            onChange={(e) => setPolicyBlocked(e.target.value)}
                            placeholder="VR, 合集, BEST, 总集篇"
                            className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] text-[var(--text-faint)] mb-1">单次自动推送上限</label>
                          <input
                            type="number"
                            min={1}
                            max={200}
                            value={policyMaxPerRun}
                            onChange={(e) => setPolicyMaxPerRun(e.target.value)}
                            className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] text-[var(--text-faint)] mb-1">轮询间隔（分钟，0=不自动轮询）</label>
                          <input
                            type="number"
                            min={0}
                            max={10080}
                            value={policyInterval}
                            onChange={(e) => setPolicyInterval(e.target.value)}
                            className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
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
                            仅当嗅探到资源链接时才自动推送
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
                              pushToast(`子池「${chObj.name || chObj.channel}」规则已保存`, 'accent');
                              await refetchChannels();
                              setPolicyOpen(false);
                            } catch (err) {
                              pushToast(err instanceof Error ? err.message : '保存规则失败', 'danger');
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

          {/* 多选批量审片条（batch-decide + 可选插件联动） */}
          {selectedIds.length > 0 ? (
            <div className="px-4 py-2.5 rounded-2xl bg-[rgba(var(--accent-rgb),0.16)] border border-[rgba(var(--ink-rgb),0.45)] flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-white">已勾选 {selectedIds.length} 条订阅项</span>
              <div className="flex flex-wrap items-center gap-1.5">
                {poolPluginActions.length > 0 ? (
                  <select
                    value={batchActionSpec}
                    onChange={(e) => setBatchActionSpec(e.target.value)}
                    className="px-2.5 py-1.5 rounded-full bg-black/40 border border-white/15 text-white text-[11px]"
                    title="标为想看后顺带触发的扩展动作"
                  >
                    <option value="" className="bg-[#161215]">仅标想看（不触发插件）</option>
                    {poolPluginActions.map((a) => (
                      <option key={`${a.plugin_id}:${a.id}`} value={`${a.plugin_id}:${a.id}`} className="bg-[#161215]">
                        标想看 + {a.label}
                      </option>
                    ))}
                  </select>
                ) : null}
                <PrimaryCta size="sm" disabled={batchBusy} onClick={() => void handleBatchDecide('want')}>
                  批量标想看
                </PrimaryCta>
                <GlassCapsule size="sm" disabled={batchBusy} onClick={() => void handleBatchDecide('tombstone')}>
                  批量忽略入墓碑
                </GlassCapsule>
                <GlassCapsule size="sm" disabled={batchBusy} onClick={() => void handleBatchDecide('defer')}>
                  批量延后
                </GlassCapsule>
                <GlassCapsule size="sm" onClick={() => setSelectedIds([])}>
                  取消勾选
                </GlassCapsule>
              </div>
            </div>
          ) : null}

          {!poolLoading && poolItems.length === 0 ? (
            <EmptyGlassState
              icon={<Layers className="w-6 h-6" />}
              title="订阅池暂无待处理条目"
              desc="可使用油猴伴侣从 JavDB/JavBus 一键导入想看片单，或开启演员雷达自动发现新作"
              action={
                <PrimaryCta size="sm" onClick={() => setMode('radar')}>
                  前往演员发售雷达
                </PrimaryCta>
              }
            />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {poolItems.map((it) => {
                const links = sniffedMap[it.canonical_key] ?? it.links ?? [];
                return (
                  <div key={it.id} className="glass-card p-4 flex flex-col justify-between gap-3">
                    <div className="space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <input
                            type="checkbox"
                            checked={selectedIds.includes(it.id)}
                            onChange={() => toggleSelectPoolId(it.id)}
                            className="accent-[var(--accent)] cursor-pointer"
                            title="勾选参与批量审片"
                          />
                          <span className="px-2 py-0.5 rounded-full text-xs font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                            {it.number || it.canonical_key}
                          </span>
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/[0.07] text-[var(--text-dim)]">
                            {it.source_channel}
                          </span>
                        </div>
                        <span className="text-[11px] text-[var(--text-faint)]">
                          {STATE_LABELS[it.state] || it.state}
                        </span>
                      </div>

                      <div className="text-sm font-semibold text-white line-clamp-2">{it.title || it.number || it.canonical_key}</div>

                      {/* 命中低配库存时高亮可洗版升级对比条 */}
                      {it.upgrade_available ? (
                        <div className="p-2.5 rounded-xl bg-amber-500/15 border border-amber-400/35 text-[11px] text-amber-200 space-y-1">
                          <div className="font-semibold flex items-center gap-1">
                            <Sparkles className="w-3 h-3" /> 命中库存低配版本 · 建议洗版升级
                          </div>
                          {it.owned_marks?.length ? <MarkBadges marks={it.owned_marks} size="xs" /> : null}
                          {it.owned_summary ? <div className="text-[10px] opacity-85">{it.owned_summary}</div> : null}
                        </div>
                      ) : null}

                      {/* 磁力 / ED2K Top 3 */}
                      {links.length > 0 ? (
                        <div className="space-y-1 pt-1">
                          <div className="flex items-center justify-between text-[11px] text-[var(--ink)]">
                            <span>优选资源 Top {links.length}</span>
                            <button
                              type="button"
                              onClick={() => copyAllLinks(links)}
                              className="hover:underline cursor-pointer"
                            >
                              批量复制全部
                            </button>
                          </div>
                          {links.slice(0, 3).map((lk, idx) => (
                            <div key={idx} className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-black/35 text-[11px]">
                              <span className="truncate text-white/85">{lk.label || lk.kind || 'magnet'} {lk.size_text || ''}</span>
                              <button
                                type="button"
                                onClick={() => void copy(lk.uri, '已复制该条磁力/ED2K 链接')}
                                className="text-[var(--ink)] hover:underline shrink-0 cursor-pointer inline-flex items-center gap-0.5"
                              >
                                <ClipboardCopy className="w-3 h-3" /> 复制
                              </button>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-1.5 pt-2 border-t border-[var(--stroke)]">
                      <div className="flex gap-1.5">
                        <PrimaryCta size="sm" onClick={() => void handleDecision(it, 'wanted')}>
                          想看
                        </PrimaryCta>
                        <GlassCapsule size="sm" onClick={() => void handleDecision(it, 'ignored')}>
                          忽略
                        </GlassCapsule>
                      </div>
                      <GlassCapsule size="sm" disabled={!!sniffing} onClick={() => void handleSniff(it.canonical_key)}>
                        <Magnet className="w-3.5 h-3.5" /> {sniffing === it.canonical_key ? '嗅探中…' : '嗅探磁力'}
                      </GlassCapsule>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {/* Mode 2: 极速滑卡审片模式（键盘 Y / N / S） */}
      {mode === 'pool_swipe' ? (
        currentSwipe ? (
          <div className="max-w-xl mx-auto glass-card edge-light p-6 space-y-5 text-center">
            <div className="flex items-center justify-between text-xs text-[var(--text-dim)]">
              <span>极速滑卡审片 · 剩余 {swipeCandidates.length} 部</span>
              <span className="font-mono text-[var(--ink)]">快捷键：Y 想看 · N 墓碑 · S 跳过</span>
            </div>
            <div className="aspect-video rounded-2xl overflow-hidden bg-black/50 border border-[var(--stroke)] flex items-center justify-center">
              {currentSwipe.cover ? (
                <img src={transport.resolveMediaUrl(currentSwipe.cover)} alt={currentSwipe.number} className="w-full h-full object-cover" />
              ) : (
                <div className="text-3xl font-bold text-[var(--ink)] tracking-wider">{currentSwipe.number}</div>
              )}
            </div>
            <div className="space-y-1.5">
              <div className="text-xs font-bold text-[var(--ink)]">{currentSwipe.number} · {currentSwipe.source_channel}</div>
              <div className="text-lg font-bold text-white">{currentSwipe.title || currentSwipe.number}</div>
              {currentSwipe.upgrade_available ? (
                <div className="inline-flex items-center gap-1 px-3 py-1 rounded-full bg-amber-500/20 text-amber-200 text-xs">
                  <Sparkles className="w-3.5 h-3.5" /> 可洗版升级（库内已有低配版）
                </div>
              ) : null}
            </div>
            <div className="flex items-center justify-center gap-3 pt-2">
              <GlassCapsule size="lg" onClick={() => void handleDecision(currentSwipe, 'ignored')}>
                <ThumbsDown className="w-4 h-4 text-[var(--danger)]" /> N · 永久忽略
              </GlassCapsule>
              <GlassCapsule size="lg" onClick={() => void handleDecision(currentSwipe, 'skipped')}>
                S · 跳过
              </GlassCapsule>
              <PrimaryCta size="lg" onClick={() => void handleDecision(currentSwipe, 'wanted')}>
                <ThumbsUp className="w-4 h-4" /> Y · 加入想看
              </PrimaryCta>
            </div>
          </div>
        ) : (
          <EmptyGlassState icon={<CheckCircle2 className="w-6 h-6" />} title="所有待审卡片已处理完毕！" desc="订阅池清爽无积压" />
        )
      ) : null}

      {/* Mode 3: 永久墓碑台账 */}
      {mode === 'tombstones' ? (
        <div className="glass-card p-6 space-y-4">
          <SectionHeader title="永久墓碑台账" badge={`${tombstones.length} 条`} subtitle="曾忽略或退订的番号永久不反复打扰，随时可一键复活" />
          {tombstones.length === 0 ? (
            <EmptyGlassState title="墓碑台账为空" />
          ) : (
            <div className="space-y-2">
              {tombstones.map((t, i) => (
                <div key={String(t.canonical_key || i)} className="px-4 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between text-xs">
                  <div>
                    <span className="font-bold text-white">{String(t.canonical_key || t.number)}</span>
                    <span className="text-[var(--text-faint)] ml-2">{String(t.reason || '用户忽略')}</span>
                  </div>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      await restoreTombstone(String(t.canonical_key));
                      pushToast('已从墓碑复活该番号', 'accent');
                      await refetchTombstones();
                    }}
                  >
                    <RotateCcw className="w-3 h-3" /> 复活
                  </GlassCapsule>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : null}

      {mode === 'radar' && (
        <section className="space-y-4">
          {subscriptionError && <GlassCapsule onClick={() => void reloadSubscriptions()}>订阅读取失败，点击重试</GlassCapsule>}
          <div className="flex items-center gap-2.5 overflow-x-auto pb-1">
            <GlassCapsule active={!actorId} className="shrink-0" onClick={() => setActorId(0)}>
              全部追更 ({actors.size} 位演员)
            </GlassCapsule>
            {Array.from(actors.values()).map(({ name, follow: f, subscription }) => {
              const progressPct = f.total_count > 0 ? Math.min(100, Math.round(f.owned_count * 100 / f.total_count)) : 0;
              const active = actorId > 0 && actorId === f.actor_id;
              return (
                <div key={name} className={`group relative shrink-0 rounded-2xl border ${active ? 'border-[var(--accent)] bg-[var(--soft)]' : 'border-[var(--stroke)] bg-white/5 hover:border-[var(--stroke-hi)]'}`}>
                  <button className="flex items-center gap-2 p-2 pr-7 enabled:cursor-pointer" disabled={!f.actor_id}
                    title={subscription?.mode === 'full_backfill' ? '补齐历史' : '仅追新作'} aria-pressed={active}
                    onClick={() => setActorId(f.actor_id)}>
                    <span className="relative grid place-items-center rounded-full size-10 bg-black/25 text-sm">
                      {name.slice(0, 1)}
                      {f.avatar && <img src={transport.resolveMediaUrl(f.avatar)} loading="lazy" alt=""
                        className="absolute inset-0 size-full rounded-full object-cover object-top" onError={e => { e.currentTarget.hidden = true; }} />}
                      {f.last_status === 'error' && <span title={f.last_error}
                        className="absolute -top-0.5 -right-0.5 size-4 rounded-full text-xs bg-red-500 text-white font-bold">!</span>}
                    </span>
                    <span className="space-y-1.5 min-w-32">
                      <span className="flex justify-between gap-2 items-center">
                        <strong className="text-sm truncate max-w-36">{name}</strong>
                        <span className="text-xs tabular-nums text-[var(--ink)]">{f.owned_count}/{f.total_count}</span>
                      </span>
                      <span className="block rounded-full h-1 overflow-hidden bg-white/10">
                        <span className="block h-full rounded-full bg-[var(--accent)] transition-[width]" style={{ width: `${progressPct}%` }} />
                      </span>
                    </span>
                  </button>
                  <button aria-label={`取消追更 ${name}`} title="取消追更" disabled={saving || transport.isDemoMode()}
                    className="absolute top-1 right-1 grid place-items-center size-5 bg-black/40 rounded-full cursor-pointer hover:bg-rose-500/50 md:opacity-0 group-hover:opacity-100 focus:opacity-100"
                    onClick={() => void cancelFollow(name, subscription, f.actor_id)}><X className="size-3" /></button>
                </div>
              );
            })}
          </div>
          {!!otherSubscriptions.length && <div className="flex flex-wrap gap-2">
            {otherSubscriptions.map(sub => (
              <span key={sub.id} className="flex items-center gap-2 rounded-full bg-white/5 pl-3 pr-1 py-1 text-xs text-[var(--text-dim)]">
                {kindLabels[sub.kind]} · {sub.target_value} · {sub.mode === 'new_only' ? '仅追新作' : '补齐历史'}
                <button disabled={saving || transport.isDemoMode()} aria-label={`取消追更 ${sub.target_value}`}
                  className="rounded-full hover:bg-rose-400/25 p-1 cursor-pointer" onClick={() => void cancelFollow(sub.target_value, sub)}>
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
              <button aria-expanded={showNoise} className="w-full py-2 text-sm text-[var(--text-dim)] hover:text-white cursor-pointer"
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
                  {links.length > 0 ? <button className="text-[var(--ink)] cursor-pointer" onClick={() => copyAllLinks(links)}>
                    优选资源 Top {links.length} · 复制全部
                  </button> : '暂无可用磁力或 ED2K 链接'}
                  {links.map((link, i) => (
                    <div key={i} className="flex gap-2 items-center rounded-xl bg-white/5 p-2">
                      <span className="truncate flex-1" title={link.uri}>{i + 1}. {link.label || link.uri}</span>
                      <span>{link.size_text}</span>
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
