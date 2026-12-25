import { ScrapeHealth } from '@/components/FieldRefresh';
import { R18OfflinePanel } from './R18OfflinePanel';
import { SiteRepairLink } from '@/components/SiteRepairLink';
import React, { useEffect, useState } from 'react';
import { transport } from '@/adapters/transport';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Archive,
  CheckCircle2,
  ChevronDown,
  ClipboardCopy,
  Cloud,
  ExternalLink,
  EyeOff,
  FolderOpen,
  FolderSync,
  Globe,
  HardDrive,
  Inbox,
  Loader2,
  RefreshCw,
  RotateCcw,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  Webhook,
  Zap,
} from 'lucide-react';
import {
  autoDiscoverAffixRules,
  batchTriageAction,
  createAffixRule,
  deleteAffixRule,
  fetchAffixRules,
  fetchIngestPipelineConfig,
  fetchIngestPipelineStatus,
  fetchProxies,
  fetchScraperMirrors,
  fetchScraperSourcesHealth,
  fetchTriageClusters,
  fixTriageItem,
  notifyLibrarySubpath,
  resetScraperSource,
  resolveTriageCluster,
  retryIngestPipelineJobs,
  rollbackScraperRules,
  runManualScrape,
  saveProxies,
  speedTestScraperMirrors,
  testProxyChannel,
  updateIngestPipelineConfig,
  updateLibraryHotDirs,
  updateScraperFieldPriority,
  updateScraperMirrors,
  updateScraperSourceConfig,
  enableNewScraperSources,
  type AveraLibrary,
  type TriageBatchAction,
  type TriageInboxItem,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { AdvancedFold } from '@/components/admin/ScraperQualityOrganizerPanels';

interface SourceMetaEntry {
  last_ok_at?: string;
  pending_opt_in?: boolean;
  source_id: string;
  label: string;
  category?: string;
  tier: number;
  channel: string;
  enabled: boolean;
  domains: string[];
  state: string;
  consecutive_failures: number;
  cooldown_remaining_sec: number;
  last_error: string;
  suspect_changed?: boolean;
  is_plugin?: boolean;
}

interface RecentPipelineJob {
  canonical_key: string;
  library_key: string;
  library_name?: string;
  item_id?: number;
  file_path?: string;
  stage: number;
  state: string;
  outcome?: string;
  scrape_error?: string;
  error_group?: string;
  same_error_count?: number;
  has_nfo?: boolean;
  updated_at?: string;
  stage_results?: Record<string, Record<string, unknown>>;
}

type LibraryMonitorEntry = Pick<AveraLibrary,
  'library_key' | 'name' | 'provider' | 'is_cloud_mount' | 'auto_scan_interval_sec' | 'last_scan_at'
  | 'monitor_status' | 'last_error' | 'fix_hint' | 'last_check_at' | 'cloud_watch_interval_sec'
  | 'monitor_mode' | 'indexed_dirs' | 'hot_dirs' | 'pinned_hot_dirs' | 'coverage_pct' | 'throttled'> & {
  unreadable_paths?: string[];
};

function CloudWatch({ lib }: { lib: LibraryMonitorEntry }) {
  const { pushToast } = useApp();
  const qc = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null);
  const pins = lib.pinned_hot_dirs ?? [];
  const save = useMutation({
    mutationFn: () => {
      const dirs = [...new Set((draft ?? '').split(/[,，]/).map(s => s.trim().replaceAll('\\', '/')).filter(Boolean))];
      if (dirs.length > 5) throw new Error('最多可设置 5 个重点目录，请减少后重试');
      if (dirs.some(dir => /^(?:\/|[a-z]:)/i.test(dir) || dir.split('/').some(part => part === '..' || part === '.'))) {
        throw new Error('请填写媒体库内的相对子目录，例如 2026/12, 新片');
      }
      return updateLibraryHotDirs(lib.library_key, dirs);
    },
    onSuccess: async () => {
      await Promise.all(['v1-ingest-pipeline-status', 'v1-libs'].map(key => qc.invalidateQueries({ queryKey: [key] })));
      setDraft(null);
      pushToast('重点目录已更新', 'accent');
    },
  });
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-[var(--text-dim)]">
        {lib.indexed_dirs != null || lib.hot_dirs != null || lib.coverage_pct != null
          ? <span className="tabular-nums">已索引 {lib.indexed_dirs ?? '—'} 个子目录{lib.hot_dirs ? ` · 近期活跃 ${lib.hot_dirs} 个` : ''}</span>
          : <span>等待首次自动巡检</span>}
        {lib.throttled && <span className="rounded-full px-2 py-1 bg-amber-400/10 text-amber-300">已自动放慢频率防限制</span>}
        <GlassCapsule size="sm" active={draft !== null} aria-expanded={draft !== null} disabled={save.isPending}
          onClick={() => {
            save.reset();
            setDraft(draft === null ? pins.join(', ') : null);
          }}>重点目录{pins.length > 0 ? ` · ${pins.length}` : ''}</GlassCapsule>
      </div>
      {draft !== null && <form onSubmit={e => { e.preventDefault(); if (!save.isPending) save.mutate(); }}>
        <div className="flex items-center gap-2">
          <input autoFocus className="flex-1 min-w-0 rounded-xl px-3 py-2 bg-white/5 border border-[var(--stroke)]"
            aria-label={`${lib.name} 重点目录`} placeholder="2026/12, 新片" value={draft} disabled={save.isPending}
            onChange={e => { setDraft(e.target.value); save.reset(); }} />
          <PrimaryCta type="submit" size="sm" disabled={save.isPending}>{save.isPending ? '保存中…' : '保存'}</PrimaryCta>
        </div>
        <p className="mt-1.5 text-[var(--text-faint)]">最多 5 个相对路径，用逗号分隔。留空取消全部重点目录，其他目录仍会定时巡检。</p>
        {save.isError && <p role="alert" className="mt-1 text-rose-300">
          {/[\u4e00-\u9fff]/.test(save.error.message) ? save.error.message : '重点目录未保存，请检查管理员权限和服务版本后重试'}
        </p>}
      </form>}
    </div>
  );
}

function TrailerPlaybackSwitch() {
  const { pushToast } = useApp();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ['v1-settings-trailers'],
    queryFn: () => transport.request<{ enabled?: boolean }>('/api/v1/settings/trailers'),
  });
  const save = useMutation({
    mutationFn: (enabled: boolean) =>
      transport.request<{ enabled?: boolean }>('/api/v1/settings/trailers', {
        method: 'PUT',
        body: JSON.stringify({ enabled }),
      }),
    onSuccess: async (res) => {
      const on = Boolean(res?.enabled);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['v1-settings-trailers'] }),
        qc.invalidateQueries({ queryKey: ['capabilities'] }),
        qc.invalidateQueries({ queryKey: ['item'] }),
      ]);
      pushToast(on ? '已开启详情页预告片试播（已刮削到预告片的影片会直接显示）' : '已隐藏详情页预告片试播', 'accent');
    },
    onError: () => pushToast('切换预告片试播状态失败，请重试', 'danger'),
  });
  const enabled = Boolean(q.data?.enabled);
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--stroke)] bg-white/[0.025] px-3.5 py-2.5">
      <div className="min-w-0">
        <div className="text-xs font-medium text-white/95">详情页预告片在线试播</div>
        <div className="text-[11px] text-[var(--text-dim)] mt-0.5">
          刮削时会自动收集预告片地址；开启后影片详情页将显示可直接播放的预告片（默认隐藏）
        </div>
      </div>
      <GlassCapsule
        size="sm"
        active={enabled}
        disabled={q.isLoading || save.isPending}
        onClick={() => save.mutate(!enabled)}
      >
        {save.isPending ? '保存中…' : enabled ? '已开启' : '未开启 · 点击启用'}
      </GlassCapsule>
    </div>
  );
}

function sourceHumanState(src: SourceMetaEntry): {
  kind: 'healthy' | 'fallback' | 'changed';
  text: string;
  dot: string;
  textCls: string;
} {
  const isOk = src.state === 'healthy' || src.state === 'closed' || src.state === 'ok';
  if (isOk && !src.suspect_changed) {
    return { kind: 'healthy', text: src.last_ok_at ? '上次成功' : '尚未验证', dot: 'bg-emerald-400', textCls: 'text-emerald-300' };
  }
  const suspectChanged = Boolean(src.suspect_changed) || /改版|换了网址/.test(src.last_error || '');
  if (suspectChanged) {
    return { kind: 'changed', text: '可能换了网址或页面改版', dot: 'bg-rose-400', textCls: 'text-rose-300' };
  }
  return {
    kind: 'fallback',
    text: '上次连接未完成',
    dot: 'bg-amber-400',
    textCls: 'text-amber-300',
  };
}

const OUTCOME_BADGE: Record<string, { label: string; cls: string }> = {
  scraped: { label: '刮削完成', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-400/30' },
  done: { label: '已处理', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-400/30' },
  triage: { label: '未命中 · 待确认', cls: 'bg-amber-500/15 text-amber-200 border-amber-400/35' },
  non_standard: { label: '私藏非标', cls: 'bg-sky-500/15 text-sky-200 border-sky-400/30' },
  failed: { label: '处理失败', cls: 'bg-rose-500/15 text-rose-300 border-rose-400/35' },
  running: { label: '处理中…', cls: 'bg-[rgba(var(--accent-rgb),0.22)] text-[var(--ink)] border-[var(--ink)]' },
  pending: { label: '排队等待', cls: 'bg-white/10 text-[var(--text-dim)] border-white/15' },
  deferred_night: { label: '已排入夜间空闲处理', cls: 'bg-indigo-500/15 text-indigo-200 border-indigo-400/30' },
};

const FIELD_LABELS: Record<string, string> = {
  title: '影片标题',
  plot: '剧情简介',
  actors: '主演名单',
  poster_url: '竖版海报',
  fanart_url: '横版封面',
  extrafanart: '预览剧照',
  tags: '影片标签',
  studio: '制作片商',
};

const MIRROR_LABELS: Record<string, string> = {
  javbus: 'JavBus 镜像池',
  javdb: 'JavDB 镜像池',
  airav: 'AirAV 镜像池',
  fc2hub: 'FC2Hub 镜像池',
  avsubtitles: '字幕源镜像',
  gfriends: 'Gfriends 演员头像库',
};

const SOURCE_SHORT_NAMES: Record<string, string> = {
  airav: 'AirAV',
  javdb: 'JavDB',
  javbus: 'JavBus',
  fanza: 'FANZA / DMM',
  avbase: 'AVBase',
  r18dev: 'R18.dev',
  jav321: 'Jav321',
  javtrailers: 'JavTrailers',
  javdatabase: 'JavDatabase',
  mgstage: 'MGStage',
  giga: 'GIGA 官网',
  fc2_market: 'FC2 Market',
  fc2ppvdb: 'FC2PPVDB',
  fc2hub: 'FC2Hub',
  '1pondo': '一本道',
  '10musume': '天然むすめ',
  pacopacomama: 'Pacopacomama',
  muramura: 'Muramura',
  caribbeancom: '加勒比',
  tokyo_hot: '东热',
  heyzo: 'Heyzo',
  bangumi: 'Bangumi',
  dlsite: 'DLsite',
  tpdb: 'ThePornDB',
  metatube: 'MetaTube',
};

const FIELD_PRIORITY_PRESETS: Array<{
  id: string;
  label: string;
  desc: string;
  patch: Record<string, string[]>;
}> = [
  {
    id: 'zh_first',
    label: '中文标题与剧情优先（推荐）',
    desc: 'AirAV 与 JavDB 优先取中文标题/剧情，FANZA/AVBase 补高清原图与剧照',
    patch: {
      title: ['airav', 'javdb', 'javbus', 'fanza', 'avbase', 'jav321', 'fc2_market', 'fc2hub', 'fc2ppvdb', '1pondo', 'caribbeancom', 'bangumi', 'dlsite', 'tpdb'],
      plot: ['airav', 'javdb', 'fanza', 'avbase', 'jav321', '1pondo', 'caribbeancom', 'bangumi', 'dlsite', 'tpdb'],
      actors: ['fanza', 'avbase', 'javbus', 'javdb', 'airav', 'javdatabase', '1pondo', 'caribbeancom'],
      poster_url: ['fanza', 'javdb', 'javbus', 'avbase', 'airav', '1pondo', 'caribbeancom', 'bangumi', 'dlsite', 'tpdb'],
      fanart_url: ['fanza', 'javbus', 'avbase', 'javdb', 'airav', '1pondo', 'caribbeancom', 'bangumi', 'dlsite', 'tpdb'],
      extrafanart: ['giga', 'fanza', 'avbase', 'javbus', 'javdb', 'jav321', '1pondo', 'caribbeancom'],
      tags: ['javdb', 'airav', 'javbus', 'fanza', 'avbase', 'giga', '1pondo', 'caribbeancom', 'bangumi', 'dlsite'],
      studio: ['fanza', 'avbase', 'javbus', 'javdb', 'giga', 'jav321', '1pondo', 'caribbeancom'],
    },
  },
  {
    id: 'official_hd',
    label: '官方原图与首发优先',
    desc: 'FANZA / DMM 与 AVBase 优先，适合挂日区代理追求最高清剧照与准确片长',
    patch: {
      title: ['fanza', 'avbase', 'javdb', 'airav', 'javbus', 'jav321', 'fc2_market', 'fc2hub'],
      plot: ['fanza', 'avbase', 'airav', 'javdb', 'jav321'],
      actors: ['fanza', 'avbase', 'javdatabase', 'javbus', 'javdb'],
      poster_url: ['fanza', 'avbase', 'javbus', 'javdb', 'airav', '1pondo', 'caribbeancom'],
      fanart_url: ['fanza', 'avbase', 'javbus', 'javdb', '1pondo', 'caribbeancom'],
      extrafanart: ['giga', 'fanza', 'avbase', 'javbus', 'javdb', 'jav321'],
      tags: ['fanza', 'avbase', 'javdb', 'javbus', 'giga', 'airav'],
      studio: ['fanza', 'avbase', 'javbus', 'javdb', 'giga'],
    },
  },
  {
    id: 'indie_uncensored',
    label: '素人与无码优先',
    desc: 'MGStage、无码官网与 FC2 三源优先命中',
    patch: {
      title: ['mgstage', 'jav321', '1pondo', 'caribbeancom', 'heyzo', 'fc2_market', 'fc2hub', 'fc2ppvdb', 'airav', 'javdb', 'javbus'],
      plot: ['mgstage', 'jav321', '1pondo', 'caribbeancom', 'airav', 'javdb', 'fanza'],
      actors: ['mgstage', '1pondo', 'caribbeancom', 'heyzo', 'javbus', 'javdb', 'fanza'],
      poster_url: ['mgstage', '1pondo', 'caribbeancom', 'heyzo', 'fc2_market', 'fc2hub', 'javdb', 'javbus', 'fanza'],
      fanart_url: ['mgstage', '1pondo', 'caribbeancom', 'heyzo', 'fc2_market', 'fc2hub', 'javbus', 'fanza'],
      extrafanart: ['mgstage', '1pondo', 'caribbeancom', 'giga', 'fanza', 'javbus', 'jav321'],
      tags: ['mgstage', 'javdb', 'javbus', '1pondo', 'caribbeancom', 'fc2_market', 'fc2hub'],
      studio: ['mgstage', '1pondo', 'caribbeancom', 'fc2_market', 'fc2hub', 'javbus', 'fanza'],
    },
  },
];

const SOURCE_CATEGORY_META: Array<{ key: string; label: string; defaultOpen?: boolean }> = [
  { key: 'main', label: '综合主力', defaultOpen: true },
  { key: 'studio', label: '片商与素人官网' },
  { key: 'uncensored', label: '无码官方' },
  { key: 'fc2', label: 'FC2 专区' },
  { key: 'anime_western', label: '里番 / 同人 / 欧美', defaultOpen: true },
  { key: 'plugin', label: '外挂插件' },
];

const UNCENSORED_IDS = new Set(['1pondo', '10musume', 'pacopacomama', 'muramura', 'caribbeancom', 'tokyo_hot', 'heyzo']);
const ANIME_WESTERN_IDS = new Set(['bangumi', 'dlsite', 'tpdb']);
const STUDIO_IDS = new Set(['giga', 'mgstage']);

function categoryOfSource(s: SourceMetaEntry): string {
  if (s.category && SOURCE_CATEGORY_META.some((m) => m.key === s.category)) return s.category;
  if (s.is_plugin || s.source_id === 'metatube') return 'plugin';
  if (s.source_id.startsWith('fc2')) return 'fc2';
  if (ANIME_WESTERN_IDS.has(s.source_id)) return 'anime_western';
  if (UNCENSORED_IDS.has(s.source_id)) return 'uncensored';
  if (s.source_id.startsWith('official_') || STUDIO_IDS.has(s.source_id)) return 'studio';
  return 'main';
}

function cleanSourceLabel(s: SourceMetaEntry): string {
  return s.label
    .replace(/Tier\s*\d+\s*/gi, '')
    .replace(/结构化JSON\s*·\s*易触发CF盾[，,\s]*/gi, '结构化备源，')
    .replace(/·站点独立出口/g, '')
    .replace(/（\s*）/g, '')
    .trim();
}

function fmtShortTime(iso: string): string {
  if (!iso) return '尚未扫描';
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso.slice(0, 16);
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso.slice(0, 16);
  }
}

const scraperTabs = ['timeline', 'triage', 'sources', 'mirrors', 'automation', 'fields'] as const;
const triageReasons = ['全部', '未识别番号', '线上未收录'] as const;
const inboxPageSize = 50;
type TriageReason = typeof triageReasons[number];
type RowAction = 'fix' | 'non_standard' | 'ignore';
type RowStatus = { state: 'loading' | 'ok' | 'error'; msg?: string; action?: RowAction };

function inboxRow(item: TriageInboxItem) {
  const path = item.file_path.split(/[\\/]/);
  const filename = item.file_name || path.at(-1) || '未命名文件';
  const folder = item.folder_name || path.at(-2);
  // 数据源临时不可用时，不能断言该番号未收录。
  const reason = item.reason_code === 'SOURCES_BLOCKED' ? '数据源受限'
    : item.reason_code === 'NO_NUMBER_EXTRACTED' ? '未识别番号'
    : item.reason_code === 'ALL_SOURCES_MISS' || item.extracted_number || item.guessed_number ? '线上未收录'
    : '未识别番号';
  return { item, filename, folder, reason };
}


export const ScraperCenterPanel: React.FC<{
  libs: AveraLibrary[];
  inboxItems: TriageInboxItem[];
  refetchInbox: () => Promise<unknown>;
  inboxLoading: boolean;
  inboxFailed: boolean;
}> = ({ libs, inboxItems, refetchInbox, inboxLoading, inboxFailed }) => {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { pushToast, authUser } = useApp();
  const scrapeHealthScope = authUser && authUser.role === 'admin' ? `${String(('id' in authUser ? authUser.id : undefined) ?? ('user_id' in authUser ? authUser.user_id : undefined) ?? '')}:${authUser.username ?? ''}:${authUser.role}` : '';

  const [params, setParams] = useSearchParams();
  const activeTab = scraperTabs.find((key) => key === params.get('sub')) ??
    (params.get('tab') === 'triage' ? 'triage' : 'timeline');
  const isAdvancedTab = activeTab === 'mirrors' || activeTab === 'automation' || activeTab === 'fields';
  const [advancedSub, setAdvancedSub] = useState<'mirrors' | 'automation' | 'fields'>(
    isAdvancedTab ? activeTab : 'mirrors',
  );
  useEffect(() => {
    if (activeTab === 'mirrors' || activeTab === 'automation' || activeTab === 'fields') {
      setAdvancedSub(activeTab);
    }
  }, [activeTab]);
  const setActiveTab = (key: typeof scraperTabs[number]) => {
    const next = new URLSearchParams(params);
    next.set('tab', 'scraper');
    next.set('sub', key);
    setParams(next);
  };

  const [timelineFilter, setTimelineFilter] = useState<'all' | 'failed'>('all');
  const [showAllMonitors, setShowAllMonitors] = useState(false);
  const [batchRetrying, setBatchRetrying] = useState(false);
  const [editingDomainId, setEditingDomainId] = useState<string | null>(null);
  const [filter, setFilter] = useState('全部');
  const [search, setSearch] = useState('');
  const [focus, setFocus] = useState('');
  const [togglingSourceId, setTogglingSourceId] = useState<string | null>(null);
  const [applyingPresetId, setApplyingPresetId] = useState<string | null>(null);
  const [domainDraft, setDomainDraft] = useState('');
  const [savingDomainId, setSavingDomainId] = useState<string | null>(null);
  const [jobRowFeedback, setJobRowFeedback] = useState<
    Record<string, { busy?: boolean; kind?: 'retry' | 'rescrape'; ok?: boolean; msg?: string }>
  >({});

  const { data: pipeStatus, refetch: refetchPipe } = useQuery({
    queryKey: ['v1-ingest-pipeline-status', timelineFilter],
    queryFn: () => fetchIngestPipelineStatus(60, timelineFilter === 'failed' ? 'failed' : ''),
    refetchInterval: (q) => {
      const qq = (q.state.data?.queue || {}) as Record<string, number>;
      return Number(qq.pending || 0) > 0 || Number(qq.running || 0) > 0 ? 2000 : 10000;
    },
  });
  const { data: healthData, refetch: refetchHealth, isError: sourceError } = useQuery({
    queryKey: ['v1-scraper-health', scrapeHealthScope],
    queryFn: fetchScraperSourcesHealth,
    enabled: activeTab === 'sources' || activeTab === 'fields' || advancedSub === 'fields',
  });
  const { data: mirrorsData, refetch: refetchMirrors } = useQuery({
    queryKey: ['v1-scraper-mirrors'],
    queryFn: fetchScraperMirrors,
    enabled: activeTab === 'mirrors' || advancedSub === 'mirrors',
  });
  const { data: proxiesData, refetch: refetchProxies } = useQuery({
    queryKey: ['v1-proxies'],
    queryFn: fetchProxies,
    enabled: activeTab === 'mirrors' || advancedSub === 'mirrors',
  });
  const { data: pipeCfg, refetch: refetchPipeCfg } = useQuery({
    queryKey: ['v1-ingest-pipeline-cfg'],
    queryFn: fetchIngestPipelineConfig,
    enabled: activeTab === 'automation' || activeTab === 'timeline' || advancedSub === 'automation',
  });
  const { data: affixes = [], refetch: refetchAffix } = useQuery({
    queryKey: ['v1-affixes'],
    queryFn: fetchAffixRules,
    enabled: activeTab === 'fields' || advancedSub === 'fields',
  });
  const { data: clusterRes, refetch: refetchClusters } = useQuery({
    queryKey: ['v1-triage-clusters'],
    queryFn: fetchTriageClusters,
    enabled: activeTab === 'triage' && inboxItems.length > 0,
  });

  // 试刮状态
  const [manualNum, setManualNum] = useState('');
  const [scrapeBusy, setScrapeBusy] = useState(false);
  const [scrapePreview, setScrapePreview] = useState<{
    ok: boolean;
    number: string;
    title?: string;
    studio?: string;
    release_date?: string;
    actors?: string[];
    source_hits?: string[];
    source_errors?: Record<string, string>;
    error?: string;
  } | null>(null);

  // 批量待确认状态
  const [selectedTriageIds, setSelectedTriageIds] = useState<number[]>([]);
  const [batchAction, setBatchAction] = useState<TriageBatchAction | 'cluster' | null>(null);
  const [fixDrafts, setFixDrafts] = useState<Record<number, string>>({});
  const [rowStatus, setRowStatus] = useState<Record<number, RowStatus>>({});
  const [inboxSearch, setInboxSearch] = useState('');
  const [reasonFilter, setReasonFilter] = useState<TriageReason>('全部');
  const [inboxPage, setInboxPage] = useState(0);

  // 高级配置草稿状态
  const [mirrorDrafts, setMirrorDrafts] = useState<Record<string, string>>({});
  const [speedResult, setSpeedResult] = useState<Record<string, unknown> | null>(null);
  const [mirrorBusy, setMirrorBusy] = useState(false);
  const [scraperProxy, setScraperProxy] = useState('');
  const [proxyTestMsg, setProxyTestMsg] = useState('');
  const [webhookLibKey, setWebhookLibKey] = useState('');
  const [notifySubpath, setNotifySubpath] = useState('');
  const [checkingKey, setCheckingKey] = useState('');
  const [fieldDrafts, setFieldDrafts] = useState<Record<string, string>>({});
  const [newAffix, setNewAffix] = useState('');
  const [newAffixKind, setNewAffixKind] = useState<'prefix' | 'suffix' | 'contains'>('prefix');
  const [affixDiscovering, setAffixDiscovering] = useState(false);

  useEffect(() => {
    if (libs.length && !libs.some(l => l.library_key === webhookLibKey)) {
      const cloudFirst = libs.find((l) => l.is_cloud_mount) || libs[0];
      setWebhookLibKey(cloudFirst.library_key);
    }
  }, [libs, webhookLibKey]);

  useEffect(() => {
    if (proxiesData) setScraperProxy(proxiesData.scraper_proxy || '');
  }, [proxiesData]);

  useEffect(() => {
    if (mirrorsData?.pools) {
      const next: Record<string, string> = {};
      for (const [k, urls] of Object.entries(mirrorsData.pools)) {
        next[k] = (urls || []).join('\n');
      }
      setMirrorDrafts(next);
    }
  }, [mirrorsData]);

  useEffect(() => {
    const fp = (healthData?.field_priority || {}) as Record<string, string[]>;
    if (Object.keys(fp).length > 0) {
      const next: Record<string, string> = {};
      for (const k of Object.keys(FIELD_LABELS)) {
        if (Array.isArray(fp[k])) next[k] = fp[k].join(', ');
      }
      setFieldDrafts(next);
    }
  }, [healthData]);

  const queue = ((pipeStatus?.queue || {}) as Record<string, number>);
  const today = ((pipeStatus?.today || {}) as Record<string, number>);
  const recentJobs = (Array.isArray(pipeStatus?.recent_jobs) ? pipeStatus.recent_jobs : []) as RecentPipelineJob[];
  const libMonitors = (Array.isArray(pipeStatus?.library_monitors) ? pipeStatus.library_monitors : []) as LibraryMonitorEntry[];
  const sourcesMeta: SourceMetaEntry[] = Array.isArray(healthData?.sources_meta) ? [...healthData.sources_meta] : [];
  sourcesMeta.sort((a, b) => Number(b.enabled) - Number(a.enabled) || a.tier - b.tier);
  const needsAction = (s: SourceMetaEntry) => s.enabled && sourceHumanState(s).kind === 'changed';
  const available = sourcesMeta.filter(s => s.enabled);
  const pendingSources = sourcesMeta.filter(s => s.pending_opt_in && !s.enabled);
  const [enabling, setEnabling] = React.useState(false);
  const [enableError, setEnableError] = React.useState(false);
  async function enableNew() {
    setEnabling(true);
    setEnableError(false);
    try {
      const res = await enableNewScraperSources();
      await refetchHealth();
      pushToast(`已启用 ${res.enabled.length} 个新来源`, 'accent');
    } catch {
      setEnableError(true);
    } finally {
      setEnabling(false);
    }
  }
  const attention = sourcesMeta.filter(needsAction);
  const covered = (healthData?.radar_coverage ?? []) as {site:string; actors:number; latest_date:string}[];
  const list = sourcesMeta.filter(s => (filter === '全部' || (filter === '使用中' && s.enabled)
    || (filter === '新增' && s.pending_opt_in && !s.enabled) || (filter === '已停用' && !s.enabled) || (filter === '需处理' && needsAction(s)))
    && [cleanSourceLabel(s), s.source_id, categoryOfSource(s), ...s.domains].join(' ').toLowerCase().includes(search.trim().toLowerCase()));
  const clusters = clusterRes?.clusters || [];

  const runningN = Number(queue.running || 0);
  const pendingN = Number(queue.pending || 0);
  const failedN = Number(queue.failed || 0);

  const matchedInbox = React.useMemo(() => {
    const keyword = inboxSearch.trim().toLowerCase();
    return inboxItems.map(inboxRow).filter(({ item, filename, folder, reason }) =>
      (reasonFilter === '全部' || reason === reasonFilter) &&
      (!keyword || [filename, folder, item.file_path].some((s) => s?.toLowerCase().includes(keyword)))
    );
  }, [inboxItems, inboxSearch, reasonFilter]);
  const pageCount = Math.ceil(matchedInbox.length / inboxPageSize);
  const pageIndex = Math.min(inboxPage, Math.max(0, pageCount - 1));
  const visibleInbox = matchedInbox.slice(pageIndex * inboxPageSize, (pageIndex + 1) * inboxPageSize);
  const visibleIds = visibleInbox.map(({ item }) => item.id);
  const selectedIds = visibleIds.filter((id) => selectedTriageIds.includes(id));
  const allVisSelected = visibleIds.length > 0 && selectedIds.length === visibleIds.length;
  const triageBusy = batchAction !== null || Object.values(rowStatus).some((row) => row.state === 'loading');

  const changeInboxPage = (index: number) => {
    setInboxPage(index);
    setSelectedTriageIds([]);
  };
  const refreshTriage = () => Promise.all([
    refetchInbox(), refetchClusters(), refetchPipe(),
    ...['home', 'browse', 'item', 'task-logs'].map(key => queryClient.invalidateQueries({ queryKey: [key] })),
  ]);

  const runBatchTriage = async (action: TriageBatchAction) => {
    if (triageBusy || (action !== 'purge_sidecars' && !selectedIds.length)) return;
    setBatchAction(action);
    try {
      const res = await batchTriageAction(action === 'purge_sidecars' ? [] : selectedIds, action);
      if (!res.ok) throw new Error(res.error || res.reason_human || '批量处理失败');
      const failed = res.failed ?? 0;
      const succeeded = res.succeeded ?? (res.processed - failed);
      if (action === 'purge_sidecars') {
        pushToast(`已清理 ${res.processed} 条误扫花絮`, 'accent');
      } else if (action === 'retry') {
        pushToast(`成功 ${succeeded} 条，仍未命中 ${failed} 条`, failed ? 'info' : 'accent');
      } else {
        const label = action === 'ignore' ? '已忽略' : '已标为私藏';
        pushToast(`${label} ${succeeded} 条${failed ? `，失败 ${failed} 条` : ''}`, failed ? 'danger' : 'accent');
      }
      setSelectedTriageIds([]);
      await refreshTriage();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '批量处理失败', 'danger');
    } finally {
      setBatchAction(null);
    }
  };

  const runRowAction = async (id: number, action: RowAction, num = '') => {
    if (batchAction || rowStatus[id]?.state === 'loading' || (action === 'fix' && !num)) return;
    const update = (status: RowStatus) => setRowStatus((prev) => ({ ...prev, [id]: status }));
    update({ state: 'loading', action });
    try {
      let msg: string;
      if (action === 'fix') {
        const res = await fixTriageItem(id, num, true);
        if (!res.ok) {
          throw new Error(res.error || res.reason_human || res.scrape_result?.reason_human ||
            res.scrape_result?.error || '所有数据源均未命中该番号');
        }
        msg = `已识别为 ${num} 并入库`;
      } else {
        const res = await batchTriageAction([id], action);
        if (!res.ok || res.failed || (res.succeeded ?? res.processed) === 0) {
          throw new Error(res.error || res.reason_human || res.errors?.[0] || '处理失败，请刷新后重试');
        }
        msg = action === 'ignore' ? '已忽略' : '已标为私藏';
      }
      update({ state: 'ok', msg });
      pushToast(msg, 'accent');
      setSelectedTriageIds((prev) => prev.filter((key) => key !== id));
      await refreshTriage();
    } catch (e) {
      const msg = e instanceof Error && e.message ? e.message : action === 'fix' ? '所有数据源均未命中该番号' : '处理失败，请重试';
      update({ state: 'error', msg });
      pushToast(msg, 'danger');
    }
  };

  const handleJobRetry = async (canonicalKey: string) => {
    setJobRowFeedback((prev) => ({ ...prev, [canonicalKey]: { busy: true, kind: 'retry', msg: '正在重新排队…' } }));
    try {
      const res = await retryIngestPipelineJobs({ canonical_keys: [canonicalKey], reset_stage: false });
      const msg = res.retried > 0 ? '已重新排队，后台处理中' : '当前无需重试';
      setJobRowFeedback((prev) => ({ ...prev, [canonicalKey]: { busy: false, kind: 'retry', ok: true, msg } }));
      pushToast(`${canonicalKey} ${msg}`, 'accent');
      await refetchPipe();
    } catch (e) {
      const msg = e instanceof Error ? e.message : '重试失败';
      setJobRowFeedback((prev) => ({ ...prev, [canonicalKey]: { busy: false, kind: 'retry', ok: false, msg } }));
      pushToast(`${canonicalKey} 重试失败：${msg}`, 'danger');
    }
  };

  const handleBatchRetryFailed = async (errorGroup = '') => {
    if (batchRetrying) return;
    setBatchRetrying(true);
    try {
      const res = await retryIngestPipelineJobs({ state: 'failed', error_group: errorGroup, reset_stage: false });
      if (res.retried > 0) {
        pushToast(
          errorGroup
            ? `已批量重排 ${res.retried} 部同类失败影片（${errorGroup}），正在自动处理`
            : `已批量重排全部 ${res.retried} 部失败影片，正在自动处理`,
          'accent',
        );
      } else {
        pushToast('当前没有可重试的失败任务', 'info');
      }
      await refetchPipe();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '批量重试失败', 'danger');
    } finally {
      setBatchRetrying(false);
    }
  };

  const handleRowRescrape = async (job: RecentPipelineJob) => {
    const ck = job.canonical_key;
    setJobRowFeedback((prev) => ({ ...prev, [ck]: { busy: true, kind: 'rescrape', msg: '正在重新刮削…' } }));
    try {
      const r = await runManualScrape({ number: ck, use_cache: false, persist: true });
      const merged = (r.merged || {}) as Record<string, unknown>;
      const hits = Array.isArray(r.sources_hit)
        ? (r.sources_hit as string[])
        : Object.values((merged.field_sources as Record<string, string>) || {});
      const ok = Boolean(merged.title || merged.studio || (Array.isArray(merged.actors) && merged.actors.length > 0));
      if (job.state === 'failed') {
        await retryIngestPipelineJobs({ canonical_keys: [ck], reset_stage: false }).catch(() => {});
      }
      const msg = ok ? `重刮命中 ${Math.max(1, hits.length)} 个数据源，已刷新入库` : '未命中新元数据，已保留原档案';
      setJobRowFeedback((prev) => ({ ...prev, [ck]: { busy: false, kind: 'rescrape', ok, msg } }));
      pushToast(`${ck}：${msg}`, ok ? 'accent' : 'info');
      await Promise.all([refetchPipe(), refetchInbox()]);
    } catch (e) {
      const msg = e instanceof Error ? e.message : '重刮请求失败';
      setJobRowFeedback((prev) => ({ ...prev, [ck]: { busy: false, kind: 'rescrape', ok: false, msg } }));
      pushToast(`${ck} 重刮失败：${msg}`, 'danger');
    }
  };

  const handleTestScrape = async (targetNumber?: string, persist = false) => {
    const num = (targetNumber ?? manualNum).trim();
    if (!num) return;
    setScrapeBusy(true);
    setScrapePreview(null);
    try {
      const r = await runManualScrape({ number: num, use_cache: !persist, persist });
      const merged = (r.merged || {}) as Record<string, unknown>;
      const rawErrors = (r.source_errors || r.errors || {}) as Record<string, string>;
      const hits = Array.isArray(r.sources_hit)
        ? (r.sources_hit as string[])
        : Object.values((merged.field_sources as Record<string, string>) || {});
      setScrapePreview({
        ok: Boolean(merged.title || merged.studio || (Array.isArray(merged.actors) && merged.actors.length > 0)),
        number: String(merged.number || num),
        title: String(merged.title || ''),
        studio: String(merged.studio || ''),
        release_date: String(merged.release_date || ''),
        actors: Array.isArray(merged.actors) ? (merged.actors as string[]) : [],
        source_hits: Array.from(new Set(hits)),
        source_errors: rawErrors,
      });
      if (persist) {
        pushToast(`已对 ${num} 重新执行刮削并更新入库`, 'accent');
        await Promise.all([refetchPipe(), refetchInbox()]);
      }
    } catch (e) {
      setScrapePreview({
        ok: false,
        number: num,
        error: e instanceof Error ? e.message : '试刮失败',
      });
    } finally {
      setScrapeBusy(false);
    }
  };

  const webhookUrl = webhookLibKey
    ? new URL(transport.buildApiUrl(`/api/v1/libraries/${encodeURIComponent(webhookLibKey)}/notify`), window.location.href).href
    : '';
  const monitors = new Map<string, LibraryMonitorEntry>(libs.map(lib => [lib.library_key, lib]));
  for (const entry of libMonitors) {
    monitors.set(entry.library_key, { ...monitors.get(entry.library_key), ...entry });
  }

  const checkLibrary = async (key: string, subpath = '') => {
    setCheckingKey(key);
    try {
      const result = await notifyLibrarySubpath(key, subpath);
      if (result.ok === false) throw new Error(String(result.error || result.note || '请检查目录是否在线'));
      pushToast(`已检查 ${result.scanned ?? 0} 个文件，${result.enqueued ?? 0} 部进入处理队列`, 'accent');
    } catch (err) {
      pushToast(err instanceof Error && /[\u4e00-\u9fff]/.test(err.message)
        ? err.message : '检查失败，请确认目录已挂载且服务有读取权限', 'danger');
    } finally {
      await refetchPipe();
      setCheckingKey('');
    }
  };

  const renderSource = (src: SourceMetaEntry) => {
    const st = sourceHumanState(src);
    const needAttention = src.enabled && st.kind !== 'healthy';
    const isEditingDomain = editingDomainId === src.source_id;
    const canEditDomain = !src.is_plugin;
    return (
      <div
        key={src.source_id}
        className={[
          'p-3 rounded-xl border flex flex-col justify-between gap-2.5',
          src.enabled ? 'bg-white/[0.04] border-[var(--stroke)]' : 'bg-white/[0.015] border-[var(--stroke)]',
        ].join(' ')}
      >
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className={`w-2 h-2 rounded-full shrink-0 ${src.enabled ? st.dot : 'bg-white/30'}`} />
              <span className="font-semibold text-white">连接与维护</span>
              {src.is_plugin ? (
                <span className="px-1.5 py-0.5 rounded bg-[rgba(var(--accent-rgb),0.18)] text-[10px] text-[var(--ink)]">
                  插件扩展
                </span>
              ) : null}
            </div>
            <div className={`text-[11px] mt-1 ${src.enabled ? st.textCls : 'text-[var(--text-faint)]'}`}>
              {!src.enabled ? '已停用' : st.text}
            </div>
            {src.domains.length > 0 ? (
              <div className="text-xs text-[var(--text-dim)] mt-0.5 break-all" title={src.domains.join(' · ')}>
                当前网址：{src.domains[0]}
                {src.domains.length > 1 ? `（含 ${src.domains.length} 个备用地址）` : ''}
              </div>
            ) : src.is_plugin ? (
              <div className="text-[10px] text-[var(--text-faint)] mt-0.5">由已启用插件提供，停用插件即自动下线</div>
            ) : (
              <div className="text-[10px] text-[var(--text-faint)] mt-0.5">可选扩展来源，填好网址即可启用</div>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-end gap-1.5 shrink-0">
            {needAttention ? (
              <button
                type="button"
                onClick={async () => {
                  await resetScraperSource(src.source_id);
                  pushToast(`已让「${src.label}」重新尝试连接`, 'accent');
                  await refetchHealth();
                }}
                className="px-2 py-1 rounded-lg bg-[rgba(var(--accent-rgb),0.18)] text-[var(--ink)] hover:bg-[rgba(var(--accent-rgb),0.3)] text-[10px] cursor-pointer"
              >
                立即重试
              </button>
            ) : null}
            {canEditDomain ? (
              <button
                type="button"
                onClick={() => {
                  if (isEditingDomain) {
                    setEditingDomainId(null);
                  } else {
                    setEditingDomainId(src.source_id);
                    setDomainDraft(src.domains[0] || '');
                  }
                }}
                className="px-2 py-1 rounded-lg bg-white/[0.07] hover:bg-white/[0.12] border border-white/15 text-white/90 text-[10px] cursor-pointer"
              >
                换个网址
              </button>
            ) : null}
            {!src.is_plugin ? (
              <button
                type="button"
                onClick={async () => {
                  await updateScraperSourceConfig(src.source_id, { enabled: !src.enabled });
                  pushToast(`${src.label} 已${!src.enabled ? '重新启用' : '停用'}`, 'accent');
                  await refetchHealth();
                }}
                className={`px-2 py-1 rounded-lg text-[10px] cursor-pointer border ${
                  src.enabled
                    ? 'bg-white/[0.05] border-white/15 text-[var(--text-dim)] hover:text-white'
                    : 'bg-emerald-500/15 border-emerald-400/30 text-emerald-300'
                }`}
              >
                {src.enabled ? '先停用' : src.pending_opt_in ? '启用' : '重新启用'}
              </button>
            ) : null}
          </div>
        </div>

        {isEditingDomain ? (
          <form
            className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-white/10"
            onSubmit={async (e) => {
              e.preventDefault();
              const cleaned = domainDraft.trim().replace(/\/+$/, '');
              if (!/^https?:\/\//i.test(cleaned)) {
                pushToast('请输入以 https:// 或 http:// 开头的完整网址', 'danger');
                return;
              }
              setSavingDomainId(src.source_id);
              try {
                const nextDomains = [cleaned, ...src.domains.filter((d) => d.replace(/\/+$/, '') !== cleaned)];
                await updateScraperSourceConfig(src.source_id, { domains: nextDomains, enabled: true });
                await resetScraperSource(src.source_id);
                pushToast(`已将「${src.label}」切换到新网址并恢复使用`, 'accent');
                setEditingDomainId(null);
                await refetchHealth();
              } catch (err) {
                pushToast(err instanceof Error ? err.message : '保存网址失败，请重试', 'danger');
              } finally {
                setSavingDomainId(null);
              }
            }}
          >
            <input
              autoFocus
              value={domainDraft}
              onChange={(e) => setDomainDraft(e.target.value)}
              placeholder="输入新网址，例如 https://example.com"
              className="flex-1 min-w-[180px] px-2.5 py-1.5 rounded-lg bg-black/35 border border-[var(--stroke)] text-white text-[11px] outline-none focus:border-[var(--ink)]"
            />
            <PrimaryCta
              type="submit"
              size="sm"
              disabled={savingDomainId === src.source_id}
            >
              {savingDomainId === src.source_id ? '保存中…' : '保存并重试'}
            </PrimaryCta>
            <button
              type="button"
              onClick={() => setEditingDomainId(null)}
              className="px-2 py-1 rounded-lg text-[10px] text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              取消
            </button>
          </form>
        ) : null}

        {src.last_error && needAttention ? (
          <div className="text-[10px] text-amber-200/85 bg-black/25 px-2.5 py-1.5 rounded-lg space-y-0.5" title={src.last_error}>
            {st.kind === 'changed' ? (
              <div>这个来源最近连续多次查不到其他站点已收录的影片。可以点「换个网址」，或先停用它，不影响其他来源继续刮削。</div>
            ) : /cloudflare/i.test(src.last_error) ? (
              <div>该站当前触发了人机验证，已自动跳过并用其他来源顶上。</div>
            ) : (
              <div className="truncate">原因说明：{src.last_error}</div>
            )}
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <section className="glass-card p-5 space-y-4">
      {/* 顶栏：一眼看清后台入库与刮削实况（默认零打扰） */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2 text-sm font-bold text-white">
            <span className={`w-2 h-2 rounded-full ${runningN > 0 ? 'bg-[var(--ink)] animate-pulse' : 'bg-emerald-400'}`} />
            <span>刮削中心</span>
            <span className="px-2 py-0.5 rounded-full text-[11px] bg-white/[0.06] text-[var(--text-dim)] font-normal tabular-nums">
              {runningN > 0 ? `处理中 ${runningN} · 排队 ${pendingN}` : pendingN > 0 ? `排队 ${pendingN}` : '后台自动值守中'}
              {today.new_ingested > 0 ? ` · 今日新入库 ${today.new_ingested}` : ''}
              {today.auto_scraped > 0 ? ` · 自动刮削 ${today.auto_scraped}` : ''}
              {failedN > 0 ? ` · 失败 ${failedN}` : ''}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=logs')}>查看任务日志 →</GlassCapsule>
          <GlassCapsule size="sm" title="刷新状态" onClick={() => { if (activeTab === 'sources') void refetchHealth(); else { void refetchPipe(); void refetchInbox(); } }}>
            <RefreshCw className="w-3.5 h-3.5" /> 刷新
          </GlassCapsule>
        </div>
      </div>

      {/* 一级横向分区栏：只留最常用的 3 项，低频精细配置统一沉入下方「高级设置」 */}
      <div className="flex flex-wrap items-center gap-1.5 pb-1">
        <GlassCapsule size="sm" active={activeTab === 'timeline'} onClick={() => setActiveTab('timeline')}>
          <FolderSync className="w-3.5 h-3.5 text-[var(--ink)]" />
          最近动态 {recentJobs.length > 0 ? `(${recentJobs.length})` : ''}
        </GlassCapsule>
        <GlassCapsule size="sm" active={activeTab === 'triage'} onClick={() => setActiveTab('triage')}>
          <Inbox className="w-3.5 h-3.5 text-amber-300" />
          待确认 {inboxItems.length > 0 ? `(${inboxItems.length})` : ''}
        </GlassCapsule>
        <GlassCapsule size="sm" active={activeTab === 'sources'} onClick={() => setActiveTab('sources')}>
          <Settings2 className="w-3.5 h-3.5 text-[var(--ink)]" />
          来源中心
        </GlassCapsule>
      </div>

      {activeTab !== 'sources' && <>
      <div className="flex flex-wrap gap-2 text-xs">
        <input
          value={manualNum}
          onChange={(e) => setManualNum(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') void handleTestScrape();
          }}
          placeholder="输入任意番号立即试刮核验（如 MIDA-649、SPSG-06，默认不写库）"
          className="flex-1 min-w-[220px] px-3.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
        />
        <PrimaryCta size="sm" disabled={!manualNum.trim() || scrapeBusy} onClick={() => void handleTestScrape(undefined, false)}>
          <Sparkles className="w-3.5 h-3.5" /> {scrapeBusy ? '试刮中…' : '立即试刮'}
        </PrimaryCta>
      </div>

      </>}
      {scrapePreview && activeTab !== 'sources' ? (
        <div className="p-3.5 rounded-2xl bg-black/30 border border-[var(--stroke)] text-xs space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="font-semibold text-white">
              {scrapePreview.ok ? (
                <span className="text-emerald-300">✓ 命中 {scrapePreview.number}</span>
              ) : (
                <span className="text-amber-300">未命中 {scrapePreview.number}</span>
              )}
              {scrapePreview.title ? <span className="ml-2 text-white/95">{scrapePreview.title}</span> : null}
            </div>
            {scrapePreview.ok ? (
              <GlassCapsule size="sm" disabled={scrapeBusy} onClick={() => void handleTestScrape(scrapePreview.number, true)}>
                写入片库并覆盖更新
              </GlassCapsule>
            ) : null}
          </div>
          {scrapePreview.ok ? (
            <div className="text-[11px] text-[var(--text-dim)] flex flex-wrap gap-3">
              {scrapePreview.studio ? <span>片商：{scrapePreview.studio}</span> : null}
              {scrapePreview.release_date ? <span>发行：{scrapePreview.release_date}</span> : null}
              {scrapePreview.actors && scrapePreview.actors.length > 0 ? <span>主演：{scrapePreview.actors.join('、')}</span> : null}
              {scrapePreview.source_hits && scrapePreview.source_hits.length > 0 ? (
                <span className="text-emerald-300">命中源：{scrapePreview.source_hits.join(' / ')}</span>
              ) : null}
            </div>
          ) : null}
          {scrapePreview.error ? <div className="text-[11px] text-rose-300">{scrapePreview.error}</div> : null}
          {scrapePreview.source_errors && Object.keys(scrapePreview.source_errors).length > 0 ? (
            <div className="flex flex-wrap gap-1.5 pt-1">
              <SiteRepairLink group="刮削"/>
              {Object.entries(scrapePreview.source_errors).map(([sid, msg]) => (
                <span key={sid} className="px-2 py-0.5 rounded-lg bg-white/[0.04] text-[10px] text-[var(--text-faint)]">
                  {sid}：{msg}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {(activeTab === 'timeline' || activeTab === 'automation') && (() => {
        const allMonitors = Array.from(monitors.values());
        const isProblem = (lib: LibraryMonitorEntry) =>
          lib.monitor_status === 'offline' || lib.monitor_status === 'error' || lib.monitor_status === 'degraded';
        const problemMonitors = allMonitors.filter(isProblem);
        const healthyCount = allMonitors.length - problemMonitors.length;
        const expanded = activeTab === 'automation' || showAllMonitors;
        const visibleMonitors = expanded ? allMonitors : problemMonitors;
        return (
          <section className="p-3.5 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] text-xs space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="font-semibold text-white">目录监控</h3>
                {allMonitors.length > 0 ? (
                  <>
                    <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                      共 {allMonitors.length} 个 · {healthyCount} 正常
                    </span>
                    {problemMonitors.length > 0 ? (
                      <span className="px-2 py-0.5 rounded-full text-[11px] bg-amber-400/15 text-amber-300 font-medium tabular-nums">
                        {problemMonitors.length} 个需关注
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 rounded-full text-[11px] bg-emerald-400/10 text-emerald-300">
                        全部健康
                      </span>
                    )}
                  </>
                ) : (
                  <span className="text-[11px] text-[var(--text-dim)]">尚未添加片源目录</span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {allMonitors.length > 0 && activeTab !== 'automation' ? (
                  <GlassCapsule size="sm" active={showAllMonitors} onClick={() => setShowAllMonitors((v) => !v)}>
                    <ChevronDown className={`w-3.5 h-3.5 transition-transform ${showAllMonitors ? 'rotate-180' : ''}`} />
                    {showAllMonitors ? '收起正常目录' : `查看全部 (${allMonitors.length})`}
                  </GlassCapsule>
                ) : null}
                <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=libraries')}>
                  片源目录 →
                </GlassCapsule>
              </div>
            </div>

            {visibleMonitors.length > 0 ? (
              <div className="divide-y divide-[var(--stroke)] border-t border-[var(--stroke)]">
                {visibleMonitors.map((lib) => {
                  const cloud = lib.monitor_mode !== 'remote_api' && Boolean(lib.is_cloud_mount || lib.monitor_mode?.startsWith('cloud_'));
                  const Icon = cloud ? Cloud : HardDrive;
                  const status = lib.monitor_status;
                  const problem = isProblem(lib);
                  const paused = status === 'paused' || status === 'disabled' || (!cloud && pipeCfg?.auto_scan_enabled === false);
                  const healthy = ['ok', 'healthy', 'normal', 'monitoring', 'watching', 'online', 'active'].includes(status || '');
                  const [label, color] = status === 'offline' ? ['目录离线', 'bg-amber-400/10 text-amber-300']
                    : status === 'degraded' ? ['部分目录异常', 'bg-amber-400/10 text-amber-300']
                    : status === 'error' ? ['监控异常', 'bg-rose-400/10 text-rose-300']
                    : paused ? ['已暂停', 'bg-white/5 text-[var(--text-dim)]']
                    : healthy ? ['正常监控中', 'bg-emerald-400/10 text-emerald-300']
                    : ['待确认', 'bg-white/5 text-[var(--text-dim)]'];
                  const interval = cloud ? lib.cloud_watch_interval_sec ?? 1800
                    : lib.auto_scan_interval_sec ?? pipeCfg?.auto_scan_interval_sec ?? 600;
                  const minutes = Math.max(1, Math.round(interval / 60));
                  const busy = checkingKey === lib.library_key;
                  const badPaths = Array.isArray(lib.unreadable_paths) ? lib.unreadable_paths.filter(Boolean) : [];
                  return (
                    <div key={lib.library_key} className="py-2.5 space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <Icon className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                        <strong className="break-all text-white">{lib.name}</strong>
                        <span className="rounded-full px-2 py-0.5 text-[11px] bg-white/5 text-[var(--text-dim)]">
                          {lib.monitor_mode === 'remote_api' ? '远程媒体库'
                            : cloud ? '网盘自动巡检'
                            : interval <= 0 ? '仅手动' : `每 ${minutes} 分钟`}
                        </span>
                        <span className={`rounded-full px-2 py-0.5 text-[11px] ${color}`}>{label}</span>
                        <span className="text-[11px] text-[var(--text-faint)] tabular-nums">
                          上次 {fmtShortTime(lib.last_check_at || lib.last_scan_at || '')}
                        </span>
                        <GlassCapsule size="sm" className="ml-auto" disabled={!!checkingKey}
                          onClick={() => void checkLibrary(lib.library_key)}>
                          {busy ? '检查中…' : '立即检查新片'}
                        </GlassCapsule>
                      </div>
                      {cloud && expanded ? <CloudWatch lib={lib} /> : null}
                      {problem ? (
                        <div className="flex flex-wrap items-start justify-between gap-2 rounded-xl bg-amber-500/[0.06] border border-amber-400/20 px-3 py-2">
                          <div className="space-y-1 min-w-0 flex-1">
                            <p className="text-amber-100 break-all">
                              {lib.last_error && !/\?{3}/.test(lib.last_error) ? lib.last_error : '暂时无法读取部分目录'}
                            </p>
                            {badPaths.length > 0 ? (
                              <div className="flex flex-wrap gap-1.5 pt-0.5">
                                {badPaths.map((p) => (
                                  <span key={p} className="px-2 py-0.5 rounded bg-black/35 font-mono text-[10px] text-amber-200/90 break-all">
                                    {p}
                                  </span>
                                ))}
                              </div>
                            ) : null}
                            <p className="text-[11px] text-[var(--text-dim)]">
                              {lib.fix_hint && !/\?{3}/.test(lib.fix_hint) ? lib.fix_hint : '请检查挂载连接与目录权限后重试'}
                            </p>
                          </div>
                          <GlassCapsule size="sm" disabled={!!checkingKey} onClick={() => void checkLibrary(lib.library_key, '')}>
                            <RefreshCw className={`w-3 h-3 ${busy ? 'animate-spin' : ''}`} /> 重试检测
                          </GlassCapsule>
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            ) : null}

            {expanded && libs.length > 0 ? (
              <details className="border-t border-[var(--stroke)] pt-2.5 text-[var(--text-dim)] space-y-2.5">
                <summary className="cursor-pointer">高级联动（下载完成后自动通知扫描）</summary>
                <div className="flex flex-wrap gap-2">
                  <select aria-label="通知媒体库" value={webhookLibKey} onChange={e => { setWebhookLibKey(e.target.value); setNotifySubpath(''); }}
                    className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] px-3 py-1.5">
                    {libs.map(l => <option key={l.library_key} value={l.library_key}>{l.name}</option>)}
                  </select>
                  <input value={notifySubpath} onChange={e => setNotifySubpath(e.target.value)}
                    placeholder="相对子目录，如 DONE" className="flex-1 min-w-40 px-3 py-1.5 rounded-xl bg-white/5 border border-[var(--stroke)]" />
                  <GlassCapsule size="sm" disabled={!webhookLibKey || !!checkingKey || !notifySubpath.trim()}
                    onClick={() => void checkLibrary(webhookLibKey, notifySubpath)}>只扫这个子目录</GlassCapsule>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <code className="break-all">POST {webhookUrl}</code>
                  <GlassCapsule size="sm" disabled={!webhookUrl} onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(webhookUrl);
                      pushToast('已复制通知地址', 'accent');
                    } catch {
                      pushToast('浏览器无法复制，请选中通知地址手动复制', 'info');
                    }
                  }}><ClipboardCopy className="w-3.5 h-3.5" />复制地址</GlassCapsule>
                </div>
              </details>
            ) : null}
          </section>
        );
      })()}

      {/* ==================== 面板 1：透明入库流水线（彻底解决“到底扫到没/刮到没”黑盒） ==================== */}
      {activeTab === 'timeline' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-2.5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-white">最近新发现与自动入库流水</span>
              <div className="inline-flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => setTimelineFilter('all')}
                  className={`px-2.5 py-0.5 rounded-full text-[11px] border cursor-pointer ${
                    timelineFilter === 'all'
                      ? 'bg-white/15 border-white/35 text-white'
                      : 'bg-white/[0.04] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  全部
                </button>
                <button
                  type="button"
                  onClick={() => setTimelineFilter('failed')}
                  className={`px-2.5 py-0.5 rounded-full text-[11px] border cursor-pointer tabular-nums ${
                    timelineFilter === 'failed'
                      ? 'bg-rose-500/25 border-rose-400/50 text-rose-100'
                      : 'bg-white/[0.04] border-[var(--stroke)] text-[var(--text-dim)] hover:text-white'
                  }`}
                >
                  仅看失败 ({Number(queue.failed || 0)})
                </button>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {Number(queue.failed || 0) > 0 && (
                <PrimaryCta
                  size="sm"
                  disabled={batchRetrying}
                  onClick={() => void handleBatchRetryFailed('')}
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${batchRetrying ? 'animate-spin' : ''}`} />
                  {batchRetrying ? '正在批量重排…' : `一键重试全部失败 (${Number(queue.failed || 0)})`}
                </PrimaryCta>
              )}
              <span className="text-[11px] text-[var(--text-faint)]">已有元数据的重复/升级文件会自动复用，不重复外网刮削</span>
            </div>
          </div>
          {recentJobs.length === 0 ? (
            <div className="py-5 text-center text-[var(--text-dim)]">
              {timelineFilter === 'failed'
                ? '当前没有处理失败的任务，所有入库流水均已正常。'
                : '暂无近期新增入库流水。往本地文件夹放入新片后，最多 10 分钟会自动出现在这里。'}
            </div>
          ) : (
            <div className="space-y-2 max-h-[460px] overflow-y-auto pr-1">
              {recentJobs.map((job) => {
                const outcome = job.outcome || job.state || 'done';
                const badge = OUTCOME_BADGE[outcome] || OUTCOME_BADGE.done;
                const st1 = job.stage_results?.stage1 || {};
                const st3 = job.stage_results?.stage3 || {};
                const st4 = job.stage_results?.stage4 || {};
                const fb = jobRowFeedback[job.canonical_key];
                const rowBusy = Boolean(fb?.busy);
                const sameCount = Number(job.same_error_count || 0);
                return (
                  <div
                    key={`${job.canonical_key}-${job.updated_at}`}
                    className="p-3 rounded-xl bg-black/30 border border-[var(--stroke)] space-y-1.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 min-w-0">
                        <span className="font-mono font-bold text-white">{job.canonical_key}</span>
                        <span className={`px-2 py-0.5 rounded-full text-[10px] border ${badge.cls}`}>{badge.label}</span>
                        {job.library_name ? (
                          <span className="text-[10px] text-[var(--text-faint)]">来源：{job.library_name}</span>
                        ) : null}
                        <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{fmtShortTime(job.updated_at || '')}</span>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                        {job.state === 'failed' && (
                          <PrimaryCta
                            size="sm"
                            disabled={rowBusy || batchRetrying}
                            onClick={() => void handleJobRetry(job.canonical_key)}
                          >
                            {rowBusy && fb?.kind === 'retry' ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : (
                              <RotateCcw className="w-3 h-3" />
                            )}
                            {rowBusy && fb?.kind === 'retry' ? '重试中…' : '重试'}
                          </PrimaryCta>
                        )}
                        {job.state === 'failed' && sameCount >= 2 && job.error_group && (
                          <GlassCapsule
                            size="sm"
                            disabled={batchRetrying}
                            onClick={() => void handleBatchRetryFailed(job.error_group!)}
                          >
                            <RefreshCw className={`w-3 h-3 ${batchRetrying ? 'animate-spin' : ''}`} />
                            重试同类 ({sameCount})
                          </GlassCapsule>
                        )}
                        <GlassCapsule
                          size="sm"
                          disabled={rowBusy}
                          onClick={() => void handleRowRescrape(job)}
                        >
                          {rowBusy && fb?.kind === 'rescrape' ? (
                            <Loader2 className="w-3 h-3 animate-spin" />
                          ) : (
                            <RefreshCw className="w-3 h-3" />
                          )}
                          {rowBusy && fb?.kind === 'rescrape' ? '重刮中…' : '重刮'}
                        </GlassCapsule>
                        {job.item_id && job.item_id > 0 ? (
                          <GlassCapsule size="sm" onClick={() => navigate(`/item/${job.item_id}`)}>
                            <ExternalLink className="w-3 h-3" /> 详情
                          </GlassCapsule>
                        ) : null}
                      </div>
                    </div>
                    {job.file_path ? (
                      <div className="text-[10px] font-mono text-[var(--text-faint)] truncate">{job.file_path}</div>
                    ) : null}
                    {/* 4 步进度小胶囊 */}
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                      <span className="px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-300">① 发现入库 ✓</span>
                      <span
                        className={`px-2 py-0.5 rounded ${
                          st1.reused_existing_meta || st1.scraped || job.has_nfo
                            ? 'bg-emerald-500/10 text-emerald-300'
                            : st1.triage_routed
                              ? 'bg-amber-500/15 text-amber-200'
                              : 'bg-white/[0.05] text-[var(--text-faint)]'
                        }`}
                      >
                        ② {st1.reused_existing_meta
                          ? '复用已有元数据 ✓'
                          : st1.scraped
                            ? '刮削 命中 ✓'
                            : job.has_nfo
                              ? '刮削 读 NFO ✓'
                              : st1.triage_routed
                                ? '刮削 未命中 → 收件箱'
                                : '刮削 跳过'}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded ${
                          st3.matched || st3.reason === 'subtitle_already_present'
                            ? 'bg-emerald-500/10 text-emerald-300'
                            : 'bg-white/[0.05] text-[var(--text-faint)]'
                        }`}
                      >
                        ③ 字幕 {st3.matched ? '已配 ✓' : st3.reason === 'subtitle_already_present' ? '已有 ✓' : '无新字幕'}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded ${
                          st4.chapters_status === 'ok' ? 'bg-emerald-500/10 text-emerald-300' : 'bg-white/[0.05] text-[var(--text-faint)]'
                        }`}
                      >
                        ④ AI {st4.chapters_status === 'ok' ? '已拆解 ✓' : '按需/跳过'}
                      </span>
                    </div>
                    {fb?.msg && (
                      <div
                        className={`text-[11px] px-2.5 py-1.5 rounded-lg flex items-center gap-1.5 ${
                          fb.busy
                            ? 'bg-sky-500/10 text-sky-200'
                            : fb.ok
                              ? 'bg-emerald-500/10 text-emerald-200'
                              : 'bg-rose-500/10 text-rose-200'
                        }`}
                      >
                        {fb.busy ? <Loader2 className="w-3 h-3 animate-spin shrink-0" /> : <CheckCircle2 className="w-3 h-3 shrink-0" />}
                        <span>{fb.msg}</span>
                      </div>
                    )}
                    {job.scrape_error ? (
                      <div className="text-[11px] text-amber-200/90 bg-amber-500/10 px-2.5 py-1.5 rounded-lg">
                        原因：{job.scrape_error}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
          {!transport.isDemoMode() && !!scrapeHealthScope ? (
            <div className="pt-2">
              <ScrapeHealth key={scrapeHealthScope} />
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ==================== 面板 2：批量待确认收件箱 ==================== */}
      {activeTab === 'triage' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          {inboxLoading ? (
            <p role="status" className="py-5 text-center text-[var(--text-dim)]">正在加载收件箱…</p>
          ) : inboxFailed ? (
            <div role="alert" className="flex items-center justify-center gap-2 py-5">
              无法加载收件箱，请检查连接和账号权限。
              <GlassCapsule size="sm" onClick={() => void refetchInbox()}>重试</GlassCapsule>
            </div>
          ) : !inboxItems.length ? (
            <p className="py-5 text-center text-[var(--text-dim)]">当前没有待确认的文件。</p>
          ) : (
            <>
              {clusters.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[11px] text-[var(--text-faint)]">同类扎堆快捷处理：</span>
                  {clusters.slice(0, 6).map((c) => (
                    <div
                      key={`${c.cluster_type}-${c.cluster_key}`}
                      className="inline-flex items-center gap-2 px-2.5 py-1 rounded-full bg-amber-500/10 border border-amber-400/25 text-[11px]"
                    >
                      <span className="text-amber-200 font-medium truncate max-w-[180px]">
                        {c.cluster_key} ({c.count})
                      </span>
                      <button
                        type="button"
                        disabled={triageBusy}
                        onClick={async () => {
                          setBatchAction('cluster');
                          try {
                            await resolveTriageCluster({
                              cluster_type: c.cluster_type === 'prefix' ? 'prefix' : 'folder',
                              cluster_key: c.cluster_key,
                              action: 'ignore',
                              triage_ids: c.triage_ids,
                            });
                            pushToast(`已批量忽略「${c.cluster_key}」(${c.count} 条)`, 'accent');
                            setSelectedTriageIds([]);
                            await refreshTriage();
                          } catch (e) {
                            pushToast(e instanceof Error ? e.message : '整组忽略失败，请重试', 'danger');
                          } finally {
                            setBatchAction(null);
                          }
                        }}
                        className="text-[var(--text-dim)] hover:text-white cursor-pointer"
                      >
                        整组忽略
                      </button>
                    </div>
                  ))}
                </div>
              ) : null}

              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <label className="relative min-w-0 w-full sm:w-72">
                    <Search className="absolute left-3 top-1/2 -translate-y-1/2 size-3.5 text-[var(--text-dim)]" />
                    <input
                      type="search"
                      aria-label="搜索文件名或目录"
                      placeholder="搜索文件名或目录…"
                      value={inboxSearch}
                      onChange={(e) => { setInboxSearch(e.target.value); changeInboxPage(0); }}
                      className="w-full pl-8 pr-3 py-2 rounded-full bg-white/[0.05] border border-[var(--stroke)] focus:border-[var(--ink)] outline-none"
                    />
                  </label>
                  <div className="flex flex-wrap gap-1.5">
                    {triageReasons.map((reason) => (
                      <GlassCapsule
                        key={reason}
                        size="sm"
                        active={reasonFilter === reason}
                        aria-pressed={reasonFilter === reason}
                        onClick={() => { setReasonFilter(reason); changeInboxPage(0); }}
                      >
                        {reason}
                      </GlassCapsule>
                    ))}
                  </div>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 border-y border-[var(--stroke)] py-2.5">
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="inline-flex items-center gap-2 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={allVisSelected}
                        disabled={triageBusy || !visibleIds.length}
                        onChange={() => setSelectedTriageIds(allVisSelected ? [] : visibleIds)}
                        className="accent-[var(--accent)]"
                      />
                      全选本批 ({visibleIds.length})
                    </label>
                    <GlassCapsule
                      size="sm"
                      title="清理整个收件箱和片库中的误扫花絮，不受筛选限制"
                      disabled={triageBusy}
                      className="disabled:opacity-40"
                      onClick={() => void runBatchTriage('purge_sidecars')}
                    >
                      {batchAction === 'purge_sidecars' ? '处理中…' : '清理误扫花絮'}
                    </GlassCapsule>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {([['retry', '批量重刮'], ['non_standard', '批量标为私藏'], ['ignore', '批量忽略']] as const).map(([action, label]) => (
                      <GlassCapsule
                        key={action}
                        size="sm"
                        disabled={triageBusy || !selectedIds.length}
                        className="disabled:cursor-not-allowed disabled:opacity-40"
                        onClick={() => void runBatchTriage(action)}
                      >
                        {batchAction === action
                          ? action === 'retry' ? '批量重刮中…' : '处理中…'
                          : `${label} (${selectedIds.length})`}
                      </GlassCapsule>
                    ))}
                  </div>
                </div>
              </div>

              {!visibleInbox.length && (
                <p className="py-6 text-center text-[var(--text-dim)]">没有匹配的文件，请更换关键词或筛选条件。</p>
              )}
              <div className="space-y-2 max-h-[60vh] overflow-y-auto pr-1" key={pageIndex}>
                {visibleInbox.map(({ item: it, filename, folder, reason }) => {
                  const checked = selectedIds.includes(it.id);
                  const draft = fixDrafts[it.id] ?? it.guessed_number ?? it.extracted_number ?? '';
                  const num = draft.trim();
                  const status = rowStatus[it.id];
                  const loading = status?.state === 'loading';
                  const disabled = !!batchAction || loading || status?.state === 'ok';
                  const hint = it.reason_human || it.fix_hint;
                  return (
                    <div
                      key={it.id}
                      aria-busy={loading}
                      className={`rounded-2xl border p-3 space-y-2 ${checked
                        ? 'border-[var(--ink)] bg-[var(--soft)]'
                        : 'border-[var(--stroke)] bg-white/[0.02] hover:bg-white/[0.04]'}`}
                    >
                      <div className="flex flex-wrap items-center gap-3">
                        <label className="flex items-start gap-2.5 min-w-0 flex-1 basis-72 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={disabled}
                            aria-label={`选择 ${filename}`}
                            onChange={() => setSelectedTriageIds((prev) =>
                              checked ? prev.filter((id) => id !== it.id) : [...prev, it.id],
                            )}
                            className="mt-1 accent-[var(--accent)] shrink-0"
                          />
                          <span className="min-w-0 space-y-1.5">
                            <span className="block text-sm font-medium truncate" title={it.file_path}>{filename}</span>
                            <span className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-dim)]">
                              {folder && (
                                <span title={folder} className="inline-flex items-center gap-1 max-w-full rounded-full bg-white/[0.06] px-2 py-0.5">
                                  <FolderOpen className="size-3 shrink-0" />
                                  <span className="truncate max-w-48">{folder}</span>
                                </span>
                              )}
                              <span className={`rounded-full px-2 py-0.5 ${reason === '线上未收录'
                                ? 'bg-rose-400/10 text-rose-300' : 'bg-amber-400/10 text-amber-300'}`}>
                                {reason}
                              </span>
                              {it.auto_suggested && it.guessed_number && (
                                <span className="rounded-full px-2 py-0.5 bg-emerald-400/10 text-emerald-300 break-all">
                                  自动识别：{it.guessed_number}
                                </span>
                              )}
                              {hint && <span className="truncate" title={hint}>{hint}</span>}
                            </span>
                          </span>
                        </label>
                        <form
                          className="flex items-center gap-1.5 w-full sm:w-auto"
                          onSubmit={(e) => { e.preventDefault(); void runRowAction(it.id, 'fix', num); }}
                        >
                          <input
                            value={draft}
                            disabled={disabled}
                            aria-label={`${filename} 的正确番号`}
                            onChange={(e) => {
                              const value = e.target.value;
                              setFixDrafts((prev) => ({ ...prev, [it.id]: value }));
                              if (status) setRowStatus((prev) => {
                                const next = { ...prev };
                                delete next[it.id];
                                return next;
                              });
                            }}
                            placeholder="正确番号"
                            className="min-w-0 flex-1 sm:flex-none sm:w-32 px-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] focus:border-[var(--ink)] outline-none disabled:opacity-60"
                          />
                          <GlassCapsule
                            type="submit"
                            size="sm"
                            active={!!num}
                            dim={!num}
                            disabled={disabled || !num}
                            className="shrink-0 disabled:cursor-default disabled:opacity-60"
                          >
                            {loading && status.action === 'fix'
                              ? <><Loader2 className="size-3.5 animate-spin" /> 重刮中…</>
                              : '纠偏重刮'}
                          </GlassCapsule>
                          {([['non_standard', '标为私藏', Archive], ['ignore', '忽略', EyeOff]] as const).map(([action, label, Icon]) => (
                            <button
                              key={action}
                              type="button"
                              title={label}
                              aria-label={label}
                              disabled={disabled}
                              onClick={() => void runRowAction(it.id, action)}
                              className="grid place-items-center size-8 shrink-0 rounded-full text-[var(--text-dim)] hover:text-white hover:bg-white/10 cursor-pointer disabled:cursor-default disabled:opacity-60"
                            >
                              {loading && status.action === action
                                ? <Loader2 className="size-3.5 animate-spin" />
                                : <Icon className="size-3.5" />}
                            </button>
                          ))}
                        </form>
                      </div>
                      {status?.state === 'error' && (
                        <p role="alert" className="pl-6 text-rose-300 break-words">{status.msg}</p>
                      )}
                      {status?.state === 'ok' && (
                        <p role="status" className="pl-6 text-emerald-300">{status.msg}</p>
                      )}
                    </div>
                  );
                })}
              </div>
              {pageCount > 1 && (
                <div className="flex items-center justify-end gap-2 text-[var(--text-dim)]">
                  共 {matchedInbox.length} 条 · 第 {pageIndex + 1} 页
                  <GlassCapsule size="sm" disabled={!pageIndex} onClick={() => changeInboxPage(pageIndex - 1)}>上一页</GlassCapsule>
                  <GlassCapsule size="sm" disabled={pageIndex + 1 >= pageCount} onClick={() => changeInboxPage(pageIndex + 1)}>下一页</GlassCapsule>
                </div>
              )}
            </>
          )}
        </div>
      ) : null}

      {/* ==================== 面板 3A：扁平化来源中心（一屏看清全部源、行内直接开关） ==================== */}
      {activeTab === 'sources' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3.5 text-xs">
          {sourceError && <p role="alert" className="text-rose-300">暂时无法读取来源状态，请刷新重试。</p>}
          {!healthData && !sourceError && <p role="status" className="text-[var(--text-dim)]">正在读取来源…</p>}

          {healthData ? (
            <>
              {/* 顶部极简总览条：去掉三层嵌套 Tab，一屏完成筛选、开关与维护 */}
              <div className="flex flex-wrap items-center justify-between gap-2.5 p-3 rounded-2xl bg-white/[0.03] border border-[var(--stroke)]">
                <div className="flex flex-wrap items-center gap-2.5">
                  <span className="text-sm font-semibold text-white">
                    已启用 {available.length} / {sourcesMeta.length} 个来源
                  </span>
                  <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                    近期成功 {available.filter((s) => s.last_ok_at).length} · 冷却中 {available.filter((s) => s.cooldown_remaining_sec > 0).length}
                  </span>
                  {attention.length > 0 ? (
                    <button
                      type="button"
                      onClick={() => { setSearch(''); setFilter('需处理'); }}
                      className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-200 text-[11px] hover:bg-amber-500/25 cursor-pointer"
                    >
                      {attention.length} 个需核对 ›
                    </button>
                  ) : null}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {pendingSources.length > 0 ? (
                    <PrimaryCta size="sm" disabled={enabling} onClick={enableNew}>
                      <Sparkles className="w-3 h-3" /> {enabling ? '正在启用…' : `启用 ${pendingSources.length} 个新来源`}
                    </PrimaryCta>
                  ) : null}
                  <GlassCapsule size="sm" onClick={() => navigate('/admin?tab=plugins&sub=sites')}>
                    站点域名修复 ›
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      try {
                        await rollbackScraperRules();
                        pushToast('已恢复上一版数据源设置', 'accent');
                        await refetchHealth();
                      } catch (e) {
                        pushToast(e instanceof Error ? e.message : '暂无可恢复版本', 'info');
                      }
                    }}
                  >
                    <RotateCcw className="w-3 h-3" /> 恢复上次设置
                  </GlassCapsule>
                </div>
              </div>
              {enableError ? <p role="alert" className="text-rose-300">未能确认新设置，请刷新查看已启用的来源。</p> : null}

              {/* 单行搜索 + 状态过滤 */}
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative flex-1 min-w-[200px]">
                  <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    type="search"
                    value={search}
                    aria-label="搜索来源"
                    placeholder="搜索来源名称、域名或分类（如 AirAV、FANZA、Bangumi）"
                    onChange={(e) => { setSearch(e.target.value); setFocus(''); }}
                    className="w-full rounded-xl pl-8 pr-3 py-2 bg-white/[0.05] border border-[var(--stroke)] text-white placeholder:text-[var(--text-faint)]"
                  />
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {['全部', ...(pendingSources.length || filter === '新增' ? ['新增'] : []), '使用中', '需处理', '已停用'].map((f) => (
                    <GlassCapsule key={f} size="sm" active={filter === f} onClick={() => { setFilter(f); setFocus(''); }}>
                      {f}
                    </GlassCapsule>
                  ))}
                </div>
              </div>

              {!list.length ? <p className="py-4 text-center text-[var(--text-dim)]">没有符合条件的来源。</p> : null}

              {/* 按真实语义分类展示（不再把主力源全丢进「其他资料源」） */}
              <div className="space-y-2.5">
                {SOURCE_CATEGORY_META.map((cat) => {
                  const rows = list.filter((s) => categoryOfSource(s) === cat.key);
                  if (rows.length === 0) return null;
                  const openByDefault = Boolean(cat.defaultOpen || search.trim() || filter === '需处理' || filter === '新增');
                  return (
                    <details
                      key={`${cat.key}-${filter}-${Boolean(search.trim())}`}
                      open={openByDefault}
                      className="rounded-2xl border border-[var(--stroke)] bg-white/[0.02] overflow-hidden"
                    >
                      <summary className="cursor-pointer px-4 py-3 font-semibold text-sm text-white flex items-center justify-between hover:bg-white/[0.03] select-none">
                        <span>{cat.label}</span>
                        <span className="text-xs font-normal text-[var(--text-dim)] tabular-nums">
                          {rows.filter((s) => s.enabled).length} / {rows.length} 已启用
                        </span>
                      </summary>
                      <div className="divide-y divide-[var(--stroke)] border-t border-[var(--stroke)]">
                        {rows.map((src) => {
                          const st = sourceHumanState(src);
                          const displayName = cleanSourceLabel(src);
                          const statusBadge = !src.enabled
                            ? '已停用'
                            : needsAction(src)
                              ? '需核对'
                              : src.cooldown_remaining_sec > 0
                                ? '冷却中'
                                : !src.last_ok_at
                                  ? '就绪'
                                  : st.kind === 'healthy'
                                    ? '上次成功'
                                    : '上次未完成';
                          const statusTone = !src.enabled
                            ? 'text-[var(--text-faint)]'
                            : needsAction(src)
                              ? 'text-amber-300'
                              : st.kind === 'healthy' && src.last_ok_at
                                ? 'text-emerald-300'
                                : 'text-[var(--text-dim)]';
                          const toggling = togglingSourceId === src.source_id;
                          return (
                            <div key={src.source_id} className="px-4">
                              <div className="flex items-center justify-between gap-3 py-2.5">
                                <button
                                  type="button"
                                  className="flex items-center gap-2.5 min-w-0 flex-1 text-left cursor-pointer"
                                  aria-expanded={focus === src.source_id}
                                  onClick={() => {
                                    setEditingDomainId(null);
                                    setFocus(focus === src.source_id ? '' : src.source_id);
                                  }}
                                >
                                  <span
                                    className={`w-2 h-2 rounded-full shrink-0 ${
                                      !src.enabled ? 'bg-white/20' : needsAction(src) ? 'bg-amber-400' : src.last_ok_at ? 'bg-emerald-400' : 'bg-white/40'
                                    }`}
                                  />
                                  <span className={`min-w-0 truncate ${src.enabled ? 'text-white/95' : 'text-[var(--text-dim)]'}`}>
                                    {displayName}
                                  </span>
                                  <span className={`text-[11px] shrink-0 ${statusTone}`}>{statusBadge}</span>
                                </button>
                                <div className="flex items-center gap-2 shrink-0">
                                  {!src.is_plugin ? (
                                    <button
                                      type="button"
                                      disabled={toggling}
                                      onClick={async (e) => {
                                        e.stopPropagation();
                                        setTogglingSourceId(src.source_id);
                                        try {
                                          await updateScraperSourceConfig(src.source_id, { enabled: !src.enabled });
                                          pushToast(`${displayName} 已${!src.enabled ? '启用' : '停用'}`, 'accent');
                                          await refetchHealth();
                                        } finally {
                                          setTogglingSourceId(null);
                                        }
                                      }}
                                      className={`px-2.5 py-1 rounded-full text-[11px] border cursor-pointer transition-colors disabled:opacity-50 ${
                                        src.enabled
                                          ? 'bg-white/[0.05] border-white/15 text-[var(--text-dim)] hover:text-white'
                                          : 'bg-emerald-500/15 border-emerald-400/30 text-emerald-300 hover:bg-emerald-500/25'
                                      }`}
                                    >
                                      {toggling ? '…' : src.enabled ? '停用' : '启用'}
                                    </button>
                                  ) : null}
                                  <button
                                    type="button"
                                    aria-label="展开详情"
                                    onClick={() => {
                                      setEditingDomainId(null);
                                      setFocus(focus === src.source_id ? '' : src.source_id);
                                    }}
                                    className="p-1 text-[var(--text-faint)] hover:text-white cursor-pointer"
                                  >
                                    <ChevronDown className={`w-3.5 h-3.5 transition-transform ${focus === src.source_id ? 'rotate-180' : ''}`} />
                                  </button>
                                </div>
                              </div>
                              {focus === src.source_id ? <div className="pb-3">{renderSource(src)}</div> : null}
                            </div>
                          );
                        })}
                      </div>
                    </details>
                  );
                })}
              </div>

              {/* 辅助工具区：预告片开关、追更目录与 R18 离线索引 */}
              <div className="pt-2 space-y-2 border-t border-[var(--stroke)]">
                <TrailerPlaybackSwitch />
                {covered.length > 0 ? (
                  <details className="rounded-xl border border-[var(--stroke)] bg-white/[0.02] px-3.5 py-2.5">
                    <summary className="cursor-pointer text-xs font-medium text-white/90">
                      追更目录覆盖记录（{covered.length} 个来源）
                    </summary>
                    <div className="mt-2 space-y-1.5 text-[11px] text-[var(--text-dim)]">
                      {covered.map((row) => (
                        <div key={row.site} className="flex flex-wrap justify-between gap-2">
                          <span>{row.site === 'r18dev_local' ? 'R18 离线索引' : row.site}</span>
                          <span>{row.actors} 位演员 · 最新发行 {row.latest_date || '待核'}</span>
                        </div>
                      ))}
                    </div>
                  </details>
                ) : null}
                <details className="rounded-xl border border-[var(--stroke)] bg-white/[0.02] px-3.5 py-2.5">
                  <summary className="cursor-pointer text-xs font-medium text-[var(--ink)]">
                    管理 R18 离线索引
                  </summary>
                  <div className="mt-2">
                    <R18OfflinePanel />
                  </div>
                </details>
              </div>
            </>
          ) : null}
        </div>
      ) : null}

          {/* 高级设置（备用网址与代理 / 自动处理节奏 / 字段顺序与清洗词），默认折叠，深链自动展开 */}
          {activeTab !== 'sources' && <AdvancedFold
            key={isAdvancedTab ? `adv-open-${activeTab}` : 'adv-default'}
            title="高级设置（备用网址、自动节奏与清洗规则）"
            subtitle="系统会自动切换最快可用网址并采用最佳默认策略，一般无需手动调整"
            defaultOpen={isAdvancedTab}
          >
            <div className="flex flex-wrap items-center gap-1.5">
              {([
                ['mirrors', '备用网址与代理'],
                ['automation', '自动处理节奏'],
                ['fields', '字段顺序与清洗词'],
              ] as const).map(([k, lbl]) => (
                <GlassCapsule
                  key={k}
                  size="sm"
                  active={advancedSub === k}
                  onClick={() => setAdvancedSub(k)}
                >
                  {lbl}
                </GlassCapsule>
              ))}
            </div>

          {/* 3B. 备用网址池 + 刮削专用代理 */}
          {advancedSub === 'mirrors' ? (
            <div className="pt-3 border-t border-[var(--stroke)] space-y-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="font-semibold text-white">刮削镜像池（无法访问或被拦时自动测速切源）</div>
                  <div className="text-[11px] text-[var(--text-faint)]">每行一个完整域名，保存即时生效</div>
                </div>
                <PrimaryCta
                  size="sm"
                  disabled={mirrorBusy}
                  onClick={async () => {
                    setMirrorBusy(true);
                    try {
                      const r = await speedTestScraperMirrors('all', true);
                      setSpeedResult(r);
                      pushToast('镜像池全源测速完成，已自动切换到最快可用域名', 'accent');
                      await refetchMirrors();
                    } catch (e) {
                      pushToast(e instanceof Error ? e.message : '测速失败', 'danger');
                    } finally {
                      setMirrorBusy(false);
                    }
                  }}
                >
                  <Zap className="w-3.5 h-3.5" /> {mirrorBusy ? '并发测速中…' : '一键全源测速切最快源'}
                </PrimaryCta>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {Object.entries(mirrorDrafts).map(([k, textVal]) => {
                  const activeUrl = mirrorsData?.active?.[k] || '';
                  return (
                    <div key={k} className="p-3 rounded-xl bg-white/[0.03] border border-[var(--stroke)] space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-white">{MIRROR_LABELS[k] || k}</span>
                        {activeUrl ? (
                          <span className="text-[10px] text-emerald-300 truncate max-w-[200px]">当前：{activeUrl}</span>
                        ) : null}
                      </div>
                      <textarea
                        rows={3}
                        value={textVal}
                        onChange={(e) => setMirrorDrafts((p) => ({ ...p, [k]: e.target.value }))}
                        className="w-full px-2.5 py-1.5 rounded-lg bg-black/30 border border-[var(--stroke)] text-white font-mono text-[11px]"
                      />
                    </div>
                  );
                })}
              </div>
              <div>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const pools: Record<string, string[]> = {};
                    for (const [k, v] of Object.entries(mirrorDrafts)) {
                      const list = v.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
                      if (list.length > 0) pools[k] = list;
                    }
                    await updateScraperMirrors({ pools });
                    pushToast('镜像池列表已保存生效', 'accent');
                    await refetchMirrors();
                  }}
                >
                  <CheckCircle2 className="w-3.5 h-3.5" /> 保存自定义镜像池
                </GlassCapsule>
              </div>

              {speedResult ? (
                <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-400/25 text-[11px] text-emerald-200 space-y-1">
                  <div className="font-semibold">最新测速选源结果：</div>
                  <div className="flex flex-wrap gap-3">
                    {Object.entries((speedResult.active || {}) as Record<string, string>).map(([k, v]) => (
                      <span key={k}>{MIRROR_LABELS[k] || k} → <strong>{v}</strong></span>
                    ))}
                  </div>
                </div>
              ) : null}

              {/* 刮削专用代理通道（不用再跑去“系统”翻找） */}
              <div className="pt-3 border-t border-[var(--stroke)] space-y-2">
                <div className="font-semibold text-white flex items-center gap-1.5">
                  <Globe className="w-3.5 h-3.5 text-[var(--ink)]" /> 刮削专用代理（仅作用于刮削源，不影响局域网播片）
                </div>
                <div className="flex flex-wrap gap-2">
                  <input
                    value={scraperProxy}
                    onChange={(e) => setScraperProxy(e.target.value)}
                    placeholder="如 http://127.0.0.1:7890 或 socks5://192.168.x.x:7891（留空走系统环境代理/直连）"
                    className="flex-1 min-w-[240px] px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                  />
                  <PrimaryCta
                    size="sm"
                    onClick={async () => {
                      await saveProxies({ scraper_proxy: scraperProxy.trim() });
                      pushToast('刮削代理已保存', 'accent');
                      await refetchProxies();
                    }}
                  >
                    保存代理
                  </PrimaryCta>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      setProxyTestMsg('测通中…');
                      try {
                        const r = await testProxyChannel('scraper', 'https://www.google.com/generate_204');
                        setProxyTestMsg(r.ok ? `连通正常 (${String(r.latency_ms ?? '-')}ms)` : '连通异常');
                      } catch (e) {
                        setProxyTestMsg(e instanceof Error ? e.message : '测通失败');
                      }
                    }}
                  >
                    测通刮削出口
                  </GlassCapsule>
                </div>
                {proxyTestMsg ? <div className="text-[11px] text-[var(--ink)]">{proxyTestMsg}</div> : null}
              </div>
            </div>
          ) : null}

          {/* 3C. 四阶段自动化策略 */}
          {advancedSub === 'automation' ? (
            <div className="pt-3 border-t border-[var(--stroke)] space-y-4 text-xs">
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-2.5">
                {([
                  ['stage1_scrape', '① 自动补全资料'],
                  ['stage2_warmup', '② 封面色卡与本地字幕'],
                  ['stage3_subtitle', '③ 在线自动补中字'],
                  ['stage4_ai', '④ AI 补译与剧情章节'],
                ] as const).map(([field, label]) => (
                  <label key={field} className="p-3 rounded-xl bg-white/[0.03] border border-[var(--stroke)] space-y-1.5">
                    <span className="block text-[11px] text-[var(--text-dim)]">{label}</span>
                    <select
                      value={String(pipeCfg?.[field] || 'immediate')}
                      onChange={async (e) => {
                        await updateIngestPipelineConfig({ [field]: e.target.value });
                        pushToast(`${label} 策略已更新`, 'accent');
                        await refetchPipeCfg();
                      }}
                      className="w-full px-2.5 py-1.5 rounded-lg bg-black/40 border border-[var(--stroke)] text-white"
                    >
                      <option value="immediate" className="bg-[#16131c]">新片入库即时执行</option>
                      <option value="night_only" className="bg-[#16131c]">仅夜间静默执行</option>
                      <option value="off" className="bg-[#16131c]">关闭自动</option>
                    </select>
                  </label>
                ))}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl bg-white/[0.03] border border-[var(--stroke)]">
                <div className="text-[11px] text-[var(--text-dim)]">
                  本地盘按目录修改时间自动检查新增影片
                </div>
                <GlassCapsule
                  size="sm"
                  active={pipeCfg?.auto_scan_enabled !== false}
                  onClick={async () => {
                    const next = !(pipeCfg?.auto_scan_enabled !== false);
                    await updateIngestPipelineConfig({ auto_scan_enabled: next });
                    pushToast(next ? '已开启本地盘定时增量巡检' : '已暂停本地盘定时增量巡检', 'accent');
                    await refetchPipeCfg();
                  }}
                >
                  {pipeCfg?.auto_scan_enabled !== false ? '本地自动巡检：开启中' : '本地自动巡检：已关闭'}
                </GlassCapsule>
              </div>

            </div>
          ) : null}

          {/* 3D. 字段合并优先级（场景预设 + 可读展示） + 文件名广告清洗规则（自定义与内置分离） */}
          {advancedSub === 'fields' ? (() => {
            const customAffixes = affixes.filter((a) => a.source !== 'builtin');
            const builtinAffixes = affixes.filter((a) => a.source === 'builtin');
            const renderAffixTag = (a: (typeof affixes)[number]) => {
              const kindLbl = a.kind === 'suffix' ? '后缀' : a.kind === 'contains' ? '包含' : '前缀';
              const srcLbl = a.source === 'auto' ? '自动' : a.source === 'builtin' ? '内置' : '';
              return (
                <span key={a.id} className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/[0.06] text-[11px] text-white/90 max-w-full">
                  <span className="text-[10px] text-[var(--text-faint)] shrink-0">{kindLbl}</span>
                  <span className="truncate max-w-[220px]" title={a.pattern}>{a.pattern}</span>
                  {srcLbl ? (
                    <span className={`text-[9px] px-1.5 py-0.2 rounded-full shrink-0 ${a.source === 'auto' ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-white/[0.08] text-[var(--text-dim)]'}`}>
                      {srcLbl}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    aria-label={`删除规则 ${a.pattern}`}
                    onClick={async () => {
                      await deleteAffixRule(a.id);
                      await refetchAffix();
                    }}
                    className="text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer shrink-0"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </span>
              );
            };
            return (
              <div className="pt-3 border-t border-[var(--stroke)] space-y-4 text-xs">
                <div className="space-y-2.5">
                  <div>
                    <div className="font-semibold text-white">资料取数偏好</div>
                    <div className="text-[11px] text-[var(--text-faint)]">
                      点选一个策略即可一键生效，无需手敲代码；多源命中时按以下顺序择优采用
                    </div>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                    {FIELD_PRIORITY_PRESETS.map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        disabled={applyingPresetId !== null}
                        onClick={async () => {
                          setApplyingPresetId(preset.id);
                          try {
                            await updateScraperFieldPriority(preset.patch);
                            pushToast(`已切换为「${preset.label}」`, 'accent');
                            await refetchHealth();
                          } catch (e) {
                            pushToast(e instanceof Error ? e.message : '保存偏好失败', 'danger');
                          } finally {
                            setApplyingPresetId(null);
                          }
                        }}
                        className="p-3 rounded-xl border border-[var(--stroke)] bg-white/[0.03] hover:border-[rgba(var(--ink-rgb),0.5)] hover:bg-white/[0.05] text-left space-y-1 cursor-pointer transition-colors disabled:opacity-50"
                      >
                        <div className="font-semibold text-white flex items-center justify-between gap-2">
                          <span>{preset.label}</span>
                          {applyingPresetId === preset.id ? <Loader2 className="w-3 h-3 animate-spin text-[var(--ink)]" /> : null}
                        </div>
                        <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">{preset.desc}</p>
                      </button>
                    ))}
                  </div>

                  {/* 当前各字段前 4 顺位可视化概览 */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                    {Object.entries(FIELD_LABELS).map(([fk, lbl]) => {
                      const items = (fieldDrafts[fk] || '')
                        .split(/[,，\s]+/)
                        .map((s) => s.trim())
                        .filter(Boolean);
                      return (
                        <div key={fk} className="px-3 py-2 rounded-xl bg-white/[0.025] border border-white/[0.06] flex flex-wrap items-center gap-1.5">
                          <span className="text-[11px] text-[var(--text-dim)] shrink-0 mr-1">{lbl}</span>
                          {items.slice(0, 4).map((sid, idx) => (
                            <span key={`${fk}-${sid}-${idx}`} className="inline-flex items-center gap-1 text-[10.5px]">
                              {idx > 0 ? <span className="text-[var(--text-faint)]">›</span> : null}
                              <span className="px-1.5 py-0.5 rounded bg-white/[0.07] text-white/90">
                                {SOURCE_SHORT_NAMES[sid] || sid}
                              </span>
                            </span>
                          ))}
                          {items.length > 4 ? (
                            <span className="text-[10px] text-[var(--text-faint)]">+{items.length - 4}</span>
                          ) : null}
                        </div>
                      );
                    })}
                  </div>

                  {/* 原逗号手敲模式折叠进高级微调，普通用户零打扰 */}
                  <details className="rounded-xl border border-white/[0.07] bg-white/[0.02] px-3 py-2">
                    <summary className="cursor-pointer text-[11px] text-[var(--text-dim)] hover:text-white">
                      逐字段自定义顺序（高级微调）
                    </summary>
                    <div className="mt-3 space-y-2.5">
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                        {Object.entries(FIELD_LABELS).map(([fk, lbl]) => (
                          <label key={fk} className="space-y-1">
                            <span className="text-[11px] text-[var(--text-dim)]">{lbl}</span>
                            <input
                              value={fieldDrafts[fk] || ''}
                              onChange={(e) => setFieldDrafts((p) => ({ ...p, [fk]: e.target.value }))}
                              className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white font-mono text-[11px]"
                            />
                          </label>
                        ))}
                      </div>
                      <div className="flex justify-end">
                        <PrimaryCta
                          size="sm"
                          onClick={async () => {
                            const patch: Record<string, string[]> = {};
                            for (const [k, v] of Object.entries(fieldDrafts)) {
                              const arr = v.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
                              if (arr.length > 0) patch[k] = arr;
                            }
                            await updateScraperFieldPriority(patch);
                            pushToast('字段优先级已保存生效', 'accent');
                            await refetchHealth();
                          }}
                        >
                          <ShieldCheck className="w-3.5 h-3.5" /> 保存自定义顺序
                        </PrimaryCta>
                      </div>
                    </div>
                  </details>
                </div>

                <div className="pt-3 border-t border-[var(--stroke)] space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="font-semibold text-white">
                      文件名广告前后缀 / 噪词清理
                      <span className="ml-2 text-[11px] font-normal text-[var(--text-dim)]">
                        自定义与自动 {customAffixes.length} 条 · 内置 {builtinAffixes.length} 条
                      </span>
                    </div>
                    <GlassCapsule
                      size="sm"
                      disabled={affixDiscovering}
                      onClick={async () => {
                        setAffixDiscovering(true);
                        try {
                          const res = await autoDiscoverAffixRules();
                          pushToast(
                            res.added > 0
                              ? `已自动发现并新增 ${res.added} 条高频广告前后缀规则`
                              : `已巡检 ${res.total_scanned} 个文件名，暂无新的重复广告前后缀`,
                            res.added > 0 ? 'accent' : 'info',
                          );
                          await refetchAffix();
                        } catch (e) {
                          pushToast(e instanceof Error ? e.message : '自动挖掘规则失败', 'danger');
                        } finally {
                          setAffixDiscovering(false);
                        }
                      }}
                    >
                      <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> {affixDiscovering ? '检测中…' : '自动发现新广告词'}
                    </GlassCapsule>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <select
                      value={newAffixKind}
                      onChange={(e) => setNewAffixKind(e.target.value as 'prefix' | 'suffix' | 'contains')}
                      className="px-2.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white text-xs"
                    >
                      <option value="prefix" className="bg-[var(--bg-raised)]">前缀</option>
                      <option value="suffix" className="bg-[var(--bg-raised)]">后缀</option>
                      <option value="contains" className="bg-[var(--bg-raised)]">任意位置</option>
                    </select>
                    <input
                      value={newAffix}
                      onChange={(e) => setNewAffix(e.target.value)}
                      placeholder="添加要剔除的网站前缀、后缀或广告词（如 hhd800.com@、_restored）"
                      className="flex-1 min-w-[220px] px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                    />
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        if (!newAffix.trim()) return;
                        await createAffixRule(newAffix.trim(), newAffixKind);
                        setNewAffix('');
                        pushToast('已添加清洗规则', 'accent');
                        await refetchAffix();
                      }}
                    >
                      添加规则
                    </GlassCapsule>
                  </div>

                  {customAffixes.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5">
                      {customAffixes.map(renderAffixTag)}
                    </div>
                  ) : (
                    <p className="text-[11px] text-[var(--text-faint)]">当前没有自定义广告词规则，已由内置规则自动清理常见网站水印。</p>
                  )}

                  {builtinAffixes.length > 0 ? (
                    <details className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-2">
                      <summary className="cursor-pointer text-[11px] text-[var(--text-dim)] hover:text-white">
                        查看内置清洗规则（{builtinAffixes.length} 条）
                      </summary>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {builtinAffixes.map(renderAffixTag)}
                      </div>
                    </details>
                  ) : null}
                </div>
              </div>
            );
          })() : null}
          </AdvancedFold>}
    </section>
  );
};
