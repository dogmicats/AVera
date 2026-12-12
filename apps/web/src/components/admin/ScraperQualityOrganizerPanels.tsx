import React, { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  FolderSync,
  Globe,
  HardDrive,
  Inbox,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  Wrench,
  X,
} from 'lucide-react';
import { formatBytes } from '@/adapters/player';
import {
  batchTriageAction,
  buildQualityExportUrl,
  createAffixRule,
  createPathMapping,
  deleteAffixRule,
  deletePathMapping,
  executeOrganizer,
  fetchAffixRules,
  fetchIngestPipelineConfig,
  fetchIngestPipelineStatus,
  fetchLanDiscoveryConfig,
  fetchOrganizerLedger,
  fetchPathMappings,
  fetchProxies,
  fetchQualityRedundant,
  fetchRecycleBin,
  fetchScraperSourcesHealth,
  fetchTriageClusters,
  fetchTriageInbox,
  fetchV1Libraries,
  fixTriageItem,
  markTriageNonStandard,
  previewOrganizer,
  purgeRecycleBinV1,
  recycleRedundantBatch,
  recycleRedundantSource,
  resetScraperSource,
  resolveTriageCluster,
  restoreRecycledFile,
  rollbackOrganizerBatch,
  runManualScrape,
  saveOrganizerPolicy,
  saveProxies,
  speedTestScraperMirrors,
  testProxyChannel,
  updateIngestPipelineConfig,
  updateLanDiscoveryConfig,
  type IngestPipelineConfig,
  type TriageInboxItem,
} from '@/api/averaV1';
import { CategorySourceConfigPanel } from '@/components/admin/CategorySourceConfigPanel';
import { MediaSlimmerCard } from '@/components/admin/MigrationAndCaretakerPanels';
import { MarkBadges } from '@/components/media/MarkBadges';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

export const AdvancedFold: React.FC<{
  title: string;
  subtitle?: string;
  badge?: string;
  defaultOpen?: boolean;
  children: React.ReactNode;
}> = ({ title, subtitle, badge, defaultOpen = false, children }) => {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="glass-card overflow-hidden">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="w-full px-5 py-4 flex items-center justify-between gap-3 text-left hover:bg-white/[0.03] transition-colors cursor-pointer"
      >
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold text-white">{title}</span>
            {badge ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/[0.08] text-[var(--text-dim)]">
                {badge}
              </span>
            ) : null}
          </div>
          {subtitle ? <div className="text-[11px] text-[var(--text-faint)] mt-0.5">{subtitle}</div> : null}
        </div>
        <ChevronDown className={`w-4 h-4 text-[var(--text-dim)] shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open ? <div className="px-5 pb-5 pt-2 border-t border-[var(--stroke)] space-y-4">{children}</div> : null}
    </div>
  );
};

/* =========================================================================
 * 自动入库与刮削状态工作卡（放在「片库与清理」主视线内：一眼看进度，点开即用）
 * ========================================================================= */
const ScraperAutomationCard: React.FC<{
  inboxItems: TriageInboxItem[];
  refetchInbox: () => Promise<unknown>;
}> = ({ inboxItems, refetchInbox }) => {
  const { pushToast } = useApp();
  const [subPanel, setSubPanel] = useState<'none' | 'triage' | 'scrape' | 'slim'>(() =>
    inboxItems.length > 0 ? 'triage' : 'none',
  );
  const { data: pipeStatus, refetch: refetchPipe } = useQuery({
    queryKey: ['v1-ingest-pipeline-status'],
    queryFn: () => fetchIngestPipelineStatus(12),
    refetchInterval: 10000,
  });
  const { data: health, refetch: refetchHealth } = useQuery({
    queryKey: ['v1-scraper-health'],
    queryFn: fetchScraperSourcesHealth,
    enabled: subPanel === 'scrape',
  });
  const { data: clusterRes, refetch: refetchClusters } = useQuery({
    queryKey: ['v1-triage-clusters'],
    queryFn: fetchTriageClusters,
    enabled: subPanel === 'triage' && inboxItems.length > 0,
  });

  const [selectedTriageIds, setSelectedTriageIds] = useState<number[]>([]);
  const [triageBusy, setTriageBusy] = useState(false);
  const [fixDrafts, setFixDrafts] = useState<Record<number, string>>({});
  const [manualNum, setManualNum] = useState('');
  const [scrapeRes, setScrapeRes] = useState<string>('');
  const [scrapeBusy, setScrapeBusy] = useState(false);
  const [mirrorMsg, setMirrorMsg] = useState<string>('');
  const [mirrorBusy, setMirrorBusy] = useState(false);

  const counts = ((pipeStatus?.counts || pipeStatus?.summary || {}) as Record<string, number>);
  const queuedN = Number(counts.queued ?? counts.pending ?? 0);
  const runningN = Number(counts.running ?? 0);
  const doneN = Number(counts.done ?? counts.completed ?? 0);
  const failedN = Number(counts.failed ?? counts.error ?? 0);
  const recentJobs = Array.isArray(pipeStatus?.recent) ? (pipeStatus.recent as Array<Record<string, unknown>>) : [];
  const clusters = clusterRes?.clusters || [];
  const healthList = Object.entries((health?.health as Record<string, Record<string, unknown>>) || {});

  const visibleInbox = inboxItems.slice(0, 50);
  const allVisSelected = visibleInbox.length > 0 && visibleInbox.every((i) => selectedTriageIds.includes(i.id));

  const runBatchTriage = async (action: 'ignore' | 'non_standard' | 'retry' | 'purge_sidecars') => {
    if (action !== 'purge_sidecars' && selectedTriageIds.length === 0) {
      pushToast('请先勾选至少 1 条待确认记录', 'info');
      return;
    }
    setTriageBusy(true);
    try {
      const res = await batchTriageAction(selectedTriageIds, action);
      const affected = Number((res as { affected?: number; updated?: number; purged?: number }).affected ?? (res as { purged?: number }).purged ?? selectedTriageIds.length);
      pushToast(
        action === 'purge_sidecars'
          ? `已清理 ${affected} 条误扫花絮/非正片`
          : action === 'retry'
            ? `已重新提交 ${affected} 条刮削`
            : action === 'non_standard'
              ? `已将 ${affected} 条标为私藏非标影片`
              : `已忽略 ${affected} 条`,
        'accent',
      );
      setSelectedTriageIds([]);
      await Promise.all([refetchInbox(), refetchClusters(), refetchPipe()]);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '批量处理失败', 'danger');
    } finally {
      setTriageBusy(false);
    }
  };

  return (
    <section className="glass-card p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-sm font-bold text-white">
            <span className={`w-2 h-2 rounded-full ${runningN > 0 ? 'bg-[var(--ink)] animate-pulse' : 'bg-emerald-400'}`} />
            自动入库与刮削状态
            <span className="px-2 py-0.5 rounded-full text-[11px] bg-white/[0.06] text-[var(--text-dim)] font-normal tabular-nums">
              {runningN > 0 ? `进行中 ${runningN} · 排队 ${queuedN}` : queuedN > 0 ? `排队 ${queuedN}` : '后台待命'}
              {doneN > 0 ? ` · 已完成 ${doneN}` : ''}
              {failedN > 0 ? ` · 失败 ${failedN}` : ''}
            </span>
          </div>
          {recentJobs.length > 0 ? (
            <div className="text-[11px] text-[var(--text-faint)] truncate max-w-2xl">
              最近动态：{String(recentJobs[0].canonical_key || recentJobs[0].stage || '')}（{String(recentJobs[0].status || '')}）
            </div>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <GlassCapsule
            size="sm"
            active={subPanel === 'triage'}
            onClick={() => setSubPanel((v) => (v === 'triage' ? 'none' : 'triage'))}
          >
            <Inbox className="w-3.5 h-3.5 text-amber-300" />
            待确认收件箱 {inboxItems.length > 0 ? `(${inboxItems.length})` : ''}
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            active={subPanel === 'scrape'}
            onClick={() => setSubPanel((v) => (v === 'scrape' ? 'none' : 'scrape'))}
          >
            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 试刮与镜像测速
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            active={subPanel === 'slim'}
            onClick={() => setSubPanel((v) => (v === 'slim' ? 'none' : 'slim'))}
          >
            <HardDrive className="w-3.5 h-3.5" /> 图库瘦身
          </GlassCapsule>
          <GlassCapsule size="sm" onClick={() => { void refetchPipe(); void refetchInbox(); }}>
            <RefreshCw className="w-3.5 h-3.5" />
          </GlassCapsule>
        </div>
      </div>

      {/* 子面板 1：批量待确认收件箱（集群折叠 + 批量处理 + 清理花絮） */}
      {subPanel === 'triage' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          {inboxItems.length === 0 ? (
            <div className="py-4 text-center text-[var(--text-dim)]">
              当前没有待确认的文件，全部影片均已自动识别归档。
            </div>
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
                          setTriageBusy(true);
                          try {
                            await resolveTriageCluster({
                              cluster_type: c.cluster_type === 'prefix' ? 'prefix' : 'folder',
                              cluster_key: c.cluster_key,
                              action: 'ignore',
                              triage_ids: c.triage_ids,
                            });
                            pushToast(`已批量忽略「${c.cluster_key}」(${c.count} 条)`, 'accent');
                            await Promise.all([refetchInbox(), refetchClusters()]);
                          } finally {
                            setTriageBusy(false);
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

              <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-xl bg-white/[0.03] border border-[var(--stroke)]">
                <div className="flex flex-wrap items-center gap-2">
                  <label className="inline-flex items-center gap-1.5 cursor-pointer text-white">
                    <input
                      type="checkbox"
                      checked={allVisSelected}
                      onChange={() =>
                        setSelectedTriageIds(allVisSelected ? [] : visibleInbox.map((i) => i.id))
                      }
                      className="accent-[var(--accent)]"
                    />
                    全选本批 ({visibleInbox.length})
                  </label>
                  <GlassCapsule size="sm" disabled={triageBusy} onClick={() => void runBatchTriage('purge_sidecars')}>
                    清理误扫花絮
                  </GlassCapsule>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <GlassCapsule size="sm" disabled={triageBusy || selectedTriageIds.length === 0} onClick={() => void runBatchTriage('retry')}>
                    批量重刮 ({selectedTriageIds.length})
                  </GlassCapsule>
                  <GlassCapsule size="sm" disabled={triageBusy || selectedTriageIds.length === 0} onClick={() => void runBatchTriage('non_standard')}>
                    批量标为私藏
                  </GlassCapsule>
                  <GlassCapsule size="sm" disabled={triageBusy || selectedTriageIds.length === 0} onClick={() => void runBatchTriage('ignore')}>
                    批量忽略
                  </GlassCapsule>
                </div>
              </div>

              <div className="space-y-2 max-h-[360px] overflow-y-auto pr-1">
                {visibleInbox.map((it) => {
                  const checked = selectedTriageIds.includes(it.id);
                  return (
                    <div
                      key={it.id}
                      className="p-3 rounded-xl bg-black/30 border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2"
                    >
                      <label className="flex items-start gap-2.5 min-w-0 flex-1 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() =>
                            setSelectedTriageIds((prev) =>
                              prev.includes(it.id) ? prev.filter((x) => x !== it.id) : [...prev, it.id],
                            )
                          }
                          className="mt-1 accent-[var(--accent)] shrink-0"
                        />
                        <div className="min-w-0">
                          <div className="font-mono text-white truncate">{it.file_path}</div>
                          {it.fix_hint ? <div className="text-[11px] text-[var(--text-dim)] mt-0.5">{it.fix_hint}</div> : null}
                        </div>
                      </label>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <input
                          value={fixDrafts[it.id] ?? it.guessed_number ?? ''}
                          onChange={(e) => setFixDrafts((p) => ({ ...p, [it.id]: e.target.value }))}
                          placeholder="正确番号"
                          className="px-2.5 py-1 rounded-lg bg-white/[0.07] border border-[var(--stroke)] text-white w-32"
                        />
                        <PrimaryCta
                          size="sm"
                          onClick={async () => {
                            const num = (fixDrafts[it.id] ?? it.guessed_number ?? '').trim();
                            if (!num) return;
                            await fixTriageItem(it.id, num, true);
                            pushToast(`已纠正为 ${num} 并重刮`, 'accent');
                            await refetchInbox();
                          }}
                        >
                          纠偏
                        </PrimaryCta>
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </div>
      ) : null}

      {/* 子面板 2：单号试刮、镜像池一键测速切源、刮削源健康 */}
      {subPanel === 'scrape' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          <div className="flex flex-wrap gap-2">
            <input
              value={manualNum}
              onChange={(e) => setManualNum(e.target.value)}
              placeholder="输入番号试刮（如 MIDA-649，不写库）"
              className="flex-1 min-w-[200px] px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <PrimaryCta
              size="sm"
              disabled={!manualNum.trim() || scrapeBusy}
              onClick={async () => {
                setScrapeBusy(true);
                setScrapeRes('试刮中…');
                try {
                  const r = await runManualScrape({ number: manualNum.trim(), use_cache: true, persist: false });
                  const merged = (r.merged || r) as Record<string, unknown>;
                  const title = String(merged.title || '未命中标题');
                  const studio = String(merged.studio || '');
                  setScrapeRes(`命中：${title}${studio ? ` · ${studio}` : ''}`);
                } catch (e) {
                  setScrapeRes(e instanceof Error ? e.message : '试刮未命中');
                } finally {
                  setScrapeBusy(false);
                }
              }}
            >
              <Sparkles className="w-3.5 h-3.5" /> {scrapeBusy ? '试刮中…' : '立即试刮'}
            </PrimaryCta>
            <GlassCapsule
              size="sm"
              disabled={mirrorBusy}
              onClick={async () => {
                setMirrorBusy(true);
                setMirrorMsg('测速中…');
                try {
                  const r = await speedTestScraperMirrors('all', true);
                  const active = (r.active || {}) as Record<string, string>;
                  const summary = Object.entries(active).map(([k, v]) => `${k} → ${v}`).join(' · ');
                  setMirrorMsg(summary ? `已自动切换最快镜像：${summary}` : '镜像测速完成');
                  pushToast('镜像池测速与切源已完成', 'accent');
                } catch (e) {
                  setMirrorMsg(e instanceof Error ? e.message : '测速失败');
                } finally {
                  setMirrorBusy(false);
                }
              }}
            >
              {mirrorBusy ? '测速中…' : '⚡ 镜像池一键测速切源'}
            </GlassCapsule>
          </div>
          {scrapeRes ? <div className="text-[var(--ink)]">{scrapeRes}</div> : null}
          {mirrorMsg ? <div className="text-emerald-300">{mirrorMsg}</div> : null}
          {healthList.length > 0 ? (
            <div className="flex flex-wrap gap-2 pt-1">
              {healthList.map(([sid, st]) => {
                const stateStr = String(st.state || 'healthy');
                const ok = stateStr === 'healthy' || stateStr === 'closed' || stateStr === 'ok';
                return (
                  <div
                    key={sid}
                    className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center gap-2"
                  >
                    <span className={`w-1.5 h-1.5 rounded-full ${ok ? 'bg-emerald-400' : 'bg-amber-400'}`} />
                    <span className="text-white">{sid}</span>
                    <span className="text-[var(--text-faint)]">{ok ? '正常' : stateStr}</span>
                    {!ok ? (
                      <button
                        type="button"
                        onClick={async () => {
                          await resetScraperSource(sid);
                          pushToast(`已复位 ${sid}`, 'accent');
                          await refetchHealth();
                        }}
                        className="text-[var(--ink)] hover:underline cursor-pointer"
                      >
                        复位
                      </button>
                    ) : null}
                  </div>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 子面板 3：图库无损瘦身 */}
      {subPanel === 'slim' ? (
        <div className="pt-3 border-t border-[var(--stroke)]">
          <MediaSlimmerCard />
        </div>
      ) : null}
    </section>
  );
};

/* =========================================================================
 * 片库与清理（第一性原理重构）：
 * 1. 按大类归口添加文件夹
 * 2. 自动入库与刮削状态（进度条 + 批量待确认收件箱 + 试刮与镜像测速 + 图库瘦身）
 * 3. 智能洗版与安全回收站
 * 4. 底部折叠专家区：本地整理 / 自动化调度 / 桌面 SMB 路径映射 / 文件名清洗规则
 * ========================================================================= */
export const LibraryAndCleanupTab: React.FC<{ onOpenMigration?: () => void }> = ({ onOpenMigration }) => {
  const { pushToast } = useApp();
  const [showProtected, setShowProtected] = useState(false);
  const { data: libs = [], refetch: refetchLibs } = useQuery({ queryKey: ['v1-libs'], queryFn: fetchV1Libraries });
  const { data: redundant, refetch: refetchRed } = useQuery({
    queryKey: ['v1-quality-red', showProtected],
    queryFn: () => fetchQualityRedundant(showProtected),
  });
  const { data: bin, refetch: refetchBin } = useQuery({ queryKey: ['v1-recycle-bin'], queryFn: fetchRecycleBin });
  const { data: ledger = [], refetch: refetchLedger } = useQuery({ queryKey: ['v1-org-ledger'], queryFn: fetchOrganizerLedger });
  const { data: pipelineCfg, refetch: refetchPipeline } = useQuery({ queryKey: ['v1-ingest-pipeline-cfg'], queryFn: fetchIngestPipelineConfig });
  const { data: mappings = [], refetch: refetchMap } = useQuery({ queryKey: ['v1-path-maps'], queryFn: fetchPathMappings });
  const { data: affixes = [], refetch: refetchAffix } = useQuery({ queryKey: ['v1-affixes'], queryFn: fetchAffixRules });
  const { data: inbox, refetch: refetchInbox } = useQuery({ queryKey: ['v1-triage-inbox'], queryFn: () => fetchTriageInbox('open') });

  // 洗版批量筛选、分页与多选状态
  const [washTab, setWashTab] = useState<'all' | 'duplicate_same_tier' | 'quality_upgrade' | 'local_writable' | 'cloud_ro'>('all');
  const [washLibFilter, setWashLibFilter] = useState('');
  const [washQuery, setWashQuery] = useState('');
  const [washPage, setWashPage] = useState(1);
  const [selectedSourceIds, setSelectedSourceIds] = useState<number[]>([]);
  const [batchBusy, setBatchBusy] = useState(false);

  const [orgLib, setOrgLib] = useState('');
  const [orgBusy, setOrgBusy] = useState(false);
  const [orgPreview, setOrgPreview] = useState<{
    can_execute?: boolean;
    block_reasons?: string[];
    summary?: Record<string, number>;
    items?: Array<{ canonical_key?: string; from_path?: string; to_path?: string; action?: string }>;
    executed?: number;
  } | null>(null);

  const [mapName, setMapName] = useState('');
  const [mapSrc, setMapSrc] = useState('');
  const [mapDst, setMapDst] = useState('');
  const [mapSmb, setMapSmb] = useState('');
  const [newAffix, setNewAffix] = useState('');
  const [fixDrafts, setFixDrafts] = useState<Record<number, string>>({});

  useEffect(() => {
    if (!orgLib && libs.length > 0) setOrgLib(libs[0].library_key);
  }, [libs, orgLib]);

  const groups = useMemo(() => (Array.isArray(redundant?.groups) ? redundant.groups : []), [redundant]);
  const binItems = Array.isArray(bin?.items) ? bin.items : [];
  const inboxItems = Array.isArray(inbox?.items) ? inbox.items : [];

  const washLibOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const g of groups) {
      for (const r of g.redundant || []) {
        if (r.library_key) map.set(r.library_key, r.library_name || r.library_key);
      }
    }
    return Array.from(map.entries());
  }, [groups]);

  const filteredGroups = useMemo(() => {
    const qLow = washQuery.trim().toLowerCase();
    return groups.filter((g) => {
      if (washTab === 'duplicate_same_tier' && g.wash_reason !== 'duplicate_same_tier') return false;
      if (washTab === 'quality_upgrade' && g.wash_reason !== 'quality_upgrade') return false;
      if (washTab === 'local_writable' && !g.can_recycle_direct) return false;
      if (washTab === 'cloud_ro' && !g.has_readonly_or_cloud) return false;
      if (washLibFilter && !(g.redundant || []).some((r) => r.library_key === washLibFilter)) return false;
      if (qLow) {
        const hay = `${g.canonical_key} ${g.number || ''} ${g.title || ''} ${(g.redundant || []).map((r) => r.file_path).join(' ')}`.toLowerCase();
        if (!hay.includes(qLow)) return false;
      }
      return true;
    });
  }, [groups, washTab, washLibFilter, washQuery]);

  const WASH_PAGE_SIZE = 20;
  const totalWashPages = Math.max(1, Math.ceil(filteredGroups.length / WASH_PAGE_SIZE));
  const safeWashPage = Math.min(washPage, totalWashPages);
  const pageGroups = filteredGroups.slice((safeWashPage - 1) * WASH_PAGE_SIZE, safeWashPage * WASH_PAGE_SIZE);

  useEffect(() => {
    setWashPage(1);
  }, [washTab, washLibFilter, washQuery]);

  const selectedSet = useMemo(() => new Set(selectedSourceIds), [selectedSourceIds]);
  const sourceSizeById = useMemo(() => {
    const m = new Map<number, number>();
    for (const g of groups) {
      for (const r of g.redundant || []) m.set(r.source_id, Number(r.file_size || 0));
    }
    return m;
  }, [groups]);
  const selectedBytes = useMemo(
    () => selectedSourceIds.reduce((sum, id) => sum + (sourceSizeById.get(id) || 0), 0),
    [selectedSourceIds, sourceSizeById],
  );
  const toggleSourceId = (sid: number) =>
    setSelectedSourceIds((prev) => (prev.includes(sid) ? prev.filter((x) => x !== sid) : [...prev, sid]));
  const pageSourceIds = pageGroups.flatMap((g) => (g.redundant || []).map((r) => r.source_id));
  const allPageSelected = pageSourceIds.length > 0 && pageSourceIds.every((id) => selectedSet.has(id));
  const toggleSelectPage = () => {
    if (allPageSelected) {
      const pSet = new Set(pageSourceIds);
      setSelectedSourceIds((prev) => prev.filter((id) => !pSet.has(id)));
    } else {
      setSelectedSourceIds((prev) => Array.from(new Set([...prev, ...pageSourceIds])));
    }
  };
  const selectFilteredTop100 = () => {
    const ids = filteredGroups
      .flatMap((g) => (g.redundant || []).map((r) => r.source_id))
      .slice(0, 100);
    setSelectedSourceIds(ids);
  };
  const handleBatchRecycle = async () => {
    if (selectedSourceIds.length === 0 || batchBusy) return;
    if (
      !window.confirm(
        `确认将已勾选的 ${selectedSourceIds.length} 个旧版文件（约 ${formatBytes(selectedBytes)}）批量移入同卷安全回收站？\n网盘或只读目录会自动跳过保护，移入回收站的文件随时可还原。`,
      )
    ) {
      return;
    }
    setBatchBusy(true);
    try {
      const res = await recycleRedundantBatch(selectedSourceIds);
      const parts: string[] = [];
      if (res.recycled_count > 0) parts.push(`已移入回收站 ${res.recycled_count} 个（${res.freed_gb} GB）`);
      if (res.read_only_count > 0) parts.push(`${res.read_only_count} 个位于只读盘已跳过，可导出清单处理`);
      if (res.error_count > 0) parts.push(`${res.error_count} 个失败`);
      pushToast(parts.join(' · ') || '批量处理完成', res.recycled_count > 0 ? 'accent' : 'info');
      setSelectedSourceIds([]);
      await refetchRed();
      await refetchBin();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '批量移入失败', 'danger');
    } finally {
      setBatchBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. 按大类归口添加文件夹（4204baf 反转极简配置） */}
      <CategorySourceConfigPanel
        libs={libs}
        refetchLibs={refetchLibs}
        onOpenMigration={onOpenMigration}
      />

      {/* 2. 自动入库与刮削状态（进度一眼看清 + 批量待确认 + 试刮/测速 + 图库瘦身） */}
      <ScraperAutomationCard inboxItems={inboxItems} refetchInbox={refetchInbox} />

      {/* 3. 智能洗版与同卷安全回收站（分组筛选 + 批量多选 + 导出清单） */}
      <section className="glass-card p-6 space-y-4">
        <SectionHeader
          title="智能洗版清理"
          badge={groups.length > 0 ? `${groups.length} 组 · 可腾出 ${(redundant?.reclaimable_gb ?? 0).toFixed(2)} GB` : '片库清爽'}
          subtitle="移入回收站暂存在同硬盘随时可还原；确认无误后清空回收站才真正释放空间。"
          action={
            <div className="flex flex-wrap items-center gap-2">
              {groups.length > 0 ? (
                <a
                  href={buildQualityExportUrl({
                    sourceIds: selectedSourceIds.length > 0 ? selectedSourceIds : undefined,
                    libraryKey: washLibFilter || undefined,
                    washReason:
                      washTab === 'duplicate_same_tier' || washTab === 'quality_upgrade' ? washTab : undefined,
                  })}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs bg-white/[0.06] border border-[var(--stroke)] text-white hover:border-[var(--ink)] transition-colors"
                >
                  <Download className="w-3.5 h-3.5 text-[var(--ink)]" />
                  {selectedSourceIds.length > 0 ? `导出已选 (${selectedSourceIds.length})` : '导出待删清单'}
                </a>
              ) : null}
              <GlassCapsule size="sm" onClick={() => { void refetchRed(); void refetchBin(); }}>
                <RefreshCw className="w-3.5 h-3.5" /> 重新扫描
              </GlassCapsule>
            </div>
          }
        />

        {(redundant?.plugin_protected_count ?? 0) > 0 ? (
          <div className="px-4 py-2.5 rounded-xl bg-emerald-500/[0.08] border border-emerald-400/25 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 text-emerald-200">
              <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
              <span>
                已由备份归档插件自动豁免 <strong className="tabular-nums">{redundant?.plugin_protected_count}</strong> 组本地+网盘双备份或归档影片（可在「系统与安全 → 插件生态」调整规则）
              </span>
            </div>
            <GlassCapsule size="sm" active={showProtected} onClick={() => setShowProtected((v) => !v)}>
              {showProtected ? '隐藏已豁免项' : '查看已豁免项'}
            </GlassCapsule>
          </div>
        ) : null}

        {groups.length === 0 ? (
          <div className="p-5 rounded-2xl bg-emerald-500/[0.06] border border-emerald-400/20 flex items-center gap-3 text-xs text-emerald-200">
            <CheckCircle2 className="w-5 h-5 text-emerald-400 shrink-0" />
            <span>当前片库没有重复低配版本，无需洗版清理。</span>
          </div>
        ) : (
          <div className="space-y-3.5">
            {/* 分类筛选 + 目录 + 搜索 */}
            <div className="flex flex-wrap items-center gap-2 text-xs">
              {(
                [
                  ['all', `全部 (${groups.length})`],
                  ['duplicate_same_tier', `同级重复下载 (${redundant?.summary?.duplicate_same_tier_groups ?? groups.filter((g) => g.wash_reason === 'duplicate_same_tier').length})`],
                  ['quality_upgrade', `低配旧版可洗 (${redundant?.summary?.quality_upgrade_groups ?? groups.filter((g) => g.wash_reason === 'quality_upgrade').length})`],
                  ['local_writable', `本地可直清 (${redundant?.summary?.local_writable_groups ?? groups.filter((g) => g.can_recycle_direct).length})`],
                  ['cloud_ro', `网盘/只读 (${redundant?.summary?.cloud_or_readonly_groups ?? groups.filter((g) => g.has_readonly_or_cloud).length})`],
                ] as const
              ).map(([k, lbl]) => (
                <GlassCapsule key={k} size="sm" active={washTab === k} onClick={() => setWashTab(k)}>
                  {lbl}
                </GlassCapsule>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <div className="relative flex-1 min-w-[200px]">
                <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  value={washQuery}
                  onChange={(e) => setWashQuery(e.target.value)}
                  placeholder="搜番号、标题或文件名…"
                  className="w-full pl-8 pr-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
              </div>
              {washLibOptions.length > 1 ? (
                <select
                  value={washLibFilter}
                  onChange={(e) => setWashLibFilter(e.target.value)}
                  className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                >
                  <option value="" className="bg-[#161215]">全部目录</option>
                  {washLibOptions.map(([lk, lname]) => (
                    <option key={lk} value={lk} className="bg-[#161215]">
                      {lname}
                    </option>
                  ))}
                </select>
              ) : null}
            </div>

            {/* 批量勾选操作栏 */}
            <div className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-2.5">
                <label className="inline-flex items-center gap-1.5 text-white cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={allPageSelected}
                    onChange={toggleSelectPage}
                    className="accent-[var(--accent)]"
                  />
                  全选本页 ({pageSourceIds.length})
                </label>
                {filteredGroups.length > WASH_PAGE_SIZE ? (
                  <button
                    type="button"
                    onClick={selectFilteredTop100}
                    className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    勾选当前筛选前 100 项
                  </button>
                ) : null}
                {selectedSourceIds.length > 0 ? (
                  <button
                    type="button"
                    onClick={() => setSelectedSourceIds([])}
                    className="text-[11px] text-[var(--text-dim)] hover:text-white cursor-pointer"
                  >
                    清空已选
                  </button>
                ) : null}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {selectedSourceIds.length > 0 ? (
                  <span className="text-[11px] text-[var(--gold)] tabular-nums">
                    已选 {selectedSourceIds.length} 个 · {formatBytes(selectedBytes)}
                  </span>
                ) : (
                  <span className="text-[11px] text-[var(--text-faint)] tabular-nums">
                    筛选命中 {filteredGroups.length} 组
                  </span>
                )}
                <PrimaryCta
                  size="sm"
                  disabled={selectedSourceIds.length === 0 || batchBusy}
                  onClick={() => void handleBatchRecycle()}
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  {batchBusy ? '批量处理中…' : `批量移入回收站${selectedSourceIds.length > 0 ? ` (${selectedSourceIds.length})` : ''}`}
                </PrimaryCta>
              </div>
            </div>

            {pageGroups.length === 0 ? (
              <div className="py-6 text-center text-xs text-[var(--text-dim)]">当前筛选条件下暂无洗版项。</div>
            ) : (
              <div className="space-y-3">
                {pageGroups.map((g) => (
                  <div key={g.canonical_key} className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 min-w-0">
                        <span className="px-2.5 py-0.5 rounded-full font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums shrink-0">
                          {g.number || g.canonical_key}
                        </span>
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] shrink-0 ${
                            g.wash_reason === 'duplicate_same_tier'
                              ? 'bg-sky-500/20 text-sky-200'
                              : 'bg-amber-500/20 text-amber-200'
                          }`}
                        >
                          {g.wash_reason === 'duplicate_same_tier' ? '同级重复' : '画质升级'}
                        </span>
                        {g.protected_reason ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/20 text-emerald-200 shrink-0">
                            已豁免 · {g.protected_reason}
                          </span>
                        ) : g.is_cross_storage_backup ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/[0.08] text-[var(--text-dim)] shrink-0">
                            本地+网盘跨盘
                          </span>
                        ) : null}
                        <span className="text-sm font-semibold text-white truncate">{g.title}</span>
                      </div>
                      {g.reclaimable_bytes ? (
                        <span className="text-[11px] text-[var(--gold)] tabular-nums shrink-0">
                          可释放 {formatBytes(g.reclaimable_bytes)}
                        </span>
                      ) : null}
                    </div>

                    {/* 保留的最优版本 */}
                    {g.keep_best ? (
                      <div className="px-3.5 py-2.5 rounded-xl bg-emerald-500/[0.08] border border-emerald-400/25 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 min-w-0">
                          <span className="px-2 py-0.5 rounded-md text-[10px] font-bold bg-emerald-500/25 text-emerald-200">
                            保留最优
                          </span>
                          <MarkBadges marks={g.keep_best.marks} size="xs" />
                          {g.keep_best.quality_label ? (
                            <span className="text-[11px] text-emerald-100/90">{g.keep_best.quality_label}</span>
                          ) : null}
                          <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                            {formatBytes(g.keep_best.file_size)}
                          </span>
                        </div>
                        <span className="font-mono text-[11px] text-[var(--text-faint)] truncate max-w-md">
                          {g.keep_best.file_path}
                        </span>
                      </div>
                    ) : null}

                    {/* 可安全清理的冗余低配版本 */}
                    <div className="space-y-1.5">
                      {(g.redundant || []).map((cand) => {
                        const checked = selectedSet.has(cand.source_id);
                        return (
                          <div
                            key={cand.source_id}
                            className={`px-3.5 py-2.5 rounded-xl bg-black/30 border flex flex-wrap items-center justify-between gap-2 ${
                              checked ? 'border-[var(--accent)]' : 'border-[var(--stroke)]'
                            }`}
                          >
                            <label className="flex items-start gap-2.5 min-w-0 flex-1 cursor-pointer">
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => toggleSourceId(cand.source_id)}
                                className="mt-0.5 accent-[var(--accent)] shrink-0"
                              />
                              <div className="min-w-0 flex-1 space-y-0.5">
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="px-2 py-0.5 rounded-md text-[10px] font-semibold bg-amber-500/20 text-amber-200">
                                    可清理旧版
                                  </span>
                                  {cand.is_cloud_mount || cand.mount_read_only || cand.read_only ? (
                                    <span className="px-1.5 py-0.5 rounded-md text-[10px] bg-white/[0.08] text-[var(--text-dim)]">
                                      {cand.is_cloud_mount
                                        ? '网盘'
                                        : cand.mount_read_only
                                          ? '容器只读(:ro)'
                                          : '只读保护'}
                                    </span>
                                  ) : null}
                                  <MarkBadges marks={cand.marks} size="xs" />
                                  {cand.quality_label ? (
                                    <span className="text-[11px] text-[var(--text-dim)]">{cand.quality_label}</span>
                                  ) : null}
                                  <span className="text-[11px] text-[var(--text-faint)] tabular-nums">
                                    {formatBytes(cand.file_size)}
                                  </span>
                                </div>
                                <div className="font-mono text-[11px] text-white/75 truncate">{cand.file_path}</div>
                              </div>
                            </label>
                            <GlassCapsule
                              size="sm"
                              onClick={async () => {
                                if (!window.confirm(`确认将低配旧版移入同卷安全回收站？\n${cand.file_path}`)) return;
                                try {
                                  const res = await recycleRedundantSource(cand.source_id);
                                  if (res.read_only_blocked) {
                                    pushToast(
                                      String(res.reason_human || '该文件所在目录为只读，请勾选后点击「导出待删清单」处理'),
                                      'info',
                                    );
                                  } else {
                                    pushToast('已安全移入同卷回收站，可随时一键还原', 'accent');
                                  }
                                  await refetchRed();
                                  await refetchBin();
                                } catch (e) {
                                  pushToast(e instanceof Error ? e.message : '移入回收站失败（请检查该目录是否为只读挂载）', 'danger');
                                }
                              }}
                            >
                              <Trash2 className="w-3 h-3" /> 移入回收站
                            </GlassCapsule>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* 分页器 */}
            {totalWashPages > 1 ? (
              <div className="flex items-center justify-between pt-2 text-xs text-[var(--text-dim)]">
                <span className="tabular-nums">
                  第 {safeWashPage} / {totalWashPages} 页（共 {filteredGroups.length} 组）
                </span>
                <div className="flex items-center gap-1.5">
                  <GlassCapsule size="sm" disabled={safeWashPage <= 1} onClick={() => setWashPage((p) => Math.max(1, p - 1))}>
                    <ChevronLeft className="w-3.5 h-3.5" /> 上一页
                  </GlassCapsule>
                  <GlassCapsule size="sm" disabled={safeWashPage >= totalWashPages} onClick={() => setWashPage((p) => Math.min(totalWashPages, p + 1))}>
                    下一页 <ChevronRight className="w-3.5 h-3.5" />
                  </GlassCapsule>
                </div>
              </div>
            ) : null}
          </div>
        )}

        {/* 回收站管理（暂存中 -> 可还原，或彻底清空真释放空间） */}
        <div className="pt-4 border-t border-[var(--stroke)] space-y-2.5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-white font-semibold">
              回收站（{binItems.length} 个暂存文件
              {binItems.length > 0
                ? ` · 占 ${formatBytes(binItems.reduce((s, r) => s + Number(r.file_size || 0), 0))}`
                : ' · 暂无文件'}）
            </div>
            {binItems.length > 0 ? (
              <GlassCapsule
                size="sm"
                className="text-rose-300"
                onClick={async () => {
                  if (!window.confirm(`确认彻底删除回收站中的全部 ${binItems.length} 个文件以释放硬盘空间？此操作不可恢复。`)) return;
                  const r = await purgeRecycleBinV1();
                  pushToast(
                    r.read_only_blocked
                      ? '部分文件所在磁盘为只读挂载，请在宿主机手动清理'
                      : `已清空 ${r.purged} 个文件，释放 ${r.freed_gb} GB`,
                    r.read_only_blocked ? 'danger' : 'accent',
                  );
                  await refetchBin();
                }}
              >
                <Trash2 className="w-3 h-3" /> 清空回收站释放空间
              </GlassCapsule>
            ) : null}
          </div>
          {binItems.length === 0 ? (
            <div className="text-[11px] text-[var(--text-dim)]">
              移入回收站的旧版影片会显示在这里，你可以随时一键还原，或在确认无误后彻底删除释放空间。
            </div>
          ) : (
            binItems.map((r) => (
              <div key={String(r.id)} className="px-3.5 py-2 rounded-xl bg-white/[0.04] flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <div className="font-mono text-white/85 truncate">{String(r.original_path || r.recycle_path || '')}</div>
                  {Number(r.file_size || 0) > 0 ? (
                    <div className="text-[11px] text-[var(--text-faint)] tabular-nums">{formatBytes(Number(r.file_size))}</div>
                  ) : null}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      await restoreRecycledFile(Number(r.id));
                      pushToast('已原地还原文件', 'accent');
                      await refetchBin();
                      await refetchRed();
                    }}
                  >
                    <RotateCcw className="w-3 h-3" /> 还原
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    className="text-rose-300"
                    onClick={async () => {
                      if (!window.confirm('确认彻底删除该文件以释放空间？此操作不可恢复。')) return;
                      const res = await purgeRecycleBinV1(Number(r.id));
                      pushToast(
                        res.read_only_blocked ? '该目录为只读挂载，暂无法彻底删除' : '已彻底删除并释放空间',
                        res.read_only_blocked ? 'danger' : 'accent',
                      );
                      await refetchBin();
                    }}
                  >
                    <Trash2 className="w-3 h-3" /> 彻底删除
                  </GlassCapsule>
                </div>
              </div>
            ))
          )}
        </div>
      </section>

      {/* 3. 本地文件整理（默认保守折叠，先预览再执行，随时撤销） */}
      <AdvancedFold
        title="本地文件规范整理（可选 · 默认关闭保护原盘）"
        subtitle="按「演员/番号」目录规整命名；执行前强制干跑预览改动清单，执行后可整批一键撤销"
        badge={ledger.length > 0 ? `${ledger.length} 条可撤销记录` : '已保护关闭'}
      >
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            value={orgLib}
            onChange={(e) => setOrgLib(e.target.value)}
            className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          >
            {libs.map((l) => (
              <option key={l.library_key} value={l.library_key} className="bg-[#161215]">
                {l.name}
              </option>
            ))}
          </select>
          <GlassCapsule
            size="sm"
            disabled={!orgLib || orgBusy}
            onClick={async () => {
              setOrgBusy(true);
              try {
                const res = await previewOrganizer(orgLib, 30);
                setOrgPreview(res as typeof orgPreview);
                pushToast('已完成干跑预览（未改动任何文件）', 'accent');
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '干跑失败', 'danger');
              } finally {
                setOrgBusy(false);
              }
            }}
          >
            <FolderSync className="w-3.5 h-3.5" /> 第 1 步：干跑看改动清单
          </GlassCapsule>
          {orgPreview?.can_execute ? (
            <PrimaryCta
              size="sm"
              disabled={orgBusy}
              onClick={async () => {
                if (!window.confirm('确认按干跑清单执行本批整理？执行后可随时一键整批撤销。')) return;
                setOrgBusy(true);
                try {
                  const res = await executeOrganizer(orgLib, 30);
                  setOrgPreview(res as typeof orgPreview);
                  pushToast(`整理完成：处理 ${String(res.executed ?? 0)} 个文件`, 'accent');
                  await refetchLedger();
                } catch (e) {
                  pushToast(e instanceof Error ? e.message : '执行失败', 'danger');
                } finally {
                  setOrgBusy(false);
                }
              }}
            >
              <Wrench className="w-3.5 h-3.5" /> 第 2 步：确认执行整理
            </PrimaryCta>
          ) : null}
          {orgLib ? (
            <GlassCapsule
              size="sm"
              onClick={async () => {
                await saveOrganizerPolicy(orgLib, { enabled: true, preset: 'actor_number', mode: 'hardlink' });
                pushToast('已启用安全硬链整理策略（不破坏原盘保种）', 'accent');
              }}
            >
              启用安全硬链策略
            </GlassCapsule>
          ) : null}
        </div>

        {orgPreview ? (
          <div className="space-y-2.5 text-xs">
            {Array.isArray(orgPreview.block_reasons) && orgPreview.block_reasons.length > 0 ? (
              <div className="p-3 rounded-xl bg-amber-500/12 border border-amber-400/30 text-amber-200 space-y-1">
                <div className="font-semibold">当前暂不可直接写入（已自动拦截保护）：</div>
                {orgPreview.block_reasons.map((r, i) => (
                  <div key={i}>• {r}</div>
                ))}
              </div>
            ) : null}
            {Array.isArray(orgPreview.items) && orgPreview.items.length > 0 ? (
              <div className="space-y-1.5 max-h-56 overflow-y-auto">
                {orgPreview.items.slice(0, 15).map((it, idx) => (
                  <div key={idx} className="px-3 py-2 rounded-xl bg-black/30 flex flex-col gap-0.5">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-[var(--ink)]">{it.canonical_key || `#${idx + 1}`}</span>
                      <span className="text-[10px] text-[var(--text-faint)]">{it.action || 'plan'}</span>
                    </div>
                    <div className="font-mono text-[10px] text-[var(--text-dim)] truncate">{it.from_path} → {it.to_path}</div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="text-[var(--text-dim)]">本次预览暂无需要移动的文件。</div>
            )}
          </div>
        ) : null}

        {ledger.length > 0 ? (
          <div className="space-y-2 pt-2 border-t border-[var(--stroke)]">
            <div className="text-xs font-semibold text-white">历史整理批次（支持一键撤销）</div>
            {ledger.slice(0, 6).map((b, idx) => (
              <div key={String(b.batch_id || idx)} className="px-3.5 py-2 rounded-xl bg-white/[0.04] flex items-center justify-between text-xs">
                <span className="text-white/90">
                  批次 <span className="font-mono text-[var(--ink)]">{String(b.batch_id)}</span> · {String(b.status || 'done')}
                </span>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    await rollbackOrganizerBatch(String(b.batch_id));
                    pushToast('该批次已整批撤销还原', 'accent');
                    await refetchLedger();
                  }}
                >
                  <RotateCcw className="w-3 h-3" /> 一键撤销
                </GlassCapsule>
              </div>
            ))}
          </div>
        ) : null}
      </AdvancedFold>

      {/* 3.5 新片入库全自动四棒飞轮 */}
      <AdvancedFold
        title="新片入库全自动飞轮（四棒自动化）"
        subtitle="新片入库后自动串行执行「刮削 → 预热 → 找字幕 → AI 拆解」，各阶段可独立设立即、夜间或关闭"
        badge={pipelineCfg?.auto_scan_enabled ? '自动巡检中' : '按需触发'}
      >
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
            {([
              ['stage1_scrape', '第 1 棒 · 刮削元数据'],
              ['stage2_warmup', '第 2 棒 · 封面与缓存预热'],
              ['stage3_subtitle', '第 3 棒 · 自动找字幕'],
              ['stage4_ai', '第 4 棒 · AI 剧情拆解'],
            ] as Array<[keyof IngestPipelineConfig, string]>).map(([field, label]) => {
              const val = String(pipelineCfg?.[field] || 'off');
              return (
                <div key={field} className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] space-y-2">
                  <div className="font-semibold text-white">{label}</div>
                  <div className="flex gap-1">
                    {([
                      ['immediate', '立即'],
                      ['night_only', '夜间'],
                      ['off', '关闭'],
                    ] as const).map(([modeKey, modeLbl]) => (
                      <button
                        key={modeKey}
                        type="button"
                        onClick={async () => {
                          await updateIngestPipelineConfig({ [field]: modeKey });
                          pushToast(`${label}已切换为「${modeLbl}」`, 'accent');
                          await refetchPipeline();
                        }}
                        className={[
                          'flex-1 py-1 rounded-lg text-[11px] cursor-pointer transition-colors',
                          val === modeKey
                            ? 'bg-[var(--accent)] text-[var(--on-accent)] font-semibold'
                            : 'bg-white/[0.06] text-[var(--text-dim)] hover:text-white',
                        ].join(' ')}
                      >
                        {modeLbl}
                      </button>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
          <div className="flex items-center justify-between text-[11px] text-[var(--text-faint)]">
            <span>夜间静默窗口：{pipelineCfg?.night_start_hour ?? 2}:00 – {pipelineCfg?.night_end_hour ?? 7}:00</span>
            <GlassCapsule
              size="sm"
              active={Boolean(pipelineCfg?.auto_scan_enabled)}
              onClick={async () => {
                const next = !pipelineCfg?.auto_scan_enabled;
                await updateIngestPipelineConfig({ auto_scan_enabled: next });
                pushToast(next ? '已开启定时增量扫描' : '已暂停定时增量扫描', 'accent');
                await refetchPipeline();
              }}
            >
              {pipelineCfg?.auto_scan_enabled ? '定时扫描：已开启' : '定时扫描：已关闭'}
            </GlassCapsule>
          </div>
        </div>
      </AdvancedFold>

      {/* 4. 底部折叠专家区：桌面 SMB 映射 + 文件名清洗规则 */}
      <AdvancedFold
        title="高级：桌面 SMB 局域网直通与文件名清洗规则"
        subtitle="日常自动运行无需干预；仅在需要桌面直连 NAS 共享盘或微调文件名提取规则时展开"
        badge={`${mappings.length} 条映射`}
      >

        {/* 桌面 SMB 路径映射 */}
        <div className="space-y-2">
          <div className="text-xs font-semibold text-white">桌面端局域网 SMB 直通映射</div>
          {mappings.map((m) => (
            <div key={m.id} className="px-3 py-2 rounded-xl bg-white/[0.04] flex items-center justify-between text-xs">
              <span className="truncate text-white/90">
                <strong>{m.name}</strong>：{m.source_prefix} → {m.desktop_smb_prefix || m.target_prefix}
              </span>
              <button type="button" onClick={async () => { await deletePathMapping(m.id); await refetchMap(); }} className="text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer">
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          ))}
          <div className="grid grid-cols-1 md:grid-cols-4 gap-2 text-xs">
            <input value={mapName} onChange={(e) => setMapName(e.target.value)} placeholder="名称" className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            <input value={mapSrc} onChange={(e) => setMapSrc(e.target.value)} placeholder="容器路径 (/media)" className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            <input value={mapSmb} onChange={(e) => setMapSmb(e.target.value)} placeholder="本机盘符或 SMB (Z:\Media)" className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            <GlassCapsule
              size="sm"
              disabled={!mapName.trim() || !mapSrc.trim()}
              onClick={async () => {
                await createPathMapping({
                  name: mapName.trim(),
                  source_prefix: mapSrc.trim(),
                  target_prefix: mapDst.trim() || mapSrc.trim(),
                  desktop_smb_prefix: mapSmb.trim(),
                  priority: 100,
                });
                setMapName(''); setMapSrc(''); setMapDst(''); setMapSmb('');
                pushToast('SMB 路径映射已保存', 'accent');
                await refetchMap();
              }}
            >
              添加映射
            </GlassCapsule>
          </div>
        </div>

        {/* 文件名清洗前后缀规则 */}
        <div className="space-y-2 pt-2 border-t border-[var(--stroke)]">
          <div className="text-xs font-semibold text-white">文件名清洗规则 ({affixes.length})</div>
          <div className="flex gap-2 text-xs">
            <input value={newAffix} onChange={(e) => setNewAffix(e.target.value)} placeholder="剔除网站前缀/广告词（如 hhd800.com@）" className="flex-1 px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            <GlassCapsule size="sm" onClick={async () => { if (!newAffix.trim()) return; await createAffixRule(newAffix.trim()); setNewAffix(''); await refetchAffix(); }}>
              添加
            </GlassCapsule>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {affixes.map((a) => (
              <span key={a.id} className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/[0.06] text-[11px] text-white/90">
                {a.pattern}
                <button type="button" onClick={async () => { await deleteAffixRule(a.id); await refetchAffix(); }} className="text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer">×</button>
              </span>
            ))}
          </div>
        </div>
      </AdvancedFold>
    </div>
  );
};

/* =========================================================================
 * 系统高级折叠组件（四通道代理 + 刮削源健康测试），被「系统与安全」页签按需折叠调用
 * ========================================================================= */
export const NetworkAndScraperAdvanced: React.FC = () => {
  const { pushToast } = useApp();
  const { data: proxies, refetch: refetchProxies } = useQuery({ queryKey: ['v1-proxies'], queryFn: fetchProxies });
  const { data: health, refetch: refetchHealth } = useQuery({ queryKey: ['v1-scraper-health'], queryFn: fetchScraperSourcesHealth });
  const { data: lanCfg, refetch: refetchLanCfg } = useQuery({ queryKey: ['v1-lan-discovery-cfg'], queryFn: fetchLanDiscoveryConfig });

  const [lanName, setLanName] = useState('');
  const [lanAdvUrl, setLanAdvUrl] = useState('');
  const [lanWanUrl, setLanWanUrl] = useState('');
  const [lanShareWan, setLanShareWan] = useState(false);

  useEffect(() => {
    if (lanCfg) {
      setLanName(lanCfg.server_name || '');
      setLanAdvUrl(lanCfg.advertise_url || '');
      setLanWanUrl(lanCfg.wan_url || '');
      setLanShareWan(Boolean(lanCfg.share_wan_url));
    }
  }, [lanCfg]);

  const [scraperProxy, setScraperProxy] = useState('');
  const [aiProxy, setAiProxy] = useState('');
  const [bypassHosts, setBypassHosts] = useState('');
  const [proxyTestMsg, setProxyTestMsg] = useState('');
  const [manualNum, setManualNum] = useState('');
  const [scrapeMsg, setScrapeMsg] = useState('');

  useEffect(() => {
    if (proxies) {
      setScraperProxy(proxies.scraper_proxy || '');
      setAiProxy(proxies.ai_proxy || '');
      setBypassHosts((proxies.local_bypass_hosts || []).join(', '));
    }
  }, [proxies]);

  const healthList = Object.entries((health?.health as Record<string, Record<string, unknown>>) || {});

  return (
    <div className="space-y-5 text-xs">
      <div className="space-y-3">
        <div className="font-semibold text-white flex items-center gap-1.5">
          <Globe className="w-3.5 h-3.5 text-[var(--ink)]" /> 四通道网络代理分流（局域网默认直连）
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
          <input value={scraperProxy} onChange={(e) => setScraperProxy(e.target.value)} placeholder="刮削代理（http://127.0.0.1:7890）" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          <input value={aiProxy} onChange={(e) => setAiProxy(e.target.value)} placeholder="AI 模型代理（留空直连）" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          <input value={bypassHosts} onChange={(e) => setBypassHosts(e.target.value)} placeholder="局域网直连白名单" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PrimaryCta
            size="sm"
            onClick={async () => {
              await saveProxies({
                scraper_proxy: scraperProxy.trim(),
                ai_proxy: aiProxy.trim(),
                local_bypass_hosts: bypassHosts.split(',').map((s) => s.trim()).filter(Boolean),
              });
              pushToast('代理配置已保存', 'accent');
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
            测通刮削通道
          </GlassCapsule>
          {proxyTestMsg ? <span className="text-[var(--ink)]">{proxyTestMsg}</span> : null}
        </div>
      </div>

      <div className="pt-3 border-t border-[var(--stroke)] space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <span className="font-semibold text-white">局域网自动发现（Emby 级零配置嗅探）</span>
            <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
              UDP {lanCfg?.udp_port ?? 8781} 广播 + mDNS `_avera._tcp.local.` · 永久 ID：
              <span className="font-mono text-[var(--ink)]">{lanCfg?.server_id || '—'}</span>
            </div>
          </div>
          <GlassCapsule
            size="sm"
            active={lanCfg?.enabled !== false}
            onClick={async () => {
              const next = !(lanCfg?.enabled !== false);
              await updateLanDiscoveryConfig({ enabled: next });
              pushToast(next ? '已开启局域网自动发现（免重启生效）' : '已关闭局域网自动发现', 'accent');
              await refetchLanCfg();
            }}
          >
            {lanCfg?.enabled !== false ? '广播发现：开启中' : '广播发现：已关闭'}
          </GlassCapsule>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
          <input
            value={lanName}
            onChange={(e) => setLanName(e.target.value)}
            placeholder="服务器显示名（如：客厅 NAS）"
            className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          />
          <input
            value={lanAdvUrl}
            onChange={(e) => setLanAdvUrl(e.target.value)}
            placeholder="显式宣告 LAN 地址（Docker bridge 可填）"
            className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          />
          <input
            value={lanWanUrl}
            onChange={(e) => setLanWanUrl(e.target.value)}
            placeholder="可选共享公网地址（https://…）"
            className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="inline-flex items-center gap-2 text-[11px] text-[var(--text-dim)] cursor-pointer">
            <input
              type="checkbox"
              checked={lanShareWan}
              onChange={(e) => setLanShareWan(e.target.checked)}
              className="accent-[var(--accent)]"
            />
            允许发现回包附带公网地址（绝不覆写客户端已手填的 WAN）
          </label>
          <PrimaryCta
            size="sm"
            onClick={async () => {
              await updateLanDiscoveryConfig({
                server_name: lanName.trim() || undefined,
                advertise_url: lanAdvUrl.trim(),
                wan_url: lanWanUrl.trim(),
                share_wan_url: lanShareWan,
              });
              pushToast('局域网发现配置已热更新', 'accent');
              await refetchLanCfg();
            }}
          >
            保存发现配置
          </PrimaryCta>
        </div>
      </div>

      <div className="pt-3 border-t border-[var(--stroke)] space-y-3">
        <div className="flex items-center justify-between">
          <span className="font-semibold text-white flex items-center gap-1.5">
            <ShieldCheck className="w-3.5 h-3.5 text-[var(--ink)]" /> 刮削源健康与单号试刮
          </span>
          <GlassCapsule size="sm" onClick={() => void refetchHealth()}>刷新状态</GlassCapsule>
        </div>
        <div className="flex gap-2">
          <input value={manualNum} onChange={(e) => setManualNum(e.target.value)} placeholder="输入番号试刮（不写库）" className="flex-1 px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          <GlassCapsule
            size="sm"
            disabled={!manualNum.trim()}
            onClick={async () => {
              setScrapeMsg('试刮中…');
              try {
                const r = await runManualScrape({ number: manualNum.trim(), use_cache: true, persist: false });
                const title = String((r.merged as Record<string, unknown>)?.title || r.title || '完成');
                setScrapeMsg(`命中：${title}`);
              } catch (e) {
                setScrapeMsg(e instanceof Error ? e.message : '未命中');
              }
            }}
          >
            <Sparkles className="w-3 h-3" /> 试刮
          </GlassCapsule>
        </div>
        {scrapeMsg ? <div className="text-[var(--ink)]">{scrapeMsg}</div> : null}
        {healthList.length > 0 ? (
          <div className="flex flex-wrap gap-2">
            {healthList.map(([sid, st]) => (
              <div key={sid} className="px-3 py-1.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center gap-2">
                <span className="text-white">{sid}</span>
                <span className="text-[var(--text-faint)]">{String(st.state || 'ok')}</span>
                <button
                  type="button"
                  onClick={async () => {
                    await resetScraperSource(sid);
                    pushToast(`已复位 ${sid}`, 'accent');
                    await refetchHealth();
                  }}
                  className="text-[var(--ink)] hover:underline cursor-pointer"
                >
                  复位
                </button>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
};
