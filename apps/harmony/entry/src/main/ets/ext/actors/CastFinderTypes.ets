import { CastMember, DirectorHit } from './ActorTypes';
import { ChipOption, VERSION_OPTIONS } from '../../common/BrowseOptions';
import { CTYPE_OPTIONS, SCORE_OPTIONS, YEAR_OPTIONS } from '../../view/BrowseGrid';
import { LibraryInfo } from '../../common/Types';

export const PAGE: number = 24;

/** 联想的候选（只取名字/片数/id，分类列表返回的一堆字段这里用不上）。 */
export interface FacetLite {
  id: number;
  name: string;
  count: number;
}

/**
 * 甄选条件的快照（2026-11-20 用户：「每次点进来都要重新选」）。
 *
 * 整页条件一次性序列化存进偏好：进来自动恢复上一次，最近几条还能在筛选抽屉里点回来。
 * `savedAt` 只用于展示，不参与「是不是同一套条件」的比较（否则每次都被当成新的）。
 */
export interface CastCond {
  picked: CastMember[];
  femaleN: number[];
  female5: boolean;
  maleN: number[];
  male5: boolean;
  castN: string;
  dirs: DirectorHit[];
  dirExclude: boolean;
  sortBy: string;
  order: string;
  fCtype: string;
  fMulti: string;
  fScore: string;
  fYear: string;
  fSeries: string;
  fStudio: string;
  tagPicks: FacetLite[];
  onlySub: boolean;
  mosaic: string;
  fMyRating: string;
  fCollection: string;
  fLib: string;
  fLibs: number[];
  fSearch: string;
  savedAt: number;
}

/** 偏好键：最后一次条件 / 最近几条历史。 */
export const PREF_COND_LAST: string = 'castCondLast';
export const PREF_COND_HIST: string = 'castCondHist';
export const COND_HIST_MAX: number = 6;

/** `/api/user/facets/{kind}` 的一条（只声明用得到的字段）。 */
export interface FacetRow {
  id: number;
  name: string;
  count: number;
}

export interface FacetPage {
  total: number;
  items: FacetRow[];
}

export const CTYPE_CHOICES: ChipOption[] = CTYPE_OPTIONS;
export const VERSION_CHOICES: ChipOption[] = VERSION_OPTIONS;
export const SCORE_CHOICES: ChipOption[] = SCORE_OPTIONS;
export const YEAR_CHOICES: ChipOption[] = YEAR_OPTIONS;
/**
 * 分类维度：标签 / 系列 / 制片商。
 * 没有「不限」——三个维度现在各自独立，「开哪个维度去搜」这件事总得有一个，
 * 默认是标签；要取消条件请点下面已选胶囊上的 ✕。
 */
export const FACET_KINDS: ChipOption[] = [
  { key: 'tag', label: '标签' },
  { key: 'series', label: '系列' },
  { key: 'studio', label: '制片商' }
];
/**
 * 媒体库那排横滑卡的高度。
 *
 * 横向 `Scroll` **必须显式给高度**，否则它在 Column 里会塌成 0（本项目
 * `HighlightStrip.ets:188` 早就踩过同一个坑：「横向 Scroll 不给高度会把下半页挤扁」）。
 * 2026-11-17 媒体库改成横滑卡时漏了这一条，结果是整排卡一张都不显示，
 * 只剩分组标题右边那句「全部库」——用户看到的就是「媒体库里只有全部库、没得选」。
 * 卡内：封面 64 + 间隙 3 + 名字 15 + 间隙 3 + 片数 14 + 上下 padding 4 ≈ 103（留几 vp 余量防字被切）。
 */
export const LIB_STRIP_H: number = 108;

/** 字幕：与「有字幕」参数（has_subtitle）对应。 */
export const SUB_CHOICES: ChipOption[] = [
  { key: '', label: '不限' },
  { key: '1', label: '有字幕' }
];

/** `/api/user/libraries` 的一条（字段与服务端 `libraries()` 对齐）。 */
export interface LibItem {
  id: number;
  name: string;
  count: number;
  /** 用户换过的封面；空串 = 没有，用名字首字兜底（与首页媒体库卡同口径）。 */
  cover: string;
}

export interface LibResp {
  items?: LibItem[];
}
