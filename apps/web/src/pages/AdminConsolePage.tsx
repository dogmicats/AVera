import { FileOrganizer } from '@/components/admin/FileOrganizer';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  ArrowRightLeft,
  CheckCircle2,
  ChevronDown,
  ClipboardCopy,
  Cpu,
  Eye,
  EyeOff,
  FolderOpen,
  HardDrive,
  Inbox,
  PauseCircle,
  Play,
  PlayCircle,
  Plus,
  RefreshCw,
  Search,
  Server,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Users,
  X,
  Zap,
} from 'lucide-react';
import {
  activateLlmProfile,
  deleteLlmProfile,
  fetchCaretakerDigest,
  fetchIncidentDiagnostics,
  fetchLlmProfiles,
  fetchQualityRedundant,
  fetchTriageInbox,
  fetchV1Libraries,
  fetchV1LlmConfig,
  fetchV1LlmModels,
  fetchV1LlmUsage,
  mergeCaretakerActors,
  resetV1LlmBreaker,
  runCaretakerJob,
  saveV1LlmConfig,
  testV1LlmConfig,
  testV1LlmProfile,
  toggleV1LlmPause,
  updateCaretakerJob,
  upsertLlmProfile,
  type SourceSyncHealth,
  type V1LlmConfigPatch,
  type V1LlmConfigState,
  type V1LlmProfileItem,
} from '@/api/averaV1';
import {
  CaretakerHealthAlerts,
  CaretakerJobHealthRow,
  formatSyncResultToast,
  getHealthSeverity,
  isCaretakerJobAbnormal,
} from '@/components/FeedSyncStatus';
import {
  addSearchAlias,
  fetchSearchAliases,
} from '@/api/client';
import { BatchAiBackfillPanels } from '@/components/admin/BatchAiBackfillPanels';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { ServerUpdatePanel } from '@/components/admin/ServerUpdatePanel';
import { detectLlmPresetId, mergeLlmPresets } from '@/design/llmPresets';
import { AmbientBackdrop, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { copyToClipboard } from '@/utils/clipboard';
import {
  EXTERNAL_HARNESS_OPTIONS,
  handoffToExternalHarness,
  loadExternalHarnessConfig,
  saveExternalHarnessConfig,
  type ExternalHarnessConfig,
  type ExternalHarnessId,
} from '@/adapters/harness';
import { MigrationWizardPanel } from '@/components/admin/MigrationAndCaretakerPanels';
import {
  AdvancedFold,
  LibraryAndCleanupTab,
  NetworkAndScraperAdvanced,
} from '@/components/admin/ScraperQualityOrganizerPanels';
import { BackupAndStoragePanel, LlmProfilePool, PluginsAndMcpPanel } from '@/components/admin/PluginsMcpBackupPanels';
import { StorageCenterPanel } from '@/components/admin/StorageCenterPanel';
import { OfflineSourceNotice } from '@/components/admin/R18OfflinePanel';
import { ScraperCenterPanel } from '@/components/admin/ScraperCenterPanel';
import { TaskLogsPanel } from '@/components/admin/TaskLogsPanel';
import { SubtitleWorkbenchPanel } from '@/components/admin/SubtitleWorkbenchPanel';
import { UsersAndSessionsPanel } from '@/components/admin/UsersAndSessionsPanel';
import { ServerPathGuide, useServerEnvironment } from '@/components/admin/ServerPathGuide';
import { WarmupPanel } from '@/components/admin/WarmupPanel';
import { LocalCopyManager } from '@/components/admin/LocalCopyManager';
import { PersonalPreferences } from '@/pages/MinePage';
import {
  PREF_TAB_TO_SUB,
  resolveAdminTab,
  tabMatchesNavKey,
  TAB_META_MAP,
  WORKBENCH_GROUPS,
  type AdminTab,
} from '@/components/admin/settingsNav';

interface SettingSearchEntry {
  id: string;
  title: string;
  desc: string;
  section: string;
  keywords: string[];
  action:
    | { kind: 'tab'; tab: AdminTab; sub?: string }
    | { kind: 'migration' }
    | { kind: 'connect' }
    | { kind: 'route'; to: string };
}

const ADMIN_SETTINGS_INDEX: SettingSearchEntry[] = [
  { id: 'overview', title: '片库管家', desc: '查看今天的变化和需要处理的问题', section: '概览 · 片库管家', keywords: ['总览', '自治', '管家', '夜间', '定时', '自动维护', '健康', 'overview', 'caretaker'], action: { kind: 'tab', tab: 'overview' } },
  { id: 'logs', title: '任务日志与排障记录', desc: '查看最近扫描、刮削、字幕与后台执行流水', section: '概览 · 任务日志', keywords: ['日志', '报错', '排障', '错误', '记录', '流水', 'log', 'task', 'error'], action: { kind: 'tab', tab: 'logs' } },
  { id: 'sources', title: '片源目录与大类接入', desc: '添加本地硬盘或网盘挂载目录，分配影片分类与只读策略', section: '片库 · 片源目录', keywords: ['片源', '文件夹', '目录', '路径', '网盘', '挂载', 'strm', '扫码', '扫描', '入库', 'folder', 'source', 'nas', 'docker'], action: { kind: 'tab', tab: 'sources' } },
  { id: 'organizer', title: '文件整理与元数据导出', desc: '预览归档、重命名与随片保存资料', section: '片库 · 文件整理', keywords: ['整理', '命名', '重命名', 'NFO', '海报', '写回', '元数据', 'organizer'], action: { kind: 'tab', tab: 'organizer' } },
  { id: 'cleanup', title: '洗版整理与多版本清理', desc: '排查同号多版本冗余文件和低画质旧版', section: '片库 · 洗版整理', keywords: ['洗版', '清理', '去重', '重复', '多版本', '删除', '整理', '命名', '重命名', 'cleanup', 'quality', 'organizer'], action: { kind: 'tab', tab: 'cleanup' } },
  { id: 'copies', title: '本地保存与离线副本', desc: '管理按片或按演员保存到本地硬盘的离线副本队列', section: '片库 · 本地保存', keywords: ['本地保存', '离线', '下载', '副本', '转存', '网盘保存', 'copy', 'local'], action: { kind: 'tab', tab: 'copies' } },
  { id: 'warmup', title: '封面与流畅度（预热缓存）', desc: '设置哪些封面缩略图、动图肖像和进度条预览图需要提前生成', section: '资料与 AI · 封面与流畅度', keywords: ['预热', '动图', '肖像', '缩略图', '雪碧图', '剧照', '图片与章节', '封面与流畅度', 'warmup', 'portrait', 'sprite'], action: { kind: 'tab', tab: 'warmup' } },
  { id: 'migration', title: '旧片库三步数据搬家向导', desc: '从旧版 Amane / Emby / Jvedio 只读迁入收藏、评分与进度', section: '片库 · 数据搬家', keywords: ['搬家', '迁移', '导入', '旧库', 'amane', 'emby', 'jvedio', 'migration'], action: { kind: 'migration' } },
  { id: 'scraper-timeline', title: '刮削入库实况与单号试刮', desc: '查看最近刮削流水，输入单个番号立即测试拉取资料', section: '资料与 AI · 刮削', keywords: ['刮削', '试刮', '番号', '元数据', '入库', 'scrape', 'metadata'], action: { kind: 'tab', tab: 'scraper', sub: 'timeline' } },
  { id: 'scraper-triage', title: '待确认收件箱（刮削异常）', desc: '集中处理未识别番号、线上未收录与异常待确认影片', section: '资料与 AI · 刮削', keywords: ['异常', '收件箱', '待确认', '未识别', '失败', 'triage', 'inbox'], action: { kind: 'tab', tab: 'scraper', sub: 'triage' } },
  { id: 'scraper-sources', title: '刮削数据源与 R18 离线库', desc: '开关和排序数据源，导入或更新公开 R18 离线索引包', section: '资料与 AI · 刮削', keywords: ['数据源', '源', 'r18', '离线', 'javdb', 'javbus', 'dmm', 'fanza', 'stash', 'tpdb', 'source'], action: { kind: 'tab', tab: 'scraper', sub: 'sources' } },
  { id: 'scraper-mirrors', title: '刮削镜像站与测速', desc: '配置数据源备用域名、镜像站地址与连接测速', section: '资料与 AI · 刮削', keywords: ['镜像', '域名', '备用', '代理', 'proxy', 'mirror', '超时', '连接'], action: { kind: 'tab', tab: 'scraper', sub: 'mirrors' } },
  { id: 'scraper-automation', title: '自动入库与定时巡检策略', desc: '控制新片监听、定时巡检频率与自动刮削开关', section: '资料与 AI · 刮削与来源', keywords: ['自动入库', '轮巡', '巡检', '监听', '飞轮', '定时扫描', 'auto', 'watch'], action: { kind: 'tab', tab: 'scraper', sub: 'automation' } },
  { id: 'scraper-fields', title: '字段优先级与广告词清洗规则', desc: '设置标题/封面/演员来源优先级，过滤文件名推广前后缀', section: '资料与 AI · 刮削', keywords: ['清洗', '广告', '前缀', '后缀', '字段', '优先级', '规则', 'clean', 'field'], action: { kind: 'tab', tab: 'scraper', sub: 'fields' } },
  { id: 'subtitles', title: '字幕自动寻字与 AI 翻译', desc: '管理字幕来源优先级、自动匹配评分、日语原轴与中字翻译', section: '资料与 AI · 字幕', keywords: ['字幕', '寻字', '翻译', '中字', '日语', '双语', 'ass', 'srt', 'subtitle'], action: { kind: 'tab', tab: 'subtitles' } },
  { id: 'ai-models', title: 'AI 模型与每日限额', desc: '配置 DeepSeek / Gemini / OpenAI / Ollama 等模型与每日预算节奏', section: '资料与 AI · AI 助手', keywords: ['ai', 'llm', '模型', 'api', 'key', 'apikey', 'openai', 'gemini', 'deepseek', 'claude', 'ollama', '翻译模型', '小说模型', '限额'], action: { kind: 'tab', tab: 'ai' } },
  { id: 'ai-backfill', title: 'AI 自动补齐与剧情标签', desc: '批量分析影片剧情章节、中文补译、剧照视觉理解与剧情标签', section: '资料与 AI · AI 助手', keywords: ['剧情', '拆解', '章节', '视觉', '向量', '以图搜图', '衣橱', '批量', '补译', 'backfill'], action: { kind: 'tab', tab: 'ai' } },
  { id: 'plugins-ext', title: '插件管理与卸载', desc: '启用、停用、配置或卸载已安装的功能插件与内容来源', section: '扩展 · 插件', keywords: ['插件', '扩展', '卸载', '删除插件', '安装', 'plugin', 'extension'], action: { kind: 'tab', tab: 'plugins' } },
  { id: 'plugins-sites', title: '站点规则与域名修复', desc: '检查各站点连通性、更换有效域名与维护创作者/短剧来源', section: '扩展 · 站点规则', keywords: ['站点', '规则', '适配', '短剧', '网黄', '创作者', '换址', '修复', 'site', 'rule'], action: { kind: 'tab', tab: 'sites' } },
  { id: 'plugins-dl', title: '下载服务与接收配置', desc: '连接下载工具账号、选择保存目录与可选自建脚本', section: '扩展 · 下载服务', keywords: ['脚本', '下载', '磁力', '115', 'pikpak', 'qb', 'aria2', '下载器', '接收端', 'download', 'magnet'], action: { kind: 'tab', tab: 'downloads' } },
  { id: 'plugins-mcp', title: 'MCP 助手授权与接入', desc: '配置只读 / 整理 / 插件写入三级授权，生成 MCP 地址与令牌', section: '扩展 · MCP 助手', keywords: ['mcp', 'token', '令牌', 'claude', 'cursor', '助手', '授权', '分级'], action: { kind: 'tab', tab: 'mcp' } },
  { id: 'plugins-userscript', title: '油猴浏览器伴侣脚本', desc: '安装油猴脚本，在浏览网页时一键查库、标记想看与推送编号', section: '扩展 · 油猴脚本', keywords: ['油猴', '脚本', '浏览器', '伴侣', 'tampermonkey', 'userscript'], action: { kind: 'tab', tab: 'userscript' } },
  { id: 'system-users', title: '多成员管理与权限', desc: '新建/停用其他成员、分配可见片库、查看全服在线设备并踢下线', section: '系统 · 多成员管理', keywords: ['成员', '多成员', '用户', '账号', '密码', '权限', '分库', '设备', '踢下线', '登录', '外网', '隐藏', 'user', 'session', 'auth'], action: { kind: 'tab', tab: 'members' } },
  { id: 'system-proxy', title: '网络与局域网共享', desc: '家庭影音服务器、手机连接、局域网发现与网络代理', section: '系统 · 网络代理', keywords: ['网络', '代理', 'http', 'socks', 'proxy', 'clash', 'vpn', '端口', '局域网', '共享', '家庭', '手机', '扫码'], action: { kind: 'tab', tab: 'network' } },
  { id: 'system-updates', title: '服务器版本与自动更新', desc: '查看新版、安排空闲升级或恢复上一版本', section: '系统 · 版本更新', keywords: ['版本', '更新', '升级', '回退', '预约', 'update'], action: { kind: 'tab', tab: 'updates' } },
  { id: 'system-storage', title: '空间占用与数据库体检', desc: '查看数据库各表体积、剧照缓存、残留旧库备份并一键安全瘦身', section: '系统 · 空间占用', keywords: ['空间', '占用', '磁盘', '数据库', '体积', '瘦身', '清理缓存', '存储', 'storage', 'disk', 'vacuum'], action: { kind: 'tab', tab: 'storage' } },
  { id: 'system-backup', title: '备份维护与演员合并', desc: '手动/自动备份数据库、导出导入记录与合并演员曾用名', section: '系统 · 备份与维护', keywords: ['备份', '恢复', '数据库', '合并', '演员', 'backup'], action: { kind: 'tab', tab: 'backup' } },
  { id: 'connect', title: '服务器地址与账号切换', desc: '修改局域网/公网连接地址或切换当前登录账号', section: '个人 · 连接切换', keywords: ['服务器', '地址', '切号', '切换账号', '局域网', '公网', 'connect', 'server'], action: { kind: 'connect' } },
  { id: 'personal-appearance', title: '外观、卡片标题与主题色', desc: '自定义海报卡片标题模板、宝石主题色、列数与首页模块', section: '个人 · 外观', keywords: ['个人偏好', '偏好', '外观', '主题', '颜色', '卡片', '标题', '卡片标题', '模板', '列数', '首页模块', '个人设置', 'preferences', 'appearance', 'theme', 'card', 'layout'], action: { kind: 'tab', tab: 'pref-layout' } },
  { id: 'personal-account', title: '我的账号、改密码与本人设备', desc: '修改本人显示名称、头像、登录密码与管理本人在线设备', section: '个人 · 我的账号', keywords: ['个人偏好', '偏好', '账号', '我的账号', '个人资料', '昵称', '头像', '改密码', '密码', '在线设备', '账号安全', 'account', 'profile', 'password'], action: { kind: 'tab', tab: 'pref-account' } },
  { id: 'personal-about', title: '关于 AVera 与版本信息', desc: '检查服务端与客户端版本及更新说明', section: '个人 · 关于', keywords: ['个人偏好', '偏好', '关于', '版本', '更新', '升级', 'about', 'version', 'update'], action: { kind: 'tab', tab: 'pref-about' } },
];

function fuzzySettingScore(entry: SettingSearchEntry, rawQuery: string): number {
  const q = rawQuery.trim().toLowerCase();
  if (!q) return 0;
  const title = entry.title.toLowerCase();
  const desc = entry.desc.toLowerCase();
  const section = entry.section.toLowerCase();
  const kwText = entry.keywords.join(' ').toLowerCase();
  const haystack = `${title} ${kwText} ${section} ${desc}`;

  if (title.includes(q)) return 100 - title.indexOf(q);
  if (entry.keywords.some((k) => k.toLowerCase() === q)) return 95;
  if (kwText.includes(q)) return 85;
  if (desc.includes(q) || section.includes(q)) return 70;

  // 多词空格拆分匹配（全命中）
  const tokens = q.split(/\s+/).filter(Boolean);
  if (tokens.length > 1 && tokens.every((tk) => haystack.includes(tk))) {
    return 65;
  }

  // 字符顺序模糊子序列匹配（如输「刮源」「dl」「网代」也能命中）
  const subseq = (target: string): number => {
    let ti = 0;
    let consecutive = 0;
    let maxRun = 0;
    for (let qi = 0; qi < q.length; qi++) {
      const idx = target.indexOf(q[qi], ti);
      if (idx === -1) return 0;
      if (idx === ti) consecutive += 1;
      else consecutive = 1;
      if (consecutive > maxRun) maxRun = consecutive;
      ti = idx + 1;
    }
    return 25 + maxRun * 6 - Math.min(20, ti - q.length);
  };

  return Math.max(subseq(title) + 10, subseq(kwText), subseq(desc) - 5, 0);
}

export const AdminConsolePage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { authUser, connected, capabilities, openConnectModal, transportCfg } = useApp();

  const tab = resolveAdminTab(searchParams);
  const activeMeta = TAB_META_MAP[tab] ?? { group: '概览', label: '片库管家' };
  const [migrationDrawerOpen, setMigrationDrawerOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [settingQuery, setSettingQuery] = useState('');
  const [settingSearchOpen, setSettingSearchOpen] = useState(false);
  const [settingActiveIdx, setSettingActiveIdx] = useState(0);
  const settingSearchRef = useRef<HTMLDivElement | null>(null);

  const switchTab = (next: AdminTab, sub?: string) => {
    setMobileNavOpen(false);
    setSearchParams(sub ? { tab: next, sub } : { tab: next });
  };

  const settingMatches = useMemo(() => {
    const q = settingQuery.trim();
    if (!q) return [];
    return ADMIN_SETTINGS_INDEX
      .map((entry) => ({ entry, score: fuzzySettingScore(entry, q) }))
      .filter((x) => x.score > 15)
      .sort((a, b) => b.score - a.score)
      .slice(0, 8)
      .map((x) => x.entry);
  }, [settingQuery]);

  useEffect(() => {
    setSettingActiveIdx(0);
  }, [settingQuery]);

  useEffect(() => {
    if (!settingSearchOpen) return;
    const onPointerDown = (ev: PointerEvent) => {
      if (settingSearchRef.current && !settingSearchRef.current.contains(ev.target as Node)) {
        setSettingSearchOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    return () => document.removeEventListener('pointerdown', onPointerDown, true);
  }, [settingSearchOpen]);

  const jumpSettingEntry = (entry: SettingSearchEntry) => {
    setSettingSearchOpen(false);
    setSettingQuery('');
    if (entry.action.kind === 'tab') {
      switchTab(entry.action.tab, entry.action.sub);
    } else if (entry.action.kind === 'migration') {
      setMigrationDrawerOpen(true);
    } else if (entry.action.kind === 'connect') {
      openConnectModal();
    } else if (entry.action.kind === 'route') {
      navigate(entry.action.to);
    }
  };

  if (!connected || !authUser) return null;

  if (authUser.role !== 'admin' || (capabilities && capabilities.role !== 'admin')) {
    return (
      <div className="glass-card p-10 text-center space-y-3 my-8">
        <div className="text-lg font-bold text-white">管理工作台仅限管理员访问</div>
        <p className="text-xs text-[var(--text-dim)]">
          当前账号为普通观影权限；如需接入片库、洗版清理或配置扩展，请切换管理员账号。
        </p>
        <div className="pt-2 flex flex-wrap items-center justify-center gap-2">
          <GlassCapsule size="sm" onClick={() => navigate('/preferences')}>
            <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink)]" /> 前往个人偏好
          </GlassCapsule>
          <PrimaryCta size="sm" onClick={openConnectModal}>切换管理员账号</PrimaryCta>
        </div>
      </div>
    );
  }

  const prefSub = PREF_TAB_TO_SUB[tab];
  const sessionKey = getAccountSessionKey(authUser, transportCfg);

  return (
    <div className="space-y-5 max-w-6xl mx-auto">
      <AmbientBackdrop />

      {/* 顶部标题区：只留标题与设置项模糊搜索，去掉重复胶囊与跨区杂项 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold text-white tracking-tight">管理与设置</h1>
          <p className="text-xs text-[var(--text-faint)] mt-0.5">
            {activeMeta.group} · {activeMeta.label}
          </p>
        </div>
        <div ref={settingSearchRef} className="relative w-full sm:w-72">
          <Search className="w-3.5 h-3.5 text-[var(--ink)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            value={settingQuery}
            onFocus={() => setSettingSearchOpen(true)}
            onChange={(e) => {
              setSettingQuery(e.target.value);
              setSettingSearchOpen(true);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                setSettingSearchOpen(false);
                return;
              }
              if (e.key === 'ArrowDown' && settingMatches.length > 0) {
                e.preventDefault();
                setSettingActiveIdx((i) => (i + 1) % settingMatches.length);
              } else if (e.key === 'ArrowUp' && settingMatches.length > 0) {
                e.preventDefault();
                setSettingActiveIdx((i) => (i - 1 + settingMatches.length) % settingMatches.length);
              } else if (e.key === 'Enter' && settingMatches.length > 0) {
                e.preventDefault();
                jumpSettingEntry(settingMatches[settingActiveIdx] || settingMatches[0]);
              }
            }}
            placeholder="搜设置项（如：代理、R18、模型、搬家…）"
            aria-label="搜索设置项"
            className="w-full pl-8 pr-7 py-2 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
          />
          {settingQuery ? (
            <button
              type="button"
              aria-label="清空设置搜索"
              onClick={() => {
                setSettingQuery('');
                setSettingSearchOpen(false);
              }}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-faint)] hover:text-white cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          ) : null}

          {settingSearchOpen && settingQuery.trim() ? (
            <div className="absolute right-0 left-0 sm:left-auto sm:w-96 mt-2 p-1.5 rounded-2xl glass-bar edge-light bg-[var(--bg-raised)]/95 border border-[var(--stroke-hi)] shadow-2xl z-50 max-h-80 overflow-y-auto space-y-0.5">
              {settingMatches.length > 0 ? (
                settingMatches.map((entry, idx) => (
                  <button
                    key={entry.id}
                    type="button"
                    onMouseEnter={() => setSettingActiveIdx(idx)}
                    onClick={() => jumpSettingEntry(entry)}
                    className={[
                      'w-full px-3 py-2 rounded-xl text-left transition-colors cursor-pointer flex items-start justify-between gap-2',
                      idx === settingActiveIdx ? 'bg-[rgba(var(--accent-rgb),0.22)] text-white' : 'hover:bg-white/[0.07] text-white/90',
                    ].join(' ')}
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-semibold truncate">{entry.title}</div>
                      <div className="text-[11px] text-[var(--text-dim)] truncate mt-0.5">{entry.desc}</div>
                    </div>
                    <span className="shrink-0 text-[10px] text-[var(--ink)] bg-[var(--soft)] px-2 py-0.5 rounded-full">
                      {entry.section}
                    </span>
                  </button>
                ))
              ) : (
                <div className="px-3 py-4 text-center text-xs text-[var(--text-dim)]">
                  没有匹配「{settingQuery.trim()}」的设置项，可试试「代理」「字幕」「模型」「搬家」
                </div>
              )}
            </div>
          ) : null}
        </div>
      </div>

      {/* 移动端紧凑分组切换器（点击展开分组目录，避免横滑几十颗胶囊） */}
      <div className="md:hidden">
        <button
          type="button"
          aria-expanded={mobileNavOpen}
          onClick={() => setMobileNavOpen((v) => !v)}
          className="w-full px-4 py-2.5 rounded-2xl glass-bar edge-light-subtle border border-[var(--stroke)] flex items-center justify-between gap-2 text-xs text-white cursor-pointer"
        >
          <span className="inline-flex items-center gap-2 min-w-0">
            <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
            <span className="text-[var(--text-faint)] shrink-0">{activeMeta.group}</span>
            <span className="text-[var(--text-faint)]">/</span>
            <span className="font-semibold truncate">{activeMeta.label}</span>
          </span>
          <ChevronDown className={`w-4 h-4 text-[var(--text-dim)] shrink-0 transition-transform ${mobileNavOpen ? 'rotate-180' : ''}`} />
        </button>
        {mobileNavOpen ? (
          <nav aria-label="设置分区目录" className="mt-2 max-h-[clamp(11rem,calc(100dvh-19rem),36rem)] overflow-y-auto overscroll-contain p-3 rounded-2xl glass-bar border border-[var(--stroke)] space-y-3">
            {WORKBENCH_GROUPS.map((g) => (
              <div key={g.group} className="space-y-1">
                <div className="px-2 text-[10.5px] font-semibold tracking-wider text-[var(--text-faint)]">{g.group}</div>
                <div className="grid grid-cols-2 gap-1">
                  {g.tabs.map(({ key, label, icon: Icon }) => {
                    const active = tabMatchesNavKey(tab, key);
                    return (
                      <button
                        key={key}
                        type="button"
                        aria-current={active ? 'page' : undefined}
                        onClick={() => switchTab(key)}
                        className={[
                          'flex items-center gap-2 px-2.5 py-2 rounded-xl text-xs font-medium transition-colors text-left cursor-pointer',
                          active
                            ? 'bg-[rgba(var(--accent-rgb),0.20)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.32)]'
                            : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06] border border-transparent',
                        ].join(' ')}
                      >
                        <Icon className="w-3.5 h-3.5 shrink-0" />
                        <span className="truncate">{label}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
            <div className="pt-2 border-t border-[var(--stroke)]">
              <button
                type="button"
                onClick={() => {
                  setMobileNavOpen(false);
                  openConnectModal();
                }}
                className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-xs text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06] cursor-pointer"
              >
                <Server className="w-3.5 h-3.5 shrink-0" />
                <span>切换服务器与账号</span>
              </button>
            </div>
          </nav>
        ) : null}
      </div>

      {/* 满宽内容区（桌面设置目录由左下角向上长出的侧栏承载，每个核心项直接按真名直达） */}
      <div className="min-w-0 space-y-6">
        {tab === 'overview' ? (
          <OverviewTab
            key={sessionKey}
            sessionKey={sessionKey}
            onGoLibrary={() => switchTab('sources')}
            onGoCleanup={() => switchTab('cleanup')}
            onGoScraper={() => switchTab('scraper', 'triage')}
            onGoWarmup={() => switchTab('warmup')}
            onOpenMigration={() => setMigrationDrawerOpen(true)}
          />
        ) : null}
        {tab === 'logs' ? <TaskLogsPanel /> : null}
        {tab === 'organizer' ? (
          <FileOrganizer key={searchParams.toString()} work={searchParams.get('work') || ''}
            exportOnly={searchParams.get('export') === '1'} />
        ) : null}
        {tab === 'sources' || tab === 'cleanup' ? (
          <LibraryAndCleanupTab mode={tab} onOpenMigration={() => setMigrationDrawerOpen(true)} />
        ) : null}
        {tab === 'copies' ? (
          <LocalCopyManager onGoSources={() => switchTab('sources')} />
        ) : null}
        {tab === 'warmup' ? (
          <WarmupPanel
            onBack={() => switchTab('overview')}
            onGoChapters={() => switchTab('ai')}
          />
        ) : null}
        {tab === 'scraper' ? <ScraperWorkbenchTab /> : null}
        {tab === 'subtitles' ? <SubtitleWorkbenchPanel /> : null}
        {tab === 'ai' ? <AiModelsTab /> : null}
        {tab === 'plugins' ? <PluginsAndMcpPanel section="extensions" /> : null}
        {tab === 'sites' ? <PluginsAndMcpPanel section="sites" /> : null}
        {tab === 'downloads' ? <PluginsAndMcpPanel section="downloads" /> : null}
        {tab === 'mcp' ? <PluginsAndMcpPanel section="mcp" /> : null}
        {tab === 'userscript' ? <PluginsAndMcpPanel section="userscript" /> : null}
        {tab === 'members' ? <UsersAndSessionsPanel /> : null}
        {tab === 'network' ? (
          <div className="glass-card p-5 space-y-4">
            <SectionHeader title="网络与局域网共享" subtitle="管理手机连接、自动发现和网络代理" />
            <NetworkAndScraperAdvanced />
          </div>
        ) : null}
        {tab === 'updates' ? (
          <ServerUpdatePanel key={getAccountSessionKey(authUser, transportCfg)} />
        ) : null}
        {tab === 'storage' ? <StorageCenterPanel /> : null}
        {tab === 'backup' ? <BackupAndMaintenanceTab /> : null}
        {prefSub ? (
          <PersonalPreferences
            active={prefSub}
            hideSubPills
            onChange={(sub) => switchTab(`pref-${sub}` as AdminTab)}
          />
        ) : null}
      </div>

      {/* 无痛数据搬家向导弹窗（外层固定玻璃光边，内层独立滚动，杜绝滚动时边框横切内容） */}
      {migrationDrawerOpen ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setMigrationDrawerOpen(false)}
        >
          <div
            className="w-full max-w-4xl max-h-[88vh] rounded-3xl glass-bar edge-light flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-6 py-4 border-b border-[var(--stroke)] flex items-center justify-between shrink-0">
              <div className="flex items-center gap-2.5">
                <span className="text-base font-bold text-white">无痛迁入 AVera</span>
                <span className="px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/15 text-emerald-300 border border-emerald-400/30">
                  100% 只读保护
                </span>
              </div>
              <GlassCapsule size="sm" onClick={() => setMigrationDrawerOpen(false)}>关闭</GlassCapsule>
            </div>
            <div className="flex-1 overflow-y-auto p-6">
              <MigrationWizardPanel
                onGoLibrary={() => {
                  setMigrationDrawerOpen(false);
                  switchTab('sources');
                }}
              />
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};

/* =========================================================================
 * 刮削中心
 * ========================================================================= */
const ScraperWorkbenchTab: React.FC = () => {
  const { data: libs = [] } = useQuery({ queryKey: ['v1-libs'], queryFn: fetchV1Libraries });
  const { data: inbox, refetch: refetchInbox, isLoading, isError } = useQuery({
    queryKey: ['v1-triage-inbox'],
    queryFn: () => fetchTriageInbox('open'),
  });
  const inboxItems = Array.isArray(inbox?.items) ? inbox.items : [];
  return (
    <ScraperCenterPanel
      libs={libs}
      inboxItems={inboxItems}
      refetchInbox={refetchInbox}
      inboxLoading={isLoading}
      inboxFailed={isError}
    />
  );
};

/* =========================================================================
 * 总览
 * ========================================================================= */
const OverviewTab: React.FC<{
  sessionKey: string;
  onGoLibrary: () => void;
  onGoCleanup: () => void;
  onGoScraper: () => void;
  onGoWarmup: () => void;
  onOpenMigration: () => void;
}> = ({
  sessionKey,
  onGoLibrary,
  onGoCleanup,
  onGoScraper,
  onGoWarmup,
  onOpenMigration,
}) => {
  const { pushToast, bossMode } = useApp();
  const navigate = useNavigate();
  const serverEnv = useServerEnvironment();
  const [runningJob, setRunningJob] = useState('');
  const [diagModal, setDiagModal] = useState<{ title: string; json: string } | null>(null);
  const [harnessCfg, setHarnessCfg] = useState<ExternalHarnessConfig>(() => loadExternalHarnessConfig());
  const sessionKeyRef = useRef(sessionKey);
  sessionKeyRef.current = sessionKey;
  const mountedRef = useRef(true);
  const runReqRef = useRef(0);
  const toggleReqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      runReqRef.current += 1;
      toggleReqRef.current += 1;
    };
  }, []);

  const overview = useQuery({
    queryKey: ['v1-caretaker-digest', sessionKey],
    queryFn: fetchCaretakerDigest,
  });
  const inbox = useQuery({ queryKey: ['v1-triage-inbox', sessionKey], queryFn: () => fetchTriageInbox('open') });
  const versions = useQuery({ queryKey: ['v1-quality-red', sessionKey], queryFn: () => fetchQualityRedundant(false) });
  const libs = useQuery({ queryKey: ['v1-libs', sessionKey], queryFn: fetchV1Libraries });
  const sections = [overview, inbox, versions, libs];
  const refreshing = sections.some(query => query.isFetching);
  const refresh = () => Promise.all(sections.map(query => query.refetch()));
  const failed = ['后台任务', '待确认文件', '重复版本', '片库'].filter((_, i) => sections[i].isError);
  const digest = overview.data;
  const jobs = digest?.jobs ?? [];
  const openIncidents = digest?.open_incidents ?? [];
  const incidentFor = (jobId: string) => openIncidents.find((inc) => inc.job_id === jobId);
  const abnormalJobs = useMemo(
    () => jobs.filter(j => isCaretakerJobAbnormal(j) &&
      (j.health || !openIncidents.some(inc => inc.job_id === j.job_id)))
      .sort((a, b) => getHealthSeverity(b.health) - getHealthSeverity(a.health)),
    [jobs, openIncidents],
  );
  const incidents = openIncidents.filter(inc => !abnormalJobs.some(j => j.job_id === inc.job_id));
  const diagnosticsFor = (jobId: string) => {
    const inc = incidentFor(jobId);
    if (!inc || bossMode) return null;
    return <GlassCapsule size="sm" onClick={async () => {
      const reqSession = sessionKeyRef.current;
      try {
        const d = await fetchIncidentDiagnostics(inc.id);
        if (!mountedRef.current || sessionKeyRef.current !== reqSession) return;
        setDiagModal({ title: inc.title, json: JSON.stringify(d, null, 2) });
      } catch {
        if (mountedRef.current && sessionKeyRef.current === reqSession) {
          pushToast('无法读取错误详情，请刷新重试', 'danger');
        }
      }
    }}>
      <ClipboardCopy className="w-3 h-3" /> 错误详情
    </GlassCapsule>;
  };
  const hasAbnormalJobs = abnormalJobs.length > 0;
  const headlineText = overview.isLoading
    ? '正在加载…'
    : overview.isError
      ? null
      : hasAbnormalJobs && (!digest?.headline || /一切正常|全部正常|运行正常|无异常|暂无新增处理记录/.test(digest.headline))
        ? (bossMode ? '当前有待关注项（隐私模式已隐藏详情）' : `有 ${abnormalJobs.length} 项来源或后台任务需要关注`)
        : digest?.headline;
  const inboxCount = inbox.data?.total ?? inbox.data?.items?.length ?? 0;
  const dupGroups = versions.data?.duplicate_groups ?? 0;
  const [changing, setChanging] = useState('');

  const handleRun = async (jobId: string, name: string) => {
    const reqId = ++runReqRef.current;
    const reqSession = sessionKeyRef.current;
    setRunningJob(jobId);
    try {
      const res = await runCaretakerJob(jobId);
      if (!mountedRef.current || runReqRef.current !== reqId || sessionKeyRef.current !== reqSession) return;
      const typed = res as { ok?: boolean; summary?: string; error?: string; health?: SourceSyncHealth };
      const toast = formatSyncResultToast(name, typed);
      pushToast(bossMode ? (toast.tone === 'accent' ? '任务已结束' : '任务状态需关注') : toast.message, toast.tone);
    } catch {
      if (mountedRef.current && runReqRef.current === reqId && sessionKeyRef.current === reqSession) {
        pushToast(`没收到「${name}」的结果，请先刷新查看`, 'danger');
      }
    } finally {
      if (mountedRef.current && runReqRef.current === reqId && sessionKeyRef.current === reqSession) {
        await refresh();
        if (mountedRef.current && runReqRef.current === reqId && sessionKeyRef.current === reqSession) {
          setRunningJob('');
        }
      }
    }
  };

  return (
    <div className="space-y-6">
      <div className="glass-card p-5 flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1 min-w-0">
          <h2 className="inline-flex items-center gap-2 text-base font-bold text-white">
            <Activity className="w-4 h-4 text-[var(--ink)]" /> 片库管家
          </h2>
          <div className="text-sm text-[var(--text-dim)]" aria-live="polite">
            {headlineText}
          </div>
          {failed.length > 0 && <p role="alert" className="text-xs text-[var(--danger)]">
            {failed.join('、')}未能更新，请刷新重试。
          </p>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <GlassCapsule size="sm" onClick={onGoWarmup}>
            <Zap className="w-3.5 h-3.5 text-[var(--ink)]" /> 封面与流畅度
          </GlassCapsule>
          <GlassCapsule size="sm" disabled={refreshing} onClick={() => void refresh()}>
            <RefreshCw className="w-3.5 h-3.5" /> {refreshing ? '刷新中' : '刷新'}
          </GlassCapsule>
        </div>
      </div>

      {!bossMode && <OfflineSourceNotice onOpen={() => navigate('/admin?tab=scraper&sub=sources')} />}

      {/* 首次空片库引导：按服务端环境给出准确引导 */}
      {libs.isSuccess && libs.data.length === 0 ? (
        <div className="glass-card p-5 border-[var(--stroke-hi)] bg-[var(--soft)] space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="min-w-0 grow basis-64 space-y-1">
              <div className="text-sm font-bold text-white">刚开始使用 AVera？</div>
              <div className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                可以先接入一个影片文件夹，或从旧片库带回收藏和观看进度。
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <PrimaryCta size="sm" onClick={onOpenMigration}>
                <ArrowRightLeft className="w-3.5 h-3.5" /> 三步搬家向导
              </PrimaryCta>
              <GlassCapsule size="sm" onClick={onGoLibrary}>接入新片库</GlassCapsule>
            </div>
          </div>
          <ServerPathGuide variant="empty_admin" env={serverEnv} compact />
        </div>
      ) : null}

      {inboxCount > 0 && (
        <div className="glass-card p-5 flex flex-wrap items-center justify-between gap-3">
          <span className="text-sm font-semibold text-white">{inboxCount} 个文件需要确认片名或分类</span>
          <PrimaryCta size="sm" onClick={onGoScraper}>核对文件 <ArrowRight className="w-3.5 h-3.5" /></PrimaryCta>
        </div>
      )}
      {dupGroups > 0 && (
        <div className="glass-card p-5 flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-1">
            <div className="text-sm font-semibold text-white">{dupGroups} 部影片有多个版本</div>
            {!!versions.data?.reclaimable_gb && <p className="text-xs text-[var(--text-dim)]">
              旧版本约占 {versions.data.reclaimable_gb.toFixed(2)} GB
            </p>}
          </div>
          <PrimaryCta size="sm" onClick={onGoCleanup}>对比版本 <ArrowRight className="w-3.5 h-3.5" /></PrimaryCta>
        </div>
      )}

      {incidents.length > 0 && !bossMode ? (
        <div className="glass-card p-6 space-y-3 border-[rgba(255,90,90,0.35)]">
          <SectionHeader title="需要处理" badge={`${incidents.length} 条`} />
          {incidents.map((inc) => (
            <div key={inc.id} className="p-4 rounded-2xl bg-[rgba(255,90,90,0.08)] border border-[rgba(255,90,90,0.28)] space-y-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-bold text-white flex items-center gap-2 break-words">
                  <AlertTriangle className="w-4 h-4 text-[var(--danger)]" /> {inc.title}
                </div>
                <div className="flex gap-1.5">
                  {inc.can_run && <GlassCapsule size="sm" disabled={!!runningJob} onClick={() => void handleRun(inc.job_id, inc.title)}>
                    {runningJob === inc.job_id ? '重试中' : '重试'}
                  </GlassCapsule>}
                  {diagnosticsFor(inc.job_id)}
                </div>
              </div>
              <div className="text-[var(--text-dim)] space-y-1 break-words">
                <p>{inc.reason || inc.reason_human || '还没收到具体原因'}</p>
                {(inc.impact || inc.impact_scope) && <p>{inc.impact || inc.impact_scope}</p>}
                {inc.fix_hint && <p className="text-[var(--ink)]">{inc.fix_hint}</p>}
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {hasAbnormalJobs && !bossMode ? (
        <CaretakerHealthAlerts
          jobs={abnormalJobs}
          diagnosticsFor={diagnosticsFor}
          runningJobId={runningJob}
          checkingStatus={overview.isFetching}
          onCheckStatus={() => void overview.refetch()}
          onRunJob={(jobId, name) => void handleRun(jobId, name)}
        />
      ) : null}

      {overview.isSuccess && libs.isSuccess && libs.data.length > 0 && inboxCount === 0 && dupGroups === 0 && incidents.length === 0 && !hasAbnormalJobs ? (
        <div className="glass-card p-5 border-emerald-400/25 bg-emerald-500/[0.06] flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <CheckCircle2 className="w-5 h-5 text-emerald-300 shrink-0" />
            <div className="space-y-0.5">
              <div className="text-sm font-semibold text-white">一切正常，后台自动值守中</div>
              <div className="text-xs text-[var(--text-dim)]">新片入库、资料补全、字幕匹配与封面优化都会自动完成，目前没有需要你操心的事。</div>
            </div>
          </div>
        </div>
      ) : null}

      {jobs.length > 0 && (
        <AdvancedFold
          title="后台自动维护任务"
          subtitle="默认按最佳节奏静默运行，通常无需手动操作"
          badge={`${jobs.filter((j) => j.enabled).length} 项已启用${hasAbnormalJobs && !bossMode ? ` · ${abnormalJobs.length} 项需关注` : ''}`}
          defaultOpen={false}
        >
        <div className="divide-y divide-[var(--stroke)]">
          {jobs.map((j) => {
            if (bossMode && j.health) return null;
            const on = Boolean(j.enabled);
            const external = j.category === 'external';
            const canRun = j.can_run ?? !external;
            const manual = !external && j.schedule_mode === 'manual';
            const toggle = external ? (on ? '关闭提醒' : '开启提醒') : (on ? '暂停自动运行' : '开启自动运行');
            return (
              <div key={j.job_id} className="py-3 flex flex-wrap items-center gap-2 sm:gap-4">
                <div className="min-w-0 basis-full sm:basis-56 grow space-y-1">
                  <details>
                    <summary className="cursor-pointer text-sm font-semibold text-white break-words">
                      {j.name}
                      <span className="ml-3 font-normal text-xs text-[var(--text-dim)]">{j.schedule_label || (manual ? '仅手动' : '')}</span>
                    </summary>
                    {j.description && <p className="mt-1 text-xs leading-relaxed text-[var(--text-dim)] break-words">{j.description}</p>}
                  </details>
                  <CaretakerJobHealthRow job={j} hidePersonalAlerts={bossMode} />
                </div>
                <div className="flex flex-wrap items-center gap-2 ml-auto">
                  {!manual && <GlassCapsule size="sm" disabled={!!changing} onClick={async () => {
                    const reqId = ++toggleReqRef.current;
                    const reqSession = sessionKeyRef.current;
                    setChanging(j.job_id);
                    try {
                      await updateCaretakerJob(j.job_id, { enabled: !on });
                      if (mountedRef.current && toggleReqRef.current === reqId && sessionKeyRef.current === reqSession) {
                        pushToast(`${j.name} · 已${toggle}`, 'accent');
                      }
                    } catch {
                      if (mountedRef.current && toggleReqRef.current === reqId && sessionKeyRef.current === reqSession) {
                        pushToast('无法确认设置是否生效，请刷新查看', 'danger');
                      }
                    } finally {
                      if (mountedRef.current && toggleReqRef.current === reqId && sessionKeyRef.current === reqSession) {
                        await overview.refetch();
                        if (mountedRef.current && toggleReqRef.current === reqId && sessionKeyRef.current === reqSession) {
                          setChanging('');
                        }
                      }
                    }
                  }}>{changing === j.job_id ? '保存中' : toggle}</GlassCapsule>}
                  {canRun && <GlassCapsule size="sm" disabled={!!runningJob} onClick={() => void handleRun(j.job_id, j.name)}>
                    {runningJob === j.job_id ? '运行中' : j.run_label || '运行一次'}
                  </GlassCapsule>}
                </div>
              </div>
            );
          })}
        </div>
        </AdvancedFold>
      )}
      {overview.isSuccess && jobs.length === 0 && <p className="text-sm text-[var(--text-dim)]">暂无后台任务</p>}

      {diagModal && !bossMode ? (
        <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4" onClick={() => setDiagModal(null)}>
          <div className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-6 space-y-4" onClick={(e) => e.stopPropagation()}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-sm font-bold text-white">排障报告（已隐藏隐私） · {diagModal.title}</div>
              <div className="flex flex-wrap items-center gap-1.5">
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const ok = await copyToClipboard(diagModal.json);
                    pushToast(ok ? '已复制排障报告（不含隐私信息）' : '浏览器限制自动复制，请手动选中复制', ok ? 'accent' : 'info');
                  }}
                >
                  <ClipboardCopy className="w-3.5 h-3.5" /> 复制报告
                </GlassCapsule>
              </div>
            </div>
            <pre className="p-4 rounded-xl bg-black/50 text-[11px] text-[var(--text-dim)] max-h-[50vh] overflow-auto">{diagModal.json}</pre>
            <details className="text-xs text-[var(--text-dim)] pt-1 border-t border-[var(--stroke)]">
              <summary className="cursor-pointer hover:text-white transition-colors">发送到本地开发工具（高级）</summary>
              <div className="mt-2.5 flex flex-wrap items-center gap-2">
                <select
                  value={harnessCfg.preset}
                  onChange={(e) => {
                    const next: ExternalHarnessConfig = {
                      ...harnessCfg,
                      preset: e.target.value as ExternalHarnessId,
                    };
                    setHarnessCfg(next);
                    saveExternalHarnessConfig(next);
                  }}
                  className="px-2.5 py-1.5 rounded-lg bg-white/10 border border-[var(--stroke)] text-xs text-white focus:outline-none"
                >
                  {EXTERNAL_HARNESS_OPTIONS.map((opt) => (
                    <option key={opt.id} value={opt.id} className="bg-[#161215]">
                      {opt.label}
                    </option>
                  ))}
                </select>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const res = await handoffToExternalHarness(
                      {
                        title: `排障交接：${diagModal.title}`,
                        route: typeof window !== 'undefined' ? window.location.pathname + window.location.search : '',
                        diagnosticJson: diagModal.json,
                      },
                      harnessCfg,
                    );
                    if (res.launched) {
                      pushToast(`已复制排障报告并打开 ${res.label}`, 'accent');
                    } else if (res.copied) {
                      pushToast('已复制排障报告，可粘贴给 AI 助手', 'accent');
                    } else {
                      pushToast('复制失败，请手动选中复制', 'danger');
                    }
                  }}
                >
                  <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 交给本地开发工具 ↗
                </GlassCapsule>
              </div>
            </details>
          </div>
        </div>
      ) : null}
    </div>
  );
};

/* =========================================================================
 * AI 模型
 * ========================================================================= */
const taskNames: Record<string, string> = {
  metadata_translate: '中文补译', translate_meta: '中文补译', plot_split: '剧情拆解', story_novel: '小说正文', story_plan: '小说大纲',
  smart_search: '智能搜索', translate_subtitle: '字幕翻译', creator_norm: '国产/网黄归类',
};

const defaultLimits = {
  daily_backfill_item_limit: 20,
  daily_backfill_token_limit: 200000,
  daily_light_token_limit: 100000,
};

const QuotaBar: React.FC<{ label: string; used: number; limit: number; items?: boolean }> = ({
  label, used, limit, items = false,
}) => {
  const unlimited = items && limit >= 99999;
  const reached = used >= limit;
  const percent = reached ? 100 : Math.max(0, used / limit * 100);
  const amount = unlimited ? '不限' : `${limit.toLocaleString()} ${items ? '部' : 'Token'}`;
  const valueText = `${used.toLocaleString()} / ${amount}`;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{label}</span>
        {reached && (
          <span className="rounded-full bg-amber-400/15 px-2 py-0.5 text-[11px] text-amber-200">已达今日上限</span>
        )}
        <span className="ml-auto tabular-nums text-[var(--text-dim)]">{valueText}</span>
      </div>
      <div role="progressbar" aria-label={label} aria-valuenow={Math.round(percent)} aria-valuetext={valueText}
        className="h-1.5 rounded-full overflow-hidden bg-white/10">
        <div className={`h-full rounded-full transition-[width] ${reached ? 'bg-amber-400' : 'bg-gradient-to-r from-[var(--accent)] to-[var(--ink)]'}`}
          style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
};

const limitFields = [
  { key: 'daily_backfill_item_limit', label: '每日后台最多处理部数', presets: [20, 50, 200, 99999] },
  { key: 'daily_backfill_token_limit', label: '每日后台 Token 上限', presets: [200000, 1000000, 5000000] },
  { key: 'daily_light_token_limit', label: '每日交互 Token 上限', presets: [100000, 500000, 2000000] },
] as const;

const LimitEditor: React.FC<{
  cfg: V1LlmConfigState;
  saving: boolean;
  onSave: (patch: V1LlmConfigPatch) => Promise<void>;
}> = ({ cfg, saving, onSave }) => {
  const [limits, setLimits] = useState(() => ({
    daily_backfill_item_limit: String(cfg.daily_backfill_item_limit ?? defaultLimits.daily_backfill_item_limit),
    daily_backfill_token_limit: String(cfg.daily_backfill_token_limit ?? defaultLimits.daily_backfill_token_limit),
    daily_light_token_limit: String(cfg.daily_light_token_limit ?? defaultLimits.daily_light_token_limit),
  }));
  const [start, setStart] = useState(cfg.window_start_hour ?? 0);
  const [end, setEnd] = useState(cfg.window_end_hour ?? 0);
  const [weekdays, setWeekdays] = useState(cfg.window_weekday_all ?? false);
  const inputClass = 'rounded-xl bg-white/[0.06] border border-[var(--stroke)] px-3 py-2 tabular-nums focus:border-[var(--accent)]';
  const hours = Array.from({ length: 24 }, (_, h) => (
    <option key={h} value={h} className="bg-[var(--card)]">{String(h).padStart(2, '0')}:00</option>
  ));
  return (
    <form className="border-t border-[var(--stroke)] pt-4" onSubmit={(event) => {
      event.preventDefault();
      if (saving) return;
      void onSave({
        daily_backfill_item_limit: Number(limits.daily_backfill_item_limit),
        daily_backfill_token_limit: Number(limits.daily_backfill_token_limit),
        daily_light_token_limit: Number(limits.daily_light_token_limit),
        window_start_hour: start, window_end_hour: end, window_weekday_all: weekdays,
      });
    }}>
      <fieldset className="min-w-0 space-y-4" disabled={saving}>
        {limitFields.map(({ key, label, presets }) => (
          <div key={key} className="flex flex-wrap items-center gap-2">
            <label htmlFor={key} className="w-full sm:w-40 text-[var(--text-dim)]">{label}</label>
            <input id={key} type="number" required min={0} max={Number.MAX_SAFE_INTEGER} step={1}
              className={`w-32 ${inputClass}`} value={limits[key]}
              onChange={(e) => setLimits({ ...limits, [key]: e.target.value })} />
            {presets.map((value) => (
              <GlassCapsule key={value} size="sm" active={Number(limits[key]) === value}
                onClick={() => setLimits({ ...limits, [key]: String(value) })}>
                {value === 99999 ? '不限(99999)' : key === 'daily_backfill_item_limit' ? `${value} 部` : `${value / 10000} 万`}
              </GlassCapsule>
            ))}
          </div>
        ))}
        <div className="flex flex-wrap items-center gap-2">
          <span className="w-full sm:w-40 text-[var(--text-dim)]">后台运行时段</span>
          <select aria-label="开始时间" className={inputClass} value={start} onChange={(e) => setStart(Number(e.target.value))}>{hours}</select>
          至
          <select aria-label="结束时间" className={inputClass} value={end} onChange={(e) => setEnd(Number(e.target.value))}>{hours}</select>
          <GlassCapsule size="sm" active={start === end} onClick={() => { setStart(0); setEnd(0); }}>全天允许</GlassCapsule>
          <span className="text-[var(--text-faint)]">起止相同表示全天允许</span>
          {start !== end && (
            <label className="inline-flex items-center gap-1.5">
              <input type="checkbox" className="accent-[var(--accent)]" checked={weekdays} onChange={(e) => setWeekdays(e.target.checked)} />
              工作日全天允许
            </label>
          )}
        </div>
        <div className="flex justify-end">
          <PrimaryCta type="submit" size="sm" disabled={saving}>{saving ? '保存中…' : '保存限额'}</PrimaryCta>
        </div>
      </fieldset>
    </form>
  );
};

const AiModelsTab: React.FC = () => {
  const { pushToast } = useApp();
  const { data: cfgResp, refetch: refetchCfg, isError: cfgError } = useQuery({ queryKey: ['v1-llm-cfg'], queryFn: fetchV1LlmConfig });
  const { data: usage, refetch: refetchUsage, isError: usageError } = useQuery({ queryKey: ['v1-llm-usage'], queryFn: fetchV1LlmUsage });
  const { data: profiles = [], refetch: refetchProfiles } = useQuery({ queryKey: ['v1-llm-profiles'], queryFn: fetchLlmProfiles });
  const { data: aliases = [], refetch: refetchAliases } = useQuery({ queryKey: ['search-aliases'], queryFn: fetchSearchAliases });

  const cfg = cfgResp?.config;
  const presets = useMemo(() => mergeLlmPresets(cfgResp?.presets), [cfgResp?.presets]);

  const [aiSubTab, setAiSubTab] = useState<'backfill' | 'models'>('backfill');
  const [configOpen, setConfigOpen] = useState(false);
  const [limitsOpen, setLimitsOpen] = useState(false);
  const [savingLimits, setSavingLimits] = useState(false);
  const [resetting, setResetting] = useState(false);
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
  const reqRef = useRef({ draft: 0, test: 0, keyUrl: '', curUrl: '' });
  reqRef.current.curUrl = baseUrl;
  const normUrl = (raw?: string | null) => {
    const s = String(raw || '').trim();
    if (!s) return '';
    try {
      const u = new URL(s);
      const p = (u.protocol === 'http:' && u.port === '80') || (u.protocol === 'https:' && u.port === '443') ? '' : u.port;
      return `${u.protocol.toLowerCase()}//${u.hostname.toLowerCase()}${p ? `:${p}` : ''}${u.pathname.replace(/\/+$/, '')}${u.search}`;
    } catch { return s.replace(/\/+$/, ''); }
  };
  const sameUrl = (a?: string | null, b?: string | null) => Boolean(normUrl(a)) && normUrl(a) === normUrl(b);
  const clearDraft = (dropKey = false) => {
    reqRef.current.draft += 1;
    setLiveModels([]);
    setFetchingModels(false);
    setTestState({ ok: null, msg: '' });
    if (dropKey) { setApiKey(''); reqRef.current.keyUrl = ''; }
  };
  const [aliasFrom, setAliasFrom] = useState('');
  const [aliasTo, setAliasTo] = useState('');

  useEffect(() => {
    if (!cfg) return;
    const nextUrl = String(cfg.base_url || '');
    const nextModel = String(cfg.model || '');
    const detected = detectLlmPresetId(nextUrl, presets);
    const matchedPreset = presets.find((p) => p.id === detected);
    const [prevNorm, nextNorm] = [normUrl(reqRef.current.curUrl), normUrl(nextUrl)];
    if (prevNorm !== nextNorm) clearDraft(Boolean(prevNorm || (reqRef.current.keyUrl && reqRef.current.keyUrl !== nextNorm)));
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
        setAiSubTab('models');
        setConfigOpen(true);
      }
    }
  }, [cfg?.base_url, cfg?.model, presets]);

  const activePreset = useMemo(() => presets.find((p) => p.id === presetId) || null, [presets, presetId]);
  const hasSavedKey = Boolean(cfg?.has_api_key);
  const poolDefault = cfg?.profiles?.find((p) => p.id === cfg.default_profile_id);
  const savedKeyMasked = String(cfg?.api_key_masked || '');
  const draftOwner = editingProfileId ? cfg?.profiles?.find((p) => p.id === editingProfileId) : cfg;
  const draftSameUrl = sameUrl(baseUrl, draftOwner?.base_url);
  const draftHasSavedKey = Boolean(draftOwner?.has_api_key) && draftSameUrl;
  const draftSavedKeyMasked = draftHasSavedKey ? String(draftOwner?.api_key_masked || '') : '';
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
    const chosen = nextId ? presets.find((p) => p.id === nextId) : undefined;
    if (!chosen) { clearDraft(false); return; }
    const prevNorm = normUrl(baseUrl);
    const nextNorm = chosen.id !== 'custom' ? normUrl(chosen.baseUrl) : prevNorm;
    const dropKey = prevNorm !== nextNorm && Boolean((reqRef.current.keyUrl && reqRef.current.keyUrl !== nextNorm) || prevNorm);
    clearDraft(dropKey);
    if (!dropKey && nextNorm && apiKey.trim()) reqRef.current.keyUrl = nextNorm;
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

  const saveLimits = async (patch: V1LlmConfigPatch) => {
    setSavingLimits(true);
    try {
      const res = await saveV1LlmConfig(patch);
      if (!res.ok) throw new Error('保存失败');
      pushToast('已更新 AI 用量限额', 'accent');
      await Promise.all([refetchCfg(), refetchUsage()]);
      setLimitsOpen(false);
    } catch {
      pushToast('保存限额失败，请检查连接后重试', 'danger');
    } finally {
      setSavingLimits(false);
    }
  };

  const resetBreaker = async () => {
    setResetting(true);
    try {
      const res = await resetV1LlmBreaker();
      if (!res.ok || res.circuit_tripped) throw new Error('恢复失败');
      pushToast('已恢复 AI 调用', 'accent');
      await refetchUsage();
    } catch {
      pushToast('恢复失败，请检查模型配置后重试', 'danger');
    } finally {
      setResetting(false);
    }
  };

  const lightPool = usage?.today_light_pool ?? {};
  const backPool = usage?.today_backfill_pool ?? {};
  const lightTok = lightPool.tok_total ?? lightPool.tokens ?? 0;
  const backTok = backPool.tok_total ?? backPool.tokens ?? 0;
  const backItems = backPool.items_count ?? 0;
  const backItemLimit = backPool.item_limit ?? cfg?.daily_backfill_item_limit ?? defaultLimits.daily_backfill_item_limit;
  const backTokLimit = backPool.token_limit ?? cfg?.daily_backfill_token_limit ?? defaultLimits.daily_backfill_token_limit;
  const lightTokLimit = lightPool.token_limit ?? cfg?.daily_light_token_limit ?? defaultLimits.daily_light_token_limit;
  const totalCost = (lightPool.cost_usd ?? lightPool.cost ?? 0) + (backPool.cost_usd ?? backPool.cost ?? 0);
  const totalCalls = (lightPool.calls ?? 0) + (backPool.calls ?? 0);
  const tripped = usage?.circuit_tripped;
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
          {usage && (
            <div className="text-sm text-white tabular-nums">
              今日估算费用 <strong>约 ¥{(totalCost * 7.2).toFixed(2)}</strong>
              <span className="text-xs text-[var(--text-dim)]">（${totalCost.toFixed(4)}） · 共 {totalCalls} 次调用</span>
            </div>
          )}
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
          <PrimaryCta size="sm" onClick={() => {
            if (aiSubTab !== 'models') {
              setAiSubTab('models');
              setConfigOpen(true);
            } else {
              setConfigOpen((v) => !v);
            }
          }}>
            {aiSubTab === 'models' && configOpen ? '收起模型设置' : '模型设置'}
          </PrimaryCta>
        </div>
      </div>

      {/* 顶部双分栏：自动补齐与剧情标签 / 模型与每日限额 */}
      <div className="flex flex-wrap items-center gap-2">
        <GlassCapsule
          size="sm"
          active={aiSubTab === 'backfill'}
          onClick={() => setAiSubTab('backfill')}
        >
          自动补齐与剧情标签
        </GlassCapsule>
        <GlassCapsule
          size="sm"
          active={aiSubTab === 'models'}
          onClick={() => setAiSubTab('models')}
        >
          模型与每日限额
        </GlassCapsule>
      </div>

      {aiSubTab === 'models' ? (
        <div className="space-y-6">
      <section className="glass-card p-5 sm:p-6 space-y-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-bold text-white">每日自动处理节奏</h2>
            {usage && (
              <span className={`rounded-full px-2 py-0.5 text-[11px] ${tripped ? 'bg-rose-500/15 text-rose-300' : 'bg-emerald-500/15 text-emerald-300'}`}>
                {tripped ? '暂时停用' : '正常'}
              </span>
            )}
            {tripped && (
              <GlassCapsule size="sm" disabled={resetting} onClick={resetBreaker}>
                <RefreshCw className={`w-3.5 h-3.5 ${resetting ? 'animate-spin' : ''}`} />恢复使用
              </GlassCapsule>
            )}
          </div>
          {usage ? (
            <span className="text-[var(--text-dim)] tabular-nums">
              今日已自动处理 <strong className="text-white">{backItems}</strong> 部 · 估算花费 <strong className="text-white">约 ¥{(totalCost * 7.2).toFixed(2)}</strong>（${totalCost.toFixed(4)}）
            </span>
          ) : null}
        </div>
        {cfg ? (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            {([
              {
                id: 'saver',
                title: '省钱仅手动',
                desc: '日常少花钱，主要在你点拆解或翻译时才用 AI',
                patch: { daily_backfill_item_limit: 5, daily_backfill_token_limit: 200000, daily_light_token_limit: 200000 },
                active: backItemLimit <= 10,
              },
              {
                id: 'balanced',
                title: '均衡日常（推荐）',
                desc: '每天自动处理约 30 部新片，花费克制且省心',
                patch: { daily_backfill_item_limit: 30, daily_backfill_token_limit: 1000000, daily_light_token_limit: 500000 },
                active: backItemLimit > 10 && backItemLimit <= 60,
              },
              {
                id: 'full',
                title: '火力全开',
                desc: '大批量补齐旧片库剧情章节与翻译（最多 200 部/天）',
                patch: { daily_backfill_item_limit: 200, daily_backfill_token_limit: 5000000, daily_light_token_limit: 2000000 },
                active: backItemLimit > 60,
              },
            ] as const).map((tier) => (
              <button
                key={tier.id}
                type="button"
                disabled={savingLimits}
                onClick={() => void saveLimits(tier.patch)}
                className={[
                  'p-3 rounded-xl border text-left transition-colors cursor-pointer space-y-1',
                  tier.active
                    ? 'bg-[rgba(var(--accent-rgb),0.16)] border-[rgba(var(--ink-rgb),0.45)]'
                    : 'bg-white/[0.03] border-[var(--stroke)] hover:bg-white/[0.06]',
                ].join(' ')}
              >
                <div className="font-semibold text-white">{tier.title}</div>
                <div className="text-[11px] text-[var(--text-dim)] leading-relaxed">{tier.desc}</div>
              </button>
            ))}
          </div>
        ) : null}
        {(usageError || cfgError) && (
          <div className="flex items-center gap-2 text-amber-200">
            {usageError ? '用量读取失败' : '限额读取失败'}
            <GlassCapsule size="sm" onClick={() => void Promise.all([refetchCfg(), refetchUsage()])}>重试</GlassCapsule>
          </div>
        )}
        <AdvancedFold
          title="查看详细额度与自定义上限（高级）"
          subtitle="查看分任务调用次数、Token 明细或自定义每日上限"
          defaultOpen={limitsOpen}
        >
          {usage ? (
            <div className="space-y-4">
              <QuotaBar label="后台自动处理部数" used={backItems} limit={backItemLimit} items />
              <QuotaBar label="后台自动处理额度" used={backTok} limit={backTokLimit} />
              <QuotaBar label="日常点选互动额度" used={lightTok} limit={lightTokLimit} />
              {!!usage.by_task_type?.length && (
                <div className="flex flex-wrap items-center gap-2 text-[var(--text-dim)]">
                  <span>分项统计</span>
                  {usage.by_task_type.map((task) => (
                    <span key={task.task_type} className="rounded-full border border-[var(--stroke)] bg-white/[0.04] px-3 py-1 tabular-nums">
                      <span className="text-white">{taskNames[task.task_type] ?? task.task_type}</span>
                      {' · '}{task.calls ?? 0} 次 · {(task.tok_total ?? task.tokens ?? ((task.tok_in ?? 0) + (task.tok_out ?? 0))).toLocaleString()} Token
                    </span>
                  ))}
                </div>
              )}
            </div>
          ) : !usageError && <p className="text-[var(--text-dim)]">正在读取今日用量…</p>}
          {cfg && <LimitEditor cfg={cfg} saving={savingLimits} onSave={saveLimits} />}
        </AdvancedFold>
      </section>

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
                {draftHasSavedKey ? (
                  <span className="text-[10px] text-emerald-300">已存密钥{draftSavedKeyMasked ? ` ${draftSavedKeyMasked}` : ''} · 留空保持不变</span>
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
                  onChange={(e) => { setApiKey(e.target.value); reqRef.current.keyUrl = e.target.value.trim() ? normUrl(baseUrl) : ''; }}
                  placeholder={
                    draftHasSavedKey
                      ? '已存密钥，留空保持不变；输入新 Key 将覆盖'
                      : activePreset?.keyPlaceholder || '选择左侧服务商后在此粘贴 API Key'
                  }
                  className={`w-full pl-3 pr-9 py-2.5 rounded-xl bg-white/[0.06] border text-white focus:outline-none focus:border-[var(--accent)] ${
                    activePreset?.requiresKey && !draftHasSavedKey && !apiKey.trim()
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
                      const reqGen = reqRef.current.draft;
                      if (apiKey.trim()) reqRef.current.keyUrl = normUrl(baseUrl);
                      setFetchingModels(true);
                      try {
                        const r = await fetchV1LlmModels({
                          profile_id: editingProfileId || undefined,
                          draft: {
                            base_url: baseUrl.trim(),
                            ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                          },
                        });
                        if (reqGen !== reqRef.current.draft) return;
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
                        if (reqGen !== reqRef.current.draft) return;
                        pushToast('拉取模型列表失败，请检查网络或代理', 'danger');
                      } finally {
                        if (reqGen === reqRef.current.draft) setFetchingModels(false);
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
                  const nextNorm = normUrl(val);
                  if (normUrl(baseUrl) !== nextNorm) clearDraft(Boolean(reqRef.current.keyUrl && reqRef.current.keyUrl !== nextNorm));
                  setBaseUrl(val);
                  setPresetId(detectLlmPresetId(val, presets));
                }}
                onBlur={(e) => { if (apiKey.trim() && !reqRef.current.keyUrl) reqRef.current.keyUrl = normUrl(e.target.value); }}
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
                  setSupportsVision(false);
                  clearDraft(true);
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
                        const payload: V1LlmConfigPatch = {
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
                const reqGen = reqRef.current.draft;
                const testGen = ++reqRef.current.test;
                if (apiKey.trim()) reqRef.current.keyUrl = normUrl(cleanUrl);
                setTestState({ ok: null, msg: '测通中…' });
                try {
                  const r = editingProfileId || apiKey.trim() || !sameUrl(cleanUrl, cfg?.base_url)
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
                  if (reqGen !== reqRef.current.draft || testGen !== reqRef.current.test) return;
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
                  if (reqGen !== reqRef.current.draft || testGen !== reqRef.current.test) return;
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
                  if (reqGen !== reqRef.current.draft || testGen !== reqRef.current.test) return;
                  setTestState({ ok: false, msg: e instanceof Error ? e.message : '测试失败' });
                }
              }}
            >
              测试连通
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
            clearDraft(true);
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
            clearDraft(true);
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
        </div>
      ) : (
        <div className="space-y-6">
      {/* 批量剧情拆解、中文补译、剧照视觉理解与剧情标签演进 */}
      <BatchAiBackfillPanels />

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
      )}
    </div>
  );
};

/* =========================================================================
 * 备份存储与数据维护
 * ========================================================================= */
const BackupAndMaintenanceTab: React.FC = () => {
  const { pushToast } = useApp();
  const [mergeSrc, setMergeSrc] = useState('');
  const [mergeDst, setMergeDst] = useState('');

  return (
    <div className="space-y-6">
      <BackupAndStoragePanel />

      <AdvancedFold title="合并同一演员的多个名字" subtitle="把演员的曾用名或不同译名合并到同一个名字下">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <input value={mergeSrc} onChange={(e) => setMergeSrc(e.target.value)} placeholder="旧艺名" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-48" />
          <span className="text-[var(--text-faint)]">→</span>
          <input value={mergeDst} onChange={(e) => setMergeDst(e.target.value)} placeholder="主艺名" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-48" />
          <PrimaryCta
            size="sm"
            disabled={!mergeSrc.trim() || !mergeDst.trim()}
            onClick={async () => {
              try {
                const res = await mergeCaretakerActors(mergeSrc.trim(), mergeDst.trim());
                pushToast(`合并完成：已更新 ${String(res.updated_items ?? 0)} 部作品`, 'accent');
                setMergeSrc('');
                setMergeDst('');
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '合并失败', 'danger');
              }
            }}
          >
            <Users className="w-3.5 h-3.5" /> 确认合并
          </PrimaryCta>
        </div>
      </AdvancedFold>
    </div>
  );
};
