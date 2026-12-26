import { Link, useSearchParams } from 'react-router-dom';
import { SiteRulesPanel } from './SiteRulesPanel';
import { useMemoryAccess } from '@/components/PersonalMemory';
import { ExternalAccess } from './ExternalAccess';
import { DownloadServiceSettings } from '@/components/downloads/DownloadServiceSettings';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  Cpu,
  Download,
  HardDrive,
  PauseCircle,
  PlayCircle,
  Plus,
  Puzzle,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Sparkles,
  Tag,
  Trash2,
  Upload,
} from 'lucide-react';
import {
  changePluginInstallation,
  executeBackupRollback,
  exportV1Backup,
  fetchBackupList,
  fetchBackupRollbackInfo,
  fetchPlugins,
  fetchTranslatePlan,
  fetchUpdateManifest,
  fetchV1LlmConfig,
  fetchV1LlmUsage,
  importV1Backup,
  reloadPlugins,
  resetV1LlmBreaker,
  runPluginAction,
  runTranslateBackfill,
  saveV1LlmConfig,
  testV1LlmConfig,
  testV1LlmProfile,
  type V1LlmConfigResponse,
  type V1LlmConfigState,
  type V1LlmProfileItem,
  toggleV1LlmPause,
  triggerHotBackup,
  updatePluginConfig,
  updatePluginPurposes,
  type PluginDescriptor,
} from '@/api/averaV1';
import { cleanStorageBlock, fetchStorageReport } from '@/api/client';
import { useApp } from '@/state/appStore';
import { detectLlmPresetId, mergeLlmPresets } from '@/design/llmPresets';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import {
  DownloadToolsHint,
  PluginEmptyState,
  PluginFilterBar,
  PluginPurposeBadges,
  PluginPurposeEditor,
  SMALL_PLUGIN_THRESHOLD,
  computePluginFacets,
  filterPlugins,
  formatPurposeSaveError,
  getOrderedPurposes,
  getPluginAuthor,
  hasManualPurposeOverride,
  isLocalPlugin,
  isPluginError,
  normalizePurposeOptions,
  shouldShowDownloadHint,
  type PluginFilterState,
  type PluginViewItem,
} from './PluginFilters';

/* =========================================================================
 * 插件市场（按 config_schema 自动渲染设置表单）+ 原生 MCP + 设备会话与作用域令牌
 * ========================================================================= */
export type PluginSection = 'extensions' | 'sites' | 'downloads' | 'mcp' | 'userscript';

export const PluginsAndMcpPanel: React.FC<{ section?: PluginSection }> = ({ section }) => {
  const { pushToast, refreshPluginActions } = useApp();
  const { scope } = useMemoryAccess();
  const { data: pluginsRes, refetch: refetchPlugins, isError: pluginError } = useQuery({ queryKey: ['v1-plugins', scope], queryFn: fetchPlugins });
  const [params, setParams] = useSearchParams();
  const tab = section ?? (params.get('tab') === 'mcp' ? 'mcp' : (params.get('group') || params.get('site')) ? 'sites' : params.get('sub'));
  const access = tab === 'mcp' || tab === 'userscript';
  const download = tab === 'downloads';
  const current = access ? 'mcp' : download ? 'downloads' : tab === 'sites' ? 'sites' : 'extensions';
  const [changing, setChanging] = useState('');
  const [configError, setConfigError] = useState('');
  const [confirmUninstallId, setConfirmUninstallId] = useState('');
  const [installBusyId, setInstallBusyId] = useState('');
  const [installErrors, setInstallErrors] = useState<Record<string, string>>({});
  const [removedOpen, setRemovedOpen] = useState(false);
  const [legacyScriptOpen, setLegacyScriptOpen] = useState(false);
  const omitKey = <T,>(r: Record<string, T>, k: string) => { if (!(k in r)) return r; const n = { ...r }; delete n[k]; return n; };
  const save = async (p: PluginDescriptor, enable: boolean, config: Record<string, unknown>) => {
    if (changing || installBusyId) return;
    if (enable && p.id === 'download_bridge' && !Object.values(config).some(v => typeof v === 'string' && v.trim())) {
      setConfigError('请先填写一个自己的接收脚本地址。常规下载请使用下载中心，只复制链接时不用启用。');
      return;
    }
    setConfigError(''); setChanging(p.id);
    try {
      await updatePluginConfig(p.id, { enabled: enable, config });
      void refreshPluginActions();
      const refreshed = await refetchPlugins();
      const updated = refreshed.data?.items?.find(v => (v.plugin_id || v.id) === p.id);
      if (refreshed.isError || !updated || updated.enabled !== enable || (enable && updated.status !== 'loaded')) {
        throw new Error('已提交设置，但未能确认生效。请刷新后检查插件状态。');
      }
      setDrafts(prev => { const copy = { ...prev }; delete copy[p.id]; return copy; });
      pushToast(enable === p.enabled ? '配置已保存' : enable ? '插件已启用' : '插件已停用', 'accent');
    } catch (error) {
      const text = error instanceof Error ? error.message : '暂时无法保存，请检查设置后重试。';
      if (p.id === 'download_bridge') setConfigError(text);
      else pushToast(text, 'danger');
    } finally { setChanging(''); }
  };

  const [drafts, setDrafts] = useState<Record<string, Record<string, unknown>>>({});
  const [expandedPluginId, setExpandedPluginId] = useState('');
  const [runningActionKey, setRunningActionKey] = useState('');
  const [actionResults, setActionResults] = useState<Record<string, { label: string; data: Record<string, unknown> }>>({});
  const [pickedNums, setPickedNums] = useState<Record<string, string[]>>({});
  const [filters, setFilters] = useState<PluginFilterState>({
    query: '',
    purpose: '',
    status: 'all',
    source: 'all',
  });
  const [searchOpen, setSearchOpen] = useState(false);
  const [editingPurposeId, setEditingPurposeId] = useState('');
  const [purposeDraft, setPurposeDraft] = useState<string[]>([]);
  const [savingPurposeId, setSavingPurposeId] = useState('');
  const [purposeError, setPurposeError] = useState('');
  const scopeRef = useRef(scope);
  const purposeReqSeqRef = useRef(0);
  const installReqSeqRef = useRef(0);

  useEffect(() => {
    scopeRef.current = scope;
    purposeReqSeqRef.current += 1;
    setDrafts({});
    setConfigError('');
    setLegacyScriptOpen(false);
    setFilters({ query: '', purpose: '', status: 'all', source: 'all' });
    setExpandedPluginId('');
    setPickedNums({});
    setEditingPurposeId('');
    setPurposeDraft([]);
    setSavingPurposeId('');
    setPurposeError('');
  }, [scope]);

  useEffect(() => {
    installReqSeqRef.current += 1;
    setConfirmUninstallId('');
    setInstallBusyId('');
    setInstallErrors({});
    setRemovedOpen(false);
    setLegacyScriptOpen(false);
    setConfigError('');
    return () => { installReqSeqRef.current += 1; };
  }, [scope, current]);

  const backendPurposeOptions = useMemo(
    () => normalizePurposeOptions(pluginsRes?.purpose_options),
    [pluginsRes],
  );

  const plugins = useMemo<PluginViewItem[]>(() => {
    const raw = Array.isArray(pluginsRes?.items) ? pluginsRes.items : [];
    return raw.map((item) => {
      const m = (item.manifest || {}) as Record<string, unknown>;
      const pid = String(item.id || item.plugin_id || m.id || '');
      const actions = Array.isArray(item.actions)
        ? item.actions
        : Array.isArray(m.actions)
          ? (m.actions as PluginDescriptor['actions'])
          : [];
      const rawSchema = (item.config_schema || m.config_schema || {}) as Record<string, unknown>;
      const props = (rawSchema.properties && typeof rawSchema.properties === 'object'
        ? rawSchema.properties
        : Object.fromEntries(
            Object.entries(rawSchema).filter(([, v]) => v && typeof v === 'object' && !Array.isArray(v)),
          )) as NonNullable<PluginDescriptor['config_schema']>['properties'];
      return {
        ...item,
        id: pid,
        description: item.description || String(m.description || ''),
        error: item.error || item.last_error || '',
        actions,
        config_schema: { type: 'object', properties: props || {} },
      };
    });
  }, [pluginsRes]);

  const visibleRemovedPlugins = useMemo(
    () => (Array.isArray(pluginsRes?.removed) ? pluginsRes.removed : []).filter((item) => (download ? item.id === 'download_bridge' : item.id !== 'download_bridge')),
    [pluginsRes, download],
  );

  useEffect(() => {
    if (editingPurposeId && !savingPurposeId && !plugins.some((p) => p.id === editingPurposeId)) {
      setEditingPurposeId('');
      setPurposeDraft([]);
      setPurposeError('');
    }
  }, [editingPurposeId, savingPurposeId, plugins]);

  useEffect(() => {
    if (confirmUninstallId && !installBusyId && !plugins.some((p) => p.id === confirmUninstallId && p.removal_revision)) {
      setConfirmUninstallId('');
    }
    if (visibleRemovedPlugins.length === 0 && removedOpen) setRemovedOpen(false);
  }, [confirmUninstallId, installBusyId, plugins, visibleRemovedPlugins.length, removedOpen]);

  const downloadBridgePlugin = useMemo(
    () => plugins.find((p) => p.id === 'download_bridge'),
    [plugins],
  );
  const downloadBridgeDraft = drafts.download_bridge;
  const hasDownloadBridgeDraft = Boolean(
    downloadBridgePlugin &&
      downloadBridgeDraft &&
      Object.keys(downloadBridgeDraft).some(
        (k) => (downloadBridgeDraft[k] ?? '') !== ((downloadBridgePlugin.config ?? {})[k] ?? ''),
      ),
  );
  const extensionPlugins = useMemo(
    () => plugins.filter((p) => p.id !== 'download_bridge'),
    [plugins],
  );
  const canEditPurposes = backendPurposeOptions.length > 0;
  const allowLegacySlotFallback = !canEditPurposes;
  const facets = useMemo(
    () => computePluginFacets(extensionPlugins, backendPurposeOptions, filters.purpose),
    [extensionPlugins, backendPurposeOptions, filters.purpose],
  );
  const hasActiveFilter = Boolean(
    filters.query.trim() || filters.purpose || filters.status !== 'all' || filters.source !== 'all',
  );
  const isSmallCollection = extensionPlugins.length <= SMALL_PLUGIN_THRESHOLD;
  const filtersVisible = !download && extensionPlugins.length > 0 && (!isSmallCollection || searchOpen || hasActiveFilter);
  const filteredExtensionPlugins = useMemo(
    () => filterPlugins(extensionPlugins, filters, facets.purposeLabelMap, allowLegacySlotFallback),
    [extensionPlugins, filters, facets.purposeLabelMap, allowLegacySlotFallback],
  );
  const visiblePlugins = useMemo(() => {
    if (download) return downloadBridgePlugin ? [downloadBridgePlugin] : [];
    return filteredExtensionPlugins;
  }, [download, downloadBridgePlugin, filteredExtensionPlugins]);
  const showDownloadHint = useMemo(
    () =>
      !download &&
      shouldShowDownloadHint(
        filters.query,
        filters.purpose,
        facets.purposeLabelMap,
        allowLegacySlotFallback,
        downloadBridgePlugin,
      ),
    [download, filters.query, filters.purpose, facets.purposeLabelMap, allowLegacySlotFallback, downloadBridgePlugin],
  );

  const updateFilters = (patch: Partial<PluginFilterState>) => {
    setFilters((prev) => ({ ...prev, ...patch }));
  };

  const clearFilters = () => {
    setFilters({ query: '', purpose: '', status: 'all', source: 'all' });
  };

  const openDownloadsTab = () => {
    setConfigError('');
    setParams({ tab: 'plugins', sub: 'downloads' });
  };

  const togglePurposeEditor = (p: PluginViewItem) => {
    if (savingPurposeId) return;
    if (editingPurposeId === p.id) {
      setEditingPurposeId('');
      setPurposeDraft([]);
      setPurposeError('');
      return;
    }
    const validIds = new Set(backendPurposeOptions.map((opt) => opt.id));
    const initial = getOrderedPurposes(p, backendPurposeOptions).filter((id) => validIds.has(id));
    setEditingPurposeId(p.id);
    setPurposeDraft(initial);
    setPurposeError('');
  };

  const togglePurposeDraftOption = (purposeId: string) => {
    setPurposeError('');
    setPurposeDraft((prev) =>
      prev.includes(purposeId) ? prev.filter((id) => id !== purposeId) : [...prev, purposeId],
    );
  };

  const submitPluginPurposes = async (p: PluginViewItem, nextRaw: string[], resetToAuto = false) => {
    if (savingPurposeId) return;
    const validIds = new Set(backendPurposeOptions.map((opt) => opt.id));
    const selectedSet = new Set(nextRaw.filter((id) => validIds.has(id)));
    const orderedNext = resetToAuto
      ? []
      : backendPurposeOptions.map((opt) => opt.id).filter((id) => selectedSet.has(id));

    if (!resetToAuto && orderedNext.length === 0) {
      setPurposeError('请至少勾选 1 项有效用途，或点击「恢复自动」。');
      return;
    }

    const reqSeq = ++purposeReqSeqRef.current;
    const reqScope = scopeRef.current;
    setSavingPurposeId(p.id);
    setPurposeError('');
    try {
      const res = await updatePluginPurposes(p.id, orderedNext);
      if (reqSeq !== purposeReqSeqRef.current || reqScope !== scopeRef.current) return;
      if (!res || res.ok === false) {
        throw new Error('未能保存用途分类，请确认管理员权限后重试。');
      }
      const refreshed = await refetchPlugins();
      if (reqSeq !== purposeReqSeqRef.current || reqScope !== scopeRef.current) return;
      const saved = refreshed.data?.items.find(item => (item.plugin_id || item.id) === p.id)?.purpose_override;
      if (refreshed.isError || !saved || saved.length !== orderedNext.length || orderedNext.some(id => !saved.includes(id))) {
        const text = '用途已提交，暂时无法核实结果。请刷新列表。';
        setPurposeError(text);
        pushToast(text, 'danger');
        return;
      }
      setEditingPurposeId('');
      setPurposeDraft([]);
      setPurposeError('');
      pushToast(orderedNext.length === 0 ? '已恢复自动用途分类' : '用途分类已保存', 'accent');
    } catch (error) {
      if (reqSeq !== purposeReqSeqRef.current || reqScope !== scopeRef.current) return;
      const text = formatPurposeSaveError(error);
      setPurposeError(text);
      pushToast(text, 'danger');
    } finally {
      if (reqSeq === purposeReqSeqRef.current && reqScope === scopeRef.current) {
        setSavingPurposeId('');
      }
    }
  };

  const submitPluginInstallation = async (id: string, name: string, revision: string, restore: boolean) => {
    if (installBusyId || changing || !revision) return;
    const reqSeq = ++installReqSeqRef.current;
    const reqScope = scopeRef.current;
    const isStale = () => reqSeq !== installReqSeqRef.current || reqScope !== scopeRef.current;
    setInstallBusyId(id);
    setInstallErrors((prev) => omitKey(prev, id));
    try {
      const res = await changePluginInstallation(id, revision, restore);
      if (isStale()) return;
      if (!res || res.ok === false) {
        throw new Error(`未能${restore ? '恢复' : '卸载'}「${name}」，请确认权限后重试。`);
      }
      void refreshPluginActions();
      const refreshed = await refetchPlugins();
      if (isStale()) return;
      const nextItems = Array.isArray(refreshed.data?.items) ? refreshed.data.items : null;
      const nextRemoved = Array.isArray(refreshed.data?.removed) ? refreshed.data.removed : [];
      const installedItem = nextItems?.find((item) => (item.plugin_id || item.id) === id);
      const inRemoved = nextRemoved.some((item) => item.id === id);
      if (restore) {
        if (refreshed.isError || !installedItem || inRemoved) {
          throw new Error(`已提交恢复「${name}」，但暂时无法核实结果，请刷新列表后重试。`);
        }
        pushToast(installedItem.enabled ? `已恢复「${name}」` : `已恢复「${name}」，当前默认停用`, 'accent');
      } else {
        if (refreshed.isError || !nextItems || installedItem || !inRemoved) {
          throw new Error(`已提交卸载「${name}」，但暂时无法核实结果，请刷新列表后重试。`);
        }
        setDrafts((prev) => omitKey(prev, id));
        setActionResults((prev) => omitKey(prev, id));
        setPickedNums((prev) => omitKey(prev, id));
        setExpandedPluginId((prev) => (prev === id ? '' : prev));
        if (editingPurposeId === id) { setEditingPurposeId(''); setPurposeDraft([]); setPurposeError(''); }
        if (id === 'download_bridge') setConfigError('');
        setConfirmUninstallId((prev) => (prev === id ? '' : prev));
        pushToast(`已卸载「${name}」，源文件和配置已保留`, 'accent');
      }
    } catch (error) {
      if (isStale()) return;
      const text = error instanceof Error && error.message ? error.message : `${restore ? '恢复' : '卸载'}「${name}」失败，请重试。`;
      setInstallErrors((prev) => ({ ...prev, [id]: text }));
      pushToast(text, 'danger');
    } finally {
      if (!isStale()) setInstallBusyId('');
    }
  };

  const getDraft = (p: PluginDescriptor) => drafts[p.id] ?? p.config ?? {};
  const patchDraft = (pid: string, key: string, val: unknown, base: Record<string, unknown>) => {
    setDrafts((prev) => ({
      ...prev,
      [pid]: { ...(prev[pid] ?? base), [key]: val },
    }));
  };

  const togglePickedNum = (pid: string, num: string) => {
    setPickedNums((prev) => {
      const cur = new Set(prev[pid] ?? []);
      if (cur.has(num)) cur.delete(num);
      else cur.add(num);
      return { ...prev, [pid]: Array.from(cur) };
    });
  };

  const executePluginAction = async (
    pid: string,
    actionId: string,
    label: string,
    payload: Record<string, unknown> = {},
  ) => {
    const key = `${pid}:${actionId}`;
    setRunningActionKey(key);
    try {
      const r = await runPluginAction(pid, actionId, payload);
      const inner = (r.result && typeof r.result === 'object' ? r.result : r) as Record<string, unknown>;
      setActionResults((prev) => ({ ...prev, [pid]: { label, data: inner } }));
      const msg = String(inner.summary || inner.message || r.message || r.summary || (r.ok === false ? r.error : '执行完成'));
      pushToast(`${label}：${msg}`, r.ok === false || inner.ok === false ? 'danger' : 'accent');
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '动作执行失败', 'danger');
    } finally {
      setRunningActionKey('');
    }
  };

  const renderDownloadLegacyContainer = (renderContent: () => React.ReactNode) => {
    if (!download) return <>{renderContent()}</>;
    const bridgeHasError = Boolean(downloadBridgePlugin && isPluginError(downloadBridgePlugin));
    return (
      <div className="max-w-3xl rounded-2xl border border-[var(--stroke)] bg-white/[0.02]">
        <button
          type="button"
          aria-expanded={legacyScriptOpen}
          aria-controls="legacy-download-bridge-panel"
          onClick={() => {
            const next = !legacyScriptOpen;
            setLegacyScriptOpen(next);
            if (!next && confirmUninstallId === 'download_bridge') {
              setConfirmUninstallId('');
            }
            if (next && !downloadBridgePlugin && visibleRemovedPlugins.length > 0) {
              setRemovedOpen(true);
            }
          }}
          className={`w-full px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-left cursor-pointer hover:bg-[var(--hover)] transition-colors ${
            legacyScriptOpen ? 'rounded-t-2xl' : 'rounded-2xl'
          }`}
        >
          <div className="min-w-0 flex-1 basis-48">
            <span className="block text-xs font-medium text-[var(--text-primary)]">更多方式 · 自建接收脚本</span>
            <span className="block mt-0.5 text-[11px] text-[var(--text-faint)]">
              仅在手动指定脚本时发送。
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            {hasDownloadBridgeDraft ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] border border-[var(--accent)] bg-[var(--soft)] text-[var(--ink)]">
                有未保存修改
              </span>
            ) : null}
            {bridgeHasError ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] border border-[var(--danger)] text-[var(--danger)]">
                加载异常
              </span>
            ) : downloadBridgePlugin?.enabled ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] bg-[var(--soft)] text-[var(--ink)]">
                已启用
              </span>
            ) : !downloadBridgePlugin && visibleRemovedPlugins.length > 0 ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] border border-[var(--stroke)] text-[var(--text-dim)]">
                已卸载
              </span>
            ) : null}
            <span className="text-[11px] text-[var(--text-faint)]">{legacyScriptOpen ? '收起' : '展开'}</span>
          </div>
        </button>
        {legacyScriptOpen ? (
          <div id="legacy-download-bridge-panel" className="border-t border-[var(--stroke)] p-3 sm:p-4 space-y-3">
            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              由运行 AVera 的设备访问。只填自己的脚本地址，不填网盘官网、账号或 Cookie。
            </p>
            <details className="text-[var(--text-dim)] text-xs rounded-xl bg-[var(--soft)] p-3">
              <summary className="cursor-pointer text-[var(--ink)]">给接收脚本的接口说明</summary>
              <p className="mt-3">AVera 向所选地址发送一次 JSON POST。脚本按 request_id 去重，收到重复请求也要确认原任务状态。</p>
              <pre className="whitespace-pre-wrap break-all my-3">{JSON.stringify({ schema: 'avera.download.v1', target: '115', canonical_key: 'DEMO-001', request_id: '同一条任务的稳定标识', uri: '选中的一条磁力或 ED2K 链接' }, null, 2)}</pre>
              <p>target 可为 115、pikpak 或 other。已接收请返回 HTTP 200 与 <code>{'{"accepted":true}'}</code>，明确拒绝请返回 <code>{'{"accepted":false}'}</code>。结果不明时请先到工具核对，系统不会自动重发。</p>
            </details>
            {configError && <p role="alert" className="text-xs text-[var(--danger)]">{configError}</p>}
            {!pluginsRes && !pluginError ? (
              <p className="text-xs text-[var(--text-dim)]">正在读取接收脚本状态…</p>
            ) : pluginsRes && !downloadBridgePlugin ? (
              <p className="text-xs text-[var(--text-dim)]">
                {visibleRemovedPlugins.length > 0
                  ? '接收脚本插件已卸载，可在下方恢复；源文件和原配置已保留。'
                  : '当前未检测到接收脚本插件，仍可直接使用上方下载中心或前往订阅池复制链接。'}
              </p>
            ) : null}
            {renderContent()}
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <div className="space-y-6">
      {!section ? (
        <nav aria-label="插件与连接" className="grid grid-cols-2 sm:grid-cols-4 gap-2">
          {[['extensions', '插件管理', '功能与来源'], ['sites', '站点规则', '检查与修复'],
            ['downloads', '下载服务', '下载中心 · 账号与目录'], ['mcp', '连接 AI（MCP）', '外部访问与授权']].map(([id, title, desc]) =>
            <button type="button" key={id} aria-pressed={current === id} onClick={() => {
              setConfigError('');
              setParams({ tab: 'plugins', sub: id });
            }} className={`rounded-2xl border text-left px-3 sm:px-4 py-3 transition-colors ${current === id ? 'border-[var(--accent)] bg-[var(--soft)] text-[var(--ink)]' : 'border-[var(--stroke)] hover:bg-[var(--hover)]'}`}>
              <span className="block font-semibold text-sm">{title}</span>
              <span className="block mt-1 text-xs text-[var(--text-dim)]">{desc}</span>
            </button>)}
        </nav>
      ) : null}
      {current === 'sites' ? <SiteRulesPanel/> : access ? <ExternalAccess key={scope + '-' + tab} script={tab === 'userscript'}/>
        : <div className="glass-card p-4 sm:p-6 space-y-4">
        <SectionHeader
          title={download ? '下载服务' : '插件与扩展'}
          badge={
            download
              ? undefined
              : hasActiveFilter
                ? `${filteredExtensionPlugins.length} / ${extensionPlugins.length} 款`
                : `${extensionPlugins.length} 款`
          }
          subtitle={
            download
              ? '网盘账号与保存目录请前往下载中心右上角配置；本页用于管理下载插件与自建接收脚本。'
              : '管理已安装的功能与内容来源。'
          }
          action={
            <div className="flex flex-wrap items-center gap-1.5">
              {!download && extensionPlugins.length > 0 && isSmallCollection ? (
                <GlassCapsule
                  size="sm"
                  active={filtersVisible}
                  aria-expanded={filtersVisible}
                  onClick={() => {
                    if (filtersVisible && hasActiveFilter) {
                      clearFilters();
                      setSearchOpen(false);
                    } else {
                      setSearchOpen((prev) => !prev);
                    }
                  }}
                >
                  <Search className="w-3.5 h-3.5" /> {filtersVisible ? '收起筛选' : '查找'}
                </GlassCapsule>
              ) : null}
              {download ? (
                <Link
                  to="/downloads"
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full border border-[var(--accent)] bg-[var(--soft)] text-xs font-medium text-[var(--ink)] hover:bg-[var(--hover)] transition-colors"
                >
                  <Download aria-hidden="true" className="w-3.5 h-3.5 shrink-0" />
                  打开下载中心
                </Link>
              ) : null}
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  await reloadPlugins();
                  pushToast('已刷新全部插件', 'accent');
                  await Promise.all([refetchPlugins(), refreshPluginActions()]);
                }}
              >
                <RefreshCw className="w-3.5 h-3.5" /> 刷新插件
              </GlassCapsule>
            </div>
          }
        />

        {pluginError && <button type="button" className="text-sm text-[var(--ink)]" onClick={() => void refetchPlugins()}>暂时读不到插件列表，点此重试</button>}
        {filtersVisible ? (
          <PluginFilterBar
            filters={filters}
            facets={facets}
            filteredCount={filteredExtensionPlugins.length}
            hasActiveFilter={hasActiveFilter}
            onChange={updateFilters}
            onClear={clearFilters}
          />
        ) : null}
        {showDownloadHint ? <DownloadToolsHint onOpenDownloads={openDownloadsTab} /> : null}
        {download && <DownloadServiceSettings />}
        {renderDownloadLegacyContainer(() => (
          <>
        {!download && extensionPlugins.length > 0 && visiblePlugins.length === 0 ? (
          <PluginEmptyState onClear={clearFilters} />
        ) : visiblePlugins.length > 0 ? (
        <div className={download ? 'max-w-3xl' : 'grid grid-cols-1 lg:grid-cols-2 gap-4'}>
          {visiblePlugins.map((p) => {
            const props = p.config_schema?.properties ?? {};
            const cfg = getDraft(p);
            const actRes = actionResults[p.id];
            const resData = actRes?.data;
            const upgradeList = Array.isArray(resData?.need_upgrade)
              ? (resData.need_upgrade as Array<Record<string, unknown>>)
              : [];
            const brandNewList = Array.isArray(resData?.brand_new)
              ? (resData.brand_new as Array<Record<string, unknown>>)
              : [];
            const selectableList = [...upgradeList, ...brandNewList].filter((x) => typeof x?.number === 'string' && x.number);
            const hasPickAction = Boolean(p.actions?.some((a) => a.id === 'pick_numbers'));
            const curPicked = pickedNums[p.id] ?? [];
            const cardHasError = isPluginError(p);
            const orderedPurposes = getOrderedPurposes(p, backendPurposeOptions);
            const author = getPluginAuthor(p);
            const localSource = isLocalPlugin(p);
            const isEditingPurpose = !download && editingPurposeId === p.id;
            const hasPurposeOverride = hasManualPurposeOverride(p);
            const removalRevision = typeof p.removal_revision === 'string' && p.removal_revision.trim() ? p.removal_revision : '';
            const isConfirmingUninstall = confirmUninstallId === p.id;
            const isBusyThis = installBusyId === p.id;
            const installError = installErrors[p.id];
            return (
              <div
                key={p.id}
                className={`min-w-0 p-3 sm:p-4 rounded-2xl bg-white/[0.03] border space-y-3 ${
                  cardHasError ? 'border-[var(--danger)]' : 'border-[var(--stroke)]'
                }`}
              >
                <div className="flex flex-wrap sm:flex-nowrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 basis-48">
                    <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                      <Puzzle className="w-4 h-4 text-[var(--ink)] shrink-0" />
                      <span className="text-sm font-bold text-white break-words">{p.name}</span>
                      <PluginPurposeBadges
                        purposes={orderedPurposes}
                        activePurpose={download ? '' : filters.purpose}
                        purposeLabelMap={facets.purposeLabelMap}
                        allowLegacySlotFallback={allowLegacySlotFallback}
                      />
                      {localSource ? (
                        <span
                          title="本地自定义插件"
                          className="px-2 py-0.5 rounded-full text-[10px] bg-white/10 text-white/80"
                        >
                          自定义
                        </span>
                      ) : null}
                      <span className="text-[10px] text-[var(--text-faint)]">v{p.version}</span>
                      {!download && author ? (
                        <span className="text-[10px] text-[var(--text-faint)] break-all">· {author}</span>
                      ) : null}
                      {!download && canEditPurposes ? (
                        <button
                          type="button"
                          aria-expanded={isEditingPurpose}
                          aria-label={`调整 ${p.name} 的用途分类`}
                          disabled={Boolean(savingPurposeId || installBusyId)}
                          onClick={() => togglePurposeEditor(p)}
                          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md text-[11px] text-[var(--text-faint)] hover:text-[var(--ink)] hover:bg-[var(--hover)] transition-colors cursor-pointer disabled:opacity-50"
                        >
                          <Tag className="w-3 h-3 shrink-0" />
                          <span>{isEditingPurpose ? '收起用途' : hasPurposeOverride ? '已调用途' : '调整用途'}</span>
                        </button>
                      ) : null}
                    </div>
                    {!download && p.description ? <p className="text-xs text-[var(--text-dim)] mt-1 break-words">{p.description}</p> : null}
                    {cardHasError ? (
                      <p role="alert" className="text-xs text-[var(--danger)] mt-1 break-words">
                        加载异常：{p.error || p.status || '插件未正常加载'}
                      </p>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    {!download && Object.keys(props).length > 0 ? (
                      <GlassCapsule
                        size="sm"
                        active={expandedPluginId === p.id}
                        aria-expanded={expandedPluginId === p.id}
                        onClick={() => setExpandedPluginId((cur) => (cur === p.id ? '' : p.id))}
                      >
                        {expandedPluginId === p.id ? '收起配置' : '配置'}
                      </GlassCapsule>
                    ) : null}
                    {download && !p.enabled ? <span className="text-xs text-[var(--text-dim)]">未启用</span> : <GlassCapsule
                      size="sm"
                      active={p.enabled}
                      disabled={Boolean(changing || installBusyId)}
                      onClick={() => void save(p, !p.enabled, download && p.enabled ? p.config ?? {} : cfg)}
                    >
                      {download ? '停用' : (p.enabled ? '已启用' : '已禁用')}
                    </GlassCapsule>}
                  </div>
                </div>

                {isEditingPurpose ? (
                  <PluginPurposeEditor
                    plugin={p}
                    options={backendPurposeOptions}
                    selected={purposeDraft}
                    purposeLabelMap={facets.purposeLabelMap}
                    saving={savingPurposeId === p.id}
                    error={purposeError}
                    onToggleOption={togglePurposeDraftOption}
                    onSave={() => void submitPluginPurposes(p, purposeDraft, false)}
                    onResetAuto={() => void submitPluginPurposes(p, [], true)}
                    onCancel={() => {
                      if (savingPurposeId) return;
                      setEditingPurposeId('');
                      setPurposeDraft([]);
                      setPurposeError('');
                    }}
                  />
                ) : null}

                {/* Schema 自动渲染表单（渐进披露：点「配置」才展开，平时零表单噪音） */}
                {Object.keys(props).length > 0 && (download || expandedPluginId === p.id) ? (
                  <div className="space-y-2.5 pt-2 border-t border-[var(--stroke)] text-xs">
                    {Object.entries(props).map(([k, spec]) => {
                      const val = cfg[k] ?? spec.default ?? '';
                      if (spec.type === 'boolean') {
                        return (
                          <label key={k} className="flex items-center justify-between gap-2 cursor-pointer">
                            <span className="text-[var(--text-dim)]">{spec.title || k}</span>
                            <input
                              type="checkbox"
                              checked={Boolean(val)}
                              onChange={(e) => patchDraft(p.id, k, e.target.checked, p.config ?? {})}
                              className="accent-[var(--accent)]"
                            />
                          </label>
                        );
                      }
                      if (spec.enum && spec.enum.length > 0) {
                        return (
                          <div key={k} className="flex items-center justify-between gap-2">
                            <span className="text-[var(--text-dim)]">{spec.title || k}</span>
                            <select
                              value={String(val)}
                              onChange={(e) => patchDraft(p.id, k, e.target.value, p.config ?? {})}
                              className="px-2.5 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white"
                            >
                              {spec.enum.map((opt) => (
                                <option key={opt} value={opt} className="bg-[#161215]">{opt}</option>
                              ))}
                            </select>
                          </div>
                        );
                      }
                      const isLongText =
                        spec.format === 'textarea' ||
                        k.endsWith('_json') ||
                        String(val).length > 80 ||
                        String(val).includes('\n');
                      return (
                        <div key={k}>
                          <label htmlFor={`cfg-${p.id}-${k}`} className="block text-[11px] text-[var(--text-dim)] mb-1">{spec.title || k}</label>
                          {isLongText && spec.format !== 'password' ? (
                            <textarea id={`cfg-${p.id}-${k}`}
                              rows={4}
                              value={typeof val === 'string' ? val : JSON.stringify(val, null, 2)}
                              onChange={(e) => patchDraft(p.id, k, e.target.value, p.config ?? {})}
                              placeholder={spec.description || ''}
                              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white font-mono text-[11px]"
                            />
                          ) : (
                            <input id={`cfg-${p.id}-${k}`}
                              type={spec.format === 'password' ? 'password' : spec.type === 'integer' || spec.type === 'number' ? 'number' : 'text'}
                              value={String(val)}
                              onChange={(e) =>
                                patchDraft(
                                  p.id,
                                  k,
                                  spec.type === 'integer' || spec.type === 'number' ? Number(e.target.value) : e.target.value,
                                  p.config ?? {},
                                )
                              }
                              placeholder={
                                spec.format === 'password' && cfg[`_has_${k}`]
                                  ? '已保存（留空则保持不变）'
                                  : download ? '接收脚本地址（可选）' : spec.description || ''
                              }
                              className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                            />
                          )}
                        </div>
                      );
                    })}
                    <div className="flex justify-end pt-1">
                      <PrimaryCta
                        size="sm"
                        disabled={Boolean(changing || installBusyId)}
                        onClick={() => void save(p, download || p.enabled, cfg)}
                      >
                        {download ? (p.enabled ? '保存接收地址' : '保存并启用接收') : '保存插件配置'}
                      </PrimaryCta>
                    </div>
                  </div>
                ) : null}

                {/* 插件动作按钮 */}
                {!download && p.actions && p.actions.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--stroke)]">
                    {p.actions.map((a) => {
                      const busy = runningActionKey === `${p.id}:${a.id}`;
                      return (
                        <GlassCapsule
                          key={a.id}
                          size="sm"
                          edgeLight={p.enabled}
                          onClick={() => {
                            if (!p.enabled) {
                              pushToast('请先启用该插件再执行动作', 'info');
                              return;
                            }
                            if (a.id === 'pick_numbers' && curPicked.length > 0) {
                              void executePluginAction(p.id, a.id, a.label, { numbers: curPicked });
                            } else {
                              void executePluginAction(p.id, a.id, a.label, {});
                            }
                          }}
                        >
                          {busy ? <RefreshCw className="w-3 h-3 animate-spin" /> : <PlayCircle className="w-3.5 h-3.5 text-[var(--ink)]" />}
                          {a.label}
                          {a.id === 'pick_numbers' && curPicked.length > 0 ? ` (${curPicked.length})` : ''}
                        </GlassCapsule>
                      );
                    })}
                  </div>
                ) : null}

                {/* 动作执行结果回显区 */}
                {actRes && resData ? (
                  <div className="p-3 rounded-xl bg-black/40 border border-white/10 space-y-2 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[var(--ink)]">
                        {actRes.label} · {String(resData.summary || resData.message || (resData.ok === false ? resData.error : '已完成'))}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setActionResults((prev) => {
                            const next = { ...prev };
                            delete next[p.id];
                            return next;
                          })
                        }
                        className="text-[11px] text-[var(--text-faint)] hover:text-white cursor-pointer"
                      >
                        收起
                      </button>
                    </div>
                    {selectableList.length > 0 ? (
                      <div className="space-y-2">
                        <div className="flex flex-wrap gap-1.5 max-h-40 overflow-y-auto">
                          {selectableList.slice(0, 40).map((it) => {
                            const num = String(it.number);
                            const selected = curPicked.includes(num);
                            const isUpgrade = upgradeList.includes(it);
                            return (
                              <button
                                key={num}
                                type="button"
                                onClick={() => togglePickedNum(p.id, num)}
                                title={String(it.title || num)}
                                className={[
                                  'px-2 py-1 rounded-lg border text-[11px] tabular-nums cursor-pointer transition-colors',
                                  selected
                                    ? 'bg-[var(--accent)]/25 border-[var(--accent)] text-white'
                                    : 'bg-white/[0.04] border-white/10 text-white/80 hover:border-white/30',
                                ].join(' ')}
                              >
                                {num}
                                <span className="ml-1 text-[10px] opacity-75">{isUpgrade ? '洗版' : '新片'}</span>
                              </button>
                            );
                          })}
                        </div>
                        {hasPickAction && curPicked.length > 0 ? (
                          <div className="flex items-center justify-between pt-1">
                            <span className="text-[11px] text-[var(--text-dim)]">已勾选 {curPicked.length} 部</span>
                            <PrimaryCta
                              size="sm"
                              onClick={() => void executePluginAction(p.id, 'pick_numbers', '选片入库', { numbers: curPicked })}
                            >
                              选片入池 ({curPicked.length})
                            </PrimaryCta>
                          </div>
                        ) : null}
                      </div>
                    ) : (
                      <pre className="text-[11px] text-[var(--text-dim)] whitespace-pre-wrap break-all max-h-36 overflow-y-auto">
                        {JSON.stringify(resData, null, 2)}
                      </pre>
                    )}
                  </div>
                ) : null}

                {removalRevision ? (
                  <div className="pt-2 border-t border-[var(--stroke)]">
                    {isConfirmingUninstall ? (
                      <div className="rounded-xl bg-[var(--soft)] border border-[var(--danger)] p-3 space-y-2 text-xs">
                        <p className="text-[var(--text-primary)] leading-relaxed break-words">
                          确认卸载「{p.name}」？卸载后所有账号均无法使用该插件，并停止新的任务；源文件和配置会保留，不涉及已有媒体。
                        </p>
                        {installError ? <p role="alert" className="text-[var(--danger)] break-words">{installError}</p> : null}
                        <div className="flex flex-wrap items-center justify-end gap-2">
                          <button type="button" autoFocus disabled={isBusyThis}
                            onClick={() => { setConfirmUninstallId(''); setInstallErrors((prev) => omitKey(prev, p.id)); }}
                            className="px-2.5 py-1 rounded-lg border border-[var(--stroke)] text-[var(--text-primary)] hover:bg-[var(--hover)] transition-colors cursor-pointer disabled:opacity-50"
                          >取消</button>
                          <button type="button" disabled={Boolean(installBusyId || changing)}
                            onClick={() => void submitPluginInstallation(p.id, p.name, removalRevision, false)}
                            className="px-2.5 py-1 rounded-lg border border-[var(--danger)] text-[var(--danger)] hover:bg-[var(--hover)] transition-colors cursor-pointer disabled:opacity-50"
                          >{isBusyThis ? '卸载中...' : '确认卸载'}</button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex justify-end">
                        <button type="button" aria-label={`卸载 ${p.name}`} disabled={Boolean(installBusyId || changing)}
                          onClick={() => { setConfirmUninstallId(p.id); setInstallErrors((prev) => omitKey(prev, p.id)); }}
                          className="px-1.5 py-0.5 rounded-md text-[11px] text-[var(--text-faint)] hover:text-[var(--danger)] hover:bg-[var(--hover)] transition-colors cursor-pointer disabled:opacity-50"
                        >卸载</button>
                      </div>
                    )}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
        ) : null}
        {visibleRemovedPlugins.length > 0 ? (
          <div className={`pt-2 border-t border-[var(--stroke)] ${download ? 'max-w-3xl' : ''}`}>
            <button type="button" aria-expanded={removedOpen} onClick={() => setRemovedOpen((prev) => !prev)}
              className="w-full flex items-center justify-between gap-2 py-1 text-xs text-[var(--text-dim)] hover:text-[var(--ink)] transition-colors cursor-pointer"
            >
              <span>已卸载（{visibleRemovedPlugins.length}）</span>
              <span className="text-[11px] text-[var(--text-faint)]">{removedOpen ? '收起' : '展开'}</span>
            </button>
            {removedOpen ? (
              <div className="mt-2 space-y-2">
                <p className="text-xs text-[var(--text-faint)]">恢复后默认停用，原配置会保留。</p>
                {visibleRemovedPlugins.map((item) => {
                  const err = installErrors[item.id];
                  return (
                    <div key={item.id} className="min-w-0 p-3 rounded-xl bg-[var(--soft)] border border-[var(--stroke)] space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="min-w-0 flex-1 basis-40 flex flex-wrap items-center gap-1.5">
                          <span className="text-sm font-medium text-[var(--text-primary)] break-words">{item.name}</span>
                          {item.source_type === 'local' ? (
                            <span className="px-2 py-0.5 rounded-full text-[10px] border border-[var(--stroke)] text-[var(--text-dim)]">自装</span>
                          ) : null}
                          {item.version ? <span className="text-[10px] text-[var(--text-faint)]">v{item.version}</span> : null}
                        </div>
                        <GlassCapsule size="sm" disabled={Boolean(installBusyId || changing || !item.revision)}
                          onClick={() => void submitPluginInstallation(item.id, item.name, item.revision, true)}
                        >{installBusyId === item.id ? '恢复中...' : '恢复'}</GlassCapsule>
                      </div>
                      {err ? <p role="alert" className="text-xs text-[var(--danger)] break-words">{err}</p> : null}
                    </div>
                  );
                })}
              </div>
            ) : null}
          </div>
        ) : null}
          </>
        ))}
      </div>}
    </div>
  );
};

/* =========================================================================
 * 分池 LLM 预算与账本 + 多 Profile + 批量补译
 * ========================================================================= */
const DEFAULT_SLOTS: NonNullable<V1LlmConfigState['task_slots']> = [
  { key: 'search', label: '语义搜片' },
  { key: 'translate', label: '翻译与字幕精译' },
  { key: 'plot_split', label: '剧情拆解' },
  { key: 'story', label: '视觉轻小说写文' },
  { key: 'creator_norm', label: '创作者归类清洗' },
  { key: 'vision', label: '剧照视觉理解' },
];

const profileField = 'mt-1 w-full min-w-0 px-3 py-2 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] text-[var(--text-primary)] focus:outline-none focus:border-[var(--ink)]';
const emptyDraft = { name: '', base_url: '', model: '', api_key: '', supports_vision: false };

function isLocalModel(address: string) {
  try {
    const url = new URL(address);
    return ['localhost', '127.0.0.1', '[::1]', 'ollama', 'host.docker.internal'].includes(url.hostname) || url.port === '11434';
  } catch {
    return false;
  }
}

// Only send editable fields. The server retains each stored key by stable profile id.
function profileFields({ has_api_key, api_key_masked, ...fields }: V1LlmProfileItem) {
  return fields;
}

export function LlmProfilePool({
  cfg,
  presets,
  hideAddForm = false,
  onEditProfile,
  onAddNew,
}: {
  cfg: V1LlmConfigState;
  presets: ReturnType<typeof mergeLlmPresets>;
  hideAddForm?: boolean;
  onEditProfile?: (p: V1LlmProfileItem) => void;
  onAddNew?: () => void;
}) {
  const { pushToast } = useApp();
  const qc = useQueryClient();
  const profiles = cfg.profiles ?? [];
  const slots = cfg.task_slots?.length ? cfg.task_slots : DEFAULT_SLOTS;
  const defaultId = cfg.default_profile_id || '';
  const [routeEdits, setRouteEdits] = useState<Record<string, string>>({});
  const routes = { ...cfg.task_routes, ...routeEdits };
  const [expanded, setExpanded] = useState(() => Object.values(cfg.task_routes ?? {}).some(Boolean));
  const [editingId, setEditingId] = useState('');
  const editing = profiles.find((p) => p.id === editingId);
  const [draft, setDraft] = useState(emptyDraft);
  const [presetId, setPresetId] = useState('');
  const [customModel, setCustomModel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tests, setTests] = useState<Record<string, string>>({});
  const [draftResult, setDraftResult] = useState('');
  const draftPreset = useMemo(() => presets.find((p) => p.id === presetId) || null, [presets, presetId]);
  const useDraftModelSelect = Boolean(draftPreset && draftPreset.models.length > 0 && !customModel);

  const edit = (p?: V1LlmProfileItem) => {
    setEditingId(p?.id || '');
    const pid = p ? detectLlmPresetId(p.base_url, presets) : '';
    const matched = presets.find((x) => x.id === pid);
    setPresetId(pid);
    setCustomModel(Boolean(p?.model && matched && matched.models.length > 0 && !matched.models.includes(p.model)));
    setDraft(p ? { name: p.name, base_url: p.base_url, model: p.model, supports_vision: !!p.supports_vision, api_key: '' } : emptyDraft);
    setDraftResult('');
  };

  const changeDraft = (fields: Partial<typeof emptyDraft>) => {
    setDraft({ ...draft, ...fields });
    setDraftResult('');
  };

  const save = async (patch: Record<string, unknown>, message: string) => {
    setBusy(true);
    try {
      const result = await saveV1LlmConfig(patch);
      qc.setQueryData<V1LlmConfigResponse>(['v1-llm-cfg'], (prev) => prev && ({ ...prev, config: result.config }));
      pushToast(message, 'accent');
      return true;
    } catch {
      pushToast('未能保存，请检查连接和管理权限后重试。', 'danger');
      return false;
    } finally {
      setBusy(false);
    }
  };

  const draftFields = () => {
    const preset = presets.find((p) => p.id === presetId);
    const key = draft.api_key.trim();
    return {
      ...(preset && preset.id !== 'custom' && (!editing || presetId !== detectLlmPresetId(editing.base_url, presets)) ? {
        price_in_per_m: preset.priceInPerM, price_out_per_m: preset.priceOutPerM, disable_thinking: preset.disableThinking,
      } : {}),
      name: draft.name.trim(), model: draft.model.trim(), base_url: draft.base_url.trim(),
      supports_vision: draft.supports_vision, ...(key ? { api_key: key } : {}),
    };
  };

  const saveProfile = async () => {
    const fields = draftFields();
    if (!fields.name || !fields.model || !/^https?:\/\/[^/\s]+/i.test(fields.base_url)) {
      pushToast('请填写方案名、完整的服务地址和模型名。', 'danger');
      return;
    }
    if (profiles.some((p) => p.name === fields.name && p.id !== editingId)) {
      pushToast('这个名字已在使用，点对应方案的「编辑」即可更新。', 'danger');
      return;
    }
    const canReuse = editing?.has_api_key && editing.base_url.replace(/\/+$/, '') === fields.base_url.replace(/\/+$/, '');
    if (!fields.api_key && !canReuse && (editing?.has_api_key || !isLocalModel(fields.base_url))) {
      pushToast('请为这个服务地址填写新密钥。使用免密服务时，请另建方案。', 'danger');
      return;
    }
    const id = editingId || `model-${crypto.getRandomValues(new Uint32Array(3)).join('-')}`;
    const next = profiles.map(profileFields);
    if (editing) {
      const i = profiles.indexOf(editing);
      next[i] = { ...next[i], ...fields };
    } else {
      next.push({ id, ...fields });
    }
    if (await save({ profiles: next }, '方案已保存')) {
      setTests({ ...tests, [id]: '' });
      edit();
    }
  };

  const test = async (profile?: V1LlmProfileItem) => {
    const report = (msg: string) => profile ? setTests((prev) => ({ ...prev, [profile.id]: msg })) : setDraftResult(msg);
    setBusy(true);
    report('正在测试…');
    try {
      const r = await testV1LlmProfile(profile ? { profile_id: profile.id }
        : { profile_id: editingId || undefined, draft: draftFields() });
      report(r.ok ? `✓ ${Math.round(r.latency_ms)}ms` : r.error || '未能连通，请检查地址和密钥。');
    } catch {
      report('测试未完成，请检查连接和管理权限。');
    } finally {
      setBusy(false);
    }
  };

  const remove = async (p: V1LlmProfileItem) => {
    if (!window.confirm(`删除「${p.name}」？使用它的功能将恢复跟随全局默认。`)) return;
    const without = (map: Record<string, string>) => Object.fromEntries(Object.entries(map).filter(([, id]) => id !== p.id));
    const ok = await save({
      profiles: profiles.filter((item) => item.id !== p.id).map(profileFields),
      default_profile_id: defaultId === p.id ? '' : defaultId,
      task_routes: without(cfg.task_routes ?? {}),
    }, '已删除方案');
    if (ok) {
      setRouteEdits(without(routeEdits));
      if (editingId === p.id) edit();
    }
  };

  return (
    <fieldset disabled={busy} className="glass-card min-w-0 space-y-4 p-5 text-xs">
      <SectionHeader
        title="多模型方案与按功能路由"
        subtitle="在上方表单点「加入方案池」即可沉淀多个模型，再按需为不同 AI 功能单独指定。"
        action={
          hideAddForm && onAddNew ? (
            <GlassCapsule size="sm" onClick={onAddNew}>+ 添加新方案</GlassCapsule>
          ) : undefined
        }
      />
      {profiles.length === 0 ? (
        <div className="text-[var(--text-dim)]">
          暂无多模型方案（当前所有功能统一使用上方全局默认模型）。点击「+ 添加新方案」即可保存如 Gemini / DeepSeek 等多套配置。
        </div>
      ) : null}
      {profiles.map((p) => (
        <div key={p.id} className="flex flex-wrap items-center gap-2 border-b border-[var(--stroke)] pb-3">
          <div className="min-w-0 flex-1 basis-44">
            <div className="flex flex-wrap items-center gap-2">
              <strong className="break-all">{p.name || p.model}</strong>
              {p.id === defaultId && <span className="rounded-full px-2 py-0.5 bg-[var(--accent)] text-[var(--on-accent)]">默认</span>}
              {p.supports_vision && <span className="text-[var(--ink)]">可看图</span>}
            </div>
            <div className="mt-1 text-[var(--text-dim)] break-all">
              {p.model} · {p.has_api_key ? '已存密钥' : isLocalModel(p.base_url) ? '本地免密' : '待填密钥'}
            </div>
            {tests[p.id] && <div role="status" className="mt-1 text-[var(--ink)]">{tests[p.id]}</div>}
          </div>
          <div className="flex flex-wrap gap-1.5">
            <GlassCapsule size="sm" onClick={() => void test(p)}>测通</GlassCapsule>
            <GlassCapsule size="sm" onClick={() => (onEditProfile ? onEditProfile(p) : edit(p))}>编辑</GlassCapsule>
            <GlassCapsule size="sm" onClick={() => void save({ default_profile_id: p.id === defaultId ? '' : p.id }, '已更新默认模型')}>
              {p.id === defaultId ? '取消默认' : '设为默认'}
            </GlassCapsule>
            <GlassCapsule size="sm" className="text-[var(--danger)]" onClick={() => void remove(p)}>删除</GlassCapsule>
          </div>
        </div>
      ))}

      {!hideAddForm ? (
      <div className="space-y-3">
        <div className="font-semibold">{editing ? `编辑「${editing.name}」` : '添加方案'}</div>
        <div className="grid gap-3 sm:grid-cols-2 text-[var(--text-dim)]">
          <label>方案名
            <input className={profileField} value={draft.name} placeholder="例如：本地翻译"
              onChange={(e) => changeDraft({ name: e.target.value })} />
          </label>
          <label>服务商预设
            <select className={profileField} value={presetId} onChange={(e) => {
              const preset = presets.find((p) => p.id === e.target.value);
              setPresetId(e.target.value);
              setCustomModel(false);
              if (preset && preset.id !== 'custom') {
                changeDraft({ base_url: preset.baseUrl, model: preset.defaultModel, api_key: '' });
              }
            }}>
              <option value="">选择后自动填写地址和模型</option>
              {presets.map((p) => <option key={p.id} value={p.id}>{p.shortName}</option>)}
            </select>
          </label>
          <label>服务地址（Base URL）
            <input className={profileField} type="url" value={draft.base_url}
              onChange={(e) => {
                setPresetId(detectLlmPresetId(e.target.value, presets));
                changeDraft({ base_url: e.target.value, api_key: '' });
              }} />
          </label>
          <label>
            <span className="flex items-center justify-between">
              <span>模型名</span>
              {draftPreset && draftPreset.models.length > 0 ? (
                <button
                  type="button"
                  onClick={() => setCustomModel((v) => !v)}
                  className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                >
                  {customModel ? '切回推荐列表' : '手动输入'}
                </button>
              ) : null}
            </span>
            {useDraftModelSelect && draftPreset ? (
              <select
                className={profileField}
                value={draftPreset.models.includes(draft.model) ? draft.model : draftPreset.defaultModel}
                onChange={(e) => {
                  if (e.target.value === '__custom__') {
                    setCustomModel(true);
                    return;
                  }
                  changeDraft({ model: e.target.value });
                }}
              >
                {draftPreset.models.map((m) => (
                  <option key={m} value={m} className="bg-[#161215] text-white">
                    {m}{m === draftPreset.defaultModel ? '（推荐）' : ''}
                  </option>
                ))}
                <option value="__custom__" className="bg-[#161215] text-white/75">自定义其他模型…</option>
              </select>
            ) : (
              <input className={profileField} value={draft.model} onChange={(e) => changeDraft({ model: e.target.value })} />
            )}
          </label>
          <label>API Key
            <input type="password" autoComplete="new-password" className={profileField} value={draft.api_key}
              placeholder={editing?.has_api_key ? '地址不变时留空沿用已存密钥' : '本地免密服务可留空'}
              onChange={(e) => changeDraft({ api_key: e.target.value })} />
          </label>
          <label className="flex items-center gap-2 sm:mt-4">
            <input type="checkbox" className="accent-[var(--accent)]" checked={draft.supports_vision}
              onChange={(e) => changeDraft({ supports_vision: e.target.checked })} /> 支持视觉看图
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PrimaryCta size="sm" onClick={() => void saveProfile()}>保存方案</PrimaryCta>
          <GlassCapsule size="sm" onClick={() => void test()}>测试连通</GlassCapsule>
          {editing && <GlassCapsule size="sm" onClick={() => edit()}>取消编辑</GlassCapsule>}
          <span role="status" className="text-[var(--ink)]">{draftResult}</span>
        </div>
      </div>
      ) : null}

      <div className="border-t border-[var(--stroke)] pt-4">
        <GlassCapsule active={expanded} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          高级设置：按功能独立指派模型 {expanded ? '▴' : '▾'}
        </GlassCapsule>
        {expanded && (
          <div className="mt-4 space-y-4">
            {!profiles.length && <p className="text-[var(--text-dim)]">先添加方案，再为各项功能选择模型。</p>}
            <div className="grid sm:grid-cols-2 gap-3">
              {slots.map((slot) => (
                <label key={slot.key} className="min-w-0">{slot.label}
                  <select className={profileField} value={routes[slot.key] || ''}
                    onChange={(e) => setRouteEdits({ ...routeEdits, [slot.key]: e.target.value })}>
                    <option value="">{slot.key === 'story_plan' ? '跟随小说正文' : '跟随全局默认'}</option>
                    {profiles.map((p) => <option key={p.id} value={p.id}>{p.name} · {p.model}</option>)}
                  </select>
                  {slot.key === 'story_plan' && (
                    <span className="block mt-1 text-[var(--text-dim)]">
                      一套模型就能写完整本。单独指定后，会将影片资料、分场梗概与部分对白交给该模型拟大纲，调用次数不变。
                    </span>
                  )}
                  {slot.hint && <span className="block mt-1 text-[var(--text-dim)]">{slot.hint}</span>}
                </label>
              ))}
            </div>
            <PrimaryCta size="sm" onClick={async () => {
              const task_routes = Object.fromEntries(Object.entries(routes).filter(([, id]) => profiles.some((p) => p.id === id)));
              if (await save({ task_routes, default_profile_id: defaultId }, '已保存各功能的模型选择')) setRouteEdits({});
            }}>保存功能路由</PrimaryCta>
          </div>
        )}
      </div>
    </fieldset>
  );
}

export const LlmDualPoolPanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: cfgResp, refetch: refetchCfg } = useQuery({ queryKey: ['v1-llm-cfg'], queryFn: fetchV1LlmConfig });
  const { data: usage, refetch: refetchUsage } = useQuery({ queryKey: ['v1-llm-usage'], queryFn: fetchV1LlmUsage });
  const { data: transPlan, refetch: refetchTrans } = useQuery({ queryKey: ['v1-trans-plan'], queryFn: () => fetchTranslatePlan() });

  const cfg = cfgResp?.config;
  const presets = useMemo(() => mergeLlmPresets(cfgResp?.presets), [cfgResp?.presets]);

  const [presetId, setPresetId] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [lightLimit, setLightLimit] = useState('150000');
  const [backfillLimit, setBackfillLimit] = useState('300000');
  const [backfillItems, setBackfillItems] = useState('30');
  const [testMsg, setTestMsg] = useState('');

  useEffect(() => {
    if (cfg) {
      const nextUrl = String(cfg.base_url || '');
      setBaseUrl(nextUrl);
      setModel(String(cfg.model || ''));
      setPresetId(detectLlmPresetId(nextUrl, presets));
      setLightLimit(String(cfg.daily_light_token_limit ?? 150000));
      setBackfillLimit(String(cfg.daily_backfill_token_limit ?? 300000));
      setBackfillItems(String(cfg.daily_backfill_item_limit ?? 30));
    }
  }, [cfg?.base_url, cfg?.model, cfg?.daily_light_token_limit, cfg?.daily_backfill_token_limit, cfg?.daily_backfill_item_limit, presets]);

  const activePreset = useMemo(() => presets.find((p) => p.id === presetId) || null, [presets, presetId]);
  const lightPool = (usage?.today_light_pool || {}) as Record<string, number>;
  const backPool = (usage?.today_backfill_pool || {}) as Record<string, number>;
  const paused = Boolean(usage?.paused);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3.5">
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">今日日常搜索与互动</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{(lightPool.tokens ?? 0).toLocaleString()} 字符</div>
          <div className="text-[11px] text-[var(--ink)]">估算约 ¥{((lightPool.cost ?? 0) * 7.2).toFixed(3)}</div>
        </div>
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">今日后台整理（拆解/补译）</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{(backPool.tokens ?? 0).toLocaleString()} 字符</div>
          <div className="text-[11px] text-[var(--ink)]">影片 {backPool.films ?? 0} 部 · 约 ¥{((backPool.cost ?? 0) * 7.2).toFixed(3)}</div>
        </div>
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">待补译影片候选</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{String(transPlan?.total ?? 0)} 部</div>
          <div className="text-[11px] text-[var(--text-dim)]">已译内容自动复用，不重复计费</div>
        </div>
        <div className="glass-card p-4 flex flex-col justify-between">
          <div className="text-xs text-[var(--text-dim)]">调用保护状态</div>
          <div className="flex flex-wrap gap-1.5 mt-2">
            <GlassCapsule
              size="sm"
              active={paused}
              onClick={async () => {
                await toggleV1LlmPause(!paused);
                pushToast(paused ? '已恢复 AI 调用' : '已暂停 AI 调用', 'accent');
                await refetchUsage();
              }}
            >
              {paused ? <PlayCircle className="w-3.5 h-3.5" /> : <PauseCircle className="w-3.5 h-3.5" />}
              {paused ? '恢复' : '暂停'}
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                await resetV1LlmBreaker();
                pushToast('已解除调用保护暂停', 'accent');
                await refetchUsage();
              }}
            >
              恢复调用
            </GlassCapsule>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="glass-card p-6 space-y-4 text-xs">
          <SectionHeader title="全局默认模型与每日预算" subtitle="选择服务商即可填入地址和模型，已存密钥不会显示。" />
          <div>
            <label className="block text-[var(--text-dim)] mb-1">AI 服务商预设</label>
            <select
              value={presetId}
              onChange={(e) => {
                const nextId = e.target.value;
                setPresetId(nextId);
                const chosen = presets.find((p) => p.id === nextId);
                if (chosen && chosen.id !== 'custom') {
                  setBaseUrl(chosen.baseUrl);
                  setModel(chosen.defaultModel || chosen.models[0] || '');
                }
              }}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke-hi)] text-white cursor-pointer"
            >
              <option value="" className="bg-[#161215] text-white/70">选择常用服务商自动填入默认项…</option>
              {presets.map((p) => (
                <option key={p.id} value={p.id} className="bg-[#161215] text-white">{p.name}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">模型接口地址</label>
            <input
              value={baseUrl}
              onChange={(e) => {
                setBaseUrl(e.target.value);
                setPresetId(detectLlmPresetId(e.target.value, presets));
              }}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[var(--text-dim)] mb-1">模型名称</label>
              <input value={model} onChange={(e) => setModel(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">API Key（{cfg?.has_api_key ? `已存 ${cfg.api_key_masked || ''}` : '留空保持已存密钥'}）</label>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={activePreset?.keyPlaceholder || 'sk-...'}
                className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="block text-[var(--text-dim)] mb-1">日常搜索每日额度上限</label>
              <input type="number" value={lightLimit} onChange={(e) => setLightLimit(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">后台整理每日额度上限</label>
              <input type="number" value={backfillLimit} onChange={(e) => setBackfillLimit(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">日限去重片数</label>
              <input type="number" value={backfillItems} onChange={(e) => setBackfillItems(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <PrimaryCta
              size="sm"
              onClick={async () => {
                await saveV1LlmConfig({
                  base_url: baseUrl.trim(),
                  model: model.trim(),
                  ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                  daily_light_token_limit: Number(lightLimit) || 150000,
                  daily_backfill_token_limit: Number(backfillLimit) || 300000,
                  daily_backfill_item_limit: Number(backfillItems) || 30,
                });
                setApiKey('');
                pushToast('模型设置已保存', 'accent');
                await refetchCfg();
              }}
            >
              <Cpu className="w-3.5 h-3.5" /> 保存配置
            </PrimaryCta>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                setTestMsg('连通测试中…');
                try {
                  const r = await testV1LlmConfig({ base_url: baseUrl.trim(), model: model.trim(), ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}) });
                  setTestMsg(r.ok ? `连通成功 (${String(r.latency_ms ?? 0)}ms)` : `失败：${String(r.error || '检查 Key')}`);
                } catch (e) {
                  setTestMsg(e instanceof Error ? e.message : '测试失败');
                }
              }}
            >
              连通测试
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                const r = await runTranslateBackfill(10, true);
                pushToast(
                `已提交批量补译${typeof (r as { translated?: number }).translated === 'number' ? `（完成 ${(r as { translated?: number }).translated} 部）` : ''}`,
                'accent',
              );
                await refetchTrans();
              }}
            >
              <Sparkles className="w-3.5 h-3.5" /> 补译 10 部
            </GlassCapsule>
          </div>
          {testMsg ? <div className="text-[var(--ink)]">{testMsg}</div> : null}
        </div>

        {cfg && <LlmProfilePool cfg={cfg} presets={presets} />}
      </div>
    </div>
  );
};

/* =========================================================================
 * 冷热存储治理 + SQLite 在线热备 + 11 类用户资产导出/导入与非破坏回滚
 * ========================================================================= */
export const BackupAndStoragePanel: React.FC = () => {
  const { pushToast } = useApp();
  const [showAllBackups, setShowAllBackups] = useState(false);
  const { data: storage } = useQuery({ queryKey: ['v1-storage'], queryFn: () => fetchStorageReport() });
  const { data: backups = [], refetch: refetchBackups } = useQuery({ queryKey: ['v1-backups'], queryFn: fetchBackupList });
  const { data: rbInfo, refetch: refetchRb } = useQuery({ queryKey: ['v1-rb-info'], queryFn: fetchBackupRollbackInfo });
  const { data: manifest } = useQuery({ queryKey: ['v1-update-manifest'], queryFn: fetchUpdateManifest });

  const formatMb = (mb?: number) => {
    const v = Number(mb || 0);
    return v >= 1024 ? `${(v / 1024).toFixed(2)} GB` : `${v.toFixed(1)} MB`;
  };
  const visibleBackups = showAllBackups ? backups : backups.slice(0, 5);
  const sumCount = (v: unknown): number => {
    if (typeof v === 'number') return Number.isFinite(v) ? v : 0;
    if (!v || typeof v !== 'object') return 0;
    return Object.values(v as Record<string, unknown>).reduce<number>((s, n) => s + (typeof n === 'number' && Number.isFinite(n) ? n : 0), 0);
  };
  const readErr = (res: Record<string, unknown> | null | undefined, fallback: string) =>
    [res?.detail, res?.error, res?.message].find((v): v is string => typeof v === 'string' && v.trim().length > 0) ?? fallback;

  return (
    <div className="space-y-6">
      <div className="glass-card p-5 flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1 min-w-0">
          <div className="text-sm font-semibold text-white flex items-center gap-2">
            <HardDrive className="w-4 h-4 text-[var(--ink)] shrink-0" />
            <span>空间占用与缓存清理已升级为独立页面</span>
          </div>
          <p className="text-xs text-[var(--text-dim)]">
            {storage
              ? `当前总占用 ${formatMb(storage.total_mb)}${storage.reclaimable_mb ? ` · 可安全释放约 ${formatMb(storage.reclaimable_mb)}` : ''}，可查看数据库内部占用、无损瘦身与清理旧备份。`
              : '可查看数据库各表占用、海报剧照无损瘦身，并按项安全清理缓存与旧备份。'}
          </p>
        </div>
        <Link
          to="/admin?tab=storage"
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full border border-[var(--accent)] bg-[var(--soft)] text-xs font-medium text-[var(--ink)] hover:bg-[var(--hover)] transition-colors shrink-0"
        >
          前往空间占用 →
        </Link>
      </div>

      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="数据备份与恢复"
          badge={`${backups.length} 份备份`}
          subtitle="个人迁移包（JSON）：含收藏、评分、观看进度、片单、个人标签、字幕偏好与可见章节；不含原始视频与磁盘外挂字幕。热备份（ZIP）额外保留服务端数据库快照。"
        />
        <div className="flex flex-wrap items-center gap-2.5">
          <PrimaryCta
            size="sm"
            onClick={async () => {
              try {
                const res = await triggerHotBackup();
                if (res?.ok === false) {
                  pushToast(readErr(res, '创建备份失败，请检查服务连接或磁盘空间'), 'danger');
                  return;
                }
                pushToast('备份已创建', 'accent');
                await refetchBackups();
                await refetchRb();
              } catch (err) {
                pushToast(err instanceof Error ? err.message : '创建备份失败，请检查服务连接或磁盘空间', 'danger');
              }
            }}
          >
            <HardDrive className="w-3.5 h-3.5" /> 立即备份
          </PrimaryCta>
          <GlassCapsule
            size="sm"
            onClick={async () => {
              try {
                const data = await exportV1Backup();
                if (data?.ok === false) {
                  pushToast(readErr(data, '导出备份失败，请稍后重试'), 'danger');
                  return;
                }
                const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = `avera-backup-${new Date().toISOString().slice(0, 10)}.json`;
                a.click();
                URL.revokeObjectURL(url);
                pushToast('备份文件已导出', 'accent');
              } catch (err) {
                pushToast(err instanceof Error ? err.message : '导出备份失败，请稍后重试', 'danger');
              }
            }}
          >
            <Download className="w-3.5 h-3.5" /> 导出备份文件
          </GlassCapsule>
          <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium glass-capsule cursor-pointer">
            <Upload className="w-3.5 h-3.5" /> 导入备份
            <input
              type="file"
              accept="application/json"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = '';
                if (!file) return;
                const reader = new FileReader();
                reader.onload = async () => {
                  try {
                    const parsed = JSON.parse(String(reader.result || '{}')) as Record<string, unknown>;
                    const preview = await importV1Backup({ ...parsed, mode: 'merge', dry_run: true });
                    if (preview?.ok === false) {
                      pushToast(readErr(preview, '导入预演失败'), 'danger');
                      return;
                    }
                    const summary = `合并导入预演：预计写入 ${sumCount(preview?.applied ?? preview?.counts)} 项，跳过 ${sumCount(preview?.skipped)} 项（不包含原始视频和磁盘字幕文件）。确认继续导入？`;
                    if (!window.confirm(summary)) return;
                    const result = await importV1Backup({ ...parsed, mode: 'merge', dry_run: false });
                    const applied = sumCount(result?.applied ?? result?.counts);
                    const skipped = sumCount(result?.skipped);
                    if (result?.ok === false) {
                      pushToast(readErr(result, `合并导入未完成：写入 ${applied} 项，跳过 ${skipped} 项`), 'danger');
                    } else {
                      pushToast(`合并导入完成：写入 ${applied} 项，跳过 ${skipped} 项`, 'accent');
                    }
                    await refetchRb();
                  } catch (err) {
                    pushToast(err instanceof Error ? err.message : '导入失败', 'danger');
                  }
                };
                reader.readAsText(file);
              }}
            />
          </label>
          {rbInfo?.available ? (
            <GlassCapsule
              size="sm"
              onClick={async () => {
                if (!window.confirm('确认恢复到上次导入前的自动保护备份？')) return;
                try {
                  const res = await executeBackupRollback();
                  const restored = sumCount(res?.restored);
                  const skipped = sumCount(res?.skipped);
                  if (res?.ok === true && skipped === 0) {
                    pushToast(`已完全恢复到导入前状态（恢复 ${restored} 项）`, 'accent');
                  } else {
                    const detail = readErr(res, '');
                    pushToast(`未完全恢复：恢复 ${restored} 项，跳过 ${skipped} 项${skipped > 0 ? '（较新改动已保留）' : ''}${detail ? `；${detail}` : ''}`, 'danger');
                  }
                } catch (err) {
                  pushToast(err instanceof Error ? err.message : '撤销导入失败，请稍后重试', 'danger');
                } finally {
                  await refetchRb();
                }
              }}
            >
              <RotateCcw className="w-3.5 h-3.5" /> 撤销上次导入
            </GlassCapsule>
          ) : null}
        </div>

        {backups.length > 0 ? (
          <div className="pt-3 border-t border-[var(--stroke)] space-y-2 text-xs">
            <div className="flex items-center justify-between text-[var(--text-dim)]">
              <span>本地已留存备份（按时间倒序）</span>
              {backups.length > 5 ? (
                <button
                  type="button"
                  onClick={() => setShowAllBackups((v) => !v)}
                  className="text-[var(--ink)] hover:underline cursor-pointer"
                >
                  {showAllBackups ? '收起' : `展开全部 ${backups.length} 份`}
                </button>
              ) : null}
            </div>
            <div className="space-y-1.5">
              {visibleBackups.map((bk, idx) => {
                const row = bk as Record<string, unknown>;
                const name = String(row.filename || row.name || row.file || `备份 #${idx + 1}`);
                const rawTs = row.created_at ?? row.modified_at ?? row.mtime ?? '';
                const ts = typeof rawTs === 'number'
                  ? new Date(rawTs > 1e12 ? rawTs : rawTs * 1000).toISOString()
                  : String(rawTs || '');
                const sizeMb =
                  typeof row.size_mb === 'number'
                    ? row.size_mb
                    : typeof row.size_bytes === 'number'
                      ? row.size_bytes / 1048576
                      : typeof row.size === 'number'
                        ? row.size / 1048576
                        : null;
                return (
                  <div
                    key={`${name}-${idx}`}
                    className="px-3 py-2 rounded-xl bg-white/[0.03] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2"
                  >
                    <span className="font-mono text-white/90 truncate max-w-md">{name}</span>
                    <div className="flex items-center gap-3 text-[11px] text-[var(--text-dim)] tabular-nums shrink-0">
                      {sizeMb !== null ? <span>{formatMb(sizeMb)}</span> : null}
                      {ts ? <span>{ts.replace('T', ' ').slice(0, 16)}</span> : null}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ) : null}

        {manifest ? (
          <div className="pt-3 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-emerald-400" />
              <span>
                当前版本：<strong className="text-white">{String((manifest.server as Record<string, unknown>)?.version || '-')}</strong>
              </span>
            </div>
            <span className="inline-flex items-center gap-1 text-[var(--ink)]">
              <CheckCircle2 className="w-3.5 h-3.5" /> 已获取版本信息（备份与导出状态以实际操作结果为准）
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
};
