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
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Settings,
  Shield,
  X,
} from 'lucide-react';
import { LocalCopyManager } from '@/components/admin/LocalCopyManager';
import { changeDownload, chooseTaskFolder, enableDownloadReceiver, listDownloads, remoteCancelDownload, reviewBatchDownloads, TRANSFERS_CHANGED, transfersChanged } from '@/api/downloads';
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
      return { label: '等配额', tone: 'gold' };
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
  let hasResourceWait = false;

  for (const p of scope) {
    const st = p.state.trim().toLowerCase();
    const defaultDests = p.destinations.filter((d) => !d.custom);
    if (st === 'unavailable') hasUnavailable = true;
    else if (st === 'waiting_login') hasWaitingLogin = true;
    else if (st === 'waiting_quota' || st === 'waiting_space') hasResourceWait = true;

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
  if (hasResourceWait) return { label: '配额或空间待恢复', tone: 'gold', needsSetup: false };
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
          {id === 'cloud' && !!cloudCount && <span className="text-[11px] tabular-nums text-[var(--gold)]">{cloudCount > 99 ? '99+' : cloudCount}</span>}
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
    const cloudCount = (data.counts?.active ?? 0) + (data.counts?.review ?? 0);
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
      <header className="flex flex-col gap-3 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] px-4 py-3.5 md:flex-row md:items-center md:justify-between">
        <h1 className="text-lg font-semibold text-[var(--ink)] sm:text-xl shrink-0">下载中心</h1>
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
  const anyBusy = busyAction !== null || remoteCancelBusyId !== null || batchReviewBusy !== null;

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
        {/* Top bar */}
        <header className="flex flex-col gap-3 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] px-4 py-3 xl:flex-row xl:items-center xl:justify-between">
          <div className="flex items-center justify-between gap-3">
            <h1 className="text-lg font-semibold text-[var(--ink)] sm:text-xl shrink-0">下载中心</h1>
            {canDownload && !isLinksView && !showOnboarding && (
              <div className="flex items-center gap-1.5 xl:hidden">
                <button
                  type="button"
                  aria-expanded={settingsOpen}
                  onClick={() => setSettingsOpen((prev) => !prev)}
                  className="inline-flex min-h-[34px] shrink-0 whitespace-nowrap items-center gap-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)]"
                >
                  <Settings className="h-3.5 w-3.5" />
                  <span>设置</span>
                </button>
                <button
                  type="button"
                  disabled={loading || anyBusy}
                  aria-label="刷新下载队列"
                  onClick={handleManualRefresh}
                  className="inline-flex min-h-[34px] shrink-0 items-center justify-center rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50"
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
                  cloudCount={(data?.counts?.active ?? 0) + (data?.counts?.review ?? 0)}
                />
              )}
              {canDownload && !isLinksView && !showOnboarding && (
                <div className="hidden xl:flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    aria-expanded={settingsOpen}
                    onClick={() => setSettingsOpen((prev) => !prev)}
                    className="inline-flex min-h-[36px] shrink-0 whitespace-nowrap items-center justify-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer"
                    style={
                      settingsOpen || providerSummary?.needsSetup
                        ? {
                            borderColor: 'color-mix(in srgb, var(--gold) 50%, transparent)',
                            backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                            color: 'var(--gold)',
                          }
                        : {
                            borderColor: 'var(--stroke)',
                            backgroundColor: 'var(--soft)',
                            color: 'var(--text-primary)',
                          }
                    }
                  >
                    <Settings className="h-3.5 w-3.5" />
                    <span>下载设置</span>
                    {providerSummary?.needsSetup && (
                      <span className="h-2 w-2 rounded-full bg-[var(--gold)]" aria-hidden="true" />
                    )}
                  </button>
                  <button
                    type="button"
                    disabled={loading || anyBusy}
                    aria-label="刷新下载队列"
                    title="刷新"
                    onClick={handleManualRefresh}
                    className="inline-flex min-h-[36px] shrink-0 whitespace-nowrap items-center justify-center rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer"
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
              className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4 space-y-4"
            >
              {/* Tabs */}
              <div
                role="tablist"
                aria-label="任务分类"
                className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap"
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
                      onClick={() => handleSelectTab(item.key)}
                      className="flex min-h-[40px] items-center justify-between gap-2 rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors disabled:opacity-50 sm:min-w-[116px] sm:text-sm focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                      style={
                        selected
                          ? {
                              borderColor: 'var(--gold)',
                              backgroundColor: 'color-mix(in srgb, var(--gold) 14%, transparent)',
                              color: 'var(--ink)',
                            }
                          : {
                              borderColor: 'var(--stroke)',
                              backgroundColor: 'var(--soft)',
                              color: 'var(--text-primary)',
                            }
                      }
                    >
                      <span>{item.label}</span>
                      <span
                        className="inline-flex min-w-[22px] shrink-0 items-center justify-center rounded-full px-1.5 py-0.5 text-xs font-semibold"
                        style={
                          selected
                            ? {
                                backgroundColor: 'var(--gold)',
                                color: 'var(--bg-root)',
                              }
                            : {
                                backgroundColor: 'var(--card)',
                                color: 'var(--text-dim)',
                              }
                        }
                      >
                        {count}
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* Batch retarget selection bar (current page only, up to 50) */}
              {retargetEnabled && pageRetargetableTasks.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={anyBusy}
                      onClick={() => {
                        const pageIds = pageRetargetableTasks.map((t) => t.task_id);
                        const allSelected =
                          pageIds.length > 0 &&
                          pageIds.every((id) => selectedRetargetIds.includes(id));
                        setSelectedRetargetIds(allSelected ? [] : pageIds);
                      }}
                      className="min-h-[30px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50"
                    >
                      {pageRetargetableTasks.every((t) =>
                        selectedRetargetIds.includes(t.task_id),
                      )
                        ? '取消全选'
                        : `全选本页可改（${pageRetargetableTasks.length}）`}
                    </button>

                    {selectedRetargetTasks.length > 0 && (
                      <span className="text-[var(--text-dim)] tabular-nums">
                        已选 {selectedRetargetTasks.length} 笔（单次最多 {MAX_RETARGET_SELECT} 笔）
                      </span>
                    )}
                  </div>

                  {selectedRetargetTasks.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={anyBusy}
                        onClick={() => setSelectedRetargetIds([])}
                        className="min-h-[30px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-dim)] hover:text-[var(--text-primary)] disabled:opacity-50"
                      >
                        清空
                      </button>
                      <button
                        type="button"
                        disabled={anyBusy}
                        onClick={() => setRetargetTasks(selectedRetargetTasks)}
                        className="inline-flex min-h-[30px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50"
                      >
                        <ArrowRightLeft className="h-3.5 w-3.5" />
                        <span>更换网盘或目录（{selectedRetargetTasks.length}）</span>
                      </button>
                    </div>
                  )}
                </div>
              )}

              {!isBossMode && tab === 'review' && data.review_counts && (
                <section aria-label="核对进度" className="space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap gap-2">
                      {([['failed', '失败'], ['manual', '待确认'], ['waiting', '等待入库']] as const)
                        .filter(([kind]) => (data.review_counts?.[kind] ?? 0) > 0 || activeQueue === 'review-' + kind)
                        .map(([kind, label]) => {
                          const key = 'review-' + kind;
                          const selected = activeQueue === key;
                          return (
                            <button key={key} type="button" aria-pressed={selected} disabled={loading || anyBusy}
                              onClick={() => selected ? handleClearQueue() : handleSelectQueue(key)}
                              className="rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--ink)] aria-pressed:border-[var(--accent)] aria-pressed:text-[var(--accent)]">
                              {label} {data.review_counts?.[kind]}
                            </button>
                          );
                        })}
                    </div>

                    {data.can_download && transportCfg.mode !== 'demo' && (
                      <div className="flex flex-wrap items-center gap-2">
                        {((data.review_counts.manual ?? 0) + (data.review_counts.waiting ?? 0) > 0 || (data.arrival_candidates ?? 0) > 0) && (
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void executeReviewBatch('recheck_all')}
                            className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--gold)] disabled:opacity-50"
                            style={{
                              borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                              backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                            }}
                          >
                            {batchReviewBusy === 'recheck_all' ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <RefreshCw className="h-3.5 w-3.5" />
                            )}
                            <span>{batchReviewBusy === 'recheck_all' ? '检查中...' : '一键重新检查'}</span>
                          </button>
                        )}
                        {((data.backup_candidates ?? 0) > 0 || data.items.some((t) => t.can_move_to_backup === true)) && (
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void executeReviewBatch('move_to_backup')}
                            className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 py-1.5 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50 cursor-pointer"
                          >
                            {batchReviewBusy === 'move_to_backup' ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <ArrowRightLeft className="h-3.5 w-3.5" />
                            )}
                            <span>
                              {batchReviewBusy === 'move_to_backup'
                                ? '转入中...'
                                : `一键转备用网盘（${data.backup_candidates ?? data.items.filter((t) => t.can_move_to_backup === true).length}）`}
                            </span>
                          </button>
                        )}
                        {(data.arrival_candidates ?? 0) > 0 && (
                          <button
                            type="button"
                            disabled={loading || anyBusy}
                            onClick={() => void executeReviewBatch('confirm_arrivals')}
                            className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 py-1.5 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50"
                          >
                            {batchReviewBusy === 'confirm_arrivals' ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <CheckCircle2 className="h-3.5 w-3.5" />
                            )}
                            <span>
                              {batchReviewBusy === 'confirm_arrivals'
                                ? '确认中...'
                                : `一键确认入库（${data.arrival_candidates}）`}
                            </span>
                          </button>
                        )}
                        {((data.clearable_review_count ?? 0) > 0 || (data.review_counts.failed ?? 0) > 0 || (data.review_counts.manual ?? 0) > 0) && (
                          confirmDismissFailed ? (
                            <div className="inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-xs"
                              style={{
                                borderColor: 'color-mix(in srgb, var(--danger) 45%, transparent)',
                                backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                              }}
                            >
                              <span className="text-[var(--danger)]">
                                清理 {data.clearable_review_count ?? data.review_counts.failed ?? 0} 条失败/缺失记录？
                              </span>
                              <button
                                type="button"
                                disabled={loading || anyBusy}
                                onClick={() => void executeReviewBatch('dismiss_failed')}
                                className="rounded bg-[var(--danger)] px-2 py-0.5 font-medium text-white disabled:opacity-50"
                              >
                                {batchReviewBusy === 'dismiss_failed' ? '清理中' : '确认'}
                              </button>
                              <button
                                type="button"
                                disabled={loading || anyBusy}
                                onClick={() => setConfirmDismissFailed(false)}
                                className="rounded border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-[var(--text-dim)]"
                              >
                                取消
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              disabled={loading || anyBusy}
                              onClick={() => setConfirmDismissFailed(true)}
                              className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--danger)] disabled:opacity-50"
                              style={{
                                borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                                backgroundColor: 'color-mix(in srgb, var(--danger) 8%, transparent)',
                              }}
                            >
                              <Ban className="h-3.5 w-3.5" />
                              <span>
                                {(data.clearable_review_count ?? data.review_counts.failed ?? 0) > 0
                                  ? `清理失败/缺失记录（${data.clearable_review_count ?? data.review_counts.failed}）`
                                  : '清理已缺失记录'}
                              </span>
                            </button>
                          )
                        )}
                      </div>
                    )}
                  </div>
                  {activeQueue === 'review-manual' && (
                    <p className="text-xs leading-relaxed text-[var(--text-dim)]">
                      点「一键重新检查」可重新查询网盘状态，已失败的任务会自动归入「失败」方便清理。
                    </p>
                  )}
                </section>
              )}
              {!isBossMode && tab === 'active' && data.can_download && transportCfg.mode !== 'demo' && (data.arrival_candidates ?? 0) > 0 && (
                <div
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-xs"
                  style={{
                    borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                  }}
                >
                  <span className="text-[var(--ink)] leading-relaxed">
                    有 <strong className="text-[var(--gold)]">{data.arrival_candidates}</strong> 部云端已完成的影片已在片库中找到对应新文件（文件名缺少原版本标记），可直接一键收口。
                  </span>
                  <button
                    type="button"
                    disabled={loading || anyBusy}
                    onClick={() => void executeReviewBatch('confirm_arrivals')}
                    className="inline-flex min-h-[32px] shrink-0 items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50"
                  >
                    {batchReviewBusy === 'confirm_arrivals' ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <CheckCircle2 className="h-3.5 w-3.5" />
                    )}
                    <span>
                      {batchReviewBusy === 'confirm_arrivals'
                        ? '确认中...'
                        : `一键确认入库（${data.arrival_candidates}）`}
                    </span>
                  </button>
                </div>
              )}
              {activeQueue?.startsWith('group-') && (
                <button type="button" onClick={handleClearQueue} className="text-sm text-[var(--accent)]">已筛选 {data.total} 笔 · 清除筛选</button>
              )}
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

              {/* Empty state */}
              {data.items.length === 0 ? (
                <div className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-10 text-center space-y-2">
                  <Download className="mx-auto h-5 w-5 text-[var(--text-dim)]" />
                  <p className="text-sm font-medium text-[var(--ink)]">
                    {activeQueue
                      ? '这个分组暂无任务'
                      : tab === 'active'
                        ? '暂无进行中或等待中的任务'
                        : tab === 'review'
                          ? '暂无待核实任务'
                          : tab === 'completed'
                            ? '暂无已入库任务'
                            : '暂无下载记录'}
                  </p>
                  {activeQueue && (
                    <button
                      type="button"
                      disabled={loading || anyBusy}
                      onClick={handleClearQueue}
                      className="inline-flex min-h-[34px] items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3.5 py-1.5 text-xs font-medium text-[var(--ink)] disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                    >
                      返回全部任务
                    </button>
                  )}
                </div>
              ) : (
                <div className={'grid grid-cols-1 items-start gap-3' + (data.items.length > 1 ? ' xl:grid-cols-2' : '')}>
                  {data.items.map((task) => {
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
                    const stateMeta: ReturnType<typeof getStateMeta> = isReceiptUncertain
                      ? hasMatchedTarget
                        ? { label: '目标版本已入库', tone: 'ink' }
                        : { label: '曾核实入库', tone: 'neutral' }
                      : isAwaitingVersionCheck
                        ? { label: '等待版本核对', tone: 'gold' }
                        : task.intermediate_released
                          ? { label: '中转已让位 · 等待网盘回执', tone: 'neutral' }
                        : task.cancel_status === 'pending'
                          ? { label: '远端取消处理中', tone: 'gold' }
                          : task.cancel_status === 'unknown'
                            ? { label: '远端取消结果未知', tone: 'danger' }
                            : task.cancel_status === 'confirmed'
                              ? { label: '远端已取消', tone: 'neutral' }
                              : isObservationActiveState && task.observation?.status === 'stalled'
                                ? { label: '长时间无进展', tone: 'gold' }
                                : isObservationActiveState && task.observation?.status === 'unknown'
                                  ? { label: '暂时无法核实', tone: 'neutral' }
                                  : isObservationActiveState && task.observation?.status === 'waiting'
                                    ? { label: '等待空位', tone: 'neutral' }
                                    : task.intermediate && task.state === 'submitted'
                                      ? { label: '中转排队 · 等待开始', tone: 'neutral' }
                                      : task.intermediate && task.state === 'running'
                                        ? { label: '中转执行中', tone: 'neutral' }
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
                      !isPendingProvider && normalizedProviderId !== 'bridge' &&
                      (!provider || provider.state.trim().toLowerCase() === 'unavailable');
                    const destInfo = provider?.destinations.find(
                      (d) => d.key === task.destination_key,
                    );
                    const uniqueSources = Array.from(
                      new Set(task.sources.map((s) => s.trim()).filter(Boolean)),
                    );
                    const allowedActions: DownloadAction[] = isReceiptUncertain
                      ? task.actions.includes('check')
                        ? ['check']
                        : []
                      : isCancelLocked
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
                    const reasonText = isBossMode
                      ? ''
                      : task.reason.trim() ||
                        (isAwaitingVersionCheck
                          ? '暂时无法确认这份资源的版本，等来源刷新后再次核对。尚未提交'
                          : '');
                    const showAutoCheckNote =
                      !isBossMode &&
                      task.state === 'needs_review' &&
                      task.auto_check === true &&
                      !reasonText.includes('新文件入库后会自动核对') &&
                      !task.check_hint?.includes('新文件入库后会自动核对');
                    const showUnavailableTargetNote =
                      !isBossMode && isReceiptUncertain && !hasMatchedTarget && !reasonText;
                    const matchLibraryText = isBossMode ? '' : (task.match_library?.trim() ?? '');
                    const checkHintText = '';
                    const canOpenMatchedFile =
                      !isBossMode && task.state === 'completed' && hasMatchedTarget;
                    const canConfirmArrival =
                      !isBossMode &&
                      !isDemoMode &&
                      canDownload &&
                      isDownloaded &&
                      task.can_confirm_arrival === true &&
                      Boolean(task.arrival_candidate);

                    const showRetargetCheckbox = retargetEnabled && pageRetargetableTasks.length > 0;
                    const isRetargetChecked = selectedRetargetIds.includes(task.task_id);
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

                    return (
                      <article
                        key={task.task_id}
                        className="min-w-0 rounded-xl border border-[var(--stroke)] bg-[var(--card)] p-4 space-y-3 [overflow-wrap:anywhere]"
                      >
                        {/* Header row */}
                        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                          <div className="flex items-start gap-2.5 min-w-0">
                            {showRetargetCheckbox && (
                              <input
                                type="checkbox"
                                aria-label={
                                  canRetargetTask
                                    ? `选择 ${displayTitle}`
                                    : `${displayTitle}（不可更换）`
                                }
                                title={
                                  canRetargetTask
                                    ? !isRetargetChecked &&
                                      selectedRetargetIds.length >= MAX_RETARGET_SELECT
                                      ? `单次最多选择 ${MAX_RETARGET_SELECT} 笔`
                                      : '勾选用于批量更换网盘或目录'
                                    : task.retarget_reason?.trim() || '当前状态不可更换网盘或目录'
                                }
                                checked={isRetargetChecked}
                                disabled={
                                  anyActionBusy ||
                                  !canRetargetTask ||
                                  (!isRetargetChecked &&
                                    selectedRetargetIds.length >= MAX_RETARGET_SELECT)
                                }
                                onChange={() => toggleRetargetSelect(task.task_id)}
                                className="mt-1 h-4 w-4 shrink-0 disabled:opacity-35"
                              />
                            )}
                            <div className="min-w-0 space-y-1.5">
                            <div className="flex flex-wrap items-center gap-1.5">
                              {!isBossMode && displayCode && (
                                <span className="inline-flex items-center rounded-md border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 font-mono text-xs font-medium text-[var(--gold)]">
                                  {displayCode}
                                </span>
                              )}

                              <span
                                className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium"
                                style={
                                  stateMeta.tone === 'danger'
                                    ? {
                                        color: 'var(--danger)',
                                        borderColor:
                                          'color-mix(in srgb, var(--danger) 42%, transparent)',
                                        backgroundColor:
                                          'color-mix(in srgb, var(--danger) 12%, transparent)',
                                      }
                                    : stateMeta.tone === 'gold'
                                      ? {
                                          color: 'var(--gold)',
                                          borderColor:
                                            'color-mix(in srgb, var(--gold) 42%, transparent)',
                                          backgroundColor:
                                            'color-mix(in srgb, var(--gold) 12%, transparent)',
                                        }
                                      : stateMeta.tone === 'ink'
                                        ? {
                                            color: 'var(--ink)',
                                            borderColor: 'var(--stroke)',
                                            backgroundColor: 'var(--card)',
                                          }
                                        : {
                                            color: 'var(--text-dim)',
                                            borderColor: 'var(--stroke)',
                                            backgroundColor: 'var(--card)',
                                          }
                                }
                              >
                                {task.state === 'completed' &&
                                  (!isReceiptUncertain || hasMatchedTarget) && (
                                    <CheckCircle2 className="h-3 w-3 shrink-0 text-[var(--gold)]" />
                                  )}
                                {isReceiptUncertain && !hasMatchedTarget && (
                                  <Info className="h-3 w-3 shrink-0" />
                                )}
                                {isAwaitingVersionCheck && (
                                  <Clock className="h-3 w-3 shrink-0" />
                                )}
                                {!isAwaitingVersionCheck && task.state === 'needs_review' && (
                                  <AlertTriangle className="h-3 w-3 shrink-0" />
                                )}
                                <span>{!isBossMode && task.review_kind === 'waiting' ? '等待入库'
                                  : !isBossMode && task.review_kind === 'manual' ? '待确认' : stateMeta.label}</span>
                              </span>

                              {!isBossMode && task.state === 'needs_review' && task.has_remote_receipt === false && (
                                <span className="text-xs text-[var(--text-dim)]">
                                  未拿到网盘任务号
                                </span>
                              )}
                              {isReceiptUncertain && (
                                <span
                                  className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium"
                                  style={
                                    task.remote_outcome
                                      ? {
                                          color: 'var(--text-primary)',
                                          borderColor: 'var(--stroke)',
                                          backgroundColor: 'var(--card)',
                                        }
                                      : {
                                          color: 'var(--gold)',
                                          borderColor:
                                            'color-mix(in srgb, var(--gold) 42%, transparent)',
                                          backgroundColor:
                                            'color-mix(in srgb, var(--gold) 12%, transparent)',
                                        }
                                  }
                                >
                                  <Info className="h-3 w-3 shrink-0" />
                                  <span>
                                    {task.remote_outcome === 'failed'
                                      ? '网盘回报失败'
                                      : task.remote_outcome === 'downloaded'
                                        ? '网盘已确认下载完成'
                                        : '网盘回执未确认'}
                                  </span>
                                </span>
                              )}

                              {!isReceiptUncertain &&
                                !isAwaitingVersionCheck &&
                                task.remote_outcome && (
                                  <span className="inline-flex items-center gap-1 rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-xs text-[var(--text-dim)]">
                                    <span>
                                      {task.remote_outcome === 'failed'
                                        ? '网盘回报失败'
                                        : '网盘已确认下载完成'}
                                    </span>
                                  </span>
                                )}

                              {task.paused && (
                                <span className="inline-flex items-center gap-1 rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-xs text-[var(--text-dim)]">
                                  <Pause className="h-3 w-3" />
                                  <span>已暂停</span>
                                </span>
                              )}

                              {task.migration_hold && (
                                <span
                                  className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium"
                                  style={{
                                    color: 'var(--gold)',
                                    borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                                    backgroundColor:
                                      'color-mix(in srgb, var(--gold) 10%, transparent)',
                                  }}
                                >
                                  <Lock className="h-3 w-3" />
                                  <span>交接冻结</span>
                                </span>
                              )}

                              {task.priority > 0 && (
                                <span
                                  className="inline-flex items-center gap-0.5 rounded-full border px-2 py-0.5 text-xs font-medium"
                                  style={{
                                    color: 'var(--gold)',
                                    borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                                    backgroundColor:
                                      'color-mix(in srgb, var(--gold) 10%, transparent)',
                                  }}
                                >
                                  <ArrowUp className="h-3 w-3" />
                                  <span>优先</span>
                                </span>
                              )}
                            </div>

                            <h3 className="text-sm font-semibold text-[var(--ink)] break-words">
                              {isBossMode ? '隐私遮罩中' : displayTitle}
                            </h3>
                            </div>
                          </div>

                          {task.legacy_order !== null && Number.isFinite(task.legacy_order) && (
                            <span className="inline-flex w-fit shrink-0 items-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-xs text-[var(--text-dim)]">
                              原排队位 #{task.legacy_order}
                            </span>
                          )}
                        </div>

                        {/* Progress */}
                        {!isReceiptUncertain && (progressPct !== null || task.state === 'running') && (
                          <div className="space-y-1">
                            <div className="flex items-center justify-between text-xs text-[var(--text-dim)]">
                              <span>
                                {isDownloaded ? '云盘进度' : '进度'}
                              </span>
                              <span className="font-medium text-[var(--text-primary)]">
                                {progressPct !== null
                                  ? `${progressPct}%`
                                  : task.observation?.status === 'unknown'
                                    ? '暂时无法核实'
                                    : task.observation?.status === 'stalled'
                                      ? '暂无进度'
                                      : task.observation?.status === 'waiting'
                                        ? '等待空位'
                                        : '同步中'}
                              </span>
                            </div>
                            {progressPct !== null && (
                              <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--card)]">
                                <div
                                  className="h-full rounded-full transition-all"
                                  style={{
                                    width: `${progressPct}%`,
                                    backgroundColor:
                                      !isAwaitingVersionCheck &&
                                      (task.state === 'failed' || task.state === 'needs_review')
                                        ? 'var(--danger)'
                                        : task.paused || task.state === 'cancelled'
                                          ? 'var(--text-dim)'
                                          : 'var(--gold)',
                                  }}
                                />
                              </div>
                            )}
                          </div>
                        )}

                        {/* Prominent target service -> folder & concise explanation */}
                        {task.can_compare && !isBossMode && <AlternateLinks key={task.revision} task={task} refresh={handleManualRefresh} />}
                        {task.intent && !isBossMode ? (
                          <TransferIntent value={task.intent} booked historical={isReceiptUncertain} />
                        ) : !task.intent && !isBossMode ? (
                          <div className="flex flex-wrap items-baseline gap-1 text-xs font-medium text-[var(--ink)] break-words">
                            {isReceiptUncertain && (
                              <span className="font-normal text-[var(--text-dim)]">提交时去向：</span>
                            )}
                            <span>{providerLabel}</span>
                            {task.destination_key && (
                              <>
                                <span aria-hidden="true" className="text-[var(--text-dim)]">→</span>
                                <span className={destInfo?.name ? 'text-[var(--ink)]' : 'text-[var(--gold)]'}>
                                  {destInfo
                                    ? destInfo.name || '未选文件夹'
                                    : task.destination_key === 'default'
                                      ? '默认保存目录'
                                      : '原任务目录'}
                                </span>
                              </>
                            )}
                          </div>
                        ) : null}

                        {/* Compact metadata */}
                        {(matchLibraryText ||
                          checkedAtLabel ||
                          (!task.intent && uniqueSources.length > 0) ||
                          updatedLabel) && (
                          <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-xs text-[var(--text-dim)]">
                            {matchLibraryText && (
                              <span>关联片库：{matchLibraryText}</span>
                            )}

                            {checkedAtLabel && (
                              <span className="tabular-nums">核实于 {checkedAtLabel}</span>
                            )}

                            {!task.intent && uniqueSources.length > 0 && (
                              <span>来源：{isBossMode ? '已隐藏' : uniqueSources.join('、')}</span>
                            )}

                            {updatedLabel && !checkedAtLabel && (
                              <span className="inline-flex items-center gap-1">
                                <Clock className="h-3 w-3" />
                                <span>{updatedLabel}</span>
                              </span>
                            )}
                          </div>
                        )}

                        {/* Actionable hint / reason only when needed */}
                        {(reasonText ||
                          showAutoCheckNote ||
                          showUnavailableTargetNote ||
                          stateMeta.actionHint ||
                          isProviderUnavailable ||
                          isIndexedWaiting ||
                          legacyInboxMapping ||
                          checkHintText) && (
                          <div
                            className="flex flex-col gap-1.5 rounded-lg border px-3 py-2 text-xs sm:flex-row sm:items-center sm:justify-between"
                            style={
                              isProviderUnavailable ||
                              (!isAwaitingVersionCheck && task.state === 'failed')
                                ? {
                                    borderColor:
                                      'color-mix(in srgb, var(--danger) 35%, transparent)',
                                    backgroundColor:
                                      'color-mix(in srgb, var(--danger) 8%, transparent)',
                                    color: 'var(--text-primary)',
                                  }
                                : isDownloaded ||
                                    isReceiptUncertain ||
                                    isAwaitingVersionCheck ||
                                    task.state === 'needs_review'
                                  ? {
                                      borderColor:
                                        'color-mix(in srgb, var(--gold) 35%, transparent)',
                                      backgroundColor:
                                        'color-mix(in srgb, var(--gold) 8%, transparent)',
                                      color: 'var(--text-primary)',
                                    }
                                  : {
                                      borderColor: 'var(--stroke)',
                                      backgroundColor: 'var(--card)',
                                      color: 'var(--text-dim)',
                                    }
                            }
                          >
                            <div className="space-y-0.5 min-w-0">
                              {isProviderUnavailable && (
                                <p className="font-medium text-[var(--danger)]">
                                  原服务暂不可用，恢复后可继续。
                                </p>
                              )}
                              {reasonText && <p className="break-words leading-relaxed">{reasonText}</p>}
                              {showUnavailableTargetNote && (
                                <p className="break-words leading-relaxed">
                                  当前无可直达的可用文件，请以片库当前权限与在线状态为准。
                                </p>
                              )}
                              {!reasonText && !showUnavailableTargetNote && stateMeta.actionHint && (
                                <p>{stateMeta.actionHint}</p>
                              )}
                              {showAutoCheckNote && (
                                <p className="text-[11px] text-[var(--text-dim)]">
                                  新文件入库后会自动核对。
                                </p>
                              )}
                              {isAdmin && isIndexedWaiting && !isBossMode && (
                                <p className="text-[11px] text-[var(--text-dim)]">
                                  <Link to="/admin?tab=sources" className="underline underline-offset-4">查看片库来源</Link>
                                </p>
                              )}
                              {canConfirmArrival && task.arrival_candidate && (
                                <p className="text-[11px] font-medium text-[var(--gold)] break-all">
                                  已找到新文件：{task.arrival_candidate.file_name}（{task.arrival_candidate.library_name}）
                                </p>
                              )}
                              {checkHintText && (
                                <p className="text-[11px] text-[var(--text-dim)]">
                                  {checkHintText}
                                </p>
                              )}
                            </div>

                            {legacyInboxMapping && !isBossMode ? (
                              <button
                                type="button"
                                onClick={() => handleOpenProviderSettings(task.provider)}
                                className="inline-flex min-h-[30px] shrink-0 items-center justify-center rounded-lg border px-2.5 py-1 text-xs font-medium text-[var(--gold)]"
                                style={{
                                  borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                                  backgroundColor:
                                    'color-mix(in srgb, var(--gold) 12%, transparent)',
                                }}
                              >
                                去服务设置关联片库
                              </button>
                            ) : needsProviderSetup ? (
                              <button
                                type="button"
                                onClick={() => handleOpenProviderSettings(task.provider)}
                                className="inline-flex min-h-[30px] shrink-0 items-center justify-center rounded-lg border px-2.5 py-1 text-xs font-medium text-[var(--gold)]"
                                style={{
                                  borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                                  backgroundColor:
                                    'color-mix(in srgb, var(--gold) 12%, transparent)',
                                }}
                              >
                                去服务设置处理
                              </button>
                            ) : null}
                          </div>
                        )}

                        {!isBossMode && !isReceiptUncertain && !isAwaitingVersionCheck && (
                          <TaskObservationEvidence
                            observation={task.observation}
                            cancelStatus={task.cancel_status}
                            hasServerReason={Boolean(reasonText)}
                          />
                        )}

                        {canPairArrival && (
                          <ArrivalLibrary
                            taskId={task.task_id}
                            disabled={anyActionBusy}
                            onPaired={handleSilentRefresh}
                            onOpenChange={(isOpen) =>
                              setArrivalOpenId((prev) =>
                                isOpen ? task.task_id : prev === task.task_id ? null : prev,
                              )
                            }
                          />
                        )}

                        {/* Backend-allowed actions only */}
                        {(allowedActions.length > 0 ||
                          canOpenMatchedFile ||
                          canConfirmArrival ||
                          canRetargetTask ||
                          canChooseFolder ||
                          canRemoteCancel) && (
                          <div className="flex flex-wrap items-center gap-2 border-t border-[var(--stroke)] pt-2.5">
                            {canConfirmArrival && (
                              <button
                                type="button"
                                disabled={anyActionBusy}
                                onClick={() => void executeTaskAction(task, 'confirm_arrival')}
                                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 py-1.5 text-xs font-semibold text-[var(--bg-root)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                              >
                                {isTaskBusy && busyAction?.action === 'confirm_arrival' ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  <CheckCircle2 className="h-3.5 w-3.5" />
                                )}
                                <span>
                                  {isTaskBusy && busyAction?.action === 'confirm_arrival'
                                    ? '确认中'
                                    : '确认已入库'}
                                </span>
                              </button>
                            )}
                            {canRetargetTask && (
                              <button
                                type="button"
                                disabled={anyActionBusy}
                                onClick={() => setRetargetTasks([task])}
                                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--gold)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                                style={{
                                  borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                                  backgroundColor:
                                    'color-mix(in srgb, var(--gold) 10%, transparent)',
                                }}
                              >
                                <ArrowRightLeft className="h-3.5 w-3.5" />
                                <span>换网盘/目录</span>
                              </button>
                            )}
                            {canChooseFolder && (
                              <button
                                type="button"
                                disabled={anyActionBusy}
                                onClick={() => setFolderTask(task)}
                                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--gold)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                                style={{
                                  borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                                  backgroundColor:
                                    'color-mix(in srgb, var(--gold) 10%, transparent)',
                                }}
                              >
                                <FolderOpen className="h-3.5 w-3.5" />
                                <span>选文件夹</span>
                              </button>
                            )}
                            {canOpenMatchedFile && (
                              <ArrivalLink
                                task={task}
                                refreshList={() => void fetchList(tab, offset)}
                                to={`/item/${task.matched_item_id}?tab=files&via=downloads&arrival=${task.matched_source_id}`}
                                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--gold)] focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                                style={{
                                  borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                                  backgroundColor:
                                    'color-mix(in srgb, var(--gold) 10%, transparent)',
                                }}
                              >
                                <HardDrive className="h-3.5 w-3.5" />
                                <span>{isReceiptUncertain ? '查看影片' : '查看 / 存本地'}</span>
                              </ArrivalLink>
                            )}
                            {allowedActions.map((action) => {
                              const meta = getActionMeta(action);
                              const isThisRunning =
                                isTaskBusy && busyAction?.action === action;
                              const displayLabel =
                                action === 'check'
                                  ? isDownloaded
                                    ? '检查入库'
                                    : '重新检查'
                                  : action === 'dismiss' && task.state !== 'failed'
                                    ? '移出列表'
                                    : meta.label;
                              const actionTitle =
                                action === 'check'
                                  ? checkHintText || meta.title
                                  : meta.title;

                              return (
                                <button
                                  key={action}
                                  type="button"
                                  title={actionTitle}
                                  disabled={anyActionBusy}
                                  onClick={() => handleTaskActionClick(task, action)}
                                  className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                                  style={
                                    meta.tone === 'danger'
                                      ? {
                                          color: 'var(--danger)',
                                          borderColor:
                                            'color-mix(in srgb, var(--danger) 42%, transparent)',
                                          backgroundColor:
                                            'color-mix(in srgb, var(--danger) 10%, transparent)',
                                        }
                                      : meta.tone === 'gold'
                                        ? {
                                            color: 'var(--gold)',
                                            borderColor:
                                              'color-mix(in srgb, var(--gold) 42%, transparent)',
                                            backgroundColor:
                                              'color-mix(in srgb, var(--gold) 10%, transparent)',
                                          }
                                        : {
                                            color: 'var(--text-primary)',
                                            borderColor: 'var(--stroke)',
                                            backgroundColor: 'var(--card)',
                                          }
                                  }
                                >
                                  {renderActionIcon(action, isThisRunning)}
                                  <span>{isThisRunning ? meta.busyLabel : displayLabel}</span>
                                </button>
                              );
                            })}
                            {canRemoteCancel && task.remote_cancel && (
                              <button
                                type="button"
                                disabled={anyActionBusy}
                                title={
                                  task.remote_cancel.scope === 'intermediate'
                                    ? '仅请求取消中间服务上的单笔任务（需单独确认，不删除文件）'
                                    : '仅请求取消网盘上的单笔任务（需单独确认，不删除文件）'
                                }
                                onClick={() => {
                                  if (!actionLockRef.current) setRemoteCancelTarget(task);
                                }}
                                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                                style={{
                                  color: 'var(--danger)',
                                  borderColor:
                                    'color-mix(in srgb, var(--danger) 42%, transparent)',
                                  backgroundColor:
                                    'color-mix(in srgb, var(--danger) 10%, transparent)',
                                }}
                              >
                                {isRemoteCancelRunning ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  <Ban className="h-3.5 w-3.5" />
                                )}
                                <span>
                                  {isRemoteCancelRunning
                                    ? '请求中'
                                    : getRemoteCancelButtonLabel(task.remote_cancel.scope)}
                                </span>
                              </button>
                            )}
                          </div>
                        )}

                        {canRecoverTask && (
                          <details className="rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 text-xs text-[var(--text-dim)]">
                            <summary className="cursor-pointer select-none font-medium text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2">
                              更多操作（确认原任务未送达时）
                            </summary>
                            <div className="mt-2 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                              <p className="min-w-0 leading-relaxed break-words">
                                缺少回执不等于失败；若你已核实网盘未收到该任务，可调整去向后再处理。
                              </p>
                              <button
                                type="button"
                                disabled={anyActionBusy}
                                onClick={() => setRecoverTask(task)}
                                className="inline-flex min-h-[34px] shrink-0 items-center justify-center gap-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                              >
                                <ArrowRightLeft className="h-3.5 w-3.5" />
                                <span>修改任务</span>
                              </button>
                            </div>
                          </details>
                        )}
                      </article>
                    );
                  })}
                </div>
              )}

              {totalPages > 1 && <div className="flex flex-col gap-2.5 border-t border-[var(--stroke)] pt-3 sm:flex-row sm:items-center sm:justify-between">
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
                <span>{cancelTarget.action === 'dismiss' ? '确认停止跟踪' : '确认取消待发'}</span>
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
