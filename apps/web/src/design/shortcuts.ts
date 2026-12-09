export type ShortcutAction =
  | 'search'
  | 'bossKey'
  | 'toggleRail'
  | 'quickLook'
  | 'favorite'
  | 'watchLater'
  | 'tagModal'
  | 'shortcutsHelp';

export type ShortcutMap = Record<ShortcutAction, string>;

export const DEFAULT_SHORTCUTS: ShortcutMap = {
  search: 'Mod+F',
  bossKey: 'F9',
  toggleRail: 'Tab',
  quickLook: 'Space',
  favorite: 'F',
  watchLater: 'L',
  tagModal: 'T',
  shortcutsHelp: '?',
};

export const SHORTCUT_META: Array<{ action: ShortcutAction; label: string; desc: string }> = [
  { action: 'search', label: '全局三维智能搜索', desc: '呼出影片 / 剧照 / 剧情桥段搜索框' },
  { action: 'quickLook', label: '悬停卡片速览', desc: '指针悬停影片卡弹出 QuickLook（←/→ 连翻）' },
  { action: 'toggleRail', label: '无干扰画布（侧栏开关）', desc: '收起或展开左侧玻璃导轨' },
  { action: 'favorite', label: '悬停快捷收藏', desc: '指针悬停影片卡直接加入/取消收藏' },
  { action: 'watchLater', label: '悬停稍后再看', desc: '指针悬停影片卡直接加入/移出稍后再看' },
  { action: 'tagModal', label: '悬停归类到清单', desc: '指针悬停影片卡弹出自创清单选择' },
  { action: 'bossKey', label: '全局老板键', desc: '瞬间静音暂停并最小化（桌面）/ 黑屏（网页）' },
  { action: 'shortcutsHelp', label: '快捷键指南与设置', desc: '打开本快捷键配置面板' },
];

const isMac = () =>
  typeof navigator !== 'undefined' && /mac|iphone|ipad/i.test(navigator.platform || navigator.userAgent);

/** 把规范绑定串（如 Mod+F / Ctrl+Shift+B / Space）渲染为直观按键标签 */
export function formatShortcutLabel(combo: string): string {
  if (!combo) return '未设置';
  const mac = isMac();
  return combo
    .split('+')
    .map((part) => {
      if (part === 'Mod') return mac ? '⌘' : 'Ctrl';
      if (part === 'Ctrl') return 'Ctrl';
      if (part === 'Alt') return mac ? '⌥' : 'Alt';
      if (part === 'Shift') return mac ? '⇧' : 'Shift';
      if (part === 'Space') return 'Space';
      return part.length === 1 ? part.toUpperCase() : part;
    })
    .join(' ');
}

function normalizeEventKey(e: KeyboardEvent): string {
  if (e.key === ' ') return 'Space';
  if (e.key === 'Tab') return 'Tab';
  if (e.key === 'Escape') return 'Escape';
  if (e.key === '?' || (e.shiftKey && e.key === '/')) return '?';
  if (/^F\d{1,2}$/i.test(e.key)) return e.key.toUpperCase();
  if (e.key.length === 1) return e.key.toUpperCase();
  return e.key;
}

/** 录制新快捷键：忽略纯修饰键，支持单键或 Mod/Alt/Shift 组合键 */
export function recordShortcutFromEvent(e: KeyboardEvent): string | null {
  if (['Control', 'Meta', 'Alt', 'Shift'].includes(e.key)) return null;
  if (e.key === 'Escape') return null;
  const key = normalizeEventKey(e);
  if (key === '?') return '?';
  const parts: string[] = [];
  if (e.ctrlKey || e.metaKey) parts.push('Mod');
  if (e.altKey) parts.push('Alt');
  if (e.shiftKey && key.length > 1) parts.push('Shift');
  else if (e.shiftKey && (e.ctrlKey || e.metaKey || e.altKey)) parts.push('Shift');
  parts.push(key);
  return parts.join('+');
}

/** 判断按键事件是否命中规范绑定串 */
export function eventMatchesShortcut(e: KeyboardEvent, combo: string): boolean {
  if (!combo) return false;
  if (combo === '?') {
    return e.key === '?' || (e.shiftKey && e.key === '/');
  }
  const tokens = combo.split('+').filter(Boolean);
  if (tokens.length === 0) return false;
  const needMod = tokens.includes('Mod');
  const needCtrl = tokens.includes('Ctrl');
  const needAlt = tokens.includes('Alt');
  const needShift = tokens.includes('Shift');
  const mainKey = tokens[tokens.length - 1];

  const hasMod = e.ctrlKey || e.metaKey;
  if (needMod && !hasMod) return false;
  if (!needMod && !needCtrl && hasMod) return false;
  if (needCtrl && !e.ctrlKey) return false;
  if (needAlt !== e.altKey) return false;
  if (needShift !== e.shiftKey) return false;

  const actual = normalizeEventKey(e);
  return actual.toUpperCase() === mainKey.toUpperCase();
}
