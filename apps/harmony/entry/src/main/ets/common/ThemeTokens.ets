// AUTO-GENERATED from packages/design-tokens/tokens.json — DO NOT EDIT MANUALLY.

export interface AveraThemePalette {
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

export const DEFAULT_THEME_KEY: string = 'rose';

export const AVERA_PALETTES: AveraThemePalette[] = [
  {
    key: 'rose', name: '蔷薇', hint: '暗夜丝绒粉',
    accent: '#D95382', accent2: '#F28CB0', ink: '#FF9EBF', soft: '#331724', onAccent: '#FFFFFF',
    bgRaised: '#161215', card: '#1E181C', cardHi: '#282026'
  },
  {
    key: 'violet', name: '暮紫', hint: '深邃影院紫',
    accent: '#7E62E8', accent2: '#B197FC', ink: '#C2B0FF', soft: '#251D44', onAccent: '#FFFFFF',
    bgRaised: '#13121B', card: '#1A1824', cardHi: '#242131'
  },
  {
    key: 'indigo', name: '深海', hint: '静谧午夜蓝',
    accent: '#4E7AE6', accent2: '#80B3FF', ink: '#96BEFF', soft: '#18243E', onAccent: '#FFFFFF',
    bgRaised: '#11141C', card: '#171B26', cardHi: '#202635'
  },
  {
    key: 'teal', name: '松石', hint: '清透暗青',
    accent: '#2BA89C', accent2: '#6ADBD0', ink: '#78E2D7', soft: '#11302E', onAccent: '#071D1B',
    bgRaised: '#111718', card: '#161F20', cardHi: '#1F2B2C'
  },
  {
    key: 'mint', name: '青苔', hint: '低饱和森绿',
    accent: '#45B075', accent2: '#86E0AC', ink: '#8EE6B4', soft: '#142F20', onAccent: '#081E12',
    bgRaised: '#111714', card: '#161F1A', cardHi: '#1F2B24'
  },
  {
    key: 'amber', name: '琥珀', hint: '复古胶片金',
    accent: '#D4913B', accent2: '#F4C97E', ink: '#F6CD84', soft: '#332512', onAccent: '#1A1105',
    bgRaised: '#171410', card: '#201B15', cardHi: '#2B241C'
  },
  {
    key: 'coral', name: '赤陶', hint: '暖雾暮红',
    accent: '#D96857', accent2: '#F6A192', ink: '#FFA798', soft: '#361C18', onAccent: '#FFFFFF',
    bgRaised: '#171212', card: '#201918', cardHi: '#2B2120'
  },
  {
    key: 'graphite', name: '月银', hint: '极简冷银灰',
    accent: '#B8BFC9', accent2: '#E4E8F0', ink: '#DFE4EC', soft: '#22252C', onAccent: '#0B0B0F',
    bgRaised: '#131418', card: '#1B1C22', cardHi: '#25272F'
  }
];

export class AveraTokens {
  static readonly BG: string = '#0B0B0F';
  static readonly TEXT: string = '#F4F4F7';
  static readonly TEXT_DIM: string = '#A8A5B0';
  static readonly TEXT_FAINT: string = '#726E7B';
  static readonly TAB_IDLE: string = '#C4C2CD';
  static readonly DANGER: string = '#FF5A5A';
  static readonly GOLD: string = '#F2C14E';
  static readonly STROKE: string = '#17FFFFFF';
  static readonly STROKE_HI: string = '#2EFFFFFF';
  static readonly RADIUS: number = 12;
  static readonly R_CARD: number = 16;
  static readonly R_IMG: number = 12;
  static readonly R_PILL: number = 999;
  static readonly R_CAPSULE: number = 23;
  static readonly G_XS: number = 4;
  static readonly G_S: number = 8;
  static readonly G_M: number = 12;
  static readonly G_L: number = 16;
  static readonly G_XL: number = 24;
  static readonly PAGE_PAD: number = 16;
  static readonly BOTTOM_SAFE: number = 108;
  static readonly T_TITLE: number = 17;
  static readonly T_BODY: number = 14;
  static readonly T_META: number = 11;
  static readonly POSTER_W: number = 116;
  static readonly POSTER_H: number = 164;
  static readonly HERO_H: number = 430;
  static readonly AMBIENT_MS: number = 450;
  static readonly CTA_ANGLE: number = 132;
  static readonly EDGE_SHEEN: number = 0.18;
  static readonly EDGE_BLOOM: number = 0.08;
  static readonly EDGE_BLOOM_W: number = 4;
  static readonly EDGE_DARK: number = 0.2;
  static readonly EDGE_DARK_W: number = 2;
  static readonly EDGE_RING: number = 0.3;
  static readonly EDGE_RING_W: number = 1;
}
