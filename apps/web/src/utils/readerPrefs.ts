/**
 * Persistent reading preferences for AVera Story Reader (视觉小说阅读器).
 * Supports 4 eye-care paper atmospheres, serif/sans typeface, font size,
 * line height, column width, paragraph indent, and illustration rhythm.
 */

export type ReaderThemeId = 'obsidian' | 'amber' | 'parchment' | 'paper';
export type ReaderFontId = 'serif' | 'sans';
export type ReaderFontSize = 15 | 17 | 19 | 21;
export type ReaderLineHeight = 'compact' | 'normal' | 'relaxed';
export type ReaderWidth = 'focused' | 'wide';
export type ReaderLayout = 'cinema' | 'magazine' | 'gallery';
export type ReaderClipMode = 'off' | 'curated' | 'chapter';

export interface ReaderPrefs {
  theme: ReaderThemeId;
  font: ReaderFontId;
  fontSize: ReaderFontSize;
  lineHeight: ReaderLineHeight;
  width: ReaderWidth;
  layout: ReaderLayout;
  clipMode: ReaderClipMode;
  indent: boolean;
}

export const DEFAULT_READER_PREFS: ReaderPrefs = {
  theme: 'obsidian',
  font: 'serif',
  fontSize: 17,
  lineHeight: 'normal',
  width: 'wide',
  layout: 'cinema',
  clipMode: 'curated',
  indent: true,
};

export interface ReaderThemeSpec {
  id: ReaderThemeId;
  label: string;
  isLight: boolean;
  swatchBg: string;
  swatchBorder: string;
  pageBg: string;
  headerBg: string;
  surfaceBg: string;
  surfaceHover: string;
  border: string;
  titleColor: string;
  bodyColor: string;
  mutedColor: string;
  faintColor: string;
  accentColor: string;
  goldColor: string;
  quoteBg: string;
  popoverBg: string;
}

export const READER_THEMES: Record<ReaderThemeId, ReaderThemeSpec> = {
  obsidian: {
    id: 'obsidian',
    label: '黑曜暗夜',
    isLight: false,
    swatchBg: '#120F18',
    swatchBorder: 'rgba(217, 83, 130, 0.55)',
    pageBg: '#0B090F',
    headerBg: 'rgba(11, 9, 15, 0.88)',
    surfaceBg: 'rgba(255, 255, 255, 0.04)',
    surfaceHover: 'rgba(255, 255, 255, 0.08)',
    border: 'rgba(255, 255, 255, 0.09)',
    titleColor: '#FAF5EC',
    bodyColor: '#EAE4D9',
    mutedColor: 'rgba(234, 228, 217, 0.62)',
    faintColor: 'rgba(234, 228, 217, 0.38)',
    accentColor: '#E883A8',
    goldColor: '#DDB06A',
    quoteBg: 'rgba(255, 255, 255, 0.035)',
    popoverBg: '#15111D',
  },
  amber: {
    id: 'amber',
    label: '琥珀暖夜',
    isLight: false,
    swatchBg: '#1C1510',
    swatchBorder: 'rgba(223, 158, 72, 0.6)',
    pageBg: '#14100C',
    headerBg: 'rgba(20, 16, 12, 0.90)',
    surfaceBg: 'rgba(255, 232, 200, 0.045)',
    surfaceHover: 'rgba(255, 232, 200, 0.09)',
    border: 'rgba(235, 200, 155, 0.12)',
    titleColor: '#FBF1DF',
    bodyColor: '#ECE0CC',
    mutedColor: 'rgba(236, 224, 204, 0.62)',
    faintColor: 'rgba(236, 224, 204, 0.38)',
    accentColor: '#E59A6C',
    goldColor: '#E4AE61',
    quoteBg: 'rgba(228, 174, 97, 0.07)',
    popoverBg: '#1E1712',
  },
  parchment: {
    id: 'parchment',
    label: '羊皮暖纸',
    isLight: true,
    swatchBg: '#F2EAD9',
    swatchBorder: 'rgba(154, 101, 34, 0.45)',
    pageBg: '#F3ECE0',
    headerBg: 'rgba(243, 236, 224, 0.92)',
    surfaceBg: 'rgba(72, 52, 32, 0.055)',
    surfaceHover: 'rgba(72, 52, 32, 0.10)',
    border: 'rgba(72, 52, 32, 0.14)',
    titleColor: '#221912',
    bodyColor: '#31261C',
    mutedColor: 'rgba(49, 38, 28, 0.64)',
    faintColor: 'rgba(49, 38, 28, 0.42)',
    accentColor: '#A83B64',
    goldColor: '#98631F',
    quoteBg: 'rgba(152, 99, 31, 0.08)',
    popoverBg: '#FBF7EE',
  },
  paper: {
    id: 'paper',
    label: '素白清读',
    isLight: true,
    swatchBg: '#F9F8F5',
    swatchBorder: 'rgba(31, 30, 28, 0.25)',
    pageBg: '#F8F7F4',
    headerBg: 'rgba(248, 247, 244, 0.92)',
    surfaceBg: 'rgba(24, 23, 22, 0.045)',
    surfaceHover: 'rgba(24, 23, 22, 0.085)',
    border: 'rgba(24, 23, 22, 0.11)',
    titleColor: '#181716',
    bodyColor: '#272624',
    mutedColor: 'rgba(39, 38, 36, 0.60)',
    faintColor: 'rgba(39, 38, 36, 0.40)',
    accentColor: '#B83A67',
    goldColor: '#8E6123',
    quoteBg: 'rgba(24, 23, 22, 0.04)',
    popoverBg: '#FFFFFF',
  },
};

export const READER_FONT_SIZES: ReaderFontSize[] = [15, 17, 19, 21];

export const LINE_HEIGHT_VALUES: Record<ReaderLineHeight, number> = {
  compact: 1.75,
  normal: 1.98,
  relaxed: 2.18,
};

const STORAGE_KEY_V1 = 'avera.story.reader_prefs.v1';
const STORAGE_KEY = 'avera.story.reader_prefs.v2';

export function loadReaderPrefs(): ReaderPrefs {
  if (typeof window === 'undefined') return DEFAULT_READER_PREFS;
  try {
    const rawV2 = window.localStorage.getItem(STORAGE_KEY);
    const rawV1 = rawV2 ? null : window.localStorage.getItem(STORAGE_KEY_V1);
    const raw = rawV2 ?? rawV1;
    if (!raw) return DEFAULT_READER_PREFS;
    const obj = JSON.parse(raw) as Partial<ReaderPrefs>;
    const theme: ReaderThemeId =
      obj.theme && obj.theme in READER_THEMES ? obj.theme : DEFAULT_READER_PREFS.theme;
    const font: ReaderFontId = obj.font === 'sans' ? 'sans' : 'serif';
    const fontSize: ReaderFontSize = READER_FONT_SIZES.includes(obj.fontSize as ReaderFontSize)
      ? (obj.fontSize as ReaderFontSize)
      : DEFAULT_READER_PREFS.fontSize;
    const lineHeight: ReaderLineHeight =
      obj.lineHeight === 'compact' || obj.lineHeight === 'relaxed' ? obj.lineHeight : 'normal';
    // When migrating from v1 -> v2, upgrade width and layout to the new wider cinema defaults.
    const width: ReaderWidth = rawV2
      ? obj.width === 'focused'
        ? 'focused'
        : 'wide'
      : DEFAULT_READER_PREFS.width;
    const layout: ReaderLayout = rawV2
      ? obj.layout === 'magazine' || obj.layout === 'gallery' || obj.layout === 'cinema'
        ? obj.layout
        : DEFAULT_READER_PREFS.layout
      : DEFAULT_READER_PREFS.layout;
    const clipMode: ReaderClipMode =
      obj.clipMode === 'off' || obj.clipMode === 'chapter' ? obj.clipMode : 'curated';
    const indent = typeof obj.indent === 'boolean' ? obj.indent : DEFAULT_READER_PREFS.indent;
    return { theme, font, fontSize, lineHeight, width, layout, clipMode, indent };
  } catch {
    return DEFAULT_READER_PREFS;
  }
}

export function saveReaderPrefs(prefs: ReaderPrefs): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage errors
  }
}

/** Convert 1..99 to refined Chinese chapter numeral (一, 二, ..., 十四, 二十). */
export function toChineseChapterNum(n: number): string {
  const digits = ['零', '一', '二', '三', '四', '五', '六', '七', '八', '九'];
  if (n <= 0 || !Number.isFinite(n)) return String(n);
  if (n < 10) return digits[n];
  if (n < 20) return n === 10 ? '十' : `十${digits[n % 10]}`;
  if (n < 100) {
    const tens = Math.floor(n / 10);
    const ones = n % 10;
    return `${digits[tens]}十${ones ? digits[ones] : ''}`;
  }
  return String(n);
}
