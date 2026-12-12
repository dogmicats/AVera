import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  ArrowRightLeft,
  CheckCircle2,
  ClipboardCopy,
  Cpu,
  Eye,
  EyeOff,
  HardDrive,
  Inbox,
  PauseCircle,
  Play,
  PlayCircle,
  Plus,
  RefreshCw,
  Server,
  ShieldCheck,
  Sparkles,
  Subtitles,
  Trash2,
  Users,
  Zap,
} from 'lucide-react';
import {
  activateLlmProfile,
  deleteLlmProfile,
  fetchCaretakerDigest,
  fetchIncidentDiagnostics,
  fetchLlmProfiles,
  fetchQualityRedundant,
  fetchTranslatePlan,
  fetchTriageInbox,
  fetchV1Libraries,
  fetchV1LlmConfig,
  fetchV1LlmModels,
  fetchV1LlmUsage,
  fixTriageItem,
  markTriageNonStandard,
  mergeCaretakerActors,
  resetV1LlmBreaker,
  runCaretakerJob,
  runTranslateBackfill,
  saveV1LlmConfig,
  testV1LlmConfig,
  testV1LlmProfile,
  toggleV1LlmPause,
  updateCaretakerJob,
  upsertLlmProfile,
  type V1LlmProfileItem,
} from '@/api/averaV1';
import {
  addSearchAlias,
  fetchSearchAliases,
  fetchSubtitleHealth,
  fetchVisionEngineStatus,
  startChaptersBackfill,
  toggleVisionEngine,
  triggerAutoSubtitle,
  triggerVisionBackfill,
} from '@/api/client';
import { useApp } from '@/state/appStore';
import { detectLlmPresetId, mergeLlmPresets } from '@/design/llmPresets';
import { AmbientBackdrop, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { MigrationWizardPanel } from '@/components/admin/MigrationAndCaretakerPanels';
import {
  AdvancedFold,
  LibraryAndCleanupTab,
  NetworkAndScraperAdvanced,
} from '@/components/admin/ScraperQualityOrganizerPanels';
import { BackupAndStoragePanel, LlmProfilePool, PluginsAndMcpPanel } from '@/components/admin/PluginsMcpBackupPanels';
import { UsersAndSessionsPanel } from '@/components/admin/UsersAndSessionsPanel';

type AdminTab = 'overview' | 'library' | 'ai' | 'system';

const TAB_ALIASES: Record<string, AdminTab> = {
  overview: 'overview',
  caretaker: 'overview',
  migration: 'system',
  library: 'library',
  libraries: 'library',
  quality: 'library',
  scraper: 'library',
  ai: 'ai',
  llm: 'ai',
  subtitles: 'ai',
  system: 'system',
  users: 'system',
  plugins: 'system',
  backup: 'system',
};

const WORKBENCH_TABS: Array<{ key: AdminTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { key: 'overview', label: '总览与待办', icon: Activity },
  { key: 'library', label: '片库与清理', icon: HardDrive },
  { key: 'ai', label: 'AI 与字幕', icon: Sparkles },
  { key: 'system', label: '系统与安全', icon: ShieldCheck },
];

export const AdminConsolePage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { capabilities, openConnectModal } = useApp();

  const resolveTab = (raw: string | null): AdminTab => (raw && TAB_ALIASES[raw]) || 'overview';
  const [tab, setTab] = useState<AdminTab>(() => resolveTab(searchParams.get('tab')));
  const [migrationDrawerOpen, setMigrationDrawerOpen] = useState(false);

  useEffect(() => {
    const next = resolveTab(searchParams.get('tab'));
    if (next !== tab) setTab(next);
  }, [searchParams, tab]);

  const switchTab = (next: AdminTab) => {
    setTab(next);
    setSearchParams({ tab: next });
  };

  if (capabilities && capabilities.role !== 'admin') {
    return (
      <div className="glass-card p-10 text-center space-y-3 my-8">
        <div className="text-lg font-bold text-white">管理工作台仅限管理员访问</div>
        <p className="text-xs text-[var(--text-dim)]">
          当前账号为普通观影权限；如需接入片库、洗版清理或配置扩展，请切换管理员账号。
        </p>
        <div className="pt-2">
          <PrimaryCta size="sm" onClick={openConnectModal}>切换管理员账号</PrimaryCta>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6 max-w-6xl mx-auto">
      <AmbientBackdrop />

      {/* 极简顶部标题区 */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">管理工作台</h1>
          <p className="text-xs text-[var(--text-faint)] mt-0.5">
            默认后台静默自治 · 只在需要你拍板时出现待办 · 专家配置默认折叠不打扰
          </p>
        </div>
        <div className="flex items-center gap-2">
          <GlassCapsule size="sm" onClick={() => setMigrationDrawerOpen(true)}>
            <ArrowRightLeft className="w-3.5 h-3.5 text-[var(--ink)]" /> 旧版 Amane 搬家
          </GlassCapsule>
          <GlassCapsule size="sm" onClick={openConnectModal}>
            <Server className="w-3.5 h-3.5" /> 连接设置
          </GlassCapsule>
          <GlassCapsule size="sm" onClick={() => navigate('/radar')}>
            订阅池 →
          </GlassCapsule>
        </div>
      </div>

      {/* 4 大心智主分区（彻底告别 9 个底层子系统大杂烩） */}
      <div className="flex flex-wrap items-center gap-1.5 p-1.5 rounded-full glass-bar edge-light-subtle edge-light w-fit">
        {WORKBENCH_TABS.map(({ key, label, icon: Icon }) => (
          <GlassCapsule key={key} size="sm" active={tab === key} onClick={() => switchTab(key)}>
            <Icon className="w-3.5 h-3.5" /> {label}
          </GlassCapsule>
        ))}
      </div>

      {tab === 'overview' ? (
        <OverviewTab
          onGoLibrary={() => switchTab('library')}
          onOpenMigration={() => setMigrationDrawerOpen(true)}
        />
      ) : null}
      {tab === 'library' ? (
        <LibraryAndCleanupTab onOpenMigration={() => setMigrationDrawerOpen(true)} />
      ) : null}
      {tab === 'ai' ? <AiAndSubtitlesTab /> : null}
      {tab === 'system' ? <SystemAndSecurityTab /> : null}

      {/* 旧版 Amane 三步迁移向导抽屉弹窗（需要时一键呼出，用完收起不占日常视野） */}
      {migrationDrawerOpen ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setMigrationDrawerOpen(false)}
        >
          <div
            className="w-full max-w-4xl max-h-[86vh] overflow-y-auto rounded-3xl glass-bar edge-light p-6 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div className="text-base font-bold text-white">旧版 Amane 无痛搬家向导</div>
              <GlassCapsule size="sm" onClick={() => setMigrationDrawerOpen(false)}>关闭</GlassCapsule>
            </div>
            <MigrationWizardPanel />
          </div>
        </div>
      ) : null}
    </div>
  );
};

/* =========================================================================
 * Tab 1: 总览与待办（一眼看健康 + 有待办才出现行动卡 + 简洁后台自治开关）
 * ========================================================================= */
const OverviewTab: React.FC<{ onGoLibrary: () => void; onOpenMigration: () => void }> = ({
  onGoLibrary,
  onOpenMigration,
}) => {
  const qc = useQueryClient();
  const { pushToast } = useApp();
  const [runningJob, setRunningJob] = useState('');
  const [diagModal, setDiagModal] = useState<{ title: string; json: string } | null>(null);
  const [fixDrafts, setFixDrafts] = useState<Record<number, string>>({});

  const { data: digest, refetch, isLoading } = useQuery({ queryKey: ['v1-caretaker-digest'], queryFn: fetchCaretakerDigest });
  const { data: inbox, refetch: refetchInbox } = useQuery({ queryKey: ['v1-triage-inbox'], queryFn: () => fetchTriageInbox('open') });
  const { data: redundant } = useQuery({ queryKey: ['v1-quality-red'], queryFn: () => fetchQualityRedundant(false) });
  const { data: libs = [] } = useQuery({ queryKey: ['v1-libs'], queryFn: fetchV1Libraries });

  const jobs = Array.isArray(digest?.jobs) ? digest.jobs : [];
  const incidents = Array.isArray(digest?.open_incidents) ? digest.open_incidents : [];
  const inboxItems = Array.isArray(inbox?.items) ? inbox.items : [];
  const dupGroups = redundant?.duplicate_groups ?? 0;
  const todoCount = incidents.length + inboxItems.length + (dupGroups > 0 ? 1 : 0);

  const handleRun = async (jobId: string, name: string) => {
    setRunningJob(jobId);
    try {
      const res = await runCaretakerJob(jobId);
      pushToast(`「${name}」已完成：${String(res.summary || '成功')}`, 'accent');
      await refetch();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : `执行失败`, 'danger');
    } finally {
      setRunningJob('');
    }
  };

  return (
    <div className="space-y-6">
      {/* 顶部健康战报卡 */}
      <div className="glass-card p-6 flex flex-wrap items-center justify-between gap-4 border-[var(--stroke-hi)]">
        <div className="space-y-1.5">
          <div className="inline-flex items-center gap-2 text-xs font-semibold text-[var(--ink)]">
            <span className={`w-2 h-2 rounded-full ${incidents.length > 0 ? 'bg-[var(--danger)]' : 'bg-emerald-400'}`} />
            片库自治管家
          </div>
          <div className="text-lg font-bold text-white">
            {isLoading ? '正在汇总片库健康状态…' : digest?.headline || '一切运转平稳，后台自动维护中'}
          </div>
          <div className="text-xs text-[var(--text-dim)]">
            {todoCount === 0
              ? '当前无待你拍板的事项，放心看片即可'
              : `有 ${todoCount} 类待办建议处理（下方一键直达）`}
          </div>
        </div>
        <GlassCapsule size="sm" onClick={() => void refetch()}>
          <RefreshCw className="w-3.5 h-3.5" /> 刷新状态
        </GlassCapsule>
      </div>

      {/* 首次空片库引导：直接推荐旧版 Amane 搬家 */}
      {libs.length === 0 ? (
        <div className="glass-card p-5 border-[rgba(var(--ink-rgb),0.4)] bg-[rgba(var(--accent-rgb),0.08)] flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="text-sm font-bold text-white">刚开始使用 AVera？</div>
            <div className="text-xs text-[var(--text-dim)]">
              可一键从旧版 Amane 无痛迁入全部片库、收藏、观看进度与字幕，或直接接入新的本地/网盘目录。
            </div>
          </div>
          <div className="flex gap-2">
            <PrimaryCta size="sm" onClick={onOpenMigration}>
              <ArrowRightLeft className="w-3.5 h-3.5" /> 三步搬家向导
            </PrimaryCta>
            <GlassCapsule size="sm" onClick={onGoLibrary}>接入新片库</GlassCapsule>
          </div>
        </div>
      ) : null}

      {/* 行动待办卡（洗版 / 异常纠偏 / 管家告警） */}
      {dupGroups > 0 ? (
        <div className="glass-card p-5 border-amber-400/30 flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="text-sm font-bold text-amber-200">
              发现 {dupGroups} 组同号重复低配版，预计可释放 {(redundant?.reclaimable_gb ?? 0).toFixed(2)} GB
            </div>
            <div className="text-xs text-[var(--text-dim)]">
              系统已自动比对清晰度、破解与中字，移入同卷回收站后随时可还原。
            </div>
          </div>
          <PrimaryCta size="sm" onClick={onGoLibrary}>
            前往洗版对比 <ArrowRight className="w-3.5 h-3.5" />
          </PrimaryCta>
        </div>
      ) : null}

      {inboxItems.length > 0 ? (
        <div className="glass-card p-6 space-y-3 border-amber-400/30">
          <SectionHeader
            title="待确认番号的文件"
            badge={`${inboxItems.length} 条`}
            subtitle="修正一次后系统自动记住规则，同类文件名以后不再打扰"
          />
          {inboxItems.slice(0, 5).map((it) => (
            <div key={it.id} className="p-3.5 rounded-2xl bg-black/30 border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="min-w-0 flex-1">
                <div className="font-mono text-white truncate">{it.file_path}</div>
                {it.fix_hint ? <div className="text-[11px] text-[var(--text-dim)] mt-0.5">{it.fix_hint}</div> : null}
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <input
                  value={fixDrafts[it.id] ?? it.guessed_number ?? ''}
                  onChange={(e) => setFixDrafts((p) => ({ ...p, [it.id]: e.target.value }))}
                  placeholder="正确番号"
                  className="px-3 py-1.5 rounded-xl bg-white/[0.07] border border-[var(--stroke)] text-white w-36"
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
                  <Inbox className="w-3 h-3" /> 纠偏
                </PrimaryCta>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    await markTriageNonStandard(it.id, it.file_path.split(/[\\/]/).pop() || '非标影片');
                    await refetchInbox();
                  }}
                >
                  非标
                </GlassCapsule>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {incidents.length > 0 ? (
        <div className="glass-card p-6 space-y-3 border-[rgba(255,90,90,0.35)]">
          <SectionHeader title="需要关注的异常" badge={`${incidents.length} 条`} />
          {incidents.map((inc) => (
            <div key={inc.id} className="p-4 rounded-2xl bg-[rgba(255,90,90,0.08)] border border-[rgba(255,90,90,0.28)] space-y-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-bold text-white flex items-center gap-2">
                  <AlertTriangle className="w-4 h-4 text-[var(--danger)]" /> {inc.title}
                </div>
                <div className="flex gap-1.5">
                  <GlassCapsule size="sm" onClick={() => void handleRun(inc.job_id, inc.title)}>立即重试</GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      const d = await fetchIncidentDiagnostics(inc.id);
                      setDiagModal({ title: inc.title, json: JSON.stringify(d, null, 2) });
                    }}
                  >
                    <ClipboardCopy className="w-3 h-3" /> 诊断交接
                  </GlassCapsule>
                </div>
              </div>
              <div className="text-[var(--text-dim)]">
                原因：{inc.reason || '任务超时'} · 建议：<span className="text-[var(--ink)]">{inc.fix_hint || '重试或检查网络'}</span>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {/* 7 项后台自治开关（极简清晰列表） */}
      <section className="glass-card p-6 space-y-3">
        <SectionHeader title="后台自动维护" subtitle="开启后在夜间闲时静默运行，也可随时点右侧手动触发一次" />
        <div className="divide-y divide-[var(--stroke)]">
          {jobs.map((j) => {
            const on = Boolean(j.enabled);
            return (
              <div key={j.job_id} className="py-3 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className={`w-2 h-2 rounded-full shrink-0 ${on ? 'bg-emerald-400' : 'bg-zinc-500'}`} />
                    <span className="text-sm font-semibold text-white">{j.name}</span>
                  </div>
                  <div className="text-xs text-[var(--text-faint)] mt-0.5 truncate">
                    {j.last_summary || '待首次运行'}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <GlassCapsule
                    size="sm"
                    active={on}
                    onClick={async () => {
                      await updateCaretakerJob(j.job_id, { enabled: !on });
                      pushToast(`「${j.name}」已${on ? '关闭' : '开启'}`, 'accent');
                      void qc.invalidateQueries({ queryKey: ['v1-caretaker-digest'] });
                    }}
                  >
                    {on ? '自动开' : '已暂停'}
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    disabled={runningJob === j.job_id}
                    onClick={() => void handleRun(j.job_id, j.name)}
                  >
                    <Play className="w-3 h-3 fill-current" /> {runningJob === j.job_id ? '运行中' : '运行'}
                  </GlassCapsule>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {diagModal ? (
        <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4" onClick={() => setDiagModal(null)}>
          <div className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-6 space-y-4" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between">
              <div className="text-sm font-bold text-white">脱敏诊断交接包 · {diagModal.title}</div>
              <GlassCapsule size="sm" onClick={() => { void navigator.clipboard?.writeText(diagModal.json); pushToast('已复制脱敏诊断包', 'accent'); }}>
                <ClipboardCopy className="w-3.5 h-3.5" /> 复制
              </GlassCapsule>
            </div>
            <pre className="p-4 rounded-xl bg-black/50 text-[11px] text-[var(--text-dim)] max-h-[50vh] overflow-auto">{diagModal.json}</pre>
          </div>
        </div>
      ) : null}
    </div>
  );
};

/* =========================================================================
 * Tab 2: AI 与字幕（大白话能力卡片 + 预算总览，模型配置与别名收进弹窗/折叠）
 * ========================================================================= */
const AiAndSubtitlesTab: React.FC = () => {
  const { pushToast } = useApp();
  const { data: cfgResp, refetch: refetchCfg } = useQuery({ queryKey: ['v1-llm-cfg'], queryFn: fetchV1LlmConfig });
  const { data: usage, refetch: refetchUsage } = useQuery({ queryKey: ['v1-llm-usage'], queryFn: fetchV1LlmUsage });
  const { data: profiles = [], refetch: refetchProfiles } = useQuery({ queryKey: ['v1-llm-profiles'], queryFn: fetchLlmProfiles });
  const { data: transPlan, refetch: refetchTrans } = useQuery({ queryKey: ['v1-trans-plan'], queryFn: fetchTranslatePlan });
  const { data: subHealth } = useQuery({ queryKey: ['sub-health'], queryFn: fetchSubtitleHealth });
  const { data: vision, refetch: refetchVision } = useQuery({ queryKey: ['vision-engine'], queryFn: fetchVisionEngineStatus });
  const { data: aliases = [], refetch: refetchAliases } = useQuery({ queryKey: ['search-aliases'], queryFn: fetchSearchAliases });

  const cfg = cfgResp?.config;
  const presets = useMemo(() => mergeLlmPresets(cfgResp?.presets), [cfgResp?.presets]);

  const [configOpen, setConfigOpen] = useState(false);
  const autoOpenedRef = useRef(false);
  const apiKeyInputRef = useRef<HTMLInputElement | null>(null);
  const [presetId, setPresetId] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [customModelMode, setCustomModelMode] = useState(false);
  const [apiKey, setApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [saving, setSaving] = useState(false);
  const [profName, setProfName] = useState('');
  const [supportsVision, setSupportsVision] = useState(false);
  const [editingProfileId, setEditingProfileId] = useState('');
  const [liveModels, setLiveModels] = useState<string[]>([]);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [testState, setTestState] = useState<{ ok: boolean | null; msg: string }>({ ok: null, msg: '' });
  const [aliasFrom, setAliasFrom] = useState('');
  const [aliasTo, setAliasTo] = useState('');

  useEffect(() => {
    if (!cfg) return;
    const nextUrl = String(cfg.base_url || '');
    const nextModel = String(cfg.model || '');
    const detected = detectLlmPresetId(nextUrl, presets);
    const matchedPreset = presets.find((p) => p.id === detected);
    setBaseUrl(nextUrl);
    setModel(nextModel);
    setPresetId(detected);
    setCustomModelMode(
      Boolean(
        nextModel &&
          matchedPreset &&
          matchedPreset.models.length > 0 &&
          !matchedPreset.models.includes(nextModel),
      ),
    );
    if (!autoOpenedRef.current) {
      autoOpenedRef.current = true;
      if (!nextUrl && !cfg.default_profile_id) {
        setConfigOpen(true);
      }
    }
  }, [cfg?.base_url, cfg?.model, presets]);

  const activePreset = useMemo(() => presets.find((p) => p.id === presetId) || null, [presets, presetId]);
  const hasSavedKey = Boolean(cfg?.has_api_key);
  const poolDefault = cfg?.profiles?.find((p) => p.id === cfg.default_profile_id);
  const savedKeyMasked = String(cfg?.api_key_masked || '');
  const isConfigured = Boolean((cfg?.base_url || '').trim() && (cfg?.model || '').trim());
  const savedPreset = useMemo(
    () => presets.find((p) => p.id === detectLlmPresetId(String(cfg?.base_url || ''), presets)) || null,
    [cfg?.base_url, presets],
  );
  const activeProfileName = useMemo(() => {
    const exactActive = profiles.find((p) => Boolean(p.active));
    if (exactActive?.name) return String(exactActive.name);
    const curUrl = String(cfg?.base_url || '').trim().replace(/\/+$/, '');
    const curModel = String(cfg?.model || '').trim();
    const matched = profiles.find(
      (p) =>
        String(p.base_url || '').trim().replace(/\/+$/, '') === curUrl &&
        String(p.model || '').trim() === curModel,
    );
    return matched?.name ? String(matched.name) : '';
  }, [profiles, cfg?.base_url, cfg?.model]);

  const handleActivateSavedProfile = async (name: string) => {
    if (!name) return;
    try {
      await activateLlmProfile(name);
      if (poolDefault) await saveV1LlmConfig({ default_profile_id: '' });
      setApiKey('');
      setShowKey(false);
      setTestState({ ok: null, msg: '' });
      pushToast(`已切换至方案「${name}」`, 'accent');
      await Promise.all([refetchCfg(), refetchProfiles()]);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '切换方案失败', 'danger');
    }
  };

  const handleSelectPreset = (nextId: string) => {
    setPresetId(nextId);
    setLiveModels([]);
    setTestState({ ok: null, msg: '' });
    if (!nextId) return;
    const chosen = presets.find((p) => p.id === nextId);
    if (!chosen) return;
    if (chosen.id !== 'custom') {
      setBaseUrl(chosen.baseUrl);
      setModel(chosen.defaultModel || chosen.models[0] || '');
      setCustomModelMode(false);
      if (chosen.requiresKey && !hasSavedKey) {
        window.requestAnimationFrame(() => apiKeyInputRef.current?.focus());
      }
    } else {
      setCustomModelMode(true);
    }
  };

  const lightPool = (usage?.today_light_pool || {}) as Record<string, number>;
  const backPool = (usage?.today_backfill_pool || {}) as Record<string, number>;
  const paused = Boolean(usage?.paused);
  const useModelSelect = Boolean(activePreset && activePreset.models.length > 0 && !customModelMode);

  return (
    <div className="space-y-6">
      {/* 顶部 AI 模型状态与今日费用总览 */}
      <div className="glass-card p-6 flex flex-wrap items-center justify-between gap-4 border-[var(--stroke-hi)]">
        <div className="space-y-1">
          <div className="text-xs text-[var(--ink)] font-semibold flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5">
              <Cpu className="w-3.5 h-3.5" />
              当前模型：
              {poolDefault ? `${poolDefault.name} · ${poolDefault.model}` : isConfigured
                ? `${savedPreset && savedPreset.id !== 'custom' ? `${savedPreset.shortName} · ` : ''}${String(cfg?.model || model)}`
                : '未配置（下方选服务商并填入 Key 即可开启）'}
            </span>
            {poolDefault ? (
              <span className="text-[var(--text-dim)]">{poolDefault.has_api_key ? '已存密钥' : '使用方案池默认模型'}</span>
            ) : isConfigured && hasSavedKey ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-400/30">
                已存密钥 {savedKeyMasked || '已保护'}
              </span>
            ) : isConfigured && savedPreset && !savedPreset.requiresKey ? (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-400/30">
                本地免 Key
              </span>
            ) : null}
          </div>
          <div className="text-sm text-white">
            今日开销 <strong className="tabular-nums">¥{((lightPool.cost ?? 0) + (backPool.cost ?? 0)).toFixed(4)}</strong>
            <span className="text-xs text-[var(--text-dim)] ml-2">
              （搜索交互 {(lightPool.tokens ?? 0).toLocaleString()} tok · 后台回填 {(backPool.tokens ?? 0).toLocaleString()} tok）
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {(() => {
            const poolList = cfg?.profiles ?? [];
            if (poolList.length > 0) {
              const activePoolId =
                cfg?.default_profile_id ||
                poolList.find(
                  (p) =>
                    p.base_url.trim().replace(/\/+$/, '') === String(cfg?.base_url || '').trim().replace(/\/+$/, '') &&
                    p.model.trim() === String(cfg?.model || '').trim(),
                )?.id ||
                '';
              return (
                <label className="inline-flex items-center gap-1.5 h-8 pl-3 pr-2 rounded-full bg-white/[0.08] border border-[var(--stroke-hi)] text-xs text-[var(--text-dim)]">
                  <span className="shrink-0">默认模型</span>
                  <select
                    aria-label="切换默认 AI 模型"
                    value={activePoolId}
                    onChange={async (e) => {
                      const nextId = e.target.value;
                      if (!nextId) return;
                      const chosen = poolList.find((p) => p.id === nextId);
                      try {
                        await saveV1LlmConfig({ default_profile_id: nextId });
                        pushToast(
                          `已切换默认模型为「${chosen ? chosen.name || chosen.model : nextId}」`,
                          'accent',
                        );
                        await refetchCfg();
                      } catch (err) {
                        pushToast(err instanceof Error ? err.message : '切换默认模型失败', 'danger');
                      }
                    }}
                    className="bg-transparent text-white font-medium focus:outline-none cursor-pointer max-w-[210px]"
                  >
                    {!activePoolId ? (
                      <option value="" className="bg-[#161215] text-[var(--text-dim)]">
                        选择默认模型…
                      </option>
                    ) : null}
                    {poolList.map((p) => {
                      const lbl = p.name && p.name.includes(p.model) ? p.name : `${p.name || p.model} · ${p.model}`;
                      return (
                        <option key={p.id} value={p.id} className="bg-[#161215] text-white">
                          {lbl}
                        </option>
                      );
                    })}
                  </select>
                </label>
              );
            }
            if (profiles.length > 0) {
              return (
                <select
                  aria-label="快捷切换已保存的 AI 方案"
                  value={activeProfileName}
                  onChange={(e) => {
                    if (e.target.value) void handleActivateSavedProfile(e.target.value);
                  }}
                  className="h-8 px-3 rounded-full bg-white/[0.08] border border-[var(--stroke-hi)] text-xs text-white focus:outline-none focus:border-[var(--accent)] cursor-pointer max-w-[240px]"
                >
                  {!activeProfileName ? (
                    <option value="" className="bg-[var(--card)] text-[var(--text-dim)]">
                      切换已保存方案 ({profiles.length})…
                    </option>
                  ) : null}
                  {profiles.map((p, i) => {
                    const name = String(p.name || `方案-${i}`);
                    const masked = p.api_key_masked ? ` · ${String(p.api_key_masked)}` : p.has_api_key ? ' · 已存Key' : '';
                    return (
                      <option key={name} value={name} className="bg-[#161215] text-white">
                        {name}
                        {masked}
                      </option>
                    );
                  })}
                </select>
              );
            }
            return null;
          })()}
          <GlassCapsule
            size="sm"
            active={paused}
            onClick={async () => {
              await toggleV1LlmPause(!paused);
              pushToast(paused ? '已恢复 AI 能力' : '已暂停 AI 调用', 'accent');
              await refetchUsage();
            }}
          >
            {paused ? <PlayCircle className="w-3.5 h-3.5" /> : <PauseCircle className="w-3.5 h-3.5" />}
            {paused ? '已暂停' : '运行中'}
          </GlassCapsule>
          <PrimaryCta size="sm" onClick={() => setConfigOpen((v) => !v)}>
            {configOpen ? '收起模型设置' : '配置 / 切换模型'}
          </PrimaryCta>
        </div>
      </div>

      {/* 按需展开的唯一模型配置表单 */}
      {configOpen ? (
        <div className="glass-card p-6 space-y-5 text-xs border-[var(--stroke-hi)]">

          {/* 第 1 步 + 第 2 步：选服务商自动填默认项，只需填写 API Key */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label htmlFor="llm-provider-preset" className="flex items-center justify-between text-[var(--text-dim)] mb-1.5">
                <span className="font-medium text-white/90">1. 选择 AI 服务商（自动填入默认地址与模型）</span>
              </label>
              <select
                id="llm-provider-preset"
                value={presetId}
                onChange={(e) => handleSelectPreset(e.target.value)}
                className="w-full px-3 py-2.5 rounded-xl bg-white/[0.06] border border-[var(--stroke-hi)] text-white focus:outline-none focus:border-[var(--accent)] cursor-pointer"
              >
                <option value="" className="bg-[#161215] text-white/70">
                  请选择常用 AI 服务商（DeepSeek / 硅基流动 / 通义千问 / Gemini / Ollama…）
                </option>
                {presets.map((p) => (
                  <option key={p.id} value={p.id} className="bg-[#161215] text-white">
                    {p.name}
                  </option>
                ))}
              </select>
              {activePreset?.keyHint ? (
                <div className="mt-1.5 text-[11px] text-[var(--text-dim)]">{activePreset.keyHint}</div>
              ) : null}
            </div>

            <div>
              <label htmlFor="llm-api-key" className="flex items-center justify-between text-[var(--text-dim)] mb-1.5">
                <span className="font-medium text-white/90">2. API Key（只写不回显）</span>
                {hasSavedKey ? (
                  <span className="text-[10px] text-emerald-300">已存密钥 {savedKeyMasked} · 留空保持不变</span>
                ) : activePreset && !activePreset.requiresKey ? (
                  <span className="text-[10px] text-emerald-300">本地服务可留空</span>
                ) : activePreset ? (
                  <span className="text-[10px] text-[var(--ink)]">只需填写此项即可保存</span>
                ) : null}
              </label>
              <div className="relative">
                <input
                  id="llm-api-key"
                  ref={apiKeyInputRef}
                  type={showKey ? 'text' : 'password'}
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={
                    hasSavedKey
                      ? '已存密钥，留空保持不变；输入新 Key 将覆盖'
                      : activePreset?.keyPlaceholder || '选择左侧服务商后在此粘贴 API Key'
                  }
                  className={`w-full pl-3 pr-9 py-2.5 rounded-xl bg-white/[0.06] border text-white focus:outline-none focus:border-[var(--accent)] ${
                    activePreset?.requiresKey && !hasSavedKey && !apiKey.trim()
                      ? 'border-[var(--accent)]/60'
                      : 'border-[var(--stroke)]'
                  }`}
                />
                <button
                  type="button"
                  onClick={() => setShowKey((v) => !v)}
                  aria-label={showKey ? '隐藏 API Key' : '显示 API Key'}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-dim)] hover:text-white cursor-pointer"
                >
                  {showKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>
          </div>

          {/* 自动填入的默认项（模型与接口地址，可按需微调） */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-3 border-t border-white/[0.06]">
            <div>
              <div className="flex items-center justify-between text-[var(--text-dim)] mb-1.5 gap-2">
                <label htmlFor="llm-model-field">
                  模型名{liveModels.length > 0 ? `（已拉取 ${liveModels.length} 个实时模型）` : activePreset && activePreset.id !== 'custom' ? '（已预选）' : ''}
                </label>
                <div className="flex items-center gap-2.5">
                  <button
                    type="button"
                    disabled={fetchingModels || !baseUrl.trim()}
                    onClick={async () => {
                      setFetchingModels(true);
                      try {
                        const r = await fetchV1LlmModels({
                          profile_id: editingProfileId || undefined,
                          draft: {
                            base_url: baseUrl.trim(),
                            ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                          },
                        });
                        if (r.ok && r.models.length > 0) {
                          setLiveModels(r.models);
                          setCustomModelMode(false);
                          if (!r.models.includes(model)) {
                            setModel(r.models[0]);
                          }
                          pushToast(`已从接口拉取 ${r.models.length} 个最新可用模型`, 'accent');
                        } else {
                          pushToast(r.error || '未能拉取模型列表，请检查接口地址与 API Key', 'danger');
                        }
                      } catch {
                        pushToast('拉取模型列表失败，请检查网络或代理', 'danger');
                      } finally {
                        setFetchingModels(false);
                      }
                    }}
                    className="text-[11px] text-emerald-300 hover:underline cursor-pointer disabled:opacity-50"
                  >
                    {fetchingModels ? '拉取中…' : '拉取最新模型'}
                  </button>
                  {(liveModels.length > 0 || (activePreset && activePreset.models.length > 0)) ? (
                    <button
                      type="button"
                      onClick={() => {
                        const poolModels = liveModels.length > 0 ? liveModels : activePreset?.models || [];
                        if (customModelMode) {
                          setCustomModelMode(false);
                          if (poolModels.length > 0 && !poolModels.includes(model)) {
                            setModel(poolModels[0]);
                          }
                        } else {
                          setCustomModelMode(true);
                        }
                      }}
                      className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      {customModelMode ? '切回下拉列表' : '手动输入'}
                    </button>
                  ) : null}
                </div>
              </div>
              {(() => {
                const dropdownModels = liveModels.length > 0 ? liveModels : activePreset?.models || [];
                const showSelect = dropdownModels.length > 0 && !customModelMode;
                if (showSelect) {
                  return (
                    <select
                      id="llm-model-field"
                      value={dropdownModels.includes(model) ? model : dropdownModels[0]}
                      onChange={(e) => {
                        if (e.target.value === '__custom__') {
                          setCustomModelMode(true);
                          return;
                        }
                        setModel(e.target.value);
                      }}
                      className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--accent)] cursor-pointer"
                    >
                      {dropdownModels.map((m) => (
                        <option key={m} value={m} className="bg-[#161215] text-white">
                          {m}
                          {liveModels.length === 0 && m === activePreset?.defaultModel ? '（推荐）' : ''}
                        </option>
                      ))}
                      <option value="__custom__" className="bg-[#161215] text-white/75">
                        自定义其他模型名…
                      </option>
                    </select>
                  );
                }
                return (
                  <input
                    id="llm-model-field"
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    placeholder="例如 gemini-flash-latest / deepseek-chat / gpt-4o-mini"
                    className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white focus:outline-none focus:border-[var(--accent)]"
                  />
                );
              })()}
            </div>

            <div>
              <div className="flex items-center justify-between text-[var(--text-dim)] mb-1.5">
                <label htmlFor="llm-base-url">接口地址（OpenAI 兼容）</label>
                {activePreset && activePreset.id !== 'custom' && baseUrl === activePreset.baseUrl ? (
                  <span className="text-[10px] text-emerald-300">已自动填入默认值</span>
                ) : null}
              </div>
              <input
                id="llm-base-url"
                value={baseUrl}
                onChange={(e) => {
                  const val = e.target.value;
                  setBaseUrl(val);
                  setPresetId(detectLlmPresetId(val, presets));
                }}
                placeholder="https://api.deepseek.com/v1"
                className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white/90 focus:outline-none focus:border-[var(--accent)]"
              />
            </div>
          </div>

          {/* 编辑方案提示条 */}
          {editingProfileId ? (
            <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--accent)]/40 text-xs">
              <span className="text-white">
                正在编辑方案池模型：<strong className="text-[var(--ink)]">{profName || model}</strong>（修改后点「更新该方案」或「设为默认并保存」）
              </span>
              <button
                type="button"
                onClick={() => {
                  setEditingProfileId('');
                  setProfName('');
                  setApiKey('');
                  setSupportsVision(false);
                  setTestState({ ok: null, msg: '' });
                }}
                className="text-[var(--ink)] hover:underline cursor-pointer"
              >
                取消编辑
              </button>
            </div>
          ) : null}

          <div className="flex flex-wrap items-center gap-2">
            <input
              value={profName}
              onChange={(e) => setProfName(e.target.value)}
              placeholder={`方案名称（可选，留空自动命名为「${activePreset && activePreset.id !== 'custom' ? `${activePreset.shortName} · ${model || activePreset.defaultModel}` : model || '自定义方案'}」）`}
              className="flex-1 min-w-[200px] px-3 py-2 rounded-xl bg-white/[0.05] border border-[var(--stroke)] text-white placeholder:text-[var(--text-faint)]"
            />
            <label className="inline-flex items-center gap-1.5 text-[var(--text-dim)] px-2 py-1 select-none cursor-pointer">
              <input
                type="checkbox"
                checked={supportsVision}
                onChange={(e) => setSupportsVision(e.target.checked)}
                className="accent-[var(--accent)]"
              />
              支持视觉看图
            </label>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {(() => {
              const buildPoolEntry = (cleanUrl: string, cleanModel: string) => {
                const pool = cfg?.profiles ?? [];
                const existing = editingProfileId
                  ? pool.find((p) => p.id === editingProfileId)
                  : pool.find(
                      (p) =>
                        p.base_url.trim().replace(/\/+$/, '') === cleanUrl.replace(/\/+$/, '') &&
                        p.model.trim() === cleanModel,
                    );
                const autoName =
                  profName.trim() ||
                  existing?.name ||
                  (activePreset && activePreset.id !== 'custom' ? `${activePreset.shortName} · ${cleanModel}` : cleanModel);
                const id = existing?.id || `model-${crypto.getRandomValues(new Uint32Array(2)).join('-')}`;
                const entry: Record<string, unknown> = {
                  id,
                  name: autoName,
                  base_url: cleanUrl,
                  model: cleanModel,
                  supports_vision: supportsVision,
                  ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                };
                if (activePreset && activePreset.id !== 'custom') {
                  if (activePreset.priceInPerM !== undefined) entry.price_in_per_m = activePreset.priceInPerM;
                  if (activePreset.priceOutPerM !== undefined) entry.price_out_per_m = activePreset.priceOutPerM;
                  if (activePreset.disableThinking !== undefined) entry.disable_thinking = activePreset.disableThinking;
                }
                const nextPool = pool.map((p) => ({
                  id: p.id,
                  name: p.name,
                  base_url: p.base_url,
                  model: p.model,
                  temperature: p.temperature,
                  disable_thinking: p.disable_thinking,
                  price_in_per_m: p.price_in_per_m,
                  price_out_per_m: p.price_out_per_m,
                  supports_vision: Boolean(p.supports_vision),
                }));
                const idx = existing ? pool.indexOf(existing) : -1;
                if (idx >= 0) nextPool[idx] = { ...nextPool[idx], ...entry } as (typeof nextPool)[number];
                else nextPool.push(entry as (typeof nextPool)[number]);
                return { id, autoName, nextPool };
              };
              return (
                <>
                  <PrimaryCta
                    size="sm"
                    disabled={saving}
                    onClick={async () => {
                      const cleanUrl = baseUrl.trim();
                      const cleanModel = model.trim();
                      if (!cleanUrl || !cleanModel) {
                        pushToast('请先选择 AI 服务商并确认模型名与接口地址', 'danger');
                        return;
                      }
                      setSaving(true);
                      try {
                        const { id, autoName, nextPool } = buildPoolEntry(cleanUrl, cleanModel);
                        const payload: Record<string, unknown> = {
                          base_url: cleanUrl,
                          model: cleanModel,
                          ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                          profiles: nextPool,
                          default_profile_id: id,
                        };
                        if (activePreset && activePreset.id !== 'custom') {
                          if (activePreset.priceInPerM !== undefined) payload.price_in_per_m = activePreset.priceInPerM;
                          if (activePreset.priceOutPerM !== undefined) payload.price_out_per_m = activePreset.priceOutPerM;
                          if (activePreset.disableThinking !== undefined) payload.disable_thinking = activePreset.disableThinking;
                        }
                        await saveV1LlmConfig(payload);
                        await upsertLlmProfile({
                          base_url: cleanUrl,
                          model: cleanModel,
                          ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                          name: autoName,
                          activate: false,
                        }).catch(() => {});
                        setApiKey('');
                        setProfName('');
                        setEditingProfileId('');
                        setSupportsVision(false);
                        setShowKey(false);
                        pushToast(`已保存为默认模型并加入方案池「${autoName}」`, 'accent');
                        await Promise.all([refetchCfg(), refetchProfiles()]);
                      } catch (e) {
                        pushToast(e instanceof Error ? e.message : '保存失败，请检查配置', 'danger');
                      } finally {
                        setSaving(false);
                      }
                    }}
                  >
                    {saving ? '保存中…' : '保存为默认模型'}
                  </PrimaryCta>
                  <GlassCapsule
                    size="sm"
                    disabled={saving}
                    onClick={async () => {
                      const cleanUrl = baseUrl.trim();
                      const cleanModel = model.trim();
                      if (!cleanUrl || !cleanModel) {
                        pushToast('请先选择 AI 服务商并确认模型名与接口地址', 'danger');
                        return;
                      }
                      setSaving(true);
                      try {
                        const { autoName, nextPool } = buildPoolEntry(cleanUrl, cleanModel);
                        await saveV1LlmConfig({ profiles: nextPool });
                        setApiKey('');
                        setProfName('');
                        setEditingProfileId('');
                        setSupportsVision(false);
                        setShowKey(false);
                        pushToast(editingProfileId ? `已更新方案「${autoName}」` : `已加入方案池「${autoName}」（不影响当前默认）`, 'accent');
                        await refetchCfg();
                      } catch (e) {
                        pushToast(e instanceof Error ? e.message : '保存方案失败', 'danger');
                      } finally {
                        setSaving(false);
                      }
                    }}
                  >
                    {editingProfileId ? '更新该方案' : '仅加入方案池'}
                  </GlassCapsule>
                </>
              );
            })()}
            <GlassCapsule
              size="sm"
              onClick={async () => {
                const cleanUrl = baseUrl.trim();
                const cleanModel = model.trim();
                if (!cleanUrl) {
                  setTestState({ ok: false, msg: '请先选择服务商或填写接口地址' });
                  return;
                }
                setTestState({ ok: null, msg: '测通中…' });
                try {
                  const r = editingProfileId || apiKey.trim() || cleanUrl !== String(cfg?.base_url || '').trim()
                    ? await testV1LlmProfile({
                        profile_id: editingProfileId || undefined,
                        draft: {
                          base_url: cleanUrl,
                          model: cleanModel,
                          ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                        },
                      })
                    : await testV1LlmConfig({
                        base_url: cleanUrl,
                        model: cleanModel,
                        ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                      });
                  let fetched = Array.isArray((r as { available_models?: unknown }).available_models)
                    ? ((r as { available_models?: string[] }).available_models ?? [])
                    : [];
                  if (r.ok && fetched.length === 0) {
                    try {
                      const ml = await fetchV1LlmModels({
                        profile_id: editingProfileId || undefined,
                        draft: { base_url: cleanUrl, ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}) },
                      });
                      if (ml.ok && ml.models.length > 0) fetched = ml.models;
                    } catch {
                      // non-fatal
                    }
                  }
                  if (fetched.length > 0) {
                    setLiveModels(fetched);
                    if (!r.ok && !fetched.includes(cleanModel)) {
                      setCustomModelMode(false);
                      setModel(fetched[0]);
                    }
                  }
                  setTestState(
                    r.ok
                      ? { ok: true, msg: `连通成功 (${Math.round(Number(r.latency_ms ?? 0))}ms)${fetched.length ? ` · 已同步 ${fetched.length} 个最新模型` : ''}` }
                      : { ok: false, msg: `连接失败：${String(r.error || '请检查 API Key 或网络')}` },
                  );
                } catch (e) {
                  setTestState({ ok: false, msg: e instanceof Error ? e.message : '测试失败' });
                }
              }}
            >
              测试连通
            </GlassCapsule>
            <GlassCapsule size="sm" onClick={async () => { await resetV1LlmBreaker(); pushToast('已复位熔断器', 'accent'); await refetchUsage(); }}>
              复位熔断
            </GlassCapsule>
            {testState.msg ? (
              <span
                className={
                  testState.ok === true
                    ? 'text-emerald-300 inline-flex items-center gap-1'
                    : testState.ok === false
                      ? 'text-rose-300'
                      : 'text-[var(--ink)]'
                }
              >
                {testState.ok === true ? <CheckCircle2 className="w-3.5 h-3.5" /> : null}
                {testState.msg}
              </span>
            ) : null}
          </div>
        </div>
      ) : null}

      {cfg && (
        <LlmProfilePool
          cfg={cfg}
          presets={presets}
          hideAddForm
          onAddNew={() => {
            setEditingProfileId('');
            setProfName('');
            setApiKey('');
            setSupportsVision(false);
            setTestState({ ok: null, msg: '' });
            setConfigOpen(true);
            setTimeout(() => apiKeyInputRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50);
          }}
          onEditProfile={(p: V1LlmProfileItem) => {
            const pid = detectLlmPresetId(p.base_url, presets);
            const matched = presets.find((x) => x.id === pid);
            setEditingProfileId(p.id);
            setPresetId(pid);
            setBaseUrl(p.base_url);
            setModel(p.model);
            setCustomModelMode(Boolean(p.model && matched && matched.models.length > 0 && !matched.models.includes(p.model)));
            setProfName(p.name);
            setSupportsVision(Boolean(p.supports_vision));
            setApiKey('');
            setTestState({ ok: null, msg: '' });
            setConfigOpen(true);
            setTimeout(() => apiKeyInputRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50);
          }}
        />
      )}

      {/* 三大核心能力卡片 */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="glass-card p-5 flex flex-col justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <Subtitles className="w-4 h-4 text-[var(--ink)]" /> 中文字幕自动补全
            </div>
            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              当前已覆盖 {subHealth?.with_sub ?? 0} / {subHealth?.total ?? 0} 部，缺失 {subHealth?.missing ?? 0} 部。
            </p>
          </div>
          <PrimaryCta
            size="sm"
            onClick={async () => {
              await triggerAutoSubtitle();
              pushToast('已提交后台自动补全缺失字幕', 'accent');
            }}
          >
            <Zap className="w-3.5 h-3.5" /> 一键补全缺失字幕
          </PrimaryCta>
        </div>

        <div className="glass-card p-5 flex flex-col justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <Sparkles className="w-4 h-4 text-[var(--ink)]" /> 剧情拆解与中文补译
            </div>
            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              待补译影片 {String(transPlan?.total ?? 0)} 部；自动复用历史翻译缓存不重复计费。
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <GlassCapsule size="sm" onClick={async () => { await startChaptersBackfill(20); pushToast('已启动 20 部后台剧情拆解', 'accent'); }}>
              拆解 20 部
            </GlassCapsule>
            <GlassCapsule size="sm" onClick={async () => { await runTranslateBackfill(10, true); pushToast('已启动 10 部补译', 'accent'); await refetchTrans(); }}>
              补译 10 部
            </GlassCapsule>
          </div>
        </div>

        <div className="glass-card p-5 flex flex-col justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <CheckCircle2 className="w-4 h-4 text-[var(--ink)]" /> 剧照视觉理解引擎
            </div>
            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              已索引 {vision?.indexed_movies ?? 0} 部影片 · {vision?.indexed_stills ?? 0} 张剧照（驱动视觉频道与以图找图）。
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <GlassCapsule size="sm" active={Boolean(vision?.enabled)} onClick={async () => { await toggleVisionEngine(!vision?.enabled); await refetchVision(); }}>
              {vision?.enabled ? '已启用' : '启用引擎'}
            </GlassCapsule>
            <GlassCapsule size="sm" onClick={async () => { await triggerVisionBackfill(Boolean(vision?.backfilling)); pushToast(vision?.backfilling ? '已停止索引' : '已启动后台索引', 'accent'); await refetchVision(); }}>
              {vision?.backfilling ? '停止索引' : '增量索引'}
            </GlassCapsule>
          </div>
        </div>
      </div>

      {/* 底部折叠：自定义搜索别名 */}
      <AdvancedFold title="高级：自定义搜索别名字典" subtitle="把你的习惯叫法映射到片库标签或演员名" badge={`${aliases.length} 条`}>
        <div className="flex flex-wrap gap-2 text-xs">
          <input value={aliasFrom} onChange={(e) => setAliasFrom(e.target.value)} placeholder="你的叫法（如：职场）" className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-44" />
          <input value={aliasTo} onChange={(e) => setAliasTo(e.target.value)} placeholder="对应标签（如：办公室）" className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-44" />
          <PrimaryCta
            size="sm"
            onClick={async () => {
              if (!aliasFrom.trim() || !aliasTo.trim()) return;
              await addSearchAlias(aliasFrom.trim(), aliasTo.trim());
              setAliasFrom('');
              setAliasTo('');
              pushToast('搜索别名已添加', 'accent');
              await refetchAliases();
            }}
          >
            添加别名
          </PrimaryCta>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {aliases.slice(0, 30).map((a, idx) => (
            <span key={`${a.alias}-${idx}`} className="px-2.5 py-1 rounded-full bg-white/[0.05] text-[11px] text-[var(--text-dim)]">
              <strong className="text-white">{a.alias}</strong> → {a.target}
            </span>
          ))}
        </div>
      </AdvancedFold>
    </div>
  );
};

/* =========================================================================
 * Tab 3: 系统与安全（插件扩展 + 会话与令牌 + 备份空间 + 折叠专家项）
 * ========================================================================= */
const SystemAndSecurityTab: React.FC = () => {
  const { pushToast } = useApp();
  const [mergeSrc, setMergeSrc] = useState('');
  const [mergeDst, setMergeDst] = useState('');

  return (
    <div className="space-y-6">
      <UsersAndSessionsPanel />
      <PluginsAndMcpPanel />
      <BackupAndStoragePanel />

      <AdvancedFold title="高级：局域网自动发现、网络代理与刮削源测试" subtitle="热配置 UDP 8781 零配置发现、四通道代理或单号试刮；默认正常时无需调整">
        <NetworkAndScraperAdvanced />
      </AdvancedFold>

      <AdvancedFold title="高级：异名演员无损归并" subtitle="将曾用名/艺名变更的演员作品、收藏与关系合并到同一规范名下">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <input value={mergeSrc} onChange={(e) => setMergeSrc(e.target.value)} placeholder="旧艺名（源）" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-48" />
          <span className="text-[var(--text-faint)]">→</span>
          <input value={mergeDst} onChange={(e) => setMergeDst(e.target.value)} placeholder="主艺名（目标）" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-48" />
          <PrimaryCta
            size="sm"
            disabled={!mergeSrc.trim() || !mergeDst.trim()}
            onClick={async () => {
              try {
                const res = await mergeCaretakerActors(mergeSrc.trim(), mergeDst.trim());
                pushToast(`归并完成：更新 ${String(res.updated_items ?? 0)} 部作品`, 'accent');
                setMergeSrc('');
                setMergeDst('');
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '归并失败', 'danger');
              }
            }}
          >
            <Users className="w-3.5 h-3.5" /> 执行归并
          </PrimaryCta>
        </div>
      </AdvancedFold>
    </div>
  );
};
