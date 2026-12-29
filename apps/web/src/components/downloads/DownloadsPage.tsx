import { AlternateLinks, RotationPanel } from './RotationPanel';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRightLeft,
  ArrowUp,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clock,
  Download,
  FolderOpen,
  HardDrive,
  Info,
  Link2,
  Loader2,
  Lock,
  MoreHorizontal,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Settings,
  Shield,
  Trash2,
  X,
} from 'lucide-react';
import { LocalCopyManager } from '@/components/admin/LocalCopyManager';
import { changeDownload, chooseTaskFolder, enableDownloadReceiver, listDownloads, remoteCancelDownload, reviewBatchDownloads, TRANSFERS_CHANGED, transfersChanged } from '@/api/downloads';
import { clearFailedLocalCopies, fetchFailedLocalCopyCount } from '@/api/localCopies';
import type {
  BatchChoice,
  Destination,
  DownloadAction,
  DownloadList,
  DownloadProvider,
  DownloadState,
  DownloadTab,
  DownloadTask,
  InstallableReceiver,
  QueueAlert,
  ReviewBatchAction,
} from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { ArrivalLibrary } from './ArrivalLibrary';
import { BatchDestination } from './BatchDestination';
import { RoutePreferences } from './RoutePreferences';
import { ProviderAccess } from './ProviderAccess';
import { ArrivalLink, CompletedTransfers } from './CompletedTransfers';
import {
  QueueAlertPanel,
  RemoteCancelDialog,
  TaskObservationEvidence,
  getRemoteCancelButtonLabel,
} from './QueueEvidence';
import { RetargetTasks } from './RetargetTasks';
import { TaskFolderPicker } from './TaskFolderPicker';
import { TransferIntent } from './TransferIntent';
import { StoredLinks } from './StoredLinks';

const PAGE_SIZE = 30;
const MAX_RETARGET_SELECT = 50;

const TABS: { key: DownloadTab; label: string }[] = [
  { key: 'active', label: '进行中' },
  { key: 'review', label: '待处理' },
];

const ACTION_ORDER: DownloadAction[] = [
  'move_to_backup',
  'mark_arrived',
  'prioritize',
  'normalize',
  'pause',
  'resume',
  'check',
  'cancel',
  'dismiss',
];

const KNOWN_ACTIONS = new Set<DownloadAction>(ACTION_ORDER);

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function dedupeTitleAndKey(
  rawTitle: string,
  rawKey: string,
): { displayCode: string | null; displayTitle: string } {
  const title = rawTitle.trim();
  const key = rawKey.trim().replace(/^RESOURCE:[A-F0-9]{64}$/i, '');

  if (!title && !key) return { displayCode: null, displayTitle: '未命名任务' };
  if (!key) return { displayCode: null, displayTitle: title };
  if (!title) return { displayCode: null, displayTitle: key };
  if (title.toLowerCase() === key.toLowerCase()) {
    return { displayCode: null, displayTitle: title };
  }

  const escapedKey = escapeRegExp(key);
  const leadingPattern = new RegExp(
    `^(?:[\\[【(（]?${escapedKey}[\\]】)）]?)(?:[\\s\\-_:：·/|]+)(.+)$`,
    'i',
  );
  const leadingMatch = title.match(leadingPattern);
  if (leadingMatch && leadingMatch[1].trim()) {
    // Keep a complete filename. Its suffix alone isn't a useful title.
    if (/\.(?:mp4|mkv|m4v|avi|mov|ts|m2ts|webm|wmv|flv|mpg|mpeg|rmvb)$/i.test(title)) {
      return { displayCode: null, displayTitle: title };
    }
    return { displayCode: key, displayTitle: leadingMatch[1].trim() };
  }

  if (title.toLowerCase().includes(key.toLowerCase())) {
    return { displayCode: null, displayTitle: title };
  }

  return { displayCode: key, displayTitle: title };
}

function formatTaskProviderLabel(providerId: string, provider?: DownloadProvider): string {
  const clean = (raw: string) => raw.replace(/\s*[（(]OpenList[)）]/gi, '').trim();
  const trimmedId = providerId.trim();
  const trimmedName = clean(provider?.name ?? '');
  if (trimmedName && trimmedName.toLowerCase() !== trimmedId.toLowerCase()) {
    return trimmedName;
  }
  switch (trimmedId.toLowerCase()) {
    case 'pending':
      return '原选择（等资源）';
    case 'bridge':
      return '旧工具';
    default:
      return trimmedName || trimmedId || '未指定';
  }
}

function getStateMeta(state: DownloadState): {
  label: string;
  actionHint?: string;
  tone: 'gold' | 'danger' | 'neutral' | 'ink';
} {
  switch (state) {
    case 'queued':
      return { label: '排队中', tone: 'neutral' };
    case 'waiting_login':
      return { label: '待登录', actionHint: '点右上角「下载设置」完成账号授权', tone: 'gold' };
    case 'waiting_destination':
      return { label: '待选目录', actionHint: '请选择保存文件夹', tone: 'gold' };
    case 'waiting_quota':
      return { label: '排队等额度', tone: 'neutral' };
    case 'waiting_space':
      return { label: '空间不足', tone: 'gold' };
    case 'waiting_resource':
      return { label: '等待资源', tone: 'gold' };
    case 'sending':
      return { label: '提交中', tone: 'gold' };
    case 'submitted':
      return { label: '排队中', tone: 'gold' };
    case 'running':
      return { label: '下载中', tone: 'gold' };
    case 'downloaded':
      return { label: '待入库', tone: 'gold' };
    case 'completed':
      return { label: '已入库', tone: 'ink' };
    case 'needs_review':
      return {
        label: '待确认',
        actionHint: '点「重新检查」刷新网盘状态',
        tone: 'gold',
      };
    case 'failed':
      return { label: '失败', tone: 'danger' };
    case 'cancelled':
      return { label: '已取消', tone: 'neutral' };
    default:
      return { label: '处理中', tone: 'neutral' };
  }
}

function getActionMeta(action: DownloadAction): {
  label: string;
  busyLabel: string;
  toastSuccess: string;
  title: string;
  tone: 'default' | 'gold' | 'danger';
} {
  switch (action) {
    case 'prioritize':
      return {
        label: '优先',
        busyLabel: '设置中',
        toastSuccess: '已提升优先级',
        title: '提升该任务排队顺序',
        tone: 'gold',
      };
    case 'normalize':
      return {
        label: '恢复优先级',
        busyLabel: '恢复中',
        toastSuccess: '已恢复默认顺序',
        title: '恢复默认排队顺序',
        tone: 'default',
      };
    case 'pause':
      return {
        label: '暂停',
        busyLabel: '暂停中',
        toastSuccess: '已暂停任务',
        title: '暂停当前任务',
        tone: 'default',
      };
    case 'resume':
      return {
        label: '继续',
        busyLabel: '继续中',
        toastSuccess: '已恢复任务',
        title: '继续处理任务',
        tone: 'gold',
      };
    case 'check':
      return {
        label: '重新检查',
        busyLabel: '检查中',
        toastSuccess: '已更新状态',
        title: '重新查询网盘和片库状态',
        tone: 'default',
      };
    case 'cancel':
      return {
        label: '取消',
        busyLabel: '取消中',
        toastSuccess: '已取消任务',
        title: '取消这项待下载任务',
        tone: 'danger',
      };
    case 'dismiss':
      return {
        label: '清除',
        busyLabel: '清除中',
        toastSuccess: '已移出列表（媒体文件未改动）',
        title: '从下载列表中移除这条记录，不删除已有文件',
        tone: 'danger',
      };
    case 'confirm_arrival':
      return {
        label: '确认入库',
        busyLabel: '确认中',
        toastSuccess: '已确认影片入库',
        title: '确认片库中的对应文件已完成入库',
        tone: 'gold',
      };
    case 'mark_arrived':
      return {
        label: '已在库，标为完成',
        busyLabel: '标为完成中',
        toastSuccess: '已标为完成入库',
        title: '你已在片库中看到对应影片时，可直接将此待入库任务标为完成',
        tone: 'gold',
      };
    case 'move_to_backup':
      return {
        label: '转备用网盘',
        busyLabel: '转入中',
        toastSuccess: '已转入备用网盘队列',
        title: '将此任务转入已绑定的备用网盘（如 115）排队下载',
        tone: 'gold',
      };
  }
}

function renderActionIcon(action: DownloadAction, spinning: boolean) {
  if (spinning) return <Loader2 className="h-3.5 w-3.5 animate-spin" />;
  switch (action) {
    case 'move_to_backup':
      return <ArrowRightLeft className="h-3.5 w-3.5" />;
    case 'prioritize':
      return <ArrowUp className="h-3.5 w-3.5" />;
    case 'normalize':
      return <RotateCcw className="h-3.5 w-3.5" />;
    case 'pause':
      return <Pause className="h-3.5 w-3.5" />;
    case 'resume':
      return <Play className="h-3.5 w-3.5" />;
    case 'check':
      return <RefreshCw className="h-3.5 w-3.5" />;
    case 'confirm_arrival':
    case 'mark_arrived':
      return <CheckCircle2 className="h-3.5 w-3.5" />;
    case 'cancel':
    case 'dismiss':
      return <Ban className="h-3.5 w-3.5" />;
  }
}

function normalizeProgress(progress: number | null): number | null {
  if (typeof progress !== 'number' || !Number.isFinite(progress)) return null;
  const clamped = Math.max(0, Math.min(100, progress));
  return Math.round(clamped * 10) / 10;
}

function formatUpdatedAt(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return '';
  const parsed = new Date(trimmed);
  if (Number.isNaN(parsed.getTime())) return trimmed;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${parsed.getMonth() + 1}-${pad(parsed.getDate())} ${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

function formatCheckedAt(ts?: number): string {
  if (typeof ts !== 'number' || !Number.isFinite(ts) || ts <= 0) return '';
  const parsed = new Date(ts * 1000);
  if (Number.isNaN(parsed.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  const nowYear = new Date().getFullYear();
  const prefix = parsed.getFullYear() !== nowYear ? `${parsed.getFullYear()}-` : '';
  return `${prefix}${parsed.getMonth() + 1}-${pad(parsed.getDate())} ${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

function summarizeProviders(data: DownloadList): {
  label: string;
  tone: 'gold' | 'danger' | 'neutral';
  needsSetup: boolean;
} {
  const providers = data.providers;
  const inUseIds = new Set<string>();
  const activeTaskStates = new Set<DownloadState>([
    'queued',
    'waiting_login',
    'waiting_destination',
    'waiting_quota',
    'waiting_space',
    'sending',
    'submitted',
    'running',
  ]);
  for (const t of data.items) {
    if (activeTaskStates.has(t.state) && t.provider.trim()) {
      inUseIds.add(t.provider.trim());
    }
  }
  for (const pid of Object.values(data.routes ?? {})) {
    if (pid?.trim()) inUseIds.add(pid.trim());
  }
  for (const rule of Object.values(data.selection?.routes ?? {})) {
    if (rule?.provider?.trim()) inUseIds.add(rule.provider.trim());
  }
  for (const r of data.edition_routes ?? []) {
    if (r.provider?.trim()) inUseIds.add(r.provider.trim());
  }
  for (const c of data.batch_choices ?? []) {
    if (c.selected?.trim()) inUseIds.add(c.selected.trim());
  }

  let readyCount = 0;
  for (const p of providers) {
    const st = p.state.trim().toLowerCase();
    const defaultDests = p.destinations.filter((d) => !d.custom);
    const hasMissingDest =
      defaultDests.length === 0 || defaultDests.some((d) => !d.name.trim());
    if (st === 'ready' && !hasMissingDest) {
      readyCount += 1;
    }
  }

  // Only flag setup/unavailable globally for providers that are actually in use,
  // or when no provider at all is ready yet.
  const scope = readyCount === 0 ? providers : providers.filter((p) => inUseIds.has(p.id));

  let hasUnavailable = false;
  let hasWaitingLogin = false;
  let hasMissingDest = false;
  let hasSpaceWait = false;
  let hasQuotaWait = false;

  for (const p of scope) {
    const st = p.state.trim().toLowerCase();
    const defaultDests = p.destinations.filter((d) => !d.custom);
    if (st === 'unavailable') hasUnavailable = true;
    else if (st === 'waiting_login') hasWaitingLogin = true;
    else if (st === 'waiting_space') hasSpaceWait = true;
    else if (st === 'waiting_quota') hasQuotaWait = true;

    if (
      st !== 'unavailable' &&
      (defaultDests.length === 0 || defaultDests.some((d) => !d.name.trim()))
    ) {
      hasMissingDest = true;
    }
  }

  if (hasWaitingLogin) return { label: '需要连接服务账号', tone: 'gold', needsSetup: true };
  if (hasMissingDest) return { label: '需选定保存目录', tone: 'gold', needsSetup: true };
  if (hasUnavailable) return { label: '原工具暂不可用', tone: 'danger', needsSetup: false };
  if (hasSpaceWait) return { label: '网盘空间不足', tone: 'gold', needsSetup: false };
  if (hasQuotaWait) {
    return {
      label: readyCount > 0 ? '服务已就绪 · 排队等额度' : '排队等额度',
      tone: 'neutral',
      needsSetup: false,
    };
  }
  return {
    label:
      readyCount === providers.length
        ? `${readyCount} 项服务已就绪`
        : `已就绪 ${readyCount} 项`,
    tone: 'neutral',
    needsSetup: false,
  };
}

type Section = 'cloud' | 'links' | 'local' | 'finished';

function TransferSections({ active, showLinks, showLocal, showFinished, savedCount, cloudCount }: {
  active: Section; showLinks: boolean; showLocal: boolean; showFinished: boolean; savedCount?: number; cloudCount?: number;
}) {
  if (!showLinks && !showLocal && !showFinished) return null;
  const sections = [
    { id: 'cloud', label: '云端下载', icon: Download, shown: true },
    { id: 'local', label: '保存到本地', icon: HardDrive, shown: showLocal },
    { id: 'links', label: '链接收藏', icon: Link2, shown: showLinks },
    { id: 'finished', label: '已完成', icon: CheckCircle2, shown: showFinished },
  ] as const;
  return (
    <nav aria-label="下载位置" className="grid w-full grid-cols-2 gap-1 rounded-2xl border border-[var(--stroke)] p-1 sm:flex sm:w-auto sm:flex-nowrap">
      {sections.map(({ id, label, icon: Icon, shown }) => shown && (
        <Link key={id} to={id === 'cloud' ? '/downloads' : `/downloads?tab=${id}`}
          aria-current={active === id ? 'page' : undefined}
          className={'flex min-h-9 items-center justify-center gap-1.5 whitespace-nowrap rounded-xl px-2.5 text-xs transition-colors lg:px-3 lg:text-sm ' +
            (active === id ? 'bg-[var(--soft)] font-medium text-[var(--ink)]' : 'text-[var(--text-dim)] hover:bg-[var(--hover)]')}>
          <Icon className="size-4 shrink-0" />
          {label}
          {id === 'cloud' && !!cloudCount && (
            <span
              title={`${cloudCount} 笔下载失败待处理`}
              className="text-[11px] font-semibold tabular-nums text-[var(--danger)]"
            >
              {cloudCount > 99 ? '99+' : cloudCount}
            </span>
          )}
          {id === 'links' && !!savedCount && <span className="text-[11px] tabular-nums">{savedCount > 99 ? '99+' : savedCount}</span>}
        </Link>
      ))}
    </nav>
  );
}

type Shelf = { scope: string; enabled: boolean; finished: boolean; count?: number; cloudCount?: number };

export function DownloadsPage({ onBack }: { onBack: () => void }) {
  const { authUser, transportCfg, bossMode, captureSession } = useApp();
  const navigate = useNavigate();
  const { search } = useLocation();
  const scope = `${authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon'}|${transportCfg.serverBase}`;
  const [shelfMeta, setShelfMeta] = useState<Shelf | null>(null);
  const meta = shelfMeta?.scope === scope ? shelfMeta : null;
  const admin = authUser?.role === 'admin';
  const tab = new URLSearchParams(search).get('tab');
  const secondary = (tab === 'local' && admin) || (tab === 'finished' && !!authUser);
  const remember = useCallback((data: DownloadList) => {
    const enabled = data.can_download && data.link_shelf === true;
    const finished = data.can_download && data.completed_view === true;
    const count = data.saved_count;
    const cloudCount = data.review_counts?.failed ?? 0;
    setShelfMeta(prev => prev?.scope === scope && prev.enabled === enabled && prev.finished === finished &&
      prev.count === count && prev.cloudCount === cloudCount ? prev : { scope, enabled, finished, count, cloudCount });
  }, [scope]);
  useEffect(() => {
    if (!secondary || bossMode || meta) return;
    const same = captureSession();
    let current = true;
    listDownloads('active', 0, 1).then(data => {
      if (current && same()) remember(data);
    }).catch(() => {
      if (current && same()) setShelfMeta({ scope, enabled: false, finished: false });
    });
    return () => { current = false; };
  }, [secondary, bossMode, meta, scope, captureSession, remember]);

  if (!secondary) return <CloudDownloads key={scope + ':' + (tab || 'cloud')} onBack={onBack} onShelfMeta={remember} />;
  if (bossMode) return null;
  return (
    <div key={scope} className="mx-auto w-full max-w-screen-2xl space-y-4 px-3 py-4 sm:px-6 sm:py-6">
      <header className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <h1 className="text-2xl font-bold text-white tracking-tight shrink-0">下载中心</h1>
        <TransferSections active={tab === 'local' ? 'local' : 'finished'} showLocal={admin}
          showLinks={!!meta?.enabled} showFinished={!!meta?.finished} savedCount={meta?.count} cloudCount={meta?.cloudCount} />
      </header>
      {tab === 'local' ? <LocalCopyManager onGoSources={() => navigate('/admin?tab=sources')} /> :
        !meta ? <p role="status">正在读取记录…</p> :
        meta.finished ? <CompletedTransfers /> :
        <Link to="/downloads" className="block p-4 text-sm">当前无法查看完成记录，返回下载中心</Link>}
    </div>
  );
}

function CloudDownloads({
  onBack,
  onShelfMeta,
}: {
  onBack: () => void;
  onShelfMeta: (data: DownloadList) => void;
}) {
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);
  const isAdmin = authUser?.role === 'admin';

  const sessionKey = useMemo(() => {
    const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
    const serverAddr = transportCfg.serverBase;
    return `${accountKey}|${serverAddr}`;
  }, [authUser, transportCfg]);

  const navigate = useNavigate();
  const { search: query, key: routeKey } = useLocation();
  const urlParams = new URLSearchParams(query);
  const urlTab = urlParams.get('tab');
  const wantsAddLink = urlParams.get('add') === '1';
  const initial: DownloadTab = urlTab === 'completed' || urlTab === 'review' || urlTab === 'all' ? urlTab : 'active';
  const [tab, setTab] = useState<DownloadTab>(initial);
  const [loadedTab, setLoadedTab] = useState<DownloadTab>(initial);
  const [activeQueue, setActiveQueue] = useState<string | null>(null);
  const [loadedQueue, setLoadedQueue] = useState<string | null>(null);
  const [nowSec, setNowSec] = useState<number>(() => Math.floor(Date.now() / 1000));
  const clockOffset = useRef(0);

  useEffect(() => {
    if (urlTab === 'review') {
      setTab('review');
      setOffset(0);
      setActiveQueue(null);
    }
  }, [urlTab]);
  const [offset, setOffset] = useState<number>(0);
  const [filterText, setFilterText] = useState<string>('');
  const [batchMode, setBatchMode] = useState<boolean>(false);
  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null);
  const [snapshot, setData] = useState<(DownloadList & { session: string }) | null>(null);
  const data = snapshot?.session === sessionKey ? snapshot : null;
  const [loading, setLoading] = useState<boolean>(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<{
    taskId: string;
    action: DownloadAction;
  } | null>(null);
  const [remoteCancelBusyId, setRemoteCancelBusyId] = useState<string | null>(null);
  const [batchReviewBusy, setBatchReviewBusy] = useState<ReviewBatchAction | null>(null);
  const [clearingLocalCopies, setClearingLocalCopies] = useState<boolean>(false);
  const [failedLocalCopyCount, setFailedLocalCopyCount] = useState<number>(0);
  const [confirmDismissFailed, setConfirmDismissFailed] = useState<boolean>(false);
  const [cancelTarget, setCancelTarget] = useState<{ task: DownloadTask; action: 'cancel' | 'dismiss' } | null>(null);
  const [remoteCancelTarget, setRemoteCancelTarget] = useState<DownloadTask | null>(null);
  const [folderTask, setFolderTask] = useState<DownloadTask | null>(null);
  const [retargetTasks, setRetargetTasks] = useState<DownloadTask[] | null>(null);
  const [recoverTask, setRecoverTask] = useState<DownloadTask | null>(null);
  const [selectedRetargetIds, setSelectedRetargetIds] = useState<string[]>([]);
  const [batchEditing, setBatchEditing] = useState<boolean>(false);
  const [arrivalOpenId, setArrivalOpenId] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);
  const shownSettings = useRef<string>('');
  const autoSwitchedToReviewRef = useRef<string>('');
  const anyBusy =
    busyAction !== null ||
    remoteCancelBusyId !== null ||
    batchReviewBusy !== null ||
    clearingLocalCopies;

  const mountedRef = useRef(true);
  const listSeqRef = useRef(0);
  const actionLockRef = useRef(false);
  const tabRef = useRef<DownloadTab>(tab);
  const offsetRef = useRef<number>(offset);
  const activeQueueRef = useRef<string | null>(activeQueue);
  const prevSessionKeyRef = useRef(sessionKey);
  const settingsSectionRef = useRef<HTMLElement | null>(null);
  const onShelfMetaRef = useRef(onShelfMeta);
  onShelfMetaRef.current = onShelfMeta;
  tabRef.current = tab;
  offsetRef.current = offset;
  activeQueueRef.current = activeQueue;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      listSeqRef.current += 1;
    };
  }, []);

  // Close transient confirm dialog and collapse settings on privacy mask, session change, or sign-out.
  useEffect(() => {
    if (isBossMode || !authUser) {
      setCancelTarget(null);
      setRemoteCancelTarget(null);
      setActiveQueue(null);
      setFolderTask(null);
      setRetargetTasks(null);
      setRecoverTask(null);
      setSelectedRetargetIds([]);
      setArrivalOpenId(null);
      setSettingsOpen(false);
    }
    if (prevSessionKeyRef.current !== sessionKey) {
      prevSessionKeyRef.current = sessionKey;
      setCancelTarget(null);
      setRemoteCancelTarget(null);
      setActiveQueue(null);
      setFolderTask(null);
      setRetargetTasks(null);
      setRecoverTask(null);
      setSelectedRetargetIds([]);
      setArrivalOpenId(null);
      setSettingsOpen(false);
    }
  }, [isBossMode, authUser, sessionKey]);

  useEffect(() => {
    setSelectedRetargetIds([]);
    setArrivalOpenId(null);
    setConfirmDismissFailed(false);
  }, [tab, offset, activeQueue]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden) {
        setCancelTarget(null);
        setRemoteCancelTarget(null);
        setFolderTask(null);
        setRetargetTasks(null);
        setRecoverTask(null);
        setSelectedRetargetIds([]);
        setArrivalOpenId(null);
      }
    };
    const onPageHide = () => {
      setCancelTarget(null);
      setRemoteCancelTarget(null);
      setFolderTask(null);
      setRetargetTasks(null);
      setRecoverTask(null);
      setSelectedRetargetIds([]);
      setArrivalOpenId(null);
    };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', onPageHide);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', onPageHide);
    };
  }, []);

  useEffect(() => {
    if (!cancelTarget && !settingsOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !anyBusy) {
        if (cancelTarget) {
          setCancelTarget(null);
        } else if (settingsOpen) {
          setSettingsOpen(false);
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [cancelTarget, settingsOpen, anyBusy]);

  const fetchList = useCallback(
    async (
      targetTab: DownloadTab,
      targetOffset: number,
      options?: {
        allowRewind?: boolean;
        showToastOnError?: boolean;
        silent?: boolean;
        queue?: string | null;
      },
    ) => {
      if (!authUser) return;
      const isSameSession = captureSession();
      const seq = ++listSeqRef.current;
      const targetQueue =
        (targetTab === 'active' || targetTab === 'review')
          ? options?.queue !== undefined
            ? options.queue
            : activeQueueRef.current
          : null;

      if (!options?.silent) {
        setLoading(true);
        setLoadError(null);
      }

      try {
        const res = await listDownloads(
          targetTab,
          targetOffset,
          PAGE_SIZE,
          targetQueue ?? undefined,
        );
        if (!mountedRef.current || !isSameSession() || seq !== listSeqRef.current) return;

        if (
          options?.allowRewind !== false &&
          targetOffset > 0 &&
          res.items.length === 0 &&
          res.total > 0
        ) {
          const safeOffset = Math.floor((res.total - 1) / PAGE_SIZE) * PAGE_SIZE;
          if (safeOffset !== targetOffset) {
            setOffset(safeOffset);
            return;
          }
        }

        const now = Math.floor(Date.now() / 1000);
        clockOffset.current = typeof res.server_time === 'number' ? res.server_time - now : 0;
        setNowSec(now + clockOffset.current);
        setData({ ...res, session: sessionKey });
        onShelfMetaRef.current(res);
        setLoadedTab(targetTab);
        setLoadedQueue(targetQueue);
        setLoadError(null);
      } catch {
        if (!mountedRef.current || !isSameSession() || seq !== listSeqRef.current) return;
        if (targetQueue) {
          setActiveQueue(null);
          setOffset(0);
          return;
        }
        const msg = '获取下载列表失败，请稍后手动刷新。';
        setLoadError(msg);
        if (options?.showToastOnError) {
          pushToast(msg, 'danger');
        }
      } finally {
        if (mountedRef.current && seq === listSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [authUser, captureSession, pushToast, sessionKey],
  );

  useEffect(() => {
    if (!authUser) {
      setData(null);
      setLoadError(null);
      setLoading(false);
      return;
    }
    void fetchList(tab, offset, {
      allowRewind: true,
      showToastOnError: false,
      queue: tab === 'active' || tab === 'review' ? activeQueue : null,
    });
  }, [authUser, sessionKey, tab, offset, activeQueue, fetchList]);

  // 首次进入下载中心（未显式指定 Tab）时，若进行中为 0 且有待处理任务，自动定位到「待处理」。
  useEffect(() => {
    if (!data || urlTab || tab !== 'active') return;
    const key = `${sessionKey}|${routeKey}`;
    if (autoSwitchedToReviewRef.current === key) return;
    autoSwitchedToReviewRef.current = key;
    if ((data.counts.active ?? 0) === 0 && (data.counts.review ?? 0) > 0) {
      setTab('review');
      setOffset(0);
      setActiveQueue(null);
    }
  }, [data, urlTab, tab, sessionKey, routeKey]);

  const refreshFailedLocalCopies = useCallback(async (signal?: AbortSignal) => {
    if (!isAdmin || !authUser || isBossMode || transportCfg.mode === 'demo') {
      setFailedLocalCopyCount(0);
      return;
    }
    const count = await fetchFailedLocalCopyCount(signal);
    if (mountedRef.current && !signal?.aborted) {
      setFailedLocalCopyCount(count);
    }
  }, [isAdmin, authUser, isBossMode, transportCfg.mode]);

  useEffect(() => {
    const controller = new AbortController();
    void refreshFailedLocalCopies(controller.signal);
    const onChanged = () => {
      if (!document.hidden) void refreshFailedLocalCopies();
    };
    window.addEventListener(TRANSFERS_CHANGED, onChanged);
    return () => {
      controller.abort();
      window.removeEventListener(TRANSFERS_CHANGED, onChanged);
    };
  }, [sessionKey, refreshFailedLocalCopies]);

  const activeQueueAlerts = useMemo(() => {
    if (isBossMode || tab !== 'active' || !Array.isArray(data?.queue_alerts)) return [];
    const seen = new Map<string, QueueAlert>();
    for (const alert of data.queue_alerts) {
      const key = typeof alert.key === 'string' ? alert.key.trim() : '';
      if (!key) continue;
      if (
        typeof alert.expires_at !== 'number' ||
        !Number.isFinite(alert.expires_at) ||
        alert.expires_at <= nowSec
      ) {
        continue;
      }
      const existing = seen.get(key);
      if (!existing || alert.observed_at > existing.observed_at) {
        seen.set(key, { ...alert, key });
      }
    }
    return Array.from(seen.values());
  }, [data?.queue_alerts, isBossMode, tab, nowSec]);

  useEffect(() => {
    if (activeQueueAlerts.length === 0) return;
    const earliest = Math.min(...activeQueueAlerts.map((a) => a.expires_at));
    const delayMs = Math.max(
      250,
      Math.min(2_147_000_000, (earliest - Date.now() / 1000 - clockOffset.current) * 1000 + 250),
    );
    const timer = window.setTimeout(() => {
      setNowSec(Math.floor(Date.now() / 1000) + clockOffset.current);
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [activeQueueAlerts]);

  useEffect(() => {
    if (!activeQueue) return;
    if (tab === 'review' && activeQueue.startsWith('review-') && !isBossMode && authUser) return;
    if (tab !== 'active' || isBossMode || !authUser) {
      setActiveQueue(null);
      return;
    }
    if (data && loadedTab === 'active' && !loading) {
      const stillValid = activeQueue.startsWith('group-') || activeQueueAlerts.some((a) => a.key === activeQueue);
      if (!stillValid) {
        setActiveQueue(null);
        setOffset(0);
      }
    }
  }, [activeQueue, activeQueueAlerts, authUser, data, isBossMode, loadedTab, loading, tab]);

  // Refresh the host's queue, never a provider or a login ticket. Leave
  // confirmations, background tabs and account selection undisturbed.
  useEffect(() => {
    if (!authUser || !data || loading || isBossMode || cancelTarget || remoteCancelTarget || folderTask || retargetTasks || recoverTask || batchEditing || arrivalOpenId || anyBusy ||
        settingsOpen || tab !== loadedTab || (tab === 'active' || tab === 'review' ? activeQueue !== loadedQueue : loadedQueue !== null) || (!data.dispatch_enabled && !data.edition_dispatch?.length && !data.selection)) return;
    const active = data.items.some(t => !t.paused && !t.migration_hold &&
      ['queued', 'sending', 'submitted', 'running', 'downloaded'].includes(t.state) &&
      (data.dispatch_enabled || !!t.target_mark || !!data.selection));
    const due = data.edition_check_in;
    if (!active && typeof due !== 'number') return;
    const delay = loadError ? 60 : active ? 15 : Math.min(300, Math.max(0, due ?? 300)) + 18;
    let timer: number | undefined;
    let requested = false;
    const refresh = () => {
      if (requested || document.hidden || actionLockRef.current || !mountedRef.current) return;
      requested = true;
      void fetchList(tabRef.current, offsetRef.current, { silent: true });
    };
    const onVisibility = () => {
      window.clearTimeout(timer);
      if (!document.hidden) refresh();
    };
    if (!document.hidden) timer = window.setTimeout(refresh, delay * 1000);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [authUser, data, tab, loadedTab, activeQueue, loadedQueue, loading, loadError, isBossMode, anyBusy, cancelTarget,
      remoteCancelTarget, folderTask, retargetTasks, recoverTask, batchEditing, arrivalOpenId, settingsOpen, fetchList]);

  const handleManualRefresh = useCallback(() => {
    if (!authUser || actionLockRef.current) return;
    void fetchList(tabRef.current, offsetRef.current, {
      allowRewind: true,
      showToastOnError: true,
    });
  }, [authUser, fetchList]);

  const handleSilentRefresh = useCallback(() => {
    if (!authUser || actionLockRef.current) return;
    void fetchList(tabRef.current, offsetRef.current, {
      allowRewind: true,
      showToastOnError: false,
      silent: true,
    });
  }, [authUser, fetchList]);

  useEffect(() => {
    const reload = () => {
      if (!document.hidden && !isBossMode && !cancelTarget && !remoteCancelTarget && !actionLockRef.current) {
        void fetchList(tabRef.current, offsetRef.current, { silent: true });
      }
    };
    window.addEventListener(TRANSFERS_CHANGED, reload);
    return () => window.removeEventListener(TRANSFERS_CHANGED, reload);
  }, [fetchList, cancelTarget, remoteCancelTarget, isBossMode]);

  const handleSelectTab = useCallback(
    (nextTab: DownloadTab) => {
      if (actionLockRef.current) return;
      if (nextTab === tabRef.current) {
        if (activeQueueRef.current !== null) {
          setActiveQueue(null);
          setOffset(0);
          return;
        }
        if (offsetRef.current !== 0) {
          setOffset(0);
        } else {
          void fetchList(nextTab, 0, { allowRewind: true, showToastOnError: true });
        }
        return;
      }
      setActiveQueue(null);
      setTab(nextTab);
      setOffset(0);
    },
    [fetchList],
  );

  const handleSelectQueue = useCallback((queueKey: string) => {
    if (actionLockRef.current) return;
    setTab(queueKey.startsWith('review-') ? 'review' : 'active');
    setActiveQueue(queueKey);
    setOffset(0);
  }, []);

  const handleClearQueue = useCallback(() => {
    if (actionLockRef.current) return;
    setActiveQueue(null);
    setOffset(0);
  }, []);

  const handleProviderUpdated = useCallback((updated: DownloadProvider) => {
    setData((prev) => {
      if (!prev) return prev;
      const exists = prev.providers.some((p) => p.id === updated.id);
      const nextProviders = exists
        ? prev.providers.map((p) => (p.id === updated.id ? updated : p))
        : [...prev.providers, updated];
      return { ...prev, providers: nextProviders };
    });
    // Credentials and folder bindings can also advance multiple tasks and
    // invalidate their revisions. Fetch the latest tab, not the one at login.
    transfersChanged();
  }, []);

  const [focusProvider, setFocusProvider] = useState<{ id: string; token: number } | null>(null);
  const [confirmEnable, setConfirmEnable] = useState<InstallableReceiver | null>(null);
  const [enablingId, setEnablingId] = useState<string | null>(null);

  useEffect(() => {
    setFocusProvider(null);
    setConfirmEnable(null);
  }, [sessionKey, isBossMode]);

  const handleConfirmEnableReceiver = useCallback(async () => {
    if (!isAdmin || !authUser || !confirmEnable || actionLockRef.current || enablingId) return;
    const target = confirmEnable;
    const isSameSession = captureSession();
    actionLockRef.current = true;
    setEnablingId(target.id);
    try {
      await enableDownloadReceiver(target.id);
      if (!mountedRef.current || !isSameSession()) return;
      setConfirmEnable(null);
      pushToast(`已启用「${target.name}」，请继续连接本人账号并选择保存目录`, 'accent');
      transfersChanged();
      await fetchList(tabRef.current, offsetRef.current, {
        allowRewind: true,
        showToastOnError: false,
      });
    } catch {
      if (!mountedRef.current || !isSameSession()) return;
      pushToast('启用接收插件失败，请刷新后重试', 'danger');
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) setEnablingId(null);
    }
  }, [isAdmin, authUser, confirmEnable, enablingId, captureSession, pushToast, fetchList]);

  const handleOpenSettingsPanel = useCallback(() => {
    setSettingsOpen(true);
    settingsSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, []);

  const handleOpenProviderSettings = useCallback((providerId: string) => {
    setSettingsOpen(true);
    if (providerId.trim()) {
      setFocusProvider((prev) => ({ id: providerId, token: (prev?.token ?? 0) + 1 }));
    } else {
      settingsSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, []);

  useEffect(() => {
    if (!data?.can_download || isBossMode || shownSettings.current === routeKey ||
        new URLSearchParams(query).get('settings') !== '1') return;
    shownSettings.current = routeKey;
    setSettingsOpen(true);
    const frame = window.requestAnimationFrame(() =>
      settingsSectionRef.current?.scrollIntoView({ block: 'start' }));
    return () => window.cancelAnimationFrame(frame);
  }, [routeKey, query, data?.can_download, isBossMode]);

  const executeTaskAction = useCallback(
    async (task: DownloadTask, action: DownloadAction) => {
      if (!authUser || actionLockRef.current) return;
      const isSameSession = captureSession();

      // Invalidate any earlier list request so stale snapshots cannot overwrite this mutation.
      listSeqRef.current += 1;
      actionLockRef.current = true;
      setBusyAction({ taskId: task.task_id, action });

      try {
        const updated = await changeDownload(task, action);
        if (!mountedRef.current || !isSameSession()) return;
        transfersChanged();

        setData((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            items: prev.items.map((item) =>
              item.task_id === updated.task_id ? updated : item,
            ),
          };
        });
        if (action === 'cancel' || action === 'dismiss') {
          setCancelTarget(null);
        }

        const meta = getActionMeta(action);
        const toastMsg =
          action === 'check' && updated.state === 'completed' && updated.receipt_uncertain === true
            ? updated.remote_outcome === 'failed'
              ? '目标版本已入库 · 网盘回报失败，未重发'
              : updated.remote_outcome === 'downloaded'
                ? '目标版本已入库，网盘也已确认下载完成'
                : '目标版本已入库 · 网盘回执未确认，未重发'
            : action === 'check' && updated.state === 'needs_review'
              ? updated.auto_check === true
                ? '暂未确认入库，新文件入库后会自动核对，未重发'
                : '暂未确认入库，未重发'
              : meta.toastSuccess;
        pushToast(toastMsg, action === 'cancel' || action === 'dismiss' ? 'info' : 'accent');
      } catch {
        if (!mountedRef.current || !isSameSession()) return;
        pushToast('操作未完成，请刷新列表核对最新状态', 'danger');
      } finally {
        actionLockRef.current = false;
        if (mountedRef.current) {
          setBusyAction(null);
        }
      }

      if (mountedRef.current && isSameSession()) {
        await fetchList(tabRef.current, offsetRef.current, {
          allowRewind: true,
          showToastOnError: false,
        });
      }
    },
    [authUser, captureSession, pushToast, fetchList],
  );

  const handleTaskActionClick = useCallback(
    (task: DownloadTask, action: DownloadAction) => {
      if (actionLockRef.current) return;
      if (action === 'cancel' || action === 'dismiss') {
        setCancelTarget({ task, action });
        return;
      }
      void executeTaskAction(task, action);
    },
    [executeTaskAction],
  );

  const executeReviewBatch = useCallback(
    async (action: ReviewBatchAction) => {
      if (!authUser || actionLockRef.current || isBossMode || transportCfg.mode === 'demo') return;
      const isSameSession = captureSession();
      listSeqRef.current += 1;
      actionLockRef.current = true;
      setBatchReviewBusy(action);
      setConfirmDismissFailed(false);
      try {
        const res = await reviewBatchDownloads(action);
        if (!mountedRef.current || !isSameSession()) return;
        transfersChanged();
        if (action === 'recheck_all') {
          const parts: string[] = [];
          if (res.completed) parts.push(`${res.completed} 条已入库`);
          if (res.failed) parts.push(`${res.failed} 条明确失败`);
          if (res.still_review) parts.push(`${res.still_review} 条仍待核对`);
          if (res.arrival_candidates) parts.push(`${res.arrival_candidates} 条可一键确认入库`);
          pushToast(
            parts.length > 0 ? `核对完成：${parts.join('，')}` : '已完成核对，暂无状态变化',
            'accent',
          );
        } else if (action === 'confirm_arrivals') {
          pushToast(
            res.confirmed ? `已确认 ${res.confirmed} 部影片入库` : '暂无可一键确认的入库文件',
            'accent',
          );
        } else if (action === 'move_to_backup') {
          pushToast(
            res.moved ? `已将 ${res.moved} 条失败任务转入备用网盘队列` : '暂无可转入备用网盘的任务',
            'accent',
          );
        } else if (action === 'reconcile_owned') {
          const reconciled = res.reconciled ?? res.dismissed ?? 0;
          pushToast(
            reconciled
              ? `已核销 ${reconciled} 条片库已在线记录（影片文件未改动）`
              : '暂无可核销的已入库记录',
            'accent',
          );
        } else {
          pushToast(
            res.dismissed ? `已清理 ${res.dismissed} 条失败记录（媒体文件未改动）` : '暂无可清理的失败记录',
            'info',
          );
        }
      } catch {
        if (!mountedRef.current || !isSameSession()) return;
        pushToast('批量处理未完成，请刷新后重试', 'danger');
      } finally {
        actionLockRef.current = false;
        if (mountedRef.current) setBatchReviewBusy(null);
      }
      if (mountedRef.current && isSameSession()) {
        await fetchList(tabRef.current, offsetRef.current, {
          allowRewind: true,
          showToastOnError: false,
        });
      }
    },
    [authUser, isBossMode, transportCfg.mode, captureSession, pushToast, fetchList],
  );

  const handleClearFailedLocalCopies = useCallback(async () => {
    if (!isAdmin || !authUser || actionLockRef.current || isBossMode || transportCfg.mode === 'demo') return;
    const isSameSession = captureSession();
    actionLockRef.current = true;
    setClearingLocalCopies(true);
    try {
      const res = await clearFailedLocalCopies();
      if (!mountedRef.current || !isSameSession()) return;
      transfersChanged();
      pushToast(
        res.cleared > 0
          ? `已清除 ${res.cleared} 条本地转存失败记录（未删除任何影片文件）`
          : '暂无可清除的本地转存失败记录',
        'accent',
      );
      await refreshFailedLocalCopies();
    } catch {
      if (!mountedRef.current || !isSameSession()) return;
      pushToast('清除本地转存失败记录未完成，请稍后重试', 'danger');
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) setClearingLocalCopies(false);
    }
  }, [isAdmin, authUser, isBossMode, transportCfg.mode, captureSession, pushToast, refreshFailedLocalCopies]);

  const executeRemoteCancel = useCallback(
    async (task: DownloadTask) => {
      if (
        !authUser ||
        isBossMode ||
        transportCfg.mode === 'demo' ||
        !data?.can_download ||
        actionLockRef.current
      ) {
        return;
      }
      const cap = task.remote_cancel;
      if (
        !cap ||
        (cap.scope !== 'intermediate' && cap.scope !== 'cloud') ||
        typeof cap.confirmation !== 'string' ||
        !cap.confirmation.trim()
      ) {
        return;
      }

      const isSameSession = captureSession();
      listSeqRef.current += 1;
      actionLockRef.current = true;
      setRemoteCancelBusyId(task.task_id);

      try {
        const updated = await remoteCancelDownload(task, cap.confirmation);
        if (!mountedRef.current || !isSameSession()) return;
        transfersChanged();

        setData((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            items: prev.items.map((item) =>
              item.task_id === updated.task_id ? updated : item,
            ),
          };
        });
        setRemoteCancelTarget(null);

        const toastMsg =
          updated.cancel_status === 'confirmed'
            ? '远端已确认取消（未删除文件，不保证立即释放空位）'
            : updated.cancel_status === 'pending'
              ? '已提交远端取消请求，当前仅可核对状态，不保证已释放空位'
              : updated.cancel_status === 'unknown'
                ? '远端取消结果暂不明确，请稍后核对状态'
                : '已提交远端取消请求，请核对最新状态';
        pushToast(toastMsg, 'info');
      } catch {
        if (!mountedRef.current || !isSameSession()) return;
        setRemoteCancelTarget(null);
        pushToast('暂时无法确认取消结果，请核对原任务。', 'danger');
      } finally {
        actionLockRef.current = false;
        if (mountedRef.current) {
          setRemoteCancelBusyId(null);
        }
      }

      if (mountedRef.current && isSameSession()) {
        await fetchList(tabRef.current, offsetRef.current, {
          allowRewind: true,
          showToastOnError: false,
        });
      }
    },
    [authUser, isBossMode, transportCfg.mode, data?.can_download, captureSession, pushToast, fetchList],
  );

  const handleChooseTaskFolder = useCallback(
    async (folder: Destination): Promise<boolean> => {
      if (!authUser || !folderTask || actionLockRef.current || isBossMode) return false;
      const target = folderTask;
      const isSameSession = captureSession();

      listSeqRef.current += 1;
      actionLockRef.current = true;
      let succeeded = false;
      try {
        const updated = await chooseTaskFolder(target, folder);
        if (!mountedRef.current || !isSameSession()) return false;
        transfersChanged();
        setData((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            items: prev.items.map((item) =>
              item.task_id === updated.task_id ? updated : item,
            ),
          };
        });
        setFolderTask(null);
        pushToast('已为该任务选定文件夹', 'accent');
        succeeded = true;
      } catch {
        if (mountedRef.current && isSameSession()) {
          pushToast('设置文件夹未完成，请刷新列表后重试', 'danger');
        }
        return false;
      } finally {
        actionLockRef.current = false;
      }

      if (succeeded && mountedRef.current && isSameSession()) {
        await fetchList(tabRef.current, offsetRef.current, {
          allowRewind: true,
          showToastOnError: false,
        });
      }
      return succeeded;
    },
    [authUser, folderTask, isBossMode, captureSession, pushToast, fetchList],
  );

  const providerMap = useMemo(() => {
    const map = new Map<string, DownloadProvider>();
    if (data?.providers) {
      for (const provider of data.providers) {
        map.set(provider.id, provider);
      }
    }
    return map;
  }, [data]);

  const handleBatchChoiceUpdated = useCallback((updated: BatchChoice) => {
    setData((prev) => {
      if (!prev || !Array.isArray(prev.batch_choices)) return prev;
      return {
        ...prev,
        batch_choices: prev.batch_choices.map((item) =>
          item.id === updated.id ? updated : item,
        ),
      };
    });
  }, []);

  const providerSummary = useMemo(
    () => (data && data.providers.length > 0 ? summarizeProviders(data) : null),
    [data],
  );

  const hasMigrationHold = useMemo(
    () => Boolean(data?.items.some((item) => item.migration_hold)),
    [data],
  );

  const retargetEnabled = Boolean(data?.retarget) && !isBossMode;

  const pageRetargetableTasks = useMemo(() => {
    if (!data?.retarget || isBossMode) return [];
    const seen = new Set<string>();
    const list: DownloadTask[] = [];
    for (const t of data.items) {
      const id = t.task_id.trim();
      if (
        (t.state === 'completed' && t.receipt_uncertain === true) ||
        (t.state === 'needs_review' && t.can_recover === true) ||
        t.cancel_status === 'pending' ||
        t.cancel_status === 'unknown' ||
        !t.can_retarget ||
        !id ||
        seen.has(id)
      ) continue;
      seen.add(id);
      list.push(t);
      if (list.length >= MAX_RETARGET_SELECT) break;
    }
    return list;
  }, [data, isBossMode]);

  const selectedRetargetTasks = useMemo(() => {
    if (!data?.retarget || isBossMode || selectedRetargetIds.length === 0) return [];
    const wanted = new Set(selectedRetargetIds);
    const seen = new Set<string>();
    const list: DownloadTask[] = [];
    for (const t of data.items) {
      const id = t.task_id.trim();
      if (!id || !wanted.has(id) || seen.has(id)) continue;
      seen.add(id);
      list.push(t);
      if (list.length >= MAX_RETARGET_SELECT) break;
    }
    return list;
  }, [data, isBossMode, selectedRetargetIds]);

  const toggleRetargetSelect = useCallback((taskId: string) => {
    setSelectedRetargetIds((prev) => {
      if (prev.includes(taskId)) return prev.filter((id) => id !== taskId);
      if (prev.length >= MAX_RETARGET_SELECT) return prev;
      return [...prev, taskId];
    });
  }, []);

  const totalItems = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(totalItems / PAGE_SIZE));
  const currentPage = Math.min(totalPages, Math.floor(offset / PAGE_SIZE) + 1);
  const rangeStart = totalItems === 0 ? 0 : offset + 1;
  const rangeEnd = Math.min(totalItems, offset + (data?.items.length ?? 0));

  if (!authUser) {
    return (
      <div className="min-h-screen bg-[var(--bg-root)] text-[var(--text-primary)]">
        <div className="mx-auto w-full max-w-screen-2xl px-3 py-6 sm:px-6">
          <div className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-6 text-center space-y-4">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-[var(--stroke)] bg-[var(--soft)] text-[var(--gold)]">
              <Lock className="h-5 w-5" />
            </div>
            <div className="space-y-1">
              <h1 className="text-lg font-semibold text-[var(--ink)]">请先登录</h1>
              <p className="text-sm text-[var(--text-dim)]">登录后可查看本人后台下载任务。</p>
            </div>
            <button
              type="button"
              onClick={onBack}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-2 text-sm font-medium text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>返回</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  const canDownload = Boolean(data?.can_download);
  const linkShelfEnabled = Boolean(data?.can_download && data?.link_shelf === true);
  const isLinksView = urlTab === 'links' && linkShelfEnabled;
  const showOnboarding = Boolean(
    data &&
      data.can_download &&
      !isLinksView &&
      !isBossMode && linkShelfEnabled && data.counts.all === 0 && (data.saved_count ?? 0) === 0 &&
      !data.batch_choices?.length && !data.providers.some(p =>
        ['ready', 'waiting_quota', 'waiting_space'].includes(p.state) && p.destinations.some(d => d.name)),
  );

  return (
    <div className="min-h-screen bg-[var(--bg-root)] text-[var(--text-primary)]">
      <div className="mx-auto w-full max-w-screen-2xl space-y-3.5 px-3 py-4 sm:space-y-4 sm:px-6 sm:py-6">
        {/* Clean open page header */}
        <header className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
          <div className="flex items-center justify-between gap-3">
            <h1 className="text-2xl font-bold text-white tracking-tight shrink-0">下载中心</h1>
            {canDownload && !isLinksView && !showOnboarding && (
              <div className="flex items-center gap-1.5 xl:hidden">
                <button
                  type="button"
                  aria-expanded={settingsOpen}
                  onClick={() => setSettingsOpen((prev) => !prev)}
                  className="inline-flex h-8 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-xl border border-white/[0.08] bg-white/[0.04] px-2.5 text-xs font-medium text-white/90"
                >
                  <Settings className="h-3.5 w-3.5" />
                  <span>设置</span>
                </button>
                <button
                  type="button"
                  disabled={loading || anyBusy}
                  aria-label="刷新下载队列"
                  onClick={handleManualRefresh}
                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.04] text-white/80 disabled:opacity-50"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
                </button>
              </div>
            )}
          </div>

          {(isAdmin || canDownload) && (
            <div className="flex min-w-0 flex-wrap xl:flex-nowrap items-center justify-end gap-2">
              {(isAdmin || linkShelfEnabled) && (
                <TransferSections
                  active={isLinksView ? 'links' : 'cloud'}
                  showLinks={linkShelfEnabled}
                  showFinished={Boolean(data?.completed_view)}
                  showLocal={isAdmin}
                  savedCount={data?.saved_count}
                  cloudCount={data?.review_counts?.failed ?? 0}
                />
              )}
              {canDownload && !isLinksView && !showOnboarding && (
                <div className="hidden xl:flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    aria-expanded={settingsOpen}
                    onClick={() => setSettingsOpen((prev) => !prev)}
                    className="inline-flex h-9 shrink-0 whitespace-nowrap items-center justify-center gap-1.5 rounded-xl border px-3 text-xs font-medium transition-colors cursor-pointer"
                    style={
                      settingsOpen || providerSummary?.needsSetup
                        ? {
                            borderColor: 'color-mix(in srgb, var(--gold) 50%, transparent)',
                            backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                            color: 'var(--gold)',
                          }
                        : {
                            borderColor: 'rgba(255,255,255,0.09)',
                            backgroundColor: 'rgba(255,255,255,0.04)',
                            color: 'var(--text-primary)',
                          }
                    }
                  >
                    <Settings className="h-3.5 w-3.5" />
                    <span>下载设置</span>
                    {providerSummary?.needsSetup && (
                      <span className="h-1.5 w-1.5 rounded-full bg-[var(--gold)]" aria-hidden="true" />
                    )}
                  </button>
                  <button
                    type="button"
                    disabled={loading || anyBusy}
                    aria-label="刷新下载队列"
                    title="刷新队列"
                    onClick={handleManualRefresh}
                    className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-white/[0.09] bg-white/[0.04] text-[var(--text-primary)] hover:bg-white/[0.08] disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
                  </button>
                </div>
              )}
            </div>
          )}
        </header>

        {/* Initial loading */}
        {loading && !data && (
          <div className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] px-6 py-14 text-center">
            <Loader2 className="h-6 w-6 animate-spin text-[var(--gold)]" />
            <p className="text-sm text-[var(--text-dim)]">正在加载下载任务...</p>
          </div>
        )}

        {/* Initial fatal error */}
        {!loading && !data && loadError && (
          <div className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-6 text-center space-y-3">
            <AlertTriangle className="mx-auto h-6 w-6 text-[var(--danger)]" />
            <p className="text-sm text-[var(--text-primary)]">{loadError}</p>
            <button
              type="button"
              onClick={handleManualRefresh}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl bg-[var(--gold)] px-4 py-2 text-xs font-semibold text-[var(--bg-root)] sm:text-sm"
            >
              <RefreshCw className="h-4 w-4" />
              <span>手动刷新</span>
            </button>
          </div>
        )}

        {/* Unauthorized state: no action entries rendered */}
        {data && !data.can_download && (
          <div
            role="status"
            className="flex items-start gap-3 rounded-2xl border px-4 py-5"
            style={{
              borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
              backgroundColor: 'color-mix(in srgb, var(--danger) 8%, transparent)',
            }}
          >
            <Lock className="mt-0.5 h-5 w-5 shrink-0 text-[var(--danger)]" />
            <div className="space-y-1 min-w-0">
              <h2 className="text-sm font-semibold text-[var(--ink)]">当前账号暂无下载权限</h2>
              <p className="text-xs text-[var(--text-dim)]">
                如需使用下载中心，请联系管理员为当前账号开通权限。
              </p>
            </div>
          </div>
        )}

        {/* Authorized content */}
        {data && data.can_download && (
          <>
            {loadError && (
              <div
                role="alert"
                className="flex flex-col gap-2 rounded-xl border px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
                style={{
                  color: 'var(--danger)',
                  borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                  backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                }}
              >
                <div className="flex items-start gap-2 min-w-0">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    刷新失败，已保留
                    {loadedTab !== tab
                      ? `「${TABS.find((t) => t.key === loadedTab)?.label ?? ''}」`
                      : ''}
                    原有列表，请手动刷新重试。
                  </span>
                </div>
                <button
                  type="button"
                  disabled={loading || anyBusy}
                  onClick={handleManualRefresh}
                  className="inline-flex min-h-[32px] shrink-0 items-center justify-center gap-1 rounded-lg border px-3 py-1 text-xs font-medium disabled:opacity-50"
                  style={{
                    borderColor: 'color-mix(in srgb, var(--danger) 45%, transparent)',
                    backgroundColor: 'var(--card)',
                    color: 'var(--danger)',
                  }}
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
                  <span>手动刷新</span>
                </button>
              </div>
            )}

            {!isBossMode && !isLinksView && data.schedule && (
              <RotationPanel schedule={data.schedule} active={activeQueue} busy={loading || anyBusy}
                onPick={handleSelectQueue} clear={handleClearQueue} refresh={handleManualRefresh} />
            )}
            {/* Only show notice when privacy mask is active or a provider needs setup */}
            {!isLinksView && !showOnboarding && (providerSummary?.needsSetup || isBossMode) && (
              <div className="space-y-1.5">
                {providerSummary?.needsSetup && !isBossMode && (
                  <div
                    role="note"
                    className="flex items-center justify-between gap-2 rounded-xl border px-3.5 py-2 text-xs"
                    style={{
                      borderColor: 'color-mix(in srgb, var(--gold) 35%, transparent)',
                      backgroundColor: 'color-mix(in srgb, var(--gold) 8%, transparent)',
                      color: 'var(--text-primary)',
                    }}
                  >
                    <span>网盘尚未就绪（{providerSummary.label}），完成连接后即可自动下载。</span>
                    <button
                      type="button"
                      className="shrink-0 font-medium text-[var(--gold)] underline underline-offset-2"
                      onClick={handleOpenSettingsPanel}
                    >
                      去设置
                    </button>
                  </div>
                )}

                {isBossMode && (
                  <div
                    className="flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs text-[var(--gold)]"
                    style={{
                      borderColor: 'color-mix(in srgb, var(--gold) 35%, transparent)',
                      backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                    }}
                  >
                    <Shield className="h-3.5 w-3.5 shrink-0" />
                    <span>隐私遮罩已开启，标题、编号与账号信息已隐藏。</span>
                  </div>
                )}
              </div>
            )}

            {/* First-time empty or no-service friendly onboarding */}
            {showOnboarding && (
              <section aria-label="快速开始" className="space-y-3 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4">
                <h2 className="font-medium text-[var(--ink)]">没连下载工具也能存链接</h2>
                <div className={`grid gap-2 ${isAdmin ? 'sm:grid-cols-3' : 'sm:grid-cols-2'}`}>
                  <div className="space-y-2 rounded-xl bg-[var(--soft)] p-3 text-sm">
                    <Link to="/downloads?tab=links&add=1" className="inline-flex items-center gap-2 font-medium text-[var(--ink)]">
                      <Link2 className="size-4" />先收集链接
                    </Link>
                    <p className="text-xs leading-5 text-[var(--text-dim)]">粘贴链接，稍后复制到常用软件。<Link className="inline-block underline underline-offset-4" to="/library/picks">去片库选资源</Link></p>
                  </div>
                  <button type="button" onClick={handleOpenSettingsPanel} className="flex flex-col gap-2 rounded-xl bg-[var(--soft)] p-3 text-left text-sm">
                    <span className="inline-flex items-center gap-2 font-medium"><Download className="size-4" />连接云下载服务</span>
                    <span className="text-xs leading-5 text-[var(--text-dim)]">选服务、连接账号并指定网盘目录。确认后下载到云盘。</span>
                  </button>
                  {isAdmin && <Link to="/downloads?tab=local" className="flex flex-col gap-2 rounded-xl bg-[var(--soft)] p-3 text-sm">
                    <span className="inline-flex items-center gap-2 font-medium"><HardDrive className="size-4" />保存已有网盘影片</span>
                    <span className="text-xs leading-5 text-[var(--text-dim)]">从影片文件或批量保存入口，把副本存到运行 AVera 的 NAS 或电脑。</span>
                  </Link>}
                </div>
              </section>
            )}

            {/* Download settings right-side slide-over drawer (no longer pushes queue off screen!) */}
            {settingsOpen && (
              <div
                className="fixed inset-0 z-50 flex justify-end bg-black/70 backdrop-blur-sm"
                onClick={() => setSettingsOpen(false)}
              >
                <aside
                  ref={settingsSectionRef}
                  role="dialog"
                  aria-label="下载设置"
                  onClick={(e) => e.stopPropagation()}
                  className="flex h-full w-full max-w-2xl flex-col border-l border-[var(--stroke-hi)] bg-[var(--bg-raised)] shadow-2xl"
                >
                  <div className="flex items-center justify-between gap-3 border-b border-[var(--stroke)] px-5 py-4 shrink-0">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <Settings className="h-4 w-4 text-[var(--gold)] shrink-0" />
                      <h2 className="text-base font-semibold text-white truncate">下载设置 · 网盘与保存目录</h2>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      {isAdmin && (
                        <Link
                          to="/admin?tab=plugins&sub=downloads"
                          onClick={() => setSettingsOpen(false)}
                          className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-xs text-[var(--text-dim)] hover:text-white"
                        >
                          <span>管理插件 ›</span>
                        </Link>
                      )}
                      <button
                        type="button"
                        aria-label="关闭下载设置"
                        onClick={() => setSettingsOpen(false)}
                        className="rounded-lg p-1.5 text-[var(--text-dim)] hover:bg-white/[0.08] hover:text-white cursor-pointer"
                      >
                        <X className="h-4 w-4" />
                      </button>
                    </div>
                  </div>

                  <div className="flex-1 overflow-y-auto p-5 space-y-4">
                    {data.providers.length > 0 ? (
                      <>
                        {data.restricted || data.edition_dispatch?.length ? (
                          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                            {Object.keys(data.selection?.routes ?? {}).length > 0 && (
                              <div className="rounded-xl border border-[var(--stroke)] bg-white/[0.03] p-3 space-y-1.5 text-xs">
                                <div className="font-semibold text-white">手选下载路线</div>
                                {Object.entries(data.selection?.routes ?? {}).map(([kind, rule]) => rule && (
                                  <div key={kind} className="flex items-center justify-between gap-2 text-[11px]">
                                    <span className="text-[var(--text-dim)]">{kind === 'magnet' ? '磁力链接' : 'ED2K'}</span>
                                    <span className="text-white/90 truncate">
                                      {rule.name.replace(/\s*[（(]OpenList[)）]/gi, '').trim()}
                                      {rule.available ? ` → ${rule.folder || '待选目录'}` : '（暂不可用）'}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            )}
                            {(data.edition_routes?.length ?? 0) > 0 && (
                              <div className="rounded-xl border border-[var(--stroke)] bg-white/[0.03] p-3 space-y-1.5 text-xs">
                                <div className="font-semibold text-white">洗版自动路线</div>
                                {data.edition_routes?.map((r, i) => (
                                  <div key={i} className="flex items-center justify-between gap-2 text-[11px]">
                                    <span className="text-[var(--text-dim)]">
                                      {r.target_mark || r.label} · {r.protocol === 'magnet' ? '磁力' : 'ED2K'}
                                    </span>
                                    <span className="text-white/90 truncate">
                                      {(r.name || data.providers.find(p => p.id === r.provider)?.name || '暂不可用').replace(/\s*[（(]OpenList[)）]/gi, '').trim()}
                                      {r.exact && r.folder ? ` → ${r.folder}` : ''}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        ) : <RoutePreferences providers={data.providers} routes={data.routes} onRefresh={handleManualRefresh} />}
                        <ProviderAccess
                          providers={data.providers}
                          onProviderUpdated={handleProviderUpdated}
                          disabled={anyBusy || enablingId !== null}
                          focusProviderId={focusProvider?.id ?? null}
                          focusToken={focusProvider?.token ?? 0}
                        />
                      </>
                    ) : !(isAdmin && Array.isArray(data.installable) && data.installable.length > 0 && !isBossMode) ? (
                      <div className="flex flex-col gap-3 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3.5 sm:flex-row sm:items-center sm:justify-between">
                        <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                          当前没有可用的云下载插件。可请管理员安装兼容插件，也可以先收藏链接，复制到常用软件里下载。
                        </p>
                        {isAdmin && (
                          <Link
                            to="/admin?tab=plugins&sub=downloads"
                            onClick={() => setSettingsOpen(false)}
                            className="inline-flex min-h-[36px] shrink-0 items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-3.5 py-1.5 text-xs font-semibold text-[var(--bg-root)]"
                          >
                            <Settings className="h-3.5 w-3.5" />
                            <span>查看可用插件</span>
                          </Link>
                        )}
                      </div>
                    ) : null}

                    {isAdmin && Array.isArray(data.installable) && data.installable.length > 0 && !isBossMode && (
                      <div className={`space-y-2.5 ${data.providers.length > 0 ? 'border-t border-[var(--stroke)] pt-2.5' : ''}`}>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-medium text-[var(--ink)]">可启用的本机接收插件</span>
                        </div>
                        <div className="space-y-2">
                          {data.installable.map((item) => (
                            <div key={item.id} className="flex flex-col gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3 sm:flex-row sm:items-center sm:justify-between">
                              <div className="min-w-0 space-y-0.5">
                                <div className="text-xs font-semibold text-[var(--ink)] break-words">{item.name}</div>
                                {item.description && <p className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">{item.description}</p>}
                              </div>
                              <button
                                type="button"
                                disabled={anyBusy || enablingId !== null}
                                onClick={() => setConfirmEnable(item)}
                                className="inline-flex min-h-[34px] shrink-0 items-center justify-center rounded-lg border px-3.5 py-1.5 text-xs font-medium text-[var(--gold)] disabled:opacity-50"
                                style={{ borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)', backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)' }}
                              >
                                启用
                              </button>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {isAdmin && confirmEnable && !isBossMode && (
                      <div
                        role="region"
                        aria-label="确认启用接收插件"
                        className="space-y-2 rounded-xl border p-3 text-xs"
                        style={{
                          borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                          backgroundColor: 'color-mix(in srgb, var(--gold) 9%, transparent)',
                        }}
                      >
                        <div className="flex items-start gap-2">
                          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--gold)]" />
                          <div className="min-w-0 space-y-1">
                            <p className="font-semibold text-[var(--ink)] break-words">
                              确认启用「{confirmEnable.name}」？
                            </p>
                            <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                              启用后将对本机所有账号开启该接收插件；各账号本人仍需连接账号并选定目录，不会自动发送任何下载任务。
                            </p>
                          </div>
                        </div>
                        <div className="flex flex-wrap justify-end gap-2">
                          <button
                            type="button"
                            disabled={enablingId !== null}
                            onClick={() => setConfirmEnable(null)}
                            className="min-h-[32px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50"
                          >
                            取消
                          </button>
                          <button
                            type="button"
                            disabled={enablingId !== null}
                            onClick={() => void handleConfirmEnableReceiver()}
                            className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3.5 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50"
                          >
                            {enablingId !== null && <Loader2 className="h-3 w-3 animate-spin" />}
                            <span>{enablingId !== null ? '启用中' : '确认启用'}</span>
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </aside>
              </div>
            )}

            {/* Batch destination selector for authorized edition-update sources */}
            {!isLinksView &&
              !showOnboarding &&
              !isBossMode &&
              Array.isArray(data.batch_choices) &&
              data.batch_choices.length > 0 && (
                <BatchDestination
                  choices={data.batch_choices}
                  disabled={anyBusy || enablingId !== null}
                  onUpdated={handleBatchChoiceUpdated}
                  onRefresh={handleSilentRefresh}
                  onOpenChange={setBatchEditing}
                />
              )}

            {/* Stored links view OR Cloud download queue */}
            {showOnboarding ? null : isLinksView ? (
              <StoredLinks
                providers={data.providers}
                routes={data.routes}
                restricted={data.restricted}
                selection={data.selection}
                dispatchEnabled={data.dispatch_enabled}
                defaultPasteOpen={wantsAddLink}
                onChanged={handleSilentRefresh}
                onOpenSettings={handleOpenSettingsPanel}
                onGoQueue={() => navigate('/downloads')}
              />
            ) : (
            <section
              aria-label="后台下载任务列表"
              className="overflow-hidden rounded-2xl border border-white/[0.08] bg-[var(--card)]"
            >
              {/* Unified Motrix-style toolbar: tabs + sub-filters + instant search + batch actions */}
              <div className="flex flex-col gap-2.5 border-b border-white/[0.07] bg-white/[0.015] px-4 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <div
                      role="tablist"
                      aria-label="任务分类"
                      className="inline-flex items-center rounded-xl border border-white/[0.08] bg-black/25 p-0.5"
                    >
                      {TABS.map((item) => {
                        const selected = tab === item.key && !activeQueue?.startsWith('group-');
                        const count = data.counts[item.key] ?? 0;
                        return (
                          <button
                            key={item.key}
                            type="button"
                            role="tab"
                            aria-selected={selected}
                            disabled={anyBusy}
                            onClick={() => {
                              setBatchMode(false);
                              setSelectedRetargetIds([]);
                              handleSelectTab(item.key);
                            }}
                            className={`inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-medium transition-all disabled:opacity-50 cursor-pointer ${
                              selected
                                ? 'bg-[rgba(var(--accent-rgb),0.22)] text-white shadow-sm'
                                : 'text-[var(--text-dim)] hover:text-white'
                            }`}
                          >
                            <span>{item.label}</span>
                            <span
                              className={`tabular-nums text-[11px] ${
                                selected ? 'text-[var(--ink)] font-semibold' : 'text-white/40'
                              }`}
                            >
                              {count}
                            </span>
                          </button>
                        );
                      })}
                    </div>

                    {!isBossMode && tab === 'review' && data.review_counts && (
                      <div className="flex flex-wrap items-center gap-1">
                        {([['failed', '失败'], ['manual', '待确认'], ['waiting', '待入库']] as const)
                          .filter(([kind]) => (data.review_counts?.[kind] ?? 0) > 0 || activeQueue === 'review-' + kind)
                          .map(([kind, label]) => {
                            const key = 'review-' + kind;
                            const selected = activeQueue === key;
                            return (
                              <button
                                key={key}
                                type="button"
                                aria-pressed={selected}
                                disabled={loading || anyBusy}
                                onClick={() => (selected ? handleClearQueue() : handleSelectQueue(key))}
                                className={`h-7 rounded-full border px-2.5 text-[11px] font-medium transition-colors cursor-pointer ${
                                  selected
                                    ? 'border-[rgba(var(--ink-rgb),0.5)] bg-[var(--soft)] text-[var(--ink)]'
                                    : 'border-white/[0.08] bg-white/[0.03] text-[var(--text-dim)] hover:text-white'
                                }`}
                              >
                                {label} {data.review_counts?.[kind]}
                              </button>
                            );
                          })}
                      </div>
                    )}

                    {activeQueue?.startsWith('group-') && (
                      <button
                        type="button"
                        onClick={handleClearQueue}
                        className="inline-flex h-7 items-center gap-1 rounded-full bg-[var(--soft)] px-2.5 text-[11px] font-medium text-[var(--ink)] cursor-pointer"
                      >
                        <span>已筛选 {data.total} 条</span>
                        <X className="h-3 w-3" />
                      </button>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {/* Instant search */}
                    {!isBossMode && data.items.length > 0 && (
                      <div className="relative">
                        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-white/35" />
                        <input
                          type="text"
                          value={filterText}
                          onChange={(e) => setFilterText(e.target.value)}
                          placeholder="筛选番号或片名…"
                          className="h-8 w-40 sm:w-48 rounded-xl border border-white/[0.08] bg-black/25 pl-8 pr-7 text-xs text-white placeholder:text-white/35 focus:border-[var(--ink)] focus:outline-none"
                        />
                        {filterText && (
                          <button
                            type="button"
                            aria-label="清空筛选"
                            onClick={() => setFilterText('')}
                            className="absolute right-2 top-1/2 -translate-y-1/2 text-white/40 hover:text-white cursor-pointer"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    )}

                    {/* Batch review actions */}
                    {!isBossMode && tab === 'review' && data.can_download && transportCfg.mode !== 'demo' && data.review_counts && (
                      <>
                        {((data.review_counts.manual ?? 0) + (data.review_counts.waiting ?? 0) > 0 || (data.arrival_candidates ?? 0) > 0) && (
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void executeReviewBatch('recheck_all')}
                            className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-white/[0.09] bg-white/[0.04] px-2.5 text-xs font-medium text-white/90 hover:bg-white/[0.08] disabled:opacity-50 cursor-pointer"
                          >
                            {batchReviewBusy === 'recheck_all' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                            <span>{batchReviewBusy === 'recheck_all' ? '检查中' : '全部重查'}</span>
                          </button>
                        )}
                        {((data.backup_candidates ?? 0) > 0 || data.items.some((t) => t.can_move_to_backup === true)) && (
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void executeReviewBatch('move_to_backup')}
                            className="inline-flex h-8 items-center gap-1.5 rounded-xl bg-[var(--gold)] px-3 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50 cursor-pointer"
                          >
                            {batchReviewBusy === 'move_to_backup' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ArrowRightLeft className="h-3.5 w-3.5" />}
                            <span>
                              {batchReviewBusy === 'move_to_backup'
                                ? '转入中'
                                : `转备用盘 (${data.backup_candidates ?? data.items.filter((t) => t.can_move_to_backup === true).length})`}
                            </span>
                          </button>
                        )}
                        {(data.arrival_candidates ?? 0) > 0 && (
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void executeReviewBatch('confirm_arrivals')}
                            className="inline-flex h-8 items-center gap-1.5 rounded-xl bg-[var(--gold)] px-3 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50 cursor-pointer"
                          >
                            {batchReviewBusy === 'confirm_arrivals' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
                            <span>{batchReviewBusy === 'confirm_arrivals' ? '确认中' : `确认入库 (${data.arrival_candidates})`}</span>
                          </button>
                        )}
                        {((data.clearable_review_count ?? 0) > 0 || (data.review_counts.failed ?? 0) > 0 || (data.review_counts.manual ?? 0) > 0) && (
                          confirmDismissFailed ? (
                            <div className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.1)] px-2.5 text-xs">
                              <span className="text-[var(--danger)]">
                                清理 {data.clearable_review_count ?? data.review_counts.failed ?? 0} 条？
                              </span>
                              <button
                                type="button"
                                disabled={loading || anyBusy}
                                onClick={() => void executeReviewBatch('dismiss_failed')}
                                className="rounded-md bg-[var(--danger)] px-2 py-0.5 text-[11px] font-semibold text-white disabled:opacity-50 cursor-pointer"
                              >
                                {batchReviewBusy === 'dismiss_failed' ? '清理中' : '确认'}
                              </button>
                              <button
                                type="button"
                                disabled={loading || anyBusy}
                                onClick={() => setConfirmDismissFailed(false)}
                                className="text-[11px] text-white/60 hover:text-white cursor-pointer"
                              >
                                取消
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              disabled={loading || anyBusy}
                              onClick={() => setConfirmDismissFailed(true)}
                              className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.08)] px-2.5 text-xs font-medium text-[var(--danger)] hover:bg-[rgba(239,68,68,0.14)] disabled:opacity-50 cursor-pointer"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                              <span>
                                清理失败{(data.clearable_review_count ?? data.review_counts.failed ?? 0) > 0 ? ` (${data.clearable_review_count ?? data.review_counts.failed})` : ''}
                              </span>
                            </button>
                          )
                        )}
                      </>
                    )}

                    {/* Multi-select batch retarget toggle */}
                    {retargetEnabled && pageRetargetableTasks.length > 0 && (
                      <button
                        type="button"
                        disabled={anyBusy}
                        onClick={() => {
                          setBatchMode((prev) => {
                            if (prev) setSelectedRetargetIds([]);
                            return !prev;
                          });
                        }}
                        className={`inline-flex h-8 items-center gap-1.5 rounded-xl border px-2.5 text-xs font-medium transition-colors cursor-pointer ${
                          batchMode
                            ? 'border-[rgba(var(--ink-rgb),0.5)] bg-[var(--soft)] text-[var(--ink)]'
                            : 'border-white/[0.08] bg-white/[0.03] text-[var(--text-dim)] hover:text-white'
                        }`}
                      >
                        <ArrowRightLeft className="h-3.5 w-3.5" />
                        <span>{batchMode ? '退出多选' : '批量换盘'}</span>
                      </button>
                    )}
                  </div>
                </div>

                {/* Contextual multi-select bar (only visible in batchMode) */}
                {batchMode && retargetEnabled && pageRetargetableTasks.length > 0 && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-black/25 px-3 py-2 text-xs">
                    <div className="flex items-center gap-2.5">
                      <button
                        type="button"
                        disabled={anyBusy}
                        onClick={() => {
                          const pageIds = pageRetargetableTasks.map((t) => t.task_id);
                          const allSelected = pageIds.length > 0 && pageIds.every((id) => selectedRetargetIds.includes(id));
                          setSelectedRetargetIds(allSelected ? [] : pageIds);
                        }}
                        className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 text-xs text-white hover:bg-white/[0.08] cursor-pointer"
                      >
                        {pageRetargetableTasks.every((t) => selectedRetargetIds.includes(t.task_id))
                          ? '取消全选'
                          : `全选本页 (${pageRetargetableTasks.length})`}
                      </button>
                      <span className="text-[var(--text-dim)] tabular-nums">
                        已选 {selectedRetargetTasks.length} 条
                      </span>
                    </div>
                    {selectedRetargetTasks.length > 0 && (
                      <button
                        type="button"
                        disabled={anyBusy}
                        onClick={() => setRetargetTasks(selectedRetargetTasks)}
                        className="inline-flex h-7 items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 text-xs font-semibold text-[var(--bg-root)] cursor-pointer"
                      >
                        <ArrowRightLeft className="h-3.5 w-3.5" />
                        <span>更换网盘/目录 ({selectedRetargetTasks.length})</span>
                      </button>
                    )}
                  </div>
                )}

                {/* 待处理顶部人话诊断与一键清理栏 */}
                {!isBossMode && tab === 'review' && data.can_download && transportCfg.mode !== 'demo' && (() => {
                  const ownedReviewCount =
                    typeof data.already_in_library_review_count === 'number'
                      ? data.already_in_library_review_count
                      : data.items.filter((t) => t.library_owned === true).length;
                  const clearableCount = data.clearable_review_count ?? data.review_counts?.failed ?? 0;
                  if (ownedReviewCount <= 0 && clearableCount <= 0 && failedLocalCopyCount <= 0) {
                    return null;
                  }
                  return (
                    <div className="space-y-2 rounded-xl border border-white/[0.09] bg-black/25 p-3 text-xs">
                      {ownedReviewCount > 0 && (
                        <div className="flex flex-wrap items-center justify-between gap-2.5">
                          <div className="flex items-center gap-2 text-emerald-200/95">
                            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                            <span>
                              检测到 <strong className="font-semibold text-white tabular-nums">{ownedReviewCount}</strong> 条失败记录对应的影片其实已在片库在线（网盘端任务移除后遗留）
                            </span>
                          </div>
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void executeReviewBatch('reconcile_owned')}
                            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-xl bg-emerald-400 px-3 text-xs font-semibold text-slate-950 hover:bg-emerald-300 disabled:opacity-50 cursor-pointer"
                          >
                            {batchReviewBusy === 'reconcile_owned' ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <CheckCircle2 className="h-3.5 w-3.5" />
                            )}
                            <span>
                              {batchReviewBusy === 'reconcile_owned'
                                ? '核销中…'
                                : `一键核销已入库记录 (${ownedReviewCount})`}
                            </span>
                          </button>
                        </div>
                      )}

                      {clearableCount > 0 && (
                        <div className={`flex flex-wrap items-center justify-between gap-2.5 ${ownedReviewCount > 0 ? 'pt-2 border-t border-white/[0.06]' : ''}`}>
                          <div className="text-[var(--text-dim)] leading-relaxed">
                            当前有 <strong className="text-white tabular-nums">{clearableCount}</strong> 条失败或缺失的下载记录可清理
                            <span className="ml-1.5 text-white/45">· 仅移除失败记录，绝不删除任何已下载影片</span>
                          </div>
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void executeReviewBatch('dismiss_failed')}
                            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-xl border border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.12)] px-3 text-xs font-medium text-rose-200 hover:bg-[rgba(239,68,68,0.2)] disabled:opacity-50 cursor-pointer"
                          >
                            {batchReviewBusy === 'dismiss_failed' ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Trash2 className="h-3.5 w-3.5" />
                            )}
                            <span>
                              {batchReviewBusy === 'dismiss_failed'
                                ? '清理中…'
                                : `一键清理全部失败记录 (${clearableCount})`}
                            </span>
                          </button>
                        </div>
                      )}

                      {failedLocalCopyCount > 0 && (
                        <div className={`flex flex-wrap items-center justify-between gap-2.5 ${(ownedReviewCount > 0 || clearableCount > 0) ? 'pt-2 border-t border-white/[0.06]' : ''}`}>
                          <div className="text-amber-200/90">
                            另有 <strong className="font-semibold text-white tabular-nums">{failedLocalCopyCount}</strong> 条历史本地转存失败记录占用了待处理提醒
                          </div>
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void handleClearFailedLocalCopies()}
                            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-xl border border-amber-400/35 bg-amber-500/15 px-3 text-xs font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-50 cursor-pointer"
                          >
                            {clearingLocalCopies ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Trash2 className="h-3.5 w-3.5" />
                            )}
                            <span>{clearingLocalCopies ? '清除中…' : '一键清除转存失败记录'}</span>
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })()}

                {/* Ready-to-confirm arrivals banner on Active tab */}
                {!isBossMode && tab === 'active' && data.can_download && transportCfg.mode !== 'demo' && (data.arrival_candidates ?? 0) > 0 && (
                  <div
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs"
                    style={{
                      borderColor: 'color-mix(in srgb, var(--gold) 38%, transparent)',
                      backgroundColor: 'color-mix(in srgb, var(--gold) 9%, transparent)',
                    }}
                  >
                    <span className="text-white/90">
                      有 <strong className="text-[var(--gold)]">{data.arrival_candidates}</strong> 部已下载完成并在片库找到文件，可一键确认入库。
                    </span>
                    <button
                      type="button"
                      disabled={loading || anyBusy}
                      onClick={() => void executeReviewBatch('confirm_arrivals')}
                      className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50 cursor-pointer"
                    >
                      {batchReviewBusy === 'confirm_arrivals' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
                      <span>{batchReviewBusy === 'confirm_arrivals' ? '确认中' : '一键入库'}</span>
                    </button>
                  </div>
                )}

                {/* Queue full / stalled channel alert */}
                {!isBossMode && tab === 'active' && !activeQueue?.startsWith('group-') && (
                  <QueueAlertPanel
                    alerts={activeQueueAlerts}
                    activeQueueKey={activeQueue}
                    filteredTotal={data.total}
                    disabled={loading || anyBusy}
                    resolveProviderName={(providerId) =>
                      formatTaskProviderLabel(providerId, providerMap.get(providerId))
                    }
                    onSelectQueue={handleSelectQueue}
                    onClearQueue={handleClearQueue}
                  />
                )}
              </div>

              {/* Compact single-column Motrix/qBittorrent-style task list */}
              {(() => {
                const q = filterText.trim().toLowerCase();
                const visibleTasks = !q || isBossMode
                  ? data.items
                  : data.items.filter((t) => {
                      const info = dedupeTitleAndKey(t.title, t.canonical_key);
                      const prov = formatTaskProviderLabel(t.provider, providerMap.get(t.provider));
                      return (
                        (info.displayCode || '').toLowerCase().includes(q) ||
                        info.displayTitle.toLowerCase().includes(q) ||
                        prov.toLowerCase().includes(q)
                      );
                    });

                if (visibleTasks.length === 0) {
                  return (
                    <div className="px-4 py-12 text-center space-y-2">
                      <Download className="mx-auto h-5 w-5 text-white/30" />
                      <p className="text-sm font-medium text-white/80">
                        {q
                          ? `当前页没有匹配「${filterText.trim()}」的任务`
                          : activeQueue
                            ? '当前筛选下没有任务'
                            : tab === 'active'
                              ? '当前没有进行中的下载'
                              : '没有待处理的任务'}
                      </p>
                      {(q || activeQueue) && (
                        <button
                          type="button"
                          onClick={() => {
                            setFilterText('');
                            if (activeQueue) handleClearQueue();
                          }}
                          className="inline-flex h-8 items-center rounded-xl border border-white/[0.1] bg-white/[0.04] px-3 text-xs text-white/80 hover:text-white cursor-pointer"
                        >
                          查看全部任务
                        </button>
                      )}
                    </div>
                  );
                }

                return (
                  <div className="divide-y divide-white/[0.06]">
                    {visibleTasks.map((task) => {
                      const { displayCode, displayTitle } = dedupeTitleAndKey(
                        task.title,
                        task.canonical_key,
                      );
                      const isReceiptUncertain =
                        task.state === 'completed' && task.receipt_uncertain === true;
                      const isAwaitingVersionCheck =
                        !isReceiptUncertain && task.awaiting_version_check === true;
                      const hasMatchedTarget =
                        typeof task.matched_item_id === 'number' &&
                        Number.isInteger(task.matched_item_id) &&
                        task.matched_item_id > 0 &&
                        typeof task.matched_source_id === 'number' &&
                        Number.isInteger(task.matched_source_id) &&
                        task.matched_source_id > 0;
                      const isCancelLocked =
                        !isReceiptUncertain &&
                        !isAwaitingVersionCheck &&
                        (task.cancel_status === 'pending' || task.cancel_status === 'unknown');
                      const isObservationActiveState =
                        task.state === 'queued' ||
                        task.state === 'sending' ||
                        task.state === 'submitted' ||
                        task.state === 'running';

                      // Single crisp human-readable status (zero jargon salad!)
                      const stateMeta: { label: string; tone: 'gold' | 'danger' | 'neutral' | 'ink' } =
                        task.paused
                          ? { label: '已暂停', tone: 'neutral' }
                          : isReceiptUncertain
                            ? { label: hasMatchedTarget ? '已入库' : '已核实', tone: 'ink' }
                            : isAwaitingVersionCheck
                              ? { label: '核对版本中', tone: 'gold' }
                              : task.intermediate_released
                                ? { label: '同步中', tone: 'neutral' }
                                : task.cancel_status === 'pending'
                                  ? { label: '取消中', tone: 'gold' }
                                  : task.cancel_status === 'unknown'
                                    ? { label: '取消待确认', tone: 'danger' }
                                    : task.cancel_status === 'confirmed'
                                      ? { label: '已取消', tone: 'neutral' }
                                      : isObservationActiveState && task.observation?.status === 'stalled'
                                        ? { label: '卡在 0%', tone: 'gold' }
                                        : isObservationActiveState && task.observation?.status === 'waiting'
                                          ? { label: '排队等位', tone: 'neutral' }
                                          : task.intermediate && task.state === 'submitted'
                                            ? { label: '排队中', tone: 'neutral' }
                                            : task.intermediate && task.state === 'running'
                                              ? { label: '下载中', tone: 'gold' }
                                              : !isBossMode && task.review_kind === 'waiting'
                                                ? { label: '待入库', tone: 'gold' }
                                                : !isBossMode && task.review_kind === 'manual'
                                                  ? { label: '待确认', tone: 'gold' }
                                                  : getStateMeta(task.state);

                      const rawProgressPct =
                        isReceiptUncertain || isAwaitingVersionCheck || task.state === 'needs_review' || task.state === 'failed'
                          ? null
                          : normalizeProgress(task.progress);
                      const progressPct =
                        (task.state === 'submitted' || task.state === 'needs_review' || task.observation?.status === 'unknown') && rawProgressPct === 0
                          ? null
                          : rawProgressPct;

                      const provider = providerMap.get(task.provider);
                      const providerLabel = formatTaskProviderLabel(task.provider, provider);
                      const normalizedProviderId = task.provider.trim().toLowerCase();
                      const isPendingProvider = normalizedProviderId === 'pending';
                      const isProviderUnavailable =
                        !isReceiptUncertain &&
                        Boolean(normalizedProviderId) &&
                        !isPendingProvider &&
                        normalizedProviderId !== 'bridge' &&
                        (!provider || provider.state.trim().toLowerCase() === 'unavailable');
                      const destInfo = provider?.destinations.find((d) => d.key === task.destination_key);
                      const destName =
                        task.intent?.folder?.trim() ||
                        destInfo?.name?.trim() ||
                        (task.destination_key === 'default' ? '默认目录' : '');
                      const routeSummary =
                        (task.intent?.service?.replace(/\s*[（(]OpenList[)）]/gi, '').trim() || providerLabel) +
                        (destName ? ` · ${destName}` : '');

                      const allowedActions: DownloadAction[] = isReceiptUncertain || isCancelLocked
                        ? task.actions.includes('check')
                          ? ['check']
                          : []
                        : ACTION_ORDER.filter(
                            (act) =>
                              KNOWN_ACTIONS.has(act) &&
                              (task.actions.includes(act) ||
                                (act === 'move_to_backup' &&
                                  task.can_move_to_backup === true &&
                                  !isBossMode &&
                                  transportCfg.mode !== 'demo' &&
                                  data.can_download)),
                          );

                      const updatedLabel = formatUpdatedAt(task.updated_at);
                      const checkedAtLabel = isBossMode ? '' : formatCheckedAt(task.inventory_checked_at);
                      const isTaskBusy = busyAction?.taskId === task.task_id;
                      const isRemoteCancelRunning = remoteCancelBusyId === task.task_id;
                      const anyActionBusy = anyBusy;
                      const needsProviderSetup =
                        !isReceiptUncertain &&
                        !isProviderUnavailable &&
                        (task.state === 'waiting_login' || task.state === 'waiting_destination');
                      const isDemoMode = transportCfg.mode === 'demo';
                      const isDownloaded = task.state === 'downloaded';
                      const canPairArrival =
                        isAdmin &&
                        !isBossMode &&
                        !isDemoMode &&
                        !isProviderUnavailable &&
                        isDownloaded &&
                        task.match_state === 'mapping' &&
                        task.can_pair_arrival === true;
                      const legacyInboxMapping =
                        !isBossMode &&
                        !isProviderUnavailable &&
                        isDownloaded &&
                        task.match_state === 'mapping' &&
                        task.can_pair_arrival === undefined;
                      const isIndexedWaiting = !isBossMode && isDownloaded && task.match_state === 'indexed';
                      const canOpenMatchedFile = !isBossMode && task.state === 'completed' && hasMatchedTarget;
                      const canConfirmArrival =
                        !isBossMode &&
                        !isDemoMode &&
                        canDownload &&
                        isDownloaded &&
                        task.can_confirm_arrival === true &&
                        Boolean(task.arrival_candidate);
                      const canMarkArrived =
                        !isBossMode &&
                        !isDemoMode &&
                        canDownload &&
                        isDownloaded &&
                        !canConfirmArrival &&
                        task.actions.includes('mark_arrived');
                      const canRecoverTask =
                        !isBossMode &&
                        !isReceiptUncertain &&
                        !isCancelLocked &&
                        canDownload &&
                        task.state === 'needs_review' &&
                        task.can_recover === true;
                      const canRetargetTask =
                        !isReceiptUncertain &&
                        !isCancelLocked &&
                        !canRecoverTask &&
                        retargetEnabled &&
                        Boolean(task.can_retarget);
                      const canChooseFolder =
                        !isReceiptUncertain &&
                        !isCancelLocked &&
                        Boolean(task.can_choose_folder) &&
                        !isBossMode &&
                        Boolean(task.provider.trim());
                      const canRemoteCancel =
                        !isBossMode &&
                        !isDemoMode &&
                        !isReceiptUncertain &&
                        !isAwaitingVersionCheck &&
                        canDownload &&
                        !task.cancel_status &&
                        Boolean(
                          task.remote_cancel &&
                            (task.remote_cancel.scope === 'intermediate' ||
                              task.remote_cancel.scope === 'cloud') &&
                            typeof task.remote_cancel.confirmation === 'string' &&
                            task.remote_cancel.confirmation.trim().length > 0,
                        );

                      const shortHint = isBossMode
                        ? ''
                        : isProviderUnavailable
                          ? '网盘服务暂不可用，恢复后可继续'
                          : canConfirmArrival && task.arrival_candidate
                            ? `已找到文件：${task.arrival_candidate.file_name}`
                            : task.reason.trim() ||
                              (task.observation?.status === 'stalled' ? '长时间无速度，可跳过让后面的先下' : '') ||
                              (isAwaitingVersionCheck ? '等待来源刷新核对版本' : '') ||
                              getStateMeta(task.state).actionHint ||
                              '';

                      const isExpanded = expandedTaskId === task.task_id;
                      const isRetargetChecked = selectedRetargetIds.includes(task.task_id);

                      // Partition actions: quick inline icons vs overflow drawer
                      const hasPause = allowedActions.includes('pause');
                      const hasResume = allowedActions.includes('resume');
                      const hasCheck = allowedActions.includes('check');
                      const hasMoveBackup = allowedActions.includes('move_to_backup');
                      const hasCancel = allowedActions.includes('cancel');
                      const hasDismiss = allowedActions.includes('dismiss');
                      const hasPrioritize = allowedActions.includes('prioritize');
                      const hasNormalize = allowedActions.includes('normalize');

                      const hasMorePanel =
                        Boolean(shortHint) ||
                        Boolean(task.intent) ||
                        hasPrioritize ||
                        hasNormalize ||
                        canRetargetTask ||
                        canChooseFolder ||
                        canRecoverTask ||
                        canRemoteCancel ||
                        canPairArrival ||
                        legacyInboxMapping ||
                        Boolean(task.can_compare) ||
                        isIndexedWaiting;

                      const toneIconBox =
                        stateMeta.tone === 'danger'
                          ? 'bg-[rgba(239,68,68,0.12)] text-[var(--danger)] border-[rgba(239,68,68,0.28)]'
                          : stateMeta.tone === 'gold'
                            ? 'bg-[rgba(245,196,105,0.12)] text-[var(--gold)] border-[rgba(245,196,105,0.28)]'
                            : stateMeta.tone === 'ink'
                              ? 'bg-[rgba(var(--accent-rgb),0.14)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.3)]'
                              : 'bg-white/[0.04] text-white/55 border-white/[0.08]';

                      const tonePill =
                        stateMeta.tone === 'danger'
                          ? 'text-[var(--danger)] bg-[rgba(239,68,68,0.12)]'
                          : stateMeta.tone === 'gold'
                            ? 'text-[var(--gold)] bg-[rgba(245,196,105,0.12)]'
                            : stateMeta.tone === 'ink'
                              ? 'text-[var(--ink)] bg-[var(--soft)]'
                              : 'text-white/60 bg-white/[0.06]';

                      return (
                        <article
                          key={task.task_id}
                          className={`group transition-colors ${
                            isExpanded ? 'bg-white/[0.03]' : 'hover:bg-white/[0.025]'
                          }`}
                        >
                          <div className="flex flex-col gap-2.5 px-4 py-3 sm:flex-row sm:items-center sm:gap-3.5">
                            {/* Left: optional batch checkbox + clean status icon */}
                            <div className="flex items-start sm:items-center gap-3 min-w-0 flex-1">
                              {batchMode && retargetEnabled && (
                                <input
                                  type="checkbox"
                                  aria-label={canRetargetTask ? `选择 ${displayTitle}` : `${displayTitle}（不可更换）`}
                                  checked={isRetargetChecked}
                                  disabled={
                                    anyActionBusy ||
                                    !canRetargetTask ||
                                    (!isRetargetChecked && selectedRetargetIds.length >= MAX_RETARGET_SELECT)
                                  }
                                  onChange={() => toggleRetargetSelect(task.task_id)}
                                  className="mt-1 sm:mt-0 h-4 w-4 shrink-0 accent-[var(--gold)] disabled:opacity-30 cursor-pointer"
                                />
                              )}

                              <div
                                className={`hidden sm:flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border ${toneIconBox}`}
                              >
                                {task.state === 'failed' ? (
                                  <AlertTriangle className="h-4 w-4" />
                                ) : task.state === 'completed' || isDownloaded ? (
                                  <CheckCircle2 className="h-4 w-4" />
                                ) : task.paused ? (
                                  <Pause className="h-4 w-4" />
                                ) : task.state === 'running' ? (
                                  <Download className="h-4 w-4" />
                                ) : task.state === 'needs_review' ? (
                                  <AlertTriangle className="h-4 w-4" />
                                ) : (
                                  <Clock className="h-4 w-4" />
                                )}
                              </div>

                              {/* Center: Title + single status + route/hint + slim progress */}
                              <div className="min-w-0 flex-1 space-y-1">
                                <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                                  {!isBossMode && displayCode && (
                                    <span className="shrink-0 rounded-md bg-white/[0.06] px-1.5 py-0.5 font-mono text-[11px] font-semibold text-[var(--gold)]">
                                      {displayCode}
                                    </span>
                                  )}
                                  <h3
                                    title={isBossMode ? undefined : displayTitle}
                                    className="min-w-0 flex-1 truncate text-[13.5px] font-medium text-white"
                                  >
                                    {isBossMode ? '隐私遮罩中' : displayTitle}
                                  </h3>
                                  <span
                                    className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium ${tonePill}`}
                                  >
                                    {stateMeta.label}
                                  </span>
                                  {!isBossMode && task.library_owned && (
                                    <span
                                      title={task.library_summary || '该影片已在片库在线，可直接播放'}
                                      className="inline-flex shrink-0 items-center gap-1 rounded-full bg-emerald-500/18 border border-emerald-400/35 px-2 py-0.5 text-[10.5px] font-semibold text-emerald-300"
                                    >
                                      ✓ 片库已在线
                                    </span>
                                  )}
                                  {task.priority > 0 && (
                                    <span
                                      title="优先下载"
                                      className="inline-flex shrink-0 items-center gap-0.5 rounded-full bg-[rgba(245,196,105,0.14)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--gold)]"
                                    >
                                      <ArrowUp className="h-2.5 w-2.5" /> 优先
                                    </span>
                                  )}
                                </div>

                                {/* Compact single metadata + inline hint line */}
                                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11.5px] text-[var(--text-dim)]">
                                  {!isBossMode && <span className="text-white/65">{routeSummary}</span>}
                                  {!isBossMode && task.intent?.rule && /(?:自动|切入|转入|备用)/.test(task.intent.rule) && (
                                    <span className="rounded-md bg-white/[0.06] px-1.5 py-0.2 text-[10.5px] text-white/70">
                                      {task.intent.rule}
                                    </span>
                                  )}
                                  {!isBossMode && task.library_summary && (
                                    <span className="text-emerald-300/90 font-medium">
                                      · {task.library_summary}
                                    </span>
                                  )}
                                  {(checkedAtLabel || updatedLabel) && (
                                    <span className="tabular-nums text-white/35">
                                      {checkedAtLabel || updatedLabel}
                                    </span>
                                  )}
                                  {shortHint && (
                                    <button
                                      type="button"
                                      onClick={() => setExpandedTaskId(isExpanded ? null : task.task_id)}
                                      className={`max-w-full truncate text-left hover:underline cursor-pointer ${
                                        stateMeta.tone === 'danger' || isProviderUnavailable
                                          ? 'text-[var(--danger)]'
                                          : task.state === 'waiting_quota'
                                            ? 'text-[var(--text-dim)]'
                                            : 'text-[var(--gold)]/90'
                                      }`}
                                      title={shortHint}
                                    >
                                      · {shortHint}
                                    </button>
                                  )}
                                </div>

                                {/* Slim progress bar when active */}
                                {!isReceiptUncertain && (progressPct !== null || task.state === 'running') && (
                                  <div className="flex items-center gap-2.5 pt-0.5">
                                    <div className="h-1 flex-1 overflow-hidden rounded-full bg-white/[0.08]">
                                      <div
                                        className="h-full rounded-full transition-all duration-300"
                                        style={{
                                          width: `${progressPct ?? 12}%`,
                                          background:
                                            stateMeta.tone === 'danger'
                                              ? 'var(--danger)'
                                              : task.paused
                                                ? 'rgba(255,255,255,0.3)'
                                                : 'linear-gradient(90deg, var(--accent), var(--gold))',
                                        }}
                                      />
                                    </div>
                                    <span className="w-10 shrink-0 text-right text-[11px] font-medium tabular-nums text-white/75">
                                      {progressPct !== null ? `${progressPct}%` : '同步中'}
                                    </span>
                                  </div>
                                )}
                              </div>
                            </div>

                            {/* Right: Fixed-aligned quick action buttons */}
                            <div className="flex shrink-0 items-center justify-end gap-1.5">
                              {canConfirmArrival && (
                                <button
                                  type="button"
                                  disabled={anyActionBusy}
                                  onClick={() => void executeTaskAction(task, 'confirm_arrival')}
                                  className="inline-flex h-8 items-center gap-1 rounded-lg bg-[var(--gold)] px-2.5 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50 cursor-pointer"
                                >
                                  {isTaskBusy && busyAction?.action === 'confirm_arrival' ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                  ) : (
                                    <CheckCircle2 className="h-3.5 w-3.5" />
                                  )}
                                  <span>确认入库</span>
                                </button>
                              )}

                              {canMarkArrived && (
                                <button
                                  type="button"
                                  disabled={anyActionBusy}
                                  title="已在片库中看到对应影片，直接标为完成入库"
                                  onClick={() => void executeTaskAction(task, 'mark_arrived')}
                                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-[rgba(245,196,105,0.4)] bg-[rgba(245,196,105,0.12)] px-2.5 text-xs font-medium text-[var(--gold)] hover:bg-[rgba(245,196,105,0.22)] disabled:opacity-50 cursor-pointer"
                                >
                                  {isTaskBusy && busyAction?.action === 'mark_arrived' ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                  ) : (
                                    <CheckCircle2 className="h-3.5 w-3.5" />
                                  )}
                                  <span>已在库，标为完成</span>
                                </button>
                              )}

                              {canPairArrival && !canConfirmArrival && (
                                <button
                                  type="button"
                                  disabled={anyActionBusy}
                                  onClick={() => setExpandedTaskId(isExpanded ? null : task.task_id)}
                                  className="inline-flex h-8 items-center gap-1 rounded-lg bg-[var(--gold)] px-2.5 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50 cursor-pointer"
                                >
                                  <FolderOpen className="h-3.5 w-3.5" />
                                  <span>{isExpanded ? '收起关联' : '关联片库'}</span>
                                </button>
                              )}

                              {legacyInboxMapping && !canPairArrival && !canConfirmArrival && (
                                <button
                                  type="button"
                                  onClick={() => handleOpenProviderSettings(task.provider)}
                                  className="inline-flex h-8 items-center gap-1 rounded-lg bg-[var(--gold)] px-2.5 text-xs font-semibold text-[var(--bg-root)] cursor-pointer"
                                >
                                  <FolderOpen className="h-3.5 w-3.5" />
                                  <span>关联片库</span>
                                </button>
                              )}

                              {canOpenMatchedFile && (
                                <ArrivalLink
                                  task={task}
                                  refreshList={() => void fetchList(tab, offset)}
                                  to={`/item/${task.matched_item_id}?tab=files&via=downloads&arrival=${task.matched_source_id}`}
                                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-[rgba(245,196,105,0.35)] bg-[rgba(245,196,105,0.1)] px-2.5 text-xs font-medium text-[var(--gold)] hover:bg-[rgba(245,196,105,0.18)]"
                                >
                                  <HardDrive className="h-3.5 w-3.5" />
                                  <span>查看影片</span>
                                </ArrivalLink>
                              )}

                              {hasMoveBackup && !canConfirmArrival && (
                                <button
                                  type="button"
                                  disabled={anyActionBusy}
                                  onClick={() => handleTaskActionClick(task, 'move_to_backup')}
                                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-[rgba(245,196,105,0.35)] bg-[rgba(245,196,105,0.1)] px-2.5 text-xs font-medium text-[var(--gold)] hover:bg-[rgba(245,196,105,0.18)] disabled:opacity-50 cursor-pointer"
                                >
                                  {isTaskBusy && busyAction?.action === 'move_to_backup' ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                  ) : (
                                    <ArrowRightLeft className="h-3.5 w-3.5" />
                                  )}
                                  <span>转备用盘</span>
                                </button>
                              )}

                              {needsProviderSetup && (
                                <button
                                  type="button"
                                  onClick={() => handleOpenProviderSettings(task.provider)}
                                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-[rgba(245,196,105,0.35)] bg-[rgba(245,196,105,0.1)] px-2.5 text-xs font-medium text-[var(--gold)] cursor-pointer"
                                >
                                  去设置
                                </button>
                              )}

                              {hasPause && (
                                <button
                                  type="button"
                                  title="暂停"
                                  aria-label="暂停"
                                  disabled={anyActionBusy}
                                  onClick={() => handleTaskActionClick(task, 'pause')}
                                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.03] text-white/75 hover:bg-white/[0.08] hover:text-white disabled:opacity-45 cursor-pointer"
                                >
                                  {isTaskBusy && busyAction?.action === 'pause' ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                  ) : (
                                    <Pause className="h-3.5 w-3.5" />
                                  )}
                                </button>
                              )}

                              {hasResume && (
                                <button
                                  type="button"
                                  title="继续"
                                  aria-label="继续"
                                  disabled={anyActionBusy}
                                  onClick={() => handleTaskActionClick(task, 'resume')}
                                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[rgba(245,196,105,0.35)] bg-[rgba(245,196,105,0.1)] text-[var(--gold)] hover:bg-[rgba(245,196,105,0.18)] disabled:opacity-45 cursor-pointer"
                                >
                                  {isTaskBusy && busyAction?.action === 'resume' ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                  ) : (
                                    <Play className="h-3.5 w-3.5" />
                                  )}
                                </button>
                              )}

                              {hasCheck && (
                                <button
                                  type="button"
                                  title={isDownloaded ? '检查入库' : '重新检查状态'}
                                  aria-label="重新检查"
                                  disabled={anyActionBusy}
                                  onClick={() => handleTaskActionClick(task, 'check')}
                                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.03] text-white/75 hover:bg-white/[0.08] hover:text-white disabled:opacity-45 cursor-pointer"
                                >
                                  {isTaskBusy && busyAction?.action === 'check' ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                  ) : (
                                    <RefreshCw className="h-3.5 w-3.5" />
                                  )}
                                </button>
                              )}

                              {(hasCancel || hasDismiss) && (
                                <button
                                  type="button"
                                  title={hasDismiss ? '移出列表（不删视频文件）' : '取消任务'}
                                  aria-label={hasDismiss ? '移出列表' : '取消任务'}
                                  disabled={anyActionBusy}
                                  onClick={() => handleTaskActionClick(task, hasDismiss ? 'dismiss' : 'cancel')}
                                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.03] text-white/55 hover:border-[rgba(239,68,68,0.4)] hover:bg-[rgba(239,68,68,0.1)] hover:text-[var(--danger)] disabled:opacity-45 cursor-pointer"
                                >
                                  {isTaskBusy && (busyAction?.action === 'cancel' || busyAction?.action === 'dismiss') ? (
                                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                  ) : (
                                    <Trash2 className="h-3.5 w-3.5" />
                                  )}
                                </button>
                              )}

                              {hasMorePanel && (
                                <button
                                  type="button"
                                  title={isExpanded ? '收起详情' : '更多操作与详情'}
                                  aria-expanded={isExpanded}
                                  onClick={() => setExpandedTaskId(isExpanded ? null : task.task_id)}
                                  className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors cursor-pointer ${
                                    isExpanded
                                      ? 'border-[rgba(var(--ink-rgb),0.45)] bg-[var(--soft)] text-[var(--ink)]'
                                      : 'border-white/[0.08] bg-white/[0.03] text-white/55 hover:bg-white/[0.08] hover:text-white'
                                  }`}
                                >
                                  <MoreHorizontal className="h-3.5 w-3.5" />
                                </button>
                              )}
                            </div>
                          </div>

                          {/* On-demand expanded details & secondary actions (clean, hidden by default) */}
                          {isExpanded && !isBossMode && (
                            <div className="border-t border-white/[0.06] bg-black/20 px-4 py-3 sm:pl-16 space-y-2.5 text-xs">
                              {shortHint && (
                                <p className={stateMeta.tone === 'danger' ? 'text-[var(--danger)]' : 'text-[var(--gold)]'}>
                                  {shortHint}
                                </p>
                              )}

                              {task.intent && (
                                <TransferIntent value={task.intent} booked historical={isReceiptUncertain} />
                              )}

                              {!isReceiptUncertain && !isAwaitingVersionCheck && (
                                <TaskObservationEvidence
                                  observation={task.observation}
                                  cancelStatus={task.cancel_status}
                                  hasServerReason={Boolean(task.reason.trim())}
                                />
                              )}

                              {task.can_compare && (
                                <AlternateLinks key={task.revision} task={task} refresh={handleManualRefresh} />
                              )}

                              {canPairArrival && (
                                <ArrivalLibrary
                                  taskId={task.task_id}
                                  disabled={anyActionBusy}
                                  autoOpen
                                  onPaired={handleSilentRefresh}
                                  onOpenChange={(isOpen) =>
                                    setArrivalOpenId((prev) =>
                                      isOpen ? task.task_id : prev === task.task_id ? null : prev,
                                    )
                                  }
                                />
                              )}

                              <div className="flex flex-wrap items-center gap-2 pt-0.5">
                                {hasPrioritize && (
                                  <button
                                    type="button"
                                    disabled={anyActionBusy}
                                    onClick={() => handleTaskActionClick(task, 'prioritize')}
                                    className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 text-[11px] text-white/85 hover:bg-white/[0.08] cursor-pointer"
                                  >
                                    <ArrowUp className="h-3 w-3 text-[var(--gold)]" /> 优先下载
                                  </button>
                                )}
                                {hasNormalize && (
                                  <button
                                    type="button"
                                    disabled={anyActionBusy}
                                    onClick={() => handleTaskActionClick(task, 'normalize')}
                                    className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 text-[11px] text-white/75 hover:bg-white/[0.08] cursor-pointer"
                                  >
                                    <RotateCcw className="h-3 w-3" /> 恢复默认顺序
                                  </button>
                                )}
                                {canRetargetTask && (
                                  <button
                                    type="button"
                                    disabled={anyActionBusy}
                                    onClick={() => setRetargetTasks([task])}
                                    className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 text-[11px] text-white/85 hover:bg-white/[0.08] cursor-pointer"
                                  >
                                    <ArrowRightLeft className="h-3 w-3 text-[var(--gold)]" /> 换网盘/目录
                                  </button>
                                )}
                                {canChooseFolder && (
                                  <button
                                    type="button"
                                    disabled={anyActionBusy}
                                    onClick={() => setFolderTask(task)}
                                    className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 text-[11px] text-white/85 hover:bg-white/[0.08] cursor-pointer"
                                  >
                                    <FolderOpen className="h-3 w-3 text-[var(--gold)]" /> 选文件夹
                                  </button>
                                )}
                                {canRecoverTask && (
                                  <button
                                    type="button"
                                    disabled={anyActionBusy}
                                    onClick={() => setRecoverTask(task)}
                                    className="inline-flex h-7 items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 text-[11px] text-white/85 hover:bg-white/[0.08] cursor-pointer"
                                  >
                                    <ArrowRightLeft className="h-3 w-3" /> 重新指定去向
                                  </button>
                                )}
                                {canRemoteCancel && task.remote_cancel && (
                                  <button
                                    type="button"
                                    disabled={anyActionBusy}
                                    onClick={() => {
                                      if (!actionLockRef.current) setRemoteCancelTarget(task);
                                    }}
                                    className="inline-flex h-7 items-center gap-1 rounded-lg border border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.08)] px-2.5 text-[11px] text-[var(--danger)] hover:bg-[rgba(239,68,68,0.14)] cursor-pointer"
                                  >
                                    {isRemoteCancelRunning ? (
                                      <Loader2 className="h-3 w-3 animate-spin" />
                                    ) : (
                                      <Ban className="h-3 w-3" />
                                    )}
                                    <span>{getRemoteCancelButtonLabel(task.remote_cancel.scope)}</span>
                                  </button>
                                )}
                                {legacyInboxMapping && (
                                  <button
                                    type="button"
                                    onClick={() => handleOpenProviderSettings(task.provider)}
                                    className="inline-flex h-7 items-center rounded-lg border border-[rgba(245,196,105,0.35)] px-2.5 text-[11px] text-[var(--gold)] cursor-pointer"
                                  >
                                    关联片库目录
                                  </button>
                                )}
                                {isAdmin && isIndexedWaiting && (
                                  <Link
                                    to="/admin?tab=sources"
                                    className="inline-flex h-7 items-center rounded-lg border border-white/[0.1] px-2.5 text-[11px] text-white/75 hover:text-white"
                                  >
                                    查看片库来源
                                  </Link>
                                )}
                              </div>
                            </div>
                          )}
                        </article>
                      );
                    })}
                  </div>
                );
              })()}

              {totalPages > 1 && <div className="flex flex-col gap-2.5 border-t border-white/[0.07] px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
                <p className="text-xs text-[var(--text-dim)]">
                  {totalItems > 0
                    ? `第 ${rangeStart}–${rangeEnd} 条 / 共 ${totalItems} 条（${currentPage}/${totalPages} 页）`
                    : '共 0 条'}
                </p>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={loading || anyBusy || offset <= 0}
                    onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
                    className="inline-flex min-h-[36px] flex-1 items-center justify-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-45 sm:flex-initial focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    <span>上一页</span>
                  </button>
                  <button
                    type="button"
                    disabled={
                      loading || anyBusy || offset + PAGE_SIZE >= totalItems
                    }
                    onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                    className="inline-flex min-h-[36px] flex-1 items-center justify-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-45 sm:flex-initial focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                  >
                    <span>下一页</span>
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>}
            </section>
            )}
          </>
        )}
      </div>

      {/* Single-task recovery for needs_review tasks confirmed failed */}
      {recoverTask && !isBossMode && data && (
        <RetargetTasks
          open
          mode="recover"
          tasks={[recoverTask]}
          providers={data.providers}
          onClose={() => setRecoverTask(null)}
          onRefresh={handleSilentRefresh}
          onOpenSettings={handleOpenSettingsPanel}
        />
      )}

      {/* Retarget existing unsent tasks (single or batch) */}
      {retargetTasks && retargetTasks.length > 0 && !isBossMode && data && (
        <RetargetTasks
          open
          tasks={retargetTasks}
          providers={data.providers}
          onClose={() => setRetargetTasks(null)}
          onRefresh={() => {
            setSelectedRetargetIds([]);
            handleSilentRefresh();
          }}
          onOpenSettings={handleOpenSettingsPanel}
        />
      )}

      {/* Per-task one-time folder picker */}
      {folderTask && !isBossMode && (
        <TaskFolderPicker
          open
          providerId={folderTask.provider}
          providerName={formatTaskProviderLabel(folderTask.provider, providerMap.get(folderTask.provider))}
          title="只为这笔任务选文件夹"
          subtitle={(() => {
            const info = dedupeTitleAndKey(folderTask.title, folderTask.canonical_key);
            return info.displayCode
              ? `${info.displayCode} · ${info.displayTitle}`
              : info.displayTitle;
          })()}
          requireConfirm
          confirmLabel="下一步"
          confirmNotice="仅安排这一笔任务，不会修改默认保存目录；确认后仍受额度、空间与暂停等原条件限制。"
          busy={anyBusy}
          onSelect={handleChooseTaskFolder}
          onClose={() => setFolderTask(null)}
        />
      )}

      {/* Two-step cancel confirmation dialog */}
      {cancelTarget && !isBossMode && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4">
          <div
            aria-hidden="true"
            onClick={() => {
              if (!anyBusy) setCancelTarget(null);
            }}
            className="fixed inset-0 bg-[var(--bg-root)] opacity-80"
          />

          <dialog
            open
            aria-modal="true"
            aria-labelledby="downloads-cancel-dialog-title"
            className="relative z-10 m-0 max-h-[calc(100vh-1.5rem)] w-full max-w-md overflow-y-auto rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4 text-[var(--text-primary)] shadow-2xl space-y-4 sm:p-5"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-2.5 min-w-0">
                <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--danger)]" />
                <div className="min-w-0 space-y-1">
                  <h3
                    id="downloads-cancel-dialog-title"
                    className="text-base font-semibold text-[var(--ink)]"
                  >
                    {cancelTarget.action === 'dismiss'
                      ? '从列表移除这条记录？'
                      : '取消这项下载？'}
                  </h3>
                  <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                    {(() => {
                      const info = dedupeTitleAndKey(
                        cancelTarget.task.title,
                        cancelTarget.task.canonical_key,
                      );
                      const label = info.displayCode
                        ? `${info.displayCode} · ${info.displayTitle}`
                        : info.displayTitle;
                      return cancelTarget.action === 'dismiss'
                        ? `将「${label}」移出下载列表，不会删除网盘或本地已有的视频文件。`
                        : `取消「${label}」，不会删除任何已有视频文件。`;
                    })()}
                  </p>
                </div>
              </div>

              <button
                type="button"
                disabled={anyBusy}
                aria-label="关闭确认弹窗"
                onClick={() => setCancelTarget(null)}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-[var(--text-dim)] disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                type="button"
                disabled={anyBusy}
                onClick={() => setCancelTarget(null)}
                className="inline-flex min-h-[38px] items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-4 py-2 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
              >
                {cancelTarget.action === 'dismiss' ? '继续跟踪' : '暂不取消'}
              </button>
              <button
                type="button"
                disabled={anyBusy}
                onClick={() => void executeTaskAction(cancelTarget.task, cancelTarget.action)}
                className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-lg border px-4 py-2 text-xs font-semibold disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                style={{
                  color: 'var(--danger)',
                  borderColor: 'var(--danger)',
                  backgroundColor: 'color-mix(in srgb, var(--danger) 14%, transparent)',
                }}
              >
                {busyAction?.taskId === cancelTarget.task.task_id &&
                  busyAction.action === cancelTarget.action && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                <span>{cancelTarget.action === 'dismiss' ? '移出列表' : '确认取消'}</span>
              </button>
            </div>
          </dialog>
        </div>
      )}

      {/* Standalone per-task remote cancel confirmation dialog */}
      {remoteCancelTarget &&
        remoteCancelTarget.remote_cancel &&
        !isBossMode &&
        transportCfg.mode !== 'demo' &&
        canDownload && (
          <RemoteCancelDialog
            scope={remoteCancelTarget.remote_cancel.scope}
            taskLabel={(() => {
              const info = dedupeTitleAndKey(
                remoteCancelTarget.title,
                remoteCancelTarget.canonical_key,
              );
              return info.displayCode
                ? `${info.displayCode} · ${info.displayTitle}`
                : info.displayTitle;
            })()}
            providerLabel={formatTaskProviderLabel(
              remoteCancelTarget.provider,
              providerMap.get(remoteCancelTarget.provider),
            )}
            busy={remoteCancelBusyId === remoteCancelTarget.task_id}
            onConfirm={() => void executeRemoteCancel(remoteCancelTarget)}
            onClose={() => {
              if (!anyBusy) setRemoteCancelTarget(null);
            }}
          />
        )}
    </div>
  );
}
