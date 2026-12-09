import React, { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  ArrowRightLeft,
  Cpu,
  FolderSync,
  HardDrive,
  Inbox,
  Play,
  Plus,
  Puzzle,
  Server,
  Sparkles,
  Subtitles,
  Zap,
} from 'lucide-react';
import {
  addSearchAlias,
  fetchAnalyzedFilms,
  fetchSearchAliases,
  fetchSubtitleAutoTasks,
  fetchSubtitleHealth,
  fetchVisionEngineStatus,
  startChaptersBackfill,
  stopChaptersBackfill,
  toggleVisionEngine,
  triggerAutoSubtitle,
  triggerVisionBackfill,
} from '@/api/client';
import { useApp } from '@/state/appStore';
import { AmbientBackdrop, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { CaretakerPanel, MigrationWizardPanel } from '@/components/admin/MigrationAndCaretakerPanels';
import {
  LibrariesAndNetworkPanel,
  QualityOrganizerPanel,
  ScraperTriagePanel,
} from '@/components/admin/ScraperQualityOrganizerPanels';
import {
  BackupAndStoragePanel,
  LlmDualPoolPanel,
  PluginsAndMcpPanel,
} from '@/components/admin/PluginsMcpBackupPanels';

type AdminTab =
  | 'caretaker'
  | 'migration'
  | 'libraries'
  | 'scraper'
  | 'quality'
  | 'plugins'
  | 'llm'
  | 'subtitles'
  | 'backup';

const ADMIN_TABS: Array<{ key: AdminTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { key: 'caretaker', label: '自治管家', icon: Activity },
  { key: 'migration', label: '旧版迁移向导', icon: ArrowRightLeft },
  { key: 'libraries', label: '片库与网络', icon: Server },
  { key: 'scraper', label: '刮削与异常收件箱', icon: Inbox },
  { key: 'quality', label: '洗版与本地整理', icon: FolderSync },
  { key: 'plugins', label: '插件 / MCP / 会话', icon: Puzzle },
  { key: 'llm', label: 'LLM 分池与补译', icon: Cpu },
  { key: 'subtitles', label: '字幕与视觉引擎', icon: Subtitles },
  { key: 'backup', label: '存储与备份还原', icon: HardDrive },
];

export const AdminConsolePage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { capabilities, openConnectModal, pushToast } = useApp();

  const initialTab = (searchParams.get('tab') as AdminTab) || 'caretaker';
  const [tab, setTab] = useState<AdminTab>(ADMIN_TABS.some((t) => t.key === initialTab) ? initialTab : 'caretaker');

  useEffect(() => {
    const t = searchParams.get('tab') as AdminTab | null;
    if (t && ADMIN_TABS.some((x) => x.key === t) && t !== tab) {
      setTab(t);
    }
  }, [searchParams, tab]);

  const { data: vision, refetch: refetchVision } = useQuery({
    queryKey: ['vision-engine'],
    queryFn: fetchVisionEngineStatus,
    enabled: tab === 'subtitles',
  });
  const { data: subHealth } = useQuery({
    queryKey: ['sub-health'],
    queryFn: fetchSubtitleHealth,
    enabled: tab === 'subtitles',
  });
  const { data: subTasks = [], refetch: refetchSubTasks } = useQuery({
    queryKey: ['sub-tasks'],
    queryFn: fetchSubtitleAutoTasks,
    enabled: tab === 'subtitles',
  });
  const { data: analyzed = [] } = useQuery({
    queryKey: ['analyzed-films'],
    queryFn: () => fetchAnalyzedFilms('', 12),
    enabled: tab === 'subtitles',
  });
  const { data: aliases = [], refetch: refetchAliases } = useQuery({
    queryKey: ['search-aliases'],
    queryFn: fetchSearchAliases,
    enabled: tab === 'subtitles',
  });

  const [aliasFrom, setAliasFrom] = useState('');
  const [aliasTo, setAliasTo] = useState('');

  const switchTab = (next: AdminTab) => {
    setTab(next);
    setSearchParams({ tab: next });
  };

  if (capabilities && capabilities.role !== 'admin') {
    return (
      <div className="glass-card p-10 text-center space-y-3 my-8">
        <div className="text-lg font-bold text-white">管理员工作台需要管理员权限</div>
        <p className="text-xs text-[var(--text-dim)]">
          当前账号为普通观影权限（viewer），可正常观影、收藏、评分与搜索；如需配置片库、刮削、洗版或插件请切换管理员登录。
        </p>
        <div className="pt-2">
          <PrimaryCta size="sm" onClick={openConnectModal}>
            切换管理员账号
          </PrimaryCta>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <AmbientBackdrop />

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">AVera 全能管理工作台</h1>
          <p className="text-xs text-[var(--text-faint)] mt-0.5">
            自治管家 · 旧版三步迁移 · 多源片库与 SMB 直通 · 刮削异常分诊 · 洗版与整理 · Schema 插件与 MCP · 分池 LLM 账本
          </p>
        </div>
        <div className="flex items-center gap-2">
          <GlassCapsule size="sm" onClick={openConnectModal}>
            <Server className="w-3.5 h-3.5" /> 连接与会话
          </GlassCapsule>
          <GlassCapsule size="sm" onClick={() => navigate('/radar')}>
            订阅池与雷达 →
          </GlassCapsule>
        </div>
      </div>

      {/* 工作台顶栏导航胶囊 */}
      <div className="flex flex-wrap items-center gap-1.5 p-1.5 rounded-3xl glass-bar edge-light-subtle edge-light">
        {ADMIN_TABS.map(({ key, label, icon: Icon }) => (
          <GlassCapsule key={key} size="sm" active={tab === key} onClick={() => switchTab(key)}>
            <Icon className="w-3.5 h-3.5" /> {label}
          </GlassCapsule>
        ))}
      </div>

      {tab === 'caretaker' ? <CaretakerPanel /> : null}
      {tab === 'migration' ? <MigrationWizardPanel /> : null}
      {tab === 'libraries' ? <LibrariesAndNetworkPanel /> : null}
      {tab === 'scraper' ? <ScraperTriagePanel /> : null}
      {tab === 'quality' ? <QualityOrganizerPanel /> : null}
      {tab === 'plugins' ? <PluginsAndMcpPanel /> : null}
      {tab === 'llm' ? <LlmDualPoolPanel /> : null}
      {tab === 'backup' ? <BackupAndStoragePanel /> : null}

      {tab === 'subtitles' ? (
        <div className="space-y-6">
          {/* 在线字幕工作台 */}
          <div className="glass-card p-6 space-y-4">
            <SectionHeader
              title="在线字幕自动化工作台（迅雷 + JavZimu 双源融合）"
              subtitle={`覆盖 ${subHealth?.with_sub ?? 0} / ${subHealth?.total ?? 0} 部 · 缺字幕 ${subHealth?.missing ?? 0} 部`}
              action={
                <PrimaryCta
                  size="sm"
                  onClick={async () => {
                    await triggerAutoSubtitle();
                    pushToast('已提交缺失字幕批量自动检索任务', 'accent');
                    await refetchSubTasks();
                  }}
                >
                  <Zap className="w-3.5 h-3.5" /> 批量补全缺失字幕
                </PrimaryCta>
              }
            />
            {subTasks.length > 0 ? (
              <div className="space-y-2">
                {subTasks.slice(0, 6).map((t) => (
                  <div key={t.id} className="px-4 py-2.5 rounded-xl bg-white/[0.04] flex items-center justify-between text-xs">
                    <span className="font-mono text-[var(--ink)]">{t.id}</span>
                    <span className="text-[var(--text-dim)]">
                      状态：{t.status} · 完成 {t.done ?? 0}/{t.total ?? 0} · 命中 {t.matched ?? 0}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="text-xs text-[var(--text-dim)]">暂无进行中的字幕批处理任务。</div>
            )}
          </div>

          {/* 视觉向量引擎与 AI 剧情批量拆解 */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="glass-card p-6 space-y-4">
              <SectionHeader
                title="视觉向量索引与剧照拆解引擎"
                subtitle={`已索引影片 ${vision?.indexed_movies ?? 0} 部 · 剧照 ${vision?.indexed_stills ?? 0} 张`}
              />
              <div className="flex flex-wrap gap-2">
                <PrimaryCta
                  size="sm"
                  onClick={async () => {
                    await toggleVisionEngine(!vision?.enabled);
                    pushToast(vision?.enabled ? '已暂停视觉引擎' : '已启用视觉引擎', 'accent');
                    await refetchVision();
                  }}
                >
                  {vision?.enabled ? '暂停视觉引擎' : '启用视觉引擎'}
                </PrimaryCta>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    await triggerVisionBackfill(Boolean(vision?.backfilling));
                    pushToast(vision?.backfilling ? '已停止视觉回填' : '已启动剧照视觉向量回填', 'accent');
                    await refetchVision();
                  }}
                >
                  <Sparkles className="w-3.5 h-3.5" /> {vision?.backfilling ? '停止回填' : '启动剧照回填'}
                </GlassCapsule>
              </div>
            </div>

            <div className="glass-card p-6 space-y-4">
              <SectionHeader
                title="AI 剧情章节批量拆解"
                badge={`已拆解 ${analyzed.length}+ 部`}
                subtitle="按字幕自动拆解剧情幕、高潮点与视觉轻小说底稿"
              />
              <div className="flex flex-wrap gap-2">
                <PrimaryCta
                  size="sm"
                  onClick={async () => {
                    const r = await startChaptersBackfill(20);
                    pushToast(r.message || '已启动 20 部后台剧情拆解', 'accent');
                  }}
                >
                  <Play className="w-3.5 h-3.5 fill-current" /> 后台拆解 20 部
                </PrimaryCta>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    await stopChaptersBackfill();
                    pushToast('已请求停止章节回填', 'info');
                  }}
                >
                  停止回填
                </GlassCapsule>
              </div>
            </div>
          </div>

          {/* 自定义搜索别名字典（继承旧仓 AliasPage） */}
          <div className="glass-card p-6 space-y-4">
            <SectionHeader title="自定义搜索别名字典" subtitle="与内置日汉/简繁/拼音四字典协同生效，毫秒扩展检索命中" />
            <div className="flex flex-wrap gap-2 text-xs">
              <input value={aliasFrom} onChange={(e) => setAliasFrom(e.target.value)} placeholder="别名（如：职场）" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-48" />
              <input value={aliasTo} onChange={(e) => setAliasTo(e.target.value)} placeholder="映射目标（如：办公室）" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-48" />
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
                <Plus className="w-3.5 h-3.5" /> 添加别名
              </PrimaryCta>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {aliases.slice(0, 40).map((a, idx) => (
                <span key={`${a.alias}-${idx}`} className="px-2.5 py-1 rounded-full bg-white/[0.05] border border-[var(--stroke)] text-[11px] text-[var(--text-dim)]">
                  <strong className="text-white">{a.alias}</strong> → {a.target}
                </span>
              ))}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};
