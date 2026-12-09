import tokensJson from '../../../../packages/design-tokens/tokens.json';

export interface ThemePalette {
  key: string;
  name: string;
  hint: string;
  accent: string;
  accent2: string;
  ink: string;
  soft: string;
  onAccent: string;
  bgRaised: string;
  card: string;
  cardHi: string;
}

const THEME_HINTS: Record<string, string> = {
  rose: '暗夜丝绒粉',
  violet: '深邃影院紫',
  indigo: '静谧午夜蓝',
  teal: '清透暗青',
  mint: '低饱和森绿',
  amber: '复古胶片金',
  coral: '暖雾暮红',
  graphite: '极简冷银灰',
};

/** 100% 消费 packages/design-tokens/tokens.json（视觉唯一真相源，绝不手抄色值） */
export const THEME_PALETTES: ThemePalette[] = tokensJson.palettes.map((p) => ({
  key: p.key,
  name: p.name,
  hint: THEME_HINTS[p.key] || p.name,
  accent: p.accent,
  accent2: p.accent2,
  ink: p.ink,
  soft: p.soft,
  onAccent: p.onAccent,
  bgRaised: p.bgRaised,
  card: p.card,
  cardHi: p.cardHi,
}));

export const DEFAULT_THEME_KEY: string = tokensJson.defaultTheme || 'rose';

export interface ColorMoodSwatch {
  id: string;
  label: string;
  hex: string;
  keywords: string[];
}

/** Eagle 风格色彩情绪筛选色卡（色值来自 tokens.json 宝石主色 + 黑曜石底） */
const byKey = (k: string, fallback: string) =>
  THEME_PALETTES.find((p) => p.key === k)?.accent || fallback;

export const COLOR_MOOD_SWATCHES: ColorMoodSwatch[] = [
  { id: 'crimson', label: '绯红魅夜', hex: byKey('rose', '#D95382'), keywords: ['霓虹', '红', '夜', '情趣', '丝绒'] },
  { id: 'amber', label: '暖光胶片', hex: byKey('amber', '#D4913B'), keywords: ['暖光', '温泉', '黄昏', '旅馆', '复古'] },
  { id: 'ivory', label: '清透日光', hex: THEME_PALETTES.find((p) => p.key === 'graphite')?.accent2 || '#E4E8F0', keywords: ['阳光', '窗边', '清晨', '白色', '婚纱'] },
  { id: 'indigo', label: '深海午夜', hex: byKey('indigo', '#4E7AE6'), keywords: ['蓝', '雨', '制服', '校服', '夜景'] },
  { id: 'violet', label: '迷幻暮紫', hex: byKey('violet', '#7E62E8'), keywords: ['紫', '酒吧', '夜店', '迷幻', '微醺'] },
  { id: 'teal', label: '森系冷青', hex: byKey('teal', '#2BA89C'), keywords: ['泳池', '海边', '浴室', '清透', '青'] },
  { id: 'noir', label: '极暗丝绒', hex: THEME_PALETTES[0]?.cardHi || '#282026', keywords: ['黑丝', '暗调', '束缚', '皮衣', '丝袜'] },
];

export function hexToRgbTuple(hex: string): string {
  const clean = hex.replace('#', '').trim();
  const full = clean.length === 3 ? clean.split('').map((c) => c + c).join('') : clean;
  const n = parseInt(full, 16);
  if (!Number.isFinite(n)) return '217, 83, 130';
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return `${r}, ${g}, ${b}`;
}

export function getPaletteByKey(key: string): ThemePalette {
  return THEME_PALETTES.find((p) => p.key === key) ?? THEME_PALETTES[0];
}

/**
 * 切换 data-theme 激活 packages/design-tokens/generated/tokens.css 中对应的宝石色变量，
 * 仅补算供半透明阴影/描边使用的 RGB 元组，不覆盖 tokens.css 自身变量定义。
 */
export function applyThemeToDom(key: string): ThemePalette {
  const p = getPaletteByKey(key);
  const root = document.documentElement;
  root.dataset.theme = p.key;
  root.style.setProperty('--accent2-rgb', hexToRgbTuple(p.accent2));
  root.style.setProperty('--ink-rgb', hexToRgbTuple(p.ink));
  return p;
}
