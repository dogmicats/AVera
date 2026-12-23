import type React from 'react';
import {
  Activity,
  Code2,
  Cpu,
  Database,
  Download,
  FolderOpen,
  Globe,
  HardDrive,
  Inbox,
  Info,
  KeyRound,
  Network,
  Palette,
  Puzzle,
  RefreshCw,
  ScrollText,
  Sparkles,
  Subtitles,
  User,
  Users,
  Zap,
} from 'lucide-react';
import type { PreferenceSub } from '@/pages/MinePage';

export type AdminTab =
  | 'overview'
  | 'logs'
  | 'sources'
  | 'organizer'
  | 'cleanup'
  | 'copies'
  | 'warmup'
  | 'scraper'
  | 'subtitles'
  | 'ai'
  | 'plugins'
  | 'sites'
  | 'downloads'
  | 'mcp'
  | 'userscript'
  | 'members'
  | 'network'
  | 'updates'
  | 'storage'
  | 'backup'
  | 'pref-layout'
  | 'pref-account'
  | 'pref-about';

const DIRECT_TAB_ALIASES: Record<string, AdminTab> = {
  overview: 'overview',
  caretaker: 'overview',
  logs: 'logs',
  tasks: 'logs',
  sources: 'sources',
  library: 'sources',
  libraries: 'sources',
  organizer: 'organizer',
  cleanup: 'cleanup',
  quality: 'cleanup',
  copies: 'copies',
  warmup: 'warmup',
  scraper: 'scraper',
  triage: 'scraper',
  ingest: 'scraper',
  subtitles: 'subtitles',
  ai: 'ai',
  llm: 'ai',
  plugins: 'plugins',
  sites: 'sites',
  downloads: 'downloads',
  mcp: 'mcp',
  userscript: 'userscript',
  members: 'members',
  system: 'members',
  users: 'members',
  network: 'network',
  proxy: 'network',
  updates: 'updates',
  storage: 'storage',
  disk: 'storage',
  backup: 'backup',
  migration: 'sources',
  'pref-layout': 'pref-layout',
  'pref-account': 'pref-account',
  'pref-cast': 'pref-layout',
  'pref-about': 'pref-about',
};

export function resolveAdminTab(params: URLSearchParams): AdminTab {
  const rawTab = (params.get('tab') ?? '').trim().toLowerCase();
  const rawSub = (params.get('sub') ?? '').trim().toLowerCase();
  if (rawTab === 'plugins') {
    if (rawSub === 'sites' || params.get('group') || params.get('site')) return 'sites';
    if (rawSub === 'downloads') return 'downloads';
    if (rawSub === 'mcp') return 'mcp';
    if (rawSub === 'userscript') return 'userscript';
    return 'plugins';
  }
  if (
    rawTab === 'preferences' ||
    rawTab === 'prefs' ||
    rawTab === 'personal' ||
    rawTab === 'appearance' ||
    rawTab === 'settings'
  ) {
    if (rawSub === 'account') return 'pref-account';
    if (rawSub === 'about') return 'pref-about';
    return 'pref-layout';
  }
  return Object.prototype.hasOwnProperty.call(DIRECT_TAB_ALIASES, rawTab) ? DIRECT_TAB_ALIASES[rawTab] : 'overview';
}

export const PREF_TAB_TO_SUB: Partial<Record<AdminTab, PreferenceSub>> = {
  'pref-layout': 'layout',
  'pref-account': 'account',
  'pref-about': 'about',
};

export interface WorkbenchNavGroup {
  group: string;
  adminOnly?: boolean;
  collapsible?: boolean;
  collapsedLabel?: string;
  tabs: Array<{ key: AdminTab; label: string; icon: React.ComponentType<{ className?: string }> }>;
}

export const WORKBENCH_GROUPS: WorkbenchNavGroup[] = [
  {
    group: '概览',
    adminOnly: true,
    tabs: [
      { key: 'overview', label: '片库总览', icon: Activity },
    ],
  },
  {
    group: '片库',
    adminOnly: true,
    tabs: [
      { key: 'sources', label: '片源目录', icon: FolderOpen },
      { key: 'organizer', label: '文件整理', icon: FolderOpen },
      { key: 'cleanup', label: '洗版清理', icon: HardDrive },
      { key: 'copies', label: '本地保存', icon: Download },
    ],
  },
  {
    group: '资料与 AI',
    adminOnly: true,
    tabs: [
      { key: 'scraper', label: '刮削与来源', icon: Sparkles },
      { key: 'subtitles', label: '字幕', icon: Subtitles },
      { key: 'ai', label: 'AI 助手', icon: Cpu },
      { key: 'warmup', label: '封面与流畅度', icon: Zap },
    ],
  },
  {
    group: '下载与扩展',
    adminOnly: true,
    tabs: [
      { key: 'downloads', label: '下载工具', icon: Inbox },
      { key: 'plugins', label: '插件', icon: Puzzle },
      { key: 'sites', label: '站点网址修复', icon: Globe },
    ],
  },
  {
    group: '系统',
    adminOnly: true,
    tabs: [
      { key: 'network', label: '网络与共享', icon: Network },
      { key: 'members', label: '多成员管理', icon: Users },
      { key: 'updates', label: '版本更新', icon: RefreshCw },
      { key: 'storage', label: '空间占用', icon: HardDrive },
      { key: 'backup', label: '备份与维护', icon: Database },
    ],
  },
  {
    group: '进阶与排障',
    adminOnly: true,
    tabs: [
      { key: 'logs', label: '任务日志', icon: ScrollText },
      { key: 'mcp', label: 'MCP 助手', icon: KeyRound },
      { key: 'userscript', label: '油猴脚本', icon: Code2 },
    ],
  },
  {
    group: '个人',
    tabs: [
      { key: 'pref-layout', label: '外观', icon: Palette },
      { key: 'pref-account', label: '我的账号', icon: User },
      { key: 'pref-about', label: '关于', icon: Info },
    ],
  },
];

export function tabMatchesNavKey(current: AdminTab, navKey: AdminTab): boolean {
  return current === navKey;
}

export const TAB_META_MAP: Record<AdminTab, { group: string; label: string }> = WORKBENCH_GROUPS.reduce(
  (acc, g) => {
    for (const item of g.tabs) {
      acc[item.key] = { group: g.group, label: item.label };
    }
    return acc;
  },
  {} as Record<AdminTab, { group: string; label: string }>,
);
