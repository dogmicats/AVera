import type { FormEvent } from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Bookmark, Check, Copy, Download, Loader2, Plus, RefreshCw, X } from 'lucide-react';
import {
  pasteLinksForItem,
  sniffLinksForItem,
  type SniffLinkItem,
  type SniffSource,
  type SniffSourceStatus,
} from '@/api/averaV1';
import {
  changeDownload,
  confirmSelection,
  downloadChoices,
  previewDownloads,
  saveLink,
  transfersChanged,
  type DownloadChoices,
  type SelectionDraft,
} from '@/api/downloads';
import { resourceLabel } from '@/components/downloads/SaveResource';
import { SiteRepairLink } from '@/components/SiteRepairLink';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { copyToClipboard } from '@/utils/clipboard';

export interface ResourceFinderProps {
  itemId: number;
  canonicalKey: string;
  initialQuery: string;
  itemTitle?: string;
  onCloseModal?: () => void;
}

type ResourceFilter = 'all' | 'sub' | 'uncensored' | 'uhd' | 'ed2k' | 'magnet';

const ALL_SOURCES: ReadonlyArray<{ id: SniffSource; label: string }> = [
  { id: 'javdb', label: 'JavDB' },
  { id: 'javbus', label: 'JavBus' },
  { id: 'sukebei', label: 'Sukebei' },
  { id: 'bt4g', label: 'BT4G' },
];

const FILTER_OPTIONS: ReadonlyArray<{ value: ResourceFilter; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'sub', label: '中字' },
  { value: 'uncensored', label: '破解 / LTX' },
  { value: 'uhd', label: '4K / 高清' },
  { value: 'ed2k', label: 'ED2K' },
  { value: 'magnet', label: '磁力' },
];

type SourceUiState = 'idle' | 'searching' | 'ready' | 'empty' | 'error';

interface SourceRuntime {
  state: SourceUiState;
  found?: number;
  message?: string;
}

function normalizeCodeEquiv(raw: string): string {
  const s = raw.trim().toUpperCase();
  const m = s.match(/^(\d{3}[A-Z]{3,5}|T28|S2MBD|3DSVR|550ENE|[A-Z]{2,8})[-_\s]?(\d{1,5})$/);
  if (m) {
    return `${m[1]}:${m[2].replace(/^0+/, '') || '0'}`;
  }
  return s.replace(/[^A-Z0-9]/g, '');
}

function linkProtocol(uri: string): 'ed2k' | 'magnet' {
  return /^ed2k:/i.test(uri) ? 'ed2k' : 'magnet';
}

function resolveRoute(
  choices: DownloadChoices | undefined,
  uri: string,
): { provider: string; useRoute: boolean; selectionRevision?: string; label: string } | null {
  if (!choices || !uri) return null;
  const proto = linkProtocol(uri);
  if (choices.restricted) {
    const rule = choices.selection?.routes?.[proto];
    if (!rule || !rule.available || !rule.provider || !choices.selection?.revision) return null;
    return {
      provider: rule.provider,
      useRoute: false,
      selectionRevision: choices.selection.revision,
      label: [rule.name || rule.provider, rule.folder || rule.label].filter(Boolean).join(' · '),
    };
  }
  const routeProvider = choices.routes?.[proto];
  if (routeProvider) {
    const svc = choices.services.find((s) => s.id === routeProvider);
    if (!svc) return null;
    return { provider: svc.id, useRoute: true, label: svc.name || svc.id };
  }
  if (choices.services.length === 1) {
    const sole = choices.services[0];
    return { provider: sole.id, useRoute: false, label: sole.name || sole.id };
  }
  return null;
}

function summarizeDefaultRoute(choices: DownloadChoices | undefined): string {
  if (!choices) return '';
  if (choices.restricted) {
    const mag = choices.selection?.routes?.magnet;
    const ed = choices.selection?.routes?.ed2k;
    const magOk = Boolean(mag?.available && mag.provider);
    const edOk = Boolean(ed?.available && ed.provider);
    if (!magOk && !edOk) return '';
    if (magOk && edOk && mag!.provider === ed!.provider && (mag!.folder || '') === (ed!.folder || '')) {
      return `${mag!.name || mag!.provider} · ${mag!.folder || mag!.label || '默认目录'}`;
    }
    const parts: string[] = [];
    if (magOk) parts.push(`磁力 → ${mag!.name || mag!.provider}${mag!.folder ? `（${mag!.folder}）` : ''}`);
    if (edOk) parts.push(`ED2K → ${ed!.name || ed!.provider}${ed!.folder ? `（${ed!.folder}）` : ''}`);
    return parts.join(' · ');
  }
  const magId = choices.routes?.magnet;
  const edId = choices.routes?.ed2k;
  const magSvc = magId ? choices.services.find((s) => s.id === magId) : undefined;
  const edSvc = edId ? choices.services.find((s) => s.id === edId) : undefined;
  if (magSvc || edSvc) {
    if (magSvc && edSvc && magSvc.id === edSvc.id) return `${magSvc.name} · 默认目录`;
    return [magSvc ? `磁力 → ${magSvc.name}` : '', edSvc ? `ED2K → ${edSvc.name}` : ''].filter(Boolean).join(' · ');
  }
  if (choices.services.length === 1) return `${choices.services[0].name} · 默认目录`;
  return '';
}

function matchesFilter(item: SniffLinkItem, filter: ResourceFilter): boolean {
  if (filter === 'all') return true;
  const proto = linkProtocol(item.uri);
  const badges = (item.badges || []).map((b) => b.toUpperCase());
  const title = (item.title || item.label || '').toUpperCase();
  if (filter === 'ed2k') return proto === 'ed2k';
  if (filter === 'magnet') return proto === 'magnet';
  if (filter === 'sub') return badges.includes('中字') || title.includes('中字') || title.includes('字幕') || /[-_.]C\b/.test(title);
  if (filter === 'uncensored') {
    return badges.some((b) => ['破解', 'LTX', '无码', '无码流出', '流出'].includes(b)) || /UC|LTX|破解|无码|流出/.test(title);
  }
  if (filter === 'uhd') {
    return badges.some((b) => ['4K', '1080P', 'HD', 'FHD'].includes(b)) || /4K|2160P|1080P/.test(title);
  }
  return true;
}

function dedupeLinks(list: SniffLinkItem[]): SniffLinkItem[] {
  const seen = new Set<string>();
  const out: SniffLinkItem[] = [];
  for (const it of list) {
    if (!it?.uri || seen.has(it.uri)) continue;
    seen.add(it.uri);
    out.push(it);
  }
  return out;
}

export function ResourceFinder({
  itemId,
  canonicalKey,
  initialQuery,
  itemTitle = '',
  onCloseModal,
}: ResourceFinderProps) {
  const navigate = useNavigate();
  const { authUser, transportCfg, pushToast } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const canDownload = Boolean(authUser && (isAdmin || authUser.can_download !== false));
  const authKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';

  const [queryInput, setQueryInput] = useState(initialQuery);
  const [activeQuery, setActiveQuery] = useState(initialQuery);
  const [filter, setFilter] = useState<ResourceFilter>('all');
  const [items, setItems] = useState<SniffLinkItem[]>([]);
  const [loadingCache, setLoadingCache] = useState(false);
  const [searching, setSearching] = useState(false);
  const [retryingSource, setRetryingSource] = useState<SniffSource | null>(null);
  const [skippedUnreleased, setSkippedUnreleased] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [sourcesState, setSourcesState] = useState<Record<SniffSource, SourceRuntime>>({
    javdb: { state: 'idle' },
    javbus: { state: 'idle' },
    sukebei: { state: 'idle' },
    bt4g: { state: 'idle' },
  });
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteText, setPasteText] = useState('');
  const [pasting, setPasting] = useState(false);
  const [busyUri, setBusyUri] = useState('');
  const [savedUris, setSavedUris] = useState<Record<string, true>>({});
  const [queuedUris, setQueuedUris] = useState<Record<string, true>>({});

  const seqRef = useRef(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      seqRef.current += 1;
    };
  }, []);

  const choicesQuery = useQuery({
    queryKey: ['download-choices', authKey, transportCfg.serverBase],
    queryFn: downloadChoices,
    enabled: canDownload,
    staleTime: 15_000,
    retry: false,
  });
  const liveChoices = choicesQuery.isError ? undefined : choicesQuery.data;
  const routeSummary = useMemo(() => summarizeDefaultRoute(liveChoices), [liveChoices]);

  // Load already-cached sniffed resources on open (just like SubtitleFinder shows existing tracks first)
  useEffect(() => {
    const q = initialQuery.trim();
    if (!q) return;
    const seq = ++seqRef.current;
    setLoadingCache(true);
    setErrorMsg('');
    void (async () => {
      try {
        const res = await sniffLinksForItem(q, false);
        if (!mountedRef.current || seq !== seqRef.current) return;
        setItems(dedupeLinks(res.items || res.links || []));
      } catch {
        // Ignore silent cache miss; user can click 搜资源 anytime
      } finally {
        if (mountedRef.current && seq === seqRef.current) setLoadingCache(false);
      }
    })();
  }, [initialQuery, authKey]);

  const applySourceChecks = (
    checked: SniffSourceStatus[] | undefined,
    failed: SniffSource[] | undefined,
    targetSource?: SniffSource,
  ) => {
    const failedSet = new Set(failed || []);
    setSourcesState((prev) => {
      const next = { ...prev };
      const targets: SniffSource[] = targetSource ? [targetSource] : ['javdb', 'javbus', 'sukebei', 'bt4g'];
      for (const s of targets) {
        const rec = (checked || []).find((c) => c.source === s);
        if (!rec) {
          next[s] = failedSet.has(s) ? { state: 'error', message: '查询异常' } : { state: 'empty' };
          continue;
        }
        if (rec.error || (failedSet.has(s) && !rec.found)) {
          next[s] = { state: 'error', message: rec.error || '暂时连不上该来源' };
        } else if (typeof rec.found === 'number' && rec.found > 0) {
          next[s] = { state: 'ready', found: rec.found };
        } else if (rec.status === 200 && !rec.empty && rec.matched !== false) {
          next[s] = { state: 'ready', found: rec.found };
        } else {
          next[s] = { state: 'empty' };
        }
      }
      return next;
    });
  };

  const runSearch = useCallback(
    async (rawQuery: string, source?: SniffSource) => {
      const q = rawQuery.trim();
      if (!q) {
        setErrorMsg('请输入作品编号或关键词后再搜索。');
        return;
      }
      const seq = ++seqRef.current;
      setActiveQuery(q);
      setErrorMsg('');
      setSkippedUnreleased(false);
      if (source) {
        setRetryingSource(source);
        setSourcesState((prev) => ({ ...prev, [source]: { state: 'searching' } }));
      } else {
        setSearching(true);
        setSourcesState({
          javdb: { state: 'searching' },
          javbus: { state: 'searching' },
          sukebei: { state: 'searching' },
          bt4g: { state: 'searching' },
        });
      }

      try {
        const res = await sniffLinksForItem(q, true, source);
        if (!mountedRef.current || seq !== seqRef.current) return;
        if (res.skipped_unreleased) {
          setSkippedUnreleased(true);
          setSourcesState({
            javdb: { state: 'empty' },
            javbus: { state: 'empty' },
            sukebei: { state: 'empty' },
            bt4g: { state: 'empty' },
          });
          return;
        }
        const incoming = dedupeLinks(res.items || res.links || res.top_resources || []);
        setItems((prev) => (source ? dedupeLinks([...incoming, ...prev]) : incoming));
        applySourceChecks(res.sources_checked, res.failed_sources, source);
      } catch {
        if (!mountedRef.current || seq !== seqRef.current) return;
        setErrorMsg('资源搜索请求未完成，请检查网络代理后重试。');
        if (source) {
          setSourcesState((prev) => ({ ...prev, [source]: { state: 'error', message: '请求失败' } }));
        } else {
          setSourcesState({
            javdb: { state: 'error', message: '请求失败' },
            javbus: { state: 'error', message: '请求失败' },
            sukebei: { state: 'error', message: '请求失败' },
            bt4g: { state: 'error', message: '请求失败' },
          });
        }
      } finally {
        if (mountedRef.current && seq === seqRef.current) {
          setSearching(false);
          setRetryingSource(null);
        }
      }
    },
    [],
  );

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (searching || retryingSource) return;
    void runSearch(queryInput);
  };

  const handleCopy = async (uri: string) => {
    const ok = await copyToClipboard(uri);
    if (ok) pushToast('已复制资源链接', 'accent');
    else {
      const { showManualCopyDialog } = await import('@/components/ui/ConfirmDialog');
      await showManualCopyDialog(uri);
    }
  };

  const savePayloadFor = (link: SniffLinkItem) => {
    const sameWork = normalizeCodeEquiv(activeQuery) === normalizeCodeEquiv(canonicalKey);
    return sameWork
      ? { selected_uri: link.uri, catalog_id: itemId, origin: 'sniff' as const }
      : {
          selected_uri: link.uri,
          canonical_key: activeQuery,
          title: link.title || link.label || itemTitle || activeQuery,
          origin: 'sniff' as const,
        };
  };

  const handleSaveOnly = async (link: SniffLinkItem) => {
    if (busyUri) return;
    setBusyUri(link.uri);
    try {
      const res = await saveLink(savePayloadFor(link));
      if (!mountedRef.current) return;
      setSavedUris((prev) => ({ ...prev, [link.uri]: true }));
      transfersChanged();
      pushToast(res.created ? '链接已保存到下载中心「链接收藏」' : '该链接已在「链接收藏」中', 'accent', {
        label: '查看收藏',
        run: () => {
          onCloseModal?.();
          navigate('/downloads?tab=links');
        },
      });
    } catch {
      if (mountedRef.current) pushToast('保存链接失败，请先点击「搜资源」刷新后再试', 'danger');
    } finally {
      if (mountedRef.current) setBusyUri('');
    }
  };

  const handleQuickDownload = async (link: SniffLinkItem) => {
    if (busyUri) return;
    const route = resolveRoute(liveChoices, link.uri);
    if (!route) {
      await handleSaveOnly(link);
      return;
    }
    setBusyUri(link.uri);
    try {
      const saved = await saveLink(savePayloadFor(link));
      if (!mountedRef.current) return;
      const draft: SelectionDraft = {
        link_id: saved.id,
        provider: route.provider,
        use_route: route.useRoute,
        selection_revision: route.selectionRevision,
      };
      const pvRes = await previewDownloads([draft]);
      if (!mountedRef.current) return;
      const pv = Array.isArray(pvRes.items) ? pvRes.items[0] : undefined;
      if (!pv) {
        pushToast('未能生成下载计划，请重试', 'danger');
        return;
      }
      if (!pv.can_confirm) {
        const goQueue = pv.existing;
        pushToast(pv.note || '当前无法直接加入下载中心', 'info', {
          label: goQueue ? '查看队列' : '查看收藏',
          run: () => {
            onCloseModal?.();
            navigate(goQueue ? '/downloads' : '/downloads?tab=links');
          },
        });
        return;
      }
      const { task, created } = await confirmSelection(
        { ...draft, folder_key: pv.folder_key || '' },
        pv.revision,
      );
      if (!mountedRef.current) return;
      setQueuedUris((prev) => ({ ...prev, [link.uri]: true }));
      transfersChanged();
      const destText = [pv.service || route.label, pv.folder].filter(Boolean).join(' · ');
      if (!created) {
        pushToast('下载中心已有记录，保留原排位', 'info', {
          label: '查看队列',
          run: () => {
            onCloseModal?.();
            navigate('/downloads');
          },
        });
      } else {
        const canCancel = task.actions?.includes('cancel');
        pushToast(
          `已加入下载中心${destText ? `（${destText}）` : ''}，1 分钟内可撤回`,
          'accent',
          canCancel
            ? {
                label: '撤回',
                run: () => {
                  void (async () => {
                    try {
                      await changeDownload(task, 'cancel');
                      transfersChanged();
                      pushToast('已撤回下载任务', 'info');
                    } catch {
                      pushToast('任务状态已变化，请到下载中心核对', 'danger');
                    }
                  })();
                },
              }
            : {
                label: '查看队列',
                run: () => {
                  onCloseModal?.();
                  navigate('/downloads');
                },
              },
        );
      }
    } catch {
      if (mountedRef.current) {
        pushToast('加入下载失败，已尝试保留链接，请检查服务设置', 'danger');
      }
    } finally {
      if (mountedRef.current) setBusyUri('');
    }
  };

  const filteredItems = useMemo(() => items.filter((it) => matchesFilter(it, filter)), [items, filter]);
  const failedSources = useMemo(
    () => ALL_SOURCES.map((s) => s.id).filter((id) => sourcesState[id].state === 'error'),
    [sourcesState],
  );

  return (
    <div className="space-y-3 text-xs">
      {/* 搜索框（与搜字幕完全一致的输入 + 清除 + 主按钮结构） */}
      <form onSubmit={handleSubmit} className="flex items-center gap-2">
        <div className="relative flex-1 min-w-0">
          <input
            type="text"
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
            placeholder="输入番号（如 GHMT-036 / GHMT-36）"
            disabled={searching}
            className="w-full rounded-xl border border-[var(--stroke)] bg-white/[0.06] px-3 py-2 pr-8 text-sm text-white outline-none focus:border-[var(--ink)] disabled:opacity-60"
          />
          {queryInput && !searching && (
            <button
              type="button"
              aria-label="清空搜索词"
              onClick={() => setQueryInput('')}
              className="absolute right-2 top-1/2 -translate-y-1/2 cursor-pointer rounded-full p-1 text-[var(--text-dim)] hover:text-white"
            >
              <X className="size-3.5" />
            </button>
          )}
        </div>
        <PrimaryCta type="submit" size="sm" disabled={searching || !queryInput.trim()}>
          {searching ? <Loader2 className="size-3.5 animate-spin" /> : null}
          {searching ? '搜索中…' : '搜资源'}
        </PrimaryCta>
        <GlassCapsule size="sm" active={pasteOpen} onClick={() => setPasteOpen((v) => !v)}>
          <Plus className="size-3.5" /> 贴链接
        </GlassCapsule>
      </form>
      {pasteOpen && (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            const raw = pasteText.trim();
            if (!raw || pasting) return;
            setPasting(true);
            try {
              const targetCode = canonicalKey || activeQuery || queryInput.trim();
              const res = await pasteLinksForItem(targetCode, raw);
              if (res.conflicting_codes?.length) {
                pushToast(`粘贴的链接属于 ${res.conflicting_codes.join('、')}，与当前 ${targetCode} 不一致`, 'danger');
                return;
              }
              if (!res.saved) {
                pushToast('未识别到有效的磁力或电驴视频链接', 'info');
                return;
              }
              const incoming = dedupeLinks(res.all_items || res.items || []);
              setItems((prev) => dedupeLinks([...incoming, ...prev]));
              setFilter('all');
              setPasteText('');
              setPasteOpen(false);
              pushToast(`已绑定 ${res.saved} 条资源链接，可直接在下方点击下载`, 'accent');
            } catch (err) {
              pushToast(err instanceof Error ? err.message : '粘贴链接失败，请重试', 'danger');
            } finally {
              if (mountedRef.current) setPasting(false);
            }
          }}
          className="flex flex-wrap items-center gap-2 rounded-xl border border-[var(--stroke-hi)] bg-white/[0.04] p-2"
        >
          <input
            autoFocus
            type="text"
            value={pasteText}
            disabled={pasting}
            onChange={(e) => setPasteText(e.target.value)}
            placeholder={`粘贴 ${canonicalKey || queryInput || '当前作品'} 的 magnet:? 或 ed2k:// 链接…`}
            aria-label="粘贴外部磁力或电驴链接"
            className="min-w-44 flex-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1.5 font-mono text-xs text-white placeholder:text-[var(--text-faint)] focus:border-[var(--ink)] focus:outline-none"
          />
          <PrimaryCta size="sm" type="submit" disabled={pasting || !pasteText.trim()}>
            {pasting ? '绑定中…' : '绑定链接'}
          </PrimaryCta>
        </form>
      )}

      {/* 筛选版本胶囊（镜像搜字幕的语言筛选行） */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[var(--text-dim)] mr-1">筛选版本</span>
        {FILTER_OPTIONS.map((opt) => {
          const cnt = opt.value === 'all' ? items.length : items.filter((it) => matchesFilter(it, opt.value)).length;
          const active = filter === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              aria-pressed={active}
              onClick={() => setFilter(opt.value)}
              className={`inline-flex cursor-pointer items-center gap-1 rounded-full border px-2.5 py-1 text-xs transition-colors ${
                active
                  ? 'border-[var(--ink)] bg-[var(--soft)] font-medium text-[var(--ink)]'
                  : 'border-[var(--stroke)] bg-white/[0.04] text-[var(--text-dim)] hover:text-white'
              }`}
            >
              <span>{opt.label}</span>
              {items.length > 0 && (
                <span className="tabular-nums opacity-75">{cnt}</span>
              )}
            </button>
          );
        })}
      </div>

      {/* 多源状态栏 + 单源重试（镜像搜字幕的来源状态胶囊） */}
      <div className="flex flex-wrap items-center gap-1.5">
        {ALL_SOURCES.map(({ id, label }) => {
          const st = sourcesState[id];
          const isBusy = st.state === 'searching' || retryingSource === id;
          const toneClass =
            st.state === 'ready'
              ? 'border-emerald-400/35 bg-emerald-500/10 text-emerald-300'
              : st.state === 'error'
                ? 'border-[var(--danger)]/40 bg-[var(--danger)]/10 text-[var(--danger)]'
                : st.state === 'searching'
                  ? 'border-[var(--ink)]/40 bg-[var(--soft)] text-[var(--ink)]'
                  : 'border-[var(--stroke)] bg-white/[0.04] text-[var(--text-dim)]';
          return (
            <span
              key={id}
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] ${toneClass}`}
            >
              {isBusy && <Loader2 className="size-3 animate-spin" />}
              <span className="font-medium">{label}</span>
              <span>
                {st.state === 'searching'
                  ? '检索中'
                  : st.state === 'ready'
                    ? (st.found ? `返回 ${st.found}` : '已返回')
                    : st.state === 'empty'
                      ? '暂无'
                      : st.state === 'error'
                        ? (st.message || '异常')
                        : '待检索'}
              </span>
              {(st.state === 'error' || st.state === 'empty') && !searching && !retryingSource && (
                <button
                  type="button"
                  onClick={() => void runSearch(activeQuery || queryInput, id)}
                  className="ml-0.5 inline-flex cursor-pointer items-center gap-0.5 underline hover:text-white"
                >
                  <RefreshCw className="size-2.5" /> 重试
                </button>
              )}
            </span>
          );
        })}
        {failedSources.length > 0 && (
          <SiteRepairLink group="资源嗅探" site={failedSources.length === 1 ? failedSources[0] : undefined} />
        )}
      </div>

      {/* 默认下载去向提示 */}
      {canDownload && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--stroke)] bg-white/[0.03] px-3 py-1.5 text-[11px] text-[var(--text-dim)]">
          <span>
            {routeSummary
              ? `一键下载默认去向：${routeSummary}（1 分钟内可撤回）`
              : '尚未配置默认云下载服务，可先「存链接」或「复制」'}
          </span>
          <button
            type="button"
            onClick={() => {
              onCloseModal?.();
              navigate('/downloads?settings=1');
            }}
            className="cursor-pointer text-[var(--ink)] hover:underline"
          >
            {routeSummary ? '调整去向' : '去连接'}
          </button>
        </div>
      )}

      {errorMsg && (
        <div role="alert" className="rounded-xl border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-[var(--danger)]">
          {errorMsg}
        </div>
      )}

      {skippedUnreleased && (
        <div className="rounded-xl border border-[var(--gold)]/35 bg-[var(--gold)]/10 px-3 py-2 text-[var(--gold)]">
          该作品尚未到发行日期，暂不主动嗅探外站资源，可先在片库挑选或追更里等待发行。
        </div>
      )}

      {/* 候选资源列表 */}
      {loadingCache && items.length === 0 ? (
        <div className="flex items-center gap-2 py-4 text-[var(--text-dim)]">
          <Loader2 className="size-4 animate-spin" /> 正在读取已有资源记录…
        </div>
      ) : filteredItems.length === 0 ? (
        <div className="rounded-xl border border-[var(--stroke)] bg-white/[0.02] px-4 py-6 text-center text-[var(--text-dim)] space-y-1">
          <p>
            {items.length === 0
              ? '暂无已记录的资源链接，点击上方「搜资源」即可多源检索磁力与 ED2K。'
              : '当前筛选条件下没有匹配的资源，可切回「全部」查看。'}
          </p>
          {items.length === 0 && (
            <p className="text-[11px] text-[var(--text-faint)]">
              支持自动同时检索补零/去零写法（如 GHMT-036 与 GHMT-36）。
            </p>
          )}
        </div>
      ) : (
        <div className="space-y-2">
          {filteredItems.map((link, idx) => {
            const proto = linkProtocol(link.uri);
            const route = canDownload ? resolveRoute(liveChoices, link.uri) : null;
            const isBusy = busyUri === link.uri;
            const isQueued = Boolean(queuedUris[link.uri]);
            const isSaved = Boolean(savedUris[link.uri]);
            const badges = (link.badges || []).filter((b) => b && b.toLowerCase() !== proto);
            return (
              <div
                key={link.uri}
                className="flex flex-col gap-2 rounded-xl border border-[var(--stroke)] bg-white/[0.04] p-3 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="break-all font-medium text-white leading-snug">
                    {resourceLabel(link.title || link.label, `资源 ${idx + 1}`)}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-dim)]">
                    <span className="rounded-full bg-[var(--soft)] px-2 py-0.5 font-medium text-[var(--ink)]">
                      {proto === 'ed2k' ? 'ED2K' : '磁力'}
                    </span>
                    {link.size_text && <span className="tabular-nums">{link.size_text}</span>}
                    {badges.map((b) => (
                      <span
                        key={b}
                        className="rounded-full border border-[var(--stroke)] bg-white/[0.05] px-2 py-0.5 text-[var(--text-primary)]"
                      >
                        {b}
                      </span>
                    ))}
                  </div>
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                  {route && (
                    <PrimaryCta
                      size="sm"
                      disabled={Boolean(busyUri) || isQueued}
                      title={`按默认去向一键加入下载中心（${route.label}，1 分钟内可撤回）`}
                      onClick={() => void handleQuickDownload(link)}
                    >
                      {isBusy ? (
                        <Loader2 className="size-3.5 animate-spin" />
                      ) : isQueued ? (
                        <Check className="size-3.5" />
                      ) : (
                        <Download className="size-3.5" />
                      )}
                      {isQueued ? '已入队' : '一键下载'}
                    </PrimaryCta>
                  )}
                  <GlassCapsule
                    size="sm"
                    disabled={Boolean(busyUri)}
                    title="仅保存链接到下载中心，不启动下载"
                    onClick={() => void handleSaveOnly(link)}
                  >
                    {isSaved ? <Check className="size-3.5 text-emerald-400" /> : <Bookmark className="size-3.5" />}
                    {isSaved ? '已存' : '存链接'}
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    title="复制原始链接"
                    onClick={() => void handleCopy(link.uri)}
                  >
                    <Copy className="size-3.5" /> 复制
                  </GlassCapsule>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
