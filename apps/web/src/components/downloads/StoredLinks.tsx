import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  Eye,
  FolderOpen,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  Settings,
  Trash2,
  X,
} from 'lucide-react';
import {
  confirmSelection,
  copyStoredLinks,
  listStoredLinks,
  previewDownloads,
  removeStoredLinks,
  saveLink,
  transfersChanged,
} from '@/api/downloads';
import type {
  Destination,
  DownloadProvider,
  Routing,
  SelectionDraft,
  SelectionPolicy,
  SelectionPreview,
  StoredLink,
} from '@/api/downloads';
import { TaskFolderPicker } from './TaskFolderPicker';
import { TransferIntent } from './TransferIntent';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface StoredLinksProps {
  providers: DownloadProvider[];
  routes: Routing;
  restricted?: boolean;
  selection?: SelectionPolicy | null;
  dispatchEnabled: boolean;
  onChanged: () => void;
  onOpenSettings: () => void;
  onGoQueue: () => void;
  defaultPasteOpen?: boolean;
}

const PAGE_SIZE = 30;
const MAX_COPY_BATCH = 50;
const SINGLE_URI_RE = /^(?:magnet:\?|ed2k:\/\/)/i;

interface PreviewGroup {
  service: string;
  folder: string;
  count: number;
}

interface PreviewPanelState {
  mode: 'single' | 'multi';
  links: StoredLink[];
  serviceChoice: string; // '' | 'preferred' | providerId
  folderKey: string;
  onceFolder: Destination | null;
  loading: boolean;
  error: string;
  items: SelectionPreview[];
  groups: PreviewGroup[];
  drafts: SelectionDraft[];
}

function previewServiceBadge(state?: string): { label: string; danger: boolean } | null {
  switch ((state || '').trim().toLowerCase()) {
    case 'waiting_quota':
      return { label: '等待额度', danger: false };
    case 'waiting_space':
      return { label: '等待空间', danger: false };
    case 'waiting_login':
      return { label: '等待连接', danger: false };
    case 'waiting_destination':
      return { label: '未选文件夹', danger: false };
    case 'unavailable':
      return { label: '服务暂不可用', danger: true };
    default:
      return null;
  }
}

function formatTime(raw: string, withYear = false): string {
  const trimmed = raw.trim();
  if (!trimmed) return '';
  const dt = new Date(trimmed);
  if (Number.isNaN(dt.getTime())) return withYear ? '' : trimmed;
  const pad = (n: number) => String(n).padStart(2, '0');
  return withYear ? `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}` : `${dt.getMonth() + 1}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

function formatTitle(title: string, number: string): { code: string | null; text: string } {
  const t = title.trim();
  const n = number.trim();
  if (!t && !n) return { code: null, text: '未命名链接' };
  if (!n) return { code: null, text: t };
  if (!t) return { code: null, text: n };
  if (t.toLowerCase().includes(n.toLowerCase())) return { code: null, text: t };
  return { code: n, text: t };
}

function isProviderUsable(p?: DownloadProvider): boolean {
  return Boolean(p && p.state.trim().toLowerCase() !== 'unavailable');
}

export function StoredLinks({
  providers,
  routes,
  restricted = false,
  selection,
  dispatchEnabled,
  onChanged,
  onOpenSettings,
  onGoQueue,
  defaultPasteOpen = false,
}: StoredLinksProps) {
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);
  const uid = Number(authUser?.id ?? authUser?.user_id);

  const sessionKey = useMemo(() => {
    const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
    return `${accountKey}|${transportCfg.serverBase}`;
  }, [authUser, transportCfg]);

  const [queryInput, setQueryInput] = useState('');
  const [appliedQuery, setAppliedQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<StoredLink[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');

  const [pasteOpen, setPasteOpen] = useState(defaultPasteOpen);
  const [pasteUri, setPasteUri] = useState('');
  const [pasteTitle, setPasteTitle] = useState('');
  const [pasteError, setPasteError] = useState('');
  const [savingLink, setSavingLink] = useState(false);

  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [busyOp, setBusyOp] = useState<'copy' | 'remove' | 'confirm' | null>(null);
  const [manualCopyText, setManualCopyText] = useState<string | null>(null);
  const [confirmRemoveIds, setConfirmRemoveIds] = useState<string[] | null>(null);
  const [preview, setPreview] = useState<PreviewPanelState | null>(null);
  const [folderPickerOpen, setFolderPickerOpen] = useState(false);

  const mountedRef = useRef(true);
  const listSeqRef = useRef(0);
  const previewSeqRef = useRef(0);
  const actionLockRef = useRef(false);
  const prevSessionRef = useRef(sessionKey);
  const operation = useRef(0);
  const bossRef = useRef(isBossMode);
  bossRef.current = isBossMode;
  const previewBoxRef = useRef<HTMLDivElement | null>(null);
  const previewScrollKeyRef = useRef('');
  const previewKey = preview ? `${preview.mode}:${preview.links.map((l) => l.id).join(',')}:${preview.loading ? 0 : 1}` : '';
  useEffect(() => {
    if (!previewKey) { previewScrollKeyRef.current = ''; return; }
    if (isBossMode || document.hidden || previewScrollKeyRef.current === previewKey) return;
    previewScrollKeyRef.current = previewKey;
    const el = previewBoxRef.current;
    if (!el) return;
    const { top, bottom } = el.getBoundingClientRect();
    if (top < 76 || bottom > window.innerHeight - 94) {
      el.scrollIntoView({ block: top < 76 ? 'start' : 'nearest', inline: 'nearest' });
    }
  }, [previewKey, isBossMode]);

  const usableProviders = useMemo(() => providers.filter(isProviderUsable), [providers]);

  const clearTransient = useCallback((clearList: boolean) => {
    operation.current += 1;
    listSeqRef.current += 1;
    previewSeqRef.current += 1;
    setManualCopyText(null);
    setPasteUri('');
    setPasteTitle('');
    setPasteError('');
    setSelectedIds([]);
    setConfirmRemoveIds(null);
    setFolderPickerOpen(false);
    setPreview(null);
    if (clearList) {
      setItems([]);
      setTotal(0);
      setLoadError('');
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    const onPageHide = () => clearTransient(true);
    const onVisibility = () => {
      if (document.hidden) clearTransient(false);
    };
    window.addEventListener('pagehide', onPageHide);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      mountedRef.current = false;
      window.removeEventListener('pagehide', onPageHide);
      document.removeEventListener('visibilitychange', onVisibility);
      listSeqRef.current += 1;
      previewSeqRef.current += 1;
    };
  }, [clearTransient]);

  useEffect(() => {
    if (isBossMode || !authUser) {
      clearTransient(true);
    }
    if (prevSessionRef.current !== sessionKey) {
      prevSessionRef.current = sessionKey;
      setQueryInput('');
      setAppliedQuery('');
      setOffset(0);
      clearTransient(true);
    }
  }, [isBossMode, authUser, sessionKey, clearTransient]);

  useEffect(() => {
    if (defaultPasteOpen && !isBossMode) setPasteOpen(true);
  }, [defaultPasteOpen, isBossMode]);

  useEffect(() => {
    if (!confirmRemoveIds) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && busyOp === null) setConfirmRemoveIds(null);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [confirmRemoveIds, busyOp]);

  const fetchLinks = useCallback(
    async (q: string, nextOffset: number) => {
      if (!authUser || bossRef.current || document.hidden) return;
      const isSameSession = captureSession();
      const seq = ++listSeqRef.current;
      setLoading(true);
      setLoadError('');
      try {
        const res = await listStoredLinks(q, nextOffset, PAGE_SIZE);
        if (!mountedRef.current || !isSameSession() || seq !== listSeqRef.current || bossRef.current) return;
        if (uid && res.user_id && res.user_id !== uid) {
          clearTransient(true);
          return;
        }
        const list = Array.isArray(res.items) ? res.items : [];
        const nextTotal = typeof res.total === 'number' && Number.isFinite(res.total) ? Math.max(0, res.total) : 0;
        if (nextOffset > 0 && list.length === 0 && nextTotal > 0) {
          const safeOffset = Math.floor((nextTotal - 1) / PAGE_SIZE) * PAGE_SIZE;
          if (safeOffset !== nextOffset) {
            setOffset(safeOffset);
            return;
          }
        }
        setItems(list);
        setTotal(nextTotal);
        setSelectedIds((prev) => {
          const valid = new Set(list.map((it) => it.id));
          return prev.filter((id) => valid.has(id));
        });
      } catch {
        if (!mountedRef.current || !isSameSession() || seq !== listSeqRef.current) return;
        setLoadError('读取已存链接失败，请稍后刷新重试。');
      } finally {
        if (mountedRef.current && seq === listSeqRef.current) setLoading(false);
      }
    },
    [authUser, captureSession, uid, clearTransient],
  );

  useEffect(() => {
    if (!authUser || isBossMode) return;
    void fetchLinks(appliedQuery, offset);
  }, [authUser, isBossMode, sessionKey, appliedQuery, offset, fetchLinks]);

  const handleSaveManualLink = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!authUser || isBossMode || actionLockRef.current) return;
    const raw = pasteUri.trim();
    if (!raw || /[\r\n]/.test(raw) || !SINGLE_URI_RE.test(raw)) {
      setPasteError('请贴入单条磁力或 ED2K 链接，不支持一次贴入多条。');
      return;
    }
    const isSameSession = captureSession();
    actionLockRef.current = true;
    setSavingLink(true);
    setPasteError('');
    try {
      const res = await saveLink({
        selected_uri: raw,
        title: pasteTitle.trim() || undefined,
        origin: 'manual',
      });
      if (!mountedRef.current || !isSameSession() || bossRef.current) return;
      // Clear raw URI immediately so it never lingers in DOM.
      setPasteUri('');
      setPasteTitle('');
      pushToast(res.created ? '链接已保存，尚未下载' : '该链接已在收藏中，本次没有发送', 'accent');
      transfersChanged();
      onChanged();
      void fetchLinks(appliedQuery, offset);
    } catch {
      if (!mountedRef.current || !isSameSession()) return;
      setPasteError('保存链接失败，请检查链接格式后重试。');
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) setSavingLink(false);
    }
  };

  const handleCopyIds = async (ids: string[], open = false) => {
    if (!authUser || isBossMode || actionLockRef.current || ids.length === 0) return;
    if (ids.length > MAX_COPY_BATCH) {
      pushToast(`单次最多复制 ${MAX_COPY_BATCH} 条链接`, 'danger');
      return;
    }
    const isSameSession = captureSession();
    const seq = ++operation.current;
    const active = () => mountedRef.current && isSameSession() && !bossRef.current && !document.hidden && seq === operation.current;
    actionLockRef.current = true;
    setBusyOp('copy');
    setManualCopyText(null);
    try {
      const res = await copyStoredLinks(ids);
      if (!active()) return;
      const uris = Array.isArray(res.uris) ? res.uris.filter(Boolean) : [];
      if (uris.length === 0) {
        pushToast('未获取到可复制的链接，请刷新重试', 'danger');
        return;
      }
      const joined = uris.join('\n');
      if (open && uris.length === 1) {
        const url = uris[0];
        if (/^(?:magnet:\?|ed2k:\/\/\|file\|)/i.test(url) && !/[\u0000-\u001f"\\]|%(?:0a|0d|00|22)/i.test(url)) {
          const a = document.createElement('a');
          a.rel = 'noreferrer noopener';
          a.referrerPolicy = 'no-referrer';
          a.href = url;
          a.click();
        }
        // Browsers cannot report whether a handler is installed.
        pushToast('若没有打开应用，可复制链接到下载工具。', 'info', {
          label: '复制链接', run: () => { if (active()) void handleCopyIds(ids); },
        });
        return;
      }
      try {
        await navigator.clipboard.writeText(joined);
        if (!active()) return;
        pushToast(`已复制 ${uris.length} 条链接`, 'accent');
      } catch {
        // Fallback: expose transient manual-select textarea only after explicit copy failure.
        if (!active()) return;
        setManualCopyText(joined);
        pushToast('浏览器阻止了自动复制，请在下方手动全选复制', 'info');
      }
    } catch {
      if (!mountedRef.current || !isSameSession()) return;
      pushToast('获取链接失败，请稍后重试', 'danger');
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) setBusyOp(null);
    }
  };

  const handleConfirmRemove = async () => {
    if (!confirmRemoveIds || confirmRemoveIds.length === 0 || !authUser || isBossMode || actionLockRef.current) return;
    const targetIds = confirmRemoveIds;
    const isSameSession = captureSession();
    actionLockRef.current = true;
    setBusyOp('remove');
    try {
      const res = await removeStoredLinks(targetIds);
      if (!mountedRef.current || !isSameSession() || bossRef.current) return;
      setConfirmRemoveIds(null);
      setSelectedIds((prev) => prev.filter((id) => !targetIds.includes(id)));
      setPreview((prev) =>
        prev && prev.links.some((l) => targetIds.includes(l.id)) ? null : prev,
      );
      pushToast(`已移除 ${res.removed} 条已存链接`, 'info');
      transfersChanged();
      onChanged();
      void fetchLinks(appliedQuery, offset);
    } catch {
      if (!mountedRef.current || !isSameSession()) return;
      pushToast('移除链接失败，请刷新重试', 'danger');
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) setBusyOp(null);
    }
  };

  const buildDrafts = useCallback(
    (
      links: StoredLink[],
      serviceChoice: string,
      folderKey: string,
      onceFolder: Destination | null,
    ): { drafts: SelectionDraft[]; error: string } => {
      const drafts: SelectionDraft[] = [];
      const singleOverride =
        links.length === 1
          ? onceFolder
            ? { once_folder_id: onceFolder.id }
            : folderKey
              ? { folder_key: folderKey }
              : {}
          : {};
      for (const link of links) {
        if (restricted) {
          const rule = selection?.routes[link.protocol];
          if (!rule || !rule.available) {
            return { drafts: [], error: '当前规则未开放此协议的发送服务，仅可保存或复制。' };
          }
          drafts.push({
            link_id: link.id,
            provider: rule.provider,
            selection_revision: selection?.revision,
            ...singleOverride,
          });
          continue;
        }
        if (!serviceChoice) {
          return { drafts: [], error: '请先选择要发送到的接收服务。' };
        }
        if (serviceChoice === 'preferred') {
          const pref = (routes[link.protocol] ?? '').trim();
          if (!pref) {
            return { drafts: [], error: '所选链接包含未设置分流偏好的协议，请直接选择具体接收服务。' };
          }
          drafts.push({
            link_id: link.id,
            provider: pref,
            use_route: true,
            ...singleOverride,
          });
        } else {
          drafts.push({
            link_id: link.id,
            provider: serviceChoice,
            use_route: false,
            ...singleOverride,
          });
        }
      }
      return { drafts, error: '' };
    },
    [restricted, selection, routes],
  );

  const runPreview = useCallback(
    async (
      mode: 'single' | 'multi',
      links: StoredLink[],
      serviceChoice: string,
      folderKey: string,
      onceFolder: Destination | null = null,
    ) => {
      if (!authUser || bossRef.current || document.hidden) return;
      const effectiveOnce = mode === 'single' ? onceFolder : null;
      const effectiveFolderKey = mode === 'single' && !effectiveOnce ? folderKey : '';
      setFolderPickerOpen(false);
      const { drafts, error } = buildDrafts(links, serviceChoice, effectiveFolderKey, effectiveOnce);
      const seq = ++previewSeqRef.current;

      if (error || drafts.length === 0) {
        setPreview({
          mode,
          links,
          serviceChoice,
          folderKey: effectiveFolderKey,
          onceFolder: effectiveOnce,
          loading: false,
          error,
          items: [],
          groups: [],
          drafts: [],
        });
        return;
      }

      const isSameSession = captureSession();
      setPreview({
        mode,
        links,
        serviceChoice,
        folderKey: effectiveFolderKey,
        onceFolder: effectiveOnce,
        loading: true,
        error: '',
        items: [],
        groups: [],
        drafts,
      });

      try {
        const res = await previewDownloads(drafts);
        if (!mountedRef.current || !isSameSession() || seq !== previewSeqRef.current || bossRef.current || document.hidden) {
          return;
        }
        const previewItems = Array.isArray(res.items) ? res.items : [];
        const groups = Array.isArray(res.groups) ? res.groups : [];
        const resolvedDrafts =
          mode === 'single'
            ? effectiveOnce
              ? [{ ...drafts[0], once_folder_id: effectiveOnce.id }]
              : previewItems[0]?.folder_key
                ? [{ ...drafts[0], folder_key: previewItems[0].folder_key }]
                : drafts
            : drafts;
        setPreview({
          mode,
          links,
          serviceChoice,
          folderKey: effectiveFolderKey,
          onceFolder: effectiveOnce,
          loading: false,
          error: '',
          items: previewItems,
          groups,
          drafts: resolvedDrafts,
        });
      } catch {
        if (!mountedRef.current || !isSameSession() || seq !== previewSeqRef.current) return;
        setPreview({
          mode,
          links,
          serviceChoice,
          folderKey: effectiveFolderKey,
          onceFolder: effectiveOnce,
          loading: false,
          error: '生成去向预览失败，请检查服务连接后重试。',
          items: [],
          groups: [],
          drafts: [],
        });
      }
    },
    [authUser, buildDrafts, captureSession],
  );

  const openPreviewForLinks = (mode: 'single' | 'multi', links: StoredLink[]) => {
    if (isBossMode || links.length === 0) return;
    setManualCopyText(null);
    setFolderPickerOpen(false);
    // Pre-select user's route preference or the sole legal service (never auto-submit).
    const allHavePreferred =
      !restricted && links.every((l) => Boolean((routes[l.protocol] ?? '').trim()));
    const initialChoice = restricted
      ? 'policy'
      : allHavePreferred
        ? 'preferred'
        : usableProviders.length === 1
          ? usableProviders[0].id
          : '';
    if (restricted || initialChoice) {
      void runPreview(mode, links, initialChoice, '', null);
    } else {
      previewSeqRef.current += 1;
      setPreview({
        mode,
        links,
        serviceChoice: '',
        folderKey: '',
        onceFolder: null,
        loading: false,
        error: '',
        items: [],
        groups: [],
        drafts: [],
      });
    }
  };

  const handleConfirmSingle = async (confirmHistory = false) => {
    if (!preview || preview.mode !== 'single' || preview.loading || actionLockRef.current || !authUser || isBossMode) {
      return;
    }
    const item = preview.items[0];
    const draft = preview.drafts[0];
    const link = preview.links[0];
    const allowHistory = Boolean(
      confirmHistory && item && !item.can_confirm && item.history_review && !item.existing &&
      item.provider?.trim() && item.service?.trim() && item.folder?.trim() && item.revision?.trim(),
    );
    if (!item || !draft || !link || link.submitted || (!item.can_confirm && !allowHistory)) return;

    const isSameSession = captureSession();
    actionLockRef.current = true;
    setBusyOp('confirm');
    try {
      const { created, task } = await confirmSelection(draft, item.revision, allowHistory);
      if (!mountedRef.current || !isSameSession() || bossRef.current) return;
      setPreview(null);
      transfersChanged();
      onChanged();
      if (!created) {
        pushToast('下载中心已有记录，未重复提交', 'info');
      } else if (task.state === 'needs_review') {
        pushToast('已留待核实，不会自动重发', 'info');
      } else {
        pushToast(
          dispatchEnabled || restricted ? '已加入下载队列，一分钟内可撤回' : '已加入下载队列，暂未发送',
          'accent',
        );
      }
      void fetchLinks(appliedQuery, offset);
    } catch (err: unknown) {
      if (!mountedRef.current || !isSameSession() || bossRef.current) return;
      previewSeqRef.current += 1;
      setPreview(null);
      const status = typeof err === 'object' && err !== null && 'status' in err && typeof (err as { status?: unknown }).status === 'number' ? (err as { status: number }).status : 0;
      const msg = status === 409 ? '所选链接或任务状态已变化，请重新预览后再确认'
        : status === 403 ? '当前账号无权执行该操作' : '未能确认提交结果，请先核对队列，不要重复发送';
      pushToast(msg, 'danger');
      void fetchLinks(appliedQuery, offset);
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) setBusyOp(null);
    }
  };

  if (isBossMode) {
    return (
      <section className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-5 text-xs text-[var(--gold)]">
        隐私遮罩已开启，已隐藏收藏的链接并关闭预览。
      </section>
    );
  }

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.min(totalPages, Math.floor(offset / PAGE_SIZE) + 1);
  const selectedLinks = items.filter((it) => selectedIds.includes(it.id));
  const anyUsableProvider = usableProviders.length > 0;
  const singlePreview = preview?.mode === 'single' ? preview.items[0] : undefined;
  const singleLink = preview?.mode === 'single' ? preview.links[0] : undefined;
  const singleProviderId = preview?.mode === 'single' ? preview.drafts[0]?.provider || '' : '';
  const singleReady = Boolean(
    preview && preview.mode === 'single' && !preview.loading && !preview.error &&
    !folderPickerOpen && singlePreview && singleLink && !singleLink.submitted && busyOp === null,
  );
  const canConfirmHistory = Boolean(
    singleReady && singlePreview && !singlePreview.can_confirm && singlePreview.history_review &&
    !singlePreview.existing && singleProviderId && singlePreview.provider?.trim() &&
    singlePreview.service?.trim() && singlePreview.folder?.trim() && singlePreview.revision?.trim(),
  );
  const canConfirmSingle = Boolean(singleReady && singlePreview?.can_confirm);

  return (
    <section aria-label="已存链接" className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4 space-y-4">
      {/* Toolbar */}
      {(() => {
        const submittedIds = items.filter((it) => it.submitted).map((it) => it.id);
        const pendingIds = items.filter((it) => !it.submitted).map((it) => it.id);
        return (
          <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold text-[var(--ink)] sm:text-base">已存链接</h2>
              <span className="rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-0.5 text-xs text-[var(--text-dim)] tabular-nums">
                待发送 {pendingIds.length}{submittedIds.length > 0 ? ` · 已关联 ${submittedIds.length}` : ''}
              </span>
              {!anyUsableProvider && (
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs text-[var(--gold)]"
                  style={{
                    borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                  }}
                >
                  <Settings className="h-3 w-3" />
                  <span>连接云下载服务</span>
                </button>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {submittedIds.length > 0 ? (
                <button
                  type="button"
                  disabled={busyOp !== null}
                  onClick={() => setConfirmRemoveIds(submittedIds)}
                  className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs text-[var(--text-dim)] hover:text-white disabled:opacity-50"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  <span>清理已关联 ({submittedIds.length})</span>
                </button>
              ) : null}
              <button
                type="button"
                onClick={() => {
                  setPasteOpen((v) => !v);
                  setPasteError('');
                }}
                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium text-[var(--gold)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
                style={{
                  borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                  backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                }}
              >
                <Plus className="h-3.5 w-3.5" />
                <span>{pasteOpen ? '收起贴入' : '贴入新链接'}</span>
              </button>

              <button
                type="button"
                disabled={loading || busyOp !== null}
                onClick={() => void fetchLinks(appliedQuery, offset)}
                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
                <span>刷新</span>
              </button>
            </div>
          </div>
        );
      })()}

      {/* Manual paste single link */}
      {pasteOpen && (
        <form
          onSubmit={(e) => void handleSaveManualLink(e)}
          className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3.5 space-y-2.5"
        >
          <p className="text-xs text-[var(--text-dim)]">
            每次粘贴一条磁力或电驴链接。收藏后不会自动下载。
          </p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <input
              type="text"
              value={pasteUri}
              disabled={savingLink}
              onChange={(e) => {
                setPasteUri(e.target.value);
                setPasteError('');
              }}
              placeholder="贴入单条 magnet:? 或 ed2k:// 链接"
              aria-label="磁力或 ED2K 链接"
              className="min-h-[36px] sm:col-span-2 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
            />
            <input
              type="text"
              value={pasteTitle}
              disabled={savingLink}
              onChange={(e) => setPasteTitle(e.target.value)}
              placeholder="备注片名（可选）"
              aria-label="备注片名"
              className="min-h-[36px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
            />
          </div>
          {pasteError && (
            <p role="alert" className="text-xs text-[var(--danger)]">
              {pasteError}
            </p>
          )}
          <div className="flex flex-wrap items-center justify-end gap-2">
            <button
              type="button"
              disabled={savingLink}
              onClick={() => {
                setPasteOpen(false);
                setPasteUri('');
                setPasteTitle('');
                setPasteError('');
              }}
              className="min-h-[34px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1 text-xs text-[var(--text-primary)]"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={savingLink || !pasteUri.trim()}
              className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3.5 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-45"
            >
              {savingLink && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              <span>{savingLink ? '保存中' : '保存链接'}</span>
            </button>
          </div>
        </form>
      )}

      {/* Search bar */}
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          const trimmed = queryInput.trim();
          setOffset(0);
          setAppliedQuery(trimmed);
          if (trimmed === appliedQuery && offset === 0) void fetchLinks(trimmed, 0);
        }}
      >
        <div className="relative flex-1 min-w-[180px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-dim)]" />
          <input
            type="text"
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
            placeholder="搜索片名、编号或来源…"
            aria-label="搜索已存链接"
            className="min-h-[36px] w-full rounded-xl border border-[var(--stroke)] bg-[var(--soft)] pl-8 pr-8 py-1.5 text-xs text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
          />
          {queryInput && (
            <button
              type="button"
              aria-label="清空搜索"
              onClick={() => {
                setQueryInput('');
                setAppliedQuery('');
                setOffset(0);
              }}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-dim)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        <button
          type="submit"
          disabled={loading}
          className="min-h-[36px] rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3.5 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50"
        >
          搜索
        </button>
      </form>

      {/* Manual copy fallback ONLY after clipboard failure */}
      {manualCopyText !== null && (
        <div className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-[var(--ink)]">
              手动复制链接（关闭、切页或开启隐私遮罩后立即清除）
            </span>
            <button
              type="button"
              onClick={() => setManualCopyText(null)}
              className="inline-flex items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-xs text-[var(--text-primary)]"
            >
              <X className="h-3 w-3" />
              <span>关闭并清除</span>
            </button>
          </div>
          <textarea
            readOnly
            rows={Math.min(5, Math.max(2, manualCopyText.split('\n').length))}
            value={manualCopyText}
            onFocus={(e) => e.currentTarget.select()}
            className="w-full rounded-lg border border-[var(--stroke)] bg-[var(--card)] p-2 font-mono text-[11px] text-[var(--text-primary)]"
          />
        </div>
      )}

      {/* Multi-select batch bar */}
      {selectedIds.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-2 text-xs">
          <div className="flex items-center gap-2">
            <span className="font-medium text-[var(--ink)]">已选 {selectedIds.length} 条</span>
            <button
              type="button"
              onClick={() => setSelectedIds([])}
              className="text-[var(--text-dim)] underline"
            >
              清空
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={busyOp !== null || selectedIds.length > MAX_COPY_BATCH}
              title={selectedIds.length > MAX_COPY_BATCH ? `单次最多复制 ${MAX_COPY_BATCH} 条` : undefined}
              onClick={() => void handleCopyIds(selectedIds)}
              className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-45"
            >
              <Copy className="h-3.5 w-3.5" />
              <span>复制所选</span>
            </button>

            {selectedLinks.length > 1 && (anyUsableProvider || restricted) && (
              <button
                type="button"
                disabled={busyOp !== null || selectedLinks.length > MAX_COPY_BATCH}
                onClick={() => openPreviewForLinks('multi', selectedLinks)}
                className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border px-2.5 py-1 text-xs text-[var(--gold)] disabled:opacity-45"
                style={{
                  borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                  backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                }}
              >
                <Eye className="h-3.5 w-3.5" />
                <span>只读预览去向</span>
              </button>
            )}

            <button
              type="button"
              disabled={busyOp !== null}
              onClick={() => setConfirmRemoveIds(selectedIds)}
              className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border px-2.5 py-1 text-xs text-[var(--danger)] disabled:opacity-45"
              style={{
                borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
              }}
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>移除所选</span>
            </button>
          </div>
        </div>
      )}

      {/* Preview / Single-item confirm drawer */}
      {preview && (
        <div ref={previewBoxRef} className="scroll-mt-20 scroll-mb-24 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3.5 space-y-3 text-xs">
          <div className="flex items-center justify-between gap-2">
            <div className="font-semibold text-[var(--ink)]">
              {preview.mode === 'single'
                ? '确认发送去向（单条）'
                : `只读去向预览（共 ${preview.links.length} 条 · 不支持批量发送）`}
            </div>
            <button
              type="button"
              aria-label="关闭预览"
              onClick={() => {
                previewSeqRef.current += 1;
                setFolderPickerOpen(false);
                setPreview(null);
              }}
              className="rounded p-1 text-[var(--text-dim)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {/* Explicit service selection when not restricted */}
          {!restricted && (
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <label htmlFor="stored-link-service" className="shrink-0 text-[var(--text-dim)]">
                接收服务
              </label>
              <select
                id="stored-link-service"
                disabled={preview.loading || busyOp !== null}
                value={preview.serviceChoice}
                onChange={(e) => void runPreview(preview.mode, preview.links, e.target.value, '', null)}
                className="min-h-[34px] flex-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)]"
              >
                <option value="">请选择接收服务</option>
                {preview.links.every((l) => Boolean((routes[l.protocol] ?? '').trim())) && (
                  <option value="preferred">使用我的分流偏好</option>
                )}
                {usableProviders.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name || p.id}
                  </option>
                ))}
              </select>
            </div>
          )}

          {preview.loading && (
            <div className="flex items-center gap-2 py-3 text-[var(--text-dim)]">
              <Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" />
              <span>正在按规则预览去向…</span>
            </div>
          )}

          {preview.error && (
            <p role="alert" className="text-[var(--danger)]">
              {preview.error}
            </p>
          )}

          {/* Multi-select read-only group summary */}
          {preview.mode === 'multi' && preview.groups.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {preview.groups.map((g, i) => (
                <span
                  key={`${g.service}-${g.folder}-${i}`}
                  className="rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-[11px] text-[var(--text-primary)]"
                >
                  {g.service} → {g.folder || '未定目录'}（{g.count} 条）
                </span>
              ))}
            </div>
          )}

          {/* Per-item preview details */}
          {preview.items.length > 0 && (
            <div className={preview.mode === 'multi' ? 'space-y-2 max-h-60 overflow-y-auto' : 'space-y-2'}>
              {preview.items.map((item, idx) => {
                const { code, text } = formatTitle(item.title, item.number);
                return (
                  <div
                    key={`${item.revision}-${idx}`}
                    className="rounded-lg border border-[var(--stroke)] bg-[var(--card)] p-2.5 space-y-1.5"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      {(() => {
                        const badge = previewServiceBadge(item.service_state);
                        if (!badge) return null;
                        return (
                          <span
                            className="rounded-full border px-2 py-0.5 text-[11px] font-medium"
                            style={
                              badge.danger
                                ? {
                                    color: 'var(--danger)',
                                    borderColor: 'color-mix(in srgb, var(--danger) 42%, transparent)',
                                    backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                                  }
                                : {
                                    color: 'var(--gold)',
                                    borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                                    backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                                  }
                            }
                          >
                            {badge.label}
                          </span>
                        );
                      })()}
                      {preview.mode === 'single' && preview.onceFolder && (
                        <span className="rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]">
                          仅本次指定
                        </span>
                      )}
                      {code && (
                        <span className="rounded border border-[var(--stroke)] bg-[var(--soft)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--gold)]">
                          {code}
                        </span>
                      )}
                      <span className="font-medium text-[var(--ink)] break-words">{text}</span>
                      {item.existing && (
                        <span
                          className="rounded-full border px-2 py-0.5 text-[11px]"
                          style={{
                            color: 'var(--gold)',
                            borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                            backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                          }}
                        >
                          已有记录
                        </span>
                      )}
                    </div>

                    {(item.service?.trim() || item.folder?.trim()) && <TransferIntent value={item} />}
                    {item.note && (
                      <p className="text-[11px] text-[var(--gold)] break-words">{item.note}</p>
                    )}
                    {item.history_review && (
                      <p className="text-[11px] text-[var(--text-dim)]">
                        本库记录时间：{formatTime(item.history_review.observed_at || '', true) || '未知'}
                      </p>
                    )}

                    {/* Single-item destination choice (bound destinations + one-time folder picker) */}
                    {preview.mode === 'single' && (item.destinations.length > 0 || item.can_choose_folder) && (
                      <div className="space-y-1.5 pt-1">
                        {item.destinations.length > 0 && (
                          <div className="flex flex-col gap-1.5 sm:flex-row sm:items-center">
                            <label htmlFor="stored-link-folder" className="shrink-0 text-[11px] text-[var(--text-dim)]">
                              本次目录
                            </label>
                            <select
                              id="stored-link-folder"
                              disabled={preview.loading || busyOp !== null}
                              value={preview.onceFolder ? '' : (preview.folderKey || item.folder_key || '')}
                              onChange={(e) =>
                                void runPreview(
                                  'single',
                                  preview.links,
                                  preview.serviceChoice,
                                  e.target.value,
                                  null,
                                )
                              }
                              className="min-h-[32px] flex-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2 py-1 text-xs text-[var(--text-primary)]"
                            >
                              {(preview.onceFolder || !(preview.folderKey || item.folder_key)) && (
                                <option value="">
                                  {preview.onceFolder
                                    ? '已指定本次位置'
                                    : '请选择保存位置'}
                                </option>
                              )}
                              {item.destinations.map((d) => (
                                <option key={d.key} value={d.key}>
                                  {d.label || d.key}
                                  {d.name ? `（${d.name}）` : '（未选文件夹）'}
                                </option>
                              ))}
                            </select>
                          </div>
                        )}

                        <div className="flex flex-wrap items-center gap-2">
                          {item.can_choose_folder && singleProviderId && (
                            <button
                              type="button"
                              disabled={preview.loading || busyOp !== null}
                              onClick={() => setFolderPickerOpen(true)}
                              className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium text-[var(--gold)] disabled:opacity-45"
                              style={{
                                borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                                backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                              }}
                            >
                              <FolderOpen className="h-3.5 w-3.5" />
                              <span>{preview.onceFolder ? '换文件夹' : '只为这次选文件夹'}</span>
                            </button>
                          )}

                          {(preview.onceFolder || preview.folderKey) && (
                            <button
                              type="button"
                              disabled={preview.loading || busyOp !== null}
                              onClick={() =>
                                void runPreview(
                                  'single',
                                  preview.links,
                                  preview.serviceChoice,
                                  '',
                                  null,
                                )
                              }
                              className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-[11px] text-[var(--text-dim)] hover:text-[var(--text-primary)] disabled:opacity-45"
                            >
                              <RotateCcw className="h-3 w-3" />
                              <span>恢复默认</span>
                            </button>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {/* Footer: single-item explicit confirm ONLY; multi-select strictly read-only */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-[var(--stroke)]">
            <span className="text-[11px] text-[var(--text-dim)]">
              {preview.mode === 'multi'
                ? '多选预览仅核对去向，请对单条逐一确认加入。'
                : singlePreview && !singlePreview.can_confirm && !singlePreview.history_review
                  ? '当前不可提交，未发送任何任务。'
                  : !dispatchEnabled && !restricted
                    ? '确认后仅排队，开启发送后才会下载。'
                    : '仅加入当前这一条，一分钟内可撤回。'}
            </span>
            {preview.mode === 'single' && (
              <button
                type="button"
                disabled={!(canConfirmSingle || canConfirmHistory)}
                onClick={() => void handleConfirmSingle(canConfirmHistory)}
                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3.5 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-45"
              >
                {busyOp === 'confirm' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Send className="h-3.5 w-3.5" />
                )}
                <span>
                  {busyOp === 'confirm'
                    ? '确认中'
                    : canConfirmHistory
                      ? '已核对旧记录，确认重新发送'
                      : !dispatchEnabled && !restricted
                        ? '加入下载中心（仅排队）'
                        : '加入下载中心'}
                </span>
              </button>
            )}
          </div>
        </div>
      )}

      {/* Error */}
      {loadError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs text-[var(--danger)]"
          style={{
            borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
            backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
          }}
        >
          <span>{loadError}</span>
          <button
            type="button"
            onClick={() => void fetchLinks(appliedQuery, offset)}
            className="underline"
          >
            重试
          </button>
        </div>
      )}

      {/* List */}
      {loading && items.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-10 text-xs text-[var(--text-dim)]">
          <Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" />
          <span>加载已存链接…</span>
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-10 text-center space-y-2">
          <Link2 className="mx-auto h-5 w-5 text-[var(--text-dim)]" />
          <p className="text-sm font-medium text-[var(--ink)]">
            {appliedQuery ? '没有匹配的已存链接' : '还没有已存链接'}
          </p>
          <p className="text-xs text-[var(--text-dim)]">
            可点击上方「贴入新链接」，或在订阅池选好资源后保存到这里。
          </p>
        </div>
      ) : (
        <div className="space-y-2.5">
          {[...items]
            .sort((a, b) => Number(a.submitted) - Number(b.submitted))
            .map((link) => {
            const { code, text } = formatTitle(link.title, link.number);
            const checked = selectedIds.includes(link.id);
            const timeLabel = formatTime(link.created_at);

            return (
              <article
                key={link.id}
                className={`rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3 space-y-2 ${link.submitted ? 'opacity-70' : ''}`}
              >
                <div className="flex items-start gap-2.5">
                  <input
                    type="checkbox"
                    aria-label={`选择 ${text}`}
                    checked={checked}
                    disabled={busyOp !== null}
                    onChange={() =>
                      setSelectedIds((prev) =>
                        prev.includes(link.id)
                          ? prev.filter((id) => id !== link.id)
                          : [...prev, link.id],
                      )
                    }
                    className="mt-1 h-4 w-4 shrink-0"
                  />

                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {code && (
                        <span className="rounded border border-[var(--stroke)] bg-[var(--card)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--gold)]">
                          {code}
                        </span>
                      )}
                      <span className="rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-[11px] text-[var(--text-dim)]">
                        {link.protocol === 'ed2k' ? 'ED2K' : '磁力'}
                      </span>
                      {link.marks.map((m) => (
                        <span
                          key={m}
                          className="rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]"
                        >
                          {m}
                        </span>
                      ))}
                      {link.submitted && (
                        <button
                          type="button"
                          onClick={onGoQueue}
                          className="rounded-full border px-2 py-0.5 text-[11px] font-medium text-[var(--gold)]"
                          style={{
                            borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                            backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                          }}
                        >
                          已关联任务 · 去查看
                        </button>
                      )}
                    </div>

                    <h3 className="text-sm font-medium text-[var(--ink)] break-words">{text}</h3>

                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--text-dim)]">
                      {link.source && <span>来源：{link.source}</span>}
                      {timeLabel && (
                        <span className="inline-flex items-center gap-1">
                          <Clock className="h-3 w-3" />
                          <span>{timeLabel}</span>
                        </span>
                      )}
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 border-t border-[var(--stroke)] pt-2">
                  <button
                    type="button"
                    disabled={busyOp !== null}
                    onClick={() => void handleCopyIds([link.id])}
                    className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-45"
                  >
                    <Copy className="h-3.5 w-3.5" />
                    <span>复制</span>
                  </button>

                  <button type="button" disabled={busyOp !== null}
                    onClick={() => void handleCopyIds([link.id], true)}
                    className="min-h-[32px] rounded-lg border border-[var(--stroke)] px-2.5 text-xs disabled:opacity-45">
                    用本机应用打开
                  </button>
                  {!link.submitted && (anyUsableProvider || restricted) && (
                    <button
                      type="button"
                      disabled={busyOp !== null}
                      onClick={() => openPreviewForLinks('single', [link])}
                      className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium text-[var(--gold)] disabled:opacity-45"
                      style={{
                        borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                        backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                      }}
                    >
                      <Send className="h-3.5 w-3.5" />
                      <span>预览并发送</span>
                    </button>
                  )}

                  <button
                    type="button"
                    disabled={busyOp !== null}
                    onClick={() => setConfirmRemoveIds([link.id])}
                    className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border px-2.5 py-1 text-xs text-[var(--danger)] disabled:opacity-45"
                    style={{
                      borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                      backgroundColor: 'color-mix(in srgb, var(--danger) 8%, transparent)',
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span>移除</span>
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {totalPages > 1 && <div className="flex flex-col gap-2 border-t border-[var(--stroke)] pt-3 sm:flex-row sm:items-center sm:justify-between">
        <span className="text-xs text-[var(--text-dim)] tabular-nums">
          共 {total} 条（第 {currentPage} / {totalPages} 页）
        </span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={loading || offset <= 0}
            onClick={() => setOffset((v) => Math.max(0, v - PAGE_SIZE))}
            className="inline-flex min-h-[34px] flex-1 items-center justify-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1 text-xs text-[var(--text-primary)] disabled:opacity-45 sm:flex-initial"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            <span>上一页</span>
          </button>
          <button
            type="button"
            disabled={loading || offset + PAGE_SIZE >= total}
            onClick={() => setOffset((v) => v + PAGE_SIZE)}
            className="inline-flex min-h-[34px] flex-1 items-center justify-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1 text-xs text-[var(--text-primary)] disabled:opacity-45 sm:flex-initial"
          >
            <span>下一页</span>
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>}

      {/* Two-step remove confirmation */}
      {confirmRemoveIds && confirmRemoveIds.length > 0 && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-3">
          <div
            aria-hidden="true"
            onClick={() => {
              if (busyOp === null) setConfirmRemoveIds(null);
            }}
            className="fixed inset-0 bg-[var(--bg-root)] opacity-80"
          />
          <dialog
            open
            aria-modal="true"
            aria-labelledby="stored-links-remove-title"
            className="relative z-10 m-0 w-full max-w-md rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-5 text-[var(--text-primary)] shadow-2xl space-y-4"
          >
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--danger)]" />
              <div className="space-y-1">
                <h3 id="stored-links-remove-title" className="text-sm font-semibold text-[var(--ink)]">
                  确认移除 {confirmRemoveIds.length} 条已存链接？
                </h3>
                <p className="text-xs text-[var(--text-dim)]">
                  仅移除此处保存的链接记录，不会取消已有下载任务，也不会删除任何媒体文件。
                </p>
              </div>
            </div>
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                type="button"
                disabled={busyOp !== null}
                onClick={() => setConfirmRemoveIds(null)}
                className="min-h-[36px] rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-4 py-1.5 text-xs text-[var(--text-primary)]"
              >
                取消
              </button>
              <button
                type="button"
                disabled={busyOp !== null}
                onClick={() => void handleConfirmRemove()}
                className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg border px-4 py-1.5 text-xs font-semibold text-[var(--danger)]"
                style={{
                  borderColor: 'var(--danger)',
                  backgroundColor: 'color-mix(in srgb, var(--danger) 14%, transparent)',
                }}
              >
                {busyOp === 'remove' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                <span>确认移除</span>
              </button>
            </div>
          </dialog>
        </div>
      )}
      {/* One-time folder picker for single-item preview */}
      {preview?.mode === 'single' && singlePreview?.can_choose_folder && singleProviderId && (
        <TaskFolderPicker
          open={folderPickerOpen && !isBossMode}
          providerId={singleProviderId}
          providerName={singlePreview.service || ''}
          title="只为这次选文件夹"
          subtitle="仅用于本次提交，不会改动默认保存目录。"
          confirmLabel="用于本次预览"
          busy={preview.loading || busyOp !== null}
          onSelect={(folder) => {
            setFolderPickerOpen(false);
            void runPreview('single', preview.links, preview.serviceChoice, '', folder);
          }}
          onClose={() => setFolderPickerOpen(false)}
        />
      )}
    </section>
  );
}
