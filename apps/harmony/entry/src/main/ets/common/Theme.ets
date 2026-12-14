/**
 * 主题常量：100% 源自唯一视觉真相源 `ThemeTokens.ets`（由 `packages/design-tokens/tokens.json` 自动生成）。
 *
 * - 严禁手抄色值：全部黑曜石底色、8 套低眩光宝石色、间距刻度与字阶均直取 `AveraTokens` / `AVERA_PALETTES`；
 * - 换肤时调用 `Personalize.applyTheme()` 更新动态强调色并递增 `AppStorage['amaneThemeEpoch']` 触发全树重绘。
 */
import { AveraThemePalette, AVERA_PALETTES, AveraTokens, DEFAULT_THEME_KEY as TOKEN_DEFAULT_THEME } from './ThemeTokens';

export type ThemePalette = AveraThemePalette;

export const THEME_PALETTES: ThemePalette[] = AVERA_PALETTES;

export const DEFAULT_THEME_KEY: string = TOKEN_DEFAULT_THEME;

export class Theme {
  /** 极深黑曜石根底色：所有主题共用，确保冷启零色差与 OLED 纯暗底。 */
  static readonly BG: string = AveraTokens.BG;
  /** 浮层 / 抽屉 / 卡片底色：随主题带有 3–5% 同色相暗调，彻底消除暖主题贴冷灰卡的割裂感。 */
  static BG_RAISED: string = AVERA_PALETTES[0].bgRaised;
  static CARD: string = AVERA_PALETTES[0].card;
  static CARD_HI: string = AVERA_PALETTES[0].cardHi;
  static readonly TEXT: string = AveraTokens.TEXT;
  static readonly TEXT_DIM: string = AveraTokens.TEXT_DIM;
  static readonly TEXT_FAINT: string = AveraTokens.TEXT_FAINT;
  static readonly TAB_IDLE: string = AveraTokens.TAB_IDLE;
  static readonly BOTTOM_SAFE: number = AveraTokens.BOTTOM_SAFE;

  static topInset(): number {
    const v: number | undefined = AppStorage.get<number>('amaneTopInset');
    return v === undefined ? 0 : v;
  }

  static navInset(): number {
    const v: number | undefined = AppStorage.get<number>('amaneNavInset');
    return v === undefined ? 0 : v;
  }

  /** 无底栏独立二级页的底部安全留白（24vp 余量 + 系统手势条）。 */
  static pageBottomSafe(): number {
    return 24 + Theme.navInset();
  }

  static ACCENT: string = AVERA_PALETTES[0].accent;
  static ACCENT2: string = AVERA_PALETTES[0].accent2;
  static ACCENT_INK: string = AVERA_PALETTES[0].ink;
  static ACCENT_SOFT: string = AVERA_PALETTES[0].soft;
  static ON_ACCENT: string = AVERA_PALETTES[0].onAccent;
  static paletteKey: string = DEFAULT_THEME_KEY;

  static readonly DANGER: string = AveraTokens.DANGER;
  static readonly GOLD: string = AveraTokens.GOLD;
  static readonly RADIUS: number = AveraTokens.RADIUS;
  static readonly PAGE_PAD: number = AveraTokens.PAGE_PAD;
  static readonly POSTER_W: number = AveraTokens.POSTER_W;
  static readonly POSTER_H: number = AveraTokens.POSTER_H;
  static readonly HERO_H: number = AveraTokens.HERO_H;

  static readonly R_CARD: number = AveraTokens.R_CARD;
  static readonly R_IMG: number = AveraTokens.R_IMG;
  static readonly R_PILL: number = AveraTokens.R_PILL;
  static readonly STROKE: string = AveraTokens.STROKE;
  static readonly STROKE_HI: string = AveraTokens.STROKE_HI;

  static readonly G_XS: number = AveraTokens.G_XS;
  static readonly G_S: number = AveraTokens.G_S;
  static readonly G_M: number = AveraTokens.G_M;
  static readonly G_L: number = AveraTokens.G_L;
  static readonly G_XL: number = AveraTokens.G_XL;

  static readonly T_TITLE: number = AveraTokens.T_TITLE;
  static readonly T_BODY: number = AveraTokens.T_BODY;
  static readonly T_META: number = AveraTokens.T_META;

  static card(): number {
    return Theme.R_CARD;
  }

  static applyPalette(key: string): void {
    const picked: ThemePalette = Theme.paletteOf(key);
    Theme.paletteKey = picked.key;
    Theme.ACCENT = picked.accent;
    Theme.ACCENT2 = picked.accent2;
    Theme.ACCENT_INK = picked.ink;
    Theme.ACCENT_SOFT = picked.soft;
    Theme.ON_ACCENT = picked.onAccent;
    Theme.BG_RAISED = picked.bgRaised;
    Theme.CARD = picked.card;
    Theme.CARD_HI = picked.cardHi;
  }

  static paletteOf(key: string): ThemePalette {
    for (let i = 0; i < THEME_PALETTES.length; i++) {
      if (THEME_PALETTES[i].key === key) {
        return THEME_PALETTES[i];
      }
    }
    return THEME_PALETTES[0];
  }

  static paletteName(key: string): string {
    return Theme.paletteOf(key).name;
  }

  static accentAlpha(alpha: number): string {
    return Theme.alphaOf(Theme.ACCENT, alpha);
  }

  static inkAlpha(alpha: number): string {
    return Theme.alphaOf(Theme.ACCENT_INK, alpha);
  }

  static ctaGradient(): LinearGradientOptions {
    return {
      angle: AveraTokens.CTA_ANGLE,
      colors: [[Theme.ACCENT, 0.0], [Theme.ACCENT2, 1.0]]
    };
  }

  static alphaOf(color: string, alpha: number): string {
    const a: number = Math.round(Math.max(0, Math.min(1, alpha)) * 255);
    const hex: string = a.toString(16).toUpperCase();
    const aa: string = hex.length < 2 ? `0${hex}` : hex;
    const body: string = color.length === 9 ? color.substring(3) : color.substring(1);
    return `#${aa}${body.toUpperCase()}`;
  }
}
