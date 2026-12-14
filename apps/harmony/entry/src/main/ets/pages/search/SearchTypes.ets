import { MediaItem, SuggestItem } from '../../common/Types';

export const ALL_KINDS: string[] = ['film', 'actor', 'director', 'tag', 'series', 'studio'];
/** 除影片以外的实体类型：它们点了进的是各自的列表页，不是影片详情。 */
export const ENTITY_KINDS: string[] = ['actor', 'director', 'tag', 'series', 'studio'];
/** 范围偏好存这里：上次选了哪几类，下次进搜索页沿用。 */
export const KEY_SCOPE: string = 'search_scope';
/** 混搜时影片在联想里最多占几行（其余靠「看全部」进结果页）。 */
export const FILM_SUG_CAP: number = 4;
/** 搜索历史在空态里最多显示几条（服务端存 30 条，这里只铺一屏够用的）。 */
export const HISTORY_SHOW: number = 12;
/**
 * 结果少到这个数就试着放宽一次。
 * 只在多词查询上有意义 —— 单个词的 AND 与 OR 完全等价，放宽一次等于白发一次请求。
 */
export const RELAX_UNDER: number = 3;
/**
 * 检索增强（简繁归一化 / 拼音首字母 / `browse?qmode=or`）从服务端哪一版开始有。
 * 这是**唯一的能力闸门**：低于它就既不发 `qmode`，也不显示「可输拼音或繁体」那行提示，
 * 免得向老服务端用户承诺一个根本不会发生的效果。服务端落地版本若有出入，只改这一行。
 */
export const MIN_SRV_SEARCH: string = '1.3.47';
/**
 * 「可能不全」提示（`/search/expand`）从服务端哪一版开始有。
 * 单独一个闸门：它比检索增强晚一版，两个能力要分别判断，否则升一半的用户会看到
 * 一个永远转不出来的提示条。
 */
export const MIN_SRV_EXPAND: string = '1.3.52';

export interface KindOption {
  key: string;
  label: string;
}

/** 联想结果的分组：同一类的行放一块，省的在一长条里认类型。 */
export interface SuggestGroup {
  key: string;
  label: string;
  total: number;
  items: SuggestItem[];
  /** 还有没显示完的：影片被截断时给「看全部」入口。 */
  more: boolean;
}

/**
 * 跳转参数自己声明：核心页面不 import 可插拔扩展里的类型，
 * 关掉扩展时这里也不该跟着红。形状与 ActorParams / FacetParams 一致。
 */
export interface ActorNavParams {
  id: number;
  name: string;
}

export interface FacetNavParams {
  kind: string;
  id: number;
  name: string;
}

/** /api/user/ping 的响应（只用版本号）。 */
export interface PingInfo {
  ok: boolean;
  version: string;
  time: string;
}

/** 一次 browse 的结果（放宽判定要比对两遍的 total，所以单独装一下）。 */
export interface BrowseHit {
  items: MediaItem[];
  total: number;
}

/**
 * 「这次没算进来、但看起来是同一个东西」的名字（`/search/expand` 的 missing）。
 * 服务端只做字面判断，所以界面上措辞要留余地：说「没算进来」，别说「这是同一类」。
 */
export interface NearRow {
  kind: string;
  target: string;
  films: number;
  near: string;
}

/** POST /search/aliases 的请求体（ArkTS 不接受无类型字面量，必须显式声明）。 */
export interface AliasTargetSpec {
  kind: string;
  target: string;
}

export interface AliasPostBody {
  alias: string;
  targets: AliasTargetSpec[];
}

/** 「1.3.47」→ [1,3,47]；非法段按 0 算（服务端可能回 `dev` 之类）。 */
export function verParts(ver: string): number[] {
  const out: number[] = [];
  const seg: string[] = ver.split('.');
  for (let i = 0; i < seg.length; i++) {
    const n: number = Number(seg[i]);
    out.push(Number.isFinite(n) ? n : 0);
  }
  return out;
}

/** 版本号逐段比较，缺的段当 0（`1.3` < `1.3.1`）。ver 为空视为「不知道」，一律判 false。 */
export function verAtLeast(ver: string, min: string): boolean {
  if (ver.length === 0) {
    return false;
  }
  const a: number[] = verParts(ver);
  const b: number[] = verParts(min);
  const n: number = Math.max(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const x: number = i < a.length ? a[i] : 0;
    const y: number = i < b.length ? b[i] : 0;
    if (x !== y) {
      return x > y;
    }
  }
  return true;
}

/** 与服务端一致的拆词口径（空格 / - / _ / /），只数词数，用来判断放宽值不值得发。 */
export function tokenCount(q: string): number {
  let parts: string[] = q.split(' ');
  const seps: string[] = ['-', '_', '/'];
  for (let s = 0; s < seps.length; s++) {
    const next: string[] = [];
    for (let i = 0; i < parts.length; i++) {
      const seg: string[] = parts[i].split(seps[s]);
      for (let j = 0; j < seg.length; j++) {
        next.push(seg[j]);
      }
    }
    parts = next;
  }
  let n: number = 0;
  for (let i = 0; i < parts.length; i++) {
    if (parts[i].trim().length > 0) {
      n++;
    }
  }
  return n;
}

export function kindLabel(kind: string): string {
  if (kind === 'actor') {
    return '演员';
  }
  if (kind === 'director') {
    return '导演';
  }
  if (kind === 'tag') {
    return '标签';
  }
  if (kind === 'series') {
    return '系列';
  }
  if (kind === 'studio') {
    return '制片商';
  }
  return '影片';
}

/** 联想档位的中文名：服务端按 tier 排好序，这里只管贴标签。 */
export function tierLabel(tier: number): string {
  if (tier === 1) {
    return '精确';
  }
  if (tier === 2) {
    return '相关';
  }
  return '更多';
}

