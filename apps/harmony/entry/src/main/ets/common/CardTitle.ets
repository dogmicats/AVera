import { MediaItem } from './Types';

/**
 * 可配置卡片展示标题（DESIGN_UI_RULES.md §2.1）。
 *
 * - 默认元素组合：`['number', 'title', 'actors']`（番号 + 翻译标题 + 演员），分隔符 `' · '`；
 * - 绝不污染原数据：实时格式化渲染；
 * - 三大边界兜底：① 缺项跳过且不留孤立分隔符；② 多人演员截断为前 2 人 + `等N人`；③ 全空回退番号或标题。
 */

export interface TitleFieldMeta {
  key: string;
  label: string;
  hint: string;
}

export const ALL_TITLE_FIELDS: TitleFieldMeta[] = [
  { key: 'number', label: '番号', hint: '如 SSIS-816' },
  { key: 'title', label: '翻译标题', hint: '缺翻译时优雅回退原标题' },
  { key: 'actors', label: '演员', hint: '多人自动截断为前 2 人+等N人' },
  { key: 'original_title', label: '原标题', hint: '片源日文/原始片名' },
  { key: 'year', label: '发行年份', hint: '4 位年份，如 2025' },
  { key: 'release_date', label: '发行日期', hint: 'YYYY-MM-DD' },
  { key: 'studio', label: '片商 / 厂牌', hint: '制作片商名' },
  { key: 'series', label: '系列', hint: '所属系列名' }
];

export const DEFAULT_CARD_TITLE_FIELDS: string[] = ['number', 'title', 'actors'];
export const DEFAULT_CARD_TITLE_SEP: string = ' · ';
export const KEY_CARD_TITLE_FIELDS: string = 'averaCardTitleFields';
export const KEY_CARD_TITLE_SEP: string = 'averaCardTitleSep';

export function titleFieldLabel(key: string): string {
  for (let i = 0; i < ALL_TITLE_FIELDS.length; i++) {
    if (ALL_TITLE_FIELDS[i].key === key) {
      return ALL_TITLE_FIELDS[i].label;
    }
  }
  return key;
}

export function sanitizeTitleFields(raw: string[]): string[] {
  const validKeys: Set<string> = new Set<string>();
  for (let i = 0; i < ALL_TITLE_FIELDS.length; i++) {
    validKeys.add(ALL_TITLE_FIELDS[i].key);
  }
  validKeys.add('release');
  const out: string[] = [];
  for (let i = 0; i < raw.length; i++) {
    const k: string = raw[i].trim();
    if (validKeys.has(k) && out.indexOf(k) < 0) {
      out.push(k);
    }
    if (out.length >= 5) {
      break;
    }
  }
  return out.length > 0 ? out : DEFAULT_CARD_TITLE_FIELDS.slice();
}

export function serializeTitleFields(fields: string[]): string {
  return sanitizeTitleFields(fields).join(',');
}

export function parseTitleFields(raw: string): string[] {
  if (raw.trim().length === 0) {
    return DEFAULT_CARD_TITLE_FIELDS.slice();
  }
  return sanitizeTitleFields(raw.split(','));
}

export function currentCardTitleFields(): string[] {
  const stored: string | undefined = AppStorage.get<string>(KEY_CARD_TITLE_FIELDS);
  if (stored === undefined || stored.length === 0) {
    return DEFAULT_CARD_TITLE_FIELDS.slice();
  }
  return parseTitleFields(stored);
}

export function currentCardTitleSep(): string {
  const stored: string | undefined = AppStorage.get<string>(KEY_CARD_TITLE_SEP);
  return stored !== undefined && stored.length > 0 ? stored : DEFAULT_CARD_TITLE_SEP;
}

function formatActors(actors: string[]): string {
  if (actors === undefined || actors === null || actors.length === 0) {
    return '';
  }
  const clean: string[] = [];
  for (let i = 0; i < actors.length; i++) {
    const a: string = actors[i].trim();
    if (a.length > 0) {
      clean.push(a);
    }
  }
  if (clean.length === 0) {
    return '';
  }
  if (clean.length <= 2) {
    return clean.join(' / ');
  }
  return `${clean[0]} / ${clean[1]} 等${clean.length}人`;
}

function pickFieldValue(item: MediaItem, key: string): string {
  if (key === 'number') {
    return item.number.trim();
  }
  if (key === 'title') {
    const t: string = item.title.trim();
    if (t.length > 0) {
      return t;
    }
    return item.original_title !== undefined ? item.original_title.trim() : '';
  }
  if (key === 'original_title') {
    const ot: string = item.original_title !== undefined ? item.original_title.trim() : '';
    return ot.length > 0 ? ot : item.title.trim();
  }
  if (key === 'actors') {
    return formatActors(item.actors);
  }
  if (key === 'year') {
    const r: string = item.release.trim();
    return r.length >= 4 ? r.substring(0, 4) : '';
  }
  if (key === 'release' || key === 'release_date') {
    const r: string = item.release.trim();
    return r.length >= 10 ? r.substring(0, 10) : r;
  }
  if (key === 'studio') {
    return item.studio.trim();
  }
  if (key === 'series') {
    return item.series.trim();
  }
  return '';
}

export interface FormattedCardTitle {
  primary: string;
  secondary: string;
  joined: string;
}

/**
 * 唯一公共展示标题格式化函数（全列表页 PosterCard 与外观预览共用）。
 */
export function formatDisplayTitle(
  item: MediaItem,
  fields: string[] = currentCardTitleFields(),
  separator: string = currentCardTitleSep()
): FormattedCardTitle {
  const parts: string[] = [];
  const used: string[] = sanitizeTitleFields(fields);
  for (let i = 0; i < used.length; i++) {
    const val: string = pickFieldValue(item, used[i]);
    if (val.length > 0 && parts.indexOf(val) < 0) {
      parts.push(val);
    }
  }
  if (parts.length === 0) {
    const fallback: string = item.number.trim().length > 0 ? item.number.trim() : item.title.trim();
    const safeText: string = fallback.length > 0 ? fallback : `#${item.id}`;
    return { primary: safeText, secondary: '', joined: safeText };
  }
  const sep: string = separator.length > 0 ? separator : DEFAULT_CARD_TITLE_SEP;
  const primary: string = parts[0];
  const secondary: string = parts.length > 1 ? parts.slice(1).join(sep) : '';
  return {
    primary,
    secondary,
    joined: parts.join(sep)
  };
}
